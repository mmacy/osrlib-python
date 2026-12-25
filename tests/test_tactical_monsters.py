"""Monsters and NPC adventurers on the grid beyond a walk and a blow: breath, gaze, curses, NPC actions, and bodies.

The battles are fought on battlefields the tests supply with `SetBattlefield`, and the tests stand combatants where a
rule needs them by writing `session.battle.grid.positions`, as the other tactical tests do. A rule that depends on the
order of turns is checked under each of the three orderings: side turns by phases, side turns by combatants, and
individual initiative.
"""

import json

import pytest

from crawl_fixtures import build_adventure, build_party
from osrlib.core.character import party_to_document
from osrlib.core.clock import ROUNDS_PER_DAY
from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.events import (
    AttackRolledEvent,
    DamageDealtEvent,
    SavingThrowRolledEvent,
    SpellCastEvent,
    SpellDisruptedEvent,
    Visibility,
)
from osrlib.core.items import MagicItemInstance
from osrlib.core.spells import MemorizedSpell
from osrlib.core.tables import ReactionResult
from osrlib.core.tactical import Battlefield, area_squares
from osrlib.crawl import _tactical_monsters, _treasure
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.commands import (
    AdvanceTime,
    ClearMemberCondition,
    DeclareTacticalRound,
    EndTacticalTurn,
    EngageBattle,
    EnterDungeon,
    EquipItem,
    GrantItem,
    MoveCombatant,
    SessionMode,
    SetBattlefield,
    SetMemberCondition,
    SpawnNpcParty,
    TacticalAction,
    TacticalDeclaration,
    TakeTacticalAction,
)
from osrlib.crawl.events import FallenStruckEvent, SpellDeclaredEvent
from osrlib.crawl.session import MONSTER_ACTION_STREAM
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, replay_game, save_game, session_state
from test_tactical_battle import (
    ALL_RULESETS,
    CLERIC,
    FIGHTER,
    MAGIC_USER,
    PHASES,
    RULESET_IDS,
    THIEF,
    GameSession_new,
    afflict,
    finish_round,
    monster_ids,
    put,
    refused_without_change,
    stream_state,
    where,
)
from test_tactical_magic import HALL, ROOM, act, give, magic_session, open_round, stand, until_acting

MEMBERS = (FIGHTER, THIEF, CLERIC, MAGIC_USER)


def toughen(session, hp: int = 500) -> None:
    """Give every member enough hit points to live through a breath, so the battle goes on."""
    for member in session.party.members:
        member.max_hp = member.current_hp = hp


def saves(events, category: str | None = None) -> dict[str, str]:
    """The saving throws in `events`, keyed by the saver's id, with the code each made."""
    return {
        event.target_id: event.code
        for event in events
        if isinstance(event, SavingThrowRolledEvent) and (category is None or event.category == category)
    }


def on_squares(session, squares) -> set[str]:
    """The ids of the living creatures on `squares`."""
    covered = set(squares)
    return {
        combatant_id
        for combatant_id, place in session.battle.grid.positions.items()
        if place.square in covered and not has_condition(session.combatant(combatant_id), Condition.DEAD)
    }


def monsters_turn(session, *declarations: TacticalDeclaration) -> list:
    """Open a round, end the members' turns, and return every event of the round."""
    return [*open_round(session, *declarations), *finish_round(session)]


def breath_session(ruleset, template: str, *, field=HALL, count: int = 1, seed: int = 5):
    session = magic_session(ruleset, template=template, count=count, field=field, hold=False, seed=seed)
    toughen(session)
    return session


# ---------------------------------------------------------------------- breath


class TestBreathShapes:
    """Each breath shape catches the creatures on its squares, placed by the kernel's `area_squares`."""

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_cone_starts_at_the_breather_and_catches_the_squares_toward_its_aim(self, ruleset):
        session = breath_session(ruleset, "white_dragon")
        dragon = monster_ids(session)[0]
        stand(session, dragon, (12, 1))
        # The fighter and the thief stand to the west, and the cleric and the magic-user behind the dragon.
        put(session, fighter=(6, 1), thief=(6, 2), cleric=(17, 3), magic_user=(16, 1))
        params = session.combatant(dragon).template.ability("breath_weapon").params
        covered = set(area_squares(HALL, "cone", dict(params), (12, 1), (6, 1))) - {(12, 1)}

        caught = set(saves(monsters_turn(session), "breath"))

        assert caught == on_squares(session, covered) - {dragon}
        assert {FIGHTER, THIEF} <= caught and MAGIC_USER not in caught

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_line_runs_from_the_breather_through_its_aim(self, ruleset):
        session = breath_session(ruleset, "black_dragon")
        dragon = monster_ids(session)[0]
        stand(session, dragon, (14, 1))
        put(session, fighter=(8, 1), thief=(6, 1), cleric=(8, 3), magic_user=(20, 3))

        caught = set(saves(monsters_turn(session), "breath"))

        assert caught == {FIGHTER, THIEF}

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_cloud_spreads_from_the_breather_toward_its_aim(self, ruleset):
        session = breath_session(ruleset, "green_dragon")
        dragon = monster_ids(session)[0]
        stand(session, dragon, (14, 1))
        put(session, fighter=(10, 1), thief=(9, 3), cleric=(30, 1), magic_user=(2, 0))
        params = session.combatant(dragon).template.ability("breath_weapon").params
        covered = set(area_squares(HALL, "cloud", dict(params), (14, 1), (10, 1))) - {(14, 1)}

        caught = set(saves(monsters_turn(session), "breath"))

        assert caught == on_squares(session, covered) - {dragon}
        assert {FIGHTER, THIEF} <= caught and not {CLERIC, MAGIC_USER} & caught

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_the_sea_dragons_spittle_lands_at_a_square_within_its_range(self, ruleset):
        session = breath_session(ruleset, "sea_dragon")
        dragon = monster_ids(session)[0]
        stand(session, dragon, (25, 1))
        # The fighter is 115' away, past the spittle's 100'. The thief and the cleric stand together within it.
        put(session, fighter=(2, 1), thief=(10, 1), cleric=(11, 1), magic_user=(14, 3))
        covered = set(area_squares(HALL, "cloud", {"diameter_feet": 20}, (10, 1)))

        events = monsters_turn(session)

        caught = set(saves(events, "breath"))
        assert caught == on_squares(session, covered) == {THIEF, CLERIC}
        for member_id, code in saves(events, "breath").items():
            # Save versus breath or die.
            assert has_condition(session.member(member_id), Condition.DEAD) == (code == "combat.save.failed")

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_wall_shields_the_creatures_behind_it(self, ruleset):
        walled = Battlefield(width=40, height=4, exits=("0,1:west",), walls=("8,2:north", "8,3:west"))
        session = breath_session(ruleset, "white_dragon", field=walled)
        dragon = monster_ids(session)[0]
        stand(session, dragon, (12, 1))
        put(session, fighter=(6, 1), thief=(6, 0), cleric=(7, 3), magic_user=(20, 0))
        params = session.combatant(dragon).template.ability("breath_weapon").params
        covered = set(area_squares(walled, "cone", dict(params), (12, 1), (6, 1)))
        assert (7, 3) not in covered  # precondition: the wall's corner shields the cleric's square

        caught = set(saves(monsters_turn(session), "breath"))

        assert caught == on_squares(session, covered - {(12, 1)}) - {dragon}
        assert CLERIC not in caught and FIGHTER in caught


class TestBreathAim:
    def test_the_aim_catches_the_most_enemies_and_takes_no_draw(self):
        session = breath_session(PHASES, "white_dragon")
        dragon = monster_ids(session)[0]
        stand(session, dragon, (12, 1))
        # The fighter stands alone to the east. The others stand together to the west.
        put(session, fighter=(18, 1), thief=(6, 1), cleric=(6, 2), magic_user=(6, 0))
        monster = session.combatant(dragon)
        params = monster.template.ability("breath_weapon").params
        before = stream_state(session, MONSTER_ACTION_STREAM)

        aim = _tactical_monsters._breath_aim(session, session.battle.grid, monster, params)

        assert aim == (6, 1)
        assert stream_state(session, MONSTER_ACTION_STREAM) == before

    def test_a_tie_goes_to_the_member_first_in_marching_order(self):
        session = breath_session(PHASES, "black_dragon")
        dragon = monster_ids(session)[0]
        stand(session, dragon, (12, 1))
        # Each member stands alone on a line of their own from the dragon.
        put(session, fighter=(18, 3), thief=(6, 1), cleric=(12, 3), magic_user=(16, 0))
        monster = session.combatant(dragon)
        params = monster.template.ability("breath_weapon").params

        aim = _tactical_monsters._breath_aim(session, session.battle.grid, monster, params)

        assert aim == (18, 3)

    def test_a_tie_in_enemies_goes_to_the_aim_that_catches_fewer_allies(self):
        ruleset = PHASES.model_copy(update={"aoe_friendly_fire": True})
        session = breath_session(ruleset, "black_dragon", count=2)
        breather, ally = monster_ids(session)
        stand(session, breather, (12, 1))
        stand(session, ally, (16, 1))
        put(session, fighter=(18, 1), thief=(6, 1), cleric=(6, 3), magic_user=(30, 3))
        monster = session.combatant(breather)
        params = monster.template.ability("breath_weapon").params

        aim = _tactical_monsters._breath_aim(session, session.battle.grid, monster, params)

        # The line east catches the fighter and the other dragon, and the line west the thief alone.
        assert aim == (6, 1)


class TestWhenAMonsterBreathes:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_dragon_with_its_breaths_spent_today_doesnt_breathe(self, ruleset):
        session = breath_session(ruleset, "white_dragon")
        dragon = session.combatant(monster_ids(session)[0])
        stand(session, dragon.id, (12, 1))
        put(session, fighter=(6, 1), thief=(6, 2), cleric=(6, 0), magic_user=(6, 3))
        dragon.breath_uses_today, dragon.breath_day = 3, session.clock.days

        assert saves(monsters_turn(session), "breath") == {}
        assert dragon.breath_uses_today == 3

    def test_a_dragon_breathes_again_on_a_later_day(self):
        session = breath_session(PHASES, "white_dragon")
        dragon = session.combatant(monster_ids(session)[0])
        stand(session, dragon.id, (12, 1))
        put(session, fighter=(6, 1), thief=(6, 2), cleric=(6, 0), magic_user=(6, 3))
        dragon.breath_uses_today, dragon.breath_day = 3, session.clock.days
        session.clock.rounds += ROUNDS_PER_DAY

        assert saves(monsters_turn(session), "breath")
        assert dragon.breath_uses_today == 1

    def test_a_dragon_that_has_breathed_breathes_on_an_even_draw(self):
        """The abstract battle's rule: after the first breath of the day, an even chance while breaths remain."""
        breathed = set()
        for seed in range(12):
            session = breath_session(PHASES, "white_dragon", seed=seed)
            dragon = session.combatant(monster_ids(session)[0])
            stand(session, dragon.id, (12, 1))
            put(session, fighter=(6, 1), thief=(6, 2), cleric=(6, 0), magic_user=(6, 3))
            dragon.breath_uses_today, dragon.breath_day = 1, session.clock.days
            did = bool(saves(monsters_turn(session), "breath"))
            assert dragon.breath_uses_today == (2 if did else 1)
            breathed.add(did)
        assert breathed == {True, False}

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_breath_that_would_catch_no_enemy_isnt_used_and_draws_nothing(self, ruleset):
        walled = Battlefield(width=40, height=4, exits=("0,1:west",), walls=tuple(f"10,{y}:west" for y in range(4)))
        session = breath_session(ruleset, "white_dragon", field=walled)
        dragon = session.combatant(monster_ids(session)[0])
        stand(session, dragon.id, (14, 1))
        open_round(session)
        before = stream_state(session, MONSTER_ACTION_STREAM)

        events = finish_round(session)

        assert saves(events, "breath") == {} and dragon.breath_uses_today == 0
        assert stream_state(session, MONSTER_ACTION_STREAM) == before

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_breather_holds_its_ground_and_doesnt_strike(self, ruleset):
        session = breath_session(ruleset, "white_dragon")
        dragon = monster_ids(session)[0]
        stand(session, dragon, (7, 1))
        put(session, fighter=(6, 1), thief=(2, 2), cleric=(2, 0), magic_user=(2, 3))

        events = monsters_turn(session)

        assert saves(events, "breath")
        assert where(session, dragon) == (7, 1)
        assert not [event for event in events if isinstance(event, AttackRolledEvent)]


class TestTheHellhound:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_its_breath_takes_one_member_in_its_line_of_sight(self, ruleset):
        walled = Battlefield(width=40, height=4, exits=("0,1:west",), walls=tuple(f"{x},2:north" for x in range(40)))
        targets = set()
        for seed in range(40):
            session = breath_session(ruleset, "hellhound_3", field=walled, seed=seed)
            hound = monster_ids(session)[0]
            stand(session, hound, (12, 0))
            # A wall runs the hall's length between the hound's rows and the cleric's and the magic-user's.
            put(session, fighter=(4, 0), thief=(4, 1), cleric=(6, 3), magic_user=(7, 3))
            breathed = saves(monsters_turn(session), "breath")
            assert len(breathed) <= 1
            targets |= set(breathed)
        assert targets and targets <= {FIGHTER, THIEF}


class TestBreathFriendlyFire:
    @pytest.mark.parametrize("friendly", [True, False])
    def test_aoe_friendly_fire_decides_whether_the_breathers_side_is_caught(self, friendly):
        ruleset = PHASES.model_copy(update={"aoe_friendly_fire": friendly})
        session = breath_session(ruleset, "white_dragon", count=2)
        breather, ally = monster_ids(session)
        stand(session, breather, (12, 1))
        stand(session, ally, (7, 1))  # next to the fighter, so it stands and fights
        session.combatant(ally).breath_uses_today, session.combatant(ally).breath_day = 3, session.clock.days
        # Every aim lies on the dragons' row, so the cone takes the same squares, the other dragon's among them.
        put(session, fighter=(6, 1), thief=(5, 1), cleric=(4, 1), magic_user=(3, 1))

        events = monsters_turn(session)

        # A white dragon is "Unharmed by their own breath weapon or lesser versions thereof", so the other dragon's
        # share of the breath is absorbed.
        reached = set(saves(events, "breath")) | {getattr(event, "target_id", None) for event in events}
        assert FIGHTER in reached
        assert (ally in reached) == friendly
        assert breather not in reached


class TestBreathAndTheUnseen:
    def test_a_breath_that_catches_an_unseen_ally_tells_the_players_nothing_of_it(self):
        ruleset = PHASES.model_copy(update={"aoe_friendly_fire": True})
        session = breath_session(ruleset, "white_dragon", count=2)
        breather, ally = monster_ids(session)
        stand(session, breather, (12, 1))
        stand(session, ally, (7, 1))  # next to the fighter, so it stands and fights
        afflict(session.combatant(ally), Condition.INVISIBLE)
        session.combatant(ally).breath_uses_today, session.combatant(ally).breath_day = 3, session.clock.days
        put(session, fighter=(6, 1), thief=(5, 1), cleric=(4, 1), magic_user=(3, 1))

        events = monsters_turn(session)

        about_ally = [event for event in events if getattr(event, "target_id", None) == ally]
        assert about_ally and all(event.visibility is Visibility.REFEREE for event in about_ally)


# ---------------------------------------------------------------------- gaze


def gaze_session(ruleset=PHASES, template: str = "basilisk", *, field=ROOM, seed: int = 5):
    session = magic_session(ruleset, template=template, count=1, field=field, hold=False, seed=seed)
    toughen(session)
    stand(session, monster_ids(session)[0], (3, 1))
    put(session, fighter=(2, 0), thief=(2, 1), cleric=(2, 2), magic_user=(5, 3))
    return session


def gaze_saves(session, *declarations: TacticalDeclaration) -> dict[str, str]:
    """Open a round with the monsters held, and return the saves of the gazer's turn-start gaze."""
    session.battle.monsters_hold_rounds = 1
    open_round(session, *declarations)
    grid = session.battle.grid
    return saves(_tactical_monsters._gaze_turn(session, grid, monster_ids(session)[0]))


class TestTheGaze:
    @pytest.mark.parametrize("template", ["basilisk", "medusa"])
    def test_it_reaches_the_members_next_to_the_gazer(self, template):
        session = gaze_session(template=template)
        assert set(gaze_saves(session)) == {FIGHTER, THIEF, CLERIC}

    def test_a_member_averting_their_eyes_isnt_reached(self):
        session = gaze_session()
        averted = TacticalDeclaration(character_id=THIEF, gaze_defense="avert_eyes")
        assert set(gaze_saves(session, averted)) == {FIGHTER, CLERIC}
        assert has_condition(session.member(THIEF), Condition.AVERTED_EYES)

    def test_a_member_fighting_by_a_mirror_isnt_reached(self):
        session = gaze_session()
        assert session.execute(GrantItem(character_id=CLERIC, item_id="mirror")).accepted
        mirrored = TacticalDeclaration(character_id=CLERIC, gaze_defense="mirror")
        assert set(gaze_saves(session, mirrored)) == {FIGHTER, THIEF}

    def test_a_mirror_declaration_without_a_mirror_is_refused(self):
        session = gaze_session()
        refused = refused_without_change(
            session,
            DeclareTacticalRound(declarations=(TacticalDeclaration(character_id=CLERIC, gaze_defense="mirror"),)),
            "battle.declaration.no_mirror",
        )
        assert refused.params == {"character": CLERIC}

    def test_a_wall_between_keeps_the_gaze_off(self):
        walled = Battlefield(width=12, height=4, exits=("0,1:west",), walls=("3,1:west",))
        session = gaze_session(field=walled)
        put(session, magic_user=(4, 1))
        # The wall stands between the gazer and the thief, and the diagonals to the fighter and the cleric cut its
        # ends. The magic-user stands on the far side, next to the gazer.
        assert set(gaze_saves(session)) == {MAGIC_USER}

    def test_the_averted_eyes_end_with_the_round(self):
        session = gaze_session()
        averted = TacticalDeclaration(character_id=THIEF, gaze_defense="avert_eyes")
        gaze_saves(session, averted)
        finish_round(session)
        assert not has_condition(session.member(THIEF), Condition.AVERTED_EYES)

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_the_gaze_comes_at_the_start_of_the_gazers_turn(self, ruleset):
        session = gaze_session(ruleset)
        events = monsters_turn(session, TacticalDeclaration(character_id=THIEF, gaze_defense="avert_eyes"))
        basilisk = monster_ids(session)[0]
        start = next(
            index
            for index, event in enumerate(events)
            if event.code == "tactical.turn.started" and getattr(event, "combatant_id", None) == basilisk
        )
        gazed = []
        for event in events[start + 1 :]:
            if not isinstance(event, SavingThrowRolledEvent):
                break
            gazed.append(event.target_id)
        assert set(gazed) == {FIGHTER, CLERIC}

    @pytest.mark.parametrize(("defense", "penalty"), [("avert_eyes", -4), ("mirror", -1)])
    def test_a_guard_against_the_gaze_costs_its_penalty_on_the_members_attacks(self, defense, penalty):
        modifiers = {}
        for guard in (None, defense):
            session = gaze_session()
            assert session.execute(GrantItem(character_id=FIGHTER, item_id="mirror")).accepted
            session.battle.monsters_hold_rounds = 1
            open_round(session, TacticalDeclaration(character_id=FIGHTER, gaze_defense=guard))
            until_acting(session, FIGHTER)
            result = act(session, FIGHTER, "attack", targets=(monster_ids(session)[0],))
            (rolled,) = [event for event in result.events if isinstance(event, AttackRolledEvent)]
            modifiers[guard] = rolled.modifier
        assert modifiers[defense] - modifiers[None] == penalty

    def test_a_fleeing_gazer_doesnt_gaze(self):
        session = gaze_session()
        session.encounter.groups[0].fleeing = True
        assert gaze_saves(session) == {}


# ---------------------------------------------------------------------- curses


class TestTheCurse:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_five_sprites_curse_one_member_in_sight_and_strike_no_blow(self, ruleset):
        session = magic_session(ruleset, template="sprite", count=6, hold=False)
        toughen(session)
        for index, sprite in enumerate(monster_ids(session)):
            stand(session, sprite, (6 + index % 3, index // 3))

        events = monsters_turn(session)

        cursed = saves(events, "spells")
        assert len(cursed) == 1 and set(cursed) <= set(MEMBERS)
        assert not [event for event in events if isinstance(event, AttackRolledEvent)]

    def test_four_sprites_cant_curse_and_draw_nothing_for_it(self):
        session = magic_session(PHASES, template="sprite", count=4, hold=False)
        toughen(session)
        for index, sprite in enumerate(monster_ids(session)):
            stand(session, sprite, (6 + index, 0))

        events = monsters_turn(session)

        assert saves(events, "spells") == {}
        assert not [event for event in events if isinstance(event, AttackRolledEvent)]


# ---------------------------------------------------------------------- NPC adventurers


def npc_session(ruleset=PHASES, *, seed: int = 31, field=HALL, arms: dict[str, str] | None = None):
    """A tactical battle against five NPC adventurers 50' off on `field`, the members tough enough to live through it.

    At seed 31 the band is a cleric (`npc-0001`), a fighter (`npc-0002`), a halfling with a sling (`npc-0003`), a thief
    (`npc-0004`), and a magic-user (`npc-0005`). The magic-user is raised to 5th level and holds one *fire ball*. The
    fighter wields a sword, and each member in `arms` wields the weapon it names as well.
    """
    session = GameSession_new(ruleset, seed)
    for member_id, item_id in {FIGHTER: "sword", **(arms or {})}.items():
        assert session.execute(GrantItem(character_id=member_id, item_id=item_id)).accepted
        assert session.execute(EquipItem(character_id=member_id, item_id=item_id)).accepted
    party, _, _ = _treasure._field_npc_party(session, "basic", 5)
    label = encounter_module._group_labels(session, party.members)[0]
    encounter_module.start_encounter(
        session,
        groups=[(label, party.members)],
        kind="spawned",
        distance_feet=40,
        monsters_roll_surprise=False,
        party_aware=True,
        pinned_stance=ReactionResult.HOSTILE,
    )
    result = session.execute(SetBattlefield(battlefield=field, party_anchor=(2, 1), monster_anchor=(12, 1)))
    assert result.accepted, result.rejections
    assert session.execute(EngageBattle()).accepted
    assert session.mode is SessionMode.TACTICAL
    assert [session.combatant(npc).class_id for npc in monster_ids(session)] == [
        "cleric",
        "fighter",
        "halfling",
        "thief",
        "magic_user",
    ]
    toughen(session)
    caster = session.combatant(NPC_MAGIC_USER)
    caster.level = 5
    caster.memorized_spells = (MemorizedSpell(spell_id="fire_ball"),)
    put(session, fighter=(2, 0), thief=(2, 1), cleric=(2, 2), magic_user=(2, 3))
    return session


NPC_CLERIC, NPC_FIGHTER, NPC_ARCHER, NPC_THIEF, NPC_MAGIC_USER = (f"npc-000{number}" for number in range(1, 6))


class TestAnNpcCaster:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_it_declares_before_initiative_and_casts_its_area_by_geometry(self, ruleset):
        session = npc_session(ruleset)
        stand(session, NPC_MAGIC_USER, (14, 1))

        opened = open_round(session)

        codes = [event.code for event in opened]
        declared = [event for event in opened if isinstance(event, SpellDeclaredEvent)]
        assert [(event.caster_id, event.spell_id) for event in declared] == [(NPC_MAGIC_USER, "fire_ball")]
        assert codes.index("battle.spell.declared") < codes.index("combat.initiative.rolled")
        cast = session.battle.grid.round.npc_casts[NPC_MAGIC_USER]
        assert cast.aim in {where(session, member) for member in MEMBERS}
        covered = set(area_squares(HALL, "sphere", {"radius_feet": 20}, cast.aim))

        events = finish_round(session)

        assert any(isinstance(event, SpellCastEvent) and event.caster_id == NPC_MAGIC_USER for event in events)
        caught = {event.target_id for event in events if isinstance(event, DamageDealtEvent)} & set(MEMBERS)
        assert caught == on_squares(session, covered) & set(MEMBERS)
        assert where(session, NPC_MAGIC_USER) == (14, 1)
        assert not any(copy.spell_id == "fire_ball" for copy in session.combatant(NPC_MAGIC_USER).memorized_spells)

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_hit_before_its_turn_disrupts_its_spell(self, ruleset):
        session = npc_session(ruleset)
        caster = session.combatant(NPC_MAGIC_USER)
        caster.max_hp = caster.current_hp = 500
        stand(session, NPC_MAGIC_USER, (3, 0))
        for _ in range(40):
            # Each round the magic-user holds a fresh fire ball, and the fighter next to him swings when his turn
            # comes before the magic-user's.
            caster.memorized_spells = (MemorizedSpell(spell_id="fire_ball"),)
            open_round(session)
            if NPC_MAGIC_USER not in session.battle.grid.round.npc_casts:
                finish_round(session)
                continue
            round_ = session.battle.grid.round
            while FIGHTER not in session.view(Visibility.PLAYER).encounter.tactical.acting:
                if session.battle.grid.round is None or NPC_MAGIC_USER in round_.finished:
                    break
                assert session.execute(EndTacticalTurn()).accepted
            if session.battle.grid.round is None or NPC_MAGIC_USER in round_.finished:
                finish_round(session)
                continue
            result = act(session, FIGHTER, "attack", targets=(NPC_MAGIC_USER,), weapon_id="sword")
            assert result.accepted, result.rejections
            if any(
                event.code == "combat.attack.hit" and event.attacker_id == FIGHTER
                for event in result.events
                if isinstance(event, AttackRolledEvent)
            ):
                break
            finish_round(session)
        else:
            pytest.fail("the fighter never hit the magic-user before the cast")
        disrupted = [event for event in result.events if isinstance(event, SpellDisruptedEvent)]
        assert [event.caster_id for event in disrupted] == [NPC_MAGIC_USER]
        assert session.view(Visibility.PLAYER).encounter.tactical.disrupted == (NPC_MAGIC_USER,)
        assert not any(copy.spell_id == "fire_ball" for copy in caster.memorized_spells)
        events = finish_round(session)
        assert not any(isinstance(event, SpellCastEvent) for event in events)

    def test_an_unseen_npcs_declaration_goes_to_the_referee_alone(self):
        session = npc_session()
        stand(session, NPC_MAGIC_USER, (14, 1))
        afflict(session.combatant(NPC_MAGIC_USER), Condition.INVISIBLE)

        opened = open_round(session)

        (declared,) = [event for event in opened if isinstance(event, SpellDeclaredEvent)]
        assert declared.visibility is Visibility.REFEREE

    def test_a_band_the_party_surprised_declares_nothing(self):
        session = npc_session()
        session.battle.monsters_hold_rounds = 1
        opened = open_round(session)
        assert not [event for event in opened if isinstance(event, SpellDeclaredEvent)]
        assert session.battle.grid.round.npc_casts == {}

    def test_a_registered_action_policy_is_ignored_on_the_grid(self):
        played = []
        for policy in (None, object()):
            session = npc_session()
            if policy is not None:
                session.action_policies[session.encounter.groups[0].id] = policy
            played.append([event.model_dump() for event in monsters_turn(session)])
        assert played[0] == played[1]


class TestNpcArchersAndThieves:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_an_archer_with_no_enemy_next_to_it_shoots_and_stays_put(self, ruleset):
        session = npc_session(ruleset)
        session.combatant(NPC_MAGIC_USER).memorized_spells = ()
        stand(session, NPC_ARCHER, (9, 0))

        events = monsters_turn(session)

        shots = [event for event in events if isinstance(event, AttackRolledEvent) and event.attacker_id == NPC_ARCHER]
        assert shots and all(event.defender_id in MEMBERS for event in shots)
        assert where(session, NPC_ARCHER) == (9, 0)

    def test_an_archer_out_of_its_slings_range_closes_instead(self):
        session = npc_session(field=Battlefield(width=40, height=4, exits=("0,1:west",)))
        session.combatant(NPC_MAGIC_USER).memorized_spells = ()
        stand(session, NPC_ARCHER, (35, 0))  # 165' off, past the sling's 160'

        events = monsters_turn(session)

        assert not [e for e in events if isinstance(e, AttackRolledEvent) and e.attacker_id == NPC_ARCHER]
        assert where(session, NPC_ARCHER) != (35, 0)

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_thief_back_stabs_a_member_another_fighter_engages(self, ruleset):
        session = npc_session(ruleset)
        session.combatant(NPC_MAGIC_USER).memorized_spells = ()
        put(session, fighter=(5, 1))
        stand(session, NPC_FIGHTER, (6, 1))  # in front of the fighter, who faces east
        stand(session, NPC_THIEF, (4, 1))  # behind him
        session.battle.grid.struck_at = {FIGHTER: [NPC_FIGHTER]}

        events = monsters_turn(session)

        stabs = [e for e in events if isinstance(e, AttackRolledEvent) and e.attacker_id == NPC_THIEF]
        assert stabs and stabs[0].back_stab


class TestNpcPotions:
    def test_a_badly_hurt_npc_drinks_its_healing_potion(self):
        session = npc_session()
        session.combatant(NPC_MAGIC_USER).memorized_spells = ()
        fighter = session.combatant(NPC_FIGHTER)
        fighter.inventory.items.append(
            MagicItemInstance(instance_id="magic-item-9101", template_id="potion_of_healing", identified=True)
        )
        fighter.current_hp = 1

        monsters_turn(session)

        assert fighter.inventory.magic_item("magic-item-9101") is None
        assert fighter.current_hp > 1


# ---------------------------------------------------------------------- bodies (#731)


def troll_session(ruleset=PHASES):
    """Two trolls, one next to the fighter and one far off, with the monsters held. The fighter wields a burning
    torch as well as his sword."""
    session = magic_session(ruleset, template="troll", count=2, field=HALL, hold=True)
    near, far = monster_ids(session)
    stand(session, near, (3, 0))
    stand(session, far, (30, 3))
    return session


def fell(session, monster_id: str) -> None:
    """Strike the monster with the fighter's sword, round after round, until it falls."""
    for _ in range(30):
        if has_condition(session.combatant(monster_id), Condition.DEAD):
            return
        session.combatant(monster_id).current_hp = 1
        session.battle.monsters_hold_rounds = 1
        if session.battle.grid.round is None:
            open_round(session)
        until_acting(session, FIGHTER)
        assert act(session, FIGHTER, "attack", targets=(monster_id,), weapon_id="sword").accepted
        finish_round(session)
    raise AssertionError("the troll never fell")


class TestBodies:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_fallen_troll_can_be_burned_where_it_lies(self, ruleset):
        session = troll_session(ruleset)
        near, _ = monster_ids(session)
        fell(session, near)
        assert where(session, near) == (3, 0)
        bodies = session.view(Visibility.PLAYER).encounter.tactical.bodies
        assert [(body.id, body.square) for body in bodies] == [(near, (3, 0))]
        session.battle.monsters_hold_rounds = 1
        open_round(session)
        until_acting(session, FIGHTER)

        result = act(session, FIGHTER, "attack", targets=(near,), weapon_id="torch")

        assert result.accepted, result.rejections
        assert any(isinstance(event, FallenStruckEvent) for event in result.events)
        assert not any(isinstance(event, AttackRolledEvent) for event in result.events)
        (hit,) = [event for event in result.events if isinstance(event, DamageDealtEvent)]
        assert hit.keys == ("fire",) and hit.non_regenerable

    def test_a_body_doesnt_block_movement_or_sight(self):
        session = troll_session()
        near, _ = monster_ids(session)
        fell(session, near)
        session.battle.monsters_hold_rounds = 1
        open_round(session)
        until_acting(session, FIGHTER)
        result = session.execute(MoveCombatant(character_id=FIGHTER, path=((2, 0), (3, 0), (4, 0))))
        assert result.accepted, result.rejections

    def test_a_body_out_of_reach_is_refused(self):
        session = troll_session()
        near, _ = monster_ids(session)
        fell(session, near)
        session.battle.monsters_hold_rounds = 1
        open_round(session)
        put(session, thief=(6, 3))
        until_acting(session, THIEF)
        rejection = refused_without_change(
            session,
            TakeTacticalAction(action=TacticalAction(character_id=THIEF, action="attack", targets=(near,))),
            "tactical.action.not_adjacent",
        )
        assert rejection.params == {"character": THIEF, "target": near}

    def test_a_body_beyond_a_wall_is_listed_and_a_blow_from_afar_is_not_adjacent(self):
        walled = Battlefield(width=40, height=4, exits=("0,1:west",), walls=tuple(f"10,{y}:west" for y in range(4)))
        session = magic_session(PHASES, template="troll", count=2, field=walled, hold=True)
        near, far = monster_ids(session)
        stand(session, near, (3, 0))
        stand(session, far, (30, 3))
        afflict(session.combatant(far), Condition.DEAD)
        assert far in {body.id for body in session.view(Visibility.PLAYER).encounter.tactical.bodies}
        open_round(session)
        until_acting(session, FIGHTER)
        refused_without_change(
            session,
            TakeTacticalAction(action=TacticalAction(character_id=FIGHTER, action="attack", targets=(far,))),
            "tactical.action.not_adjacent",
        )
        refused_without_change(
            session,
            TakeTacticalAction(action=TacticalAction(character_id=FIGHTER, action="attack", targets=("monster-9999",))),
            "tactical.target.unknown",
        )

    def test_a_body_on_a_blocked_square_is_refused_on_load(self):
        session = troll_session()
        near, _ = monster_ids(session)
        fell(session, near)
        document = json.loads(json.dumps(save_game(session)))
        grid = document["payload"]["run"]["battle"]["grid"]
        grid["battlefield"]["blocked"] = [[3, 0]]
        with pytest.raises(ContentValidationError, match="blocked"):
            load_game(document)


# ---------------------------------------------------------------------- invisible attackers (#730)


def invisible(session, monster_id: str) -> None:
    """Make the monster invisible with an effect, as a spell or a potion would."""
    session.ledger.attach(
        EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE),
        monster_id,
        clock=session.clock,
        allocator=session.allocator,
        registry=session.registry(),
    )


class TestAnInvisibleAttacker:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_monster_that_attacks_on_the_grid_becomes_visible(self, ruleset):
        session = magic_session(ruleset, template="goblin", count=1, hold=False)
        toughen(session)
        goblin = monster_ids(session)[0]
        stand(session, goblin, (3, 0))
        invisible(session, goblin)
        assert goblin not in {c.id for c in session.view(Visibility.PLAYER).encounter.tactical.combatants}

        events = monsters_turn(session)

        assert any(isinstance(event, AttackRolledEvent) and event.attacker_id == goblin for event in events)
        assert not has_condition(session.combatant(goblin), Condition.INVISIBLE)
        assert goblin in {c.id for c in session.view(Visibility.PLAYER).encounter.tactical.combatants}

    def test_a_monster_that_attacks_in_an_abstract_battle_becomes_visible(self):
        from osrlib.crawl.commands import ResolveBattleRound
        from test_battle import battle_session, hold_all

        session = battle_session(distance=5, count=1)
        goblin = session.encounter.groups[0].monster_ids[0]
        invisible(session, goblin)
        for _ in range(10):
            result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
            assert result.accepted, result.rejections
            if any(isinstance(event, AttackRolledEvent) and event.attacker_id == goblin for event in result.events):
                break
        else:
            pytest.fail("the goblin never attacked")
        assert not has_condition(session.combatant(goblin), Condition.INVISIBLE)


# ---------------------------------------------------------------------- the inventory of abilities


def _gained(condition: str):
    return lambda events, session: any(
        getattr(event, "condition", None) == condition and getattr(event, "target_id", None) in MEMBERS
        for event in events
    )


def _saved(category: str):
    return lambda events, session: (
        category
        in {
            event.category
            for event in events
            if isinstance(event, SavingThrowRolledEvent) and event.target_id in MEMBERS
        }
    )


HIT_EFFECTS = {
    "ghoul": _gained("paralysed"),
    "wight": lambda events, session: any(event.code == "combat.drain.drained" for event in events),
    "killer_bee": _saved("death"),
    "mummy": _gained("diseased"),
    "spitting_cobra": _gained("blind"),
    "cockatrice": _gained("petrified"),
}
"""Each monster with a hit effect, and how a round's events show the effect landed on a member."""


class TestTheInventory:
    """Each ability an abstract battle resolves for a monster works on the grid through the shared resolvers."""

    @pytest.mark.parametrize("template", sorted(HIT_EFFECTS))
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_hit_effect_lands_through_the_abstract_battles_resolver(self, ruleset, template):
        session = magic_session(ruleset, template=template, count=1, hold=False)
        toughen(session)
        for member in session.party.members:
            member.level = 3
        stand(session, monster_ids(session)[0], (3, 1))
        for _ in range(20):
            events = monsters_turn(session)
            if HIT_EFFECTS[template](events, session):
                return
        pytest.fail(f"the {template}'s hit effect never landed")

    def test_the_cyclops_takes_its_attack_penalty(self):
        session = magic_session(PHASES, template="cyclops", count=1, hold=False)
        toughen(session)
        stand(session, monster_ids(session)[0], (3, 1))
        rolled = []
        for _ in range(3):
            rolled.extend(event for event in monsters_turn(session) if isinstance(event, AttackRolledEvent))
        assert rolled and {event.modifier for event in rolled} == {-2}

    def test_a_goblin_in_daylight_takes_the_sun_penalty(self):
        from test_tactical_battle import at, corridor_session

        modifiers = {}
        for daylight in (True, False):
            if daylight:
                session = corridor_session("goblin")
                stand(session, monster_ids(session)[0], at(session, 0, 0))
                put(session, fighter=at(session, 1, 0))
            else:
                session = magic_session(PHASES, template="goblin", count=1, hold=True)
                stand(session, monster_ids(session)[0], (3, 0))
            toughen(session)
            session.battle.monsters_hold_rounds = 0
            rolled = []
            for _ in range(4):
                rolled.extend(event for event in monsters_turn(session) if isinstance(event, AttackRolledEvent))
            modifiers[daylight] = {event.modifier for event in rolled if event.attacker_id.startswith("monster-")}
        assert modifiers == {True: {-1}, False: {0}}

    def test_a_wight_takes_no_harm_from_a_plain_sword(self):
        session = magic_session(PHASES, template="wight", count=1, hold=True)
        wight = monster_ids(session)[0]
        stand(session, wight, (3, 0))
        for _ in range(20):
            session.battle.monsters_hold_rounds = 1
            open_round(session)
            until_acting(session, FIGHTER)
            result = act(session, FIGHTER, "attack", targets=(wight,), weapon_id="sword")
            assert result.accepted, result.rejections
            finish_round(session)
            if any(event.code == "combat.damage.absorbed" for event in result.events):
                break
        else:
            pytest.fail("the fighter never hit the wight")
        assert not any(isinstance(event, DamageDealtEvent) for event in result.events)

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_troll_regenerates_as_the_grids_rounds_pass(self, ruleset):
        session = magic_session(ruleset, template="troll", count=1, field=HALL, hold=False)
        troll = session.combatant(monster_ids(session)[0])
        stand(session, troll.id, (30, 3))
        troll.current_hp = troll.max_hp - 10
        for _ in range(4):
            session.battle.monsters_hold_rounds = 1
            monsters_turn(session)
        assert troll.current_hp > troll.max_hp - 10

    def test_a_giant_throws_its_boulder_from_where_it_stands(self):
        session = magic_session(PHASES, template="stone_giant", count=1, field=HALL, hold=False)
        toughen(session)
        giant = monster_ids(session)[0]
        stand(session, giant, (14, 1))
        events = monsters_turn(session)
        thrown = [event for event in events if isinstance(event, AttackRolledEvent) and event.attacker_id == giant]
        assert thrown and where(session, giant) == (14, 1)

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_zombie_always_acts_last(self, ruleset):
        session = magic_session(ruleset, template="zombie", count=2, hold=False)
        toughen(session)
        open_round(session)
        order = session.battle.grid.round.order
        assert set(order[-2:]) == set(monster_ids(session))

    def test_a_vampire_in_daylight_saves_against_the_sun_as_the_grids_round_ends(self):
        from test_tactical_battle import corridor_session

        session = corridor_session("vampire_7")
        toughen(session)
        events = monsters_turn(session)
        assert "death" in {
            event.category
            for event in events
            if isinstance(event, SavingThrowRolledEvent) and event.target_id == monster_ids(session)[0]
        }

    def test_a_gazer_gains_its_bonus_against_a_member_averting_their_eyes(self):
        modifiers = {}
        for guard in (None, "avert_eyes"):
            session = gaze_session()
            put(session, fighter=(2, 0), thief=(9, 3), cleric=(10, 3), magic_user=(11, 3))
            rolled = []
            for _ in range(6):
                events = monsters_turn(session, TacticalDeclaration(character_id=FIGHTER, gaze_defense=guard))
                rolled.extend(e for e in events if isinstance(e, AttackRolledEvent) and e.defender_id == FIGHTER)
                if rolled:
                    break
            modifiers[guard] = {event.modifier for event in rolled}
        assert modifiers == {None: {0}, "avert_eyes": {2}}

    def test_burning_oil_does_nothing_to_a_monster_that_uses_fire(self):
        session = magic_session(PHASES, template="chimera", count=1, field=HALL, hold=True)
        chimera = monster_ids(session)[0]
        stand(session, chimera, (5, 1))  # within the torch's light, and not next to the thief
        assert session.execute(GrantItem(character_id=THIEF, item_id="oil_flask", quantity=10)).accepted
        for _ in range(20):
            session.battle.monsters_hold_rounds = 1
            open_round(session)
            until_acting(session, THIEF)
            result = act(session, THIEF, "use_item", item_id="oil_flask", targets=(chimera,))
            assert result.accepted, result.rejections
            finish_round(session)
            if any(event.code == "combat.damage.absorbed" for event in result.events):
                break
        else:
            pytest.fail("no flask landed")
        assert not any(isinstance(event, DamageDealtEvent) for event in result.events)

    def test_a_flammable_monster_saves_at_2_against_fire(self):
        session = magic_session(PHASES, template="wood_golem", count=1, field=HALL, hold=True)
        golem = monster_ids(session)[0]
        stand(session, golem, (12, 1))
        open_round(session, TacticalDeclaration(character_id=MAGIC_USER, spell_id="fire_ball"))
        until_acting(session, MAGIC_USER)
        result = act(session, MAGIC_USER, "cast", spell_id="fire_ball", spell_mode="damage", aim=(12, 1))
        assert result.accepted, result.rejections
        (save,) = [event for event in result.events if isinstance(event, SavingThrowRolledEvent)]
        assert save.target_id == golem and save.modifier == -2


# ---------------------------------------------------------------------- morale and specials


class TestMoraleAndSpecials:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_breather_whose_group_runs_doesnt_breathe(self, ruleset):
        session = breath_session(ruleset, "white_dragon")
        dragon = monster_ids(session)[0]
        stand(session, dragon, (12, 1))
        put(session, fighter=(6, 1), thief=(6, 2), cleric=(6, 0), magic_user=(6, 3))
        session.encounter.groups[0].fleeing = True

        events = monsters_turn(session)

        assert saves(events, "breath") == {}
        assert session.combatant(dragon).breath_uses_today == 0

    def test_a_running_npc_band_declares_no_spell(self):
        session = npc_session()
        session.encounter.groups[0].fleeing = True
        opened = open_round(session)
        assert not [event for event in opened if isinstance(event, SpellDeclaredEvent)]


# ---------------------------------------------------------------------- the surprise gaze


class TestTheSurpriseGaze:
    def test_a_basilisk_that_surprised_the_party_doesnt_gaze_again_in_its_free_round(self):
        session = gaze_session()
        session.encounter.party_surprised = True
        from osrlib.crawl._tactical_turns import _free_round

        session.battle.grid.round = None
        session.battle.monsters_hold_rounds = 0
        events = _free_round(session)
        basilisk = monster_ids(session)[0]
        start = next(
            index
            for index, event in enumerate(events)
            if event.code == "tactical.turn.started" and getattr(event, "combatant_id", None) == basilisk
        )
        assert not isinstance(events[start + 1], SavingThrowRolledEvent)


# ---------------------------------------------------------------------- saves


class TestSaves:
    def test_npc_casts_and_averting_eyes_load_back(self):
        session = npc_session()
        stand(session, NPC_MAGIC_USER, (14, 1))
        assert session.execute(GrantItem(character_id=FIGHTER, item_id="mirror")).accepted
        open_round(
            session,
            TacticalDeclaration(character_id=THIEF, gaze_defense="avert_eyes"),
            TacticalDeclaration(character_id=FIGHTER, gaze_defense="mirror"),
        )
        assert session.battle.grid.round.npc_casts and session.battle.grid.round.averting == [THIEF]
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert session_state(restored) == session_state(session)

    @pytest.mark.parametrize(
        ("change", "message"),
        [
            (
                lambda round_: round_["npc_casts"].update({"character-0001": round_["npc_casts"]["npc-0005"]}),
                "npc_casts",
            ),
            (lambda round_: round_["npc_casts"]["npc-0005"].update({"spell_id": "wish"}), "unknown spell"),
            (lambda round_: round_["npc_casts"]["npc-0005"].update({"spell_id": "lightning_bolt"}), "not memorized"),
            (lambda round_: round_.update({"averting": ["character-0003"]}), "averting"),
            (lambda round_: round_.update({"disrupted": ["npc-0003"]}), "disrupted"),
            (lambda round_: round_.update({"free": True}), "free round"),
        ],
    )
    def test_an_inconsistent_round_is_refused_on_load(self, change, message):
        session = npc_session()
        stand(session, NPC_MAGIC_USER, (14, 1))
        open_round(session, TacticalDeclaration(character_id=THIEF, gaze_defense="avert_eyes"))
        document = json.loads(json.dumps(save_game(session)))
        change(document["payload"]["run"]["battle"]["grid"]["round"])
        with pytest.raises(ContentValidationError, match=message):
            load_game(document)


# ---------------------------------------------------------------------- a scripted battle against an NPC band


SCRIPT_SEED = 10
"""A seed whose basic band of five NPC adventurers holds an elf with *magic missile* and *web*."""


def npc_battle(seed: int = SCRIPT_SEED):
    """Play a battle against an NPC band by commands alone, and return the session.

    Each member strikes an NPC next to them when it's their turn, steps toward the nearest one they see otherwise, and
    ends the turn when neither works. The script reads the session to choose each command, but every choice lands in
    the command log as an ordinary command.
    """
    from osrlib.crawl.session import GameSession

    session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=seed, ruleset=PHASES)
    session.execute(EnterDungeon(dungeon_id="delve"))
    for member in (FIGHTER, CLERIC):
        session.execute(GrantItem(character_id=member, item_id="sword"))
        session.execute(EquipItem(character_id=member, item_id="sword"))
    session.execute(SpawnNpcParty(party_kind="basic", count_fixed=5, distance_feet=30))
    if session.mode is SessionMode.ENCOUNTER:
        session.execute(EngageBattle())
    for _ in range(200):
        if session.mode is not SessionMode.TACTICAL:
            break
        grid = session.battle.grid
        if grid.round is None:
            assert session.execute(DeclareTacticalRound()).accepted
            continue
        view = session.view(Visibility.PLAYER).encounter.tactical
        acted = False
        for member in view.acting:
            here = where(session, member)
            foes = [c for c in view.combatants if c.group_id is not None]
            near = [c for c in foes if max(abs(c.square[0] - here[0]), abs(c.square[1] - here[1])) == 1]
            if near:
                result = act(session, member, "attack", targets=(near[0].id,))
                if result.accepted:
                    acted = True
                    break
        if not acted:
            assert session.execute(EndTacticalTurn()).accepted
    return session


@pytest.fixture(scope="module")
def npc_played():
    session = npc_battle()
    kinds = {entry.command_type for entry in session.command_log}
    assert "spawn_npc_party" in kinds and "declare_tactical_round" in kinds
    return session


class TestAScriptedNpcBattle:
    def test_the_band_declares_and_casts(self, npc_played):
        assert [event for event in npc_played.event_log if isinstance(event, SpellDeclaredEvent)]
        assert [event for event in npc_played.event_log if isinstance(event, SpellCastEvent)]
        assert npc_played.mode is not SessionMode.TACTICAL, "the scripted battle must end"

    def test_a_replay_of_the_command_log_rebuilds_the_session(self, npc_played):
        replayed = replay_game(
            SCRIPT_SEED,
            party_to_document(build_party().members),
            build_adventure(wandering_chance=0),
            PHASES,
            npc_played.command_log,
        )
        assert session_state(replayed) == session_state(npc_played)

    def test_a_save_at_every_command_boundary_plays_on_identically(self, npc_played):
        log = npc_played.command_log
        party = party_to_document(build_party().members)
        for index in range(len(log) + 1):
            prefix = replay_game(SCRIPT_SEED, party, build_adventure(wandering_chance=0), PHASES, log[:index])
            restored = load_game(json.loads(json.dumps(save_game(prefix))))
            assert session_state(restored) == session_state(prefix), index
            for entry in log[index:]:
                assert restored.execute(entry).accepted, (index, entry.command_type)
            assert session_state(restored) == session_state(npc_played), index


class TestABreathTheGridCantPlace:
    @pytest.mark.parametrize(
        "params",
        [
            {"shape": "line", "length_feet": 60},
            {"shape": "blob", "length_feet": 60},
        ],
        ids=["line-without-width", "unknown-shape"],
    )
    def test_an_adventures_breath_with_a_shape_the_kernel_refuses_isnt_used(self, params):
        """The monster's checks accept these params, and placing them on the grid raised the kernel's `ValueError`."""
        session = breath_session(PHASES, "white_dragon")
        dragon = session.combatant(monster_ids(session)[0])
        stand(session, dragon.id, (12, 1))
        put(session, fighter=(6, 1), thief=(6, 2), cleric=(6, 0), magic_user=(6, 3))
        template = dragon.template
        abilities = tuple(
            ability.model_copy(
                update={"params": {**{k: v for k, v in ability.params.items() if not k.endswith("_feet")}, **params}}
            )
            if ability.tag == "breath_weapon"
            else ability
            for ability in template.abilities
        )
        object.__setattr__(dragon, "template", template.model_copy(update={"abilities": abilities}))

        events = monsters_turn(session)

        assert saves(events, "breath") == {}


# ---------------------------------------------------------------------- a block-mate slain before its turn


class TestABlockMateSlainBeforeItsTurn:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_goblin_the_dragons_breath_slays_loses_its_turn(self, ruleset):
        """The dragon's breath slew a goblin of its own block, and the goblin's turn looked for its square."""
        ruleset = ruleset.model_copy(update={"aoe_friendly_fire": True})
        session = GameSession_new(ruleset, 7)
        dragons, goblins = session.spawn("red_dragon", 1), session.spawn("goblin", 2)
        encounter_module.start_encounter(
            session,
            groups=[("red_dragon", dragons), ("goblin", goblins)],
            kind="spawned",
            distance_feet=40,
            monsters_roll_surprise=False,
            party_aware=True,
            pinned_stance=ReactionResult.HOSTILE,
        )
        assert session.execute(SetBattlefield(battlefield=HALL, party_anchor=(2, 1), monster_anchor=(12, 1))).accepted
        assert session.execute(EngageBattle()).accepted
        toughen(session)
        dragon, first, second = monster_ids(session)
        put(session, fighter=(2, 0), thief=(2, 1), cleric=(2, 2), magic_user=(2, 3))
        stand(session, dragon, (8, 1))
        stand(session, first, (5, 1))
        stand(session, second, (5, 2))

        events = monsters_turn(session)

        assert has_condition(session.combatant(first), Condition.DEAD)
        death = next(
            index
            for index, event in enumerate(events)
            if event.code == "combat.death.died" and getattr(event, "target_id", None) == first
        )
        assert not [
            event for event in events[death:] if isinstance(event, AttackRolledEvent) and event.attacker_id == first
        ]
        load_game(json.loads(json.dumps(save_game(session))))


# ---------------------------------------------------------------------- an NPC's aim in a save


class TestAnNpcAimInASave:
    @pytest.mark.parametrize("aim", [[500, 500], [-50, 2], [400, 1]], ids=["far-off", "negative", "past-the-end"])
    def test_an_aim_off_the_field_is_refused_on_load(self, aim):
        session = npc_session()
        stand(session, NPC_MAGIC_USER, (14, 1))
        open_round(session)
        document = json.loads(json.dumps(save_game(session)))
        document["payload"]["run"]["battle"]["grid"]["round"]["npc_casts"][NPC_MAGIC_USER]["aim"] = aim
        with pytest.raises(ContentValidationError, match="off the field or blocked"):
            load_game(document)

    def test_an_aim_on_a_blocked_square_is_refused_on_load(self):
        session = npc_session()
        stand(session, NPC_MAGIC_USER, (14, 1))
        open_round(session)
        document = json.loads(json.dumps(save_game(session)))
        grid = document["payload"]["run"]["battle"]["grid"]
        grid["battlefield"]["blocked"] = [[30, 3]]
        grid["round"]["npc_casts"][NPC_MAGIC_USER]["aim"] = [30, 3]
        with pytest.raises(ContentValidationError, match="off the field or blocked"):
            load_game(document)

    @pytest.mark.parametrize(
        ("spell", "mode", "aim", "toward"),
        [
            ("fire_ball", "damage", (500, 500), None),
            ("fire_ball", "damage", (-50, 2), None),
            ("lightning_bolt", "damage", (13, 1), (900, 900)),
            ("lightning_bolt", "damage", (500, 1), (501, 1)),
            ("web", "entangle", (400, 1), None),
        ],
    )
    def test_the_npcs_area_placement_never_raises(self, spell, mode, aim, toward):
        """These aims raised the kernel's `ValueError` on the NPC's turn."""
        from osrlib.crawl.tactical import NpcCast

        session = npc_session()
        grid = session.battle.grid
        cast = NpcCast(spell_id=spell, spell_mode=mode, aim=aim, toward=toward)
        found = session.effective_spells.get(spell).mode(mode)
        squares, _ = _tactical_monsters._npc_area_squares(grid, (14, 1), found, cast)
        assert all(HALL.in_bounds(square) for square in squares)


# ---------------------------------------------------------------------- a troll that gets up (#743)


def troll_up(session, near: str) -> None:
    """End rounds, the monsters held, until the fallen troll regenerates and gets up."""
    for _ in range(15):
        session.battle.monsters_hold_rounds = 1
        open_round(session)
        finish_round(session)
        if not has_condition(session.combatant(near), Condition.DEAD):
            return
    raise AssertionError("the troll never got up")


def stand_on_body(session, troll: str) -> None:
    """Walk the fighter onto the fallen troll's square at (3, 0), and end the round."""
    session.battle.monsters_hold_rounds = 1
    open_round(session)
    until_acting(session, FIGHTER)
    assert session.execute(MoveCombatant(character_id=FIGHTER, path=((2, 0), (3, 0)))).accepted
    finish_round(session)
    assert has_condition(session.combatant(troll), Condition.DEAD)


class TestATrollThatGetsUp:
    def test_it_gets_up_where_it_fell_when_nobody_stands_there(self):
        session = troll_session()
        near, _ = monster_ids(session)
        fell(session, near)

        troll_up(session, near)

        assert where(session, near) == (3, 0)

    def test_it_stands_on_the_nearest_free_square_when_a_member_stands_on_its_body_743(self):
        """The troll got up on the fighter's square, and the save of that state wouldn't load."""
        session = troll_session()
        near, _ = monster_ids(session)
        fell(session, near)
        session.battle.monsters_hold_rounds = 1
        open_round(session)
        until_acting(session, FIGHTER)
        assert session.execute(MoveCombatant(character_id=FIGHTER, path=((2, 0), (3, 0)))).accepted
        finish_round(session)

        troll_up(session, near)

        # The squares one step from (3, 0) tie on cost, and the smaller y, then x, wins: (2, 0), which the fighter left.
        assert where(session, FIGHTER) == (3, 0)
        assert where(session, near) == (2, 0)
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert session_state(restored) == session_state(session)

    def test_a_referee_who_advances_the_clock_brings_it_up_on_a_free_square(self):
        """`AdvanceTime` revived the troll on the fighter's square, and the save wouldn't load."""
        session = troll_session()
        near, _ = monster_ids(session)
        fell(session, near)
        stand_on_body(session, near)
        for _ in range(20):
            result = session.execute(AdvanceTime(n=1, unit="round"))
            assert result.accepted, result.rejections
            if not has_condition(session.combatant(near), Condition.DEAD):
                break
        else:
            pytest.fail("the troll never got up")
        assert any(event.code == "tactical.combatant.placed" for event in result.events)
        assert where(session, near) == (2, 0) and where(session, FIGHTER) == (3, 0)
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert session_state(restored) == session_state(session)

    def test_a_round_a_referee_command_ends_brings_it_up_on_a_free_square(self):
        """The others end their turns and the last member to act falls asleep, so the session ends the round after
        the command, and the troll gets up. Members who ended their turns can still act, so the round's end slays
        nobody."""
        session = troll_session()
        near, _ = monster_ids(session)
        fell(session, near)
        stand_on_body(session, near)
        *others, last = MEMBERS
        for _ in range(20):
            session.battle.monsters_hold_rounds = 1
            open_round(session)
            for member in others:
                assert session.execute(EndTacticalTurn(character_id=member)).accepted
            assert session.battle.grid.round is not None
            result = session.execute(SetMemberCondition(character_id=last, condition=Condition.ASLEEP))
            assert result.accepted, result.rejections
            assert session.battle.grid.round is None
            assert session.execute(ClearMemberCondition(character_id=last, condition=Condition.ASLEEP)).accepted
            if not has_condition(session.combatant(near), Condition.DEAD):
                break
        else:
            pytest.fail("the troll never got up")
        assert where(session, near) != where(session, FIGHTER)
        load_game(json.loads(json.dumps(save_game(session))))

    def test_two_trolls_that_get_up_at_once_take_two_free_squares(self):
        session = magic_session(PHASES, template="troll", count=3, field=HALL, hold=True)
        near, far, other = monster_ids(session)
        stand(session, near, (3, 0))
        stand(session, far, (3, 1))
        stand(session, other, (30, 3))  # standing, so the battle goes on
        fell(session, near)
        fell(session, far)
        session.battle.monsters_hold_rounds = 1
        open_round(session)
        put(session, fighter=(3, 0), thief=(3, 1))
        finish_round(session)

        result = session.execute(AdvanceTime(n=1, unit="turn"))

        assert result.accepted, result.rejections
        assert not any(has_condition(session.combatant(troll), Condition.DEAD) for troll in (near, far))
        squares = [where(session, combatant) for combatant in (*MEMBERS, near, far, other)]
        assert len(squares) == len(set(squares))
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert session_state(restored) == session_state(session)

    def test_a_troll_with_no_free_square_waits_off_the_field_and_comes_on_later(self):
        session = troll_session()
        near, far = monster_ids(session)
        fell(session, near)
        grid = session.battle.grid
        # Only the squares the party, the other troll, and the body stand on are open.
        opens = {(0, 0), (0, 1), (0, 2), (3, 0), (12, 1)}
        grid.battlefield = Battlefield(
            width=40,
            height=4,
            exits=("0,1:west",),
            blocked=tuple((x, y) for x in range(40) for y in range(4) if (x, y) not in opens),
        )
        grid.party_anchor, grid.monster_anchor = (0, 1), (12, 1)
        put(session, fighter=(3, 0), thief=(0, 0), cleric=(0, 1), magic_user=(0, 2))
        stand(session, far, (12, 1))

        for _ in range(20):
            assert session.execute(AdvanceTime(n=1, unit="round")).accepted
            if not has_condition(session.combatant(near), Condition.DEAD):
                break
        else:
            pytest.fail("the troll never got up")
        assert near not in grid.positions and grid.waiting == [near]
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert session_state(restored) == session_state(session)

        # The other troll leaves its square, so the waiting troll comes on at the monsters' anchor as a round opens.
        grid.positions = {key: value for key, value in grid.positions.items() if key != far}
        afflict(session.combatant(far), Condition.DEAD)
        session.battle.monsters_hold_rounds = 1
        opened = open_round(session)
        assert where(session, near) == (12, 1)
        assert any(
            event.code == "tactical.combatant.entered" and getattr(event, "combatant_id", None) == near
            for event in opened
        )

    def test_the_nearest_free_square_is_the_nearest_by_walk_not_across_a_wall(self):
        from osrlib.crawl.tactical import CombatantSquare

        walled = Battlefield(width=12, height=4, exits=("0,1:west",), walls=("4,0:west", "4,1:west"))
        session = magic_session(PHASES, template="troll", count=1, field=walled, hold=True)
        troll = monster_ids(session)[0]
        stand(session, troll, (3, 0))
        put(session, fighter=(3, 0), thief=(2, 0), cleric=(2, 1), magic_user=(3, 1))
        afflict(session.combatant(troll), Condition.DEAD)
        grid = session.battle.grid
        fallen = _tactical_monsters._fallen(session, grid)
        session.combatant(troll).conditions = ()
        grid.positions = {**grid.positions, troll: CombatantSquare(square=(3, 0), facing=grid.positions[troll].facing)}

        events = _tactical_monsters._stand_risen(session, grid, fallen)

        # (4, 0) lies one step east, across the wall. (1, 0) and (3, 2) are each two straight steps off by the walk,
        # past the members, and the smaller y wins.
        assert where(session, troll) == (1, 0)
        assert [event.square for event in events] == [(1, 0)]


# ---------------------------------------------------------------------- when invisibility ends


def released_at(events, creature_id: str) -> int:
    """The index of the event that ends the creature's invisibility."""
    return next(
        index
        for index, event in enumerate(events)
        if event.code == "effects.effect.released"
        and getattr(event, "kind", None) == "invisibility"
        and getattr(event, "target_ref", None) == creature_id
    )


def attacks_by(events, attacker_id: str) -> list[int]:
    return [
        index
        for index, event in enumerate(events)
        if isinstance(event, AttackRolledEvent) and event.attacker_id == attacker_id
    ]


def hasted(session, creature_id: str) -> None:
    session.ledger.attach(
        EffectDefinition(kind="haste", params={"attacks_multiplier": 2}),
        creature_id,
        clock=session.clock,
        allocator=session.allocator,
        registry=session.registry(),
    )


class TestWhenInvisibilityEnds:
    @pytest.mark.parametrize("hit", [True, False], ids=["hit", "miss"])
    def test_it_ends_after_the_attack_hit_or_miss(self, hit):
        for seed in range(1, 60):
            session = magic_session(PHASES, template="goblin", count=1, hold=False, seed=seed)
            toughen(session)
            goblin = monster_ids(session)[0]
            stand(session, goblin, (3, 0))
            invisible(session, goblin)
            events = monsters_turn(session)
            rolled = [events[index] for index in attacks_by(events, goblin)]
            if rolled and all((event.code != "combat.attack.missed") == hit for event in rolled):
                break
        else:
            pytest.fail("no seed gave the attack wanted")
        assert released_at(events, goblin) > attacks_by(events, goblin)[-1]
        assert not has_condition(session.combatant(goblin), Condition.INVISIBLE)

    def test_it_ends_after_the_whole_routine(self):
        session = magic_session(PHASES, template="troll", count=1, hold=False)
        toughen(session)
        troll = monster_ids(session)[0]
        stand(session, troll, (3, 0))
        invisible(session, troll)

        events = monsters_turn(session)

        assert len(attacks_by(events, troll)) == 3  # claw, claw, bite
        assert released_at(events, troll) > attacks_by(events, troll)[-1]

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_kill_on_the_first_attack_of_a_routine_still_ends_it(self, ruleset):
        """The routine stopped at its dead target and returned before the invisibility ended."""
        for seed in range(1, 60):
            session = magic_session(ruleset, template="troll", count=1, hold=False, seed=seed)
            toughen(session)
            troll = monster_ids(session)[0]
            stand(session, troll, (3, 0))
            put(session, fighter=(2, 0), thief=(0, 3), cleric=(1, 3), magic_user=(0, 2))
            session.member(FIGHTER).current_hp = 1
            invisible(session, troll)
            events = monsters_turn(session)
            if len(attacks_by(events, troll)) == 1 and has_condition(session.member(FIGHTER), Condition.DEAD):
                break
        else:
            pytest.fail("no seed gave a kill on the first claw")
        assert not has_condition(session.combatant(troll), Condition.INVISIBLE)

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_hasted_monster_makes_both_routines_unseen(self, ruleset):
        session = magic_session(ruleset, template="troll", count=1, hold=False)
        toughen(session)
        troll = monster_ids(session)[0]
        stand(session, troll, (3, 0))
        invisible(session, troll)
        hasted(session, troll)

        events = monsters_turn(session)

        assert len(attacks_by(events, troll)) == 6
        assert released_at(events, troll) > attacks_by(events, troll)[-1]

    def test_a_hasted_monster_makes_both_routines_unseen_in_an_abstract_battle(self):
        from osrlib.crawl.commands import ResolveBattleRound
        from test_battle import battle_session, hold_all

        session = battle_session(distance=5, count=1)
        goblin = session.encounter.groups[0].monster_ids[0]
        for member in session.party.members:
            member.max_hp = member.current_hp = 500
        invisible(session, goblin)
        hasted(session, goblin)
        for _ in range(10):
            result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
            assert result.accepted, result.rejections
            if attacks_by(result.events, goblin):
                break
        else:
            pytest.fail("the goblin never attacked")
        assert len(attacks_by(result.events, goblin)) == 2
        assert released_at(result.events, goblin) > attacks_by(result.events, goblin)[-1]

    def test_an_npcs_two_hasted_shots_are_both_unseen(self):
        session = npc_session()
        session.combatant(NPC_MAGIC_USER).memorized_spells = ()
        stand(session, NPC_ARCHER, (9, 0))
        invisible(session, NPC_ARCHER)
        hasted(session, NPC_ARCHER)

        events = monsters_turn(session)

        assert len(attacks_by(events, NPC_ARCHER)) == 2
        assert released_at(events, NPC_ARCHER) > attacks_by(events, NPC_ARCHER)[-1]
        assert not has_condition(session.combatant(NPC_ARCHER), Condition.INVISIBLE)

    def test_an_npcs_cast_on_the_grid_ends_it(self):
        session = npc_session()
        stand(session, NPC_MAGIC_USER, (14, 1))
        invisible(session, NPC_MAGIC_USER)

        events = monsters_turn(session)

        cast = next(
            index
            for index, event in enumerate(events)
            if isinstance(event, SpellCastEvent) and event.caster_id == NPC_MAGIC_USER
        )
        assert released_at(events, NPC_MAGIC_USER) > cast
        assert not has_condition(session.combatant(NPC_MAGIC_USER), Condition.INVISIBLE)

    def test_every_caster_of_a_curse_is_seen_to_appear(self):
        session = magic_session(PHASES, template="sprite", count=5, hold=False)
        toughen(session)
        sprites = monster_ids(session)
        for sprite, square in zip(sprites, [(3, 0), (3, 1), (3, 2), (3, 3), (4, 1)], strict=True):
            stand(session, sprite, square)
            invisible(session, sprite)

        events = monsters_turn(session)

        # The other casters' events went to the referee alone, so the players saw them appear with no event.
        ended = [
            event
            for event in events
            if event.code == "effects.condition.removed" and getattr(event, "condition", None) == Condition.INVISIBLE
        ]
        assert {event.target_id for event in ended} == set(sprites)
        assert all(event.visibility is Visibility.PLAYER for event in ended)


# ---------------------------------------------------------------------- what a round grants ends with the battle


class TestARoundsGrantsEndWithTheBattle:
    @pytest.mark.parametrize("outcome", ["departed", "parley"])
    def test_averted_eyes_end_when_the_referee_ends_the_encounter(self, outcome):
        from osrlib.crawl.commands import EndEncounter

        session = breath_session(PHASES, "basilisk", field=ROOM)
        stand(session, monster_ids(session)[0], (3, 0))
        open_round(session, TacticalDeclaration(character_id=FIGHTER, gaze_defense="avert_eyes"))
        assert has_condition(session.member(FIGHTER), Condition.AVERTED_EYES)

        assert session.execute(EndEncounter(outcome=outcome)).accepted

        assert session.mode is SessionMode.EXPLORING
        assert not has_condition(session.member(FIGHTER), Condition.AVERTED_EYES)

    def test_averted_eyes_end_with_a_victory_mid_round(self):
        session = gaze_session()
        basilisk = monster_ids(session)[0]
        session.battle.monsters_hold_rounds = 1
        open_round(session, TacticalDeclaration(character_id=THIEF, gaze_defense="avert_eyes"))
        afflict(session.combatant(basilisk), Condition.DEAD)
        until_acting(session, FIGHTER)
        assert session.execute(EndTacticalTurn()).accepted

        assert session.mode is not SessionMode.TACTICAL
        assert not has_condition(session.member(THIEF), Condition.AVERTED_EYES)

    def test_averted_eyes_end_with_a_defeat_mid_round(self):
        from osrlib.crawl.commands import DamageMember

        session = gaze_session()
        session.battle.monsters_hold_rounds = 1
        open_round(session, TacticalDeclaration(character_id=THIEF, gaze_defense="avert_eyes"))
        for member in MEMBERS:
            if session.mode is not SessionMode.TACTICAL:
                break
            assert session.execute(DamageMember(character_id=member, amount=1000)).accepted

        assert session.mode is not SessionMode.TACTICAL
        assert not has_condition(session.member(THIEF), Condition.AVERTED_EYES)


# ---------------------------------------------------------------------- the NPCs' order of choices


class TestTheNpcsOrderOfChoices:
    def test_a_wounded_npc_with_a_potion_drinks_before_it_declares_an_attack_spell(self):
        session = npc_session()
        stand(session, NPC_MAGIC_USER, (14, 1))
        caster = session.combatant(NPC_MAGIC_USER)
        caster.inventory.items.append(
            MagicItemInstance(instance_id="magic-item-9301", template_id="potion_of_healing", identified=True)
        )
        caster.max_hp, caster.current_hp = 20, 1
        session.combatant(NPC_CLERIC).memorized_spells = ()

        opened = open_round(session)

        assert session.battle.grid.round.npc_casts == {}
        assert not [event for event in opened if isinstance(event, SpellDeclaredEvent)]
        events = finish_round(session)
        assert caster.inventory.magic_item("magic-item-9301") is None
        assert not any(isinstance(event, SpellCastEvent) and event.caster_id == NPC_MAGIC_USER for event in events)
        assert any(copy.spell_id == "fire_ball" for copy in caster.memorized_spells)

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_band_mates_cure_reaches_its_target_because_both_hold_their_squares(self, ruleset):
        """The fighter walked off before the cleric's turn, and the cure by touch fizzled."""
        session = npc_session(ruleset)
        session.combatant(NPC_CLERIC).memorized_spells = (MemorizedSpell(spell_id="cure_light_wounds"),)
        fighter = session.combatant(NPC_FIGHTER)
        fighter.current_hp = 1
        stand(session, NPC_CLERIC, (12, 1))
        stand(session, NPC_FIGHTER, (13, 1))

        open_round(session)

        assert session.battle.grid.round.npc_casts[NPC_CLERIC].target_id == NPC_FIGHTER
        events = finish_round(session)
        assert any(event.code == "combat.healing.applied" for event in events)
        assert fighter.current_hp > 1
        assert where(session, NPC_CLERIC) == (12, 1)

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    @pytest.mark.parametrize("fate", ["killed", "disrupted"])
    def test_the_target_holds_only_while_the_cure_can_still_come(self, ruleset, fate):
        """The fighter held its square after the cleric who declared the cure was dead."""
        session = npc_session(ruleset)
        cleric = session.combatant(NPC_CLERIC)
        cleric.memorized_spells = (MemorizedSpell(spell_id="cure_light_wounds"),)
        session.combatant(NPC_FIGHTER).current_hp = 1
        stand(session, NPC_CLERIC, (12, 1))
        stand(session, NPC_FIGHTER, (13, 1))
        open_round(session)
        grid = session.battle.grid
        assert _tactical_monsters._held_for_cure(session, grid, NPC_FIGHTER)

        if fate == "killed":
            afflict(cleric, Condition.DEAD)
        else:
            grid.round.disrupted = [*grid.round.disrupted, NPC_CLERIC]

        assert not _tactical_monsters._held_for_cure(session, grid, NPC_FIGHTER)

    def test_an_npc_with_nobody_to_strike_wakes_a_sleeping_band_mate(self):
        walled = Battlefield(width=40, height=4, exits=("0,1:west",), walls=tuple(f"8,{y}:west" for y in range(4)))
        session = npc_session(field=walled)
        session.combatant(NPC_MAGIC_USER).memorized_spells = ()
        stand(session, NPC_THIEF, (12, 0))
        stand(session, NPC_FIGHTER, (13, 0))
        session.ledger.attach(
            EffectDefinition(kind="sleep", condition=Condition.ASLEEP),
            NPC_FIGHTER,
            clock=session.clock,
            allocator=session.allocator,
            registry=session.registry(),
        )
        assert has_condition(session.combatant(NPC_FIGHTER), Condition.ASLEEP)

        monsters_turn(session)

        assert not has_condition(session.combatant(NPC_FIGHTER), Condition.ASLEEP)


# ---------------------------------------------------------------------- the gaze, further


class TestTheGazePassesBy:
    def test_a_member_who_is_blind_asleep_or_stone_isnt_reached(self):
        session = gaze_session()
        afflict(session.member(FIGHTER), Condition.BLIND)
        afflict(session.member(THIEF), Condition.ASLEEP)
        afflict(session.member(CLERIC), Condition.PETRIFIED)
        put(session, magic_user=(4, 1))
        assert set(gaze_saves(session)) == {MAGIC_USER}

    @pytest.mark.parametrize("condition", [Condition.PARALYSED, Condition.ASLEEP, Condition.PETRIFIED])
    def test_a_member_who_cant_act_cant_declare_a_guard(self, condition):
        """An abstract battle takes no declaration from such a member, and the grid gave them `averted_eyes`."""
        session = gaze_session()
        afflict(session.member(FIGHTER), condition)
        session.battle.monsters_hold_rounds = 1
        rejection = refused_without_change(
            session,
            DeclareTacticalRound(declarations=(TacticalDeclaration(character_id=FIGHTER, gaze_defense="avert_eyes"),)),
            "tactical.actor.cannot_act",
        )
        assert rejection.params == {"character": FIGHTER}

    def test_a_cut_corner_keeps_the_gaze_off(self):
        cornered = Battlefield(width=12, height=4, exits=("0,1:west",), walls=("3,1:north",))
        session = gaze_session(field=cornered)
        # The wall runs along the top of the gazer's square, so its end cuts the diagonal to the fighter alone.
        assert set(gaze_saves(session)) == {THIEF, CLERIC}

    @pytest.mark.parametrize("opened", [False, True], ids=["closed", "open"])
    def test_a_closed_door_keeps_the_gaze_off(self, opened):
        from test_tactical_doors import EAST_OF_DOOR, OPEN, WEST_OF_DOOR, door_session

        session = door_session(template="basilisk", door=OPEN if opened else None)
        basilisk = monster_ids(session)[0]
        put(session, fighter=WEST_OF_DOOR, thief=(6, 0), cleric=(6, 1), magic_user=(7, 1))
        stand(session, basilisk, EAST_OF_DOOR)
        open_round(session)

        gazed = saves(_tactical_monsters._gaze_turn(session, session.battle.grid, basilisk))

        assert set(gazed) == ({FIGHTER} if opened else set())


# ---------------------------------------------------------------------- an NPC thief's back-stab refused


class TestAnNpcBackStabRefused:
    @pytest.mark.parametrize(
        ("thief", "struck", "flag"),
        [((6, 0), True, True), ((4, 1), False, True), ((4, 1), True, False)],
        ids=["front-arc", "unengaged-target", "flag-off"],
    )
    def test_no_back_stab(self, thief, struck, flag):
        session = npc_session(PHASES.model_copy(update={"back_stab_engaged_foe": flag}))
        session.combatant(NPC_MAGIC_USER).memorized_spells = ()
        put(session, fighter=(5, 1))
        stand(session, NPC_FIGHTER, (6, 1))
        stand(session, NPC_THIEF, thief)
        if struck:
            session.battle.grid.struck_at = {FIGHTER: [NPC_FIGHTER]}
        else:
            afflict(session.combatant(NPC_FIGHTER), Condition.ASLEEP)  # so nobody else strikes the fighter first

        events = monsters_turn(session)

        blows = [e for e in events if isinstance(e, AttackRolledEvent) and e.attacker_id == NPC_THIEF]
        assert blows and not any(blow.back_stab for blow in blows)


# ---------------------------------------------------------------------- the manticore's tail spikes


class TestTheManticoresSpikes:
    def test_it_shoots_its_spikes_on_the_grid_and_spends_them(self):
        from osrlib.crawl.battle import _missiles_left

        session = breath_session(PHASES, "manticore")
        manticore = session.combatant(monster_ids(session)[0])
        stand(session, manticore.id, (12, 1))
        before = _missiles_left(manticore, session.clock.days)

        events = monsters_turn(session)

        shots = [
            event for event in events if isinstance(event, AttackRolledEvent) and event.attacker_id == manticore.id
        ]
        assert shots
        assert _missiles_left(manticore, session.clock.days) == before - len(shots)
        assert where(session, manticore.id) == (12, 1)


# ---------------------------------------------------------------------- the view after a reload (#749)


def declared_round(ruleset=PHASES):
    """Open a round in which the members declare every kind of declaration and two NPC adventurers declare spells.

    The party's fighter declares a fighting withdrawal from the NPC fighter next to him, the thief a slow battle axe
    and averted eyes, the cleric *cure light wounds* and a mirror, and the magic-user a scroll. The NPC cleric, whom
    the party sees, declares a cure for the wounded NPC fighter beside it, and the NPC magic-user, invisible, declares
    its *fire ball* to the referee alone.
    """
    from test_tactical_magic import give

    session = npc_session(ruleset, arms={THIEF: "battle_axe"})
    session.member(CLERIC).memorized_spells = [MemorizedSpell(spell_id="cure_light_wounds")]
    scroll = give(session, MAGIC_USER, "spell_scroll_1", state={"spell_list": "magic_user", "spells": ("sleep",)})
    assert session.execute(GrantItem(character_id=CLERIC, item_id="mirror")).accepted
    stand(session, NPC_FIGHTER, (3, 0))
    stand(session, NPC_CLERIC, (4, 0))
    npc_fighter = session.combatant(NPC_FIGHTER)
    npc_fighter.current_hp = 1
    session.combatant(NPC_CLERIC).memorized_spells = (MemorizedSpell(spell_id="cure_light_wounds"),)
    stand(session, NPC_MAGIC_USER, (14, 1))
    afflict(session.combatant(NPC_MAGIC_USER), Condition.INVISIBLE)
    session.battle.monsters_hold_rounds = 0
    open_round(
        session,
        TacticalDeclaration(character_id=FIGHTER, move="fighting_withdrawal"),
        TacticalDeclaration(character_id=THIEF, weapon_id="battle_axe", gaze_defense="avert_eyes"),
        TacticalDeclaration(character_id=CLERIC, spell_id="cure_light_wounds", gaze_defense="mirror"),
        TacticalDeclaration(character_id=MAGIC_USER, item_id=scroll.instance_id),
    )
    return session


class TestTheViewAfterAReload:
    """A save loaded in the middle of a round gives the players the same view of the round (#749)."""

    def test_the_view_of_a_reloaded_round_matches_the_view_before_the_save(self):
        session = declared_round()
        round_ = session.battle.grid.round
        assert set(round_.npc_casts) == {NPC_CLERIC, NPC_MAGIC_USER}
        assert round_.npc_casts_seen == [NPC_CLERIC]
        view = session.view(Visibility.PLAYER)
        tactical = view.encounter.tactical
        assert set(tactical.declarations) == set(MEMBERS)
        assert tactical.declarations[THIEF].gaze_defense == "avert_eyes"
        assert [(cast.id, cast.spell_id) for cast in tactical.npc_casting] == [(NPC_CLERIC, "cure_light_wounds")]
        loaded = load_game(json.loads(json.dumps(save_game(session))))
        assert loaded.view(Visibility.PLAYER) == view

    def test_an_unseen_npcs_declaration_appears_nowhere_in_the_view(self):
        session = declared_round()
        view = session.view(Visibility.PLAYER)
        # The encounter lists every creature of a group by id, so the check is that nothing names its spell, and the
        # battle's view doesn't name the NPC at all.
        assert "fire_ball" not in view.model_dump_json()
        assert NPC_MAGIC_USER not in view.encounter.tactical.model_dump_json()

    def test_an_npc_out_of_sight_leaves_the_list_and_comes_back(self):
        session = declared_round()
        afflict(session.combatant(NPC_CLERIC), Condition.INVISIBLE)
        assert session.view(Visibility.PLAYER).encounter.tactical.npc_casting == ()
        cleric = session.combatant(NPC_CLERIC)
        cleric.conditions = tuple(held for held in cleric.conditions if held.condition is not Condition.INVISIBLE)
        assert [cast.id for cast in session.view(Visibility.PLAYER).encounter.tactical.npc_casting] == [NPC_CLERIC]

    def test_a_delay_shows_in_the_view_and_survives_a_reload(self):
        from osrlib.core.ruleset import Ruleset

        session = npc_session(Ruleset(combat_mode="tactical", individual_initiative=True))
        session.battle.monsters_hold_rounds = 1
        open_round(session)
        acting = session.view(Visibility.PLAYER).encounter.tactical.acting
        assert session.execute(EndTacticalTurn(character_id=acting[0], delay=True)).accepted
        view = session.view(Visibility.PLAYER)
        assert view.encounter.tactical.delayed == (acting[0],)
        assert load_game(json.loads(json.dumps(save_game(session)))).view(Visibility.PLAYER) == view

    @pytest.mark.parametrize(
        ("seen", "problem"),
        [
            (["npc-0001", "npc-0001"], "names an NPC adventurer twice"),
            (["npc-0002"], "who declared no spell"),
        ],
        ids=["twice", "no_cast"],
    )
    def test_a_save_with_a_bad_npc_casts_seen_is_refused(self, seen, problem):
        session = declared_round()
        document = json.loads(json.dumps(save_game(session)))
        document["payload"]["run"]["battle"]["grid"]["round"]["npc_casts_seen"] = seen
        with pytest.raises(ContentValidationError, match=problem):
            load_game(document)

    def test_the_partys_free_round_shows_while_it_is_open(self):
        session = npc_session()
        session.battle.monsters_hold_rounds = 1
        assert session.view(Visibility.PLAYER).encounter.party_free_round
        open_round(session)
        assert session.battle.grid.round.monsters_held
        view = session.view(Visibility.PLAYER)
        assert view.encounter.party_free_round
        assert load_game(json.loads(json.dumps(save_game(session)))).view(Visibility.PLAYER) == view


# ---------------------------------------------------------------------- a flask or a shot at a body


NOOK = Battlefield(width=40, height=4, exits=("0,1:west",), walls=("5,2:west", "5,3:west", "5,2:north"))
"""A hall 200' long with a nook at its west end, walled off from the squares north and west of it."""


def body_session(thief: tuple[int, int], *, field=HALL):
    """A fallen troll of 4 hit points at (3, 0) next to the fighter, the far troll standing at (30, 3), and the thief
    on `thief` with a short bow, arrows, two flasks of oil, and a flask of holy water, in an open round."""
    from test_tactical_attacks import ARMS, armed_session

    session = armed_session(template="troll", count=2, field=field, arms={**ARMS, THIEF: ("short_bow", "arrows")})
    near, far = monster_ids(session)
    stand(session, near, (3, 0))
    stand(session, far, (30, 3))
    # A troll of 4 hit points, so a flask's first die of fire can burn it for good.
    troll = session.combatant(near)
    troll.current_hp = 1
    troll.max_hp = 4
    fell(session, near)
    for item_id, quantity in (("oil_flask", 2), ("holy_water", 1)):
        assert session.execute(GrantItem(character_id=THIEF, item_id=item_id, quantity=quantity)).accepted
    session.battle.monsters_hold_rounds = 1
    put(session, thief=thief)
    open_round(session)
    until_acting(session, THIEF)
    return session, near


class TestAFlaskOrAShotAtABody:
    def test_burning_oil_thrown_at_a_troll_s_body_kills_it_for_good(self):
        session, near = body_session((6, 1))

        result = act(session, THIEF, "use_item", item_id="oil_flask", targets=(near,))

        assert result.accepted, result.rejections
        (blow,) = [event for event in result.events if isinstance(event, FallenStruckEvent)]
        assert (blow.character_id, blow.item_id, blow.missile) == (THIEF, "oil_flask", True)
        assert not any(isinstance(event, AttackRolledEvent) for event in result.events)
        assert "combat.death.permanent" in [event.code for event in result.events]
        finish_round(session)
        for _ in range(14):
            session.battle.monsters_hold_rounds = 1
            open_round(session)
            finish_round(session)
        assert has_condition(session.combatant(near), Condition.DEAD)

    def test_holy_water_is_thrown_at_a_body_as_in_an_abstract_battle(self):
        session, near = body_session((6, 1))
        result = act(session, THIEF, "use_item", item_id="holy_water", targets=(near,))
        assert result.accepted, result.rejections
        assert [event.item_id for event in result.events if isinstance(event, FallenStruckEvent)] == ["holy_water"]

    def test_a_shot_at_a_body_makes_no_attack_roll(self):
        session, near = body_session((6, 1))
        result = act(session, THIEF, "attack", weapon_id="short_bow", targets=(near,))
        assert result.accepted, result.rejections
        (blow,) = [event for event in result.events if isinstance(event, FallenStruckEvent)]
        assert blow.missile and blow.item_id == "short_bow"
        assert not any(isinstance(event, AttackRolledEvent) for event in result.events)

    @pytest.mark.parametrize(
        ("thief", "field", "code"),
        [
            ((20, 0), HALL, "combat.attack.out_of_range"),
            ((2, 1), HALL, "tactical.action.missile_adjacent"),
            ((5, 3), NOOK, "tactical.action.out_of_sight"),
        ],
        ids=["out_of_range", "next_to_it", "behind_a_wall"],
    )
    def test_a_flask_the_grid_refuses(self, thief, field, code):
        session, near = body_session(thief, field=field)
        refused_without_change(
            session,
            TakeTacticalAction(
                action=TacticalAction(character_id=THIEF, action="use_item", item_id="oil_flask", targets=(near,))
            ),
            code,
        )

    def test_a_body_out_of_line_of_sight_takes_no_flask(self):
        walled = Battlefield(width=40, height=4, exits=("0,1:west",), walls=tuple(f"10,{y}:west" for y in range(4)))
        session = magic_session(PHASES, template="troll", count=2, field=walled, hold=True)
        near, far = monster_ids(session)
        stand(session, near, (3, 0))
        stand(session, far, (30, 3))
        afflict(session.combatant(far), Condition.DEAD)
        assert session.execute(GrantItem(character_id=FIGHTER, item_id="oil_flask")).accepted
        open_round(session)
        until_acting(session, FIGHTER)
        refused_without_change(
            session,
            TakeTacticalAction(
                action=TacticalAction(character_id=FIGHTER, action="use_item", item_id="oil_flask", targets=(far,))
            ),
            "tactical.action.out_of_sight",
        )

    def test_the_area_preview_names_the_body_a_flask_is_thrown_at(self):
        """The preview lists the body, and the throw's events strike that body."""
        from osrlib.crawl.tactical import preview_tactical_area

        session, near = body_session((6, 1))
        throw = TacticalAction(character_id=THIEF, action="use_item", item_id="oil_flask", targets=(near,))

        area = preview_tactical_area(session, throw)
        result = session.execute(TakeTacticalAction(action=throw))

        assert area.rejections == () and area.affected == (near,)
        (blow,) = [event for event in result.events if isinstance(event, FallenStruckEvent)]
        assert (blow.target_id,) == area.affected

    def test_the_previews_offer_the_flask_and_the_shot(self):
        from osrlib.crawl.tactical import preview_tactical_turn

        session, near = body_session((6, 1))
        preview = preview_tactical_turn(session, THIEF)
        flasks = {option.item_id: option.targets for option in preview.magic if option.action == "use_item"}
        assert flasks == {"oil_flask": (near,), "holy_water": (near,)}
        assert [(option.weapon_id, option.ammunition_id, option.kind) for option in preview.body_attacks] == [
            ("short_bow", "arrows", "missile")
        ]


# ---------------------------------------------------------------------- a spell at a body (#753)


WALL_AT_10 = Battlefield(width=40, height=4, exits=("0,1:west",), walls=tuple(f"10,{y}:west" for y in range(4)))
"""The hall with a wall across it between columns 9 and 10."""


def spell_body_session(
    *, template: str = "troll", spell_id: str = "magic_missile", caster: str = MAGIC_USER, field=HALL, ruleset=PHASES
):
    """A fallen monster at (3, 0) next to the fighter, the other standing at (30, 3), and `caster` holding `spell_id`,
    declared, in an open round at the caster's turn. The spell is a scroll's when `spell_id` is `None`."""
    session = magic_session(ruleset, template=template, count=2, field=field, hold=True)
    near, far = monster_ids(session)
    stand(session, near, (3, 0))
    stand(session, far, (30, 3))
    fell(session, near)
    session.member(caster).memorized_spells = [MemorizedSpell(spell_id=spell_id) for _ in range(2)]
    session.battle.monsters_hold_rounds = 1
    reversed_ = spell_id == "cure_light_wounds"
    open_round(session, TacticalDeclaration(character_id=caster, spell_id=spell_id, reversed=reversed_))
    until_acting(session, caster)
    return session, near


def dealt_to(events, target_id: str) -> list[DamageDealtEvent]:
    return [event for event in events if isinstance(event, DamageDealtEvent) and event.target_id == target_id]


def missile(**fields) -> TakeTacticalAction:
    """The magic-user's *magic missile*, cast at `targets`."""
    action = TacticalAction(
        character_id=MAGIC_USER, action="cast", spell_id="magic_missile", spell_mode="missiles", **fields
    )
    return TakeTacticalAction(action=action)


class TestASpellAtABody:
    """A damaging spell names a body on the grid as it names a fallen creature in an abstract battle."""

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_magic_missile_strikes_a_troll_s_body(self, ruleset):
        session, near = spell_body_session(ruleset=ruleset)

        result = session.execute(missile(targets=(near,)))

        assert result.accepted, result.rejections
        assert dealt_to(result.events, near)
        assert not saves(result.events)
        assert not any(isinstance(event, AttackRolledEvent) for event in result.events)
        assert has_condition(session.combatant(near), Condition.DEAD)

    def test_a_scroll_of_magic_missile_strikes_the_body(self):
        session = magic_session(PHASES, template="troll", count=2, field=HALL, hold=True)
        near, far = monster_ids(session)
        stand(session, near, (3, 0))
        stand(session, far, (30, 3))
        fell(session, near)
        scroll = give(
            session, MAGIC_USER, "spell_scroll_1", state={"spell_list": "magic_user", "spells": ("magic_missile",)}
        )
        session.battle.monsters_hold_rounds = 1
        open_round(session, TacticalDeclaration(character_id=MAGIC_USER, item_id=scroll.instance_id))
        until_acting(session, MAGIC_USER)

        result = act(
            session,
            MAGIC_USER,
            "use_item",
            item_id=scroll.instance_id,
            spell_id="magic_missile",
            spell_mode="missiles",
            targets=(near,),
        )

        assert result.accepted, result.rejections
        assert dealt_to(result.events, near)

    def test_a_touch_at_a_body_next_to_the_caster_makes_no_attack_roll(self):
        session, near = spell_body_session(spell_id="cure_light_wounds", caster=CLERIC)
        put(session, cleric=(3, 1))

        result = act(
            session, CLERIC, "cast", spell_id="cure_light_wounds", spell_mode="harm", reversed=True, targets=(near,)
        )

        assert result.accepted, result.rejections
        assert dealt_to(result.events, near)
        assert not any(isinstance(event, AttackRolledEvent) for event in result.events)

    def test_a_touch_at_a_body_farther_off_is_out_of_range(self):
        session, near = spell_body_session(spell_id="cure_light_wounds", caster=CLERIC)
        refused_without_change(
            session,
            TakeTacticalAction(
                action=TacticalAction(
                    character_id=CLERIC,
                    action="cast",
                    spell_id="cure_light_wounds",
                    spell_mode="harm",
                    reversed=True,
                    targets=(near,),
                )
            ),
            "magic.cast.out_of_range",
        )

    def test_a_spell_that_deals_no_damage_cant_name_a_body(self):
        session, near = spell_body_session(spell_id="cure_light_wounds", caster=CLERIC)
        session.battle.grid.round.declarations[CLERIC] = TacticalDeclaration(
            character_id=CLERIC, spell_id="cure_light_wounds"
        )
        put(session, cleric=(3, 1))
        rejection = refused_without_change(
            session,
            TakeTacticalAction(
                action=TacticalAction(
                    character_id=CLERIC,
                    action="cast",
                    spell_id="cure_light_wounds",
                    spell_mode="heal",
                    targets=(near,),
                )
            ),
            "tactical.target.unknown",
        )
        assert rejection.params == {"character": CLERIC, "target": near}

    def test_a_body_out_of_range_is_refused(self):
        session, near = spell_body_session()
        stand(session, near, (35, 0))
        refused_without_change(session, missile(targets=(near,)), "magic.cast.out_of_range")

    def test_a_body_out_of_the_caster_s_line_of_sight_is_refused(self):
        session, near = spell_body_session(field=WALL_AT_10)
        stand(session, near, (12, 0))
        assert near in {body.id for body in session.view(Visibility.PLAYER).encounter.tactical.bodies}
        refused_without_change(session, missile(targets=(near,)), "tactical.action.out_of_sight")

    def test_a_body_the_view_doesnt_list_gets_the_code_of_an_id_that_names_nobody(self):
        """A fled group's bodies aren't in the view, so a spell can't name one, and the preview offers none."""
        from osrlib.crawl.tactical import preview_tactical_turn

        session, near = spell_body_session()
        session.encounter.groups[0].fled = True
        assert near not in {body.id for body in session.view(Visibility.PLAYER).encounter.tactical.bodies}

        body = refused_without_change(session, missile(targets=(near,)), "tactical.target.unknown")
        nobody = refused_without_change(session, missile(targets=("monster-9999",)), "tactical.target.unknown")

        assert body.params == {"character": MAGIC_USER, "target": near}
        assert nobody.params == {"character": MAGIC_USER, "target": "monster-9999"}
        (option,) = [option for option in preview_tactical_turn(session, MAGIC_USER).magic if option.action == "cast"]
        assert near not in option.targets


class TestTheSpellPreviewsAtABody:
    def test_the_turn_preview_offers_the_body_to_a_damaging_spell(self):
        from osrlib.crawl.tactical import preview_tactical_turn

        session, near = spell_body_session()

        (option,) = [option for option in preview_tactical_turn(session, MAGIC_USER).magic if option.action == "cast"]

        assert near in option.targets
        assert session.execute(missile(targets=(near,))).accepted

    def test_the_turn_preview_offers_no_body_to_a_spell_that_deals_no_damage(self):
        from osrlib.crawl.tactical import preview_tactical_turn

        session, near = spell_body_session(spell_id="cure_light_wounds", caster=CLERIC)
        put(session, cleric=(3, 1))

        options = {
            option.spell_mode: option.targets
            for option in preview_tactical_turn(session, CLERIC).magic
            if option.action == "cast"
        }

        assert near in options["harm"]
        assert all(near not in targets for mode, targets in options.items() if mode != "harm")

    def test_the_turn_preview_offers_no_body_out_of_the_caster_s_line_of_sight(self):
        from osrlib.crawl.tactical import preview_tactical_turn

        session, near = spell_body_session(field=WALL_AT_10)
        stand(session, near, (12, 0))

        (option,) = [option for option in preview_tactical_turn(session, MAGIC_USER).magic if option.action == "cast"]

        assert near not in option.targets

    @pytest.mark.parametrize("scroll", [False, True], ids=["memory", "scroll"])
    def test_the_area_preview_names_the_body_a_spell_names(self, scroll):
        """The preview lists the body, and the cast's events select that body, from memory or from a scroll."""
        from osrlib.crawl.tactical import preview_tactical_area

        session, near = spell_body_session()
        action = missile(targets=(near,)).action
        if scroll:
            instance = give(
                session, MAGIC_USER, "spell_scroll_1", state={"spell_list": "magic_user", "spells": ("magic_missile",)}
            )
            session.battle.grid.round.declarations[MAGIC_USER] = TacticalDeclaration(
                character_id=MAGIC_USER, item_id=instance.instance_id
            )
            action = action.model_copy(update={"action": "use_item", "item_id": instance.instance_id})

        area = preview_tactical_area(session, action)
        result = session.execute(TakeTacticalAction(action=action))

        assert area.rejections == () and area.affected == (near,)
        assert result.accepted, result.rejections
        (cast,) = [event for event in result.events if isinstance(event, SpellCastEvent)]
        assert cast.target_ids == area.affected

    def test_the_area_preview_refuses_an_unseen_body_with_the_command_s_code(self):
        from osrlib.crawl.tactical import preview_tactical_area

        session, near = spell_body_session(field=WALL_AT_10)
        stand(session, near, (12, 0))

        area = preview_tactical_area(session, missile(targets=(near,)).action)

        assert [rejection.code for rejection in area.rejections] == ["tactical.action.out_of_sight"]


def fire_ball_over(template: str, spell_id: str = "fire_ball"):
    """A fallen monster lying at (14, 0), the other standing at (30, 3), and the magic-user with `spell_id` declared."""
    session, near = spell_body_session(template=template, spell_id=spell_id)
    stand(session, near, (14, 0))
    return session, near


def blast(spell_id: str = "fire_ball") -> TacticalAction:
    toward = {"toward": (20, 0)} if spell_id == "lightning_bolt" else {}
    return TacticalAction(
        character_id=MAGIC_USER, action="cast", spell_id=spell_id, spell_mode="damage", aim=(14, 0), **toward
    )


class TestAnAreaOverABody:
    """An area on the grid covers a body as an area aimed at a group does in an abstract battle."""

    def test_a_fire_ball_burns_a_troll_s_body_with_no_saving_throw(self):
        session, near = fire_ball_over("troll")

        result = session.execute(TakeTacticalAction(action=blast()))

        assert result.accepted, result.rejections
        (burn,) = dealt_to(result.events, near)
        assert "fire" in burn.keys and burn.non_regenerable
        assert near not in saves(result.events)

    def test_a_lightning_bolt_passes_over_a_troll_s_body(self):
        session, near = fire_ball_over("troll", "lightning_bolt")

        result = session.execute(TakeTacticalAction(action=blast("lightning_bolt")))

        assert result.accepted, result.rejections
        assert not [event for event in result.events if getattr(event, "target_id", None) == near]

    def test_a_fire_ball_passes_over_an_ordinary_corpse(self):
        session, near = fire_ball_over("goblin")

        result = session.execute(TakeTacticalAction(action=blast()))

        assert result.accepted, result.rejections
        assert not [event for event in result.events if getattr(event, "target_id", None) == near]

    def test_a_scroll_of_fire_ball_burns_a_troll_s_body(self):
        session, near = fire_ball_over("troll")
        scroll = give(
            session, MAGIC_USER, "spell_scroll_1", state={"spell_list": "magic_user", "spells": ("fire_ball",)}
        )
        session.battle.grid.round.declarations[MAGIC_USER] = TacticalDeclaration(
            character_id=MAGIC_USER, item_id=scroll.instance_id, spell_id="fire_ball"
        )

        result = act(
            session,
            MAGIC_USER,
            "use_item",
            item_id=scroll.instance_id,
            spell_id="fire_ball",
            spell_mode="damage",
            aim=(14, 0),
        )

        assert result.accepted, result.rejections
        (burn,) = dealt_to(result.events, near)
        assert burn.non_regenerable

    def test_a_wand_of_fire_balls_burns_a_troll_s_body(self):
        session, near = fire_ball_over("troll")
        wand = give(session, MAGIC_USER, "wand_of_fire_balls", charges_remaining=5, instance_id="magic-item-9101")
        session.battle.grid.round.declarations.pop(MAGIC_USER)

        result = act(session, MAGIC_USER, "use_item", item_id=wand.instance_id, aim=(14, 0))

        assert result.accepted, result.rejections
        (burn,) = dealt_to(result.events, near)
        assert burn.non_regenerable

    def test_the_area_preview_is_the_same_over_a_troll_s_body_and_a_goblin_s(self):
        """Which bodies an area's damage still counts against would tell the players that a body regenerates."""
        from osrlib.crawl.tactical import preview_tactical_area

        troll, _ = fire_ball_over("troll")
        goblin, _ = fire_ball_over("goblin")

        assert preview_tactical_area(troll, blast()) == preview_tactical_area(goblin, blast())

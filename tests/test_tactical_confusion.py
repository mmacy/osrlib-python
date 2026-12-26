"""Confused combatants in a tactical battle: the round's saving throws, and the turns the behaviour table takes (#843).

The tests force an outcome by attaching a *confusion* effect whose behaviour table holds only that outcome, and turn
the saving throw on or off with the params the spell itself carries. A rule that depends on the order of turns is
checked under each of the three orderings.
"""

import json

import pytest

from crawl_fixtures import build_party
from osrlib.core.character import party_to_document
from osrlib.core.clock import TimeUnit
from osrlib.core.combat import COMBAT_STREAM
from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.events import AttackRolledEvent, SavingThrowRolledEvent, SpellCastEvent, Visibility
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MAGIC_STREAM, MemorizedSpell
from osrlib.core.tactical import Battlefield, Facing
from osrlib.crawl.commands import (
    DeclareTacticalRound,
    EndTacticalTurn,
    EngageBattle,
    EnterDungeon,
    MoveCombatant,
    ReadyItem,
    SessionMode,
    SpawnMonsters,
    TacticalAction,
    TacticalDeclaration,
    TakeTacticalAction,
    TurnParty,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.events import CombatantMovedEvent, DeclarationDroppedEvent, SpellDeclaredEvent
from osrlib.crawl.session import GameSession
from osrlib.crawl.tactical import preview_tactical_turn
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game, session_state
from test_tactical_battle import (
    ALL_RULESETS,
    CLERIC,
    FIGHTER,
    INDIVIDUAL,
    MAGIC_USER,
    PHASES,
    RULESET_IDS,
    SIDE_RULESETS,
    THIEF,
    acting,
    corridor_adventure,
    finish_round,
    monster_ids,
    put,
    refused_without_change,
    stream_state,
    where,
)
from test_tactical_magic import HALL, cast, casting, copies, magic_session, open_round, stand, until_acting
from test_tactical_monsters import npc_session

OTHER = "attack_caster_group"
OWN = "attack_own_group"
NOTHING = "no_action"
FREE_READYING = Ruleset(combat_mode="tactical", readying_takes_action=False)
MEMBERS = (FIGHTER, THIEF, CLERIC, MAGIC_USER)
ordering = pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)


def confuse(session, combatant_id: str, outcome: str = NOTHING, *, saves: bool = False, rounds: int = 12) -> str:
    """Attach a confusion whose every behaviour roll gives `outcome`, and return its effect's id.

    With `saves`, the creature makes the round's saving throw whatever its Hit Dice.
    """
    definition = EffectDefinition(
        kind="confusion",
        condition=Condition.CONFUSED,
        duration_unit=TimeUnit.ROUND,
        duration_amount=rounds,
        dispellable=True,
        params={
            "behaviour_dice": "2d6",
            "behaviour_table": (f"2-12:{outcome}",),
            "resave_category": "spells",
            "resave_hd_min_count": 0 if saves else 99,
            "resave_at_hd_count_2_with_bonus": False,
        },
    )
    effect, _ = session.ledger.attach(
        definition, combatant_id, clock=session.clock, allocator=session.allocator, registry=session.registry()
    )
    return effect.effect_id


def tough(session, hit_points: int = 500) -> None:
    for creature in [*session.party.members, *(session.combatant(monster_id) for monster_id in monster_ids(session))]:
        creature.max_hp = creature.current_hp = hit_points


def battle(ruleset=PHASES, **kwargs):
    session = magic_session(ruleset, **kwargs)
    tough(session)
    return session


def attacks(events, attacker_id: str) -> list[AttackRolledEvent]:
    return [event for event in events if isinstance(event, AttackRolledEvent) and event.attacker_id == attacker_id]


def moves(events, combatant_id: str) -> list[CombatantMovedEvent]:
    return [event for event in events if isinstance(event, CombatantMovedEvent) and event.combatant_id == combatant_id]


def saves(events, combatant_id: str) -> list[SavingThrowRolledEvent]:
    return [e for e in events if isinstance(e, SavingThrowRolledEvent) and e.target_id == combatant_id]


def play_round(session, *declarations: TacticalDeclaration) -> list:
    return [*open_round(session, *declarations), *finish_round(session)]


def turn_order(events) -> list[str]:
    return [event.combatant_id for event in events if event.code == "tactical.turn.ended"]


def reload(session):
    return load_game(json.loads(json.dumps(save_game(session))))


def saved_battle(ruleset, combatant_id: str, passed: bool, *, hold: bool):
    """A battle whose first round is open with the combatant's save made, or failed, and the round's opening events."""
    for seed in range(40):
        session = battle(ruleset, seed=seed, hold=hold)
        confuse(session, combatant_id, OWN, saves=True)
        events = open_round(session)
        (save,) = saves(events, combatant_id)
        if save.code.endswith("passed") == passed:
            return session, events
    raise AssertionError("no seed gave the save")


class TestTheRoundsSave:
    @ordering
    def test_a_member_who_makes_the_save_takes_orders(self, ruleset):
        session, _ = saved_battle(ruleset, FIGHTER, True, hold=True)
        assert session.battle.grid.round.free_will == [FIGHTER]
        until_acting(session, FIGHTER)
        result = session.execute(MoveCombatant(character_id=FIGHTER, path=((2, 0), (3, 0))))
        assert result.accepted, result.rejections
        assert has_condition(session.member(FIGHTER), Condition.CONFUSED)

    @ordering
    def test_a_member_who_fails_it_has_their_turn_taken(self, ruleset):
        session, events = saved_battle(ruleset, FIGHTER, False, hold=True)
        assert session.battle.grid.round.confusion_checked == [FIGHTER]
        assert session.battle.grid.round.free_will == []
        events = [*events, *finish_round(session)]
        assert len(attacks(events, FIGHTER)) == 1
        assert len(saves(events, FIGHTER)) == 1

    @ordering
    def test_a_monster_that_makes_the_save_attacks_the_party(self, ruleset):
        session, events = saved_battle(ruleset, "monster-0001", True, hold=False)
        events = [*events, *finish_round(session)]
        assert len(saves(events, "monster-0001")) == 1
        targets = {event.defender_id for event in attacks(events, "monster-0001")}
        assert targets <= set(MEMBERS)

    def test_the_save_is_made_again_each_round(self):
        session = battle()
        confuse(session, FIGHTER, saves=True)
        for _ in range(3):
            session.battle.monsters_hold_rounds = 1
            assert len(saves(play_round(session), FIGHTER)) == 1

    def test_a_creature_of_few_hit_dice_gets_none(self):
        session = battle()
        confuse(session, FIGHTER)
        before = stream_state(session, MAGIC_STREAM)
        events = play_round(session)
        assert saves(events, FIGHTER) == []
        assert stream_state(session, MAGIC_STREAM) == before

    def test_monsters_that_hold_make_no_save(self):
        session = battle(hold=True)
        confuse(session, "monster-0001", saves=True)
        assert saves(play_round(session), "monster-0001") == []

    @ordering
    def test_a_surprised_party_faces_monsters_that_save_and_act_by_the_table(self, ruleset):
        from osrlib.crawl._tactical_turns import _free_round

        session = battle(ruleset, hold=False)
        for monster_id in monster_ids(session):
            confuse(session, monster_id, OWN, saves=True)
        confuse(session, FIGHTER, OWN, saves=True)
        events = _free_round(session)
        assert saves(events, FIGHTER) == [] and attacks(events, FIGHTER) == []
        assert all(len(saves(events, monster_id)) == 1 for monster_id in monster_ids(session))
        assert session.battle.grid.round is None


class TestAConfusedMembersTurn:
    @ordering
    def test_the_orders_are_refused_and_the_turn_ends_by_itself(self, ruleset):
        session = battle(ruleset)
        confuse(session, FIGHTER)
        open_round(session)
        for _ in range(4):
            grid = session.battle.grid
            if grid.round is None:
                break
            assert FIGHTER not in acting(session)
            if FIGHTER not in grid.round.finished and ruleset is not INDIVIDUAL:
                code = "session.command.member_confused"
                for command in (
                    MoveCombatant(character_id=FIGHTER, path=((2, 0), (3, 0))),
                    TakeTacticalAction(action=TacticalAction(character_id=FIGHTER, action="hold")),
                    EndTacticalTurn(character_id=FIGHTER),
                ):
                    refused_without_change(session, command, code)
                preview = preview_tactical_turn(session, FIGHTER)
                assert not preview.magic
            assert session.execute(EndTacticalTurn()).accepted
        assert session.battle.grid.round is None

    @pytest.mark.parametrize("ruleset", SIDE_RULESETS, ids=RULESET_IDS[:2])
    def test_it_comes_after_the_members_the_players_direct(self, ruleset):
        session = battle(ruleset)
        confuse(session, FIGHTER)
        ended = [member_id for member_id in turn_order(play_round(session)) if member_id in MEMBERS]
        assert ended == [THIEF, CLERIC, MAGIC_USER, FIGHTER]

    def test_under_individual_initiative_it_comes_at_the_members_place(self):
        session = battle(INDIVIDUAL)
        confuse(session, FIGHTER)
        events = open_round(session)
        order = [entry for entry in session.battle.grid.round.order if entry in MEMBERS]
        events.extend(finish_round(session))
        assert [entry for entry in turn_order(events) if entry in MEMBERS] == order

    @ordering
    def test_no_action_leaves_the_member_where_they_stand(self, ruleset):
        session = battle(ruleset)
        confuse(session, FIGHTER, NOTHING)
        events = play_round(session)
        assert where(session, FIGHTER) == (2, 0)
        assert attacks(events, FIGHTER) == [] and moves(events, FIGHTER) == []

    @ordering
    def test_attacking_the_own_group_strikes_a_fellow_next_to_the_member(self, ruleset):
        session = battle(ruleset)
        confuse(session, FIGHTER, OWN)
        events = play_round(session)
        (blow,) = attacks(events, FIGHTER)
        assert blow.defender_id == THIEF
        assert moves(events, FIGHTER) == []

    @ordering
    def test_a_fellow_farther_off_is_walked_to_and_struck(self, ruleset):
        session = battle(ruleset)
        put(session, fighter=(2, 0), thief=(6, 3), cleric=(6, 2), magic_user=(7, 3))
        for index, monster_id in enumerate(monster_ids(session)):
            stand(session, monster_id, (11, index))
        confuse(session, FIGHTER, OWN)
        events = play_round(session)
        assert len(moves(events, FIGHTER)) == 1
        (blow,) = attacks(events, FIGHTER)
        assert blow.defender_id in {THIEF, CLERIC}

    @ordering
    def test_attacking_the_other_side_walks_to_the_nearest_monster_and_strikes_it(self, ruleset):
        session = battle(ruleset)
        confuse(session, FIGHTER, OTHER)
        events = play_round(session)
        (blow,) = attacks(events, FIGHTER)
        assert blow.defender_id == "monster-0001"
        assert where(session, FIGHTER)[0] == 5

    def test_a_target_out_of_the_walks_reach_is_approached_and_not_struck(self):
        session = battle(field=HALL)
        for index, monster_id in enumerate(monster_ids(session)):
            stand(session, monster_id, (38, index))
        confuse(session, FIGHTER, OTHER)
        events = play_round(session)
        assert where(session, FIGHTER)[0] > 2
        assert attacks(events, FIGHTER) == []

    def test_a_member_in_melee_doesnt_walk_away_to_strike_a_fellow(self):
        session = battle()
        put(session, fighter=(5, 0), thief=(2, 3), cleric=(1, 3), magic_user=(0, 3))
        confuse(session, FIGHTER, OWN)
        events = play_round(session)
        assert where(session, FIGHTER) == (5, 0)
        assert attacks(events, FIGHTER) == []

    def test_a_target_no_walk_leads_to_leaves_the_member_standing(self):
        walls = ("4,0:west", "4,1:west", "4,2:west", "4,3:west")
        session = battle(field=Battlefield(width=12, height=4, walls=walls, exits=("0,1:west",)))
        confuse(session, FIGHTER, OTHER)
        events = play_round(session)
        assert where(session, FIGHTER) == (2, 0)
        assert attacks(events, FIGHTER) == []

    def test_a_blinded_member_neither_walks_nor_strikes(self):
        session = battle()
        confuse(session, FIGHTER, OWN)
        session.ledger.attach(
            EffectDefinition(kind="blindness", condition=Condition.BLIND),
            FIGHTER,
            clock=session.clock,
            allocator=session.allocator,
            registry=session.registry(),
        )
        events = play_round(session)
        assert where(session, FIGHTER) == (2, 0) and attacks(events, FIGHTER) == []

    def test_an_invisible_fellow_isnt_a_target(self):
        session = battle()
        put(session, fighter=(2, 0), thief=(2, 1), cleric=(11, 3), magic_user=(11, 2))
        for index, monster_id in enumerate(monster_ids(session)):
            stand(session, monster_id, (0, 2 + index))
        session.ledger.attach(
            EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE),
            THIEF,
            clock=session.clock,
            allocator=session.allocator,
            registry=session.registry(),
        )
        confuse(session, FIGHTER, OWN)
        assert {event.defender_id for event in attacks(play_round(session), FIGHTER)} <= {CLERIC, MAGIC_USER}

    def test_the_fellow_struck_turns_to_face_the_blow(self):
        session = battle()
        # The fighter strikes from the thief's side, not from behind.
        session.battle.grid.positions[THIEF] = session.battle.grid.positions[THIEF].model_copy(
            update={"facing": Facing.EAST}
        )
        put(session, fighter=(3, 1), thief=(2, 1), cleric=(0, 3), magic_user=(0, 2))
        confuse(session, FIGHTER, OWN)
        play_round(session)
        assert FIGHTER in session.battle.grid.struck_at.get(THIEF, [])

    def test_a_blow_that_ends_the_battle_ends_it(self):
        session = battle(count=1)
        stand(session, "monster-0001", (3, 0))
        for _ in range(60):
            if session.battle is None:
                return
            session.combatant("monster-0001").current_hp = 1
            session.battle.monsters_hold_rounds = 1
            if not has_condition(session.member(FIGHTER), Condition.CONFUSED):
                confuse(session, FIGHTER, OTHER)
            play_round(session)
        raise AssertionError("the confused fighter never hit")


class TestDeclarations:
    @ordering
    def test_what_a_confused_member_declared_is_void_and_not_announced(self, ruleset):
        session = battle(ruleset)
        confuse(session, MAGIC_USER)
        events = open_round(session, casting(spell_id="sleep"), TacticalDeclaration(character_id=FIGHTER))
        assert not [event for event in events if isinstance(event, SpellDeclaredEvent | DeclarationDroppedEvent)]
        assert MAGIC_USER not in session.battle.grid.round.declarations
        finish_round(session)
        assert copies(session, MAGIC_USER, "sleep") == 2

    def test_a_declared_retreat_isnt_posted_either(self):
        session = battle()
        put(session, fighter=(5, 0))
        confuse(session, FIGHTER)
        events = open_round(session, TacticalDeclaration(character_id=FIGHTER, move="retreat"))
        (opened,) = [event for event in events if event.code == "tactical.round.opened"]
        assert opened.moves == {}

    def test_a_guard_against_a_gaze_stays(self):
        session = battle(template="basilisk", count=1)
        confuse(session, FIGHTER)
        open_round(session, TacticalDeclaration(character_id=FIGHTER, gaze_defense="avert_eyes"))
        assert session.battle.grid.round.declarations[FIGHTER].gaze_defense == "avert_eyes"

    def test_a_spell_announced_before_confusion_took_hold_is_dropped(self):
        session = battle()
        open_round(session, casting(spell_id="sleep"))
        confuse(session, MAGIC_USER)
        result = session.execute(EndTacticalTurn(character_id=THIEF))
        (dropped,) = [event for event in result.events if isinstance(event, DeclarationDroppedEvent)]
        assert (dropped.character_id, dropped.cause, dropped.spell_id) == (MAGIC_USER, "confused", "sleep")
        assert format_message(dropped) == f"{MAGIC_USER} gives up casting sleep in confusion."
        assert MAGIC_USER not in acting(session)
        finish_round(session)
        assert copies(session, MAGIC_USER, "sleep") == 2


class TestConfusionThatLandsInTheRound:
    @ordering
    def test_a_member_who_has_acted_keeps_the_turn_they_took(self, ruleset):
        session = battle(ruleset)
        open_round(session)
        until_acting(session, FIGHTER)
        assert session.execute(EndTacticalTurn(character_id=FIGHTER)).accepted
        assert session.battle.grid.round is not None, "precondition: the fighter didn't act last"
        confuse(session, FIGHTER, OWN)
        assert attacks(finish_round(session), FIGHTER) == []

    @ordering
    def test_a_member_yet_to_act_loses_the_turn_to_the_table(self, ruleset):
        session = battle(ruleset)
        open_round(session)
        first, *_, last = [entry for entry in session.battle.grid.round.order if entry in MEMBERS]
        until_acting(session, first)
        confuse(session, last, OWN)
        # The next accepted command settles the order, as the cast that confuses a member would.
        result = session.execute(EndTacticalTurn(character_id=first))
        assert result.accepted, result.rejections
        assert last not in acting(session)
        events = [*result.events, *finish_round(session)]
        assert len(attacks(events, last)) == 1

    def test_a_member_who_has_walked_part_of_the_way_keeps_the_movement_left(self):
        session = battle(field=HALL)
        for index, monster_id in enumerate(monster_ids(session)):
            stand(session, monster_id, (38, index))
        open_round(session)
        assert session.execute(MoveCombatant(character_id=FIGHTER, path=((2, 0), (3, 0), (4, 0)))).accepted
        spent = session.battle.grid.round.movement_spent[FIGHTER]
        left = session.view(Visibility.PLAYER).encounter.tactical.movement_left[FIGHTER]
        confuse(session, FIGHTER, OTHER)
        assert session.execute(EndTacticalTurn(character_id=THIEF)).accepted
        (moved,) = moves(finish_round(session), FIGHTER)
        assert moved.cost <= left and spent > 0

    def test_the_party_can_confuse_the_monsters_with_the_spell(self):
        session = battle(template="ogre", count=3, hold=False, field=HALL)
        for index, monster_id in enumerate(monster_ids(session)):
            stand(session, monster_id, (12 + index, 1))
        events = open_round(session, casting(spell_id="confusion"))
        until_acting(session, MAGIC_USER)
        result = cast(session, "confusion", "confuse", aim=(13, 1))
        assert result.accepted, result.rejections
        assert [event for event in result.events if isinstance(event, SpellCastEvent)]
        confused = [m for m in monster_ids(session) if has_condition(session.combatant(m), Condition.CONFUSED)]
        assert confused
        events = [*result.events, *finish_round(session)]
        if session.battle is not None:
            events.extend(play_round(session))
        # An ogre has 4+1 Hit Dice, so each confused one saves.
        assert all(saves(events, monster_id) for monster_id in confused)


class TestConfusedMonsters:
    @ordering
    def test_attacking_its_own_group_strikes_a_fellow_monster(self, ruleset):
        session = battle(ruleset, hold=False)
        put(session, fighter=(0, 0), thief=(0, 1), cleric=(0, 2), magic_user=(0, 3))
        confuse(session, "monster-0001", OWN)
        events = play_round(session)
        (blow,) = attacks(events, "monster-0001")
        assert blow.defender_id == "monster-0002"
        assert "monster-0001" not in session.battle.fought_in_melee

    @ordering
    def test_attacking_the_casters_group_walks_and_strikes_one_member(self, ruleset):
        session = battle(ruleset, hold=False)
        confuse(session, "monster-0001", OTHER)
        (blow,) = attacks(play_round(session), "monster-0001")
        assert blow.defender_id in MEMBERS

    @ordering
    def test_no_action_leaves_it_where_it_stands(self, ruleset):
        session = battle(ruleset, hold=False)
        confuse(session, "monster-0001", NOTHING)
        events = play_round(session)
        assert where(session, "monster-0001") == (6, 0)
        assert attacks(events, "monster-0001") == []

    def test_one_alone_in_its_group_has_nobody_of_its_own_to_attack(self):
        session = battle(count=1, hold=False)
        confuse(session, "monster-0001", OWN)
        assert attacks(play_round(session), "monster-0001") == []

    def test_a_blow_between_unseen_monsters_goes_to_the_referee_alone(self):
        session = battle(hold=False)
        for monster_id in monster_ids(session):
            session.ledger.attach(
                EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE),
                monster_id,
                clock=session.clock,
                allocator=session.allocator,
                registry=session.registry(),
            )
        confuse(session, "monster-0001", OTHER, saves=True)
        events = open_round(session)
        assert all(event.visibility is Visibility.REFEREE for event in saves(events, "monster-0001"))

    @ordering
    def test_confused_npc_adventurers_act_by_the_table(self, ruleset):
        session = npc_session(ruleset)
        band = monster_ids(session)
        for npc_id in band:
            confuse(session, npc_id, OWN)
        events = open_round(session)
        assert session.battle.grid.round.npc_casts == {}
        events.extend(finish_round(session))
        blows = [event for npc_id in band for event in attacks(events, npc_id)]
        assert blows and all(event.defender_id in band for event in blows)
        assert all(len(attacks(events, npc_id)) <= 1 for npc_id in band)


class TestARoundInWhichEverybodyIsConfused:
    @ordering
    @pytest.mark.parametrize("outcome", [OTHER, OWN, NOTHING])
    def test_it_plays_out_when_it_opens(self, ruleset, outcome):
        session = battle(ruleset, hold=False)
        for combatant_id in (*MEMBERS, *monster_ids(session)):
            confuse(session, combatant_id, outcome)
        for _ in range(3):
            started = session.clock.rounds
            events = open_round(session)
            assert session.battle.grid.round is None
            assert "tactical.round.ended" in [event.code for event in events]
            assert session.clock.rounds == started + 1

    @ordering
    def test_ending_the_turn_without_a_name_always_works(self, ruleset):
        session = battle(ruleset, hold=False)
        for member_id in MEMBERS[:3]:
            confuse(session, member_id, OWN)
        play_round(session)


class TestConfusionThatEnds:
    @ordering
    def test_a_member_whose_confusion_expired_takes_orders_next_round(self, ruleset):
        session = battle(ruleset)
        confuse(session, FIGHTER, rounds=1)
        play_round(session)
        session.battle.monsters_hold_rounds = 1
        assert not has_condition(session.member(FIGHTER), Condition.CONFUSED)
        open_round(session)
        until_acting(session, FIGHTER)

    def test_a_member_cured_before_their_turn_takes_orders_in_the_round(self):
        session = battle()
        effect_id = confuse(session, FIGHTER)
        open_round(session)
        assert FIGHTER not in acting(session)
        session.ledger.release(effect_id, registry=session.registry())
        assert session.execute(EndTacticalTurn(character_id=THIEF)).accepted
        assert FIGHTER in acting(session)
        assert session.execute(MoveCombatant(character_id=FIGHTER, path=((2, 0), (3, 0)))).accepted


class TestReadying:
    def test_a_member_with_free_will_readies_and_one_without_is_refused(self):
        for passed in (True, False):
            session, _ = saved_battle(FREE_READYING, FIGHTER, passed, hold=True)
            assert (FIGHTER in acting(session)) == passed
            result = session.execute(ReadyItem(character_id=FIGHTER, item_id="sword"))
            assert "session.command.wrong_mode" not in [rejection.code for rejection in result.rejections]
            refused = "session.command.member_confused" in [r.code for r in result.rejections]
            assert refused != passed


class TestSavesAndReplays:
    @ordering
    def test_a_save_in_the_round_plays_on_the_same(self, ruleset):
        session = battle(ruleset, hold=False)
        confuse(session, FIGHTER, OWN, saves=True)
        confuse(session, "monster-0001", OWN, saves=True)
        for _ in range(3):
            open_round(session)
            while session.battle is not None and session.battle.grid.round is not None:
                loaded = reload(session)
                assert session_state(loaded) == session_state(session)
                first, second = session.execute(EndTacticalTurn()), loaded.execute(EndTacticalTurn())
                assert first == second
                assert session_state(loaded) == session_state(session)

    def test_a_round_saved_without_the_fields_loads_and_goes_on(self):
        session = battle()
        open_round(session)
        confuse(session, FIGHTER, OWN)
        document = json.loads(json.dumps(save_game(session)))
        round_ = document["payload"]["run"]["battle"]["grid"]["round"]
        del round_["confusion_checked"], round_["free_will"]
        loaded = load_game(document)
        assert FIGHTER in acting(loaded)
        finish_round(loaded)

    def old_round(self, ruleset):
        """A round saved without the fields, in which the magic-user declared a spell and was confused before acting."""
        session = battle(ruleset)
        open_round(session, casting(spell_id="fire_ball"))
        until_acting(session, MAGIC_USER)
        confuse(session, MAGIC_USER, OWN)
        document = json.loads(json.dumps(save_game(session)))
        round_ = document["payload"]["run"]["battle"]["grid"]["round"]
        del round_["confusion_checked"], round_["free_will"]
        loaded = load_game(document)
        assert MAGIC_USER in acting(loaded)
        return loaded

    @ordering
    @pytest.mark.parametrize("order", ["cast", "end", "end_all"])
    def test_an_older_rounds_confused_caster_drops_the_cast_and_acts_by_the_table(self, ruleset, order):
        session = self.old_round(ruleset)
        if order == "cast":
            result = cast(session, "fire_ball", "damage", aim=(9, 0))
        else:
            result = session.execute(EndTacticalTurn(character_id=MAGIC_USER if order == "end" else None))
        assert result.accepted, result.rejections
        (dropped,) = [event for event in result.events if isinstance(event, DeclarationDroppedEvent)]
        assert (dropped.character_id, dropped.cause) == (MAGIC_USER, "confused")
        events = [*result.events, *finish_round(session)]
        assert len(attacks(events, MAGIC_USER)) == 1
        assert turn_order(events).count(MAGIC_USER) == 1
        assert copies(session, MAGIC_USER, "fire_ball") == 2

    @ordering
    def test_an_older_rounds_confused_member_moves_only_with_the_save_made(self, ruleset):
        outcomes = set()
        for seed in range(6, 30):
            session = battle(ruleset, seed=seed)
            open_round(session)
            until_acting(session, FIGHTER)
            confuse(session, FIGHTER, NOTHING, saves=True)
            result = session.execute(MoveCombatant(character_id=FIGHTER, path=((2, 0), (3, 0))))
            assert result.accepted, result.rejections
            (save,) = saves(result.events, FIGHTER)
            passed = save.code.endswith("passed")
            assert (where(session, FIGHTER) == (3, 0)) == passed
            assert (FIGHTER in acting(session)) == passed
            outcomes.add(passed)
        assert outcomes == {True, False}

    @pytest.mark.parametrize(
        ("edit", "message"),
        [
            ({"confusion_checked": ["nobody"]}, "confusion_checked"),
            ({"free_will": [FIGHTER]}, "free will"),
        ],
    )
    def test_a_save_that_contradicts_itself_is_refused(self, edit, message):
        session = battle()
        open_round(session)
        document = json.loads(json.dumps(save_game(session)))
        document["payload"]["run"]["battle"]["grid"]["round"].update(edit)
        with pytest.raises(ContentValidationError, match=message):
            load_game(document)


def confusion_battle(ruleset):
    """Play a battle by commands alone in which the magic-user confuses goblins and members alike."""
    session = GameSession.new(confusing_party(), corridor_adventure(), seed=4, ruleset=ruleset)
    session.execute(EnterDungeon(dungeon_id="crypt"))
    session.execute(TurnParty(facing=Direction.EAST))
    session.execute(SpawnMonsters(template_id="goblin", count_fixed=4, distance_feet=20))
    if session.mode is SessionMode.ENCOUNTER:
        session.execute(EngageBattle())
    done = False
    for _ in range(120):
        if session.mode is not SessionMode.TACTICAL:
            break
        if session.battle.grid.round is None:
            declarations = () if done else (casting(spell_id="confusion"),)
            assert session.execute(DeclareTacticalRound(declarations=declarations)).accepted
            continue
        if not done and MAGIC_USER in acting(session) and MAGIC_USER in session.battle.grid.round.declarations:
            # The area is centered on the fighter, so it catches the whole party and the goblins near it.
            if cast(session, "confusion", "confuse", aim=where(session, FIGHTER)).accepted:
                done = True
                continue
        assert session.execute(EndTacticalTurn()).accepted
    assert done
    return session


def confusing_party():
    party = build_party()
    for member in party.members:
        member.max_hp = member.current_hp = 60
    party.members[3].memorized_spells = [MemorizedSpell(spell_id="confusion")] * 9
    return party


class TestAScriptedBattle:
    @pytest.mark.slow
    @ordering
    def test_the_command_log_replays_and_a_save_at_every_boundary_plays_on(self, ruleset):
        session = confusion_battle(ruleset)
        assert has_acted_by_the_table(session)
        log = session.command_log
        document = party_to_document(confusing_party().members)
        replayed = replay_game(4, document, corridor_adventure(), ruleset, log)
        assert session_state(replayed) == session_state(session)
        for index in range(0, len(log), max(1, len(log) // 12)):
            restored = reload(replay_game(4, document, corridor_adventure(), ruleset, log[:index]))
            for entry in log[index:]:
                assert restored.execute(entry).accepted, (index, entry.command_type)
            assert session_state(restored) == session_state(session), index


def has_acted_by_the_table(session) -> bool:
    return any(isinstance(event, AttackRolledEvent) and event.attacker_id in MEMBERS for event in session.event_log)


class TestDraws:
    def test_an_order_refused_for_confusion_draws_nothing(self):
        session = battle()
        confuse(session, FIGHTER)
        open_round(session)
        before = stream_state(session, COMBAT_STREAM)
        refused_without_change(
            session,
            TakeTacticalAction(action=TacticalAction(character_id=FIGHTER, action="hold")),
            "session.command.member_confused",
        )
        assert stream_state(session, COMBAT_STREAM) == before

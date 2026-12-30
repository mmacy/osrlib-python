"""Magic and items on the grid: declared casts, disruption, targeting by squares, areas, items, turning, and waking.

The battles are fought on battlefields the tests supply with `SetBattlefield`, and the tests stand combatants where a
rule needs them by writing `session.battle.grid.positions`, as the skeleton's and the attacks' tests do. Spells are put
in a member's memory directly, and magic items into a member's pack, so each test sets up only what its rule reads.
"""

import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from osrlib.core.character import party_to_document
from osrlib.core.effects import ActiveCondition, Condition, EffectDefinition
from osrlib.core.events import (
    AttackRolledEvent,
    ConditionGainedEvent,
    DamageDealtEvent,
    SavingThrowRolledEvent,
    SpellCastEvent,
    SpellDisruptedEvent,
    TargetsSelectedEvent,
    Visibility,
)
from osrlib.core.items import MagicItemInstance
from osrlib.core.spells import MemorizedSpell
from osrlib.core.tables import ReactionResult
from osrlib.core.tactical import Battlefield, area_squares
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl._party_location import _cell_ref
from osrlib.crawl._tactical_battle import _seen_monsters
from osrlib.crawl._tactical_magic import _area_place, _Cast, _grid_cast_targets
from osrlib.crawl.commands import (
    BattleDeclaration,
    DeclareTacticalRound,
    EndTacticalTurn,
    EngageBattle,
    EnterDungeon,
    EquipItem,
    GrantItem,
    MoveCombatant,
    SessionMode,
    SetBattlefield,
    SetOut,
    SpawnMonsters,
    SpawnNpcParty,
    TacticalAction,
    TacticalDeclaration,
    TakeTacticalAction,
    TurnParty,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.events import SpellDeclaredEvent, player_copy
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, replay_game, save_game, session_state
from test_hand_off import play
from test_tactical_attacks import toughen
from test_tactical_battle import (
    ALL_RULESETS,
    CLERIC,
    COMBATANTS,
    FIGHTER,
    INDIVIDUAL,
    MAGIC_USER,
    PHASES,
    RULESET_IDS,
    THIEF,
    GameSession_new,
    corridor_adventure,
    corridor_session,
    finish_round,
    monster_ids,
    put,
    refused_without_change,
    where,
)
from test_travel import start

ROOM = Battlefield(width=12, height=4, exits=("0,1:west", "0,2:west"))
"""An open room 60' by 20' with a way out on its west side."""

HALL = Battlefield(width=40, height=4, exits=("0,1:west",))
"""A hall 200' long, for ranges past the room's length."""

MEMORY = {
    MAGIC_USER: (
        "sleep",
        "fire_ball",
        "lightning_bolt",
        "web",
        "charm_person",
        "hold_person_mu",
        "confusion",
        "haste",
        "invisibility",
        "light_mu",
        "protection_from_evil_10_radius_mu",
        "dispel_magic",
    ),
    CLERIC: ("cure_light_wounds", "bless", "silence_15_radius"),
}
"""The spells each caster holds in memory, two copies of each, whatever their level."""


def magic_session(ruleset=PHASES, *, template="goblin", count=2, field=ROOM, hold=True, seed=5, staff=False):
    """A session in a tactical battle on `field`, the casters' memories full, the monsters held for the first round.

    With `staff`, the magic-user wields an identified staff of striking, `magic-item-9001`, with 5 charges.
    """
    session = GameSession_new(ruleset, seed)
    if staff:
        give(session, MAGIC_USER, "staff_of_striking", charges_remaining=5)
    for member_id, item_id in ((MAGIC_USER, "magic-item-9001" if staff else "dagger"), (FIGHTER, "sword")):
        if not item_id.startswith("magic-item-"):
            assert session.execute(GrantItem(character_id=member_id, item_id=item_id)).accepted
        result = session.execute(EquipItem(character_id=member_id, item_id=item_id))
        assert result.accepted, result.rejections
    for member_id, spells in MEMORY.items():
        session.member(member_id).memorized_spells = [
            MemorizedSpell(spell_id=spell_id) for spell_id in spells for _ in range(2)
        ]
    instances = session.spawn(template, count)
    encounter_module.start_encounter(
        session,
        groups=[(template, instances)],
        kind="spawned",
        distance_feet=40,
        monsters_roll_surprise=False,
        party_aware=True,
        pinned_stance=ReactionResult.HOSTILE,
    )
    result = session.execute(SetBattlefield(battlefield=field, party_anchor=(2, 1), monster_anchor=(9, 1)))
    assert result.accepted, result.rejections
    assert session.execute(EngageBattle()).accepted
    assert session.mode is SessionMode.TACTICAL
    if hold:
        session.battle.monsters_hold_rounds = 1
    put(session, fighter=(2, 0), thief=(2, 1), cleric=(2, 2), magic_user=(2, 3))
    for index, monster_id in enumerate(monster_ids(session)):
        stand(session, monster_id, (6 + index, 0))
    return session


def stand(session, combatant_id: str, square) -> None:
    put(session, **{combatant_id.replace("-", "_"): square})


def open_round(session, *declarations: TacticalDeclaration) -> list:
    result = session.execute(DeclareTacticalRound(declarations=declarations))
    assert result.accepted, result.rejections
    return list(result.events)


def casting(member_id: str = MAGIC_USER, spell_id: str = "fire_ball", **fields) -> TacticalDeclaration:
    return TacticalDeclaration(character_id=member_id, spell_id=spell_id, **fields)


def act(session, member_id: str, action: str, **fields):
    return session.execute(TakeTacticalAction(action=TacticalAction(character_id=member_id, action=action, **fields)))


def cast(session, spell_id: str, mode: str, member_id: str = MAGIC_USER, **fields):
    return act(session, member_id, "cast", spell_id=spell_id, spell_mode=mode, **fields)


def refuse(session, member_id: str, action: str, code: str, **fields):
    return refused_without_change(
        session, TakeTacticalAction(action=TacticalAction(character_id=member_id, action=action, **fields)), code
    )


def until_acting(session, member_id: str) -> None:
    """End the turns of the members ahead of `member_id` in the order, while the monsters are held."""
    for _ in range(4):
        acting = session.view(Visibility.PLAYER).encounter.tactical.acting
        if member_id in acting:
            return
        assert session.execute(EndTacticalTurn(character_id=acting[0])).accepted
    raise AssertionError("the member's turn never came")


def copies(session, member_id: str, spell_id: str) -> int:
    return sum(1 for copy in session.member(member_id).memorized_spells if copy.spell_id == spell_id)


def hit_ids(result) -> set[str]:
    """The ids of the creatures a cast or a use made a saving throw for or dealt damage to."""
    return {
        event.target_id
        for event in result.events
        if isinstance(event, (SavingThrowRolledEvent, DamageDealtEvent, ConditionGainedEvent))
    }


def enchant(session, target_ref: str, definition: EffectDefinition) -> None:
    """Attach an effect to a creature or a cell, as a spell or a burning flask would."""
    session.ledger.attach(
        definition, target_ref, clock=session.clock, allocator=session.allocator, registry=session.registry()
    )


def give(session, member_id: str, template_id: str, *, instance_id: str = "magic-item-9001", **fields):
    instance = MagicItemInstance(instance_id=instance_id, template_id=template_id, identified=True, **fields)
    session.member(member_id).inventory.items.append(instance)
    return instance


# ---------------------------------------------------------------------- declarations


class TestDeclaringACast:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_declared_spell_is_posted_and_cast_on_the_casters_turn(self, ruleset):
        session = magic_session(ruleset)
        events = open_round(session, casting(spell_id="sleep"))
        declared = [event for event in events if isinstance(event, SpellDeclaredEvent)]
        assert [(event.caster_id, event.spell_id) for event in declared] == [(MAGIC_USER, "sleep")]
        until_acting(session, MAGIC_USER)
        result = cast(session, "sleep", "hd_budget", targets=(monster_ids(session)[0],))
        assert result.accepted, result.rejections
        assert any(isinstance(event, SpellCastEvent) for event in result.events)
        assert copies(session, MAGIC_USER, "sleep") == 1

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_cast_that_wasnt_declared_is_refused(self, ruleset):
        session = magic_session(ruleset)
        open_round(session)
        until_acting(session, MAGIC_USER)
        rejection = refuse(
            session,
            MAGIC_USER,
            "cast",
            "tactical.cast.undeclared",
            spell_id="sleep",
            targets=(monster_ids(session)[0],),
        )
        assert rejection.params == {"character": MAGIC_USER, "spell": "sleep"}

    def test_a_cast_of_another_spell_or_form_than_the_declared_one_is_refused(self):
        session = magic_session()
        open_round(session, casting(spell_id="sleep"))
        until_acting(session, MAGIC_USER)
        refuse(session, MAGIC_USER, "cast", "tactical.cast.undeclared", spell_id="fire_ball", aim=(6, 1))
        refuse(session, MAGIC_USER, "cast", "tactical.cast.undeclared", spell_id="sleep", reversed=True)

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_declared_caster_cant_move(self, ruleset):
        session = magic_session(ruleset)
        open_round(session, casting())
        until_acting(session, MAGIC_USER)
        rejection = refused_without_change(
            session, MoveCombatant(character_id=MAGIC_USER, path=((2, 3), (3, 3))), "tactical.move.casting"
        )
        assert rejection.params == {"character": MAGIC_USER}

    def test_a_declared_caster_takes_no_other_action_but_may_hold_and_keeps_the_spell(self):
        session = magic_session()
        stand(session, monster_ids(session)[0], (3, 3))
        open_round(session, casting())
        until_acting(session, MAGIC_USER)
        refuse(session, MAGIC_USER, "attack", "tactical.action.casting", targets=(monster_ids(session)[0],))
        refuse(session, MAGIC_USER, "hide", "tactical.action.casting")
        assert act(session, MAGIC_USER, "hold").accepted
        assert copies(session, MAGIC_USER, "fire_ball") == 2

    @pytest.mark.parametrize(
        ("declaration", "code"),
        [
            (
                TacticalDeclaration(character_id=MAGIC_USER, spell_id="sleep", move="retreat"),
                "battle.declaration.cast_cannot_move",
            ),
            (
                TacticalDeclaration(character_id=MAGIC_USER, spell_id="sleep", weapon_id="dagger"),
                "tactical.declaration.cast_with_weapon",
            ),
            (TacticalDeclaration(character_id=MAGIC_USER, spell_id="no_such_spell"), "magic.cast.unknown_spell"),
            (
                TacticalDeclaration(character_id=MAGIC_USER, spell_id="sleep", reversed=True),
                "magic.cast.not_reversible",
            ),
            (TacticalDeclaration(character_id=MAGIC_USER, spell_id="magic_missile"), "magic.cast.not_memorized"),
            (TacticalDeclaration(character_id=FIGHTER, spell_id="sleep"), "magic.cast.not_memorized"),
            (
                TacticalDeclaration(character_id=MAGIC_USER, item_id="magic-item-0404"),
                "tactical.declaration.not_a_scroll",
            ),
        ],
    )
    def test_a_declaration_the_caster_cant_make_is_refused(self, declaration, code):
        session = magic_session()
        refused_without_change(session, DeclareTacticalRound(declarations=(declaration,)), code)

    def test_casting_comes_in_the_spells_phase_before_melee(self):
        session = magic_session(PHASES)
        target = monster_ids(session)[0]
        stand(session, target, (3, 0))
        open_round(session, casting(spell_id="sleep"))
        assert act(session, FIGHTER, "hold").accepted
        result = cast(session, "sleep", "hd_budget", targets=(target,))
        assert result.accepted, result.rejections
        assert session.battle.grid.round is None or session.battle.grid.round.phase in ("spells", None)

    def test_a_cast_after_a_melee_attack_is_refused_under_phases(self):
        session = magic_session(PHASES)
        target = monster_ids(session)[0]
        stand(session, target, (3, 0))
        toughen(session.combatant(target), 40)
        open_round(session, casting(spell_id="sleep"))
        assert act(session, FIGHTER, "attack", targets=(target,), weapon_id="sword").accepted
        assert session.battle.grid.round.phase == "melee"
        rejection = refuse(session, MAGIC_USER, "cast", "tactical.phase.passed", spell_id="sleep", targets=(target,))
        assert rejection.params == {"character": MAGIC_USER, "phase": "melee"}

    def test_a_cast_moves_the_phase_past_missiles(self):
        session = magic_session(PHASES, count=3)
        far, near, _ = monster_ids(session)
        stand(session, near, (5, 3))
        open_round(session, casting(spell_id="charm_person"))
        assert cast(session, "charm_person", "charm", targets=(near,)).accepted
        assert session.battle.grid.round.phase == "spells"
        session.execute(GrantItem(character_id=THIEF, item_id="oil_flask"))
        refuse(session, THIEF, "use_item", "tactical.phase.passed", item_id="oil_flask", targets=(far,))


# ---------------------------------------------------------------------- disruption


def besieged(ruleset, seed: int):
    """The magic-user declares a *fire ball* with three goblins on the squares around them, the monsters free."""
    session = magic_session(ruleset, count=3, hold=False, seed=seed)
    toughen(session.member(MAGIC_USER), 200)
    for monster_id, square in zip(monster_ids(session), ((3, 3), (3, 2), (1, 3)), strict=True):
        stand(session, monster_id, square)
    result = session.execute(DeclareTacticalRound(declarations=(casting(),)))
    assert result.accepted, result.rejections
    return session, list(result.events)


def first_seed(ruleset, wanted):
    """The first seed whose besieged round's opening events satisfy `wanted`, with its session and events."""
    for seed in range(200):
        session, events = besieged(ruleset, seed)
        if wanted(session, events):
            return session, events
    raise AssertionError("no seed gave the round the test needs")


def hits_on(events, member_id: str) -> list:
    return [
        event
        for event in events
        if isinstance(event, AttackRolledEvent) and event.defender_id == member_id and event.code == "combat.attack.hit"
    ]


class TestDisruption:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_caster_hit_before_casting_loses_the_spell(self, ruleset):
        session, events = first_seed(ruleset, lambda session, events: bool(hits_on(events, MAGIC_USER)))
        first_hit = events.index(hits_on(events, MAGIC_USER)[0])
        lost = [event for event in events if isinstance(event, SpellDisruptedEvent)]
        assert [(event.code, event.caster_id, event.spell_id) for event in lost] == [
            ("magic.cast.disrupted", MAGIC_USER, "fire_ball")
        ]
        assert events.index(lost[0]) > first_hit
        assert copies(session, MAGIC_USER, "fire_ball") == 1
        assert session.battle.grid.round.disrupted == [MAGIC_USER]
        until_acting(session, MAGIC_USER)
        refuse(session, MAGIC_USER, "cast", "tactical.cast.disrupted", spell_id="fire_ball", aim=(6, 3))
        assert act(session, MAGIC_USER, "hold").accepted

    def test_a_disruption_under_individual_initiative_survives_a_save(self):
        session, events = first_seed(INDIVIDUAL, lambda session, events: bool(hits_on(events, MAGIC_USER)))
        assert [event.caster_id for event in events if isinstance(event, SpellDisruptedEvent)] == [MAGIC_USER]
        restored = load_game(stored(session))
        assert session_state(restored) == session_state(session)
        assert restored.battle.grid.round.disrupted == [MAGIC_USER]
        tactical = restored.view(Visibility.PLAYER).encounter.tactical
        assert tactical.disrupted == (MAGIC_USER,) and MAGIC_USER not in tactical.casting
        until_acting(restored, MAGIC_USER)
        refuse(restored, MAGIC_USER, "cast", "tactical.cast.disrupted", spell_id="fire_ball", aim=(6, 3))
        assert act(restored, MAGIC_USER, "hold").accepted
        assert copies(restored, MAGIC_USER, "fire_ball") == 1

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_caster_hit_after_casting_keeps_what_they_cast(self, ruleset):
        def party_first(session, events):
            return MAGIC_USER in session.view(Visibility.PLAYER).encounter.tactical.acting and not any(
                isinstance(event, AttackRolledEvent) for event in events
            )

        session, _ = first_seed(ruleset, party_first)
        result = cast(session, "fire_ball", "damage", aim=(8, 0))
        assert result.accepted, result.rejections
        later = []
        for _ in range(8):
            if session.battle is None or session.battle.grid.round is None:
                break
            ended = session.execute(EndTacticalTurn())
            assert ended.accepted, ended.rejections
            later.extend(ended.events)
        assert not any(isinstance(event, SpellDisruptedEvent) for event in later)
        assert copies(session, MAGIC_USER, "fire_ball") == 1

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_caster_who_fails_a_save_before_casting_loses_the_spell(self, ruleset):
        # A wand is a magic-user's device, so the magic-user's wand of cold catches the cleric, who declared a cure.
        def wand_session(seed):
            session = magic_session(ruleset, count=1, seed=seed)
            give(session, MAGIC_USER, "wand_of_cold", charges_remaining=5)
            stand(session, CLERIC, (5, 1))
            stand(session, monster_ids(session)[0], (6, 1))
            toughen(session.member(CLERIC), 200)
            toughen(session.combatant(monster_ids(session)[0]), 200)
            open_round(session, casting(CLERIC, "cure_light_wounds"))
            if CLERIC not in session.view(Visibility.PLAYER).encounter.tactical.casting:
                return session, None
            until_acting(session, MAGIC_USER)
            if CLERIC not in session.view(Visibility.PLAYER).encounter.tactical.casting:
                return session, None
            return session, act(session, MAGIC_USER, "use_item", item_id="magic-item-9001", aim=(6, 1))

        for seed in range(100):
            session, result = wand_session(seed)
            if result is None:
                continue  # the cleric's turn came before the magic-user's
            assert result.accepted, result.rejections
            failed = [
                event
                for event in result.events
                if isinstance(event, SavingThrowRolledEvent)
                and event.target_id == CLERIC
                and event.code == "combat.save.failed"
            ]
            if failed:
                break
        else:
            raise AssertionError("the cleric never failed the save")
        lost = [event for event in result.events if isinstance(event, SpellDisruptedEvent)]
        assert [event.caster_id for event in lost] == [CLERIC]
        assert copies(session, CLERIC, "cure_light_wounds") == 1
        tactical = session.view(Visibility.PLAYER).encounter.tactical
        assert tactical.disrupted == (CLERIC,) and CLERIC not in tactical.casting

    def test_another_members_area_disrupts_a_declared_caster_before_their_turn(self):
        for seed in range(100):
            session = magic_session(PHASES, count=1, seed=seed)
            stand(session, CLERIC, (6, 1))
            stand(session, monster_ids(session)[0], (7, 1))
            toughen(session.member(CLERIC), 200)
            open_round(session, casting(CLERIC, "cure_light_wounds"), casting(MAGIC_USER, "fire_ball"))
            result = cast(session, "fire_ball", "damage", aim=(7, 1))
            assert result.accepted, result.rejections
            if any(isinstance(event, SpellDisruptedEvent) for event in result.events):
                break
        else:
            raise AssertionError("the fire ball never disrupted the cleric")
        lost = [event.caster_id for event in result.events if isinstance(event, SpellDisruptedEvent)]
        assert lost == [CLERIC]
        refuse(session, CLERIC, "cast", "tactical.cast.disrupted", spell_id="cure_light_wounds", targets=(CLERIC,))

    def test_the_casters_own_area_doesnt_disrupt_the_spell_it_casts(self):
        for seed in range(100):
            session = magic_session(PHASES, count=1, seed=seed)
            stand(session, monster_ids(session)[0], (4, 3))
            toughen(session.member(MAGIC_USER), 200)
            open_round(session, casting())
            result = cast(session, "fire_ball", "damage", aim=(3, 3))
            assert result.accepted, result.rejections
            if any(
                isinstance(event, (DamageDealtEvent, SavingThrowRolledEvent)) and event.target_id == MAGIC_USER
                for event in result.events
            ):
                break
        else:
            raise AssertionError("the fire ball never caught its caster")
        assert not any(isinstance(event, SpellDisruptedEvent) for event in result.events)
        assert copies(session, MAGIC_USER, "fire_ball") == 1

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_move_releases_the_spell_the_member_concentrates_on(self, ruleset):
        session = magic_session(ruleset, count=1)
        enchant(session, FIGHTER, EffectDefinition(kind="held_by_thief", condition=Condition.PARALYSED))
        effect_id = session.ledger.effects[-1].effect_id
        session.battle.concentration[THIEF] = [effect_id]
        open_round(session)
        until_acting(session, THIEF)
        assert session.execute(MoveCombatant(character_id=THIEF, path=((2, 1), (3, 1)))).accepted
        assert all(effect.effect_id != effect_id for effect in session.ledger.effects)
        assert THIEF not in session.battle.concentration


# ---------------------------------------------------------------------- targeting


def ready(session, spell_id: str, member_id: str = MAGIC_USER) -> None:
    """Open a round in which `member_id` declares `spell_id`, and play the turns up to theirs."""
    open_round(session, casting(member_id, spell_id))
    until_acting(session, member_id)


WALLED = Battlefield(width=12, height=4, walls=("8,0:west", "8,1:west", "8,2:west"), exits=("0,1:west",))
"""The room with a wall across its east part, open only in the bottom row."""


class TestNamedTargets:
    def test_a_single_target_in_range_and_sight_is_charmed(self):
        session = magic_session(count=1)
        target = monster_ids(session)[0]
        ready(session, "charm_person")
        result = cast(session, "charm_person", "charm", targets=(target,))
        assert result.accepted, result.rejections
        assert hit_ids(result) == {target}

    def test_a_single_target_beyond_the_spells_range_is_refused(self):
        session = magic_session(count=1, field=HALL)
        target = monster_ids(session)[0]
        stand(session, target, (30, 3))  # 28 squares, 140', past charm's 120'
        stand(session, FIGHTER, (29, 2))  # whose torch shows it
        ready(session, "charm_person")
        refuse(
            session,
            MAGIC_USER,
            "cast",
            "magic.cast.out_of_range",
            spell_id="charm_person",
            spell_mode="charm",
            targets=(target,),
        )

    def test_a_single_target_the_caster_cant_see_is_refused_without_naming_it(self):
        session = magic_session(count=2, field=WALLED)
        seen, hidden = monster_ids(session)
        stand(session, seen, (9, 3))
        stand(session, hidden, (9, 0))  # behind the wall from the magic-user, seen by the fighter
        stand(session, FIGHTER, (8, 3))
        ready(session, "charm_person")
        assert hidden in _seen_monsters(session, session.battle.grid)
        rejection = refuse(
            session,
            MAGIC_USER,
            "cast",
            "tactical.action.out_of_sight",
            spell_id="charm_person",
            spell_mode="charm",
            targets=(hidden,),
        )
        assert rejection.params == {"character": MAGIC_USER, "target": hidden}

    def test_a_target_the_party_cant_see_gets_the_unknown_code(self):
        session = magic_session(count=2, field=WALLED)
        seen, hidden = monster_ids(session)
        stand(session, seen, (9, 3))
        stand(session, hidden, (11, 0))
        unseen(session, hidden)
        ready(session, "charm_person")
        assert hidden not in _seen_monsters(session, session.battle.grid)
        invisible = refuse(
            session,
            MAGIC_USER,
            "cast",
            "tactical.target.unknown",
            spell_id="charm_person",
            spell_mode="charm",
            targets=(hidden,),
        )
        unknown = refuse(
            session,
            MAGIC_USER,
            "cast",
            "tactical.target.unknown",
            spell_id="charm_person",
            spell_mode="charm",
            targets=("monster-9999",),
        )
        assert set(invisible.params) == set(unknown.params) == {"character", "target"}

    def test_up_to_n_targets_each_need_range_and_sight(self):
        session = magic_session(count=3, field=WALLED)
        near, far, hidden = monster_ids(session)
        stand(session, near, (6, 3))
        stand(session, far, (7, 3))
        stand(session, hidden, (9, 0))
        stand(session, FIGHTER, (8, 3))  # the torch lights both sides of the wall's open end
        ready(session, "hold_person_mu")
        assert hidden in _seen_monsters(session, session.battle.grid)
        refuse(
            session,
            MAGIC_USER,
            "cast",
            "tactical.action.out_of_sight",
            spell_id="hold_person_mu",
            spell_mode="group",
            targets=(near, hidden),
        )
        result = cast(session, "hold_person_mu", "group", targets=(near, far))
        assert result.accepted, result.rejections
        assert hit_ids(result) <= {near, far}

    def test_a_touch_needs_the_subject_next_to_the_caster(self):
        session = magic_session()
        session.member(FIGHTER).current_hp = 1
        stand(session, FIGHTER, (4, 2))
        ready(session, "cure_light_wounds", CLERIC)
        # The abstract battle's refusal of a touch out of reach: the subject is farther than the touch's 5'.
        refuse(
            session,
            CLERIC,
            "cast",
            "magic.cast.out_of_range",
            spell_id="cure_light_wounds",
            spell_mode="heal",
            targets=(FIGHTER,),
        )
        stand(session, FIGHTER, (3, 3))
        result = cast(session, "cure_light_wounds", "heal", CLERIC, targets=(FIGHTER,))
        assert result.accepted, result.rejections
        assert session.member(FIGHTER).current_hp > 1

    def test_up_to_n_targets_each_need_the_spells_range(self):
        session = magic_session(count=2, field=HALL)
        near, far = monster_ids(session)
        stand(session, near, (25, 3))  # 115', within hold person's 120'
        stand(session, far, (30, 3))  # 140', past it
        stand(session, FIGHTER, (29, 2))  # whose torch shows them both
        ready(session, "hold_person_mu")
        refuse(
            session,
            MAGIC_USER,
            "cast",
            "magic.cast.out_of_range",
            spell_id="hold_person_mu",
            spell_mode="group",
            targets=(near, far),
        )


class TestAreas:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_sphere_catches_the_creatures_within_its_radius_of_the_aim(self, ruleset):
        session = magic_session(ruleset, count=3, field=HALL)
        inside, edge, outside = monster_ids(session)
        stand(session, inside, (12, 1))
        stand(session, edge, (16, 1))  # 20' east of the aim
        stand(session, outside, (17, 1))  # 25' east of the aim
        for creature in monster_ids(session):
            toughen(session.combatant(creature), 200)
        ready(session, "fire_ball")
        result = cast(session, "fire_ball", "damage", aim=(12, 1))
        assert result.accepted, result.rejections
        assert hit_ids(result) == {inside, edge}

    def test_a_wall_shields_a_creature_from_a_sphere(self):
        session = magic_session(count=2, field=WALLED)
        caught, sheltered = monster_ids(session)
        stand(session, caught, (7, 2))
        stand(session, sheltered, (8, 1))  # 5' east of the aim, past the wall
        stand(session, FIGHTER, (8, 3))  # who sees the sheltered goblin
        for creature in monster_ids(session):
            toughen(session.combatant(creature), 200)
        ready(session, "fire_ball")
        result = cast(session, "fire_ball", "damage", aim=(7, 1))
        assert result.accepted, result.rejections
        assert sheltered not in hit_ids(result) and caught in hit_ids(result)

    def test_an_aim_beyond_the_range_is_refused(self):
        session = magic_session(field=Battlefield(width=60, height=4, exits=("0,1:west",)))
        ready(session, "lightning_bolt")
        refuse(
            session,
            MAGIC_USER,
            "cast",
            "magic.cast.out_of_range",
            spell_id="lightning_bolt",
            spell_mode="damage",
            aim=(40, 3),  # 38 squares, 190', past the bolt's 180'
            toward=(41, 3),
        )

    @pytest.mark.parametrize(
        ("fields", "code"),
        [
            ({}, "tactical.aim.missing"),
            ({"aim": (40, 1)}, "tactical.aim.off_field"),
            ({"aim": (9, 0)}, "tactical.aim.out_of_sight"),
        ],
    )
    def test_an_area_without_a_good_aim_is_refused(self, fields, code):
        session = magic_session(field=WALLED)
        ready(session, "fire_ball")
        refuse(session, MAGIC_USER, "cast", code, spell_id="fire_ball", spell_mode="damage", **fields)

    def test_an_aim_on_a_blocked_square_is_refused(self):
        pillar = Battlefield(width=12, height=4, blocked=((6, 2),), exits=("0,1:west",))
        session = magic_session(field=pillar)
        ready(session, "fire_ball")
        refuse(
            session, MAGIC_USER, "cast", "tactical.aim.blocked", spell_id="fire_ball", spell_mode="damage", aim=(6, 2)
        )

    @pytest.mark.parametrize("friendly_fire", [True, False])
    def test_friendly_fire_decides_whether_a_harmful_area_catches_members(self, friendly_fire):
        ruleset = PHASES.model_copy(update={"aoe_friendly_fire": friendly_fire})
        session = magic_session(ruleset, count=1)
        target = monster_ids(session)[0]
        stand(session, target, (7, 1))
        stand(session, FIGHTER, (6, 1))
        toughen(session.member(FIGHTER), 200)
        toughen(session.combatant(target), 200)
        ready(session, "fire_ball")
        result = cast(session, "fire_ball", "damage", aim=(7, 1))
        assert result.accepted, result.rejections
        assert (FIGHTER in hit_ids(result)) is friendly_fire
        assert target in hit_ids(result)

    @pytest.mark.parametrize("friendly_fire", [True, False])
    def test_a_helpful_area_for_every_creature_catches_monsters_only_with_friendly_fire(self, friendly_fire):
        ruleset = PHASES.model_copy(update={"aoe_friendly_fire": friendly_fire})
        session = magic_session(ruleset, count=1)
        target = monster_ids(session)[0]
        stand(session, target, (3, 2))
        ready(session, "haste")
        result = cast(session, "haste", "haste", aim=(2, 1))
        assert result.accepted, result.rejections
        hasted = {effect.target_ref for effect in session.ledger.effects if effect.definition.kind == "haste"}
        # *Haste* names "Up to 24 creatures in a 30' radius area", so it's an area for everyone, as in abstract battles.
        assert (target in hasted) is friendly_fire
        assert {FIGHTER, THIEF, CLERIC, MAGIC_USER} <= hasted

    def test_a_cone_starts_at_the_user_and_points_at_the_aim(self):
        session = magic_session(count=3, field=HALL)
        ahead, beside, beyond = monster_ids(session)
        stand(session, MAGIC_USER, (2, 1))
        stand(session, THIEF, (2, 3))
        stand(session, ahead, (8, 1))
        stand(session, beside, (2, 0))  # beside the user, outside the cone's narrow mouth
        stand(session, beyond, (15, 1))  # 65' from the user, past the cone's 60'
        for creature in monster_ids(session):
            toughen(session.combatant(creature), 200)
        give(session, MAGIC_USER, "wand_of_cold", charges_remaining=5)
        open_round(session)
        until_acting(session, MAGIC_USER)
        refuse(session, MAGIC_USER, "use_item", "tactical.aim.no_direction", item_id="magic-item-9001", aim=(2, 1))
        result = act(session, MAGIC_USER, "use_item", item_id="magic-item-9001", aim=(3, 1))
        assert result.accepted, result.rejections
        assert hit_ids(result) == {ahead}

    def test_a_wall_shields_a_creature_from_a_cone(self):
        field = Battlefield(width=20, height=4, walls=("6,0:west", "6,1:west"), exits=("0,1:west",))
        session = magic_session(count=2, field=field)
        open_side, sheltered = monster_ids(session)
        stand(session, MAGIC_USER, (2, 1))
        stand(session, THIEF, (2, 3))
        stand(session, open_side, (7, 2))
        stand(session, sheltered, (7, 1))  # past the wall, inside the cone's width
        for creature in monster_ids(session):
            toughen(session.combatant(creature), 200)
        give(session, MAGIC_USER, "wand_of_cold", charges_remaining=5)
        open_round(session)
        until_acting(session, MAGIC_USER)
        result = act(session, MAGIC_USER, "use_item", item_id="magic-item-9001", aim=(3, 1))
        assert result.accepted, result.rejections
        assert open_side in hit_ids(result) and sheltered not in hit_ids(result)

    def test_a_cube_beyond_the_spells_range_is_refused(self):
        session = magic_session()
        ready(session, "web")
        refuse(
            session, MAGIC_USER, "cast", "magic.cast.out_of_range", spell_id="web", spell_mode="entangle", aim=(6, 3)
        )

    def test_a_wall_shields_a_member_from_a_caster_centred_area(self):
        field = Battlefield(width=12, height=4, walls=("2,3:north",), exits=("0,1:west",))
        session = magic_session(count=1, field=field)
        stand(session, CLERIC, (2, 2))  # 5' away, across the wall
        stand(session, THIEF, (3, 3))  # 5' away, on the magic-user's side
        ready(session, "protection_from_evil_10_radius_mu")
        result = cast(session, "protection_from_evil_10_radius_mu", "ward")
        assert result.accepted, result.rejections
        warded = {
            effect.target_ref
            for effect in session.ledger.effects
            if effect.definition.kind == "protection_from_evil_10_radius_mu"
        }
        assert THIEF in warded and CLERIC not in warded

    def test_a_line_goes_off_at_the_aim_and_runs_toward_the_second_square(self):
        session = magic_session(count=3, field=HALL)
        first, last, past = monster_ids(session)
        stand(session, first, (10, 3))
        stand(session, last, (21, 3))  # the bolt's twelfth square
        stand(session, past, (22, 3))
        stand(session, MAGIC_USER, (2, 3))
        for creature in monster_ids(session):
            toughen(session.combatant(creature), 200)
        ready(session, "lightning_bolt")
        refuse(
            session,
            MAGIC_USER,
            "cast",
            "tactical.aim.no_direction",
            spell_id="lightning_bolt",
            spell_mode="damage",
            aim=(10, 3),
        )
        result = cast(session, "lightning_bolt", "damage", aim=(10, 3), toward=(11, 3))
        assert result.accepted, result.rejections
        assert hit_ids(result) == {first, last}

    def test_a_cube_covers_a_block_at_the_aim(self):
        session = magic_session(count=3)
        inside, corner, outside = monster_ids(session)
        stand(session, inside, (4, 3))
        stand(session, corner, (3, 2))  # northwest of the aim, inside the 10' cube
        stand(session, outside, (5, 3))  # east of the aim, outside it
        ready(session, "web")
        result = cast(session, "web", "entangle", aim=(4, 3))
        assert result.accepted, result.rejections
        assert hit_ids(result) == {inside, corner}

    def test_a_caster_centred_area_takes_the_casters_square(self):
        session = magic_session(count=1)
        stand(session, FIGHTER, (2, 1))  # 10' from the magic-user at (2, 3)
        stand(session, THIEF, (5, 3))  # 15' away
        ready(session, "protection_from_evil_10_radius_mu")
        result = cast(session, "protection_from_evil_10_radius_mu", "ward")
        assert result.accepted, result.rejections
        warded = {
            effect.target_ref
            for effect in session.ledger.effects
            if effect.definition.kind == "protection_from_evil_10_radius_mu"
        }
        assert warded == {MAGIC_USER, FIGHTER, CLERIC}  # the cleric stands 5' from the magic-user


# ---------------------------------------------------------------------- the plan's rulings


def asleep(session) -> set[str]:
    return {
        monster_id
        for monster_id in monster_ids(session)
        if any(held.condition is Condition.ASLEEP for held in session.combatant(monster_id).conditions)
    }


class TestRulings:
    def test_sleep_takes_the_aimed_groups_creatures_in_range_and_sight(self):
        session = magic_session(count=3, field=WALLED)
        aimed, sheltered, beside = monster_ids(session)
        stand(session, aimed, (6, 3))
        stand(session, sheltered, (9, 0))  # behind the wall, seen by the fighter
        stand(session, beside, (7, 2))
        stand(session, FIGHTER, (8, 3))
        ready(session, "sleep")
        assert sheltered in _seen_monsters(session, session.battle.grid)
        result = cast(session, "sleep", "hd_budget", targets=(aimed,))
        assert result.accepted, result.rejections
        assert sheltered not in asleep(session)
        assert asleep(session) <= {aimed, beside}

    def test_sleep_names_one_creature(self):
        session = magic_session()
        ready(session, "sleep")
        refuse(session, MAGIC_USER, "cast", "tactical.action.no_target", spell_id="sleep", spell_mode="hd_budget")
        refuse(
            session,
            MAGIC_USER,
            "cast",
            "tactical.action.too_many_targets",
            spell_id="sleep",
            spell_mode="hd_budget",
            targets=tuple(monster_ids(session)),
        )

    def test_confusion_fills_its_count_nearest_the_centre_first_with_ties_in_spawn_order(self):
        from osrlib.data import load_spells

        session = magic_session(count=4)
        first, second, third, fourth = monster_ids(session)
        stand(session, first, (9, 0))  # 10' from the centre
        stand(session, second, (8, 0))  # 5' from it
        stand(session, third, (5, 0))  # 10' from it, a tie with the first
        stand(session, fourth, (6, 0))  # 5' from it, a tie with the second
        spell = load_spells().get("confusion")
        mode = spell.mode("confuse")
        declaration = BattleDeclaration(
            character_id=MAGIC_USER, action="cast", spell_id="confusion", spell_mode="confuse"
        )
        geometry = _Cast(session, session.battle.grid, aim=(7, 0))
        creatures, _, rejections = _grid_cast_targets(session, geometry, declaration, spell, mode)
        assert rejections == []
        monsters = [creature.id for creature in creatures if creature.id.startswith("monster-")]
        assert monsters == [second, fourth, first, third]

    def test_a_line_can_be_aimed_at_any_square_and_runs_diagonally(self):
        session = magic_session(count=2, field=HALL)
        on_line, off_line = monster_ids(session)
        stand(session, on_line, (8, 2))
        stand(session, off_line, (8, 0))
        for creature in monster_ids(session):
            toughen(session.combatant(creature), 200)
        ready(session, "lightning_bolt")
        result = cast(session, "lightning_bolt", "damage", aim=(6, 0), toward=(7, 1))
        assert result.accepted, result.rejections
        assert hit_ids(result) == {on_line}

    def test_a_lightning_bolt_stops_at_a_wall_and_doesnt_bounce(self):
        session = magic_session(count=2)
        ahead, behind = monster_ids(session)
        stand(session, ahead, (10, 1))
        stand(session, behind, (7, 1))  # behind the aim, toward the caster
        for creature in monster_ids(session):
            toughen(session.combatant(creature), 200)
        ready(session, "lightning_bolt")
        result = cast(session, "lightning_bolt", "damage", aim=(8, 1), toward=(9, 1))
        assert result.accepted, result.rejections
        assert hit_ids(result) == {ahead}

    def test_bless_passes_over_a_member_next_to_an_enemy(self):
        session = magic_session(count=1)
        enemy = monster_ids(session)[0]
        stand(session, FIGHTER, (4, 0))
        stand(session, enemy, (5, 0))
        ready(session, "bless", CLERIC)
        result = cast(session, "bless", "battle", CLERIC, aim=(3, 2))
        assert result.accepted, result.rejections
        blessed = {effect.target_ref for effect in session.ledger.effects if effect.definition.kind == "bless"}
        # The 20' square at (3, 2) covers the squares from (1, 0) to (4, 3), and the fighter on (4, 0) stands next to
        # the goblin on (5, 0).
        assert FIGHTER not in blessed and {THIEF, CLERIC, MAGIC_USER} <= blessed

    def test_after_loading_only_visible_figures_show_their_conditions(self):
        session = magic_session(count=3)
        first, second, third = monster_ids(session)
        for enemy in (first, second):
            enchant(session, enemy, EffectDefinition(kind="web", condition=Condition.ENTANGLED, permanent=True))
        enchant(session, second, EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE, permanent=True))

        group = load_game(save_game(session)).view(Visibility.PLAYER).encounter.groups[0]
        assert group.condition_counts == {"entangled": 2, "invisible": 1}
        assert {member.id: member.conditions for member in group.members} == {
            first: ("entangled",),
            second: (),
            third: (),
        }

    def test_a_web_on_a_derived_field_covers_its_cells_four_squares(self):
        session = corridor_session("goblin")
        session.member(MAGIC_USER).memorized_spells = [MemorizedSpell(spell_id="web")]
        caught = monster_ids(session)[0]
        stand(session, caught, (23, 0))
        ready(session, "web")
        # On the room's supplied field a 10' cube at (22, 1) would cover (21, 0) to (22, 1), the fighter's square
        # among them. On the map's field it covers the cell under the aim, (22, 0) to (23, 1).
        result = cast(session, "web", "entangle", aim=(22, 1))
        assert result.accepted, result.rejections
        assert hit_ids(result) == {caught}

    def test_a_member_who_walks_into_a_webbed_cell_stops_and_is_caught(self):
        session = corridor_session("goblin")
        stand(session, monster_ids(session)[0], (29, 0))
        cell = session.battle.grid.field.cell_of((24, 1))
        enchant(session, _cell_ref(session, cell), EffectDefinition(kind="web"))
        open_round(session)
        result = session.execute(MoveCombatant(character_id=THIEF, path=((21, 1), (22, 1), (23, 1), (24, 1), (25, 1))))
        assert result.accepted, result.rejections
        assert where(session, THIEF) == (24, 1)
        assert session.ledger.active_on(THIEF, "web")

    def test_a_member_who_walks_into_burning_oil_takes_its_damage(self):
        session = corridor_session("goblin")
        toughen(session.member(THIEF), 50)
        cell = session.battle.grid.field.cell_of((22, 1))
        enchant(session, _cell_ref(session, cell), EffectDefinition(kind="burning_oil_pool"))
        open_round(session)
        result = session.execute(MoveCombatant(character_id=THIEF, path=((21, 1), (22, 1), (23, 1))))
        assert result.accepted, result.rejections
        burns = [event for event in result.events if isinstance(event, DamageDealtEvent)]
        assert [event.target_id for event in burns] == [THIEF]
        assert session.member(THIEF).current_hp == 50 - burns[0].amount

    def test_a_creature_that_saves_against_silence_leaves_it_on_its_cell(self):
        for seed in range(60):
            session = corridor_session("goblin", seed=seed)
            session.member(CLERIC).memorized_spells = [MemorizedSpell(spell_id="silence_15_radius")] * 2
            target = monster_ids(session)[0]
            stand(session, target, (25, 0))
            ready(session, "silence_15_radius", CLERIC)
            result = cast(session, "silence_15_radius", "creature", CLERIC, targets=(target,))
            assert result.accepted, result.rejections
            if any(
                isinstance(event, SavingThrowRolledEvent) and event.code == "combat.save.passed"
                for event in result.events
            ):
                break
        else:
            raise AssertionError("the goblin never saved")
        cell = _cell_ref(session, session.battle.grid.field.cell_of((25, 0)))
        assert session.ledger.active_on(cell, "silence")

    @pytest.mark.parametrize("tactical", [False, True])
    def test_stationary_silence_stops_an_npc_on_its_dungeon_cell(self, tactical):
        from crawl_fixtures import build_party
        from osrlib.core.effects import ModifierSpec
        from osrlib.crawl.session import GameSession
        from positions_fixtures import play as play_round

        session = GameSession.new(build_party(), corridor_adventure(), seed=2, ruleset=PHASES if tactical else None)
        play(
            session,
            EnterDungeon(dungeon_id="crypt"),
            TurnParty(facing=Direction.EAST),
            SpawnNpcParty(party_kind="basic", count_fixed=1, distance_feet=40),
            EngageBattle(),
        )
        npc = session.combatant("npc-0001")
        assert npc.class_id == "magic_user"
        npc.level = 5
        npc.memorized_spells = (MemorizedSpell(spell_id="fire_ball"),) * 2
        silence = EffectDefinition(kind="silence", duration_unit="turn", duration_amount=12)
        if tactical:
            enchant(session, _cell_ref(session), silence)
            # The party's cell is silent, but the NPC declares from a different cell.
            open_round(session)
            grid = session.battle.grid
            assert npc.id in grid.round.npc_casts
            enchant(session, _cell_ref(session, grid.field.cell_of(where(session, npc.id))), silence)
            events = finish_round(session)
        else:
            # The cleric wins initiative. A successful save leaves the silence on the party's cell.
            session.member(CLERIC).level = 5
            session.member(CLERIC).memorized_spells = [MemorizedSpell(spell_id="silence_15_radius")]
            ward = EffectDefinition(kind="ward", modifiers=(ModifierSpec(kind="save_bonus", value=20),))
            enchant(session, FIGHTER, ward)
            cast = BattleDeclaration(
                character_id=CLERIC,
                action="cast",
                spell_id="silence_15_radius",
                spell_mode="creature",
                targets=(FIGHTER,),
            )
            events = play_round(session, cast)
            assert any(isinstance(e, SpellDeclaredEvent) and e.caster_id == npc.id for e in events)
            assert session.ledger.active_on(_cell_ref(session), "silence")
        (fizzled,) = [event for event in events if event.code == "magic.cast.fizzled"]
        assert (fizzled.caster_id, fizzled.reason) == (npc.id, "magic.cast.silenced_area")
        assert len(npc.memorized_spells) == 1
        before = npc.memorized_spells
        events = open_round(session) if tactical else play_round(session)
        assert not any(isinstance(event, SpellDeclaredEvent) for event in events)
        assert npc.memorized_spells == before

    def test_a_stationary_silence_stops_every_cast_on_a_hex(self):
        session = start(seed=2, ruleset=PHASES)
        for member in session.party.members:
            toughen(member, 500)
        play(session, SetOut(), SpawnNpcParty(party_kind="basic", count_fixed=1, distance_feet=60), EngageBattle())
        npc = session.combatant("npc-0001")
        assert npc.class_id == "magic_user"
        npc.level = 5
        toughen(npc, 50)
        npc.memorized_spells = (MemorizedSpell(spell_id="fire_ball"),) * 2
        session.member(MAGIC_USER).memorized_spells = [MemorizedSpell(spell_id="magic_missile")]
        open_round(session, casting(spell_id="magic_missile"))
        assert npc.id in session.battle.grid.round.npc_casts
        site = f"encounter:{session.encounter.groups[0].id}"
        enchant(session, site, EffectDefinition(kind="silence", duration_unit="turn", duration_amount=12))
        aimed = {"spell_id": "magic_missile", "spell_mode": "missiles", "targets": (npc.id,)}
        refuse(session, MAGIC_USER, "cast", "magic.cast.silenced_area", **aimed)
        (fizzled,) = [event for event in finish_round(session) if event.code == "magic.cast.fizzled"]
        assert (fizzled.caster_id, fizzled.reason) == (npc.id, "magic.cast.silenced_area")
        assert len(npc.memorized_spells) == 1
        assert "battle.spell.declared" not in [event.code for event in open_round(session)]


# ---------------------------------------------------------------------- items, turning, giving, and waking


class TestItems:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_declared_scroll_is_read_on_the_grid(self, ruleset):
        session = magic_session(ruleset, count=1)
        target = monster_ids(session)[0]
        toughen(session.combatant(target), 200)
        scroll = give(
            session,
            MAGIC_USER,
            "spell_scroll_1",
            state={"spell_list": "magic_user", "spells": ("fire_ball",)},
        )
        open_round(
            session, TacticalDeclaration(character_id=MAGIC_USER, item_id=scroll.instance_id, spell_id="fire_ball")
        )
        until_acting(session, MAGIC_USER)
        refuse(
            session,
            MAGIC_USER,
            "cast",
            "tactical.action.casting",
            spell_id="fire_ball",
            spell_mode="damage",
            aim=(6, 0),
        )
        result = act(
            session,
            MAGIC_USER,
            "use_item",
            item_id=scroll.instance_id,
            spell_id="fire_ball",
            spell_mode="damage",
            aim=(6, 0),
        )
        assert result.accepted, result.rejections
        assert target in hit_ids(result)
        assert copies(session, MAGIC_USER, "fire_ball") == 2  # the memorized copies stay

    def test_an_undeclared_scroll_is_refused(self):
        session = magic_session()
        scroll = give(session, MAGIC_USER, "spell_scroll_1", state={"spell_list": "magic_user", "spells": ("sleep",)})
        open_round(session)
        until_acting(session, MAGIC_USER)
        refuse(
            session,
            MAGIC_USER,
            "use_item",
            "tactical.cast.undeclared",
            item_id=scroll.instance_id,
            spell_id="sleep",
            spell_mode="hd_budget",
            targets=(monster_ids(session)[0],),
        )

    def test_a_wand_of_fire_balls_goes_off_at_its_aim_within_its_range(self):
        session = magic_session(count=2, field=Battlefield(width=60, height=4, exits=("0,1:west",)))
        near, _ = monster_ids(session)
        toughen(session.combatant(near), 200)
        wand = give(session, MAGIC_USER, "wand_of_fire_balls", charges_remaining=5)
        open_round(session)
        until_acting(session, MAGIC_USER)
        refuse(session, MAGIC_USER, "use_item", "tactical.aim.out_of_range", item_id=wand.instance_id, aim=(53, 3))
        result = act(session, MAGIC_USER, "use_item", item_id=wand.instance_id, aim=(6, 0))
        assert result.accepted, result.rejections
        assert near in hit_ids(result)
        assert wand.charges_remaining == 4

    def test_a_potion_given_to_a_member_needs_them_next_to_the_giver(self):
        session = magic_session()
        potion = give(session, THIEF, "potion_of_healing")
        session.member(FIGHTER).current_hp = 1
        stand(session, FIGHTER, (5, 3))
        open_round(session)
        until_acting(session, THIEF)
        refuse(
            session,
            THIEF,
            "use_item",
            "battle.declaration.member_out_of_reach",
            item_id=potion.instance_id,
            targets=(FIGHTER,),
        )
        stand(session, FIGHTER, (3, 2))
        result = act(session, THIEF, "use_item", item_id=potion.instance_id, targets=(FIGHTER,))
        assert result.accepted, result.rejections
        assert session.member(FIGHTER).current_hp > 1

    def test_a_member_drinks_a_potion_themselves(self):
        session = magic_session()
        potion = give(session, THIEF, "potion_of_healing")
        session.member(THIEF).current_hp = 1
        open_round(session)
        until_acting(session, THIEF)
        result = act(session, THIEF, "use_item", item_id=potion.instance_id)
        assert result.accepted, result.rejections
        assert session.member(THIEF).current_hp > 1

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_thrown_oil_is_a_missile_at_a_seen_creature_out_of_reach(self, ruleset):
        session = magic_session(ruleset, count=1)
        target = monster_ids(session)[0]
        toughen(session.combatant(target), 200)
        assert session.execute(GrantItem(character_id=THIEF, item_id="oil_flask", quantity=2)).accepted
        open_round(session)
        until_acting(session, THIEF)
        stand(session, target, (3, 1))
        refuse(session, THIEF, "use_item", "tactical.action.missile_adjacent", item_id="oil_flask", targets=(target,))
        stand(session, target, (6, 1))
        result = act(session, THIEF, "use_item", item_id="oil_flask", targets=(target,))
        assert result.accepted, result.rejections
        rolled = [event for event in result.events if isinstance(event, AttackRolledEvent)]
        assert [(event.attacker_id, event.defender_id) for event in rolled] == [(THIEF, target)]

    def test_a_thrown_flask_moves_the_phase_to_missiles(self):
        session = magic_session(PHASES, count=1)
        target = monster_ids(session)[0]
        toughen(session.combatant(target), 200)
        session.execute(GrantItem(character_id=THIEF, item_id="holy_water"))
        open_round(session)
        result = act(session, THIEF, "use_item", item_id="holy_water", targets=(target,))
        assert result.accepted, result.rejections
        assert session.battle.grid.round.phase == "missiles"

    def test_a_staff_of_striking_strikes_a_creature_next_to_the_wielder(self):
        session = magic_session(count=1, staff=True)
        target = monster_ids(session)[0]
        toughen(session.combatant(target), 200)
        stand(session, target, (4, 3))
        open_round(session, TacticalDeclaration(character_id=MAGIC_USER, weapon_id="magic-item-9001"))
        until_acting(session, MAGIC_USER)
        refuse(
            session,
            MAGIC_USER,
            "use_item",
            "tactical.action.not_adjacent",
            item_id="magic-item-9001",
            targets=(target,),
        )
        stand(session, target, (3, 3))
        result = act(session, MAGIC_USER, "use_item", item_id="magic-item-9001", targets=(target,))
        assert result.accepted, result.rejections
        assert session.battle.grid.round is None or session.battle.grid.round.phase in ("melee", None)
        rolled = [event for event in result.events if isinstance(event, AttackRolledEvent)]
        assert [(event.attacker_id, event.defender_id) for event in rolled] == [(MAGIC_USER, target)]


class TestTurningGivingWaking:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_turning_reaches_the_undead_the_turner_sees(self, ruleset):
        for seed in range(60):
            session = magic_session(ruleset, template="skeleton", count=2, field=WALLED, seed=seed)
            seen, sheltered = monster_ids(session)
            stand(session, seen, (6, 3))
            stand(session, sheltered, (9, 0))  # behind the wall from the cleric, seen by the fighter
            stand(session, FIGHTER, (8, 3))
            open_round(session)
            until_acting(session, CLERIC)
            assert sheltered in _seen_monsters(session, session.battle.grid)
            result = act(session, CLERIC, "turn_undead")
            assert result.accepted, result.rejections
            reached = {target for event in result.events for target in getattr(event, "affected_ids", ())}
            if reached:
                break
        else:
            raise AssertionError("no seed turned a skeleton")
        assert reached == {seen}

    def test_giving_needs_the_taker_next_to_the_giver(self):
        session = magic_session()
        assert session.execute(GrantItem(character_id=THIEF, item_id="dagger")).accepted
        stand(session, FIGHTER, (5, 1))
        open_round(session)
        until_acting(session, THIEF)
        refuse(
            session, THIEF, "give_item", "battle.declaration.member_out_of_reach", item_id="dagger", targets=(FIGHTER,)
        )
        stand(session, FIGHTER, (3, 1))
        result = act(session, THIEF, "give_item", item_id="dagger", targets=(FIGHTER,))
        assert result.accepted, result.rejections
        assert session.member(FIGHTER).inventory.carried_item("dagger") is not None

    def test_waking_needs_the_sleeper_next_to_the_waker(self):
        session = magic_session()
        enchant(session, FIGHTER, EffectDefinition(kind="sleep", condition=Condition.ASLEEP))
        stand(session, FIGHTER, (5, 1))
        open_round(session)
        until_acting(session, THIEF)
        refuse(session, THIEF, "wake", "battle.declaration.member_out_of_reach", targets=(FIGHTER,))
        stand(session, FIGHTER, (3, 1))
        result = act(session, THIEF, "wake", targets=(FIGHTER,))
        assert result.accepted, result.rejections
        assert not any(held.condition is Condition.ASLEEP for held in session.member(FIGHTER).conditions)


# ---------------------------------------------------------------------- what the players learn


def unseen(session, monster_id: str) -> None:
    from osrlib.core.effects import ActiveCondition

    creature = session.combatant(monster_id)
    creature.conditions = (
        *creature.conditions,
        ActiveCondition(condition=Condition.INVISIBLE, effect_id="effect-9100"),
    )


class TestLeaks:
    def test_an_area_catches_an_unseen_creature_and_its_conditions_go_to_the_referee(self):
        session = magic_session(count=2)
        seen, hidden = monster_ids(session)
        unseen(session, hidden)
        stand(session, seen, (4, 3))
        stand(session, hidden, (4, 2))
        ready(session, "web")
        assert hidden not in _seen_monsters(session, session.battle.grid)
        result = cast(session, "web", "entangle", aim=(4, 3))
        assert result.accepted, result.rejections
        gained = {
            event.target_id: event.visibility for event in result.events if isinstance(event, ConditionGainedEvent)
        }
        assert gained == {seen: Visibility.PLAYER, hidden: Visibility.REFEREE}
        shown = [player_copy(event) for event in result.events if isinstance(event, ConditionGainedEvent)]
        assert [event.target_id for event in shown if event is not None] == [seen]

    @pytest.mark.parametrize("hidden_there", [True, False])
    def test_a_count_with_only_unseen_creatures_in_its_area_is_refused_as_an_empty_one(self, hidden_there):
        session = magic_session(count=2, field=HALL)
        far, hidden = monster_ids(session)
        stand(session, far, (30, 0))
        unseen(session, hidden)
        stand(session, hidden, (21, 3) if hidden_there else (31, 3))
        ready(session, "confusion")
        # The 30' sphere at (20, 3) reaches (21, 3) but neither the far goblin nor the party.
        rejection = refuse(
            session,
            MAGIC_USER,
            "cast",
            "magic.cast.target_count",
            spell_id="confusion",
            spell_mode="confuse",
            aim=(20, 3),
        )
        assert rejection.params == {"mode": "confuse", "expected": 1, "supplied": 0}


# ---------------------------------------------------------------------- endings, replays, and saves


class TestEndings:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_fire_ball_that_slays_every_monster_ends_the_battle(self, ruleset):
        session = magic_session(ruleset, count=2)
        session.member(MAGIC_USER).level = 9
        for monster_id in monster_ids(session):
            session.combatant(monster_id).current_hp = 1
        ready(session, "fire_ball")
        result = cast(session, "fire_ball", "damage", aim=(9, 0))
        assert result.accepted, result.rejections
        assert session.mode is not SessionMode.TACTICAL
        assert any(event.code == "battle.ended.victory" for event in result.events)


def casting_party():
    """The stock party with two *sleep* spells in the magic-user's memory and a fighter of 60 hit points."""
    from crawl_fixtures import build_party

    party = build_party()
    toughen(party.members[0], 60)
    party.members[3].memorized_spells = [MemorizedSpell(spell_id="sleep"), MemorizedSpell(spell_id="sleep")]
    return party


def spell_battle(seed: int = 4, ruleset=PHASES):
    """Play a battle by commands alone: the magic-user puts the goblins to sleep and the fighter finishes them."""
    from osrlib.crawl.session import GameSession

    session = GameSession.new(casting_party(), corridor_adventure(), seed=seed, ruleset=ruleset)
    session.execute(EnterDungeon(dungeon_id="crypt"))
    session.execute(TurnParty(facing=Direction.EAST))
    session.execute(GrantItem(character_id=FIGHTER, item_id="sword"))
    session.execute(EquipItem(character_id=FIGHTER, item_id="sword"))
    session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=20))
    if session.mode is SessionMode.ENCOUNTER:
        session.execute(EngageBattle())
    cast_once = False
    for _ in range(120):
        if session.mode is not SessionMode.TACTICAL:
            break
        grid = session.battle.grid
        if grid.round is None:
            declarations = () if cast_once else (casting(spell_id="sleep"),)
            assert session.execute(DeclareTacticalRound(declarations=declarations)).accepted
            continue
        acted = False
        acting = session.view(Visibility.PLAYER).encounter.tactical.acting
        # The magic-user goes first, because under "phases" a melee attack ends the spells phase.
        for member in sorted(acting, key=lambda member_id: member_id != MAGIC_USER):
            if member == MAGIC_USER and not cast_once and MAGIC_USER in grid.round.declarations:
                for monster_id in monster_ids(session):
                    if cast(session, "sleep", "hd_budget", targets=(monster_id,)).accepted:
                        cast_once = acted = True
                        break
            if not acted and member == FIGHTER:
                for monster_id in monster_ids(session):
                    path = _path_next_to(session, monster_id)
                    if path is not None and session.execute(MoveCombatant(character_id=FIGHTER, path=path)).accepted:
                        break
                for monster_id in monster_ids(session):
                    if act(session, FIGHTER, "attack", targets=(monster_id,), weapon_id="sword").accepted:
                        acted = True
                        break
            if acted:
                break
        if not acted:
            assert session.execute(EndTacticalTurn()).accepted
    return session


def _path_next_to(session, monster_id: str):
    """A straight walk east along the fighter's row that ends next to the monster, or `None`."""
    grid = session.battle.grid
    if monster_id not in grid.positions or FIGHTER not in grid.positions:
        return None
    (x, y), (mx, _) = grid.positions[FIGHTER].square, grid.positions[monster_id].square
    if mx - x <= 1:
        return None
    return tuple((step, y) for step in range(x, mx))


@pytest.fixture(scope="module")
def slept():
    session = spell_battle()
    assert session.mode is not SessionMode.TACTICAL
    return session


class TestASpellBattle:
    def test_the_battle_is_won_with_a_spell_cast_on_the_grid(self, slept):
        codes = [event.code for event in slept.event_log]
        assert "magic.cast.cast" in codes and "battle.ended.victory" in codes

    def test_the_command_log_replays(self, slept):
        replayed = replay_game(
            4, party_to_document(casting_party().members), corridor_adventure(), PHASES, slept.command_log
        )
        assert session_state(replayed) == session_state(slept)

    def test_a_save_at_every_command_boundary_plays_on_identically(self, slept):
        log = slept.command_log
        document = party_to_document(casting_party().members)
        for index in range(len(log) + 1):
            prefix = replay_game(4, document, corridor_adventure(), PHASES, log[:index])
            restored = load_game(json.loads(json.dumps(save_game(prefix))))
            assert session_state(restored) == session_state(prefix), index
            for entry in log[index:]:
                assert restored.execute(entry).accepted, (index, entry.command_type)
            assert session_state(restored) == session_state(slept), index


class TestAimsOnUnseenGround:
    def unseen_ground(self):
        """A corridor battle in which the party remembers only the cells west of the twelfth."""
        session = corridor_session("goblin")
        session.member(MAGIC_USER).memorized_spells = [MemorizedSpell(spell_id="fire_ball")] * 2 + [
            MemorizedSpell(spell_id="lightning_bolt")
        ]
        stand(session, monster_ids(session)[0], (24, 0))
        open_round(session, casting(spell_id="fire_ball"))
        until_acting(session, MAGIC_USER)
        for source in (session.dungeon_state.seen, session.dungeon_state.explored):
            for key in source:
                source[key] = [cell for cell in source[key] if cell[0] <= 12]
        return session

    @pytest.mark.parametrize("aim", [(30, 1), (40, 0), (30, 5), (-3, 0)])
    def test_an_aim_at_ground_the_party_hasnt_seen_is_out_of_sight_on_or_off_the_field(self, aim):
        session = self.unseen_ground()
        rejection = refuse(
            session, MAGIC_USER, "cast", "tactical.aim.out_of_sight", spell_id="fire_ball", spell_mode="damage", aim=aim
        )
        assert rejection.params == {"character": MAGIC_USER, "square": aim}

    def test_a_supplied_field_answers_off_field_because_the_party_knows_its_size(self):
        session = magic_session()
        ready(session, "fire_ball")
        refuse(
            session,
            MAGIC_USER,
            "cast",
            "tactical.aim.off_field",
            spell_id="fire_ball",
            spell_mode="damage",
            aim=(40, 1),
        )

    @pytest.mark.parametrize("toward", [(23, 1), (400, 1), (23, -50)])
    def test_a_lines_direction_takes_any_square_and_the_bolt_is_clipped_to_the_field(self, toward):
        session = corridor_session("goblin")
        session.member(MAGIC_USER).memorized_spells = [MemorizedSpell(spell_id="lightning_bolt")]
        target = monster_ids(session)[0]
        toughen(session.combatant(target), 200)
        stand(session, target, (24, 1))
        ready(session, "lightning_bolt")
        result = cast(session, "lightning_bolt", "damage", aim=(22, 1), toward=toward)
        assert result.accepted, result.rejections
        if toward[1] == 1:
            assert target in hit_ids(result)

    def test_a_cones_direction_takes_a_square_off_the_field(self):
        session = magic_session(count=1, field=HALL)
        target = monster_ids(session)[0]
        toughen(session.combatant(target), 200)
        stand(session, MAGIC_USER, (2, 1))
        stand(session, target, (8, 1))
        give(session, MAGIC_USER, "wand_of_cold", charges_remaining=5)
        open_round(session)
        until_acting(session, MAGIC_USER)
        result = act(session, MAGIC_USER, "use_item", item_id="magic-item-9001", aim=(1000, 1))
        assert result.accepted, result.rejections
        assert target in hit_ids(result)


def edges_of(battlefield: Battlefield) -> list[tuple[int, int]]:
    """A field's corners and the middle of each of its edges."""
    (west, north) = battlefield.origin
    east, south = west + battlefield.width - 1, north + battlefield.height - 1
    middle = ((west + east) // 2, (north + south) // 2)
    squares = {(x, y) for x in (west, middle[0], east) for y in (north, middle[1], south)}
    return sorted(square for square in squares if square[0] in (west, east) or square[1] in (north, south))


def off_steps(battlefield: Battlefield, square) -> list[tuple[int, int]]:
    """The steps from `square` that leave the field."""
    return [step for step in STEPS if not battlefield.in_bounds((square[0] + step[0], square[1] + step[1]))]


STEPS = [(dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if (dx, dy) != (0, 0)]

CONE = {"length_feet": 60, "width_feet": 30}
"""The wand of cold's cone."""

BOLT = {"length_feet": 60, "width_feet": 5}
"""*Lightning bolt*'s line."""


def edge_battle(derived: bool):
    """A battle with a wand of cold and *lightning bolt* in the magic-user's hands, on the room or in the corridor.

    The corridor's field is derived from the map, 30 by 2 squares from (6, 0), and the party has seen all of it.
    """
    if not derived:
        session = magic_session(count=1, seed=3)
    else:
        session = corridor_session("goblin")
        session.member(MAGIC_USER).memorized_spells = [MemorizedSpell(spell_id="lightning_bolt")]
        stand(session, monster_ids(session)[0], (33, 0))
    give(session, MAGIC_USER, "wand_of_cold", charges_remaining=5)
    toughen(session.combatant(monster_ids(session)[0]), 200)
    return session


def move_to(session, combatant_id: str, square) -> None:
    """Stand a combatant on `square`, swapping squares with whoever stands there."""
    grid = session.battle.grid
    there = next((other for other, at in grid.positions.items() if at.square == tuple(square)), None)
    if there is not None and there != combatant_id:
        stand(session, there, grid.positions[combatant_id].square)
    stand(session, combatant_id, square)


def caught_on(session, squares) -> set[str]:
    """The ids of the creatures standing on `squares`."""
    return {combatant for combatant, at in session.battle.grid.positions.items() if at.square in set(squares)}


class TestAreasOffTheEdge:
    """A cone or a line pointed off the field from its edge covers what it has on the field, which can be nothing."""

    @pytest.mark.parametrize(
        ("derived", "user", "aim"),
        [
            (False, (11, 3), (40, 3)),
            (False, (11, 3), (12, 9)),
            (False, (0, 0), (-3, -1)),
            (False, (11, 0), (12, -1)),
            (True, (35, 1), (40, 1)),
        ],
    )
    def test_the_cones_that_crashed_are_accepted(self, derived, user, aim):
        # These raised ValueError out of GameSession.execute before the fix: the aim was moved onto the field, and from
        # an edge square it could land one step off it.
        session = edge_battle(derived)
        move_to(session, MAGIC_USER, user)
        open_round(session)
        until_acting(session, MAGIC_USER)
        result = act(session, MAGIC_USER, "use_item", item_id="magic-item-9001", aim=aim)
        assert result.accepted, result.rejections
        assert hit_ids(result) == set()

    def test_the_bolt_that_crashed_is_accepted(self):
        session = edge_battle(False)
        move_to(session, MAGIC_USER, (8, 3))
        ready(session, "lightning_bolt")
        result = cast(session, "lightning_bolt", "damage", aim=(11, 3), toward=(40, 3))
        assert result.accepted, result.rejections

    @pytest.mark.parametrize("derived", [False, True], ids=["supplied", "derived"])
    def test_a_cone_pointed_off_the_field_from_each_edge_and_corner(self, derived):
        field = edge_battle(derived).battle.grid.battlefield
        cases = [(user, step, reach) for user in edges_of(field) for step in off_steps(field, user) for reach in (1, 9)]
        assert len(cases) >= 20
        for user, step, reach in cases:
            session = edge_battle(derived)
            move_to(session, MAGIC_USER, user)
            open_round(session)
            until_acting(session, MAGIC_USER)
            aim = (user[0] + step[0] * reach, user[1] + step[1] * reach)
            covered = set(area_squares(field, "cone", CONE, user, aim)) - {user}
            assert all(field.in_bounds(square) for square in covered), (user, aim)
            result = act(session, MAGIC_USER, "use_item", item_id="magic-item-9001", aim=aim)
            assert result.accepted, (user, aim, result.rejections)
            assert hit_ids(result) <= caught_on(session, covered), (user, aim)

    @pytest.mark.parametrize("derived", [False, True], ids=["supplied", "derived"])
    def test_a_line_run_off_the_field_from_each_edge_and_corner(self, derived):
        field = edge_battle(derived).battle.grid.battlefield
        caster = (2, 2) if not derived else (21, 1)
        aims = [aim for aim in edges_of(field) if aim != caster]
        cases = [(aim, step, reach) for aim in aims for step in off_steps(field, aim) for reach in (1, 10**6)]
        assert len(cases) >= 20
        for aim, step, reach in cases:
            session = edge_battle(derived)
            move_to(session, MAGIC_USER, caster)
            ready(session, "lightning_bolt")
            toward = (aim[0] + step[0] * reach, aim[1] + step[1] * reach)
            covered = area_squares(field, "line", BOLT, aim, toward)
            assert aim in covered and all(field.in_bounds(square) for square in covered), (aim, toward)
            result = cast(session, "lightning_bolt", "damage", aim=aim, toward=toward)
            assert result.accepted, (aim, toward, result.rejections)
            assert hit_ids(result) <= caught_on(session, covered), (aim, toward)


@st.composite
def edge_aims(draw, battlefield: Battlefield, origin) -> tuple[int, int]:
    """A square to aim at: the origin itself, a square of the field, one past an edge or a corner, or any square."""
    start = draw(st.sampled_from([origin, *edges_of(battlefield)]))
    step = draw(st.sampled_from(STEPS))
    reach = draw(st.sampled_from([1, 2, 5, 10**12]))
    west, north = battlefield.origin
    return draw(
        st.one_of(
            st.just(origin),
            st.tuples(
                st.integers(west, west + battlefield.width - 1), st.integers(north, north + battlefield.height - 1)
            ),
            st.just((start[0] + step[0] * reach, start[1] + step[1] * reach)),
            st.tuples(st.integers(-(10**15), 10**15), st.integers(-(10**15), 10**15)),
        )
    )


@st.composite
def placements(draw):
    """A field of 1 to 12 squares a side, numbered from (0, 0) or elsewhere, a square on it, and two aims."""
    width, height = draw(st.integers(1, 12)), draw(st.integers(1, 12))
    origin = draw(st.one_of(st.just((0, 0)), st.tuples(st.integers(0, 50), st.integers(0, 50))))
    battlefield = Battlefield(width=width, height=height, origin=origin)
    user = draw(st.sampled_from([*edges_of(battlefield), origin]))
    aim = draw(edge_aims(battlefield, user))
    toward = draw(st.one_of(st.none(), edge_aims(battlefield, aim)))
    return battlefield, user, aim, toward


_PLACING = {}


def placing_session():
    """One battle on the room, built once, whose grid each example copies onto its own field."""
    if not _PLACING:
        _PLACING["session"] = magic_session(count=1, seed=3)
    return _PLACING["session"]


@settings(max_examples=400, deadline=None)
@given(placements(), st.sampled_from([("cone", CONE), ("line", BOLT), ("sphere", {"radius_feet": 20})]))
def test_the_placement_of_an_area_never_raises_and_stays_on_the_field(case, shape):
    """Whatever the field, its origin, the user's square, and the aims, an area's placement is squares of the field or a
    refusal, and never an exception.
    """
    battlefield, user, aim, toward = case
    name, dimensions = shape
    session = placing_session()
    grid = session.battle.grid
    positions = {MAGIC_USER: grid.positions[MAGIC_USER].model_copy(update={"square": user})}
    copy = grid.model_copy(update={"battlefield": battlefield, "positions": positions})
    squares, _, refused = _area_place(session, copy, MAGIC_USER, name, dimensions, aim, toward, centred=False)
    assert all(battlefield.in_bounds(square) for square in squares)
    if refused is not None:
        assert squares == ()
    elif name == "cone":
        assert user not in squares
    else:
        assert aim in squares


@settings(max_examples=200, deadline=None)
@given(st.data())
def test_the_placement_on_a_derived_field_never_raises_and_stays_on_it(data):
    """The same on the corridor's derived field, which starts at (6, 0), from any of its squares."""
    session = corridor_session("goblin")
    grid = session.battle.grid
    battlefield = grid.battlefield
    west, north = battlefield.origin
    user = data.draw(
        st.tuples(st.integers(west, west + battlefield.width - 1), st.integers(north, north + battlefield.height - 1))
    )
    aim = data.draw(edge_aims(battlefield, user))
    toward = data.draw(st.one_of(st.none(), edge_aims(battlefield, aim)))
    name, dimensions = data.draw(st.sampled_from([("cone", CONE), ("line", BOLT)]))
    positions = {MAGIC_USER: grid.positions[MAGIC_USER].model_copy(update={"square": user})}
    copy = grid.model_copy(update={"positions": positions})
    squares, _, refused = _area_place(session, copy, MAGIC_USER, name, dimensions, aim, toward, centred=False)
    assert all(battlefield.in_bounds(square) for square in squares)
    assert refused is None or squares == ()


class TestDispel:
    @pytest.mark.parametrize("friendly_fire", [True, False])
    def test_dispel_magic_frees_a_held_member_whatever_the_friendly_fire(self, friendly_fire):
        ruleset = PHASES.model_copy(update={"aoe_friendly_fire": friendly_fire})
        session = magic_session(ruleset, count=1)
        enchant(
            session,
            FIGHTER,
            EffectDefinition(kind="hold_person_mu", condition=Condition.PARALYSED, dispellable=True),
        )
        assert any(held.condition is Condition.PARALYSED for held in session.member(FIGHTER).conditions)
        ready(session, "dispel_magic")
        result = cast(session, "dispel_magic", "dispel", aim=(2, 1))
        assert result.accepted, result.rejections
        assert not any(held.condition is Condition.PARALYSED for held in session.member(FIGHTER).conditions)


class TestMonstersAndCells:
    def test_a_monster_that_walks_into_a_webbed_cell_stops_and_is_caught(self):
        session = corridor_session("goblin")
        goblin = monster_ids(session)[0]
        stand(session, goblin, (29, 0))
        enchant(session, _cell_ref(session, session.battle.grid.field.cell_of((26, 0))), EffectDefinition(kind="web"))
        session.battle.monsters_hold_rounds = 0
        events = []
        for _ in range(8):
            if session.battle.grid.round is None:
                events.extend(open_round(session))
            elif session.ledger.active_on(goblin, "web"):
                break
            else:
                result = session.execute(EndTacticalTurn())
                assert result.accepted, result.rejections
                events.extend(result.events)
        assert session.ledger.active_on(goblin, "web")
        assert where(session, goblin) == (27, 0)

    def test_a_monster_that_walks_into_burning_oil_takes_its_damage(self):
        session = corridor_session("goblin")
        goblin = monster_ids(session)[0]
        toughen(session.combatant(goblin), 50)
        stand(session, goblin, (29, 0))
        enchant(
            session,
            _cell_ref(session, session.battle.grid.field.cell_of((27, 0))),
            EffectDefinition(kind="burning_oil_pool"),
        )
        session.battle.monsters_hold_rounds = 0
        events = []
        for _ in range(8):
            if session.battle.grid.round is None:
                events.extend(open_round(session))
            elif where(session, goblin)[0] <= 27:
                break
            else:
                result = session.execute(EndTacticalTurn())
                assert result.accepted, result.rejections
                events.extend(result.events)
        burns = [event for event in events if isinstance(event, DamageDealtEvent) and event.target_id == goblin]
        assert burns

    def fleeing(self, effect_kind: str, cell_square):
        """A goblin of a fleeing group on (25, 0), running east for the corridor's end, past a cell with an effect."""
        session = corridor_session("goblin")
        goblin = monster_ids(session)[0]
        toughen(session.combatant(goblin), 50)
        stand(session, goblin, (25, 0))
        session.encounter.groups[0].fleeing = True
        enchant(
            session,
            _cell_ref(session, session.battle.grid.field.cell_of(cell_square)),
            EffectDefinition(kind=effect_kind),
        )
        session.battle.monsters_hold_rounds = 0
        events = []
        for _ in range(8):
            if session.mode is not SessionMode.TACTICAL or session.battle.grid.round is None and events:
                break
            if session.battle.grid.round is None:
                events.extend(open_round(session))
            else:
                result = session.execute(EndTacticalTurn())
                assert result.accepted, result.rejections
                events.extend(result.events)
        return session, goblin, events

    def test_a_fleeing_monster_that_runs_into_a_webbed_cell_stops_and_is_caught(self):
        session, goblin, _ = self.fleeing("web", (28, 0))
        assert session.ledger.active_on(goblin, "web")
        assert where(session, goblin) == (28, 0)

    def test_a_fleeing_monster_that_runs_through_burning_oil_takes_its_damage(self):
        session, goblin, events = self.fleeing("burning_oil_pool", (28, 0))
        burns = [event for event in events if isinstance(event, DamageDealtEvent) and event.target_id == goblin]
        assert burns


class TestSummonedAndRemoved:
    def test_a_conjured_elemental_waits_off_the_field_and_enters_when_a_round_opens(self):
        # *Conjure elemental* is cast as a manual spell, and the referee brings the elemental in with SpawnMonsters.
        session = magic_session(count=1)
        result = session.execute(SpawnMonsters(template_id="air_elemental_greater", count_fixed=1, distance_feet=30))
        assert result.accepted, result.rejections
        elemental = session.encounter.groups[-1].monster_ids[0]
        assert elemental not in session.battle.grid.positions and elemental in session.battle.grid.waiting
        open_round(session)
        assert elemental in session.battle.grid.positions

    def test_a_disintegrated_monster_leaves_its_square(self):
        from osrlib.crawl._tactical_battle import _present

        for seed in range(60):
            session = magic_session(count=2, seed=seed)
            session.member(MAGIC_USER).memorized_spells = [MemorizedSpell(spell_id="disintegrate")]
            session.member(MAGIC_USER).level = 12
            target = monster_ids(session)[0]
            stand(session, target, (6, 3))
            ready(session, "disintegrate")
            result = cast(session, "disintegrate", "kill", targets=(target,))
            assert result.accepted, result.rejections
            if any(held.condition is Condition.DEAD for held in session.combatant(target).conditions):
                break
        else:
            raise AssertionError("the goblin always saved")
        assert target not in _present(session, session.battle.grid)
        assert target not in {
            combatant.id for combatant in session.view(Visibility.PLAYER).encounter.tactical.combatants
        }


class TestScrollForm:
    def test_a_scroll_read_in_the_other_form_than_declared_is_refused(self):
        session = magic_session()
        scroll = give(
            session, CLERIC, "spell_scroll_1", state={"spell_list": "cleric", "spells": ("cure_light_wounds",)}
        )
        open_round(session, TacticalDeclaration(character_id=CLERIC, item_id=scroll.instance_id))
        until_acting(session, CLERIC)
        refuse(
            session,
            CLERIC,
            "use_item",
            "tactical.cast.undeclared",
            item_id=scroll.instance_id,
            spell_id="cure_light_wounds",
            spell_mode="heal",
            reversed=True,
            targets=(CLERIC,),
        )


def stored(session) -> dict:
    return json.loads(json.dumps(save_game(session)))


class TestLoadChecks:
    @pytest.mark.parametrize(
        ("edit", "ruleset", "message"),
        [
            (lambda grid: grid["round"].update({"disrupted": [FIGHTER]}), PHASES, "declared no spell"),
            (lambda grid: grid["round"].update({"phase": "spells"}), COMBATANTS, "phase"),
            (lambda grid: grid["round"].update({"phase": "spells"}), INDIVIDUAL, "phase"),
            (
                lambda grid: grid["round"]["declarations"].update(
                    {FIGHTER: {"character_id": FIGHTER, "spell_id": "fire_ball"}}
                ),
                PHASES,
                "not_memorized",
            ),
            (
                lambda grid: grid["round"]["declarations"][MAGIC_USER].update({"move": "retreat"}),
                PHASES,
                "cast_cannot_move",
            ),
            (
                lambda grid: grid["round"]["declarations"][MAGIC_USER].update({"spell_id": "magic_missile"}),
                PHASES,
                "not_memorized",
            ),
        ],
    )
    def test_a_save_with_a_bad_record_of_the_casts_is_refused(self, edit, ruleset, message):
        session = magic_session(ruleset)
        open_round(session, casting(spell_id="sleep"))
        document = stored(session)
        edit(document["payload"]["run"]["battle"]["grid"])
        with pytest.raises(ContentValidationError, match=message):
            load_game(document)

    def test_a_round_with_a_cast_spent_and_a_spell_disrupted_loads(self):
        session = magic_session(PHASES)
        open_round(session, casting(spell_id="sleep"), casting(CLERIC, "cure_light_wounds"))
        session.member(MAGIC_USER).memorized_spells = []
        session.member(CLERIC).memorized_spells = []
        session.battle.grid.round.finished = [*session.battle.grid.round.finished, MAGIC_USER]
        session.battle.grid.round.disrupted = [CLERIC]
        restored = load_game(stored(session))
        assert session_state(restored) == session_state(session)


class TestTheView:
    def test_the_view_lists_who_still_casts_and_whose_spell_was_lost(self):
        session = magic_session(PHASES)
        open_round(session, casting(spell_id="sleep"), casting(CLERIC, "cure_light_wounds"))
        tactical = session.view(Visibility.PLAYER).encounter.tactical
        order = session.battle.grid.round.order
        assert tactical.casting == tuple(member for member in order if member in (CLERIC, MAGIC_USER))
        assert tactical.disrupted == ()
        assert cast(session, "sleep", "hd_budget", targets=(monster_ids(session)[0],)).accepted
        assert session.view(Visibility.PLAYER).encounter.tactical.casting == (CLERIC,)


class TestUnseenInTheEvents:
    PILLAR = Battlefield(width=12, height=4, blocked=((4, 0), (4, 1), (4, 2)), exits=("0,1:west",))

    def test_a_fire_ball_tells_the_players_nothing_of_an_invisible_monster_behind_a_pillar(self):
        session = magic_session(count=2, field=self.PILLAR, seed=2)
        seen, hidden = monster_ids(session)
        stand(session, seen, (7, 3))
        stand(session, hidden, (5, 0))
        unseen(session, hidden)
        toughen(session.combatant(hidden), 1)
        assert hidden not in _seen_monsters(session, session.battle.grid)
        ready(session, "fire_ball")
        result = cast(session, "fire_ball", "damage", aim=(7, 3))
        assert result.accepted, result.rejections
        assert hidden in hit_ids(result)
        shown = [player_copy(event) for event in result.events]
        assert not [event for event in shown if event is not None and hidden in event.model_dump_json()]
        selected = [event for event in result.events if isinstance(event, TargetsSelectedEvent)]
        assert selected and hidden in selected[0].target_ids

    def test_an_invisible_monster_in_a_confusion_is_left_out_of_the_cast_the_players_see(self):
        session = magic_session(count=2)
        seen, hidden = monster_ids(session)
        unseen(session, hidden)
        stand(session, seen, (7, 2))
        stand(session, hidden, (7, 3))
        ready(session, "confusion")
        result = cast(session, "confusion", "confuse", aim=(7, 2))
        assert result.accepted, result.rejections
        cast_event = next(event for event in result.events if isinstance(event, SpellCastEvent))
        assert hidden in cast_event.target_ids or any(
            isinstance(event, TargetsSelectedEvent) and hidden in event.target_ids for event in result.events
        )
        shown = [player_copy(event) for event in result.events]
        assert not [event for event in shown if event is not None and hidden in event.model_dump_json()]


# ---------------------------------------------------------------------- a member who isn't on the field (#739)


def kill(session, member_id: str) -> None:
    member = session.member(member_id)
    member.conditions = (*member.conditions, ActiveCondition(condition=Condition.DEAD, effect_id="effect-9300"))


def take_off(session, member_id: str) -> None:
    grid = session.battle.grid
    grid.positions = {key: value for key, value in grid.positions.items() if key != member_id}


class TestTargetsOffTheField:
    @pytest.mark.parametrize(("spell_id", "mode"), [("light_mu", "illuminate"), ("sleep", "single_4_plus")])
    def test_a_spell_can_t_name_a_dead_member(self, spell_id, mode):
        session = magic_session()
        kill(session, FIGHTER)
        open_round(session, casting(MAGIC_USER, spell_id))
        until_acting(session, MAGIC_USER)
        refuse(
            session,
            MAGIC_USER,
            "cast",
            "tactical.target.unknown",
            spell_id=spell_id,
            spell_mode=mode,
            targets=(FIGHTER,),
        )

    def test_a_cure_can_t_name_a_dead_member(self):
        session = magic_session()
        kill(session, FIGHTER)
        open_round(session, casting(CLERIC, "cure_light_wounds"))
        until_acting(session, CLERIC)
        refuse(
            session,
            CLERIC,
            "cast",
            "tactical.target.unknown",
            spell_id="cure_light_wounds",
            spell_mode="heal",
            targets=(FIGHTER,),
        )

    def test_raise_dead_names_a_body_on_the_field(self):
        # The page of *raise dead* brings back a dead character, so its body stays a target.
        session = magic_session()
        session.member(CLERIC).memorized_spells = [MemorizedSpell(spell_id="raise_dead")]
        kill(session, FIGHTER)
        open_round(session, casting(CLERIC, "raise_dead"))
        until_acting(session, CLERIC)
        assert cast(session, "raise_dead", "restore_life", member_id=CLERIC, targets=(FIGHTER,)).accepted

    @pytest.mark.parametrize(
        ("member_id", "action", "fields"),
        [
            (MAGIC_USER, "cast", {"spell_id": "light_mu", "spell_mode": "illuminate"}),
            (MAGIC_USER, "give_item", {"item_id": "dagger"}),
            (MAGIC_USER, "wake", {}),
            (THIEF, "use_item", {"item_id": "magic-item-9001"}),
        ],
    )
    def test_no_action_can_name_a_member_with_no_square(self, member_id, action, fields):
        session = magic_session()
        give(session, THIEF, "potion_of_healing")
        enchant(session, FIGHTER, EffectDefinition(kind="sleep", condition=Condition.ASLEEP))
        take_off(session, FIGHTER)
        open_round(session, *([casting(MAGIC_USER, "light_mu")] if action == "cast" else []))
        until_acting(session, member_id)
        refuse(session, member_id, action, "tactical.target.unknown", targets=(FIGHTER,), **fields)

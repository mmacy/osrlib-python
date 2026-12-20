"""A creature has a condition or it doesn't, however many effects give it (issue #774).

The SRD says nothing about a second paralysis on a creature that is already paralysed, so the reading is osrlib's. A
further paralysing hit resolves as the monster's page says, with its save and, on a failed save, its duration roll, and
the ledger keeps that hit's effect beside the first. The creature has the condition while any effect gives it: its
`conditions` in the player view list it once, and a group's `condition_counts` count the creature once. The condition
events stay per effect, one `condition_gained` for each effect that gives the condition and one `condition_removed`
for each that ends. The same holds for every condition and every source, on party members and on monsters.
"""

import json
from pathlib import Path

import pytest

from crawl_fixtures import build_adventure, build_party
from osrlib.core.clock import ROUNDS_PER_TURN, GameClock, TimeUnit
from osrlib.core.combat import incapacitated
from osrlib.core.effects import (
    EFFECTS_STREAM,
    Condition,
    EffectDefinition,
    EffectsLedger,
    ModifierSpec,
    has_condition,
)
from osrlib.core.events import ConditionGainedEvent, ConditionRemovedEvent, EffectAttachedEvent, Visibility
from osrlib.core.monsters import MONSTER_SPAWN_STREAM, IdAllocator, spawn_monster
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MemorizedSpell
from osrlib.crawl.commands import (
    AdvanceTime,
    CastSpell,
    EngageBattle,
    EnterDungeon,
    SessionMode,
    SetPartyColumns,
    SpawnMonsters,
)
from osrlib.crawl.session import GameSession
from osrlib.data import load_monsters
from osrlib.persistence import load_game
from test_casting import Harness, build_caster
from test_monster_attack_effects import (
    ALWAYS_FAIL,
    _character,
    _effect_attacks,
    _effects_with,
    _force_saves,
    _game,
    _saves,
    _until_hit,
)
from test_tactical_battle import ALL_RULESETS, CLERIC, FIGHTER, MAGIC_USER, PHASES, RULESET_IDS, finish_round
from test_tactical_magic import cast, casting, magic_session, monster_ids, open_round, stand, until_acting
from test_tactical_monsters import MEMBERS, monsters_turn, toughen

SAVE_2_33_0_PARALYSED = Path(__file__).parent / "saves" / "carcass_crawler_paralysed_2.33.0.json"
"""An abstract battle in which a carcass crawler's tentacles have paralysed a fighter seven times over, saved by osrlib
2.33.0 from the `v2.33.0` tag, with a `paralysed` record for each paralysing hit."""


def _paralysis(turns: int, kind: str = "paralysis", *, dispellable: bool = False) -> EffectDefinition:
    return EffectDefinition(
        kind=kind,
        condition=Condition.PARALYSED,
        duration_unit=TimeUnit.TURN,
        duration_amount=turns,
        dispellable=dispellable,
    )


def _gained(events, target_id: str, condition: Condition = Condition.PARALYSED) -> list[ConditionGainedEvent]:
    return [
        event
        for event in events
        if isinstance(event, ConditionGainedEvent)
        and event.target_id == target_id
        and event.condition == condition.value
    ]


def _removed(events, target_id: str, condition: Condition = Condition.PARALYSED) -> list[ConditionRemovedEvent]:
    return [
        event
        for event in events
        if isinstance(event, ConditionRemovedEvent)
        and event.target_id == target_id
        and event.condition == condition.value
    ]


def _attached(events, target_id: str, kind: str) -> list[EffectAttachedEvent]:
    return [
        event
        for event in events
        if isinstance(event, EffectAttachedEvent) and event.target_ref == target_id and event.kind == kind
    ]


def _member_conditions(session, member_id: str) -> tuple[str, ...]:
    (member,) = [view for view in session.view(Visibility.PLAYER).party if view.id == member_id]
    return member.conditions


def _goblin():
    streams = RngStreams(master_seed=5)
    goblin = spawn_monster(load_monsters().get("goblin"), id="monster-0001", stream=streams.get(MONSTER_SPAWN_STREAM))
    return goblin, streams


# ---------------------------------------------------------------------- the kernel


class TestTheLedger:
    """The ledger keeps one effect per source, and the creature has the condition while any of them gives it."""

    def test_each_source_attaches_its_effect_and_reports_its_gain(self):
        goblin, _ = _goblin()
        registry = {goblin.id: goblin}
        ledger, clock, allocator = EffectsLedger(), GameClock(), IdAllocator()

        first, events = ledger.attach(_paralysis(2), goblin.id, clock=clock, allocator=allocator, registry=registry)
        assert [event.code for event in events] == ["effects.effect.attached", "effects.condition.gained"]
        second, events = ledger.attach(_paralysis(5), goblin.id, clock=clock, allocator=allocator, registry=registry)
        assert [event.code for event in events] == ["effects.effect.attached", "effects.condition.gained"]

        assert first is not None and second is not None
        assert events[1].effect_id == second.effect_id
        assert [effect.effect_id for effect in ledger.active_on(goblin.id)] == [first.effect_id, second.effect_id]
        assert [record.effect_id for record in goblin.conditions] == [first.effect_id, second.effect_id]

    def test_the_condition_lasts_until_its_last_source_expires(self):
        goblin, streams = _goblin()
        registry = {goblin.id: goblin}
        ledger, clock, allocator = EffectsLedger(), GameClock(), IdAllocator()
        ledger.attach(_paralysis(5), goblin.id, clock=clock, allocator=allocator, registry=registry)
        shorter, _ = ledger.attach(_paralysis(2), goblin.id, clock=clock, allocator=allocator, registry=registry)
        assert shorter is not None

        events = ledger.advance(clock, 2, TimeUnit.TURN, registry, stream=streams.get(EFFECTS_STREAM))
        assert [event.code for event in events] == ["effects.effect.expired", "effects.condition.removed"]
        assert events[1].effect_id == shorter.effect_id
        assert has_condition(goblin, Condition.PARALYSED)

        events = ledger.advance(clock, 3, TimeUnit.TURN, registry, stream=streams.get(EFFECTS_STREAM))
        assert [event.code for event in events] == ["effects.effect.expired", "effects.condition.removed"]
        assert not has_condition(goblin, Condition.PARALYSED)
        assert goblin.conditions == ()

    @pytest.mark.parametrize("released_first", [0, 1])
    def test_releasing_one_source_keeps_the_condition(self, released_first):
        goblin, _ = _goblin()
        registry = {goblin.id: goblin}
        ledger, clock, allocator = EffectsLedger(), GameClock(), IdAllocator()
        effects = [
            ledger.attach(_paralysis(turns), goblin.id, clock=clock, allocator=allocator, registry=registry)[0]
            for turns in (2, 5)
        ]
        first, last = effects[released_first], effects[1 - released_first]
        assert first is not None and last is not None

        events = ledger.release(first.effect_id, registry)
        assert [event.code for event in events] == ["effects.effect.released", "effects.condition.removed"]
        assert events[1].effect_id == first.effect_id
        assert has_condition(goblin, Condition.PARALYSED)
        events = ledger.release(last.effect_id, registry)
        assert [event.code for event in events] == ["effects.effect.released", "effects.condition.removed"]
        assert not has_condition(goblin, Condition.PARALYSED)

    def test_dispel_magic_ends_hold_person_and_leaves_a_ghouls_paralysis(self):
        harness = Harness()
        cleric = build_caster("cleric", 3, memorized=("hold_person_c",))
        magic_user = build_caster("magic_user", 6, spell_book=("dispel_magic",), memorized=("dispel_magic",))
        victim = build_caster("fighter", 1, name="victim")
        harness.add(cleric, magic_user, victim)
        ward = EffectDefinition(kind="test_save_ward", modifiers=(ModifierSpec(kind="save_bonus", value=ALWAYS_FAIL),))
        harness.ledger.attach(
            ward, victim.id, clock=harness.clock, allocator=harness.allocator, registry=harness.registry
        )
        ghoul, _ = harness.ledger.attach(
            _paralysis(5), victim.id, clock=harness.clock, allocator=harness.allocator, registry=harness.registry
        )
        assert ghoul is not None

        held = harness.cast(cleric, "hold_person_c", "individual", targets=[victim])
        (hold,) = _attached(held.events, victim.id, "hold_person_c")
        assert [event.effect_id for event in _gained(held.events, victim.id)] == [hold.effect_id]

        dispelled = harness.cast(magic_user, "dispel_magic", "dispel", targets=[victim])
        assert [effect.definition.kind for effect in _effects_with(harness, victim, Condition.PARALYSED)] == [
            "paralysis"
        ], "the dispel ends the spell's effect and not the monster's"
        assert [event.effect_id for event in _removed(dispelled.events, victim.id)] == [hold.effect_id]
        assert has_condition(victim, Condition.PARALYSED)
        assert [record.effect_id for record in victim.conditions] == [ghoul.effect_id]


# ---------------------------------------------------------------------- battles


def _crawler_battle():
    """A fighter alone in the front rank against a carcass crawler, with a companion behind out of its reach.

    The party stands one abreast, so the crawler's tentacles reach only the fighter. The companion can still act at
    each round's end, so the party isn't helpless and the battle goes on (#773).
    """
    game = _game(4, [_character("Hild"), _character("Brakk")])
    assert game.execute(SetPartyColumns(columns=1)).accepted
    result = game.execute(SpawnMonsters(template_id="carcass_crawler", count_fixed=1, distance_feet=5))
    assert result.accepted
    surprise = [event for event in result.events if event.code == "encounter.surprise.rolled"]
    assert surprise and all(event.roll is None or event.roll > event.threshold for event in surprise), (
        "precondition: neither side is surprised, so every attack happens in a resolved round"
    )
    assert game.execute(EngageBattle()).accepted
    assert game.mode is SessionMode.BATTLE
    monster = game.monsters[game.encounter.groups[0].monster_ids[0]]
    fighter, companion = game.party.members
    return game, monster, fighter, companion


def _assert_out_of_reach(events, companion) -> None:
    assert not any(getattr(event, "defender_id", None) == companion.id for event in events), (
        "precondition: the crawler can't reach the companion"
    )
    assert not incapacitated(companion), "precondition: the companion can act, so the battle goes on"


class TestAnAbstractBattle:
    """A carcass crawler's eight tentacles paralyse a fighter once, however many of them land."""

    def test_each_hit_still_saves_and_the_fighter_is_paralysed_once(self):
        game, monster, fighter, companion = _crawler_battle()
        _force_saves(game, fighter, ALWAYS_FAIL)

        events = _until_hit(game, fighter, _effect_attacks(monster, "paralysis"))

        _assert_out_of_reach(events, companion)
        failed = [save for save in _saves(events, fighter.id, "paralysis") if save.code == "combat.save.failed"]
        assert len(failed) >= 2, "precondition: more than one paralysing hit lands in the round"
        assert len(_attached(events, fighter.id, "paralysis")) == len(failed), "each failed save attaches its effect"
        assert len(_effects_with(game, fighter, Condition.PARALYSED)) == len(failed)
        assert len(_gained(events, fighter.id)) == len(failed), "the events are per effect"
        assert _member_conditions(game, fighter.id) == ("paralysed",)

    def test_a_later_round_of_hits_still_shows_the_condition_once(self):
        game, monster, fighter, companion = _crawler_battle()
        _force_saves(game, fighter, ALWAYS_FAIL)
        names = _effect_attacks(monster, "paralysis")
        _assert_out_of_reach(_until_hit(game, fighter, names), companion)

        events = _until_hit(game, fighter, names)

        _assert_out_of_reach(events, companion)

        attached = _attached(events, fighter.id, "paralysis")
        assert attached, "precondition: the later hits paralyse again"
        assert [event.effect_id for event in _gained(events, fighter.id)] == [event.effect_id for event in attached]
        assert _member_conditions(game, fighter.id) == ("paralysed",)


class TestATacticalBattle:
    """The issue's battle: a carcass crawler on the grid, each member it hits paralysed once."""

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_member_the_crawler_hits_again_and_again_is_paralysed_once(self, ruleset):
        session = magic_session(ruleset, template="carcass_crawler", count=1, hold=False)
        toughen(session)
        for member in session.party.members:
            _force_saves(session, member, ALWAYS_FAIL)
        stand(session, monster_ids(session)[0], (3, 1))

        events = [event for _ in range(4) for event in monsters_turn(session)]

        attached = {member: len(_attached(events, member, "paralysis")) for member in MEMBERS}
        assert max(attached.values()) >= 2, "precondition: the crawler paralyses one member more than once"
        for member in MEMBERS:
            assert len(_gained(events, member)) == attached[member], "the events are per effect"
            assert _member_conditions(session, member) == (("paralysed",) if attached[member] else ())

    def test_a_goblin_held_twice_counts_once_in_its_group(self):
        session = magic_session(PHASES, template="goblin", count=2)
        goblin = monster_ids(session)[0]
        _force_saves(session, session.combatant(goblin), ALWAYS_FAIL)

        gained = []
        for _ in range(2):
            open_round(session, casting(spell_id="hold_person_mu"))
            until_acting(session, MAGIC_USER)
            result = cast(session, "hold_person_mu", "individual", targets=(goblin,))
            assert result.accepted, result.rejections
            assert _attached(result.events, goblin, "hold_person_mu"), "precondition: each hold takes"
            gained.append(len(_gained(result.events, goblin)))
            finish_round(session)

        assert gained == [1, 1]
        assert len(_effects_with(session, session.combatant(goblin), Condition.PARALYSED)) == 2
        (group,) = session.view(Visibility.PLAYER).encounter.groups
        assert group.visible_conditions == ("paralysed",)
        assert group.condition_counts == {"paralysed": 1}


# ---------------------------------------------------------------------- removal


def _exploring_session() -> GameSession:
    session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=5, ruleset=Ruleset())
    assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
    return session


def _paralyse(session: GameSession, member_id: str, *definitions: EffectDefinition) -> list[str]:
    ids = []
    for definition in definitions:
        effect, _ = session.ledger.attach(
            definition, member_id, clock=session.clock, allocator=session.allocator, registry=session.registry()
        )
        assert effect is not None
        ids.append(effect.effect_id)
    return ids


class TestRemoval:
    """Outside a battle, the condition ends when its last source expires, or at a cure that ends every source."""

    def test_the_paralysis_ends_at_the_latest_expiry(self):
        session = _exploring_session()
        start = session.clock.rounds
        _, longest, _ = _paralyse(session, FIGHTER, _paralysis(2), _paralysis(5), _paralysis(3))
        assert _member_conditions(session, FIGHTER) == ("paralysed",)

        result = session.execute(AdvanceTime(n=4, unit=TimeUnit.TURN))
        assert result.accepted
        assert [event.code for event in result.events].count("effects.effect.expired") == 2
        assert len(_removed(result.events, FIGHTER)) == 2, "the events are per effect"
        assert _member_conditions(session, FIGHTER) == ("paralysed",)

        result = session.execute(AdvanceTime(n=1, unit=TimeUnit.TURN))
        assert [event.effect_id for event in _removed(result.events, FIGHTER)] == [longest]
        assert session.clock.rounds == start + 5 * ROUNDS_PER_TURN
        assert _member_conditions(session, FIGHTER) == ()

    def test_cure_light_wounds_ends_every_source(self):
        session = _exploring_session()
        session.member(CLERIC).memorized_spells = [MemorizedSpell(spell_id="cure_light_wounds")]
        _paralyse(
            session,
            FIGHTER,
            _paralysis(5),
            _paralysis(3),
            _paralysis(4, "hold_person_c", dispellable=True),
        )
        assert _member_conditions(session, FIGHTER) == ("paralysed",)

        result = session.execute(
            CastSpell(character_id=CLERIC, spell_id="cure_light_wounds", mode="cure_paralysis", targets=(FIGHTER,))
        )

        assert result.accepted, result.rejections
        assert [event.code for event in result.events].count("effects.effect.released") == 3
        assert len(_removed(result.events, FIGHTER)) == 3, "the events are per effect"
        assert not _effects_with(session, session.member(FIGHTER), Condition.PARALYSED)
        assert _member_conditions(session, FIGHTER) == ()


# ---------------------------------------------------------------------- a save from before


class TestASaveWithRepeatedConditions:
    """A save that osrlib 2.33.0 wrote, holding a record for each paralysing hit, loads and shows the condition once."""

    def test_the_member_shows_the_condition_once(self):
        session = load_game(json.loads(SAVE_2_33_0_PARALYSED.read_text()))
        fighter = session.party.members[0]
        records = [record for record in fighter.conditions if record.condition is Condition.PARALYSED]
        assert len(records) > 1, "precondition: the save holds the repeated records"

        assert _member_conditions(session, fighter.id) == ("paralysed",)

    def test_the_condition_ends_when_the_last_paralysis_runs_out(self):
        session = load_game(json.loads(SAVE_2_33_0_PARALYSED.read_text()))
        fighter = session.party.members[0]
        effects = _effects_with(session, fighter, Condition.PARALYSED)
        last = max(effect.expires_round for effect in effects)

        result = session.execute(AdvanceTime(n=last - 1 - session.clock.rounds, unit=TimeUnit.ROUND))
        assert result.accepted
        assert _member_conditions(session, fighter.id) == ("paralysed",)

        result = session.execute(AdvanceTime(n=1, unit=TimeUnit.ROUND))
        assert result.accepted
        assert not has_condition(fighter, Condition.PARALYSED)
        assert _member_conditions(session, fighter.id) == ()

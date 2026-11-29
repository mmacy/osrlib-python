"""Negated conditions, counted flags, and the defeat outcome a trigger can require (#485).

Before this change, an authored condition tested only equality or presence, a `monster_defeated` pattern matched a
monster that fled or was turned as well as one that was killed, and the only way to count was a chain of once-only
triggers listed in reverse order. These tests pin the additions that replace that chain:

- `negate` on every condition, which inverts it, so a negated flag condition holds while the flag is unset.
- `FlagAtLeastCondition`, which holds for a stored `int` of at least its value, never for a `bool` or a string.
- `IncrementFlag`, a referee command and consequence that counts an unset flag as 0 and refuses a flag that holds
  anything but a whole number.
- `MonsterDefeatedPattern.outcome`, which narrows a defeat to `slain` or `routed`.
"""

import json

import pytest
from pydantic import TypeAdapter, ValidationError

from crawl_fixtures import build_adventure, build_party
from osrlib.core.effects import EffectDefinition, EffectsLedger
from osrlib.core.items import ItemInstance
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    BattleDeclaration,
    ConsequenceCommand,
    EngageBattle,
    EnterDungeon,
    EquipItem,
    GrantItem,
    IncrementFlag,
    OpenDoor,
    RemoveMember,
    ResolveBattleRound,
    SetFlag,
    SpawnMonsters,
    parse_command,
)
from osrlib.crawl.dungeon import Direction, DoorSpec, DungeonSpec, Edge, EdgeKind, LevelSpec, WanderingSpec
from osrlib.crawl.events import FlagSetEvent, MonsterDefeatedEvent, NoteRecordedEvent
from osrlib.crawl.gates import (
    ConditionSpec,
    EffectActiveCondition,
    FlagAtLeastCondition,
    FlagEqualsCondition,
    GateSpec,
    HasItemCondition,
    condition_holds,
)
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import GameSession, SessionMode
from osrlib.crawl.triggers import FlagSetPattern, MonsterDefeatedPattern, TriggerSpec
from osrlib.data import load_equipment
from osrlib.errors import ContentValidationError
from osrlib.persistence import save_game

CONDITIONS = TypeAdapter(ConditionSpec)


def hold(condition, *, members=(), flags=None, ledger=None) -> bool:
    return condition_holds(
        condition, members=list(members), flags=flags if flags is not None else {}, ledger=ledger or EffectsLedger()
    )


class TestNegation:
    def test_a_negated_flag_condition_holds_while_the_flag_is_unset_or_different(self):
        unraised = FlagEqualsCondition(key="portcullis", value="raised", negate=True)
        assert hold(unraised), "a flag that was never written holds a negated condition"
        assert hold(unraised, flags={"portcullis": "lowered"})
        assert not hold(unraised, flags={"portcullis": "raised"})

    def test_a_negated_flag_condition_keeps_the_strict_comparison(self):
        not_one = FlagEqualsCondition(key="count", value=1, negate=True)
        assert hold(not_one, flags={"count": True}), "a stored True is not 1, so not-1 holds"

    def test_a_negated_item_condition_holds_while_nobody_carries_the_item(self):
        party = build_party().members
        no_idol = HasItemCondition(item_id="holy_water", negate=True)
        assert hold(no_idol, members=party)
        party[2].inventory.items.append(ItemInstance(template=load_equipment().get("holy_water")))
        assert not hold(no_idol, members=party)

    def test_a_negated_effect_condition_holds_while_no_member_has_the_effect(self):
        session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=3)
        unwarded = EffectActiveCondition(kind="ward_of_the_deep", negate=True)
        members = session.party.members
        assert hold(unwarded, members=members, ledger=session.ledger)
        ward = EffectDefinition(kind="ward_of_the_deep", duration_unit="turn", duration_amount=6)
        session.ledger.attach(
            ward, members[0].id, clock=session.clock, allocator=session.allocator, registry=session.registry()
        )
        assert not hold(unwarded, members=members, ledger=session.ledger)

    def test_a_negated_condition_cannot_take_a_toll(self):
        with pytest.raises(ValidationError, match="cannot consume"):
            HasItemCondition(item_id="iron_spikes", consumes=True, negate=True)
        with pytest.raises(ValidationError, match="cannot consume"):
            CONDITIONS.validate_python(
                {"condition_type": "has_item", "item_id": "iron_spikes", "consumes": True, "negate": True}
            )

    @pytest.mark.parametrize(
        "document",
        [
            {"condition_type": "has_item", "item_id": "holy_water"},
            {"condition_type": "flag_equals", "key": "lever", "value": "pulled"},
            {"condition_type": "effect_active", "kind": "ward"},
        ],
    )
    def test_a_document_without_the_field_reads_as_not_negated(self, document):
        assert CONDITIONS.validate_python(document).negate is False


def gated_by_absence() -> Adventure:
    """A one-door corridor whose door refuses a party carrying holy water."""
    sentinel = GateSpec(condition=HasItemCondition(item_id="holy_water", negate=True))
    door = Edge(kind=EdgeKind.DOOR, door=DoorSpec(requires=sentinel))
    level = LevelSpec(
        number=1, width=2, height=1, entrance=(0, 0), edges={"1,0:west": door}, wandering=WanderingSpec(chance_in_six=0)
    )
    crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
    return Adventure(name="Unholy", town=TownSpec(name="Startingdale"), dungeons=(crypt,))


class TestNegatedGate:
    def test_a_negated_gate_refuses_the_party_that_carries_the_item_and_costs_nothing(self):
        session = GameSession.new(build_party(), gated_by_absence(), seed=7)
        session.execute(GrantItem(character_id="character-0001", item_id="holy_water"))
        session.execute(EnterDungeon(dungeon_id="crypt"))
        before = save_game(session)
        refused = session.execute(OpenDoor(direction=Direction.EAST))
        assert [rejection.code for rejection in refused.rejections] == ["exploration.door.gate_refused"]
        assert save_game(session) == before

    def test_a_negated_gate_opens_for_the_party_that_carries_nothing(self):
        session = GameSession.new(build_party(), gated_by_absence(), seed=7)
        session.execute(EnterDungeon(dungeon_id="crypt"))
        opened = session.execute(OpenDoor(direction=Direction.EAST))
        assert opened.accepted, [rejection.code for rejection in opened.rejections]


class TestNegatedItemIsNoQuestItem:
    def test_a_member_carrying_the_item_a_negated_gate_refuses_can_leave_with_it(self):
        session = GameSession.new(build_party(), gated_by_absence(), seed=7)
        session.execute(GrantItem(character_id="character-0002", item_id="holy_water"))
        assert session.execute(RemoveMember(character_id="character-0002")).accepted

    def test_the_same_item_in_a_gate_that_wants_it_keeps_the_member(self):
        wanted = gated_by_absence().model_dump(mode="json")
        edge = wanted["dungeons"][0]["levels"][0]["edges"]["1,0:west"]
        edge["door"]["requires"]["condition"]["negate"] = False
        session = GameSession.new(build_party(), Adventure.model_validate(wanted), seed=7)
        session.execute(GrantItem(character_id="character-0002", item_id="holy_water"))
        refused = session.execute(RemoveMember(character_id="character-0002"))
        assert [rejection.code for rejection in refused.rejections] == ["party.remove.carries_quest_item"]


class TestFlagAtLeast:
    def test_it_holds_for_a_stored_whole_number_at_least_its_value(self):
        eight = FlagAtLeastCondition(key="skeletons", value=8)
        assert hold(eight, flags={"skeletons": 8})
        assert hold(eight, flags={"skeletons": 9})
        assert not hold(eight, flags={"skeletons": 7})

    @pytest.mark.parametrize("stored", [None, True, "8", "many"])
    def test_an_unset_flag_a_bool_and_a_string_never_satisfy_it(self, stored):
        flags = {} if stored is None else {"skeletons": stored}
        assert not hold(FlagAtLeastCondition(key="skeletons", value=1), flags=flags)
        assert hold(FlagAtLeastCondition(key="skeletons", value=1, negate=True), flags=flags)

    def test_negated_it_holds_below_the_value(self):
        fewer = FlagAtLeastCondition(key="skeletons", value=3, negate=True)
        assert hold(fewer, flags={"skeletons": 2})
        assert not hold(fewer, flags={"skeletons": 3})

    @pytest.mark.parametrize("value", [True, False, "3", 0, -1, 1_000_001, 2.0])
    def test_the_value_is_a_whole_number_from_one_to_a_million(self, value):
        with pytest.raises(ValidationError):
            CONDITIONS.validate_python({"condition_type": "flag_at_least", "key": "skeletons", "value": value})

    def test_it_round_trips_through_a_document(self):
        condition = FlagAtLeastCondition(key="skeletons", value=8)
        assert CONDITIONS.validate_json(json.dumps(CONDITIONS.dump_python(condition, mode="json"))) == condition


class TestIncrementFlag:
    def session(self) -> GameSession:
        return GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=11)

    def test_an_unset_flag_counts_from_zero_and_the_event_carries_the_new_count(self):
        session = self.session()
        first = session.execute(IncrementFlag(key="skeletons"))
        assert first.events == (FlagSetEvent(key="skeletons", value=1),)
        second = session.execute(IncrementFlag(key="skeletons", by=4))
        assert second.events == (FlagSetEvent(key="skeletons", value=5),)
        assert session.flags["skeletons"] == 5
        assert session.command_log[-1] == IncrementFlag(key="skeletons", by=4)

    @pytest.mark.parametrize("stored", ["pulled", True, False])
    def test_a_flag_that_holds_something_else_is_refused_at_no_cost(self, stored):
        session = self.session()
        session.execute(SetFlag(key="lever", value=stored))
        before = save_game(session)
        refused = session.execute(IncrementFlag(key="lever"))
        assert not refused.accepted
        assert [(rejection.code, rejection.params) for rejection in refused.rejections] == [
            ("session.command.flag_not_a_count", {"key": "lever"})
        ]
        assert save_game(session) == before

    def test_an_increment_past_the_largest_count_a_condition_can_test_is_refused_at_no_cost(self):
        session = self.session()
        session.execute(IncrementFlag(key="skeletons", by=1_000_000))
        before = save_game(session)
        refused = session.execute(IncrementFlag(key="skeletons"))
        assert [(rejection.code, rejection.params) for rejection in refused.rejections] == [
            ("session.command.flag_count_limit", {"key": "skeletons", "limit": 1_000_000})
        ]
        assert save_game(session) == before

    def test_a_counter_trigger_past_the_limit_is_dropped_with_a_note(self):
        counter = TriggerSpec(
            id="count", when=FlagSetPattern(key="go"), consequences=(IncrementFlag(key="n", by=1_000_000),) * 2
        )
        adventure = build_adventure(wandering_chance=0).model_copy(update={"triggers": (counter,)})
        session = GameSession.new(build_party(), adventure, seed=11)
        session.register_listener(Interpreter(session))
        result = session.execute(SetFlag(key="go", value=True))
        assert [event.text for event in result.events if isinstance(event, NoteRecordedEvent)] == [
            "trigger count: consequence 1 (increment_flag) dropped (session.command.flag_count_limit)"
        ]
        assert session.flags["n"] == 1_000_000

    def test_the_ceiling_is_the_largest_count_a_condition_can_test(self):
        from osrlib.crawl.gates import _FLAG_COUNT_LIMIT

        assert FlagAtLeastCondition(key="n", value=_FLAG_COUNT_LIMIT).value == _FLAG_COUNT_LIMIT
        assert IncrementFlag(key="n", by=_FLAG_COUNT_LIMIT).by == _FLAG_COUNT_LIMIT
        with pytest.raises(ValidationError):
            FlagAtLeastCondition(key="n", value=_FLAG_COUNT_LIMIT + 1)

    @pytest.mark.parametrize("by", [0, -1, True, "1", 1_000_001])
    def test_by_is_a_whole_number_from_one_to_a_million(self, by):
        with pytest.raises(ContentValidationError, match="increment_flag.by"):
            parse_command({"command_type": "increment_flag", "key": "skeletons", "by": by})

    def test_it_is_legal_once_the_session_has_ended(self):
        session = self.session()
        session.mode = SessionMode.VICTORY
        assert session.execute(IncrementFlag(key="epilogue")).accepted

    def test_it_is_an_authored_consequence(self):
        consequence = TypeAdapter(ConsequenceCommand).validate_python(
            {"command_type": "increment_flag", "key": "skeletons"}
        )
        assert consequence == IncrementFlag(key="skeletons")

    def test_a_trigger_that_increments_a_string_flag_is_dropped_with_a_note(self):
        counter = TriggerSpec(id="count", when=FlagSetPattern(key="go"), consequences=(IncrementFlag(key="lever"),))
        adventure = build_adventure(wandering_chance=0).model_copy(update={"triggers": (counter,)})
        session = GameSession.new(build_party(), adventure, seed=11)
        session.register_listener(Interpreter(session))
        session.execute(SetFlag(key="lever", value="pulled"))
        result = session.execute(SetFlag(key="go", value=True))
        assert [event.text for event in result.events if isinstance(event, NoteRecordedEvent)] == [
            "trigger count: consequence 0 (increment_flag) dropped (session.command.flag_not_a_count)"
        ]
        assert session.flags["lever"] == "pulled"


# Counting defeats through play.

GOBLINS = 3


def counting_adventure(outcome: str | None) -> Adventure:
    """The shared delve with a counter on each goblin defeat and a trigger that fires once the count reaches three."""
    count = TriggerSpec(
        id="count-goblins",
        when=MonsterDefeatedPattern(template_id="goblin", outcome=outcome),
        repeatable=True,
        consequences=(IncrementFlag(key="goblins.defeated"),),
    )
    all_down = TriggerSpec(
        id="all-goblins-down",
        when=FlagSetPattern(key="goblins.defeated"),
        conditions=(FlagAtLeastCondition(key="goblins.defeated", value=GOBLINS),),
        consequences=(SetFlag(key="goblins.cleared", value=True),),
    )
    return build_adventure(wandering_chance=0).model_copy(update={"triggers": (count, all_down)})


def fight_goblins(outcome: str | None, *, routed: bool = False) -> GameSession:
    """Spawn three goblins in front of the party and fight until the battle ends."""
    session = GameSession.new(build_party(), counting_adventure(outcome), seed=5)
    session.register_listener(Interpreter(session))
    session.execute(GrantItem(character_id="character-0001", item_id="sword"))
    session.execute(EquipItem(character_id="character-0001", item_id="sword"))
    session.execute(EnterDungeon(dungeon_id="delve"))
    spawned = session.execute(SpawnMonsters(template_id="goblin", count_fixed=GOBLINS, distance_feet=5))
    assert spawned.accepted, [rejection.code for rejection in spawned.rejections]
    if session.mode is SessionMode.ENCOUNTER:
        session.execute(EngageBattle())
    assert session.mode is SessionMode.BATTLE
    group = session.encounter.groups[0]
    for monster_id in group.monster_ids:
        session.combatant(monster_id).current_hp = 1
    if routed:
        group.fleeing = True
    for _ in range(40):
        if session.mode is not SessionMode.BATTLE:
            break
        declarations = []
        for member in session.party.living_members():
            if member.id == "character-0001" and not routed:
                declarations.append(
                    BattleDeclaration(
                        character_id=member.id, action="attack", target_group_id=group.id, weapon_id="sword"
                    )
                )
            else:
                declarations.append(BattleDeclaration(character_id=member.id, action="hold"))
        result = session.execute(ResolveBattleRound(declarations=tuple(declarations)))
        assert result.accepted, [rejection.code for rejection in result.rejections]
    assert session.mode is SessionMode.EXPLORING
    return session


def defeats(session: GameSession) -> list[str]:
    return [event.outcome for event in session.event_log if isinstance(event, MonsterDefeatedEvent)]


class TestCountingDefeats:
    def test_a_counter_reaches_the_number_slain_and_the_last_kill_fires_the_follow_up(self):
        session = fight_goblins("slain")
        assert defeats(session) == ["slain"] * GOBLINS
        assert session.flags["goblins.defeated"] == GOBLINS
        assert session.flags["goblins.cleared"] is True
        assert session.fired_triggers == ["count-goblins", "all-goblins-down"]

    def test_a_kill_only_pattern_ignores_monsters_that_fled(self):
        session = fight_goblins("slain", routed=True)
        assert defeats(session) and set(defeats(session)) == {"routed"}
        assert "goblins.defeated" not in session.flags
        assert "goblins.cleared" not in session.flags

    def test_a_routed_pattern_counts_only_monsters_that_fled(self):
        session = fight_goblins("routed", routed=True)
        assert session.flags["goblins.defeated"] == len(defeats(session))

    def test_a_pattern_without_an_outcome_counts_every_defeat_as_before(self):
        session = fight_goblins(None, routed=True)
        assert session.flags["goblins.defeated"] == len(defeats(session))

    def test_the_pattern_reads_the_field_as_none_from_an_older_document(self):
        pattern = MonsterDefeatedPattern.model_validate({"pattern_type": "monster_defeated", "template_id": "goblin"})
        assert pattern.outcome is None
        with pytest.raises(ValidationError):
            MonsterDefeatedPattern.model_validate(
                {"pattern_type": "monster_defeated", "template_id": "goblin", "outcome": "turned"}
            )

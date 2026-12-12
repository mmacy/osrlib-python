"""A row of an adventure's own wandering table can depend on the adventure's state (#796).

`WanderingRow` is an `EncounterTableRow` with a `requires` condition, and `WanderingTable` is an `EncounterTable` of
such rows. When the row a check rolls has a condition that doesn't hold, the row is absent: the check finds
nothing, rolls no count dice, and draws nothing after the table roll. `WanderingSpec.table` still takes a plain
`EncounterTable` and a document with no `requires` keys.
"""

import json

import pytest
from pydantic import ValidationError

import positions_fixtures as pf
from osrlib.core.character import party_to_document
from osrlib.core.clock import ROUNDS_PER_TURN
from osrlib.core.effects import EffectDefinition
from osrlib.core.events import Visibility
from osrlib.core.rng import RngStream, RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import EncounterTable, EncounterTableRow, MonsterEncounterEntry, NpcPartyEncounterEntry
from osrlib.crawl import exploration
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import EnterDungeon, GrantItem, IncrementFlag, MoveParty, Rest, SetFlag
from osrlib.crawl.dungeon import (
    Direction,
    DungeonSpec,
    Edge,
    EdgeKind,
    LevelSpec,
    WanderingRow,
    WanderingSpec,
    WanderingTable,
)
from osrlib.crawl.events import WanderingCheckEvent
from osrlib.crawl.gates import (
    EffectActiveCondition,
    FlagAtLeastCondition,
    FlagEqualsCondition,
    HasItemCondition,
    TimeOfDayCondition,
)
from osrlib.crawl.party import Party
from osrlib.crawl.session import WANDERING_STREAM, GameSession
from osrlib.data import load_encounter_tables, load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game

OGRE_GONE = FlagEqualsCondition(key="ogre", value="dead", negate=True)
"""Holds while the flag `ogre` isn't `"dead"`."""


def _ogre_row(requires=OGRE_GONE) -> WanderingRow:
    """Row 1 of the test table: the ogre, rolled with `1d3` count dice, on offer while `requires` holds."""
    return WanderingRow(
        roll=1,
        name="the ogre from the cellar",
        entry=MonsterEncounterEntry(kind="monster", monster_ids=("ogre",)),
        count_dice="1d3",
        requires=requires,
    )


def _rat_row() -> WanderingRow:
    return WanderingRow(
        roll=2,
        name="Giant rats",
        entry=MonsterEncounterEntry(kind="monster", monster_ids=("giant_rat",)),
        count_fixed=1,
    )


def _table(requires=OGRE_GONE) -> WanderingTable:
    return WanderingTable(
        id="cellar", label="The cellar", min_level=1, max_level=1, dice="1d2", rows=(_ogre_row(requires), _rat_row())
    )


def _adventure(table: EncounterTable | None = None) -> Adventure:
    level = LevelSpec(
        number=1,
        width=1,
        height=1,
        entrance=(0, 0),
        wandering=WanderingSpec(chance_in_six=6, interval_turns=1, table=table or _table()),
    )
    return Adventure(
        name="A",
        town=TownSpec(name="T", travel_turns={"site": 1}),
        dungeons=(DungeonSpec(id="site", name="S", levels=(level,)),),
    )


SEED = 1


def _party() -> Party:
    return Party(members=[pf.character("Hild", "fighter"), pf.character("Tam", "thief")])


def _session(seed: int, *, ogre_dead: bool) -> GameSession:
    session = GameSession.new(_party(), _adventure(), seed=seed)
    assert session.execute(EnterDungeon(dungeon_id="site")).accepted
    if ogre_dead:
        assert session.execute(SetFlag(key="ogre", value="dead")).accepted
    return session


def _twin(stream: RngStream) -> RngStream:
    return RngStream.restore(stream.export_state())


def _first_row_index(seed: int) -> int:
    """The index of the row a d6 hit then a 1d2 roll gives on `seed`'s wandering stream, found without a session."""
    stream = RngStreams(master_seed=seed).get(WANDERING_STREAM)
    stream.randbelow(6)
    return stream.randbelow(2)


OGRE_SEED = next(seed for seed in range(200) if _first_row_index(seed) == 0)
"""A seed whose first wandering check rolls row 1, the ogre's."""

RAT_SEED = next(seed for seed in range(200) if _first_row_index(seed) == 1)
"""A seed whose first wandering check rolls row 2, the rats'."""


class TestAnAbsentRow:
    def test_a_present_row_opens_its_encounter_and_rolls_its_count(self):
        session = _session(OGRE_SEED, ogre_dead=False)
        twin = _twin(session.streams.get(WANDERING_STREAM))

        events, encountered = exploration.wandering_check(session)

        assert encountered
        check = events[0]
        assert isinstance(check, WanderingCheckEvent)
        assert (check.encounter, check.absent_row) == (True, None)
        assert {instance.template.id for instance in session.monsters.values()} == {"ogre"}
        twin.randbelow(6)
        twin.randbelow(2)
        twin.randbelow(3)  # the count: 1d3
        assert session.streams.get(WANDERING_STREAM).export_state() == twin.export_state()

    def test_an_absent_row_finds_nothing_and_adds_no_draw(self):
        session = _session(OGRE_SEED, ogre_dead=True)
        stream = session.streams.get(WANDERING_STREAM)
        twin = _twin(stream)
        before = session.streams.export_states()

        events, encountered = exploration.wandering_check(session)

        assert not encountered
        assert len(events) == 1
        check = events[0]
        assert isinstance(check, WanderingCheckEvent)
        assert (check.chance, check.roll, check.encounter) == (6, twin.randbelow(6) + 1, False)
        assert check.absent_row == "the ogre from the cellar"
        twin.randbelow(2)  # the table roll is the last draw
        assert stream.export_state() == twin.export_state()
        assert not session.monsters
        assert session.mode == "exploring"
        after = session.streams.export_states()
        assert {key for key in after if after[key] != before.get(key)} == {WANDERING_STREAM}

    def test_the_same_seed_and_commands_differ_only_by_the_count_roll(self):
        present = _session(OGRE_SEED, ogre_dead=False)
        absent = _session(OGRE_SEED, ogre_dead=True)

        present_result = present.execute(Rest(kind="turn"))
        absent_result = absent.execute(Rest(kind="turn"))

        present_check = next(e for e in present_result.events if isinstance(e, WanderingCheckEvent))
        absent_check = next(e for e in absent_result.events if isinstance(e, WanderingCheckEvent))
        assert (present_check.roll, present_check.encounter) == (absent_check.roll, True)
        assert (absent_check.encounter, absent_check.absent_row) == (False, "the ogre from the cellar")
        assert present.mode == "encounter" and absent.mode == "exploring"
        twin = _twin(RngStreams(master_seed=OGRE_SEED).get(WANDERING_STREAM))
        twin.randbelow(6)
        twin.randbelow(2)
        assert absent.streams.get(WANDERING_STREAM).export_state() == twin.export_state()
        twin.randbelow(3)
        assert present.streams.get(WANDERING_STREAM).export_state() == twin.export_state()

    def test_a_row_the_condition_doesnt_touch_still_comes_up(self):
        session = _session(RAT_SEED, ogre_dead=True)

        events, encountered = exploration.wandering_check(session)

        assert encountered
        assert events[0].absent_row is None
        assert {instance.template.id for instance in session.monsters.values()} == {"giant_rat"}

    def test_the_condition_is_read_when_the_row_comes_up(self):
        session = _session(OGRE_SEED, ogre_dead=False)
        assert session.execute(SetFlag(key="ogre", value="dead")).accepted

        _, encountered = exploration.wandering_check(session)

        assert not encountered

    def test_the_referee_message_names_the_absent_row(self):
        session = _session(OGRE_SEED, ogre_dead=True)
        events, _ = exploration.wandering_check(session)

        message = format_message(events[0])

        assert message.endswith('The row "the ogre from the cellar" came up and is absent, so nothing comes.')

    def test_the_players_never_see_the_check(self):
        session = _session(OGRE_SEED, ogre_dead=True)
        result = session.execute(Rest(kind="turn"))

        assert any(isinstance(event, WanderingCheckEvent) for event in result.events)
        player_events = [event for event in result.events if event.visibility is not Visibility.REFEREE]
        assert not any(isinstance(event, WanderingCheckEvent) for event in player_events)
        assert "the ogre from the cellar" not in json.dumps(session.view(Visibility.PLAYER).model_dump(mode="json"))


class TestTheSpecAcceptsPlainTables:
    def _plain(self) -> EncounterTable:
        rows = (
            EncounterTableRow(
                roll=1,
                name="Giant rats",
                entry=MonsterEncounterEntry(kind="monster", monster_ids=("giant_rat",)),
                count_dice="1d4",
            ),
            EncounterTableRow(
                roll=2,
                name="Kobolds",
                entry=MonsterEncounterEntry(kind="monster", monster_ids=("kobold",)),
                count_fixed=2,
            ),
        )
        return EncounterTable(id="plain", label="Plain", min_level=1, max_level=1, dice="1d2", rows=rows)

    def test_a_plain_encounter_table_becomes_a_wandering_table(self):
        plain = self._plain()
        table = WanderingSpec(table=plain).table

        assert isinstance(table, WanderingTable)
        assert isinstance(table, EncounterTable)
        assert all(isinstance(row, WanderingRow) and row.requires is None for row in table.rows)
        dumped = table.model_dump()
        assert [row.pop("requires") for row in dumped["rows"]] == [None, None]
        assert dumped == plain.model_dump()

    def test_a_plain_table_and_a_dumped_one_round_trip(self):
        spec = WanderingSpec(table=self._plain())

        assert WanderingSpec.model_validate(spec.model_dump()) == spec
        assert WanderingSpec.model_validate_json(spec.model_dump_json()) == spec

    def test_a_document_with_no_requires_keys_loads(self):
        document = {"table": self._plain().model_dump()}
        for row in document["table"]["rows"]:
            del row["roll_max"]

        spec = WanderingSpec.model_validate(document)

        assert isinstance(spec.table.rows[0], WanderingRow)
        assert spec.table.rows[0].requires is None

    def test_a_document_with_a_requires_key_loads_as_a_condition(self):
        document = {"table": _table().model_dump(mode="json")}

        spec = WanderingSpec.model_validate(document)

        assert spec.table.rows[0].requires == OGRE_GONE
        assert spec.model_dump(mode="json") == WanderingSpec(table=_table()).model_dump(mode="json")

    def test_a_copy_with_a_plain_table_converts_it(self):
        copy = WanderingSpec().model_copy(update={"table": self._plain()})

        assert isinstance(copy.table, WanderingTable)

    def test_a_level_with_no_table_has_none(self):
        assert WanderingSpec().table is None
        assert WanderingSpec().model_dump()["table"] is None

    def test_a_plain_table_plays_as_it_did(self):
        adventure = _adventure(self._plain())
        session = GameSession.new(_party(), adventure, seed=3)
        session.execute(EnterDungeon(dungeon_id="site"))

        events, encountered = exploration.wandering_check(session)

        assert encountered
        assert events[0].absent_row is None


class TestTheCoreRulesStillHold:
    def test_rows_that_leave_a_total_uncovered_are_refused(self):
        with pytest.raises(ValidationError, match="rows must cover 1d2 totals 1-2 in order, but no row covers 2"):
            WanderingTable(id="gap", label="Gap", min_level=1, dice="1d2", rows=(_ogre_row(),))

    def test_rows_that_overlap_are_refused(self):
        with pytest.raises(ValidationError, match="starts at 1"):
            WanderingTable(id="o", label="O", min_level=1, dice="1d2", rows=(_ogre_row(), _ogre_row()))

    def test_dice_with_a_modifier_are_refused(self):
        with pytest.raises(ValidationError, match="modifier"):
            WanderingTable(id="m", label="M", min_level=1, dice="1d2+1", rows=(_ogre_row(), _rat_row()))

    def test_an_inverted_level_band_is_refused(self):
        with pytest.raises(ValidationError, match="level band is inverted"):
            WanderingTable(id="b", label="B", min_level=3, max_level=1, dice="1d2", rows=(_ogre_row(), _rat_row()))

    def test_a_row_needs_exactly_one_count(self):
        entry = MonsterEncounterEntry(kind="monster", monster_ids=("ogre",))
        with pytest.raises(ValidationError, match="exactly one of count_dice or count_fixed"):
            WanderingRow(roll=1, name="x", entry=entry)
        with pytest.raises(ValidationError, match="exactly one of count_dice or count_fixed"):
            WanderingRow(roll=1, name="x", entry=entry, count_dice="1d2", count_fixed=1)

    def test_a_row_count_over_the_limit_is_refused(self):
        entry = MonsterEncounterEntry(kind="monster", monster_ids=("ogre",))
        with pytest.raises(ValidationError, match="can roll 101"):
            WanderingRow(roll=1, name="x", entry=entry, count_dice="1d100+1")

    def test_a_row_ending_below_its_start_is_refused(self):
        entry = MonsterEncounterEntry(kind="monster", monster_ids=("ogre",))
        with pytest.raises(ValidationError, match="below its roll"):
            WanderingRow(roll=5, roll_max=4, name="x", entry=entry, count_fixed=1)

    def test_the_spec_refuses_a_bad_document_table(self):
        document = _table().model_dump(mode="json")
        document["rows"] = document["rows"][:1]

        with pytest.raises(ValidationError, match="no row covers 2"):
            WanderingSpec.model_validate({"table": document})


class TestTheCondition:
    def test_consumes_is_refused_on_a_row(self):
        with pytest.raises(ValidationError, match="can't set consumes"):
            _ogre_row(HasItemCondition(item_id="iron_spikes", consumes=True))

    def test_consumes_is_refused_in_a_document(self):
        document = _table().model_dump(mode="json")
        document["rows"][0]["requires"] = {"condition_type": "has_item", "item_id": "iron_spikes", "consumes": True}

        with pytest.raises(ValidationError, match="can't set consumes"):
            WanderingSpec.model_validate({"table": document})

    def test_a_has_item_condition_without_consumes_is_accepted(self):
        row = _ogre_row(HasItemCondition(item_id="iron_spikes"))

        assert row.requires == HasItemCondition(item_id="iron_spikes")

    def test_validate_adventure_reports_a_row_that_names_an_unknown_item(self):
        adventure = _adventure(_table(HasItemCondition(item_id="no_such_item")))

        with pytest.raises(ContentValidationError, match="wandering row 'the ogre from the cellar' requires unknown"):
            validate_adventure(adventure, load_monsters(), load_equipment())

    def test_validate_adventure_accepts_a_known_item_and_a_flag(self):
        validate_adventure(_adventure(), load_monsters(), load_equipment())
        validate_adventure(
            _adventure(_table(HasItemCondition(item_id="iron_spikes"))), load_monsters(), load_equipment()
        )

    def test_validate_adventure_still_checks_a_row_monster(self):
        row = _ogre_row().model_copy(update={"entry": MonsterEncounterEntry(kind="monster", monster_ids=("nope",))})
        table = WanderingTable(id="t", label="T", min_level=1, dice="1d2", rows=(row, _rat_row()))

        with pytest.raises(ContentValidationError, match="unknown monster 'nope'"):
            validate_adventure(_adventure(table), load_monsters(), load_equipment())


class TestSaveAndReplay:
    @pytest.mark.parametrize("ogre_dead", [False, True])
    def test_a_save_loads_and_a_replay_rebuilds_the_state(self, ogre_dead):
        session = _session(OGRE_SEED, ogre_dead=ogre_dead)
        session.execute(Rest(kind="turn"))

        loaded = load_game(json.loads(json.dumps(save_game(session))))
        replayed = replay_game(
            OGRE_SEED,
            party_to_document(_party().members),
            _adventure(),
            Ruleset(),
            [json.loads(json.dumps(command.model_dump(mode="json"))) for command in session.command_log],
        )

        reference = pf.state_without_logs(session)
        assert pf.state_without_logs(loaded) == reference
        assert pf.state_without_logs(replayed) == reference
        assert loaded.mode == ("exploring" if ogre_dead else "encounter")
        assert replayed.mode == loaded.mode

    def test_a_loaded_adventure_keeps_the_condition(self):
        session = _session(OGRE_SEED, ogre_dead=False)

        loaded = load_game(json.loads(json.dumps(save_game(session))))

        table = loaded.adventure.dungeons[0].levels[0].wandering.table
        assert isinstance(table, WanderingTable)
        assert table.rows[0].requires == OGRE_GONE


def _one_row_table(entry, requires, *, count_fixed: int = 1) -> WanderingTable:
    """A 1d2 table whose single row covers both totals, so every check rolls it."""
    row = WanderingRow(roll=1, roll_max=2, name="the lone row", entry=entry, count_fixed=count_fixed, requires=requires)
    return WanderingTable(id="lone", label="Lone", min_level=1, max_level=1, dice="1d2", rows=(row,))


def _walk_adventure(table: WanderingTable) -> Adventure:
    """A two-cell corridor with an open edge, wandering checks every turn at 6 in 6."""
    level = LevelSpec(
        number=1,
        width=2,
        height=1,
        entrance=(0, 0),
        edges={"1,0:west": Edge(kind=EdgeKind.OPEN)},
        wandering=WanderingSpec(chance_in_six=6, interval_turns=1, table=table),
    )
    return Adventure(
        name="A",
        town=TownSpec(name="T", travel_turns={"site": 1}),
        dungeons=(DungeonSpec(id="site", name="S", levels=(level,)),),
    )


def _enter(adventure: Adventure, seed: int) -> GameSession:
    session = GameSession.new(_party(), adventure, seed=seed)
    assert session.execute(EnterDungeon(dungeon_id="site")).accepted
    return session


def _hidden_hit_index(seed: int) -> int | None:
    """The row index of a first check at 5 in 6, or `None` when its d6 is a 6 and the check misses."""
    stream = RngStreams(master_seed=seed).get(WANDERING_STREAM)
    if stream.randbelow(6) + 1 > 5:
        return None
    return stream.randbelow(2)


HIDDEN_OGRE_SEED = next(seed for seed in range(200) if _hidden_hit_index(seed) == 0)
"""A seed whose first check at 5 in 6, as a hidden rest makes it, hits and rolls row 1, the ogre's."""


def _grant(session: GameSession, item_id: str) -> None:
    assert session.execute(GrantItem(character_id=session.party.members[0].id, item_id=item_id)).accepted


def _attach(session: GameSession, kind: str) -> None:
    session.ledger.attach(
        EffectDefinition(kind=kind, duration_unit="turn", duration_amount=60),
        session.party.members[0].id,
        clock=session.clock,
        allocator=session.allocator,
        registry=session.registry(),
    )


CONDITION_CASES = {
    "has_item held": (HasItemCondition(item_id="iron_spikes"), lambda s: _grant(s, "iron_spikes"), True),
    "has_item missing": (HasItemCondition(item_id="iron_spikes"), lambda s: None, False),
    "has_item negated, not carried": (HasItemCondition(item_id="iron_spikes", negate=True), lambda s: None, True),
    "has_item negated, carried": (
        HasItemCondition(item_id="iron_spikes", negate=True),
        lambda s: _grant(s, "iron_spikes"),
        False,
    ),
    "flag_equals set": (
        FlagEqualsCondition(key="gate", value="open"),
        lambda s: s.execute(SetFlag(key="gate", value="open")),
        True,
    ),
    "flag_equals unset": (FlagEqualsCondition(key="gate", value="open"), lambda s: None, False),
    "effect_active attached": (EffectActiveCondition(kind="ward"), lambda s: _attach(s, "ward"), True),
    "effect_active missing": (EffectActiveCondition(kind="ward"), lambda s: None, False),
    "flag_at_least reached": (
        FlagAtLeastCondition(key="kills", value=2),
        lambda s: s.execute(IncrementFlag(key="kills", by=2)),
        True,
    ),
    "flag_at_least short": (
        FlagAtLeastCondition(key="kills", value=2),
        lambda s: s.execute(IncrementFlag(key="kills", by=1)),
        False,
    ),
    "time_of_day day": (TimeOfDayCondition(period="day"), lambda s: None, True),
    "time_of_day night": (TimeOfDayCondition(period="night"), lambda s: None, False),
}
"""Each condition type as a row's `requires`: the condition, how to set the session up, and whether the row is present.

A new session starts at 8 in the morning, so it's day."""


class TestEachConditionType:
    @pytest.mark.parametrize("name", CONDITION_CASES)
    def test_the_row_is_present_exactly_when_its_condition_holds(self, name):
        condition, setup, present = CONDITION_CASES[name]
        session = GameSession.new(_party(), _adventure(_table(condition)), seed=OGRE_SEED)
        assert session.execute(EnterDungeon(dungeon_id="site")).accepted
        setup(session)

        events, encountered = exploration.wandering_check(session)

        assert encountered is present
        assert events[0].encounter is present
        assert events[0].absent_row == (None if present else "the ogre from the cellar")


class TestWhereTheRowIsRolled:
    def test_a_walk_rolls_the_conditioned_row(self):
        for dead in (False, True):
            session = _enter(_walk_adventure(_table()), OGRE_SEED)
            if dead:
                session.execute(SetFlag(key="ogre", value="dead"))
            checks = []
            for step in range(60):
                result = session.execute(MoveParty(direction=Direction.EAST if step % 2 == 0 else Direction.WEST))
                checks = [event for event in result.events if isinstance(event, WanderingCheckEvent)]
                if checks:
                    break
            assert checks, "sixty steps passed no wandering check"
            assert checks[0].absent_row == ("the ogre from the cellar" if dead else None)
            assert session.mode == ("exploring" if dead else "encounter")

    def test_a_hidden_rest_rolls_the_conditioned_row(self):
        session = _enter(_walk_adventure(_table()), HIDDEN_OGRE_SEED)
        session.execute(SetFlag(key="ogre", value="dead"))

        result = session.execute(Rest(kind="turn", hidden=True))

        check = next(event for event in result.events if isinstance(event, WanderingCheckEvent))
        assert (check.chance, check.encounter, check.absent_row) == (5, False, "the ogre from the cellar")
        assert session.mode == "exploring"


class TestAnNpcPartyRow:
    def _table(self):
        entry = NpcPartyEncounterEntry(party_kind="basic")
        return _one_row_table(entry, OGRE_GONE, count_fixed=2)

    def test_a_present_row_fields_the_party(self):
        session = _enter(_walk_adventure(self._table()), SEED)

        events, encountered = exploration.wandering_check(session)

        assert encountered
        assert any(event.code == "encounter.npc_party.spawned" for event in events)
        assert session.npcs

    def test_an_absent_row_fields_nothing_and_draws_two(self):
        session = _enter(_walk_adventure(self._table()), SEED)
        session.execute(SetFlag(key="ogre", value="dead"))
        stream = session.streams.get(WANDERING_STREAM)
        twin = _twin(stream)
        before = session.streams.export_states()

        events, encountered = exploration.wandering_check(session)

        assert not encountered
        assert [event.code for event in events] == ["exploration.wandering.checked"]
        assert events[0].absent_row == "the lone row"
        assert not session.npcs and not session.monsters
        twin.randbelow(6)
        twin.randbelow(2)
        assert stream.export_state() == twin.export_state()
        after = session.streams.export_states()
        assert {key for key in after if after[key] != before.get(key)} == {WANDERING_STREAM}


class TestAnAbsentCheckAroundIt:
    def test_it_clears_the_noise_flag(self):
        session = _session(OGRE_SEED, ogre_dead=True)
        session.noise_since_check = True

        events, _ = exploration.wandering_check(session)

        assert events[0].absent_row is not None
        assert not session.noise_since_check

    def test_it_doesnt_cut_a_long_rest_short(self):
        entry = MonsterEncounterEntry(kind="monster", monster_ids=("ogre",))
        session = _enter(_walk_adventure(_one_row_table(entry, OGRE_GONE)), SEED)
        session.execute(SetFlag(key="ogre", value="dead"))
        start = session.clock.rounds

        result = session.execute(Rest(kind="night"))

        assert result.accepted
        checks = [event for event in result.events if isinstance(event, WanderingCheckEvent)]
        assert len(checks) == 48
        assert all(check.absent_row == "the lone row" and not check.encounter for check in checks)
        assert session.clock.rounds - start == 48 * ROUNDS_PER_TURN
        assert session.mode == "exploring"
        assert not any(event.code == "exploration.rest.interrupted" for event in result.events)


class TestDocuments:
    def test_a_document_with_requires_null_loads(self):
        document = _table().model_dump(mode="json")
        document["rows"][0]["requires"] = None

        spec = WanderingSpec.model_validate({"table": document})

        assert spec.table.rows[0].requires is None

    def test_a_plain_table_of_wandering_rows_keeps_each_condition(self):
        rows = (_ogre_row(), _rat_row())
        plain = EncounterTable(id="mixed", label="Mixed", min_level=1, max_level=1, dice="1d2", rows=rows)

        spec = WanderingSpec(table=plain)

        assert spec.table.rows[0].requires == OGRE_GONE
        session = GameSession.new(_party(), _adventure(plain), seed=OGRE_SEED)
        session.execute(EnterDungeon(dungeon_id="site"))
        session.execute(SetFlag(key="ogre", value="dead"))
        events, encountered = exploration.wandering_check(session)
        assert not encountered
        assert events[0].absent_row == "the ogre from the cellar"

    def test_a_built_in_table_converts_with_the_documented_call(self):
        built_in = load_encounter_tables().for_level(2)

        table = WanderingTable.model_validate(built_in.model_dump(serialize_as_any=True))

        assert isinstance(table, WanderingTable)
        assert [row.name for row in table.rows] == [row.name for row in built_in.rows]
        assert all(row.requires is None for row in table.rows)
        assert WanderingSpec(table=table).table == table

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
from osrlib.core.events import Visibility
from osrlib.core.rng import RngStream, RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import EncounterTable, EncounterTableRow, MonsterEncounterEntry
from osrlib.crawl import exploration
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import EnterDungeon, Rest, SetFlag
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec, WanderingRow, WanderingSpec, WanderingTable
from osrlib.crawl.events import WanderingCheckEvent
from osrlib.crawl.gates import FlagEqualsCondition, HasItemCondition
from osrlib.crawl.party import Party
from osrlib.crawl.session import WANDERING_STREAM, GameSession
from osrlib.data import load_equipment, load_monsters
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

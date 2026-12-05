"""An authored wandering-monster table can be rolled on any die up to a d100, not only a d20.

`EncounterTable.dice` names the dice, `EncounterTableRow.roll_max` lets a row cover a range of totals, and
`roll_encounter_row` rolls the dice and looks the row up with `EncounterTable.row_for_roll`. The session's wandering
check, `stock_area`, and `stock_level` all roll through it. A table on the default `"1d20"` draws exactly the one
`randbelow(20)` the old `rows[randbelow(20)]` drew, so every golden file stays as it was.
"""

import json

import pydantic
import pytest

import positions_fixtures as pf
from osrlib.core.dice import roll
from osrlib.core.rng import RngStream
from osrlib.core.tables import (
    EncounterTable,
    EncounterTableRow,
    MonsterEncounterEntry,
    roll_encounter_row,
)
from osrlib.core.treasure import StockingRow, StockingTable
from osrlib.crawl import exploration
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import EnterDungeon
from osrlib.crawl.dungeon import AreaSpec, DungeonSpec, LevelSpec, WanderingSpec
from osrlib.crawl.party import Party
from osrlib.crawl.session import WANDERING_STREAM, GameSession
from osrlib.crawl.stocking import stock_area, stock_level
from osrlib.data import load_encounter_tables, load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game

MONSTER_IDS = (
    "acolyte",
    "bandit",
    "berserker",
    "black_bear",
    "boar",
    "brigand",
    "bugbear",
    "camel",
    "carcass_crawler",
    "gecko",
    "ghoul",
    "skeleton",
    "zombie",
    "giant_rat",
    "normal_rat",
    "goblin",
    "kobold",
    "orc",
    "hobgoblin",
    "gnoll",
)
"""Twenty different monster ids from the built-in catalog, so each row of a test table names a monster of its own."""

ALL_MONSTERS = StockingTable(rows=(StockingRow(roll_min=1, roll_max=6, contents="monster", treasure_chance_in_six=0),))
"""A room-contents table on which every room is a monster room without treasure: one d6 and no treasure die."""

SEEDS = range(12)


def _row(roll: int, roll_max: int | None, monster_id: str) -> EncounterTableRow:
    """A row of one of `monster_id`, a fixed single monster, so the row draws nothing after the table roll."""
    entry = MonsterEncounterEntry(kind="monster", monster_ids=(monster_id,))
    return EncounterTableRow(roll=roll, roll_max=roll_max, name=monster_id, entry=entry, count_fixed=1)


def _table(dice: str, spans: list[tuple[int, int | None]], table_id: str = "authored") -> EncounterTable:
    rows = tuple(_row(low, high, MONSTER_IDS[index]) for index, (low, high) in enumerate(spans))
    return EncounterTable(id=table_id, label="Authored", min_level=1, max_level=1, dice=dice, rows=rows)


def _d20_table() -> EncounterTable:
    return _table("1d20", [(roll, None) for roll in range(1, 21)])


def _d20_counted_table() -> EncounterTable:
    """A 1d20 table whose rows roll `count_dice`, so the count roll follows the table roll on the stream."""
    rows = tuple(
        EncounterTableRow(
            roll=index + 1,
            name=monster_id,
            entry=MonsterEncounterEntry(kind="monster", monster_ids=(monster_id,)),
            count_dice="1d4",
        )
        for index, monster_id in enumerate(MONSTER_IDS)
    )
    return EncounterTable(id="counted", label="Counted", min_level=1, max_level=1, rows=rows)


def _old_order(table: EncounterTable, twin: RngStream) -> tuple[EncounterTableRow, int]:
    """Replay the old order on `twin`: `rows[randbelow(20)]`, then the row's count roll."""
    row = table.rows[twin.randbelow(20)]
    assert row.count_dice is not None
    return row, roll(row.count_dice, twin).total


def _d6_table() -> EncounterTable:
    return _table("1d6", [(1, 2), (3, None), (4, 5), (6, None)])


def _2d6_table() -> EncounterTable:
    return _table("2d6", [(2, 3), (4, 6), (7, None), (8, 10), (11, 12)])


def _d100_table() -> EncounterTable:
    return _table("1d100", [(1, 40), (41, 70), (71, 90), (91, 99), (100, None)])


def _session(table: EncounterTable, seed: int) -> GameSession:
    level = LevelSpec(
        number=1, width=1, height=1, entrance=(0, 0), wandering=WanderingSpec(chance_in_six=6, table=table)
    )
    adventure = Adventure(
        name="A",
        town=TownSpec(name="T", travel_turns={"site": 1}),
        dungeons=(DungeonSpec(id="site", name="S", levels=(level,)),),
    )
    party = Party(members=[pf.character("Hild", "fighter"), pf.character("Tam", "thief")])
    session = GameSession.new(party, adventure, seed=seed)
    assert session.execute(EnterDungeon(dungeon_id="site")).accepted
    assert not session.monsters
    return session


def _twin(stream: RngStream) -> RngStream:
    """A second stream in the same state as `stream`, to replay its draws."""
    return RngStream.restore(stream.export_state())


def _spawned_ids(session: GameSession) -> set[str]:
    return {instance.template.id for instance in session.monsters.values()}


class TestDrawIdentity:
    @pytest.mark.parametrize("seed", SEEDS)
    def test_the_wandering_check_picks_the_row_the_old_randbelow_20_picked(self, seed):
        table = _d20_table()
        session = _session(table, seed)
        stream = session.streams.get(WANDERING_STREAM)
        twin = _twin(stream)

        _, encountered = exploration.wandering_check(session)

        twin.randbelow(6)  # the check die
        n = twin.randbelow(20)
        assert encountered
        assert _spawned_ids(session) == {table.rows[n].entry.monster_ids[0]}
        assert stream.export_state() == twin.export_state()

    @pytest.mark.parametrize("seed", SEEDS)
    def test_stock_area_picks_the_row_the_old_randbelow_20_picked(self, seed):
        table = _d20_table()
        stream = RngStream.from_seed_material(seed, "stocking")
        twin = _twin(stream)

        stocked = stock_area(1, catalog=load_monsters(), stream=stream, table=table, contents_table=ALL_MONSTERS)

        twin.randbelow(6)  # the room-contents die
        n = twin.randbelow(20)
        assert stocked.encounter is not None
        assert [line.template_id for line in stocked.encounter.monsters] == [table.rows[n].entry.monster_ids[0]]
        assert stream.export_state() == twin.export_state()

    @pytest.mark.parametrize("seed", SEEDS)
    def test_a_built_in_table_rolls_one_randbelow_20(self, seed):
        table = load_encounter_tables().for_level(1)
        stream = RngStream.from_seed_material(seed, "wandering")
        twin = _twin(stream)

        row = roll_encounter_row(table, stream)

        assert row is table.rows[twin.randbelow(20)]
        assert stream.export_state() == twin.export_state()

    @pytest.mark.parametrize("seed", SEEDS)
    def test_the_wandering_check_on_a_counted_d20_table_matches_the_old_order(self, seed):
        table = _d20_counted_table()
        session = _session(table, seed)
        stream = session.streams.get(WANDERING_STREAM)
        twin = _twin(stream)

        _, encountered = exploration.wandering_check(session)

        twin.randbelow(6)  # the check die
        row, count = _old_order(table, twin)
        assert encountered
        assert _spawned_ids(session) == {row.entry.monster_ids[0]}
        assert len(session.monsters) == count
        assert stream.export_state() == twin.export_state()

    @pytest.mark.parametrize("seed", SEEDS)
    def test_stock_area_on_a_counted_d20_table_matches_the_old_order(self, seed):
        table = _d20_counted_table()
        stream = RngStream.from_seed_material(seed, "stocking")
        twin = _twin(stream)

        stocked = stock_area(1, catalog=load_monsters(), stream=stream, table=table, contents_table=ALL_MONSTERS)

        twin.randbelow(6)  # the room-contents die
        row, count = _old_order(table, twin)
        assert stocked.encounter is not None
        assert [(line.template_id, line.count_fixed) for line in stocked.encounter.monsters] == [
            (row.entry.monster_ids[0], count)
        ]
        assert stream.export_state() == twin.export_state()

    @pytest.mark.parametrize("seed", SEEDS)
    def test_stock_level_on_a_counted_d20_table_matches_the_old_order(self, seed):
        table = _d20_counted_table()
        areas = tuple(AreaSpec(id=f"room-{x}", cells=((x, 0),)) for x in range(6))
        level = LevelSpec(number=1, width=6, height=1, entrance=(0, 0), areas=areas)
        stream = RngStream.from_seed_material(seed, "stocking")
        twin = _twin(stream)

        stocked = stock_level(level, catalog=load_monsters(), stream=stream, table=table, contents_table=ALL_MONSTERS)

        for area in stocked.level.areas:
            twin.randbelow(6)  # the room-contents die
            row, count = _old_order(table, twin)
            assert area.encounter is not None
            assert [(line.template_id, line.count_fixed) for line in area.encounter.monsters] == [
                (row.entry.monster_ids[0], count)
            ]
        assert stream.export_state() == twin.export_state()


class TestTablesOnOtherDice:
    @pytest.mark.parametrize(
        ("table", "lookups"),
        [
            (_d6_table(), {1: 0, 2: 0, 3: 1, 4: 2, 5: 2, 6: 3}),
            (_2d6_table(), {2: 0, 3: 0, 4: 1, 6: 1, 7: 2, 8: 3, 10: 3, 11: 4, 12: 4}),
            (_d100_table(), {1: 0, 40: 0, 41: 1, 70: 1, 71: 2, 90: 2, 91: 3, 99: 3, 100: 4}),
        ],
        ids=["1d6", "2d6", "1d100"],
    )
    def test_row_for_roll_returns_the_row_at_both_ends_of_each_range(self, table, lookups):
        for total, index in lookups.items():
            assert table.row_for_roll(total) is table.rows[index]

    @pytest.mark.parametrize("total", [0, 1, 13, -1, True, 7.0, "7"])
    def test_row_for_roll_refuses_a_total_the_dice_cannot_roll(self, total):
        with pytest.raises(ValueError, match="'authored' is rolled on 2d6"):
            _2d6_table().row_for_roll(total)

    def test_roll_encounter_row_rolls_the_tables_dice(self):
        table = _2d6_table()
        for seed in SEEDS:
            stream = RngStream.from_seed_material(seed, "wandering")
            twin = _twin(stream)
            assert roll_encounter_row(table, stream) is table.row_for_roll(roll("2d6", twin).total)
            assert stream.export_state() == twin.export_state()

    def test_a_session_on_a_d6_table_meets_the_monsters_its_roll_names(self):
        table = _d6_table()
        session = _session(table, seed=3)
        twin = _twin(session.streams.get(WANDERING_STREAM))

        _, encountered = exploration.wandering_check(session)

        twin.randbelow(6)  # the check die
        total = twin.randbelow(6) + 1
        assert encountered
        assert session.mode in ("encounter", "battle")
        assert _spawned_ids(session) == {table.row_for_roll(total).entry.monster_ids[0]}

    def test_a_session_on_a_d6_table_meets_every_row_over_many_seeds(self):
        table = _d6_table()
        met = set()
        for seed in range(40):
            session = _session(table, seed)
            exploration.wandering_check(session)
            met |= _spawned_ids(session)
        assert met == {row.entry.monster_ids[0] for row in table.rows}

    def test_stock_area_stocks_from_a_2d6_table(self):
        table = _2d6_table()
        stream = RngStream.from_seed_material(5, "stocking")
        twin = _twin(stream)

        stocked = stock_area(1, catalog=load_monsters(), stream=stream, table=table, contents_table=ALL_MONSTERS)

        twin.randbelow(6)  # the room-contents die
        expected = table.row_for_roll(roll("2d6", twin).total)
        assert stocked.encounter is not None
        assert [line.template_id for line in stocked.encounter.monsters] == [expected.entry.monster_ids[0]]
        assert stream.export_state() == twin.export_state()

    def test_stock_level_stocks_every_room_from_a_1d100_table(self):
        table = _d100_table()
        areas = tuple(AreaSpec(id=f"room-{x}", cells=((x, 0),)) for x in range(6))
        level = LevelSpec(number=1, width=6, height=1, entrance=(0, 0), areas=areas)
        stream = RngStream.from_seed_material(11, "stocking")
        twin = _twin(stream)

        stocked = stock_level(level, catalog=load_monsters(), stream=stream, table=table, contents_table=ALL_MONSTERS)

        for area in stocked.level.areas:
            twin.randbelow(6)  # the room-contents die
            expected = table.row_for_roll(roll("1d100", twin).total)
            assert area.encounter is not None
            assert [line.template_id for line in area.encounter.monsters] == [expected.entry.monster_ids[0]]
        assert stream.export_state() == twin.export_state()


class TestValidation:
    def test_the_default_dice_and_20_single_rows_pass(self):
        table = _d20_table()
        assert table.dice == "1d20"
        assert all(row.roll_max is None for row in table.rows)

    def test_a_row_that_covers_one_total_may_set_roll_max_to_its_roll(self):
        table = _table("1d6", [(1, 1), (2, 6)])
        assert table.row_for_roll(1) is table.rows[0]

    @pytest.mark.parametrize(
        ("dice", "spans", "message"),
        [
            ("1d6", [(1, 2), (4, 6)], "no row covers 3"),
            ("1d6", [(1, 3), (3, 6)], "starts at 3, which an earlier row covers"),
            ("1d6", [(1, 2), (5, 6), (3, 4)], "no row covers 3"),
            ("1d6", [(1, 2), (3, 5)], "no row covers 6"),
            ("1d6", [(1, 2), (3, 7)], "a row goes up to 7"),
            ("2d6", [(1, 6), (7, 12)], "starts at 1, below the lowest total"),
            ("1d20", [(1, None), (2, 20), (21, None)], "a row goes up to 21"),
            ("1d6", [], "no row covers 1"),
        ],
        ids=["gap", "overlap", "out-of-order", "short", "past-the-top", "below-the-bottom", "21-on-a-d20", "empty"],
    )
    def test_the_table_refuses_rows_that_do_not_cover_its_dice(self, dice, spans, message):
        with pytest.raises(pydantic.ValidationError, match=message) as caught:
            _table(dice, spans, table_id="crypt-wanderers")
        assert "table 'crypt-wanderers' rows must cover" in str(caught.value)

    def test_a_row_refuses_a_roll_max_below_its_roll(self):
        with pytest.raises(pydantic.ValidationError, match="roll_max 3 below its roll 4"):
            _row(4, 3, "goblin")

    @pytest.mark.parametrize("roll_value", [0, 101])
    def test_a_row_refuses_a_roll_outside_1_to_100(self, roll_value):
        with pytest.raises(pydantic.ValidationError):
            _row(roll_value, None, "goblin")

    @pytest.mark.parametrize(
        ("dice", "message"),
        [
            ("1d6+1", "can't have a modifier or a multiplier"),
            ("2d6-2", "can't have a modifier or a multiplier"),
            ("1d10x10", "can't have a modifier or a multiplier"),
            ("2d100", "can roll 200"),
            ("6d20", "can roll 120"),
        ],
    )
    def test_the_table_refuses_dice_it_cannot_use(self, dice, message):
        with pytest.raises(pydantic.ValidationError, match=message):
            _table(dice, [(1, 100)])

    @pytest.mark.parametrize("dice", ["", "d", "1d7", "two dice", "1d6 + 1"])
    def test_the_table_refuses_a_string_that_is_not_a_dice_expression(self, dice):
        with pytest.raises(ContentValidationError):
            _table(dice, [(1, 6)])

    def test_validate_adventure_still_checks_a_ranged_rows_monsters(self):
        entry = MonsterEncounterEntry(kind="monster", monster_ids=("no_such_monster",))
        bad = EncounterTableRow(roll=1, roll_max=6, name="Nothing", entry=entry, count_fixed=1)
        table = EncounterTable(id="t", label="T", min_level=1, max_level=1, dice="1d6", rows=(bad,))
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), wandering=WanderingSpec(table=table))
        adventure = Adventure(
            name="A", town=TownSpec(name="T"), dungeons=(DungeonSpec(id="site", name="S", levels=(level,)),)
        )
        with pytest.raises(ContentValidationError, match="wandering row 'Nothing' references unknown monster"):
            validate_adventure(adventure, load_monsters(), load_equipment())


class TestRefusedCalls:
    @pytest.mark.parametrize("table", [None, "level_1", {"dice": "1d6"}])
    def test_roll_encounter_row_refuses_a_non_table_and_draws_nothing(self, table):
        stream = RngStream.from_seed_material(1, "wandering")
        before = stream.export_state()
        with pytest.raises(ValueError, match="table must be an EncounterTable"):
            roll_encounter_row(table, stream)
        assert stream.export_state() == before

    def test_stock_area_refuses_a_2d6_table_with_an_unknown_monster_and_draws_nothing(self):
        entry = MonsterEncounterEntry(kind="monster", monster_ids=("no_such_monster",))
        rows = (
            _row(2, 11, "goblin"),
            EncounterTableRow(roll=12, name="Nothing", entry=entry, count_fixed=1),
        )
        table = EncounterTable(id="t", label="T", min_level=1, max_level=1, dice="2d6", rows=rows)
        stream = RngStream.from_seed_material(1, "stocking")
        before = stream.export_state()
        with pytest.raises(ValueError, match="no_such_monster"):
            stock_area(1, catalog=load_monsters(), stream=stream, table=table)
        assert stream.export_state() == before


class TestSerialization:
    def test_a_ranged_table_round_trips_through_json(self):
        table = _2d6_table()
        loaded = EncounterTable.model_validate_json(table.model_dump_json())
        assert loaded == table
        assert loaded.dice == "2d6"
        assert loaded.rows[1].roll_max == 6

    def test_a_table_dumped_without_the_new_keys_loads_with_the_defaults(self):
        document = _d20_table().model_dump(mode="json")
        del document["dice"]
        for row in document["rows"]:
            del row["roll_max"]
        loaded = EncounterTable.model_validate(document)
        assert loaded == _d20_table()
        assert loaded.dice == "1d20"
        assert all(row.roll_max is None for row in loaded.rows)

    def test_a_save_of_a_session_on_a_ranged_table_loads_and_rolls_the_same(self):
        session = _session(_2d6_table(), seed=4)
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert restored.adventure == session.adventure
        exploration.wandering_check(session)
        exploration.wandering_check(restored)
        assert _spawned_ids(restored) == _spawned_ids(session)


class TestBuiltInTables:
    def test_every_built_in_table_is_a_d20_table_of_20_single_rows(self):
        for table in load_encounter_tables().tables:
            assert table.dice == "1d20"
            assert [row.roll for row in table.rows] == list(range(1, 21))
            assert all(row.roll_max is None for row in table.rows)
            for index, row in enumerate(table.rows):
                assert table.row_for_roll(index + 1) is row

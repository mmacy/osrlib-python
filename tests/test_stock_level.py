"""`stock_level`: stocking any valid level, the trap rooms, the refusals, and the traps in play.

The levels here are written by hand, so the tests cover a level that no generator made. A
`StockingTable` of one row forces the kind of room under test, and a uniform encounter table (the
same entry on every d20 row) forces the monsters, so a test never hunts for a seed.
"""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from crawl_fixtures import build_party
from osrlib.core.monsters import MonsterCatalog
from osrlib.core.rng import RngStream
from osrlib.core.tables import EncounterTable, EncounterTableRow, MonsterEncounterEntry, NpcPartyEncounterEntry
from osrlib.core.treasure import StockingRow, StockingTable
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import EnterDungeon, MoveParty
from osrlib.crawl.dungeon import (
    AreaSpec,
    AreaTreasureSpec,
    Direction,
    DungeonSpec,
    Edge,
    EdgeKind,
    FeatureSpec,
    KeyedEncounter,
    KeyedMonster,
    LevelSpec,
    TrapEffect,
    TrapSpec,
    WanderingSpec,
    edge_key,
)
from osrlib.crawl.session import GameSession
from osrlib.crawl.stocking import SlideLanding, StockedLevel, StockedRoom, stock_area, stock_level
from osrlib.data import load_dungeon_design_tables, load_equipment, load_monsters, load_treasure_tables

CATALOG = load_monsters()
EXAMPLE_IDS = tuple(example.id for example in load_dungeon_design_tables().room_traps)
LANDING = SlideLanding(dungeon_id="d", level_number=2, position=(1, 0), facing=Direction.EAST)


def fresh(seed: int = 0) -> RngStream:
    return RngStream.from_seed_material(seed, "stock-level:test")


def only(contents: str, chance: int = 0) -> StockingTable:
    """A room-contents table whose every roll gives `contents`, with treasure on `chance` in six."""
    return StockingTable(rows=(StockingRow(roll_min=1, roll_max=6, contents=contents, treasure_chance_in_six=chance),))


def uniform(entry, *, count_fixed: int = 2) -> EncounterTable:
    rows = tuple(EncounterTableRow(roll=i, name=f"row{i}", entry=entry, count_fixed=count_fixed) for i in range(1, 21))
    return EncounterTable(id="custom", label="Custom", min_level=1, max_level=1, rows=rows)


def corridor_level(*areas: AreaSpec, number: int = 1, width: int = 8) -> LevelSpec:
    """A one-row level: entrance at (0, 0), every cell joined to the next by an open edge."""
    edges = {edge_key((x, 0), Direction.EAST): Edge(kind=EdgeKind.OPEN) for x in range(width - 1)}
    return LevelSpec(
        number=number,
        width=width,
        height=1,
        edges=edges,
        entrance=(0, 0),
        areas=areas,
        wandering=WanderingSpec(enabled=False),
    )


def empty_rooms(count: int, start: int = 1) -> tuple[AreaSpec, ...]:
    return tuple(AreaSpec(id=f"room-{x}", name=f"Room {x}", cells=((x, 0),)) for x in range(start, start + count))


AUTHORED = (
    AreaSpec(
        id="guard-room",
        cells=((2, 0),),
        encounter=KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=3),)),
    ),
    AreaSpec(id="vault", cells=((4, 0),), treasure=AreaTreasureSpec(unguarded=True)),
    AreaSpec(
        id="trapped-hall",
        cells=((5, 0),),
        trap=TrapSpec(kind="room", trigger="enter", effect=TrapEffect(damage_dice="1d4")),
    ),
    AreaSpec(id="shrine", cells=((6, 0),), features=(FeatureSpec(id="altar", kind="custom"),)),
)


def hand_drawn_level() -> LevelSpec:
    """Authored rooms interleaved with empty ones, on a level no generator made."""
    empty = empty_rooms(3)
    # Areas in the order: room-1, guard-room, room-3 (an empty room at x=3), vault, trapped-hall, shrine, room-7.
    areas = (
        empty[0],
        AUTHORED[0],
        AreaSpec(id="room-3", description="Dust and bones.", cells=((3, 0),)),
        AUTHORED[1],
        AUTHORED[2],
        AUTHORED[3],
        AreaSpec(id="room-7", cells=((7, 0),)),
    )
    return corridor_level(*areas)


def adventure_of(level: LevelSpec, *, lower: LevelSpec | None = None) -> Adventure:
    lower = lower or LevelSpec(number=2, width=3, height=1, wandering=WanderingSpec(enabled=False))
    return Adventure(
        name="Stocked",
        town=TownSpec(name="Startingdale", travel_turns={"d": 1}),
        dungeons=(DungeonSpec(id="d", levels=(level, lower)),),
    )


class TestHandDrawnLevel:
    def test_authored_areas_are_kept_and_empty_areas_stocked(self):
        level = hand_drawn_level()
        stocked = stock_level(level, catalog=CATALOG, stream=fresh(3), slide_landing=LANDING)
        assert [room.area_id for room in stocked.rooms] == [area.id for area in level.areas]
        by_id = {area.id: area for area in stocked.level.areas}
        for authored in AUTHORED:
            assert by_id[authored.id] == authored
        rows = {room.area_id: room for room in stocked.rooms}
        for authored in AUTHORED:
            assert rows[authored.id].stocked is None and rows[authored.id].trap_example is None
        for area_id in ("room-1", "room-3", "room-7"):
            assert rows[area_id].stocked is not None
        # A name or a description isn't content, so room-3 is stocked and keeps its description.
        assert by_id["room-3"].description == "Dust and bones."

    def test_the_level_changes_only_in_the_stocked_fields(self):
        level = hand_drawn_level()
        stocked = stock_level(level, catalog=CATALOG, stream=fresh(3), slide_landing=LANDING)
        for before, after in zip(level.areas, stocked.level.areas, strict=True):
            restored = after.model_copy(
                update={"encounter": before.encounter, "treasure": before.treasure, "trap": before.trap}
            )
            assert restored == before
        assert stocked.level.model_copy(update={"areas": level.areas}) == level

    def test_authored_areas_draw_nothing(self):
        # The empty rooms stock the same with and without the authored rooms between them.
        level = hand_drawn_level()
        empty_only = corridor_level(*(area for area in level.areas if area.id.startswith("room-")))
        with_authored, without = fresh(9), fresh(9)
        first = stock_level(level, catalog=CATALOG, stream=with_authored, slide_landing=LANDING)
        second = stock_level(empty_only, catalog=CATALOG, stream=without, slide_landing=LANDING)
        assert [room for room in first.rooms if room.stocked is not None] == list(second.rooms)
        assert with_authored.export_state() == without.export_state()

    def test_a_level_with_only_authored_areas_draws_nothing(self):
        stream = fresh(1)
        before = stream.export_state()
        level = corridor_level(*AUTHORED)
        stocked = stock_level(level, catalog=CATALOG, stream=stream)
        assert stocked.level == level and stream.export_state() == before

    def test_the_stocked_level_validates(self):
        level = hand_drawn_level()
        stocked = stock_level(level, catalog=CATALOG, stream=fresh(5), slide_landing=LANDING)
        validate_adventure(adventure_of(stocked.level), CATALOG, load_equipment())


class TestRoomKinds:
    def test_monster_room_gets_the_encounter(self):
        table = uniform(MonsterEncounterEntry(monster_ids=("goblin",)))
        stocked = stock_level(
            corridor_level(*empty_rooms(1)),
            catalog=CATALOG,
            stream=fresh(),
            table=table,
            contents_table=only("monster", 6),
        )
        area, row = stocked.level.areas[0], stocked.rooms[0]
        assert area.encounter == KeyedEncounter(
            monsters=(KeyedMonster(template_id="goblin", count_fixed=2),), hoard=True
        )
        assert area.treasure is None and area.trap is None
        assert row.stocked is not None and row.stocked.encounter == area.encounter and row.trap_example is None

    def test_npc_party_room_leaves_the_area_empty_and_reports_the_party(self):
        table = uniform(NpcPartyEncounterEntry(party_kind="basic"), count_fixed=5)
        level = corridor_level(*empty_rooms(1))
        stocked = stock_level(level, catalog=CATALOG, stream=fresh(), table=table, contents_table=only("monster"))
        assert stocked.level == level
        row = stocked.rooms[0].stocked
        assert row is not None and row.npc_party is not None
        assert (row.npc_party.kind, row.npc_party.count) == ("basic", 5)

    def test_empty_room_with_treasure_gets_unguarded_treasure(self):
        stocked = stock_level(
            corridor_level(*empty_rooms(1)), catalog=CATALOG, stream=fresh(), contents_table=only("empty", 6)
        )
        assert stocked.level.areas[0].treasure == AreaTreasureSpec(unguarded=True)
        assert stocked.level.areas[0].trap is None

    def test_empty_room_without_treasure_gets_nothing(self):
        level = corridor_level(*empty_rooms(1))
        stocked = stock_level(level, catalog=CATALOG, stream=fresh(), contents_table=only("empty", 0))
        assert stocked.level == level and stocked.rooms[0].stocked is not None

    def test_special_room_gets_nothing_and_is_reported(self):
        level = corridor_level(*empty_rooms(1))
        stocked = stock_level(level, catalog=CATALOG, stream=fresh(), contents_table=only("special"))
        assert stocked.level == level
        assert stocked.rooms[0].stocked is not None and stocked.rooms[0].stocked.contents == "special"

    def test_trap_room_with_treasure_keeps_the_treasure_and_gets_a_room_trap(self):
        stocked = stock_level(
            corridor_level(*empty_rooms(1)),
            catalog=CATALOG,
            stream=fresh(),
            contents_table=only("trap", 6),
            trap_examples=("falling_block",),
        )
        area = stocked.level.areas[0]
        assert area.treasure == AreaTreasureSpec(unguarded=True)
        example = load_dungeon_design_tables().room_trap("falling_block")
        assert area.trap == TrapSpec(
            kind="room",
            trigger="enter",
            affects="triggerer",
            effect=TrapEffect(damage_dice="1d10", save=example.save),
        )
        assert area.trap.chance_in_six == 2 and area.trap.resets is False
        assert stocked.rooms[0].trap_example == "falling_block"

    @pytest.mark.parametrize("example_id", EXAMPLE_IDS)
    def test_each_example_becomes_its_trap(self, example_id: str):
        example = load_dungeon_design_tables().room_trap(example_id)
        stocked = stock_level(
            corridor_level(*empty_rooms(1)),
            catalog=CATALOG,
            stream=fresh(),
            contents_table=only("trap"),
            slide_landing=LANDING,
            trap_examples=(example_id,),
        )
        trap = stocked.level.areas[0].trap
        assert trap is not None and trap.affects == example.affects
        effect = trap.effect
        assert (effect.damage_dice, effect.save, effect.kills, effect.poison, effect.fall_feet) == (
            example.damage_dice,
            example.save,
            example.kills,
            example.poison,
            example.fall_feet,
        )
        if example.slide:
            assert effect.transition is not None
            assert effect.transition.kind == "chute" and effect.transition.position == (1, 0)
            assert (
                effect.transition.to_dungeon_id,
                effect.transition.to_level_number,
                effect.transition.to_position,
                effect.transition.to_facing,
            ) == (LANDING.dungeon_id, LANDING.level_number, LANDING.position, LANDING.facing)
        else:
            assert effect.transition is None


class TestTrapDraw:
    @pytest.mark.parametrize("seed", range(6))
    def test_the_trap_draw_comes_after_the_rooms_stock_area_draws(self, seed: int):
        limit = ("gas", "pit", "slide")
        expected_stream, actual_stream = fresh(seed), fresh(seed)
        stocked_area = stock_area(1, catalog=CATALOG, stream=expected_stream, contents_table=only("trap", 2))
        eligible = [example for example in load_dungeon_design_tables().room_traps if example.id in limit]
        expected = eligible[expected_stream.randbelow(len(eligible))].id
        stocked = stock_level(
            corridor_level(*empty_rooms(1)),
            catalog=CATALOG,
            stream=actual_stream,
            contents_table=only("trap", 2),
            slide_landing=LANDING,
            trap_examples=limit,
        )
        assert stocked.rooms[0].stocked == stocked_area
        assert stocked.rooms[0].trap_example == expected
        assert actual_stream.export_state() == expected_stream.export_state()

    def test_the_draws_match_stock_area_on_every_other_room(self):
        # Without trap rooms, stock_level is stock_area once per empty area, in order.
        no_traps = StockingTable(
            rows=(
                StockingRow(roll_min=1, roll_max=2, contents="empty", treasure_chance_in_six=1),
                StockingRow(roll_min=3, roll_max=5, contents="monster", treasure_chance_in_six=3),
                StockingRow(roll_min=6, roll_max=6, contents="special", treasure_chance_in_six=0),
            )
        )
        expected_stream, actual_stream = fresh(4), fresh(4)
        expected = [stock_area(1, catalog=CATALOG, stream=expected_stream, contents_table=no_traps) for _ in range(6)]
        stocked = stock_level(
            corridor_level(*empty_rooms(6)), catalog=CATALOG, stream=actual_stream, contents_table=no_traps
        )
        assert [room.stocked for room in stocked.rooms] == expected
        assert actual_stream.export_state() == expected_stream.export_state()

    def test_no_slide_without_a_landing(self):
        picks = {
            stock_level(
                corridor_level(*empty_rooms(1)), catalog=CATALOG, stream=fresh(seed), contents_table=only("trap")
            )
            .rooms[0]
            .trap_example
            for seed in range(60)
        }
        assert picks == set(EXAMPLE_IDS) - {"slide"}

    def test_the_slide_can_appear_with_a_landing(self):
        picks = {
            stock_level(
                corridor_level(*empty_rooms(1)),
                catalog=CATALOG,
                stream=fresh(seed),
                contents_table=only("trap"),
                slide_landing=LANDING,
            )
            .rooms[0]
            .trap_example
            for seed in range(60)
        }
        assert picks == set(EXAMPLE_IDS)

    def test_the_default_contents_table_is_the_srds(self):
        level = corridor_level(*empty_rooms(5))
        compiled = load_treasure_tables().stocking
        default = stock_level(level, catalog=CATALOG, stream=fresh(8))
        explicit = stock_level(level, catalog=CATALOG, stream=fresh(8), contents_table=compiled)
        assert default == explicit


class TestRefusals:
    def _refused(self, level: LevelSpec, **arguments) -> None:
        stream = fresh(2)
        before = stream.export_state()
        with pytest.raises(ValueError) as error:
            stock_level(level, catalog=arguments.pop("catalog", CATALOG), stream=stream, **arguments)
        assert stream.export_state() == before
        self.message = str(error.value)

    def test_a_monster_missing_from_the_catalog(self):
        small = MonsterCatalog(monsters=(CATALOG.get("goblin"),))
        self._refused(corridor_level(*empty_rooms(2)), catalog=small)

    def test_a_custom_table_with_an_unknown_monster(self):
        table = uniform(MonsterEncounterEntry(monster_ids=("not_a_monster",)))
        self._refused(corridor_level(*empty_rooms(2)), table=table)

    def test_a_landing_on_the_same_level(self):
        landing = SlideLanding(dungeon_id="d", level_number=1, position=(0, 0), facing=Direction.NORTH)
        self._refused(corridor_level(*empty_rooms(2)), slide_landing=landing)
        assert "lower level" in self.message

    def test_a_landing_above(self):
        landing = SlideLanding(dungeon_id="d", level_number=2, position=(0, 0), facing=Direction.NORTH)
        self._refused(corridor_level(*empty_rooms(2), number=3), slide_landing=landing)

    def test_an_empty_trap_examples(self):
        self._refused(corridor_level(*empty_rooms(2)), trap_examples=())
        assert "empty" in self.message

    def test_an_unknown_trap_example(self):
        self._refused(corridor_level(*empty_rooms(2)), trap_examples=("pit", "darts"))
        assert "'darts'" in self.message

    def test_only_the_slide_without_a_landing(self):
        self._refused(corridor_level(*empty_rooms(2)), trap_examples=("slide",))
        assert "slide_landing" in self.message

    def test_refusals_hold_on_a_level_with_nothing_to_stock(self):
        # The arguments are checked whether or not an area would use them.
        self._refused(corridor_level(*AUTHORED), trap_examples=())

    def test_slide_landing_fields(self):
        with pytest.raises(ValidationError):
            SlideLanding(dungeon_id="", level_number=2, position=(0, 0), facing=Direction.NORTH)
        with pytest.raises(ValidationError):
            SlideLanding(dungeon_id="d", level_number=0, position=(0, 0), facing=Direction.NORTH)


class TestReportModels:
    def test_rows_must_line_up_with_the_areas(self):
        level = corridor_level(*empty_rooms(2))
        with pytest.raises(ValidationError, match="one row for each area"):
            StockedLevel(level=level, rooms=(StockedRoom(area_id="room-2"), StockedRoom(area_id="room-1")))

    def test_trap_example_only_on_trap_rooms(self):
        stocked = stock_area(1, catalog=CATALOG, stream=fresh(), contents_table=only("special"))
        with pytest.raises(ValidationError, match="exactly when its contents are 'trap'"):
            StockedRoom(area_id="room-1", stocked=stocked, trap_example="pit")
        trapped = stock_area(1, catalog=CATALOG, stream=fresh(), contents_table=only("trap"))
        with pytest.raises(ValidationError, match="exactly when its contents are 'trap'"):
            StockedRoom(area_id="room-1", stocked=trapped)


class TestTrapsInPlay:
    """Each example, stocked and wrapped in a valid adventure, springs in a session without an exception."""

    @pytest.mark.parametrize("example_id", EXAMPLE_IDS)
    @pytest.mark.parametrize("seed", range(3))
    def test_each_example_springs(self, example_id: str, seed: int):
        level = corridor_level(AreaSpec(id="trap-room", cells=((1, 0), (2, 0))), width=3)
        stocked = stock_level(
            level,
            catalog=CATALOG,
            stream=fresh(seed),
            contents_table=only("trap", 3),
            slide_landing=LANDING,
            trap_examples=(example_id,),
        )
        # Make the spring certain, so the test reaches the effect on every seed.
        area = stocked.level.areas[0]
        assert area.trap is not None
        sure = area.model_copy(update={"trap": area.trap.model_copy(update={"chance_in_six": 6})})
        adventure = adventure_of(stocked.level.model_copy(update={"areas": (sure,)}))
        validate_adventure(adventure, CATALOG, load_equipment())
        session = GameSession.new(build_party(), adventure, seed=seed)
        session.execute(EnterDungeon(dungeon_id="d"))
        result = session.execute(MoveParty(direction=Direction.EAST))
        assert not result.rejections
        assert "exploration.trap.sprung" in [event.code for event in result.events]
        location = session.dungeon_state.location
        if example_id == "slide":
            assert (location.dungeon_id, location.level_number, location.position) == ("d", 2, (1, 0))
        else:
            assert location.level_number == 1
        # The party can keep acting afterwards (or every member is dead) without an exception.
        session.execute(MoveParty(direction=Direction.EAST))


@st.composite
def _limits(draw):
    chosen = draw(st.lists(st.sampled_from(EXAMPLE_IDS), min_size=1, max_size=6, unique=True))
    landing = draw(st.booleans())
    if chosen == ["slide"]:
        landing = True
    return tuple(chosen), landing


@settings(max_examples=150, deadline=None)
@given(seed=st.integers(min_value=0, max_value=2**32), limits=_limits(), keyed=st.booleans())
def test_stocking_properties(seed: int, limits: tuple[tuple[str, ...], bool], keyed: bool):
    trap_examples, with_landing = limits
    landing = LANDING if with_landing else None
    level = hand_drawn_level() if keyed else corridor_level(*empty_rooms(7))
    first = stock_level(level, catalog=CATALOG, stream=fresh(seed), slide_landing=landing, trap_examples=trap_examples)
    second = stock_level(level, catalog=CATALOG, stream=fresh(seed), slide_landing=landing, trap_examples=trap_examples)
    assert first == second
    assert [room.area_id for room in first.rooms] == [area.id for area in level.areas]
    for before, after, room in zip(level.areas, first.level.areas, first.rooms, strict=True):
        if room.stocked is None:
            assert after == before
        if room.trap_example is not None:
            assert room.trap_example in trap_examples
            assert landing is not None or room.trap_example != "slide"
            assert after.trap is not None
        elif room.stocked is not None:
            assert after.trap is None
    validate_adventure(adventure_of(first.level), CATALOG, load_equipment())

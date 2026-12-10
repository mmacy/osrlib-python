"""Property tests for `osrlib.crawl.tactical` over generated levels (hypothesis).

Each property checks the derived field against an oracle written here from the documented rules: an edge test that
reads the level directly, a breadth-first search for the corridor reach, and a search inside each area for the rooms
taken whole. The levels come from `generate_level` with a few seeds and sizes, all at most 64 cells a side so the
window never cuts them, and the example counts are capped so the file runs in seconds.
"""

import zlib
from collections import deque
from functools import cache

from hypothesis import given, settings
from hypothesis import strategies as st

from osrlib.core.rng import RngStream
from osrlib.core.tactical import Facing, edge_key, reachable
from osrlib.crawl.dungeon import Direction, EdgeKind, LevelSpec, Position, step
from osrlib.crawl.dungeon import edge_key as cell_edge_key
from osrlib.crawl.generation import LayoutSettings, generate_level
from osrlib.crawl.tactical import CORRIDOR_MARGIN_FEET, DerivedField, choose_anchors, derive_field, place_combatants

SETTINGS = settings(max_examples=120, deadline=None)
LEVELS = ((1, 30, 30, 13), (2, 40, 24, 10), (3, 60, 60, 30), (4, 24, 50, 9))


@cache
def level(index: int) -> LevelSpec:
    seed, width, height, rooms = LEVELS[index]
    settings_ = LayoutSettings(width=width, height=height, room_count=rooms)
    return generate_level(settings_, stream=RngStream.from_seed_material(seed, "generation_layout:1")).level


@cache
def floor(index: int) -> tuple[Position, ...]:
    """Every cell with at least one side that isn't a wall in the level as written."""
    spec = level(index)
    return tuple(
        (x, y)
        for y in range(spec.height)
        for x in range(spec.width)
        if any(spec.edge((x, y), direction).kind is not EdgeKind.WALL for direction in Direction)
    )


@cache
def doors(index: int) -> tuple[str, ...]:
    return tuple(sorted(key for key, edge in level(index).edges.items() if edge.kind is EdgeKind.DOOR))


def pick(keys: tuple[str, ...], salt: int, tag: str) -> frozenset[str]:
    return frozenset(key for key in keys if zlib.crc32(f"{salt}:{tag}:{key}".encode()) % 2)


def blocks(
    spec: LevelSpec, cell: Position, direction: Direction, opened: frozenset[str], known: frozenset[str]
) -> bool:
    """Whether the level stops the party crossing one side of a cell, read straight from the level."""
    beyond = step(cell, direction)
    if spec.passage_at(cell, direction) is not None:
        return True
    if spec.in_bounds(beyond) and spec.passage_at(beyond, Direction(_OPPOSITE[direction])) is not None:
        return True
    edge = spec.edge(cell, direction)
    key = cell_edge_key(cell, direction)
    if edge.kind is EdgeKind.OPEN:
        return False
    if edge.kind is EdgeKind.DOOR:
        assert edge.door is not None
        if edge.door.kind == "secret" and key not in known:
            return True
        return key not in opened
    return True


_OPPOSITE = {Direction.NORTH: "south", Direction.SOUTH: "north", Direction.EAST: "west", Direction.WEST: "east"}


def taken(field: DerivedField) -> set[Position]:
    blocked = set(field.battlefield.blocked)
    return {
        field.cell_of((x, y))
        for y in range(0, field.battlefield.height, 2)
        for x in range(0, field.battlefield.width, 2)
        if (x, y) not in blocked
    }


@st.composite
def scenarios(draw):
    index = draw(st.integers(0, len(LEVELS) - 1))
    start = draw(st.sampled_from(floor(index)))
    distance = draw(st.sampled_from((0, 10, 20, 30, 60, 90, 120)))
    salt = draw(st.integers(0, 10_000))
    opened = pick(doors(index), salt, "open")
    known = pick(doors(index), salt, "known")
    return index, start, distance, opened, known


def derive(index, start, distance, opened, known) -> DerivedField:
    return derive_field(
        level(index), "dungeon", start, distance_feet=distance, open_doors=opened, known_secret_doors=known
    )


@SETTINGS
@given(scenarios())
def test_the_field_validates_and_round_trips(scenario):
    field = derive(*scenario)
    assert DerivedField.model_validate_json(field.model_dump_json()) == field
    assert DerivedField.model_validate(field.model_dump()) == field


@SETTINGS
@given(scenarios())
def test_the_party_cell_is_on_the_field(scenario):
    index, start, *_ = scenario
    field = derive(*scenario)
    assert start in taken(field)


@SETTINGS
@given(scenarios())
def test_the_flood_takes_exactly_the_documented_cells(scenario):
    index, start, distance, opened, known = scenario
    spec = level(index)
    reach = -(-(distance + CORRIDOR_MARGIN_FEET) // 10)
    found = {start: 0}
    queue = deque([start])
    while queue:
        cell = queue.popleft()
        for direction in Direction:
            if not blocks(spec, cell, direction, opened, known):
                beyond = step(cell, direction)
                if beyond not in found:
                    found[beyond] = found[cell] + 1
                    queue.append(beyond)
    expected = {cell for cell, cost in found.items() if cost <= reach}
    # A room is taken whole: every cell of its area reachable inside the area from a cell within the reach.
    rooms = [cell for cell in expected if spec.area_at(cell) is not None]
    while rooms:
        cell = rooms.pop()
        area = spec.area_at(cell)
        for direction in Direction:
            beyond = step(cell, direction)
            if (
                beyond not in expected
                and spec.area_at(beyond) is area
                and not blocks(spec, cell, direction, opened, known)
            ):
                expected.add(beyond)
                rooms.append(beyond)
    assert taken(derive(*scenario)) == expected


@SETTINGS
@given(scenarios())
def test_squares_map_to_cells_and_back(scenario):
    field = derive(*scenario)
    for y in range(field.battlefield.height):
        for x in range(field.battlefield.width):
            assert (x, y) in field.squares_of(field.cell_of((x, y)))


@SETTINGS
@given(scenarios())
def test_walls_between_cells_match_the_level(scenario):
    index, start, distance, opened, known = scenario
    spec = level(index)
    field = derive(*scenario)
    walls = set(field.battlefield.walls)
    cells = taken(field)
    for cell in cells:
        nw = field.squares_of(cell)[0]
        # Inside a cell, the four squares are open to each other.
        assert not {edge_key(nw, Facing.EAST), edge_key(nw, Facing.SOUTH)} & walls
        assert (
            not {edge_key((nw[0] + 1, nw[1] + 1), Facing.WEST), edge_key((nw[0] + 1, nw[1] + 1), Facing.NORTH)} & walls
        )
        for direction in (Direction.EAST, Direction.SOUTH):
            beyond = step(cell, direction)
            if beyond not in cells:
                continue
            side = Facing(direction.value)
            for square in field.squares_of(cell):
                neighbour = (square[0] + side.vector[0], square[1] + side.vector[1])
                if field.cell_of(neighbour) != beyond:
                    continue
                assert (edge_key(square, side) in walls) == blocks(spec, cell, direction, opened, known)


@SETTINGS
@given(scenarios())
def test_every_exit_has_a_standable_square_inside_and_open_floor_beyond(scenario):
    index, start, distance, opened, known = scenario
    spec = level(index)
    field = derive(*scenario)
    cells = taken(field)
    exits = set(field.battlefield.exits)
    blocked = set(field.battlefield.blocked)
    for record in field.exits:
        assert record.cell in cells
        assert step(record.cell, record.direction) not in cells
        assert not blocks(spec, record.cell, record.direction, opened, known)
        assert set(record.square_edges) <= exits
        assert not set(field.squares_of(record.cell)) & blocked
    assert len(exits) == 2 * len(field.exits)
    for record in field.door_exits:
        assert record.cell in cells
        assert step(record.cell, record.direction) not in cells
        assert blocks(spec, record.cell, record.direction, opened, known)


@settings(max_examples=80, deadline=None)
@given(
    scenarios(),
    st.sampled_from(tuple(Direction)),
    st.integers(0, 8),
    st.lists(st.integers(1, 12), min_size=1, max_size=3),
    st.sampled_from((None, 1, 2, 3)),
)
def test_placement_never_overlaps_and_each_side_reaches_its_squares(scenario, facing, members, groups, columns):
    index, start, distance, *_ = scenario
    field = derive(*scenario)
    party, monsters = choose_anchors(field, start, facing, distance_feet=distance)
    member_ids = tuple(f"m{n}" for n in range(members))
    group_list = tuple((f"g{g}", tuple(f"g{g}o{n}" for n in range(count))) for g, count in enumerate(groups))
    arguments = (field.battlefield, party, monsters, member_ids, group_list)
    placement = place_combatants(*arguments, columns=columns)
    assert placement == place_combatants(*arguments, columns=columns)
    assert choose_anchors(field, start, facing, distance_feet=distance) == (party, monsters)

    occupied = [placed.square for placed in placement.placed]
    assert len(occupied) == len(set(occupied))
    assert not set(occupied) & set(field.battlefield.blocked)
    assert [placed.id for placed in placement.placed] + list(placement.unplaced) == [
        *(i for i in member_ids if i not in placement.unplaced),
        *(i for _, ids in group_list for i in ids if i not in placement.unplaced),
        *placement.unplaced,
    ]
    party_squares = {placed.square for placed in placement.placed if placed.group_id is None}
    monster_squares = {placed.square for placed in placement.placed if placed.group_id is not None}
    assert monsters not in party_squares
    assert party not in monster_squares
    assert party_squares <= {square for square, _ in reachable(field.battlefield, party, blocking=(monsters,))}
    assert monster_squares <= {
        square for square, _ in reachable(field.battlefield, monsters, blocking=party_squares | {party})
    }
    # Overflow only when a side has no free square left that it can reach.
    if any(i in placement.unplaced for i in member_ids):
        assert len(party_squares) == len(reachable(field.battlefield, party, blocking=(monsters,)))

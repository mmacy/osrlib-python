"""Property tests for `osrlib.crawl.tactical` over generated levels (hypothesis).

Each property checks the module against an oracle written here from the documented rules: an edge test that reads the
level directly, a breadth-first search inside the documented window for the corridor reach, a search inside each area
for the rooms taken whole, and a shortest-path search over the battlefield for the walking costs placement splits the
ground by. None of them calls the module's or the kernel's search code. The levels come from `generate_level` with a few
seeds and sizes, two of them larger than the 64-cell window, and the example counts are capped so the file runs in
seconds.
"""

import heapq
import math
import zlib
from collections import deque
from functools import cache

from hypothesis import given, settings
from hypothesis import strategies as st

from osrlib.core.rng import RngStream
from osrlib.core.tactical import Battlefield, Facing, distance_points, edge_key, facing_toward, reachable
from osrlib.crawl.dungeon import Direction, EdgeKind, LevelSpec, Position, step
from osrlib.crawl.dungeon import edge_key as cell_edge_key
from osrlib.crawl.generation import LayoutSettings, generate_level
from osrlib.crawl.tactical import CORRIDOR_MARGIN_FEET, DerivedField, choose_anchors, derive_field, place_combatants

SETTINGS = settings(max_examples=120, deadline=None)
WINDOW = 64
# (seed, width, height, rooms, secret door chance in percent)
LEVELS = (
    (1, 30, 30, 13, 20),
    (2, 40, 24, 10, 30),
    (3, 60, 60, 30, 20),
    (4, 24, 50, 9, 50),
    (5, 100, 100, 60, 30),
    (6, 90, 70, 40, 30),
)


@cache
def level(index: int) -> LevelSpec:
    seed, width, height, rooms, secret = LEVELS[index]
    layout = LayoutSettings(width=width, height=height, room_count=rooms, secret_door_chance_pct=secret, loops=4)
    return generate_level(layout, stream=RngStream.from_seed_material(seed, "generation_layout:1")).level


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


_OPPOSITE = {Direction.NORTH: "south", Direction.SOUTH: "north", Direction.EAST: "west", Direction.WEST: "east"}


def edge_class(spec: LevelSpec, cell: Position, direction: Direction, opened, known) -> str:
    """What the party meets on one side of a cell, read straight from the level: open, open door, closed door, wall."""
    beyond = step(cell, direction)
    if spec.passage_at(cell, direction) is not None:
        return "wall"
    if spec.in_bounds(beyond) and spec.passage_at(beyond, Direction(_OPPOSITE[direction])) is not None:
        return "wall"
    edge = spec.edge(cell, direction)
    key = cell_edge_key(cell, direction)
    if edge.kind is EdgeKind.OPEN:
        return "open"
    if edge.kind is EdgeKind.DOOR:
        assert edge.door is not None
        if edge.door.kind == "secret" and key not in known:
            return "wall"
        return "open door" if key in opened else "closed door"
    return "wall"


def passes(spec, cell, direction, opened, known) -> bool:
    return edge_class(spec, cell, direction, opened, known) in ("open", "open door")


def taken(field: DerivedField) -> set[Position]:
    blocked = set(field.battlefield.blocked)
    return {
        field.cell_of((x, y))
        for y in range(field.battlefield.origin[1], field.battlefield.origin[1] + field.battlefield.height, 2)
        for x in range(field.battlefield.origin[0], field.battlefield.origin[0] + field.battlefield.width, 2)
        if (x, y) not in blocked
    }


@st.composite
def scenarios(draw):
    index = draw(st.integers(0, len(LEVELS) - 1))
    start = draw(st.sampled_from(floor(index)))
    distance = draw(st.sampled_from((0, 10, 20, 30, 60, 90, 120, 600)))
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
    assert derive(*scenario) == field


@SETTINGS
@given(scenarios())
def test_the_party_cell_is_on_the_field(scenario):
    _, start, *_ = scenario
    assert start in taken(derive(*scenario))


@SETTINGS
@given(scenarios())
def test_the_flood_takes_exactly_the_documented_cells(scenario):
    index, start, distance, opened, known = scenario
    spec = level(index)
    left = min(max(start[0] - WINDOW // 2, 0), max(spec.width - WINDOW, 0))
    top = min(max(start[1] - WINDOW // 2, 0), max(spec.height - WINDOW, 0))

    def inside(cell):
        return left <= cell[0] < left + WINDOW and top <= cell[1] < top + WINDOW and spec.in_bounds(cell)

    reach = -(-(distance + CORRIDOR_MARGIN_FEET) // 10)
    found = {start: 0}
    queue = deque([start])
    while queue:
        cell = queue.popleft()
        for direction in Direction:
            beyond = step(cell, direction)
            if inside(beyond) and beyond not in found and passes(spec, cell, direction, opened, known):
                found[beyond] = found[cell] + 1
                queue.append(beyond)
    expected = {cell for cell, cost in found.items() if cost <= reach}
    # A room is taken whole: every cell of its area reachable inside the area, and the window, from a taken cell.
    rooms = [cell for cell in expected if spec.area_at(cell) is not None]
    while rooms:
        cell = rooms.pop()
        area = spec.area_at(cell)
        for direction in Direction:
            beyond = step(cell, direction)
            if (
                inside(beyond)
                and beyond not in expected
                and spec.area_at(beyond) is area
                and passes(spec, cell, direction, opened, known)
            ):
                expected.add(beyond)
                rooms.append(beyond)
    field = derive(*scenario)
    assert taken(field) == expected
    assert field.battlefield.width <= 128 and field.battlefield.height <= 128


@SETTINGS
@given(scenarios())
def test_squares_map_to_cells_and_back(scenario):
    field = derive(*scenario)
    ox, oy = field.battlefield.origin
    assert ox % 2 == 0 and oy % 2 == 0
    for y in range(oy, oy + field.battlefield.height):
        for x in range(ox, ox + field.battlefield.width):
            # Squares are numbered on the level, two to a cell, whatever ground the flood took.
            assert field.cell_of((x, y)) == (x // 2, y // 2)
            assert (x, y) in field.squares_of((x // 2, y // 2))
    for cell in taken(field):
        assert field.squares_of(cell) == (
            (2 * cell[0], 2 * cell[1]),
            (2 * cell[0] + 1, 2 * cell[1]),
            (2 * cell[0], 2 * cell[1] + 1),
            (2 * cell[0] + 1, 2 * cell[1] + 1),
        )


@SETTINGS
@given(scenarios())
def test_walls_between_cells_match_the_level(scenario):
    index, _, _, opened, known = scenario
    spec = level(index)
    field = derive(*scenario)
    walls = set(field.battlefield.walls)
    cells = taken(field)
    for cell in cells:
        nw = field.squares_of(cell)[0]
        se = (nw[0] + 1, nw[1] + 1)
        # Inside a cell, the four squares are open to each other.
        assert not {edge_key(nw, Facing.EAST), edge_key(nw, Facing.SOUTH)} & walls
        assert not {edge_key(se, Facing.WEST), edge_key(se, Facing.NORTH)} & walls
        for direction in (Direction.EAST, Direction.SOUTH):
            if step(cell, direction) not in cells:
                continue
            side = Facing(direction.value)
            wall = not passes(spec, cell, direction, opened, known)
            for square in field.squares_of(cell):
                neighbour = (square[0] + side.vector[0], square[1] + side.vector[1])
                if field.cell_of(neighbour) == step(cell, direction):
                    assert (edge_key(square, side) in walls) == wall


@SETTINGS
@given(scenarios())
def test_every_cut_and_every_door_has_its_record(scenario):
    index, _, _, opened, known = scenario
    spec = level(index)
    field = derive(*scenario)
    cells = taken(field)
    exits, door_exits, closed, open_ = set(), set(), set(), set()
    for cell in cells:
        for direction in Direction:
            kind = edge_class(spec, cell, direction, opened, known)
            beyond = step(cell, direction)
            if beyond not in cells:
                if kind in ("open", "open door"):
                    exits.add((cell, direction, kind == "open door"))
                elif kind == "closed door":
                    door_exits.add((cell, direction))
            elif direction in (Direction.NORTH, Direction.WEST):
                if kind == "closed door":
                    closed.add((cell, direction))
                elif kind == "open door":
                    open_.add((cell, direction))
    assert {(record.cell, record.direction, record.door_ref is not None) for record in field.exits} == exits
    assert len(field.exits) == len(exits)
    assert {(record.cell, record.direction) for record in field.door_exits} == door_exits
    assert {(record.cell, record.direction) for record in field.closed_doors} == closed
    assert {(record.cell, record.direction) for record in field.open_doors} == open_
    assert len(field.door_exits) + len(field.closed_doors) + len(field.open_doors) == (
        len(door_exits) + len(closed) + len(open_)
    )


@settings(max_examples=60, deadline=None)
@given(scenarios())
def test_an_unknown_secret_door_is_the_same_as_a_wall(scenario):
    index, start, distance, opened, known = scenario
    spec = level(index)
    hidden = {
        key
        for key, edge in spec.edges.items()
        if edge.kind is EdgeKind.DOOR and edge.door is not None and edge.door.kind == "secret" and key not in known
    }
    walled = LevelSpec.model_validate(
        {**spec.model_dump(), "edges": {key: edge for key, edge in spec.edges.items() if key not in hidden}}
    )
    plain = derive_field(walled, "dungeon", start, distance_feet=distance, open_doors=opened, known_secret_doors=known)
    assert derive(*scenario) == plain


def path_costs(field: Battlefield, start: tuple[int, int]) -> dict[tuple[int, int], int]:
    """The fewest movement points from `start` to every square it can walk to, from the documented step rule."""
    blocked = set(field.blocked)
    walls = set(field.walls)

    def open_square(square):
        ox, oy = field.origin
        inside = ox <= square[0] < ox + field.width and oy <= square[1] < oy + field.height
        return inside and square not in blocked

    def wall(a, b):
        if a[0] != b[0]:
            return f"{max(a[0], b[0])},{a[1]}:west" in walls
        return f"{a[0]},{max(a[1], b[1])}:north" in walls

    costs = {start: 0}
    queue = [(0, start)]
    while queue:
        cost, here = heapq.heappop(queue)
        if cost > costs[here]:
            continue
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                there = (here[0] + dx, here[1] + dy)
                if (dx, dy) == (0, 0) or not open_square(there):
                    continue
                if dx and dy:
                    corners = ((there[0], here[1]), (here[0], there[1]))
                    if any(not open_square(c) or wall(here, c) or wall(c, there) for c in corners):
                        continue
                elif wall(here, there):
                    continue
                new = cost + (3 if dx and dy else 2)
                if new < costs.get(there, math.inf):
                    costs[there] = new
                    heapq.heappush(queue, (new, there))
    return costs


def _squares_or_none(field: DerivedField, cell: Position) -> tuple:
    try:
        return field.squares_of(cell)
    except ValueError:
        return ()


@settings(max_examples=80, deadline=None)
@given(
    scenarios(),
    st.sampled_from(tuple(Direction)),
    st.integers(0, 12),
    st.lists(st.integers(1, 14), min_size=1, max_size=3),
    st.sampled_from((None, 1, 2, 3)),
    st.booleans(),
)
def test_placement_keeps_each_side_to_its_ground_in_path_order(scenario, facing, members, groups, columns, limit):
    index, start, distance, *_ = scenario
    field = derive(*scenario)
    board = field.battlefield
    party, monsters = choose_anchors(field, start, facing, distance_feet=distance)
    member_ids = tuple(f"m{n}" for n in range(members))
    group_list = tuple((f"g{g}", tuple(f"g{g}o{n}" for n in range(count))) for g, count in enumerate(groups))
    allowed = None
    if limit:
        area = level(index).area_at(field.cell_of(monsters))
        cells = area.cells if area is not None else (field.cell_of(monsters),)
        allowed = {square for cell in cells for square in _squares_or_none(field, cell)}
    arguments = (board, party, monsters, member_ids, group_list)
    placement = place_combatants(*arguments, columns=columns, monster_squares=allowed)
    assert placement == place_combatants(*arguments, columns=columns, monster_squares=allowed)

    party_costs = path_costs(board, party)
    monster_costs = path_costs(board, monsters)
    # The kernel's search agrees with the one written here.
    assert dict(reachable(board, party)) == party_costs

    # Nobody is lost: the placed and the unplaced are the input, each side in its order.
    placed_members = [p.id for p in placement.placed if p.group_id is None]
    placed_monsters = [p.id for p in placement.placed if p.group_id is not None]
    monster_ids = [i for _, ids in group_list for i in ids]
    assert placed_members + [i for i in placement.unplaced if i in member_ids] == list(member_ids)
    assert placed_monsters + [i for i in placement.unplaced if i not in member_ids] == monster_ids
    occupied = [p.square for p in placement.placed]
    assert len(occupied) == len(set(occupied))

    forward = facing_toward(party, monsters).vector

    def depth(square):
        return -((square[0] - party[0]) * forward[0] + (square[1] - party[1]) * forward[1])

    party_ground = {s for s, c in party_costs.items() if c <= monster_costs.get(s, math.inf) and depth(s) >= 0}
    monster_ground = {
        s for s, c in monster_costs.items() if c < party_costs.get(s, math.inf) and (allowed is None or s in allowed)
    }
    party_squares = {p.square for p in placement.placed if p.group_id is None}
    monster_squares = [p.square for p in placement.placed if p.group_id is not None]
    assert party_squares <= party_ground
    assert set(monster_squares) <= monster_ground
    for p in placement.placed:
        target = monsters if p.group_id is None else party
        assert p.facing is facing_toward(p.square, target)

    # Monsters fill in order of walking cost, so none stands farther by path than a free square of their ground.
    costs_in_order = [monster_costs[s] for s in monster_squares]
    assert costs_in_order == sorted(costs_in_order)
    free_monster = monster_ground - set(monster_squares)
    if monster_squares and free_monster:
        assert max(costs_in_order) <= min(monster_costs[s] for s in free_monster)
    # A member stands round a corner only once every square of the party's ground in the open from its anchor is used.
    in_open = {s for s in party_ground if party_costs[s] == distance_points(party, s)}
    if any(party_costs[s] > distance_points(party, s) for s in party_squares):
        assert in_open <= party_squares
    # A side leaves combatants unplaced only when its ground is full.
    if len(placed_members) < len(member_ids):
        assert party_squares == party_ground
    if len(placed_monsters) < len(monster_ids):
        assert set(monster_squares) == monster_ground

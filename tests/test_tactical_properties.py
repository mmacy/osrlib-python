"""Property tests for the tactical grid kernel (hypothesis).

Each property compares the kernel with an oracle written here from the documented rules, not with the kernel's own
helpers: a step rule and a relaxation search for movement, a depth-first search in clockwise order for the tie-break,
a segment walk in exact fractions for line of sight, and the documented inclusion rule in floating point for areas.
The fields are small and the example counts capped, so the file runs in seconds.
"""

import heapq
import itertools
import math
from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from osrlib.core.tactical import (
    Battlefield,
    Facing,
    adjacent,
    area_squares,
    check_path,
    edge_key,
    exits_from,
    facing_toward,
    has_line_of_sight,
    nearest,
    reachable,
    shortest_path,
    sight_line,
    visible_squares,
)

SETTINGS = settings(max_examples=200, deadline=None)

# The eight steps, clockwise from north.
CLOCKWISE = ((0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1))


def cost_of(step: tuple[int, int]) -> int:
    return 3 if step[0] and step[1] else 2


@st.composite
def fields(draw, max_side: int = 6) -> Battlefield:
    """A small battlefield with some blocked squares and some interior walls, numbered from (0, 0) or elsewhere."""
    width = draw(st.integers(1, max_side))
    height = draw(st.integers(1, max_side))
    ox, oy = draw(st.one_of(st.just((0, 0)), st.tuples(st.integers(0, 40), st.integers(0, 40))))
    squares = [(x, y) for y in range(oy, oy + height) for x in range(ox, ox + width)]
    blocked = draw(st.lists(st.sampled_from(squares), unique=True, max_size=len(squares) // 3))
    interior = [f"{x},{y}:west" for y in range(oy, oy + height) for x in range(ox + 1, ox + width)]
    interior += [f"{x},{y}:north" for y in range(oy + 1, oy + height) for x in range(ox, ox + width)]
    walls = draw(st.lists(st.sampled_from(interior), unique=True, max_size=len(interior) // 3)) if interior else []
    return Battlefield(width=width, height=height, origin=(ox, oy), blocked=tuple(blocked), walls=tuple(walls))


def all_squares(field: Battlefield) -> list[tuple[int, int]]:
    """Every square of a field, ordered by `y`, then `x`, from its origin."""
    ox, oy = field.origin
    return [(x, y) for y in range(oy, oy + field.height) for x in range(ox, ox + field.width)]


@st.composite
def fields_with_open_square(draw, max_side: int = 6) -> tuple[Battlefield, tuple[int, int]]:
    field = draw(fields(max_side))
    free = [square for square in all_squares(field) if square not in field.blocked]
    if not free:
        field = field.model_copy(update={"blocked": ()})
        free = [field.origin]
    return field, draw(st.sampled_from(free))


def any_square(field: Battlefield):
    ox, oy = field.origin
    return st.tuples(st.integers(ox, ox + field.width - 1), st.integers(oy, oy + field.height - 1))


def segment_squares(a: tuple[int, int], b: tuple[int, int]) -> list[tuple[int, int]]:
    """The squares the segment between two squares' centres passes through, in order from `a`, in exact fractions.

    The segment is cut where it crosses a grid line, and each piece lies in one square. A segment through a corner
    where four squares meet passes through neither of the two squares beside the corner.
    """
    ax, ay = Fraction(2 * a[0] + 1, 2), Fraction(2 * a[1] + 1, 2)
    bx, by = Fraction(2 * b[0] + 1, 2), Fraction(2 * b[1] + 1, 2)
    times = {Fraction(0), Fraction(1)}
    times.update((k - ax) / (bx - ax) for k in range(min(a[0], b[0]) + 1, max(a[0], b[0]) + 1))
    times.update((k - ay) / (by - ay) for k in range(min(a[1], b[1]) + 1, max(a[1], b[1]) + 1))
    ordered = sorted(times)
    squares = []
    for start, end in zip(ordered, ordered[1:], strict=False):
        middle = (start + end) / 2
        squares.append((math.floor(ax + (bx - ax) * middle), math.floor(ay + (by - ay) * middle)))
    return squares


class Terrain:
    """The documented terrain rules, written from the docstrings with the walls as `(x, y, side)` tuples."""

    def __init__(self, field: Battlefield) -> None:
        self.west, self.north = field.origin
        self.east, self.south = self.west + field.width, self.north + field.height
        self.blocked = set(field.blocked)
        self.walls = set()
        for key in field.walls:
            place, side = key.split(":")
            x, y = (int(part) for part in place.split(","))
            self.walls.add((x, y, side))

    def standable(self, square) -> bool:
        inside = self.west <= square[0] < self.east and self.north <= square[1] < self.south
        return inside and square not in self.blocked

    def wall(self, a, b) -> bool:
        if a[0] != b[0]:
            return (max(a[0], b[0]), a[1], "west") in self.walls
        return (a[0], max(a[1], b[1]), "north") in self.walls

    def step(self, here, step, enemies) -> bool:
        there = (here[0] + step[0], here[1] + step[1])
        if not self.standable(there) or there in enemies:
            return False
        if not (step[0] and step[1]):
            return not self.wall(here, there)
        for corner in ((there[0], here[1]), (here[0], there[1])):
            if not self.standable(corner) or self.wall(here, corner) or self.wall(corner, there):
                return False
        return True

    def sees(self, a, b) -> bool:
        """Walk the segment between the centres in exact fractions, checking every square and every crossing."""
        if a in self.blocked or b in self.blocked:
            return False
        ax, ay = Fraction(2 * a[0] + 1, 2), Fraction(2 * a[1] + 1, 2)
        bx, by = Fraction(2 * b[0] + 1, 2), Fraction(2 * b[1] + 1, 2)
        times = {Fraction(0), Fraction(1)}
        for k in range(self.west, self.east + 1):
            if bx != ax and 0 < (t := (k - ax) / (bx - ax)) < 1:
                times.add(t)
        for k in range(self.north, self.south + 1):
            if by != ay and 0 < (t := (k - ay) / (by - ay)) < 1:
                times.add(t)
        ordered = sorted(times)

        def point(t):
            return ax + (bx - ax) * t, ay + (by - ay) * t

        for start, end in zip(ordered, ordered[1:], strict=False):
            x, y = point((start + end) / 2)
            if (math.floor(x), math.floor(y)) in self.blocked:
                return False
        for t in ordered[1:-1]:
            x, y = point(t)
            on_x, on_y = x.denominator == 1, y.denominator == 1
            if on_x and on_y:
                cx, cy = int(x), int(y)
                around = ((cx - 1, cy - 1), (cx, cy - 1), (cx - 1, cy), (cx, cy))
                edges = ((cx, cy - 1, "west"), (cx, cy, "west"), (cx - 1, cy, "north"), (cx, cy, "north"))
                if any(square in self.blocked for square in around) or any(edge in self.walls for edge in edges):
                    return False
            elif on_x and (int(x), math.floor(y), "west") in self.walls:
                return False
            elif on_y and (math.floor(x), int(y), "north") in self.walls:
                return False
        return True


def relaxed_costs(terrain: Terrain, start, enemies, halts, budget) -> dict:
    """The cheapest cost to every square a move can enter, by relaxing every allowed step until nothing changes."""
    best = {start: 0}
    changed = True
    while changed:
        changed = False
        for here, cost in list(best.items()):
            if here != start and here in halts:
                continue
            for step in CLOCKWISE:
                if not terrain.step(here, step, enemies):
                    continue
                there = (here[0] + step[0], here[1] + step[1])
                total = cost + cost_of(step)
                if (budget is None or total <= budget) and total < best.get(there, total + 1):
                    best[there] = total
                    changed = True
    return best


def clockwise_first(terrain: Terrain, start, goal, enemies, halts, target) -> list | None:
    """The first path of cost `target` that a depth-first search finds, trying the steps clockwise from north."""

    def search(here, cost, path):
        if here == goal and cost == target:
            return path
        if cost >= target or (here != start and here in halts):
            return None
        for step in CLOCKWISE:
            if terrain.step(here, step, enemies):
                there = (here[0] + step[0], here[1] + step[1])
                found = search(there, cost + cost_of(step), [*path, there])
                if found:
                    return found
        return None

    return search(start, 0, [start])


@st.composite
def movement_case(draw):
    """A field, a start, a budget or none, and the three occupancies, none of which is off the map."""
    field, start = draw(fields_with_open_square(max_side=5))
    squares = all_squares(field)
    blocking = draw(st.lists(st.sampled_from(squares), unique=True, max_size=4))
    pass_through = [s for s in draw(st.lists(st.sampled_from(squares), unique=True, max_size=4)) if s not in blocking]
    stopping = draw(st.lists(st.sampled_from(squares), unique=True, max_size=4))
    budget = draw(st.one_of(st.none(), st.integers(0, 14)))
    return field, start, budget, blocking, pass_through, stopping


@SETTINGS
@given(st.data())
def test_line_of_sight_matches_an_exact_segment_walk(data):
    field = data.draw(fields(max_side=8))
    terrain = Terrain(field)
    a = data.draw(any_square(field))
    b = data.draw(any_square(field))
    assert has_line_of_sight(field, a, b) == terrain.sees(a, b) == has_line_of_sight(field, b, a)


@SETTINGS
@given(st.data())
def test_a_sight_line_walks_the_squares_the_segment_passes_through(data):
    field = data.draw(fields(max_side=8))
    a = data.draw(any_square(field))
    b = data.draw(any_square(field))
    line = sight_line(field, a, b)
    assert (line is not None) == has_line_of_sight(field, a, b)
    if line is None:
        assert sight_line(field, b, a) is None
        return
    # The walk enters each square the segment passes through, in order, and a corner counts for neither square
    # beside it. From the other end it's the same squares in reverse.
    assert line == tuple(segment_squares(a, b))
    assert sight_line(field, b, a) == line[::-1]
    assert not set(line) & set(field.blocked)
    assert all(max(abs(q[0] - p[0]), abs(q[1] - p[1])) == 1 for p, q in itertools.pairwise(line))


@settings(max_examples=60, deadline=None)
@given(fields_with_open_square(max_side=7))
def test_visible_squares_are_the_squares_the_segment_walk_sees(case):
    field, origin = case
    terrain = Terrain(field)
    expected = tuple(square for square in all_squares(field) if terrain.sees(origin, square))
    assert visible_squares(field, origin) == expected


@SETTINGS
@given(st.data())
def test_adjacent_squares_are_allowed_steps_and_see_each_other(data):
    field = data.draw(fields())
    terrain = Terrain(field)
    a = data.draw(any_square(field))
    b = data.draw(any_square(field))
    step = (b[0] - a[0], b[1] - a[1])
    expected = step in CLOCKWISE and terrain.standable(a) and terrain.step(a, step, ())
    assert adjacent(field, a, b) == expected == adjacent(field, b, a)
    if expected:
        assert has_line_of_sight(field, a, b)


@SETTINGS
@given(movement_case())
def test_reachable_is_exactly_the_squares_a_legal_path_within_budget_ends_in(case):
    field, start, budget, blocking, pass_through, stopping = case
    found = reachable(field, start, budget=budget, blocking=blocking, pass_through=pass_through, stopping=stopping)
    costs = relaxed_costs(Terrain(field), start, set(blocking), set(stopping), budget)
    expected = {square: cost for square, cost in costs.items() if square == start or square not in pass_through}
    assert dict(found) == expected
    assert list(found) == sorted(found, key=lambda item: (item[1], item[0][1], item[0][0]))


@SETTINGS
@given(movement_case(), st.data())
def test_a_shortest_path_is_legal_cheapest_and_first_in_clockwise_order(case, data):
    field, start, budget, blocking, pass_through, stopping = case
    goal = data.draw(any_square(field))
    terrain = Terrain(field)
    costs = relaxed_costs(terrain, start, set(blocking), set(stopping), budget)
    expected = costs.get(goal) if goal == start or goal not in pass_through else None
    occupancy = {"blocking": blocking, "pass_through": pass_through, "stopping": stopping}
    path = shortest_path(field, start, goal, budget=budget, **occupancy)
    if expected is None:
        assert path is None
        return
    assert path is not None
    result = check_path(field, path, **occupancy)
    assert result.allowed
    assert result.cost == expected
    if expected:
        assert list(path) == clockwise_first(terrain, start, goal, set(blocking), set(stopping), expected)
    # The occupancies are collections, so their order and their type don't change the path.
    shuffled = {
        "blocking": data.draw(st.permutations(blocking)),
        "pass_through": frozenset(pass_through),
        "stopping": tuple(reversed(stopping)),
    }
    assert shortest_path(field, start, goal, budget=budget, **shuffled) == path


def flooded_shortest_path(field: Battlefield, start, goal, budget, blocking, pass_through, stopping):
    """`shortest_path` worked out from the cost to `goal` of every square on the map.

    A backward search floods the whole map from `goal`, and the path then takes, from `start`, the first step
    clockwise from north whose square is one step's cost nearer to `goal`. `shortest_path` must give the same path
    while it settles only the squares it needs.
    """
    terrain = Terrain(field)
    enemies, allies, halts = set(blocking), set(pass_through), set(stopping)
    if goal == start:
        return (start,)
    if goal in terrain.blocked or goal in enemies or goal in allies:
        return None
    remaining = {goal: 0}
    heap = [(0, goal)]
    while heap:
        cost, there = heapq.heappop(heap)
        if cost > remaining[there]:
            continue
        for step in CLOCKWISE:
            here = (there[0] - step[0], there[1] - step[1])
            if not terrain.standable(here) or (here != start and (here in halts or here in enemies)):
                continue
            if not terrain.step(here, step, ()):
                continue
            total = cost + cost_of(step)
            if total < remaining.get(here, total + 1):
                remaining[here] = total
                heapq.heappush(heap, (total, here))
    total = remaining.get(start)
    if total is None or (budget is not None and total > budget):
        return None
    path = [start]
    while path[-1] != goal:
        here = path[-1]
        for step in CLOCKWISE:
            there = (here[0] + step[0], here[1] + step[1])
            left = remaining.get(there)
            if left is not None and left + cost_of(step) == remaining[here] and terrain.step(here, step, enemies):
                path.append(there)
                break
    return tuple(path)


@st.composite
def wide_movement_case(draw):
    """A field of up to 12 squares a side, a start, a goal, a budget or none, and the three occupancies."""
    field, start = draw(fields_with_open_square(max_side=12))
    squares = all_squares(field)
    blocking = draw(st.lists(st.sampled_from(squares), unique=True, max_size=8))
    pass_through = [s for s in draw(st.lists(st.sampled_from(squares), unique=True, max_size=8)) if s not in blocking]
    stopping = draw(st.lists(st.sampled_from(squares), unique=True, max_size=8))
    budget = draw(st.one_of(st.none(), st.integers(0, 50)))
    goal = draw(st.sampled_from(squares))
    return field, start, goal, budget, blocking, pass_through, stopping


@pytest.mark.slow
@settings(max_examples=400, deadline=None)
@given(wide_movement_case())
def test_a_shortest_path_is_the_one_a_whole_map_flood_finds(case):
    field, start, goal, budget, blocking, pass_through, stopping = case
    occupancy = {"blocking": blocking, "pass_through": pass_through, "stopping": stopping}
    expected = flooded_shortest_path(field, start, goal, budget, blocking, pass_through, stopping)
    assert shortest_path(field, start, goal, budget=budget, **occupancy) == expected


@pytest.mark.slow
@settings(max_examples=400, deadline=None)
@given(wide_movement_case(), st.data())
def test_nearest_is_the_cheapest_of_the_reachable_goals(case, data):
    field, start, _, budget, blocking, pass_through, stopping = case
    goals = data.draw(st.lists(st.sampled_from(all_squares(field)), max_size=8))
    occupancy = {"blocking": blocking, "pass_through": pass_through, "stopping": stopping}
    costs = dict(reachable(field, start, budget=budget, **occupancy))
    found = {square: costs[square] for square in goals if square in costs}
    cheapest = min(found.values(), default=None)
    expected = tuple(
        (square, cost)
        for square, cost in sorted(found.items(), key=lambda item: (item[0][1], item[0][0]))
        if cost == cheapest
    )
    assert nearest(field, start, goals, budget=budget, **occupancy) == expected
    # The goals are a collection, so their order, their repeats, and their type don't change the answer.
    shuffled = data.draw(st.permutations(goals))
    assert nearest(field, start, frozenset(shuffled), budget=budget, **occupancy) == expected


SHAPES = st.sampled_from(["sphere", "cube", "square", "line", "cone", "cloud_rect", "cloud_circle"])


def dimensions_for(shape: str, size: int, extra: int) -> tuple[str, dict]:
    """A shape's name and dimensions, with every size growing as `size` and `extra` grow."""
    if shape == "sphere":
        return "sphere", {"radius_feet": size}
    if shape in ("cube", "square"):
        return shape, {"side_feet": size}
    if shape == "line":
        return "line", {"length_feet": size, "width_feet": extra}
    if shape == "cone":
        return "cone", {"length_feet": 3 * size, "end_width_feet": 2 * size, "mouth_width_feet": size // 5}
    if shape == "cloud_rect":
        return "cloud", {"length_feet": size, "width_feet": extra, "height_feet": 20}
    return "cloud", {"diameter_feet": size}


def documented_inside(name: str, dimensions: dict, offset: tuple[int, int], direction: tuple[int, int] | None):
    """Whether the documented rule covers a square's centre, or None when it's within rounding of an edge."""
    px, py = offset[0] * 5, offset[1] * 5
    if name == "sphere" or "diameter_feet" in dimensions:
        radius = dimensions["radius_feet"] if name == "sphere" else dimensions["diameter_feet"] / 2
        margin = radius - math.hypot(px, py)
        inside, margins = margin >= 0, [margin]
    elif name in ("cube", "square"):
        half = dimensions["side_feet"] / 2
        inside, margins = (-half <= px < half and -half <= py < half), []
    else:
        assert direction is not None
        length = max(5, dimensions["length_feet"])
        if name == "cone":
            end, mouth = dimensions["end_width_feet"], dimensions.get("mouth_width_feet", 0)
        else:
            end = mouth = dimensions["width_feet"]
        norm = math.hypot(*direction)
        ux, uy = direction[0] / norm, direction[1] / norm
        along, side = px * ux + py * uy, ux * py - uy * px
        own = mouth / 2 + (end - mouth) * along / (2 * length)
        half = max(2.5, own)
        inside = 0 <= along < length and -half <= side < half
        margins = [along, length - along, side + half, half - side, own - 2.5]
    if any(abs(margin) < 1e-6 for margin in margins):
        return None
    return inside


def edge_squares(field: Battlefield) -> list[tuple[int, int]]:
    """A field's corners and the middles of its edges."""
    (west, north), east, south = field.origin, field.origin[0] + field.width - 1, field.origin[1] + field.height - 1
    return [(x, y) for x in (west, (west + east) // 2, east) for y in (north, (north + south) // 2, south)]


@st.composite
def aims(draw, field: Battlefield, origin: tuple[int, int]) -> tuple[int, int]:
    """An aim that isn't `origin`: on the field, past an edge or a corner, far off the field, or anywhere at all."""
    start = draw(st.sampled_from([origin, *edge_squares(field)]))
    step = draw(st.sampled_from(CLOCKWISE))
    reach = draw(st.sampled_from([1, 2, 7, 10**12]))
    aim = draw(
        st.one_of(
            any_square(field),
            st.just((start[0] + step[0] * reach, start[1] + step[1] * reach)),
            st.tuples(st.integers(-(10**15), 10**15), st.integers(-(10**15), 10**15)),
            st.tuples(st.integers(-3, 3), st.integers(-3, 3)).map(lambda d: (origin[0] + d[0], origin[1] + d[1])),
        )
    )
    return aim if aim != origin else (origin[0] + step[0], origin[1] + step[1])


@SETTINGS
@given(st.data(), SHAPES, st.integers(1, 40), st.integers(1, 20))
def test_an_area_covers_what_the_documented_rule_and_sight_cover(data, shape, size, extra):
    field, origin = data.draw(fields_with_open_square(max_side=8))
    terrain = Terrain(field)
    name, dimensions = dimensions_for(shape, size, extra)
    needs_aim = name in ("line", "cone") or "length_feet" in dimensions
    aim = data.draw(aims(field, origin)) if needs_aim else None
    covered = set(area_squares(field, name, dimensions, origin, aim))
    direction = (aim[0] - origin[0], aim[1] - origin[1]) if aim else None
    for square in all_squares(field):
        offset = (square[0] - origin[0], square[1] - origin[1])
        rule = True if square == origin else documented_inside(name, dimensions, offset, direction)
        if rule is None:
            continue
        assert (square in covered) == (rule and terrain.sees(origin, square)), square


@SETTINGS
@given(st.data(), SHAPES, st.integers(1, 40), st.integers(0, 20), st.integers(1, 20))
def test_an_area_lies_on_the_map_and_never_shrinks_as_it_grows(data, shape, size, growth, extra):
    field, origin = data.draw(fields_with_open_square(max_side=8))
    name, small = dimensions_for(shape, size, extra)
    _, large = dimensions_for(shape, size + growth, extra + growth)
    needs_aim = name in ("line", "cone") or "length_feet" in small
    aim = data.draw(aims(field, origin)) if needs_aim else None
    covered = area_squares(field, name, small, origin, aim)
    assert origin in covered
    assert all(field.in_bounds(square) and square not in field.blocked for square in covered)
    assert set(covered) <= set(area_squares(field, name, large, origin, aim))


@SETTINGS
@given(st.data(), st.sampled_from(["line", "cone", "cloud_rect"]), st.integers(1, 40), st.integers(1, 20))
def test_an_aim_gives_only_a_direction(data, shape, size, extra):
    """Any aim but the origin works, on the field or off it, and an aim farther in the same direction changes nothing.

    An aim on the origin is the one aim refused, because it gives no direction.
    """
    field, origin = data.draw(fields_with_open_square(max_side=8))
    name, dimensions = dimensions_for(shape, size, extra)
    aim = data.draw(aims(field, origin))
    covered = area_squares(field, name, dimensions, origin, aim)
    assert origin in covered
    assert all(field.in_bounds(square) and square not in field.blocked for square in covered)
    farther = data.draw(st.sampled_from([2, 3, 10**9]))
    along = (origin[0] + (aim[0] - origin[0]) * farther, origin[1] + (aim[1] - origin[1]) * farther)
    assert area_squares(field, name, dimensions, origin, along) == covered
    with pytest.raises(ValueError, match="no direction"):
        area_squares(field, name, dimensions, origin, origin)


OPEN = Battlefield(width=41, height=41)


@settings(max_examples=300, deadline=None)
@given(SHAPES, st.integers(1, 60), st.integers(1, 30), st.integers(-12, 12), st.integers(-12, 12))
def test_every_covered_square_connects_to_the_origin_on_an_open_field(shape, size, extra, dx, dy):
    origin = (20, 20)
    name, dimensions = dimensions_for(shape, size, extra)
    if (dx, dy) == (0, 0):
        dx = 1
    covered = set(area_squares(OPEN, name, dimensions, origin, (origin[0] + dx, origin[1] + dy)))
    reached, frontier = {origin}, [origin]
    while frontier:
        here = frontier.pop()
        for step in CLOCKWISE:
            there = (here[0] + step[0], here[1] + step[1])
            if there in covered and there not in reached:
                reached.add(there)
                frontier.append(there)
    assert reached == covered


def moved_key(key: str, shift: tuple[int, int]) -> str:
    place, side = key.split(":")
    x, y = (int(part) for part in place.split(","))
    return f"{x + shift[0]},{y + shift[1]}:{side}"


def moved(square: tuple[int, int], shift: tuple[int, int]) -> tuple[int, int]:
    return (square[0] + shift[0], square[1] + shift[1])


@settings(max_examples=150, deadline=None)
@given(fields_with_open_square(max_side=6), st.tuples(st.integers(0, 30), st.integers(0, 30)), st.data())
def test_a_field_numbered_elsewhere_gives_the_same_answers_moved(case, shift, data):
    """Moving a field's origin moves every answer by the same amount and changes nothing else."""
    field, start = case
    ox, oy = field.origin
    exits = (f"{ox},{oy}:west",) if (ox, oy) not in field.blocked else ()
    field = field.model_copy(update={"exits": exits})
    other = Battlefield(
        width=field.width,
        height=field.height,
        origin=moved(field.origin, shift),
        blocked=tuple(moved(square, shift) for square in field.blocked),
        walls=tuple(moved_key(key, shift) for key in field.walls),
        exits=tuple(moved_key(key, shift) for key in field.exits),
    )
    assert Battlefield.model_validate_json(other.model_dump_json()) == other
    goal = data.draw(any_square(field))
    there = moved(start, shift)

    def moved_all(squares):
        return tuple(moved(square, shift) for square in squares)

    assert has_line_of_sight(other, there, moved(goal, shift)) == has_line_of_sight(field, start, goal)
    assert adjacent(other, there, moved(goal, shift)) == adjacent(field, start, goal)
    assert visible_squares(other, there) == moved_all(visible_squares(field, start))
    assert reachable(other, there) == tuple((moved(square, shift), cost) for square, cost in reachable(field, start))
    assert nearest(other, there, [moved(goal, shift)]) == tuple(
        (moved(square, shift), cost) for square, cost in nearest(field, start, [goal])
    )
    path = shortest_path(field, start, goal)
    other_path = shortest_path(other, there, moved(goal, shift))
    assert other_path == (None if path is None else moved_all(path))
    if path is not None:
        assert check_path(other, other_path) == check_path(field, path)
    assert exits_from(other, there) == tuple(moved_key(key, shift) for key in exits_from(field, start))
    if goal != start:
        assert facing_toward(there, moved(goal, shift)) is facing_toward(start, goal)
    for side in (Facing.NORTH, Facing.EAST, Facing.SOUTH, Facing.WEST):
        assert edge_key(there, side) == moved_key(edge_key(start, side), shift)
    assert area_squares(other, "sphere", {"radius_feet": 10}, there) == moved_all(
        area_squares(field, "sphere", {"radius_feet": 10}, start)
    )
    if goal != start:
        line = {"length_feet": 20, "width_feet": 5}
        assert area_squares(other, "line", line, there, moved(goal, shift)) == moved_all(
            area_squares(field, "line", line, start, goal)
        )

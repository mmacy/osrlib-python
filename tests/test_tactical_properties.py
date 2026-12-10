"""Property tests for the tactical grid kernel (hypothesis).

The fields are small, so a brute-force search can check the movement functions, and each test runs a capped number of
examples so the file runs in seconds.
"""

from hypothesis import given, settings
from hypothesis import strategies as st

from osrlib.core.tactical import (
    Battlefield,
    Facing,
    adjacent,
    area_squares,
    check_path,
    check_step,
    has_line_of_sight,
    reachable,
    shortest_path,
)

SETTINGS = settings(max_examples=200, deadline=None)


@st.composite
def fields(draw, max_side: int = 6) -> Battlefield:
    """A small battlefield with some blocked squares and some interior walls."""
    width = draw(st.integers(1, max_side))
    height = draw(st.integers(1, max_side))
    squares = [(x, y) for y in range(height) for x in range(width)]
    blocked = draw(st.lists(st.sampled_from(squares), unique=True, max_size=len(squares) // 3))
    interior = [f"{x},{y}:west" for y in range(height) for x in range(1, width)]
    interior += [f"{x},{y}:north" for y in range(1, height) for x in range(width)]
    walls = draw(st.lists(st.sampled_from(interior), unique=True, max_size=len(interior) // 3)) if interior else []
    return Battlefield(width=width, height=height, blocked=tuple(blocked), walls=tuple(walls))


@st.composite
def fields_with_open_square(draw, max_side: int = 6) -> tuple[Battlefield, tuple[int, int]]:
    field = draw(fields(max_side))
    free = [(x, y) for y in range(field.height) for x in range(field.width) if (x, y) not in field.blocked]
    if not free:
        field = field.model_copy(update={"blocked": ()})
        free = [(0, 0)]
    return field, draw(st.sampled_from(free))


def any_square(field: Battlefield):
    return st.tuples(st.integers(0, field.width - 1), st.integers(0, field.height - 1))


@st.composite
def movement_case(draw):
    """A field, a start, a budget, and the three occupancies, none of which is off the map."""
    field, start = draw(fields_with_open_square(max_side=5))
    squares = [(x, y) for y in range(field.height) for x in range(field.width)]
    blocking = draw(st.lists(st.sampled_from(squares), unique=True, max_size=4))
    pass_through = draw(st.lists(st.sampled_from([s for s in squares if s not in blocking] or [start]), max_size=4))
    pass_through = [s for s in pass_through if s not in blocking]
    stopping = draw(st.lists(st.sampled_from(squares), unique=True, max_size=4))
    budget = draw(st.integers(0, 14))
    return field, start, budget, blocking, pass_through, stopping


def brute_force(field, start, budget, blocking, pass_through, stopping) -> dict:
    """The cheapest cost to each square a move from `start` can end in, by relaxing every step until nothing changes."""
    best = {start: 0}
    changed = True
    while changed:
        changed = False
        for here, cost in list(best.items()):
            if here != start and here in stopping:
                continue
            for facing in Facing:
                if check_step(field, here, facing, blocking=blocking) is not None:
                    continue
                there = (here[0] + facing.vector[0], here[1] + facing.vector[1])
                total = cost + facing.step_cost
                if total <= budget and total < best.get(there, budget + 1):
                    best[there] = total
                    changed = True
    return {square: cost for square, cost in best.items() if square == start or square not in pass_through}


@SETTINGS
@given(st.data())
def test_line_of_sight_is_symmetric(data):
    field = data.draw(fields(max_side=8))
    a = data.draw(any_square(field))
    b = data.draw(any_square(field))
    assert has_line_of_sight(field, a, b) == has_line_of_sight(field, b, a)


@SETTINGS
@given(st.data())
def test_adjacent_squares_see_each_other(data):
    field = data.draw(fields())
    a = data.draw(any_square(field))
    b = data.draw(any_square(field))
    assert adjacent(field, a, b) == adjacent(field, b, a)
    if adjacent(field, a, b):
        assert has_line_of_sight(field, a, b)


@SETTINGS
@given(movement_case())
def test_reachable_is_exactly_the_squares_a_legal_path_within_budget_ends_in(case):
    field, start, budget, blocking, pass_through, stopping = case
    found = reachable(field, start, budget, blocking=blocking, pass_through=pass_through, stopping=stopping)
    assert all(cost <= budget for _, cost in found)
    assert dict(found) == brute_force(field, start, budget, blocking, pass_through, stopping)
    assert list(found) == sorted(found, key=lambda item: (item[1], item[0][1], item[0][0]))


@SETTINGS
@given(movement_case(), st.data())
def test_a_shortest_path_is_legal_and_no_legal_path_is_cheaper(case, data):
    field, start, budget, blocking, pass_through, stopping = case
    goal = data.draw(any_square(field))
    occupancy = {"blocking": blocking, "pass_through": pass_through, "stopping": stopping}
    path = shortest_path(field, start, goal, budget=budget, **occupancy)
    costs = brute_force(field, start, budget, blocking, pass_through, stopping)
    if path is None:
        assert goal not in costs
        return
    assert path[0] == start
    assert path[-1] == goal
    result = check_path(field, path, **occupancy)
    assert result.allowed
    assert result.cost == costs[goal] == dict(reachable(field, start, budget, **occupancy))[goal]


@SETTINGS
@given(movement_case())
def test_the_same_call_gives_the_same_result(case):
    field, start, budget, blocking, pass_through, stopping = case
    occupancy = {"blocking": blocking, "pass_through": pass_through, "stopping": stopping}
    assert reachable(field, start, budget, **occupancy) == reachable(field, start, budget, **occupancy)
    far = (field.width - 1, field.height - 1)
    assert shortest_path(field, start, far, **occupancy) == shortest_path(field, start, far, **occupancy)


SHAPES = st.sampled_from(["sphere", "cube", "square", "line", "cone", "cloud_rect", "cloud_circle"])


def dimensions_for(shape: str, size: int, extra: int) -> tuple[str, dict]:
    """A shape's name and dimensions, with every size growing as `size` grows."""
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


@SETTINGS
@given(st.data(), SHAPES, st.integers(1, 40), st.integers(0, 20), st.integers(1, 20))
def test_an_area_lies_on_the_map_and_never_shrinks_as_it_grows(data, shape, size, growth, extra):
    field, origin = data.draw(fields_with_open_square(max_side=8))
    aim = (
        data.draw(any_square(field).filter(lambda square: square != origin)) if field.width * field.height > 1 else None
    )
    name, small = dimensions_for(shape, size, extra)
    _, large = dimensions_for(shape, size + growth, extra + growth)
    if aim is None and name in ("line", "cone") or (aim is None and "length_feet" in small):
        return
    covered = area_squares(field, name, small, origin, aim)
    assert origin in covered
    assert all(field.in_bounds(square) and square not in field.blocked for square in covered)
    assert all(has_line_of_sight(field, origin, square) for square in covered)
    assert set(covered) <= set(area_squares(field, name, large, origin, aim))
    assert area_squares(field, name, small, origin, aim) == covered

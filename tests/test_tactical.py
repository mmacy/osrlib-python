"""Example tests for the tactical grid kernel, `osrlib.core.tactical`."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from osrlib.core.frozen import FrozenMap
from osrlib.core.tactical import (
    DIAGONAL_STEP_COST,
    MAX_BATTLEFIELD_SIDE,
    SQUARE_FEET,
    STRAIGHT_STEP_COST,
    AreaShape,
    Battlefield,
    Facing,
    MoveProblem,
    PathCheck,
    adjacent,
    area_squares,
    check_path,
    check_step,
    distance_feet,
    distance_points,
    edge_key,
    exits_from,
    facing_toward,
    has_line_of_sight,
    in_rear_arc,
    movement_points,
    nearest,
    reachable,
    shortest_path,
    sight_line,
    visible_squares,
)

DATA = Path(__file__).resolve().parent.parent / "src" / "osrlib" / "data"


def open_field(width: int = 9, height: int = 9) -> Battlefield:
    return Battlefield(width=width, height=height)


class TestFacing:
    def test_the_order_is_clockwise_from_north(self):
        assert [facing.value for facing in Facing] == [
            "north",
            "northeast",
            "east",
            "southeast",
            "south",
            "southwest",
            "west",
            "northwest",
        ]

    def test_vectors_opposites_and_neighbours(self):
        assert Facing.NORTH.vector == (0, -1)
        assert Facing.SOUTHWEST.vector == (-1, 1)
        for facing in Facing:
            dx, dy = facing.vector
            assert facing.opposite.vector == (-dx, -dy)
            assert facing.opposite.opposite is facing
            counter, clockwise = facing.neighbours
            assert counter.neighbours[1] is facing
            assert clockwise.neighbours[0] is facing
        assert Facing.NORTH.neighbours == (Facing.NORTHWEST, Facing.NORTHEAST)

    def test_step_costs(self):
        assert [facing.step_cost for facing in Facing] == [2, 3, 2, 3, 2, 3, 2, 3]
        assert [facing.is_diagonal for facing in Facing] == [False, True] * 4


class TestEdgeKey:
    def test_one_key_per_edge(self):
        assert edge_key((0, 0), Facing.EAST) == edge_key((1, 0), Facing.WEST) == "1,0:west"
        assert edge_key((2, 3), Facing.SOUTH) == edge_key((2, 4), Facing.NORTH) == "2,4:north"

    def test_accepts_a_list_and_a_string_side(self):
        assert edge_key([1, 1], "east") == "2,1:west"

    @pytest.mark.parametrize(
        ("square", "side"),
        [((0, 0), Facing.NORTHEAST), ((True, 0), Facing.EAST), ((0, 0, 0), Facing.EAST), ((0, 0), "up")],
    )
    def test_refuses_a_bad_argument(self, square, side):
        with pytest.raises(ValueError):
            edge_key(square, side)

    @pytest.mark.parametrize("side", [Facing.NORTH, Facing.EAST, Facing.SOUTH, Facing.WEST])
    def test_refuses_a_negative_square(self, side):
        with pytest.raises(ValueError, match="negative"):
            edge_key((-1, 0), side)
        with pytest.raises(ValueError, match="negative"):
            edge_key((0, -1), side)


class TestBattlefield:
    def test_round_trips_through_json(self):
        field = Battlefield(
            width=6, height=4, blocked=((2, 2), (4, 1)), walls=("3,0:west", "1,2:north"), exits=("6,1:west", "3,0:west")
        )
        assert Battlefield.model_validate_json(field.model_dump_json()) == field
        assert Battlefield.model_validate(json.loads(field.model_dump_json())) == field

    def test_changed_copies(self):
        field = Battlefield(width=4, height=4, walls=("2,1:west",))
        opened = field.without_wall("2,1:west")
        assert opened.walls == ()
        assert field.walls == ("2,1:west",)
        assert opened.with_wall("2,1:west") == field
        with pytest.raises(ValueError, match="isn't a wall"):
            field.without_wall("1,1:west")
        with pytest.raises(ValueError, match="already a wall"):
            field.with_wall("2,1:west")
        with pytest.raises(ValueError, match="boundary"):
            field.with_wall("0,1:west")

    def test_an_exit_on_a_wall_keeps_the_wall(self):
        field = Battlefield(width=4, height=4, walls=("2,1:west",), exits=("2,1:west",))
        with pytest.raises(ValueError, match="neither on the map's boundary"):
            field.without_wall("2,1:west")
        assert field.without_exit("2,1:west").without_wall("2,1:west") == Battlefield(width=4, height=4)

    def test_exits_added_and_taken_away(self):
        field = Battlefield(width=4, height=4, origin=(6, 2), walls=("8,3:west", "7,4:north"), blocked=((9, 2),))
        opened = field.with_exit("10,3:west").with_exit("8,3:west").with_exit("7,4:north")
        # The exits come out in the map's edge order, whatever order they were added in.
        assert opened.exits == ("8,3:west", "10,3:west", "7,4:north")
        assert opened.walls == field.walls
        assert field.exits == ()
        assert exits_from(opened, (7, 3)) == ("8,3:west", "7,4:north")
        assert check_step(opened, (7, 3), Facing.EAST) is MoveProblem.WALL
        back = opened.without_exit("8,3:west").without_exit("7,4:north").without_exit("10,3:west")
        assert back == field and back.model_dump_json() == field.model_dump_json()
        assert exits_from(back, (7, 3)) == ()
        with pytest.raises(ValueError, match="already an exit"):
            opened.with_exit("8,3:west")
        with pytest.raises(ValueError, match="isn't an exit"):
            field.without_exit("8,3:west")
        with pytest.raises(ValueError, match="neither on the map's boundary"):
            field.with_exit("8,4:west")
        with pytest.raises(ValueError, match="isn't an edge"):
            field.with_exit("11,3:west")
        with pytest.raises(ValueError, match="no square beside it"):
            Battlefield(width=1, height=2, blocked=((0, 0),)).with_exit("0,0:north")
        with pytest.raises(ValueError, match="edge key"):
            field.with_exit("8,3:east")

    def test_one_order_whatever_order_the_fields_come_in(self):
        field = Battlefield(
            width=6,
            height=4,
            blocked=((4, 1), (2, 2), (5, 0)),
            walls=("3,2:west", "1,2:north", "2,1:west", "2,1:north"),
        )
        assert field.blocked == ((5, 0), (4, 1), (2, 2))
        assert field.walls == ("2,1:north", "2,1:west", "1,2:north", "3,2:west")
        for key in field.walls:
            again = field.without_wall(key).with_wall(key)
            assert again == field
            assert again.model_dump_json() == field.model_dump_json()
        shuffled = Battlefield(width=6, height=4, blocked=field.blocked[::-1], walls=field.walls[::-1])
        assert shuffled == field

    def test_a_copy_never_reads_a_stale_parse_of_the_walls(self):
        field = Battlefield(width=3, height=1, walls=("1,0:west",))
        assert not has_line_of_sight(field, (0, 0), (2, 0))
        opened = field.without_wall("1,0:west")
        assert has_line_of_sight(opened, (0, 0), (2, 0))
        assert check_step(opened, (0, 0), Facing.EAST) is None
        closed = opened.with_wall("1,0:west")
        assert not has_line_of_sight(closed, (0, 0), (2, 0))
        assert has_line_of_sight(opened.model_copy(update={"blocked": ()}), (0, 0), (2, 0))
        assert not has_line_of_sight(field.model_copy(update={"walls": ("2,0:west",)}), (1, 0), (2, 0))
        assert has_line_of_sight(field.model_copy(update={"walls": ("2,0:west",)}), (0, 0), (1, 0))

    def test_the_parse_takes_no_part_in_equality_or_the_dump(self):
        import copy
        import pickle

        field = Battlefield(width=3, height=3, walls=("1,0:west",))
        fresh = Battlefield(width=3, height=3, walls=("1,0:west",))
        visible_squares(field, (0, 0))
        assert field == fresh
        assert hash(field) == hash(fresh)
        assert field.model_dump() == fresh.model_dump()
        for clone in (copy.deepcopy(field), pickle.loads(pickle.dumps(field)), field.model_copy()):
            assert clone == field
            assert visible_squares(clone, (0, 0)) == visible_squares(fresh, (0, 0))

    def test_model_copy_validates(self):
        with pytest.raises(ValidationError):
            open_field().model_copy(update={"blocked": ((99, 0),)})

    def test_in_bounds(self):
        field = open_field(3, 2)
        assert field.in_bounds((2, 1))
        assert not field.in_bounds((3, 1))
        assert not field.in_bounds((0, -1))

    @pytest.mark.parametrize(
        "document",
        [
            {"width": 0, "height": 3},
            {"width": 3, "height": MAX_BATTLEFIELD_SIDE + 1},
            {"width": True, "height": 3},
            {"width": 3, "height": 3, "blocked": [[3, 0]]},
            {"width": 3, "height": 3, "blocked": [[1, 1], [1, 1]]},
            {"width": 3, "height": 3, "blocked": [[True, 1]]},
            {"width": 3, "height": 3, "blocked": [["1", "1"]]},
            {"width": 3, "height": 3, "blocked": [[1.0, 2]]},
            {"width": 3, "height": 3, "blocked": [[1, 2, 0]]},
            {"width": 3, "height": 3, "walls": ["1,1:east"]},
            {"width": 3, "height": 3, "walls": ["01,1:west"]},
            {"width": 3, "height": 3, "walls": ["4,1:west"]},
            {"width": 3, "height": 3, "walls": ["1,3:west"]},
            {"width": 3, "height": 3, "walls": ["0,1:west"]},
            {"width": 3, "height": 3, "walls": ["1,3:north"]},
            {"width": 3, "height": 3, "walls": ["1,1:west", "1,1:west"]},
            {"width": 3, "height": 3, "exits": ["1,1:west"]},
            {"width": 3, "height": 3, "exits": ["3,0:west", "3,0:west"]},
            {"width": 3, "height": 3, "blocked": [[2, 0]], "exits": ["3,0:west"]},
            {"width": 3, "height": 3, "exits": [5]},
        ],
    )
    def test_refuses_a_bad_map(self, document):
        with pytest.raises(ValidationError):
            Battlefield.model_validate(document)

    def test_an_interior_exit_is_a_wall(self):
        field = Battlefield(width=3, height=3, walls=("1,1:west",), exits=("1,1:west",))
        assert exits_from(field, (1, 1)) == ("1,1:west",)
        assert exits_from(field, (0, 1)) == ("1,1:west",)
        assert check_step(field, (0, 1), Facing.EAST) is MoveProblem.WALL


class TestMovementCosts:
    """The square, the step metric, and the movement budget."""

    def test_constants(self):
        assert (SQUARE_FEET, STRAIGHT_STEP_COST, DIAGONAL_STEP_COST) == (5, 2, 3)

    @pytest.mark.parametrize(("rate", "points"), [(40, 16), (30, 12), (20, 8), (10, 4), (5, 2), (12, 4), (0, 0)])
    def test_points_are_twice_the_rate_over_five_rounded_down(self, rate, points):
        assert movement_points(rate) == points

    @pytest.mark.parametrize("rate", [1, 3, 4])
    def test_a_slow_creature_still_takes_one_straight_step(self, rate):
        assert movement_points(rate) == STRAIGHT_STEP_COST
        field = open_field(3, 3)
        assert dict(reachable(field, (1, 1), budget=movement_points(rate))) == {
            (1, 1): 0,
            (1, 0): 2,
            (2, 1): 2,
            (1, 2): 2,
            (0, 1): 2,
        }

    @pytest.mark.parametrize("rate", [-1, True, 2.5, "40"])
    def test_refuses_a_bad_rate(self, rate):
        with pytest.raises(ValueError):
            movement_points(rate)

    def test_forty_feet_is_eight_straight_steps(self):
        field = open_field(12, 1)
        assert dict(reachable(field, (0, 0), budget=movement_points(40)))[(8, 0)] == 16
        assert (9, 0) not in dict(reachable(field, (0, 0), budget=movement_points(40)))

    def test_path_costs(self):
        field = open_field()
        assert check_path(field, [(0, 0)]) == PathCheck(cost=0)
        assert check_path(field, [(0, 0), (1, 1), (2, 2), (3, 2)]) == PathCheck(cost=8)

    def test_distance_uses_the_same_costs(self):
        assert distance_points((0, 0), (0, 0)) == 0
        assert distance_points((0, 0), (3, 0)) == 6
        assert distance_points((0, 0), (3, 3)) == 9
        assert distance_points((5, 5), (1, 2)) == 3 * 3 + 2 * 1
        assert distance_points((-3, 0), (3, 0)) == 12

    def test_feet_are_two_and_a_half_a_point_rounded_down(self):
        assert distance_feet((0, 0), (1, 0)) == 5
        assert distance_feet((0, 0), (1, 1)) == 7
        assert distance_feet((0, 0), (2, 2)) == 15
        assert distance_feet((0, 0), (3, 3)) == 22
        assert distance_feet((0, 0), (12, 0)) == 60

    @pytest.mark.parametrize(("a", "b"), [((0, 0), (0,)), ((0, 0), "00"), ((0.5, 0), (1, 1)), ((False, 0), (1, 1))])
    def test_distance_refuses_a_bad_square(self, a, b):
        with pytest.raises(ValueError):
            distance_points(a, b)
        with pytest.raises(ValueError):
            distance_feet(a, b)


class TestDiagonalCorners:
    """A diagonal step needs both ways round the corner open."""

    def test_an_open_corner(self):
        assert check_step(open_field(3, 3), (0, 0), Facing.SOUTHEAST) is None

    @pytest.mark.parametrize("wall", ["1,0:west", "1,1:north", "0,1:north", "1,1:west"])
    def test_any_of_the_four_edges_cuts_the_corner(self, wall):
        field = Battlefield(width=3, height=3, walls=(wall,))
        assert check_step(field, (0, 0), Facing.SOUTHEAST) is MoveProblem.CUT_CORNER
        assert check_step(field, (1, 1), Facing.NORTHWEST) is MoveProblem.CUT_CORNER

    @pytest.mark.parametrize("pillar", [(1, 0), (0, 1)])
    def test_a_blocked_square_beside_the_step_cuts_the_corner(self, pillar):
        field = Battlefield(width=3, height=3, blocked=(pillar,))
        assert check_step(field, (0, 0), Facing.SOUTHEAST) is MoveProblem.CUT_CORNER

    def test_enemies_do_not_make_a_corner(self):
        assert check_step(open_field(3, 3), (0, 0), Facing.SOUTHEAST, blocking=[(1, 0), (0, 1)]) is None

    def test_the_other_problems(self):
        field = Battlefield(width=3, height=3, blocked=((2, 2),), walls=("1,0:west",))
        assert check_step(field, (0, 0), Facing.NORTH) is MoveProblem.OUT_OF_BOUNDS
        assert check_step(field, (1, 1), Facing.SOUTHEAST) is MoveProblem.BLOCKED
        assert check_step(field, (0, 0), Facing.EAST) is MoveProblem.WALL
        assert check_step(field, (0, 0), Facing.SOUTH, blocking=[(0, 1)]) is MoveProblem.OCCUPIED

    def test_check_step_refusals(self):
        field = Battlefield(width=3, height=3, blocked=((2, 2),))
        with pytest.raises(ValueError, match="off the"):
            check_step(field, (3, 0), Facing.EAST)
        with pytest.raises(ValueError, match="blocked"):
            check_step(field, (2, 2), Facing.EAST)
        with pytest.raises(ValueError, match="Facing"):
            check_step(field, (0, 0), "up")
        with pytest.raises(ValueError, match="blocking"):
            check_step(field, (0, 0), Facing.EAST, blocking=[(9, 9)])
        with pytest.raises(ValueError, match="collection"):
            check_step(field, (0, 0), Facing.EAST, blocking="1,1")
        with pytest.raises(ValueError, match="Battlefield"):
            check_step({"width": 3, "height": 3}, (0, 0), Facing.EAST)


class TestPaths:
    def test_each_problem_and_where_it_is(self):
        field = Battlefield(width=5, height=3, blocked=((4, 0),), walls=("2,1:west",))
        assert check_path(field, [(0, 0), (2, 0)]) == PathCheck(cost=0, problem=MoveProblem.NOT_A_STEP, step=1)
        assert check_path(field, [(0, 0), (1, 0), (1, 0)]).problem is MoveProblem.NOT_A_STEP
        assert check_path(field, [(0, 1), (1, 1), (2, 1)]) == PathCheck(cost=2, problem=MoveProblem.WALL, step=2)
        assert check_path(field, [(3, 0), (4, 0)]).problem is MoveProblem.BLOCKED
        assert check_path(field, [(0, 0), (0, -1)]).problem is MoveProblem.OUT_OF_BOUNDS
        assert check_path(field, [(1, 0), (2, 1)]).problem is MoveProblem.CUT_CORNER
        assert check_path(field, [(0, 0), (1, 0)], blocking=[(1, 0)]).problem is MoveProblem.OCCUPIED
        stopped = check_path(field, [(0, 0), (1, 0), (2, 0)], stopping=[(1, 0)])
        assert stopped == PathCheck(cost=2, problem=MoveProblem.STOPPED, step=2)
        ends_on_ally = check_path(field, [(0, 0), (1, 0)], pass_through=[(1, 0)])
        assert ends_on_ally == PathCheck(cost=2, problem=MoveProblem.CANNOT_STOP, step=1)
        assert not ends_on_ally.allowed

    def test_the_start_counts_as_none_of_the_occupancies(self):
        field = open_field(3, 1)
        path = [(0, 0), (1, 0)]
        assert check_path(field, path, blocking=[(0, 0)], stopping=[(0, 0)]).allowed
        assert check_path(field, [(0, 0)], pass_through=[(0, 0)]).allowed

    def test_crossing_an_ally_and_ending_on_a_stopping_square(self):
        field = open_field(4, 1)
        result = check_path(field, [(0, 0), (1, 0), (2, 0)], pass_through=[(1, 0)], stopping=[(2, 0)])
        assert result == PathCheck(cost=4)

    @pytest.mark.parametrize("path", [[], "ab", [(9, 9)], [(0, 0), (0.5, 1)], 7])
    def test_refuses_a_bad_path(self, path):
        with pytest.raises(ValueError):
            check_path(open_field(3, 3), path)

    def test_refuses_a_square_in_both_blocking_and_pass_through(self):
        with pytest.raises(ValueError, match="both"):
            check_path(open_field(3, 3), [(0, 0)], blocking=[(1, 1)], pass_through=[(1, 1)])


class TestReachable:
    def test_order_is_cost_then_y_then_x(self):
        result = reachable(open_field(3, 3), (1, 1), budget=3)
        assert result == (
            ((1, 1), 0),
            ((1, 0), 2),
            ((0, 1), 2),
            ((2, 1), 2),
            ((1, 2), 2),
            ((0, 0), 3),
            ((2, 0), 3),
            ((0, 2), 3),
            ((2, 2), 3),
        )

    def test_allies_are_crossed_but_not_ended_in(self):
        field = open_field(4, 1)
        assert reachable(field, (0, 0), budget=6, pass_through=[(1, 0)]) == (((0, 0), 0), ((2, 0), 4), ((3, 0), 6))

    def test_a_stopping_square_ends_the_move(self):
        field = open_field(4, 1)
        assert reachable(field, (0, 0), budget=6, stopping=[(1, 0)]) == (((0, 0), 0), ((1, 0), 2))

    def test_the_start_is_left_even_when_it_is_a_stopping_square(self):
        field = open_field(3, 1)
        assert dict(reachable(field, (1, 0), budget=2, stopping=[(1, 0), (0, 0)])) == {(1, 0): 0, (0, 0): 2, (2, 0): 2}

    def test_walls_and_enemies(self):
        field = Battlefield(width=3, height=2, walls=("1,0:west", "1,1:west"))
        assert dict(reachable(field, (0, 0), budget=20)) == {(0, 0): 0, (0, 1): 2}
        field = open_field(3, 1)
        assert dict(reachable(field, (0, 0), budget=20, blocking=[(1, 0)])) == {(0, 0): 0}

    @pytest.mark.parametrize("budget", [-1, True, 1.0, "4"])
    def test_refuses_a_bad_budget(self, budget):
        with pytest.raises(ValueError, match="budget"):
            reachable(open_field(), (0, 0), budget=budget)

    def test_refuses_a_bad_start(self):
        field = Battlefield(width=3, height=3, blocked=((1, 1),))
        with pytest.raises(ValueError):
            reachable(field, (1, 1), budget=4)
        with pytest.raises(ValueError):
            reachable(field, (3, 1), budget=4)


class TestShortestPath:
    def test_ties_break_clockwise_from_north(self):
        assert shortest_path(open_field(3, 3), (0, 0), (1, 2)) == ((0, 0), (1, 1), (1, 2))
        assert shortest_path(open_field(3, 3), (2, 2), (0, 0)) == ((2, 2), (1, 1), (0, 0))
        field = Battlefield(width=4, height=3, blocked=((1, 1),))
        assert shortest_path(field, (0, 1), (2, 1)) == ((0, 1), (0, 0), (1, 0), (2, 0), (2, 1))

    def test_the_goal_and_the_budget(self):
        field = open_field(5, 1)
        assert shortest_path(field, (0, 0), (0, 0)) == ((0, 0),)
        assert shortest_path(field, (0, 0), (2, 0), budget=4) == ((0, 0), (1, 0), (2, 0))
        assert shortest_path(field, (0, 0), (2, 0), budget=3) is None
        assert shortest_path(field, (0, 0), (2, 0), blocking=[(2, 0)]) is None
        assert shortest_path(field, (0, 0), (2, 0), pass_through=[(2, 0)]) is None
        assert shortest_path(field, (0, 0), (2, 0), stopping=[(1, 0)]) is None
        assert shortest_path(field, (0, 0), (2, 0), stopping=[(2, 0)]) == ((0, 0), (1, 0), (2, 0))
        assert shortest_path(field, (0, 0), (3, 0), pass_through=[(1, 0), (2, 0)]) == ((0, 0), (1, 0), (2, 0), (3, 0))
        blocked = Battlefield(width=3, height=1, blocked=((2, 0),))
        assert shortest_path(blocked, (0, 0), (2, 0)) is None

    def test_refusals(self):
        field = open_field(3, 3)
        with pytest.raises(ValueError, match="goal"):
            shortest_path(field, (0, 0), (3, 3))
        with pytest.raises(ValueError, match="budget"):
            shortest_path(field, (0, 0), (2, 2), budget=-2)
        with pytest.raises(ValueError, match="start"):
            shortest_path(field, (-1, 0), (2, 2))


class TestNearest:
    def test_the_cheapest_goals_ordered_by_y_then_x(self):
        field = open_field(5, 5)
        assert nearest(field, (2, 2), [(4, 4), (2, 0), (0, 2), (4, 2)]) == (((2, 0), 4), ((0, 2), 4), ((4, 2), 4))
        assert nearest(field, (2, 2), [(4, 4), (2, 2)]) == (((2, 2), 0),)
        assert nearest(field, (2, 2), []) == ()

    def test_a_wall_makes_a_nearer_square_dearer(self):
        field = Battlefield(width=5, height=4, walls=("2,0:west", "2,1:west", "2,2:west"))
        assert nearest(field, (0, 0), [(2, 0), (4, 3)]) == (((4, 3), 13),)
        assert nearest(field, (0, 0), [(2, 0), (4, 3)], budget=12) == ()

    def test_the_rules_of_reachable(self):
        field = open_field(4, 1)
        assert nearest(field, (0, 0), [(1, 0), (3, 0)], pass_through=[(1, 0)]) == (((3, 0), 6),)
        assert nearest(field, (0, 0), [(3, 0)], stopping=[(1, 0)]) == ()
        assert nearest(field, (0, 0), [(1, 0)], stopping=[(1, 0)]) == (((1, 0), 2),)
        assert nearest(field, (0, 0), [(2, 0)], blocking=[(1, 0)]) == ()
        assert nearest(field, (0, 0), [(0, 0)], pass_through=[(0, 0)]) == (((0, 0), 0),)
        blocked = Battlefield(width=3, height=1, blocked=((2, 0),))
        assert nearest(blocked, (0, 0), [(2, 0)]) == ()

    def test_any_collection_of_goals(self):
        field = open_field(3, 3)
        expected = (((1, 0), 2), ((0, 1), 2))
        for goals in (
            [(0, 1), (1, 0)],
            ((1, 0), (0, 1)),
            {(0, 1), (1, 0)},
            frozenset({(1, 0), (0, 1)}),
            [[1, 0], [0, 1]],
        ):
            assert nearest(field, (0, 0), goals) == expected

    @pytest.mark.parametrize("goals", ["ab", {(1, 0): 1}, 7, [(3, 0)], [(-1, 0)], [(0.5, 1)], [(1, 0, 0)]])
    def test_refuses_bad_goals(self, goals):
        with pytest.raises(ValueError, match="goals"):
            nearest(open_field(3, 3), (0, 0), goals)

    def test_refusals(self):
        field = Battlefield(width=3, height=3, blocked=((1, 1),))
        with pytest.raises(ValueError, match="start"):
            nearest(field, (1, 1), [(0, 0)])
        with pytest.raises(ValueError, match="budget"):
            nearest(field, (0, 0), [(2, 2)], budget=-1)
        with pytest.raises(ValueError, match="both"):
            nearest(field, (0, 0), [(2, 2)], blocking=[(2, 0)], pass_through=[(2, 0)])
        with pytest.raises(ValueError, match="stopping"):
            nearest(field, (0, 0), [(2, 2)], stopping=[(3, 0)])
        with pytest.raises(ValueError, match="Battlefield"):
            nearest("field", (0, 0), [(2, 2)])


class TestAdjacency:
    """Melee adjacency: the eight neighbours, unless a wall or a cut corner is between."""

    def test_the_eight_neighbours(self):
        field = open_field(3, 3)
        neighbours = [(x, y) for y in range(3) for x in range(3) if adjacent(field, (1, 1), (x, y))]
        assert neighbours == [(0, 0), (1, 0), (2, 0), (0, 1), (2, 1), (0, 2), (1, 2), (2, 2)]
        assert not adjacent(open_field(), (0, 0), (2, 0))

    def test_a_wall_or_a_cut_corner_breaks_adjacency(self):
        field = Battlefield(width=3, height=3, walls=("1,1:west",))
        assert not adjacent(field, (1, 1), (0, 1))
        assert not adjacent(field, (1, 1), (0, 0))
        assert not adjacent(field, (1, 1), (0, 2))
        assert adjacent(field, (1, 1), (2, 2))
        pillar = Battlefield(width=3, height=3, blocked=((1, 0),))
        assert not adjacent(pillar, (0, 0), (1, 1))
        assert not adjacent(pillar, (1, 0), (1, 1))

    def test_a_square_is_not_next_to_itself(self):
        assert not adjacent(open_field(), (1, 1), (1, 1))

    def test_refuses_a_square_off_the_map(self):
        with pytest.raises(ValueError):
            adjacent(open_field(3, 3), (0, 0), (-1, 0))

    def test_five_feet_and_seven(self):
        field = open_field(3, 3)
        assert adjacent(field, (0, 0), (1, 1))
        assert distance_feet((0, 0), (1, 1)) == 7


class TestLineOfSight:
    """Line of sight between square centres, exact, with the strict corner rule."""

    def test_an_open_room(self):
        field = open_field(6, 6)
        assert has_line_of_sight(field, (0, 0), (5, 3))
        assert has_line_of_sight(field, (2, 2), (2, 2))

    def test_walls_and_pillars_block(self):
        field = Battlefield(width=6, height=3, blocked=((2, 1),), walls=("4,0:west",))
        assert not has_line_of_sight(field, (0, 1), (5, 1))
        assert not has_line_of_sight(field, (0, 0), (5, 0))
        assert has_line_of_sight(field, (0, 2), (5, 2))

    def test_blocked_squares_neither_see_nor_are_seen(self):
        field = Battlefield(width=3, height=3, blocked=((1, 1),))
        assert not has_line_of_sight(field, (1, 1), (1, 1))
        assert not has_line_of_sight(field, (0, 1), (1, 1))

    def test_a_line_through_a_corner_needs_both_ways_open(self):
        # The line from (0, 0) to (2, 2) passes exactly through the corner where (0, 0), (1, 0), (0, 1), and (1, 1)
        # meet, and through the corner where (1, 1), (2, 1), (1, 2), and (2, 2) meet.
        assert has_line_of_sight(open_field(3, 3), (0, 0), (2, 2))
        for pillar in [(1, 0), (0, 1), (2, 1), (1, 2)]:
            assert not has_line_of_sight(Battlefield(width=3, height=3, blocked=(pillar,)), (0, 0), (2, 2))
        for wall in ["1,0:west", "1,1:north", "0,1:north", "1,1:west", "2,1:west", "2,2:north"]:
            assert not has_line_of_sight(Battlefield(width=3, height=3, walls=(wall,)), (0, 0), (2, 2))
        # A wall that doesn't touch a corner the line passes through doesn't block it.
        assert has_line_of_sight(Battlefield(width=3, height=3, walls=("2,0:west",)), (0, 0), (2, 2))

    def test_a_line_that_crosses_a_side_between_corners(self):
        # From (0, 0) to (2, 1), the line crosses into (1, 0) and then (1, 1) through sides, not corners.
        field = Battlefield(width=3, height=2, blocked=((0, 1),))
        assert has_line_of_sight(field, (0, 0), (2, 1))
        field = Battlefield(width=3, height=2, walls=("1,1:north",))
        assert not has_line_of_sight(field, (0, 0), (2, 1))

    def test_symmetric_on_an_example(self):
        field = Battlefield(width=7, height=5, blocked=((3, 2),), walls=("5,1:west", "2,3:north"))
        for a in [(0, 0), (1, 4), (6, 0), (6, 4)]:
            for b in [(x, y) for y in range(5) for x in range(7)]:
                assert has_line_of_sight(field, a, b) == has_line_of_sight(field, b, a)

    def test_refuses_a_square_off_the_map(self):
        with pytest.raises(ValueError):
            has_line_of_sight(open_field(3, 3), (0, 0), (0, 3))


class TestSightLine:
    """The squares a line of sight crosses, which `has_line_of_sight` judges by the same walk."""

    def test_the_squares_in_order_with_both_ends(self):
        field = open_field(6, 4)
        assert sight_line(field, (0, 0), (4, 0)) == ((0, 0), (1, 0), (2, 0), (3, 0), (4, 0))
        assert sight_line(field, (1, 3), (1, 1)) == ((1, 3), (1, 2), (1, 1))
        # From (0, 0) to (4, 1) the line crosses the side between (2, 0) and (2, 1) at its middle.
        assert sight_line(field, (0, 0), (4, 1)) == ((0, 0), (1, 0), (2, 0), (2, 1), (3, 1), (4, 1))
        assert sight_line(field, (4, 1), (0, 0)) == ((4, 1), (3, 1), (2, 1), (2, 0), (1, 0), (0, 0))

    def test_a_square_s_line_to_itself_is_the_square(self):
        assert sight_line(open_field(3, 3), (1, 2), (1, 2)) == ((1, 2),)

    def test_a_line_through_a_corner_steps_diagonally(self):
        # The line from (0, 0) to (2, 2) passes exactly through two corners, and (1, 0), (0, 1), (2, 1), and (1, 2)
        # aren't on it, though each has to be open for the line to pass.
        assert sight_line(open_field(3, 3), (0, 0), (2, 2)) == ((0, 0), (1, 1), (2, 2))
        for pillar in [(1, 0), (0, 1), (2, 1), (1, 2)]:
            assert sight_line(Battlefield(width=3, height=3, blocked=(pillar,)), (0, 0), (2, 2)) is None

    def test_none_when_a_wall_or_a_blocked_square_stops_the_line(self):
        field = Battlefield(width=6, height=3, blocked=((2, 1),), walls=("4,0:west",))
        assert sight_line(field, (0, 1), (5, 1)) is None
        assert sight_line(field, (0, 0), (5, 0)) is None
        assert sight_line(field, (0, 2), (5, 2)) == tuple((x, 2) for x in range(6))

    def test_none_from_or_to_a_blocked_square(self):
        field = Battlefield(width=3, height=3, blocked=((1, 1),))
        assert sight_line(field, (1, 1), (1, 1)) is None
        assert sight_line(field, (0, 1), (1, 1)) is None
        assert sight_line(field, (1, 1), (0, 1)) is None

    def test_a_line_exists_exactly_when_the_squares_see_each_other(self):
        field = Battlefield(width=7, height=5, blocked=((3, 2),), walls=("5,1:west", "2,3:north"))
        squares = [(x, y) for y in range(5) for x in range(7)]
        for a in [(0, 0), (1, 4), (6, 0), (6, 4), (3, 2)]:
            for b in squares:
                line = sight_line(field, a, b)
                assert (line is not None) == has_line_of_sight(field, a, b)
                if line is not None:
                    assert (line[0], line[-1]) == (a, b)
                    assert sight_line(field, b, a) == line[::-1]

    def test_the_squares_are_on_the_map_s_own_numbering(self):
        field = Battlefield(width=4, height=2, origin=(10, 20))
        assert sight_line(field, (10, 20), (13, 20)) == ((10, 20), (11, 20), (12, 20), (13, 20))

    def test_refusals(self):
        field = open_field(3, 3)
        with pytest.raises(ValueError, match="off the"):
            sight_line(field, (0, 0), (0, 3))
        with pytest.raises(ValueError, match="off the"):
            sight_line(field, (-1, 0), (0, 0))
        with pytest.raises(ValueError, match="Battlefield"):
            sight_line(None, (0, 0), (1, 1))
        with pytest.raises(ValueError):
            sight_line(field, "0,0", (1, 1))
        with pytest.raises(ValueError):
            sight_line(field, (0, 0), (1.5, 1))


class TestVisibleSquares:
    def test_every_square_the_origin_sees_in_order(self):
        field = Battlefield(width=5, height=4, blocked=((2, 1),), walls=("3,3:west",))
        seen = visible_squares(field, (0, 1))
        assert seen == tuple((x, y) for y in range(4) for x in range(5) if has_line_of_sight(field, (0, 1), (x, y)))
        assert (0, 1) in seen
        assert (3, 1) not in seen

    def test_a_blocked_square_sees_nothing(self):
        assert visible_squares(Battlefield(width=2, height=1, blocked=((0, 0),)), (0, 0)) == ()

    def test_refusals(self):
        with pytest.raises(ValueError, match="off the"):
            visible_squares(open_field(3, 3), (3, 0))
        with pytest.raises(ValueError, match="Battlefield"):
            visible_squares(None, (0, 0))


class TestFacingToward:
    @pytest.mark.parametrize(
        ("b", "facing"),
        [
            ((0, -1), Facing.NORTH),
            ((1, -1), Facing.NORTHEAST),
            ((1, 0), Facing.EAST),
            ((1, 1), Facing.SOUTHEAST),
            ((0, 1), Facing.SOUTH),
            ((-1, 1), Facing.SOUTHWEST),
            ((-1, 0), Facing.WEST),
            ((-1, -1), Facing.NORTHWEST),
            ((3, 1), Facing.EAST),
            ((2, 1), Facing.SOUTHEAST),
            ((5, 2), Facing.EAST),
            ((12, 5), Facing.SOUTHEAST),
            ((-1, -5), Facing.NORTH),
        ],
    )
    def test_sectors_of_45_degrees(self, b, facing):
        assert facing_toward((0, 0), b) is facing

    def test_refuses_the_same_square(self):
        with pytest.raises(ValueError, match="same square"):
            facing_toward((1, 1), (1, 1))


class TestRearArc:
    """The rear arc: the three directions behind the defender's facing."""

    def test_the_three_squares_behind(self):
        for facing in Facing:
            behind = [
                (x, y)
                for y in range(-1, 2)
                for x in range(-1, 2)
                if (x, y) != (0, 0) and in_rear_arc((0, 0), facing, (x, y))
            ]
            dx, dy = facing.vector
            expected = {facing.opposite.vector, *(neighbour.vector for neighbour in facing.opposite.neighbours)}
            assert set(behind) == expected
            assert len(behind) == 3
            assert (dx, dy) not in behind

    def test_farther_away(self):
        assert in_rear_arc((0, 0), Facing.NORTH, (2, 5))
        assert in_rear_arc((0, 0), Facing.NORTH, (5, 3))
        assert not in_rear_arc((0, 0), Facing.NORTH, (5, 2))
        assert not in_rear_arc((0, 0), Facing.EAST, (5, 2))

    def test_refusals(self):
        with pytest.raises(ValueError):
            in_rear_arc((0, 0), Facing.NORTH, (0, 0))
        with pytest.raises(ValueError):
            in_rear_arc((0, 0), "behind", (0, 1))


class TestAreaShapes:
    """The geometry of each area shape on the grid."""

    def test_a_cone_is_never_narrower_than_one_square(self):
        field = open_field(80, 80)
        cone = area_squares(field, "cone", {"length_feet": 50, "end_width_feet": 10}, (40, 40), aim=(28, 31))
        assert (39, 39) in cone
        assert (38, 38) in cone
        strip = area_squares(field, "line", {"length_feet": 50, "width_feet": 5}, (40, 40), aim=(28, 31))
        assert set(strip) <= set(cone)

    def test_a_narrow_line_is_one_square_wide(self):
        field = open_field(20, 5)
        assert area_squares(field, "line", {"length_feet": 20, "width_feet": 1}, (0, 2), aim=(1, 2)) == tuple(
            (x, 2) for x in range(4)
        )

    def test_a_sphere_covers_centres_within_the_radius(self):
        field = open_field(15, 15)
        assert len(area_squares(field, "sphere", {"radius_feet": 10}, (7, 7))) == 13
        assert len(area_squares(field, "sphere", {"radius_feet": 20}, (7, 7))) == 49
        assert len(area_squares(field, "sphere", {"radius_feet": 30}, (7, 7))) == 113
        assert area_squares(field, "sphere", {"radius_feet": 5}, (7, 7)) == ((7, 6), (6, 7), (7, 7), (8, 7), (7, 8))

    def test_a_cube_or_square_is_side_over_five_squares_a_side(self):
        field = open_field(20, 20)
        assert area_squares(field, "cube", {"side_feet": 10}, (5, 5)) == ((4, 4), (5, 4), (4, 5), (5, 5))
        assert area_squares(field, "square", {"side_feet": 10}, (5, 5)) == ((4, 4), (5, 4), (4, 5), (5, 5))
        twenty = area_squares(field, "cube", {"side_feet": 20}, (10, 10))
        assert len(twenty) == 16
        assert {x for x, _ in twenty} == {8, 9, 10, 11}
        assert len(area_squares(field, "cube", {"side_feet": 15}, (10, 10))) == 9

    def test_a_sixty_foot_cube_is_twelve_squares_a_side(self):
        covered = area_squares(open_field(30, 30), "cube", {"side_feet": 60}, (15, 15))
        assert len(covered) == 144
        assert {x for x, _ in covered} == set(range(9, 21))

    def test_a_line_runs_its_length_from_the_origin(self):
        field = open_field(20, 5)
        bolt = area_squares(field, "line", {"length_feet": 60, "width_feet": 5}, (2, 2), aim=(3, 2))
        assert bolt == tuple((x, 2) for x in range(2, 14))
        diagonal = area_squares(field, "line", {"length_feet": 20, "width_feet": 5}, (0, 0), aim=(1, 1))
        assert diagonal == ((0, 0), (1, 1), (2, 2))

    def test_a_line_at_an_angle_has_no_gaps(self):
        field = open_field(20, 10)
        bolt = area_squares(field, "line", {"length_feet": 60, "width_feet": 5}, (0, 0), aim=(2, 1))
        columns = sorted({x for x, _ in bolt})
        assert columns == list(range(columns[-1] + 1))

    def test_a_ten_foot_strip_is_two_squares_wide_on_its_left(self):
        field = open_field(20, 5)
        cloud = area_squares(field, "cloud", {"length_feet": 20, "width_feet": 10}, (0, 2), aim=(5, 2))
        # Looking east, the left is north.
        assert cloud == ((0, 1), (1, 1), (2, 1), (3, 1), (0, 2), (1, 2), (2, 2), (3, 2))
        west = area_squares(field, "cloud", {"length_feet": 20, "width_feet": 10}, (5, 2), aim=(0, 2))
        assert west == ((2, 2), (3, 2), (4, 2), (5, 2), (2, 3), (3, 3), (4, 3), (5, 3))

    def test_a_cloud_ignores_its_height(self):
        field = open_field(20, 20)
        flat = area_squares(field, "cloud", {"length_feet": 50, "width_feet": 40}, (0, 10), aim=(5, 10))
        tall = area_squares(
            field, "cloud", {"length_feet": 50, "width_feet": 40, "height_feet": 20}, (0, 10), aim=(5, 10)
        )
        assert flat == tall
        assert len(flat) == 10 * 8

    def test_a_cloud_with_a_diameter_is_a_circle(self):
        field = open_field(15, 15)
        cloud = area_squares(field, "cloud", {"diameter_feet": 20}, (7, 7))
        assert cloud == area_squares(field, "sphere", {"radius_feet": 10}, (7, 7))

    def test_a_cone_widens_from_its_mouth(self):
        field = open_field(25, 15)
        breath = {"length_feet": 90, "end_width_feet": 30, "mouth_width_feet": 2}
        cone = area_squares(field, "cone", breath, (0, 7), aim=(1, 7))
        assert max(x for x, _ in cone) == 17
        by_column = {x: sorted(y for cx, y in cone if cx == x) for x in range(18)}
        assert by_column[0] == [7]
        assert by_column[1] == [7]
        assert len(by_column[17]) == 5
        widths = [len(by_column[x]) for x in range(18)]
        assert widths == sorted(widths)

    def test_a_cone_with_only_a_width_has_it_at_the_far_end(self):
        field = open_field(20, 15)
        with_width = area_squares(field, "cone", {"length_feet": 60, "width_feet": 30}, (0, 7), aim=(4, 7))
        with_end = area_squares(field, "cone", {"length_feet": 60, "end_width_feet": 30}, (0, 7), aim=(4, 7))
        assert with_width == with_end
        assert (0, 7) in with_width

    def test_a_cone_aims_at_any_square(self):
        field = open_field(20, 20)
        cone = area_squares(field, "cone", {"length_feet": 60, "end_width_feet": 30}, (0, 0), aim=(5, 2))
        assert (0, 0) in cone
        assert all(x >= 0 and y >= 0 for x, y in cone)
        assert len(cone) > 20

    def test_the_origin_is_always_covered(self):
        field = open_field(5, 5)
        for shape, dimensions in [
            ("cube", {"side_feet": 5}),
            ("cone", {"length_feet": 5, "end_width_feet": 1}),
            ("line", {"length_feet": 1, "width_feet": 1}),
        ]:
            assert (2, 2) in area_squares(field, shape, dimensions, (2, 2), aim=(3, 3))

    def test_the_breath_params_mapping_is_read_as_it_is(self):
        field = open_field(20, 20)
        params = FrozenMap({"damage": "current_hp", "length_feet": 50, "end_width_feet": 10, "shape": "cone"})
        assert area_squares(field, AreaShape.CONE, params, (0, 10), aim=(1, 10))
        assert area_squares(field, "sphere", {"radius_feet": 20.0}, (10, 10)) == area_squares(
            field, "sphere", {"radius_feet": 20}, (10, 10)
        )

    def test_order_is_y_then_x(self):
        covered = area_squares(open_field(9, 9), "sphere", {"radius_feet": 15}, (4, 4))
        assert list(covered) == sorted(covered, key=lambda square: (square[1], square[0]))

    @pytest.mark.parametrize(
        ("shape", "dimensions", "aim", "match"),
        [
            ("blob", {"radius_feet": 10}, None, "shape"),
            ("sphere", [("radius_feet", 10)], None, "mapping"),
            ("sphere", {}, None, "radius_feet"),
            ("sphere", {"radius_feet": 0}, None, "1 or more"),
            ("sphere", {"radius_feet": True}, None, "whole number"),
            ("sphere", {"radius_feet": "ten"}, None, "whole number"),
            ("sphere", {"radius_feet": "20"}, None, "whole number"),
            ("sphere", {"radius_feet": 7.5}, None, "whole number"),
            ("cone", {"length_feet": 60, "end_width_feet": 30, "mouth_width_feet": 2.9}, (5, 5), "whole number"),
            ("cube", {"radius_feet": 10}, None, "side_feet"),
            ("line", {"length_feet": 60}, (5, 5), "width_feet"),
            ("line", {"length_feet": 60, "width_feet": 5}, None, "aim"),
            ("line", {"length_feet": 60, "width_feet": 5}, (2, 2), "no direction"),
            ("line", {"length_feet": 60, "width_feet": 5}, (9, 2.0), "pair of whole numbers"),
            ("cone", {"length_feet": 60}, (5, 5), "end_width_feet"),
            ("cone", {"length_feet": 60, "end_width_feet": 30, "width_feet": 30}, (5, 5), "not both"),
            ("cone", {"length_feet": 60, "end_width_feet": 30, "mouth_width_feet": -1}, (5, 5), "0 or more"),
            ("cloud", {"length_feet": 60}, (5, 5), "width_feet"),
            ("cloud", {"diameter_feet": 20, "length_feet": 60}, (5, 5), "not both"),
            ("cloud", {"width_feet": 20}, (5, 5), "length_feet"),
        ],
    )
    def test_refusals(self, shape, dimensions, aim, match):
        with pytest.raises(ValueError, match=match):
            area_squares(open_field(9, 9), shape, dimensions, (2, 2), aim=aim)

    def test_refuses_a_blocked_or_missing_origin(self):
        field = Battlefield(width=5, height=5, blocked=((2, 2),))
        with pytest.raises(ValueError, match="blocked"):
            area_squares(field, "sphere", {"radius_feet": 10}, (2, 2))
        with pytest.raises(ValueError, match="off the"):
            area_squares(field, "sphere", {"radius_feet": 10}, (5, 2))


class TestAreasStopAtWalls:
    """A square is covered only when the area's origin has line of sight to it."""

    def test_a_fire_ball_does_not_burn_through_a_wall(self):
        field = Battlefield(width=15, height=15, walls=tuple(f"{x},7:north" for x in range(15)))
        burned = area_squares(field, "sphere", {"radius_feet": 20}, (7, 9))
        assert min(y for _, y in burned) == 7
        assert all(has_line_of_sight(field, (7, 9), square) for square in burned)

    def test_coverage_is_judged_square_by_square(self):
        # A pillar hides the squares behind it, while a wide strip goes on past it on either side.
        field = Battlefield(width=20, height=7, blocked=((4, 3),))
        cloud = area_squares(field, "cloud", {"length_feet": 60, "width_feet": 25}, (0, 3), aim=(1, 3))
        assert (4, 3) not in cloud
        assert (8, 3) not in cloud
        assert (8, 1) in cloud and (8, 5) in cloud
        assert all(has_line_of_sight(field, (0, 3), square) for square in cloud)

    def test_a_line_stops_at_the_first_wall(self):
        field = Battlefield(width=20, height=3, walls=("6,1:west",))
        bolt = area_squares(field, "line", {"length_feet": 60, "width_feet": 5}, (0, 1), aim=(1, 1))
        assert bolt == tuple((x, 1) for x in range(6))

    def test_blocked_squares_are_never_covered(self):
        field = Battlefield(width=9, height=9, blocked=((5, 4),))
        burned = area_squares(field, "sphere", {"radius_feet": 20}, (4, 4))
        assert (5, 4) not in burned
        assert (6, 4) not in burned
        assert (4, 5) in burned


def _shapes_in_the_data() -> list[tuple[str, dict]]:
    """Every distinct shape and dimensions in the spell, monster, and magic item data, as the catalog stores them."""
    found: dict[str, tuple[str, dict]] = {}

    def walk(node: object) -> None:
        if isinstance(node, dict):
            shape = node.get("shape")
            if isinstance(shape, str):
                dimensions = node["dimensions"] if node.get("dimensions") else node
                sizes = {
                    key: value for key, value in dimensions.items() if key.endswith("_feet") and key != "range_feet"
                }
                found.setdefault(json.dumps([shape, sizes], sort_keys=True), (shape, dimensions))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    for name in ("spells.json", "monsters.json", "magic_items.json"):
        walk(json.loads((DATA / name).read_text(encoding="utf-8")))
    return [found[key] for key in sorted(found)]


DATA_SHAPES = _shapes_in_the_data()


class TestCatalogShapes:
    """Every shape and dimensions combination in the catalog data has a geometry, so a new one fails here."""

    def test_the_harness_finds_every_shape(self):
        assert {shape for shape, _ in DATA_SHAPES} == {value.value for value in AreaShape}
        assert len(DATA_SHAPES) >= 15

    @pytest.mark.parametrize(("shape", "dimensions"), DATA_SHAPES, ids=[f"{s}-{sorted(d)}" for s, d in DATA_SHAPES])
    def test_each_combination_covers_squares(self, shape, dimensions):
        field = open_field(MAX_BATTLEFIELD_SIDE, MAX_BATTLEFIELD_SIDE)
        covered = area_squares(field, shape, dimensions, (60, 60), aim=(61, 60))
        assert (60, 60) in covered
        assert len(covered) > 1
        assert all(field.in_bounds(square) for square in covered)


class TestOrigin:
    """A map numbered from a square other than (0, 0) works in those numbers everywhere."""

    def test_the_squares_run_from_the_origin(self):
        room = Battlefield(width=4, height=3, origin=(10, 6))
        assert room.in_bounds((10, 6)) and room.in_bounds((13, 8))
        assert not room.in_bounds((9, 6)) and not room.in_bounds((14, 8)) and not room.in_bounds((0, 0))
        assert Battlefield.model_validate_json(room.model_dump_json()) == room
        assert Battlefield(width=4, height=3).origin == (0, 0)

    @pytest.mark.parametrize("origin", [(-1, 0), (0, -2), (1.0, 0), (True, 0), (1, 2, 3), "0,0"])
    def test_refuses_an_origin_that_isnt_two_whole_numbers_of_0_or_more(self, origin):
        with pytest.raises(ValueError, match="origin"):
            Battlefield(width=2, height=2, origin=origin)

    def test_the_boundary_moves_with_the_origin(self):
        with pytest.raises(ValueError, match="boundary"):
            Battlefield(width=4, height=3, origin=(10, 6), walls=("10,7:west",))
        with pytest.raises(ValueError, match="boundary"):
            Battlefield(width=4, height=3, origin=(10, 6), walls=("11,9:north",))
        with pytest.raises(ValueError, match=r"isn't an edge of the 4 by 3 map at \(10, 6\)"):
            Battlefield(width=4, height=3, origin=(10, 6), walls=("1,1:west",))
        room = Battlefield(width=4, height=3, origin=(10, 6), walls=("11,7:west",), exits=("14,8:west", "12,6:north"))
        assert exits_from(room, (13, 8)) == ("14,8:west",)
        assert exits_from(room, (12, 6)) == ("12,6:north",)

    def test_the_functions_work_in_the_map_s_numbers(self):
        room = Battlefield(width=4, height=3, origin=(10, 6), walls=("11,7:west",))
        assert dict(reachable(room, (10, 6)))[(13, 8)] == 8
        assert shortest_path(room, (10, 7), (11, 7))[-1] == (11, 7)
        assert len(shortest_path(room, (10, 7), (11, 7))) > 2
        assert not has_line_of_sight(room, (10, 7), (12, 7))
        assert (13, 8) in visible_squares(room, (13, 6))
        assert area_squares(room, "sphere", {"radius_feet": 5}, (12, 6)) == ((11, 6), (12, 6), (13, 6), (12, 7))
        with pytest.raises(ValueError, match=r"off the 4 by 3 map at \(10, 6\)"):
            reachable(room, (0, 0))

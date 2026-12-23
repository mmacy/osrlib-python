"""Tests for opening and closing doors on a derived battlefield, and for the door lookups.

The example tests draw small levels by hand, one for each of the four kinds of door record, and check movement, line
of sight, and exits through the door before and after. The property tests run over the generated levels that
`test_tactical_field_properties` uses.
"""

import pytest
from hypothesis import event, given, settings
from hypothesis import strategies as st

from osrlib.core.tactical import Facing, MoveProblem, check_step, exits_from, has_line_of_sight
from osrlib.crawl.dungeon import Direction, DoorSpec, Edge, EdgeKind, LevelSpec, Position, step
from osrlib.crawl.dungeon import edge_key as cell_edge_key
from osrlib.crawl.tactical import DerivedField, FieldDoor, FieldExit, derive_field
from test_tactical_field_properties import derive, scenarios, taken

OPEN = Edge(kind=EdgeKind.OPEN)
DOOR = Edge(kind=EdgeKind.DOOR, door=DoorSpec())
SETTINGS = settings(max_examples=100, deadline=None)


def run(cells: list[Position]) -> dict[str, Edge]:
    """Open the edges between consecutive cells of a path."""
    edges: dict[str, Edge] = {}
    for a, b in zip(cells, cells[1:], strict=False):
        direction = next(d for d in Direction if step(a, d) == b)
        edges[cell_edge_key(a, direction)] = OPEN
    return edges


def json_equal(a: DerivedField, b: DerivedField) -> bool:
    return a == b and a.model_dump_json() == b.model_dump_json()


def door_records(field: DerivedField) -> list[tuple[str, str, tuple[str, str]]]:
    """Every door record of a field as (kind, reference, square edges)."""
    records = [("closed", door.edge_ref, door.square_edges) for door in field.closed_doors]
    records += [("open", door.edge_ref, door.square_edges) for door in field.open_doors]
    records += [("door exit", door.edge_ref, door.square_edges) for door in field.door_exits]
    records += [("exit", way.door_ref, way.square_edges) for way in field.exits if way.door_ref is not None]
    return records


def interior_level() -> LevelSpec:
    """Four cells in a square, with a closed door between the two northern cells and open floor everywhere else."""
    edges = {"1,0:west": DOOR, "1,1:west": OPEN, "0,1:north": OPEN, "1,1:north": OPEN}
    return LevelSpec(number=1, width=2, height=2, entrance=(0, 0), edges=edges)


def inner_door_exit_level() -> LevelSpec:
    """A corridor 3 cells long with a closed door south of its middle, and a cell south of its west end.

    The field's rectangle covers both rows, so the door's square edges are inside the battlefield.
    """
    edges = run([(0, 0), (1, 0), (2, 0)]) | {"0,1:north": OPEN, "1,1:north": DOOR}
    return LevelSpec(number=1, width=3, height=2, entrance=(0, 0), edges=edges)


def boundary_door_exit_level() -> LevelSpec:
    """Two cells with a closed door between them: with the party in the west one, the door is on the field's edge."""
    return LevelSpec(number=1, width=2, height=1, entrance=(0, 0), edges={"1,0:west": DOOR})


class TestAnInteriorDoor:
    REF = "crypt:1:1,0:west"

    def field(self) -> DerivedField:
        return derive_field(interior_level(), "crypt", (0, 0), distance_feet=0)

    def test_it_opens_into_open_floor(self):
        field = self.field()
        (door,) = field.closed_doors
        assert door.edge_ref == self.REF and door.square_edges == ("2,0:west", "2,1:west")
        assert set(door.square_edges) <= set(field.battlefield.walls)
        opened = field.open_door(self.REF)
        assert opened.closed_doors == () and opened.open_doors == (door,)
        assert not set(door.square_edges) & set(opened.battlefield.walls)
        assert opened.battlefield.exits == field.battlefield.exits == ()
        assert DerivedField.model_validate_json(opened.model_dump_json()) == opened

    def test_movement_and_sight_go_through_it_only_while_it_is_open(self):
        field = self.field()
        opened = field.open_door(self.REF)
        assert check_step(field.battlefield, (1, 0), Facing.EAST) is MoveProblem.WALL
        assert check_step(opened.battlefield, (1, 0), Facing.EAST) is None
        assert not has_line_of_sight(field.battlefield, (1, 0), (2, 0))
        assert has_line_of_sight(opened.battlefield, (1, 0), (2, 0))
        assert exits_from(field.battlefield, (1, 0)) == exits_from(opened.battlefield, (1, 0)) == ()

    def test_it_closes_back_to_the_field_it_came_from(self):
        field = self.field()
        opened = field.open_door(self.REF)
        closed = opened.close_door(self.REF)
        assert json_equal(closed, field)
        assert check_step(closed.battlefield, (1, 0), Facing.EAST) is MoveProblem.WALL

    def test_a_field_derived_with_it_open_closes_and_opens_back(self):
        field = derive_field(interior_level(), "crypt", (0, 0), distance_feet=0, open_doors=("1,0:west",))
        assert json_equal(field.close_door(self.REF), self.field())
        assert json_equal(self.field().open_door(self.REF), field)

    def test_it_refuses_the_state_it_is_in(self):
        field = self.field()
        with pytest.raises(ValueError, match="already closed"):
            field.close_door(self.REF)
        with pytest.raises(ValueError, match="already open"):
            field.open_door(self.REF).open_door(self.REF)

    def test_the_lookups_find_it_from_both_sides(self):
        field = self.field()
        assert field.door_on((1, 0), Facing.EAST) == self.REF
        assert field.door_on((1, 1), "east") == self.REF
        assert field.door_on((2, 0), Facing.WEST) == self.REF
        assert field.door_on((2, 1), Direction.WEST) == self.REF
        assert field.door_on((1, 2), Facing.EAST) is None
        assert field.door_on((1, 0), Facing.NORTH) is None
        assert field.door_squares(self.REF) == ((1, 0), (2, 0), (1, 1), (2, 1))
        assert not field.door_is_open(self.REF)
        opened = field.open_door(self.REF)
        assert opened.door_is_open(self.REF)
        assert opened.door_on((2, 1), Facing.WEST) == self.REF
        assert opened.door_squares(self.REF) == field.door_squares(self.REF)


class TestADoorExitInsideTheBattlefield:
    REF = "crypt:1:1,1:north"
    EDGES = ("2,2:north", "3,2:north")

    def field(self) -> DerivedField:
        return derive_field(inner_door_exit_level(), "crypt", (0, 0), distance_feet=0)

    def test_it_opens_into_an_exit_that_stays_a_wall(self):
        field = self.field()
        (door,) = field.door_exits
        assert (door.edge_ref, door.cell, door.direction, door.square_edges) == (
            self.REF,
            (1, 0),
            Direction.SOUTH,
            self.EDGES,
        )
        assert field.battlefield.height == 4 and {(2, 2), (3, 2)} <= set(field.battlefield.blocked)
        opened = field.open_door(self.REF)
        assert opened.door_exits == ()
        assert opened.exits == (
            FieldExit(cell=(1, 0), direction=Direction.SOUTH, square_edges=self.EDGES, door_ref=self.REF),
        )
        assert opened.battlefield.exits == self.EDGES
        assert opened.battlefield.walls == field.battlefield.walls
        assert set(self.EDGES) <= set(opened.battlefield.walls)

    def test_a_combatant_can_leave_by_it_only_while_it_is_open(self):
        field = self.field()
        opened = field.open_door(self.REF)
        assert exits_from(field.battlefield, (2, 1)) == ()
        assert exits_from(opened.battlefield, (2, 1)) == ("2,2:north",)
        assert exits_from(opened.battlefield, (3, 1)) == ("3,2:north",)
        for battlefield in (field.battlefield, opened.battlefield):
            assert check_step(battlefield, (2, 1), Facing.SOUTH) is MoveProblem.BLOCKED
            assert not has_line_of_sight(battlefield, (2, 1), (2, 2))

    def test_it_closes_back_to_the_field_it_came_from(self):
        field = self.field()
        assert json_equal(field.open_door(self.REF).close_door(self.REF), field)

    def test_the_lookups_find_it_from_the_field_side_only(self):
        field = self.field()
        assert field.door_on((2, 1), Facing.SOUTH) == self.REF
        assert field.door_on((3, 1), "south") == self.REF
        assert field.door_on((2, 2), Facing.NORTH) == self.REF  # the blocked square beyond names the same edge
        assert field.door_squares(self.REF) == ((2, 1), (3, 1))
        assert field.open_door(self.REF).door_squares(self.REF) == ((2, 1), (3, 1))


class TestADoorExitOnTheBattlefieldsBoundary:
    REF = "crypt:1:1,0:west"
    EDGES = ("2,0:west", "2,1:west")

    def field(self) -> DerivedField:
        return derive_field(boundary_door_exit_level(), "crypt", (0, 0), distance_feet=0)

    def test_it_opens_into_an_exit_with_no_wall(self):
        field = self.field()
        assert field.battlefield.width == 2 and field.battlefield.walls == ()
        opened = field.open_door(self.REF)
        assert opened.battlefield.exits == self.EDGES and opened.battlefield.walls == ()
        assert opened.exits == (
            FieldExit(cell=(0, 0), direction=Direction.EAST, square_edges=self.EDGES, door_ref=self.REF),
        )
        # Opening the door doesn't add the ground beyond it.
        assert opened.battlefield.width == 2 and opened.battlefield.blocked == ()

    def test_a_combatant_can_leave_by_it_only_while_it_is_open(self):
        field = self.field()
        opened = field.open_door(self.REF)
        assert exits_from(field.battlefield, (1, 0)) == ()
        assert exits_from(opened.battlefield, (1, 0)) == ("2,0:west",)
        for battlefield in (field.battlefield, opened.battlefield):
            assert check_step(battlefield, (1, 0), Facing.EAST) is MoveProblem.OUT_OF_BOUNDS

    def test_an_exit_through_the_open_door_closes_into_the_door_exit(self):
        field = derive_field(boundary_door_exit_level(), "crypt", (0, 0), distance_feet=0, open_doors=("1,0:west",))
        # With the door open the flood takes both cells, so the open door is between two field cells.
        assert field.battlefield.width == 4 and [door.edge_ref for door in field.open_doors] == [self.REF]
        (way_out,) = self.field().open_door(self.REF).exits
        closed = self.field().open_door(self.REF).close_door(self.REF)
        assert json_equal(closed, self.field())
        assert closed.door_exits == (
            FieldDoor(edge_ref=self.REF, cell=way_out.cell, direction=way_out.direction, square_edges=self.EDGES),
        )
        assert closed.battlefield.exits == ()

    def test_the_lookups_find_it(self):
        field = self.field()
        assert field.door_on((1, 1), Facing.EAST) == self.REF
        assert field.door_squares(self.REF) == ((1, 0), (1, 1))
        assert field.open_door(self.REF).door_on((1, 0), Facing.EAST) == self.REF


class TestAnExitThroughAnOpenDoor:
    """A corridor whose flood stops at an open door, so the door is an exit with a `door_ref`."""

    REF = "crypt:1:4,0:west"

    def field(self) -> DerivedField:
        edges = run([(x, 0) for x in range(9)]) | {"4,0:west": DOOR}
        corridor = LevelSpec(number=1, width=9, height=1, entrance=(0, 0), edges=edges)
        return derive_field(corridor, "crypt", (0, 0), distance_feet=0, open_doors=("4,0:west",))

    def test_it_closes_into_a_door_exit_and_opens_back(self):
        field = self.field()
        (way_out,) = field.exits
        assert way_out.door_ref == self.REF and field.door_is_open(self.REF)
        closed = field.close_door(self.REF)
        assert closed.exits == () and closed.battlefield.exits == ()
        assert [door.edge_ref for door in closed.door_exits] == [self.REF]
        assert not closed.door_is_open(self.REF)
        assert exits_from(field.battlefield, (7, 0)) == ("8,0:west",)
        assert exits_from(closed.battlefield, (7, 0)) == ()
        assert json_equal(closed.open_door(self.REF), field)
        with pytest.raises(ValueError, match="already open"):
            field.open_door(self.REF)

    def test_an_exit_across_open_floor_is_not_a_door(self):
        edges = run([(x, 0) for x in range(9)])
        corridor = LevelSpec(number=1, width=9, height=1, entrance=(0, 0), edges=edges)
        field = derive_field(corridor, "crypt", (0, 0), distance_feet=0)
        assert field.exits[0].door_ref is None
        assert field.door_on((7, 0), Facing.EAST) is None
        with pytest.raises(ValueError, match="isn't on the field"):
            field.close_door("crypt:1:4,0:west")


class TestDoorsAtTheEdges:
    def test_a_door_on_the_levels_boundary_is_a_wall_with_no_record(self):
        level = LevelSpec(number=1, width=2, height=1, entrance=(0, 0), edges={"1,0:west": OPEN, "0,0:west": DOOR})
        field = derive_field(level, "crypt", (0, 0), distance_feet=0)
        assert door_records(field) == []
        assert field.door_on((0, 0), Facing.WEST) is None
        with pytest.raises(ValueError, match="isn't on the field"):
            field.open_door("crypt:1:0,0:west")

    @pytest.mark.parametrize("opened", [False, True])
    def test_a_door_at_the_edge_of_the_window_opens_and_closes(self, opened):
        # A corridor 70 cells long with a door 64 cells east of the party: the window ends at the door.
        edges = run([(x, 0) for x in range(70)]) | {"64,0:west": DOOR}
        corridor = LevelSpec(number=1, width=70, height=1, entrance=(0, 0), edges=edges)
        field = derive_field(corridor, "crypt", (0, 0), distance_feet=700, open_doors=("64,0:west",) if opened else ())
        ref = "crypt:1:64,0:west"
        assert field.battlefield.width == 128 and field.door_is_open(ref) is opened
        toggled = field.close_door(ref) if opened else field.open_door(ref)
        assert toggled.door_is_open(ref) is not opened
        assert exits_from(toggled.battlefield, (127, 0)) == (() if opened else ("128,0:west",))
        back = toggled.open_door(ref) if opened else toggled.close_door(ref)
        assert json_equal(back, field)
        # Here the flood can't pass the door either way, so a field derived in the other state is the toggled one.
        other = derive_field(corridor, "crypt", (0, 0), distance_feet=700, open_doors=() if opened else ("64,0:west",))
        assert json_equal(toggled, other)


class TestRefusals:
    def test_a_reference_that_names_no_door(self):
        field = derive_field(interior_level(), "crypt", (0, 0), distance_feet=0)
        for reference in ("crypt:1:1,1:west", "crypt:2:1,0:west", "other:1:1,0:west", ""):
            for method in (field.open_door, field.close_door, field.door_is_open, field.door_squares):
                with pytest.raises(ValueError, match="isn't on the field"):
                    method(reference)
        for value in (None, 3, ("crypt:1:1,0:west",)):
            with pytest.raises(ValueError, match="door_ref has to be"):
                field.open_door(value)  # pyright: ignore[reportArgumentType]

    def test_door_on_checks_its_arguments(self):
        field = derive_field(interior_level(), "crypt", (0, 0), distance_feet=0)
        for side in ("northeast", Facing.SOUTHWEST, "up", None, ["north"]):
            with pytest.raises(ValueError, match="side has to be"):
                field.door_on((0, 0), side)  # pyright: ignore[reportArgumentType]
        for square in ((4, 0), (-1, 0), (0,), "0,0"):
            with pytest.raises(ValueError, match="square"):
                field.door_on(square, Facing.NORTH)  # pyright: ignore[reportArgumentType]


# ---------------------------------------------------------------------- properties over generated levels


def level_key(reference: str) -> str:
    """The level's edge key in a door reference `dungeon:level:x,y:side`."""
    return reference.split(":", 2)[2]


def rest(field: DerivedField, edges: tuple[str, str]) -> tuple:
    """Everything about a field except one door: its records and its square edges in walls and exits."""
    battlefield = field.battlefield
    return (
        battlefield.width,
        battlefield.height,
        battlefield.origin,
        battlefield.blocked,
        tuple(key for key in battlefield.walls if key not in edges),
        tuple(key for key in battlefield.exits if key not in edges),
        tuple(record for record in field.exits if record.square_edges != edges),
        tuple(record for record in field.door_exits if record.square_edges != edges),
        tuple(record for record in field.closed_doors if record.square_edges != edges),
        tuple(record for record in field.open_doors if record.square_edges != edges),
        field.dungeon_id,
        field.level_number,
    )


@pytest.mark.slow
@SETTINGS
@given(scenarios())
def test_every_door_toggles_validates_and_toggles_back(scenario):
    field = derive(*scenario)
    records = door_records(field)
    event(f"door records: {min(len(records), 5)}")
    for kind, reference, edges in records:
        assert reference is not None
        is_open = kind in ("open", "exit")
        assert field.door_is_open(reference) is is_open
        toggled = field.close_door(reference) if is_open else field.open_door(reference)
        assert DerivedField.model_validate_json(toggled.model_dump_json()) == toggled
        back = toggled.open_door(reference) if is_open else toggled.close_door(reference)
        assert json_equal(back, field)
        assert toggled.door_is_open(reference) is not is_open
        assert rest(toggled, edges) == rest(field, edges)
        walls, exits = set(toggled.battlefield.walls), set(toggled.battlefield.exits)
        before_walls = set(field.battlefield.walls)
        match kind:
            case "closed":
                assert not walls & set(edges) and not exits & set(edges)
            case "open":
                assert set(edges) <= walls and not exits & set(edges)
            case "door exit":
                assert set(edges) <= exits and walls & set(edges) == before_walls & set(edges)
            case "exit":
                assert not exits & set(edges) and walls & set(edges) == before_walls & set(edges)
        squares = field.door_squares(reference)
        assert len(squares) == (4 if kind in ("closed", "open") else 2)
        assert toggled.door_squares(reference) == squares
        for edge in edges:
            x, y, side = int(edge.split(",")[0]), int(edge.split(",")[1].split(":")[0]), edge.split(":")[1]
            inner, outer = ((x, y), (x - 1, y)) if side == "west" else ((x, y), (x, y - 1))
            beside = [square for square in (inner, outer) if square in squares]
            assert beside, f"no square touches {edge}"
            facing = Facing.WEST if side == "west" else Facing.NORTH
            if field.battlefield.in_bounds(inner):
                assert field.door_on(inner, facing) == reference
            if field.battlefield.in_bounds(outer):
                assert field.door_on(outer, facing.opposite) == reference


@SETTINGS
@given(scenarios(), st.data())
def test_opening_a_door_agrees_with_deriving_the_field_with_it_open(scenario, data):
    """A field derived with a door closed and then opened, F1, against the field derived with it open, F2.

    "Equal on the squares both fields share" means, and is checked as:

    1. F2's flood takes every cell F1's took, so every open square of F1 is on F2's map and open there.
    2. Between two squares that are both open on F1, F1 and F2 have a wall on exactly the same edges.
    3. Each exit edge of F1 is an exit of F2, or, where F2's flood went past it, an edge F2 can walk across.
    4. The door is open on both.
    5. Wherever the flood doesn't pass the door, which here means F2 takes no cell F1 lacks, F1 and F2 are equal
       models and dump the same JSON.

    Opening a door on the field's boundary doesn't add the ground beyond it, which F2's flood takes, so outside these
    the two can differ: F2 can be larger, and an F1 exit with walls under it can be open floor on F2.
    """
    index, start, distance, opened, known = scenario
    closed_field = derive(index, start, distance, opened, known)
    shut = [record.edge_ref for record in (*closed_field.closed_doors, *closed_field.door_exits)]
    if not shut:
        event("no closed door")
        return
    reference = data.draw(st.sampled_from(shut))
    first = closed_field.open_door(reference)
    second = derive(index, start, distance, opened | {level_key(reference)}, known)

    assert taken(first) <= taken(second)
    first_blocked, second_blocked = set(first.battlefield.blocked), set(second.battlefield.blocked)
    ox, oy = first.battlefield.origin
    open_squares = {
        (x, y)
        for y in range(oy, oy + first.battlefield.height)
        for x in range(ox, ox + first.battlefield.width)
        if (x, y) not in first_blocked
    }
    for square in open_squares:
        assert second.battlefield.in_bounds(square) and square not in second_blocked
    first_walls, second_walls = set(first.battlefield.walls), set(second.battlefield.walls)
    second_exits = set(second.battlefield.exits)
    for x, y in open_squares:
        for side, neighbour in ((Facing.WEST, (x - 1, y)), (Facing.NORTH, (x, y - 1))):
            if neighbour in open_squares:
                key = f"{x},{y}:{side.value}"
                assert (key in first_walls) == (key in second_walls), key
    for key in first.battlefield.exits:
        if key not in second_exits:
            assert key not in second_walls, key
    assert first.door_is_open(reference) and second.door_is_open(reference)
    if taken(second) == taken(first):
        event("the flood doesn't pass the door")
        assert json_equal(first, second)
    else:
        event("the flood passes the door")

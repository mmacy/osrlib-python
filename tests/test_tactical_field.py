"""Example tests for `osrlib.crawl.tactical`: derived and open fields, anchors, and placement.

Every level here is drawn by hand, small enough to check each square and edge against the documented rules.
"""

import collections
import heapq
import math

import pytest

from osrlib.core.tactical import Battlefield, Facing, edge_key, reachable
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DoorSpec,
    DungeonState,
    Edge,
    EdgeKind,
    LevelSpec,
    Position,
    TransitionSpec,
    step,
)
from osrlib.crawl.dungeon import edge_key as cell_edge_key
from osrlib.crawl.tactical import (
    CORRIDOR_MARGIN_FEET,
    OPEN_FIELD_FEET,
    DerivedField,
    FieldDoor,
    FieldExit,
    PlacedCombatant,
    Placement,
    choose_anchors,
    derive_field,
    door_edges,
    open_field,
    open_field_square,
    place_combatants,
    place_on_open_field,
)

OPEN = Edge(kind=EdgeKind.OPEN)


def run(cells: list[Position]) -> dict[str, Edge]:
    """Open the edges between consecutive cells of a path."""
    edges: dict[str, Edge] = {}
    for a, b in zip(cells, cells[1:], strict=False):
        direction = next(d for d in Direction if step(a, d) == b)
        edges[cell_edge_key(a, direction)] = OPEN
    return edges


def block(x0: int, y0: int, x1: int, y1: int) -> dict[str, Edge]:
    """Open every edge between the cells of a rectangle, corners inclusive."""
    edges: dict[str, Edge] = {}
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            if x > x0:
                edges[cell_edge_key((x, y), Direction.WEST)] = OPEN
            if y > y0:
                edges[cell_edge_key((x, y), Direction.NORTH)] = OPEN
    return edges


def rectangle(x0: int, y0: int, x1: int, y1: int) -> tuple[Position, ...]:
    return tuple((x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1))


def taken_cells(field: DerivedField) -> set[Position]:
    blocked = set(field.battlefield.blocked)
    return {
        field.cell_of(square)
        for square in (
            (x, y)
            for y in range(field.battlefield.origin[1], field.battlefield.origin[1] + field.battlefield.height, 2)
            for x in range(field.battlefield.origin[0], field.battlefield.origin[0] + field.battlefield.width, 2)
        )
        if square not in blocked
    }


def corridor_level(length: int = 20) -> LevelSpec:
    return LevelSpec(number=1, width=length, height=1, edges=run([(x, 0) for x in range(length)]))


def side_room_level(door: DoorSpec | None) -> LevelSpec:
    """A corridor along row 0, cells 0 to 5, with a 3 by 3 room south of it at cells 2 to 4, joined at (3, 0)."""
    edges = run([(x, 0) for x in range(6)]) | block(2, 1, 4, 3)
    if door is not None:
        edges[cell_edge_key((3, 1), Direction.NORTH)] = Edge(kind=EdgeKind.DOOR, door=door)
    return LevelSpec(number=1, width=6, height=4, edges=edges, areas=(AreaSpec(id="1", cells=rectangle(2, 1, 4, 3)),))


class TestCorridor:
    def test_the_flood_runs_the_distance_plus_the_margin_each_way(self):
        field = derive_field(corridor_level(), "crypt", (10, 0), distance_feet=30)
        reach = (30 + CORRIDOR_MARGIN_FEET) // 10
        assert taken_cells(field) == {(x, 0) for x in range(10 - reach, 10 + reach + 1)}
        assert field.battlefield.origin == (8, 0)
        assert (field.battlefield.width, field.battlefield.height) == (26, 2)
        assert field.battlefield.blocked == ()
        assert field.battlefield.walls == ()

    def test_each_cut_end_is_an_exit_on_the_boundary(self):
        field = derive_field(corridor_level(), "crypt", (10, 0), distance_feet=30)
        assert field.exits == (
            FieldExit(cell=(4, 0), direction=Direction.WEST, square_edges=("8,0:west", "8,1:west")),
            FieldExit(cell=(16, 0), direction=Direction.EAST, square_edges=("34,0:west", "34,1:west")),
        )
        assert field.battlefield.exits == ("8,0:west", "34,0:west", "8,1:west", "34,1:west")
        assert field.door_exits == field.closed_doors == field.open_doors == ()

    def test_a_reach_that_isnt_whole_cells_rounds_up(self):
        field = derive_field(corridor_level(), "crypt", (0, 0), distance_feet=1)
        assert taken_cells(field) == {(x, 0) for x in range(5)}

    def test_cells_map_to_squares_and_back(self):
        field = derive_field(corridor_level(), "crypt", (10, 0), distance_feet=30)
        assert field.squares_of((5, 0)) == ((10, 0), (11, 0), (10, 1), (11, 1))
        assert all(field.cell_of(square) == (5, 0) for square in field.squares_of((5, 0)))
        with pytest.raises(ValueError, match="outside the field"):
            field.squares_of((3, 0))
        with pytest.raises(ValueError, match=r"off the 26 by 2 battlefield from square \(8, 0\)"):
            field.cell_of((34, 0))
        with pytest.raises(ValueError, match="off the 26 by 2"):
            field.cell_of((7, 0))


class TestDeadEnd:
    def test_a_dead_end_has_one_exit(self):
        field = derive_field(corridor_level(), "crypt", (19, 0), distance_feet=20)
        assert taken_cells(field) == {(x, 0) for x in range(14, 20)}
        assert [(exit.cell, exit.direction) for exit in field.exits] == [((14, 0), Direction.WEST)]

    def test_a_corridor_shorter_than_the_reach_has_no_exit(self):
        field = derive_field(corridor_level(4), "crypt", (0, 0), distance_feet=60)
        assert field.exits == ()
        assert field.battlefield.width == 8


class TestRoomOffACorridor:
    def test_an_open_door_lets_the_flood_take_the_whole_room(self):
        level = side_room_level(DoorSpec())
        field = derive_field(level, "crypt", (0, 0), distance_feet=10, open_doors=("3,1:north",))
        room = set(rectangle(2, 1, 4, 3))
        # The reach is 4 cells, so (5, 0) is cut, but every cell of the room is taken, (4, 3) at 7 steps included.
        assert taken_cells(field) == {(x, 0) for x in range(5)} | room
        assert field.open_doors == (
            FieldDoor(
                edge_ref="crypt:1:3,1:north",
                cell=(3, 1),
                direction=Direction.NORTH,
                square_edges=("6,2:north", "7,2:north"),
            ),
        )
        assert not set(field.open_doors[0].square_edges) & set(field.battlefield.walls)
        assert [(exit.cell, exit.direction) for exit in field.exits] == [((4, 0), Direction.EAST)]
        # The room's other cells along row 0 are walled off from the corridor, and the cells west of it are rock.
        assert field.battlefield.walls == ("4,2:north", "5,2:north", "8,2:north", "9,2:north")
        assert set(field.battlefield.blocked) == {(x, y) for x in range(4) for y in range(2, 8)}

    def test_an_open_doorway_takes_the_room_too(self):
        level = side_room_level(None)
        level = LevelSpec.model_validate(
            {**level.model_dump(), "edges": {**level.edges, cell_edge_key((3, 1), Direction.NORTH): OPEN}}
        )
        field = derive_field(level, "crypt", (0, 0), distance_feet=10)
        assert set(rectangle(2, 1, 4, 3)) <= taken_cells(field)
        assert field.open_doors == ()

    def test_a_closed_door_stops_the_flood_and_is_a_door_exit(self):
        field = derive_field(side_room_level(DoorSpec()), "crypt", (0, 0), distance_feet=10)
        assert taken_cells(field) == {(x, 0) for x in range(5)}
        assert field.door_exits == (
            FieldDoor(
                edge_ref="crypt:1:3,1:north",
                cell=(3, 0),
                direction=Direction.SOUTH,
                square_edges=("6,2:north", "7,2:north"),
            ),
        )
        # On the boundary, so the battlefield's edge is a wall without a listing.
        assert field.battlefield.walls == ()
        assert "6,2:north" not in field.battlefield.exits

    def test_a_closed_door_inside_the_field_is_a_wall_and_recorded(self):
        level = side_room_level(DoorSpec())
        # A second way into the room, an open edge at (2, 0) to (2, 1).
        level = LevelSpec.model_validate(
            {**level.model_dump(), "edges": {**level.edges, cell_edge_key((2, 1), Direction.NORTH): OPEN}}
        )
        field = derive_field(level, "crypt", (0, 0), distance_feet=10)
        assert set(rectangle(2, 1, 4, 3)) <= taken_cells(field)
        assert [door.edge_ref for door in field.closed_doors] == ["crypt:1:3,1:north"]
        assert set(field.closed_doors[0].square_edges) <= set(field.battlefield.walls)
        assert field.door_exits == ()

    def test_a_room_the_party_stands_in_is_taken_whole_with_no_reach(self):
        level = side_room_level(DoorSpec())
        field = derive_field(level, "crypt", (2, 3), distance_feet=0)
        # The corridor beyond the shut door isn't taken; the room is.
        assert taken_cells(field) == set(rectangle(2, 1, 4, 3))
        assert [door.cell for door in field.door_exits] == [(3, 1)]
        assert field.door_exits[0].direction is Direction.NORTH


class TestLShapedRoom:
    def test_the_whole_l_is_taken_and_the_notch_is_blocked(self):
        cells = rectangle(0, 0, 1, 3) + rectangle(2, 2, 3, 3)
        edges = block(0, 0, 1, 3) | block(0, 2, 3, 3)
        level = LevelSpec(number=1, width=4, height=4, edges=edges, areas=(AreaSpec(id="L", cells=cells),))
        field = derive_field(level, "crypt", (0, 0), distance_feet=0)
        assert taken_cells(field) == set(cells)
        assert set(field.battlefield.blocked) == {(x, y) for x in range(4, 8) for y in range(4)}
        # The edges between the arm and the notch are not listed, because the notch is blocked.
        assert field.battlefield.walls == ()
        assert field.exits == ()


class TestCave:
    def test_a_cave_takes_only_what_it_can_reach_inside_itself(self):
        # An irregular area. Its cell (3, 0) is walled off from the rest, so the flood never reaches it.
        cells = ((0, 0), (1, 0), (1, 1), (2, 1), (2, 2), (3, 0))
        edges = run([(0, 0), (1, 0), (1, 1), (2, 1), (2, 2)])
        level = LevelSpec(number=1, width=4, height=3, edges=edges, areas=(AreaSpec(id="cave", cells=cells),))
        field = derive_field(level, "crypt", (0, 0), distance_feet=0)
        assert taken_cells(field) == set(cells) - {(3, 0)}
        assert (field.battlefield.width, field.battlefield.height) == (6, 6)
        # The cells the flood took are joined by open edges, and a wall beside a cell it didn't take isn't listed,
        # because that cell's squares are blocked.
        assert field.battlefield.walls == ()
        assert len(field.battlefield.blocked) == 4 * 4


class TestSecretDoor:
    def level(self) -> LevelSpec:
        return side_room_level(DoorSpec(kind="secret"))

    def test_an_unknown_secret_door_is_a_plain_wall(self):
        for opened in ((), ("3,1:north",)):
            field = derive_field(self.level(), "crypt", (0, 0), distance_feet=10, open_doors=opened)
            assert taken_cells(field) == {(x, 0) for x in range(5)}
            assert field.door_exits == field.closed_doors == field.open_doors == ()
            assert [exit.cell for exit in field.exits] == [(4, 0)]

    def test_a_found_secret_door_is_a_door(self):
        found = derive_field(self.level(), "crypt", (0, 0), distance_feet=10, known_secret_doors=("3,1:north",))
        assert [door.edge_ref for door in found.door_exits] == ["crypt:1:3,1:north"]
        opened = derive_field(
            self.level(),
            "crypt",
            (0, 0),
            distance_feet=10,
            open_doors=("3,1:north",),
            known_secret_doors=("3,1:north",),
        )
        assert set(rectangle(2, 1, 4, 3)) <= taken_cells(opened)


class TestLevelEdge:
    def test_a_room_against_the_level_boundary(self):
        cells = rectangle(0, 0, 2, 2)
        level = LevelSpec(number=1, width=3, height=3, edges=block(0, 0, 2, 2), areas=(AreaSpec(id="1", cells=cells),))
        field = derive_field(level, "crypt", (1, 1), distance_feet=60)
        assert field.battlefield.origin == (0, 0)
        assert (field.battlefield.width, field.battlefield.height) == (6, 6)
        assert field.battlefield.walls == field.battlefield.blocked == field.battlefield.exits == ()


class TestRoomTooLarge:
    def test_a_huge_room_is_cut_to_the_largest_field_and_the_cut_edges_are_exits(self):
        cells = rectangle(0, 0, 79, 79)
        level = LevelSpec(
            number=1, width=80, height=80, edges=block(0, 0, 79, 79), areas=(AreaSpec(id="hall", cells=cells),)
        )
        field = derive_field(level, "crypt", (40, 40), distance_feet=0)
        assert field.battlefield.origin == (16, 16)
        assert (field.battlefield.width, field.battlefield.height) == (128, 128)
        assert field.battlefield.blocked == field.battlefield.walls == ()
        assert len(field.exits) == 4 * 64
        assert len(field.battlefield.exits) == 4 * 128
        assert field.exits[0] == FieldExit(
            cell=(8, 8), direction=Direction.NORTH, square_edges=("16,16:north", "17,16:north")
        )

    def test_the_window_shifts_to_stay_on_the_level(self):
        cells = rectangle(0, 0, 79, 79)
        level = LevelSpec(
            number=1, width=80, height=80, edges=block(0, 0, 79, 79), areas=(AreaSpec(id="hall", cells=cells),)
        )
        field = derive_field(level, "crypt", (2, 78), distance_feet=0)
        assert field.battlefield.origin == (0, 32)
        assert {exit.direction for exit in field.exits} == {Direction.NORTH, Direction.EAST}


class TestTransitions:
    def test_a_passage_side_is_a_wall_and_stairs_are_floor(self):
        passage = TransitionSpec(
            kind="passage",
            position=(1, 0),
            side=Direction.EAST,
            to_dungeon_id="crypt",
            to_level_number=1,
            to_position=(0, 0),
            to_facing=Direction.EAST,
        )
        stairs = TransitionSpec(
            kind="stairs_down",
            position=(0, 0),
            to_dungeon_id="crypt",
            to_level_number=2,
            to_position=(0, 0),
            to_facing=Direction.EAST,
        )
        level = LevelSpec(
            number=1, width=3, height=1, edges=run([(0, 0), (1, 0), (2, 0)]), transitions=(passage, stairs)
        )
        field = derive_field(level, "crypt", (0, 0), distance_feet=60)
        assert taken_cells(field) == {(0, 0), (1, 0)}
        assert field.exits == ()


class TestDoorEdges:
    def test_reads_open_and_found_doors_as_the_view_does(self):
        level = LevelSpec(
            number=1,
            width=4,
            height=2,
            edges={
                "1,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec(starts_open=True)),
                "2,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec(kind="secret")),
                "3,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec()),
                "0,1:north": Edge(kind=EdgeKind.DOOR, door=DoorSpec(starts_open=True)),
                "0,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec(starts_open=True)),  # the boundary: ignored
                "1,1:north": OPEN,
            },
        )
        state = DungeonState()
        assert door_edges(state, "crypt", level) == (("1,0:west", "0,1:north"), ())
        state.door("crypt:1:1,0:west").open = False
        state.door("crypt:1:3,0:west").open = True
        state.door("crypt:1:2,0:west").discovered = True
        assert door_edges(state, "crypt", level) == (("3,0:west", "0,1:north"), ("2,0:west",))

    def test_refuses_bad_arguments(self):
        level = corridor_level(2)
        with pytest.raises(ValueError, match="DungeonState"):
            door_edges({}, "crypt", level)  # pyright: ignore[reportArgumentType]
        with pytest.raises(ValueError, match="dungeon_id"):
            door_edges(DungeonState(), "", level)
        with pytest.raises(ValueError, match="LevelSpec"):
            door_edges(DungeonState(), "crypt", None)  # pyright: ignore[reportArgumentType]


class TestDeriveRefusals:
    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({"level": None}, "LevelSpec"),
            ({"dungeon_id": ""}, "dungeon_id"),
            ({"party_cell": (5, 0)}, "off the 4 by 1 level"),
            ({"party_cell": (0, True)}, "pair of whole numbers"),
            ({"distance_feet": -1}, "distance_feet"),
            ({"distance_feet": 10.0}, "distance_feet"),
            ({"open_doors": "1,0:west"}, "collection"),
            ({"open_doors": ("crypt:1:1,0:west",)}, "level edge keys"),
            ({"known_secret_doors": (1,)}, "level edge keys"),
        ],
    )
    def test_refuses(self, arguments, message):
        call = {"level": corridor_level(4), "dungeon_id": "crypt", "party_cell": (0, 0), "distance_feet": 10}
        call |= arguments
        with pytest.raises(ValueError, match=message):
            derive_field(call.pop("level"), call.pop("dungeon_id"), call.pop("party_cell"), **call)

    def test_the_model_round_trips(self):
        field = derive_field(corridor_level(), "crypt", (10, 0), distance_feet=30)
        assert DerivedField.model_validate_json(field.model_dump_json()) == field


def edited(field: DerivedField, **changes) -> dict:
    return {**field.model_dump(mode="json"), **changes}


def corridor_field() -> DerivedField:
    return derive_field(corridor_level(), "crypt", (10, 0), distance_feet=30)


def open_door_field() -> DerivedField:
    return derive_field(side_room_level(DoorSpec()), "crypt", (0, 0), distance_feet=10, open_doors=("3,1:north",))


def door_exit_field() -> DerivedField:
    return derive_field(side_room_level(DoorSpec()), "crypt", (0, 0), distance_feet=10)


class TestSavedFieldRefusals:
    """A hand-edited save is untrusted input, so the model refuses every record that disagrees with its map."""

    def test_exit_edges_without_exit_records(self):
        with pytest.raises(ValueError, match="aren't exactly the edges of the exit records"):
            DerivedField.model_validate(edited(corridor_field(), exits=[]))

    def test_exit_records_without_exit_edges(self):
        with pytest.raises(ValueError, match="aren't exactly the edges of the exit records"):
            DerivedField.model_validate(
                edited(corridor_field(), battlefield=Battlefield(width=26, height=2, origin=(8, 0)))
            )

    def test_an_exit_off_the_field(self):
        dump = edited(corridor_field())
        dump["exits"][0]["cell"] = [-5, 900]
        with pytest.raises(ValueError, match="isn't on an open cell"):
            DerivedField.model_validate(dump)

    def test_square_edges_that_dont_match_the_cell(self):
        dump = edited(corridor_field())
        dump["exits"][0]["square_edges"] = ["4,0:west", "4,0:west"]
        with pytest.raises(ValueError, match="has square edges"):
            DerivedField.model_validate(dump)

    def test_the_same_record_twice(self):
        dump = edited(corridor_field())
        dump["exits"].append(dump["exits"][0])
        with pytest.raises(ValueError, match="belongs to two records"):
            DerivedField.model_validate(dump)

    def test_a_battlefield_not_numbered_on_the_level(self):
        for origin in ((9, 0), (8, 1)):
            with pytest.raises(ValueError, match="whole cells"):
                DerivedField(
                    battlefield=Battlefield(width=4, height=2, origin=origin), dungeon_id="crypt", level_number=1
                )
        moved = edited(corridor_field())
        moved["battlefield"]["origin"] = [-8, 0]
        with pytest.raises(ValueError, match="0 or more"):
            DerivedField.model_validate(moved)

    def test_a_door_exit_with_edges_far_off_the_map(self):
        dump = edited(door_exit_field())
        dump["door_exits"][0]["square_edges"] = ["0,999:west", "0,998:west"]
        with pytest.raises(ValueError, match="has square edges"):
            DerivedField.model_validate(dump)

    def test_a_door_exit_facing_an_open_cell(self):
        dump = edited(door_exit_field())
        dump["door_exits"][0]["direction"] = "east"
        dump["door_exits"][0]["square_edges"] = ["8,0:west", "8,1:west"]
        with pytest.raises(ValueError, match="beyond the door exit"):
            DerivedField.model_validate(dump)

    def test_an_open_door_on_an_exit(self):
        field = open_door_field()
        dump = edited(field)
        exit_record = dump["exits"][0]
        dump["open_doors"].append(
            {
                "edge_ref": "crypt:1:5,0:west",
                "cell": exit_record["cell"],
                "direction": "east",
                "square_edges": exit_record["square_edges"],
            }
        )
        with pytest.raises(ValueError, match="beyond the open door|belongs to two records|north or west"):
            DerivedField.model_validate(dump)

    def test_a_door_with_the_wrong_reference(self):
        dump = edited(open_door_field())
        dump["open_doors"][0]["edge_ref"] = "crypt:1:3,2:north"
        with pytest.raises(ValueError, match="door reference"):
            DerivedField.model_validate(dump)
        dump = edited(open_door_field(), dungeon_id="tomb")
        with pytest.raises(ValueError, match="door reference"):
            DerivedField.model_validate(dump)

    def test_an_open_door_exit_keeps_its_door_reference(self):
        level = LevelSpec(
            number=1,
            width=8,
            height=1,
            edges=run([(x, 0) for x in range(8)]) | {"5,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec())},
        )
        field = derive_field(level, "crypt", (0, 0), distance_feet=10, open_doors=("5,0:west",))
        assert [(record.cell, record.door_ref) for record in field.exits] == [((4, 0), "crypt:1:5,0:west")]
        dump = edited(field)
        dump["exits"][0]["door_ref"] = "crypt:1:4,0:west"
        with pytest.raises(ValueError, match="door reference"):
            DerivedField.model_validate(dump)

    @pytest.mark.parametrize(
        "battlefield",
        [
            Battlefield(width=2, height=2, blocked=((1, 0), (0, 1), (1, 1))),
            Battlefield(width=4, height=2, blocked=((1, 0),)),
        ],
    )
    def test_a_partly_blocked_cell(self, battlefield):
        with pytest.raises(ValueError, match="partly blocked"):
            DerivedField(battlefield=battlefield, origin=(0, 0), dungeon_id="crypt", level_number=1)

    def test_a_closed_door_that_isnt_a_wall(self):
        level = side_room_level(DoorSpec())
        level = LevelSpec.model_validate(
            {**level.model_dump(), "edges": {**level.edges, cell_edge_key((2, 1), Direction.NORTH): OPEN}}
        )
        field = derive_field(level, "crypt", (0, 0), distance_feet=10)
        walls = tuple(key for key in field.battlefield.walls if key not in field.closed_doors[0].square_edges)
        with pytest.raises(ValueError, match="isn't a wall"):
            DerivedField.model_validate(
                edited(field, battlefield=field.battlefield.model_copy(update={"walls": walls}))
            )


class TestSavedPlacementRefusals:
    def test_refuses_a_shared_square(self):
        one = PlacedCombatant(id="a", square=(1, 1), facing=Facing.EAST)
        with pytest.raises(ValueError, match="share the square"):
            Placement(placed=(one, one.model_copy(update={"id": "b"})))

    def test_refuses_an_id_twice(self):
        one = PlacedCombatant(id="a", square=(1, 1), facing=Facing.EAST)
        with pytest.raises(ValueError, match="appears twice"):
            Placement(placed=(one,), unplaced=("a",))
        with pytest.raises(ValueError, match="appears twice"):
            Placement(unplaced=("b", "b"))

    @pytest.mark.parametrize(
        "data",
        [
            {"id": "", "square": [0, 0], "facing": "east"},
            {"id": "a", "group_id": "", "square": [0, 0], "facing": "east"},
            {"id": "a", "square": [-1, 0], "facing": "east"},
        ],
    )
    def test_refuses_a_bad_combatant(self, data):
        with pytest.raises(ValueError):
            PlacedCombatant.model_validate(data)

    def test_refuses_an_empty_unplaced_id(self):
        with pytest.raises(ValueError):
            Placement.model_validate({"unplaced": [""]})


class TestAnchors:
    def room(self) -> DerivedField:
        level = LevelSpec(number=1, width=6, height=6, edges=block(0, 0, 5, 5))
        return derive_field(level, "crypt", (2, 2), distance_feet=60)

    @pytest.mark.parametrize(
        ("facing", "anchor"),
        [
            (Direction.NORTH, (4, 4)),
            (Direction.EAST, (5, 4)),
            (Direction.SOUTH, (5, 5)),
            (Direction.WEST, (4, 5)),
        ],
    )
    def test_the_party_anchor_is_the_front_left_square(self, facing, anchor):
        assert choose_anchors(self.room(), (2, 2), facing, distance_feet=20)[0] == anchor

    def test_the_monster_anchor_is_nearest_the_distance_and_ahead(self):
        party, monsters = choose_anchors(self.room(), (2, 2), Direction.NORTH, distance_feet=20)
        assert (party, monsters) == ((4, 4), (4, 0))
        party, monsters = choose_anchors(self.room(), (2, 2), Direction.EAST, distance_feet=20)
        assert monsters == (9, 4)

    def test_ties_on_distance_and_bearing_go_to_the_smaller_y_then_x(self):
        # A corridor running north and south; facing east, both ways are two turns off.
        level = LevelSpec(number=1, width=1, height=9, edges=run([(0, y) for y in range(9)]))
        field = derive_field(level, "crypt", (0, 4), distance_feet=20)
        party, monsters = choose_anchors(field, (0, 4), Direction.EAST, distance_feet=20)
        assert party == (1, 8)
        # 20 feet north is (1, 4); 20 feet south is (1, 12). Both are 2 turns off east, so the smaller y wins.
        assert monsters == (1, 4)

    def test_a_keyed_area_holds_the_anchor_when_it_can(self):
        level = side_room_level(DoorSpec())
        field = derive_field(level, "crypt", (0, 0), distance_feet=60, open_doors=("3,1:north",))
        area = rectangle(2, 1, 4, 3)
        _, free = choose_anchors(field, (0, 0), Direction.EAST, distance_feet=60)
        _, keyed = choose_anchors(field, (0, 0), Direction.EAST, distance_feet=60, area_cells=area)
        assert field.cell_of(free) not in area
        assert field.cell_of(keyed) in area
        # An area the party can't see into gives the anchor up to the rest of the field.
        _, unseen = choose_anchors(field, (0, 0), Direction.EAST, distance_feet=60, area_cells=((50, 50),))
        assert unseen == free

    def test_a_closet_puts_the_monsters_in_the_party_cell(self):
        level = LevelSpec(number=1, width=2, height=1, edges={"1,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec())})
        field = derive_field(level, "crypt", (0, 0), distance_feet=30)
        # The square of the party's cell nearest 30 feet away is the diagonal one, at 7 feet.
        assert choose_anchors(field, (0, 0), Direction.EAST, distance_feet=30) == ((1, 0), (0, 1))

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({"field": None}, "DerivedField"),
            ({"party_cell": (9, 9)}, "isn't a cell of the field"),
            ({"facing": "up"}, "Direction"),
            ({"distance_feet": -5}, "distance_feet"),
            ({"area_cells": 3}, "collection"),
            ({"area_cells": ((1,),)}, "pair of whole numbers"),
        ],
    )
    def test_refuses(self, arguments, message):
        call = {"field": self.room(), "party_cell": (2, 2), "facing": Direction.NORTH, "distance_feet": 20} | arguments
        with pytest.raises(ValueError, match=message):
            choose_anchors(call.pop("field"), call.pop("party_cell"), call.pop("facing"), **call)

    def test_refuses_a_cell_the_flood_didnt_take(self):
        field = derive_field(side_room_level(DoorSpec()), "crypt", (0, 0), distance_feet=10)
        # (5, 0) is outside the field's rectangle; the side room cells aren't in it either.
        with pytest.raises(ValueError, match="isn't a cell of the field"):
            choose_anchors(field, (5, 0), Direction.NORTH, distance_feet=10)
        level = LevelSpec(number=1, width=3, height=2, edges=run([(0, 0), (1, 0), (1, 1), (2, 1)]))
        field = derive_field(level, "crypt", (0, 0), distance_feet=0)
        with pytest.raises(ValueError, match="isn't a cell of the field"):
            choose_anchors(field, (0, 1), Direction.NORTH, distance_feet=10)


def path_costs(field: Battlefield, start: tuple[int, int]) -> dict[tuple[int, int], float]:
    """The fewest movement points from `start` to every square, by a search written here from the step rule."""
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

    costs: dict[tuple[int, int], float] = {start: 0}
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
                step_cost = cost + (3 if dx and dy else 2)
                if step_cost < costs.get(there, math.inf):
                    costs[there] = step_cost
                    heapq.heappush(queue, (step_cost, there))
    return collections.defaultdict(lambda: math.inf, costs)


def squares(placement: Placement) -> list[tuple[str, tuple[int, int]]]:
    return [(placed.id, placed.square) for placed in placement.placed]


class TestPlacement:
    def test_ranks_of_two_behind_the_anchor_in_marching_order(self):
        field = Battlefield(width=6, height=12)
        placement = place_combatants(field, (2, 6), (2, 1), ("a", "b", "c", "d", "e"), (), columns=2)
        assert squares(placement) == [("a", (2, 6)), ("b", (3, 6)), ("c", (2, 7)), ("d", (3, 7)), ("e", (2, 8))]
        assert {placed.facing for placed in placement.placed} == {Facing.NORTH}

    def test_no_columns_stands_as_many_abreast_as_the_space_allows(self):
        field = Battlefield(width=6, height=12)
        placement = place_combatants(field, (2, 6), (2, 1), ("a", "b", "c", "d", "e", "f", "g"), ())
        assert squares(placement) == [
            ("a", (2, 6)),
            ("b", (3, 6)),
            ("c", (1, 6)),
            ("d", (4, 6)),
            ("e", (0, 6)),
            ("f", (5, 6)),
            ("g", (2, 7)),
        ]

    def test_columns_widens_the_rank_right_then_left(self):
        field = Battlefield(width=6, height=12)
        placement = place_combatants(field, (2, 6), (2, 1), ("a", "b", "c", "d"), (), columns=3)
        assert squares(placement) == [("a", (2, 6)), ("b", (3, 6)), ("c", (1, 6)), ("d", (2, 7))]
        # Facing south, right is west.
        placement = place_combatants(field, (2, 6), (2, 11), ("a", "b"), (), columns=2)
        assert squares(placement) == [("a", (2, 6)), ("b", (1, 6))]

    def test_members_beyond_the_columns_widen_the_ranks_behind_the_anchor(self):
        field = Battlefield(width=4, height=3)
        members = ("a", "b", "c", "d", "e", "f", "g", "h", "i")
        placement = place_combatants(field, (1, 1), (1, 0), members, (), columns=2)
        # Ranks of 2 in rows 1 and 2, then the rest of row 1 and of row 2, from the anchor's file outward. Row 0 is
        # ahead of the anchor, so nobody stands there, and the ninth member is unplaced.
        assert squares(placement) == [
            ("a", (1, 1)),
            ("b", (2, 1)),
            ("c", (1, 2)),
            ("d", (2, 2)),
            ("e", (0, 1)),
            ("f", (3, 1)),
            ("g", (0, 2)),
            ("h", (3, 2)),
        ]
        assert placement.unplaced == ("i",)

    def test_the_party_never_runs_past_the_monsters_anchor(self):
        members = tuple(f"m{n}" for n in range(8))
        placement = place_combatants(
            Battlefield(width=10, height=10), (0, 5), (2, 5), members, (("g", ("o1", "o2", "o3")),)
        )
        party = [placed.square for placed in placement.placed if placed.group_id is None]
        assert len(party) == 8
        assert all(square[0] == 0 for square in party)
        assert all(placed.square[0] >= 2 for placed in placement.placed if placed.group_id is not None)

    def test_a_corridor_doesnt_start_the_party_in_melee(self):
        placement = place_combatants(Battlefield(width=6, height=1), (0, 0), (3, 0), ("a", "b"), (("g", ("o1", "o2")),))
        assert squares(placement) == [("a", (0, 0)), ("o1", (3, 0)), ("o2", (2, 0))]
        assert placement.unplaced == ("b",)

    def test_many_monsters_keep_to_their_ground(self):
        field = Battlefield(width=9, height=7)
        monsters = tuple(f"o{n}" for n in range(30))
        placement = place_combatants(field, (4, 5), (4, 1), ("a", "b", "c", "d"), (("g", monsters),))
        party_costs = path_costs(field, (4, 5))
        monster_costs = path_costs(field, (4, 1))
        for placed in placement.placed:
            if placed.group_id is None:
                assert party_costs[placed.square] <= monster_costs[placed.square]
            else:
                assert monster_costs[placed.square] < party_costs[placed.square]

    def test_monsters_fill_by_path_not_across_a_wall(self):
        walls = tuple(f"{x},3:north" for x in range(19))
        field = Battlefield(width=20, height=6, walls=walls)
        placement = place_combatants(field, (0, 5), (0, 2), ("a", "b"), (("g", tuple(f"o{n}" for n in range(6))),))
        assert all(placed.square[1] <= 2 for placed in placement.placed if placed.group_id is not None)
        assert all(placed.square[1] >= 3 for placed in placement.placed if placed.group_id is None)

    def test_a_u_shaped_corridor(self):
        # Two corridors along rows 0 and 1, joined only at x = 7.
        level = LevelSpec(
            number=1,
            width=8,
            height=2,
            edges=run([(x, 0) for x in range(8)]) | run([(x, 1) for x in range(8)]) | run([(7, 0), (7, 1)]),
        )
        field = derive_field(level, "crypt", (0, 0), distance_feet=150)
        costs = path_costs(field.battlefield, (7, 0))
        monsters = tuple(f"o{n}" for n in range(10))
        placement = place_combatants(field.battlefield, (1, 0), (7, 0), ("a", "b", "c"), (("g", monsters),), columns=3)
        foes = [placed.square for placed in placement.placed if placed.group_id is not None]
        assert len(foes) == 10
        assert (7, 2) not in foes
        assert max(costs[square] for square in foes) <= 5
        assert all(placed.square[1] <= 1 for placed in placement.placed)

    def test_monster_squares_limit_where_monsters_stand(self):
        field = Battlefield(width=9, height=9)
        room = {(x, y) for x in range(3, 6) for y in range(0, 2)}
        placement = place_combatants(
            field, (4, 8), (4, 1), (), (("g", tuple(f"o{n}" for n in range(8))),), monster_squares=room | {(20, 20)}
        )
        assert {placed.square for placed in placement.placed} == room
        assert placement.unplaced == ("o6", "o7")

    def test_monsters_spiral_from_the_side_toward_the_party_clockwise(self):
        field = Battlefield(width=9, height=9)
        placement = place_combatants(field, (4, 8), (4, 4), (), (("g", ("1", "2", "3", "4", "5")),))
        # Toward the party is south; then clockwise: west, north, east, by walking cost first.
        assert squares(placement) == [("1", (4, 4)), ("2", (4, 5)), ("3", (3, 4)), ("4", (4, 3)), ("5", (5, 4))]
        assert all(placed.group_id == "g" for placed in placement.placed)
        assert placement.placed[0].facing is Facing.SOUTH

    def test_groups_fill_in_order(self):
        field = Battlefield(width=9, height=9)
        placement = place_combatants(field, (4, 8), (4, 4), (), (("a", ("a1",)), ("b", ("b1", "b2"))))
        assert [(placed.id, placed.group_id) for placed in placement.placed] == [("a1", "a"), ("b1", "b"), ("b2", "b")]

    def test_nobody_stands_where_their_anchor_cant_reach(self):
        # A wall across the map splits it; the monsters' side is the north part.
        walls = tuple(edge_key((x, 4), Facing.NORTH) for x in range(4))
        field = Battlefield(width=4, height=8, walls=walls, blocked=((0, 1),))
        members = tuple(f"m{i}" for i in range(20))
        monsters = tuple(f"o{i}" for i in range(20))
        placement = place_combatants(field, (1, 6), (1, 2), members, (("g", monsters),))
        party = {placed.square for placed in placement.placed if placed.group_id is None}
        foes = {placed.square for placed in placement.placed if placed.group_id is not None}
        # The party keeps to its rank and the rows behind it; the monsters have the whole north part.
        assert party == {(x, y) for x in range(4) for y in (6, 7)}
        assert foes == {(x, y) for x in range(4) for y in range(4)} - {(0, 1)}
        assert placement.unplaced == members[8:] + monsters[15:]

    def test_monsters_never_walk_through_the_party(self):
        field = Battlefield(width=8, height=1)
        placement = place_combatants(field, (3, 0), (1, 0), ("a",), (("g", ("1", "2", "3")),))
        assert squares(placement) == [("a", (3, 0)), ("1", (1, 0)), ("2", (0, 0))]
        assert placement.unplaced == ("3",)

    def test_an_empty_party_still_keeps_its_ground(self):
        field = Battlefield(width=3, height=1)
        placement = place_combatants(field, (2, 0), (0, 0), (), (("g", ("1", "2")),))
        assert squares(placement) == [("1", (0, 0))]
        assert placement.unplaced == ("2",)

    def test_the_same_arguments_give_the_same_placement(self):
        field = Battlefield(width=10, height=10, blocked=((5, 5), (4, 5)))
        args = (field, (1, 1), (8, 8), ("a", "b", "c"), (("g", ("x", "y")),))
        assert place_combatants(*args) == place_combatants(*args)

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({"battlefield": None}, "Battlefield"),
            ({"party_anchor": (9, 0)}, "off the 4 by 4"),
            ({"monster_anchor": (1, 1)}, "blocked"),
            ({"monster_anchor": (0, 0)}, "same square"),
            ({"member_ids": "abc"}, "collection"),
            ({"member_ids": ("a", "a")}, "appears twice"),
            ({"member_ids": ("a", "")}, "non-empty string"),
            ({"groups": (("g", ("a",)),)}, "appears twice"),
            ({"groups": (("g", ("x",)), ("g", ("y",)))}, "group id 'g' appears twice"),
            ({"groups": (("g",),)}, "pair"),
            ({"groups": ((1, ("x",)),)}, "group id"),
            ({"columns": 0}, "columns"),
            ({"columns": True}, "columns"),
            ({"monster_squares": 5}, "collection"),
            ({"monster_squares": ((1,),)}, "pair of whole numbers"),
        ],
    )
    def test_refuses(self, arguments, message):
        call = {
            "battlefield": Battlefield(width=4, height=4, blocked=((1, 1),)),
            "party_anchor": (0, 0),
            "monster_anchor": (3, 3),
            "member_ids": ("a",),
            "groups": (),
        } | arguments
        with pytest.raises(ValueError, match=message):
            place_combatants(
                call.pop("battlefield"),
                call.pop("party_anchor"),
                call.pop("monster_anchor"),
                call.pop("member_ids"),
                call.pop("groups"),
                **call,
            )


class TestOpenField:
    def test_every_boundary_edge_is_an_exit(self):
        field = open_field()
        grid = field.battlefield
        assert OPEN_FIELD_FEET == 120
        assert (grid.width, grid.height, grid.origin) == (37, 25, (0, 0))
        assert (field.party_anchor, field.monster_anchor) == ((6, 12), (36, 12)), "later groups come on at the edge"
        assert grid.walls == grid.blocked == ()
        assert len(grid.exits) == 124
        assert set(grid.exits) == {f"{x},{y}:north" for x in range(37) for y in (0, 25)} | {
            f"{x},{y}:west" for y in range(25) for x in (0, 37)
        }
        with pytest.raises(ValueError, match="open_field"):
            place_on_open_field(field.model_copy(update={"party_anchor": (5, 12)}), (), ())

    @pytest.mark.parametrize(("gap", "column"), [(0, 7), (5, 7), (6, 8), (60, 18), (120, 30)])
    def test_group_forms_at_its_gap_rounded_up(self, gap, column):
        assert open_field_square(gap) == (column, 12)
        placement = place_on_open_field(open_field(), ("a",), (("wolves", gap, ("wolf",)),))
        assert squares(placement) == [("a", (6, 12)), ("wolf", (column, 12))]
        assert placement.placed[1].facing is Facing.WEST
        assert placement.unplaced == ()

    @pytest.mark.parametrize(
        ("columns", "expected"),
        [
            (1, [(6, 12), (5, 12), (4, 12), (3, 12)]),
            (2, [(6, 12), (6, 13), (5, 12), (5, 13)]),
            (3, [(6, 12), (6, 13), (6, 11), (5, 12)]),
        ],
    )
    def test_party_faces_east_in_the_order_given(self, columns, expected):
        members = ("d", "c", "b", "a")
        groups = (("wolves", 0, tuple(f"w{i}" for i in range(12))),)
        placement = place_on_open_field(open_field(), members, groups, columns=columns)
        assert squares(placement)[: len(members)] == list(zip(members, expected, strict=True))
        assert all(entry.facing is Facing.EAST for entry in placement.placed[: len(members)])
        assert all(entry.square[0] > 6 for entry in placement.placed[len(members) :])

    def test_nearer_group_takes_the_farther_groups_square_first(self):
        groups = (("far", 10, ("f",)), ("near", 5, ("n1", "n2", "n3")))
        placement = place_on_open_field(open_field(), ("a",), groups)
        assert squares(placement) == [
            ("a", (6, 12)),
            ("n1", (7, 12)),
            ("n2", (7, 11)),
            ("n3", (8, 12)),
            ("f", (8, 11)),
        ]
        assert placement.placed[2].facing is Facing.SOUTHWEST

    def test_equal_gaps_take_free_squares_in_encounter_order(self):
        groups = (("wolves", 60, ("w",)), ("bears", 60, ("b1", "b2")))
        placement = place_on_open_field(open_field(), ("a",), groups)
        assert squares(placement) == [("a", (6, 12)), ("w", (18, 12)), ("b1", (17, 12)), ("b2", (18, 11))]
        assert [entry.group_id for entry in placement.placed] == [None, "wolves", "bears", "bears"]

    def test_monsters_wait_when_their_side_is_full(self):
        field = open_field()
        # Column 18 is as far from the group's square as from the party's anchor, leaving columns 19 through 36.
        monsters = tuple(f"m{i}" for i in range(452))
        placement = place_on_open_field(field, (), (("horde", 120, monsters),))
        occupied = [entry.square for entry in placement.placed]
        assert len(occupied) == len(set(occupied)) == 450
        assert all(square[0] > 18 and field.battlefield.in_bounds(square) for square in occupied)
        assert placement.unplaced == monsters[450:]

    @pytest.mark.parametrize("gap", [-1, True, 121])
    def test_refuses_invalid_gaps(self, gap):
        with pytest.raises(ValueError, match="gap_feet"):
            open_field_square(gap)


class TestEndToEnd:
    def test_a_party_meets_goblins_in_a_room_off_a_corridor(self):
        level = side_room_level(DoorSpec())
        area = rectangle(2, 1, 4, 3)
        field = derive_field(level, "crypt", (3, 0), distance_feet=20, open_doors=("3,1:north",))
        party, monsters = choose_anchors(field, (3, 0), Direction.SOUTH, distance_feet=20, area_cells=area)
        placement = place_combatants(
            field.battlefield,
            party,
            monsters,
            ("fighter", "thief", "cleric", "mage"),
            (("goblins", ("g1", "g2", "g3")),),
        )
        assert placement.unplaced == ()
        cells = {placed.id: field.cell_of(placed.square) for placed in placement.placed}
        assert cells["fighter"] == (3, 0)
        assert all(cells[goblin] in area for goblin in ("g1", "g2", "g3"))
        occupied = [placed.square for placed in placement.placed]
        assert len(occupied) == len(set(occupied))
        reach = {square for square, _ in reachable(field.battlefield, party)}
        assert set(occupied) <= reach

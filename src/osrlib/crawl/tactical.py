"""Tactical battles on a grid of 5-foot squares: the battlefield built from the dungeon map, and where everyone stands.

A tactical battle is fought on a [`Battlefield`][osrlib.core.tactical.Battlefield] of 5-foot squares, in the style of
SSI's Gold Box games, instead of on the range track that [`osrlib.crawl.battle`][osrlib.crawl.battle] uses. The
geometry of that map lives in [`osrlib.core.tactical`][osrlib.core.tactical]. This module builds the map from a dungeon
level and puts the combatants on it. Every function here is pure: it takes no session, draws no random numbers, and
changes nothing it's given, so the same arguments always give the same answer.

The functions, in the order a battle that opens uses them:

1. [`door_edges`][osrlib.crawl.tactical.door_edges] reads, from a session's
   [`DungeonState`][osrlib.crawl.dungeon.DungeonState], which doors on a level stand open and which secret doors the
   party has found.
2. [`derive_field`][osrlib.crawl.tactical.derive_field] floods out from the party's cell and turns the cells it reaches
   into a [`DerivedField`][osrlib.crawl.tactical.DerivedField]: the battlefield, the cell under its northwest square,
   its exits, and its doors.
3. [`choose_anchors`][osrlib.crawl.tactical.choose_anchors] picks the square the party forms up on and the square the
   monsters gather round, at the encounter distance.
4. [`place_combatants`][osrlib.crawl.tactical.place_combatants] puts each member and each monster on its own square,
   facing the other side. It works on any battlefield, so it also places combatants on a map your game supplies.

Each 10-foot cell of the level becomes 2 squares by 2 on the battlefield, so cell `(x, y)` covers the squares from
`(2 * (x - ox), 2 * (y - oy))` to one square east and south of it, where `(ox, oy)` is the field's
[`origin`][osrlib.crawl.tactical.DerivedField.origin]. Doors are named the way the session names them, by
[`edge_key`][osrlib.crawl.dungeon.edge_key] within a level and by [`edge_ref`][osrlib.crawl.dungeon.edge_ref] in a
record a save keeps.

Each function checks its arguments first and raises `ValueError` for one it can't use, so it never returns an answer
built on a bad argument. Every result that lists several things is a tuple in a documented order, never a set.

Typical usage:

```python
from osrlib.crawl.dungeon import Direction, Edge, EdgeKind, LevelSpec
from osrlib.crawl.tactical import choose_anchors, derive_field, place_combatants

# A corridor 6 cells long, running east from the party's cell.
corridor = LevelSpec(
    number=1,
    width=6,
    height=1,
    entrance=(0, 0),
    edges={f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 6)},
)
field = derive_field(corridor, "crypt", (0, 0), distance_feet=30)
print(field.battlefield.width, field.battlefield.height)
# 12 2

party_anchor, monster_anchor = choose_anchors(field, (0, 0), Direction.EAST, distance_feet=30)
print(party_anchor, monster_anchor)
# (1, 0) (7, 0)

placement = place_combatants(
    field.battlefield, party_anchor, monster_anchor, ("fighter", "thief", "cleric"), (("goblins", ("g1", "g2")),)
)
print([(placed.id, placed.square) for placed in placement.placed])
# [('fighter', (1, 0)), ('thief', (1, 1)), ('cleric', (0, 0)), ('g1', (7, 0)), ('g2', (6, 0))]
print(placement.placed[0].facing.value, placement.placed[3].facing.value)
# east west
```
"""

import heapq
import re
from collections.abc import Collection, Iterable, Mapping
from typing import Any, Self

from pydantic import ConfigDict, Field, model_validator

from osrlib.core import tactical as _kernel
from osrlib.core.frozen import _Model
from osrlib.core.tactical import Battlefield, Facing, Square
from osrlib.crawl.dungeon import Direction, DungeonState, EdgeKind, LevelSpec, Position, edge_key, edge_ref, step

__all__ = [
    "CORRIDOR_MARGIN_FEET",
    "DerivedField",
    "FieldDoor",
    "FieldExit",
    "PlacedCombatant",
    "Placement",
    "choose_anchors",
    "derive_field",
    "door_edges",
    "place_combatants",
]

CORRIDOR_MARGIN_FEET = 30
"""How much farther than the distance it's asked for the flood in
[`derive_field`][osrlib.crawl.tactical.derive_field] runs along a corridor, in feet.

The margin leaves room behind the monsters' anchor at the encounter distance for the rest of their group to stand, and
room behind the party for its back ranks."""

_CELL_FEET = 10
_WINDOW_CELLS = _kernel.MAX_BATTLEFIELD_SIDE // 2
"""The most cells a derived field spans in either direction, so the field fits the largest battlefield."""
_DEFAULT_COLUMNS = 2

_OPEN, _OPEN_DOOR, _CLOSED_DOOR, _WALL = range(4)
_LEVEL_EDGE_KEY = re.compile(r"(0|[1-9][0-9]*),(0|[1-9][0-9]*):(north|west)")
_CLOCKWISE = tuple(Facing)
_SIDE = {
    Direction.NORTH: Facing.NORTH,
    Direction.EAST: Facing.EAST,
    Direction.SOUTH: Facing.SOUTH,
    Direction.WEST: Facing.WEST,
}
# The square of a cell the party's anchor is, by the party's facing: the front square on the party's left.
_FRONT_LEFT = {
    Direction.NORTH: (0, 0),
    Direction.EAST: (1, 0),
    Direction.SOUTH: (1, 1),
    Direction.WEST: (0, 1),
}


class FieldExit(_Model):
    """A way off a derived battlefield: an edge where the flood that built the field stopped at open floor.

    The [`derive_field`][osrlib.crawl.tactical.derive_field] flood stops along a corridor at the distance it was asked
    to cover, and at the edge of the largest field that fits. Where it stops, the open edge between the last cell it
    took and the next cell becomes an exit. A combatant leaves the battle by crossing either of the exit's two square
    edges, which are in the battlefield's [`exits`][osrlib.core.tactical.Battlefield.exits].

    Attributes:
        cell: The cell on the field beside the exit.
        direction: The way out, from `cell`.
        square_edges: The two square edges the exit covers.
    """

    model_config = ConfigDict(frozen=True)

    cell: Position
    """The level cell on the field beside the exit, `(x, y)` on the level's grid."""
    direction: Direction
    """The direction from `cell` across the exit, off the field. Fleeing through this exit leaves the cell this way."""
    square_edges: tuple[str, str]
    """The exit's two square edges on the battlefield, as keys from [`edge_key`][osrlib.core.tactical.edge_key],
    in the battlefield's edge order."""


class FieldDoor(_Model):
    """A door on a derived battlefield, recorded so that a later change to the field can open or close it.

    A closed door is a wall on the battlefield, and an open door is open floor. Opening a closed door means removing
    both of its square edges from the battlefield's walls with
    [`Battlefield.without_wall`][osrlib.core.tactical.Battlefield.without_wall], and closing an open one means adding
    them with [`Battlefield.with_wall`][osrlib.core.tactical.Battlefield.with_wall]. A square edge on the battlefield's
    boundary is a wall without being listed, so only the listed ones change.

    Attributes:
        edge_ref: The door's reference in the session's door records.
        cell: The cell on the field that the door is named from.
        direction: The side of `cell` the door is on.
        square_edges: The door's two square edges.
    """

    model_config = ConfigDict(frozen=True)

    edge_ref: str
    """The door's [`edge_ref`][osrlib.crawl.dungeon.edge_ref], the key of its
    [`DoorState`][osrlib.crawl.dungeon.DoorState] in [`DungeonState.doors`][osrlib.crawl.dungeon.DungeonState.doors]."""
    cell: Position
    """A level cell on the field beside the door. For a door with the field on one side only, it's the cell on the
    field. For a door with field cells on both sides, it's the cell whose north or west side the door is, as
    `edge_ref` names it."""
    direction: Direction
    """The side of `cell` the door stands on. For a door with the field on one side only, it points off the field."""
    square_edges: tuple[str, str]
    """The door's two square edges on the battlefield, as keys from [`edge_key`][osrlib.core.tactical.edge_key], in
    the battlefield's edge order."""


class DerivedField(_Model):
    """A battlefield built from a dungeon level, with what ties its squares back to the level's cells.

    [`derive_field`][osrlib.crawl.tactical.derive_field] returns one. Each cell of the level becomes 2 squares by 2,
    and the battlefield's northwest square is the northwest square of the cell at `origin`. A cell inside the field's
    rectangle that the flood didn't reach is 4 blocked squares. Call
    [`cell_of`][osrlib.crawl.tactical.DerivedField.cell_of] and
    [`squares_of`][osrlib.crawl.tactical.DerivedField.squares_of] to go between squares and cells.

    The model is frozen and round-trips through JSON, so a saved battle can store it.

    Attributes:
        battlefield: The map the battle is fought on.
        origin: The level cell under the battlefield's northwest square.
        dungeon_id: The dungeon the level belongs to.
        level_number: The level's number.
        exits: The ways off the field across open floor.
        door_exits: The closed doors on the field's edge.
        closed_doors: The closed doors between two cells of the field.
        open_doors: The open doors between two cells of the field.

    Raises:
        pydantic.ValidationError: If the battlefield's width or height is odd, or a record's square edges don't match
            the battlefield: an exit's edges aren't among its exits, a closed door's edges aren't walls, or an open
            door's edges are walls.
    """

    model_config = ConfigDict(frozen=True)

    battlefield: Battlefield
    """The map the battle is fought on. Its width and height are even, two squares to each cell."""
    origin: Position
    """The level cell whose northwest square is the battlefield's square `(0, 0)`."""
    dungeon_id: str = Field(min_length=1)
    """The id of the dungeon the level belongs to, as the door references name it."""
    level_number: int = Field(ge=1)
    """The number of the level the field was built from."""
    exits: tuple[FieldExit, ...] = ()
    """The ways off the field across open floor or an open door, ordered by cell, `y` then `x`, then by direction:
    north, east, south, west. Their square edges are the battlefield's `exits`."""
    door_exits: tuple[FieldDoor, ...] = ()
    """The closed doors on the field's edge, with the field on one side only, in the order of `exits`. Each is a wall
    on the battlefield for now, and not one of its exits."""
    closed_doors: tuple[FieldDoor, ...] = ()
    """The closed doors with field cells on both sides, each a wall on the battlefield, in the order of `exits` by the
    cell that names the door."""
    open_doors: tuple[FieldDoor, ...] = ()
    """The open doors with field cells on both sides, each open floor on the battlefield, in the order of
    `closed_doors`."""

    @model_validator(mode="after")
    def _records_match_the_map(self) -> Self:
        field = self.battlefield
        if field.width % 2 or field.height % 2:
            raise ValueError(f"a derived field is whole cells, but its battlefield is {field.width} by {field.height}")
        exits = set(field.exits)
        walls = set(field.walls)
        for record in self.exits:
            if not exits.issuperset(record.square_edges):
                raise ValueError(f"the exit from {record.cell} to the {record.direction} isn't among the exits")
        for record in (*self.door_exits, *self.closed_doors):
            if not all(key in walls or _on_boundary(field, key) for key in record.square_edges):
                raise ValueError(f"the closed door {record.edge_ref!r} isn't a wall on the battlefield")
        for record in self.open_doors:
            if walls.intersection(record.square_edges):
                raise ValueError(f"the open door {record.edge_ref!r} is a wall on the battlefield")
        return self

    def cell_of(self, square: Square) -> Position:
        """Return the level cell a square of the battlefield belongs to.

        Args:
            square: A square on the battlefield, blocked or not.

        Returns:
            The cell, `(x, y)` on the level's grid.

        Raises:
            ValueError: If `square` isn't a pair of whole numbers, or is off the battlefield.

        Examples:
            ```python
            from osrlib.crawl.dungeon import Edge, EdgeKind, LevelSpec
            from osrlib.crawl.tactical import derive_field

            hall = LevelSpec(number=1, width=3, height=1, edges={"1,0:west": Edge(kind=EdgeKind.OPEN)})
            field = derive_field(hall, "crypt", (1, 0), distance_feet=10)
            print(field.origin, field.cell_of((3, 1)))
            # (0, 0) (1, 0)
            ```
        """
        x, y = _square_on(self.battlefield, square, "square")
        return (self.origin[0] + x // 2, self.origin[1] + y // 2)

    def squares_of(self, cell: Position) -> tuple[Square, Square, Square, Square]:
        """Return the four squares a level cell covers on the battlefield, ordered by `y`, then by `x`.

        Args:
            cell: A level cell inside the field's rectangle, whether the flood reached it or not.

        Returns:
            The northwest, northeast, southwest, and southeast squares of the cell.

        Raises:
            ValueError: If `cell` isn't a pair of whole numbers, or is outside the field's rectangle.
        """
        x, y = _pair(cell, "cell")
        rx, ry = 2 * (x - self.origin[0]), 2 * (y - self.origin[1])
        if not (0 <= rx < self.battlefield.width and 0 <= ry < self.battlefield.height):
            raise ValueError(f"the cell {(x, y)} is outside the field, which starts at {self.origin}")
        return ((rx, ry), (rx + 1, ry), (rx, ry + 1), (rx + 1, ry + 1))


class PlacedCombatant(_Model):
    """Where one combatant stands at the start of a tactical battle, and which way it faces.

    Attributes:
        id: The combatant's id.
        group_id: The monster group it belongs to, or `None` for a party member.
        square: Its square.
        facing: The way it faces.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    """The member's or monster's id, as passed to [`place_combatants`][osrlib.crawl.tactical.place_combatants]."""
    group_id: str | None = None
    """The id of the monster group the combatant belongs to, or `None` for a party member."""
    square: Square
    """The square the combatant stands on."""
    facing: Facing
    """The way the combatant faces: toward the other side's anchor."""


class Placement(_Model):
    """Where everyone stands at the start of a tactical battle.

    [`place_combatants`][osrlib.crawl.tactical.place_combatants] returns one.

    Attributes:
        placed: The combatants that have a square.
        unplaced: The combatants that didn't fit.
    """

    model_config = ConfigDict(frozen=True)

    placed: tuple[PlacedCombatant, ...] = ()
    """The combatants that have a square: the members in marching order, then the monsters group by group, each group
    in its order. No two share a square."""
    unplaced: tuple[str, ...] = ()
    """The ids of the combatants that didn't fit, in the same order: members first, then monsters."""


def door_edges(state: DungeonState, dungeon_id: str, level: LevelSpec) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return which doors on a level stand open, and which secret doors on it the party has found.

    Pass the two results to [`derive_field`][osrlib.crawl.tactical.derive_field] as `open_doors` and
    `known_secret_doors`. A door is open when its [`DoorState`][osrlib.crawl.dungeon.DoorState] says so, or, for a door
    play hasn't touched yet, when its [`DoorSpec`][osrlib.crawl.dungeon.DoorSpec] sets `starts_open`. This is the same
    reading the player view makes. A secret door is found when its state's `discovered` is true.

    Args:
        state: The session's [`GameSession.dungeon_state`][osrlib.crawl.session.GameSession.dungeon_state]. The call
            reads it and changes nothing.
        dungeon_id: The id of the dungeon the level belongs to.
        level: The level.

    Returns:
        The [`edge_key`][osrlib.crawl.dungeon.edge_key] of every open door, then the `edge_key` of every found secret
        door, each tuple ordered by the key's `y`, then its `x`, with `north` before `west`. A door on the level's
        boundary, which the session treats as a wall, isn't in either.

    Raises:
        ValueError: If `state` isn't a `DungeonState`, `dungeon_id` isn't a non-empty string, or `level` isn't a
            `LevelSpec`.

    Examples:
        ```python
        from osrlib.crawl.dungeon import DoorSpec, DungeonState, Edge, EdgeKind, LevelSpec
        from osrlib.crawl.tactical import door_edges

        level = LevelSpec(
            number=1,
            width=3,
            height=1,
            edges={
                "1,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec(starts_open=True)),
                "2,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec(kind="secret")),
            },
        )
        state = DungeonState()
        print(door_edges(state, "crypt", level))
        # (('1,0:west',), ())

        state.door("crypt:1:2,0:west").discovered = True
        print(door_edges(state, "crypt", level))
        # (('1,0:west',), ('2,0:west',))
        ```
    """
    if not isinstance(state, DungeonState):
        raise ValueError(f"state has to be a DungeonState, got {type(state).__name__}")
    dungeon_id = _dungeon_id(dungeon_id)
    level = _level(level)
    found: list[tuple[tuple[int, int, int], str, Position, Direction]] = []
    for key, edge in level.edges.items():
        if edge.kind is not EdgeKind.DOOR:
            continue
        match = _LEVEL_EDGE_KEY.fullmatch(key)
        if match is None:
            continue
        cell = (int(match[1]), int(match[2]))
        direction = Direction.NORTH if match[3] == "north" else Direction.WEST
        if not level.in_bounds(cell) or not level.in_bounds(step(cell, direction)):
            continue
        found.append(((cell[1], cell[0], 0 if direction is Direction.NORTH else 1), key, cell, direction))
    open_doors: list[str] = []
    known: list[str] = []
    for _, key, cell, direction in sorted(found):
        door = level.edges[key].door
        assert door is not None
        record = state.doors.get(edge_ref(dungeon_id, level.number, cell, direction))
        if (record.open if record is not None else door.starts_open) is True:
            open_doors.append(key)
        if door.kind == "secret" and record is not None and record.discovered:
            known.append(key)
    return tuple(open_doors), tuple(known)


def derive_field(
    level: LevelSpec,
    dungeon_id: str,
    party_cell: Position,
    *,
    distance_feet: int,
    open_doors: Collection[str] = (),
    known_secret_doors: Collection[str] = (),
) -> DerivedField:
    """Build the battlefield for a fight from the dungeon map around the party.

    The field is the cells a flood from the party's cell reaches. The flood crosses open edges and open doors, and
    never a wall, a closed door, or the side of a cell that a passage leaves by. It takes a keyed room
    ([`AreaSpec`][osrlib.crawl.dungeon.AreaSpec]) whole: once it enters a cell of an area, it takes every cell of the
    area it can reach from there without leaving the area, however far. Outside rooms it runs along corridors for
    `distance_feet` plus [`CORRIDOR_MARGIN_FEET`][osrlib.crawl.tactical.CORRIDOR_MARGIN_FEET], counted in 10-foot steps
    along the way it walks, and stops there. The field never spans more than 64 cells either way, so its battlefield
    fits [`MAX_BATTLEFIELD_SIDE`][osrlib.core.tactical.MAX_BATTLEFIELD_SIDE]. That window starts 32 cells west and
    north of the party's cell, moved as little as it takes to stay on the level, and the flood takes nothing outside
    it, even of a room.

    The battlefield is the smallest rectangle of cells that holds what the flood took, at 2 squares by 2 to a cell. In
    that rectangle:

    - A cell the flood didn't take is 4 blocked squares.
    - A wall or a closed door between two cells of the field is a wall on both square edges it covers.
    - Where the flood stopped at an open edge or an open door, both square edges are a
      [`FieldExit`][osrlib.crawl.tactical.FieldExit] and in the battlefield's `exits`.
    - A closed door on the field's edge is a door exit, recorded in `door_exits` and a wall on the battlefield for now.
    - A secret door the party hasn't found is a wall, with no door record and no exit, as the player view shows it.
    - A passage's side is a wall, and stairs, trapdoors, and chutes are floor. A transition isn't an exit.

    Args:
        level: The level the party is on.
        dungeon_id: The id of the dungeon the level belongs to, for the door references.
        party_cell: The party's cell. It's on the field whatever else the flood takes.
        distance_feet: How far from the party the field has to reach along a corridor, such as the encounter distance.
            0 or more.
        open_doors: The [`edge_key`][osrlib.crawl.dungeon.edge_key] of every door on the level that stands open, as
            [`door_edges`][osrlib.crawl.tactical.door_edges] returns them. A key that isn't a door is ignored.
        known_secret_doors: The `edge_key` of every secret door the party has found. A normal door needs no entry.

    Returns:
        The field.

    Raises:
        ValueError: If `level` isn't a `LevelSpec`, `dungeon_id` isn't a non-empty string, `party_cell` isn't a cell on
            the level, `distance_feet` isn't a whole number of 0 or more, or `open_doors` or `known_secret_doors` isn't
            a collection of level edge keys like `"1,0:west"`.

    Examples:
        ```python
        from osrlib.crawl.dungeon import AreaSpec, DoorSpec, Edge, EdgeKind, LevelSpec
        from osrlib.crawl.tactical import derive_field

        # A corridor cell west of a 2-cell room, behind a door that stands open.
        level = LevelSpec(
            number=1,
            width=3,
            height=1,
            edges={
                "1,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec()),
                "2,0:west": Edge(kind=EdgeKind.OPEN),
            },
            areas=(AreaSpec(id="1", cells=((1, 0), (2, 0))),),
        )
        field = derive_field(level, "crypt", (0, 0), distance_feet=0, open_doors=("1,0:west",))
        print(field.battlefield.width, [door.edge_ref for door in field.open_doors])
        # 6 ['crypt:1:1,0:west']

        shut = derive_field(level, "crypt", (0, 0), distance_feet=0)
        print(shut.battlefield.width, [door.square_edges for door in shut.door_exits])
        # 2 [('2,0:west', '2,1:west')]
        ```
    """
    level = _level(level)
    dungeon_id = _dungeon_id(dungeon_id)
    start = _pair(party_cell, "party_cell")
    if not level.in_bounds(start):
        raise ValueError(f"party_cell {start} is off the {level.width} by {level.height} level")
    if type(distance_feet) is not int or distance_feet < 0:
        raise ValueError(f"distance_feet has to be a whole number of 0 or more, got {distance_feet!r}")
    opened = _level_keys(open_doors, "open_doors")
    known = _level_keys(known_secret_doors, "known_secret_doors")

    left = min(max(start[0] - _WINDOW_CELLS // 2, 0), max(level.width - _WINDOW_CELLS, 0))
    top = min(max(start[1] - _WINDOW_CELLS // 2, 0), max(level.height - _WINDOW_CELLS, 0))
    right, bottom = min(left + _WINDOW_CELLS, level.width), min(top + _WINDOW_CELLS, level.height)

    def in_window(cell: Position) -> bool:
        return left <= cell[0] < right and top <= cell[1] < bottom

    passages = frozenset(
        edge_key(transition.position, transition.side)
        for transition in level.transitions
        if transition.kind == "passage" and transition.side is not None
    )

    def kind(cell: Position, direction: Direction) -> int:
        key = edge_key(cell, direction)
        if key in passages:
            return _WALL
        edge = level.edge(cell, direction)
        if edge.kind is EdgeKind.OPEN:
            return _OPEN
        if edge.kind is EdgeKind.DOOR:
            assert edge.door is not None
            if edge.door.kind == "secret" and key not in known:
                return _WALL
            return _OPEN_DOOR if key in opened else _CLOSED_DOOR
        return _WALL

    area_of: dict[Position, int] = {}
    for index, area in enumerate(level.areas):
        for cell in area.cells:
            if in_window(cell) and level.in_bounds(cell):
                area_of.setdefault(cell, index)

    reach = (distance_feet + CORRIDOR_MARGIN_FEET + _CELL_FEET - 1) // _CELL_FEET
    taken: set[Position] = set()
    whole_rooms: set[Position] = set()
    best = {start: 0}
    queue = [(0, start[1], start[0])]
    while queue:
        cost, y, x = heapq.heappop(queue)
        cell = (x, y)
        if cell in taken or cost > best[cell] or (cost > reach and cell not in whole_rooms):
            continue
        taken.add(cell)
        room = area_of.get(cell)
        if room is not None and cell not in whole_rooms:
            whole_rooms.update(_room_cells(cell, room, area_of, kind))
        for direction in Direction:
            if kind(cell, direction) in (_OPEN, _OPEN_DOOR):
                beyond = step(cell, direction)
                if in_window(beyond) and beyond not in taken and cost + 1 < best.get(beyond, cost + 2):
                    best[beyond] = cost + 1
                    heapq.heappush(queue, (cost + 1, beyond[1], beyond[0]))

    west = min(x for x, _ in taken)
    north = min(y for _, y in taken)
    east = max(x for x, _ in taken)
    south = max(y for _, y in taken)
    blocked: list[Square] = []
    walls: list[str] = []
    exit_keys: list[str] = []
    exits: list[FieldExit] = []
    door_exits: list[FieldDoor] = []
    closed_doors: list[FieldDoor] = []
    open_records: list[FieldDoor] = []
    for y in range(north, south + 1):
        for x in range(west, east + 1):
            cell = (x, y)
            rx, ry = 2 * (x - west), 2 * (y - north)
            if cell not in taken:
                blocked.extend(((rx, ry), (rx + 1, ry), (rx, ry + 1), (rx + 1, ry + 1)))
                continue
            for direction in Direction:
                beyond = step(cell, direction)
                inside = west <= beyond[0] <= east and north <= beyond[1] <= south
                edge = kind(cell, direction)
                squares = _side_edges(rx, ry, direction)
                if beyond in taken:
                    if direction in (Direction.EAST, Direction.SOUTH) or edge == _OPEN:
                        continue
                    record = FieldDoor(
                        edge_ref=edge_ref(dungeon_id, level.number, cell, direction),
                        cell=cell,
                        direction=direction,
                        square_edges=squares,
                    )
                    if edge == _OPEN_DOOR:
                        open_records.append(record)
                        continue
                    walls.extend(squares)
                    if edge == _CLOSED_DOOR:
                        closed_doors.append(record)
                elif edge in (_OPEN, _OPEN_DOOR):
                    if inside:
                        walls.extend(squares)
                    exit_keys.extend(squares)
                    exits.append(FieldExit(cell=cell, direction=direction, square_edges=squares))
                elif edge == _CLOSED_DOOR:
                    if inside:
                        walls.extend(squares)
                    door_exits.append(
                        FieldDoor(
                            edge_ref=edge_ref(dungeon_id, level.number, cell, direction),
                            cell=cell,
                            direction=direction,
                            square_edges=squares,
                        )
                    )
    battlefield = Battlefield(
        width=2 * (east - west + 1),
        height=2 * (south - north + 1),
        blocked=tuple(blocked),
        walls=tuple(walls),
        exits=tuple(exit_keys),
    )
    return DerivedField(
        battlefield=battlefield,
        origin=(west, north),
        dungeon_id=dungeon_id,
        level_number=level.number,
        exits=tuple(exits),
        door_exits=tuple(door_exits),
        closed_doors=tuple(closed_doors),
        open_doors=tuple(open_records),
    )


def choose_anchors(
    field: DerivedField,
    party_cell: Position,
    facing: Direction,
    *,
    distance_feet: int,
    area_cells: Iterable[Position] | None = None,
) -> tuple[Square, Square]:
    """Choose the square the party forms up on and the square the monsters gather round.

    The party's anchor is the front square on the party's left in its cell, for the way the party faces: the
    northwest square when it faces north, the northeast square facing east, the southeast square facing south, and the
    southwest square facing west.

    The monsters' anchor is the square, outside the party's cell, that the party's anchor has line of sight to and
    whose [`distance_feet`][osrlib.core.tactical.distance_feet] from it is nearest `distance_feet`. For a keyed
    encounter, pass the area's cells as `area_cells`, and the anchor is chosen from the squares of those cells when any
    of them qualifies. Ties go to the square most nearly in the direction the party faces, counted in 45-degree turns,
    then to the smaller `y`, then to the smaller `x`. When no square outside the party's cell qualifies, as in a closet
    with its door shut, the anchor is the square of the party's cell that best meets the same tests, so the monsters
    start beside the party.

    Args:
        field: The battlefield from [`derive_field`][osrlib.crawl.tactical.derive_field].
        party_cell: The party's cell, which is on the field.
        facing: The way the party faces.
        distance_feet: The encounter distance, 0 or more.
        area_cells: The cells of the keyed area the encounter belongs to, or `None`. A cell off the field is ignored.

    Returns:
        The party's anchor, then the monsters' anchor. They're different squares, and neither is blocked.

    Raises:
        ValueError: If `field` isn't a `DerivedField`, `party_cell` isn't a cell of the field the flood took, `facing`
            isn't a `Direction`, `distance_feet` isn't a whole number of 0 or more, or `area_cells` isn't a collection
            of cells.

    Examples:
        ```python
        from osrlib.crawl.dungeon import Direction, Edge, EdgeKind, LevelSpec
        from osrlib.crawl.tactical import choose_anchors, derive_field

        # A room 4 cells square, with the party in its northwest cell.
        edges = {f"{x},{y}:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 4) for y in range(4)}
        edges |= {f"{x},{y}:north": Edge(kind=EdgeKind.OPEN) for x in range(4) for y in range(1, 4)}
        room = LevelSpec(number=1, width=4, height=4, edges=edges)
        field = derive_field(room, "crypt", (0, 0), distance_feet=20)
        print(choose_anchors(field, (0, 0), Direction.SOUTH, distance_feet=20))
        # ((1, 1), (1, 5))
        ```
    """
    if not isinstance(field, DerivedField):
        raise ValueError(f"field has to be a DerivedField, got {type(field).__name__}")
    battlefield = field.battlefield
    cell = _pair(party_cell, "party_cell")
    try:
        own = field.squares_of(cell)
    except ValueError:
        own = ()
    if not own or own[0] in battlefield.blocked:
        raise ValueError(f"party_cell {cell} isn't a cell of the field")
    try:
        facing = Direction(facing)
    except ValueError:
        raise ValueError(f"facing has to be a Direction, got {facing!r}") from None
    if type(distance_feet) is not int or distance_feet < 0:
        raise ValueError(f"distance_feet has to be a whole number of 0 or more, got {distance_feet!r}")
    preferred: set[Square] = set()
    if area_cells is not None:
        for area_cell in _iterable(area_cells, "area_cells"):
            area_cell = _pair(area_cell, "an area cell")
            try:
                preferred.update(field.squares_of(area_cell))
            except ValueError:
                continue

    offset = _FRONT_LEFT[facing]
    rx, ry = own[0]
    anchor = (rx + offset[0], ry + offset[1])
    ahead = _CLOCKWISE.index(_SIDE[facing])

    def score(square: Square) -> tuple[int, int, int, int]:
        bearing = _CLOCKWISE.index(_kernel.facing_toward(anchor, square))
        turns = min((bearing - ahead) % 8, (ahead - bearing) % 8)
        return (abs(_kernel.distance_feet(anchor, square) - distance_feet), turns, square[1], square[0])

    candidates = [square for square in _kernel.visible_squares(battlefield, anchor) if square not in own]
    in_area = [square for square in candidates if square in preferred]
    pool = in_area or candidates or [square for square in own if square != anchor]
    return anchor, min(pool, key=score)


def place_combatants(
    battlefield: Battlefield,
    party_anchor: Square,
    monster_anchor: Square,
    member_ids: Iterable[str],
    groups: Iterable[tuple[str, Iterable[str]]],
    *,
    columns: int | None = None,
) -> Placement:
    """Put each party member and each monster on its own square of a battlefield, facing the other side.

    The party forms ranks behind its anchor, as seen from the monsters' anchor. The front rank is the row of squares
    through the party's anchor, square to the direction from it to the monsters' anchor, and each rank after it is one
    row farther back. A rank holds at most `columns` members, from the anchor's file outward: the file itself, then one
    to the right, one to the left, two to the right, and so on. The first members in marching order take the front
    rank. Once no rank behind the anchor has a free square, ranks continue ahead of the anchor, nearest first. When
    every rank holds `columns` members and members remain, as in a room too shallow for the column, the rest take the
    remaining squares of each rank, front rank first and the anchor's file outward, so no member is left off a field
    with room for it.

    The monsters fill squares in a spiral round their anchor, group by group, each group in its order. The squares go
    in order of [`distance_points`][osrlib.core.tactical.distance_points] from the anchor, then clockwise from the
    direction of the party's anchor, then by `y` and by `x`.

    Every member faces the monsters' anchor and every monster faces the party's anchor. A side stands only on squares
    it can walk to from its own anchor: not blocked, never through the other side's squares, and never on the other
    side's anchor. No two combatants share a square. Those that don't fit are left unplaced.

    Args:
        battlefield: The map, derived or supplied by your game.
        party_anchor: The square the party forms up on, such as from
            [`choose_anchors`][osrlib.crawl.tactical.choose_anchors].
        monster_anchor: The square the monsters gather round. It isn't `party_anchor`.
        member_ids: The party's member ids, in marching order.
        groups: Each monster group as a pair: its id, and its monster ids in order.
        columns: How many members stand side by side at most, as
            [`Party.columns`][osrlib.crawl.party.Party.columns] sets it. `None` means 2.

    Returns:
        The placement.

    Raises:
        ValueError: If `battlefield` isn't a `Battlefield`, an anchor isn't a square on it that a combatant can stand
            on, the anchors are the same square, an id isn't a non-empty string or appears twice among the members and
            monsters, a group id appears twice, `groups` isn't a collection of pairs, or `columns` isn't `None` or a
            whole number of 1 or more.

    Examples:
        ```python
        from osrlib.core.tactical import Battlefield
        from osrlib.crawl.tactical import place_combatants

        # A corridor 1 square wide and 8 long.
        corridor = Battlefield(width=8, height=1)
        placement = place_combatants(corridor, (2, 0), (6, 0), ("a", "b", "c", "d"), (("orcs", ("o1", "o2", "o3")),))
        print([placed.square for placed in placement.placed], placement.unplaced)
        # [(2, 0), (1, 0), (0, 0), (3, 0), (6, 0), (5, 0), (7, 0)] ()
        ```
    """
    if not isinstance(battlefield, Battlefield):
        raise ValueError(f"battlefield has to be a Battlefield, got {type(battlefield).__name__}")
    blocked = frozenset(battlefield.blocked)
    party_anchor = _standable(battlefield, blocked, party_anchor, "party_anchor")
    monster_anchor = _standable(battlefield, blocked, monster_anchor, "monster_anchor")
    if party_anchor == monster_anchor:
        raise ValueError(f"the anchors are the same square, {party_anchor}")
    if columns is not None and (type(columns) is not int or columns < 1):
        raise ValueError(f"columns has to be None or a whole number of 1 or more, got {columns!r}")
    width = _DEFAULT_COLUMNS if columns is None else columns
    seen: set[str] = set()
    members = tuple(_id(value, seen) for value in _iterable(member_ids, "member_ids"))
    group_ids: set[str] = set()
    monster_groups: list[tuple[str, tuple[str, ...]]] = []
    for group in _iterable(groups, "groups"):
        if not isinstance(group, tuple | list) or len(group) != 2:
            raise ValueError(f"each group has to be a pair of a group id and its monster ids, got {group!r}")
        group_id, monster_ids = group
        if not isinstance(group_id, str) or not group_id:
            raise ValueError(f"a group id has to be a non-empty string, got {group_id!r}")
        if group_id in group_ids:
            raise ValueError(f"the group id {group_id!r} appears twice")
        group_ids.add(group_id)
        monster_groups.append((group_id, tuple(_id(value, seen) for value in _iterable(monster_ids, "monster ids"))))

    placed: list[PlacedCombatant] = []
    unplaced: list[str] = []
    party_squares = _ranks(battlefield, party_anchor, monster_anchor, width)
    for member, square in zip(members, party_squares, strict=False):
        placed.append(PlacedCombatant(id=member, square=square, facing=_kernel.facing_toward(square, monster_anchor)))
    unplaced.extend(members[len(party_squares) :])

    taken = frozenset(combatant.square for combatant in placed) | {party_anchor}
    spiral = _spiral(battlefield, monster_anchor, party_anchor, taken)
    queue = iter(spiral)
    for group_id, monster_ids in monster_groups:
        for monster in monster_ids:
            square = next(queue, None)
            if square is None:
                unplaced.append(monster)
                continue
            placed.append(
                PlacedCombatant(
                    id=monster,
                    group_id=group_id,
                    square=square,
                    facing=_kernel.facing_toward(square, party_anchor),
                )
            )
    return Placement(placed=tuple(placed), unplaced=tuple(unplaced))


def _room_cells(entry: Position, room: int, area_of: Mapping[Position, int], kind: Any) -> set[Position]:
    """Return the cells of one area that a walk from `entry` reaches without leaving the area or the window."""
    cells = {entry}
    frontier = [entry]
    while frontier:
        cell = frontier.pop()
        for direction in Direction:
            beyond = step(cell, direction)
            if beyond not in cells and area_of.get(beyond) == room and kind(cell, direction) in (_OPEN, _OPEN_DOOR):
                cells.add(beyond)
                frontier.append(beyond)
    return cells


def _side_edges(rx: int, ry: int, direction: Direction) -> tuple[str, str]:
    """Return the two square edges along one side of the cell whose northwest square is `(rx, ry)`."""
    if direction is Direction.NORTH or direction is Direction.SOUTH:
        row = ry if direction is Direction.NORTH else ry + 1
        pair = ((rx, row), (rx + 1, row))
    else:
        column = rx if direction is Direction.WEST else rx + 1
        pair = ((column, ry), (column, ry + 1))
    side = _SIDE[direction]
    return (_kernel.edge_key(pair[0], side), _kernel.edge_key(pair[1], side))


def _on_boundary(battlefield: Battlefield, key: str) -> bool:
    """Return whether a square edge key lies on the battlefield's boundary."""
    match = _LEVEL_EDGE_KEY.fullmatch(key)
    if match is None:
        return False
    x, y = int(match[1]), int(match[2])
    return x in (0, battlefield.width) if match[3] == "west" else y in (0, battlefield.height)


def _ranks(battlefield: Battlefield, anchor: Square, enemy: Square, width: int) -> list[Square]:
    """Return the party's squares in the order marching order takes them, as `place_combatants` documents."""
    forward = _kernel.facing_toward(anchor, enemy).vector
    right = (-forward[1], forward[0])
    rows: dict[int, list[tuple[int, bool, int, int, Square]]] = {}
    for square, _ in _kernel.reachable(battlefield, anchor, blocking=(enemy,)):
        dx, dy = square[0] - anchor[0], square[1] - anchor[1]
        depth = -(dx * forward[0] + dy * forward[1])
        lateral = dx * right[0] + dy * right[1]
        rows.setdefault(depth, []).append((abs(lateral), lateral < 0, square[1], square[0], square))
    order = sorted(rows, key=lambda depth: (depth < 0, abs(depth)))
    squares: list[Square] = []
    overflow: list[Square] = []
    for depth in order:
        row = [entry[4] for entry in sorted(rows[depth])]
        squares.extend(row[:width])
        overflow.extend(row[width:])
    return squares + overflow


def _spiral(battlefield: Battlefield, anchor: Square, enemy: Square, taken: frozenset[Square]) -> list[Square]:
    """Return the monsters' squares in the order the groups take them, as `place_combatants` documents."""
    toward = _CLOCKWISE.index(_kernel.facing_toward(anchor, enemy))

    def order(square: Square) -> tuple[int, int, int, int]:
        turn = 0 if square == anchor else (_CLOCKWISE.index(_kernel.facing_toward(anchor, square)) - toward) % 8
        return (_kernel.distance_points(anchor, square), turn, square[1], square[0])

    squares = [square for square, _ in _kernel.reachable(battlefield, anchor, blocking=taken)]
    return sorted(squares, key=order)


def _standable(battlefield: Battlefield, blocked: frozenset[Square], value: object, name: str) -> Square:
    square = _square_on(battlefield, value, name)
    if square in blocked:
        raise ValueError(f"{name} {square} is blocked")
    return square


def _square_on(battlefield: Battlefield, value: object, name: str) -> Square:
    square = _pair(value, name)
    if not battlefield.in_bounds(square):
        raise ValueError(f"{name} {square} is off the {battlefield.width} by {battlefield.height} battlefield")
    return square


def _pair(value: object, name: str) -> tuple[int, int]:
    if not (isinstance(value, tuple | list) and len(value) == 2 and all(type(part) is int for part in value)):
        raise ValueError(f"{name} has to be a pair of whole numbers, got {value!r}")
    return (value[0], value[1])


def _iterable(value: object, name: str) -> Iterable[Any]:
    if isinstance(value, str | bytes | Mapping) or not isinstance(value, Iterable):
        raise ValueError(f"{name} has to be a collection, got {value!r}")
    return value


def _id(value: object, seen: set[str]) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"a combatant id has to be a non-empty string, got {value!r}")
    if value in seen:
        raise ValueError(f"the combatant id {value!r} appears twice")
    seen.add(value)
    return value


def _level_keys(value: object, name: str) -> frozenset[str]:
    keys = tuple(_iterable(value, name))
    for key in keys:
        if not isinstance(key, str) or _LEVEL_EDGE_KEY.fullmatch(key) is None:
            raise ValueError(f"{name} has to hold level edge keys like '1,0:west', got {key!r}")
    return frozenset(keys)


def _level(value: object) -> LevelSpec:
    if not isinstance(value, LevelSpec):
        raise ValueError(f"level has to be a LevelSpec, got {type(value).__name__}")
    return value


def _dungeon_id(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"dungeon_id has to be a non-empty string, got {value!r}")
    return value

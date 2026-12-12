"""Grid geometry for tactical combat: movement, distance, line of sight, facing, and areas of effect.

A tactical battle is fought on a map of 5-foot squares, in the style of SSI's Gold Box games. An abstract battle,
which [`osrlib.crawl.battle`][osrlib.crawl.battle] runs, has no map. This module is the geometry of the tactical map. It
has no game session, no creatures, and no random numbers: every function takes the map and some squares, and returns the
same answer every time. Use it to show a player where a combatant can move, whether an archer sees its target, or which
squares a *fire ball* fills, and to check a move or an attack before your game applies it.

The map is a [`Battlefield`][osrlib.core.tactical.Battlefield]: a rectangle of squares, some squares blocked outright,
and thin walls along some edges between squares. A square is a [`Square`][osrlib.core.tactical.Square], an `(x, y)`
pair with `x` growing east and `y` growing south, as a dungeon level's cells are. A map's squares are numbered from its
[`origin`][osrlib.core.tactical.Battlefield.origin], its northwest square, which is `(0, 0)` unless you set it. Two
squares by two make one of a dungeon level's 10-foot cells, and a map built from a level is numbered on the level, two
squares to a cell.

The functions, in the order a battle round uses them:

- [`movement_points`][osrlib.core.tactical.movement_points] turns a combatant's encounter movement rate into points to
  spend. A straight step costs [`STRAIGHT_STEP_COST`][osrlib.core.tactical.STRAIGHT_STEP_COST] points and a diagonal
  step [`DIAGONAL_STEP_COST`][osrlib.core.tactical.DIAGONAL_STEP_COST].
- [`reachable`][osrlib.core.tactical.reachable] lists every square a combatant can end its move in, with the cost.
  [`nearest`][osrlib.core.tactical.nearest] finds the cheapest of some squares to reach,
  [`shortest_path`][osrlib.core.tactical.shortest_path] finds the cheapest route to one square, and
  [`check_path`][osrlib.core.tactical.check_path] and [`check_step`][osrlib.core.tactical.check_step] say why a route
  or a step isn't allowed.
- [`adjacent`][osrlib.core.tactical.adjacent] returns whether two squares are within 5 feet for a melee attack, and
  [`distance_feet`][osrlib.core.tactical.distance_feet] measures the range of a missile or a spell.
- [`has_line_of_sight`][osrlib.core.tactical.has_line_of_sight] returns whether one square sees another past the walls,
  [`sight_line`][osrlib.core.tactical.sight_line] lists the squares that line of sight crosses, and
  [`visible_squares`][osrlib.core.tactical.visible_squares] lists every square one square sees.
- [`facing_toward`][osrlib.core.tactical.facing_toward] turns a combatant toward a square, and
  [`in_rear_arc`][osrlib.core.tactical.in_rear_arc] returns whether an attacker stands behind its target.
- [`area_squares`][osrlib.core.tactical.area_squares] lists the squares that a spell's, a breath weapon's, or a magic
  item's area covers, from the shape and dimensions in the catalog.

The movement functions know nothing about sides or creatures. You pass the squares that matter to the mover as plain
collections: `blocking` for the squares it can't enter, such as its enemies' squares, `pass_through` for the squares it
can cross but not stop in, such as its allies' squares, and `stopping` for the squares where its move ends as it
enters them, such as the squares next to an enemy.

Each function checks its arguments first and raises `ValueError` for one it can't use, such as a square off the map, so
it never returns an answer built on a bad argument. Where the order of a result could reach an event or a save, the
result is a tuple in a documented order, never a set.

Typical usage:

```python
from osrlib.core.tactical import Battlefield, Facing, edge_key, has_line_of_sight, movement_points, reachable

# A room 6 squares wide and 4 deep, with a wall on the east side of square (2, 0) and a pillar at (2, 2).
room = Battlefield(width=6, height=4, blocked=((2, 2),), walls=(edge_key((2, 0), Facing.EAST),))

budget = movement_points(40)  # a 120' character's 40' encounter rate
print(budget)
# 16

squares = dict(reachable(room, (0, 0), budget=budget))
print(squares[(5, 0)], squares[(5, 3)])
# 12 13

print(has_line_of_sight(room, (0, 2), (5, 2)), has_line_of_sight(room, (0, 1), (5, 1)))
# False True
```
"""

import heapq
import re
from collections.abc import Collection, Iterable, Iterator, Mapping
from typing import Annotated, Any

from pydantic import ConfigDict, Field, PrivateAttr, field_validator, model_validator

from osrlib.core._descriptions import _StrEnum
from osrlib.core.frozen import _Model

__all__ = [
    "AreaShape",
    "Battlefield",
    "DIAGONAL_STEP_COST",
    "Facing",
    "MAX_BATTLEFIELD_SIDE",
    "MoveProblem",
    "PathCheck",
    "SQUARE_FEET",
    "STRAIGHT_STEP_COST",
    "Square",
    "adjacent",
    "area_squares",
    "check_path",
    "check_step",
    "distance_feet",
    "distance_points",
    "edge_key",
    "exits_from",
    "facing_toward",
    "has_line_of_sight",
    "in_rear_arc",
    "movement_points",
    "nearest",
    "reachable",
    "shortest_path",
    "sight_line",
    "visible_squares",
]

SQUARE_FEET = 5
"""The side of one square of a [`Battlefield`][osrlib.core.tactical.Battlefield], in feet.

Two squares by two make one 10-foot cell of a dungeon level. A melee attack reaches the squares next to the attacker,
as [`adjacent`][osrlib.core.tactical.adjacent] describes.
"""

STRAIGHT_STEP_COST = 2
"""The movement points a step north, east, south, or west costs: one square, 5 feet.

A combatant's points for a round come from [`movement_points`][osrlib.core.tactical.movement_points], and a combatant
with any movement rate at all has at least this many.
"""

DIAGONAL_STEP_COST = 3
"""The movement points a diagonal step costs.

A diagonal step crosses about 7 feet, so it costs half as much again as a straight step. Two diagonal steps cost 6
points, and a straight step and a diagonal step 5. [`distance_points`][osrlib.core.tactical.distance_points] measures
range with the same two costs.
"""

MAX_BATTLEFIELD_SIDE = 128
"""The most squares a [`Battlefield`][osrlib.core.tactical.Battlefield] can have along each side: 640 feet.

The cap bounds the work of every function in the module. A battlefield can fit a whole dungeon level of up to 64
cells a side.
"""

Square = tuple[int, int]
"""A square on a [`Battlefield`][osrlib.core.tactical.Battlefield]: `(x, y)`.

`x` increases to the east and `y` increases to the south, as on a dungeon level. Write a square as a plain tuple, like
`(3, 0)`. A function also accepts a two-item list, as JSON gives it, and returns tuples. A battlefield's northwest
square is its [`origin`][osrlib.core.tactical.Battlefield.origin], `(0, 0)` unless you set it, and a square whose `x`
is from `origin[0]` to `origin[0] + width - 1` and whose `y` is from `origin[1]` to `origin[1] + height - 1` is in
bounds. Call [`Battlefield.in_bounds`][osrlib.core.tactical.Battlefield.in_bounds] to check one.
"""


class Facing(_StrEnum):
    """The eight compass directions a combatant faces and steps in, clockwise from north.

    Iterating the enum gives the directions in that order: `NORTH`, `NORTHEAST`, `EAST`, `SOUTHEAST`, `SOUTH`,
    `SOUTHWEST`, `WEST`, and `NORTHWEST`. The functions of this module use the order to break ties, so the same call
    always gives the same answer. The values are lowercase strings, like `"northeast"`, and they're what a save or an
    event shows.

    The four straight directions also name the sides of a square, for
    [`edge_key`][osrlib.core.tactical.edge_key].

    Examples:
        ```python
        from osrlib.core.tactical import Facing

        print(Facing.NORTHEAST.vector, Facing.NORTHEAST.opposite.value)
        # (1, -1) southwest
        print([facing.value for facing in Facing.NORTH.neighbours])
        # ['northwest', 'northeast']
        print(Facing.EAST.step_cost, Facing.SOUTHEAST.step_cost)
        # 2 3
        ```
    """

    NORTH = "north"
    """Decreasing `y`: toward the top of the map."""
    NORTHEAST = "northeast"
    """Increasing `x` and decreasing `y`."""
    EAST = "east"
    """Increasing `x`: toward the right of the map."""
    SOUTHEAST = "southeast"
    """Increasing `x` and increasing `y`."""
    SOUTH = "south"
    """Increasing `y`: toward the bottom of the map."""
    SOUTHWEST = "southwest"
    """Decreasing `x` and increasing `y`."""
    WEST = "west"
    """Decreasing `x`: toward the left of the map."""
    NORTHWEST = "northwest"
    """Decreasing `x` and decreasing `y`."""

    @property
    def vector(self) -> tuple[int, int]:
        """The `(dx, dy)` change in a square for one step this way, like `(0, -1)` for north or `(1, 1)` for southeast.

        Add it to a square to get the neighbouring square. Each part is -1, 0, or 1.
        """
        return _VECTORS[self]

    @property
    def opposite(self) -> Facing:
        """The reverse direction, like `SOUTH` for `NORTH` or `SOUTHWEST` for `NORTHEAST`."""
        return _CLOCKWISE[(_INDEX[self] + 4) % 8]

    @property
    def neighbours(self) -> tuple[Facing, Facing]:
        """The two directions 45 degrees either side: first the one counter-clockwise, then the one clockwise.

        `NORTH.neighbours` is `(NORTHWEST, NORTHEAST)`. A facing, its opposite, and their neighbours make the arcs that
        [`in_rear_arc`][osrlib.core.tactical.in_rear_arc] reads.
        """
        index = _INDEX[self]
        return (_CLOCKWISE[(index - 1) % 8], _CLOCKWISE[(index + 1) % 8])

    @property
    def is_diagonal(self) -> bool:
        """True for the four directions between the compass points, like `NORTHEAST`, which change both `x` and `y`."""
        return _INDEX[self] % 2 == 1

    @property
    def step_cost(self) -> int:
        """The movement points one step this way costs: `STRAIGHT_STEP_COST`, or `DIAGONAL_STEP_COST` for a diagonal."""
        return DIAGONAL_STEP_COST if self.is_diagonal else STRAIGHT_STEP_COST


_CLOCKWISE = tuple(Facing)
_INDEX = {facing: index for index, facing in enumerate(_CLOCKWISE)}
_VECTORS = {
    Facing.NORTH: (0, -1),
    Facing.NORTHEAST: (1, -1),
    Facing.EAST: (1, 0),
    Facing.SOUTHEAST: (1, 1),
    Facing.SOUTH: (0, 1),
    Facing.SOUTHWEST: (-1, 1),
    Facing.WEST: (-1, 0),
    Facing.NORTHWEST: (-1, -1),
}
_SIDES = (Facing.NORTH, Facing.EAST, Facing.SOUTH, Facing.WEST)

# One edge, as a tuple: the square whose north or west side it is, and "north" or "west".
type _Edge = tuple[int, int, str]

# The one spelling of an edge key: no leading zeros, no sign, and a north or west side.
_EDGE_KEY = re.compile(r"(0|[1-9][0-9]*),(0|[1-9][0-9]*):(north|west)")


def edge_key(square: Square, side: Facing) -> str:
    """Return the key for the edge on `side` of `square`, for a battlefield's `walls` and `exits`.

    Every edge has exactly one key: a square and its `north` or `west` side. A square's south edge is the north edge
    of the square below it, and its east edge is the west edge of the square to its right. So
    `edge_key((0, 0), Facing.EAST)` and `edge_key((1, 0), Facing.WEST)` return the same string. The format is
    `"{x},{y}:{side}"`, like `"1,0:west"`, as a dungeon level's edge keys are.

    The east edge of the easternmost squares names a square one past the battlefield, like `"6,0:west"` on a
    battlefield 6 squares wide, and so does the south edge of the southernmost squares. Those keys are the
    battlefield's boundary.

    Args:
        square: The square.
        side: Which of the square's four sides: `NORTH`, `EAST`, `SOUTH`, or `WEST`.

    Returns:
        The edge's key. It isn't checked against any battlefield.

    Raises:
        ValueError: If `square` isn't a pair of whole numbers, if either of its coordinates is negative, or if `side`
            is a diagonal direction, which names a corner and not an edge.

    Examples:
        ```python
        from osrlib.core.tactical import Facing, edge_key

        print(edge_key((0, 0), Facing.EAST), edge_key((1, 0), Facing.WEST))
        # 1,0:west 1,0:west
        print(edge_key((2, 3), Facing.SOUTH))
        # 2,4:north
        ```
    """
    x, y = _square(square, "square")
    if x < 0 or y < 0:
        raise ValueError(f"square {(x, y)} has a negative coordinate, so it's off every map")
    side = _facing(side, "side")
    if side.is_diagonal:
        raise ValueError(f"side has to be north, east, south, or west, got {side.value!r}, which names a corner")
    return _key(_side_edge((x, y), side))


def _side_edge(square: Square, side: Facing) -> _Edge:
    """Return the edge on one straight side of a square, named by the square whose north or west side it is."""
    x, y = square
    if side is Facing.SOUTH:
        return (x, y + 1, "north")
    if side is Facing.EAST:
        return (x + 1, y, "west")
    return (x, y, side.value)


def _key(edge: _Edge) -> str:
    return f"{edge[0]},{edge[1]}:{edge[2]}"


def _parse_edge(key: object) -> _Edge:
    """Return the edge a key names.

    Raises:
        ValueError: If `key` isn't a string in the one spelling `edge_key` gives.
    """
    match = _EDGE_KEY.fullmatch(key) if isinstance(key, str) else None
    if match is None:
        raise ValueError(f"{key!r} isn't an edge key like '1,0:west'")
    return (int(match.group(1)), int(match.group(2)), match.group(3))


def _edge_squares(edge: _Edge) -> tuple[Square, Square]:
    """Return the two squares an edge lies between: the one to its north or west, then the one it belongs to."""
    x, y, side = edge
    return ((x, y - 1), (x, y)) if side == "north" else ((x - 1, y), (x, y))


class Battlefield(_Model):
    """The map of a tactical battle: a rectangle of 5-foot squares, its blocked squares, its walls, and its exits.

    Between two squares that are on the map and not blocked, the way is open unless `walls` lists the edge between
    them. That's the reverse of a dungeon level's [`LevelSpec`][osrlib.crawl.dungeon.LevelSpec], where every edge is
    a wall until you open it, because a room on a 5-foot grid is mostly open floor. The map's boundary is always a
    wall, so nothing moves off the map or sees past it. An exit is an edge a combatant leaves the battle by crossing,
    like the open side of a room that a corridor joins, and the movement functions don't cross one. Call
    [`exits_from`][osrlib.core.tactical.exits_from] to find the exits beside a square.

    The model is frozen, and it round-trips through JSON, so a saved game can store it. To change the map in the
    middle of a battle, such as when a door opens, make a changed copy with
    [`without_wall`][osrlib.core.tactical.Battlefield.without_wall],
    [`with_wall`][osrlib.core.tactical.Battlefield.with_wall],
    [`with_exit`][osrlib.core.tactical.Battlefield.with_exit], and
    [`without_exit`][osrlib.core.tactical.Battlefield.without_exit], or with `model_copy(update=...)`, which validates
    the copy as building the model does.

    The squares are numbered from `origin`, the map's northwest square, which is `(0, 0)` unless you set it. A map
    built from a dungeon level sets it so that its squares are numbered on the level, two to a 10-foot cell, and every
    function here works in those numbers as it does from `(0, 0)`.

    Building one raises `pydantic.ValidationError` when:

    - `width` or `height` is below 1 or above [`MAX_BATTLEFIELD_SIDE`][osrlib.core.tactical.MAX_BATTLEFIELD_SIDE].
    - `origin` isn't a pair of whole numbers of 0 or more.
    - A blocked square is off the map, or listed twice.
    - A wall or an exit isn't an edge key in the spelling [`edge_key`][osrlib.core.tactical.edge_key] gives, isn't
      an edge of the map, or is listed twice.
    - A wall is on the boundary, which is already a wall.
    - An exit is neither on the boundary nor a listed wall, or neither of its sides is a square a combatant can
      stand on.

    Examples:
        ```python
        from osrlib.core.tactical import Battlefield, Facing, edge_key

        # A corridor 2 squares wide that leaves the map to the east, with a door at (3, 0) and (3, 1).
        door = (edge_key((3, 0), Facing.EAST), edge_key((3, 1), Facing.EAST))
        corridor = Battlefield(width=8, height=2, walls=door, exits=("8,0:west", "8,1:west"))

        opened = corridor.without_wall(door[0]).without_wall(door[1])
        print(opened.walls, corridor.walls == door)
        # () True
        print(Battlefield.model_validate_json(opened.model_dump_json()) == opened)
        # True
        ```
    """

    model_config = ConfigDict(frozen=True)

    width: Annotated[int, Field(strict=True, ge=1, le=MAX_BATTLEFIELD_SIDE)]
    """How many squares the map has from west to east, from 1 to `MAX_BATTLEFIELD_SIDE`."""

    height: Annotated[int, Field(strict=True, ge=1, le=MAX_BATTLEFIELD_SIDE)]
    """How many squares the map has from north to south, from 1 to `MAX_BATTLEFIELD_SIDE`."""

    origin: Square = (0, 0)
    """The map's northwest square, where its numbering starts. The map's squares run from `origin` to
    `(origin[0] + width - 1, origin[1] + height - 1)`. Neither coordinate is negative, so every square has an
    [`edge_key`][osrlib.core.tactical.edge_key]."""

    blocked: tuple[Square, ...] = ()
    """The squares nobody can stand in, move through, or see through, like a pillar or solid rock.

    Each is on the map and listed once, and each coordinate is an `int`. A blocked square is a wall on all four sides,
    and an area never covers one. The model stores them ordered by `y`, then by `x`, whatever order you give them in,
    so two maps with the same squares are equal and dump the same JSON.
    """

    walls: tuple[str, ...] = ()
    """The edges that block movement and sight, as keys from [`edge_key`][osrlib.core.tactical.edge_key].

    Each is an edge inside the map, listed once. The boundary is a wall without being listed. A closed door is a wall
    until it opens. The model stores them ordered by the `y` in the key, then by its `x`, with `north` before `west`,
    whatever order you give them in, so a door that opens and closes again leaves a map equal to the one before.
    """

    exits: tuple[str, ...] = ()
    """The edges a combatant leaves the battle by crossing, as keys from [`edge_key`][osrlib.core.tactical.edge_key].

    Each is listed once, and is on the boundary or is one of `walls`, so no move inside the battle crosses it. At
    least one of its two sides is a square on the map that isn't blocked, where a combatant stands to leave. The model
    stores them in the same order as `walls`.
    """

    _cache: _GridCache = PrivateAttr(default_factory=lambda: _GridCache())

    @field_validator("origin", mode="before")
    @classmethod
    def _origin_is_whole_numbers(cls, value: Any) -> Any:
        if not (
            isinstance(value, list | tuple)
            and len(value) == 2
            and all(type(part) is int and part >= 0 for part in value)
        ):
            raise ValueError(f"the origin has to be a pair of whole numbers of 0 or more, got {value!r}")
        return tuple(value)

    @field_validator("blocked", mode="before")
    @classmethod
    def _squares_are_whole_numbers(cls, value: Any) -> Any:
        if isinstance(value, Iterable) and not isinstance(value, str | bytes | Mapping):
            value = tuple(value)
            for square in value:
                if not (
                    isinstance(square, list | tuple) and len(square) == 2 and all(type(part) is int for part in square)
                ):
                    raise ValueError(f"a blocked square has to be a pair of whole numbers, got {square!r}")
        return value

    @field_validator("blocked", mode="after")
    @classmethod
    def _blocked_in_order(cls, value: tuple[Square, ...]) -> tuple[Square, ...]:
        return tuple(sorted(value, key=lambda square: (square[1], square[0])))

    @field_validator("walls", "exits", mode="after")
    @classmethod
    def _edges_in_order(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(sorted(value, key=_edge_order))

    @model_validator(mode="after")
    def _everything_is_on_the_map(self) -> Battlefield:
        blocked: set[Square] = set()
        for square in self.blocked:
            if not self.in_bounds(square):
                raise ValueError(f"the blocked square {square} is off the {_size(self)}")
            if square in blocked:
                raise ValueError(f"the blocked square {square} is listed twice")
            blocked.add(square)
        walls: set[_Edge] = set()
        for key in self.walls:
            edge = self._edge(key, "wall")
            if self._on_boundary(edge):
                raise ValueError(f"the wall {key!r} is on the map's boundary, which is already a wall")
            if edge in walls:
                raise ValueError(f"the wall {key!r} is listed twice")
            walls.add(edge)
        exits: set[_Edge] = set()
        for key in self.exits:
            edge = self._edge(key, "exit")
            if not self._on_boundary(edge) and edge not in walls:
                raise ValueError(f"the exit {key!r} is neither on the map's boundary nor one of its walls")
            if not any(self.in_bounds(square) and square not in blocked for square in _edge_squares(edge)):
                raise ValueError(f"the exit {key!r} has no square beside it that a combatant can stand on")
            if edge in exits:
                raise ValueError(f"the exit {key!r} is listed twice")
            exits.add(edge)
        return self

    def _edge(self, key: str, kind: str) -> _Edge:
        try:
            edge = _parse_edge(key)
        except ValueError as error:
            raise ValueError(f"the {kind} {error}") from None
        x, y, side = edge
        west, north = self.origin
        east, south = west + self.width, north + self.height
        on_map = (
            (west <= x <= east and north <= y < south) if side == "west" else (west <= x < east and north <= y <= south)
        )
        if not on_map:
            raise ValueError(f"the {kind} {key!r} isn't an edge of the {_size(self)}")
        return edge

    def _on_boundary(self, edge: _Edge) -> bool:
        x, y, side = edge
        west, north = self.origin
        return x in (west, west + self.width) if side == "west" else y in (north, north + self.height)

    def model_copy(self, *, update: Mapping[str, Any] | None = None, deep: bool = False) -> Battlefield:
        """Return a copy of the map, with the fields in `update` changed and validated as building the map does.

        Args:
            update: The fields to change, by name, with their new values. Leave it out for a copy with the same fields.
            deep: Whether to copy the values of the fields too, as `copy.deepcopy` does.

        Returns:
            The copy. The map you copied doesn't change.

        Raises:
            pydantic.ValidationError: If building a map with the copy's fields would raise it.
        """
        copied = super().model_copy(update=update, deep=deep)
        if update:
            # The copy's fields differ, so it parses its own walls and blocked squares when a function first reads them.
            copied.__pydantic_private__["_cache"] = _GridCache()  # pyright: ignore[reportOptionalSubscript]
        return copied

    def in_bounds(self, square: Square) -> bool:
        """Return whether `square` is on the map, blocked or not.

        Args:
            square: The square, as a tuple or a two-item list.

        Returns:
            True when `x` is from `origin[0]` to `origin[0] + width - 1` and `y` is from `origin[1]` to
                `origin[1] + height - 1`.

        Raises:
            ValueError: If `square` isn't a pair of whole numbers.

        Examples:
            ```python
            from osrlib.core.tactical import Battlefield

            room = Battlefield(width=4, height=3)
            print(room.in_bounds((3, 2)), room.in_bounds((4, 2)))
            # True False

            # The same room, numbered from square (10, 6).
            hall = Battlefield(width=4, height=3, origin=(10, 6))
            print(hall.in_bounds((13, 8)), hall.in_bounds((3, 2)))
            # True False
            ```
        """
        x, y = _square(square, "square")
        west, north = self.origin
        return west <= x < west + self.width and north <= y < north + self.height

    def with_wall(self, key: str) -> Battlefield:
        """Return a copy of the map with a wall on one more edge, such as a door that closes.

        Args:
            key: The edge, from [`edge_key`][osrlib.core.tactical.edge_key].

        Returns:
            The changed copy. This map doesn't change.

        Raises:
            ValueError: If the edge is already a wall, or if the copy wouldn't build, such as for an edge on the
                boundary or off the map. A `pydantic.ValidationError` is a `ValueError`.

        Examples:
            ```python
            from osrlib.core.tactical import Battlefield, Facing, edge_key

            room = Battlefield(width=4, height=3)
            closed = room.with_wall(edge_key((1, 1), Facing.EAST))
            print(closed.walls, room.walls)
            # ('2,1:west',) ()
            ```
        """
        if key in self.walls:
            raise ValueError(f"the edge {key!r} is already a wall")
        return self.model_copy(update={"walls": (*self.walls, key)})

    def without_wall(self, key: str) -> Battlefield:
        """Return a copy of the map with the wall on one edge taken away, such as a door that opens.

        Args:
            key: The edge, one of `walls`.

        Returns:
            The changed copy. This map doesn't change.

        Raises:
            ValueError: If the edge isn't one of `walls`, or if the copy wouldn't build, because an exit inside the
                map is on that wall. Take the exit away first with
                [`without_exit`][osrlib.core.tactical.Battlefield.without_exit].

        Examples:
            ```python
            from osrlib.core.tactical import Battlefield

            room = Battlefield(width=4, height=3, walls=("2,1:west",))
            print(room.without_wall("2,1:west").walls)
            # ()
            ```
        """
        if key not in self.walls:
            raise ValueError(f"the edge {key!r} isn't a wall")
        return self.model_copy(update={"walls": tuple(wall for wall in self.walls if wall != key)})

    def with_exit(self, key: str) -> Battlefield:
        """Return a copy of the map with one more exit, such as a door on the map's edge that opens onto ground beyond.

        An exit has to be on the boundary or on one of `walls`, so a door inside the map stays a wall when it becomes
        an exit. Combatants leave across it and nobody walks through it.

        Args:
            key: The edge, from [`edge_key`][osrlib.core.tactical.edge_key].

        Returns:
            The changed copy, with `exits` in the same order as building the map gives it. This map doesn't change.

        Raises:
            ValueError: If the edge is already an exit, or if the copy wouldn't build, such as for an edge off the map,
                an edge inside the map that isn't a wall, or an edge with blocked squares or the boundary on both
                sides. A `pydantic.ValidationError` is a `ValueError`.

        Examples:
            ```python
            from osrlib.core.tactical import Battlefield

            room = Battlefield(width=4, height=3, walls=("2,1:west",))
            opened = room.with_exit("4,1:west").with_exit("2,1:west")
            print(opened.exits, opened.without_exit("2,1:west").without_exit("4,1:west") == room)
            # ('2,1:west', '4,1:west') True
            ```
        """
        if key in self.exits:
            raise ValueError(f"the edge {key!r} is already an exit")
        return self.model_copy(update={"exits": (*self.exits, key)})

    def without_exit(self, key: str) -> Battlefield:
        """Return a copy of the map with one exit taken away, such as a door on the map's edge that closes.

        A wall under the exit stays a wall.

        Args:
            key: The edge, one of `exits`.

        Returns:
            The changed copy. This map doesn't change.

        Raises:
            ValueError: If the edge isn't one of `exits`.

        Examples:
            ```python
            from osrlib.core.tactical import Battlefield

            room = Battlefield(width=4, height=3, walls=("2,1:west",), exits=("2,1:west",))
            print(room.without_exit("2,1:west").exits, room.without_exit("2,1:west").walls)
            # () ('2,1:west',)
            ```
        """
        if key not in self.exits:
            raise ValueError(f"the edge {key!r} isn't an exit")
        return self.model_copy(update={"exits": tuple(edge for edge in self.exits if edge != key)})


def _grid(battlefield: object) -> _Grid:
    """Return a battlefield's parsed walls and blocked squares, which the battlefield keeps after the first call.

    Raises:
        ValueError: If `battlefield` isn't a `Battlefield`.
    """
    if not isinstance(battlefield, Battlefield):
        raise ValueError(f"battlefield has to be a Battlefield, got {type(battlefield).__name__}")
    private = battlefield.__pydantic_private__
    cache = private.get("_cache") if private is not None else None
    if cache is None:
        return _Grid(battlefield)
    if cache.grid is None:
        cache.grid = _Grid(battlefield)
    return cache.grid


class _GridCache:
    """The parsed form of a battlefield, built when a function first reads it.

    Every cache compares equal to every other and pickles empty, so it never changes whether two maps are equal, and
    a copied or loaded map parses its own fields.
    """

    __slots__ = ("grid",)

    def __init__(self) -> None:
        self.grid: _Grid | None = None

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _GridCache)

    def __hash__(self) -> int:
        return 0

    def __reduce__(self) -> tuple[type[_GridCache], tuple[()]]:
        return (_GridCache, ())


def _edge_order(key: str) -> tuple[int, int, int, str]:
    """Return where an edge key sorts: by `y`, then `x`, then `north` before `west`. A malformed key sorts last."""
    try:
        x, y, side = _parse_edge(key)
    except ValueError:
        return (1, 0, 0, str(key))
    return (0, y, x, side)


class _Grid:
    """A battlefield's blocked squares and walls as sets."""

    __slots__ = ("blocked", "east", "north", "size", "south", "walls", "west")

    def __init__(self, battlefield: Battlefield) -> None:
        self.west, self.north = battlefield.origin
        self.east = self.west + battlefield.width
        self.south = self.north + battlefield.height
        self.size = _size(battlefield)
        self.blocked = frozenset(battlefield.blocked)
        self.walls = frozenset(_parse_edge(key) for key in battlefield.walls)

    def inside(self, square: Square) -> bool:
        return self.west <= square[0] < self.east and self.north <= square[1] < self.south

    def open(self, square: Square) -> bool:
        """Return whether a combatant can stand on the square: it's on the map and not blocked."""
        return self.inside(square) and square not in self.blocked

    def wall_between(self, a: Square, b: Square) -> bool:
        """Return whether a wall stands between two squares that share a side."""
        if b[0] == a[0] + 1 or b[1] == a[1] + 1:
            a, b = b, a
        # Now `a` is the square to the east or south, and the edge is its west or north side.
        return (a[0], a[1], "west" if a[0] != b[0] else "north") in self.walls

    def step_problem(self, square: Square, facing: Facing) -> MoveProblem | None:
        """Return why the terrain refuses a step from an open square, or None when the terrain allows it."""
        dx, dy = _VECTORS[facing]
        target = (square[0] + dx, square[1] + dy)
        if not self.inside(target):
            return MoveProblem.OUT_OF_BOUNDS
        if target in self.blocked:
            return MoveProblem.BLOCKED
        if not facing.is_diagonal:
            return MoveProblem.WALL if self.wall_between(square, target) else None
        for corner in ((target[0], square[1]), (square[0], target[1])):
            if corner in self.blocked or self.wall_between(square, corner) or self.wall_between(corner, target):
                return MoveProblem.CUT_CORNER
        return None


class MoveProblem(_StrEnum):
    """Why a step or a path isn't allowed.

    [`check_step`][osrlib.core.tactical.check_step] and [`check_path`][osrlib.core.tactical.check_path] report it.

    The values are lowercase strings, like `"cut_corner"`, which a game can map to a message for the player.
    """

    NOT_A_STEP = "not_a_step"
    """Two squares one after the other on the path aren't neighbours, or are the same square."""
    OUT_OF_BOUNDS = "out_of_bounds"
    """The step leaves the map."""
    BLOCKED = "blocked"
    """The step enters a blocked square."""
    WALL = "wall"
    """A straight step crosses a wall."""
    CUT_CORNER = "cut_corner"
    """A diagonal step cuts the corner of a wall or of a blocked square.

    A diagonal step needs both ways round the corner open: both of the squares it passes between are on the map and
    not blocked, and none of the four edges between them and the two ends is a wall.
    """
    OCCUPIED = "occupied"
    """The step enters one of the `blocking` squares the caller passed, such as an enemy's."""
    STOPPED = "stopped"
    """The path goes on after it entered one of the `stopping` squares, where the move ends."""
    CANNOT_STOP = "cannot_stop"
    """The path ends in one of the `pass_through` squares, which the mover can cross but not stop in."""


class PathCheck(_Model):
    """What [`check_path`][osrlib.core.tactical.check_path] found: the path's cost, or why it isn't allowed.

    Examples:
        ```python
        from osrlib.core.tactical import Battlefield, check_path

        room = Battlefield(width=4, height=3, walls=("2,1:west",))
        print(check_path(room, [(0, 1), (1, 1), (2, 1)]))
        # cost=2 problem=<MoveProblem.WALL: 'wall'> step=2
        ```
    """

    model_config = ConfigDict(frozen=True)

    cost: int
    """The movement points of the path's steps before the first one that isn't allowed, or of the whole path when it's
    allowed. A path of one square costs 0."""

    problem: MoveProblem | None = None
    """Why the path isn't allowed, or `None` when it is."""

    step: int | None = None
    """The position in the path of the square where the problem is, counting the start as 0, or `None` when the path
    is allowed.

    For a step that isn't allowed, it's the square the step would enter. For `CANNOT_STOP`, it's the last square."""

    @property
    def allowed(self) -> bool:
        """True when the path has no problem. Compare `cost` with the mover's points to check the budget."""
        return self.problem is None


def movement_points(rate_feet: int) -> int:
    """Return the movement points a combatant with an encounter movement rate of `rate_feet` spends in a round.

    The points are the rate times 2, divided by 5, rounded down, so a step of 5 feet costs
    [`STRAIGHT_STEP_COST`][osrlib.core.tactical.STRAIGHT_STEP_COST] points. A 40-foot rate gives 16 points: 8 straight
    steps, or 5 diagonal steps. A rate above 0 always gives at least one straight step, so a creature as slow as a
    grey ooze, whose encounter rate is 3 feet, still moves one square a round. A rate of 0 gives 0.

    The encounter movement rate is a third of the base movement rate, as the SRD's Encounters page sets it. A
    character whose base rate is 120 feet moves 40 feet a round.

    Args:
        rate_feet: The combatant's encounter movement rate in feet, 0 or more.

    Returns:
        The points to spend this round.

    Raises:
        ValueError: If `rate_feet` isn't a whole number of 0 or more.

    Examples:
        ```python
        from osrlib.core.tactical import movement_points

        print(movement_points(40), movement_points(30), movement_points(3), movement_points(0))
        # 16 12 2 0
        ```
    """
    if not isinstance(rate_feet, int) or isinstance(rate_feet, bool) or rate_feet < 0:
        raise ValueError(f"rate_feet has to be a whole number of 0 or more, got {rate_feet!r}")
    if rate_feet == 0:
        return 0
    return max(STRAIGHT_STEP_COST, rate_feet * STRAIGHT_STEP_COST // SQUARE_FEET)


def check_step(
    battlefield: Battlefield, square: Square, facing: Facing, *, blocking: Collection[Square] = ()
) -> MoveProblem | None:
    """Return why one step from `square` toward `facing` isn't allowed, or `None` when it is.

    A step enters a neighbouring square on the map that isn't blocked and isn't in `blocking`. A straight step can't
    cross a wall. A diagonal step can't cut a corner: both ways round, through the two squares it passes between, have
    to be open, with neither square blocked and no wall on any of the four edges between them and the two ends. The
    squares the caller passes in `blocking` don't make a corner, so a combatant can step diagonally between two
    enemies who stand corner to corner.

    Use it to show which of the eight directions a combatant can step in. To check a whole move, use
    [`check_path`][osrlib.core.tactical.check_path], which also applies the `pass_through` and `stopping` squares.

    Args:
        battlefield: The map.
        square: The square the step starts from. A combatant can stand on it.
        facing: The direction of the step.
        blocking: The squares the mover can't enter, such as its enemies' squares.

    Returns:
        `None` when the step is allowed, or the problem: `OUT_OF_BOUNDS`, `BLOCKED`, `WALL`, `CUT_CORNER`, or
        `OCCUPIED`, the first of these that applies.

    Raises:
        ValueError: If `battlefield` isn't a `Battlefield`, if `square` is off the map or blocked, if `facing` isn't
            a `Facing`, or if a square in `blocking` isn't a square on the map.

    Examples:
        ```python
        from osrlib.core.tactical import Battlefield, Facing, check_step

        room = Battlefield(width=3, height=3, blocked=((1, 0),))
        print(check_step(room, (0, 0), Facing.SOUTHEAST), check_step(room, (0, 1), Facing.SOUTHEAST))
        # cut_corner None
        print(check_step(room, (0, 1), Facing.EAST, blocking=[(1, 1)]))
        # occupied
        ```
    """
    grid = _grid(battlefield)
    start = _open_square(grid, square, "square")
    facing = _facing(facing, "facing")
    enemies = _occupancy(grid, blocking, "blocking")
    problem = grid.step_problem(start, facing)
    if problem is None and _next(start, facing) in enemies:
        return MoveProblem.OCCUPIED
    return problem


def check_path(
    battlefield: Battlefield,
    path: Iterable[Square],
    *,
    blocking: Collection[Square] = (),
    pass_through: Collection[Square] = (),
    stopping: Collection[Square] = (),
) -> PathCheck:
    """Return the cost of a path in movement points, or why the path isn't allowed.

    A path is the squares a combatant moves through, starting with the square it stands on. Each square after the
    first is a neighbour of the one before it, and each step is one that
    [`check_step`][osrlib.core.tactical.check_step] allows. Entering one of the `stopping` squares ends the move, so
    the path can't go on from it. The path can't end in one of the `pass_through` squares. The start doesn't count as
    any of these, because the mover is already there.

    The check doesn't compare the cost with the mover's points. Compare
    [`PathCheck.cost`][osrlib.core.tactical.PathCheck.cost] with the result of
    [`movement_points`][osrlib.core.tactical.movement_points] yourself. Use it to check a move a player draws square by
    square. To find a route, call [`shortest_path`][osrlib.core.tactical.shortest_path].

    Args:
        battlefield: The map.
        path: The squares in order, the mover's square first.
        blocking: The squares the mover can't enter, such as its enemies' squares.
        pass_through: The squares the mover can cross but not end in, such as its allies' squares.
        stopping: The squares where the move ends as the mover enters them, such as the squares next to an enemy.

    Returns:
        The cost and, when the path isn't allowed, the first problem and where it is.

    Raises:
        ValueError: If `battlefield` isn't a `Battlefield`, if `path` is empty, if a square in it isn't a pair of
            whole numbers, if the first square is off the map or blocked, if a square in `blocking`, `pass_through`,
            or `stopping` is off the map, or if a square is in both `blocking` and `pass_through`.

    Examples:
        ```python
        from osrlib.core.tactical import Battlefield, check_path

        room = Battlefield(width=5, height=3)
        print(check_path(room, [(0, 0), (1, 1), (2, 1)]).cost)
        # 5
        print(check_path(room, [(0, 0), (1, 0), (2, 0)], stopping=[(1, 0)]).problem)
        # stopped
        ```
    """
    grid = _grid(battlefield)
    squares = [_square(square, "a square of path") for square in _iterable(path, "path")]
    if not squares:
        raise ValueError("path has to start with the mover's square")
    _open_square(grid, squares[0], "the path's first square")
    enemies, allies, halts = _three_occupancies(grid, blocking, pass_through, stopping)
    cost = 0
    for index in range(1, len(squares)):
        here, there = squares[index - 1], squares[index]
        if index > 1 and here in halts:
            return PathCheck(cost=cost, problem=MoveProblem.STOPPED, step=index)
        facing = _facing_of_step(here, there)
        if facing is None:
            return PathCheck(cost=cost, problem=MoveProblem.NOT_A_STEP, step=index)
        problem = grid.step_problem(here, facing)
        if problem is None and there in enemies:
            problem = MoveProblem.OCCUPIED
        if problem is not None:
            return PathCheck(cost=cost, problem=problem, step=index)
        cost += facing.step_cost
    if len(squares) > 1 and squares[-1] in allies:
        return PathCheck(cost=cost, problem=MoveProblem.CANNOT_STOP, step=len(squares) - 1)
    return PathCheck(cost=cost)


def reachable(
    battlefield: Battlefield,
    start: Square,
    *,
    budget: int | None = None,
    blocking: Collection[Square] = (),
    pass_through: Collection[Square] = (),
    stopping: Collection[Square] = (),
) -> tuple[tuple[Square, int], ...]:
    """Return every square a combatant at `start` can end its move in, with the fewest points it costs to get there.

    A square is reachable when some path from `start` to it that [`check_path`][osrlib.core.tactical.check_path]
    allows costs `budget` points or fewer, or when any allowed path reaches it if `budget` is `None`. Use `None` for
    the cost of every square a combatant could reach in any number of rounds, such as the distance to the nearest exit.
    The result includes `start` at cost 0, and never a `pass_through` square
    other than `start`. A `stopping` square is reachable, but nothing past it is reached through it.

    Use it to highlight where a combatant can move this round. Pass `dict(...)` of the result to look up one square's
    cost. Its work grows with the area it reaches, which with no `budget` is everything the mover can get to. To find
    which of a few squares is cheapest to reach, such as the squares next to an enemy, call
    [`nearest`][osrlib.core.tactical.nearest] instead, which stops at the cheapest of them.

    Args:
        battlefield: The map.
        start: The mover's square. A combatant can stand on it.
        budget: The points to spend, usually from [`movement_points`][osrlib.core.tactical.movement_points], or `None`
            for no limit.
        blocking: The squares the mover can't enter, such as its enemies' squares.
        pass_through: The squares the mover can cross but not end in, such as its allies' squares.
        stopping: The squares where the move ends as the mover enters them, such as the squares next to an enemy.

    Returns:
        `(square, cost)` pairs, ordered by cost, then by `y`, then by `x`.

    Raises:
        ValueError: If `battlefield` isn't a `Battlefield`, if `start` is off the map or blocked, if `budget` isn't
            `None` or a whole number of 0 or more, if a square in `blocking`, `pass_through`, or `stopping` is off the
            map, or if a square is in both `blocking` and `pass_through`.

    Examples:
        ```python
        from osrlib.core.tactical import Battlefield, reachable

        corridor = Battlefield(width=4, height=1)
        print(reachable(corridor, (0, 0), budget=5, pass_through=[(1, 0)]))
        # (((0, 0), 0), ((2, 0), 4))
        ```
    """
    grid = _grid(battlefield)
    origin = _open_square(grid, start, "start")
    limit = None if budget is None else _budget(budget)
    enemies, allies, halts = _three_occupancies(grid, blocking, pass_through, stopping)
    found = [
        (square, cost)
        for square, cost in _settle_from(grid, origin, limit, enemies, halts)
        if square == origin or square not in allies
    ]
    found.sort(key=lambda item: (item[1], item[0][1], item[0][0]))
    return tuple(found)


def nearest(
    battlefield: Battlefield,
    start: Square,
    goals: Collection[Square],
    *,
    budget: int | None = None,
    blocking: Collection[Square] = (),
    pass_through: Collection[Square] = (),
    stopping: Collection[Square] = (),
) -> tuple[tuple[Square, int], ...]:
    """Return the squares of `goals` that a combatant at `start` can end its move in for the fewest points.

    The squares and their costs are the ones [`reachable`][osrlib.core.tactical.reachable] gives, under the same rules:
    `start` costs 0, a `pass_through` square other than `start` is never returned, and a `stopping` square is
    reachable, but nothing past it is reached through it. Of the goals among them, the result keeps those with the
    lowest cost, so every pair in it has the same cost. A blocked square in `goals`, or one no allowed path reaches, is
    never returned.

    Use it to pick where a combatant heads, such as a free square next to an enemy or a square beside an exit, and
    then call [`shortest_path`][osrlib.core.tactical.shortest_path] for the route to the square you pick. The search
    stops once it has found the cheapest goals, so its work grows with the distance to them, whereas `reachable` with
    no `budget` searches everything the mover can get to. When no goal can be reached, it searches everything the mover
    can get to within `budget`, as `reachable` does.

    Args:
        battlefield: The map.
        start: The mover's square. A combatant can stand on it.
        goals: The squares to choose from, in any order. A square in it that's on the map but blocked is never
            returned.
        budget: The most points the move may cost, or `None` for no limit.
        blocking: The squares the mover can't enter, such as its enemies' squares.
        pass_through: The squares the mover can cross but not end in, such as its allies' squares.
        stopping: The squares where the move ends as the mover enters them, such as the squares next to an enemy.

    Returns:
        `(square, cost)` pairs for the goals that cost the fewest points, all with the same cost, ordered by `y`, then
        by `x`. Empty when `goals` is empty or no goal can be reached within `budget`.

    Raises:
        ValueError: If `battlefield` isn't a `Battlefield`, if `start` is off the map or blocked, if `goals` isn't a
            collection of squares or a square in it is off the map, if `budget` isn't `None` or a whole number of 0 or
            more, if a square in `blocking`, `pass_through`, or `stopping` is off the map, or if a square is in both
            `blocking` and `pass_through`.

    Examples:
        ```python
        from osrlib.core.tactical import Battlefield, nearest

        # A wall runs between columns 1 and 2, with a gap in the bottom row.
        room = Battlefield(width=5, height=4, walls=("2,0:west", "2,1:west", "2,2:west"))
        print(nearest(room, (0, 0), [(2, 0), (4, 3)]))
        # (((4, 3), 13),)
        print(nearest(room, (0, 0), [(2, 0), (4, 3)], budget=12))
        # ()
        print(nearest(room, (0, 0), [(1, 0), (0, 1), (4, 3)]))
        # (((1, 0), 2), ((0, 1), 2))
        ```
    """
    grid = _grid(battlefield)
    origin = _open_square(grid, start, "start")
    wanted = _occupancy(grid, goals, "goals")
    limit = None if budget is None else _budget(budget)
    enemies, allies, halts = _three_occupancies(grid, blocking, pass_through, stopping)
    targets = {
        square
        for square in wanted
        if square == origin or not (square in allies or square in enemies or square in grid.blocked)
    }
    if not targets:
        return ()
    found: list[Square] = []
    best = 0
    for square, cost in _settle_from(grid, origin, limit, enemies, halts):
        if found and (cost > best or len(found) == len(targets)):
            break
        if square in targets:
            best = cost
            found.append(square)
    found.sort(key=lambda square: (square[1], square[0]))
    return tuple((square, best) for square in found)


def shortest_path(
    battlefield: Battlefield,
    start: Square,
    goal: Square,
    *,
    budget: int | None = None,
    blocking: Collection[Square] = (),
    pass_through: Collection[Square] = (),
    stopping: Collection[Square] = (),
) -> tuple[Square, ...] | None:
    """Return the cheapest path from `start` to `goal` that [`check_path`][osrlib.core.tactical.check_path] allows.

    When several paths cost the same, the result is the one whose first step comes first in the clockwise order of
    [`Facing`][osrlib.core.tactical.Facing], starting at north, and so on for each step after it. So the same call
    always returns the same path. The path's cost is the cost that [`reachable`][osrlib.core.tactical.reachable]
    gives `goal`.

    Use it to move a combatant to a square the player clicks, or to plan a monster's move toward a target. To choose
    the target first from several squares, call [`nearest`][osrlib.core.tactical.nearest]. The search stops once it
    knows every cheapest path, so its work depends on the path's cost and the walls in the way, not on the size of
    the map. When `goal` can't be reached, it searches everything that can reach `goal`, within `budget` when one is
    given.

    Args:
        battlefield: The map.
        start: The mover's square. A combatant can stand on it.
        goal: The square to end in.
        budget: The most points the path may cost, or `None` for no limit.
        blocking: The squares the mover can't enter, such as its enemies' squares.
        pass_through: The squares the mover can cross but not end in, such as its allies' squares.
        stopping: The squares where the move ends as the mover enters them, such as the squares next to an enemy.

    Returns:
        The squares of the path, `start` first and `goal` last, or `None` when no allowed path costs `budget` or fewer.
        When `goal` is `start`, the path is `(start,)`.

    Raises:
        ValueError: If `battlefield` isn't a `Battlefield`, if `start` is off the map or blocked, if `goal` is off the
            map, if `budget` isn't `None` or a whole
            number of 0 or more, if a square in `blocking`, `pass_through`, or `stopping` is off the map, or if a
            square is in both `blocking` and `pass_through`.

    Examples:
        ```python
        from osrlib.core.tactical import Battlefield, shortest_path

        room = Battlefield(width=4, height=3, blocked=((1, 1),))
        print(shortest_path(room, (0, 1), (2, 1)))
        # ((0, 1), (0, 0), (1, 0), (2, 0), (2, 1))
        print(shortest_path(room, (0, 1), (2, 1), budget=6))
        # None
        ```
    """
    grid = _grid(battlefield)
    origin = _open_square(grid, start, "start")
    target = _square(goal, "goal")
    if not grid.inside(target):
        raise ValueError(f"goal {target} is off the {grid.size}")
    limit = None if budget is None else _budget(budget)
    enemies, allies, halts = _three_occupancies(grid, blocking, pass_through, stopping)
    if target == origin:
        return (origin,)
    if target in grid.blocked or target in enemies or target in allies:
        return None
    remaining = _costs_to(grid, origin, target, limit, enemies, halts)
    total = remaining.get(origin)
    if total is None or (limit is not None and total > limit):
        return None
    # `remaining` has the final cost to the goal of the origin and of every square on a cheapest path. It can also have
    # a tentative cost, never less than the final one, for a square the search reached but didn't settle. The walk
    # still takes exactly the steps it would take with every square's final cost. For a step from `here` into `there`
    # that the mover may take, the final cost of `here` is at most the step's cost plus the final cost of `there`. So
    # when `left + facing.step_cost == remaining[here]`, `left` is at most the final cost of `there`, which a tentative
    # cost never is, so `left` is final. And a `there` that passes the test with its final cost is on a cheapest path,
    # so the search settled it and `left` is there to test.
    path = [origin]
    here = origin
    while here != target:
        for facing in _CLOCKWISE:
            there = _next(here, facing)
            left = remaining.get(there)
            if (
                left is not None
                and left + facing.step_cost == remaining[here]
                and grid.step_problem(here, facing) is None
                and there not in enemies
            ):
                path.append(there)
                here = there
                break
    return tuple(path)


def distance_points(a: Square, b: Square) -> int:
    """Return the distance between two squares in movement points, as the crow flies, ignoring walls.

    It's the cost of the cheapest path on an empty map: a diagonal step costs
    [`DIAGONAL_STEP_COST`][osrlib.core.tactical.DIAGONAL_STEP_COST] and a straight one
    [`STRAIGHT_STEP_COST`][osrlib.core.tactical.STRAIGHT_STEP_COST]. With `dx` and `dy` the differences in `x` and `y`,
    that's 3 points for each square of the smaller difference and 2 for each square of the rest. It needs no
    battlefield, so the squares can be anywhere.

    Args:
        a: One square.
        b: The other square.

    Returns:
        The distance in points, 0 for the same square.

    Raises:
        ValueError: If either square isn't a pair of whole numbers.

    Examples:
        ```python
        from osrlib.core.tactical import distance_points

        print(distance_points((0, 0), (4, 0)), distance_points((0, 0), (4, 3)))
        # 8 11
        ```
    """
    ax, ay = _square(a, "a")
    bx, by = _square(b, "b")
    dx, dy = abs(bx - ax), abs(by - ay)
    diagonal = min(dx, dy)
    return diagonal * DIAGONAL_STEP_COST + (max(dx, dy) - diagonal) * STRAIGHT_STEP_COST


def distance_feet(a: Square, b: Square) -> int:
    """Return the distance between two squares in feet, for a missile's or a spell's range, ignoring walls.

    It's [`distance_points`][osrlib.core.tactical.distance_points] at 2.5 feet a point, rounded down. A straight step
    is 5 feet and a diagonal one 7, and two diagonal steps are 15 feet. Compare it with a weapon's range bands or a
    spell's range in feet. Range doesn't decide melee: for that, call [`adjacent`][osrlib.core.tactical.adjacent].

    Args:
        a: One square.
        b: The other square.

    Returns:
        The distance in feet, 0 for the same square.

    Raises:
        ValueError: If either square isn't a pair of whole numbers.

    Examples:
        ```python
        from osrlib.core.tactical import distance_feet

        print(distance_feet((0, 0), (1, 0)), distance_feet((0, 0), (1, 1)), distance_feet((0, 0), (2, 2)))
        # 5 7 15
        ```
    """
    return distance_points(a, b) * SQUARE_FEET // STRAIGHT_STEP_COST


def adjacent(battlefield: Battlefield, a: Square, b: Square) -> bool:
    """Return whether two squares are within 5 feet of each other, so a melee attack reaches from one to the other.

    The eight squares around a square are within 5 feet of it, the four diagonal ones included, unless a wall stands
    between them. For a diagonal neighbour, the corner can't be cut, by the same rule as for a diagonal step: both
    ways round have to be open. A blocked square is next to nothing, and a square isn't next to itself. Occupants
    don't matter, so an enemy standing between two diagonal squares doesn't break their adjacency.

    Args:
        battlefield: The map.
        a: One square.
        b: The other square.

    Returns:
        True when the squares are neighbours with nothing between them.

    Raises:
        ValueError: If `battlefield` isn't a `Battlefield`, or if either square is off the map.

    Examples:
        ```python
        from osrlib.core.tactical import Battlefield, adjacent

        room = Battlefield(width=3, height=3, walls=("1,1:west",))
        print(adjacent(room, (1, 1), (1, 0)), adjacent(room, (1, 1), (0, 1)), adjacent(room, (1, 1), (0, 0)))
        # True False False
        ```
    """
    grid = _grid(battlefield)
    first = _on_map(grid, a, "a")
    second = _on_map(grid, b, "b")
    facing = _facing_of_step(first, second)
    if facing is None or not grid.open(first):
        return False
    return grid.step_problem(first, facing) is None


def has_line_of_sight(battlefield: Battlefield, a: Square, b: Square) -> bool:
    """Return whether the centres of two squares can see each other past the map's walls and blocked squares.

    The line runs from the centre of one square to the centre of the other. Sight is blocked when the line crosses a
    wall or passes through a blocked square. When it passes exactly through a corner where four squares meet, it
    passes only when both ways round the corner are open, as a diagonal step needs: neither of the two squares beside
    the corner is blocked, and none of the four edges that meet at the corner is a wall. So a line that grazes the
    corner of a pillar or the end of a wall is blocked.

    The answer is the same from either end. The arithmetic is exact, with whole numbers and no rounding. Creatures
    never block sight here, and light and darkness are up to the caller. A blocked square sees nothing and can't be
    seen, and an open square sees itself.

    Use it to check that a spell's target or a missile's target can be seen, as the SRD's Combat page requires of a
    spell: "the intended target (a specific monster, character, object, or area of effect) must be visible to the
    caster".

    Args:
        battlefield: The map.
        a: One square.
        b: The other square.

    Returns:
        True when nothing on the map blocks the line.

    Raises:
        ValueError: If `battlefield` isn't a `Battlefield`, or if either square is off the map.

    Examples:
        ```python
        from osrlib.core.tactical import Battlefield, has_line_of_sight

        room = Battlefield(width=5, height=5, blocked=((2, 2),))
        print(has_line_of_sight(room, (0, 2), (4, 2)), has_line_of_sight(room, (0, 0), (4, 4)))
        # False False
        print(has_line_of_sight(room, (0, 0), (4, 1)))
        # True
        ```
    """
    grid = _grid(battlefield)
    return _sees(grid, _on_map(grid, a, "a"), _on_map(grid, b, "b"))


def sight_line(battlefield: Battlefield, a: Square, b: Square) -> tuple[Square, ...] | None:
    """Return the squares the line of sight between two squares crosses, or None when the squares can't see each other.

    The line is the one [`has_line_of_sight`][osrlib.core.tactical.has_line_of_sight] judges, from the centre of `a`
    to the centre of `b`, and this function walks it the same way. So `sight_line(battlefield, a, b) is not None`
    equals `has_line_of_sight(battlefield, a, b)` for every pair of squares. The squares are the ones the line passes
    through. Where the line passes exactly through a corner where four squares meet, it goes from one square to the
    one diagonally across, and neither of the two squares beside the corner is in the result, though both have to be
    open for the line to pass.

    Use it to show a player the ground between a combatant and what it sees, such as the squares between a party and
    a monster beyond its light, or to draw the path of a missile or a ray. To ask only whether the line is open, call
    `has_line_of_sight`. Creatures never block the line, and light and darkness are up to the caller.

    Args:
        battlefield: The map.
        a: The square the line starts from.
        b: The square the line ends on.

    Returns:
        The squares in order from `a` to `b`, both included, each a neighbour of the one before it. From `b` to `a`
        they're the same squares in reverse. An open square's line to itself is that one square. None when a wall or
        a blocked square stops the line, or when either square is blocked.

    Raises:
        ValueError: If `battlefield` isn't a `Battlefield`, or if either square is off the map.

    Examples:
        ```python
        from osrlib.core.tactical import Battlefield, sight_line

        room = Battlefield(width=5, height=3, blocked=((2, 2),))
        print(sight_line(room, (0, 0), (4, 1)))
        # ((0, 0), (1, 0), (2, 0), (2, 1), (3, 1), (4, 1))
        print(sight_line(room, (2, 0), (4, 2)))
        # ((2, 0), (3, 1), (4, 2))
        print(sight_line(room, (0, 2), (4, 2)))
        # None
        ```
    """
    grid = _grid(battlefield)
    return _sight_line(grid, _on_map(grid, a, "a"), _on_map(grid, b, "b"))


def visible_squares(battlefield: Battlefield, origin: Square) -> tuple[Square, ...]:
    """Return every square that `origin` sees past the map's walls and blocked squares.

    Each square is judged by the rule of [`has_line_of_sight`][osrlib.core.tactical.has_line_of_sight]. Use it to draw
    what a combatant can see, or to list the targets a spell or a missile can reach before you check range. The result
    includes `origin`. It's empty for a blocked square, which sees nothing. Creatures don't block sight, and light and
    darkness are the caller's to apply.

    Args:
        battlefield: The map.
        origin: The square to look from.

    Returns:
        The squares, ordered by `y`, then by `x`.

    Raises:
        ValueError: If `battlefield` isn't a `Battlefield`, or if `origin` is off the map.

    Examples:
        ```python
        from osrlib.core.tactical import Battlefield, visible_squares

        corridor = Battlefield(width=4, height=2, walls=("2,0:west",))
        print(visible_squares(corridor, (0, 0)))
        # ((0, 0), (1, 0), (0, 1), (1, 1), (2, 1))
        ```
    """
    grid = _grid(battlefield)
    here = _on_map(grid, origin, "origin")
    if here in grid.blocked:
        return ()
    return tuple(
        (x, y) for y in range(grid.north, grid.south) for x in range(grid.west, grid.east) if _sees(grid, here, (x, y))
    )


def facing_toward(a: Square, b: Square) -> Facing:
    """Return the one of the eight directions that points most nearly from square `a` toward square `b`.

    Each direction covers 45 degrees, from 22.5 degrees on one side of it to 22.5 degrees on the other. The test is
    exact: with `major` the larger and `minor` the smaller of the differences in `x` and `y`, the direction is
    diagonal when `(major + minor)²` is more than `2 × major²`, and straight along the larger difference otherwise.
    The boundary between two sectors has an irrational slope, the tangent of 22.5 degrees, so no two squares ever lie
    on it, and there's never a tie to break. For a neighbouring square, the result is the step that reaches it.

    Use it to turn a combatant toward the square it moves to or attacks.

    Args:
        a: The square to look from.
        b: The square to look toward. It isn't `a`.

    Returns:
        The direction.

    Raises:
        ValueError: If either square isn't a pair of whole numbers, or if they're the same square.

    Examples:
        ```python
        from osrlib.core.tactical import facing_toward

        print(facing_toward((0, 0), (3, 1)).value, facing_toward((0, 0), (2, 1)).value)
        # east southeast
        print(facing_toward((4, 4), (4, 0)).value)
        # north
        ```
    """
    ax, ay = _square(a, "a")
    bx, by = _square(b, "b")
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        raise ValueError(f"a and b are the same square, {(ax, ay)}, so there's no direction between them")
    major, minor = max(abs(dx), abs(dy)), min(abs(dx), abs(dy))
    if (major + minor) ** 2 > 2 * major**2:
        step = ((dx > 0) - (dx < 0), (dy > 0) - (dy < 0))
    elif abs(dx) > abs(dy):
        step = ((dx > 0) - (dx < 0), 0)
    else:
        step = (0, (dy > 0) - (dy < 0))
    return _FACING_OF_VECTOR[step]


def in_rear_arc(defender: Square, facing: Facing, attacker: Square) -> bool:
    """Return whether `attacker` stands in the rear arc of a defender on `defender` who faces `facing`.

    The rear arc is the three directions behind the defender: the opposite of `facing` and its two
    [`neighbours`][osrlib.core.tactical.Facing.neighbours]. The attacker is in it when
    [`facing_toward`][osrlib.core.tactical.facing_toward] from the defender to the attacker is one of those three. For
    a neighbouring attacker, that's the three squares behind the defender. Farther away, it's the 135 degrees behind,
    measured the same way. Walls don't matter. Check sight or adjacency separately.

    Use it for a rule that reads where an attacker stands, such as a thief's back-stab, which the SRD's Thief page
    states as "When attacking an unaware opponent from behind".

    Args:
        defender: The defender's square.
        facing: The way the defender faces.
        attacker: The attacker's square. It isn't `defender`.

    Returns:
        True when the attacker is behind the defender.

    Raises:
        ValueError: If either square isn't a pair of whole numbers, if they're the same square, or if `facing` isn't a
            `Facing`.

    Examples:
        ```python
        from osrlib.core.tactical import Facing, in_rear_arc

        print(in_rear_arc((5, 5), Facing.NORTH, (4, 6)), in_rear_arc((5, 5), Facing.NORTH, (4, 5)))
        # True False
        ```
    """
    facing = _facing(facing, "facing")
    behind = facing.opposite
    return facing_toward(defender, attacker) in (behind, *behind.neighbours)


def exits_from(battlefield: Battlefield, square: Square) -> tuple[str, ...]:
    """Return the battlefield's exits on the four sides of `square`, the edges a combatant there can leave by.

    Use it to offer a combatant the way out of the battle when it stands beside an exit. To bring a combatant to an
    exit, find the squares beside one with this function, pick the cheapest to reach with
    [`nearest`][osrlib.core.tactical.nearest], then move there with
    [`shortest_path`][osrlib.core.tactical.shortest_path].

    Args:
        battlefield: The map.
        square: The square.

    Returns:
        The exit keys on the square's north, east, south, and west sides, in that order. Empty for a blocked square.

    Raises:
        ValueError: If `battlefield` isn't a `Battlefield`, or if `square` is off the map.

    Examples:
        ```python
        from osrlib.core.tactical import Battlefield, exits_from

        corridor = Battlefield(width=3, height=1, exits=("3,0:west",))
        print(exits_from(corridor, (2, 0)), exits_from(corridor, (1, 0)))
        # ('3,0:west',) ()
        ```
    """
    grid = _grid(battlefield)
    here = _on_map(grid, square, "square")
    if here in grid.blocked:
        return ()
    exits = {_parse_edge(key) for key in battlefield.exits}
    return tuple(_key(edge) for side in _SIDES if (edge := _side_edge(here, side)) in exits)


class AreaShape(_StrEnum):
    """The shapes of an area of effect that [`area_squares`][osrlib.core.tactical.area_squares] covers.

    The values are the `shape` strings of the catalog: a spell mode's
    [`TargetingSpec.shape`][osrlib.core.spells.TargetingSpec.shape], a magic item's effect `shape`, and the `shape` in a
    breath weapon's `params`. Each shape reads the dimensions its entry lists, in feet. A shape that points somewhere
    needs an aim square.
    """

    SPHERE = "sphere"
    """A circle on the map, centred on the origin square: `radius_feet`. *Fire ball* is a 20-foot sphere."""
    CUBE = "cube"
    """A block of squares around the origin: `side_feet`. *Death spell* fills a 60-foot cube."""
    SQUARE = "square"
    """The same block as `CUBE`: `side_feet`. *Bless* covers a 20-foot square."""
    LINE = "line"
    """A strip from the origin toward the aim: `length_feet` and `width_feet`. *Lightning bolt* is 60 feet by 5."""
    CONE = "cone"
    """A strip that widens from the origin toward the aim: `length_feet`, then `end_width_feet` and an optional
    `mouth_width_feet`, or `width_feet` for the far end. A dragon's cone is 2 feet wide at the mouth and 30 at the
    far end."""
    CLOUD = "cloud"
    """Either a strip from the origin toward the aim, like `LINE`, with `length_feet` and `width_feet` and an optional
    `height_feet`, or a circle centred on the origin with `diameter_feet`."""


def area_squares(
    battlefield: Battlefield,
    shape: str,
    dimensions: Mapping[str, Any],
    origin: Square,
    aim: Square | None = None,
) -> tuple[Square, ...]:
    """Return the squares an area of effect covers, from its shape and dimensions in the catalog.

    Pass the `shape` and the dimensions the way the catalog has them: a spell mode's
    [`TargetingSpec`][osrlib.core.spells.TargetingSpec] `shape` and `dimensions`, a magic item's effect `shape` and
    `dimensions`, or a breath weapon's `shape` and its `params`, which contain its dimensions with its other numbers.
    Keys the shape doesn't read are ignored. Each dimension is a whole number of feet: an `int`, or a `float` with no
    fraction, such as `20.0`. A string, a boolean, or a fraction such as `7.5` is refused.

    A square is covered when its centre lies inside the shape, measured from the centre of the origin square:

    - A `sphere`, or a `cloud` with a `diameter_feet`, covers each square whose centre is within the radius of the
      origin's centre, the edge included. It ignores `aim`.
    - A `cube` or a `square` is a block `side_feet` wide centred on the origin's centre. A centre on the block's north
      or west side is inside and one on its south or east side isn't, so the block is exactly `side_feet / 5` squares
      a side. A 10-foot cube covers the origin and the squares west, north, and northwest of it. It ignores `aim`.
    - A `line`, or a `cloud` with a `length_feet` and a `width_feet`, is a strip `width_feet` wide that starts at the
      origin's centre and runs `length_feet` toward the aim's centre. A centre at the start is inside and one at the
      far end isn't, so a 60-foot line along a row covers 12 squares, the origin and the 11 past it. The aim sets only
      the direction, so the strip runs its whole length however near the aim is. A centre on the left side of the
      strip, looking from the origin toward the aim, is inside, and one on the right side isn't, so a 10-foot-wide
      strip along a row is exactly 2 squares wide. A cloud's `height_feet` is ignored, because the map is flat.
    - A `cone` is the same strip, but it widens evenly from `mouth_width_feet` at the origin, 0 when it's absent, to
      `end_width_feet` at the far end. A cone that lists only `width_feet`, like a magic item's, has that width at the
      far end.
    - No strip is narrower or shorter than one square, 5 feet. Where a line or a cone is narrower than that, such as
      near a dragon's 2-foot mouth, it covers what a strip 5 feet wide along its axis covers. So the squares a strip
      covers always connect to the origin, whatever square it aims at.

    The origin square is always covered. A wall stops an area: a square is covered only when the origin sees it, as
    [`has_line_of_sight`][osrlib.core.tactical.has_line_of_sight] decides, so a *fire ball* doesn't burn through a
    wall. The test is made for each square on its own, so a pillar that hides part of a wide strip leaves the squares
    behind it uncovered while the strip goes on past it on either side. A blocked square is never covered.

    The caller chooses the origin. For a breath weapon or a cone from a wand, it's the square of the creature that
    breathes or the wand's wielder, whose own square the result includes. For a spell that goes off at a point, like
    *fire ball* or *lightning bolt*, it's the square the caster picks within range. Who an area affects, such as
    whether a caster in a *fire ball* is burned, is up to the caller. *Lightning bolt*'s bounce off a barrier back
    toward the caster isn't covered.

    Args:
        battlefield: The map.
        shape: The shape's name, an [`AreaShape`][osrlib.core.tactical.AreaShape] value.
        dimensions: The shape's measurements in feet, keyed by name.
        origin: The square the area starts from or is centred on. A combatant can stand on it.
        aim: For a `line`, a `cone`, or a `cloud` with a `length_feet`, the square it points toward, which isn't the
            origin. It gives only the direction, so any square works, on the map or off it, and not only in the eight
            directions. A shape that points off the map from its edge covers the squares it has on the map, which can
            be the origin alone. The other shapes ignore it.

    Returns:
        The covered squares, ordered by `y`, then by `x`.

    Raises:
        ValueError: If `battlefield` isn't a `Battlefield`, if `shape` isn't an `AreaShape` value, if `dimensions` isn't
            a mapping or lacks a dimension the shape needs, if a dimension isn't a whole number of feet or is below 1,
            or a `mouth_width_feet` below 0, if a cone
            has both `end_width_feet` and `width_feet` or a cloud has both `diameter_feet` and `length_feet`, if
            `origin` is off the map or blocked, or if a shape that points somewhere has no `aim`, an `aim` that isn't a
            pair of whole numbers, or an aim on the origin.

    Examples:
        ```python
        from osrlib.core.tactical import Battlefield, area_squares
        from osrlib.data import load_spells

        fire_ball = load_spells().get("fire_ball").mode("damage").targeting
        room = Battlefield(width=12, height=12, walls=tuple(f"{x},4:north" for x in range(12)))
        burned = area_squares(room, fire_ball.shape, fire_ball.dimensions, (5, 6))
        print(len(burned), min(y for _, y in burned))
        # 43 4

        print(area_squares(room, "line", {"length_feet": 20, "width_feet": 5}, (0, 0), aim=(3, 3)))
        # ((0, 0), (1, 1), (2, 2))
        ```
    """
    grid = _grid(battlefield)
    try:
        kind = AreaShape(shape)
    except ValueError:
        raise ValueError(
            f"shape has to be one of {', '.join(repr(value.value) for value in AreaShape)}, got {shape!r}"
        ) from None
    if not isinstance(dimensions, Mapping):
        raise ValueError(f"dimensions has to be a mapping of names to feet, got {type(dimensions).__name__}")
    centre = _open_square(grid, origin, "origin")
    reach, test = _area_test(kind, dimensions, grid, centre, aim)
    covered = [
        (x, y)
        for y in range(max(grid.north, centre[1] - reach), min(grid.south, centre[1] + reach + 1))
        for x in range(max(grid.west, centre[0] - reach), min(grid.east, centre[0] + reach + 1))
        if ((x, y) == centre or test(x - centre[0], y - centre[1])) and _sees(grid, centre, (x, y))
    ]
    return tuple(covered)


type _Inside = tuple[int, Any]


def _area_test(
    kind: AreaShape, dimensions: Mapping[str, Any], grid: _Grid, centre: Square, aim: Square | None
) -> _Inside:
    """Return how many squares the area reaches from its centre, and a test of a square's offset from the centre."""
    if kind is AreaShape.SPHERE:
        return _circle(_feet(dimensions, "radius_feet", kind) * 2)
    if kind in (AreaShape.CUBE, AreaShape.SQUARE):
        side = _feet(dimensions, "side_feet", kind)
        return (
            side // SQUARE_FEET + 1,
            lambda dx, dy: -side <= 2 * SQUARE_FEET * dx < side and -side <= 2 * SQUARE_FEET * dy < side,
        )
    if kind is AreaShape.CLOUD and "diameter_feet" in dimensions:
        if "length_feet" in dimensions:
            raise ValueError("a cloud has either a diameter_feet or a length_feet and a width_feet, not both")
        return _circle(_feet(dimensions, "diameter_feet", kind))
    length = _feet(dimensions, "length_feet", kind)
    if kind is AreaShape.CONE:
        if "end_width_feet" in dimensions and "width_feet" in dimensions:
            raise ValueError("a cone has either an end_width_feet or a width_feet for its far end, not both")
        if "end_width_feet" not in dimensions and "width_feet" not in dimensions:
            raise ValueError("the cone area needs an end_width_feet or a width_feet for its far end")
        end = _feet(dimensions, "end_width_feet" if "end_width_feet" in dimensions else "width_feet", kind)
        mouth = _feet(dimensions, "mouth_width_feet", kind, minimum=0) if "mouth_width_feet" in dimensions else 0
    else:
        end = mouth = _feet(dimensions, "width_feet", kind)
    target = _aim(grid, centre, aim, kind)
    return _strip(length, mouth, end, (target[0] - centre[0], target[1] - centre[1]))


def _circle(diameter: int) -> _Inside:
    """Return the reach and test of a circle `diameter` feet across: a centre within the radius, the edge included."""
    # In feet, a square's offset is 5 times its offset in squares, so the test is 25(dx² + dy²) ≤ (diameter / 2)².
    return (diameter // (2 * SQUARE_FEET) + 1, lambda dx, dy: 4 * SQUARE_FEET**2 * (dx * dx + dy * dy) <= diameter**2)


def _strip(length: int, mouth: int, end: int, direction: tuple[int, int]) -> _Inside:
    """Return the reach and test of a strip that widens evenly from `mouth` to `end` feet over `length` feet.

    With `d` the direction and `p` a square's offset, both in feet, `t = p·d / |d|` is how far along the strip the
    centre is and `s = (d × p) / |d|` how far to the side, negative on the left looking along `d` in a y-down grid. The
    half width at `t` is `mouth / 2 + (end − mouth) t / (2 length)`, and never less than half a square, and the length
    is never less than one square. A centre is
    inside when `0 ≤ t < length` and `−half ≤ s < half`. Both widths are centred on the axis, so the floor is the
    union of the strip's own test and the test of a strip one square wide. Multiplying through by `2 length |d|`
    leaves `|d| = √D` as the one irrational, which each test squares away.
    """
    ux, uy = direction[0] * SQUARE_FEET, direction[1] * SQUARE_FEET
    norm = ux * ux + uy * uy
    length = max(length, SQUARE_FEET)

    def within(side: int, along: int, start: int, finish: int) -> bool:
        widening = finish - start
        right = 2 * length * side - widening * along
        left = -2 * length * side - widening * along
        bound = (start * length) ** 2 * norm
        return (right < 0 or right * right < bound) and (left <= 0 or left * left <= bound)

    def inside(dx: int, dy: int) -> bool:
        px, py = dx * SQUARE_FEET, dy * SQUARE_FEET
        along = px * ux + py * uy
        if along < 0 or along * along >= length * length * norm:
            return False
        side = ux * py - uy * px
        return within(side, along, SQUARE_FEET, SQUARE_FEET) or within(side, along, mouth, end)

    return ((length + max(mouth, end, SQUARE_FEET)) // SQUARE_FEET + 1, inside)


def _feet(dimensions: Mapping[str, Any], key: str, kind: AreaShape, minimum: int = 1) -> int:
    """Return a dimension the shape needs: an `int`, or a `float` with no fraction, of `minimum` feet or more."""
    if key not in dimensions:
        raise ValueError(f"the {kind.value} area needs a {key}")
    value = dimensions[key]
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if type(value) is not int:
        raise ValueError(f"the {kind.value} area's {key} has to be a whole number of feet, got {value!r}")
    if value < minimum:
        raise ValueError(f"the {kind.value} area's {key} has to be {minimum} or more, got {value}")
    return value


def _aim(grid: _Grid, centre: Square, aim: Square | None, kind: AreaShape) -> Square:
    if aim is None:
        raise ValueError(f"the {kind.value} area points somewhere, so it needs an aim square")
    target = _square(aim, "aim")
    if target == centre:
        raise ValueError(f"aim is the origin, {centre}, so the {kind.value} area has no direction")
    return target


def _sees(grid: _Grid, a: Square, b: Square) -> bool:
    """Return whether two squares on the map see each other, as `_sight_line` walks the line between their centres."""
    return _sight_line(grid, a, b) is not None


def _sight_line(grid: _Grid, a: Square, b: Square) -> tuple[Square, ...] | None:
    """Return the squares the line of sight from `a` to `b` walks, both ends included, or None when sight is blocked.

    The walk follows the line between the two squares' centres exactly. In doubled coordinates a square's centre is
    at `(2x + 1, 2y + 1)` and its edges at even values. The line crosses each even `x` and each even `y` between its
    ends once. Crossing an even `x` alone is a straight step east or west, an even `y` alone a straight step north or
    south, and both at once a corner, which is a diagonal step. The line sees when the terrain allows each of those
    steps, which is the same check walked from either end, so the squares from `b` to `a` are these in reverse. A
    diagonal step walks neither of the two squares beside the corner, which the check only requires to be open.
    """
    if a in grid.blocked or b in grid.blocked:
        return None
    ax, ay = 2 * a[0] + 1, 2 * a[1] + 1
    dx, dy = 2 * (b[0] - a[0]), 2 * (b[1] - a[1])
    sx, sy = (dx > 0) - (dx < 0), (dy > 0) - (dy < 0)
    # Each crossing's place along the line, as a numerator over the common denominator |dx|·|dy|.
    scale_x, scale_y = abs(dy) or 1, abs(dx) or 1
    crossings_x = [((2 * k - ax) * sx) * scale_x for k in _between(a[0], b[0])]
    crossings_y = [((2 * k - ay) * sy) * scale_y for k in _between(a[1], b[1])]
    here = a
    walked = [a]
    i = j = 0
    while i < len(crossings_x) or j < len(crossings_y):
        next_x = crossings_x[i] if i < len(crossings_x) else None
        next_y = crossings_y[j] if j < len(crossings_y) else None
        if next_y is None or (next_x is not None and next_x < next_y):
            step, i = (sx, 0), i + 1
        elif next_x is None or next_y < next_x:
            step, j = (0, sy), j + 1
        else:
            step, i, j = (sx, sy), i + 1, j + 1
        if grid.step_problem(here, _FACING_OF_VECTOR[step]) is not None:
            return None
        here = (here[0] + step[0], here[1] + step[1])
        walked.append(here)
    return tuple(walked)


def _between(start: int, stop: int) -> range:
    """Return the grid lines, by index, that a line from the centre of square `start` to that of `stop` crosses."""
    return range(start + 1, stop + 1) if stop > start else range(start, stop, -1)


_FACING_OF_VECTOR = {vector: facing for facing, vector in _VECTORS.items()}


def _next(square: Square, facing: Facing) -> Square:
    dx, dy = _VECTORS[facing]
    return (square[0] + dx, square[1] + dy)


def _facing_of_step(a: Square, b: Square) -> Facing | None:
    """Return the direction of a step from `a` to its neighbour `b`, or None when they aren't neighbours."""
    return _FACING_OF_VECTOR.get((b[0] - a[0], b[1] - a[1]))


def _settle_from(
    grid: _Grid, origin: Square, budget: int | None, enemies: frozenset[Square], halts: frozenset[Square]
) -> Iterator[tuple[Square, int]]:
    """Yield each square reachable from `origin`, within `budget` when one is given, with the fewest points to it.

    The squares come cheapest first, then by `y`, then by `x`, and each cost is final when it's yielded, so a caller
    that needs only the cheapest squares stops early. A square in `halts` is entered but not left, unless it's the
    origin. The heap orders by cost, then `y`, then `x`, and neighbours are tried in clockwise order, so the work is
    the same on every run, although the costs don't depend on it.
    """
    costs = {origin: 0}
    heap = [(0, origin[1], origin[0])]
    while heap:
        cost, y, x = heapq.heappop(heap)
        here = (x, y)
        if cost > costs[here]:
            continue
        yield here, cost
        if here != origin and here in halts:
            continue
        for facing in _CLOCKWISE:
            there = _next(here, facing)
            if there in enemies or grid.step_problem(here, facing) is not None:
                continue
            total = cost + facing.step_cost
            if (budget is None or total <= budget) and total < costs.get(there, total + 1):
                costs[there] = total
                heapq.heappush(heap, (total, there[1], there[0]))


def _costs_to(
    grid: _Grid,
    origin: Square,
    goal: Square,
    budget: int | None,
    enemies: frozenset[Square],
    halts: frozenset[Square],
) -> dict[Square, int]:
    """Return the fewest points from squares to `goal`: final for the origin and every square on a cheapest path.

    The search runs backward from `goal` over the squares a mover from `origin` could leave. A square other than the
    origin is left only when it isn't in `halts` and the mover could enter it, so it's not in `enemies`. A step's
    terrain check is the same in both directions.

    It's an A* search. The heap orders a square by its cost to `goal` plus its distance from `origin` on an empty map,
    as [`distance_points`][osrlib.core.tactical.distance_points] measures it. That distance is never more than the cost
    of a real path from `origin` to the square, and it changes by no more than a step's cost across a step, so a
    square's cost is final when the square leaves the heap. The search stops when the smallest estimate left is more
    than the origin's final cost. By then every square whose estimate is that cost or less is settled, and every square
    on a cheapest path is among them. A square whose estimate is more than `budget` can't be on a path within it and
    isn't searched. The returned costs can include tentative ones, never less than the final ones, for squares the
    search reached but didn't settle.
    """
    ox, oy = origin

    def estimate(square: Square) -> int:
        dx, dy = abs(square[0] - ox), abs(square[1] - oy)
        return min(dx, dy) * DIAGONAL_STEP_COST + abs(dx - dy) * STRAIGHT_STEP_COST

    costs = {goal: 0}
    heap = [(estimate(goal), 0, goal[1], goal[0])]
    total: int | None = None
    while heap:
        bound, cost, y, x = heapq.heappop(heap)
        if total is not None and bound > total:
            break
        there = (x, y)
        if cost > costs[there]:
            continue
        if there == origin:
            total = cost
        for facing in _CLOCKWISE:
            here = _next(there, facing.opposite)
            if not grid.open(here) or (here != origin and (here in halts or here in enemies)):
                continue
            if grid.step_problem(here, facing) is not None:
                continue
            through = cost + facing.step_cost
            if through < costs.get(here, through + 1):
                guess = through + estimate(here)
                if budget is not None and guess > budget:
                    continue
                costs[here] = through
                heapq.heappush(heap, (guess, through, here[1], here[0]))
    return costs


def _square(value: object, name: str) -> Square:
    """Return a square as a tuple, from a tuple or a two-item list of whole numbers."""
    if (
        isinstance(value, tuple | list)
        and len(value) == 2
        and all(isinstance(part, int) and not isinstance(part, bool) for part in value)
    ):
        return (value[0], value[1])
    raise ValueError(f"{name} has to be a square, a pair of whole numbers, got {value!r}")


def _size(battlefield: Battlefield) -> str:
    """Describe a map's size for an error message, and its origin when that isn't `(0, 0)`."""
    size = f"{battlefield.width} by {battlefield.height} map"
    return size if battlefield.origin == (0, 0) else f"{size} at {battlefield.origin}"


def _on_map(grid: _Grid, value: object, name: str) -> Square:
    square = _square(value, name)
    if not grid.inside(square):
        raise ValueError(f"{name} {square} is off the {grid.size}")
    return square


def _open_square(grid: _Grid, value: object, name: str) -> Square:
    square = _on_map(grid, value, name)
    if square in grid.blocked:
        raise ValueError(f"{name} {square} is blocked, so nobody can stand there")
    return square


def _facing(value: object, name: str) -> Facing:
    if isinstance(value, Facing):
        return value
    try:
        return Facing(value)
    except ValueError:
        raise ValueError(f"{name} has to be a Facing, got {value!r}") from None


def _iterable(value: object, name: str) -> Iterable[Any]:
    if isinstance(value, str | bytes | Mapping) or not isinstance(value, Iterable):
        raise ValueError(f"{name} has to be a collection of squares, got {type(value).__name__}")
    return value


def _occupancy(grid: _Grid, values: object, name: str) -> frozenset[Square]:
    squares = frozenset(_on_map(grid, value, f"a square in {name}") for value in _iterable(values, name))
    return squares


def _three_occupancies(
    grid: _Grid, blocking: object, pass_through: object, stopping: object
) -> tuple[frozenset[Square], frozenset[Square], frozenset[Square]]:
    enemies = _occupancy(grid, blocking, "blocking")
    allies = _occupancy(grid, pass_through, "pass_through")
    halts = _occupancy(grid, stopping, "stopping")
    both = enemies & allies
    if both:
        raise ValueError(f"the square {min(both, key=lambda s: (s[1], s[0]))} is in both blocking and pass_through")
    return enemies, allies, halts


def _budget(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(f"budget has to be a whole number of 0 or more, got {value!r}")
    return value

"""Grid geometry for tactical combat: movement, distance, line of sight, facing, and areas of effect.

Tactical combat runs on a grid of 5-foot squares in the style of SSI's Gold Box games, whereas abstract combat
([`osrlib.crawl.battle`][osrlib.crawl.battle]) tracks party ranks and group distances without a map, in the style of
*The Bard's Tale* and *Wizardry*. This module provides pure, deterministic geometry functions with no session state,
creatures, or RNG streams. Call it directly in combat simulators, map editors, or custom front ends to calculate
reachable squares, check sight lines, or compute area templates. In a running
[`GameSession`][osrlib.crawl.session.GameSession], use [`osrlib.crawl.tactical`][osrlib.crawl.tactical] instead to
derive battlefields from dungeon levels and preview session-legal moves and actions.

A [`Battlefield`][osrlib.core.tactical.Battlefield] is a rectangle of 5-foot squares (`SQUARE_FEET = 5`) with blocked
squares, thin wall edges, and exit edges. Each [`Square`][osrlib.core.tactical.Square] is an `(x, y)` coordinate pair
with `x` increasing east and `y` increasing south from [`Battlefield.origin`][osrlib.core.tactical.Battlefield.origin]
(`(0, 0)` by default). A 10-foot dungeon cell maps to a `2x2` block of squares.

Functions in round-execution order:

- [`edge_key`][osrlib.core.tactical.edge_key]: format a canonical `"x,y:north"` or `"x,y:west"` key for `walls` and
  `exits`, and [`exits_from`][osrlib.core.tactical.exits_from] to list exit keys touching a square.
- [`movement_points`][osrlib.core.tactical.movement_points]: convert an encounter movement rate in feet into a round's
  point budget ([`STRAIGHT_STEP_COST`][osrlib.core.tactical.STRAIGHT_STEP_COST] = 2,
  [`DIAGONAL_STEP_COST`][osrlib.core.tactical.DIAGONAL_STEP_COST] = 3).
- [`reachable`][osrlib.core.tactical.reachable], [`nearest`][osrlib.core.tactical.nearest], and
  [`shortest_path`][osrlib.core.tactical.shortest_path]: find reachable destinations, lowest-cost goal squares, and
  deterministic routes; [`check_step`][osrlib.core.tactical.check_step] and
  [`check_path`][osrlib.core.tactical.check_path] return [`MoveProblem`][osrlib.core.tactical.MoveProblem] and
  [`PathCheck`][osrlib.core.tactical.PathCheck] diagnostics for illegal moves.
- [`adjacent`][osrlib.core.tactical.adjacent], [`distance_points`][osrlib.core.tactical.distance_points], and
  [`distance_feet`][osrlib.core.tactical.distance_feet]: test 5-foot melee reach and measure straight-line range.
- [`has_line_of_sight`][osrlib.core.tactical.has_line_of_sight], [`sight_line`][osrlib.core.tactical.sight_line], and
  [`visible_squares`][osrlib.core.tactical.visible_squares]: test visibility between squares, trace sight rays, and
  list visible squares.
- [`facing_toward`][osrlib.core.tactical.facing_toward] and [`in_rear_arc`][osrlib.core.tactical.in_rear_arc]: compute
  eight-way [`Facing`][osrlib.core.tactical.Facing] bearings and test rear-arc flanking.
- [`area_squares`][osrlib.core.tactical.area_squares]: compute squares covered by an
  [`AreaShape`][osrlib.core.tactical.AreaShape] spell, item, or breath template.

Movement functions accept plain coordinate collections instead of creature objects: `blocking` for impassable squares
(such as enemies), `pass_through` for squares a mover can cross without ending on (such as allies), and `stopping` for
squares that end movement upon entry (such as squares adjacent to able enemies). Every function validates its inputs
up front and raises `ValueError` on invalid arguments, returning ordered tuples rather than sets.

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
"""Side length in feet of one [`Battlefield`][osrlib.core.tactical.Battlefield] square.

A `2x2` block of squares corresponds to one 10-foot dungeon cell. Melee reach covers adjacent squares as tested by
[`adjacent`][osrlib.core.tactical.adjacent].
"""

STRAIGHT_STEP_COST = 2
"""Movement-point cost of a cardinal step (`NORTH`, `EAST`, `SOUTH`, or `WEST`): one 5-foot square.

Compare step totals against the round budget from [`movement_points`][osrlib.core.tactical.movement_points]. Any
combatant with a positive movement rate receives at least this many points per round.
"""

DIAGONAL_STEP_COST = 3
"""Movement-point cost of a diagonal step (`NORTHEAST`, `SOUTHEAST`, `SOUTHWEST`, or `NORTHWEST`).

Approximates the ~7-foot diagonal at 1.5x a cardinal step: two diagonal steps cost 6 points (15 feet), and one cardinal
plus one diagonal step costs 5 points. [`distance_points`][osrlib.core.tactical.distance_points] uses the same ratio.
"""

MAX_BATTLEFIELD_SIDE = 128
"""Maximum width or height of a [`Battlefield`][osrlib.core.tactical.Battlefield] in squares (640 feet, or 64 dungeon
cells).

Caps grid pathfinding, visibility, and area calculations across this module.
"""

Square = tuple[int, int]
"""Coordinates `(x, y)` of a square on a [`Battlefield`][osrlib.core.tactical.Battlefield].

`x` increases east and `y` increases south from [`Battlefield.origin`][osrlib.core.tactical.Battlefield.origin]
(`(0, 0)` by default). Functions in this module accept either a two-element `tuple` (such as `(3, 0)`) or a two-element
`list` (such as decoded JSON) and always return tuples. Call
[`Battlefield.in_bounds`][osrlib.core.tactical.Battlefield.in_bounds] to test whether a coordinate pair lies on a map.
"""


class Facing(_StrEnum):
    """Eight compass directions for combatant orientation and single-square steps, ordered clockwise from north.

    Iterating `Facing` yields `NORTH`, `NORTHEAST`, `EAST`, `SOUTHEAST`, `SOUTH`, `SOUTHWEST`, `WEST`, and `NORTHWEST`.
    Pathfinding functions break equal-cost ties in this clockwise order so routes stay deterministic. Serialized saves
    and events use the lowercase string values (such as `"northeast"`).

    The four cardinal members (`NORTH`, `EAST`, `SOUTH`, `WEST`) also identify square sides in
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
    """Decreasing `y` (upward on the grid)."""
    NORTHEAST = "northeast"
    """Increasing `x` and decreasing `y`."""
    EAST = "east"
    """Increasing `x` (rightward on the grid)."""
    SOUTHEAST = "southeast"
    """Increasing `x` and increasing `y`."""
    SOUTH = "south"
    """Increasing `y` (downward on the grid)."""
    SOUTHWEST = "southwest"
    """Decreasing `x` and increasing `y`."""
    WEST = "west"
    """Decreasing `x` (leftward on the grid)."""
    NORTHWEST = "northwest"
    """Decreasing `x` and decreasing `y`."""

    @property
    def vector(self) -> tuple[int, int]:
        """Step offset `(dx, dy)` for one square in this direction.

        For example, `(0, -1)` for north or `(1, 1)` for southeast; each component is `-1`, `0`, or `1`.
        """
        return _VECTORS[self]

    @property
    def opposite(self) -> Facing:
        """Direction 180 degrees opposite, such as `SOUTH` for `NORTH` or `SOUTHWEST` for `NORTHEAST`."""
        return _CLOCKWISE[(_INDEX[self] + 4) % 8]

    @property
    def neighbours(self) -> tuple[Facing, Facing]:
        """Adjacent directions 45 degrees counter-clockwise then clockwise.

        For example, `NORTH.neighbours` is `(NORTHWEST, NORTHEAST)`. Used with `opposite` by
        [`in_rear_arc`][osrlib.core.tactical.in_rear_arc] to define the three-sector rear arc.
        """
        index = _INDEX[self]
        return (_CLOCKWISE[(index - 1) % 8], _CLOCKWISE[(index + 1) % 8])

    @property
    def is_diagonal(self) -> bool:
        """Whether this direction steps diagonally (changing both `x` and `y`), such as `NORTHEAST`."""
        return _INDEX[self] % 2 == 1

    @property
    def step_cost(self) -> int:
        """Movement points required for one step in this direction.

        Equals [`DIAGONAL_STEP_COST`][osrlib.core.tactical.DIAGONAL_STEP_COST] when `is_diagonal` is `True`, else
        [`STRAIGHT_STEP_COST`][osrlib.core.tactical.STRAIGHT_STEP_COST].
        """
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
    """Return the canonical `"x,y:north"` or `"x,y:west"` edge key for `side` of `square`.

    Pass the returned string into [`Battlefield.walls`][osrlib.core.tactical.Battlefield.walls],
    [`Battlefield.exits`][osrlib.core.tactical.Battlefield.exits],
    [`Battlefield.with_wall`][osrlib.core.tactical.Battlefield.with_wall], or
    [`MoveCombatant.exit`][osrlib.crawl.commands.MoveCombatant.exit]. Every grid edge normalizes to a single key: a
    square's south edge is the `north` edge of `(x, y + 1)`, and its east edge is the `west` edge of `(x + 1, y)`, so
    `edge_key((0, 0), Facing.EAST)` and `edge_key((1, 0), Facing.WEST)` both return `"1,0:west"`.

    Boundary edges on the east or south side of a map reference the coordinate one step past the map (for example,
    `"6,0:west"` on the east boundary of a 6-square-wide map starting at `(0, 0)`).

    Args:
        square: Non-negative `(x, y)` coordinate pair.
        side: Cardinal side of `square` (`Facing.NORTH`, `EAST`, `SOUTH`, or `WEST`).

    Returns:
        Normalized edge key string, unchecked against any specific `Battlefield` bounds.

    Raises:
        ValueError: If `square` is not a pair of non-negative `int` coordinates, or `side` is diagonal.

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
    """Rectangular 5-foot square combat map with blocked squares, interior walls, and exit edges.

    Construct one directly for standalone geometry calls or pass it to
    [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield] to supply a custom map for a session encounter. In dungeon
    play without `SetBattlefield`, [`derive_field`][osrlib.crawl.tactical.derive_field] builds one automatically from
    the dungeon level.

    Adjacent in-bounds, unblocked squares are open to movement and sight unless `walls` lists the edge between them
    (unlike [`LevelSpec`][osrlib.crawl.dungeon.LevelSpec], where edges default to walls). Outer map boundaries always
    block movement and sight unless crossed as an exit. Normal pathfinding never crosses `exits`; call
    [`exits_from`][osrlib.core.tactical.exits_from] to list exit keys touching a square.

    `Battlefield` is frozen and JSON-serializable. Use [`with_wall`][osrlib.core.tactical.Battlefield.with_wall],
    [`without_wall`][osrlib.core.tactical.Battlefield.without_wall],
    [`with_exit`][osrlib.core.tactical.Battlefield.with_exit],
    [`without_exit`][osrlib.core.tactical.Battlefield.without_exit], or `model_copy(update=...)` to produce a validated
    copy when terrain changes mid-battle (such as opening or closing a door).

    Validation raises `pydantic.ValidationError` when:

    - `width` or `height` is outside `1..MAX_BATTLEFIELD_SIDE` (`128`).
    - `origin` is not a pair of non-negative integers.
    - `blocked` contains an out-of-bounds or duplicate square.
    - `walls` or `exits` contains a non-canonical key (use [`edge_key`][osrlib.core.tactical.edge_key]), an off-map
      edge, or a duplicate.
    - `walls` lists an outer boundary edge (outer boundaries are already walls).
    - An exit lies inside the map without a matching entry in `walls`, or has no unblocked in-bounds square beside it.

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
    """East-west span in 5-foot squares, from `1` to
    [`MAX_BATTLEFIELD_SIDE`][osrlib.core.tactical.MAX_BATTLEFIELD_SIDE]."""

    height: Annotated[int, Field(strict=True, ge=1, le=MAX_BATTLEFIELD_SIDE)]
    """North-south span in 5-foot squares, from `1` to
    [`MAX_BATTLEFIELD_SIDE`][osrlib.core.tactical.MAX_BATTLEFIELD_SIDE]."""

    origin: Square = (0, 0)
    """Northwest square `(x, y)` where coordinate numbering starts (non-negative integers). In-bounds squares span
    `origin[0]..origin[0] + width - 1` and `origin[1]..origin[1] + height - 1`."""

    blocked: tuple[Square, ...] = ()
    """Impassable, opaque squares (such as pillars or solid rock).

    Each entry must be unique and in bounds. Stored sorted by `(y, x)` regardless of input order so equivalent maps
    compare equal and serialize identically.
    """

    walls: tuple[str, ...] = ()
    """Interior edges that block movement and sight, formatted by [`edge_key`][osrlib.core.tactical.edge_key].

    Outer map boundaries act as walls automatically and must not be listed here. Stored sorted by `(y, x)` with
    `"north"` before `"west"` so opening and re-closing a door restores an identical `Battlefield`.
    """

    exits: tuple[str, ...] = ()
    """Edges across which combatants can flee the battlefield, formatted by [`edge_key`][osrlib.core.tactical.edge_key].

    Each entry must lie on the map's outer boundary or also appear in `walls`, and must touch at least one unblocked
    in-bounds square. Stored in the same canonical order as `walls`.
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
        """Return a validated copy of the battlefield with the fields in `update` replaced.

        Args:
            update: Mapping of field names to replacement values, or `None` to copy without changes.
            deep: If `True`, deep-copy field values via `copy.deepcopy`.

        Returns:
            New `Battlefield` instance with fresh internal geometry caches; `self` is unchanged.

        Raises:
            pydantic.ValidationError: If the updated fields violate `Battlefield` invariants.
        """
        copied = super().model_copy(update=update, deep=deep)
        if update:
            # The copy's fields differ, so it parses its own walls and blocked squares when a function first reads them.
            copied.__pydantic_private__["_cache"] = _GridCache()  # pyright: ignore[reportOptionalSubscript]
        return copied

    def in_bounds(self, square: Square) -> bool:
        """Return whether `square` lies within the battlefield rectangle (including `blocked` squares).

        Args:
            square: Coordinate pair `(x, y)` as a tuple or two-element list.

        Returns:
            `True` when `origin[0] <= x < origin[0] + width` and `origin[1] <= y < origin[1] + height`.

        Raises:
            ValueError: If `square` is not a pair of integers.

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
        """Return a copy of the battlefield with an interior wall added on `key` (for example, when a door closes).

        Args:
            key: Interior edge key from [`edge_key`][osrlib.core.tactical.edge_key].

        Returns:
            New `Battlefield` with `key` inserted into `walls` in canonical order; `self` is unchanged.

        Raises:
            ValueError: If `key` is already in `walls`, lies on the outer boundary, is out of bounds, or is malformed
                (`pydantic.ValidationError` is a subclass of `ValueError`).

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
        """Return a copy of the battlefield with `key` removed from `walls` (for example, when an interior door opens).

        Args:
            key: Edge key currently present in `walls`.

        Returns:
            New `Battlefield` without `key` in `walls`; `self` is unchanged.

        Raises:
            ValueError: If `key` is not in `walls`, or if `key` is also an interior exit in `exits` (call
                [`without_exit`][osrlib.core.tactical.Battlefield.without_exit] first).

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
        """Return a copy of the battlefield with `key` added to `exits` (such as when a boundary door opens).

        An exit must lie on the outer boundary or on an edge in `walls`, so combatants cross it only when leaving the
        battlefield rather than walking through it during normal movement.

        Args:
            key: Edge key from [`edge_key`][osrlib.core.tactical.edge_key].

        Returns:
            New `Battlefield` with `key` inserted into `exits` in canonical order; `self` is unchanged.

        Raises:
            ValueError: If `key` is already in `exits`, is out of bounds, lies inside the map without a matching entry
                in `walls`, or touches no unblocked in-bounds square (`pydantic.ValidationError` is a subclass of
                `ValueError`).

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
        """Return a copy of the battlefield with `key` removed from `exits` (such as when a boundary door closes).

        Any underlying entry in `walls` remains intact.

        Args:
            key: Edge key currently present in `exits`.

        Returns:
            New `Battlefield` without `key` in `exits`; `self` is unchanged.

        Raises:
            ValueError: If `key` is not in `exits`.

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
    """Reason a single step or path fails movement validation.

    Returned by [`check_step`][osrlib.core.tactical.check_step] and [`check_path`][osrlib.core.tactical.check_path].
    Serialized rejections (`tactical.move.illegal_step` `problem` param) and
    [`CombatantBlockedEvent.problem`][osrlib.crawl.events.CombatantBlockedEvent.problem] use the lowercase string
    values, such as `"cut_corner"`.

    Examples:
        ```python
        from osrlib.core.tactical import Battlefield, Facing, MoveProblem, check_step

        room = Battlefield(width=2, height=2, blocked=((1, 0),))
        print(check_step(room, (0, 0), Facing.SOUTHEAST) is MoveProblem.CUT_CORNER)
        # True
        ```
    """

    NOT_A_STEP = "not_a_step"
    """Two consecutive path entries are identical or non-adjacent."""
    OUT_OF_BOUNDS = "out_of_bounds"
    """Step leaves the battlefield bounds."""
    BLOCKED = "blocked"
    """Step enters a square in [`Battlefield.blocked`][osrlib.core.tactical.Battlefield.blocked]."""
    WALL = "wall"
    """Cardinal step crosses an edge in [`Battlefield.walls`][osrlib.core.tactical.Battlefield.walls]."""
    CUT_CORNER = "cut_corner"
    """Diagonal step cuts past a wall or blocked square.

    A diagonal step requires both orthogonal intermediate squares to be in bounds and unblocked, with none of the four
    adjacent edges in `walls`.
    """
    OCCUPIED = "occupied"
    """Step enters a square in `blocking` (such as an enemy's square)."""
    STOPPED = "stopped"
    """Path continues past a square in `stopping` (where movement must end upon entry)."""
    CANNOT_STOP = "cannot_stop"
    """Path ends on a square in `pass_through` (which the mover may cross but not finish on)."""


class PathCheck(_Model):
    """Result of [`check_path`][osrlib.core.tactical.check_path]: movement-point cost and any validation failure.

    Examples:
        ```python
        from osrlib.core.tactical import Battlefield, check_path

        room = Battlefield(width=4, height=3, walls=("2,1:west",))
        result = check_path(room, [(0, 1), (1, 1), (2, 1)])
        print(result.allowed, result.cost, result.problem.value, result.step)
        # False 2 wall 2
        ```
    """

    model_config = ConfigDict(frozen=True)

    cost: int
    """Movement points of all valid steps before the first failure, or total path cost when `allowed` is `True` (`0` for
    a single-square path)."""

    problem: MoveProblem | None = None
    """First [`MoveProblem`][osrlib.core.tactical.MoveProblem] encountered along the path, or `None` when legal."""

    step: int | None = None
    """Zero-based index in `path` of the offending destination square (or the final square for `CANNOT_STOP`), or `None`
    when legal."""

    @property
    def allowed(self) -> bool:
        """Whether `problem` is `None`.

        Compare `cost` against [`movement_points`][osrlib.core.tactical.movement_points] separately to enforce a
        round's movement budget.
        """
        return self.problem is None


def movement_points(rate_feet: int) -> int:
    """Convert an encounter movement rate in feet into tactical movement points for one round.

    Computes `max(2, rate_feet * 2 // 5)` for any positive rate so one 5-foot cardinal step costs
    [`STRAIGHT_STEP_COST`][osrlib.core.tactical.STRAIGHT_STEP_COST] (`2`) and any mobile creature (even a 3-foot grey
    ooze) can move at least one square per round. Returns `0` when `rate_feet` is `0`.

    Pass a character's encounter rate (`character.movement_rate(ruleset) // 3`, or doubled under *haste*) or a
    monster's `encounter_feet` rate, then pass the returned budget to [`reachable`][osrlib.core.tactical.reachable],
    [`nearest`][osrlib.core.tactical.nearest], or [`shortest_path`][osrlib.core.tactical.shortest_path].

    Args:
        rate_feet: Non-negative encounter movement rate in feet (one-third of base exploration rate in B/X).

    Returns:
        Movement-point budget for the round (`16` for a standard 40-foot encounter rate).

    Raises:
        ValueError: If `rate_feet` is negative, a `bool`, or not an `int`.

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
    """Validate a single step from `square` in direction `facing`, returning `None` when legal.

    Checks map bounds, `battlefield.blocked`, `battlefield.walls`, diagonal corner-cutting, and `blocking`. Diagonal
    steps require both orthogonal intermediate squares to be open with none of their four shared edges in `walls`;
    squares in `blocking` do not block diagonal corners, so a mover can step diagonally between two enemies standing
    corner to corner.

    Use this to test individual compass directions from a square. To validate a multi-square route including ally
    pass-through and melee-engagement stopping rules, call [`check_path`][osrlib.core.tactical.check_path] instead.

    Args:
        battlefield: Tactical map to check against.
        square: Unblocked in-bounds starting square.
        facing: Step direction.
        blocking: In-bounds squares the mover cannot enter, such as enemy positions.

    Returns:
        `None` when the step is legal, or the first matching [`MoveProblem`][osrlib.core.tactical.MoveProblem]
        (`OUT_OF_BOUNDS`, `BLOCKED`, `WALL`, `CUT_CORNER`, or `OCCUPIED`).

    Raises:
        ValueError: If `battlefield` is not a `Battlefield`, `square` is out of bounds or blocked, `facing` is not a
            `Facing`, or `blocking` contains an out-of-bounds coordinate.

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
    """Validate a multi-square movement `path` and compute its movement-point cost.

    `path` starts on the mover's current square, and every subsequent step must pass
    [`check_step`][osrlib.core.tactical.check_step]. Entering a `stopping` square ends movement (continuing past it
    fails with `MoveProblem.STOPPED`), and finishing on a `pass_through` square fails with `MoveProblem.CANNOT_STOP`
    (the starting square is exempt from both checks).

    `check_path` does not enforce a movement budget; compare [`PathCheck.cost`][osrlib.core.tactical.PathCheck.cost]
    against [`movement_points`][osrlib.core.tactical.movement_points] directly. Use this to validate player-drawn paths
    on a standalone `Battlefield`; in a running session, use
    [`GameSession.preview`][osrlib.crawl.session.GameSession.preview] on
    [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] instead. To find a route automatically, call
    [`shortest_path`][osrlib.core.tactical.shortest_path].

    Args:
        battlefield: Tactical map to validate against.
        path: Ordered sequence of squares starting at the mover's current square.
        blocking: In-bounds squares the mover cannot enter (such as enemies).
        pass_through: In-bounds squares the mover can traverse but not finish on (such as allies).
        stopping: In-bounds squares that end movement upon entry (such as squares adjacent to able enemies).

    Returns:
        [`PathCheck`][osrlib.core.tactical.PathCheck] containing accumulated cost and any validation failure.

    Raises:
        ValueError: If `battlefield` is not a `Battlefield`, `path` is empty or contains non-integer coordinates, the
            starting square is out of bounds or blocked, any occupancy collection contains an out-of-bounds square, or a
            square appears in both `blocking` and `pass_through`.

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
    """Return all destination squares reachable from `start` within `budget`, paired with minimum step cost.

    Includes `start` at cost `0`, omits `pass_through` squares other than `start`, and stops expanding through
    `stopping` squares once entered (matching [`check_path`][osrlib.core.tactical.check_path]). Pass `budget=None` for
    unbounded reachability across multiple rounds.

    Use this to highlight every valid move destination for a combatant (`dict(reachable(...))` gives `O(1)` cost
    lookups). When you only need the closest destination among specific candidate squares (such as squares adjacent to a
    target or exit), call [`nearest`][osrlib.core.tactical.nearest] instead to avoid flooding the rest of the map. In a
    running session, call [`preview_tactical_turn`][osrlib.crawl.tactical.preview_tactical_turn] instead.

    Args:
        battlefield: Tactical map to search.
        start: Unblocked in-bounds starting square.
        budget: Maximum movement points (from [`movement_points`][osrlib.core.tactical.movement_points]), or `None` for
            no limit.
        blocking: In-bounds squares the mover cannot enter.
        pass_through: In-bounds squares the mover can traverse but not finish on.
        stopping: In-bounds squares that halt movement upon entry.

    Returns:
        `(square, cost)` pairs sorted by `(cost, y, x)`.

    Raises:
        ValueError: If `battlefield` is not a `Battlefield`, `start` is out of bounds or blocked, `budget` is negative
            or not an `int` or `None`, any occupancy collection contains an out-of-bounds square, or `blocking` and
            `pass_through` overlap.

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
    """Return the subset of `goals` reachable from `start` at the lowest movement-point cost.

    Applies the same occupancy and stopping rules as [`reachable`][osrlib.core.tactical.reachable], omitting blocked,
    unreachable, and `pass_through` goal squares (other than `start`, which costs `0`). Search terminates as soon as all
    minimum-cost goals are settled, scaling with distance to the nearest goal rather than total map area. Pass a chosen
    goal square to [`shortest_path`][osrlib.core.tactical.shortest_path] to build the step-by-step route.

    Args:
        battlefield: Tactical map to search.
        start: Unblocked in-bounds starting square.
        goals: Candidate destination squares (blocked squares in `goals` are ignored rather than raising).
        budget: Maximum movement points, or `None` for no limit.
        blocking: In-bounds squares the mover cannot enter.
        pass_through: In-bounds squares the mover can traverse but not finish on.
        stopping: In-bounds squares that halt movement upon entry.

    Returns:
        `(square, cost)` pairs sharing the minimum cost, sorted by `(y, x)`, or `()` if `goals` is empty or unreachable
        within `budget`.

    Raises:
        ValueError: If `battlefield` is not a `Battlefield`, `start` is out of bounds or blocked, `goals` is not a
            collection or contains an out-of-bounds square, `budget` is negative or not an `int` or `None`, any
            occupancy collection contains an out-of-bounds square, or `blocking` and `pass_through` overlap.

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
    """Return the lowest-cost legal path from `start` to `goal`, or `None` if unreachable within `budget`.

    Breaks equal-cost ties deterministically at every step using the clockwise order of
    [`Facing`][osrlib.core.tactical.Facing] starting at `NORTH`. Path cost equals the cost reported for `goal` by
    [`reachable`][osrlib.core.tactical.reachable] under the rules of [`check_path`][osrlib.core.tactical.check_path].

    Call [`nearest`][osrlib.core.tactical.nearest] first when selecting among multiple candidate goals, then pass the
    chosen goal here to obtain a tuple ready for [`MoveCombatant.path`][osrlib.crawl.commands.MoveCombatant.path].

    Args:
        battlefield: Tactical map to search.
        start: Unblocked in-bounds starting square.
        goal: In-bounds destination square.
        budget: Maximum movement points, or `None` for no limit.
        blocking: In-bounds squares the mover cannot enter.
        pass_through: In-bounds squares the mover can traverse but not finish on.
        stopping: In-bounds squares that halt movement upon entry.

    Returns:
        Ordered tuple of squares from `start` to `goal` (`(start,)` when `goal == start`), or `None` if no valid path
        exists within `budget` (including when `goal` is blocked, in `blocking`, or in `pass_through`).

    Raises:
        ValueError: If `battlefield` is not a `Battlefield`, `start` is out of bounds or blocked, `goal` is out of
            bounds, `budget` is negative or not an `int` or `None`, any occupancy collection contains an out-of-bounds
            square, or `blocking` and `pass_through` overlap.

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
    """Return unobstructed step-cost distance between `a` and `b` in movement points.

    Equals the cost of a shortest path on an empty grid (`min(dx, dy) * 3 + abs(dx - dy) * 2`), using
    [`DIAGONAL_STEP_COST`][osrlib.core.tactical.DIAGONAL_STEP_COST] and
    [`STRAIGHT_STEP_COST`][osrlib.core.tactical.STRAIGHT_STEP_COST]. Requires no `Battlefield`, so coordinates can be
    arbitrary integers. For range in feet, call [`distance_feet`][osrlib.core.tactical.distance_feet].

    Args:
        a: First coordinate pair `(x, y)`.
        b: Second coordinate pair `(x, y)`.

    Returns:
        Non-negative distance in movement points (`0` when `a == b`).

    Raises:
        ValueError: If either coordinate is not a pair of integers.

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
    """Return straight-line grid range in feet between `a` and `b`, ignoring obstacles.

    Computes `distance_points(a, b) * 5 // 2` (see [`distance_points`][osrlib.core.tactical.distance_points]), so one
    cardinal step is `5` feet, one diagonal step is `7` feet, and two diagonal steps are `15` feet. Compare the result
    against weapon range bands or spell `range_feet`. Do not use `distance_feet` to test 5-foot melee reach (diagonal
    neighbors are `7` feet apart); call [`adjacent`][osrlib.core.tactical.adjacent] instead.

    Args:
        a: First coordinate pair `(x, y)`.
        b: Second coordinate pair `(x, y)`.

    Returns:
        Non-negative range in feet (`0` when `a == b`).

    Raises:
        ValueError: If either coordinate is not a pair of integers.

    Examples:
        ```python
        from osrlib.core.tactical import distance_feet

        print(distance_feet((0, 0), (1, 0)), distance_feet((0, 0), (1, 1)), distance_feet((0, 0), (2, 2)))
        # 5 7 15
        ```
    """
    return distance_points(a, b) * SQUARE_FEET // STRAIGHT_STEP_COST


def adjacent(battlefield: Battlefield, a: Square, b: Square) -> bool:
    """Return whether `a` and `b` are melee-adjacent on `battlefield`.

    Covers all eight surrounding squares (including the four diagonals) when both squares are unblocked, no wall
    separates them, and a diagonal reach does not cut a corner past a wall or blocked square. Ignores creature
    occupancy, so two enemies standing corner to corner do not block diagonal melee reach between the other two corners.
    Returns `False` when `a == b` or either square is blocked.

    Args:
        battlefield: Tactical map to check against.
        a: First in-bounds square.
        b: Second in-bounds square.

    Returns:
        `True` when a melee attack or touch spell can reach between `a` and `b`.

    Raises:
        ValueError: If `battlefield` is not a `Battlefield`, or either square is out of bounds.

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
    """Return whether square centers `a` and `b` have unobstructed line of sight across `battlefield`.

    Traces an exact integer ray between square centers. Any wall or blocked square along the ray blocks sight, and a
    ray passing directly through a grid vertex requires both adjacent squares to be open and all four meeting edges to
    have no walls (preventing sight from grazing pillar corners or wall ends).

    Visibility is symmetric (`has_line_of_sight(bf, a, b) == has_line_of_sight(bf, b, a)`), an open square sees itself,
    and a blocked square sees nothing. Creature occupancy, lighting, and blindness are not checked here. To obtain the
    squares along the ray, call [`sight_line`][osrlib.core.tactical.sight_line]; to enumerate every square visible from
    one origin, call [`visible_squares`][osrlib.core.tactical.visible_squares].

    Args:
        battlefield: Tactical map to check against.
        a: First in-bounds square.
        b: Second in-bounds square.

    Returns:
        `True` when terrain does not block the center-to-center ray.

    Raises:
        ValueError: If `battlefield` is not a `Battlefield`, or either square is out of bounds.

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
    """Return the ordered squares crossed by the sight ray from `a` to `b`, or `None` if blocked.

    Uses the exact center-to-center ray of [`has_line_of_sight`][osrlib.core.tactical.has_line_of_sight], so
    `sight_line(bf, a, b) is not None` always equals `has_line_of_sight(bf, a, b)`. When the ray passes directly through
    an open grid vertex, it steps diagonally without including the two orthogonal corner squares (though both must be
    open for the ray to pass).

    Use this to draw missile or spell trajectories or reveal sight corridors; call `has_line_of_sight` instead when you
    only need a boolean check.

    Args:
        battlefield: Tactical map to trace across.
        a: Starting in-bounds square.
        b: Ending in-bounds square.

    Returns:
        Adjacent squares from `a` through `b` inclusive (`(a,)` when `a == b` on an open square; reversed when `a` and
        `b` are swapped), or `None` if a wall or blocked square obstructs the ray.

    Raises:
        ValueError: If `battlefield` is not a `Battlefield`, or either square is out of bounds.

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
    """Return all squares on `battlefield` with unobstructed sight from `origin`.

    Tests each square with [`has_line_of_sight`][osrlib.core.tactical.has_line_of_sight]. Includes `origin` when
    `origin` is unblocked, and returns `()` when `origin` is blocked. Ignores creatures, light, and range; filter by
    [`distance_feet`][osrlib.core.tactical.distance_feet] afterward when enforcing weapon or spell range.

    Args:
        battlefield: Tactical map to scan.
        origin: In-bounds vantage square.

    Returns:
        Visible squares sorted by `(y, x)`.

    Raises:
        ValueError: If `battlefield` is not a `Battlefield`, or `origin` is out of bounds.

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
    """Return the eight-way [`Facing`][osrlib.core.tactical.Facing] bearing from `a` to a distinct square `b`.

    Divides the plane into eight 45-degree sectors centered on each compass direction (`(major + minor) ** 2 > 2 *
    major ** 2` selects a diagonal sector using exact integer arithmetic). Because `tan(22.5 deg)` is irrational, no
    integer grid displacement ever falls on a sector boundary, so no tie-breaking is needed.

    Args:
        a: Origin square `(x, y)`.
        b: Target square `(x, y)`, distinct from `a`.

    Returns:
        Closest eight-way compass `Facing` from `a` toward `b`.

    Raises:
        ValueError: If either coordinate is not a pair of integers, or `a == b`.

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
    """Return whether `attacker` lies in the 135-degree rear arc behind `defender`.

    Tests whether [`facing_toward`][osrlib.core.tactical.facing_toward] from `defender` to `attacker` matches
    `facing.opposite` or either of `facing.opposite.neighbours` (see
    [`Facing.neighbours`][osrlib.core.tactical.Facing.neighbours]). For adjacent combatants, that covers the three
    squares directly behind `defender` (negating shields in melee and enabling rear-arc back-stabs). Check
    [`adjacent`][osrlib.core.tactical.adjacent] or [`has_line_of_sight`][osrlib.core.tactical.has_line_of_sight]
    separately, because `in_rear_arc` tests bearing alone without reading walls.

    Args:
        defender: Defender's square `(x, y)`.
        facing: Defender's current orientation.
        attacker: Attacker's square `(x, y)`, distinct from `defender`.

    Returns:
        `True` when `attacker` lies in one of the three rear compass sectors of `defender`.

    Raises:
        ValueError: If either coordinate is not a pair of integers, `attacker == defender`, or `facing` is not a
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
    """Return the exit keys in `battlefield.exits` touching the four sides of `square`.

    Pass a returned key as [`MoveCombatant.exit`][osrlib.crawl.commands.MoveCombatant.exit] when moving a combatant off
    the battlefield. To route toward the closest exit across a map, collect squares where `exits_from` is non-empty,
    pass them to [`nearest`][osrlib.core.tactical.nearest], and build the route with
    [`shortest_path`][osrlib.core.tactical.shortest_path] (or read
    [`TacticalTurnPreview.exits`][osrlib.crawl.tactical.TacticalTurnPreview.exits] in a running session).

    Args:
        battlefield: Tactical map to inspect.
        square: In-bounds square to check.

    Returns:
        Exit keys on the north, east, south, and west sides of `square`, in that order (`()` if `square` is blocked or
        touches no exit).

    Raises:
        ValueError: If `battlefield` is not a `Battlefield`, or `square` is out of bounds.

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
    """Area-of-effect footprint shapes accepted by [`area_squares`][osrlib.core.tactical.area_squares].

    Values match the `shape` strings in compiled SRD catalogs:
    [`TargetingSpec.shape`][osrlib.core.spells.TargetingSpec.shape] on spell modes, magic-item effect `shape` entries,
    and breath-weapon `params["shape"]`. Directional shapes (`LINE`, `CONE`, and strip `CLOUD`) require an `aim` square.

    Examples:
        ```python
        from osrlib.core.tactical import AreaShape

        print(AreaShape.SPHERE.value, [shape.value for shape in AreaShape])
        # sphere ['sphere', 'cube', 'square', 'line', 'cone', 'cloud']
        ```
    """

    SPHERE = "sphere"
    """Circle centered on `origin`, sized by `radius_feet` (for example, *fire ball* uses `radius_feet=20`)."""
    CUBE = "cube"
    """Axis-aligned block centered on `origin`, sized by `side_feet` (for example, *death spell* uses
    `side_feet=60`)."""
    SQUARE = "square"
    """Axis-aligned block identical in 2D footprint to `CUBE`, sized by `side_feet` (for example, *bless* uses
    `side_feet=20`)."""
    LINE = "line"
    """Rectangular strip extending from `origin` toward `aim`, sized by `length_feet` and `width_feet` (for example,
    *lightning bolt* is `60` by `5`)."""
    CONE = "cone"
    """Tapering strip from `origin` toward `aim`, sized by `length_feet`, `end_width_feet` (or `width_feet`), and
    optional `mouth_width_feet` (`0` by default)."""
    CLOUD = "cloud"
    """Either a centered circle (`diameter_feet`) or a directional strip from `origin` toward `aim` (`length_feet`,
    `width_feet`, and optional ignored `height_feet`)."""


def area_squares(
    battlefield: Battlefield,
    shape: str,
    dimensions: Mapping[str, Any],
    origin: Square,
    aim: Square | None = None,
) -> tuple[Square, ...]:
    """Return the unblocked squares on `battlefield` covered by an area-of-effect template.

    Pass `shape` and `dimensions` directly from catalog data: a spell mode's
    [`TargetingSpec`][osrlib.core.spells.TargetingSpec] `.shape` and `.dimensions`, a magic item's effect `shape` and
    `dimensions`, or a monster breath weapon's `params["shape"]` and `params` (unused keys in `dimensions` are ignored).
    Dimension values must be positive whole-number feet (`int` or integer-valued `float` such as `20.0`, with
    `mouth_width_feet >= 0`).

    Coverage is tested from the center of `origin` to each candidate square's center:

    - `sphere` (or `cloud` with `diameter_feet`): includes squares within radius of `origin` (boundary inclusive) and
      ignores `aim`.
    - `cube` or `square`: covers a `side_feet`-wide block centered on `origin` (north and west boundary inclusive, south
      and east exclusive, yielding `side_feet // 5` squares per side) and ignores `aim`.
    - `line` (or `cloud` with `length_feet` and `width_feet`): extends a `width_feet`-wide strip for `length_feet` from
      `origin` in the direction of `aim` (origin end and left edge inclusive, far end and right edge exclusive; `aim`
      sets bearing only, and `height_feet` is ignored).
    - `cone`: widens linearly from `mouth_width_feet` (`0` if omitted) at `origin` to `end_width_feet` (or `width_feet`)
      at `length_feet`.
    - Minimum strip width and length are clamped to `5` feet (`1` square) so narrow mouths (such as a dragon's 2-foot
      cone mouth) remain contiguous with `origin`.

    `origin` is always included. Every other candidate square must also have unobstructed
    [`has_line_of_sight`][osrlib.core.tactical.has_line_of_sight] from `origin`, so walls and pillars shadow squares
    behind them (`blocked` squares are never included, and *lightning bolt* does not rebound). In a running session,
    call [`preview_tactical_area`][osrlib.crawl.tactical.preview_tactical_area] to apply friendly-fire and visibility
    filtering as well.

    Args:
        battlefield: Tactical map to project the template onto.
        shape: Shape identifier matching [`AreaShape`][osrlib.core.tactical.AreaShape].
        dimensions: Mapping of dimension keys in whole-number feet.
        origin: Unblocked in-bounds square where the template is centered or originates.
        aim: Direction square (distinct from `origin`, in bounds or out of bounds) required for `line`, `cone`, and
            directional `cloud` shapes; ignored by centered shapes.

    Returns:
        Covered squares sorted by `(y, x)`.

    Raises:
        ValueError: If `battlefield` is not a `Battlefield`, `shape` is not an `AreaShape` value, `dimensions` is not a
            mapping, lacks required keys, or combines conflicting keys (`end_width_feet` with `width_feet`, or
            `diameter_feet` with `length_feet`), any read dimension is non-integer or out of range, `origin` is out of
            bounds or blocked, or a directional shape omits `aim`, passes non-integer `aim`, or sets `aim == origin`.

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

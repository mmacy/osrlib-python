"""Tactical battles on a grid of 5-foot squares: the battlefield, where everyone stands, and what a member may do.

A tactical battle is fought on a [`Battlefield`][osrlib.core.tactical.Battlefield] of 5-foot squares, in the style of
SSI's Gold Box games. An abstract battle, which [`osrlib.crawl.battle`][osrlib.crawl.battle] runs, has none. The
geometry of the tactical map lives in [`osrlib.core.tactical`][osrlib.core.tactical]. This module builds the map from a
dungeon level, puts the combatants on it, and previews what the party may do in a battle under way. Every function here
draws no random numbers and changes nothing it's given, so the same arguments always give the same answer.

The functions that build a battle take no session. In the order a battle that opens uses them:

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

The squares of a derived field are numbered on the level, two to a 10-foot cell: cell `(x, y)` covers the squares
from `(2 * x, 2 * y)` to `(2 * x + 1, 2 * y + 1)`, and square `(x, y)` lies in cell `(x // 2, y // 2)`. The
battlefield's [`origin`][osrlib.core.tactical.Battlefield.origin] is the northwest square of the field's northwest
cell, so a front end draws the battle over its dungeon map without an offset, and a square's numbers say nothing about
how far the field runs beyond what the party has seen. Doors are named the way the session names them, by
[`edge_key`][osrlib.crawl.dungeon.edge_key] within a level and by [`edge_ref`][osrlib.crawl.dungeon.edge_ref] in a
record a save keeps.

The previews read a session in a tactical battle, for a front end that offers the player only the choices the session
accepts:

- [`preview_tactical_declaration`][osrlib.crawl.tactical.preview_tactical_declaration] says what each member may
  declare before a round opens, the spells and scrolls included.
- [`preview_tactical_turn`][osrlib.crawl.tactical.preview_tactical_turn] says what a member may do now: move, leave by
  an exit, attack, hide, open or close a door, cast, use or give an item, turn undead, or wake a sleeper.
- [`preview_tactical_area`][osrlib.crawl.tactical.preview_tactical_area] gives the squares an area would cover and the
  creatures it would take, for an aim the player points at.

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
from typing import Annotated, Any, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from osrlib.core import tactical as _kernel
from osrlib.core.frozen import _Model
from osrlib.core.tactical import Battlefield, Facing, Square
from osrlib.core.validation import Rejection
from osrlib.crawl.commands import TacticalDeclaration
from osrlib.crawl.dungeon import Direction, DungeonState, EdgeKind, LevelSpec, Position, edge_key, edge_ref, step

__all__ = [
    "CORRIDOR_MARGIN_FEET",
    "CombatantSquare",
    "DerivedField",
    "Disengagement",
    "FieldDoor",
    "FieldExit",
    "LeftField",
    "NpcCast",
    "PlacedCombatant",
    "Placement",
    "SuppliedField",
    "TacticalAimRule",
    "TacticalAreaPreview",
    "TacticalAttackOption",
    "TacticalBodyAttackOption",
    "TacticalBattle",
    "TacticalDeclarationOption",
    "TacticalDeclarationPreview",
    "TacticalDoorOption",
    "TacticalExitOption",
    "TacticalMagicOption",
    "TacticalMoveOption",
    "TacticalRound",
    "TacticalSpellChoice",
    "TacticalTurnPreview",
    "choose_anchors",
    "derive_field",
    "door_edges",
    "place_combatants",
    "preview_tactical_area",
    "preview_tactical_declaration",
    "preview_tactical_turn",
]

CORRIDOR_MARGIN_FEET = 30
"""How much farther than the distance it's asked for the flood in
[`derive_field`][osrlib.crawl.tactical.derive_field] runs along a corridor, in feet.

The margin leaves room behind the monsters' anchor at the encounter distance for the rest of their group to stand, and
room behind the party for its back ranks."""

_CELL_FEET = 10
_WINDOW_CELLS = _kernel.MAX_BATTLEFIELD_SIDE // 2
"""The most cells a derived field spans in either direction, so the field fits the largest battlefield."""

_OPEN, _OPEN_DOOR, _CLOSED_DOOR, _WALL = range(4)
_LEVEL_EDGE_KEY = re.compile(r"(0|[1-9][0-9]*),(0|[1-9][0-9]*):(north|west)")
_CLOCKWISE = tuple(Facing)
_DIRECTIONS = tuple(Direction)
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
    to cover, and at the edge of the largest field that fits. Where it stops at an open edge or an open door, the edge
    between the last cell it took and the next cell becomes an exit. A combatant leaves the battle by crossing either of
    the exit's two square edges, which are in the battlefield's [`exits`][osrlib.core.tactical.Battlefield.exits].

    Attributes:
        cell: The cell on the field beside the exit.
        direction: The way out, from `cell`.
        square_edges: The two square edges the exit covers.
        door_ref: The door the exit crosses, when it's an open door.

    Examples:
        ```python
        from osrlib.crawl.dungeon import Edge, EdgeKind, LevelSpec
        from osrlib.crawl.tactical import derive_field

        # A corridor 9 cells long, with the party at its west end: the flood stops 3 cells short of the east end.
        edges = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 9)}
        corridor = LevelSpec(number=1, width=9, height=1, edges=edges)
        (way_out,) = derive_field(corridor, "crypt", (0, 0), distance_feet=0).exits
        print(way_out.cell, way_out.direction.value, way_out.square_edges, way_out.door_ref)
        # (3, 0) east ('8,0:west', '8,1:west') None
        ```

        An exit through an open door closes with
        [`DerivedField.close_door`][osrlib.crawl.tactical.DerivedField.close_door], and becomes a door exit:

        ```python
        from osrlib.crawl.dungeon import DoorSpec, Edge, EdgeKind, LevelSpec
        from osrlib.crawl.tactical import derive_field

        # The same corridor, with an open door 2 cells east of the party where the flood stops.
        edges = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 9)}
        edges["4,0:west"] = Edge(kind=EdgeKind.DOOR, door=DoorSpec())
        corridor = LevelSpec(number=1, width=9, height=1, edges=edges)
        field = derive_field(corridor, "crypt", (0, 0), distance_feet=0, open_doors=("4,0:west",))
        (way_out,) = field.exits
        print(way_out.door_ref, field.door_is_open(way_out.door_ref))
        # crypt:1:4,0:west True

        closed = field.close_door(way_out.door_ref)
        print(closed.exits, [door.edge_ref for door in closed.door_exits], closed.battlefield.exits)
        # () ['crypt:1:4,0:west'] ()
        ```
    """

    model_config = ConfigDict(frozen=True)

    cell: Position
    """The level cell on the field beside the exit, `(x, y)` on the level's grid."""
    direction: Direction
    """The direction from `cell` across the exit, off the field. Fleeing through this exit leaves the cell this way."""
    square_edges: tuple[str, str]
    """The exit's two square edges on the battlefield, as keys from [`edge_key`][osrlib.core.tactical.edge_key],
    in the battlefield's edge order."""
    door_ref: str | None = None
    """The [`edge_ref`][osrlib.crawl.dungeon.edge_ref] of the open door the exit crosses, or `None` for an exit across
    open floor. [`DerivedField.close_door`][osrlib.crawl.tactical.DerivedField.close_door] with this reference takes
    the exit's edges out of the battlefield's `exits` and turns the exit back into a door exit (see
    [`FieldDoor`][osrlib.crawl.tactical.FieldDoor])."""


class FieldDoor(_Model):
    """A door on a derived battlefield, recorded so that the field can open or close it.

    Call [`DerivedField.open_door`][osrlib.crawl.tactical.DerivedField.open_door] and
    [`DerivedField.close_door`][osrlib.crawl.tactical.DerivedField.close_door] with the door's `edge_ref` for a copy
    of the field with the door changed. [`DerivedField.door_on`][osrlib.crawl.tactical.DerivedField.door_on] names
    the door on a side of a square, and
    [`DerivedField.door_squares`][osrlib.crawl.tactical.DerivedField.door_squares] lists the squares that touch it.
    How a door opens and closes on the battlefield depends on where it stands:

    - A door with field cells on both sides, in
      [`DerivedField.closed_doors`][osrlib.crawl.tactical.DerivedField.closed_doors] or
      [`DerivedField.open_doors`][osrlib.crawl.tactical.DerivedField.open_doors], is a wall while it's closed and open
      floor while it's open. Opening it removes both of its square edges from the battlefield's walls, and closing it
      adds them back.
    - A door exit, in [`DerivedField.door_exits`][osrlib.crawl.tactical.DerivedField.door_exits], has the field on one
      side only, and the squares beyond it are blocked or off the map. Opening it makes it an exit, a
      [`FieldExit`][osrlib.crawl.tactical.FieldExit] whose `door_ref` names the door: both of its square edges join the
      battlefield's `exits`, and they stay walls where the kernel needs a listed wall under an exit, which is every
      edge not on the battlefield's boundary. Closing it takes them out of `exits`. Removing its walls would open it
      onto blocked squares, and an edge on the boundary has no wall to remove.

    Attributes:
        edge_ref: The door's reference in the session's door records.
        cell: The cell on the field that the door is named from.
        direction: The side of `cell` the door is on.
        square_edges: The door's two square edges.

    Examples:
        ```python
        from osrlib.crawl.dungeon import DoorSpec, Edge, EdgeKind, LevelSpec
        from osrlib.crawl.tactical import derive_field

        # Two cells with a closed door between them, and the party in the west one.
        level = LevelSpec(number=1, width=2, height=1, edges={"1,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec())})
        field = derive_field(level, "crypt", (0, 0), distance_feet=0)
        (door,) = field.door_exits
        print(door.edge_ref, door.cell, door.direction.value, door.square_edges)
        # crypt:1:1,0:west (0, 0) east ('2,0:west', '2,1:west')

        # Opened, the door exit becomes an exit that a combatant can leave the battle by.
        opened = field.open_door(door.edge_ref)
        print(opened.door_exits, opened.exits[0].door_ref, opened.battlefield.exits)
        # () crypt:1:1,0:west ('2,0:west', '2,1:west')
        ```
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
    """The side of `cell` the door stands on. For a door with the field on one side only, it points off the field. For
    a door with field cells on both sides, it's `north` or `west`."""
    square_edges: tuple[str, str]
    """The door's two square edges on the battlefield, as keys from [`edge_key`][osrlib.core.tactical.edge_key], in
    the battlefield's edge order."""


class DerivedField(_Model):
    """A battlefield built from a dungeon level, with what ties its squares back to the level's cells.

    [`derive_field`][osrlib.crawl.tactical.derive_field] returns one. Each cell of the level becomes 2 squares by 2,
    numbered on the level: cell `(x, y)` covers the squares from `(2 * x, 2 * y)` to `(2 * x + 1, 2 * y + 1)`, so the
    battlefield's [`origin`][osrlib.core.tactical.Battlefield.origin] is twice the field's northwest cell. A cell
    inside the field's
    rectangle that the flood didn't reach is 4 blocked squares, and every other cell in it has all 4 squares open. Call
    [`cell_of`][osrlib.crawl.tactical.DerivedField.cell_of] and
    [`squares_of`][osrlib.crawl.tactical.DerivedField.squares_of] to go between squares and cells.

    The model is frozen and round-trips through JSON, so a saved battle can store it. Loading one checks that its
    records agree with its battlefield, so a field edited by hand can't put a door or an exit where there is none.

    Attributes:
        battlefield: The map the battle is fought on, numbered on the level.
        dungeon_id: The dungeon the level belongs to.
        level_number: The level's number.
        exits: The ways off the field across open floor or an open door.
        door_exits: The closed doors on the field's edge.
        closed_doors: The closed doors between two cells of the field.
        open_doors: The open doors between two cells of the field.

    Raises:
        pydantic.ValidationError: If any of these fails:

            - The battlefield's width, height, and both coordinates of its origin are even, so its squares are whole
              cells numbered on the level.
            - Each cell's 4 squares are all blocked or all open.
            - Each record's `cell` is an open cell of the field, and its `square_edges` are the two square edges on
              that cell's `direction` side, in edge order.
            - The cell beyond an exit or a door exit is blocked or off the field. The cell beyond a closed or open door
              is open, and the door is on the north or west side of its `cell`.
            - Each door's `edge_ref`, and an exit's `door_ref` when it's set, is the reference for its cell and
              direction on `dungeon_id` and `level_number`.
            - The battlefield's `exits` are exactly the edges of the exit records.
            - A door exit's or a closed door's edges inside the battlefield are walls, and an open door's edges aren't.
            - No square edge belongs to two records.

    Examples:
        ```python
        from osrlib.core.tactical import Battlefield
        from osrlib.crawl.tactical import DerivedField

        # Cells (5, 3) and (6, 3) of a level, as 4 squares by 2 from square (10, 6).
        hall = Battlefield(width=4, height=2, origin=(10, 6))
        room = DerivedField(battlefield=hall, dungeon_id="crypt", level_number=1)
        print(room.cell_of((13, 7)), room.squares_of((6, 3)))
        # (6, 3) ((12, 6), (13, 6), (12, 7), (13, 7))

        try:
            DerivedField(
                battlefield=Battlefield(width=4, height=2, origin=(10, 6), blocked=((10, 6),)),
                dungeon_id="crypt",
                level_number=1,
            )
        except ValueError as error:
            print("partly blocked" in str(error))
        # True
        ```
    """

    model_config = ConfigDict(frozen=True)

    battlefield: Battlefield
    """The map the battle is fought on, numbered on the level. Its width, its height, and its origin's coordinates are
    even, two squares to each cell."""
    dungeon_id: str = Field(min_length=1)
    """The id of the dungeon the level belongs to, as the door references name it."""
    level_number: int = Field(ge=1)
    """The number of the level the field was built from."""
    exits: tuple[FieldExit, ...] = ()
    """The ways off the field across open floor or an open door, ordered by cell, `y` then `x`, then by direction:
    north, east, south, west. Their square edges are exactly the battlefield's `exits`."""
    door_exits: tuple[FieldDoor, ...] = ()
    """The closed doors on the field's edge, with the field on one side only, in the order of `exits`. Each is a wall
    on the battlefield, and not one of its exits, until it opens. A door exit opens by becoming an exit, as
    [`FieldDoor`][osrlib.crawl.tactical.FieldDoor] describes."""
    closed_doors: tuple[FieldDoor, ...] = ()
    """The closed doors with field cells on both sides, each a wall on the battlefield, in the order of `exits` by the
    cell that names the door."""
    open_doors: tuple[FieldDoor, ...] = ()
    """The open doors with field cells on both sides, each open floor on the battlefield, in the order of
    `closed_doors`."""

    @model_validator(mode="after")
    def _records_match_the_map(self) -> Self:
        field = self.battlefield
        if field.width % 2 or field.height % 2 or field.origin[0] % 2 or field.origin[1] % 2:
            raise ValueError(
                f"a derived field is whole cells, but its battlefield is {field.width} by {field.height} from "
                f"square {field.origin}"
            )
        blocked = frozenset(field.blocked)
        west, north = field.origin[0] // 2, field.origin[1] // 2
        east, south = west + field.width // 2, north + field.height // 2
        open_cells: set[tuple[int, int]] = set()
        for cy in range(north, south):
            for cx in range(west, east):
                count = sum(square in blocked for square in _cell_squares(cx, cy))
                if count not in (0, 4):
                    raise ValueError(f"the cell at {(cx, cy)} is partly blocked")
                if count == 0:
                    open_cells.add((cx, cy))
        walls = frozenset(field.walls)
        claimed: set[str] = set()

        def check(record: FieldExit | FieldDoor, kind: str, inward: bool) -> tuple[int, int]:
            cx, cy = record.cell
            if (cx, cy) not in open_cells:
                raise ValueError(f"the {kind} at {record.cell} isn't on an open cell of the field")
            if record.square_edges != _side_edges(2 * cx, 2 * cy, record.direction):
                raise ValueError(f"the {kind} at {record.cell} has square edges {record.square_edges!r}")
            dx, dy = record.direction.vector
            if ((cx + dx, cy + dy) in open_cells) != inward:
                beyond = "open" if inward else "blocked or off the field"
                raise ValueError(f"the cell beyond the {kind} at {record.cell} isn't {beyond}")
            if inward and record.direction not in (Direction.NORTH, Direction.WEST):
                raise ValueError(f"the {kind} at {record.cell} isn't named from its north or west side")
            reference = record.door_ref if isinstance(record, FieldExit) else record.edge_ref
            if reference is not None and reference != edge_ref(
                self.dungeon_id, self.level_number, record.cell, record.direction
            ):
                raise ValueError(f"the {kind} at {record.cell} has the door reference {reference!r}")
            for key in record.square_edges:
                if key in claimed:
                    raise ValueError(f"the square edge {key!r} belongs to two records")
                claimed.add(key)
            return cx + dx, cy + dy

        for record in self.exits:
            check(record, "exit", inward=False)
        if set(field.exits) != {key for record in self.exits for key in record.square_edges}:
            raise ValueError("the battlefield's exits aren't exactly the edges of the exit records")
        for record in self.door_exits:
            beyond = check(record, "door exit", inward=False)
            inside = west <= beyond[0] < east and north <= beyond[1] < south
            if inside and not walls.issuperset(record.square_edges):
                raise ValueError(f"the door exit {record.edge_ref!r} isn't a wall on the battlefield")
        for record in self.closed_doors:
            check(record, "closed door", inward=True)
            if not walls.issuperset(record.square_edges):
                raise ValueError(f"the closed door {record.edge_ref!r} isn't a wall on the battlefield")
        for record in self.open_doors:
            check(record, "open door", inward=True)
            if walls.intersection(record.square_edges):
                raise ValueError(f"the open door {record.edge_ref!r} is a wall on the battlefield")
        return self

    def cell_of(self, square: Square) -> Position:
        """Return the level cell a square of the battlefield belongs to: `(x // 2, y // 2)` for square `(x, y)`.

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
            print(field.battlefield.origin, field.cell_of((3, 1)))
            # (0, 0) (1, 0)
            ```
        """
        x, y = _square_on(self.battlefield, square, "square")
        return (x // 2, y // 2)

    def squares_of(self, cell: Position) -> tuple[Square, Square, Square, Square]:
        """Return the four squares a level cell covers on the battlefield, ordered by `y`, then by `x`.

        For cell `(x, y)` they're the squares from `(2 * x, 2 * y)` to `(2 * x + 1, 2 * y + 1)`.

        Args:
            cell: A level cell inside the field's rectangle, whether the flood reached it or not.

        Returns:
            The northwest, northeast, southwest, and southeast squares of the cell.

        Raises:
            ValueError: If `cell` isn't a pair of whole numbers, or is outside the field's rectangle.

        Examples:
            ```python
            from osrlib.crawl.dungeon import Edge, EdgeKind, LevelSpec
            from osrlib.crawl.tactical import derive_field

            hall = LevelSpec(number=1, width=3, height=1, edges={"1,0:west": Edge(kind=EdgeKind.OPEN)})
            field = derive_field(hall, "crypt", (1, 0), distance_feet=10)
            print(field.squares_of((1, 0)))
            # ((2, 0), (3, 0), (2, 1), (3, 1))
            ```
        """
        x, y = _pair(cell, "cell")
        if not self.battlefield.in_bounds((2 * x, 2 * y)):
            raise ValueError(f"the cell {(x, y)} is outside the field")
        return _cell_squares(x, y)

    def door_on(self, square: Square, side: Facing | str) -> str | None:
        """Return the door on one side of a square, so a combatant standing beside a door can name it.

        The door can be any of the four kinds the field records: a closed or open door between two field cells, a door
        exit, or an exit through an open door. Pass the result to
        [`open_door`][osrlib.crawl.tactical.DerivedField.open_door],
        [`close_door`][osrlib.crawl.tactical.DerivedField.close_door], or
        [`door_is_open`][osrlib.crawl.tactical.DerivedField.door_is_open].

        Args:
            square: A square on the battlefield, blocked or not.
            side: The side of the square: `north`, `east`, `south`, or `west`, as a
                [`Facing`][osrlib.core.tactical.Facing] or its value.

        Returns:
            The door's [`edge_ref`][osrlib.crawl.dungeon.edge_ref], or `None` when no door of the field is on that
                side, such as across open floor, a wall, an exit with no door, or a secret door the party hasn't found.

        Raises:
            ValueError: If `square` isn't a pair of whole numbers or is off the battlefield, or `side` isn't one of the
                four sides.

        Examples:
            ```python
            from osrlib.crawl.dungeon import DoorSpec, Edge, EdgeKind, LevelSpec
            from osrlib.crawl.tactical import derive_field

            # Two cells with a closed door between them, and the party in the west one.
            door = Edge(kind=EdgeKind.DOOR, door=DoorSpec())
            level = LevelSpec(number=1, width=2, height=1, edges={"1,0:west": door})
            field = derive_field(level, "crypt", (0, 0), distance_feet=0)
            print(field.door_on((1, 1), "east"), field.door_on((0, 1), "east"))
            # crypt:1:1,0:west None
            ```
        """
        x, y = _square_on(self.battlefield, square, "square")
        try:
            facing = Facing(side)
        except ValueError:
            facing = None
        if facing is None or facing.is_diagonal:
            raise ValueError(f"side has to be north, east, south, or west, got {side!r}")
        key = _kernel.edge_key((x, y), facing)
        for _, record in self._door_records():
            if key in record.square_edges:
                return _reference(record)
        return None

    def door_is_open(self, door_ref: str) -> bool:
        """Return whether a door of the field stands open.

        An open door between two field cells and an exit through an open door are open. A closed door between two
        field cells and a door exit are closed.

        Args:
            door_ref: The door's [`edge_ref`][osrlib.crawl.dungeon.edge_ref], such as from
                [`door_on`][osrlib.crawl.tactical.DerivedField.door_on].

        Returns:
            True when the door is open.

        Raises:
            ValueError: If `door_ref` names no door of the field.

        Examples:
            ```python
            from osrlib.crawl.dungeon import DoorSpec, Edge, EdgeKind, LevelSpec
            from osrlib.crawl.tactical import derive_field

            door = Edge(kind=EdgeKind.DOOR, door=DoorSpec())
            level = LevelSpec(number=1, width=2, height=1, edges={"1,0:west": door})
            field = derive_field(level, "crypt", (0, 0), distance_feet=0)
            opened = field.open_door("crypt:1:1,0:west")
            print(field.door_is_open("crypt:1:1,0:west"), opened.door_is_open("crypt:1:1,0:west"))
            # False True
            ```
        """
        kind, _ = self._door(door_ref)
        return kind in ("open", "exit")

    def door_squares(self, door_ref: str) -> tuple[Square, ...]:
        """Return the squares on the field that touch a door, from which a combatant can reach it.

        They're the two squares of the door's cell along the door. For a door with field cells on both sides, they're
        also the two squares across it. A door exit or an exit through an open door has the field on one side only,
        so it has two.

        Args:
            door_ref: The door's [`edge_ref`][osrlib.crawl.dungeon.edge_ref].

        Returns:
            The squares, ordered by `y`, then by `x`. None of them is blocked.

        Raises:
            ValueError: If `door_ref` names no door of the field.

        Examples:
            ```python
            from osrlib.crawl.dungeon import DoorSpec, Edge, EdgeKind, LevelSpec
            from osrlib.crawl.tactical import derive_field

            # A closed door between the party's cell and the cell to its east, with open floor around it.
            edges = {"1,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec()), "1,1:west": Edge(kind=EdgeKind.OPEN)}
            edges |= {"0,1:north": Edge(kind=EdgeKind.OPEN), "1,1:north": Edge(kind=EdgeKind.OPEN)}
            level = LevelSpec(number=1, width=2, height=2, entrance=(0, 0), edges=edges)
            field = derive_field(level, "crypt", (0, 0), distance_feet=0)
            print(field.door_squares("crypt:1:1,0:west"))
            # ((1, 0), (2, 0), (1, 1), (2, 1))
            ```
        """
        _, record = self._door(door_ref)
        dx, dy = record.direction.vector
        blocked = frozenset(self.battlefield.blocked)
        inside = tuple(
            square
            for square in _cell_squares(*record.cell)
            if _kernel.edge_key(square, _SIDE[record.direction]) in record.square_edges
        )
        beyond = tuple((x + dx, y + dy) for x, y in inside)
        squares = [
            square for square in (*inside, *beyond) if self.battlefield.in_bounds(square) and square not in blocked
        ]
        return tuple(sorted(squares, key=lambda square: (square[1], square[0])))

    def open_door(self, door_ref: str) -> Self:
        """Return a copy of the field with one of its closed doors open.

        - A closed door between two field cells becomes open floor: both of its square edges leave the battlefield's
          walls, and its record moves from `closed_doors` to `open_doors`.
        - A door exit becomes an exit through an open door: both of its square edges join the battlefield's `exits`,
          and the ones inside the battlefield stay walls, as the kernel requires of an exit inside the map. Its record
          leaves `door_exits` and joins `exits` as a [`FieldExit`][osrlib.crawl.tactical.FieldExit] whose `door_ref`
          names the door. The ground beyond the door doesn't join the field.

        [`close_door`][osrlib.crawl.tactical.DerivedField.close_door] undoes it: opening a door and closing it again
        gives back a field equal to this one, and it dumps the same JSON. Nothing else on the field changes.

        Args:
            door_ref: The door's [`edge_ref`][osrlib.crawl.dungeon.edge_ref], from `closed_doors` or `door_exits`.

        Returns:
            The changed copy. This field doesn't change.

        Raises:
            ValueError: If `door_ref` names no door of the field, or the door is already open.

        Examples:
            ```python
            from osrlib.crawl.dungeon import DoorSpec, Edge, EdgeKind, LevelSpec
            from osrlib.crawl.tactical import derive_field

            # The door between the party's cell and the next is on the field's edge, since the flood stops at it.
            door = Edge(kind=EdgeKind.DOOR, door=DoorSpec())
            level = LevelSpec(number=1, width=2, height=1, edges={"1,0:west": door})
            field = derive_field(level, "crypt", (0, 0), distance_feet=0)
            opened = field.open_door("crypt:1:1,0:west")
            print(opened.battlefield.exits, [(way.door_ref, way.direction.value) for way in opened.exits])
            # ('2,0:west', '2,1:west') [('crypt:1:1,0:west', 'east')]
            print(opened.close_door("crypt:1:1,0:west") == field)
            # True
            ```
        """
        kind, record = self._door(door_ref)
        battlefield = self.battlefield
        if kind == "closed":
            assert isinstance(record, FieldDoor)
            for key in record.square_edges:
                battlefield = battlefield.without_wall(key)
            return self.model_copy(
                update={
                    "battlefield": battlefield,
                    "closed_doors": _without(self.closed_doors, record),
                    "open_doors": _in_order((*self.open_doors, record)),
                }
            )
        if kind == "door exit":
            assert isinstance(record, FieldDoor)
            for key in record.square_edges:
                battlefield = battlefield.with_exit(key)
            way_out = FieldExit(
                cell=record.cell, direction=record.direction, square_edges=record.square_edges, door_ref=record.edge_ref
            )
            return self.model_copy(
                update={
                    "battlefield": battlefield,
                    "door_exits": _without(self.door_exits, record),
                    "exits": _in_order((*self.exits, way_out)),
                }
            )
        raise ValueError(f"the door {door_ref!r} is already open")

    def close_door(self, door_ref: str) -> Self:
        """Return a copy of the field with one of its open doors closed.

        - An open door between two field cells becomes a wall on both of its square edges, and its record moves from
          `open_doors` to `closed_doors`.
        - An exit through an open door becomes a door exit: both of its square edges leave the battlefield's `exits`,
          and the ones inside the battlefield stay walls. Its record leaves `exits` and joins `door_exits` as a
          [`FieldDoor`][osrlib.crawl.tactical.FieldDoor] whose `edge_ref` is the exit's `door_ref`.

        [`open_door`][osrlib.crawl.tactical.DerivedField.open_door] undoes it: closing a door and opening it again
        gives back a field equal to this one, and it dumps the same JSON. Nothing else on the field changes.

        Args:
            door_ref: The door's [`edge_ref`][osrlib.crawl.dungeon.edge_ref], from `open_doors` or the `door_ref` of
                one of `exits`.

        Returns:
            The changed copy. This field doesn't change.

        Raises:
            ValueError: If `door_ref` names no door of the field, or the door is already closed.

        Examples:
            ```python
            from osrlib.crawl.dungeon import DoorSpec, Edge, EdgeKind, LevelSpec
            from osrlib.crawl.tactical import derive_field

            # Two cells with an open door between them, and the party in the west one.
            door = Edge(kind=EdgeKind.DOOR, door=DoorSpec())
            level = LevelSpec(number=1, width=2, height=1, edges={"1,0:west": door})
            field = derive_field(level, "crypt", (0, 0), distance_feet=0, open_doors=("1,0:west",))
            closed = field.close_door("crypt:1:1,0:west")
            print(closed.battlefield.walls, [door.edge_ref for door in closed.closed_doors])
            # ('2,0:west', '2,1:west') ['crypt:1:1,0:west']
            print(closed.open_door("crypt:1:1,0:west") == field)
            # True
            ```
        """
        kind, record = self._door(door_ref)
        battlefield = self.battlefield
        if kind == "open":
            assert isinstance(record, FieldDoor)
            for key in record.square_edges:
                battlefield = battlefield.with_wall(key)
            return self.model_copy(
                update={
                    "battlefield": battlefield,
                    "open_doors": _without(self.open_doors, record),
                    "closed_doors": _in_order((*self.closed_doors, record)),
                }
            )
        if kind == "exit":
            assert isinstance(record, FieldExit) and record.door_ref is not None
            for key in record.square_edges:
                battlefield = battlefield.without_exit(key)
            door = FieldDoor(
                edge_ref=record.door_ref, cell=record.cell, direction=record.direction, square_edges=record.square_edges
            )
            return self.model_copy(
                update={
                    "battlefield": battlefield,
                    "exits": _without(self.exits, record),
                    "door_exits": _in_order((*self.door_exits, door)),
                }
            )
        raise ValueError(f"the door {door_ref!r} is already closed")

    def _door_records(self) -> Iterable[tuple[str, FieldDoor | FieldExit]]:
        """Yield every door record of the field with its kind: closed, open, door exit, or exit."""
        for record in self.closed_doors:
            yield "closed", record
        for record in self.open_doors:
            yield "open", record
        for record in self.door_exits:
            yield "door exit", record
        for record in self.exits:
            if record.door_ref is not None:
                yield "exit", record

    def _door(self, door_ref: object) -> tuple[str, FieldDoor | FieldExit]:
        if not isinstance(door_ref, str):
            raise ValueError(f"door_ref has to be a door reference string, got {door_ref!r}")
        for kind, record in self._door_records():
            if _reference(record) == door_ref:
                return kind, record
        raise ValueError(f"the door {door_ref!r} isn't on the field")


class PlacedCombatant(_Model):
    """Where one combatant stands at the start of a tactical battle, and which way it faces.

    Attributes:
        id: The combatant's id.
        group_id: The monster group it belongs to, or `None` for a party member.
        square: Its square.
        facing: The way it faces.

    Raises:
        pydantic.ValidationError: If `id` or `group_id` is an empty string, or `square` has a negative coordinate.

    Examples:
        ```python
        from osrlib.core.tactical import Facing
        from osrlib.crawl.tactical import PlacedCombatant

        goblin = PlacedCombatant(id="g1", group_id="goblins", square=(4, 2), facing=Facing.WEST)
        print(goblin.model_dump_json())
        # {"id":"g1","group_id":"goblins","square":[4,2],"facing":"west"}
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    """The member's or monster's id, as passed to [`place_combatants`][osrlib.crawl.tactical.place_combatants]."""
    group_id: str | None = Field(default=None, min_length=1)
    """The id of the monster group the combatant belongs to, or `None` for a party member."""
    square: Square
    """The square the combatant stands on. Neither coordinate is negative."""
    facing: Facing
    """The way the combatant faces: toward the other side's anchor."""

    @model_validator(mode="after")
    def _square_on_a_map(self) -> Self:
        if self.square[0] < 0 or self.square[1] < 0:
            raise ValueError(f"the square {self.square} has a negative coordinate")
        return self


class Placement(_Model):
    """Where everyone stands at the start of a tactical battle.

    [`place_combatants`][osrlib.crawl.tactical.place_combatants] returns one.

    Attributes:
        placed: The combatants that have a square.
        unplaced: The combatants that didn't fit.

    Raises:
        pydantic.ValidationError: If an id in `unplaced` is an empty string, an id appears twice across `placed` and
            `unplaced`, or two combatants share a square.

    Examples:
        ```python
        from osrlib.core.tactical import Facing
        from osrlib.crawl.tactical import PlacedCombatant, Placement

        fighter = PlacedCombatant(id="fighter", square=(1, 1), facing=Facing.EAST)
        print(Placement(placed=(fighter,), unplaced=("thief",)).unplaced)
        # ('thief',)

        try:
            Placement(placed=(fighter, fighter.model_copy(update={"id": "cleric"})))
        except ValueError as error:
            print("share the square" in str(error))
        # True
        ```
    """

    model_config = ConfigDict(frozen=True)

    placed: tuple[PlacedCombatant, ...] = ()
    """The combatants that have a square: the members in marching order, then the monsters group by group, each group
    in its order. No two share a square."""
    unplaced: tuple[Annotated[str, Field(min_length=1)], ...] = ()
    """The ids of the combatants that didn't fit, in the same order: members first, then monsters."""

    @model_validator(mode="after")
    def _one_square_and_one_entry_each(self) -> Self:
        ids: set[str] = set()
        squares: dict[Square, str] = {}
        for combatant in self.placed:
            if combatant.square in squares:
                raise ValueError(
                    f"{squares[combatant.square]!r} and {combatant.id!r} share the square {combatant.square}"
                )
            squares[combatant.square] = combatant.id
        for name in (*(combatant.id for combatant in self.placed), *self.unplaced):
            if name in ids:
                raise ValueError(f"the id {name!r} appears twice")
            ids.add(name)
        return self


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
            rx, ry = 2 * x, 2 * y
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
                    exits.append(
                        FieldExit(
                            cell=cell,
                            direction=direction,
                            square_edges=squares,
                            door_ref=edge_ref(dungeon_id, level.number, cell, direction)
                            if edge == _OPEN_DOOR
                            else None,
                        )
                    )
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
        origin=(2 * west, 2 * north),
        blocked=tuple(blocked),
        walls=tuple(walls),
        exits=tuple(exit_keys),
    )
    return DerivedField(
        battlefield=battlefield,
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
        facing: The way the party faces: a `Direction`, or its value such as `"east"`, as the kernel's functions
            take a `Facing` or its value.
        distance_feet: The encounter distance, 0 or more.
        area_cells: The cells of the keyed area the encounter belongs to, or `None`. A cell off the field is ignored.

    Returns:
        The party's anchor, then the monsters' anchor. They're different squares, and neither is blocked.

    Raises:
        ValueError: If `field` isn't a `DerivedField`, `party_cell` isn't a cell of the field the flood took, `facing`
            isn't a `Direction` or its value, `distance_feet` isn't a whole number of 0 or more, or `area_cells`
            isn't a collection of cells.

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
        raise ValueError(f"facing has to be a Direction or its value, got {facing!r}") from None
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

    blocked = frozenset(battlefield.blocked)
    candidates = [
        (x, y)
        for y in range(battlefield.origin[1], battlefield.origin[1] + battlefield.height)
        for x in range(battlefield.origin[0], battlefield.origin[0] + battlefield.width)
        if (x, y) not in blocked and (x, y) not in own
    ]
    # The best square in sight wins, so line of sight is tested only down the sorted list, area squares first.
    for pool in (
        [square for square in candidates if square in preferred],
        [square for square in candidates if square not in preferred],
    ):
        for square in sorted(pool, key=score):
            if _kernel.has_line_of_sight(battlefield, anchor, square):
                return anchor, square
    return anchor, min((square for square in own if square != anchor), key=score)


def place_combatants(
    battlefield: Battlefield,
    party_anchor: Square,
    monster_anchor: Square,
    member_ids: Iterable[str],
    groups: Iterable[tuple[str, Iterable[str]]],
    *,
    columns: int | None = None,
    monster_squares: Collection[Square] | None = None,
) -> Placement:
    """Put each party member and each monster on its own square of a battlefield, facing the other side.

    Each side keeps to its own ground. A square's cost from an anchor is the fewest movement points a walk from the
    anchor to it costs, by [`reachable`][osrlib.core.tactical.reachable]. The party's ground is the squares it can walk
    to that cost no more from its anchor than from the monsters' anchor, and the monsters' ground is the squares that
    cost strictly less from theirs. Because the ground is split by walking cost, each side reaches every square of its
    ground without passing the other side, and nobody starts across a wall from their side.

    The party forms ranks behind its anchor, as seen from the monsters' anchor. The front rank is the row of squares
    through the party's anchor, square to the direction from it to the monsters' anchor, and each rank after it is one
    row farther back. No member stands ahead of the front rank. The members fill the ground in this order:

    1. Each rank from the front back, holding at most `columns` members, from the anchor's file outward: the file
       itself, then one to the right, one to the left, two to the right, and so on. The first members in marching order
       take the front rank. A rank holds only squares in the open from the anchor, whose walking cost is the
       [`distance_points`][osrlib.core.tactical.distance_points] in a straight line.
    2. When every rank holds `columns` members and members remain, as in a room too shallow for the column, the rest
       widen the ranks with their remaining squares in the open, front rank first and from the anchor's file outward.
    3. Then the party's other squares, round a corner from the anchor, in order of walking cost from the anchor, then
       front to back, then from the anchor's file outward.

    The monsters fill their ground group by group, each group in its order, in order of walking cost from their anchor,
    then clockwise from the direction of the party's anchor, then by `y` and by `x`. With `monster_squares`, they stand
    only on those squares, so a keyed encounter's monsters can stay in their room.

    Every member faces the monsters' anchor and every monster faces the party's anchor. No two combatants share a
    square. A side that runs out of its own ground leaves the rest of its combatants unplaced.

    Args:
        battlefield: The map, derived or supplied by your game.
        party_anchor: The square the party forms up on, such as from
            [`choose_anchors`][osrlib.crawl.tactical.choose_anchors].
        monster_anchor: The square the monsters gather round. It isn't `party_anchor`.
        member_ids: The party's member ids, in marching order.
        groups: Each monster group as a pair: its id, and its monster ids in order.
        columns: How many members stand side by side at most, as [`Party.columns`][osrlib.crawl.party.Party.columns]
            sets it, so pass the party's `columns` as it is. `None` means as many as the space allows: each rank is
            every square of its row in the open.
        monster_squares: The only squares the monsters may stand on, such as the squares of a keyed area's cells from
            [`DerivedField.squares_of`][osrlib.crawl.tactical.DerivedField.squares_of], or `None` for anywhere on
            their ground. A square off the map or blocked is ignored.

    Returns:
        The placement.

    Raises:
        ValueError: If `battlefield` isn't a `Battlefield`, an anchor isn't a square on it that a combatant can stand
            on, the anchors are the same square, an id isn't a non-empty string or appears twice among the members and
            monsters, a group id appears twice, `groups` isn't a collection of pairs, `columns` isn't `None` or a
            whole number of 1 or more, or `monster_squares` isn't `None` or a collection of squares.

    Examples:
        ```python
        from osrlib.core.tactical import Battlefield
        from osrlib.crawl.tactical import place_combatants

        # A corridor 1 square wide and 8 long. Nobody stands ahead of the party's anchor.
        corridor = Battlefield(width=8, height=1)
        placement = place_combatants(corridor, (2, 0), (6, 0), ("a", "b", "c", "d"), (("orcs", ("o1", "o2", "o3")),))
        print([placed.square for placed in placement.placed], placement.unplaced)
        # [(2, 0), (1, 0), (0, 0), (6, 0), (5, 0), (7, 0)] ('d',)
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
    allowed: frozenset[Square] | None = None
    if monster_squares is not None:
        allowed = frozenset(_pair(value, "a monster square") for value in _iterable(monster_squares, "monster_squares"))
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

    party_costs = dict(_kernel.reachable(battlefield, party_anchor))
    monster_costs = dict(_kernel.reachable(battlefield, monster_anchor))
    party_squares = _ranks(party_anchor, monster_anchor, party_costs, monster_costs, columns)
    monster_squares_in_order = _spiral(monster_anchor, party_anchor, monster_costs, party_costs, allowed)

    placed: list[PlacedCombatant] = []
    unplaced: list[str] = []
    for member, square in zip(members, party_squares, strict=False):
        placed.append(PlacedCombatant(id=member, square=square, facing=_kernel.facing_toward(square, monster_anchor)))
    unplaced.extend(members[len(party_squares) :])
    queue = iter(monster_squares_in_order)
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


def _reference(record: FieldDoor | FieldExit) -> str | None:
    """Return the door reference of a door record, or of an exit through an open door."""
    return record.door_ref if isinstance(record, FieldExit) else record.edge_ref


def _without[R: FieldDoor | FieldExit](records: tuple[R, ...], record: R) -> tuple[R, ...]:
    return tuple(other for other in records if other is not record)


def _in_order[R: FieldDoor | FieldExit](records: Iterable[R]) -> tuple[R, ...]:
    """Return records in the field's order: by cell, `y` then `x`, then by direction, north, east, south, west."""
    return tuple(
        sorted(records, key=lambda record: (record.cell[1], record.cell[0], _DIRECTIONS.index(record.direction)))
    )


def _cell_squares(x: int, y: int) -> tuple[Square, Square, Square, Square]:
    """Return the four squares of level cell `(x, y)`, ordered by `y`, then by `x`."""
    return ((2 * x, 2 * y), (2 * x + 1, 2 * y), (2 * x, 2 * y + 1), (2 * x + 1, 2 * y + 1))


def _ranks(
    anchor: Square,
    enemy: Square,
    costs: Mapping[Square, int],
    enemy_costs: Mapping[Square, int],
    columns: int | None,
) -> list[Square]:
    """Return the party's squares in the order marching order takes them, as `place_combatants` documents."""
    forward = _kernel.facing_toward(anchor, enemy).vector
    right = (-forward[1], forward[0])
    rows: dict[int, list[tuple[int, bool, int, int, Square]]] = {}
    around: list[tuple[int, int, int, bool, int, int, Square]] = []
    for square, cost in costs.items():
        if cost > enemy_costs.get(square, cost):
            continue
        dx, dy = square[0] - anchor[0], square[1] - anchor[1]
        depth = -(dx * forward[0] + dy * forward[1])
        if depth < 0:
            continue
        lateral = dx * right[0] + dy * right[1]
        if cost == _kernel.distance_points(anchor, square):
            rows.setdefault(depth, []).append((abs(lateral), lateral < 0, square[1], square[0], square))
        else:
            around.append((cost, depth, abs(lateral), lateral < 0, square[1], square[0], square))
    ranks = [[entry[-1] for entry in sorted(rows[depth])] for depth in sorted(rows)]
    width = len(costs) if columns is None else columns
    squares = [square for rank in ranks for square in rank[:width]]
    squares.extend(square for rank in ranks for square in rank[width:])
    squares.extend(entry[-1] for entry in sorted(around))
    return squares


def _spiral(
    anchor: Square,
    enemy: Square,
    costs: Mapping[Square, int],
    enemy_costs: Mapping[Square, int],
    allowed: frozenset[Square] | None,
) -> list[Square]:
    """Return the monsters' squares in the order the groups take them, as `place_combatants` documents."""
    toward = _CLOCKWISE.index(_kernel.facing_toward(anchor, enemy))

    def order(square: Square) -> tuple[int, int, int, int]:
        turn = 0 if square == anchor else (_CLOCKWISE.index(_kernel.facing_toward(anchor, square)) - toward) % 8
        return (costs[square], turn, square[1], square[0])

    ground = [
        square
        for square, cost in costs.items()
        if (square not in enemy_costs or cost < enemy_costs[square]) and (allowed is None or square in allowed)
    ]
    return sorted(ground, key=order)


def _standable(battlefield: Battlefield, blocked: frozenset[Square], value: object, name: str) -> Square:
    square = _square_on(battlefield, value, name)
    if square in blocked:
        raise ValueError(f"{name} {square} is blocked")
    return square


def _square_on(battlefield: Battlefield, value: object, name: str) -> Square:
    square = _pair(value, name)
    if not battlefield.in_bounds(square):
        raise ValueError(
            f"{name} {square} is off the {battlefield.width} by {battlefield.height} battlefield from square "
            f"{battlefield.origin}"
        )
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


# ---------------------------------------------------------------------- the state of a tactical battle


class CombatantSquare(_Model):
    """Where one combatant stands on the battlefield of a tactical battle, and which way it faces.

    [`TacticalBattle.positions`][osrlib.crawl.tactical.TacticalBattle.positions] holds one for each combatant on the
    field. The model is frozen: a move replaces it.

    Examples:
        ```python
        from osrlib.core.tactical import Facing
        from osrlib.crawl.tactical import CombatantSquare

        where = CombatantSquare(square=(3, 1), facing=Facing.EAST)
        print(where.model_dump(mode="json"))
        # {'square': [3, 1], 'facing': 'east'}
        ```
    """

    model_config = ConfigDict(frozen=True)

    square: Square
    """The combatant's square, `(x, y)` on the battlefield."""
    facing: Facing
    """The way the combatant faces. A combatant faces the way of its last step, and starts the battle facing the
    other side."""


class LeftField(_Model):
    """A combatant that has left a tactical battle by crossing an exit.

    [`TacticalBattle.left`][osrlib.crawl.tactical.TacticalBattle.left] lists one for each, in the order they left.
    The model is frozen.

    Examples:
        ```python
        from osrlib.crawl.tactical import LeftField

        gone = LeftField(id="character-0002", exit="0,1:west")
        print(gone.id, gone.exit)
        # character-0002 0,1:west
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    """The id of the party member or monster that left."""
    exit: str
    """The exit it crossed, as a key from [`edge_key`][osrlib.core.tactical.edge_key]."""


class SuppliedField(_Model):
    """A battlefield a referee supplied with [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield].

    [`EncounterState.supplied_field`][osrlib.crawl.encounter.EncounterState.supplied_field] keeps one for the
    encounter's next tactical battle. The model is frozen.

    Raises:
        pydantic.ValidationError: If an anchor is off the battlefield or blocked, or the two anchors are the same
            square.

    Examples:
        ```python
        from pydantic import ValidationError

        from osrlib.core.tactical import Battlefield
        from osrlib.crawl.tactical import SuppliedField

        hall = Battlefield(width=6, height=2)
        print(SuppliedField(battlefield=hall, party_anchor=(0, 0), monster_anchor=(5, 1)).monster_anchor)
        # (5, 1)
        try:
            SuppliedField(battlefield=hall, party_anchor=(0, 0), monster_anchor=(9, 1))
        except ValidationError:
            print("refused")
        # refused
        ```
    """

    model_config = ConfigDict(frozen=True)

    battlefield: Battlefield
    """The map."""
    party_anchor: Square
    """The square the party forms up on."""
    monster_anchor: Square
    """The square the monsters gather round."""

    @model_validator(mode="after")
    def _anchors_stand_on_the_map(self) -> Self:
        blocked = set(self.battlefield.blocked)
        for name, anchor in (("party_anchor", self.party_anchor), ("monster_anchor", self.monster_anchor)):
            if not self.battlefield.in_bounds(anchor) or anchor in blocked:
                raise ValueError(f"{name} {anchor} isn't a square of the battlefield a combatant can stand on")
        if self.party_anchor == self.monster_anchor:
            raise ValueError(f"the anchors are the same square, {self.party_anchor}")
        return self


class Disengagement(_Model):
    """Where a member who declared a fighting withdrawal or a retreat stood at their first move of the round.

    [`TacticalRound.disengaging`][osrlib.crawl.tactical.TacticalRound.disengaging] keeps one for each such member who
    has moved. For the rest of the round, no step of the member's comes nearer, in movement points, to any of
    `enemies` than the step before, and every move ends out of their reach. The model is frozen.

    Examples:
        ```python
        from osrlib.crawl.tactical import Disengagement

        backing_off = Disengagement(square=(5, 1), enemies=("monster-0001",))
        print(backing_off.square, backing_off.enemies)
        # (5, 1) ('monster-0001',)
        ```
    """

    model_config = ConfigDict(frozen=True)

    square: Square
    """The square the member stood on at their first move of the round."""
    enemies: tuple[str, ...] = ()
    """The ids of the able enemies the member's side could see next to that square, in the order of
    [`TacticalBattle.positions`][osrlib.crawl.tactical.TacticalBattle.positions]."""


class NpcCast(_Model):
    """A spell an NPC adventurer declared before a tactical round's initiative, which it casts on its turn.

    [`TacticalRound.npc_casts`][osrlib.crawl.tactical.TacticalRound.npc_casts] keeps one for each NPC adventurer
    that declared a cast this round. The NPC's policy chose it as the round opened, with the targets or the aim the
    grid gave it, and a hit or a failed saving throw before its turn disrupts it, as it does a member's. The model is
    frozen.

    Examples:
        ```python
        from osrlib.crawl.tactical import NpcCast

        fire = NpcCast(spell_id="fire_ball", spell_mode="damage", aim=(6, 2))
        print(fire.spell_id, fire.target_id, fire.aim)
        # fire_ball None (6, 2)
        ```
    """

    model_config = ConfigDict(frozen=True)

    spell_id: str = Field(min_length=1)
    """The spell, one the NPC holds a memorized copy of in its normal form."""
    spell_mode: str = Field(min_length=1)
    """The key of the spell's mode to use."""
    target_id: str | None = None
    """The creature a spell with one target, or a helping spell, is cast at, or `None` for an area spell."""
    aim: Square | None = None
    """The square an area spell is centred on or goes off at, or `None` for a spell with no area."""
    toward: Square | None = None
    """The square a line from `aim` runs toward, or `None` for any other shape."""


class TacticalRound(_Model):
    """One round of a tactical battle in progress: the order, whose turns are over, and what each member has spent.

    A round spans many commands. [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound] opens it,
    [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant],
    [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction], and
    [`EndTacticalTurn`][osrlib.crawl.commands.EndTacticalTurn] play it, and the round ends when every turn in
    `order` is over. A save can fall between any two of those commands, so this model holds everything the round
    carries from one command to the next, and the session saves it with the battle. Read it to show the round. To
    change it, execute commands.

    Who may act now follows from `order` and `finished`. The first combatant in `order` whose turn isn't over leads.
    Under individual initiative, only that combatant may act. Under side initiative, every combatant of the same side
    that follows it in `order`, before the first of the other side, may act, and the ruleset's
    [`tactical_side_turns`][osrlib.core.ruleset.Ruleset.tactical_side_turns] decides how they share the turn.
    The player view lists them in [`TacticalView.acting`][osrlib.crawl.views.TacticalView.acting].

    Examples:
        ```python
        from osrlib.crawl.tactical import TacticalRound

        rolled = TacticalRound(order=["character-0001", "monster-0001"])
        print(rolled.finished, rolled.acting)
        # [] None
        ```
    """

    model_config = ConfigDict(validate_assignment=True)

    order: list[Annotated[str, Field(min_length=1)]]
    """The ids of the party members and monsters in the round, in the order they act, from the initiative roll.

    Under side initiative it's the winning side's combatants, then the other side's, with a combatant whose stat
    block fixes its place first or last. A member who delays moves to the end of it."""
    finished: list[str] = []
    """The ids of the combatants whose turn in this round is over, in the order their turns ended. A combatant who
    can't act, such as one asleep, dead, or off the field, counts as finished as soon as its place comes up."""
    started: list[str] = []
    """The ids of the combatants whose turn has started, in the order they started.

    Under side initiative with `"phases"`, every member of the party's run starts together when the run comes up.
    Under `"combatants"`, a member's turn starts with their first command. Under individual initiative, and for
    every monster, a turn starts when the combatant's place in `order` comes up."""
    acting: str | None = None
    """Under side initiative with `"combatants"`, the member whose turn has started and not ended, or `None`. Until
    that turn ends, no other member may act."""
    delayed: list[str] = []
    """The ids of the members who delayed this round with `EndTacticalTurn(delay=True)`, which only individual
    initiative allows. A member delays once a round."""
    movement_spent: dict[str, int] = {}
    """The movement points each combatant has spent this round, keyed by id. A combatant with no entry has spent
    none. The budget is [`movement_points`][osrlib.core.tactical.movement_points] of the combatant's encounter rate,
    halved for a fighting withdrawal."""
    declarations: dict[str, TacticalDeclaration] = {}
    """What each member declared for the round, keyed by member id, as the
    [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound] that opened it gave it. A member with no
    entry declared nothing."""
    disengaging: dict[str, Disengagement] = {}
    """Each member who declared a fighting withdrawal or a retreat and has moved this round, keyed by member id: the
    square they stood on at their first move, and the enemies they stood next to there. The rest of the member's
    moves this round are held to those enemies (see
    [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant])."""
    monsters_held: bool = False
    """Whether the monsters take no turn this round, because the party surprised them."""
    phase: Literal["movement", "missiles", "spells", "melee"] | None = None
    """Under side initiative with the ruleset's [`tactical_side_turns`][osrlib.core.ruleset.Ruleset.tactical_side_turns]
    of `"phases"`, the phase the party's turn has reached, or `None` under any other ordering.

    Each run of the party's turns in the order starts at `"movement"`, and the phases follow the SRD's order of a
    side's turn: movement, missiles, spells, and melee. An action moves the phase to the one it belongs to, and the
    phase never moves back within the run, so an action of a phase already passed is refused. A move or a hide belongs
    to `"movement"`; a missile attack or a thrown flask to `"missiles"`; a cast, a scroll read, a turning, any other
    use of an item, a hand-over, and a wake to `"spells"`; and a melee attack or a staff's charged strike to
    `"melee"`."""
    disrupted: list[str] = []
    """The ids of the members and NPC adventurers whose declared spell an attack's hit or a failed saving throw
    disrupted this round, before they cast it. Each lost the spell when it happened, and casts nothing this round."""
    fired: list[str] = []
    """The ids of the members who fired a weapon that needs reloading this round. When the round ends, they become
    [`BattleState.fired_last_round`][osrlib.crawl.battle.BattleState.fired_last_round]."""
    groups_attacked: list[str] = []
    """The ids of the encounter groups a monster of which has attacked this round, each counted once in
    [`BattleState.attack_rounds`][osrlib.crawl.battle.BattleState.attack_rounds]."""
    fire_damaged: list[str] = []
    """The ids of the encounter groups that fire or acid damaged this round, which a group's morale reads for a
    fear of fire."""
    averting: list[str] = []
    """The ids of the members whose declared
    [`gaze_defense`][osrlib.crawl.commands.TacticalDeclaration.gaze_defense] of `"avert_eyes"` gave them the
    `averted_eyes` condition this round. The condition goes when the round ends."""
    npc_casts: dict[str, NpcCast] = {}
    """The spell each NPC adventurer declared this round, keyed by the NPC's id. An NPC whose cast was disrupted keeps
    its entry, and its id joins `disrupted`."""
    npc_casts_seen: list[str] = []
    """The ids of the NPC adventurers in `npc_casts` whose declaration the players were told of, because a member saw
    the NPC as the round opened, in the order they declared. The players' copy of the
    [`SpellDeclaredEvent`][osrlib.crawl.events.SpellDeclaredEvent] went out for these alone, and
    [`TacticalView.npc_casting`][osrlib.crawl.views.TacticalView.npc_casting] shows no other."""
    free: bool = False
    """Whether this is the monsters' free round after they surprised the party, in which the party takes no turn."""


class TacticalBattle(_Model):
    """A tactical battle's grid: the battlefield, where each combatant stands, who has left, and the round.

    [`BattleState.grid`][osrlib.crawl.battle.BattleState.grid] holds one while a battle is fought on a grid, which
    the session does when the ruleset's [`combat_mode`][osrlib.core.ruleset.Ruleset.combat_mode] is `"tactical"` and
    the party is in a dungeon. The rest of the battle's bookkeeping, such as morale, stays on
    [`BattleState`][osrlib.crawl.battle.BattleState]. The session saves this with the battle and changes it as the
    commands play. Read it to draw the fight, or read
    [`EncounterView.tactical`][osrlib.crawl.views.EncounterView.tactical], which withholds what the party can't see.

    Examples:
        ```python
        from osrlib.core.tactical import Battlefield, Facing
        from osrlib.crawl.tactical import CombatantSquare, TacticalBattle

        grid = TacticalBattle(
            battlefield=Battlefield(width=6, height=2),
            party_anchor=(1, 0),
            monster_anchor=(4, 0),
            positions={"character-0001": CombatantSquare(square=(1, 0), facing=Facing.EAST)},
        )
        print(grid.positions["character-0001"].square, grid.round)
        # (1, 0) None
        ```
    """

    model_config = ConfigDict(validate_assignment=True)

    battlefield: Battlefield
    """The map the battle is fought on, as it stands now."""
    field: DerivedField | None = None
    """The record of the dungeon cells under the battlefield, when the session built it from the level, or `None`
    for a battlefield a referee supplied. Its exits name the cell and direction a fleeing party leaves by."""
    party_anchor: Square
    """The square the party formed up on, where a member waiting off the field enters."""
    monster_anchor: Square
    """The square the monsters gathered round, where a monster waiting off the field enters."""
    positions: dict[str, CombatantSquare] = {}
    """Where each combatant on the field stands, keyed by its id, in the order they came onto the field: at the
    battle's opening the members in marching order and then the monsters group by group, and after them each
    combatant that entered later, in the order it entered. A combatant that leaves by an exit loses its entry. A
    combatant that dies keeps its entry, and no longer stops anyone moving through or into its square. A dead
    monster's entry is where its body lies, which
    [`TacticalView.bodies`][osrlib.crawl.views.TacticalView.bodies] shows and a member next to it can strike. A
    monster that regenerates gets up on that square when it's free, on the nearest free square otherwise, and off
    the field, to enter a later round, when the field has none."""
    waiting: list[str] = []
    """The ids of the combatants waiting off the field, in the order they enter.

    A combatant waits when the placement found no room for it on its side's ground, or when it joined the battle
    later, such as a group a [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] adds. At the start of each round,
    before initiative, each waiting combatant in turn enters on the free square nearest its side's anchor: the anchor,
    or else the open square a straight or diagonal step from it that comes first clockwise from the direction of the
    other side's anchor. A combatant that finds none of those squares free waits for the next round."""
    left: list[LeftField] = []
    """The combatants that left the battle by an exit, in the order they left."""
    round: TacticalRound | None = None
    """The round in progress, or `None` between rounds, before the first round is declared and after a round ends."""
    struck_at: dict[str, list[str]] = {}
    """For each combatant, keyed by id, the ids of the combatants who have attacked it in melee since its last turn
    started, hit or miss, in the order they first attacked. A thief's back-stab on an engaged foe reads it (see
    [`back_stab_engaged_foe`][osrlib.core.ruleset.Ruleset.back_stab_engaged_foe])."""
    turned: list[str] = []
    """The ids of the combatants that a melee attack has turned to face its attacker since their last turn started.
    Such a combatant keeps facing that attacker, and another melee attack doesn't turn it again, until its own turn
    starts."""
    blocked_memory: dict[str, list[Square]] = {}
    """For each monster, keyed by id, the squares where something it couldn't see stopped its move. The monster plans
    its moves around them until its side sees a creature standing on one, which takes that square off its list."""


# ---------------------------------------------------------------------- previews


class TacticalMoveOption(_Model):
    """A square a member can move to this turn.

    You get these from [`TacticalTurnPreview.moves`][osrlib.crawl.tactical.TacticalTurnPreview.moves]. To move the
    member there, send [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] with the path that
    [`TacticalTurnPreview.path`][osrlib.crawl.tactical.TacticalTurnPreview.path] gives for `square`. The model is
    frozen.

    Examples:
        ```python
        from osrlib.crawl.commands import MoveCombatant
        from osrlib.crawl.tactical import TacticalMoveOption, TacticalTurnPreview

        step = TacticalMoveOption(square=(5, 2), via=(4, 2), cost=2, movement_left=10, ends_move=True)
        preview = TacticalTurnPreview(character_id="character-0001", moves=(step,))
        option = preview.moves[0]
        command = MoveCombatant(character_id=preview.character_id, path=preview.path(option.square))
        print(command.path, option.ends_move)
        # ((4, 2), (5, 2)) True
        ```
    """

    model_config = ConfigDict(frozen=True)

    square: Square
    """The square, `(x, y)` on the battlefield."""
    via: Square
    """The square before this one on the planned path: the member's own square for a first step, or another move's
    `square`. Follow `via` back through the other moves to the member's square for the whole path, which is the path
    to send in [`MoveCombatant.path`][osrlib.crawl.commands.MoveCombatant.path]."""
    cost: int
    """The movement points the planned path to the square costs: 2 for a straight step and 3 for a diagonal one."""
    movement_left: int
    """The points the member would have left after the move."""
    ends_move: bool
    """Whether a move that reaches the square is forced to end there, so no planned path goes on past it: a square
    next to an able enemy the party sees, as the SRD's melee movement rule ends the move, or one in a *web* the party
    sees, which catches whoever walks into it. Every square in `moves` is one the member may stop on either way. A
    further move from such a square is a move in melee, which only a member who declared a fighting withdrawal or a
    retreat can make, so one of them may still be offered moves from it."""
    hazards: tuple[Literal["web", "burning_oil_pool"], ...] = ()
    """The kinds of the effects the party sees in the cells the planned path enters, in the order the walker meets
    them: a `web` entangles the walker, and a `burning_oil_pool` burns them for 1d8. The plan takes a path that meets
    none wherever one is within the member's movement, whatever it costs. Empty for a path that meets none."""


class TacticalExitOption(_Model):
    """An exit a member can leave the battle by this turn.

    You get these from [`TacticalTurnPreview.exits`][osrlib.crawl.tactical.TacticalTurnPreview.exits]. To leave by
    it, send [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] with `exit` and the path that
    [`TacticalTurnPreview.path`][osrlib.crawl.tactical.TacticalTurnPreview.path] gives for `square` and `exit`. The
    model is frozen.

    Examples:
        ```python
        from osrlib.crawl.commands import MoveCombatant
        from osrlib.crawl.tactical import TacticalExitOption, TacticalTurnPreview

        leave = TacticalExitOption(exit="0,1:west", square=(0, 1), cost=2, movement_left=10)
        preview = TacticalTurnPreview(character_id="character-0001", exits=(leave,))
        path = preview.path(leave.square, exit=leave.exit)
        command = MoveCombatant(character_id=preview.character_id, path=path, exit=leave.exit)
        print(command.path, command.exit)
        # ((0, 1),) 0,1:west
        ```
    """

    model_config = ConfigDict(frozen=True)

    exit: str
    """The exit's key, from [`edge_key`][osrlib.core.tactical.edge_key], for
    [`MoveCombatant.exit`][osrlib.crawl.commands.MoveCombatant.exit]."""
    square: Square
    """The square beside the exit that the member crosses it from."""
    cost: int
    """The movement points the cheapest planned path to `square` costs, with the straight step across the exit."""
    movement_left: int
    """The points the member would have left after leaving. A member who leaves takes no further part in the
    battle."""


class TacticalAttackOption(_Model):
    """An attack a member can make this turn.

    You get these from [`TacticalTurnPreview.attacks`][osrlib.crawl.tactical.TacticalTurnPreview.attacks]. Send it as a
    [`TacticalAction`][osrlib.crawl.commands.TacticalAction] with `action="attack"`, `targets` set to `(target_id,)`,
    `weapon_id`, `ammunition_id`, and `back_stab=True` for a back-stab where `back_stab` isn't `None`. The model is
    frozen.

    Examples:
        ```python
        from osrlib.crawl.commands import TacticalAction, TakeTacticalAction
        from osrlib.crawl.tactical import TacticalAttackOption

        option = TacticalAttackOption(target_id="monster-0001", weapon_id="dagger", kind="melee", back_stab="engaged")
        action = TacticalAction(
            character_id="character-0002",
            action="attack",
            targets=(option.target_id,),
            weapon_id=option.weapon_id,
            ammunition_id=option.ammunition_id,
            back_stab=option.back_stab is not None,
        )
        command = TakeTacticalAction(action=action)
        print(command.action.targets, command.action.back_stab)
        # ('monster-0001',) True
        ```
    """

    model_config = ConfigDict(frozen=True)

    target_id: str
    """The id of the monster, one the party sees."""
    weapon_id: str | None
    """The weapon the attack uses, a template id or a magic item's instance id, or `None` for a member who fights with
    no weapon."""
    ammunition_id: str | None = None
    """For a shot from a weapon that fires ammunition, such as a bow, the stack it fires, for
    [`TacticalAction.ammunition_id`][osrlib.crawl.commands.TacticalAction.ammunition_id]: an enchanted stack's instance
    id or plain ammunition's catalog id. The preview lists one option for each stack the weapon can fire. `None` for
    any other attack."""
    kind: Literal["melee", "missile"]
    """Whether the attack is a blow in melee or a missile attack."""
    range_band: Literal["short", "medium", "long"] | None = None
    """For a missile attack, the range band the target is in: +1 to hit at short range, +0 at medium, and -1 at long.
    `None` for a melee attack."""
    back_stab: Literal["surprise", "hiding", "engaged"] | None = None
    """For a melee attack by a member who can back-stab the target, how: in the party's free round after it surprised
    the monsters, from hiding, or on a foe another combatant is fighting, from its rear arc. `None`
    when the member can't back-stab the target."""


class TacticalBodyAttackOption(_Model):
    """A blow or a shot a member can make this turn at a fallen creature's body.

    You get these from [`TacticalTurnPreview.body_attacks`][osrlib.crawl.tactical.TacticalTurnPreview.body_attacks].
    The body lies on a square the party sees, as [`TacticalView.bodies`][osrlib.crawl.views.TacticalView.bodies]
    lists it: next to the member for a blow in melee, such as a burning torch put to a fallen troll, and in range and
    line of sight for a shot. The attack makes no attack roll, so it has no range band and no back-stab. Send it as a
    [`TacticalAction`][osrlib.crawl.commands.TacticalAction] with `action="attack"`, `targets` set to `(target_id,)`,
    `weapon_id`, and `ammunition_id`. The model is frozen.

    Examples:
        ```python
        from osrlib.crawl.commands import TacticalAction
        from osrlib.crawl.tactical import TacticalBodyAttackOption

        option = TacticalBodyAttackOption(target_id="monster-0001", weapon_id="torch")
        action = TacticalAction(
            character_id="character-0001", action="attack", targets=(option.target_id,), weapon_id=option.weapon_id
        )
        print(action.targets, action.weapon_id)
        # ('monster-0001',) torch
        ```
    """

    model_config = ConfigDict(frozen=True)

    target_id: str
    """The id of the fallen monster or NPC adventurer whose body the blow strikes."""
    weapon_id: str | None
    """The weapon the blow or the shot uses, a template id or a magic item's instance id, or `None` for a member who
    fights with no weapon."""
    ammunition_id: str | None = None
    """For a shot from a weapon that fires ammunition, the stack it fires, as in
    [`TacticalAttackOption.ammunition_id`][osrlib.crawl.tactical.TacticalAttackOption.ammunition_id]. `None` for any
    other attack."""
    kind: Literal["melee", "missile"] = "melee"
    """Whether the attack is a blow in melee from a square next to the body or a missile attack from farther off."""


class TacticalDoorOption(_Model):
    """A door a member can open or close this turn.

    You get these from [`TacticalTurnPreview.doors`][osrlib.crawl.tactical.TacticalTurnPreview.doors]. Send it as a
    [`TacticalAction`][osrlib.crawl.commands.TacticalAction] with this `action` and `door_side`. The model is frozen.

    Examples:
        ```python
        from osrlib.crawl.commands import TacticalAction, TakeTacticalAction
        from osrlib.crawl.dungeon import Direction
        from osrlib.crawl.tactical import TacticalDoorOption

        option = TacticalDoorOption(door_side=Direction.EAST, action="open_door")
        action = TacticalAction(character_id="character-0001", action=option.action, door_side=option.door_side)
        print(TakeTacticalAction(action=action).action.door_side)
        # east
        ```
    """

    model_config = ConfigDict(frozen=True)

    door_side: Direction
    """The side of the member's square the door is on."""
    action: Literal["open_door", "close_door"]
    """Whether the member can open the door or close it."""


class TacticalTurnPreview(_Model):
    """What a member may do now in a tactical battle.

    You get one from [`preview_tactical_turn`][osrlib.crawl.tactical.preview_tactical_turn]. Every option in it is a
    command the session accepts now, and the lists are complete for what the players can know: an attack at a monster
    the party doesn't see, a move across a square it hasn't seen, and a door the field doesn't show aren't in it. The
    model is frozen.

    Examples:
        ```python
        from osrlib.crawl.tactical import TacticalMoveOption, TacticalTurnPreview

        step = TacticalMoveOption(square=(3, 1), via=(2, 1), cost=2, movement_left=10, ends_move=False)
        corner = TacticalMoveOption(square=(4, 2), via=(3, 1), cost=5, movement_left=7, ends_move=False)
        preview = TacticalTurnPreview(character_id="character-0001", moves=(step, corner))
        print(preview.rejection, preview.path((4, 2)))
        # None ((2, 1), (3, 1), (4, 2))
        ```
    """

    model_config = ConfigDict(frozen=True)

    character_id: str
    """The member the preview is for."""
    rejection: Rejection | None = None
    """Why the member can't act now, the rejection any tactical command for them would get, such as
    `tactical.turn.not_yours` or `tactical.round.not_open`. `None` when they may act, and then the lists below say
    what they may do. When it's set, the lists are empty."""
    move_rejection: Rejection | None = None
    """Why the member can't move now, such as `tactical.move.in_melee` for a member next to an enemy who declared no
    withdrawal, or `None` when they can."""
    moves: tuple[TacticalMoveOption, ...] = ()
    """The squares the member can move to, by cost, then `y`, then `x`. For a member who declared a fighting
    withdrawal or a retreat, only the squares that move allows. Each one's `via` gives its planned path."""
    pass_through: tuple[tuple[Square, Square], ...] = ()
    """The squares a planned path passes through that no move ends on, each as a `(square, via)` pair with the square
    before it, ordered by the square's `y`, then `x`. They're the squares of fellow members, whom a member walks
    through but can't stop on, and for a fighting withdrawal or a retreat, the squares next to an enemy that the move
    can't end on. A `via` that names one of them continues here."""
    exits: tuple[TacticalExitOption, ...] = ()
    """The exits the member can leave by, each from each square beside it the member can reach, in the order of the
    exits' keys by `y`, then `x`."""
    attacks: tuple[TacticalAttackOption, ...] = ()
    """The attacks the member can make, for each monster the party sees, in the encounter's order, and each weapon
    the member wields."""
    body_attacks: tuple[TacticalBodyAttackOption, ...] = ()
    """The blows and shots the member can make at the bodies of fallen creatures on squares the party sees, for each
    body in the order of the battle's positions and each weapon the member wields. A weapon that fires ammunition is
    listed once for each stack it can fire, by the stack's `ammunition_id`."""
    can_hide: bool = False
    """Whether the member can hide in shadows now."""
    doors: tuple[TacticalDoorOption, ...] = ()
    """The doors the member can open or close from their square, north, east, south, then west."""
    disrupted: bool = False
    """Whether a hit or a failed saving throw disrupted the member's declared spell this round, so it's gone and they
    can't cast it. It's set even when `rejection` is."""
    magic: tuple[TacticalMagicOption, ...] = ()
    """The magic actions open to the member: the declared cast, each magic item, scroll, and thrown flask they
    carry, the turning, each item they can hand over, and the wake. Each is listed with whether the member can take
    it now. Casts come first, then items in the order the member carries them, then turning, giving, and waking."""

    def path(self, square: Square, *, exit: str | None = None) -> tuple[Square, ...] | None:
        """The planned path of a move the preview offers.

        Send it as [`MoveCombatant.path`][osrlib.crawl.commands.MoveCombatant.path]. It follows `via` back from
        `square` through `moves` and `pass_through` to the member's square, so it needs no session. Pass a square from
        `moves` to move there, or the `square` and `exit` of one of `exits` to leave.

        Args:
            square: The square the move ends on, `(x, y)`.
            exit: The key of the exit to leave by from `square`, or `None` for a move that stays on the field.

        Returns:
            The squares of the path, from the member's square to `square`, or `None` when the preview offers no such
                move.

        Examples:
            ```python
            from osrlib.crawl.tactical import TacticalExitOption, TacticalMoveOption, TacticalTurnPreview

            step = TacticalMoveOption(square=(1, 1), via=(0, 1), cost=2, movement_left=10, ends_move=False)
            leave = TacticalExitOption(exit="0,1:west", square=(0, 1), cost=2, movement_left=10)
            preview = TacticalTurnPreview(character_id="character-0001", moves=(step,), exits=(leave,))
            print(preview.path((1, 1)), preview.path((0, 1), exit="0,1:west"), preview.path((5, 5)))
            # ((0, 1), (1, 1)) ((0, 1),) None
            ```
        """
        vias = {move.square: move.via for move in self.moves} | dict(self.pass_through)
        if exit is not None:
            if not any(option.exit == exit and option.square == square for option in self.exits):
                return None
        elif square not in {move.square for move in self.moves}:
            return None
        path = [square]
        while path[-1] in vias and len(path) <= len(vias):
            path.append(vias[path[-1]])
        return tuple(reversed(path))


class TacticalAimRule(_Model):
    """What the `aim` of an area must be.

    You get one from [`TacticalMagicOption.aim`][osrlib.crawl.tactical.TacticalMagicOption.aim]. A front end can check a
    square against the rule itself, with [`has_line_of_sight`][osrlib.core.tactical.has_line_of_sight] and
    [`distance_feet`][osrlib.core.tactical.distance_feet] from the member's square, and then ask
    [`preview_tactical_area`][osrlib.crawl.tactical.preview_tactical_area] for the squares the area covers and the
    creatures it takes. The model is frozen.

    Examples:
        ```python
        from osrlib.crawl.tactical import TacticalAimRule

        fire_ball = TacticalAimRule(kind="point", range_feet=240)
        print(fire_ball.kind, fire_ball.range_feet)
        # point 240
        ```
    """

    model_config = ConfigDict(frozen=True)

    kind: Literal["point", "line", "direction"]
    """How the area is placed:

    - `point`: it goes off at `aim`, a square the party has seen, on the field and not blocked, in the member's line
      of sight, and no farther than `range_feet` from the member.
    - `line`: it goes off at `aim`, a square as for `point`, and runs toward
      [`TacticalAction.toward`][osrlib.crawl.commands.TacticalAction.toward], any square other than `aim`.
    - `direction`: it starts at the member and points toward `aim`, any square other than the member's own, on the
      field or off it."""
    range_feet: int | None = None
    """For `point` and `line`, the farthest the aim can be from the member, in feet, or `None` when the action has no
    range to check. `None` for `direction`."""


class TacticalMagicOption(_Model):
    """A magic action a member has the means for.

    You get these from [`TacticalTurnPreview.magic`][osrlib.crawl.tactical.TacticalTurnPreview.magic]. Send it as a
    [`TacticalAction`][osrlib.crawl.commands.TacticalAction] with this `action`, `spell_id`, `spell_mode`, `reversed`,
    and `item_id`, and then:

    - nothing more when `accepted_untargeted` is set;
    - one creature from `targets`, in `targets`;
    - an `aim` that meets the rule in `aim`, and a `toward` for a line.

    Check `rejection` first: when it's set, the session refuses the action whatever it names or aims at, even where
    `aim` describes its area. The model is frozen.

    Examples:
        ```python
        from osrlib.crawl.commands import TacticalAction
        from osrlib.crawl.tactical import TacticalMagicOption

        option = TacticalMagicOption(action="cast", spell_id="sleep", spell_mode="hd_budget", targets=("monster-0001",))
        fields = option.model_dump(include={"action", "spell_id", "spell_mode", "reversed", "item_id"})
        action = TacticalAction(character_id="character-0004", targets=option.targets[:1], **fields)
        print(action.action, action.spell_id, action.targets)
        # cast sleep ('monster-0001',)
        ```
    """

    model_config = ConfigDict(frozen=True)

    action: Literal["cast", "use_item", "turn_undead", "give_item", "wake"]
    """The action's kind."""
    spell_id: str | None = None
    """The declared spell, for a cast or a scroll read. `None` for the other actions."""
    spell_mode: str | None = None
    """The spell's usage, one option for each usage of the form declared. `None` for an action with no spell, and
    for the read of a scroll the party hasn't identified, whose spell the players don't know."""
    reversed: bool = False
    """Whether the spell is its reversed form."""
    item_id: str | None = None
    """The item the action uses or hands over: a magic item's instance id, or a thrown flask's or a mundane item's
    template id. `None` for a cast, a turning, and a wake."""
    accepted_untargeted: bool = False
    """Whether the session accepts the action now with no targets and no aim, as a turning or a spell on the caster
    alone."""
    targets: tuple[str, ...] = ()
    """The creatures the action can name, each one alone: the members on the field and the living monsters the party
    sees, in that order, that the action's checks accept, with range, line of sight, and reach measured on the
    grid. A dead member's body is listed only for *raise dead*, and a fallen monster's body on a square the party
    sees, after the living monsters, for a thrown flask."""
    aim: TacticalAimRule | None = None
    """For an action that places an area, the rule its aim must meet. `None` for any other, and for an item the party
    hasn't identified, whose area the players don't know. An unidentified item's option also names no `targets`."""
    rejection: Rejection | None = None
    """Why the session refuses the action now, the rejection it gets with no targets and no aim, when it isn't
    `accepted_untargeted`, names no target in `targets`, and isn't waiting only for its aim. It can be set together
    with `aim`, for a device the member's class can't use. `None` otherwise."""


TacticalTurnPreview.model_rebuild()


class TacticalSpellChoice(_Model):
    """A spell a member may declare.

    You get these from
    [`TacticalDeclarationOption.spells`][osrlib.crawl.tactical.TacticalDeclarationOption.spells]. Send it as
    [`TacticalDeclaration.spell_id`][osrlib.crawl.commands.TacticalDeclaration.spell_id] and
    [`TacticalDeclaration.reversed`][osrlib.crawl.commands.TacticalDeclaration.reversed]. The model is frozen.

    Examples:
        ```python
        from osrlib.crawl.commands import TacticalDeclaration
        from osrlib.crawl.tactical import TacticalSpellChoice

        choice = TacticalSpellChoice(spell_id="cure_light_wounds", reversed=True)
        declaration = TacticalDeclaration(character_id="character-0003", **choice.model_dump())
        print(declaration.spell_id, declaration.reversed)
        # cure_light_wounds True
        ```
    """

    model_config = ConfigDict(frozen=True)

    spell_id: str
    """The spell's id."""
    reversed: bool = False
    """Whether it's the spell's reversed form."""


class TacticalAreaPreview(_Model):
    """Where an area would fall and whom it would take.

    You get one from [`preview_tactical_area`][osrlib.crawl.tactical.preview_tactical_area]. The model is frozen.

    Examples:
        ```python
        from osrlib.crawl.tactical import TacticalAreaPreview

        area = TacticalAreaPreview(squares=((6, 0), (7, 0)), affected=("monster-0001",))
        print(area.rejections, area.affected)
        # () ('monster-0001',)
        ```
    """

    model_config = ConfigDict(frozen=True)

    rejections: tuple[Rejection, ...] = ()
    """The rejections the action would get, in the order `execute` gives them. Empty when the session accepts it,
    and then the other fields describe it."""
    squares: tuple[Square, ...] = ()
    """The squares the area covers that the party has seen, ordered by `y`, then `x`. Empty for an action that
    places no area, and when `rejections` isn't empty."""
    affected: tuple[str, ...] = ()
    """The ids of the creatures the party sees that the action would take, in the order it takes them: those on the
    area's squares that the action's scope takes under the ruleset's `aoe_friendly_fire`, or the creatures it names.
    For a usage that takes a count, such as *confusion*'s, or spends a Hit Dice budget, such as *sleep*'s, these are
    the candidates in the order the count or the budget is spent on them, and the dice decide how many it takes. A
    creature the party doesn't see is never listed, so an area that would take only unseen creatures looks empty."""


class TacticalDeclarationOption(_Model):
    """What one member may declare for the next round.

    You get these from
    [`TacticalDeclarationPreview.members`][osrlib.crawl.tactical.TacticalDeclarationPreview.members]. Build a
    [`TacticalDeclaration`][osrlib.crawl.commands.TacticalDeclaration] from its choices for
    [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound]. A member who declares nothing needs no
    declaration. The model is frozen.

    Examples:
        ```python
        from osrlib.crawl.commands import DeclareTacticalRound, TacticalDeclaration
        from osrlib.crawl.tactical import TacticalDeclarationOption

        option = TacticalDeclarationOption(character_id="character-0001", moves=("fighting_withdrawal", "retreat"))
        declaration = TacticalDeclaration(character_id=option.character_id, move=option.moves[0])
        command = DeclareTacticalRound(declarations=(declaration,))
        print(command.declarations[0].move)
        # fighting_withdrawal
        ```
    """

    model_config = ConfigDict(frozen=True)

    character_id: str
    """The member."""
    moves: tuple[str, ...] = ()
    """The moves the member may declare in [`TacticalDeclaration.move`][osrlib.crawl.commands.TacticalDeclaration.move]:
    `fighting_withdrawal` and `retreat` for a member who can move and stands next to an enemy the party sees, and
    none otherwise."""
    weapons: tuple[str, ...] = ()
    """The weapons the member may name in
    [`TacticalDeclaration.weapon_id`][osrlib.crawl.commands.TacticalDeclaration.weapon_id], the ones they wield."""
    slow_weapons: tuple[str, ...] = ()
    """The weapons in `weapons` that are slow, so declaring one puts the member's turn after everyone who isn't
    slow, and lets them attack with it."""
    spells: tuple[TacticalSpellChoice, ...] = ()
    """The spells the member may declare to cast from memory, each in the forms they can cast it, in the order they
    memorized them. A cleric's spell with a reverse is listed in both forms."""
    scrolls: tuple[str, ...] = ()
    """The instance ids of the spell scrolls the member may declare to read, in
    [`TacticalDeclaration.item_id`][osrlib.crawl.commands.TacticalDeclaration.item_id], in the order they carry
    them."""
    gaze_defenses: tuple[Literal["avert_eyes", "mirror"], ...] = ()
    """The guards against a petrifying gaze the member may declare in
    [`TacticalDeclaration.gaze_defense`][osrlib.crawl.commands.TacticalDeclaration.gaze_defense]: `avert_eyes`
    always, and `mirror` when they carry a mirror. They're offered whether or not a gazer is on the field, as the
    declaration accepts them, so the list never tells the players that a gazer is near."""


class TacticalDeclarationPreview(_Model):
    """What each member may declare for the next round of a tactical battle.

    You get one from [`preview_tactical_declaration`][osrlib.crawl.tactical.preview_tactical_declaration]. The model
    is frozen.

    Examples:
        ```python
        from osrlib.crawl.tactical import TacticalDeclarationOption, TacticalDeclarationPreview

        option = TacticalDeclarationOption(character_id="character-0001", moves=("fighting_withdrawal", "retreat"))
        preview = TacticalDeclarationPreview(members=(option,))
        print(preview.members[0].moves)
        # ('fighting_withdrawal', 'retreat')
        ```
    """

    model_config = ConfigDict(frozen=True)

    rejection: Rejection | None = None
    """`tactical.round.already_open` while a round is in progress, when no declaration can be made, else `None`."""
    members: tuple[TacticalDeclarationOption, ...] = ()
    """One entry for each living member on the field who can act, in marching order. Empty when `rejection` is
    set."""


def preview_tactical_turn(session, character_id: str) -> TacticalTurnPreview:
    """Preview what a member may do now in a tactical battle: move, leave, attack, hide, use doors, and use magic.

    Call it when a member's turn comes up, and again after each command, to offer the player only the choices the
    session accepts. Each answer comes from the checks the tactical commands run, so every option in the result is a
    command that [`execute`][osrlib.crawl.session.GameSession.execute] accepts now, and a choice that isn't in it is
    refused, within what the players know.

    The preview is the players'. It plans moves over the squares the party has seen, so a path never crosses ground
    the players don't know, even where `MoveCombatant` would accept one. It judges attacks only at the monsters a
    member sees, and offers only the doors on the field. A monster the party can't see doesn't stop a planned move,
    as it doesn't stop the move's checks: the move itself stops short of it.

    The call reads the session and changes nothing. It takes no random number and no game time.

    Args:
        session (osrlib.crawl.session.GameSession): A session in `tactical` mode.
        character_id: The member to preview.

    Returns:
        A [`TacticalTurnPreview`][osrlib.crawl.tactical.TacticalTurnPreview].

    Raises:
        ValueError: If no tactical battle is running, or `character_id` isn't a string.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.tactical import Battlefield
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import (
            DeclareTacticalRound,
            EngageBattle,
            EnterDungeon,
            SetBattlefield,
            SpawnMonsters,
        )
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession
        from osrlib.crawl.tactical import preview_tactical_turn

        rules = Ruleset(combat_mode="tactical")
        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        hero = create_character(
            name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=stream
        ).character
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), light="daylight")
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hero]), adventure, seed=2, ruleset=rules)
        session.execute(EnterDungeon(dungeon_id="crypt"))
        session.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=40))
        hall = Battlefield(width=8, height=1)
        session.execute(SetBattlefield(battlefield=hall, party_anchor=(0, 0), monster_anchor=(7, 0)))
        session.execute(EngageBattle())
        session.execute(DeclareTacticalRound())

        preview = preview_tactical_turn(session, "character-0001")
        print([(move.square, move.cost) for move in preview.moves])
        # [((1, 0), 2), ((2, 0), 4), ((3, 0), 6), ((4, 0), 8), ((5, 0), 10), ((6, 0), 12)]
        print([move.square for move in preview.moves if move.ends_move])
        # [(6, 0)]
        print(preview.path((3, 0)))
        # ((0, 0), (1, 0), (2, 0), (3, 0))
        ```
    """
    from osrlib.crawl._tactical_preview import _preview_turn

    return _preview_turn(session, character_id)


def preview_tactical_area(session, action) -> TacticalAreaPreview:
    """Preview where a member's area would fall and whom it would take, for an aim the player points at.

    Call it as the player moves the cursor over the field for an action whose
    [`TacticalMagicOption.aim`][osrlib.crawl.tactical.TacticalMagicOption.aim] is set, to draw the area and mark the
    creatures it would take before the player sends it. The answer comes from the checks and the placement the action
    itself uses, so its `rejections` are the ones `execute` would give the action now, and with none, its `affected`
    are the creatures the party sees that the action's targeting would take, with the ruleset's `aoe_friendly_fire`
    applied. A magic action that names creatures instead of placing an area gets no squares, and its `affected` are
    the named creatures the party sees. An accepted action that isn't magic, such as an attack, and the use of an item
    the party hasn't identified, get no squares and no creatures.

    The preview is the players'. Its squares are only those the party has seen, and its creatures only those it
    sees, so an area over unseen ground, or one that would take only creatures the party can't see, shows nothing
    there. The call reads the session and changes nothing. It takes no random number.

    Args:
        session (osrlib.crawl.session.GameSession): A session in `tactical` mode.
        action (osrlib.crawl.commands.TacticalAction): The member's action, with its `aim`, and its `toward` for a
            line.

    Returns:
        A [`TacticalAreaPreview`][osrlib.crawl.tactical.TacticalAreaPreview].

    Raises:
        ValueError: If no tactical battle is running, or `action` isn't a
            [`TacticalAction`][osrlib.crawl.commands.TacticalAction].

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.spells import MemorizedSpell
        from osrlib.core.tactical import Battlefield
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import (
            DeclareTacticalRound,
            EngageBattle,
            EnterDungeon,
            SetBattlefield,
            SpawnMonsters,
            TacticalAction,
            TacticalDeclaration,
        )
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession
        from osrlib.crawl.tactical import preview_tactical_area

        rules = Ruleset(combat_mode="tactical")
        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        mage = create_character(
            name="Ysolde",
            class_id="magic_user",
            alignment=Alignment.LAWFUL,
            ruleset=rules,
            stream=stream,
            starting_spell_ids=["sleep"],
        ).character
        # The example gives her a fire ball to cast, whatever her level.
        mage.memorized_spells = [MemorizedSpell(spell_id="fire_ball")]
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), light="daylight")
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[mage]), adventure, seed=2, ruleset=rules)
        session.execute(EnterDungeon(dungeon_id="crypt"))
        session.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=40))
        hall = Battlefield(width=16, height=3)
        session.execute(SetBattlefield(battlefield=hall, party_anchor=(0, 1), monster_anchor=(10, 1)))
        session.execute(EngageBattle())
        casting = TacticalDeclaration(character_id=mage.id, spell_id="fire_ball")
        session.execute(DeclareTacticalRound(declarations=(casting,)))

        spell = {"spell_id": "fire_ball", "spell_mode": "damage"}
        blast = TacticalAction(character_id=mage.id, action="cast", aim=(10, 1), **spell)
        area = preview_tactical_area(session, blast)
        print(area.rejections, len(area.squares), area.affected)
        # () 23 ('monster-0001',)
        ```
    """
    from osrlib.crawl._tactical_preview import _preview_area

    return _preview_area(session, action)


def preview_tactical_declaration(session) -> TacticalDeclarationPreview:
    """Preview what each member may declare before a round of a tactical battle opens.

    Call it between rounds to build the [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound] the
    player sends: the withdrawals and retreats each member may declare, the weapons each may name, with the slow ones
    marked, the memorized spells each may declare to cast, in each form they can cast, and the scrolls each may
    declare to read. Each answer is the check `DeclareTacticalRound` makes of a declaration with that member alone, so a
    declaration made of the options is accepted.

    The call reads the session and changes nothing.

    Args:
        session (osrlib.crawl.session.GameSession): A session in `tactical` mode.

    Returns:
        A [`TacticalDeclarationPreview`][osrlib.crawl.tactical.TacticalDeclarationPreview].

    Raises:
        ValueError: If no tactical battle is running.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.tactical import Battlefield
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import (
            DeclareTacticalRound,
            EngageBattle,
            EnterDungeon,
            SetBattlefield,
            SpawnMonsters,
            TacticalDeclaration,
        )
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession
        from osrlib.crawl.tactical import preview_tactical_declaration

        rules = Ruleset(combat_mode="tactical")
        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        hero = create_character(
            name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=stream
        ).character
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), light="daylight")
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hero]), adventure, seed=2, ruleset=rules)
        session.execute(EnterDungeon(dungeon_id="crypt"))
        # The goblin stands next to the fighter, so the fighter may fall back.
        session.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=10))
        hall = Battlefield(width=8, height=1)
        session.execute(SetBattlefield(battlefield=hall, party_anchor=(2, 0), monster_anchor=(3, 0)))
        session.execute(EngageBattle())

        option = preview_tactical_declaration(session).members[0]
        print(option.moves)
        # ('fighting_withdrawal', 'retreat')
        withdrawal = TacticalDeclaration(character_id=option.character_id, move=option.moves[0])
        print(session.execute(DeclareTacticalRound(declarations=(withdrawal,))).accepted)
        # True
        ```
    """
    from osrlib.crawl._tactical_preview import _preview_declaration

    return _preview_declaration(session)

"""Battlefield derivation, serialized grid state, and player previews for tactical combat.

When [`Ruleset.combat_mode`][osrlib.core.ruleset.Ruleset.combat_mode] is `"tactical"`, fights run on a
[`Battlefield`][osrlib.core.tactical.Battlefield] of 5-foot squares in the style of SSI's Gold Box games, rather than an
abstract battle without a map ([`osrlib.crawl.battle`][osrlib.crawl.battle]). A dungeon fight starts on one. A fight on
a wilderness hex moves to one when the sides are within 120 feet. Pure grid geometry lives in
[`osrlib.core.tactical`][osrlib.core.tactical]. Every function in this module is pure and deterministic: none mutates
its inputs, advances the game clock, or draws random numbers.

Exports fall into three groups, in lifecycle order:

1. **Battlefield derivation and placement** ([`GameSession`][osrlib.crawl.session.GameSession] derives and populates
   dungeon maps automatically; call these functions directly in map tools, tests, or custom placement):
   - [`door_edges`][osrlib.crawl.tactical.door_edges]: read open doors and discovered secret doors from
     [`DungeonState`][osrlib.crawl.dungeon.DungeonState].
   - [`derive_field`][osrlib.crawl.tactical.derive_field]: flood from the party's cell (extending corridors by
     [`CORRIDOR_MARGIN_FEET`][osrlib.crawl.tactical.CORRIDOR_MARGIN_FEET]) to build a
     [`DerivedField`][osrlib.crawl.tactical.DerivedField] with [`FieldExit`][osrlib.crawl.tactical.FieldExit] and
     [`FieldDoor`][osrlib.crawl.tactical.FieldDoor] records.
   - [`choose_anchors`][osrlib.crawl.tactical.choose_anchors]: pick starting anchor squares for both sides at the
     encounter distance.
   - [`place_combatants`][osrlib.crawl.tactical.place_combatants]: assign each member and monster a square and facing on
     any `Battlefield`, returning a [`Placement`][osrlib.crawl.tactical.Placement] of
     [`PlacedCombatant`][osrlib.crawl.tactical.PlacedCombatant] entries.
   - [`open_field`][osrlib.crawl.tactical.open_field]: build the empty battlefield for a fight on a wilderness hex,
     with room for groups up to [`OPEN_FIELD_FEET`][osrlib.crawl.tactical.OPEN_FIELD_FEET] away.
   - [`open_field_square`][osrlib.crawl.tactical.open_field_square] and
     [`place_on_open_field`][osrlib.crawl.tactical.place_on_open_field]: map each group's distance to a square and
     place the living combatants.
2. **Serialized battle and round state** (stored on [`BattleState.grid`][osrlib.crawl.battle.BattleState.grid] and
   [`EncounterState.supplied_field`][osrlib.crawl.encounter.EncounterState.supplied_field]; inspect directly on the
   server, or read [`TacticalView`][osrlib.crawl.views.TacticalView] for player-filtered state; mutate only via
   commands):
   - [`TacticalBattle`][osrlib.crawl.tactical.TacticalBattle], [`TacticalRound`][osrlib.crawl.tactical.TacticalRound],
     [`CombatantSquare`][osrlib.crawl.tactical.CombatantSquare], [`LeftField`][osrlib.crawl.tactical.LeftField],
     [`SuppliedField`][osrlib.crawl.tactical.SuppliedField], [`Disengagement`][osrlib.crawl.tactical.Disengagement],
     and [`NpcCast`][osrlib.crawl.tactical.NpcCast].
3. **Player-safe previews** (query in place to drive a front-end turn loop without leaking hidden state):
   - [`preview_tactical_declaration`][osrlib.crawl.tactical.preview_tactical_declaration]: return a
     [`TacticalDeclarationPreview`][osrlib.crawl.tactical.TacticalDeclarationPreview]
     ([`TacticalDeclarationOption`][osrlib.crawl.tactical.TacticalDeclarationOption] and
     [`TacticalSpellChoice`][osrlib.crawl.tactical.TacticalSpellChoice]) between rounds.
   - [`preview_tactical_turn`][osrlib.crawl.tactical.preview_tactical_turn]: return a
     [`TacticalTurnPreview`][osrlib.crawl.tactical.TacticalTurnPreview]
     ([`TacticalMoveOption`][osrlib.crawl.tactical.TacticalMoveOption],
     [`TacticalExitOption`][osrlib.crawl.tactical.TacticalExitOption],
     [`TacticalAttackOption`][osrlib.crawl.tactical.TacticalAttackOption],
     [`TacticalBodyAttackOption`][osrlib.crawl.tactical.TacticalBodyAttackOption],
     [`TacticalDoorOption`][osrlib.crawl.tactical.TacticalDoorOption],
     [`TacticalMagicOption`][osrlib.crawl.tactical.TacticalMagicOption], and
     [`TacticalAimRule`][osrlib.crawl.tactical.TacticalAimRule]) for an acting party member.
   - [`preview_tactical_area`][osrlib.crawl.tactical.preview_tactical_area]: return a
     [`TacticalAreaPreview`][osrlib.crawl.tactical.TacticalAreaPreview] of covered squares and affected targets.

Derived battlefields use level-global square coordinates (`2x2` squares per 10-foot cell): cell `(x, y)` spans
`(2 * x, 2 * y)` through `(2 * x + 1, 2 * y + 1)`, so square `(sx, sy)` belongs to cell `(sx // 2, sy // 2)` and
overlays directly onto the dungeon map without an offset or revealing unseen bounds. Every function validates its inputs
first, raises `ValueError` on invalid arguments, and returns ordered tuples rather than sets.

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
import itertools
import re
from collections.abc import Collection, Iterable, Mapping
from functools import cache
from typing import Annotated, Any, Literal, Self

from pydantic import ConfigDict, Field, model_validator

import osrlib.crawl
from osrlib.core import tactical as _kernel
from osrlib.core.events import Visibility
from osrlib.core.frozen import _Model
from osrlib.core.tactical import Battlefield, Facing, Square
from osrlib.core.validation import Rejection
from osrlib.crawl.commands import TacticalAction, TacticalDeclaration
from osrlib.crawl.dungeon import Direction, DungeonState, EdgeKind, LevelSpec, Position, edge_key, edge_ref, step

__all__ = [
    "CORRIDOR_MARGIN_FEET",
    "OPEN_FIELD_FEET",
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
    "open_field",
    "open_field_square",
    "place_combatants",
    "place_on_open_field",
    "preview_tactical_area",
    "preview_tactical_declaration",
    "preview_tactical_turn",
]

CORRIDOR_MARGIN_FEET = 30
"""Extra distance in feet beyond `distance_feet` that [`derive_field`][osrlib.crawl.tactical.derive_field] floods along
corridors.

Reserves space behind the monster anchor for full groups and behind the party anchor for rear ranks."""

OPEN_FIELD_FEET = 120
"""The distance in feet at which a battle on a wilderness hex moves to the grid. It's also the longest gap that
[`open_field_square`][osrlib.crawl.tactical.open_field_square] places on the field."""

_OPEN_SPAN = OPEN_FIELD_FEET // _kernel.SQUARE_FEET
"""How many squares east of the party's anchor the farthest group forms up."""
_OPEN_PARTY_ANCHOR = (CORRIDOR_MARGIN_FEET // _kernel.SQUARE_FEET, _OPEN_SPAN // 2)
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
    """Cell-boundary exit on a derived battlefield where the flood stopped at open floor or an open door.

    Returned in [`DerivedField.exits`][osrlib.crawl.tactical.DerivedField.exits] on a
    [`DerivedField`][osrlib.crawl.tactical.DerivedField]. Crossing either of `square_edges` via
    [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] removes a combatant from the battle, and party flight moves
    into the dungeon cell in `direction` from `cell`. Frozen.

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

        Closing an open doorway exit via [`DerivedField.close_door`][osrlib.crawl.tactical.DerivedField.close_door]
        converts it into a door exit:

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
    """In-field dungeon cell `(x, y)` adjacent to the exit."""
    direction: Direction
    """Cardinal direction from `cell` across the exit onto the neighboring dungeon cell."""
    square_edges: tuple[str, str]
    """Pair of 5-foot square edge keys from [`edge_key`][osrlib.core.tactical.edge_key] in canonical battlefield order,
    included in `battlefield.exits`."""
    door_ref: str | None = None
    """Canonical [`edge_ref`][osrlib.crawl.dungeon.edge_ref] when the exit crosses an open door, or `None` across open
    floor. Passing `door_ref` to [`DerivedField.close_door`][osrlib.crawl.tactical.DerivedField.close_door] removes
    `square_edges` from `battlefield.exits` and moves the door to `door_exits`."""


class FieldDoor(_Model):
    """Door record on a [`DerivedField`][osrlib.crawl.tactical.DerivedField] linking dungeon door state to square edges.

    Pass `edge_ref` to [`DerivedField.open_door`][osrlib.crawl.tactical.DerivedField.open_door] or
    [`DerivedField.close_door`][osrlib.crawl.tactical.DerivedField.close_door] to produce an updated `DerivedField`,
    [`DerivedField.door_on`][osrlib.crawl.tactical.DerivedField.door_on] to look up a door from an adjacent square, and
    [`DerivedField.door_squares`][osrlib.crawl.tactical.DerivedField.door_squares] to list squares touching it:

    - **Interior doors** (`closed_doors` and `open_doors`, with flooded cells on both sides): block movement and sight
      via `battlefield.walls` while closed, and clear both wall edges when opened.
    - **Boundary door exits** (`door_exits`, with flooded floor on one side only): remain walls while closed, and
      convert into a [`FieldExit`][osrlib.crawl.tactical.FieldExit] in `exits` (adding `square_edges` to
      `battlefield.exits`) when opened.

    Frozen.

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
    """Canonical [`edge_ref`][osrlib.crawl.dungeon.edge_ref] key into
    [`DungeonState.doors`][osrlib.crawl.dungeon.DungeonState.doors]."""
    cell: Position
    """Reference cell `(x, y)` on the field: the in-field cell for a `door_exits` entry, or the cell whose `north` or
    `west` edge has an interior door."""
    direction: Direction
    """Side of `cell` holding the door: outward off the field for `door_exits`, or `NORTH` / `WEST` for interior
    doors."""
    square_edges: tuple[str, str]
    """Pair of 5-foot square edge keys from [`edge_key`][osrlib.core.tactical.edge_key] in canonical battlefield
    order."""


class DerivedField(_Model):
    """Map-derived [`Battlefield`][osrlib.core.tactical.Battlefield] paired with dungeon-cell exit and door metadata.

    Returned by [`derive_field`][osrlib.crawl.tactical.derive_field] and stored on
    [`TacticalBattle.field`][osrlib.crawl.tactical.TacticalBattle.field] during dungeon tactical battles. Each 10-foot
    level cell `(x, y)` maps to the `2x2` square block `(2 * x, 2 * y)` through `(2 * x + 1, 2 * y + 1)`, with unreached
    cells inside the bounding box represented as four `blocked` squares. Convert between coordinate spaces with
    [`cell_of`][osrlib.crawl.tactical.DerivedField.cell_of] and
    [`squares_of`][osrlib.crawl.tactical.DerivedField.squares_of]. Frozen and JSON-serializable.

    Raises:
        pydantic.ValidationError: If any consistency invariant between `battlefield` and the cell/door records fails:

            - `battlefield.width`, `height`, and `origin` coordinates must be even (whole `2x2` cells).
            - All four squares of each cell must be uniformly blocked or uniformly open.
            - Every exit and door record must sit on an open cell with matching canonical `square_edges` and valid
              `edge_ref` / `door_ref` for `dungeon_id` and `level_number`.
            - Cells beyond `exits` and `door_exits` must be blocked or out of bounds, while cells beyond `closed_doors`
              and `open_doors` must be open (`NORTH` or `WEST` side).
            - `battlefield.exits`, `battlefield.walls`, and the exit/door records must agree with no duplicate edges.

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
    """Tactical grid numbered in level coordinates (`width`, `height`, and `origin` components are all even)."""
    dungeon_id: str = Field(min_length=1)
    """Dungeon identifier used in door [`edge_ref`][osrlib.crawl.dungeon.edge_ref] strings."""
    level_number: int = Field(ge=1)
    """1-based dungeon level number from which the field was derived."""
    exits: tuple[FieldExit, ...] = ()
    """Open-floor and open-door [`FieldExit`][osrlib.crawl.tactical.FieldExit] ways off the field, sorted by cell `(y,
    x)` then direction (`NORTH`, `EAST`, `SOUTH`, `WEST`), matching `battlefield.exits`."""
    door_exits: tuple[FieldDoor, ...] = ()
    """Closed [`FieldDoor`][osrlib.crawl.tactical.FieldDoor] records on the outer boundary of the flooded area, in the
    same order as `exits` (walls until opened via [`open_door`][osrlib.crawl.tactical.DerivedField.open_door])."""
    closed_doors: tuple[FieldDoor, ...] = ()
    """Closed interior `FieldDoor` records with flooded cells on both sides, in the same order as `exits`."""
    open_doors: tuple[FieldDoor, ...] = ()
    """Open interior `FieldDoor` records with flooded cells on both sides, in the same order as `exits`."""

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
        """Return the 10-foot dungeon cell `(x // 2, y // 2)` containing `square`.

        Args:
            square: In-bounds battlefield square `(x, y)`, blocked or open.

        Returns:
            Dungeon level cell `(cx, cy)`.

        Raises:
            ValueError: If `square` is not a pair of integers or lies outside `battlefield`.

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
        """Return the four 5-foot squares `(2x, 2y)..(2x + 1, 2y + 1)` belonging to dungeon `cell`.

        Args:
            cell: Level cell `(x, y)` within the derived field's bounding rectangle (flooded or blocked).

        Returns:
            Northwest, northeast, southwest, and southeast squares sorted by `(y, x)`.

        Raises:
            ValueError: If `cell` is not a pair of integers or lies outside the derived field's rectangle.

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
        """Return the canonical door [`edge_ref`][osrlib.crawl.dungeon.edge_ref] on `side` of `square`, or `None`.

        Pass a returned reference to [`open_door`][osrlib.crawl.tactical.DerivedField.open_door],
        [`close_door`][osrlib.crawl.tactical.DerivedField.close_door], or
        [`door_is_open`][osrlib.crawl.tactical.DerivedField.door_is_open].

        Args:
            square: In-bounds battlefield square `(x, y)`.
            side: Cardinal side (`Facing.NORTH`, `EAST`, `SOUTH`, `WEST`, or lowercase string).

        Returns:
            Door `edge_ref` across all open, closed, and boundary door records, or `None` for open floor, plain walls,
            non-door exits, and undiscovered secret doors.

        Raises:
            ValueError: If `square` is out of bounds or not a pair of integers, or `side` is not a cardinal direction.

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
        """Return whether `door_ref` is currently open on the derived field.

        Args:
            door_ref: Door [`edge_ref`][osrlib.crawl.dungeon.edge_ref] (such as from
                [`door_on`][osrlib.crawl.tactical.DerivedField.door_on]).

        Returns:
            `True` for entries in `open_doors` or door-backed `exits`, `False` for `closed_doors` or `door_exits`.

        Raises:
            ValueError: If `door_ref` does not match a door on `self`.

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
        """Return unblocked in-bounds squares touching `door_ref` (`2` for boundary doors, `4` for interior doors).

        Args:
            door_ref: Door [`edge_ref`][osrlib.crawl.dungeon.edge_ref].

        Returns:
            Adjacent unblocked squares sorted by `(y, x)`.

        Raises:
            ValueError: If `door_ref` does not match a door on `self`.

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
        """Return a copy of the derived field with `door_ref` opened.

        - **Interior door (`closed_doors`)**: removes both square edges from `battlefield.walls` and moves the record to
          `open_doors`.
        - **Boundary door (`door_exits`)**: adds both square edges to `battlefield.exits` and converts the record into a
          [`FieldExit`][osrlib.crawl.tactical.FieldExit] in `exits` with `door_ref` set (without flooding additional
          dungeon cells).

        Reversible via [`close_door`][osrlib.crawl.tactical.DerivedField.close_door].

        Args:
            door_ref: Door [`edge_ref`][osrlib.crawl.dungeon.edge_ref] in `closed_doors` or `door_exits`.

        Returns:
            Updated `DerivedField` copy; `self` is unchanged.

        Raises:
            ValueError: If `door_ref` is not on `self` or is already open.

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
        """Return a copy of the derived field with `door_ref` closed.

        - **Interior door (`open_doors`)**: restores both square edges to `battlefield.walls` and moves the record to
          `closed_doors`.
        - **Boundary doorway exit (`exits`)**: removes both square edges from `battlefield.exits` and converts the
          record back into a [`FieldDoor`][osrlib.crawl.tactical.FieldDoor] in `door_exits`.

        Reversible via [`open_door`][osrlib.crawl.tactical.DerivedField.open_door].

        Args:
            door_ref: Door [`edge_ref`][osrlib.crawl.dungeon.edge_ref] in `open_doors` or `exits`.

        Returns:
            Updated `DerivedField` copy; `self` is unchanged.

        Raises:
            ValueError: If `door_ref` is not on `self` or is already closed.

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
    """Initial grid position and orientation for one combatant in a [`Placement`][osrlib.crawl.tactical.Placement].

    Returned in [`Placement.placed`][osrlib.crawl.tactical.Placement.placed] by
    [`place_combatants`][osrlib.crawl.tactical.place_combatants] and
    [`place_on_open_field`][osrlib.crawl.tactical.place_on_open_field]. Frozen.

    Raises:
        pydantic.ValidationError: If `id` or `group_id` is empty, or `square` has a negative coordinate.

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
    """Member or monster identifier supplied for placement."""
    group_id: str | None = Field(default=None, min_length=1)
    """Encounter group identifier for a monster, or `None` for a party member."""
    square: Square
    """Starting square `(x, y)` on the battlefield (non-negative coordinates)."""
    facing: Facing
    """Initial orientation, pointing toward the opposing side's anchor."""

    @model_validator(mode="after")
    def _square_on_a_map(self) -> Self:
        if self.square[0] < 0 or self.square[1] < 0:
            raise ValueError(f"the square {self.square} has a negative coordinate")
        return self


class Placement(_Model):
    """Starting positions and overflow queue for a tactical battle.

    Returned by [`place_combatants`][osrlib.crawl.tactical.place_combatants] and
    [`place_on_open_field`][osrlib.crawl.tactical.place_on_open_field]. Frozen.

    Raises:
        pydantic.ValidationError: If `unplaced` contains an empty ID, any ID appears more than once across `placed` and
            `unplaced`, or two entries in `placed` share a square.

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
    """Combatants assigned a starting square: party members in rank order followed by monsters in placement order, with
    distinct squares."""
    unplaced: tuple[Annotated[str, Field(min_length=1)], ...] = ()
    """Combatant IDs that did not fit on their side's ground (party members first, then monsters), even if squares
    elsewhere remain free. Session play queues them in
    [`TacticalBattle.waiting`][osrlib.crawl.tactical.TacticalBattle.waiting]."""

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
    """Return `(open_doors, known_secret_doors)` level edge keys from `state` and `level`.

    Unpack the returned pair into [`derive_field`][osrlib.crawl.tactical.derive_field] as `open_doors` and
    `known_secret_doors` (`GameSession` calls both automatically when opening a dungeon tactical battle). Checks
    [`DoorState.open`][osrlib.crawl.dungeon.DoorState.open] (falling back to
    [`DoorSpec.starts_open`][osrlib.crawl.dungeon.DoorSpec.starts_open] for untouched doors) and
    `DoorState.discovered` for secret doors.

    Args:
        state: Live [`DungeonState`][osrlib.crawl.dungeon.DungeonState] (such as `session.dungeon_state`); read without
            mutation.
        dungeon_id: Non-empty identifier of the dungeon containing `level`.
        level: Dungeon level specification to scan.

    Returns:
        `(open_doors, known_secret_doors)` tuples of level [`edge_key`][osrlib.crawl.dungeon.edge_key] strings, each
        sorted by `(y, x)` with `"north"` before `"west"` (doors on the outer level boundary are omitted).

    Raises:
        ValueError: If `state` is not a `DungeonState`, `dungeon_id` is empty or not a `str`, or `level` is not a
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
    """Derive a [`DerivedField`][osrlib.crawl.tactical.DerivedField] around `party_cell` from a dungeon `level`.

    `GameSession` calls this automatically when a dungeon tactical battle opens without a custom
    [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield]; call it directly to inspect or preview derived maps, then
    pass the result to [`choose_anchors`][osrlib.crawl.tactical.choose_anchors].

    Floods outward from `party_cell` across open edges and `open_doors` (never crossing walls, closed doors, or passage
    transitions) within a 64-by-64-cell window centered near `party_cell` so the resulting grid fits
    [`MAX_BATTLEFIELD_SIDE`][osrlib.core.tactical.MAX_BATTLEFIELD_SIDE]:

    - Entering any cell of a keyed [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec] includes every cell reachable inside that
      area within the window.
    - Outside keyed rooms, corridor cells extend up to `distance_feet + CORRIDOR_MARGIN_FEET` (`+30` feet) in 10-foot
      steps.
    - Unreached cells inside the bounding box become four `blocked` squares; interior walls and closed doors become
      two square walls; open flood boundaries become [`FieldExit`][osrlib.crawl.tactical.FieldExit] entries; closed
      boundary doors become `door_exits`; undiscovered secret doors remain plain walls; and stairs, trapdoors, and
      chutes remain open floor.

    Args:
        level: Dungeon level containing `party_cell`.
        dungeon_id: Non-empty dungeon identifier used in door `edge_ref` strings.
        party_cell: In-bounds cell `(x, y)` where the party stands.
        distance_feet: Non-negative encounter distance in feet to cover along corridors.
        open_doors: Level [`edge_key`][osrlib.crawl.dungeon.edge_key] strings for currently open doors (from
            [`door_edges`][osrlib.crawl.tactical.door_edges]; non-door keys are ignored).
        known_secret_doors: Level `edge_key` strings for discovered secret doors (from `door_edges`).

    Returns:
        `DerivedField` containing the level-numbered `Battlefield` and exit/door records.

    Raises:
        ValueError: If `level` is not a `LevelSpec`, `dungeon_id` is empty or not a `str`, `party_cell` is out of
            bounds, `distance_feet` is negative or not an `int`, or `open_doors` / `known_secret_doors` contains a
            malformed level edge key (such as anything outside `"x,y:north"` or `"x,y:west"`).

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
    """Select `(party_anchor, monster_anchor)` squares on a [`DerivedField`][osrlib.crawl.tactical.DerivedField].

    Pass the returned anchor pair to [`place_combatants`][osrlib.crawl.tactical.place_combatants]. Places `party_anchor`
    on the front-left square of `party_cell` relative to `facing` (northwest facing north, northeast facing east,
    southeast facing south, southwest facing west). Selects `monster_anchor` outside `party_cell` with unobstructed
    [`has_line_of_sight`][osrlib.core.tactical.has_line_of_sight] from `party_anchor` and closest
    [`distance_feet`][osrlib.core.tactical.distance_feet] to `distance_feet` (preferring squares in `area_cells` when
    any qualify, breaking ties by smallest angular deviation from `facing`, then `(y, x)`, and falling back to another
    square inside `party_cell` in a closed single-cell space).

    Args:
        field: Derived battlefield from [`derive_field`][osrlib.crawl.tactical.derive_field].
        party_cell: Flooded cell `(x, y)` occupied by the party.
        facing: Party exploration facing (`Direction` or its lowercase string value).
        distance_feet: Non-negative target encounter distance in feet.
        area_cells: Cells of the keyed encounter's [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec], or `None` for wandering
            or spawned encounters (cells outside `field` are ignored).

    Returns:
        `(party_anchor, monster_anchor)` as distinct unblocked squares on `field.battlefield`.

    Raises:
        ValueError: If `field` is not a `DerivedField`, `party_cell` is not an unblocked cell of `field`, `facing` is
            not a valid `Direction`, `distance_feet` is negative or not an `int`, or `area_cells` is not a collection of
            coordinate pairs.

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
    """Assign party members and monster groups to starting squares and facings on `battlefield`.

    Works on both map-derived battlefields (with anchors from [`choose_anchors`][osrlib.crawl.tactical.choose_anchors])
    and custom battlefields from [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield]. Splits reachable ground by
    walking cost ([`reachable`][osrlib.core.tactical.reachable]): the party claims squares at most as costly from
    `party_anchor` as from `monster_anchor`, and monsters claim squares strictly closer to `monster_anchor`, keeping
    each side contiguous behind its own walls:

    1. **Party ranks**: forms rows at and behind `party_anchor` relative to `monster_anchor`, up to `columns` wide per
       rank outward from the anchor file, then widens ranks with remaining unobstructed squares, then fills remaining
       party-side squares around corners by walking cost.
    2. **Monster groups**: fills monster-side ground group by group in walking-cost order around `monster_anchor`
       (clockwise from `party_anchor`, then `(y, x)`), restricted to `monster_squares` when supplied.

    Every placed combatant faces the opposing anchor, and overflow combatants are returned in
    [`Placement.unplaced`][osrlib.crawl.tactical.Placement.unplaced].

    Args:
        battlefield: Derived or custom tactical map.
        party_anchor: Unblocked in-bounds anchor square for the party.
        monster_anchor: Unblocked in-bounds anchor square for monsters, distinct from `party_anchor`.
        member_ids: Party member IDs in marching order.
        groups: `(group_id, monster_ids)` pairs in encounter order.
        columns: Maximum party rank width (pass [`Party.columns`][osrlib.crawl.party.Party.columns]), or `None` to fill
            full row width.
        monster_squares: Allowed squares for monsters (such as keyed room squares from
            [`DerivedField.squares_of`][osrlib.crawl.tactical.DerivedField.squares_of]), or `None` for any monster-side
            square.

    Returns:
        [`Placement`][osrlib.crawl.tactical.Placement] listing placed combatants and overflow IDs.

    Raises:
        ValueError: If `battlefield` is not a `Battlefield`, either anchor is out of bounds or blocked,
            `party_anchor == monster_anchor`, any combatant or group ID is empty or duplicated, `groups` is not a
            collection of 2-tuples, `columns` is `< 1` or not an `int` or `None`, or `monster_squares` is not `None` or
            a collection of coordinate pairs.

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
    _check_columns(columns)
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
        _id(group_id, group_ids, "group")
        monster_groups.append((group_id, tuple(_id(value, seen) for value in _iterable(monster_ids, "monster ids"))))

    party_costs = dict(_kernel.reachable(battlefield, party_anchor))
    monster_costs = dict(_kernel.reachable(battlefield, monster_anchor))
    party_squares = _ranks(party_anchor, monster_anchor, party_costs, monster_costs, columns)
    monster_squares_in_order = _spiral(monster_anchor, party_anchor, monster_costs, party_costs, allowed)

    party = [
        PlacedCombatant(id=member, square=square, facing=_kernel.facing_toward(square, monster_anchor))
        for member, square in zip(members, party_squares, strict=False)
    ]
    monsters, overflow = _place_monsters(monster_groups, monster_squares_in_order, party_anchor)
    return Placement(placed=(*party, *monsters), unplaced=(*members[len(party_squares) :], *overflow))


def open_field() -> SuppliedField:
    """Build a 37 by 25 battlefield with an exit on every boundary edge.

    The anchors lie on the middle row. The party's has
    [`CORRIDOR_MARGIN_FEET`][osrlib.crawl.tactical.CORRIDOR_MARGIN_FEET] of ground behind it. The monsters' is on the
    east edge, where groups that arrive after the grid opens come on, as far from the party as the field allows. Groups
    that are there when it opens form up at their own distances instead. Pass the result to
    [`place_on_open_field`][osrlib.crawl.tactical.place_on_open_field].

    Returns:
        A [`SuppliedField`][osrlib.crawl.tactical.SuppliedField] with no walls or blocked squares.

    Examples:
        ```python
        from osrlib.crawl.tactical import open_field

        field = open_field()
        print(field.party_anchor, field.monster_anchor, len(field.battlefield.exits))
        # (6, 12) (36, 12) 124
        ```
    """
    return _build_open_field()


@cache
def _build_open_field() -> SuppliedField:
    """Build the frozen field once, including the boundary edges checked during placement."""
    x, y = _OPEN_PARTY_ANCHOR
    width, height = 2 * x + _OPEN_SPAN + 1, 2 * y + 1
    exits = (
        *(_kernel.edge_key((col, 0), Facing.NORTH) for col in range(width)),
        *(_kernel.edge_key((col, height - 1), Facing.SOUTH) for col in range(width)),
        *(_kernel.edge_key((0, row), Facing.WEST) for row in range(height)),
        *(_kernel.edge_key((width - 1, row), Facing.EAST) for row in range(height)),
    )
    return SuppliedField(
        battlefield=Battlefield(width=width, height=height, exits=exits),
        party_anchor=_OPEN_PARTY_ANCHOR,
        monster_anchor=(width - 1, y),
    )


def open_field_square(gap_feet: int) -> Square:
    """Find the square a group forms around on the [`open_field`][osrlib.crawl.tactical.open_field].

    Args:
        gap_feet: Distance from the nearest living member, in feet.

    Returns:
        The square east of the party's anchor at that distance, rounded up to at least one 5-foot square.

    Raises:
        ValueError: Unless the gap is an integer from 0 to [`OPEN_FIELD_FEET`][osrlib.crawl.tactical.OPEN_FIELD_FEET].

    Examples:
        ```python
        from osrlib.crawl.tactical import open_field_square

        print(open_field_square(0), open_field_square(11))
        # (7, 12) (9, 12)
        ```
    """
    if type(gap_feet) is not int or not 0 <= gap_feet <= OPEN_FIELD_FEET:
        raise ValueError(f"gap_feet has to be a whole number from 0 to {OPEN_FIELD_FEET}, got {gap_feet!r}")
    x, y = _OPEN_PARTY_ANCHOR
    offset = (gap_feet + _kernel.SQUARE_FEET - 1) // _kernel.SQUARE_FEET
    return (x + max(1, offset), y)


def place_on_open_field(
    field: SuppliedField,
    member_ids: Iterable[str],
    groups: Iterable[tuple[str, int, Iterable[str]]],
    *,
    columns: int | None = None,
) -> Placement:
    """Form the party in east-facing ranks and place each monster group at its own distance.

    Ranks extend west as in [`place_combatants`][osrlib.crawl.tactical.place_combatants]. Groups form up in order of
    increasing gap, with encounter order breaking ties. Each group takes only free squares strictly nearer its own
    [`open_field_square`][osrlib.crawl.tactical.open_field_square] than the party's anchor, nearest first. Ties in
    walking cost go clockwise from west, then by `(y, x)`. Monsters face the party's anchor.

    Args:
        field: The field returned by [`open_field`][osrlib.crawl.tactical.open_field].
        member_ids: Living members in the order to fill ranks, front first.
        groups: `(group_id, gap_feet, living_monster_ids)` triples in encounter order.
        columns: Party rank width, or `None` to use the full width.

    Returns:
        A [`Placement`][osrlib.crawl.tactical.Placement] with overflow IDs in
        [`unplaced`][osrlib.crawl.tactical.Placement.unplaced].

    Raises:
        ValueError: If the field differs from the open field, the collections or triples are malformed, an ID is
            empty or duplicated, a gap isn't a whole number from 0 to 120, or a supplied width isn't a positive integer.

    Examples:
        ```python
        from osrlib.crawl.tactical import open_field, place_on_open_field

        groups = (("wolves", 60, ("wolf",)), ("orcs", 5, ("orc",)))
        result = place_on_open_field(open_field(), ("fighter",), groups)
        print([(entry.id, entry.square) for entry in result.placed])
        # [('fighter', (6, 12)), ('orc', (7, 12)), ('wolf', (18, 12))]
        ```
    """
    if field != open_field():
        raise ValueError("field has to be the field returned by open_field()")
    _check_columns(columns)
    seen: set[str] = set()
    members = tuple(_id(value, seen) for value in _iterable(member_ids, "member_ids"))
    group_ids: set[str] = set()
    ordered: list[tuple[int, Square, str, tuple[str, ...]]] = []
    for group in _iterable(groups, "groups"):
        if not isinstance(group, tuple | list) or len(group) != 3:
            raise ValueError(f"each group has to give a group id, gap in feet and monster ids, got {group!r}")
        group_id, gap, monster_ids = group
        _id(group_id, group_ids, "group")
        anchor = open_field_square(gap)
        monsters = tuple(_id(value, seen) for value in _iterable(monster_ids, "monster ids"))
        if monsters:
            ordered.append((gap, anchor, group_id, monsters))
    ordered.sort(key=lambda entry: entry[0])

    # On open ground the unobstructed distance is the walking cost.
    battlefield = field.battlefield
    party = field.party_anchor
    party_costs = {
        (x, y): _kernel.distance_points(party, (x, y))
        for y in range(battlefield.height)
        for x in range(battlefield.width)
    }
    ranks = _ranks(party, field.monster_anchor, party_costs, enemy_costs={}, columns=columns)
    placed = [
        PlacedCombatant(id=member, square=square, facing=Facing.EAST)
        for member, square in zip(members, ranks, strict=False)
    ]
    unplaced = list(members[len(ranks) :])
    # Consecutive gaps can round to the same square. Share one spiral until the anchor changes.
    for anchor, at_anchor in itertools.groupby(ordered, key=lambda entry: entry[1]):
        occupied = {entry.square for entry in placed}
        free = {square: _kernel.distance_points(anchor, square) for square in party_costs if square not in occupied}
        squares = _spiral(anchor, party, free, party_costs, allowed=None)
        here = ((group_id, ids) for _, _, group_id, ids in at_anchor)
        arrivals, overflow = _place_monsters(here, squares, party)
        placed.extend(arrivals)
        unplaced.extend(overflow)
    return Placement(placed=tuple(placed), unplaced=tuple(unplaced))


def _place_monsters(
    groups: Iterable[tuple[str, Iterable[str]]], squares: Iterable[Square], party_anchor: Square
) -> tuple[list[PlacedCombatant], list[str]]:
    """Fill one spiral in group order, facing the party's anchor."""
    placed: list[PlacedCombatant] = []
    unplaced: list[str] = []
    queue = iter(squares)
    for group_id, monster_ids in groups:
        for monster in monster_ids:
            square = next(queue, None)
            if square is None:
                unplaced.append(monster)
                continue
            facing = _kernel.facing_toward(square, party_anchor)
            placed.append(PlacedCombatant(id=monster, group_id=group_id, square=square, facing=facing))
    return placed, unplaced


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


def _check_columns(columns: int | None) -> None:
    if columns is not None and (type(columns) is not int or columns < 1):
        raise ValueError(f"columns has to be None or a whole number of 1 or more, got {columns!r}")


def _id(value: object, seen: set[str], kind: str = "combatant") -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"a {kind} id has to be a non-empty string, got {value!r}")
    if value in seen:
        raise ValueError(f"the {kind} id {value!r} appears twice")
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
    """Current square and orientation of one combatant on a tactical battlefield.

    Stored in [`TacticalBattle.positions`][osrlib.crawl.tactical.TacticalBattle.positions]. Frozen; movement and facing
    updates replace the entry.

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
    """Combatant's current `(x, y)` square on the battlefield."""
    facing: Facing
    """Combatant's current eight-way orientation (faces the opposing anchor at battle start, then updates on movement
    and attacks)."""


class LeftField(_Model):
    """Record of a combatant that crossed an exit out of a tactical battle.

    Stored in departure order on [`TacticalBattle.left`][osrlib.crawl.tactical.TacticalBattle.left]. Frozen.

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
    """Identifier of the departed party member or monster."""
    exit: str
    """Exit edge key from [`edge_key`][osrlib.core.tactical.edge_key] that the combatant crossed."""


class SuppliedField(_Model):
    """Custom battlefield and starting anchors stored by [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield].

    Persisted on [`EncounterState.supplied_field`][osrlib.crawl.encounter.EncounterState.supplied_field] for the
    encounter's tactical battles. Frozen.

    Raises:
        pydantic.ValidationError: If either anchor is out of bounds or blocked, or `party_anchor == monster_anchor`.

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
    """Custom tactical map for the battle."""
    party_anchor: Square
    """Unblocked in-bounds anchor square where the party forms ranks."""
    monster_anchor: Square
    """Unblocked in-bounds anchor square around which monsters are placed (distinct from `party_anchor`)."""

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
    """Snapshot of a disengaging member's starting square and adjacent foes for the current round.

    Recorded in [`TacticalRound.disengaging`][osrlib.crawl.tactical.TacticalRound.disengaging] on the first
    [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] of a member who declared `"fighting_withdrawal"` or
    `"retreat"`. Subsequent moves that round cannot step closer in movement points to any foe in `enemies` and must end
    non-adjacent to all of them. Frozen.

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
    """Square the member occupied at the start of their first move of the round."""
    enemies: tuple[str, ...] = ()
    """IDs of visible able enemies adjacent to `square` when disengagement began, ordered by
    [`TacticalBattle.positions`][osrlib.crawl.tactical.TacticalBattle.positions]."""


class NpcCast(_Model):
    """Pre-initiative spell declaration chosen by an NPC adventurer's policy for the active round.

    Stored in [`TacticalRound.npc_casts`][osrlib.crawl.tactical.TacticalRound.npc_casts] when the round opens. Taking a
    hit or failing a saving throw before the NPC's turn disrupts the spell under the same rule as a party caster.
    Frozen.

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
    """Catalog ID of the memorized spell declared in normal form."""
    spell_mode: str = Field(min_length=1)
    """Selected spell mode key."""
    target_id: str | None = None
    """Target combatant ID for creature-targeted spells, or `None` for area spells."""
    aim: Square | None = None
    """Origin or center square `(x, y)` for area spells, or `None` when untargeted or creature-targeted."""
    toward: Square | None = None
    """Direction square `(x, y)` for `line` area spells, or `None` for other shapes."""


class TacticalRound(_Model):
    """In-progress round state on [`TacticalBattle.round`][osrlib.crawl.tactical.TacticalBattle.round].

    Created by [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound], updated across
    [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant],
    [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction], and
    [`EndTacticalTurn`][osrlib.crawl.commands.EndTacticalTurn], and cleared back to `None` once every combatant in
    `order` is in `finished`. Serialized inside mid-round saves; inspect
    [`TacticalView`][osrlib.crawl.views.TacticalView] for player-filtered state and mutate only by executing commands.

    Active party members (`TacticalView.acting`) derive from `order` and `finished`: under individual initiative, only
    the first unfinished entry in `order` acts; under side initiative, all contiguous unfinished party entries before
    the next monster share the run according to
    [`Ruleset.tactical_side_turns`][osrlib.core.ruleset.Ruleset.tactical_side_turns].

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
    """Initiative-ordered combatant IDs for the round (fixed-timing combatants placed first or last, and delayed members
    appended to the end)."""
    finished: list[str] = []
    """Combatant IDs whose turn is complete this round, in completion order (incapacitated or off-grid combatants finish
    immediately when reached)."""
    started: list[str] = []
    """Combatant IDs whose turn has started this round, in start order."""
    acting: str | None = None
    """Under side initiative with `tactical_side_turns="combatants"`, the party member currently mid-turn, or `None`."""
    delayed: list[str] = []
    """Party member IDs that used `EndTacticalTurn(delay=True)` this round (at most once per member under individual
    initiative)."""
    movement_spent: dict[str, int] = {}
    """Movement points spent so far this round keyed by combatant ID, against the budget from
    [`movement_points`][osrlib.core.tactical.movement_points] (halved for `"fighting_withdrawal"`)."""
    declarations: dict[str, TacticalDeclaration] = {}
    """Pre-initiative [`TacticalDeclaration`][osrlib.crawl.commands.TacticalDeclaration] entries keyed by member ID."""
    disengaging: dict[str, Disengagement] = {}
    """Active [`Disengagement`][osrlib.crawl.tactical.Disengagement] constraints keyed by member ID for members who have
    started a withdrawal or retreat move this round."""
    monsters_held: bool = False
    """`True` when surprised monsters forfeit their turns in round 1."""
    phase: Literal["movement", "missiles", "spells", "melee"] | None = None
    """Current phase of the party's block under side initiative with
    [`Ruleset.tactical_side_turns`][osrlib.core.ruleset.Ruleset.tactical_side_turns] `== "phases"`, or `None` otherwise.

    Advances monotonically through `"movement"` (moves, `"hide"`, door actions), `"missiles"` (ranged weapon attacks and
    thrown flasks), `"spells"` (`"cast"`, `"use_item"`, `"turn_undead"`, `"give_item"`, `"wake"`, `"ready_item"`), and
    `"melee"` (melee attacks and charged staff strikes)."""
    disrupted: list[str] = []
    """Member and NPC caster IDs whose declared spell was lost to a hit or failed save before their turn."""
    fired: list[str] = []
    """Member IDs that fired a `reload`-quality weapon this round (copied to
    [`BattleState.fired_last_round`][osrlib.crawl.battle.BattleState.fired_last_round] at round end)."""
    groups_attacked: list[str] = []
    """Encounter group IDs with at least one monster attack this round (counted in
    [`BattleState.attack_rounds`][osrlib.crawl.battle.BattleState.attack_rounds])."""
    fire_damaged: list[str] = []
    """Encounter group IDs damaged by fire or acid this round, used by fire-fearing morale checks."""
    averting: list[str] = []
    """Member IDs under temporary `averted_eyes` from declaring `gaze_defense="avert_eyes"` this round."""
    npc_casts: dict[str, NpcCast] = {}
    """Declared [`NpcCast`][osrlib.crawl.tactical.NpcCast] entries keyed by NPC ID."""
    npc_casts_seen: list[str] = []
    """NPC IDs in `npc_casts` visible to the party when declared (controlling player-visible
    [`SpellDeclaredEvent`][osrlib.crawl.events.SpellDeclaredEvent] and
    [`TacticalView.npc_casting`][osrlib.crawl.views.TacticalView.npc_casting])."""
    free: bool = False
    """`True` during an automatic round-1 surprise turn for monsters, in which the party cannot act."""
    confusion_checked: list[str] = []
    """IDs of the confused combatants whose confusion saving throw for this round is settled, in the order they were
    settled.

    An ID is here whether the combatant made the save, failed it, or gets none, so nobody saves twice in a round. A
    combatant that *confusion* catches after the round opens joins the list when its turn comes up."""
    free_will: list[str] = []
    """IDs in `confusion_checked` that made the save, so act with free will until the round ends.

    A confused combatant in `confusion_checked` and not here acts by the *confusion* spell's behaviour table: the
    session takes its turn, and [`TacticalView.acting`][osrlib.crawl.views.TacticalView.acting] leaves a member out."""


class TacticalBattle(_Model):
    """Mutable grid state stored on [`BattleState.grid`][osrlib.crawl.battle.BattleState.grid] during a tactical battle.

    When a battle on a wilderness hex moves to the grid, the party forms up again around `party_anchor`, wherever its
    members stood in the abstract battle. Groups up to 120 feet away are placed on the field with their dead. A group
    farther away is in `approaching`, and its dead aren't on the field unless the group arrives.

    Persisted in session saves and updated as tactical commands execute. Read
    [`EncounterView.tactical`][osrlib.crawl.views.EncounterView.tactical] for the player-filtered view rather than
    exposing `TacticalBattle` directly to untrusted clients.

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
    """Current [`Battlefield`][osrlib.core.tactical.Battlefield], including any doors opened or closed mid-fight."""
    field: DerivedField | None = None
    """Underlying [`DerivedField`][osrlib.crawl.tactical.DerivedField] when derived from a dungeon level, or `None` when
    supplied via [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield] or on a wilderness hex, where no dungeon cells
    lie under the squares."""
    party_anchor: Square
    """Party formation anchor square, where waiting party members enter at the start of later rounds."""
    monster_anchor: Square
    """Monster anchor square, where waiting or spawned monsters enter at the start of later rounds, whatever distance
    they were spawned at. On an [`open_field`][osrlib.crawl.tactical.open_field], it's in the middle of the east edge,
    and monsters fill the edge outward from it before they take any other square."""
    positions: dict[str, CombatantSquare] = {}
    """Combatant [`CombatantSquare`][osrlib.crawl.tactical.CombatantSquare] entries keyed by ID in arrival order.

    Exited combatants are removed, while slain combatants remain at the square where they fell (forming
    [`TacticalView.bodies`][osrlib.crawl.views.TacticalView.bodies] without blocking movement or sight, and marking
    where regenerating creatures stand back up)."""
    waiting: list[str] = []
    """Combatant IDs queued off-grid (from initial overflow or mid-battle
    [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters]); each enters before initiative at the start of a round, on
    its side's anchor or a free square next to it. When those are taken, it waits on in a dungeon, and on a hex it
    enters on the nearest free square of the field. On an [`open_field`][osrlib.crawl.tactical.open_field], a monster
    tries every square of the east edge first. The monsters of a group that's still in `approaching` aren't listed
    here."""
    left: list[LeftField] = []
    """Combatants that crossed an exit out of the battle, in departure order."""
    round: TacticalRound | None = None
    """Active [`TacticalRound`][osrlib.crawl.tactical.TacticalRound], or `None` between rounds."""
    struck_at: dict[str, list[str]] = {}
    """Attacker IDs that made a melee attack (hit or miss) against each combatant ID since that target's last turn
    started, checked by [`Ruleset.back_stab_engaged_foe`][osrlib.core.ruleset.Ruleset.back_stab_engaged_foe]."""
    turned: list[str] = []
    """Combatant IDs already turned toward a melee attacker since their last turn started (preventing subsequent melee
    attacks from turning them again before their next turn)."""
    blocked_memory: dict[str, list[Square]] = {}
    """Unseen obstacle squares remembered per monster ID so monster pathfinding routes around invisible party members
    until a visible creature occupies that square."""
    opened_after: int = Field(default=0, ge=0, exclude_if=lambda rounds: rounds == 0)
    """How many rounds the battle had counted when the grid opened.

    It's above 0 only on a wilderness hex, where a battle can start as an abstract battle.
    [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield] can replace the field until
    [`BattleState.round`][osrlib.crawl.battle.BattleState.round] passes it. The serialized grid has the key only when
    it's above 0."""
    approaching: dict[str, int] = Field(default={}, exclude_if=lambda groups: not groups)
    """Each monster group on a wilderness hex that's still on its way to the field, keyed by group ID, with its distance
    from the party's anchor in feet, never less than [`OPEN_FIELD_FEET`][osrlib.crawl.tactical.OPEN_FIELD_FEET].

    An approaching group can't attack, cast, or be targeted. Before initiative,
    [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound] tries to place waiting combatants and
    groups that already reached 120 feet. If none of a group's living monsters fit, it stays here at 120 feet.
    Once one enters, any others that couldn't fit join [`waiting`][osrlib.crawl.tactical.TacticalBattle.waiting].
    If all died at 120 feet, the session removes the group from this map and places its dead at the monsters' anchor.

    Unless surprise holds the monsters this round, the remaining groups then approach. If no living monster is
    on the field or waiting and no group has arrived, the nearest group with a living monster reaches 120 feet
    at once. A [`GroupApproachedEvent`][osrlib.crawl.events.GroupApproachedEvent] reports each changed distance.
    A free round for the monsters skips both entry and approach.

    This mapping is empty in a dungeon. The session omits it from saves when it's empty."""


# ---------------------------------------------------------------------- previews


class TacticalMoveOption(_Model):
    """Legal move destination in [`TacticalTurnPreview.moves`][osrlib.crawl.tactical.TacticalTurnPreview.moves].

    Pass `square` to [`TacticalTurnPreview.path`][osrlib.crawl.tactical.TacticalTurnPreview.path] to obtain the planned
    route for [`MoveCombatant.path`][osrlib.crawl.commands.MoveCombatant.path]. Frozen.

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
    """Destination `(x, y)` coordinate on the battlefield."""
    via: Square
    """Predecessor square along the planned route (the member's current square on a single-step move); reconstructed
    into a complete tuple by [`TacticalTurnPreview.path`][osrlib.crawl.tactical.TacticalTurnPreview.path]."""
    cost: int
    """Total movement points along the planned path (`2` per cardinal step, `3` per diagonal step)."""
    movement_left: int
    """Movement points remaining in the member's round budget after completing the move."""
    ends_move: bool
    """`True` when stepping onto `square` halts further movement along that path (adjacent to a visible able enemy or
    inside a visible *web*)."""
    hazards: tuple[Literal["web", "burning_oil_pool"], ...] = ()
    """Visible cell hazards (`"web"` or `"burning_oil_pool"`) crossed along the planned path in encounter order (`()`
    whenever a hazard-free route exists within budget)."""


class TacticalExitOption(_Model):
    """Reachable battlefield exit in [`TacticalTurnPreview.exits`][osrlib.crawl.tactical.TacticalTurnPreview.exits].

    Pass `square` and `exit=option.exit` to [`TacticalTurnPreview.path`][osrlib.crawl.tactical.TacticalTurnPreview.path]
    and [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] to move off the battlefield. Frozen.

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
    """Exit edge key from [`edge_key`][osrlib.core.tactical.edge_key] for
    [`MoveCombatant.exit`][osrlib.crawl.commands.MoveCombatant.exit]."""
    square: Square
    """In-bounds square adjacent to `exit` from which the member crosses."""
    cost: int
    """Total movement points to reach `square` plus the 2-point step across `exit`."""
    movement_left: int
    """Movement points remaining after crossing (the departed member takes no further part in the battle)."""


class TacticalAttackOption(_Model):
    """Legal weapon attack against a living monster in a turn preview.

    Listed in [`TacticalTurnPreview.attacks`][osrlib.crawl.tactical.TacticalTurnPreview.attacks]. Build a
    [`TacticalAction`][osrlib.crawl.commands.TacticalAction] with `action="attack"`, `targets=(target_id,)`,
    `weapon_id`, `ammunition_id`, and `back_stab=back_stab is not None`. Frozen.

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
    """Target monster ID (from [`TacticalView.combatants`][osrlib.crawl.views.TacticalView.combatants])."""
    weapon_id: str | None
    """Wielded weapon template ID or magic-item instance ID, or `None` for an unarmed strike."""
    ammunition_id: str | None = None
    """Ammunition stack ID for [`TacticalAction.ammunition_id`][osrlib.crawl.commands.TacticalAction.ammunition_id]
    (magic instance ID or mundane catalog ID, with one option emitted per compatible stack), or `None` for melee and
    thrown weapons."""
    kind: Literal["melee", "missile"]
    """`"melee"` for an adjacent strike or `"missile"` for a ranged attack."""
    range_band: Literal["short", "medium", "long"] | None = None
    """Missile range band (`"short"` `+1`, `"medium"` `+0`, `"long"` `-1`), or `None` when `kind == "melee"`."""
    back_stab: Literal["surprise", "hiding", "engaged"] | None = None
    """Reason a melee back-stab is legal (`"surprise"` on a free round, `"hiding"`, or `"engaged"` from the rear arc),
    or `None` when `back_stab=True` would be rejected."""


class TacticalBodyAttackOption(_Model):
    """Legal melee blow or ranged shot at a fallen corpse in a turn preview.

    Listed in [`TacticalTurnPreview.body_attacks`][osrlib.crawl.tactical.TacticalTurnPreview.body_attacks] for corpses
    in [`TacticalView.bodies`][osrlib.crawl.views.TacticalView.bodies] (adjacent for melee, such as burning a fallen
    troll with a torch, or within range and line of sight for missiles), resolving automatically without an attack roll.
    Pass `action="attack"`, `targets=(target_id,)`, `weapon_id`, and `ammunition_id` to
    [`TacticalAction`][osrlib.crawl.commands.TacticalAction]. Frozen.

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
    """ID of the fallen monster or NPC adventurer in [`TacticalView.bodies`][osrlib.crawl.views.TacticalView.bodies]."""
    weapon_id: str | None
    """Weapon template ID or magic-item instance ID, or `None` when unarmed."""
    ammunition_id: str | None = None
    """Ammunition stack ID as in
    [`TacticalAttackOption.ammunition_id`][osrlib.crawl.tactical.TacticalAttackOption.ammunition_id], or `None`."""
    kind: Literal["melee", "missile"] = "melee"
    """`"melee"` from an adjacent square or `"missile"` from range with line of sight."""


class TacticalDoorOption(_Model):
    """Legal door action in [`TacticalTurnPreview.doors`][osrlib.crawl.tactical.TacticalTurnPreview.doors].

    Pass `action` and `door_side` to [`TacticalAction`][osrlib.crawl.commands.TacticalAction]. Frozen.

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
    """Cardinal side of the acting member's square where the door sits."""
    action: Literal["open_door", "close_door"]
    """Door action accepted for that edge right now."""


class TacticalTurnPreview(_Model):
    """Legal moves and actions for one party member at the current point in a tactical round.

    Returned by [`preview_tactical_turn`][osrlib.crawl.tactical.preview_tactical_turn]. Every listed option is accepted
    by [`GameSession.execute`][osrlib.crawl.session.GameSession.execute] right now, filtered to player-visible squares
    (`TacticalView.seen`) and non-invisible monsters (`TacticalView.combatants`). Frozen.

    A member who flees takes no action: a member who is afraid, and, while a player character stands, a retainer who is
    deserting ([`RetainerView.deserting`][osrlib.crawl.views.RetainerView.deserting]). The session refuses an action
    from either with `battle.declaration.member_afraid` or `battle.declaration.member_deserting`. For such a member
    every action list is empty and `can_hide` is `False`, while `moves` and `exits` list where they can run. A member
    who declared a spell or a scroll read for the round and then began to flee, such as a retainer who deserts after the
    round opened, has dropped the declaration, with a
    [`DeclarationDroppedEvent`][osrlib.crawl.events.DeclarationDroppedEvent], so their preview is that of a member who
    declared nothing: `moves` and `exits` list where they can run, unless they're in melee, where leaving still takes a
    declared retreat.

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
    """Party member ID that was previewed."""
    rejection: Rejection | None = None
    """Top-level [`Rejection`][osrlib.core.validation.Rejection] when the member cannot act right now (such as
    `tactical.turn.not_yours`, `tactical.round.not_open`, or `session.command.member_confused` for a member whose
    turn the session takes, leaving all option tuples empty), or `None` when able to act."""
    move_rejection: Rejection | None = None
    """Reason the member cannot move right now (such as `tactical.move.in_melee` without a declared withdrawal), or
    `None` when movement is allowed."""
    moves: tuple[TacticalMoveOption, ...] = ()
    """Reachable destination squares within `TacticalView.seen`, sorted by `(cost, y, x)`."""
    pass_through: tuple[tuple[Square, Square], ...] = ()
    """Intermediate `(square, via)` links for squares traversed without stopping (allies, or enemy-adjacent squares
    during a withdrawal or retreat), sorted by `(y, x)` and consumed by
    [`path`][osrlib.crawl.tactical.TacticalTurnPreview.path]."""
    exits: tuple[TacticalExitOption, ...] = ()
    """Reachable seen exits sorted by exit key `(y, x)`."""
    attacks: tuple[TacticalAttackOption, ...] = ()
    """Legal weapon attacks against non-invisible living monsters, in encounter and wielded-weapon order."""
    body_attacks: tuple[TacticalBodyAttackOption, ...] = ()
    """Legal blows and shots against fallen corpses on the field, in position, weapon, and ammunition order."""
    can_hide: bool = False
    """`True` when `TacticalAction(action="hide")` would be accepted."""
    doors: tuple[TacticalDoorOption, ...] = ()
    """Legal `"open_door"` and `"close_door"` actions from the member's square, ordered `NORTH`, `EAST`, `SOUTH`,
    `WEST`."""
    disrupted: bool = False
    """`True` when a hit or failed saving throw disrupted the member's declared spell earlier this round (populated even
    when `rejection` is set)."""
    magic: tuple[TacticalMagicOption, ...] = ()
    """Spell, item, thrown-flask, `"turn_undead"`, `"give_item"`, `"wake"`, and `"ready_item"` options in that order
    (inspect each entry's `.rejection` before offering it).

    The `"ready_item"` options come one for each weapon, piece of gear with a combat use, and shield in the member's
    pack, in pack order, including those the member's class may not use, which carry the class rejection. Each has its
    item's `puts_away`, so warn the player before they choose a readying that puts the shield away."""

    def path(self, square: Square, *, exit: str | None = None) -> tuple[Square, ...] | None:
        """Reconstruct the planned `MoveCombatant.path` tuple to `square` (or to `square` for crossing `exit`).

        Traces `via` links across `moves` and `pass_through` back to the member's current square without needing the
        session. Always pass `exit=option.exit` when building an exit move so zero-step exits from the member's current
        square resolve.

        Args:
            square: Destination `(x, y)` from `moves` (when `exit` is `None`) or `exits` (when `exit` is set).
            exit: Exit edge key from [`TacticalExitOption.exit`][osrlib.crawl.tactical.TacticalExitOption.exit], or
                `None` for an in-field move.

        Returns:
            Ordered coordinates from the member's starting square to `square`, or `None` if no matching option exists.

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
    """Placement constraint for area-targeted magic actions.

    Exposed on [`TacticalMagicOption.aim`][osrlib.crawl.tactical.TacticalMagicOption.aim]. Check cursor squares
    client-side with [`has_line_of_sight`][osrlib.core.tactical.has_line_of_sight] and
    [`distance_feet`][osrlib.core.tactical.distance_feet], and pass candidate actions to
    [`preview_tactical_area`][osrlib.crawl.tactical.preview_tactical_area] to highlight affected squares and creatures.
    Frozen.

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
    """Placement mode for [`TacticalAction.aim`][osrlib.crawl.commands.TacticalAction.aim]:

    - `"point"`: centers on `aim` (an unblocked square in `TacticalView.seen` within `range_feet` and line of sight).
    - `"line"`: starts at `aim` (subject to `"point"` rules) and extends through
      [`TacticalAction.toward`][osrlib.crawl.commands.TacticalAction.toward] (any square distinct from `aim`).
    - `"direction"`: originates at the acting member's square and points in the direction of `aim` (any square distinct
      from the member's square, in bounds or out of bounds)."""
    range_feet: int | None = None
    """Maximum distance in feet to `aim` for `"point"` and `"line"`, or `None` when unlimited or
    `kind == "direction"`."""


class TacticalMagicOption(_Model):
    """Spell, item, turning, item-transfer, wake, or readying option in a turn preview.

    Listed in [`TacticalTurnPreview.magic`][osrlib.crawl.tactical.TacticalTurnPreview.magic]. Verify
    `rejection is None` first (an unusable device can populate `aim` alongside `rejection`), copy `action`, `spell_id`,
    `spell_mode`, `reversed`, and `item_id` into [`TacticalAction`][osrlib.crawl.commands.TacticalAction], and supply
    targeting from whichever field applies:

    - `accepted_untargeted=True`: pass no `targets` or `aim`.
    - `targets` non-empty: pass one ID from `targets` as `targets=(target_id,)`.
    - `aim` set: pass `aim` (plus `toward` when `aim.kind == "line"`).

    Frozen.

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

    action: Literal["cast", "use_item", "turn_undead", "give_item", "wake", "ready_item"]
    """`TacticalAction.action` discriminator."""
    spell_id: str | None = None
    """Declared spell catalog ID for `"cast"` or an identified scroll read, or `None` otherwise."""
    spell_mode: str | None = None
    """Spell mode key (one option emitted per mode of the declared spell), or `None` for non-spell actions and
    unidentified scrolls."""
    reversed: bool = False
    """`True` when casting the reversed form of the spell."""
    item_id: str | None = None
    """Magic-item instance ID or mundane gear template ID for `"use_item"`, `"give_item"`, and `"ready_item"`, or `None`
    otherwise."""
    accepted_untargeted: bool = False
    """`True` when `GameSession.execute` accepts the action immediately with empty `targets` and `aim=None`."""
    targets: tuple[str, ...] = ()
    """Valid single-target IDs (party members in marching order, non-invisible living monsters in encounter order, and
    fallen corpses on the field for thrown flasks and damaging spells such as *magic missile*; dead party members
    appear only for spells that can bring one back, *raise dead* and *neutralize poison*)."""
    aim: TacticalAimRule | None = None
    """Placement rule for aimed area spells and identified area devices, or `None` otherwise."""
    rejection: Rejection | None = None
    """Reason the session rejects this option outright before target or aim selection (such as `tactical.phase.passed`
    or class restrictions), or `None` when usable."""
    puts_away: tuple[str, ...] = ()
    """For a `"ready_item"`, the items the readying puts back in the pack first, named as `item_id` is, in the order
    they go: the shield for a two-handed weapon, or for a shield the shield already worn and then every wielded
    two-handed weapon. They're the items the
    [`ItemReadiedEvent`][osrlib.crawl.events.ItemReadiedEvent] reports in `put_away_ids` when the action is taken. The
    tuple is filled whenever the conflict exists, including when `rejection` refuses the option for another reason,
    and when it refuses it because one of these items can't come off. It's empty when nothing conflicts, and for every
    other action. A preview built by osrlib 2.30.0 validates with it empty."""


TacticalTurnPreview.model_rebuild()


class TacticalSpellChoice(_Model):
    """Declarable memorized spell and form in a pre-initiative declaration option.

    Listed in [`TacticalDeclarationOption.spells`][osrlib.crawl.tactical.TacticalDeclarationOption.spells]. Unpack
    `**choice.model_dump()` into [`TacticalDeclaration`][osrlib.crawl.commands.TacticalDeclaration]. Frozen.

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
    """Memorized spell catalog ID."""
    reversed: bool = False
    """`True` for the spell's reversed form."""


class TacticalAreaPreview(_Model):
    """Covered squares and affected targets for a candidate magic action.

    Returned by [`preview_tactical_area`][osrlib.crawl.tactical.preview_tactical_area]. Frozen.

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
    """Validation rejections `GameSession.execute` would return for the action, or `()` when valid."""
    squares: tuple[Square, ...] = ()
    """Covered squares within `TacticalView.seen` sorted by `(y, x)`, or `()` for non-area actions or when `rejections`
    is non-empty."""
    affected: tuple[str, ...] = ()
    """Non-invisible combatants in resolution order that the action would target or cover under
    `Ruleset.aoe_friendly_fire` (candidate pool in Hit Dice or distance order for count- or budget-capped spells such as
    *sleep* and *confusion*), and a corpse from [`TacticalView.bodies`][osrlib.crawl.views.TacticalView.bodies] that the
    action names in `targets`. A corpse that an area covers is not listed, even when the area's damage reaches it, such
    as a fallen troll under a *fire ball*, so the preview doesn't tell the players which corpses regenerate."""


class TacticalDeclarationOption(_Model):
    """Legal pre-initiative choices for one party member before a tactical round opens.

    Listed in [`TacticalDeclarationPreview.members`][osrlib.crawl.tactical.TacticalDeclarationPreview.members]. Build a
    [`TacticalDeclaration`][osrlib.crawl.commands.TacticalDeclaration] for
    [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound] from these fields (members declaring nothing
    need no entry). Frozen.

    A member who is afraid flees, and so does a retainer who is deserting
    ([`RetainerView.deserting`][osrlib.crawl.views.RetainerView.deserting]) while a player character stands, so their
    option lists no weapon, spell, or scroll, and `moves` is `("retreat",)` at most, or `()` when they can't move. They
    can still declare a `gaze_defense`.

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
    """Party member ID."""
    moves: tuple[str, ...] = ()
    """Legal [`TacticalDeclaration.move`][osrlib.crawl.commands.TacticalDeclaration.move] values
    (`("fighting_withdrawal", "retreat")` when mobile and adjacent to a non-invisible able enemy, else `()`)."""
    weapons: tuple[str, ...] = ()
    """Wielded weapon IDs accepted in
    [`TacticalDeclaration.weapon_id`][osrlib.crawl.commands.TacticalDeclaration.weapon_id]."""
    slow_weapons: tuple[str, ...] = ()
    """Subset of `weapons` with the `slow` quality (must be declared in `weapon_id` to attack with them this round,
    placing the member's turn after non-slow combatants)."""
    spells: tuple[TacticalSpellChoice, ...] = ()
    """Memorized spells declarable via `spell_id` and `reversed`, in memorization order (reversible cleric spells appear
    in both forms)."""
    scrolls: tuple[str, ...] = ()
    """Carried magic-scroll instance IDs declarable in
    [`TacticalDeclaration.item_id`][osrlib.crawl.commands.TacticalDeclaration.item_id]."""
    gaze_defenses: tuple[Literal["avert_eyes", "mirror"], ...] = ()
    """Legal [`TacticalDeclaration.gaze_defense`][osrlib.crawl.commands.TacticalDeclaration.gaze_defense] values
    (`"avert_eyes"` always, plus `"mirror"` when carrying a mirror, regardless of whether a gazer is present)."""


class TacticalDeclarationPreview(_Model):
    """Pre-initiative choices for the party before a tactical round opens.

    Returned by [`preview_tactical_declaration`][osrlib.crawl.tactical.preview_tactical_declaration]. Frozen.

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
    """`tactical.round.already_open` while a round is active (leaving `members` empty), or `None` between rounds."""
    members: tuple[TacticalDeclarationOption, ...] = ()
    """One [`TacticalDeclarationOption`][osrlib.crawl.tactical.TacticalDeclarationOption] per able living party member
    on the battlefield, in marching order."""


def preview_tactical_turn(
    session: osrlib.crawl.session.GameSession, character_id: str, *, visibility: Visibility = Visibility.PLAYER
) -> TacticalTurnPreview:
    """Return legal moves, exits, attacks, door actions, and magic options for `character_id` right now.

    Call this for each member in [`TacticalView.acting`][osrlib.crawl.views.TacticalView.acting] (and again after every
    accepted command) to populate UI controls. Runs the exact validation checks of
    [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] and
    [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction] in place without mutating `session`, advancing the
    clock, or drawing random numbers.

    Routes are planned strictly across `TacticalView.seen` (avoiding visible *webs* and burning oil where possible), and
    targets include only non-invisible combatants (`TacticalView.combatants`) and corpses (`TacticalView.bodies`), so
    the preview never leaks unseen terrain or invisible monsters. To validate a hand-drawn path outside `preview.moves`,
    pass a `MoveCombatant` to [`GameSession.preview`][osrlib.crawl.session.GameSession.preview].

    The players give no orders to a companion the referee controls, and that companion's choices would state the
    weapons, spells, and items on a sheet the players don't see. So for such a companion the default result has only
    a `party.control.referee_controls` rejection. Pass `visibility=Visibility.REFEREE` for the referee's own screen
    to get the companion's choices.

    Args:
        session: Active session in `tactical` mode.
        character_id: Party member ID to inspect.
        visibility: Who the result is for. The default, `Visibility.PLAYER`, refuses a companion the referee
            controls. `Visibility.REFEREE` answers for every member. The two agree for every other member.

    Returns:
        Player-filtered [`TacticalTurnPreview`][osrlib.crawl.tactical.TacticalTurnPreview].

    Raises:
        ValueError: If `session` has no active tactical battle, or `character_id` is not a `str`.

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
    from osrlib.crawl._tactical_preview import _preview_turn, _referee_controls

    if visibility is Visibility.PLAYER:
        refused = _referee_controls(session, character_id)
        if refused is not None:
            _preview_turn(session, character_id)  # for the errors it raises, so both audiences get the same ones
            return TacticalTurnPreview(character_id=character_id, rejection=refused)
    return _preview_turn(session, character_id)


def preview_tactical_area(
    session: osrlib.crawl.session.GameSession, action: TacticalAction, *, visibility: Visibility = Visibility.PLAYER
) -> TacticalAreaPreview:
    """Preview covered squares and affected combatants for a candidate magic `action`.

    Call this as the player aims an option from
    [`TacticalTurnPreview.magic`][osrlib.crawl.tactical.TacticalTurnPreview.magic] before submitting
    [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction]. Evaluates the action's live validation, area
    geometry, and `Ruleset.aoe_friendly_fire` filtering in place without mutating `session` or drawing random numbers:

    - Aimed area actions return seen covered squares in `.squares` and visible affected combatants in `.affected`.
    - Creature-targeted magic actions (such as *sleep*) return `squares=()` and visible affected combatants in
      `.affected`.
    - Non-magic actions and unidentified items return empty `squares` and `affected` when valid.

    Args:
        session: Active session in `tactical` mode.
        action: Candidate `TacticalAction` populated with `aim` (and `toward` for lines) or `targets`.
        visibility: Who the result is for. The default, `Visibility.PLAYER`, answers an action of a companion the
            referee controls with only a `party.control.referee_controls` rejection, because the players give that
            companion no orders and don't see the sheet the answer would describe. `Visibility.REFEREE` answers
            for every member. The two agree for every other member.

    Returns:
        Player-filtered [`TacticalAreaPreview`][osrlib.crawl.tactical.TacticalAreaPreview].

    Raises:
        ValueError: If `session` has no active tactical battle, or `action` is not a `TacticalAction`.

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
        # Grant fire_ball directly for this example.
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
    from osrlib.crawl._tactical_preview import _preview_area, _referee_controls

    if visibility is Visibility.PLAYER and isinstance(action, TacticalAction):
        refused = _referee_controls(session, action.character_id)
        if refused is not None:
            _preview_area(session, action)  # for the errors it raises, so both audiences get the same ones
            return TacticalAreaPreview(rejections=(refused,))
    return _preview_area(session, action)


def preview_tactical_declaration(
    session: osrlib.crawl.session.GameSession, *, visibility: Visibility = Visibility.PLAYER
) -> TacticalDeclarationPreview:
    """Return legal pre-initiative declarations for every able party member before a round opens.

    Call this when [`TacticalView.round_open`][osrlib.crawl.views.TacticalView.round_open] is `False` to build the
    [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound] payload without mutating `session` or drawing
    random numbers.

    The default result has no entry for a companion the referee controls, because the players give that companion
    no orders, and an entry would list the weapons, spells, and scrolls on a sheet the players don't see. Pass
    `visibility=Visibility.REFEREE` for the referee's own screen to get an entry for every able member.

    Args:
        session: Active session in `tactical` mode.
        visibility: Who the result is for. The default, `Visibility.PLAYER`, leaves out each companion the referee
            controls. `Visibility.REFEREE` has every able member. The two agree in a party with no such companion.

    Returns:
        [`TacticalDeclarationPreview`][osrlib.crawl.tactical.TacticalDeclarationPreview] with one entry per able party
        member on the battlefield (or `rejection` set if a round is already open).

    Raises:
        ValueError: If `session` has no active tactical battle.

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
        # Place the goblin adjacent to the fighter so disengagement moves are offered.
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
    from osrlib.crawl._stated_hit_points import _referee_companion_ids
    from osrlib.crawl._tactical_preview import _preview_declaration

    preview = _preview_declaration(session)
    hidden = _referee_companion_ids(session) if visibility is Visibility.PLAYER else frozenset()
    if not hidden or not preview.members:
        return preview
    shown = tuple(option for option in preview.members if option.character_id not in hidden)
    return preview.model_copy(update={"members": shown})

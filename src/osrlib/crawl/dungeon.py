"""The dungeon: the grid you author, and the record of what play changes in it.

This module defines both halves of a dungeon. [`DungeonSpec`][osrlib.crawl.dungeon.DungeonSpec] and
everything inside it (levels, edges, areas, features, traps, transitions) is authored content:
frozen models you build, put in an [`Adventure`][osrlib.crawl.adventure.Adventure], and never
change. [`DungeonState`][osrlib.crawl.dungeon.DungeonState] is the *overlay*: the mutable record a
running session keeps beside the content, of which cells the party has walked, which doors stand
open, which traps have gone off, what lies on the floor, and where the party is. A save contains the
overlay. The overlay refers to content by id strings, not by object, so it serializes as flat data.

You build the levels here and combine them into an adventure in
[`osrlib.crawl.adventure`][osrlib.crawl.adventure]. You never construct a `DungeonState` yourself:
[`GameSession.new`][osrlib.crawl.session.GameSession.new] creates one, and you read it through the
session's views. The guide
[Building an adventure](https://mmacy.github.io/osrlib-python/getting-started/building-an-adventure/)
walks through a complete program you can run.

Every model here uses one grid. A level is a grid of 10-foot cells, each addressed `(x, y)`. `x`
increases to the east and `y` increases to the south, from `(0, 0)` in the northwest corner. Every
edge between two cells is a wall unless you say otherwise. A level's `edges` map has one entry for
each edge that isn't a wall, keyed by [`edge_key`][osrlib.crawl.dungeon.edge_key], so an edge has
exactly one key whichever of its two cells you name it from. An edge with no entry is a wall, and so
is every edge on the level's boundary.

The members, in the order you use them:

- Addressing the grid: [`Position`][osrlib.crawl.dungeon.Position],
  [`Direction`][osrlib.crawl.dungeon.Direction], [`step`][osrlib.crawl.dungeon.step], and
  [`edge_key`][osrlib.crawl.dungeon.edge_key].
- What stands on an edge: [`EdgeKind`][osrlib.crawl.dungeon.EdgeKind],
  [`Edge`][osrlib.crawl.dungeon.Edge], and [`DoorSpec`][osrlib.crawl.dungeon.DoorSpec].
- A keyed room and its content: [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec], with a
  [`KeyedEncounter`][osrlib.crawl.dungeon.KeyedEncounter] of
  [`KeyedMonster`][osrlib.crawl.dungeon.KeyedMonster] lines, an
  [`AreaTreasureSpec`][osrlib.crawl.dungeon.AreaTreasureSpec],
  [`FeatureSpec`][osrlib.crawl.dungeon.FeatureSpec]s with their
  [`ValuableSpec`][osrlib.crawl.dungeon.ValuableSpec]s and the
  [`FeatureUseSpec`][osrlib.crawl.dungeon.FeatureUseSpec] of a feature the players can work, the
  [`DescriptionVariant`][osrlib.crawl.dungeon.DescriptionVariant]s that change what the players read as the
  adventure changes, and a
  [`TrapSpec`][osrlib.crawl.dungeon.TrapSpec] with its [`TrapEffect`][osrlib.crawl.dungeon.TrapEffect], which can
  lay a [`LastingModifier`][osrlib.crawl.dungeon.LastingModifier] on whoever it hits.
- A level and its dungeon: [`TransitionSpec`][osrlib.crawl.dungeon.TransitionSpec],
  [`WanderingSpec`][osrlib.crawl.dungeon.WanderingSpec] with its
  [`WanderingTable`][osrlib.crawl.dungeon.WanderingTable] of
  [`WanderingRow`][osrlib.crawl.dungeon.WanderingRow]s,
  [`LevelSpec`][osrlib.crawl.dungeon.LevelSpec], and
  [`DungeonSpec`][osrlib.crawl.dungeon.DungeonSpec].
- The overlay, which you read during play: [`DungeonState`][osrlib.crawl.dungeon.DungeonState] and
  what it contains, [`PartyLocation`][osrlib.crawl.dungeon.PartyLocation],
  [`DoorState`][osrlib.crawl.dungeon.DoorState], [`DropPile`][osrlib.crawl.dungeon.DropPile],
  [`DroppedItem`][osrlib.crawl.dungeon.DroppedItem], and
  [`GeneratedCache`][osrlib.crawl.dungeon.GeneratedCache], with
  [`cell_ref`][osrlib.crawl.dungeon.cell_ref] and [`edge_ref`][osrlib.crawl.dungeon.edge_ref] for
  its keys. [`TreasureBundle`][osrlib.crawl.dungeon.TreasureBundle] contains the treasure that monsters
  carry during an encounter.

Typical usage:

```python
from osrlib.crawl.dungeon import Direction, DungeonSpec, Edge, EdgeKind, LevelSpec, edge_key

# A two-cell corridor running west to east, entered at the west end.
corridor = LevelSpec(
    number=1,
    width=2,
    height=1,
    entrance=(0, 0),
    edges={edge_key((0, 0), Direction.EAST): Edge(kind=EdgeKind.OPEN)},
)
crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(corridor,))

print(edge_key((0, 0), Direction.EAST))
# 1,0:west

print(crypt.level(1).edge((0, 0), Direction.NORTH).kind)
# wall
```
"""

from collections.abc import Callable, Iterable, Iterator, Mapping
from operator import is_none, not_
from typing import Annotated, Any, Literal, Self

from pydantic import ConfigDict, Field, PrivateAttr, StrictInt, field_validator, model_validator

from osrlib.core._descriptions import _StrEnum
from osrlib.core.alignment import Alignment
from osrlib.core.clock import _ADVANCE_TURNS_LIMIT, TimeUnit
from osrlib.core.combat import _MAX_FALL_FEET, SaveCategory
from osrlib.core.dice import _highest_total, _lowest_total, parse
from osrlib.core.effects import Condition, ModifierSpec
from osrlib.core.frozen import FrozenMap, _Model
from osrlib.core.items import COIN_VALUES_CP, Coins, EquipmentCatalog, ItemTemplate, MagicItemInstance, ValuableInstance
from osrlib.core.monsters import Element
from osrlib.core.spells import SaveSpec
from osrlib.core.tables import _SPAWN_LIMIT, EncounterTable, EncounterTableRow, ReactionResult, _spawn_count_dice
from osrlib.crawl._ref_lists import _RefList
from osrlib.crawl.gates import ConditionSpec, GateSpec, _toll_item_ids
from osrlib.crawl.narrative import NarrativeBlock

__all__ = [
    "AreaSpec",
    "AreaTreasureSpec",
    "DescriptionVariant",
    "Direction",
    "DoorSpec",
    "DoorState",
    "DropPile",
    "DroppedItem",
    "DungeonSpec",
    "DungeonState",
    "Edge",
    "EdgeKind",
    "FeatureSpec",
    "FeatureUseSpec",
    "GeneratedCache",
    "KeyedEncounter",
    "KeyedGroupState",
    "KeyedMonster",
    "LastingModifier",
    "LevelSpec",
    "MagicItemSpec",
    "PartyLocation",
    "Position",
    "PriceItemSpec",
    "PriceSpec",
    "TransitionSpec",
    "TrapEffect",
    "TrapSpec",
    "TreasureBundle",
    "ValuableSpec",
    "WanderingRow",
    "WanderingSpec",
    "WanderingTable",
    "cell_ref",
    "door_ref",
    "edge_key",
    "edge_ref",
    "step",
]

Position = tuple[int, int]
"""A cell address on a level's grid: `(x, y)`.

`x` increases to the east and `y` increases to the south, from `(0, 0)` in the level's northwest
corner. A cell is 10 feet on a side. Write a position as a plain tuple, like `(3, 0)`. A position
means something only on a particular level. A position off a level's grid is out of bounds, not
malformed: call [`LevelSpec.in_bounds`][osrlib.crawl.dungeon.LevelSpec.in_bounds] to check one.
[`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports an authored position that
is off its level's grid."""


class Direction(_StrEnum):
    """The four grid directions the party faces and moves in.

    You use these for the way [`MoveParty`][osrlib.crawl.commands.MoveParty] steps, the side of a
    cell [`OpenDoor`][osrlib.crawl.commands.OpenDoor] works on, and the way a transition turns the
    party on arrival. There is no up or down. A
    [`TransitionSpec`][osrlib.crawl.dungeon.TransitionSpec] moves the party between levels.

    The values are lowercase strings, like `"north"`, and they appear in commands, events, and saves.
    """

    NORTH = "north"
    """Decreasing `y`: toward the top of the map."""
    EAST = "east"
    """Increasing `x`: toward the right of the map."""
    SOUTH = "south"
    """Increasing `y`: toward the bottom of the map."""
    WEST = "west"
    """Decreasing `x`: toward the left of the map."""

    @property
    def vector(self) -> tuple[int, int]:
        """The `(dx, dy)` change in position for one step in this direction, like `(0, -1)` for north.

        Add it to a position to get the neighbouring cell, or call
        [`step`][osrlib.crawl.dungeon.step], which does the addition for you.
        """
        return _VECTORS[self]

    @property
    def opposite(self) -> Direction:
        """The reverse direction, like `SOUTH` for `NORTH`.

        A cell's edge in one direction is its neighbour's edge in the opposite direction. Use it to
        name a door from the cell on its other side, or to set up the return passage of a
        [`TransitionSpec`][osrlib.crawl.dungeon.TransitionSpec].
        """
        return _OPPOSITES[self]


_VECTORS = {
    Direction.NORTH: (0, -1),
    Direction.EAST: (1, 0),
    Direction.SOUTH: (0, 1),
    Direction.WEST: (-1, 0),
}

_OPPOSITES = {
    Direction.NORTH: Direction.SOUTH,
    Direction.EAST: Direction.WEST,
    Direction.SOUTH: Direction.NORTH,
    Direction.WEST: Direction.EAST,
}


def step(position: Position, direction: Direction) -> Position:
    """Return the cell one step from `position` in `direction`.

    It only adds the direction's `vector` to the position. It doesn't check walls, levels, or the
    party. Call [`LevelSpec.in_bounds`][osrlib.crawl.dungeon.LevelSpec.in_bounds] to find out whether
    the result is on the grid, and [`LevelSpec.edge`][osrlib.crawl.dungeon.LevelSpec.edge] to find
    out whether the party could walk there. Use it to lay out a corridor cell by cell while you
    write a level, or to find the cell the party would move into.

    Args:
        position: The starting cell.
        direction: The direction to step.

    Returns:
        The neighbouring cell. It can be off the level's grid.

    Examples:
        ```python
        from osrlib.crawl.dungeon import Direction, step

        print(step((1, 1), Direction.NORTH))
        # (1, 0)
        ```
    """
    dx, dy = direction.vector
    return (position[0] + dx, position[1] + dy)


def edge_key(position: Position, direction: Direction) -> str:
    """Return the key for the edge on `direction`'s side of `position`, for a level's `edges` map.

    Use it to write every key of a [`LevelSpec.edges`][osrlib.crawl.dungeon.LevelSpec.edges] map, so
    you don't have to work out which of the two cells to name an edge from. Every edge has exactly
    one key: a cell and its `north` or `west` side. A cell's south edge is the north edge of the cell
    below it, and its east edge is the west edge of the cell to its right. So
    `edge_key((0, 0), Direction.EAST)` and `edge_key((1, 0), Direction.WEST)` return the same string.

    The format is `"{x},{y}:{side}"`, like `"1,0:west"`. That is what a serialized adventure
    shows, and what [`LevelSpec.edge`][osrlib.crawl.dungeon.LevelSpec.edge] looks up for you.

    Args:
        position: The cell.
        direction: Which of the cell's four edges.

    Returns:
        The edge's key. It isn't checked against any level, so a cell off the grid gets a key in the
        same format.

    Examples:
        ```python
        from osrlib.crawl.dungeon import Direction, edge_key

        print(edge_key((0, 0), Direction.EAST))
        # 1,0:west

        print(edge_key((1, 0), Direction.WEST))
        # 1,0:west
        ```
    """
    x, y = position
    if direction is Direction.SOUTH:
        return f"{x},{y + 1}:north"
    if direction is Direction.EAST:
        return f"{x + 1},{y}:west"
    return f"{x},{y}:{direction.value}"


def cell_ref(dungeon_id: str, level_number: int, position: Position) -> str:
    """Return the string that identifies one cell in a whole adventure.

    A key in a level's `edges` map locates a cell within one level. A cell reference also includes
    the dungeon and the level, so it locates the cell anywhere in the adventure.
    [`DungeonState.piles`][osrlib.crawl.dungeon.DungeonState.piles] is keyed by it, and an
    [`ActiveEffect.target_ref`][osrlib.core.effects.ActiveEffect.target_ref] in this form puts an
    effect on a dungeon cell instead of on a creature.

    The format is `"cell:{dungeon}:{level}:{x},{y}"`, like `"cell:crypt:1:2,3"`.

    Args:
        dungeon_id: The dungeon's id, as on its [`DungeonSpec`][osrlib.crawl.dungeon.DungeonSpec].
        level_number: The level's 1-based number.
        position: The cell.

    Returns:
        The cell reference.

    Examples:
        ```python
        from osrlib.crawl.dungeon import cell_ref

        print(cell_ref("crypt", 1, (2, 3)))
        # cell:crypt:1:2,3
        ```
    """
    return f"cell:{dungeon_id}:{level_number}:{position[0]},{position[1]}"


def edge_ref(dungeon_id: str, level_number: int, position: Position, direction: Direction) -> str:
    """Return the string that identifies one edge in a whole adventure.

    [`DungeonState.doors`][osrlib.crawl.dungeon.DungeonState.doors] is keyed by it, so it is how you
    look up a door's open, wedged, discovered, and unlocked flags from a cell and a direction. The
    reference ends with the edge's [`edge_key`][osrlib.crawl.dungeon.edge_key], so you get the same
    reference from either side of a door, and the door has one state. Pass the result to
    [`DungeonState.door`][osrlib.crawl.dungeon.DungeonState.door].

    The format is `"{dungeon}:{level}:{x},{y}:{side}"`, like `"crypt:1:1,0:west"`.

    Args:
        dungeon_id: The dungeon's id.
        level_number: The level's 1-based number.
        position: The cell.
        direction: Which of the cell's four edges.

    Returns:
        The edge reference.

    Examples:
        ```python
        from osrlib.crawl.dungeon import Direction, edge_ref

        print(edge_ref("crypt", 1, (0, 0), Direction.EAST))
        # crypt:1:1,0:west
        ```
    """
    return f"{dungeon_id}:{level_number}:{edge_key(position, direction)}"


def door_ref(dungeon_id: str, level_number: int, position: Position, direction: Direction) -> str:
    """Return the target that names a door in a spell's `targets`, such as a cast of *knock*.

    The reference is `"door:"` followed by the door's [`edge_ref`][osrlib.crawl.dungeon.edge_ref], so you get the same
    reference from either side of the door. Send it in [`CastSpell.targets`][osrlib.crawl.commands.CastSpell.targets]
    or [`UseItem.targets`][osrlib.crawl.commands.UseItem.targets] for a spell usage whose
    [`SpellModeView.accepts_doors`][osrlib.crawl.views.SpellModeView.accepts_doors] is true. The session accepts a
    door on a side of the party's cell that the party knows of, in a `CastSpell` while exploring or a scroll read
    while exploring or in an encounter, and
    [`PlayerView.door_targets`][osrlib.crawl.views.PlayerView.door_targets] lists the references of those doors, so a
    client needn't build one.

    The format is `"door:{dungeon}:{level}:{x},{y}:{side}"`, like `"door:crypt:1:1,0:west"`, with the level and the
    coordinates as plain whole numbers. This function names the door from the cell on its east or south side, as
    [`edge_key`][osrlib.crawl.dungeon.edge_key] does, but a target can name it from either cell beside it:
    `"door:crypt:1:0,0:east"` names the same door.

    Args:
        dungeon_id: The dungeon's id.
        level_number: The level's 1-based number.
        position: The cell.
        direction: Which of the cell's four edges.

    Returns:
        The door reference.

    Examples:
        ```python
        from osrlib.crawl.dungeon import Direction, door_ref

        print(door_ref("crypt", 1, (0, 0), Direction.EAST))
        # door:crypt:1:1,0:west
        ```
    """
    return f"door:{edge_ref(dungeon_id, level_number, position, direction)}"


def _level_key_parts(key: str) -> tuple[str, int]:
    """Return the dungeon id and the level number of a `"{dungeon}:{level}"` key of the explored and seen maps.

    Raises:
        ValueError: If the key has no colon or its level isn't a whole number.
    """
    dungeon_id, separator, level_text = key.rpartition(":")
    if not separator:
        raise ValueError(f"the key {key!r} isn't of the form '{{dungeon}}:{{level}}'")
    return dungeon_id, int(level_text)


def _edge_ref_parts(ref: str) -> tuple[str, int, Position, str]:
    """Return the dungeon id, level number, cell, and side of an [`edge_ref`][osrlib.crawl.dungeon.edge_ref].

    Raises:
        ValueError: If the reference isn't of the form `"{dungeon}:{level}:{x},{y}:{side}"` with whole numbers.
    """
    parts = ref.rsplit(":", 3)
    if len(parts) != 4:
        raise ValueError(f"the door key {ref!r} isn't of the form '{{dungeon}}:{{level}}:{{x}},{{y}}:{{side}}'")
    dungeon_id, level_text, cell_text, side = parts
    coordinates = cell_text.split(",")
    if len(coordinates) != 2:
        raise ValueError(f"the door key {ref!r} isn't of the form '{{dungeon}}:{{level}}:{{x}},{{y}}:{{side}}'")
    return dungeon_id, int(level_text), (int(coordinates[0]), int(coordinates[1])), side


class EdgeKind(_StrEnum):
    """What stands on an edge between two cells: nothing, a wall, or a door.

    It is the `kind` of an [`Edge`][osrlib.crawl.dungeon.Edge], and it sets whether the party can
    cross the edge.
    """

    OPEN = "open"
    """Nothing stands here, and the party can walk across."""
    WALL = "wall"
    """A wall, which the party can't cross. [`LevelSpec.edge`][osrlib.crawl.dungeon.LevelSpec.edge]
    also returns a wall for an edge with no entry in the level's `edges` map, so you write this kind
    only to state a wall explicitly."""
    DOOR = "door"
    """A door, which the edge's [`DoorSpec`][osrlib.crawl.dungeon.DoorSpec] describes. An edge of this
    kind must have a `door`, and an edge of any other kind must not."""


class DoorSpec(_Model):
    """A door on an edge, as you wrote it.

    Put one in the `door` field of an [`Edge`][osrlib.crawl.dungeon.Edge] whose `kind` is `door`.
    Every field is the door's state at the start of the game, and play never changes it. What the
    party does to the door goes into a [`DoorState`][osrlib.crawl.dungeon.DoorState] in the overlay
    instead, so read the overlay to find out whether a door is open now.

    Attributes:
        kind: Whether the party can see the door from the start, or has to find it.
        stuck: Whether the party has to force the door open.
        locked: Whether the party has to unlock the door before it opens.
        starts_open: Whether the door stands open at the start of the game.
        requires: A condition the party has to meet to open the door.
        key_item_id: The item that opens the door's lock.
        wizard_lock_level: The level of the caster of a *wizard lock* on the door at the start of the game.

    Raises:
        ValueError: If `key_item_id` is set on a door that isn't `locked`.

    Examples:
        ```python
        from osrlib.crawl.dungeon import DoorSpec, Edge, EdgeKind

        vault = Edge(kind=EdgeKind.DOOR, door=DoorSpec(locked=True))
        print(vault.door.locked, vault.door.kind)
        # True normal

        cell = DoorSpec(locked=True, key_item_id="brass_key")
        print(cell.key_item_id)
        # brass_key
        ```
    """

    model_config = ConfigDict(frozen=True)

    kind: Literal["normal", "secret"] = "normal"
    """`"normal"` for a door the party can see, or `"secret"` for one it has to find. A secret door is
    hidden until the party finds it with a [`Search`][osrlib.crawl.commands.Search] for secret
    doors, which sets `discovered` in the door's [`DoorState`][osrlib.crawl.dungeon.DoorState]. Until then the party
    can't open it, listen at it, or walk through it, and the player view shows the edge as a wall."""
    stuck: bool = False
    """Whether the door is stuck shut. [`OpenDoor`][osrlib.crawl.commands.OpenDoor] reveals a stuck door
    on the first try and refuses later tries. The party can force the door open with
    [`ForceDoor`][osrlib.crawl.commands.ForceDoor]. Forcing is a Strength-based roll, and it makes
    noise whether or not it works. The session refuses `ForceDoor` on a door that isn't stuck. A stuck door is stuck
    again each time it shuts, until [`DoorState.unstuck`][osrlib.crawl.dungeon.DoorState.unstuck] is true. Play sets
    that the first time the door is forced under
    [`Ruleset.forced_doors_stay_unstuck`][osrlib.core.ruleset.Ruleset.forced_doors_stay_unstuck]."""
    locked: bool = False
    """Whether the door is locked. [`OpenDoor`][osrlib.crawl.commands.OpenDoor] and
    [`ForceDoor`][osrlib.crawl.commands.ForceDoor] report a lock the first time it blocks them. Unlock it with a
    thief's [`PickLock`][osrlib.crawl.commands.PickLock], the key that `key_item_id` names, or a referee's
    [`SetDoorState`][osrlib.crawl.commands.SetDoorState]. A door that is both locked and stuck has to
    be unlocked and then forced."""
    starts_open: bool = False
    """Whether the door stands open at the start of the game. Doors that the party opens swing shut
    behind it as it walks on, but a door that starts open doesn't, because the party didn't open it.
    The party can still close it with [`CloseDoor`][osrlib.crawl.commands.CloseDoor]."""
    requires: GateSpec | None = None
    """A gate on opening the door, or `None` for a door that opens without one. A gate
    ([`GateSpec`][osrlib.crawl.gates.GateSpec]) is a condition, like carrying a key, that the
    session checks each time the party tries to open or force the door. The session checks it before
    the lock, after checking whether the door sticks. It is separate from `locked`: to open a locked door with a gate,
    the party has to unlock it and meet the gate's condition. [`PickLock`][osrlib.crawl.commands.PickLock] deals only
    with the lock, and [`SetDoorState`][osrlib.crawl.commands.SetDoorState] changes the door without
    checking the gate. The gate guards opening the door, not passing through it, so the party walks
    through a door that stands open without a check. Once the door is closed again, the gate applies
    to the next opening. A `has_item` gate on a locked door isn't a key, so the party still has to unlock the door.
    To write a key that opens the lock, set `key_item_id`."""
    key_item_id: str | None = Field(default=None, min_length=1)
    """The catalog id of the item that opens the door's lock, or `None` for a lock that has no key. Set it only on a
    door whose `locked` is true. [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] checks it against
    the equipment catalog (built-in items plus the adventure's bundled ones) and the magic-item catalog, as it checks
    a [`HasItemCondition`][osrlib.crawl.gates.HasItemCondition], and matches carried items the same way.

    While any member carries the key, [`OpenDoor`][osrlib.crawl.commands.OpenDoor] and
    [`ForceDoor`][osrlib.crawl.commands.ForceDoor] pass the lock check. The key counts in a dead member's pack too,
    as a gate's item does, so a key that rides a corpse still opens its door. When the key turns, the
    door's [`DoorState.unlocked`][osrlib.crawl.dungeon.DoorState.unlocked] becomes true, and a
    [`DoorEvent`][osrlib.crawl.events.DoorEvent] with code `exploration.door.unlocked` comes before the door's other
    event. Its `character_id` is the member who turns the key: the first member in marching order who carries it,
    when that member can act, or else the first member in marching order who can. A dead, paralysed, petrified, or
    sleeping member can't. While no member can act, the lock holds.
    Unlocking takes no extra time, and the party keeps the key. A `ForceDoor` that fails still unlocks the door,
    because the key turned before the member put a shoulder to it. A thief's
    [`PickLock`][osrlib.crawl.commands.PickLock] opens the lock whether or not the party has the key, and the gate in
    `requires` still applies after the key has turned.

    The player view and the player events never name the key. Until the party tries the door, the view of a locked
    door is the same whether or not the party carries its key, and a `PickLock` there rolls as at any locked door. A
    member who leaves the party with [`RemoveMember`][osrlib.crawl.commands.RemoveMember] can't take the key, as
    with an item a gate names."""

    wizard_lock_level: int | None = Field(default=None, ge=1, le=36)
    """The level of the caster of a *wizard lock* on the door at the start of the game, from 1 to 36, or `None` for a
    door with no wizard lock. Any door can have one, with or without `locked`.

    The OSE SRD's *wizard lock* "magically locks a door" for good. [`OpenDoor`][osrlib.crawl.commands.OpenDoor] and
    [`ForceDoor`][osrlib.crawl.commands.ForceDoor] report `exploration.door.locked`, as for an ordinary
    lock, unless a living member is a magic-using character, one whose class casts arcane spells, at least 3
    levels above this level. A thief can't pick a wizard lock, and a *knock* opens the door without ending the lock.
    The session copies the level into the door's
    [`DoorState.wizard_lock_level`][osrlib.crawl.dungeon.DoorState.wizard_lock_level] the first time play touches the
    door, so a referee's [`SetDoorState`][osrlib.crawl.commands.SetDoorState] can lift it. The player view never
    shows it until the party learns of the lock, as `DoorState.known_wizard_locked` describes."""

    @model_validator(mode="after")
    def _key_needs_a_lock(self) -> Self:
        if self.key_item_id is not None and not self.locked:
            raise ValueError(f"key_item_id {self.key_item_id!r} is set on a door that isn't locked")
        return self


class Edge(_Model):
    """One entry in a level's `edges` map: what stands on the edge between two cells.

    Put these in [`LevelSpec.edges`][osrlib.crawl.dungeon.LevelSpec.edges], keyed by
    [`edge_key`][osrlib.crawl.dungeon.edge_key]. You need entries only for edges that aren't walls,
    because an edge with no entry is a wall. Read an edge back with
    [`LevelSpec.edge`][osrlib.crawl.dungeon.LevelSpec.edge], which returns a wall for an edge with no
    entry and for the level's boundary.

    Attributes:
        kind: What stands on the edge.
        door: The door, when `kind` is `door`.

    Raises:
        ValueError: If `kind` is `door` and `door` is `None`, or `door` is set on any other kind.

    Examples:
        ```python
        from osrlib.crawl.dungeon import DoorSpec, Edge, EdgeKind

        print(Edge(kind=EdgeKind.OPEN).door)
        # None

        try:
            Edge(kind=EdgeKind.OPEN, door=DoorSpec())
        except ValueError as error:
            print("an edge carries a door spec exactly when its kind is 'door'" in str(error))
        # True
        ```
    """

    model_config = ConfigDict(frozen=True)

    kind: EdgeKind
    """Whether the edge is open, a wall, or a door."""
    door: DoorSpec | None = None
    """The door on this edge when `kind` is `door`, and `None` for every other kind."""

    @model_validator(mode="after")
    def _door_exactly_on_door_edges(self) -> Edge:
        if (self.kind is EdgeKind.DOOR) != (self.door is not None):
            raise ValueError("an edge carries a door spec exactly when its kind is 'door'")
        return self


_WALL = Edge(kind=EdgeKind.WALL)
"""The wall that `LevelSpec.edge` returns for an edge with no entry. `Edge` is frozen, so every caller can share it."""


class TransitionSpec(_Model):
    """A way from one cell to another: stairs, a trapdoor, a chute, or a passage.

    Transitions belong to a level, in
    [`LevelSpec.transitions`][osrlib.crawl.dungeon.LevelSpec.transitions], not to an area. They join
    the levels of a dungeon, and they join two dungeons when one points at the other's id. Each
    transition stands on a cell and moves the party to `to_position`, facing `to_facing`.
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] checks that the cell it stands on
    and the cell it leads to are both on their levels' grids.

    The party takes stairs, a trapdoor, or a chute with
    [`UseStairs`][osrlib.crawl.commands.UseStairs]. The party walks through a passage instead. A
    passage stands on one `side` of its cell, and a [`MoveParty`][osrlib.crawl.commands.MoveParty]
    from that cell in that direction moves the party to the passage's destination. That side of the
    cell is a wall in the level's `edges`. The cell one step across the wall is the passage's *far
    cell*, which has walls on every side and belongs to no area. Use a passage where a map shows two
    cells side by side that the adventure can't put side by side, like the floors of two levels that
    meet, or two halves of one map that you lay out apart.

    A transition leads one way only, and osrlib doesn't add the way back. Stairs the party can climb
    back up are two transitions, one on each level, each pointing at the other. Leave out the second
    one and you have a chute: the session refuses [`UseStairs`][osrlib.crawl.commands.UseStairs]
    at the bottom, because no transition stands on the arrival cell. A passage's way back is a second
    passage. It stands on the first passage's destination cell, on the side opposite the first
    passage's `to_facing`. Its destination is the first passage's cell, and its `to_facing` is
    opposite the first passage's `side`.

    Attributes:
        kind: Which kind of connection this is.
        position: The cell it stands on.
        side: The side of that cell a passage stands on, for a passage only.
        to_dungeon_id: The dungeon the party arrives in.
        to_level_number: The level the party arrives on.
        to_position: The cell the party arrives at.
        to_facing: The direction the party faces on arrival.
        requires: A condition the party has to meet to take it.
        hidden: Whether the party has to find it before it can see or use it.

    Raises:
        ValueError: If `kind` is `"passage"` and `side` is `None`, or if `side` is set on any other
            kind.

    Examples:
        Stairs between two levels, one transition on each level:

        ```python
        from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
        from osrlib.crawl.dungeon import Direction, DungeonSpec, LevelSpec, TransitionSpec
        from osrlib.data import load_equipment, load_monsters

        down = TransitionSpec(
            kind="stairs_down",
            position=(0, 0),
            to_dungeon_id="crypt",
            to_level_number=2,
            to_position=(1, 1),
            to_facing=Direction.SOUTH,
        )
        up = TransitionSpec(
            kind="stairs_up",
            position=(1, 1),
            to_dungeon_id="crypt",
            to_level_number=1,
            to_position=(0, 0),
            to_facing=Direction.NORTH,
        )
        top = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), transitions=(down,))
        bottom = LevelSpec(number=2, width=2, height=2, transitions=(up,))
        crypt = DungeonSpec(id="crypt", levels=(top, bottom))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        validate_adventure(adventure, load_monsters(), load_equipment())

        print(crypt.level(2).transition_at((1, 1)).to_level_number)
        # 1
        ```
    """

    model_config = ConfigDict(frozen=True)

    kind: Literal["stairs_up", "stairs_down", "trapdoor", "chute", "passage"]
    """What the party sees and uses: `"stairs_up"`, `"stairs_down"`, `"trapdoor"`, `"chute"`, or
    `"passage"`. The first four kinds all work the same way: the party takes them with
    [`UseStairs`][osrlib.crawl.commands.UseStairs], the destination fields set where it goes, and the
    session reports the kind on the arrival event, so you can describe it. The party crosses a
    `"passage"` by walking across its `side` instead."""
    position: Position
    """The cell on this level where the transition stands. The party has to stand here to use it
    with [`UseStairs`][osrlib.crawl.commands.UseStairs] or to cross it as a passage. In a trap's
    [`TrapEffect.transition`][osrlib.crawl.dungeon.TrapEffect.transition], the session doesn't read
    it, because the trap moves the party from the cell where it springs."""
    side: Direction | None = None
    """The side of `position` that a passage stands on, and `None` for every other kind. A
    [`MoveParty`][osrlib.crawl.commands.MoveParty] from `position` in this direction crosses the
    passage. A passage without a side raises `ValueError` when you construct it, and so does a
    transition of any other kind with one."""
    to_dungeon_id: str
    """The id of the dungeon the party arrives in. It is usually the dungeon this level is in. Set
    it to another dungeon of the adventure to join the two."""
    to_level_number: int = Field(ge=1)
    """The number of the level the party arrives on, 1 or more."""
    to_position: Position
    """The cell the party arrives at, on the destination level's grid."""
    to_facing: Direction
    """The direction the party faces on arrival. Draw the party's view facing this way."""
    requires: GateSpec | None = None
    """A gate on taking the transition, or `None` for one with no gate.

    [`UseStairs`][osrlib.crawl.commands.UseStairs], or [`MoveParty`][osrlib.crawl.commands.MoveParty]
    for a passage, checks the gate after the command's other checks and before the party moves. A
    gate that takes an item takes it then, as the party crosses. When the party changes level or
    dungeon, the gate's `success` text goes on the arrival's
    [`LocationEnteredEvent`][osrlib.crawl.events.LocationEnteredEvent]. For a transition to another
    cell of the same level, it goes on the [`PartyMovedEvent`][osrlib.crawl.events.PartyMovedEvent]
    for the landing cell.

    A transition in a [`TrapEffect`][osrlib.crawl.dungeon.TrapEffect] can't have a gate, because a
    trap moves the party by force and the party attempts nothing. `TrapEffect` raises `ValueError`
    for one that does."""
    hidden: bool = False
    """Whether the party has to find the transition before it can see or use it, such as a trapdoor under a rug or a
    shaft behind a panel. `False`, the default, is a transition the party sees as soon as it knows the cell.

    Until the party finds a hidden transition, the player view leaves it out of
    [`ExploredLevelView.transitions`][osrlib.crawl.views.ExploredLevelView.transitions] and shows a hidden passage's
    side as a wall. [`UseStairs`][osrlib.crawl.commands.UseStairs] on its cell, and a
    [`MoveParty`][osrlib.crawl.commands.MoveParty] across a hidden passage's side, get the rejection that the same cell
    with no transition gets. The party finds it with a [`Search`][osrlib.crawl.commands.Search] for `secret_doors` on
    its cell, the search that finds a secret door. The referee's
    [`SetHiddenState`][osrlib.crawl.commands.SetHiddenState] sets it found, or hidden again, and a trigger can do the
    same, so stairs can appear when the party turns a statue. Once found, it is an ordinary transition, and its
    `requires` gate applies as before. A gate and this field are separate: a portcullis the party can see is gated
    and not hidden.

    Each transition is one end of a way between two cells, so set this field on each end you want hidden. A party that
    arrives on this transition's cell by a transition that this one leads back to has used it, so it is found then.
    A party that a trap's slide or a referee's [`PlaceParty`][osrlib.crawl.commands.PlaceParty] puts on the cell
    hasn't, and it stays hidden.

    The player view never shows this field. A hidden transition can't share its cell with another stairs, trapdoor,
    or chute, because the party couldn't tell which one a search found, and
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports one that does. A transition in a
    [`TrapEffect`][osrlib.crawl.dungeon.TrapEffect] can't be hidden, and `TrapEffect` raises `ValueError` for one that
    is."""

    @model_validator(mode="after")
    def _side_exactly_on_passages(self) -> TransitionSpec:
        if (self.kind == "passage") != (self.side is not None):
            raise ValueError("a transition names a side exactly when its kind is 'passage'")
        return self


_LASTING_MODIFIER_KINDS = ("attack_bonus", "damage_bonus", "save_bonus", "ac_bonus", "strength_set")
"""The modifier kinds a `LastingModifier` takes: the numbers the rules read off a party member at every roll."""

_LASTING_MODIFIER_LIMIT = 20
"""The most a lasting modifier adds or takes away, the span of the die it changes."""


class LastingModifier(_Model):
    """A bonus or a penalty that a hazard lays on a member and that stays with them, such as an idol's curse.

    Put one in the [`modifier`][osrlib.crawl.dungeon.TrapEffect.modifier] of a
    [`TrapEffect`][osrlib.crawl.dungeon.TrapEffect]. A trap that springs lays it, and so does an
    [`ApplyHazard`][osrlib.crawl.commands.ApplyHazard] consequence. It lasts for its duration, or until something
    lifts it when it has none. A [`LiftModifier`][osrlib.crawl.commands.LiftModifier] consequence that names its `id`
    lifts it, so a shrine can remove what an idol laid. An
    [`EffectActiveCondition`][osrlib.crawl.gates.EffectActiveCondition] whose `kind` is the `id` holds while a member
    carries it.

    A member carries a modifier once. When the same `id` is laid on them again, the new one replaces the old one and
    its duration starts over. *Dispel magic* doesn't end it, and *remove curse* ends only one with
    [`curse`][osrlib.crawl.dungeon.LastingModifier.curse] set, because the adventure states what does.

    The players see that the member carries it, its `label`, and its `modifiers` in
    [`PlayerView.effects`][osrlib.crawl.views.PlayerView.effects], and a
    [`LastingModifierEvent`][osrlib.crawl.events.LastingModifierEvent] tells them when it's laid, lifted, or over. They
    never see the `id`.

    Raises:
        ValueError: If a duration is a unit with no length, a length with no unit, or both dice and a fixed amount, if
            `duration_dice` can roll below 1, or if an entry of `modifiers` isn't one that a member's rolls can use, as
            `modifiers` describes.
        ContentValidationError: If `duration_dice` isn't a valid dice expression.

    Examples:
        ```python
        from osrlib.core.effects import ModifierSpec
        from osrlib.crawl.dungeon import LastingModifier

        curse = LastingModifier(
            id="idol_curse",
            label="The idol's curse: -2 to hit",
            modifiers=(ModifierSpec(kind="attack_bonus", value=-2),),
        )
        print(curse.duration_unit)  # it lasts until something lifts it
        # None
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    """The name the adventure gives the modifier, such as `"idol_curse"`. `LiftModifier.modifier_id` and
    `EffectActiveCondition.kind` refer to it. Two hazards that lay the same `id` lay the same modifier, so one lift
    removes either. It's never shown to the players."""
    label: str = Field(min_length=1)
    """What the players read beside the member who carries it, such as `"The idol's curse"`."""
    modifiers: tuple[ModifierSpec, ...] = Field(min_length=1)
    """What it does, at least one [`ModifierSpec`][osrlib.core.effects.ModifierSpec]. The kinds are `attack_bonus`,
    `damage_bonus`, `save_bonus`, and `ac_bonus`, each with a `value` from -20 to 20 that isn't 0, and `strength_set`,
    whose `value` is the Strength score the member has while it lasts. When several set the member's Strength, the one
    laid earliest applies, whatever its score, and laying an `id` again counts as laying it then. A negative bonus is a
    penalty: -2 on `attack_bonus` is -2 to hit, and -2 on `ac_bonus` makes the member easier to hit. A `save_bonus` can
    name the `save_categories` it covers, each a [`SaveCategory`][osrlib.core.combat.SaveCategory] value, or an
    `element`, an [`Element`][osrlib.core.monsters.Element] value. The saves that traps and hazards call for have no
    element, so a bonus with an `element` never counts for them. Every other field of the `ModifierSpec` stays at its
    default, because the rules don't read it for these kinds.

    A lasting modifier counts as a spell's does: of all the bonuses a member has from spells and lasting modifiers for
    one kind of roll, only the largest counts, and so for the penalties."""
    duration_unit: TimeUnit | None = None
    """The unit the duration counts in: rounds, turns, or days. Leave the three duration fields unset for a modifier
    that lasts until something lifts it."""
    duration_amount: int | None = Field(default=None, ge=1)
    """How long it lasts, as a fixed number of `duration_unit`. Set this or `duration_dice`, not both."""
    duration_dice: str | None = None
    """How long it lasts, as a dice expression that can't roll below 1. The session rolls it on the effects stream for
    each member the modifier is laid on."""
    curse: bool = False
    """Whether *remove curse* lifts it, from a caster, a scroll, or the temple. `False`, the default, is a modifier the
    spell doesn't touch, so only its duration or a [`LiftModifier`][osrlib.crawl.commands.LiftModifier] ends it. Set it
    for a curse the party can take to any cleric of high enough level.

    One cast lifts everything the spell can lift from its target: each of these curses, and the curse of each cursed
    item. A cast for a member who carries one has [`manual`][osrlib.core.events.SpellCastEvent.manual] set to `False`,
    and the temple sells the service for them. The players aren't told that a modifier is a curse, so say it in the
    `label`."""

    @field_validator("duration_dice")
    @classmethod
    def _dice_must_give_a_length(cls, value: str | None) -> str | None:
        if value is not None and _lowest_total(parse(value)) < 1:
            raise ValueError(f"a lasting modifier's duration dice can't roll below 1, got {value!r}")
        return value

    @field_validator("modifiers")
    @classmethod
    def _modifiers_must_count(cls, value: tuple[ModifierSpec, ...]) -> tuple[ModifierSpec, ...]:
        for spec in value:
            if spec.kind not in _LASTING_MODIFIER_KINDS:
                raise ValueError(f"a lasting modifier's kind is one of {_LASTING_MODIFIER_KINDS}, got {spec.kind!r}")
            if spec.kind != "strength_set" and not 1 <= abs(spec.value) <= _LASTING_MODIFIER_LIMIT:
                raise ValueError(
                    f"a lasting modifier's value is from -{_LASTING_MODIFIER_LIMIT} to {_LASTING_MODIFIER_LIMIT} "
                    f"and isn't 0, got {spec.value}"
                )
            if spec.dice is not None or spec.versus_other_alignment or spec.melee_only or spec.from_item:
                raise ValueError(
                    "a lasting modifier has no dice and isn't narrowed to melee or an alignment or marked as an item's"
                )
            if (spec.element is not None or spec.save_categories) and spec.kind != "save_bonus":
                raise ValueError("only a save_bonus is narrowed to an element or to save categories")
            if spec.element is not None and spec.element not in tuple(Element):
                raise ValueError(f"unknown element {spec.element!r}")
            unknown = [category for category in spec.save_categories if category not in tuple(SaveCategory)]
            if unknown:
                raise ValueError(f"unknown save categories {unknown}")
        return value

    @model_validator(mode="after")
    def _duration_is_whole(self) -> LastingModifier:
        if self.duration_amount is not None and self.duration_dice is not None:
            raise ValueError("a lasting modifier's duration is dice or a fixed amount, not both")
        if (self.duration_amount is not None or self.duration_dice is not None) != (self.duration_unit is not None):
            raise ValueError("a lasting modifier's duration needs a unit and either dice or a fixed amount")
        return self


class TrapEffect(_Model):
    """What a trap does when it springs, or what an adventure's hazard does.

    Put one in the `effect` of a [`TrapSpec`][osrlib.crawl.dungeon.TrapSpec], which sets when the
    trap springs and whom it hits, or in the `effect` of an
    [`ApplyHazard`][osrlib.crawl.commands.ApplyHazard] consequence, which a trigger applies. The fields combine: a dart
    trap deals damage, a pit deals falling
    damage and can add a condition, and a poison gas trap calls for a saving throw and kills by poison on a
    failure.
    For a trap that your own code resolves, leave the other fields unset and describe the trap in
    `manual`.

    The session rolls a trap's damage, saves, and falls on its exploration stream. It makes no attack
    roll for a trap, so the damage always applies unless a save reduces it.

    A passed save always spares the victim from `kills`, from `condition`, and from `modifier`, whatever the save's
    `on_save` is, because B/X has no half death or half blindness. `on_save` affects only
    the damage: `"negates"` spares the victim from all of it, and `"half"` halves it.

    Attributes:
        damage_dice: The damage the trap deals.
        volley_dice: The number of projectiles, for a trap that fires several.
        save: The saving throw the victim rolls.
        kills: Whether the trap kills a victim who fails the save.
        poison: Whether the trap's kill is a death by poison.
        condition: A condition a failed save inflicts.
        condition_duration_dice: The condition's duration, rolled.
        condition_duration_amount: The condition's duration, fixed.
        condition_duration_unit: The unit the duration counts in.
        modifier: A bonus or a penalty a failed save leaves on the victim.
        fall_feet: How far the victim falls.
        transition: Where the trap moves the party.
        manual: A description of a trap your own code resolves.

    Raises:
        ContentValidationError: If `damage_dice`, `volley_dice`, or `condition_duration_dice` is not
            a valid dice expression.
        ValueError: If a duration field is set without a `condition`, if the duration isn't whole,
            if `volley_dice` is set without `damage_dice`, if `poison` is set without `kills`, or if
            `transition` has a gate. A whole
            duration is `condition_duration_unit` with exactly one of `condition_duration_dice` and
            `condition_duration_amount`.

    Examples:
        ```python
        from osrlib.core.combat import SaveCategory
        from osrlib.core.spells import SaveSpec
        from osrlib.crawl.dungeon import TrapEffect

        # A dart trap: 1d6 darts, each for 1d4.
        darts = TrapEffect(damage_dice="1d4", volley_dice="1d6", save=SaveSpec(category=SaveCategory.WANDS))
        print(darts.kills)
        # False
        ```
    """

    model_config = ConfigDict(frozen=True)

    damage_dice: str | None = None
    """The damage the trap deals, as a dice expression like `"1d6"`, or `None` for a trap that deals
    none. With `volley_dice` set, it is the damage of each projectile. The model checks the
    expression when you construct it, so a malformed one fails then, not when the trap springs."""
    volley_dice: str | None = None
    """How many projectiles the trap fires, as a dice expression, or `None` for a trap that fires one
    or none. Use it for a dart trap: `volley_dice="1d6"` with `damage_dice="1d4"` fires 1d6 darts
    and rolls 1d4 damage for each. There's no dice expression for "roll this many times that much",
    so a volley uses two fields. Set it only with `damage_dice`."""
    save: SaveSpec | None = None
    """The saving throw the victim rolls, or `None` for a trap that allows none. Its `category` is the
    saving throw to roll, and its `on_save` sets what a passed save does to the damage:
    `"negates"` spares the victim from all of it, and `"half"` halves both the `damage_dice` damage
    and the falling damage, rounding down. A passed save always spares the victim from `kills`,
    `condition`, and `modifier`."""
    kills: bool = False
    """Whether the trap kills a victim who fails the save, like a poison gas trap. A victim who
    passes the save survives, whatever `on_save` is. With no `save`, the trap kills every victim.
    Set `poison` as well when the trap kills by poison."""
    poison: bool = False
    """Whether the trap's kill is a death by poison, such as the OSE SRD's poison gas and poisoned
    needle, or `False` for any other kill, such as a death ray. The save versus death covers both, so
    the save's category doesn't say which. *Neutralize poison* revives a character who died of
    poison within ten rounds and no one else, so set this for every trap that kills with poison.
    The victim's [`DeathEvent`][osrlib.core.events.DeathEvent] reports it in its `poison` field,
    which the players see. Set it only with `kills`: damage from a trap is a death by damage."""
    condition: Condition | None = None
    """A condition the trap gives a victim who fails the save, like blindness, or `None`. A victim who
    passes the save doesn't get it. With no `save`, every victim gets it. Use `kills=True` for a lethal trap.
    A `condition` of `Condition.DEAD` also resolves as `kills=True`, ignoring any condition duration."""
    condition_duration_dice: str | None = None
    """The condition's duration as a dice expression, for a duration that varies. Set this or
    `condition_duration_amount`, not both, together with `condition_duration_unit` and a `condition`.
    The session rolls it on the effects stream when the condition takes hold."""
    condition_duration_amount: int | None = None
    """The condition's duration as a fixed number, for a duration that doesn't vary. Set this or
    `condition_duration_dice`, not both, together with `condition_duration_unit` and a
    `condition`."""
    condition_duration_unit: TimeUnit | None = None
    """The unit the duration counts in: rounds, turns, or days. Set it together with
    `condition_duration_dice` or `condition_duration_amount`. Leave the three duration fields unset
    for a condition that lasts until something removes it. The model raises `ValueError` when you
    construct it with a unit and no length, or a length and no unit."""
    fall_feet: Annotated[int, Field(le=_MAX_FALL_FEET)] | None = None
    """How far the victim falls, in feet, or `None` for a trap with no fall, like a pit's depth, at most 9,999 feet,
    the longest fall the dice can roll. The
    fall deals 1d6 damage for each full 10 feet, the OSE SRD's falling rule, as
    [`falling_damage`][osrlib.core.combat.falling_damage] rolls it. That damage is separate from
    `damage_dice`, and a `"half"` save halves it too."""
    transition: TransitionSpec | None = None
    """Where the trap moves the party, or `None` for a trap that moves no one. Use it for a chute
    that slides the party to another cell or level. The party has one location, so the trap moves
    the whole party or no one. With a `save`, it moves the party when at least one victim fails
    the save, and leaves the party on the trapped cell when every victim passes. With no `save`,
    it always moves the party. The transition can't have a `requires` gate, because the party
    doesn't choose to take it. The session moves the party to `to_position` from the cell where the
    trap springs, so it doesn't read the transition's `position`. Set `position` to a cell the trap
    covers. [`validate_adventure`][osrlib.crawl.adventure.validate_adventure]
    checks it as it checks a level's transitions: it has to stand on the grid of the trap's level and
    lead to a cell on the grid of a level that exists. It also reports a transition whose `kind` is
    `"passage"`."""
    modifier: LastingModifier | None = None
    """A bonus or a penalty that stays with a victim who fails the save, such as an idol's curse, or `None`. A victim
    who passes the save doesn't get it. With no `save`, every victim gets it. A victim the effect kills doesn't. It
    has a duration of its own, apart from the condition's. See
    [`LastingModifier`][osrlib.crawl.dungeon.LastingModifier]."""
    manual: str | None = None
    """A description of a trap your own code resolves, or `None`. osrlib never reads it. Use it for a
    trap whose effect is the referee's call rather than a die roll."""

    @field_validator("damage_dice", "volley_dice", "condition_duration_dice")
    @classmethod
    def _dice_must_parse(cls, value: str | None) -> str | None:
        if value is not None:
            parse(value)
        return value

    @model_validator(mode="after")
    def _condition_duration_is_whole(self) -> TrapEffect:
        has_length = self.condition_duration_dice is not None or self.condition_duration_amount is not None
        has_duration = has_length or self.condition_duration_unit is not None
        if has_duration and self.condition is None:
            raise ValueError("a condition duration needs a condition")
        if self.condition_duration_dice is not None and self.condition_duration_amount is not None:
            raise ValueError("a condition duration is dice or a fixed amount, not both")
        if has_length != (self.condition_duration_unit is not None):
            raise ValueError("a condition duration needs a unit and either dice or a fixed amount")
        if self.volley_dice is not None and self.damage_dice is None:
            raise ValueError("a volley needs per-projectile damage dice")
        if self.poison and not self.kills:
            raise ValueError("poison marks a trap's kill, so it needs kills=True")
        if self.transition is not None and self.transition.requires is not None:
            # The chute moves the party by force. The party never attempts it, so
            # there is no attempt for a gate to guard.
            raise ValueError("a trap effect's transition never gates: it is a forced relocation, not an attempt")
        if self.transition is not None and self.transition.hidden:
            raise ValueError("a trap effect's transition is never hidden: the party doesn't look for it")
        return self


class TrapSpec(_Model):
    """A trap: when it springs, what it does, and whom it hits.

    A trap can be in two places, and its `kind` sets which. A room trap goes on an
    [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec] and covers the whole area. A treasure trap goes on a
    [`FeatureSpec`][osrlib.crawl.dungeon.FeatureSpec]: a cache, which it guards, or a `custom` feature the players can
    work, such as an idol that stings the hand that turns it. Each of the two models accepts only one kind of trap.

    A trap doesn't always spring. Each time the party does the thing that springs it, the session
    rolls a d6, and the trap springs on a roll equal to or under its `chance_in_six`. The default, 2, is
    the OSE SRD's 2-in-6 rule. A trap that has sprung never springs again, unless it `resets` or a
    referee arms it again with [`SetTrapState`][osrlib.crawl.commands.SetTrapState]. The party can find a
    trap before it springs:
    a room trap with a [`Search`][osrlib.crawl.commands.Search] for room traps, and a treasure trap with a thief's
    [`InspectTreasure`][osrlib.crawl.commands.InspectTreasure]. A room trap that the party has found
    no longer springs, so the party walks around it. For a treasure trap that the party has found,
    the session still rolls when the party opens the cache, until a thief takes it out with
    [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap]. A thief inspects only a cache, so the trap on a
    `custom` feature can't be found or removed that way. Only a referee disarms it or a room trap, with
    `SetTrapState`.

    The traps you write are the only traps in the game. Treasure the session rolls is never trapped.

    Attributes:
        kind: Whether this is a room trap or a treasure trap.
        trigger: The action that springs it.
        effect: What it does when it springs.
        affects: Whom it hits.
        chance_in_six: The chance, in six, that it springs each time the party triggers it.
        resets: Whether a room trap arms itself again after it springs.
        sprung_text: What the players read when it springs.
        found_text: What the players read when a search or an inspection finds it.

    Raises:
        ValueError: If `kind` is `"treasure"` and `trigger` is not `"open"`, or if `kind` is `"treasure"`
            and `resets` is true.

    Examples:
        ```python
        from osrlib.core.combat import SaveCategory
        from osrlib.core.spells import SaveSpec
        from osrlib.crawl.dungeon import AreaSpec, FeatureSpec, TrapEffect, TrapSpec

        # Poison gas fills the room when the party walks in: every member saves or dies.
        gas = TrapSpec(
            kind="room",
            trigger="enter",
            affects="party",
            effect=TrapEffect(kills=True, poison=True, save=SaveSpec(category=SaveCategory.DEATH)),
        )
        tomb = AreaSpec(id="tomb", cells=((2, 0),), trap=gas)

        # A needle in the lock of a chest.
        needle = TrapSpec(kind="treasure", trigger="open", effect=TrapEffect(damage_dice="1d4"))
        chest = FeatureSpec(id="chest", kind="treasure_cache", trap=needle)

        # A pressure plate that drops a stone block on whoever steps on it, every time, on a 1 in 6.
        stone = TrapEffect(damage_dice="1d6")
        block = TrapSpec(kind="room", trigger="enter", chance_in_six=1, resets=True, effect=stone)
        landing = AreaSpec(id="landing", cells=((4, 0),), trap=block)

        # A portcullis that drops on the leader when the party walks out of the gatehouse.
        portcullis = TrapSpec(kind="room", trigger="leave", effect=TrapEffect(damage_dice="3d6"))
        gatehouse = AreaSpec(id="gatehouse", cells=((5, 0), (6, 0)), trap=portcullis)

        try:
            AreaSpec(id="vault", cells=((3, 0),), trap=needle)
        except ValueError as error:
            print("non-room trap" in str(error))
        # True
        ```
    """

    model_config = ConfigDict(frozen=True)

    kind: Literal["room", "treasure"]
    """`"room"` for a trap over an area, or `"treasure"` for a trap on a cache or a `custom` feature.
    [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec] accepts only room traps, and
    [`FeatureSpec`][osrlib.crawl.dungeon.FeatureSpec] accepts only treasure traps."""
    trigger: Literal["enter", "open", "leave"]
    """The action that springs the trap.

    - `"enter"`: the party moves into a cell of the trapped area. The session rolls for the trap on
      every move into one of its cells, including moves within the area, until it springs or the
      party finds it.
    - `"leave"` on a room trap: the party steps from a cell of the area to a cell outside it, like a
      portcullis that drops behind a party on its way out. The session rolls before the step resolves,
      so a spring that drops the party down a chute, leaves no one standing, or leaves the party unable
      to walk (a member paralysed or asleep) cancels the step. A step between two cells of the area rolls
      nothing. A [`MoveParty`][osrlib.crawl.commands.MoveParty] step counts, and so do a walk through a
      passage out of the area, a climb by [`UseStairs`][osrlib.crawl.commands.UseStairs] from a cell of
      the area, and the move back out of a keyed area after the party evades its monsters. A trap's slide
      and a referee's [`PlaceParty`][osrlib.crawl.commands.PlaceParty] don't. The spring hits the first living member
      in marching order. The OSE SRD doesn't describe such a trap, so this is osrlib's reading. The
      party can find it only with a [`Search`][osrlib.crawl.commands.Search] from a cell inside its
      area, and the player view shows its state on the area alone, never on an edge.
    - `"open"` on a room trap: the party opens or forces a door on an edge of one of the area's
      cells, from either side, like a blade that drops when the door swings.
    - `"open"` on a treasure trap: the party opens the cache with
      [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure], or does any of the acts of a `custom` feature with
      [`UseFeature`][osrlib.crawl.commands.UseFeature].

    A treasure trap has to use `"open"`, because there is nothing to walk into or out of on a cache."""
    effect: TrapEffect
    """What the trap does once it springs. See [`TrapEffect`][osrlib.crawl.dungeon.TrapEffect]."""
    affects: Literal["triggerer", "party"] = "triggerer"
    """Whom the effect hits. `"party"` hits every living member, like poison gas filling a room.
    `"triggerer"`, the default, hits one character: the member named in the
    [`ForceDoor`][osrlib.crawl.commands.ForceDoor] or [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure]
    that sprang it, the member who acted in a [`UseFeature`][osrlib.crawl.commands.UseFeature], the thief whose
    [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap] failed, or otherwise the first living member in
    marching order."""
    chance_in_six: int = Field(default=2, ge=1, le=6)
    """The chance, in six, that the trap springs each time the party does the thing that triggers it. The
    session rolls a d6, and the trap springs on a roll equal to or under this number. The default, 2, is the
    OSE SRD's rule: "there is a 2-in-6 chance of the trap being sprung". Write the adventure's own odds
    here, like 1 for a trap that springs on a 1 in 6, or 6 for one that always springs. The session
    throws the die at every chance, 6 included. The referee's
    [`DetectionRolledEvent`][osrlib.crawl.events.DetectionRolledEvent] for the spring roll carries this
    number as its `chance`. The player view and the player events never show it."""
    resets: bool = False
    """Whether a room trap arms itself again after it springs, like a pit whose lid swings shut or a
    blade that swings back into its slot. A trap that resets rolls again the next time the party
    triggers it, and every time after, until the party finds it with a
    [`Search`][osrlib.crawl.commands.Search] or a referee's [`SetTrapState`][osrlib.crawl.commands.SetTrapState]
    disarms or springs it. Once it has gone off, the party knows it is there, so the player view shows its
    `trap_state` as `"sprung"`, as it does for a trap that doesn't reset. The party can still search for it,
    and a found room trap never springs, whether or not it resets. A trap rolls at most once in one command, so a
    resetting trap whose chute lands the party back in its own area springs once for that command. The default,
    `False`, is a trap that springs once.

    Only a room trap can reset. The party empties a cache the first time it opens it, so a treasure trap
    has no next opening to spring on, and a treasure trap with `resets` set is refused. For a `custom` feature that
    strikes every time it's worked, write a repeatable trigger with an
    [`ApplyHazard`][osrlib.crawl.commands.ApplyHazard] consequence instead of a trap. The player view
    and the player events never show this field."""
    sprung_text: str = ""
    """What the players read when the trap springs, such as "The flagstone tips, and the floor is gone." The
    [`TrapEvent`][osrlib.crawl.events.TrapEvent] at `exploration.trap.sprung` has it in `narrative`. Write what
    happens whoever is hit and whatever they roll, because the text comes before the saving throw and the damage.
    Empty means you wrote none."""
    found_text: str = ""
    """What the players read when a [`Search`][osrlib.crawl.commands.Search] or an
    [`InspectTreasure`][osrlib.crawl.commands.InspectTreasure] finds the trap, such as "A hair-thin wire crosses the
    third step." The [`TrapEvent`][osrlib.crawl.events.TrapEvent] at `exploration.trap.found` has it in `narrative`.
    Empty means you wrote none. [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] refuses one on a
    `custom` feature's trap, because nobody can find that trap.

    To change what the area or the feature reads as from then on, give it a
    [`DescriptionVariant`][osrlib.crawl.dungeon.DescriptionVariant] with a
    [`TrapStateCondition`][osrlib.crawl.gates.TrapStateCondition]."""

    @model_validator(mode="after")
    def _treasure_traps_spring_on_open(self) -> TrapSpec:
        if self.kind == "treasure" and self.trigger != "open":
            raise ValueError("a treasure trap springs on open; a cache has nothing to enter or leave")
        if self.kind == "treasure" and self.resets:
            raise ValueError("only a room trap can reset; a treasure trap guards one opening of its cache")
        return self


class ValuableSpec(_Model):
    """A gem or piece of jewellery that you place in a cache by hand.

    Use it when the treasure is a particular thing with a name, not one of the gems the session
    rolls on the treasure tables. Put it in the `valuables` of a [`FeatureSpec`][osrlib.crawl.dungeon.FeatureSpec].
    When the party empties the cache with [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure], the
    session turns it into a [`ValuableInstance`][osrlib.core.items.ValuableInstance] with an id.

    Give it an `id` when the adventure has to name the piece later: a trigger that fires when the party takes it, a
    gate or a condition that holds while the party carries it, or a removal that takes it from whoever has it.

    Attributes:
        id: The id you give the piece, so a trigger, a condition, or a removal can name it. Empty for a piece nothing
            names.
        kind: Whether it is a gem or jewellery.
        name: The name the party sees.
        phrase: What to call it in the middle of a sentence, if osrlib can't make that from `name`.
        value_gp: What it is worth, in gold pieces.
        weight_coins: What it weighs, in coins.

    Examples:
        ```python
        from osrlib.crawl.dungeon import FeatureSpec, ValuableSpec

        chest = FeatureSpec(
            id="abbot_chest",
            kind="treasure_cache",
            valuables=(ValuableSpec(kind="jewellery", name="The abbot's seal ring", value_gp=900),),
        )
        print(chest.valuables[0].value_gp)
        # 900
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: str = ""
    """The id you give the piece, like `"abbot_seal_ring"`, so the adventure can name it. Leave it empty, the default,
    for a piece that nothing in the adventure names.

    The `item_id` of an [`ItemAcquiredPattern`][osrlib.crawl.triggers.ItemAcquiredPattern], a
    [`HasItemCondition`][osrlib.crawl.gates.HasItemCondition], and a [`RemoveItem`][osrlib.crawl.commands.RemoveItem]
    accepts it as it accepts an item's catalog id. When the party takes the piece, the
    [`ValuableInstance`][osrlib.core.items.ValuableInstance] a member then carries keeps the id in
    [`authored_id`][osrlib.core.items.ValuableInstance.authored_id], through every give, drop, pick-up, and save, so the
    pattern matches the take, the condition holds while a member carries the piece, and the removal finds it. Selling
    the piece, a removal, or a gate that takes it as its toll ends that.

    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] checks that no other valuable in the adventure has
    the same id, placed or granted by a [`GrantValuable`][osrlib.crawl.commands.GrantValuable], that no item in the
    equipment catalog (the built-in items plus the adventure's bundled ones) or the magic-item catalog has it, and
    that it isn't shaped like an instance id the session gives out, such as `"valuable-0002"`, so one id names one
    thing. In play the id names the valuable and nothing else: a condition, a
    pattern, or a removal that names it looks only at valuables, so an item with the same catalog id that a member
    brings in, such as gear another adventure bundled, doesn't satisfy the condition, isn't taken as a toll or by the
    removal, and doesn't match the pattern. A piece in a [`ContentPack`][osrlib.crawl.content_pack.ContentPack]
    keeps its id, and the checks apply to it once you copy it into an adventure."""
    kind: Literal["gem", "jewellery"]
    """Whether the valuable is a gem or jewellery. No rule in osrlib depends on it. Use it for display,
    and for any rule you apply to one kind and not the other."""
    name: str = ""
    """The name the party sees, like `"The abbot's seal ring"`. Leave it empty for an unnamed
    valuable, like the ones the session rolls on the treasure tables."""
    phrase: str = ""
    """What to call the piece in the middle of a sentence, with its article and its case, like
    `"a silver altar candlestick"`, `"the abbot's seal ring"`, or `"Ossor's Eye"`. A client shows `name` in a list,
    such as an inventory row, and words a sentence, such as "Wren takes the abbot's seal ring.", with the phrase that
    [`PlayerView.valuable_phrases`][osrlib.crawl.views.PlayerView.valuable_phrases] gives.

    Leave it empty, and osrlib makes the phrase from `name`, as for a common noun. A name whose first word is "the",
    "a", or "an" has that word in lowercase, so `"The abbot's seal ring"` reads `"the abbot's seal ring"`. Any other
    name has its first character in lowercase and "an" or "a" in front, by its first letter, so
    `"Silver altar candlestick"` reads `"a silver altar candlestick"`. Set the phrase when the piece has a proper name,
    like `"Ossor's Eye"`, when it takes "the", like `"the Prior's chain of office"`, or when its first letter doesn't
    give its article, like `"a unicorn-horn cup"`. A phrase that's only whitespace counts as empty, and the view
    leaves out any spaces around a name or a phrase.

    Only a piece with a name of its own has a phrase in the view. A piece whose `name` is empty, is only whitespace,
    or is the name treasure generation gives its kind, `"Gem"` for a gem or `"Jewellery"` for a piece of jewellery,
    is named by its kind, whatever `phrase` holds."""
    value_gp: int = Field(ge=0)
    """What the valuable is worth in gold pieces. It sells for this much in town, and it is worth
    this much experience to the party."""
    weight_coins: int = Field(default=0, ge=0)
    """What the valuable weighs, in coins, for encumbrance. The default, 0, makes it weightless, as
    a gem usually is."""


class AreaTreasureSpec(_Model):
    """Treasure the session rolls for an area, with no monster guarding it.

    Put one on an [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec] when you want the room to contain treasure
    but don't want to choose it. The session rolls it the first time the party enters the area, and
    puts the result on the cell where the party entered, as a
    [`GeneratedCache`][osrlib.crawl.dungeon.GeneratedCache]. The party takes it with
    [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure]. If the roll comes up empty, the session
    puts nothing down. Rolled treasure is never trapped. To trap treasure, write a
    [`FeatureSpec`][osrlib.crawl.dungeon.FeatureSpec] with a trap.

    When the treasure belongs to the monsters in the room, use the `hoard` flag of the area's
    [`KeyedEncounter`][osrlib.crawl.dungeon.KeyedEncounter] instead. The session then rolls the
    monsters' lair treasure.

    Attributes:
        letters: The treasure type letters to roll.
        unguarded: Whether to roll on the unguarded-treasure table for the level instead.

    Raises:
        ValueError: If both `letters` and `unguarded` are given, or neither.

    Examples:
        ```python
        from osrlib.crawl.dungeon import AreaTreasureSpec

        print(AreaTreasureSpec(letters=("C",)).unguarded)
        # False
        ```
    """

    model_config = ConfigDict(frozen=True)

    letters: tuple[str, ...] = ()
    """One or more B/X treasure type letters, like `("C",)`. The session rolls each letter's table
    and puts the results in one cache. The letters are `A` to `V`. See
    [the treasure type index](https://mmacy.github.io/osrlib-python/reference/content-ids/treasure-types/),
    or read the `letter` of each entry in the `treasure_types` of
    [`load_treasure_tables`][osrlib.data.load_treasure_tables]`()`.
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports any other letter. Set
    this or `unguarded`, not both."""
    unguarded: bool = False
    """Whether to roll on the OSE SRD's table for unguarded treasure instead of listing letters. The
    table has a row for each band of dungeon levels, and the session uses the row for the number of
    the level the area is on, so the treasure is bigger on deeper levels. Set this or `letters`, not
    both."""

    @model_validator(mode="after")
    def _letters_or_unguarded(self) -> AreaTreasureSpec:
        if bool(self.letters) == self.unguarded:
            raise ValueError("an area treasure spec names letters or sets unguarded, not both or neither")
        return self


class TreasureBundle(_Model):
    """Rolled treasure grouped as one lot: coins, valuables, and magic items.

    When the session spawns monsters, it rolls the treasure they carry into bundles. You find them
    on an [`EncounterGroup`][osrlib.crawl.encounter.EncounterGroup]: `member_treasure` contains what
    each monster carries, and `group_treasure` contains what the group shares. When the encounter ends,
    the bundles of slain monsters drop onto the party's cell as a
    [`DropPile`][osrlib.crawl.dungeon.DropPile]. The descriptions of those two fields give the rules
    for which bundles drop. The session also uses a bundle while it rolls a hoard, then moves the
    contents into a [`GeneratedCache`][osrlib.crawl.dungeon.GeneratedCache].

    Unlike the authored models in this module, a bundle is mutable, because the session adds to it
    one entry at a time as it rolls treasure.

    Attributes:
        coins: The coins in the bundle.
        valuables: The gems and jewellery in the bundle.
        magic_items: The magic items in the bundle.
    """

    model_config = ConfigDict(validate_assignment=True)

    coins: Coins = Coins()
    """The coins, by denomination. A new bundle has none."""
    valuables: list[ValuableInstance] = []
    """The gems and jewellery, each an instance with an id and a value."""
    magic_items: list[MagicItemInstance] = []
    """The magic items, each an instance with its charges or quantity already rolled."""

    @property
    def empty(self) -> bool:
        """Whether the bundle has no coins, valuables, or magic items.

        The session can roll nothing at all for a hoard. It checks this before it puts a cache down, so it
        never puts down an empty one.
        """
        return self.coins.total_coins == 0 and not self.valuables and not self.magic_items


class GeneratedCache(_Model):
    """Treasure the session rolled and put down in the dungeon, recorded in the overlay.

    A cache you write is a [`FeatureSpec`][osrlib.crawl.dungeon.FeatureSpec], and it never changes.
    This is the other kind: treasure the session rolled for a keyed encounter's lair hoard or for an
    [`AreaTreasureSpec`][osrlib.crawl.dungeon.AreaTreasureSpec]. The session puts it in
    [`DungeonState.generated_caches`][osrlib.crawl.dungeon.DungeonState.generated_caches] under a new
    internal id like `"cache-0001"`, and reports that id in a
    [`HoardGeneratedEvent`][osrlib.crawl.events.HoardGeneratedEvent]. When the party takes it with
    [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure], the player view supplies an opaque
    [`MapFeatureView.id`][osrlib.crawl.views.MapFeatureView.id]. A current caller can still use an
    unambiguous raw internal id for compatibility. The session removes a taken cache. Whatever the
    party can't carry goes into a [`DropPile`][osrlib.crawl.dungeon.DropPile] on the same cell.

    The session never traps treasure it rolls, so the only trapped treasure is treasure you write.
    That choice is one of the entries in
    [the adaptations register](https://mmacy.github.io/osrlib-python/adaptations/), the page that
    lists where osrlib picks one reading of an unclear rule or sets a default behind a
    [`Ruleset`][osrlib.core.ruleset.Ruleset] option.

    Attributes:
        cell_ref: The cell the cache is on.
        treasure_types: The tables the treasure was rolled on.
        coins: The coins in it.
        valuables: The gems and jewellery in it.
        magic_items: The magic items in it.
        origin: Whether the cache came from an area, a lair, or an old save without provenance.
        lair_area_ref: The keyed area for a lair cache, or `None`.
    """

    model_config = ConfigDict(validate_assignment=True)

    cell_ref: str
    """The cell the cache is on, as a [`cell_ref`][osrlib.crawl.dungeon.cell_ref] string. A lair
    hoard is on the first cell in its area's `cells`. An area's rolled treasure is on the cell where
    the party entered the area. The party has to stand on this cell to take the cache."""
    treasure_types: tuple[str, ...] = ()
    """The tables the treasure was rolled on, for display and for a referee who wants to see them.
    For treasure type letters, it contains the letters, like `("C",)`. For unguarded treasure, it is
    `("unguarded",)`. For a lair hoard that is only a fixed number of gold pieces, it is empty."""
    coins: Coins = Coins()
    """The coins in the cache, by denomination."""
    valuables: list[ValuableInstance] = []
    """The gems and jewellery in the cache, each with an id."""
    magic_items: list[MagicItemInstance] = []
    """The magic items in the cache, each an instance with its charges or quantity already rolled."""
    origin: Literal["legacy", "area", "lair"] = "legacy"
    """How the cache was created. New area treasure uses `"area"`, a keyed encounter's hoard uses
    `"lair"`, and a cache loaded from an old save without provenance uses `"legacy"`."""
    lair_area_ref: str | None = None
    """The canonical area reference for a lair cache, or `None` for area treasure and legacy
    caches."""


class MagicItemSpec(_Model):
    """One magic item placed in a treasure cache, with the details the author states for it.

    Put these in a cache's [`FeatureSpec.magic_items`][osrlib.crawl.dungeon.FeatureSpec.magic_items] when
    the adventure says what an item holds, like a printed module's "a scroll of *sleep* and *light*". The OSE
    SRD's page on scrolls says "The referee may choose the spells or may roll for them randomly." A scroll
    with `spell_ids` takes those spells and draws none of its own. Every other detail of the item, and the
    spells of a scroll without `spell_ids`, rolls when the party takes the cache, as for an id in
    [`FeatureSpec.magic_item_ids`][osrlib.crawl.dungeon.FeatureSpec.magic_item_ids].

    The item arrives unidentified, and the player view hides a stated scroll's spells until the scroll is
    identified, exactly as it hides rolled ones.

    Examples:
        ```python
        from osrlib.crawl.dungeon import FeatureSpec, MagicItemSpec

        chest = FeatureSpec(
            id="altar_chest",
            kind="treasure_cache",
            description="A banded chest under the altar.",
            cell=(3, 0),
            magic_items=(MagicItemSpec(template_id="spell_scroll_2", spell_ids=("sleep", "light_mu")),),
        )
        print(chest.magic_items[0].spell_ids)
        # ('sleep', 'light_mu')
        ```
    """

    model_config = ConfigDict(frozen=True)

    template_id: str = Field(min_length=1)
    """The magic item, by an id from [`load_magic_items`][osrlib.data.load_magic_items]`()`, listed in
    [the magic item id index](https://mmacy.github.io/osrlib-python/reference/content-ids/magic-items/)."""
    spell_ids: tuple[str, ...] = Field(default=(), max_length=7)
    """The spells on a spell scroll, in the order the scroll lists them, or empty to roll them. A spell can
    appear more than once. [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] and
    [`GameSession.new`][osrlib.crawl.session.GameSession.new] refuse the document with
    [`ContentValidationError`][osrlib.errors.ContentValidationError] unless the item is a spell scroll, the
    number of spells is the number the scroll holds, every id is in the session's spell catalog (the built-in
    spells and the adventure's bundled ones), and all the spells are on one spell list, the magic-user or the
    cleric list. That list makes the scroll an arcane or a divine scroll. The player view shows the spells only
    after the scroll is identified."""


class DescriptionVariant(_Model):
    """A text the players read in place of a description, while a condition holds.

    An area, a feature, a keyed encounter, and the town each have one `description`, and a tuple of these in
    `description_when` ([`AreaSpec.description_when`][osrlib.crawl.dungeon.AreaSpec.description_when],
    [`FeatureSpec.description_when`][osrlib.crawl.dungeon.FeatureSpec.description_when],
    [`KeyedEncounter.description_when`][osrlib.crawl.dungeon.KeyedEncounter.description_when], and
    [`TownSpec.description_when`][osrlib.crawl.adventure.TownSpec.description_when]) lets that text follow the
    adventure's state, so a guardroom reads as empty once its guards have fled. The text that players read is the
    `text` of the first variant, in the order you wrote them, whose `condition` holds at the moment something reads
    the description. When none holds, it is the `description`. A variant replaces the description whole, and two
    variants never combine, so write each text as the complete description for its state.

    The session reads the condition as a gate reads its condition: it takes no draw, spends no time, and changes
    nothing. A variant never charges a toll, so a `has_item` condition with `consumes=True` fails validation.

    Attributes:
        condition: What has to hold for the text to be the description.
        text: The text the players read while it does, as written like a `description`.

    Raises:
        ValueError: If `condition` is a `has_item` condition with `consumes=True`, or `text` is empty.

    Examples:
        ```python
        from osrlib.crawl.dungeon import AreaSpec, DescriptionVariant
        from osrlib.crawl.gates import FlagEqualsCondition

        guardroom = AreaSpec(
            id="guardroom",
            description="Four guards sit at a table, dicing.",
            description_when=(
                DescriptionVariant(
                    condition=FlagEqualsCondition(key="guards", value="fled"),
                    text="Four stools lie overturned beside a cold brazier.",
                ),
            ),
            cells=((1, 0),),
        )
        print(guardroom.description_when[0].text)
        # Four stools lie overturned beside a cold brazier.
        ```
    """

    model_config = ConfigDict(frozen=True)

    condition: ConditionSpec
    """What has to hold for `text` to be the description. The session reads it each time something reads the
    description, with [`condition_holds`][osrlib.crawl.gates.condition_holds], as a gate reads its condition, so the
    text follows the state as it stands: a flag that a trigger sets changes the next description that anyone reads.
    A `has_item` condition can't consume its item, because nothing is attempted, so `consumes=True` fails
    validation. [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports a `has_item` condition
    whose item is in no catalog."""
    text: str = Field(min_length=1)
    """The text the players read while `condition` holds, instead of the description. It is player text, like the
    description it replaces, so it never names what the referee alone knows, and it can't be empty."""

    @field_validator("condition")
    @classmethod
    def _condition_consumes_nothing(cls, value: ConditionSpec) -> ConditionSpec:
        if getattr(value, "consumes", False):
            raise ValueError("a description variant's condition can't set consumes, because nothing is attempted")
        return value


_USE_HANDLE_PREFIX = "use:"
"""What the player view's handle for a use starts with. An authored use id can't start with it, because `UseFeature`
reads an id that does as a handle."""


class PriceItemSpec(_Model):
    """One kind of item in a [`PriceSpec`][osrlib.crawl.dungeon.PriceSpec], and how many of it the party gives.

    Examples:
        ```python
        from osrlib.crawl.dungeon import PriceItemSpec

        print(PriceItemSpec(item_id="torch", quantity=3).quantity)
        # 3
        ```
    """

    model_config = ConfigDict(frozen=True)

    item_id: str = Field(min_length=1)
    """The item: a catalog id of the equipment catalog (the built-in items plus the adventure's bundled ones), an id
    of the magic-item catalog, or the authored id of a gem or piece of jewellery the adventure places or grants (a
    [`ValuableSpec.id`][osrlib.crawl.dungeon.ValuableSpec.id] or a
    [`GrantValuable.id`][osrlib.crawl.commands.GrantValuable.id]), as a
    [`HasItemCondition`][osrlib.crawl.gates.HasItemCondition] names one.
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports an id that is none of these."""
    quantity: Annotated[StrictInt, Field(ge=1, le=100)] = 1
    """How many of the item, from 1 to 100. A valuable is one object, so `validate_adventure` reports any quantity but
    1 for it."""


class PriceSpec(_Model):
    """What the party pays to use a feature: coin, items, or both.

    Put one in the [`price`][osrlib.crawl.dungeon.FeatureUseSpec.price] of a
    [`FeatureUseSpec`][osrlib.crawl.dungeon.FeatureUseSpec] for a seller, a ferryman, a bribe, or a toll. The party
    pays all of it or the session refuses the use, so a trigger on the use can hand over the goods and never has to
    check for payment.

    The party pays from the packs and purses of its members in marching order, the dead included. A companion the
    referee controls pays nothing, because the players don't see their pack. Coin is a value and not a set of coins:
    each purse pays its smallest coins first and gets change as the fewest coins.

    The players see the price, and a magic item in it has its true name there. A party that carries that item
    unidentified can learn what it is, because the view stops listing `exploration.feature.cannot_pay` for the use once
    the party can pay. Ask for a magic item only where the players may know that.

    Raises:
        ValueError: If neither `value_cp` nor `items` is set, or if two entries of `items` name the same item.

    Examples:
        ```python
        from osrlib.crawl.dungeon import PriceItemSpec, PriceSpec

        ferry = PriceSpec(value_cp=200)  # 2 gp
        barter = PriceSpec(value_cp=500, items=(PriceItemSpec(item_id="torch", quantity=3),))
        print(ferry.value_cp, barter.items[0].item_id)
        # 200 torch
        ```
    """

    model_config = ConfigDict(frozen=True)

    value_cp: StrictInt = Field(default=0, ge=0, le=100_000_000)
    """The coin to pay, as a value in copper pieces from 0 to 100,000,000. A gold piece is 100 copper pieces, so
    150 gp is `15_000`. With the default, 0, the price is in items alone."""
    items: tuple[PriceItemSpec, ...] = Field(default=(), max_length=20)
    """The items to give, at most 20 kinds, each named once. The units of one kind can come from several members."""

    @model_validator(mode="after")
    def _asks_for_something(self) -> PriceSpec:
        if not self.value_cp and not self.items:
            raise ValueError("a price sets value_cp, items, or both")
        item_ids = [item.item_id for item in self.items]
        if len(set(item_ids)) != len(item_ids):
            raise ValueError("a price names the same item twice; set its quantity instead")
        return self


class FeatureUseSpec(_Model):
    """Something the players can choose to do with a custom feature: pull a lever, ring a bell, turn a wheel.

    Put one in the [`use`][osrlib.crawl.dungeon.FeatureSpec.use] of a `custom`
    [`FeatureSpec`][osrlib.crawl.dungeon.FeatureSpec], or several in its
    [`uses`][osrlib.crawl.dungeon.FeatureSpec.uses]. The player view shows each use's `label`, so a client can
    offer a button for the act, and the players do it with [`UseFeature`][osrlib.crawl.commands.UseFeature] from the
    feature's cell, or from anywhere in its area when the feature has no cell, or from anywhere in town for a feature of
    the town. The session reports the act with a
    [`FeatureUsedEvent`][osrlib.crawl.events.FeatureUsedEvent], and `turns` turns pass.

    The use does nothing else by itself. What the lever does is a trigger you write on a
    [`FeatureUsedPattern`][osrlib.crawl.triggers.FeatureUsedPattern], such as one that opens a door with a
    [`SetDoorState`][osrlib.crawl.commands.SetDoorState]. The party can use a feature any number of times. For an act
    that goes away once it's done, give the use a `shown_when` with a negated
    [`FlagEqualsCondition`][osrlib.crawl.gates.FlagEqualsCondition] on a flag the trigger sets. For one that stays on
    offer and is refused, put the condition in a gate with a refusal such as "The lever is already down."

    A use can withhold itself or refuse the party in three ways, which the session checks in this order: `shown_when`
    hides the act, `requires` refuses it with the gate's text, and `price` refuses it when the party can't pay.

    Attributes:
        label: What a client puts on the button, such as "Pull the lever".
        requires: A gate the party has to meet to do it, or `None`.
        turns: How many turns it takes.
        id: The use's id, which triggers and commands name it by.
        shown_when: What has to hold for the players to be offered it.
        price: What the party pays to do it, or `None`.
        narrative: The text for doing it, and for not being able to pay.

    Raises:
        ValueError: If `id` starts with `use:`, if a condition of `shown_when` sets `consumes=True`, or if `price` names
            an item that a condition of `requires` consumes.

    Examples:
        A lever that needs a crowbar, and takes a turn to heave down:

        ```python
        from osrlib.crawl.dungeon import FeatureSpec, FeatureUseSpec
        from osrlib.crawl.gates import GateSpec, HasItemCondition
        from osrlib.crawl.narrative import NarrativeBlock

        lever = FeatureSpec(
            id="rusted_lever",
            kind="custom",
            description="A rusted iron lever juts from the wall beside the portcullis.",
            cell=(1, 0),
            use=FeatureUseSpec(
                label="Pull the lever",
                requires=GateSpec(
                    condition=HasItemCondition(item_id="crowbar"),
                    narrative=NarrativeBlock(
                        refusal="The lever is rusted fast. Bare hands won't shift it.",
                        success="You lever the crowbar under the handle, and the lever groans down.",
                    ),
                ),
                turns=1,
            ),
        )
        print(lever.use.label, lever.use.turns)
        # Pull the lever 1
        ```
    """

    model_config = ConfigDict(frozen=True)

    label: str = Field(min_length=1, max_length=200)
    """What a client puts on the button for the act, such as `"Pull the lever"` or `"Ring the bell"`. Write it in
    sentence case as an instruction to the party, from 1 to 200 characters. It's player text: the player view shows
    it in [`FeatureUseView.label`][osrlib.crawl.views.FeatureUseView.label], and the
    [`FeatureUsedEvent`][osrlib.crawl.events.FeatureUsedEvent] carries it. So name what the party sees, and never
    what the lever does when the players can't know yet."""
    requires: GateSpec | None = None
    """A gate the party has to meet to do it, or `None` for an act the party can always do. It works as a door's
    [`requires`][osrlib.crawl.dungeon.DoorSpec.requires] does. [`UseFeature`][osrlib.crawl.commands.UseFeature]
    checks it after every other reason to refuse except the price, and refuses with `exploration.feature.gate_refused`
    while a condition doesn't hold, with the gate's `refusal` text in the rejection's `refusal` parameter. A refused
    attempt takes no draw, no time, and no item. On an accepted one, a `has_item` condition with `consumes=True` takes
    one of the item from the first member in marching order who carries it, and the gate's `success` text goes on the
    [`FeatureUsedEvent`][osrlib.crawl.events.FeatureUsedEvent] as its `narrative`.
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] checks it as it checks a door's gate."""
    turns: Annotated[int, Field(ge=0, le=_ADVANCE_TURNS_LIMIT)] = 0
    """How many exploration turns the act takes, from 0 to 4,032, which is 28 days. With the default, 0, it takes no
    time, as opening a door doesn't. Otherwise the turns pass after the
    [`FeatureUsedEvent`][osrlib.crawl.events.FeatureUsedEvent], one at a time, as a
    [`Search`][osrlib.crawl.commands.Search]'s turn does: the clock and the effects advance, the turns count toward
    the party's next rest, and the wandering-monster checks run when they fall due. A check that opens an encounter
    stops the time there, and the turns left aren't spent. In town the turns pass as any time in town does: no
    wandering-monster checks run, and the turns don't count toward the next rest."""
    id: str = Field(default="", max_length=200)
    """The use's id, such as `"ask_about_the_well"`, which a
    [`FeatureUsedPattern.use_id`][osrlib.crawl.triggers.FeatureUsedPattern.use_id] matches and
    [`UseFeature.use_id`][osrlib.crawl.commands.UseFeature.use_id] accepts. Each use in a feature's
    [`uses`][osrlib.crawl.dungeon.FeatureSpec.uses] needs one, unique within the feature. A use in `use` can leave it
    empty, the default, because the feature's id is enough to name it. It can't start with `use:`, which marks a handle
    from the player view. Keep the id the same between versions of the
    adventure, since anything that chooses an act for the players chooses it by this id.

    The players never see it. The player view lists the use under an opaque `use:` handle, so the id can say what the
    act is for."""
    shown_when: tuple[ConditionSpec, ...] = ()
    """What has to hold for the players to be offered the use, every condition of it, or an empty tuple, the default,
    for a use that is always on offer. For "either of these", list one
    [`AnyOfCondition`][osrlib.crawl.gates.AnyOfCondition].

    While a condition doesn't hold, the player view leaves the use out and `UseFeature` answers as if the use didn't
    exist, so the players can't learn that it does. The session reads the conditions each time, so a use can come and
    go as the state changes. A `has_item` condition here can't set `consumes=True`."""
    price: PriceSpec | None = None
    """What the party pays each time it does the act, or `None`, the default, for an act that's free. See
    [`PriceSpec`][osrlib.crawl.dungeon.PriceSpec]. The session checks it last, after the gate, and refuses with
    `exploration.feature.cannot_pay` when the party can't pay all of it, with the `refusal` of `narrative` in the
    rejection's `refusal` parameter. A refused use takes nothing, spends no time, and fires no trigger. The players see
    the price in [`FeatureUseView.price`][osrlib.crawl.views.FeatureUseView.price]."""
    narrative: NarrativeBlock | None = None
    """The author's text for the act. osrlib reads two fields of the block and ignores the rest. `success` reaches the
    players on the [`FeatureUsedEvent`][osrlib.crawl.events.FeatureUsedEvent] each time the session accepts the use,
    with a gate or without one, such as "The portcullis grinds up into the ceiling." When the gate has a `success`
    text too, the event has the gate's text, a space, and then this one. `refusal` is what the players read when they
    can't pay the `price`, such as "The ferryman shakes his head and holds out a palm."
    """

    @field_validator("id")
    @classmethod
    def _id_is_not_a_handle(cls, value: str) -> str:
        if value.startswith(_USE_HANDLE_PREFIX):
            raise ValueError(f"use id {value!r} starts with {_USE_HANDLE_PREFIX!r}, which marks a player view's handle")
        return value

    @model_validator(mode="after")
    def _conditions_agree(self) -> FeatureUseSpec:
        if _toll_item_ids(self.shown_when):
            raise ValueError("a use's shown_when can't set consumes, because nothing is attempted")
        if self.price is not None and self.requires is not None:
            tolls = set(_toll_item_ids(self.requires.all_conditions))
            shared = [item.item_id for item in self.price.items if item.item_id in tolls]
            if shared:
                raise ValueError(f"a use's gate consumes {shared[0]!r}, which its price takes too")
        return self


class FeatureSpec(_Model):
    """A keyed thing in a room: a treasure cache, a construction trick, or custom content.

    Put features on an [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec], or on a
    [`LevelSpec`][osrlib.crawl.dungeon.LevelSpec] for one outside any room. A `custom` feature can also go in the
    [`features`][osrlib.crawl.adventure.TownSpec.features] of the town, for a person or a place there. A feature is
    something that the party can find and act on. Stairs aren't features: they are
    [`TransitionSpec`][osrlib.crawl.dungeon.TransitionSpec]s.

    osrlib runs one kind of feature for you, the `treasure_cache`. The party empties it with
    [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure] and the feature's id, and the contents go to
    the party. The session creates the magic items you list only when the party empties the cache.
    It rolls their details then, like charges, quantities, or whether a sword is intelligent, on the
    treasure stream, with [`instantiate_magic_item`][osrlib.core.treasure.instantiate_magic_item]. A
    `construction_trick` is one of the OSE SRD's odd architectural features, like a room that rotates
    or a passage that is an illusion. The party finds one with a
    [`Search`][osrlib.crawl.commands.Search] for construction, and you describe what it does.

    A `custom` feature is anything else in the room: an altar, a statue, a lever, a bell. The players read its
    description. Give it a [`use`][osrlib.crawl.dungeon.FeatureSpec.use] to make it something they can work: the
    player view shows the use's label, the party does it with [`UseFeature`][osrlib.crawl.commands.UseFeature], and
    a trigger on a [`FeatureUsedPattern`][osrlib.crawl.triggers.FeatureUsedPattern] makes it do what you write. A
    `custom` feature without a `use` is something the players read about and nothing more.

    Attributes:
        id: The feature's id, unique across its level.
        kind: Which sort of feature it is.
        description: What the players read about the feature.
        description_when: Texts the players read in place of `description` while a condition holds.
        description_emptied: What the players read about a treasure cache once the party has emptied it.
        referee_notes: What the referee reads about the feature, and the players never do.
        cell: The cell it is on, or `None` to bind it to a whole area.
        item_ids: Ordinary items in a cache.
        magic_item_ids: Magic items in a cache.
        magic_items: Magic items in a cache with details the author states.
        coins: Coins in a cache.
        valuables: Named gems and jewellery in a cache.
        trap: A treasure trap guarding the cache.
        hidden: Whether the party has to find the cache before it can see or open it.
        guarded: Whether the area's monsters guard the cache.
        use: Something the players can choose to do with a `custom` feature.
        uses: Several things the players can choose to do with a `custom` feature.
        shown_when: What has to hold for a `custom` feature to be there for the players.

    Raises:
        ValueError: If `trap` is not a treasure trap, or `hidden` is set, `guarded` is `False`, or
            `description_emptied` is set on a feature that isn't a `treasure_cache`, or `use`, `uses`, or
            `shown_when` is set on a feature that isn't `custom`. Also if both `use` and `uses` are set, if a use in
            `uses` has no `id` or shares one with another, or if a condition of `shown_when` sets `consumes=True`.

    Examples:
        ```python
        from osrlib.core.items import Coins
        from osrlib.crawl.dungeon import FeatureSpec

        chest = FeatureSpec(
            id="altar_chest",
            kind="treasure_cache",
            description="A banded chest under the altar.",
            cell=(3, 0),
            item_ids=("rope_50", "holy_water"),
            coins=Coins(gp=120),
        )
        print(chest.coins.gp, chest.item_ids)
        # 120 ('rope_50', 'holy_water')
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: str
    """The feature's id. It has to be unique across the level, counting the features on the level
    and on all its areas together, or unique within the town for a feature of the town. The id `"pile"` is reserved for
    the drop pile on a cell, and [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports a feature
    that uses it.

    The `feature_id` of [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure],
    [`InspectTreasure`][osrlib.crawl.commands.InspectTreasure],
    [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap], and
    [`UseFeature`][osrlib.crawl.commands.UseFeature] takes either this id or the
    opaque `feature:` handle in [`MapFeatureView.id`][osrlib.crawl.views.MapFeatureView.id], and
    both forms stay supported. A player client sends the handle, because the player view lists
    only handles. A referee tool can send this id. Both forms resolve against the same features,
    the ones the party can reach where it stands, so this id reaches and reveals nothing that a
    handle doesn't. A command that names a feature on another cell or level, or a construction
    trick or a hidden cache the party hasn't found, gets the same `exploration.feature.unknown` rejection as an id
    that no feature has. A handle always names one feature. This id names two when a cache the
    session generated on the same cell has the same id, like `"cache-0001"`, and the session
    refuses it with that rejection too."""
    kind: Literal["treasure_cache", "construction_trick", "custom"]
    """What kind of feature this is. osrlib runs `"treasure_cache"` for the party. You decide what
    `"construction_trick"` and `"custom"` do, and a `"custom"` feature can have a `use` that the players choose to
    do."""
    description: str = ""
    """What the players read about the feature. The player view shows it as
    [`MapFeatureView.description`][osrlib.crawl.views.MapFeatureView.description] once the feature
    comes into view. A feature without a `cell` comes into view when the party enters its area,
    and a feature on a cell comes into view when that cell is on the party's map, because the party
    has walked it, remembers seeing it, or lights it now. A construction trick also has to be found
    first.

    The players read a cache's description before anyone opens it, and they still read it after
    the party empties it, unless `description_emptied` gives the emptied cache a text of its own. So
    write what the party sees from outside, like "A banded chest under the altar", and never what's
    inside or a trap the party hasn't found. Put the contents in the cache's `item_ids`,
    `magic_item_ids`, `magic_items`, `coins`, and `valuables`, the trap in `trap`, and anything else
    meant for the referee alone in `referee_notes`.

    Events contain the feature's id, not its text, so look the text up here. When the text has to
    change as the adventure does, add `description_when` or, for a cache, `description_emptied`, and
    read the text that applies right now in `MapFeatureView.description`."""
    description_when: tuple[DescriptionVariant, ...] = ()
    """Texts the players read in place of `description` while a condition holds, such as a lamp that
    the party hasn't taken yet. The text shown is the `text` of the first variant, in the order you
    write them, whose condition holds when the player view is built. When none does, it is
    `description`. See [`DescriptionVariant`][osrlib.crawl.dungeon.DescriptionVariant]. A cache that
    the party has emptied shows `description_emptied` instead, when you set it, whichever variant
    holds. [`MapFeatureView.description`][osrlib.crawl.views.MapFeatureView.description] has the text
    that applies when the view is built, and the referee view's copy of the adventure has these
    variants as you wrote them."""
    description_emptied: str = ""
    """What the players read about a treasure cache once the party has emptied it, such as "An open
    chest, its lid thrown back." For an emptied cache with a non-empty `description_emptied`, this text
    is the whole description: the player view shows it in place of `description` and of every variant
    in `description_when`. With the default, an empty string, an emptied cache shows what it showed
    before. A cache that hasn't been emptied never shows it. Only a `treasure_cache` takes it, and the
    model raises `ValueError` for any other kind."""
    referee_notes: str = ""
    """What the referee reads about the feature, and the players never do: what a cache holds, how
    its trap is hidden, or what a module's author tells the referee about it. Empty means you
    wrote none.

    osrlib never reads it, no event includes it, and no rule depends on it. It's in the adventure
    document, so a save and the referee view's
    [`RefereeView.adventure`][osrlib.crawl.views.RefereeView.adventure] have it, and the player
    view never does. Write what the players may read in `description`."""
    cell: Position | None = None
    """The cell the feature is on. A feature listed on a level needs one. A feature listed on an area
    can leave it `None`, and then the party can reach it from any cell of the area. When you set it
    on an area's feature, it has to be one of the area's cells, and
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports one that isn't."""
    item_ids: tuple[str, ...] = ()
    """Ordinary items in the cache, by template id, one item for each id. Use an id from
    [`load_equipment`][osrlib.data.load_equipment]`()`, listed in
    [the equipment id index](https://mmacy.github.io/osrlib-python/reference/content-ids/equipment/),
    or the id of an item in the adventure's `items`."""
    magic_item_ids: tuple[str, ...] = ()
    """Magic items in the cache, by template id. Use an id from
    [`load_magic_items`][osrlib.data.load_magic_items]`()`, listed in
    [the magic item id index](https://mmacy.github.io/osrlib-python/reference/content-ids/magic-items/).
    You can't bundle magic items in an adventure, so only built-in ids work here. Each item's details,
    a scroll's spells included, roll when the party takes the cache. To state a scroll's spells, list the
    scroll in `magic_items` instead."""
    magic_items: tuple[MagicItemSpec, ...] = ()
    """Magic items in the cache with details the author states, like the spells on a scroll. See
    [`MagicItemSpec`][osrlib.crawl.dungeon.MagicItemSpec]. The party takes them after the items in
    `magic_item_ids`, in the order you list them. The player view never shows a cache's contents."""
    coins: Coins = Coins()
    """Coins in the cache, by denomination."""
    valuables: tuple[ValuableSpec, ...] = ()
    """Named gems and jewellery in the cache. See
    [`ValuableSpec`][osrlib.crawl.dungeon.ValuableSpec]."""
    trap: TrapSpec | None = None
    """A trap on the feature, or `None`. It has to be a treasure trap, which can spring when the
    party opens the cache, or works a `custom` feature with [`UseFeature`][osrlib.crawl.commands.UseFeature]. The
    trap of a `custom` feature hits the member who acted, and any of the feature's uses can spring it, before the
    use's own text and its triggers. It needs a use to spring on, so
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] refuses one on a `custom` feature with none. It
    refuses any trap on a `construction_trick`, because nothing springs one there.

    A thief finds a cache's trap with
    [`InspectTreasure`][osrlib.crawl.commands.InspectTreasure] and takes it out with
    [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap]. Each character gets one try at
    each, until a referee's [`SetTrapState`][osrlib.crawl.commands.SetTrapState] arms a trap the party
    knew of again. A failed removal springs the trap, unless
    [`Ruleset.failed_trap_removal_springs`][osrlib.core.ruleset.Ruleset.failed_trap_removal_springs] is off."""
    hidden: bool = False
    """Whether the party has to find the cache before it can see or open it, such as coins under a loose flagstone or a
    secret compartment in a desk. `False`, the default, is a cache the party sees as soon as it comes into view. Only a
    `treasure_cache` can be hidden, and the model raises `ValueError` for any other kind.

    Until the party finds a hidden cache, the player view leaves it out of
    [`ExploredLevelView.features`][osrlib.crawl.views.ExploredLevelView.features] and
    [`PlayerView.features_here`][osrlib.crawl.views.PlayerView.features_here], and
    [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure],
    [`InspectTreasure`][osrlib.crawl.commands.InspectTreasure], and
    [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap] refuse it with the
    `exploration.feature.unknown` rejection that a cache that doesn't exist gets. The party finds it with a
    [`Search`][osrlib.crawl.commands.Search] for `secret_doors` on a cell where the cache is, the search that finds a
    secret door. The referee's [`SetHiddenState`][osrlib.crawl.commands.SetHiddenState] sets it found, or hidden
    again, and a trigger can do the same, so a gnome can show the party the loose flagstone. Once found, it is an
    ordinary cache. In a keyed area whose monsters remain, the cache stays hidden until it is found, and then the
    monsters guard it as they guard every cache there.

    The player view never shows this field. Write the cache's `description` as what the party sees once it has found
    the cache."""
    guarded: bool = True
    """Whether the monsters of the keyed area the cache is in guard it. With the default, `True`, once the
    party has met the area's monsters, and while any of them stand, the session refuses
    [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap] on it with
    `exploration.feature.guarded`. Set it `False` for treasure that isn't the monsters' to guard, such as a
    cache under a flagstone the creatures never found, or an offering a friendly hermit invites the party to
    take. Only a `treasure_cache` takes it, and
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports `False` on a cache that no keyed
    encounter's area covers. The players see whether a cache is guarded in
    [`MapFeatureView.guarded`][osrlib.crawl.views.MapFeatureView.guarded], and only while they stand by it
    with the monsters they met."""
    use: FeatureUseSpec | None = None
    """Something the players can choose to do with the feature, such as pull a lever, or `None` for a feature they
    can only read about. See [`FeatureUseSpec`][osrlib.crawl.dungeon.FeatureUseSpec]. Only a `custom` feature takes
    one, and the model raises `ValueError` for any other kind.

    The party does it with [`UseFeature`][osrlib.crawl.commands.UseFeature] from where it can reach the feature:
    the feature's `cell`, or any cell of the area that lists it when `cell` is `None`. A feature on a level needs a
    `cell`, as every level feature does, so the party can always reach a usable feature from somewhere. The player
    view lists the use in [`MapFeatureView.uses`][osrlib.crawl.views.MapFeatureView.uses] wherever it shows the
    feature, with its label, its price, and the reasons the session would refuse the act now. A trigger on a
    [`FeatureUsedPattern`][osrlib.crawl.triggers.FeatureUsedPattern] that names this feature's id makes the act do
    what you write.

    For a feature with several acts, such as a person the party can ask three questions, use `uses` instead. A
    feature can't set both."""
    uses: tuple[FeatureUseSpec, ...] = Field(default=(), max_length=50)
    """Several things the players can choose to do with the feature, at most 50, in the order the player view lists
    them, or an empty tuple, the default. Each one needs an [`id`][osrlib.crawl.dungeon.FeatureUseSpec.id] that no
    other use of the feature has. The party names the one it wants in
    [`UseFeature.use_id`][osrlib.crawl.commands.UseFeature.use_id], and a trigger names it in
    [`FeatureUsedPattern.use_id`][osrlib.crawl.triggers.FeatureUsedPattern.use_id]. In every other way they work as
    `use` does, and only a `custom` feature takes them."""
    shown_when: tuple[ConditionSpec, ...] = ()
    """What has to hold for a `custom` feature to be there for the players, every condition of it, or an empty tuple,
    the default, for a feature that's always there. Use it for a person who leaves, a door-warden who comes at night,
    or an altar that rises once the party has the key. For "either of these", list one
    [`AnyOfCondition`][osrlib.crawl.gates.AnyOfCondition].

    While a condition doesn't hold, the player view leaves the feature out and `UseFeature` refuses it with
    `exploration.feature.unknown`, as an id that no feature has. The session reads the conditions each time, so the
    feature can come and go. A `has_item` condition here can't set `consumes=True`. Only a `custom` feature takes it:
    a treasure cache has `hidden`, which the party can search for."""

    @property
    def all_uses(self) -> tuple[FeatureUseSpec, ...]:
        """Return every use the feature has, whichever of `use` and `uses` has them, shown to the players or not.

        Read this instead of the two fields when your code lists a feature's acts.
        """
        return self.uses if self.use is None else (self.use,)

    @model_validator(mode="after")
    def _trap_kind_matches(self) -> FeatureSpec:
        if self.trap is not None and self.trap.kind != "treasure":
            raise ValueError(f"feature {self.id!r} carries a non-treasure trap")
        if self.hidden and self.kind != "treasure_cache":
            raise ValueError(f"feature {self.id!r} is hidden, and only a treasure_cache can be hidden")
        if not self.guarded and self.kind != "treasure_cache":
            raise ValueError(f"feature {self.id!r} sets guarded, which only a treasure_cache takes")
        if self.description_emptied and self.kind != "treasure_cache":
            raise ValueError(f"feature {self.id!r} sets description_emptied, which only a treasure_cache takes")
        if self.use is not None and self.kind != "custom":
            raise ValueError(f"feature {self.id!r} sets use, which only a custom feature takes")
        return self

    @model_validator(mode="after")
    def _uses_are_distinct(self) -> FeatureSpec:
        if self.uses and self.kind != "custom":
            raise ValueError(f"feature {self.id!r} sets uses, which only a custom feature takes")
        if self.shown_when and self.kind != "custom":
            raise ValueError(f"feature {self.id!r} sets shown_when, which only a custom feature takes")
        if self.use is not None and self.uses:
            raise ValueError(f"feature {self.id!r} sets both use and uses")
        if any(not use.id for use in self.uses):
            raise ValueError(f"feature {self.id!r} has a use in uses with no id")
        if len({use.id for use in self.uses}) != len(self.uses):
            raise ValueError(f"feature {self.id!r} has two uses with the same id")
        if _toll_item_ids(self.shown_when):
            raise ValueError(f"feature {self.id!r} sets consumes in shown_when, where nothing is attempted")
        return self


_MAX_STATED_HIT_POINTS = 999
"""The most hit points a keyed monster's stated `hit_points` can give it."""


class KeyedMonster(_Model):
    """One line of a keyed encounter: which monster, and how many.

    A [`KeyedEncounter`][osrlib.crawl.dungeon.KeyedEncounter] has a tuple of these, so a room with
    four orcs and their ogre bodyguard has two lines. Give each line either a fixed count or count
    dice, not both. A line creates at most 100 monsters, the limit a
    [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] command has.

    Attributes:
        template_id: Which monster.
        count_dice: How many, rolled when they spawn.
        count_fixed: How many, as a fixed number.
        hit_points: Each monster's hit points, as the adventure lists them.
        leader_line: The line of the same encounter that leads this one, for a morale score that holds with a leader.

    Raises:
        ContentValidationError: If `count_dice` is not a valid dice expression.
        ValueError: If both `count_dice` and `count_fixed` are given, or neither, if `count_fixed`
            is outside 1 to 100, if `count_dice` can roll more than 100, or if `hit_points` is set
            beside `count_dice`, has a length other than `count_fixed`, or has a value outside 1 to
            999.

    Examples:
        ```python
        from osrlib.crawl.dungeon import KeyedEncounter, KeyedMonster

        guards = KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=4),))
        print(guards.monsters[0].template_id, guards.monsters[0].count_fixed)
        # goblin 4
        ```
    """

    model_config = ConfigDict(frozen=True)

    template_id: str
    """The monster's template id. Use an id from [`load_monsters`][osrlib.data.load_monsters]`()`,
    listed in [the monster id index](https://mmacy.github.io/osrlib-python/reference/content-ids/monsters/),
    or the id of a monster in the adventure's `monsters`."""
    count_dice: str | None = None
    """How many appear, as a dice expression like `"2d4"`. The session rolls it on the
    [`WANDERING_STREAM`][osrlib.crawl.session.WANDERING_STREAM] when the monsters spawn, and a roll
    below 1 counts as 1. Set this or `count_fixed`, not both. The model checks the expression when
    you construct it, so a malformed one fails then, not during play, and so does an expression that
    can roll more than 100, like `"1d100+1"` or `"11d10"`."""
    count_fixed: int | None = Field(default=None, ge=1, le=100)
    """How many appear, as a fixed number from 1 to 100. Set this or `count_dice`, not both. A
    printed adventure usually gives a fixed number, and so does
    [`stock_area`][osrlib.crawl.stocking.stock_area] when it rolls a room for you."""

    hit_points: tuple[Annotated[int, Field(ge=1, le=_MAX_STATED_HIT_POINTS)], ...] | None = None
    """Each monster's hit points, one value for each monster in spawn order, like `(3, 5, 5, 7)` for
    "4 goblins: 3, 5, 5, 7 hp", or `None`, the default, to roll them from the template's Hit Dice. Set
    `count_fixed` to the number of values. A value is from 1 to 999. It can be more than the Hit Dice
    could roll, because a printed adventure sometimes gives a monster more, such as a chieftain among
    common goblins, and the session takes the printed number. Each value is the monster's maximum hit
    points too. The session draws nothing for a line's hit points. The players never see this field:
    they see the monsters' wounds as the other views show them."""

    leader_line: int | None = Field(default=None, ge=0, le=99)
    """The index in the encounter's [`monsters`][osrlib.crawl.dungeon.KeyedEncounter.monsters] of the line that
    leads this one, or `None`, the default, for a line with no leader. Some monsters have a higher morale score
    with their leader: the OSE SRD gives an orc "6 (8 with leader)", a goblin "7 (9 with king)", a kobold
    "6 (8 with chieftain)", and a gnome "8 (10 in sight of leader or chieftain)". Key the leader as a line of its
    own, such as one orc with `hit_points=(8,)` for the page's "Groups are led by an orc with 8 hit points", and
    point the followers' line at it, so `KeyedEncounter(monsters=(orcs, leader))` gives `orcs` a `leader_line`
    of `1`. The leader is whatever monster that line keys.

    In a battle, a group from this line checks morale at the template's alternate score for a leader, king, or
    chieftain while a monster of the leader's line is alive and its group neither flees nor has fled, and at its
    usual score once the leader has fallen or fled. The link holds on every visit, because the session records the
    line each recorded group came from in
    [`KeyedGroupState.line`][osrlib.crawl.dungeon.KeyedGroupState.line]. A template with no such alternate,
    such as a skeleton's, checks at its usual score whatever `leader_line` says. The encounter refuses a line that leads
    itself, a leader that isn't one of its lines, and a chain of leaders that comes back to a line it started from,
    when the document loads, and the line refuses a boolean. The players never see this field: they see the monsters
    stand or run."""

    @field_validator("leader_line", mode="before")
    @classmethod
    def _leader_line_is_no_boolean(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError(f"leader_line has to be a whole number, got {value!r}")
        return value

    @field_validator("count_dice")
    @classmethod
    def _dice_must_parse(cls, value: str | None) -> str | None:
        return value if value is None else _spawn_count_dice(value)

    @model_validator(mode="after")
    def _dice_or_fixed(self) -> KeyedMonster:
        if (self.count_dice is None) == (self.count_fixed is None):
            raise ValueError("exactly one of count_dice or count_fixed is required")
        if self.hit_points is not None:
            if self.count_fixed is None:
                raise ValueError("hit_points needs count_fixed, because the number of monsters has to be known")
            if len(self.hit_points) != self.count_fixed:
                raise ValueError(
                    f"hit_points has {len(self.hit_points)} values for count_fixed={self.count_fixed} monsters"
                )
        return self


class KeyedEncounter(_Model):
    """The monsters waiting in a keyed area, and what you decide about them in advance.

    Put one on an [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec]. The monsters spawn the first time the
    party enters any cell of the area, and the session opens an encounter. The session rolls surprise,
    distance, and reaction, though you can set the reaction here, and stop the monsters from being
    surprised. The encounter opens when the party walks into the area, not on a step between two of its
    cells, so a party that parleys can cross a room of several cells.

    The session remembers the monsters it spawned for the area. If the encounter ends with some of them
    still standing, the session records the survivors in
    [`DungeonState.keyed_groups`][osrlib.crawl.dungeon.DungeonState.keyed_groups], and the next time
    the party walks in, the encounter opens with them: the same monsters, wounded as the party left them
    but healed 1d3 hit points for each full day since, with the treasure they carry. The count, the hit
    points, and the carried treasure are rolled once. A party that evades or escapes a chase goes back to
    the cell it stepped in from, outside the area. Once the party has met the area's monsters, and while
    any of them stand there, they guard every treasure cache in the area, and the session refuses
    [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure],
    [`InspectTreasure`][osrlib.crawl.commands.InspectTreasure], and
    [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap] on them with
    `exploration.feature.guarded`, whatever the monsters' stance.

    A group the party left calm, `indifferent` or `friendly`, doesn't stop it again. The session remembers the stance
    in [`KeyedGroupState.stance`][osrlib.crawl.dungeon.KeyedGroupState.stance], and the party walks in and out with no
    encounter. The player view lists the group in the room
    ([`EnteredAreaView.groups`][osrlib.crawl.views.EnteredAreaView.groups]), and an
    [`Approach`][osrlib.crawl.commands.Approach] meets it again at that stance. A group the party left hostile, as after
    a fight, meets it hostile on the next visit, whatever `stance` says. An
    [`EndEncounter`][osrlib.crawl.commands.EndEncounter] with the outcome `"parley"` leaves the group at least
    indifferent.

    When every one of the area's monsters is slain or routed, the area is clear, and no monsters spawn when
    the party enters it again. A referee's [`EndEncounter`][osrlib.crawl.commands.EndEncounter] with
    `resolve_area=True` clears it too.

    Attributes:
        monsters: The monster lines, each a template and a count.
        alignment: A fixed alignment for monsters that can have more than one.
        aware: Whether the monsters expect the party.
        stance: A fixed reaction, instead of a reaction roll.
        hoard: Whether the monsters have their lair treasure.
        carried_treasure: Whether the monsters carry the treasure their treasure types give individuals and groups.
        requires: A condition that has to hold for the monsters to be home when the party enters.
        party_aware: Whether the party already knows the monsters are there.
        stance_fixed: Whether `stance` holds for the whole encounter, whatever the party says.
        distance_feet: A fixed distance at which the encounter opens, instead of a roll.
        in_lair: Whether the monsters are met in their lair.
        description: What the players read about what the monsters are doing as the party meets them.
        description_when: Texts the players read in place of `description` while a condition holds.

    Raises:
        ValueError: If the lines can create more than 100 monsters together, counting each line at
            its `count_fixed` or at the highest total its `count_dice` can roll, if `requires` is a
            `has_item` condition with `consumes=True`, if `stance_fixed` is set with no `stance`, or if a
            line's `leader_line` names the line itself or no line of the encounter, or leads round to the line
            it started from.

    Examples:
        ```python
        from osrlib.core.tables import ReactionResult
        from osrlib.crawl.dungeon import KeyedEncounter, KeyedMonster

        ambush = KeyedEncounter(
            monsters=(KeyedMonster(template_id="goblin", count_fixed=6),),
            aware=True,
            stance=ReactionResult.ATTACKS,
        )
        print(ambush.aware, ambush.hoard)
        # True True
        ```
    """

    model_config = ConfigDict(frozen=True)

    monsters: tuple[KeyedMonster, ...] = Field(min_length=1)
    """The monster lines in the encounter, at least one. See
    [`KeyedMonster`][osrlib.crawl.dungeon.KeyedMonster]. The lines create at most 100 monsters
    together, counting each line at its `count_fixed` or at the highest total its `count_dice` can
    roll, so a line of 60 goblins and a line of `"2d20"` hobgoblins is legal, and 60 goblins with
    `"1d6x7"` hobgoblins isn't."""
    alignment: Alignment | None = None
    """The alignment every spawned monster takes, for a template that allows more than one. With
    `None`, the default, the session rolls it as usual. It has to be an alignment that each line's template allows, and
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports one that isn't."""
    aware: bool = False
    """Whether the monsters expect the party. Aware monsters can't be surprised, so set it for a
    lookout, or for an ambush that has heard the party coming."""
    stance: ReactionResult | None = None
    """The monsters' reaction, used instead of a reaction roll. Set it for monsters that always
    attack on sight, or that are always friendly. Leave it `None`, the default, to roll the reaction
    as usual."""
    hoard: bool = True
    """Whether the monsters have their lair treasure. With the default, `True`, the session rolls the lair treasure
    types in each monster's `treasure` (A to O) the first time the monsters spawn. It puts the result on the first
    cell of the area as a [`GeneratedCache`][osrlib.crawl.dungeon.GeneratedCache]. If the party leaves and comes
    back before the area is clear, it meets the same monsters, and the session doesn't roll the hoard again. Set it
    `False` for a lair with no hoard. Stocking a dungeon by the B/X rules often produces such a room, because only
    some monster rooms get treasure on the stocking roll. It covers the lair hoard only: the treasure each monster
    carries is `carried_treasure`'s. The hoard is rolled only when the monsters first spawn, so an area that a
    [`ResolveArea`][osrlib.crawl.commands.ResolveArea] clears before the party meets them has no lair hoard. Put a
    `treasure_cache` feature in the area for treasure that stays behind. The players see the hoard only as a cache,
    once the area is resolved."""
    carried_treasure: bool = True
    """Whether the monsters carry the treasure their treasure types give individuals (P to T) and
    groups (U and V). With the default, `True`, the session rolls it when the monsters spawn, and slain
    monsters drop it. Set it `False` when you list the room's treasure yourself, such as in a
    `treasure_cache` feature, so the bodies carry nothing and the spawn draws nothing for it on the
    treasure stream. The players never see this field. They see only what the slain drop."""

    requires: ConditionSpec | None = None
    """A condition that has to hold for the monsters to be in the area, or `None`, the default, for
    monsters that are always there. The session reads it each time the party enters the area, with
    [`condition_holds`][osrlib.crawl.gates.condition_holds], as a gate reads its condition, and the answer
    holds until the party leaves the area, so a condition that changes while the party stands there
    changes nothing it can see. The read comes before the area's entry triggers fire, so a flag that a
    trigger on the area's own entry sets counts from the next entry. A party that a referee's
    [`PlaceParty`][osrlib.crawl.commands.PlaceParty] puts in the area, or that an evasion moves back into it,
    hasn't entered it by a step: the monsters it has met there count as home until its first step inside
    reads the condition. A listen at the door of a room the party isn't in reads it as it stands. When it
    holds, the monsters are home: the first time they spawn, and after that the survivors come back. When
    it doesn't, nobody is home: nothing spawns, no encounter opens, no dice are rolled, and the area's
    treasure caches aren't guarded, though the lair hoard stays out of reach until the area is resolved.
    A condition that fails doesn't resolve the area, so the party meets the monsters if it holds on a
    later entry. Use it for monsters that leave once the party has done a deed elsewhere, or that are
    there only while a flag says so. To send the monsters away for good, resolve the area with a
    [`ResolveArea`][osrlib.crawl.commands.ResolveArea] from a trigger. A `has_item` condition can't
    consume its item, because nothing is attempted, so `consumes=True` fails validation. The players
    never see this field: they see the monsters, or an empty room."""

    party_aware: bool = False
    """Whether the party already knows the monsters are there when it walks in, so the party can't be
    surprised. With it `True`, the session rolls no surprise for the party, so an encounter that sets it
    makes one fewer draw. Set it when the key says the creature is in plain sight, asleep, chained, or
    expecting visitors, and the players should get their decision before a fight. A successful listen at
    the room's door has the same effect for one meeting. The players see that the party wasn't surprised,
    as they see any surprise result."""
    stance_fixed: bool = False
    """Whether `stance` holds for the whole encounter. It requires `stance`. With it `True`, a
    [`Parley`][osrlib.crawl.commands.Parley] is accepted and takes its round, but the session rolls no
    reaction and the stance doesn't change. The monsters answer with the stance they keep, in a
    [`ParleyAnsweredEvent`][osrlib.crawl.events.ParleyAnsweredEvent], so a
    [`ParleyAnsweredPattern`][osrlib.crawl.triggers.ParleyAnsweredPattern] matches every parley with them.
    Set it for mindless guardians, for monsters that can't be talked round, or for a creature whose answer
    the adventure's triggers write. The stance holds on every visit, until the party attacks: a group left
    hostile meets the party hostile from then on. The players learn it only by parleying: no
    rejection and no view field shows it beforehand."""

    distance_feet: int | None = Field(default=None, ge=0, le=120)
    """How far away the monsters are when the encounter opens, in feet, or `None`, the default, to roll
    it. A rolled distance is 2d6 × 10 feet, capped at the area's extent from the party's cell: the farthest
    cell of the area, at least 10 feet. Set it when the key says where the monsters stand, such as a
    guard at the door (`10`) or a shaman at the far end of a hall. Then the session rolls nothing for the
    distance, but it still caps it at the area's extent, so the monsters are never farther away than the
    area reaches. It's from 0 to 120, the longest distance the SRD's 2d6 × 10 feet can roll. The players
    see the distance, as they see any encounter's."""

    in_lair: bool = False
    """Whether the party meets the monsters in their lair, such as rocs in their nest. With the default, `False`, the
    monsters are somewhere else: a guard post, a passage, or a room they only pass through. A battle reads it for a
    morale score that holds in the lair, such as a roc's "10 (12 in lair)": with it `True`, the encounter's own
    monsters check at that score. A group that a referee's [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters]
    adds to the encounter isn't the area's, so it checks at its usual score. It's a separate fact from `hoard`,
    because a lair can have no hoard and a room can hold treasure that isn't a lair's. The players never see this
    field: they see the monsters stand or run."""

    description: str = ""
    """What the players read about what the monsters are doing as the party meets them, like "Four gnomes are hauling
    a cart out of the mud", or the empty string, the default, for none. Write it for the players: the
    [`EncounterStartedEvent.description`][osrlib.crawl.events.EncounterStartedEvent.description] of the meeting and the
    [`EncounterView.description`][osrlib.crawl.views.EncounterView.description] of the open encounter show it. It
    describes the whole encounter, and each group's own description of its kind of creature is separate, in
    [`EncounterStartedEvent.group_intros`][osrlib.crawl.events.EncounterStartedEvent.group_intros]. The room's
    [`AreaSpec.description`][osrlib.crawl.dungeon.AreaSpec.description] is what the players read whether or not the
    monsters are there, so put what the monsters do here."""
    description_when: tuple[DescriptionVariant, ...] = ()
    """Texts the players read in place of `description` while a condition holds. The text is the first variant's, in
    this order, whose condition holds as the encounter opens, or `description` when none does. The encounter then keeps
    its text until it ends, so a flag that a trigger sets on the meeting itself changes the text from the next meeting
    on. While a calm group stands in the party's area with no encounter open, the player view reads the conditions
    each time it's built. A `has_item` condition can't consume its item."""

    @field_validator("requires")
    @classmethod
    def _requires_consumes_nothing(cls, value: ConditionSpec | None) -> ConditionSpec | None:
        if getattr(value, "consumes", False):
            raise ValueError("a keyed encounter's requires condition can't set consumes, because nothing is attempted")
        return value

    @model_validator(mode="after")
    def _fixed_stance_needs_a_stance(self) -> KeyedEncounter:
        if self.stance_fixed and self.stance is None:
            raise ValueError("stance_fixed needs a stance to keep")
        return self

    @model_validator(mode="after")
    def _leaders_are_other_lines(self) -> KeyedEncounter:
        lines = len(self.monsters)
        for index, line in enumerate(self.monsters):
            if line.leader_line is None:
                continue
            if line.leader_line == index:
                raise ValueError(f"monster line {index} names itself as its leader_line")
            if line.leader_line >= lines:
                raise ValueError(
                    f"monster line {index} has leader_line {line.leader_line}, and the encounter has {lines} lines"
                )
        for start in range(lines):
            seen = {start}
            current = self.monsters[start].leader_line
            while current is not None:
                if current in seen:
                    raise ValueError(f"the leader_line links from monster line {start} lead round in a loop")
                seen.add(current)
                current = self.monsters[current].leader_line
        return self

    @model_validator(mode="after")
    def _monsters_within_limit(self) -> KeyedEncounter:
        most = 0
        for line in self.monsters:
            if line.count_fixed is not None:
                most += line.count_fixed
            elif line.count_dice is not None:
                # A roll below 1 counts as 1, so every line creates at least one monster.
                most += max(1, _highest_total(parse(line.count_dice)))
        if most > _SPAWN_LIMIT:
            raise ValueError(
                f"the encounter's lines can create {most} monsters, and a spawn creates at most {_SPAWN_LIMIT}"
            )
        return self


class AreaSpec(_Model):
    """A keyed room or cave: a named group of cells with content bound to it.

    Areas are how you key a dungeon, the way a printed adventure numbers its rooms. Each area covers
    some cells of a [`LevelSpec`][osrlib.crawl.dungeon.LevelSpec], and a cell outside every area is
    corridor. When the party moves into a cell of the area, the session rolls the area's treasure,
    rolls for a trap that springs on entering, and opens the keyed encounter when the party has just
    walked in from outside the area, in that order. Showing the
    area's description is up to you.

    Attributes:
        id: The area's id, unique across its level.
        name: The room's name.
        description: The room's read-aloud text, for the players.
        description_when: Texts the players read in place of `description` while a condition holds.
        referee_notes: What the key tells the referee about the room, and the players never read.
        cells: The cells the area covers.
        encounter: The monsters waiting here.
        features: The keyed things in the room.
        trap: A room trap over the whole area.
        treasure: Unguarded treasure the session rolls.

    Raises:
        ValueError: If `trap` is not a room trap.

    Examples:
        ```python
        from osrlib.crawl.dungeon import AreaSpec, KeyedEncounter, KeyedMonster

        guard_post = AreaSpec(
            id="guard_post",
            name="Guard post",
            description="Two goblins crouch over a game of knucklebones.",
            cells=((3, 0),),
            encounter=KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=2),)),
        )
        print(guard_post.cells)
        # ((3, 0),)
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: str
    """The area's id, unique within the level. Events contain it, triggers match on it, and the
    overlay stores the state of the area's encounter, treasure, and trap under it."""
    name: str = ""
    """The room's name, to show the player, like `"Guard post"` or `"The abbot's cell"`."""
    description: str = ""
    """The room's read-aloud text: what the players read, as written, when the party walks in, like a
    printed module's boxed text. Put what the key tells the referee alone in `referee_notes`. The
    player view shows this text as
    [`EnteredAreaView.description`][osrlib.crawl.views.EnteredAreaView.description] once the party has
    entered the area. Events contain the area's id, not its text, so look the text up here.

    The text is fixed, so write it to be true whenever the party reads it, or add `description_when` for the
    states that change it, such as monsters that have left."""
    description_when: tuple[DescriptionVariant, ...] = ()
    """Texts the players read in place of `description` while a condition holds, such as a guardroom whose
    guards have fled. The text shown is the `text` of the first variant, in the order you write them, whose
    condition holds when the player view is built. When none does, it is `description`. See
    [`DescriptionVariant`][osrlib.crawl.dungeon.DescriptionVariant].
    [`EnteredAreaView.description`][osrlib.crawl.views.EnteredAreaView.description] has the text that
    applies when the view is built, and the referee view's copy of the adventure has these variants as
    you wrote them."""
    referee_notes: str = ""
    """What the key tells the referee about the room, and the players never read: what the monsters
    are doing, what a search turns up, how the room's trick works. Empty means you wrote none.

    osrlib never reads it, no event includes it, and no rule depends on it. It's in the adventure
    document, so a save and the referee view's
    [`RefereeView.adventure`][osrlib.crawl.views.RefereeView.adventure] have it, and the player
    view never does. Write what the players may read in `description`."""
    cells: tuple[Position, ...] = Field(min_length=1)
    """The cells the area covers, at least one. They don't have to touch each other, though a room's
    cells usually do. Every cell has to be on the level's grid. The first cell is where the session
    puts the encounter's lair hoard. A cell that two areas list belongs to the one listed first in
    the level's `areas`. Each area needs at least one cell that no earlier area lists, or the party
    can never enter it, and [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports
    an area without one."""
    encounter: KeyedEncounter | None = None
    """The monsters waiting in the room, or `None` for a room without any. See
    [`KeyedEncounter`][osrlib.crawl.dungeon.KeyedEncounter]."""
    features: tuple[FeatureSpec, ...] = ()
    """The keyed things in the room: treasure caches, construction tricks, and custom features. A
    feature here can leave its `cell` unset, and then the party can reach it from any cell of the
    area."""
    trap: TrapSpec | None = None
    """A trap over the whole area, or `None`. It has to be a room trap. It can spring when the party
    moves into a cell of the area, or, with `trigger="open"`, when the party opens a door on the
    edge of one of the area's cells."""
    treasure: AreaTreasureSpec | None = None
    """Treasure the session rolls the first time the party enters, for a room with treasure and no
    monster guarding it, or `None`. For a room whose treasure belongs to its monsters, use the
    encounter's `hoard` flag instead."""

    @model_validator(mode="after")
    def _trap_kind_matches(self) -> AreaSpec:
        if self.trap is not None and self.trap.kind != "room":
            raise ValueError(f"area {self.id!r} carries a non-room trap")
        return self


class WanderingRow(EncounterTableRow):
    """One result on a wandering monster table for a dungeon level or encounter zone.

    It is an [`EncounterTableRow`][osrlib.core.tables.EncounterTableRow] with one more field,
    [`requires`][osrlib.crawl.dungeon.WanderingRow.requires], a condition on when this result applies.
    For example, use a condition to stop encounters with the ogre from room 12 after the party kills it.
    Omit `requires` for a result that always applies.

    Build the rows in a [`WanderingTable`][osrlib.crawl.dungeon.WanderingTable], and put the table in
    [`WanderingSpec.table`][osrlib.crawl.dungeon.WanderingSpec.table] or
    [`ZoneSpec.table`][osrlib.crawl.region.ZoneSpec.table]. The built-in tables from
    [`load_encounter_tables`][osrlib.data.load_encounter_tables] have no conditions.

    Raises:
        ContentValidationError: If `count_dice` is not a valid dice expression.
        ValueError: If `requires` is a `has_item` condition with `consumes=True`, or for any reason
            [`EncounterTableRow`][osrlib.core.tables.EncounterTableRow] lists.

    Examples:
        ```python
        from osrlib.core.tables import MonsterEncounterEntry
        from osrlib.crawl.dungeon import WanderingRow
        from osrlib.crawl.gates import FlagEqualsCondition

        ogre = WanderingRow(
            roll=3,
            name="the ogre from the cellar",
            entry=MonsterEncounterEntry(kind="monster", monster_ids=("ogre",)),
            count_fixed=1,
            requires=FlagEqualsCondition(key="ogre", value="dead", negate=True),
        )
        print(ogre.requires.key)
        # ogre
        ```
    """

    requires: ConditionSpec | None = None
    """A condition that has to hold for the row to offer its monsters, or `None`, the default, for a row that is
    always on offer. In a [`ZoneSpec`][osrlib.crawl.region.ZoneSpec], use the setting's flags and built-in items.
    In a dungeon, [`condition_holds`][osrlib.crawl.gates.condition_holds] evaluates the condition each time the
    row comes up in a wandering check, against the adventure's flags, the party, and the hour at that moment.

    When it doesn't hold, the row is absent: the check finds nothing that time. It rolls no count dice, spawns
    nothing, opens no encounter, and doesn't roll the table again for another row, so an absent row's share of
    the table is a share of quiet turns. The check's draws up to that point, the d6 and the roll on the table,
    are the ones a present row would have made, and the absent row makes no draw after them. The referee's
    [`WanderingCheckEvent`][osrlib.crawl.events.WanderingCheckEvent] has `encounter` false and
    [`absent_row`][osrlib.crawl.events.WanderingCheckEvent.absent_row] set to the row's name.

    A `has_item` condition can't consume its item, because a wandering roll isn't an attempt by the party and
    nothing is charged, so `consumes=True` fails validation. The players never see this field: they meet the
    monsters, or they meet nothing."""

    @field_validator("requires")
    @classmethod
    def _requires_consumes_nothing(cls, value: ConditionSpec | None) -> ConditionSpec | None:
        if getattr(value, "consumes", False):
            raise ValueError("a wandering row's requires condition can't set consumes, because nothing is attempted")
        return value


class WanderingTable(EncounterTable):
    """A wandering monster table for a dungeon level or a group of hexes.

    Use [`ZoneSpec.table`][osrlib.crawl.region.ZoneSpec.table] to replace a terrain's encounters. The zone can
    reference built-in monsters and [`Setting.monsters`][osrlib.crawl.adventure.Setting.monsters].

    It is an [`EncounterTable`][osrlib.core.tables.EncounterTable] whose rows are
    [`WanderingRow`][osrlib.crawl.dungeon.WanderingRow]s, so every rule of the core table holds: its dice, the
    rows covering every total in order with no gap and no overlap, and each row's count. For a dungeon, use
    [`WanderingSpec.table`][osrlib.crawl.dungeon.WanderingSpec.table], which also accepts a plain
    [`EncounterTable`][osrlib.core.tables.EncounterTable] at runtime and converts it, though a type checker
    asks for a `WanderingTable`. Write a `WanderingTable` yourself when a row needs a
    [`requires`][osrlib.crawl.dungeon.WanderingRow.requires] condition.

    To use a table you already have, such as a built-in one, in a type-checked program, convert it with
    `WanderingTable.model_validate(table.model_dump(serialize_as_any=True))`. The `serialize_as_any` flag keeps a
    [`WanderingRow`][osrlib.crawl.dungeon.WanderingRow]'s `requires` when the table you convert is a plain
    [`EncounterTable`][osrlib.core.tables.EncounterTable] that holds such rows.

    Raises:
        ContentValidationError: If `dice` is not a valid dice expression.
        ValueError: If a row or the table breaks a rule that
            [`EncounterTable`][osrlib.core.tables.EncounterTable] or
            [`WanderingRow`][osrlib.crawl.dungeon.WanderingRow] lists.

    Examples:
        ```python
        from osrlib.core.tables import MonsterEncounterEntry
        from osrlib.crawl.dungeon import WanderingRow, WanderingTable
        from osrlib.crawl.gates import FlagEqualsCondition

        cellar = WanderingTable(
            id="cellar",
            label="The cellar",
            min_level=1,
            max_level=1,
            dice="1d6",
            rows=(
                WanderingRow(
                    roll=1,
                    roll_max=5,
                    name="Giant rats",
                    entry=MonsterEncounterEntry(kind="monster", monster_ids=("giant_rat",)),
                    count_dice="2d4",
                ),
                WanderingRow(
                    roll=6,
                    name="the ogre from the cellar",
                    entry=MonsterEncounterEntry(kind="monster", monster_ids=("ogre",)),
                    count_fixed=1,
                    requires=FlagEqualsCondition(key="ogre", value="dead", negate=True),
                ),
            ),
        )
        print(cellar.row_for_roll(6).name)
        # the ogre from the cellar
        ```

        Convert an existing table, here the built-in table for level 2, so that a type checker accepts it for
        [`WanderingSpec.table`][osrlib.crawl.dungeon.WanderingSpec.table]:

        ```python
        from osrlib.crawl.dungeon import WanderingSpec, WanderingTable
        from osrlib.data import load_encounter_tables

        built_in = load_encounter_tables().for_level(2)
        table = WanderingTable.model_validate(built_in.model_dump(serialize_as_any=True))
        spec = WanderingSpec(table=table)
        print(spec.table.id, len(spec.table.rows), spec.table.rows[0].requires)
        # level_2 20 None
        ```
    """

    rows: tuple[WanderingRow, ...]
    """The rows in order of `roll`, covering every total of `dice` from the lowest to the highest with no gap and no
    overlap. Each is a [`WanderingRow`][osrlib.crawl.dungeon.WanderingRow], so it can carry a `requires` condition.
    Look a total up with [`row_for_roll`][osrlib.core.tables.EncounterTable.row_for_roll]."""


class WanderingSpec(_Model):
    """A level's wandering-monster check: how often the session rolls it, and on what table.

    Every [`LevelSpec`][osrlib.crawl.dungeon.LevelSpec] has one. The default is the B/X rule, so you
    write your own only to change the chance or the monsters. The session runs the check as the
    party spends turns on the level. You don't roll it yourself.

    A table of your own can take a creature off the table once the adventure says it's gone: give its row a
    [`requires`][osrlib.crawl.dungeon.WanderingRow.requires] condition, with a
    [`WanderingTable`][osrlib.crawl.dungeon.WanderingTable] of
    [`WanderingRow`][osrlib.crawl.dungeon.WanderingRow]s.

    Attributes:
        chance_in_six: The base chance of monsters, in six.
        interval_turns: How many turns pass between checks.
        table: An encounter table of your own for this level, whose rows can depend on the adventure's state.
        enabled: Whether the session runs the check on this level at all.

    Examples:
        ```python
        from osrlib.crawl.dungeon import WanderingSpec

        quiet = WanderingSpec(chance_in_six=0)
        print(quiet.interval_turns)
        # 2

        # A level that no wandering monster reaches, however much noise the party makes.
        empty = WanderingSpec(enabled=False)
        print(empty.enabled)
        # False
        ```

        A level with its own table, rolled on a d6 the way many printed adventures roll theirs:

        ```python
        from osrlib.core.tables import MonsterEncounterEntry
        from osrlib.crawl.dungeon import WanderingRow, WanderingSpec, WanderingTable

        rows = tuple(
            WanderingRow(
                roll=low,
                roll_max=high,
                name=name,
                entry=MonsterEncounterEntry(kind="monster", monster_ids=(monster_id,)),
                count_dice="1d4",
            )
            for name, monster_id, low, high in [
                ("Giant rat", "giant_rat", 1, 3),
                ("Skeleton", "skeleton", 4, 5),
                ("Ghoul", "ghoul", 6, None),
            ]
        )
        barrow = WanderingSpec(
            table=WanderingTable(id="barrow", label="Barrow", min_level=1, max_level=1, dice="1d6", rows=rows)
        )
        print(barrow.table.row_for_roll(5).name)
        # Skeleton
        ```
    """

    model_config = ConfigDict(frozen=True)

    chance_in_six: int = Field(default=1, ge=0, le=6)
    """The base chance, in six, that each check brings monsters. The default, 1, is the B/X rule. The
    session adjusts it for each check, within 0 to 6. Noise since the last check adds 1, and light as
    bright as daylight adds 1. A rest with [`hidden`][osrlib.crawl.commands.Rest.hidden] set, where
    the party hides while it rests, subtracts 1. With 0, a level has wandering monsters only after
    noise or under bright light. Set it higher for a busier level. To keep wandering monsters off a level
    entirely, set [`enabled`][osrlib.crawl.dungeon.WanderingSpec.enabled] to `False` instead."""
    interval_turns: int = Field(default=2, ge=1)
    """How many exploration turns pass between checks. The default, 2, is the B/X rule."""
    table: WanderingTable | None = None
    """An encounter table of your own for this level, or `None` to use the built-in table for the
    level's number. Your table replaces the built-in one completely, so use it to give a level
    different monsters. It's an [`EncounterTable`][osrlib.core.tables.EncounterTable], the same model as the
    built-in tables from [`load_encounter_tables`][osrlib.data.load_encounter_tables], and
    [`stock_area`][osrlib.crawl.stocking.stock_area] can roll on it too.

    Pass a [`WanderingTable`][osrlib.crawl.dungeon.WanderingTable]. At runtime the field also accepts a plain
    [`EncounterTable`][osrlib.core.tables.EncounterTable], such as one from
    [`load_encounter_tables`][osrlib.data.load_encounter_tables], and converts it: a plain row gets no condition, and
    a [`WanderingRow`][osrlib.crawl.dungeon.WanderingRow] in the table keeps its `requires`. A type checker asks for
    a `WanderingTable`, so a type-checked caller builds one or converts a table as the example on
    [`WanderingTable`][osrlib.crawl.dungeon.WanderingTable] shows. A document with no `requires` keys loads
    with no conditions, and the field always reads as a `WanderingTable`, which is an `EncounterTable`. Give a row a
    `requires` condition when it should depend on the adventure's state. A row whose
    [`requires`][osrlib.crawl.dungeon.WanderingRow.requires] doesn't hold when it comes up gives a check that finds
    nothing, and the check doesn't roll again.

    The built-in tables are rolled on a d20, but your table can use other dice whose highest total is
    100 or less, in any die size that osrlib's dice expressions accept. Set its
    [`dice`][osrlib.core.tables.EncounterTable.dice], such as `"1d6"` or `"2d6"`, and give each row the range
    of totals it covers with `roll` and [`roll_max`][osrlib.core.tables.EncounterTableRow.roll_max], so a
    printed table goes in as printed. The session rolls the table's dice on the wandering stream and takes
    the row that covers the total."""
    enabled: bool = True
    """Whether the session runs wandering-monster checks on this level. The default, `True`, is the B/X
    rule. The SRD says "The referee makes checks as applicable.", so set it to `False` for a level where
    no check applies, such as a site that the adventure text gives no wandering monsters.

    With `False`, the session rolls nothing and emits no
    [`WanderingCheckEvent`][osrlib.crawl.events.WanderingCheckEvent] on the level, whatever the light or
    chance. Forcing a door there makes no noise for a later check, so the party carries none to the next
    level it enters, however soon it leaves. A direct call
    to [`wandering_check`][osrlib.crawl.exploration.wandering_check] on the level returns a check with a
    chance of 0 and no roll. The player view and the player events never show this field."""

    @field_validator("table", mode="before")
    @classmethod
    def _plain_table_becomes_wandering_table(cls, value: Any) -> Any:
        if isinstance(value, EncounterTable) and not isinstance(value, WanderingTable):
            return value.model_dump(serialize_as_any=True)
        return value


class LevelSpec(_Model):
    """One dungeon level: a grid of 10-foot cells with its edges, rooms, and stairs.

    You give a level a size, declare the edges that aren't walls, key some of its cells as areas, and add features and
    transitions. Then you put one or more levels in a [`DungeonSpec`][osrlib.crawl.dungeon.DungeonSpec], and the dungeon
    in an [`Adventure`][osrlib.crawl.adventure.Adventure].

    Its methods return what the session looks up about a level: whether a cell is on the grid, what
    stands on one side of it, which area it belongs to, and whether a transition stands on it. Call
    them to draw a map, or to check a level while you write it.

    Attributes:
        number: The level's number. Level 1 is the top level, and deeper levels have higher numbers.
        width: The grid's width in cells.
        height: The grid's height in cells.
        edges: Every edge that isn't a wall.
        areas: The keyed rooms.
        features: Features on the level, outside any room.
        transitions: The stairs, trapdoors, chutes, and passages.
        wandering: The wandering-monster check.
        entrance: Where the party arrives from town.
        name: The level's name, for the players.
        description: Text for the players when the party first arrives on the level.
        referee_notes: The level's introduction for the referee, and what its rooms share.
        guidance: Instructions for a narrator that uses a language model.
        light: Whether the level is dark, lit by daylight, or open to the sky.

    Examples:
        ```python
        from osrlib.crawl.dungeon import Direction, Edge, EdgeKind, LevelSpec

        # Two cells, joined west to east, entered at the west end.
        corridor = LevelSpec(
            number=1,
            width=2,
            height=1,
            entrance=(0, 0),
            edges={"1,0:west": Edge(kind=EdgeKind.OPEN)},
        )
        print(corridor.edge((0, 0), Direction.EAST).kind)
        # open

        print(corridor.edge((0, 0), Direction.NORTH).kind)
        # wall
        ```
    """

    model_config = ConfigDict(frozen=True)

    number: int = Field(ge=1)
    """The level's number, 1 or more, where level 1 is the top. The session uses it to select the
    built-in wandering-monster table and the row of the unguarded-treasure table. The numbers have to
    be unique within a dungeon, and a [`TransitionSpec`][osrlib.crawl.dungeon.TransitionSpec] refers
    to the level it leads to by its number."""
    width: int = Field(ge=1)
    """How many cells wide the grid is, west to east. `x` runs from `0` to `width - 1`."""
    height: int = Field(ge=1)
    """How many cells tall the grid is, north to south. `y` runs from `0` to `height - 1`."""
    edges: Annotated[Mapping[str, Edge], FrozenMap] = FrozenMap()
    """Every edge on the grid that isn't a wall, as an [`Edge`][osrlib.crawl.dungeon.Edge]. Write
    each key with [`edge_key`][osrlib.crawl.dungeon.edge_key], like `"1,0:west"`, and only for an
    edge between two cells on the grid. [`validate_adventure`][osrlib.crawl.adventure.validate_adventure]
    reports a key that isn't the `edge_key` of a side of a cell on the grid, like `"0,0:east"` in place
    of `"1,0:west"`. It accepts a key on the level's boundary, like `"0,0:west"`, but the session
    treats that edge as a wall and doesn't read its entry. An edge with no entry is a wall, and so is
    the level's boundary, so an empty map is a level of solid rock. Read an edge with
    [`edge`][osrlib.crawl.dungeon.LevelSpec.edge] instead of indexing the map, because it works out
    the key and returns a wall for an edge with no entry.

    You pass a dict, and the level stores a read-only [`FrozenMap`][osrlib.core.frozen.FrozenMap] of
    it, because every session started from the adventure reads the same level. To change an edge,
    build a new level from a changed copy of the map:
    `LevelSpec.model_validate({**level.model_dump(), "edges": edges})`, where `edges` is
    `dict(level.edges)` with your changes."""
    areas: tuple[AreaSpec, ...] = ()
    """The level's keyed rooms and caves. Cells outside every area are corridor. Area ids have to be
    unique within the level, and every cell an area lists has to be on the grid."""
    features: tuple[FeatureSpec, ...] = ()
    """Features outside any room, like a cache in a corridor or a trick in a dead end. Each one needs
    a `cell`, because there is no area to bind it to. Their ids have to be unique together with the
    ids of the areas' features."""
    transitions: tuple[TransitionSpec, ...] = ()
    """The stairs, trapdoors, chutes, and passages on this level, each on one cell. A transition
    belongs to the level, not to an area, even when it stands inside a room."""
    wandering: WanderingSpec = WanderingSpec()
    """The level's wandering-monster check. The default is the B/X rule: a 1-in-6 chance every two
    turns, on the built-in table for this level's number."""
    entrance: Position | None = None
    """The cell the party arrives at from town, or `None` for a level with no way in from outside.
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] puts the party here facing north, whatever
    is around the cell. The session refuses [`TravelToTown`][osrlib.crawl.commands.TravelToTown]
    unless the party stands on its level's entrance. One level of every dungeon needs an entrance, and
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports a dungeon without
    one."""
    name: str = ""
    """The level's name, to show the player, like `"The Catacombs"`. Empty means the level has none,
    and a client can show its number instead.

    osrlib never reads it. The player view shows it as
    [`ExploredLevelView.name`][osrlib.crawl.views.ExploredLevelView.name] for each level on the
    party's map."""
    description: str = ""
    """Text for the players, as written, when the party first arrives on the level. Empty means you
    wrote none. Put what the referee alone reads about the level in `referee_notes`.

    osrlib never reads it, and no event includes it. The player view shows it as
    [`ExploredLevelView.description`][osrlib.crawl.views.ExploredLevelView.description] for each
    level on the party's map, so a client decides when to show it, such as the first time the
    level appears there."""
    referee_notes: str = ""
    """What the referee reads about the level, and the players never do: a printed module's
    introduction to the level, and what its rooms share, such as the walls, the ceilings, the doors,
    and the hazards. Empty means you wrote none.

    osrlib never reads it, no event includes it, and no rule depends on it. It's in the adventure
    document, so a save and the referee view's
    [`RefereeView.adventure`][osrlib.crawl.views.RefereeView.adventure] have it, and the player
    view never does."""
    guidance: str = ""
    """Instructions for a narrator that uses a language model, while the party is on this level: the
    mood of the place, what to say about it, and what never to say. Put a module's own text about
    the level in `referee_notes`, and keep this field for instructions to the narrator.

    osrlib never reads it, no event includes it, and no rule depends on it. To use it, read it from
    the adventure document. The player view doesn't include it, so don't show it to a player as
    written."""
    light: Literal["dark", "daylight", "open_sky"] = "dark"
    """How the level is lit: `"dark"`, the default, for a dungeon where the party sees only by the light it
    carries, `"daylight"` for a place lit by daylight at every hour, or `"open_sky"` for a place open to the sky,
    such as a hillside or a ruined courtyard, which is lit by daylight by day and dark by night. Day is the hours from
    the adventure's [`dawn_hour`][osrlib.crawl.adventure.Adventure.dawn_hour] up to its
    [`dusk_hour`][osrlib.crawl.adventure.Adventure.dusk_hour], as
    [`GameSession.daytime`][osrlib.crawl.session.GameSession.daytime] reports it. When dawn or dusk comes while the
    party stands on an `"open_sky"` level, a [`LightEvent`][osrlib.crawl.events.LightEvent] at
    `exploration.light.dawn` or `exploration.light.dusk` reports it to the players. At night an `"open_sky"` level
    plays as a `"dark"` one.

    The OSE SRD's light rules assume the dark: "Characters will usually want to bring a source of light
    with them on underground expeditions." On a level lit by daylight the session reads them like this:

    - The party counts as lit without a torch, as
      [`GameSession.party_light`][osrlib.crawl.session.GameSession.party_light] reports, so its members can
      search, read, and pick locks. A darkness effect on a member still puts the light out.
    - The party sees every cell that sight reaches from where it stands, with no limit from a light's radius.
      Walls, shut doors, and undiscovered secret doors still stop sight.
    - A light the party carries doesn't stop the party surprising monsters, and light as bright as daylight
      doesn't raise the wandering-monster chance, because those rules apply "in a dark environment".
    - A torch or a lantern still burns down when it's lit.
    - In a battle, every monster group is lit, and orcs and goblins take −1 on their attack rolls, from their
      "Hate the sun: -1 to-hit in full daylight."
    - A vampire saves versus death at the end of each round of an encounter or a battle, from its "Sunlight: Save
      versus death each round or be disintegrated.", and a failed save destroys it.

    The player view shows it as [`ExploredLevelView.light`][osrlib.crawl.views.ExploredLevelView.light],
    because the players can see the sky."""

    def in_bounds(self, position: Position) -> bool:
        """Return whether a cell is on this level's grid.

        Everything off the grid is solid rock: the party can't walk there, and an authored position
        off the grid is an error that [`validate_adventure`][osrlib.crawl.adventure.validate_adventure]
        reports.

        Args:
            position: The cell to test.

        Returns:
            True when `0 <= x < width` and `0 <= y < height`.

        Examples:
            ```python
            from osrlib.crawl.dungeon import Direction, LevelSpec, step

            corridor = LevelSpec(number=1, width=2, height=1, entrance=(0, 0))
            print(corridor.in_bounds((1, 0)), corridor.in_bounds(step((1, 0), Direction.EAST)))
            # True False
            ```
        """
        x, y = position
        return 0 <= x < self.width and 0 <= y < self.height

    def edge(self, position: Position, direction: Direction) -> Edge:
        """Return what stands on one side of a cell.

        Use it instead of indexing `edges` yourself. It works out the key, so a cell's east side and
        its neighbour's west side give the same answer, and it returns a wall for an edge with no
        entry. Call it to find out whether the party can walk that way and whether a door stands
        there. To read the door's state in play, pass the same cell and direction to
        [`edge_ref`][osrlib.crawl.dungeon.edge_ref].

        Args:
            position: The cell.
            direction: Which of the cell's four edges.

        Returns:
            The edge from `edges`, or a wall when there is no entry or either cell is off the grid.
            A wall that has no entry is one frozen [`Edge`][osrlib.crawl.dungeon.Edge] with no door,
            the same object for every such edge.
        """
        return self._edge_at(position, direction, edge_key(position, direction))

    def _edge_at(self, position: Position, direction: Direction, key: str) -> Edge:
        """Return `edge(position, direction)`, for a caller that has the edge's `edge_key` already."""
        if not self.in_bounds(position) or not self.in_bounds(step(position, direction)):
            return _WALL
        return self.edges.get(key, _WALL)

    def area_at(self, position: Position) -> AreaSpec | None:
        """Return the keyed area that covers a cell, or `None` for corridor.

        The session calls it on every step to find out whether the party has walked into an area.
        Call it to name the room the party is in, or to show which room a cell belongs to on a map.

        Args:
            position: The cell.

        Returns:
            The area the cell belongs to, or `None` when the cell is corridor. A cell that two
            areas list belongs to the one listed first in `areas`.

        Examples:
            ```python
            from osrlib.crawl.dungeon import AreaSpec, LevelSpec

            level = LevelSpec(
                number=1,
                width=3,
                height=1,
                entrance=(0, 0),
                areas=(AreaSpec(id="shrine", name="Shrine", cells=((2, 0),)),),
            )
            print(level.area_at((2, 0)).name, level.area_at((0, 0)))
            # Shrine None
            ```
        """
        for area in self.areas:
            if position in area.cells:
                return area
        return None

    def transition_at(self, position: Position) -> TransitionSpec | None:
        """Return the stairs, trapdoor, or chute on a cell, or `None`.

        The session refuses [`UseStairs`][osrlib.crawl.commands.UseStairs] on a cell where this
        returns `None`, and on a cell where it returns a
        [`hidden`][osrlib.crawl.dungeon.TransitionSpec.hidden] transition that the party hasn't found.
        That is what makes a chute one way: no transition stands on the arrival cell. Call it to draw
        stairs on a map, or to offer `UseStairs` only where it works. It never returns a passage,
        because the party walks through a passage with
        [`MoveParty`][osrlib.crawl.commands.MoveParty]. Call
        [`passage_at`][osrlib.crawl.dungeon.LevelSpec.passage_at] to find one.

        Args:
            position: The cell.

        Returns:
            The first transition in `transitions` on that cell that isn't a passage, or `None` when
            there isn't one.

        Examples:
            ```python
            from osrlib.crawl.dungeon import Direction, LevelSpec, TransitionSpec

            stairs = TransitionSpec(
                kind="stairs_down",
                position=(0, 0),
                to_dungeon_id="crypt",
                to_level_number=2,
                to_position=(0, 0),
                to_facing=Direction.SOUTH,
            )
            top = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), transitions=(stairs,))
            found = top.transition_at((0, 0))
            print(found.kind, found.to_level_number)
            # stairs_down 2
            ```
        """
        for transition in self.transitions:
            if transition.kind != "passage" and transition.position == position:
                return transition
        return None

    def passage_at(self, position: Position, side: Direction) -> TransitionSpec | None:
        """Return the passage on one side of a cell, or `None`.

        A [`MoveParty`][osrlib.crawl.commands.MoveParty] across a passage's side moves the party to
        the passage's destination instead of stopping at the wall. Call it to find out whether a move
        from a cell crosses a passage, or to draw a passage on a map.

        Args:
            position: The cell.
            side: Which of the cell's four sides.

        Returns:
            The first passage in `transitions` on that cell and side, or `None` when there isn't
            one. It never returns stairs, a trapdoor, or a chute.
        """
        for transition in self.transitions:
            if transition.kind == "passage" and transition.position == position and transition.side == side:
                return transition
        return None


class DungeonSpec(_Model):
    """A dungeon: one or more levels joined by transitions.

    An [`Adventure`][osrlib.crawl.adventure.Adventure] contains its dungeons, and
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] takes the party into one by its id. Build the
    levels first, put them in a dungeon, then put the dungeon in an adventure with its town. An
    adventure can have several dungeons, and a
    [`TransitionSpec`][osrlib.crawl.dungeon.TransitionSpec] can lead to another dungeon's id, so a
    stair can lead out of one dungeon and into the next.

    A dungeon has no field for its way in. One of its levels needs an `entrance`, and
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] checks that one does.

    Attributes:
        id: The dungeon's id.
        name: The dungeon's name.
        description: Text for the players when the party arrives at the dungeon.
        referee_notes: The dungeon's introduction for the referee, and what its levels share.
        levels: Its levels, at least one.

    Raises:
        ValueError: If two levels have the same `number`.

    Examples:
        ```python
        from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec

        corridor = LevelSpec(number=1, width=2, height=1, entrance=(0, 0), edges={"1,0:west": Edge(kind=EdgeKind.OPEN)})
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(corridor,))
        print(crypt.level(1).width)
        # 2
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: str
    """The dungeon's id, unique within the adventure. You use it in
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon], the town's `travel_turns`, and transitions
    between dungeons, and every reference in the overlay includes it."""
    name: str = ""
    """The dungeon's name, to show the player, like `"The Old Crypt"`."""
    description: str = ""
    """Text for the players, as written, when the party arrives at the dungeon. Empty means you wrote
    none. Put what the referee alone reads about the dungeon in `referee_notes`.

    osrlib never reads it, and no event includes it. The player view shows it as
    [`DungeonNameView.description`][osrlib.crawl.views.DungeonNameView.description] for each dungeon
    the party has entered."""
    referee_notes: str = ""
    """What the referee reads about the dungeon, and the players never do: a printed module's
    introduction to the site, and what its levels share. Empty means you wrote none.

    osrlib never reads it, no event includes it, and no rule depends on it. It's in the adventure
    document, so a save and the referee view's
    [`RefereeView.adventure`][osrlib.crawl.views.RefereeView.adventure] have it, and the player
    view never does."""
    levels: tuple[LevelSpec, ...] = Field(min_length=1)
    """The dungeon's levels, at least one, each with a unique `number`. Look a level up by its number
    with [`level`][osrlib.crawl.dungeon.DungeonSpec.level], not by its position in the tuple. Only
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] depends on the order: it puts the party on the
    entrance of the first level in this tuple that has one, facing north."""

    @model_validator(mode="after")
    def _level_numbers_unique(self) -> DungeonSpec:
        numbers = [level.number for level in self.levels]
        if len(set(numbers)) != len(numbers):
            raise ValueError(f"dungeon {self.id!r} has duplicate level numbers")
        return self

    def level(self, number: int) -> LevelSpec:
        """Return the level with `number`.

        Use it to look up the level that a number from a command, an event, or a transition refers
        to.

        Args:
            number: The level's number.

        Returns:
            The level.

        Raises:
            ValueError: If no level has that number. The message includes the dungeon and the number.
        """
        for level in self.levels:
            if level.number == number:
                return level
        raise ValueError(f"dungeon {self.id!r} has no level {number}")


class PartyLocation(_Model):
    """Where the party is: in a town, on a dungeon cell facing a direction, or on the road between them.

    The session keeps one in [`DungeonState.location`][osrlib.crawl.dungeon.DungeonState.location]
    and replaces it as the party moves. Read it to draw the map and to know whether the party is in
    town or in a dungeon. Don't change it yourself: to move the party by the referee's decision,
    execute [`PlaceParty`][osrlib.crawl.commands.PlaceParty], which takes one of these.

    Only `"dungeon"` locations use the four dungeon fields. A `"wilderness"` location has only `kind`.
    Keep [`Journey.at`][osrlib.crawl.states.Journey.at] private. To move the party to a particular hex,
    pass the address in [`PlaceParty.hex`][osrlib.crawl.commands.PlaceParty.hex].

    Attributes:
        kind: Whether the party is in town, in a dungeon, or in the wilderness.
        dungeon_id: The dungeon the party is in.
        level_number: The level the party is on.
        position: The cell the party stands on.
        facing: The direction the party faces.
        town_id: The current town's ID on a map, otherwise `None`.

    Raises:
        ValueError: If `kind` is `"dungeon"` and any dungeon field is missing, or if it isn't and any is set. Also if
            `town_id` is set and `kind` isn't `"town"`.

    Examples:
        ```python
        from osrlib.crawl.dungeon import Direction, PartyLocation

        here = PartyLocation(kind="dungeon", dungeon_id="crypt", level_number=1, position=(0, 0), facing=Direction.EAST)
        print(here.position, here.facing)
        # (0, 0) east
        ```
    """

    model_config = ConfigDict(frozen=True)

    kind: Literal["town", "dungeon", "wilderness"]
    """`"town"` when the party is in a town, `"dungeon"` when it stands on a dungeon cell, or `"wilderness"` when it's
    outdoors on a setting's map."""
    dungeon_id: str | None = None
    """The id of the dungeon the party is in, and `None` outside one."""
    level_number: int | None = None
    """The number of the level the party is on, and `None` outside a dungeon."""
    position: Position | None = None
    """The cell the party stands on, and `None` outside a dungeon."""
    facing: Direction | None = None
    """The direction the party faces, and `None` outside a dungeon. Draw the party's view facing this way.
    [`MoveParty`][osrlib.crawl.commands.MoveParty] includes a direction, so the party can
    step any way, whichever way it faces, and the step turns it to face the way it moved."""
    town_id: str | None = Field(default=None, min_length=1, exclude_if=not_)
    """The [`SettingTown.id`][osrlib.crawl.adventure.SettingTown.id] of the town the party is in on a setting's map, and
    `None` anywhere else and in a game without a map. A serialized location omits it when it's `None`."""

    @model_validator(mode="after")
    def _dungeon_fields_travel_together(self) -> PartyLocation:
        in_dungeon = self.kind == "dungeon"
        fields = (self.dungeon_id, self.level_number, self.position, self.facing)
        if in_dungeon and any(field is None for field in fields):
            raise ValueError("a dungeon location needs dungeon_id, level_number, position, and facing")
        if not in_dungeon and any(field is not None for field in fields):
            raise ValueError(f"a {self.kind} location carries no dungeon fields")
        if self.town_id is not None and self.kind != "town":
            raise ValueError(f"a {self.kind} location carries no town_id")
        return self


class DoorState(_Model):
    """What has happened to one door in play: open, wedged, discovered, unlocked.

    This is the part of a door that changes. The [`DoorSpec`][osrlib.crawl.dungeon.DoorSpec] is how
    you wrote the door, and it never changes. A `DoorState` records what the party and the referee
    have done to it since. Get one from [`DungeonState.door`][osrlib.crawl.dungeon.DungeonState.door]
    with the door's [`edge_ref`][osrlib.crawl.dungeon.edge_ref].

    Attributes:
        open: Whether the door stands open.
        wedged: Whether a spike holds it.
        discovered: Whether the party has found a secret door.
        unlocked: Whether a locked door has been unlocked.
        unstuck: Whether a stuck door has been freed for good.
        opened_by_party: Whether the party opened it.
        known_stuck: Whether an attempt showed the party that the door was stuck.
        lock_observation: What the party knew of a *wizard lock* when it found the door locked.
        known_not_locked: Whether the party has learned that a door with no lock isn't locked.
        held_until_round: The game round at which a *hold portal* on the door ends.
        hold_caster_level: The level of the caster of the *hold portal*.
        known_held: Whether the party knows of the *hold portal*.
        wizard_lock_level: The level of the caster of a *wizard lock* on the door.
        wizard_lock_caster_id: The party member who cast the *wizard lock*.
        known_wizard_locked: Whether the party knows of the *wizard lock*.
        wizard_lock_pick_failures: The thieves whose pick failed at the *wizard lock* while the party didn't know of it.
    """

    model_config = ConfigDict(validate_assignment=True)

    open: bool = False
    """Whether the door stands open now. The party walks through an open door without opening it. A
    door whose spec sets `starts_open` is open until something closes it."""
    wedged: bool = False
    """Whether an iron spike holds the door, from [`WedgeDoor`][osrlib.crawl.commands.WedgeDoor]. A
    wedged door doesn't swing shut behind the party, and the party can't close it."""
    discovered: bool = False
    """Whether the party has found a secret door. Until a [`Search`][osrlib.crawl.commands.Search]
    for secret doors sets it, a `secret` door is a wall to the party. It has no effect on a normal
    door."""
    unlocked: bool = False
    """Whether a locked door has been unlocked, by a thief's
    [`PickLock`][osrlib.crawl.commands.PickLock], by a member's key (see
    [`DoorSpec.key_item_id`][osrlib.crawl.dungeon.DoorSpec.key_item_id]), or by a referee's
    [`SetDoorState`][osrlib.crawl.commands.SetDoorState]. Closing the door doesn't lock it again. Only a
    `SetDoorState` can."""
    unstuck: bool = False
    """Whether a door whose [`DoorSpec.stuck`][osrlib.crawl.dungeon.DoorSpec.stuck] is true has been freed for good, so
    that it opens with [`OpenDoor`][osrlib.crawl.commands.OpenDoor] once it has shut. Under
    [`Ruleset.forced_doors_stay_unstuck`][osrlib.core.ruleset.Ruleset.forced_doors_stay_unstuck], a successful
    [`ForceDoor`][osrlib.crawl.commands.ForceDoor], a *knock*, and a monster that opens the door set it. With that flag
    off, play never sets it, and the door is stuck again each time it shuts. A referee's
    [`SetDoorState`][osrlib.crawl.commands.SetDoorState] sets or clears it under either setting. It has no effect on a
    door that was never stuck. A save from osrlib 2.35.0 or earlier loads with it false."""
    opened_by_party: bool = False
    """Whether the party opened this door, with [`OpenDoor`][osrlib.crawl.commands.OpenDoor] or
    [`ForceDoor`][osrlib.crawl.commands.ForceDoor]. Only a door the party opened swings shut behind
    it, so a door that starts open, or that a referee opened, stays open. A monster that opens the door, in a chase or
    in a tactical battle, and a [`SetDoorState`][osrlib.crawl.commands.SetDoorState] that opens a shut door clear it, so
    the door stays open behind the party even when the party had opened it before."""
    known_stuck: bool = Field(default=False, exclude_if=not_)
    """Whether the party found the door stuck. A hidden *hold portal* gives the same impression.
    Opening the door clears the observation. The door may stick again once it shuts."""
    lock_observation: Literal["locked", "under_wizard_lock"] | None = Field(default=None, exclude_if=is_none)
    """What the party knew when it first found this door locked. A hidden *wizard lock* looks like any other lock
    (`"locked"`). Only a discovery made under a known *wizard lock* (`"under_wizard_lock"`) clears when
    that spell ends. Unlocking or opening the door clears either observation."""
    known_not_locked: bool = False
    """Whether the party has learned that this door, which has no lock, isn't locked. A thief's
    [`PickLock`][osrlib.crawl.commands.PickLock] that finds no lock sets it, and so does an
    [`OpenDoor`][osrlib.crawl.commands.OpenDoor] that opens the door or a
    [`ForceDoor`][osrlib.crawl.commands.ForceDoor] attempt at a stuck door, whether or not the door gives, because
    both checks stop at a lock. A [`CloseDoor`][osrlib.crawl.commands.CloseDoor] sets it too, because the
    party saw the open door's edge as it shut it. Only a door whose
    [`DoorSpec.locked`][osrlib.crawl.dungeon.DoorSpec.locked] is false gets it, and nothing clears it, because a
    [`SetDoorState`][osrlib.crawl.commands.SetDoorState] can't lock such a door. For a door with a lock, `unlocked`
    records what the party knows instead. While it's true,
    [`EdgeView.pick_lock_rejections`][osrlib.crawl.views.EdgeView.pick_lock_rejections] contains
    `exploration.lock.not_locked` for every thief at the door. A save from osrlib 2.16.0 or earlier has no such field
    and loads with it false. The party still knows a door in such a save that it opened, because the pick-lock check
    also reads `opened_by_party`, so the save gives the same view as a replay of its command log."""

    held_until_round: int | None = Field(default=None, ge=0)
    """The game round, on the session clock's `rounds` count, at which a *hold portal* on the door ends, or `None` for
    a door that isn't held. The door is held while the clock reads less than this. A cast of *hold portal* sets it
    ahead by the spell's duration, rolled on the effects stream when the spell is cast, and a referee's
    [`SetDoorState`][osrlib.crawl.commands.SetDoorState] sets it with `held_turns`. A *knock*, a member who breaks the
    hold with [`ForceDoor`][osrlib.crawl.commands.ForceDoor], a *dispel magic* at a cell beside the door, and a
    `SetDoorState` with `held_turns=0` end the hold and set it back to `None`, and so does the clock reaching it,
    which emits a [`DoorEvent`][osrlib.crawl.events.DoorEvent] at `exploration.door.hold_ended`: a player event when
    the party knew of the hold, and a referee event otherwise.

    A hold the party knows of refuses [`OpenDoor`][osrlib.crawl.commands.OpenDoor] and `ForceDoor` with
    `exploration.door.held`. A hold the party doesn't know of plays as a stuck door. `OpenDoor` reports
    `exploration.door.stuck`, and a `ForceDoor` is accepted and fails, with the noise and the
    `exploration.door.stuck` event of a failed attempt, after the roll a stuck door gets, whose result is ignored, so
    the hold never moves a draw. A member at least 3 levels above
    `hold_caster_level` breaks either hold with `ForceDoor`. A save from osrlib 2.17.0 or earlier loads with it
    `None`."""
    hold_caster_level: int | None = Field(default=None, ge=1)
    """The level of the caster of the *hold portal*, or `None` when the door isn't held. The OSE SRD's page says
    "Creatures with at least 3 Hit Dice more than the caster can open the held portal with one round of effort", and
    the session reads that as a member at least 3 levels above this level, who opens the door with `ForceDoor`."""
    known_held: bool = False
    """Whether the party knows of the *hold portal* on the door. A party member's cast sets it. The end of the hold
    clears it, and a referee's `SetDoorState` that holds a door that isn't held already leaves it false, because the
    party doesn't know of that hold. A `SetDoorState` that replaces a hold the party knows of keeps it true. While the
    door is held and this is true, [`EdgeView.door_held`][osrlib.crawl.views.EdgeView.door_held] is true."""
    wizard_lock_level: int | None = Field(default=None, ge=1)
    """The level of the caster of a *wizard lock* on the door, or `None` for a door with no wizard lock. The lock is
    permanent. A party member's cast of *wizard lock* sets it, a door whose
    [`DoorSpec.wizard_lock_level`][osrlib.crawl.dungeon.DoorSpec.wizard_lock_level] is set starts with it, a
    referee's [`SetDoorState`][osrlib.crawl.commands.SetDoorState] sets or lifts it, and a *dispel magic* at a cell
    beside the door can end it. A *knock* opens the door and
    leaves the lock, which applies again once the door is shut. A save from osrlib 2.17.0 or earlier loads with it
    `None`."""
    wizard_lock_caster_id: str | None = None
    """The id of the party member who cast the *wizard lock*, or `None` for a lock that the author wrote or the referee
    set. That member passes the lock freely, as the OSE SRD's page says: "Can freely pass through any portals locked
    by their own spell"."""
    known_wizard_locked: bool = False
    """Whether the party knows of the *wizard lock* on the door. A party member's cast sets it, and so does an
    `OpenDoor` or `ForceDoor` in which a member passes the lock. Lifting the lock clears it. While the door is
    wizard-locked and this is true, [`EdgeView.door_wizard_locked`][osrlib.crawl.views.EdgeView.door_wizard_locked]
    is true and [`EdgeView.pick_lock_rejections`][osrlib.crawl.views.EdgeView.pick_lock_rejections] contains
    `exploration.lock.wizard_locked` for every thief."""

    wizard_lock_pick_failures: dict[str, int] = {}
    """The thieves whose [`PickLock`][osrlib.crawl.commands.PickLock] failed at the *wizard lock* while the party didn't
    know of it, each with the thief's level at the time, keyed by member id. Such a pick is recorded as a failed pick
    in [`DungeonState.lock_failures`][osrlib.crawl.dungeon.DungeonState.lock_failures]. When the lock is lifted while
    the party knows of it, the session gives those attempts back, so the thieves can pick the ordinary lock that
    remains. Lifting the lock clears it. A save from osrlib 2.17.0 or earlier loads with it empty."""

    # `DungeonState.door` sets this hook on a state it returns for a door with no entry. Setting a field
    # calls the hook, which stores the state in `DungeonState.doors`. Reading the state never adds an entry.
    _write_through: Callable[[DoorState, str, Any], None] | None = PrivateAttr(default=None)

    def __setattr__(self, name: str, value: Any) -> None:
        """Set an attribute. For a field, also call the hook that stores a state from `DungeonState.door`."""
        super().__setattr__(name, value)
        if name in type(self).model_fields and self._write_through is not None:
            self._write_through(self, name, value)

    # A copy or a pickle is a separate snapshot, so it drops the hook and never writes to `DungeonState.doors`.

    def __copy__(self) -> Self:
        """Return a shallow copy that doesn't write to `DungeonState.doors`."""
        copied = super().__copy__()
        copied._write_through = None
        return copied

    def __deepcopy__(self, memo: dict[int, Any] | None = None) -> Self:
        """Return a deep copy that doesn't write to `DungeonState.doors`."""
        copied = super().__deepcopy__(memo)
        copied._write_through = None
        return copied

    def __getstate__(self) -> dict[Any, Any]:
        """Return the state to pickle, without the hook that writes to `DungeonState.doors`."""
        state = super().__getstate__()
        state["__pydantic_private__"] = {**(state["__pydantic_private__"] or {}), "_write_through": None}
        return state


class DroppedItem(_Model):
    """One stack of an ordinary item lying on the floor.

    A [`DropPile`][osrlib.crawl.dungeon.DropPile] contains these. Identical items stack, so five iron
    spikes are one entry with a quantity of 5, not five entries.

    Attributes:
        item_id: Which item this is.
        quantity: How many are in the stack.
    """

    model_config = ConfigDict(validate_assignment=True)

    item_id: str
    """The item's template id, from the built-in equipment catalog or the adventure's `items`."""
    quantity: int = Field(ge=1)
    """How many are in the stack, at least 1. The session removes a stack from the pile when it runs
    out."""


class _PartyDrop(_Model):
    """The part of a pile the party left here and how much of it already counted as brought."""

    model_config = ConfigDict(frozen=True)

    coins: Coins = Field(default=Coins(), exclude_if=lambda amount: not amount.total_coins)
    """The party's coins still in the pile, by denomination."""
    valuable_ids: tuple[str, ...] = Field(default=(), exclude_if=not_)
    """Instance IDs of the party's gems and jewellery still in the pile."""
    brought_cp: int = Field(default=0, ge=0, exclude_if=not_)
    """Value in copper pieces to restore to the starting treasure when the party recovers these goods."""


class DropPile(_Model):
    """Goods on the ground on one dungeon cell or hex.

    The pile combines goods left by [`DropItems`][osrlib.crawl.commands.DropItems], treasure from slain
    monsters, grants without a recipient, and anything the party couldn't carry. Goods scattered during
    a chase are lost. Use [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure] with `feature_id="pile"`
    where the party stands. The game reserves that ID for piles.

    [`DungeonState.piles`][osrlib.crawl.dungeon.DungeonState.piles] uses
    [`cell_ref`][osrlib.crawl.dungeon.cell_ref] keys. [`RegionState.piles`][osrlib.crawl.states.RegionState.piles]
    uses hex addresses. Show players only [`PlayerView.piles`][osrlib.crawl.views.PlayerView.piles].

    Attributes:
        items: The ordinary items in the pile.
        coins: The coins in the pile.
        valuables: The gems and jewellery in the pile.
        magic_items: The magic items in the pile.
        party_drops: Coins and valuables the party dropped, already included in the pile's totals.
    """

    model_config = ConfigDict(validate_assignment=True)

    items: list[DroppedItem] = []
    """The ordinary items lying here, one stack for each template id."""
    coins: Coins = Coins()
    """The coins lying here, by denomination."""
    valuables: list[ValuableInstance] = []
    """The gems and jewellery lying here, each with the id it had before it was dropped."""
    magic_items: list[MagicItemInstance] = []
    """The magic items lying here, each with the charges or quantity it had before it was dropped."""
    party_drops: _PartyDrop | None = Field(default=None, exclude_if=is_none)
    """Coins by denomination and valuables by instance ID that the party dropped, with the value
    already counted as brought. `None` means all treasure is unclaimed, as in piles loaded from a 3.1 save."""

    @model_validator(mode="after")
    def _drops_in_pile(self) -> Self:
        drop = self.party_drops
        if drop is None:
            return self
        for kind in COIN_VALUES_CP:
            if getattr(drop.coins, kind) > getattr(self.coins, kind):
                raise ValueError(f"the party dropped more {kind} than the pile holds")
        pieces = {piece.instance_id: piece.value_gp * 100 for piece in self.valuables}
        value = drop.coins.value_cp
        for name in drop.valuable_ids:
            if name not in pieces:
                raise ValueError("a dropped valuable is missing from the pile or counted twice")
            value += pieces.pop(name)
        if value < drop.brought_cp:
            raise ValueError("the party brought more than it dropped")
        return self


class KeyedGroupState(_Model):
    """One group of a keyed area's monsters, as the session keeps it between visits.

    The session spawns a keyed area's monsters once, the first time the party enters the area, and
    records each group here, in
    [`DungeonState.keyed_groups`][osrlib.crawl.dungeon.DungeonState.keyed_groups]. When the
    encounter ends with some of them still standing, the session keeps those survivors and the
    treasure they carry in the record. The next time the party enters the area, the encounter opens
    with the same survivors in the same groups, with their current hit points and their treasure, instead of a new
    group. Each encounter gives the group a new
    [`EncounterGroup.id`][osrlib.crawl.encounter.EncounterGroup.id], so the record doesn't include one.

    Attributes:
        monster_ids: The group's monsters that are still standing.
        member_treasure: The treasure each of them carries, by monster id.
        group_treasure: The treasure the group shares, or `None`.
        ended_round: The round the area's encounter last ended, or `None`.
        line: The keyed encounter line the group's monsters came from, or `None`.
        stance: How the group regarded the party when the encounter ended, or `None`.
    """

    model_config = ConfigDict(validate_assignment=True)

    monster_ids: list[str] = Field(min_length=1)
    """The ids of the group's monsters, in spawn order. Pass one to
    [`GameSession.combatant`][osrlib.crawl.session.GameSession.combatant] to get the monster. While
    the area's encounter is open, it lists every monster the group had when the encounter opened.
    When the encounter ends, the session drops each one that was slain or routed."""
    member_treasure: dict[str, TreasureBundle] = {}
    """The treasure each surviving monster carries, keyed by monster id, as
    [`EncounterGroup.member_treasure`][osrlib.crawl.encounter.EncounterGroup.member_treasure] held it
    when the encounter ended. It's empty while the area's encounter is open, because the encounter's
    groups hold the treasure then."""
    group_treasure: TreasureBundle | None = None
    """The treasure the group shares, as
    [`EncounterGroup.group_treasure`][osrlib.crawl.encounter.EncounterGroup.group_treasure] held it
    when the encounter ended, or `None`. It's `None` while the area's encounter is open."""
    ended_round: int | None = None
    """The session clock's round count when the area's encounter last ended, or `None` while the
    encounter is open and before it first ends. When the encounter opens again, each wounded
    survivor recovers 1d3 hit points for each full day since this round, as natural healing, up to
    its maximum."""
    line: int | None = Field(default=None, ge=0, le=99)
    """The index in the area's [`KeyedEncounter.monsters`][osrlib.crawl.dungeon.KeyedEncounter.monsters] of the
    line the group's monsters came from. The session sets it when the monsters spawn, one group for each line, and a
    group that splits off in a battle keeps its line when the session records it. A battle reads it for a line's
    [`leader_line`][osrlib.crawl.dungeon.KeyedMonster.leader_line]. `None` for a record that a save from osrlib
    2.18.0 or earlier contains. That save's adventure has no `leader_line`, because the save contains the adventure it
    started with. Loading a save refuses a line that isn't one of the area's."""
    stance: ReactionResult | None = None
    """The stance the area's encounter ended with, or `None` while the encounter is open, before it first ends, and in a
    record from a save made before the field existed. An encounter in which the party fought the group leaves it
    `"hostile"`, or `"attacks"` when that was its stance. One that ended with the outcome `"parley"` leaves it at
    least `"indifferent"`, even after a fight.

    A group left `"indifferent"` or `"friendly"` lets the party be: no encounter opens when the party walks in, and an
    [`Approach`][osrlib.crawl.commands.Approach] opens one at this stance. A group left `"hostile"` or `"attacks"` opens
    the next encounter `"hostile"`, with no reaction roll and whatever the author's stance, except that monsters of a
    kind that always attacks, with no stance from the author, attack at once again. After `"uncertain"`, and with
    `None`, the next entry opens the encounter with the author's stance or a new reaction roll."""


def _pile_goods(
    equipment: EquipmentCatalog, pile: DropPile
) -> list[ItemTemplate | MagicItemInstance | ValuableInstance]:
    """Return the things in a pile as the objects that item names are built from, for the view and the pile events.

    A mundane entry is named by the template `equipment` has under its catalog id, and an entry whose id the catalog
    lacks is left out, so it has no name. The magic items and the valuables are named as they are.
    """
    goods: list[ItemTemplate | MagicItemInstance | ValuableInstance] = []
    for entry in pile.items:
        try:
            goods.append(equipment.get(entry.item_id))
        except ValueError:
            continue
    goods.extend(pile.magic_items)
    goods.extend(pile.valuables)
    return goods


def _records_trap_state(state: DungeonState, ref: str) -> Literal["found", "sprung", "removed"] | None:
    """The `trap_state` that a trap's records show, before any belief: what the party would see if it had seen it all.

    A trap that a referee disarmed or sprang before the party knew of it shows nothing. A removed trap shows
    `"removed"`, a sprung one `"sprung"`, a found one `"found"`, and a resetting trap the party saw go off `"sprung"`.
    """
    if ref in state.unnoticed_traps:
        return None
    if ref in state.removed_traps:
        return "removed"
    if ref in state.sprung_traps:
        return "sprung"
    if ref in state.found_traps:
        return "found"
    if ref in state.reset_traps:
        # A trap that resets armed itself again, but the party saw it go off.
        return "sprung"
    return None


def _known_trap_state(state: DungeonState, ref: str) -> Literal["found", "sprung", "removed"] | None:
    """The state of a trap as the party last learned it, or `None` for a trap the party doesn't know of.

    It's the one answer to what the players have been told about a trap: the player view's `trap_state` on an area,
    an edge, and a feature reads it, and so do the refusals of `RemoveTreasureTrap`. An entry in
    `DungeonState.trap_beliefs` is what the party last learned about a trap that changed while it wasn't looking, and
    it comes first. Without one, the records show it.
    """
    belief = state.trap_beliefs.get(ref)
    if belief is not None:
        return belief
    return _records_trap_state(state, ref)


class _KnownTrapStates(Mapping[str, Literal["found", "sprung", "removed"]]):
    """What the party knows of each trap, by the trap's reference, worked out for each reference when it's asked for.

    Building the whole mapping for one condition takes a step for each trap in the save.
    """

    def __init__(self, state: DungeonState) -> None:
        self._state = state

    def _refs(self) -> dict[str, None]:
        state = self._state
        return dict.fromkeys(
            (*state.found_traps, *state.sprung_traps, *state.removed_traps, *state.reset_traps, *state.trap_beliefs)
        )

    def __getitem__(self, ref: str) -> Literal["found", "sprung", "removed"]:
        known = _known_trap_state(self._state, ref)
        if known is None:
            raise KeyError(ref)
        return known

    def __iter__(self) -> Iterator[str]:
        return (ref for ref in self._refs() if _known_trap_state(self._state, ref) is not None)

    def __len__(self) -> int:
        return sum(1 for _ in self)


def _trap_found(state: DungeonState, ref: str) -> bool:
    """Whether the party has found a trap and still believes it armed, so it doesn't spring and no search finds it.

    A trap in `found_traps` that a referee re-armed while the party wasn't looking, after the party saw it removed or
    sprung, is not found: the party believes it spent, so it springs when the party triggers it, and a member who
    hasn't tried finds it with a `Search` or an `InspectTreasure`, as for a trap the party never knew of.
    """
    return ref in state.found_traps and state.trap_beliefs.get(ref, "found") == "found"


def _learn_trap(state: DungeonState, ref: str) -> None:
    """Drop the party's belief about a trap once the players see its true state: it sprang, or the party found it."""
    state.trap_beliefs.pop(ref, None)


class DungeonState(_Model):
    """Everything that play has changed in the dungeons: the overlay the session keeps beside the content.

    The adventure you wrote never changes. The running session records what happens to it here, and
    a save contains it. [`GameSession.new`][osrlib.crawl.session.GameSession.new] creates one, and the
    command handlers change it. Read it through
    [`GameSession.view`][osrlib.crawl.session.GameSession.view] instead of reading the session's
    copy, so each audience sees only what it is allowed to see. The referee view's `dungeon_state`
    is a copy of it.

    The overlay refers to content by strings, not by object, so it serializes as flat data and never
    repeats the adventure. It uses four formats of key:

    - `"{dungeon}:{level}"` keys `explored` and `seen`, like `"crypt:1"`.
    - [`edge_ref`][osrlib.crawl.dungeon.edge_ref] keys doors, like `"crypt:1:1,0:west"`.
    - `"{dungeon}:{level}:{id}"` is an *area reference* or a *feature reference*, to an area or a
      feature you wrote, like `"crypt:1:shrine"`.
    - [`cell_ref`][osrlib.crawl.dungeon.cell_ref] keys drop piles, like `"cell:crypt:1:2,3"`.

    Constructing the state raises `pydantic.ValidationError` for an `explored` or `seen` key that isn't of the
    `"{dungeon}:{level}"` form with a whole-number level, and for a `doors` key or a reference in `trap_doors` that
    isn't of the `edge_ref` form with whole numbers and a side of the cell, because the views and the session split
    these references to read them. A key that is well formed but
    refers to a dungeon or a level the adventure doesn't have still loads, and the views pass over it.

    `explored` and `seen` are both maps of cells, and they mean different things. `explored` contains
    the cells the party has walked into, and the session uses it for movement cost. `seen` contains the
    cells the party's light has shown it, and only the player view reads it, so a map can still show
    a room the party looked into and walked past.

    The attempt records are here because they are game state that a save has to include: who has
    listened at a door, who has searched a cell for a kind of thing, and which thief failed a lock,
    at what level.

    Attributes:
        location: Where the party is.
        explored: Cells the party has walked into.
        seen: Cells the party's light has shown it.
        doors: What has happened to each door.
        sprung_traps: Traps that have gone off.
        removed_traps: Treasure traps a thief has taken out.
        found_traps: Traps the party has found.
        trap_doors: The edges at which the party learned of a room trap from outside its area.
        unnoticed_traps: Traps a referee disarmed or sprang before the party knew of them.
        reset_traps: Room traps that sprang in play and armed themselves again.
        trap_beliefs: What the party last learned about each trap whose state changed while it wasn't looking.
        found_tricks: Construction tricks the party has found.
        found_caches: Hidden caches the party has found.
        found_transitions: Hidden transitions the party has found.
        emptied_caches: Authored caches the party has emptied.
        piles: What is lying on the floor, by cell.
        generated_caches: Treasure the session rolled, by cache id.
        generated_treasure_areas: Areas whose treasure the session has already rolled.
        generated_lair_hoards: Areas whose keyed encounter's hoard the session has already rolled.
        resolved_encounters: Areas whose keyed encounter has been cleared.
        keyed_groups: The monsters of each keyed area met and not yet cleared.
        entry_checked_area: The area whose keyed encounter was checked for during the party's present stay.
        entry_found_away: The area whose entry check found its monsters away for the party's present stay.
        listen_attempts: Who has listened at each door.
        search_attempts: Who has searched each cell for what.
        inspect_attempts: Who has inspected each cache for traps.
        removal_attempts: Who has tried to remove each trap.
        lock_failures: Which thief failed each lock, and at what level.
    """

    # `GameSession` stores here the function that `door` calls to start a new state from the door's
    # `DoorSpec`. A slot sits outside the fields and the private attributes, so equality, copies,
    # pickles, and saves all leave it out. A copy or a loaded save has none until a session takes it.
    __slots__ = ("_new_door",)

    model_config = ConfigDict(validate_assignment=True, validate_default=True)

    location: PartyLocation = PartyLocation(kind="town")
    """Where the party is: in town, or on a dungeon cell. A new session starts in town."""
    explored: dict[str, list[Position]] = {}
    """The cells the party has walked into, as lists of positions keyed `"{dungeon}:{level}"`. The
    session uses it for movement cost: a step into an explored cell takes a third of the time of a
    step into a new one. The player view also shows only the drop piles on explored cells."""
    seen: dict[str, list[Position]] = {}
    """The cells the party's light has shown it, as lists of positions keyed `"{dungeon}:{level}"`.
    It is what the party remembers of the map. Only the player view reads it, and it never affects
    movement cost. [`mark_seen`][osrlib.crawl.dungeon.DungeonState.mark_seen] adds new cells in
    sorted `(x, y)` order, so the same game always saves the same bytes."""
    doors: dict[str, DoorState] = {}
    """Each door's [`DoorState`][osrlib.crawl.dungeon.DoorState], keyed by
    [`edge_ref`][osrlib.crawl.dungeon.edge_ref]. A door gets an entry the first time it changes in
    play, so an unchanged door has none. Read one through
    [`door`][osrlib.crawl.dungeon.DungeonState.door]."""
    sprung_traps: list[str] = []
    """The traps that have sprung, as area or feature references. A sprung trap never springs
    again, until a referee's [`SetTrapState`][osrlib.crawl.commands.SetTrapState] arms it. A room trap
    with [`TrapSpec.resets`][osrlib.crawl.dungeon.TrapSpec.resets] set goes in `reset_traps` instead when
    it springs in play."""
    removed_traps: list[str] = []
    """The disarmed traps, as area or feature references: treasure traps a thief has taken out with
    [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap], and room traps and treasure traps
    that a referee's [`SetTrapState`][osrlib.crawl.commands.SetTrapState] disarmed. A removed trap
    never springs, until `SetTrapState` arms it again."""
    found_traps: list[str] = []
    """The traps the party has found, as area or feature references: room traps from a
    [`Search`][osrlib.crawl.commands.Search], and treasure traps from a thief's
    [`InspectTreasure`][osrlib.crawl.commands.InspectTreasure]. A room trap here no longer springs. A
    treasure trap here can still spring when the party opens the cache, and it has to be here before
    [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap] can take it out. A trap here that the party
    saw removed or sprung, and that a referee armed again without the party seeing it, counts as one the party hasn't
    found until it springs or a member finds it again, because the party believes it spent."""
    trap_doors: dict[str, list[str]] = {}
    """The edges at which the party learned of a room trap from outside its area, as lists of
    [`edge_ref`][osrlib.crawl.dungeon.edge_ref] values keyed by the trap's area reference. For a trap
    whose [`TrapSpec.trigger`][osrlib.crawl.dungeon.TrapSpec.trigger] is `"open"`, each edge is a door: a
    [`Search`][osrlib.crawl.commands.Search] that finds the trap through a door adds that door, and opening
    a door that springs the trap adds that door. For a trap whose trigger is `"enter"`, each edge is the
    open side or the open door a `Search` found the trap across, and the cell beyond it is the cell of the
    trapped area that the party knows holds the trap. The area's trigger tells the two apart. The player
    view reads it for [`EdgeView.trap_state`][osrlib.crawl.views.EdgeView.trap_state]. A save from osrlib 2.11.0 has
    none, so a trap that such a save found or sprung at a door shows on that door only once the party
    walks the trapped area's cell beside it."""
    unnoticed_traps: list[str] = []
    """The traps that a referee's [`SetTrapState`][osrlib.crawl.commands.SetTrapState] disarmed or
    sprang while the party didn't know of them, as area or feature references. The party knows of a
    trap once it has found it, seen it spring, or removed it. The player view shows no trap state for
    a trap here, so the players don't learn of a trap they never met. Each one is also in
    `removed_traps` or `sprung_traps`. Arming the trap again with `SetTrapState` takes it off this list."""
    reset_traps: list[str] = []
    """The room traps with [`TrapSpec.resets`][osrlib.crawl.dungeon.TrapSpec.resets] set that have sprung in
    play, as area references. A trap here armed itself again when it sprang, so springing it in play doesn't put
    it in `sprung_traps`. This list records only that the party saw the trap go off. Whether the trap rolls comes
    from the other records, which can hold it at the same time: `found_traps` once a
    [`Search`][osrlib.crawl.commands.Search] finds it, and `sprung_traps` or `removed_traps` once a referee's
    [`SetTrapState`][osrlib.crawl.commands.SetTrapState] springs or disarms it. A trap here and in none of those
    still rolls when the party triggers it, and the player view shows it as `"sprung"`. A `SetTrapState` that
    arms a trap the party knows of takes it off this list. A save from osrlib 2.16.0 or earlier has none."""
    trap_beliefs: dict[str, Literal["found", "sprung", "removed"]] = {}
    """What the party last learned about each trap whose true state has changed since without the party seeing it,
    as `trap_state` values keyed by the trap's area or feature reference.

    A referee's [`SetTrapState`][osrlib.crawl.commands.SetTrapState] with `witnessed=False` changes a trap the party
    knows of without the players seeing it, like keepers who reset a pit the party sprang. The true state goes in the
    other records, which play reads, and the state the player view showed before the change goes here, which the
    player view and the refusals of [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap] read. A trap
    has an entry only while the two differ. The entry goes when the party meets the trap again and the players see
    what it is now: it springs, a [`Search`][osrlib.crawl.commands.Search] or an
    [`InspectTreasure`][osrlib.crawl.commands.InspectTreasure] finds it, a thief's `RemoveTreasureTrap` reaches it,
    the party sees a found trap on a cache fail to fire when it opens the cache, or a `SetTrapState` that the party
    witnesses rules on it. A save from osrlib 2.18.0 or earlier has none."""
    found_tricks: list[str] = []
    """The construction tricks the party has found with a
    [`Search`][osrlib.crawl.commands.Search] for construction, as feature references."""
    found_caches: list[str] = []
    """The hidden caches the party has found, as feature references, such as `"crypt:1:flagstone"`.

    A cache whose [`FeatureSpec.hidden`][osrlib.crawl.dungeon.FeatureSpec.hidden] is set gets an entry when a
    [`Search`][osrlib.crawl.commands.Search] for `secret_doors` finds it, or when the referee's
    [`SetHiddenState`][osrlib.crawl.commands.SetHiddenState] sets it found. `SetHiddenState` with `found=False`
    removes the entry. A save from osrlib 2.17.0 or earlier has none, and it has no hidden caches either."""
    found_transitions: list[str] = []
    """The hidden transitions the party has found, each as the [`cell_ref`][osrlib.crawl.dungeon.cell_ref] of the cell
    it stands on, such as `"cell:crypt:1:2,3"`, with `":"` and the side added for a passage, such as
    `"cell:crypt:1:2,3:east"`.

    A transition whose [`TransitionSpec.hidden`][osrlib.crawl.dungeon.TransitionSpec.hidden] is set gets an entry when
    a [`Search`][osrlib.crawl.commands.Search] for `secret_doors` finds it, when the party arrives on its cell by a
    transition it leads back to, or when the referee's [`SetHiddenState`][osrlib.crawl.commands.SetHiddenState] sets
    it found. `SetHiddenState` with `found=False` removes the entry. A save from osrlib 2.17.0 or earlier has none, and
    it has no hidden transitions either."""
    emptied_caches: list[str] = []
    """The caches you wrote that the party has emptied, as feature references. The party gets nothing
    more from an emptied cache. A cache the session rolled isn't listed here. The session removes it
    from `generated_caches` instead."""
    piles: dict[str, DropPile] = {}
    """What lies on the floor, keyed by [`cell_ref`][osrlib.crawl.dungeon.cell_ref]. See
    [`DropPile`][osrlib.crawl.dungeon.DropPile]."""
    generated_caches: dict[str, GeneratedCache] = {}
    """Treasure the session rolled, keyed by cache id, like `"cache-0001"`. A
    [`HoardGeneratedEvent`][osrlib.crawl.events.HoardGeneratedEvent] reports the id,
    [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure] with that id takes the cache, and taking it
    removes the entry. See [`GeneratedCache`][osrlib.crawl.dungeon.GeneratedCache]."""
    generated_treasure_areas: list[str] = []
    """The areas whose [`AreaTreasureSpec`][osrlib.crawl.dungeon.AreaTreasureSpec] the session has
    already rolled, as area references, so the session doesn't roll a room's treasure again when the
    party enters it a second time."""
    generated_lair_hoards: list[str] = []
    """The areas whose [`KeyedEncounter`][osrlib.crawl.dungeon.KeyedEncounter] hoard the session has
    already rolled, as area references.

    The session rolls a lair's hoard the first time the party meets its monsters. If the party leaves
    and comes back, it meets the survivors that `keyed_groups` kept, and the session doesn't roll the
    hoard again. The party finds the cache from the first visit, or nothing if it took that cache."""
    resolved_encounters: list[str] = []
    """The areas whose keyed encounter ended with every one of the area's monsters slain or routed, or that a
    referee's [`EndEncounter`][osrlib.crawl.commands.EndEncounter] with `resolve_area=True` cleared, as area
    references. When the party enters one of these areas again, no monsters spawn, and the treasure caches
    in it are no longer guarded."""
    keyed_groups: dict[str, list[KeyedGroupState]] = {}
    """The monsters of each keyed area that the party has met and not yet cleared, keyed by area reference.

    The session spawns an area's monsters the first time the party enters it, and records their groups
    here, each a [`KeyedGroupState`][osrlib.crawl.dungeon.KeyedGroupState]. When the encounter ends, it
    drops the monsters that were slain or routed, and records the treasure the others carry. The next
    time the party enters the area, the encounter opens with those survivors instead of a new group, so
    the count, the hit points, and the carried treasure are rolled once. When no survivor is left, the
    session removes the entry and adds the area to `resolved_encounters`.

    The entry lists monster ids that the session minted, never anything that the adventure authored. A
    save from osrlib 2.16.0 or earlier has no entries, so the next time such a party enters an
    unresolved area, the session spawns a new group and records it."""
    entry_checked_area: str | None = None
    """The area whose keyed encounter the session has already checked for during the party's present stay
    in it, as an area reference, or `None`.

    After every arrival, the session compares the area the party stands in with this field. When they
    differ, the party has entered the area: the session sets this field to the area, or to `None` for a
    cell outside every area, and opens the area's keyed encounter if it isn't resolved. When they're the
    same, the party has only moved within the area, so no encounter opens. A stair, a passage, a slide,
    and the way in from town each count as entering the area the party lands in, and a trip to town clears
    the field. [`PlaceParty`][osrlib.crawl.commands.PlaceParty] runs no arrival checks. It keeps the field
    only when it puts the party in the area the field names, and otherwise sets it to `None`, so the party's
    next step into an area from outside it, or its first step inside an area it was placed in, opens the
    area's encounter. A placement in town clears it. A save from osrlib 2.16.0 or earlier has `None`, so its
    party's first step inside an unresolved area opens the encounter once."""
    entry_found_away: str | None = None
    """The area whose entry check found its monsters away, because its
    [`KeyedEncounter.requires`][osrlib.crawl.dungeon.KeyedEncounter.requires] didn't hold, as an area
    reference, or `None`.

    Whether the monsters are home is decided when the party enters the area and holds for the party's stay
    there, so a flag or an item that changes while the party stands in the room neither brings the monsters
    home nor sends away the ones the party can see. Every change of `entry_checked_area` decides this field
    in one place: the session sets it when the party enters an area whose condition doesn't hold, the move
    back after an evasion included, and clears it otherwise. While it names the area the party is
    in, no encounter opens and the area's caches aren't guarded. A save from osrlib 2.17.0 or earlier has
    `None`, and it can't stand in a conditional room, because `requires` is newer than that release."""
    listen_attempts: dict[str, list[str]] = {}
    """Which characters have listened at each door, as lists of character ids keyed by
    [`edge_ref`][osrlib.crawl.dungeon.edge_ref]. Each character gets one try at each door, so a bad
    roll stands."""
    search_attempts: dict[str, list[str]] = {}
    """Which characters have searched each cell for each kind of thing, as lists of character ids
    keyed `"{cell_ref}:{kind}"`. The kind is the `kind` of the
    [`Search`][osrlib.crawl.commands.Search], like `"cell:crypt:1:2,3:secret_doors"`. Each character
    gets one try for each kind on each cell. Discovering a secret door gives back the `room_traps` tries on both
    cells it joins, hiding a discovered secret door again with
    [`SetDoorState`][osrlib.crawl.commands.SetDoorState] gives back the `secret_doors` tries on both, hiding a found
    cache or transition again with
    [`SetHiddenState`][osrlib.crawl.commands.SetHiddenState] gives back the `secret_doors` tries on the cells where a
    search finds it, and arming a room trap the party knew of with
    [`SetTrapState`][osrlib.crawl.commands.SetTrapState] gives back the `room_traps` tries on the cells the party
    knows lie at that trap: the area's walked cells, the cells of the edges where the party met it from outside, and
    their neighbours across an open side or a known door."""
    inspect_attempts: dict[str, list[str]] = {}
    """Which characters have inspected each cache for traps, as lists of character ids keyed by
    feature reference. Each character gets one try at each cache, until a referee's
    [`SetTrapState`][osrlib.crawl.commands.SetTrapState] arms the cache's trap again after the party
    knew of it."""
    removal_attempts: dict[str, list[str]] = {}
    """Which characters have tried to remove each treasure trap, as lists of character ids keyed by
    feature reference. Each character gets one try at each trap, until a referee's
    [`SetTrapState`][osrlib.crawl.commands.SetTrapState] arms it again after the party knew of it. A
    failed try springs the trap, unless
    [`Ruleset.failed_trap_removal_springs`][osrlib.core.ruleset.Ruleset.failed_trap_removal_springs] is off."""
    lock_failures: dict[str, dict[str, int]] = {}
    """Which thieves failed to pick each lock, keyed by [`edge_ref`][osrlib.crawl.dungeon.edge_ref].
    Each value maps a character id to the thief's level at the time. A thief who failed a lock can
    try it again after gaining a level, so the session records the level."""

    @field_validator("explored", "seen")
    @classmethod
    def _level_keys_parse(cls, value: dict[str, list[Position]]) -> dict[str, list[Position]]:
        for key in value:
            _level_key_parts(key)
        return value

    @field_validator("doors")
    @classmethod
    def _door_keys_parse(cls, value: dict[str, DoorState]) -> dict[str, DoorState]:
        for ref in value:
            _edge_ref_parts(ref)
        return value

    @field_validator(
        "sprung_traps",
        "removed_traps",
        "found_traps",
        "unnoticed_traps",
        "reset_traps",
        "found_tricks",
        "found_caches",
        "found_transitions",
        "emptied_caches",
        "generated_treasure_areas",
        "generated_lair_hoards",
        "resolved_encounters",
    )
    @classmethod
    def _refs_are_quick_to_find(cls, value: list[str]) -> list[str]:
        return _RefList(value)

    @field_validator("trap_doors")
    @classmethod
    def _trap_door_refs_parse(cls, value: dict[str, list[str]]) -> dict[str, list[str]]:
        for refs in value.values():
            for ref in refs:
                Direction(_edge_ref_parts(ref)[3])
        return value

    def is_explored(self, dungeon_id: str, level_number: int, position: Position) -> bool:
        """Return whether the party has walked into a cell.

        The session reads it for movement cost: a step into an explored cell takes a third of the
        time of a step into a new one. Call it to shade a map, or to work out what a move will cost.

        Args:
            dungeon_id: The dungeon's id.
            level_number: The level's number.
            position: The cell.

        Returns:
            True when the party has walked into the cell. False for a cell the party has only seen by
            its light.

        Examples:
            ```python
            from osrlib.crawl.dungeon import DungeonState

            state = DungeonState()
            state.mark_explored("crypt", 1, (0, 0))
            state.mark_seen("crypt", 1, [(1, 0)])
            print(state.is_explored("crypt", 1, (0, 0)), state.is_explored("crypt", 1, (1, 0)))
            # True False
            ```
        """
        return position in self.explored.get(f"{dungeon_id}:{level_number}", [])

    def mark_explored(self, dungeon_id: str, level_number: int, position: Position) -> None:
        """Mark a cell as walked into.

        The session calls it each time the party arrives on a cell, so you rarely call it yourself.
        A cell you mark on a running session isn't in the command log, so
        [`replay_game`][osrlib.persistence.replay_game] doesn't reproduce it. Marking a cell twice
        changes nothing.

        Args:
            dungeon_id: The dungeon's id.
            level_number: The level's number.
            position: The cell.
        """
        key = f"{dungeon_id}:{level_number}"
        cells = self.explored.get(key)
        if cells is None:
            self.explored[key] = [position]
        elif position not in cells:
            cells.append(position)

    def mark_seen(self, dungeon_id: str, level_number: int, positions: Iterable[Position]) -> None:
        """Mark cells as seen, meaning the party's light has shown them.

        The session calls it after every accepted command, so you rarely call it yourself. Only the
        player view reads seen cells, so its map can still show a room the party's light reached
        after the party has walked on. Seen cells don't affect movement cost, which comes from
        [`is_explored`][osrlib.crawl.dungeon.DungeonState.is_explored]. They don't make drop piles
        visible either: the player view shows piles only on cells the party has walked into, which is
        where piles form.

        Marking a cell twice changes nothing. This method adds new cells in sorted `(x, y)` order,
        whatever order you pass them in, so the same game always saves the same bytes.

        Args:
            dungeon_id: The dungeon's id.
            level_number: The level's number.
            positions: The cells to add. Cells already marked are skipped.
        """
        key = f"{dungeon_id}:{level_number}"
        fresh = sorted(set(positions) - set(self.seen.get(key, [])))
        if fresh:
            self.seen.setdefault(key, []).extend(fresh)

    def door(self, ref: str) -> DoorState:
        """Return one door's current state, which you can read or change.

        The session adds a door's entry to `doors` only when something in play changes the door. Use
        this method to get a door's state whether or not that has happened yet. Reading the state never
        changes `doors`.

        - When the door has an entry, the method returns that entry. Writing to it writes to `doors`.
        - When the door has no entry, the method returns a new state and doesn't store it. The first
          time you set one of its fields, the state becomes the door's entry in `doors`. If the door
          has gained an entry in the meantime, the write goes to that entry instead.

        A new state starts from the door as you wrote it in its
        [`DoorSpec`][osrlib.crawl.dungeon.DoorSpec], the same way as the entry the session's own
        commands store. For a door whose `starts_open` is set, `open` reads `True`, and a door whose
        `wizard_lock_level` is set reads that level in `wizard_lock_level`. Every other field reads
        its default, `False` or `None`. So setting one field changes only that field. For example,
        `door(ref).discovered = True` on a door that starts open stores an entry that is open and
        discovered, and the party can still walk through.

        The method finds the `DoorSpec` in the adventure of the session that holds this state as its
        [`GameSession.dungeon_state`][osrlib.crawl.session.GameSession.dungeon_state], whether you made
        the session with [`GameSession.new`][osrlib.crawl.session.GameSession.new] or
        [`load_game`][osrlib.persistence.load_game]. A `DungeonState` you make yourself has no adventure,
        and neither has a reference that names no door in the adventure. For those, a new state reads
        `False` in every field.

        To show doors the way the party sees them, read the player view from
        [`GameSession.view`][osrlib.crawl.session.GameSession.view].

        Args:
            ref: The door's [`edge_ref`][osrlib.crawl.dungeon.edge_ref]. You get the same reference
                from either side of a door, so either side reaches the same state.

        Returns:
            The door's entry in `doors`, or a new state that starts from the door's `DoorSpec` and
            becomes the entry the first time you set one of its fields.

        Examples:
            ```python
            from osrlib.crawl.dungeon import Direction, DungeonState, edge_ref

            state = DungeonState()
            # Both sides of one door give the same reference, and so the same state. The east
            # side of cell (0, 0) is the west side of cell (1, 0). edge_ref always names an edge
            # by its north or west side, so both calls return "crypt:1:1,0:west".
            east_side = edge_ref("crypt", 1, (0, 0), Direction.EAST)
            west_side = edge_ref("crypt", 1, (1, 0), Direction.WEST)
            state.door(east_side).open = True
            print(state.door(west_side).open, list(state.doors))
            # True ['crypt:1:1,0:west']
            ```
        """
        state = self.doors.get(ref)
        if state is not None:
            return state
        new_door: Callable[[str], DoorState] | None = getattr(self, "_new_door", None)
        state = DoorState() if new_door is None else new_door(ref)
        state._write_through = lambda written, name, value: self._write_door(ref, written, name, value)
        return state

    def _start_doors_from(self, new_door: Callable[[str], DoorState]) -> None:
        """Make `door` start each new state with `new_door(ref)` instead of an all-`False` state."""
        object.__setattr__(self, "_new_door", new_door)

    def _write_door(self, ref: str, state: DoorState, name: str, value: Any) -> None:
        """Store a state from `door` on its first field write, or copy the write to an entry stored since."""
        stored = self.doors.get(ref)
        if stored is None:
            state._write_through = None
            self.doors[ref] = state
        elif stored is not state:
            setattr(stored, name, value)

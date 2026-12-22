"""Generate fresh dungeons from a seed: a whole stocked adventure, or only the map of rooms, doors, and stairs.

Use this module when your game wants a new dungeon each time a game starts, with no author involved. Like
[`osrlib.crawl.stocking`][osrlib.crawl.stocking], it's an authoring tool, not part of play: it reads no
session, emits no events, and returns the same document types you would write by hand, so a generated
dungeon validates, saves, and plays like any other.

Most games need one call, and a client that offers the sizes reads one table:

- [`generate_adventure`][osrlib.crawl.generation.generate_adventure] takes a name, a town, a seed, and a
  size, and returns a [`GeneratedAdventure`][osrlib.crawl.generation.GeneratedAdventure]: a validated
  [`Adventure`][osrlib.crawl.adventure.Adventure] with a lair on each level and every room stocked, ready
  for [`GameSession.new`][osrlib.crawl.session.GameSession.new], and a report of what the dice gave.
- [`ADVENTURE_SIZES`][osrlib.crawl.generation.ADVENTURE_SIZES] states what each size gives, as an
  [`AdventureSize`][osrlib.crawl.generation.AdventureSize] with the number of levels and their layout.

When you want the map alone, to fill the rooms yourself or with
[`stock_level`][osrlib.crawl.stocking.stock_level], use the geometry members, in the order you use them:

- [`LayoutSettings`][osrlib.crawl.generation.LayoutSettings] sets the grid size, the number of rooms, and
  the odds of stuck, locked, and secret doors. `LayoutSettings()` gives a 30 by 30 level of 13 rooms.
- [`generate_level`][osrlib.crawl.generation.generate_level] lays out one level and returns a
  [`GeneratedLevel`][osrlib.crawl.generation.GeneratedLevel]: the
  [`LevelSpec`][osrlib.crawl.dungeon.LevelSpec], the cell it chose for a way down, and the ids of its
  hidden rooms.
- [`generate_dungeon`][osrlib.crawl.generation.generate_dungeon] lays out several levels, joins them with
  stairs both ways, and returns a [`GeneratedDungeon`][osrlib.crawl.generation.GeneratedDungeon] whose
  [`DungeonSpec`][osrlib.crawl.dungeon.DungeonSpec] you put in an
  [`Adventure`][osrlib.crawl.adventure.Adventure].

**How a level is laid out.** osrlib calls the method *accretion*: the level starts from the cell where the
party arrives and grows outward, one piece at a time, by attaching a room, a passage with a room at its end,
a row of rooms along a corridor, or a block of rooms that share walls to a wall of the floor laid so far.
osrlib calls every room or corridor cell *floor*. Then it adds loops, places the stairs down where the
*path*, the shortest route through the level, from the arrival cell is longest, and adds a few
dead-end passages and alcoves. The B/X rules give no procedure for drawing a map, so this one is osrlib's,
and the adaptations register at https://mmacy.github.io/osrlib-python/adaptations/ records it.

Every level it returns meets these guarantees:

- It passes [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] once you put it in an
  adventure.
- It has exactly `room_count` rooms, none smaller than 4 cells. A room is an area whose number is its key:
  its id is `"1"`, `"2"`, and so on, in order of the length of the path from the arrival cell.
- The party can reach every room and the stairs from the arrival cell through open edges and doors that
  are neither locked nor secret. A door on the only way can be stuck, so the party may have to force it.
- The arrival cell and the stairs cell are corridor, outside every room.
- A *hidden room* is a room whose only way in is one secret door. The party reaches it only after it finds
  that door, and nothing lies beyond it. Hidden rooms are numbered after every other room.

**Determinism.** Every draw comes from the [`RngStream`][osrlib.core.rng.RngStream] you pass, so the same
settings and the same stream state give the same level, field for field. A different osrlib version can
give a different level for the same seed, so store the documents you generate instead of regenerating them.
A save already embeds its adventure, so a saved game never depends on regenerating.
`generate_adventure` makes its own streams from the seed you pass, so it takes no stream.

Typical usage, for a whole adventure:

```python
from osrlib.crawl.adventure import TownSpec
from osrlib.crawl.generation import generate_adventure

generated = generate_adventure(name="The Barrow", town=TownSpec(name="Hollin"), seed=2026, size="small")
level = generated.adventure.dungeons[0].levels[0]
lair = next(area for area in level.areas if area.id == generated.lair_room_ids[0])

print(len(level.areas), lair.encounter.hoard, lair.encounter.in_lair)
# 13 True True
```

And for the map alone:

```python
from osrlib.core.rng import RngStream
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.generation import LayoutSettings, generate_dungeon
from osrlib.data import load_equipment, load_monsters

settings = LayoutSettings(width=32, height=32, room_count=17)
streams = [RngStream.from_seed_material(2026, f"layout:{n}") for n in (1, 2)]
generated = generate_dungeon(settings, dungeon_id="barrow", streams=streams, name="The Barrow")

adventure = Adventure(name="Barrow", town=TownSpec(name="Hollin"), dungeons=(generated.dungeon,))
validate_adventure(adventure, load_monsters(), load_equipment())

print([len(level.areas) for level in generated.dungeon.levels])
# [17, 17]
print([level.areas[0].name for level in generated.dungeon.levels])
# ['1-1', '2-1']
```
"""

from collections.abc import Mapping, Sequence
from typing import Literal, Self

from pydantic import ConfigDict, Field, StrictInt, model_validator

from osrlib.core.dice import roll
from osrlib.core.dungeon_design import DungeonSettingRow
from osrlib.core.frozen import FrozenMap, _Model
from osrlib.core.monsters import MonsterCatalog
from osrlib.core.rng import RngStream, StreamName
from osrlib.core.tables import EncounterTable, EncounterTableRow, select_encounter_individuals
from osrlib.core.treasure import StockingTable, plan_treasure_ref
from osrlib.crawl._accretion import _lay_out, _Plan
from osrlib.crawl.adventure import Adventure, PartySpec, TownSpec, validate_adventure
from osrlib.crawl.commands import SpawnNpcParty
from osrlib.crawl.dungeon import (
    AreaSpec,
    AreaTreasureSpec,
    Direction,
    DungeonSpec,
    EdgeKind,
    KeyedEncounter,
    LevelSpec,
    Position,
    TransitionSpec,
    step,
)
from osrlib.crawl.stocking import SlideLanding, StockedLevel, _group_monsters, stock_level
from osrlib.crawl.triggers import AreaEnteredPattern, TriggerSpec
from osrlib.data import load_dungeon_design_tables, load_encounter_tables, load_equipment, load_monsters

__all__ = [
    "ADVENTURE_SIZES",
    "AdventureSize",
    "GeneratedAdventure",
    "GeneratedDungeon",
    "GeneratedLevel",
    "LayoutSettings",
    "generate_adventure",
    "generate_dungeon",
    "generate_level",
]

_MIN_CELLS_PER_ROOM = 36


class LayoutSettings(_Model):
    """The settings for laying out a level: its size, its rooms, and the odds for its doors.

    Build one and pass it to [`generate_level`][osrlib.crawl.generation.generate_level] or
    [`generate_dungeon`][osrlib.crawl.generation.generate_dungeon]. `LayoutSettings()` gives a 30 by 30
    level of 13 rooms. Every field has a default, so set only the ones you want to change. In a dungeon,
    each level gets the same settings.

    A field whose default is `None` takes a value worked out from `room_count` when the level is laid out.
    The field itself stays `None`, so read the default from the field's description.

    The layout is tuned for about 60 grid cells per room, such as 13 rooms on 30 by 30 or 25 rooms on 40
    by 40. It accepts as few as 36 cells per room, but a level that dense is mostly rooms, with few
    corridors.

    The door odds are osrlib's. The OSE SRD says only "Doors are common in many dungeons, some hidden,
    some obvious, some locked, and some stuck." Stuck doors are uncommon by default, so the party forces a
    door now and then rather than on most routes.

    Attributes:
        style: The layout method.
        width: The level's width in cells.
        height: The level's height in cells.
        room_count: The rooms on each level, hidden rooms included.
        hidden_rooms: How many of the rooms are hidden rooms.
        loops: How many loop connections to add.
        loop_min_path: How long the path between two places has to be before a loop door joins them.
        wings: How many blocks of rooms that share walls to build.
        dead_end_passages: How many dead-end passages to add at the end.
        alcoves: How many alcoves to add off rooms.
        stuck_door_chance_pct: The chance that a door with a corridor on at least one side is stuck.
        stuck_door_between_rooms_chance_pct: The chance that a door between two rooms is stuck.
        locked_door_chance_pct: The chance that a loop connection's door is locked.
        secret_door_chance_pct: The chance that a loop connection's door is secret.

    Raises:
        pydantic.ValidationError: If a field is out of its range, if an integer field gets a value that
            isn't an `int` (a bool included), if the grid has fewer than 36 cells per room, or if
            `locked_door_chance_pct` and `secret_door_chance_pct` add up to more than 100. It's a
            `ValueError`. Because the model checks the settings when you build it, every set of settings
            you can build lays out.

    Examples:
        ```python
        from osrlib.crawl.generation import LayoutSettings

        settings = LayoutSettings(width=40, height=40, room_count=25, stuck_door_chance_pct=0)
        print(settings.room_count, settings.hidden_rooms)
        # 25 None

        try:
            LayoutSettings(width=12, height=12, room_count=5)
        except ValueError as error:
            print(type(error).__name__)
        # ValidationError
        ```
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    style: Literal["accretion"] = "accretion"
    """The layout method. `"accretion"`, the only value, grows the level outward from the cell where the
    party arrives by attaching each new room or passage to a wall of the floor laid so far, where floor is every room or
    corridor cell."""
    width: StrictInt = Field(default=30, ge=12, le=100)
    """The level's width in cells, from 12 to 100. A cell is 10 feet on a side."""
    height: StrictInt = Field(default=30, ge=12, le=100)
    """The level's height in cells, from 12 to 100."""
    room_count: StrictInt = Field(default=13, ge=1)
    """The rooms on each level, hidden rooms included, 1 or more. A room is a keyed area, numbered from 1.
    Every level gets exactly this many. `width * height` has to be at least 36 times this number."""
    hidden_rooms: StrictInt | None = Field(default=None, ge=0)
    """How many of the rooms are hidden rooms, from 0 to `room_count // 4`. A hidden room is a room with one
    secret door and no other way in or out, so the party finds it only by searching. `None` means
    `room_count // 12`: one on a level of 12 to 23 rooms.

    A level can rarely end up with fewer hidden rooms than this, when no place for one is left. Read the
    actual ones from [`GeneratedLevel.hidden_room_ids`][osrlib.crawl.generation.GeneratedLevel.hidden_room_ids]."""
    loops: StrictInt | None = Field(default=None, ge=0)
    """How many loop connections to add, from 0 to `room_count`. A loop connection is a door or a short
    passage between two places that were already connected, so the party has a second way round. Only a loop
    connection's door can be locked or secret. `None` means `max(2, (3 * room_count + 5) // 10)`: 4 for 13
    rooms. A level gets fewer when too few places qualify, and 0 gives a level with only the loops inside a
    wing."""
    loop_min_path: StrictInt = Field(default=12, ge=4)
    """How many steps long the path between the two sides of a wall has to be before a loop door can join
    them, from 4 to `width * height`. The path is the shortest route through the level's connections. A
    connecting passage needs 2 more steps, plus 2 for each of its cells. Raise it for fewer, longer loops,
    and lower it for more, shorter ones."""
    wings: StrictInt | None = Field(default=None, ge=0)
    """How many wings to build, from 0 to `room_count // 3`. A wing is a block of three to six rooms that
    share walls and open into each other, like one building. `None` means `room_count // 10`. A level gets
    fewer when a wing doesn't fit."""
    dead_end_passages: StrictInt | None = Field(default=None, ge=0, le=8)
    """How many short passages that lead nowhere to add after the stairs are placed, from 0 to 8. `None`
    means one or two, drawn from the stream. Growing the level can leave a few more of its own."""
    alcoves: StrictInt | None = Field(default=None, ge=0)
    """How many alcoves to add, from 0 to `room_count`. An alcove is one or two corridor cells off a room,
    behind a door or an open edge, with no number and no key. `None` means `room_count // 12`."""
    stuck_door_chance_pct: StrictInt = Field(default=14, ge=0, le=100)
    """The chance in 100 that a door with a corridor cell on at least one side is stuck, so the party has to
    force it open."""
    stuck_door_between_rooms_chance_pct: StrictInt = Field(default=6, ge=0, le=100)
    """The chance in 100 that a door between two rooms is stuck."""
    locked_door_chance_pct: StrictInt = Field(default=17, ge=0, le=100)
    """The chance in 100 that a loop connection's door is locked. A locked door is never the only way to
    anything, because only loop connections can have one."""
    secret_door_chance_pct: StrictInt = Field(default=10, ge=0, le=100)
    """The chance in 100 that a loop connection's door is secret instead, so the party has to find it. A
    hidden room's door is always secret, whatever this is. This and `locked_door_chance_pct` can add up to at
    most 100."""

    @model_validator(mode="after")
    def _fits(self) -> Self:
        n = self.room_count
        if self.width * self.height < _MIN_CELLS_PER_ROOM * n:
            raise ValueError(
                f"a {self.width} by {self.height} grid holds at most {self.width * self.height // 36} rooms, "
                f"since the layout needs 36 cells per room, not {n}"
            )
        limits = (
            ("hidden_rooms", self.hidden_rooms, n // 4),
            ("loops", self.loops, n),
            ("wings", self.wings, n // 3),
            ("alcoves", self.alcoves, n),
            ("loop_min_path", self.loop_min_path, self.width * self.height),
        )
        for name, value, most in limits:
            if value is not None and value > most:
                raise ValueError(f"{name} is at most {most} with these settings, not {value}")
        if self.locked_door_chance_pct + self.secret_door_chance_pct > 100:
            raise ValueError("locked_door_chance_pct and secret_door_chance_pct add up to more than 100")
        return self


class GeneratedLevel(_Model):
    """One laid-out level, with the cell chosen for a way down and the ids of its hidden rooms.

    [`generate_level`][osrlib.crawl.generation.generate_level] returns one. Put its `level` in a
    [`DungeonSpec`][osrlib.crawl.dungeon.DungeonSpec], or pass it to stocking first to fill its rooms. No
    adventure document or save contains this model. It adds two facts that the level doesn't record: the
    stairs cell and the hidden rooms.

    Attributes:
        level: The level.
        stairs_down: The cell chosen for a way down.
        hidden_room_ids: The ids of the hidden rooms.
    """

    model_config = ConfigDict(frozen=True)

    level: LevelSpec
    """The level, with its `entrance` on the arrival cell and no transitions. Its rooms are
    [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec]s with an id and a name and no content."""
    stairs_down: Position
    """The cell where the path from the arrival cell is longest, which the layout chose for the stairs down.
    It's a corridor cell outside every room. [`generate_dungeon`][osrlib.crawl.generation.generate_dungeon]
    puts the down stairs here. On a level you use alone, put a way down of your own here, or ignore it."""
    hidden_room_ids: tuple[str, ...]
    """The ids of the level's hidden rooms, in number order. They are the highest-numbered rooms. It can
    be shorter than `LayoutSettings.hidden_rooms` asked for, so read the count from here."""


class GeneratedDungeon(_Model):
    """A laid-out dungeon of one or more levels joined by stairs, with the ids of each level's hidden rooms.

    [`generate_dungeon`][osrlib.crawl.generation.generate_dungeon] returns one. Put its `dungeon` in an
    [`Adventure`][osrlib.crawl.adventure.Adventure]. No adventure document or save contains this model.

    Attributes:
        dungeon: The dungeon.
        hidden_room_ids: The ids of each level's hidden rooms.
    """

    model_config = ConfigDict(frozen=True)

    dungeon: DungeonSpec
    """The dungeon, with its levels top first. Only the top level has an `entrance`."""
    hidden_room_ids: tuple[tuple[str, ...], ...]
    """One tuple for each level, top first, of that level's hidden room ids in number order. A level can
    have fewer hidden rooms than `LayoutSettings.hidden_rooms` asked for."""


def generate_level(
    settings: LayoutSettings,
    *,
    stream: RngStream,
    number: int = 1,
    arrival: Literal["edge", "anywhere"] = "edge",
) -> GeneratedLevel:
    """Lay out one dungeon level, drawing every random number from `stream`.

    Use it when you want a single level, or levels you join yourself. For a dungeon of several levels
    joined by stairs, call [`generate_dungeon`][osrlib.crawl.generation.generate_dungeon] instead. The
    result's `level` has its `entrance` on the arrival cell, where the party arrives, and no transitions.
    Its rooms are empty: fill them yourself, or roll their contents with
    [`stock_area`][osrlib.crawl.stocking.stock_area].

    The rooms are numbered from 1 in order of the length of the path from the arrival cell, the shortest
    route through open edges and doors that are neither locked nor secret. Each room's `id` and `name` are
    its number as a string, such as `"1"`. Hidden rooms take the numbers after every other room, so a gap in the numbers
    never gives one away. A room's cells are sorted by `y`, then `x`.

    The same settings, `number`, `arrival`, and stream state give the same level every time with one
    osrlib version. Another version can lay out a different level from the same stream state.

    Args:
        settings: The grid size, the room count, and the door odds.
        stream: The stream every draw comes from, such as one from
            [`RngStream.from_seed_material`][osrlib.core.rng.RngStream.from_seed_material]. The call
            advances it.
        number: The level's number, 1 or more. The session uses it to pick the level's wandering monster
            table and its unguarded treasure, so a deeper number gives tougher monsters.
        arrival: Where the arrival cell goes. `"edge"`, the default, puts it near a side of the grid, for a
            level the party walks into from town. `"anywhere"` puts it anywhere on the grid, at least 4 cells
            from each side, for a level the party reaches by stairs.

    Returns:
        The level, the cell chosen for the stairs down, and the ids of the hidden rooms.

    Raises:
        ValueError: If `number` is below 1 or isn't an `int`, or if `arrival` is neither `"edge"` nor
            `"anywhere"`. The call draws nothing first, so the stream is where it was.

    Examples:
        ```python
        from osrlib.core.rng import RngStream
        from osrlib.crawl.generation import LayoutSettings, generate_level

        stream = RngStream.from_seed_material(7, "layout")
        generated = generate_level(LayoutSettings(), stream=stream)
        level = generated.level

        print(len(level.areas), level.areas[0].id, level.areas[0].name)
        # 13 1 1
        print(generated.hidden_room_ids)
        # ('13',)
        print(level.area_at(generated.stairs_down) is None, level.area_at(level.entrance) is None)
        # True True
        ```
    """
    _check_settings(settings)
    _check_number("number", number)
    if arrival not in ("edge", "anywhere"):
        raise ValueError(f"arrival must be 'edge' or 'anywhere', not {arrival!r}")
    laid = _lay_out(_plan(settings), stream, number, arrival)
    return GeneratedLevel(level=laid.level, stairs_down=laid.stairs_down, hidden_room_ids=laid.hidden_room_ids)


def generate_dungeon(
    settings: LayoutSettings,
    *,
    dungeon_id: str,
    streams: Sequence[RngStream],
    top_level: int = 1,
    name: str = "",
) -> GeneratedDungeon:
    """Lay out a dungeon of one level for each stream, joined by stairs down and back up.

    Use it for a whole dungeon to put in an [`Adventure`][osrlib.crawl.adventure.Adventure]. Each level is
    laid out from its own stream, so one level's layout never depends on another's draws, and changing the
    stream for one level leaves the others as they were. Level `top_level + i` lays out exactly as
    [`generate_level`][osrlib.crawl.generation.generate_level] would lay it out from `streams[i]`, with
    `arrival="edge"` for the top level and `"anywhere"` for every level below it. Then this function joins
    them:

    - Only the top level keeps its `entrance`, so
      [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] puts the party there.
    - Each level with a level below gets a `stairs_down` transition on its
      [`GeneratedLevel.stairs_down`][osrlib.crawl.generation.GeneratedLevel.stairs_down] cell, leading to
      the arrival cell of the level below.
    - Each level with a level above gets a `stairs_up` transition on its arrival cell, leading back to the
      stairs down of the level above.
    - The party arrives facing the first side of the landing cell, in the order north, east, south, west,
      that isn't a wall.
    - With more than one level, each room's name takes its level number as a prefix, such as `"2-5"` for room
      5 on level 2. The ids stay `"1"`, `"2"`, and so on, unique within each level.

    Every level but the bottom one has one stair down, and every level but the top one has one stair up.
    A dungeon whose top level isn't 1 validates and plays:
    the session uses each level's number for its wandering monsters and unguarded treasure, so a dungeon for
    higher-level characters starts on the deeper tables.

    Args:
        settings: The settings every level gets.
        dungeon_id: The dungeon's id, which the stairs and the town's `travel_turns` refer to.
        streams: One stream for each level, top first, each a separate object. The call advances each one.
            Make them with [`RngStream.from_seed_material`][osrlib.core.rng.RngStream.from_seed_material]
            and a different key for each level.
        top_level: The top level's number, 1 or more. The levels below it are numbered on from it.
        name: The dungeon's name, to show the player.

    Returns:
        The dungeon and the ids of each level's hidden rooms.

    Raises:
        ValueError: If `dungeon_id` is empty, `streams` is empty or holds the same stream object twice, or
            `top_level` is below 1 or isn't an `int`. The call draws nothing first, so every stream is where
            it was.

    Examples:
        ```python
        from osrlib.core.rng import RngStream
        from osrlib.crawl.generation import LayoutSettings, generate_dungeon

        streams = [RngStream.from_seed_material(11, f"layout:{n}") for n in (3, 4)]
        generated = generate_dungeon(LayoutSettings(), dungeon_id="pit", streams=streams, top_level=3)
        upper, lower = generated.dungeon.levels

        print(upper.number, upper.entrance is not None, lower.number, lower.entrance)
        # 3 True 4 None
        down = upper.transitions[0]
        up = lower.transitions[0]
        print(down.kind, down.to_level_number, up.kind, up.to_position == down.position)
        # stairs_down 4 stairs_up True
        ```
    """
    _check_settings(settings)
    if not isinstance(dungeon_id, str) or not dungeon_id:
        raise ValueError("dungeon_id must be a non-empty string")
    _check_number("top_level", top_level)
    streams = tuple(streams)
    if not streams:
        raise ValueError("streams must hold one stream for each level, and it is empty")
    for i, stream in enumerate(streams):
        if any(stream is earlier for earlier in streams[:i]):
            raise ValueError(f"streams holds the same stream object more than once, at index {i}")
    plan = _plan(settings)
    laid = [_lay_out(plan, stream, top_level + i, "edge" if i == 0 else "anywhere") for i, stream in enumerate(streams)]
    several = len(laid) > 1
    levels: list[LevelSpec] = []
    for i, this in enumerate(laid):
        number = top_level + i
        transitions: list[TransitionSpec] = []
        if i > 0:
            above = laid[i - 1]
            transitions.append(
                TransitionSpec(
                    kind="stairs_up",
                    position=this.arrival,
                    to_dungeon_id=dungeon_id,
                    to_level_number=number - 1,
                    to_position=above.stairs_down,
                    to_facing=_facing(above.level, above.stairs_down),
                )
            )
        if i + 1 < len(laid):
            below = laid[i + 1]
            transitions.append(
                TransitionSpec(
                    kind="stairs_down",
                    position=this.stairs_down,
                    to_dungeon_id=dungeon_id,
                    to_level_number=number + 1,
                    to_position=below.arrival,
                    to_facing=_facing(below.level, below.arrival),
                )
            )
        areas = this.level.areas
        if several:
            areas = tuple(_prefixed(area, number) for area in areas)
        levels.append(
            this.level.model_copy(
                update={
                    "areas": areas,
                    "transitions": tuple(transitions),
                    "entrance": this.level.entrance if i == 0 else None,
                }
            )
        )
    dungeon = DungeonSpec(id=dungeon_id, name=name, levels=tuple(levels))
    return GeneratedDungeon(dungeon=dungeon, hidden_room_ids=tuple(this.hidden_room_ids for this in laid))


class AdventureSize(_Model):
    """The levels and layout of one `size` of [`generate_adventure`][osrlib.crawl.generation.generate_adventure].

    Read one from [`ADVENTURE_SIZES`][osrlib.crawl.generation.ADVENTURE_SIZES], such as to label a choice of
    sizes with the number of levels and rooms. You don't pass one to `generate_adventure`, which takes the
    size's name. For a map of another size, build a
    [`LayoutSettings`][osrlib.crawl.generation.LayoutSettings] and call
    [`generate_dungeon`][osrlib.crawl.generation.generate_dungeon].

    The model is frozen.

    Attributes:
        size: The size's name.
        level_count: How many levels the dungeon has.
        layout: The layout settings every level gets.
    """

    model_config = ConfigDict(frozen=True)

    size: Literal["small", "medium", "large"]
    """The size's name, to pass as the `size` of
    [`generate_adventure`][osrlib.crawl.generation.generate_adventure]."""
    level_count: int = Field(ge=1)
    """How many levels the dungeon has, 1 or more. They're numbered from the `top_level` you pass."""
    layout: LayoutSettings
    """The settings every level is laid out with. Each level has exactly `layout.room_count` rooms on a grid of
    `layout.width` by `layout.height` cells, so the dungeon has `level_count * layout.room_count` rooms."""


ADVENTURE_SIZES: Mapping[Literal["small", "medium", "large"], AdventureSize] = FrozenMap(
    {
        "small": AdventureSize(size="small", level_count=1, layout=LayoutSettings(width=30, height=30, room_count=13)),
        "medium": AdventureSize(
            size="medium", level_count=2, layout=LayoutSettings(width=32, height=32, room_count=17)
        ),
        "large": AdventureSize(size="large", level_count=3, layout=LayoutSettings(width=40, height=40, room_count=25)),
    }
)
"""Every size [`generate_adventure`][osrlib.crawl.generation.generate_adventure] takes, by name, smallest first.

Read it to show a player what each size gives, or to check a size before you pass it. `generate_adventure` reads
the same entries, so they always match what it builds, and the mapping can't be changed. The sizes are osrlib's
own, and a later version can change them, so read the numbers from here instead of copying them.

To get the map of a size without the monsters and treasure, pass the entry's `layout` to
[`generate_dungeon`][osrlib.crawl.generation.generate_dungeon] with one stream for each level.

```python
from osrlib.crawl.generation import ADVENTURE_SIZES

for name, entry in ADVENTURE_SIZES.items():
    rooms = entry.level_count * entry.layout.room_count
    print(f"{name}: {entry.level_count} x {entry.layout.width} by {entry.layout.height}, {rooms} rooms")
# small: 1 x 30 by 30, 13 rooms
# medium: 2 x 32 by 32, 34 rooms
# large: 3 x 40 by 40, 75 rooms
```
"""

_SEED_BOUND = 2**128


class GeneratedAdventure(_Model):
    """A generated adventure, ready to play, with what the dice gave each level.

    [`generate_adventure`][osrlib.crawl.generation.generate_adventure] returns one. Pass `adventure` to
    [`GameSession.new`][osrlib.crawl.session.GameSession.new] to play it, or save it as a document. The
    other fields report what the adventure itself doesn't record: the dungeon setting, what the dice
    gave each room, which rooms are hidden, and which room is each level's lair. Read them to write
    your own descriptions, because osrlib writes no prose. No adventure document or save contains this
    model.

    The last three fields have one entry for each level, top first, so index `i` is about
    `adventure.dungeons[0].levels[i]`.

    The model is frozen.

    Attributes:
        adventure: The adventure.
        setting: The dungeon setting.
        levels: The stocked level and the stocking rows for each level.
        hidden_room_ids: The ids of each level's hidden rooms.
        lair_room_ids: The id of each level's lair.
    """

    model_config = ConfigDict(frozen=True)

    adventure: Adventure
    """The adventure, already checked with
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure]. It has one dungeon, and its
    `party` gives the level range the dungeon suits."""
    setting: DungeonSettingRow
    """The row of the SRD's "Dungeon Setting" table, such as a temple or natural caverns. It changes
    nothing in the adventure, so use it for your own descriptions."""
    levels: tuple[StockedLevel, ...]
    """One [`StockedLevel`][osrlib.crawl.stocking.StockedLevel] for each level, top first. Its `level`
    is the adventure's level, with the lair and the hidden rooms' treasure in place, and its `rooms`
    are the rows [`stock_level`][osrlib.crawl.stocking.stock_level] returned. The lair's row has
    `stocked=None`, because the lair already had its encounter when `stock_level` ran, and a hidden
    room's row shows what the dice gave before the room got its treasure. Read a row's
    `stocked.contents` for the special rooms you design yourself."""
    hidden_room_ids: tuple[tuple[str, ...], ...]
    """The ids of each level's hidden rooms, in number order. A level can have fewer hidden rooms than
    its size asks for, so read them from here."""
    lair_room_ids: tuple[str | None, ...]
    """The id of each level's lair, or `None` for every level when you passed `lairs=False`."""


def generate_adventure(
    *,
    name: str,
    town: TownSpec,
    seed: int,
    size: Literal["small", "medium", "large"] = "small",
    top_level: int = 1,
    setting: str | None = None,
    dungeon_id: str = "dungeon",
    contents_table: StockingTable | None = None,
    trap_examples: tuple[str, ...] | None = None,
    lairs: bool = True,
) -> GeneratedAdventure:
    """Generate a stocked, validated adventure from a seed, ready for a session to play.

    Call it when your game wants a fresh dungeon each time a game starts, with no author involved. It
    runs the OSE SRD's "Designing a Dungeon" steps for you: it chooses the dungeon setting, maps the
    dungeon, and stocks every room. Pass the result's `adventure` to
    [`GameSession.new`][osrlib.crawl.session.GameSession.new]. To control the map or the stocking
    yourself, use the layers it's built from instead:
    [`generate_dungeon`][osrlib.crawl.generation.generate_dungeon] for the map and
    [`stock_level`][osrlib.crawl.stocking.stock_level] for the rooms.

    It works in this order:

    1. **The setting.** It takes the row of the SRD's "Dungeon Setting" table whose id is `setting`,
       or rolls a d6 for one when `setting` is `None`. The setting changes nothing in the adventure.
       It's in the result for your own descriptions.
    2. **The map.** It lays out the dungeon with `generate_dungeon`, at the size you ask for: `"small"`
       is 1 level of 13 rooms on a 30 by 30 grid, `"medium"` is 2 levels of 17 rooms on 32 by 32, and
       `"large"` is 3 levels of 25 rooms on 40 by 40. Read the numbers from
       [`ADVENTURE_SIZES`][osrlib.crawl.generation.ADVENTURE_SIZES]. The levels are numbered from `top_level` down,
       joined by stairs, and the dungeon's name is `name`. Each level has its hidden rooms, each behind
       a secret door.
    3. **The lair.** Unless you pass `lairs=False`, each level gets one lair, in its highest-numbered
       room that isn't hidden, which is the room farthest from where the party arrives on the level.
       The lair's monsters come from a row of the level's encounter table whose monsters keep a lair
       treasure type, in the number the row rolls. The room gets a
       [`KeyedEncounter`][osrlib.crawl.dungeon.KeyedEncounter] with `hoard=True` and `in_lair=True`,
       so the session rolls the monsters' lair treasure when the party meets them.
    4. **The rooms.** `stock_level` rolls every other room on the SRD's room-contents table: a monster,
       a trap, something special, or nothing, with treasure on its own roll. A trap room gets one of the
       SRD's example room traps. A slide drops the party onto the up stairs of the level below, so the
       bottom level gets no slide.
    5. **The hidden rooms.** Each hidden room that has no treasure yet gets the unguarded treasure for
       its level, which the session rolls when the party first enters.
    6. **The NPC parties.** Where a monster room rolled a party of NPC adventurers, the adventure gets a
       trigger, `"npc-party-{level}-{room id}"`, that spawns the party at the far side of the room
       when the party first enters it. The session plays triggers only when you register an
       [`Interpreter`][osrlib.crawl.interpreter.Interpreter], so register one if you want the NPC
       parties to appear.
    7. **The check.** It checks the adventure with
       [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] before it returns.

    The adventure's `party` is the range from `top_level` to the bottom level's number, because the SRD
    matches a monster's Hit Dice to the dungeon level: "Normally, 1 HD monsters live in the 1st level of
    a dungeon, 2 HD monsters in the 2nd level, and so on." So a party of first-level characters belongs
    in a dungeon whose top level is 1. osrlib writes no prose, so the adventure's `description`, `hooks`,
    and room descriptions are empty. It has no quests, and no triggers other than the NPC parties'.

    **Determinism.** Every draw comes from streams made from `seed` with
    [`RngStream.from_seed_material`][osrlib.core.rng.RngStream.from_seed_material], one for the setting
    and, for each level, one for its layout and one for its stocking. So the same arguments give the
    same adventure, field for field. Changing `contents_table`, `trap_examples`, or `lairs` never
    changes the map, and one level's draws never change another level. A later osrlib version can
    generate a different adventure from the same seed, so store the adventure you generate, or the save
    that embeds it, instead of regenerating it.

    Args:
        name: The adventure's name, which is also the dungeon's name, to show the player.
        town: The base town. Its `travel_turns` can name `dungeon_id` and no other dungeon.
        seed: Any integer from 0 to `2**128 - 1`. Each seed gives a different adventure.
        size: `"small"`, the default, `"medium"`, or `"large"`, for 1, 2, or 3 levels.
        top_level: The top level's number, 1 or more. The level number picks the encounter table and the
            unguarded treasure, so pass a higher number for a party of higher-level characters.
        setting: The id of a dungeon setting, such as `"temple"`, or `None`, the default, to roll one.
            The ids are those of [`DungeonSettingRow.id`][osrlib.core.dungeon_design.DungeonSettingRow.id].
        dungeon_id: The dungeon's id, which the stairs, the triggers, and the town's `travel_turns` use.
        contents_table: A room-contents table to roll on in place of the SRD's, such as one with more
            monster rooms, as a [`StockingTable`][osrlib.core.treasure.StockingTable]. `None`, the
            default, uses the SRD's.
        trap_examples: The ids of the example room traps a trap room can get, from
            [`RoomTrapExample.id`][osrlib.core.dungeon_design.RoomTrapExample.id]. Leave out an example
            you don't want, such as `"gas"`, which is save or die for the whole party. `None`, the
            default, allows all six.
        lairs: Whether each level gets a lair. `True` by default.

    Returns:
        The adventure and what the dice gave each level. See
            [`GeneratedAdventure`][osrlib.crawl.generation.GeneratedAdventure].

    Raises:
        ValueError: If `name` isn't a string, `seed` isn't an `int` from 0 to `2**128 - 1`, `size` isn't one
            of the three, `top_level` is below 1 or isn't an `int`, `setting` is neither `None` nor a setting id,
            `dungeon_id` is empty, `town` isn't a [`TownSpec`][osrlib.crawl.adventure.TownSpec] or its
            `travel_turns` names a dungeon other than `dungeon_id`, `contents_table` is neither `None` nor a
            [`StockingTable`][osrlib.core.treasure.StockingTable], or `trap_examples` isn't a non-empty
            tuple, holds an id that isn't an example's, or allows only the slide, which the bottom level
            can't hold. It raises before it lays out or rolls anything.

    Examples:
        ```python
        from osrlib.crawl.adventure import TownSpec
        from osrlib.crawl.generation import generate_adventure

        town = TownSpec(name="Hollin", travel_turns={"vault": 1})
        generated = generate_adventure(name="The Sunken Vault", town=town, seed=2026, size="medium", dungeon_id="vault")
        adventure = generated.adventure

        print(generated.setting.name)
        # Natural caverns
        print([len(level.areas) for level in adventure.dungeons[0].levels], adventure.party.max_level)
        # [17, 17] 2
        print(generated.lair_room_ids, generated.hidden_room_ids)
        # ('16', '16') (('17',), ('17',))

        top = generated.levels[0]
        lair = next(area for area in top.level.areas if area.id == generated.lair_room_ids[0])
        print(lair.encounter.in_lair, [(line.template_id, line.count_fixed) for line in lair.encounter.monsters])
        # True [('halfling_monster', 10)]
        print([row.stocked.contents for row in top.rooms[:5]])
        # ['empty', 'trap', 'empty', 'monster', 'special']
        ```

        To play it, start a session on the adventure and register an
        [`Interpreter`][osrlib.crawl.interpreter.Interpreter] for the NPC parties:

        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import TownSpec
        from osrlib.crawl.commands import EnterDungeon
        from osrlib.crawl.generation import generate_adventure
        from osrlib.crawl.interpreter import Interpreter
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        dice = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        rules = Ruleset()
        pc = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=dice)

        # Leave out the gas, which is save or die for the whole party.
        safer = ("falling_block", "mist", "pit", "scything_blade", "slide")
        generated = generate_adventure(name="Pit", town=TownSpec(name="Hollin"), seed=7, trap_examples=safer)
        session = GameSession.new(Party(members=[pc.character]), generated.adventure, seed=7)
        session.register_listener(Interpreter(session))
        print(session.execute(EnterDungeon(dungeon_id="dungeon")).accepted)
        # True
        ```
    """
    _check_adventure_arguments(name, seed, size, top_level, setting, dungeon_id, town, contents_table, trap_examples)
    level_count = ADVENTURE_SIZES[size].level_count
    tables = load_dungeon_design_tables()
    if setting is None:
        stream = RngStream.from_seed_material(seed, StreamName.GENERATION_SETTING)
        roll_value = stream.randbelow(6) + 1
        setting_row = next(row for row in tables.settings if row.roll == roll_value)
    else:
        setting_row = tables.setting(setting)

    numbers = range(top_level, top_level + level_count)
    layout_streams = [RngStream.from_seed_material(seed, f"{StreamName.GENERATION_LAYOUT}:{n}") for n in numbers]
    generated = generate_dungeon(
        ADVENTURE_SIZES[size].layout,
        dungeon_id=dungeon_id,
        streams=layout_streams,
        top_level=top_level,
        name=name,
    )

    catalog = load_monsters()
    encounter_tables = load_encounter_tables()
    stocked_levels: list[StockedLevel] = []
    lair_ids: list[str | None] = []
    for level, hidden in zip(generated.dungeon.levels, generated.hidden_room_ids, strict=True):
        stream = RngStream.from_seed_material(seed, f"{StreamName.GENERATION_STOCKING}:{level.number}")
        table = encounter_tables.for_level(level.number)
        lair_id: str | None = None
        if lairs:
            level, lair_id = _place_lair(level, hidden, table, catalog, stream)
        stocked = stock_level(
            level,
            catalog=catalog,
            stream=stream,
            table=table,
            contents_table=contents_table,
            slide_landing=_slide_landing(level),
            trap_examples=trap_examples,
        )
        final = _treasure_in_hidden_rooms(stocked.level, hidden)
        stocked_levels.append(StockedLevel(level=final, rooms=stocked.rooms))
        lair_ids.append(lair_id)

    dungeon = generated.dungeon.model_copy(update={"levels": tuple(stocked.level for stocked in stocked_levels)})
    adventure = Adventure(
        name=name,
        town=town,
        party=PartySpec(min_level=top_level, max_level=top_level + level_count - 1),
        dungeons=(dungeon,),
        triggers=_npc_party_triggers(dungeon_id, stocked_levels),
    )
    validate_adventure(adventure, catalog, load_equipment())
    return GeneratedAdventure(
        adventure=adventure,
        setting=setting_row,
        levels=tuple(stocked_levels),
        hidden_room_ids=generated.hidden_room_ids,
        lair_room_ids=tuple(lair_ids),
    )


def _check_adventure_arguments(
    name: object,
    seed: object,
    size: object,
    top_level: object,
    setting: object,
    dungeon_id: object,
    town: object,
    contents_table: object,
    trap_examples: object,
) -> None:
    """Refuse a bad argument to `generate_adventure` with `ValueError`, before anything is drawn."""
    if not isinstance(name, str):
        raise ValueError(f"name must be a string, not {type(name).__name__}")
    if not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed < _SEED_BOUND:
        raise ValueError(f"seed must be an int from 0 to 2**128 - 1, not {seed!r}")
    if not isinstance(size, str) or size not in ADVENTURE_SIZES:
        raise ValueError(f"size must be one of {list(ADVENTURE_SIZES)!r}, not {size!r}")
    _check_number("top_level", top_level)
    setting_ids = [row.id for row in load_dungeon_design_tables().settings]
    if setting is not None and (not isinstance(setting, str) or setting not in setting_ids):
        raise ValueError(f"setting must be None or one of {setting_ids!r}, not {setting!r}")
    if not isinstance(dungeon_id, str) or not dungeon_id:
        raise ValueError("dungeon_id must be a non-empty string")
    if not isinstance(town, TownSpec):
        raise ValueError(f"town must be a TownSpec, not {type(town).__name__}")
    others = [key for key in town.travel_turns if key != dungeon_id]
    if others:
        raise ValueError(
            f"town.travel_turns names dungeons {others!r}, but the adventure's only dungeon is {dungeon_id!r}"
        )
    if contents_table is not None and not isinstance(contents_table, StockingTable):
        raise ValueError(f"contents_table must be None or a StockingTable, not {type(contents_table).__name__}")
    if trap_examples is not None:
        examples = load_dungeon_design_tables().room_traps
        known = [example.id for example in examples]
        if not isinstance(trap_examples, tuple) or not trap_examples:
            raise ValueError(
                f"trap_examples must be None or a non-empty tuple of room trap example ids, not {trap_examples!r}"
            )
        unknown = [example_id for example_id in trap_examples if example_id not in known]
        if unknown:
            raise ValueError(f"unknown room trap example ids {unknown!r}; the ids are {known!r}")
        if all(example.slide for example in examples if example.id in trap_examples):
            raise ValueError("trap_examples allows only the slide, which the bottom level has no level below for")


def _place_lair(
    level: LevelSpec, hidden: tuple[str, ...], table: EncounterTable, catalog: MonsterCatalog, stream: RngStream
) -> tuple[LevelSpec, str]:
    """Key the lair: the highest-numbered room that isn't hidden, holding monsters that keep a lair hoard."""
    lair = [area for area in level.areas if area.id not in hidden][-1]
    eligible = _lair_rows(table, catalog)
    row = eligible[stream.randbelow(len(eligible))]
    if row.count_fixed is not None:
        count = row.count_fixed
    else:
        assert row.count_dice is not None  # the row model guarantees exactly one of the two
        count = roll(row.count_dice, stream).total
    count = max(1, count)
    assert row.entry.kind == "monster"  # _lair_rows keeps only monster rows
    template_ids = select_encounter_individuals(row.entry, count, stream)
    encounter = KeyedEncounter(monsters=_group_monsters(template_ids), hoard=True, in_lair=True)
    areas = tuple(area.model_copy(update={"encounter": encounter}) if area is lair else area for area in level.areas)
    return level.model_copy(update={"areas": areas}), lair.id


def _lair_rows(table: EncounterTable, catalog: MonsterCatalog) -> list[EncounterTableRow]:
    """The table's rows, in order, whose every monster keeps lair treasure."""
    return [
        row
        for row in table.rows
        if row.entry.kind == "monster"
        and all(plan_treasure_ref(catalog.get(template_id).treasure).lair for template_id in row.entry.monster_ids)
    ]


def _slide_landing(level: LevelSpec) -> SlideLanding | None:
    """Where a slide on this level drops the party: the up stairs of the level below, or `None` on the bottom level."""
    for transition in level.transitions:
        if transition.kind == "stairs_down":
            return SlideLanding(
                dungeon_id=transition.to_dungeon_id,
                level_number=transition.to_level_number,
                position=transition.to_position,
                facing=transition.to_facing,
            )
    return None


def _treasure_in_hidden_rooms(level: LevelSpec, hidden: tuple[str, ...]) -> LevelSpec:
    """Give every hidden room that has no treasure the unguarded treasure for the level. It draws nothing.

    A hidden room whose monsters have `hoard=True` gets it too, because a hoard can roll nothing: some monsters keep
    no lair treasure type, and a type's every entry is a percentage chance. Every unguarded cache has coins.
    """
    areas = tuple(
        area.model_copy(update={"treasure": AreaTreasureSpec(unguarded=True)})
        if area.id in hidden and area.treasure is None
        else area
        for area in level.areas
    )
    return level.model_copy(update={"areas": areas})


def _npc_party_triggers(dungeon_id: str, levels: list[StockedLevel]) -> tuple[TriggerSpec, ...]:
    """One trigger for each NPC party the stocking rolled, spawning it when the party first enters its room."""
    triggers: list[TriggerSpec] = []
    for stocked in levels:
        number = stocked.level.number
        areas = {area.id: area for area in stocked.level.areas}
        for row in stocked.rooms:
            if row.stocked is None or row.stocked.npc_party is None:
                continue
            party = row.stocked.npc_party
            cells = areas[row.area_id].cells
            span = max(
                max(x for x, _ in cells) - min(x for x, _ in cells), max(y for _, y in cells) - min(y for _, y in cells)
            )
            triggers.append(
                TriggerSpec(
                    id=f"npc-party-{number}-{row.area_id}",
                    when=AreaEnteredPattern(dungeon_id=dungeon_id, level_number=number, area_id=row.area_id),
                    consequences=(
                        SpawnNpcParty(party_kind=party.kind, count_fixed=party.count, distance_feet=10 * span),
                    ),
                )
            )
    return tuple(triggers)


def _check_settings(settings: object) -> None:
    if not isinstance(settings, LayoutSettings):
        raise ValueError(f"settings must be a LayoutSettings, not {type(settings).__name__}")


def _check_number(name: str, value: object) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError(f"{name} must be an int of 1 or more, not {value!r}")


def _plan(settings: LayoutSettings) -> _Plan:
    n = settings.room_count
    return _Plan(
        width=settings.width,
        height=settings.height,
        room_count=n,
        hidden_rooms=n // 12 if settings.hidden_rooms is None else settings.hidden_rooms,
        loops=max(2, (3 * n + 5) // 10) if settings.loops is None else settings.loops,
        loop_min_path=settings.loop_min_path,
        wings=n // 10 if settings.wings is None else settings.wings,
        dead_end_passages=settings.dead_end_passages,
        alcoves=n // 12 if settings.alcoves is None else settings.alcoves,
        stuck_pct=settings.stuck_door_chance_pct,
        stuck_between_rooms_pct=settings.stuck_door_between_rooms_chance_pct,
        locked_pct=settings.locked_door_chance_pct,
        secret_pct=settings.secret_door_chance_pct,
    )


def _facing(level: LevelSpec, landing: Position) -> Direction:
    """Return the first side of a landing, in the order north, east, south, west, that isn't a wall."""
    for direction in (Direction.NORTH, Direction.EAST, Direction.SOUTH, Direction.WEST):
        if level.in_bounds(step(landing, direction)) and level.edge(landing, direction).kind is not EdgeKind.WALL:
            return direction
    raise AssertionError(f"landing {landing} has no connection")


def _prefixed(area: AreaSpec, number: int) -> AreaSpec:
    return area.model_copy(update={"name": f"{number}-{area.name}"})

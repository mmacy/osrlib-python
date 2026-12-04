"""Lay out fresh dungeon levels from a seeded stream: rooms, corridors, doors, and stairs.

Use this module when your game wants a new dungeon each time a game starts, with no author involved. It
draws the map only. Every room it returns is an empty [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec], so you
fill the rooms yourself or roll their contents with [`osrlib.crawl.stocking`][osrlib.crawl.stocking]. Like
stocking, it's an authoring tool, not part of play: it reads no session, emits no events, and returns the
same document types you would write by hand, so a generated level validates, saves, and plays like any other.

The members, in the order you use them:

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

Typical usage:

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

from collections.abc import Sequence
from typing import Literal, Self

from pydantic import ConfigDict, Field, StrictInt, model_validator

from osrlib.core.frozen import _Model
from osrlib.core.rng import RngStream
from osrlib.crawl._accretion import _lay_out, _Plan
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DungeonSpec,
    EdgeKind,
    LevelSpec,
    Position,
    TransitionSpec,
    step,
)

__all__ = [
    "GeneratedDungeon",
    "GeneratedLevel",
    "LayoutSettings",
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

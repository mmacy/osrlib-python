"""Roll what a keyed room, or every empty room of a level, contains, from the B/X stocking tables.

B/X fills an unkeyed dungeon room with dice: the referee rolls a d6 for whether the room has a
monster, a trap, something special, or nothing, and a second d6 for whether it has treasure. This module runs that
procedure for you while you write an adventure. It isn't part of play. It doesn't read or change a
session, and it returns content for you to place, not game state.

The members, in the order you use them:

- [`stock_level`][osrlib.crawl.stocking.stock_level] takes a whole
  [`LevelSpec`][osrlib.crawl.dungeon.LevelSpec], fills every area that has no content yet, and puts
  one of the SRD's example room traps in each trap room. It returns a
  [`StockedLevel`][osrlib.crawl.stocking.StockedLevel]: the stocked level and a
  [`StockedRoom`][osrlib.crawl.stocking.StockedRoom] row for each area. A slide trap needs a
  [`SlideLanding`][osrlib.crawl.stocking.SlideLanding] on a deeper level, which you pass.
- [`stock_area`][osrlib.crawl.stocking.stock_area] takes a dungeon level number, a monster catalog,
  and an [`RngStream`][osrlib.core.rng.RngStream], and rolls one room. `stock_level` calls it for
  each room it fills.
- [`StockedArea`][osrlib.crawl.stocking.StockedArea] is what it returns. Its `contents` field gives
  the kind of room. At most one of its `encounter`, `npc_party`, and `treasure` is set. Copy an
  `encounter` (a [`KeyedEncounter`][osrlib.crawl.dungeon.KeyedEncounter]) or a `treasure` (an
  [`AreaTreasureSpec`][osrlib.crawl.dungeon.AreaTreasureSpec]) onto the
  [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec] for that room.
- [`StockedNpcParty`][osrlib.crawl.stocking.StockedNpcParty] is the value of `npc_party` when the
  monster roll comes up as a party of NPC adventurers (characters the referee runs).

The tables come from the compiled data: the room-contents table is
[`StockingTable`][osrlib.core.treasure.StockingTable], and the encounter tables come from
[`load_encounter_tables`][osrlib.data.load_encounter_tables]. Both functions take a table of your
own in place of either one.

Every draw comes from the stream you pass, in a fixed order, so the same stream state and the same
level give the same room every time. The order is the one the session uses for a wandering
encounter, so stocking a monster room gives exactly what a wandering encounter on the same table row would:

1. The room-contents d6. Then the treasure d6, but only when the row it selected gives a chance of
   treasure. For a row with no chance, `stock_area` doesn't roll a second die.
2. On a monster room, the encounter table's dice for its row, then that row's count dice. For a row
   with a fixed count, it rolls no count dice. A count below 1 counts as 1.
3. Then, for a row whose monster depends on a die roll, like a hydra whose number of heads is
   rolled, one roll that picks the monster for the whole group. For a row that lists several
   monsters, one pick for each individual, each monster equally likely.
4. With `stock_level`, on a trap room, one more draw that picks the example room trap.

`stock_level` rolls the rooms one after another in the order of the level's areas, on the same
stream, and an area it leaves alone draws nothing.

`stock_area` groups a monster room's individuals into [`KeyedMonster`][osrlib.crawl.dungeon.KeyedMonster]
lines with fixed counts, the way a printed adventure gives concrete numbers that you can review and
edit. An empty or trap room with treasure gets an `AreaTreasureSpec` for unguarded treasure.
A monster room's treasure is the encounter's `hoard` flag instead. A trap or a special room gets no
model, because B/X describes those with example lists for the referee rather than with tables, and
an NPC party gets only its kind and size. With `stock_area` alone, you design the traps, the
specials, and the NPC parties yourself. `stock_level` designs the traps for you from the SRD's example
room traps, which [`load_dungeon_design_tables`][osrlib.data.load_dungeon_design_tables] returns, and
leaves you the specials and the NPC parties.

Typical usage:

```python
from osrlib.core.rng import RngStream
from osrlib.crawl.dungeon import AreaSpec
from osrlib.crawl.stocking import stock_area
from osrlib.data import load_monsters

catalog = load_monsters()
stream = RngStream.from_seed_material(23, "stocking")
areas = []
for number in range(1, 4):
    stocked = stock_area(1, catalog=catalog, stream=stream)
    room = AreaSpec(id=f"room-{number}", cells=((number, 0),), encounter=stocked.encounter, treasure=stocked.treasure)
    areas.append(room)

print([(area.id, area.encounter is not None, area.treasure is not None) for area in areas])
# [('room-1', True, False), ('room-2', True, False), ('room-3', False, True)]
print([(line.template_id, line.count_fixed) for line in areas[0].encounter.monsters])
# [('skeleton', 7)]
```
"""

from typing import Literal

from pydantic import ConfigDict, Field, model_validator

from osrlib.core.dice import roll
from osrlib.core.dungeon_design import RoomTrapExample
from osrlib.core.frozen import _Model
from osrlib.core.monsters import MonsterCatalog
from osrlib.core.rng import RngStream
from osrlib.core.tables import EncounterTable, roll_encounter_row, select_encounter_individuals
from osrlib.core.treasure import StockingTable, _check_stocking_table, roll_room_contents
from osrlib.crawl.dungeon import (
    AreaSpec,
    AreaTreasureSpec,
    Direction,
    KeyedEncounter,
    KeyedMonster,
    LevelSpec,
    Position,
    TransitionSpec,
    TrapEffect,
    TrapSpec,
)
from osrlib.data import load_dungeon_design_tables, load_encounter_tables

__all__ = [
    "SlideLanding",
    "StockedArea",
    "StockedLevel",
    "StockedNpcParty",
    "StockedRoom",
    "stock_area",
    "stock_level",
]


class StockedNpcParty(_Model):
    """The kind and size of NPC party that a monster room's encounter roll produced.

    An NPC party is a band of adventurers the referee runs. No content model describes one, because
    the session builds the party during play from character classes and gear, not from monster
    templates and treasure letters. So [`stock_area`][osrlib.crawl.stocking.stock_area] has no model
    to hand back. It reports the kind and the count the roll gave instead.

    You get one in [`StockedArea.npc_party`][osrlib.crawl.stocking.StockedArea.npc_party], only on a
    room whose `contents` is `"monster"`. To put a party in play, execute
    [`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty] with this `kind` as its `party_kind`, from
    your own code or as a trigger's consequence.

    Attributes:
        kind: Which NPC party table the roll selected.
        count: How many adventurers are in the party.
    """

    model_config = ConfigDict(frozen=True)

    kind: Literal["basic", "expert"]
    """Which NPC party table the encounter row selected: `"basic"` for a party of low-level
    adventurers, or `"expert"` for a higher-level one."""
    count: int = Field(ge=1)
    """How many adventurers are in the party, from the row's count. A count below 1 counts as 1."""


class StockedArea(_Model):
    """The content the stocking rolls produced for one keyed room, for you to place on an area.

    [`stock_area`][osrlib.crawl.stocking.stock_area] returns one. Read `contents` to find out what
    kind of room you rolled, then copy the payload that came with it onto the
    [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec] you're building for that room.

    There is at most one payload:

    - `encounter` on a monster room.
    - `npc_party` on a monster room whose encounter roll produced an NPC party.
    - `treasure` on an empty or trap room that rolled treasure.

    A monster room's treasure is its encounter's `hoard` flag, so `treasure` is always `None` on a
    monster room. A trap or a special room has no payload, because B/X leaves those to the referee.

    Attributes:
        contents: What the room-contents d6 rolled.
        treasure_present: Whether the treasure d6 gave the room treasure.
        encounter: The monsters, on a monster room.
        npc_party: The NPC party, when the encounter roll produced one.
        treasure: The unguarded treasure, on an empty or trap room that rolled some.
    """

    model_config = ConfigDict(frozen=True)

    contents: Literal["empty", "monster", "special", "trap"]
    """What the room-contents d6 rolled: `"empty"`, `"monster"`, `"special"`, or `"trap"`. A special
    is a magical or unusual feature, and a trap is a room trap. B/X describes both with example lists
    for the referee, so neither comes with a model."""
    treasure_present: bool
    """Whether the treasure d6 rolled within the row's chance of treasure. It's always `False` when
    the row gives no chance, as for a special room, and then `stock_area` rolls no die. On a
    monster room it's the same value as the encounter's `hoard` flag."""
    encounter: KeyedEncounter | None = None
    """The monsters in the room, on a monster room, and `None` otherwise. Each line has a fixed count
    that is already rolled. The encounter's `hoard` is the same as `treasure_present`. It's also
    `None` on a monster room whose encounter roll produced an NPC party."""
    npc_party: StockedNpcParty | None = None
    """The NPC party the encounter roll produced, or `None`. It's set only on a monster room, and
    never together with `encounter`. See [`StockedNpcParty`][osrlib.crawl.stocking.StockedNpcParty]."""
    treasure: AreaTreasureSpec | None = None
    """Unguarded treasure for an empty or trap room that rolled some, and `None` otherwise. It's
    always the unguarded form, never treasure type letters, because a treasure type is a monster's
    hoard and no monster lives here. The session rolls the treasure the first time the party
    enters the area."""


def stock_area(
    level_number: int,
    *,
    catalog: MonsterCatalog,
    stream: RngStream,
    table: EncounterTable | None = None,
    contents_table: StockingTable | None = None,
) -> StockedArea:
    """Roll one keyed room's contents from the B/X stocking tables.

    Call it once for each room you want the dice to fill while you write an adventure. It rolls the
    room-contents d6 and, when the row it selects gives a chance of treasure, the treasure d6. On a
    monster room it then rolls on an encounter table: `table` when you pass one, and the compiled
    table for `level_number` otherwise. Copy the payload of the
    [`StockedArea`][osrlib.crawl.stocking.StockedArea] it returns onto the
    [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec] you're building, then check the finished adventure
    with [`validate_adventure`][osrlib.crawl.adventure.validate_adventure].

    Every draw comes from `stream`, in the order the [`osrlib.crawl.stocking`][osrlib.crawl.stocking]
    module describes, so the same stream state and level always give the same room. To stock a whole
    level, pass the same stream to each call. It advances from one room to the next.

    Don't call it during play. It writes nothing, reads no session, and spawns nothing. The
    wandering-monster check during play is
    [`wandering_check`][osrlib.crawl.exploration.wandering_check], which rolls on the same tables.

    Args:
        level_number: The dungeon level the room is on, 1 or more. Without a `table`, it selects the
            compiled encounter table for that level. It doesn't affect unguarded treasure here: the
            session rolls that during play, from the number of the level the area is on.
        catalog: The monster catalog to look up each rolled monster id in. Pass
            [`load_monsters`][osrlib.data.load_monsters]`()` when the adventure bundles no monsters.
            When it does, pass the built-in catalog combined with the bundled templates, which is
            what [`GameSession.effective_monsters`][osrlib.crawl.session.GameSession.effective_monsters]
            returns for a session. Before its first draw, `stock_area` looks up every monster id the
            encounter table lists, so a stocked encounter refers only to monsters that exist.
        stream: The [`RngStream`][osrlib.core.rng.RngStream] that every draw advances. It's the only
            source of randomness in the call.
        table: An encounter table to roll on instead of the compiled one for the level, usually a
            level's [`WanderingSpec.table`][osrlib.crawl.dungeon.WanderingSpec.table]. The session's
            wandering check rolls on that table too, so passing it stocks the room with the monsters
            you chose for the level. Stocking reads no adventure state, so it ignores a
            [`WanderingRow.requires`][osrlib.crawl.dungeon.WanderingRow.requires] and every row is on offer.
            `None`, the default, uses [`load_encounter_tables`][osrlib.data.load_encounter_tables] for the level.
        contents_table: A room-contents table to roll the first d6 on in place of the SRD's, such as
            one with more monster rooms. It's a [`StockingTable`][osrlib.core.treasure.StockingTable], and
            [`roll_room_contents`][osrlib.core.treasure.roll_room_contents] rolls on it. The draws and
            their order are the same with either table. `None`, the default, uses the SRD's table.

    Returns:
        What the room contains. See [`StockedArea`][osrlib.crawl.stocking.StockedArea].

    Raises:
        ValueError: If `level_number` is less than 1, `contents_table` is neither `None` nor a
            [`StockingTable`][osrlib.core.treasure.StockingTable], or the encounter table lists a monster id that
            `catalog` doesn't contain, whichever row the dice would pick. Pass a catalog that includes
            the adventure's bundled monsters, or fix the table. Spawning raises the same error during
            play. The function raises before its first draw, so the stream doesn't advance.

    Examples:
        ```python
        from osrlib.core.rng import RngStream
        from osrlib.crawl.dungeon import AreaSpec
        from osrlib.crawl.stocking import stock_area
        from osrlib.data import load_monsters

        stocked = stock_area(1, catalog=load_monsters(), stream=RngStream.from_seed_material(7, "stocking"))
        print(stocked.contents, stocked.treasure_present)
        # monster False

        guard_room = AreaSpec(id="guard-room", cells=((2, 0),), encounter=stocked.encounter, treasure=stocked.treasure)
        print([(line.template_id, line.count_fixed) for line in guard_room.encounter.monsters])
        # [('gecko', 3)]
        ```
    """
    if level_number < 1:
        raise ValueError(f"dungeon levels are 1-based, got {level_number}")
    _check_stocking_table(contents_table)
    resolved_table = table if table is not None else load_encounter_tables().for_level(level_number)
    _check_table_monsters(resolved_table, catalog)
    result = roll_room_contents(stream, table=contents_table)
    contents = result.row.contents
    treasure_present = result.treasure_present
    if contents == "monster":
        return _stock_monster_room(resolved_table, stream, treasure_present)
    # An empty or trap room that rolled treasure gets unguarded treasure. A special room
    # never gets treasure, because its chance is zero, and no room except a monster room
    # has an encounter: the referee designs the special and the trap.
    treasure = AreaTreasureSpec(unguarded=True) if treasure_present and contents in ("empty", "trap") else None
    return StockedArea(contents=contents, treasure_present=treasure_present, treasure=treasure)


def _check_table_monsters(table: EncounterTable, catalog: MonsterCatalog) -> None:
    """Look up every monster the table can give, before the first draw.

    It's the lookup `session.spawn` makes, so a refused call costs no draws and a stocked encounter has only real
    monsters. `MonsterCatalog.get` raises `ValueError` for a missing id.
    """
    for row in table.rows:
        if row.entry.kind == "monster":
            for template_id in row.entry.monster_ids:
                catalog.get(template_id)


def _stock_monster_room(table: EncounterTable, stream: RngStream, treasure_present: bool) -> StockedArea:
    """Roll a monster room's encounter on the table's dice and build its keyed lines, the way the crawl resolves one."""
    row = roll_encounter_row(table, stream)
    if row.count_fixed is not None:
        count = row.count_fixed
    else:
        assert row.count_dice is not None  # the row model guarantees exactly one of the two
        count = roll(row.count_dice, stream).total
    count = max(1, count)
    entry = row.entry
    if entry.kind == "npc_party":
        # No authorable content: the row rolled its count, and the party is the
        # author's to place. The encounter and treasure stay None.
        return StockedArea(
            contents="monster",
            treasure_present=treasure_present,
            npc_party=StockedNpcParty(kind=entry.party_kind, count=count),
        )
    template_ids = select_encounter_individuals(entry, count, stream)
    return StockedArea(
        contents="monster",
        treasure_present=treasure_present,
        encounter=KeyedEncounter(monsters=_group_monsters(template_ids), hoard=treasure_present),
    )


def _group_monsters(template_ids: list[str]) -> tuple[KeyedMonster, ...]:
    """Group the rolled individuals into one `KeyedMonster` line per template, in first-appearance order.

    Counts are fixed rather than dice: the roll has already happened, and a concrete number is what an
    author reviews and edits.
    """
    counts: dict[str, int] = {}
    for template_id in template_ids:
        counts[template_id] = counts.get(template_id, 0) + 1
    return tuple(KeyedMonster(template_id=template_id, count_fixed=count) for template_id, count in counts.items())


class SlideLanding(_Model):
    """Where a slide trap drops the party: a cell on a level below the one you stock.

    The SRD's slide trap opens "beneath characters' feet, sending them to a lower level", so it needs
    a landing that only you know, because [`stock_level`][osrlib.crawl.stocking.stock_level] sees one
    level at a time. Pass one as `stock_level`'s `slide_landing`, and a trap room can get the slide.
    Without one, `stock_level` never places a slide.

    A good landing is the arrival cell of the stairs that lead up from the level below, so the party
    lands where a way back up stands. `stock_level` can't see the level below, so it doesn't check the
    cell. [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] checks it once the levels
    are in an adventure.

    The model is frozen.

    Attributes:
        dungeon_id: The dungeon the party lands in.
        level_number: The level the party lands on.
        position: The cell the party lands on.
        facing: The direction the party faces on landing.

    Raises:
        pydantic.ValidationError: If `dungeon_id` is empty or `level_number` is below 1.

    Examples:
        ```python
        from osrlib.crawl.dungeon import Direction
        from osrlib.crawl.stocking import SlideLanding

        landing = SlideLanding(dungeon_id="crypt", level_number=2, position=(4, 7), facing=Direction.NORTH)
        print(landing.level_number, landing.position)
        # 2 (4, 7)
        ```
    """

    model_config = ConfigDict(frozen=True)

    dungeon_id: str = Field(min_length=1)
    """The id of the dungeon the party lands in, usually the dungeon of the level you stock."""
    level_number: int = Field(ge=1)
    """The number of the level the party lands on. It has to be greater than the stocked level's number,
    because the slide sends the party down, and `stock_level` raises `ValueError` otherwise."""
    position: Position
    """The cell the party lands on, on the landing level's grid."""
    facing: Direction
    """The direction the party faces on landing."""


class StockedRoom(_Model):
    """What [`stock_level`][osrlib.crawl.stocking.stock_level] did with one area of the level.

    [`StockedLevel.rooms`][osrlib.crawl.stocking.StockedLevel.rooms] has one for each area, in the
    order of the level's `areas`. Read it to find what the dice gave that the level itself can't
    contain: an NPC party in `stocked.npc_party`, a special room to design in `stocked.contents`,
    and which example trap a trap room got in `trap_example`.

    The model is frozen.

    Attributes:
        area_id: The id of the area this row is about.
        stocked: What the dice gave the area, or `None` for an area that `stock_level` left alone.
        trap_example: The example trap a trap room got.

    Raises:
        ValueError: If `trap_example` is set on a row whose `stocked.contents` isn't `"trap"`, or isn't set on one
            whose contents are.
    """

    model_config = ConfigDict(frozen=True)

    area_id: str
    """The [`AreaSpec.id`][osrlib.crawl.dungeon.AreaSpec.id] of the area this row is about."""
    stocked: StockedArea | None = None
    """What [`stock_area`][osrlib.crawl.stocking.stock_area] rolled for the area, or `None` when the area
    already had an encounter, treasure, a trap, or features, so `stock_level` left it alone and rolled
    nothing for it. Its `contents` says what kind of room it is. Its `npc_party`, on a monster room, is a
    party that the level doesn't contain, because a keyed encounter can't. To put the party in play, execute
    [`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty] from a trigger on the area, or from your own
    code. A special room gets nothing on the level, and you design it."""
    trap_example: str | None = None
    """The [`RoomTrapExample.id`][osrlib.core.dungeon_design.RoomTrapExample.id] of the trap a trap room
    got, such as `"pit"`, and `None` on every other row. Look the example up with
    [`DungeonDesignTables.room_trap`][osrlib.core.dungeon_design.DungeonDesignTables.room_trap] to
    describe the trap, such as the mist, which harms no one and so has nothing to show in its effect."""

    @model_validator(mode="after")
    def _trap_example_exactly_on_trap_rooms(self) -> StockedRoom:
        is_trap_room = self.stocked is not None and self.stocked.contents == "trap"
        if is_trap_room != (self.trap_example is not None):
            raise ValueError("a stocked room names a trap example exactly when its contents are 'trap'")
        return self


class StockedLevel(_Model):
    """A level that [`stock_level`][osrlib.crawl.stocking.stock_level] stocked, with a row for each area.

    Put `level` in your [`DungeonSpec`][osrlib.crawl.dungeon.DungeonSpec] in place of the level you
    passed, and read `rooms` for what the dice gave each area.

    The model is frozen.

    Attributes:
        level: The stocked level.
        rooms: One row for each area, in the order of the level's areas.

    Raises:
        ValueError: If the rows' area ids aren't the level's area ids in order.
    """

    model_config = ConfigDict(frozen=True)

    level: LevelSpec
    """The stocked [`LevelSpec`][osrlib.crawl.dungeon.LevelSpec]. It equals the level you passed except
    for the `encounter`, `treasure`, and `trap` of the areas that `stock_level` stocked."""
    rooms: tuple[StockedRoom, ...]
    """One [`StockedRoom`][osrlib.crawl.stocking.StockedRoom] for each area, in the order of `level.areas`,
    so `rooms[i]` is about `level.areas[i]`."""

    @model_validator(mode="after")
    def _rows_line_up_with_areas(self) -> StockedLevel:
        if [room.area_id for room in self.rooms] != [area.id for area in self.level.areas]:
            raise ValueError("a stocked level has one row for each area, in the order of the level's areas")
        return self


def stock_level(
    level: LevelSpec,
    *,
    catalog: MonsterCatalog,
    stream: RngStream,
    table: EncounterTable | None = None,
    contents_table: StockingTable | None = None,
    slide_landing: SlideLanding | None = None,
    trap_examples: tuple[str, ...] | None = None,
) -> StockedLevel:
    """Stock every empty area of a level from the B/X stocking tables.

    Call it on a level whose rooms you have drawn but not filled, whether you drew it by hand, in an
    editor, or with a generator. It runs [`stock_area`][osrlib.crawl.stocking.stock_area] for each
    area in the order of the level's `areas` and puts the result on the area:

    - A monster room gets the `encounter`. When the encounter roll gave an NPC party, the area gets
      nothing, because a keyed encounter can't contain one, and the area's row reports the party.
    - An empty room that rolled treasure gets the unguarded `treasure`.
    - A trap room keeps any unguarded `treasure` it rolled and gets a room `trap`: one of the SRD's
      example room traps, picked with one more draw. The trap springs when the party enters, on the
      SRD's 2-in-6, and springs once.
    - A special room gets nothing, and you design it.

    An area that already has an `encounter`, a `treasure`, a `trap`, or any `features` keeps them and
    draws nothing, so you can key the rooms that matter by hand and let the dice fill the rest. The
    area's `name` and `description` don't count as content.

    A trap room's example is picked by `stream.randbelow(len(eligible))`, after the room's
    `stock_area` draws. The eligible examples are the SRD's six in its order (falling block, gas,
    mist, pit, scything blade, slide), kept to the ids in `trap_examples`, and without the slide when
    you pass no `slide_landing`. The trap uses the example's effect fields, and the slide's effect is
    a `"chute"` [`TransitionSpec`][osrlib.crawl.dungeon.TransitionSpec] on the area's first cell,
    which drops the party on the landing.

    Every draw comes from `stream`, so the same level, arguments, and stream state give the same
    result. The function reads no session. Check the finished adventure with
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure], which also checks a slide's
    landing.

    Args:
        level: The level to stock. Its `number` selects the compiled encounter table when you pass no
            `table`.
        catalog: The monster catalog to look up each monster id in, as for `stock_area`. Pass
            [`load_monsters`][osrlib.data.load_monsters]`()` when the adventure bundles no monsters.
        stream: The [`RngStream`][osrlib.core.rng.RngStream] that every draw advances.
        table: An encounter table to roll on in place of the compiled table for the level, such as the
            level's [`WanderingSpec.table`][osrlib.crawl.dungeon.WanderingSpec.table]. Stocking ignores a
            row's [`requires`][osrlib.crawl.dungeon.WanderingRow.requires], as `stock_area` does. `None`, the
            default, uses the compiled table for `level.number`.
        contents_table: A room-contents table to roll on in place of the SRD's, as a
            [`StockingTable`][osrlib.core.treasure.StockingTable]. `None`, the default, uses the SRD's.
        slide_landing: Where a slide trap drops the party, as a
            [`SlideLanding`][osrlib.crawl.stocking.SlideLanding] on a deeper level. `None`, the default,
            leaves the slide out of the eligible examples, which suits the bottom level of a dungeon.
        trap_examples: The ids of the example room traps a trap room can get, from
            [`RoomTrapExample.id`][osrlib.core.dungeon_design.RoomTrapExample.id]. Leave out an example
            you don't want, such as the gas, which is save or die for the whole party. `None`, the default,
            allows all six. The order you list them in doesn't matter.

    Returns:
        The stocked level and a row for each area. See
            [`StockedLevel`][osrlib.crawl.stocking.StockedLevel].

    Raises:
        ValueError: If `contents_table` is neither `None` nor a [`StockingTable`][osrlib.core.treasure.StockingTable],
            if the encounter table it would roll on lists a monster id that `catalog` doesn't contain,
            if `slide_landing.level_number` isn't greater than `level.number`, if `trap_examples` is empty or
            holds an id that isn't an example's, or if `trap_examples` allows only the slide and you pass no
            `slide_landing`. It raises before its first draw, so the stream doesn't advance.

    Examples:
        ```python
        from osrlib.core.rng import RngStream
        from osrlib.crawl.dungeon import AreaSpec, KeyedEncounter, KeyedMonster, LevelSpec
        from osrlib.crawl.stocking import stock_level
        from osrlib.data import load_monsters

        # Five rooms in a row. The throne room is keyed by hand, and the dice fill the rest.
        throne = KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=6),), hoard=True)
        areas = [AreaSpec(id=f"room-{x}", cells=((x, 0),)) for x in range(4)]
        areas.append(AreaSpec(id="throne-room", cells=((4, 0),), encounter=throne))
        level = LevelSpec(number=1, width=5, height=1, entrance=(0, 0), areas=tuple(areas))

        stocked = stock_level(
            level,
            catalog=load_monsters(),
            stream=RngStream.from_seed_material(10, "stocking"),
            trap_examples=("falling_block", "pit", "scything_blade"),
        )
        for room in stocked.rooms:
            print(room.area_id, room.stocked.contents if room.stocked else "kept", room.trap_example)
        # room-0 special None
        # room-1 trap falling_block
        # room-2 monster None
        # room-3 trap pit
        # throne-room kept None
        print(stocked.level.areas[3].trap.effect.fall_feet, stocked.level.areas[3].treasure.unguarded)
        # 10 True
        print(stocked.level.areas[4] == level.areas[4])
        # True
        ```
    """
    _check_stocking_table(contents_table)
    resolved_table = table if table is not None else load_encounter_tables().for_level(level.number)
    _check_table_monsters(resolved_table, catalog)
    if slide_landing is not None and slide_landing.level_number <= level.number:
        raise ValueError(
            f"a slide drops the party to a lower level, but its landing is on level {slide_landing.level_number}"
            f" and the stocked level is {level.number}"
        )
    eligible = _eligible_trap_examples(trap_examples, slide_landing)
    areas: list[AreaSpec] = []
    rooms: list[StockedRoom] = []
    for area in level.areas:
        if area.encounter is not None or area.treasure is not None or area.trap is not None or area.features:
            areas.append(area)
            rooms.append(StockedRoom(area_id=area.id))
            continue
        stocked = stock_area(level.number, catalog=catalog, stream=stream, table=table, contents_table=contents_table)
        update: dict[str, object] = {}
        trap_example: str | None = None
        if stocked.encounter is not None:
            update["encounter"] = stocked.encounter
        if stocked.treasure is not None:
            update["treasure"] = stocked.treasure
        if stocked.contents == "trap":
            # The trap draw comes after the room's stock_area draws, so the order of those
            # draws, which the determinism contract fixes, is the same as stock_area's alone.
            example = eligible[stream.randbelow(len(eligible))]
            update["trap"] = _room_trap(example, area, slide_landing)
            trap_example = example.id
        areas.append(area.model_copy(update=update) if update else area)
        rooms.append(StockedRoom(area_id=area.id, stocked=stocked, trap_example=trap_example))
    return StockedLevel(level=level.model_copy(update={"areas": tuple(areas)}), rooms=tuple(rooms))


def _eligible_trap_examples(
    trap_examples: tuple[str, ...] | None, slide_landing: SlideLanding | None
) -> tuple[RoomTrapExample, ...]:
    """The example room traps a trap room can get, in the SRD's order, or `ValueError` for a bad limit."""
    examples = load_dungeon_design_tables().room_traps
    if trap_examples is not None:
        known = [example.id for example in examples]
        if not trap_examples:
            raise ValueError("trap_examples is empty: allow at least one example room trap, or pass None for all six")
        unknown = [example_id for example_id in trap_examples if example_id not in known]
        if unknown:
            raise ValueError(f"unknown room trap example ids {unknown!r}; the ids are {known!r}")
    eligible = tuple(
        example
        for example in examples
        if (trap_examples is None or example.id in trap_examples) and (slide_landing is not None or not example.slide)
    )
    if not eligible:
        raise ValueError("trap_examples allows only the slide, which needs a slide_landing")
    return eligible


def _room_trap(example: RoomTrapExample, area: AreaSpec, slide_landing: SlideLanding | None) -> TrapSpec:
    """Turn an example room trap into the room trap that springs when the party enters the area."""
    transition = None
    if example.slide:
        assert slide_landing is not None  # the eligible list holds the slide only with a landing
        transition = TransitionSpec(
            kind="chute",
            position=area.cells[0],
            to_dungeon_id=slide_landing.dungeon_id,
            to_level_number=slide_landing.level_number,
            to_position=slide_landing.position,
            to_facing=slide_landing.facing,
        )
    effect = TrapEffect(
        damage_dice=example.damage_dice,
        save=example.save,
        kills=example.kills,
        poison=example.poison,
        fall_feet=example.fall_feet,
        transition=transition,
    )
    return TrapSpec(kind="room", trigger="enter", affects=example.affects, effect=effect)

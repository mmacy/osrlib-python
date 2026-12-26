# Generating dungeons

Call [`generate_adventure`][osrlib.crawl.generation.generate_adventure] to get a new dungeon each time a game starts. You pass a name, a town, and a seed, and you get back an [`Adventure`][osrlib.crawl.adventure.Adventure] with its rooms laid out, its monsters, traps, and treasure in place, and its document already validated. You start a session on it as you would on an adventure someone wrote by hand.

The generator is an authoring tool, not part of play. It reads no session and emits no events, and it returns the same document types you would write yourself, so a generated dungeon saves and plays like any other. It runs the SRD's "Designing a Dungeon" steps: it chooses the dungeon setting, maps the dungeon, and stocks each room. The SRD gives no procedure for drawing the map, so the layout is osrlib's.

You can also use its two layers on their own: the map with no contents, or the stocking on a level you drew yourself. [Using the layers on their own](#using-the-layers-on-their-own) covers both.

## Generate a dungeon and play it

This program generates a one-level dungeon, rolls a party, and enters the dungeon:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import TownSpec
from osrlib.crawl.commands import EnterDungeon
from osrlib.crawl.events import player_copy
from osrlib.crawl.generation import generate_adventure
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.messages import format_message

# A new dungeon from a seed. Pick a new seed for each new game.
generated = generate_adventure(name="The Barrow", town=TownSpec(name="Hollin"), seed=2026)

# Roll a party and start a session on the generated adventure.
rules = Ruleset()
creation = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
fighter = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=creation)
cleric = create_character(name="Osric", class_id="cleric", alignment=Alignment.LAWFUL, ruleset=rules, stream=creation)
session = GameSession.new(Party(members=[fighter.character, cleric.character]), generated.adventure, seed=7)

# The Interpreter plays the triggers that bring parties of NPC adventurers into the dungeon.
session.register_listener(Interpreter(session))

# The dungeon's id is "dungeon" unless you pass dungeon_id.
result = session.execute(EnterDungeon(dungeon_id="dungeon"))
copies = [player_copy(event) for event in result.events]
print(result.accepted)
# True
print([format_message(copy) for copy in copies if copy is not None])
# ['The party enters The Barrow (level 1).']
```

The seed is any integer from 0 to `2**128 - 1`, and each seed gives a different dungeon. Store the seed or the adventure if you want to offer the same dungeon again (see [Seeds, versions, and saves](#seeds-versions-and-saves)).

For a full party that suits the dungeon, call [`generate_party`][osrlib.crawl.party_generation.generate_party] with `party_spec=generated.adventure.party` in place of the two `create_character` calls.

To play another generated dungeon with the same adventurers, [carry the party into the next adventure](carrying-a-party.md). [Sessions, commands, and events](sessions-commands-events.md) covers the command loop, and [Views and visibility](views-and-visibility.md) covers what to show the players.

## What comes back

`generate_adventure` returns a [`GeneratedAdventure`][osrlib.crawl.generation.GeneratedAdventure]. Its `adventure` is the document you play. Its other fields report facts that the document doesn't record, and you need them to describe the dungeon to the players:

- `setting`: the row of the SRD's "Dungeon Setting" table the dice gave, such as natural caverns or a temple. It changes nothing in the adventure, so use it for your descriptions.
- `levels`: one [`StockedLevel`][osrlib.crawl.stocking.StockedLevel] for each level, top first. Its `level` is the adventure's level, and its `rooms` contain one stocking row for each room.
- `hidden_room_ids`: the ids of each level's hidden rooms.
- `lair_room_ids`: the id of each level's lair.

The last three fields have one entry for each level, so index `i` is about `adventure.dungeons[0].levels[i]`.

### Rooms, corridors, and how they are numbered

The generator works on a grid of 10-foot cells. A cell that's part of a room or a corridor is *floor*, and every other cell is rock. A room is a keyed area, an [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec] whose cells form one space. A corridor is a floor cell outside every room. Corridors are one cell wide. Between two floor cells stands either a door or an *open edge*, a side the party walks through with no door.

Rooms are numbered from 1 in order of distance from where the party arrives on the level. osrlib measures that distance as the *path*, the shortest route through open edges and doors that are neither locked nor secret. A room's `id` and `name` are its number as a string, such as `"4"`. In a dungeon of more than one level, the `name` takes the level as a prefix, such as `"2-4"`, while the `id` stays `"4"`.

A *hidden room* is a room whose only way in is one secret door, with nothing beyond it. The party reaches it only after it finds that door. Hidden rooms take the numbers after every other room, so a gap in the numbers near the entrance never gives one away. Every hidden room contains treasure: when the dice gave it none, the session rolls the unguarded treasure for its level when the party first enters.

A *lair* is a room whose monsters live there with their treasure. Each level gets one, in its highest-numbered room that isn't hidden, which is the room farthest from where the party arrives. The room-by-room dice alone don't give a level a goal, so the lair provides one. Its monsters come from the level's encounter table, and its [`KeyedEncounter`][osrlib.crawl.dungeon.KeyedEncounter] has `hoard=True` and `in_lair=True`, so the session rolls their lair treasure when the party meets them.

### Reading the stocking rows

Each [`StockedRoom`][osrlib.crawl.stocking.StockedRoom] in `levels[i].rooms` lines up with the room at the same index in the level's `areas`. Its `stocked.contents` shows what the SRD's room-contents table gave: `"empty"`, `"monster"`, `"trap"`, or `"special"`. A trap room's `trap_example` identifies which of the SRD's example room traps it got. The lair's row has `stocked` set to `None`, because the lair already had its monsters when the rest of the level was stocked.

```python
from osrlib.crawl.adventure import TownSpec
from osrlib.crawl.generation import generate_adventure

generated = generate_adventure(name="The Barrow", town=TownSpec(name="Hollin"), seed=2026)
level = generated.adventure.dungeons[0].levels[0]

print(generated.setting.id, generated.hidden_room_ids, generated.lair_room_ids)
# natural_caverns (('13',),) ('12',)

lair = next(area for area in level.areas if area.id == generated.lair_room_ids[0])
print([(line.template_id, line.count_fixed) for line in lair.encounter.monsters], lair.encounter.hoard)
# [('halfling_monster', 10)] True

# One stocking row for each room, in the order of level.areas.
lines = []
for area, row in zip(level.areas, generated.levels[0].rooms, strict=True):
    contents = row.stocked.contents if row.stocked else "lair"
    trap = f" ({row.trap_example})" if row.trap_example else ""
    treasure = ", treasure" if area.treasure else ""
    lines.append(f"{area.id}: {contents}{trap}{treasure}")
print("\n".join(lines))
# 1: empty
# 2: trap (mist), treasure
# 3: empty
# 4: monster
# 5: special
# 6: trap (falling_block)
# 7: monster
# 8: monster
# 9: trap (gas)
# 10: monster
# 11: trap (falling_block)
# 12: lair
# 13: empty, treasure
```

Room 13 is the hidden room. Its row shows `empty`, because the row shows what the dice gave, and the room got its treasure afterward. Read the room's `treasure` field on the level, not the row, to see what the session will roll.

The rows also report two things the level can't contain. A monster room whose encounter roll gave a party of NPC adventurers has `stocked.npc_party` set and no encounter on the room, because a keyed encounter can't contain one. The adventure gets a trigger for each such party instead (see [What your client still does](#what-your-client-still-does)). A special room gets nothing on the level, and you design it.

### Drawing the map

A level is a [`LevelSpec`][osrlib.crawl.dungeon.LevelSpec], so you draw a generated level the way you draw any other: walk its cells, ask [`area_at`][osrlib.crawl.dungeon.LevelSpec.area_at] which room a cell belongs to, and ask [`edge`][osrlib.crawl.dungeon.LevelSpec.edge] what stands on each side. This program prints the level from the previous example with one character for each cell. A digit or a letter is a room's number in base 36, so `C` is room 12, the lair, and `D` is room 13, the hidden room. A `.` is a corridor, `<` is the entrance, and a blank is rock.

```python
from osrlib.crawl.adventure import TownSpec
from osrlib.crawl.dungeon import Direction, EdgeKind
from osrlib.crawl.generation import generate_adventure

generated = generate_adventure(name="The Barrow", town=TownSpec(name="Hollin"), seed=2026)
level = generated.adventure.dungeons[0].levels[0]
marks = "123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def mark(x: int, y: int) -> str:
    """One character for a cell: the entrance, a room's number, a corridor, or rock."""
    area = level.area_at((x, y))
    if (x, y) == level.entrance:
        return "<"
    if area is not None:
        return marks[int(area.id) - 1]
    if any(level.edge((x, y), side).kind is not EdgeKind.WALL for side in Direction):
        return "."
    return " "


rows = ["".join(mark(x, y) for x in range(level.width)).rstrip() for y in range(level.height)]
print("\n".join(rows))
#
#
#
#    .
#    BBBBB
#    BBBBBB
#    BBBBBB
#       888888
#     44888888
#     44888888
#     44442222
#     44442222
#     44442222
#     33332222555
#     33332222555
#   .  1111111555
#   .  111111155566
#  <...1111111...66
#      1111111   66
#      1111111   66
#      1111111......
#     DD11 .  9999 .
#     DD   .  9999 .
#     DD   .  9999CCCCC
#         77 AAAAACCCCC
#         77 AAAAACCCCC
#         777AAAAACCCCC
#         777AAAAACCCCC
#             AAAA
#             AAAA..

doors = [edge.door for edge in level.edges.values() if edge.kind is EdgeKind.DOOR]
secret = sum(door.kind == "secret" for door in doors)
print(len(doors), secret, sum(door.locked for door in doors), sum(door.stuck for door in doors))
# 21 1 0 4
```

The level has 21 doors. One is secret, the hidden room's, and 4 are stuck. A level's `edges` map holds one entry for each open edge and each door, and every side with no entry is a wall. These entries describe each door's starting state. In play, a door opens, closes, and gets unlocked, so look up its current state with [`DungeonState.door`][osrlib.crawl.dungeon.DungeonState.door], passing the reference that [`edge_ref`][osrlib.crawl.dungeon.edge_ref] builds from the dungeon id, the level number, the cell, and the side. [Building an adventure](../getting-started/building-an-adventure.md#the-grid-and-its-edges) covers edges and doors in full.

## Sizes and higher-level parties

The `size` argument sets how many levels the dungeon has and how big they are:

| Size | Levels | Grid of each level | Rooms on each level |
| --- | --- | --- | --- |
| `"small"`, the default | 1 | 30 by 30 | 13 |
| `"medium"` | 2 | 32 by 32 | 17 |
| `"large"` | 3 | 40 by 40 | 25 |

To show these numbers in your client, read them from [`ADVENTURE_SIZES`][osrlib.crawl.generation.ADVENTURE_SIZES], which `generate_adventure` reads too. It maps each size to an [`AdventureSize`][osrlib.crawl.generation.AdventureSize] with the `level_count` and the `layout`, the [`LayoutSettings`][osrlib.crawl.generation.LayoutSettings] of every level:

```python
from osrlib.crawl.generation import ADVENTURE_SIZES

large = ADVENTURE_SIZES["large"]
print(large.level_count, large.layout.width, large.layout.height, large.layout.room_count)
# 3 40 40 25
```

The levels are joined by stairs both ways. The party enters the top level from town, and each level below is reached by the stairs down on the level above it.

The SRD matches a monster's Hit Dice to the dungeon level: "Normally, 1 HD monsters live in the 1st level of a dungeon, 2 HD monsters in the 2nd level, and so on." So the level number picks the encounter table that stocks a level and the unguarded treasure it holds. Pass `top_level` to number the levels from deeper down, for a party of higher-level characters. The adventure's `party` gives the range of character levels the dungeon suits, from the top level's number to the bottom level's.

```python
from osrlib.crawl.adventure import TownSpec
from osrlib.crawl.generation import generate_adventure

town = TownSpec(name="Hollin", travel_turns={"keep": 2})
generated = generate_adventure(name="The Old Keep", town=town, seed=2, size="medium", top_level=3, dungeon_id="keep")
adventure = generated.adventure

print([level.number for level in adventure.dungeons[0].levels], adventure.party.min_level, adventure.party.max_level)
# [3, 4] 3 4
print([len(level.areas) for level in adventure.dungeons[0].levels])
# [17, 17]
print([trigger.id for trigger in adventure.triggers])
# ['npc-party-3-3']
```

The town's `travel_turns` can name only the generated dungeon, so pass the same id as `dungeon_id`. Level 3's encounter table is the first that can roll a party of NPC adventurers, so this dungeon has a trigger for one in room 3.

## Choosing what the stocking can place

These arguments change how the rooms are stocked. None of them changes the map, because the layout and the stocking draw from separate streams made from the seed.

- `trap_examples` limits which of the SRD's six example room traps a trap room can get: `"falling_block"`, `"gas"`, `"mist"`, `"pit"`, `"scything_blade"`, and `"slide"`. The gas is save or die for the whole party, so a client for new players may leave it out. The slide drops the party to the level below, so the bottom level never gets one.
- `lairs=False` stocks every room on the dice alone, with no lair, and `lair_room_ids` is `None` for every level.
- `contents_table` replaces the SRD's room-contents table with one of your own, as a [`StockingTable`][osrlib.core.treasure.StockingTable]. Its rows cover a d6, and each row specifies the contents and the chance in six of treasure with them. A client that won't design special rooms can give those faces to monsters, as this example does.

```python
from osrlib.core.treasure import StockingRow, StockingTable
from osrlib.crawl.adventure import TownSpec
from osrlib.crawl.generation import generate_adventure

town = TownSpec(name="Hollin")

# No gas, no lair, and monsters in place of special rooms.
no_gas = ("falling_block", "mist", "pit", "scything_blade", "slide")
no_specials = StockingTable(
    rows=(
        StockingRow(roll_min=1, roll_max=2, contents="empty", treasure_chance_in_six=1),
        StockingRow(roll_min=3, roll_max=5, contents="monster", treasure_chance_in_six=3),
        StockingRow(roll_min=6, roll_max=6, contents="trap", treasure_chance_in_six=2),
    )
)
plain = generate_adventure(name="The Barrow", town=town, seed=2026)
custom = generate_adventure(
    name="The Barrow", town=town, seed=2026, trap_examples=no_gas, lairs=False, contents_table=no_specials
)

print(custom.lair_room_ids)
# (None,)
print([row.trap_example for row in custom.levels[0].rooms if row.trap_example])
# ['scything_blade', 'falling_block', 'falling_block']

# The same seed gives the same map, whatever the stocking settings.
before, after = plain.adventure.dungeons[0].levels[0], custom.adventure.dungeons[0].levels[0]
print(before.edges == after.edges, [area.cells for area in before.areas] == [area.cells for area in after.areas])
# True True
```

On the SRD's table, which `contents_table=None` uses, a 1 or 2 is an empty room with a 1-in-6 chance of treasure, a 3 or 4 is a monster with 3-in-6, a 5 is a special room with none, and a 6 is a trap with 2-in-6. Read it from [`load_treasure_tables`][osrlib.data.load_treasure_tables]`().stocking`.

## Using the layers on their own

`generate_adventure` is built from two layers that you can call yourself: the layout, which draws the map, and the stocking, which fills the rooms. Use them when you want a map with settings the sizes don't offer, rooms you key yourself, or stocking for a level you drew in an editor.

Each layer draws from an [`RngStream`][osrlib.core.rng.RngStream] that you pass, so make one with [`RngStream.from_seed_material`][osrlib.core.rng.RngStream.from_seed_material] from a seed and a key of your own.

### The map alone

[`generate_level`][osrlib.crawl.generation.generate_level] lays out one level and returns a [`GeneratedLevel`][osrlib.crawl.generation.GeneratedLevel]: the `level`, its `hidden_room_ids`, and `stairs_down`, the cell where the path from the arrival cell is longest. The level has its `entrance` and no stairs, so put a way down of your own on `stairs_down` or ignore it. [`generate_dungeon`][osrlib.crawl.generation.generate_dungeon] lays out one level for each stream you pass and joins them with stairs down and back up. Each level comes from its own stream, so changing one level's stream leaves the others as they were.

The rooms are empty: no monsters, treasure, traps, or descriptions. Fill them yourself, or pass each level to `stock_level`, described in the next section.

```python
from osrlib.core.rng import RngStream
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.generation import LayoutSettings, generate_dungeon, generate_level
from osrlib.data import load_equipment, load_monsters

# A bigger level with more loops and no stuck doors.
settings = LayoutSettings(width=40, height=40, room_count=20, loops=10, stuck_door_chance_pct=0)
generated = generate_level(settings, stream=RngStream.from_seed_material(2026, "my-layout"))
print(len(generated.level.areas), generated.hidden_room_ids, generated.stairs_down)
# 20 ('20',) (35, 15)

# A dungeon of three levels joined by stairs, one stream for each level.
streams = [RngStream.from_seed_material(2026, f"my-layout:{n}") for n in (1, 2, 3)]
dungeon = generate_dungeon(LayoutSettings(), dungeon_id="pits", streams=streams, name="The Pits").dungeon
adventure = Adventure(name="The Pits", town=TownSpec(name="Hollin"), dungeons=(dungeon,))
validate_adventure(adventure, load_monsters(), load_equipment())
print([level.areas[0].name for level in dungeon.levels], [level.entrance for level in dungeon.levels])
# ['1-1', '2-1', '3-1'] [(6, 2), None, None]
```

Only the top level keeps its `entrance`. The party reaches the others by the stairs.

[`LayoutSettings`][osrlib.crawl.generation.LayoutSettings] sets the layout, and every level of a dungeon gets the same settings. `LayoutSettings()` gives the small size's 30 by 30 level of 13 rooms. These are the fields you are most likely to change:

| Field | Default | What it changes |
| --- | --- | --- |
| `width`, `height` | 30, 30 | The grid, from 12 to 100 cells each way. |
| `room_count` | 13 | The rooms on each level, hidden rooms included. Every level gets exactly this many. |
| `hidden_rooms` | one for every 12 rooms | How many of the rooms are hidden rooms. A crowded level occasionally ends up with fewer, so read the actual ones from `hidden_room_ids`. |
| `loops` | about 3 for every 10 rooms, at least 2 | How many second ways round to add: a door or a short passage between two places that were already connected. A level gets fewer when too few places qualify. |
| `loop_min_path` | 12 | How long the path between two places has to be before a loop joins them. Raise it for fewer, longer loops. |
| `stuck_door_chance_pct` | 14 | The chance in 100 that a door with a corridor on at least one side is stuck, so the party has to force it. |
| `stuck_door_between_rooms_chance_pct` | 6 | The chance in 100 that a door between two rooms is stuck. |
| `locked_door_chance_pct`, `secret_door_chance_pct` | 17, 10 | The chances in 100 that a loop's door is locked or secret. Only a loop's door can be either, so a locked or secret door is never the only way to anything but a hidden room. |

The layout is tuned for about 60 grid cells per room, as the sizes use. When you build a `LayoutSettings`, it refuses settings that it can't lay out, such as a grid with fewer than 36 cells per room, by raising pydantic's `ValidationError`, which is a `ValueError`. So any settings you can build always lay out. The field descriptions in [`LayoutSettings`][osrlib.crawl.generation.LayoutSettings] list the rest, including wings of rooms that share walls, dead-end passages, and alcoves.

### The stocking alone

[`stock_level`][osrlib.crawl.stocking.stock_level] stocks every area of any level, whether the generator drew it or you drew it by hand or in an editor. It rolls each area on the room-contents table, as `generate_adventure` does for its rooms, and returns a [`StockedLevel`][osrlib.crawl.stocking.StockedLevel] with the stocked level and one row for each area. An area that already has an encounter, treasure, a trap, or any features keeps them and draws nothing, so you can key the rooms that matter and let the dice fill the rest.

```python
from osrlib.core.rng import RngStream
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.dungeon import AreaSpec, AreaTreasureSpec, DoorSpec, DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.stocking import stock_level
from osrlib.data import load_equipment, load_monsters

# A row of four rooms of two cells each, drawn by hand, with a door into each room.
door, opening = Edge(kind=EdgeKind.DOOR, door=DoorSpec()), Edge(kind=EdgeKind.OPEN)
level = LevelSpec(
    number=1,
    width=9,
    height=1,
    entrance=(0, 0),
    edges={f"{x},0:west": door if x in (3, 5, 7) else opening for x in range(1, 9)},
    areas=(
        AreaSpec(id="guardroom", cells=((1, 0), (2, 0))),
        # You key the shrine yourself, so stock_level leaves it alone.
        AreaSpec(id="shrine", cells=((3, 0), (4, 0)), treasure=AreaTreasureSpec(unguarded=True)),
        AreaSpec(id="crypt", cells=((5, 0), (6, 0))),
        AreaSpec(id="ossuary", cells=((7, 0), (8, 0))),
    ),
)

no_gas = ("falling_block", "mist", "pit", "scything_blade")
stream = RngStream.from_seed_material(4, "stocking")
stocked = stock_level(level, catalog=load_monsters(), stream=stream, trap_examples=no_gas)
lines = []
for row in stocked.rooms:
    contents = row.stocked.contents if row.stocked else "kept as keyed"
    trap = f" ({row.trap_example})" if row.trap_example else ""
    lines.append(f"{row.area_id}: {contents}{trap}")
print("\n".join(lines))
# guardroom: monster
# shrine: kept as keyed
# crypt: trap (falling_block)
# ossuary: trap (pit)

dungeon = DungeonSpec(id="crypt", name="The Crypt", levels=(stocked.level,))
adventure = Adventure(name="The Crypt", town=TownSpec(name="Hollin"), dungeons=(dungeon,))
validate_adventure(adventure, load_monsters(), load_equipment())
```

`stock_level` places a slide only when you pass a [`SlideLanding`][osrlib.crawl.stocking.SlideLanding], the cell on a deeper level where the slide drops the party, because it sees one level at a time. A good landing is the cell at the foot of the stairs that lead up from the level below. It also takes `table`, an encounter table to roll monsters on in place of the one for the level's number, and `contents_table`, as `generate_adventure` does.

## What your client still does

A generated adventure is complete enough to play, but your client still has three jobs.

**Register the `Interpreter` for parties of NPC adventurers.** A keyed encounter can't contain a party of NPC adventurers, so the generator adds a trigger for each one, with the id `"npc-party-{level}-{room id}"`. The trigger spawns the party at the far side of the room the first time the player's party enters it. A session plays triggers only when you register an [`Interpreter`][osrlib.crawl.interpreter.Interpreter], as the first example on this page does. Without one, those rooms are empty. [Gates, triggers, and quests](gates-triggers-quests.md) explains triggers.

**Write the prose.** osrlib writes no prose. The adventure's `description` and `hooks` are empty, and so is each room's `description`. Write them from what the result reports: the setting, each room's stocking row, and the trap examples. [`load_dungeon_design_tables`][osrlib.data.load_dungeon_design_tables] gives you each example's name and effect, which you need for the mist in particular: it harms no one, so its trap has nothing in its effect to describe.

```python
from osrlib.crawl.adventure import TownSpec, validate_adventure
from osrlib.crawl.generation import generate_adventure
from osrlib.data import load_dungeon_design_tables, load_equipment, load_monsters

generated = generate_adventure(name="The Barrow", town=TownSpec(name="Hollin"), seed=2026)
design = load_dungeon_design_tables()

# Describe each room from its stocking row, then put the rooms back in the adventure.
stocked = generated.levels[0]
areas = []
for area, row in zip(stocked.level.areas, stocked.rooms, strict=True):
    if row.trap_example is not None:
        text = f"A bare chamber. ({design.room_trap(row.trap_example).name} trap)"
    elif row.stocked is not None and row.stocked.contents == "special":
        text = "An altar of black stone stands here."
    else:
        text = f"A {generated.setting.name.lower()} chamber."
    areas.append(area.model_copy(update={"description": text}))
level = stocked.level.model_copy(update={"areas": tuple(areas)})
dungeon = generated.adventure.dungeons[0].model_copy(update={"levels": (level,)})
adventure = generated.adventure.model_copy(update={"dungeons": (dungeon,), "description": "A barrow under the hill."})
validate_adventure(adventure, load_monsters(), load_equipment())

print(adventure.dungeons[0].levels[0].areas[1].description)
# A bare chamber. (Mist trap)
```

**Design the special rooms.** The SRD's room-contents table makes a 5 a special room, but it leaves the room's contents to the referee. The generator puts nothing in such a room. Find them by their rows' `stocked.contents`, and add the features, traps, or triggers you want, as [Building an adventure](../getting-started/building-an-adventure.md) describes. If your client won't design them, pass a `contents_table` with no special rows, as [Choosing what the stocking can place](#choosing-what-the-stocking-can-place) shows.

## Seeds, versions, and saves

Within one osrlib version, the same arguments give the same adventure, field for field. A later osrlib version can generate a different adventure from the same seed, because the layout and the stocking may change. So if you want a player to come back to the same dungeon, store the adventure document, not only the seed.

A saved game doesn't depend on regenerating, because [`save_game`][osrlib.persistence.save_game] stores the whole adventure in the save, and [`load_game`][osrlib.persistence.load_game] restores the session from it.

```python
import json

from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import TownSpec
from osrlib.crawl.commands import EnterDungeon
from osrlib.crawl.generation import generate_adventure
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game, save_game

first = generate_adventure(name="The Barrow", town=TownSpec(name="Hollin"), seed=2026)
second = generate_adventure(name="The Barrow", town=TownSpec(name="Hollin"), seed=2026)
print(first == second)
# True

rules = Ruleset()
creation = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
fighter = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=creation)
session = GameSession.new(Party(members=[fighter.character]), first.adventure, seed=7)
session.execute(EnterDungeon(dungeon_id="dungeon"))

# The save holds the whole adventure, so loading it never calls the generator.
restored = load_game(json.loads(json.dumps(save_game(session))))
print(restored.adventure == first.adventure)
# True
```

Treasure follows the SRD's dice, so it varies widely from one dungeon to the next. Each entry of a treasure type is a percentage chance, so one lair's hoard can come up empty while the next holds a magic item. The session rolls a hoard when the party meets the lair's monsters and an unguarded treasure when the party first enters its room, so a generated document doesn't yet say what either holds.

## Where osrlib chose the values

The SRD supplies the room-contents table, the encounter tables, the treasure tables, and the example room traps. Where it's silent, osrlib chose, and the [Adaptations register](../adaptations.md) records each choice and why:

- [The layout](../adaptations.md#generated-levels-the-accretion-layout), which the SRD leaves to the referee.
- [The door odds](../adaptations.md#generated-levels-door-odds).
- [The hidden rooms](../adaptations.md#generated-levels-hidden-rooms) and [their treasure](../adaptations.md#generated-adventures-treasure-in-every-hidden-room).
- [The lair on each level](../adaptations.md#generated-adventures-a-lair-on-each-level).
- [The example room traps in trap rooms](../adaptations.md#a-stocked-trap-room-gets-one-of-the-srds-example-room-traps), including whom each trap hits and how deep the pit is.

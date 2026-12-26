# Building an adventure

You define an adventure as a hierarchy of frozen [pydantic](https://docs.pydantic.dev/) models that you construct in Python (or deserialize from JSON) and pass to [`GameSession.new`][osrlib.crawl.session.GameSession.new]. Because the models are immutable, a session never modifies your authored content. Door states, cleared encounters, and looted caches are tracked separately in session state. To run the finished barrow example with imports included, copy [the complete program](#the-complete-program).

The layout hierarchy uses these core models:

- [`Adventure`][osrlib.crawl.adventure.Adventure] groups the title, a [`TownSpec`][osrlib.crawl.adventure.TownSpec], dungeons, and optional content, triggers, and quests. Include at least one dungeon unless you bundle a [setting and placement](../guides/settings-and-hex-maps.md).
- [`DungeonSpec`][osrlib.crawl.dungeon.DungeonSpec]: Groups one or more levels under a unique `id`.
- [`LevelSpec`][osrlib.crawl.dungeon.LevelSpec]: Defines a grid of 10-foot cells along with its open edges, doors, keyed areas, features, transitions, and wandering-monster settings.
- [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec]: Groups one or more grid cells into a named room or region with optional encounters, room traps, features, and area treasure.

The town, each dungeon, each level, and each area have a `description` field and a `referee_notes` field. Write the text the players read in `description`, such as a room's read-aloud text, and the player view shows it once the party gets there. Write the text only the referee reads, such as the rest of a room's key, in `referee_notes`. It stays in the adventure document and never reaches the players. [Putting a module's text in an adventure](../guides/module-text.md) lists the field for each part of a printed module.

## The grid and its edges

Each [`LevelSpec`][osrlib.crawl.dungeon.LevelSpec] is a `width × height` grid of 10-foot cells addressed as `(x, y)`, where `(0, 0)` is the northwest corner, `x` increases east (`0` to `width - 1`), and `y` increases south (`0` to `height - 1`). Set `entrance` on at least one level in each dungeon to specify the `(x, y)` cell where [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] places the party.

The outer perimeter of the grid is always solid wall, and every interior boundary between two in-bounds cells defaults to a wall unless listed in `edges`. Declare open passages and doors between adjacent in-bounds cells in `edges` using canonical `"x,y:north"` or `"x,y:west"` keys (a cell's east boundary is the `west` boundary of `(x + 1, y)`, and its south boundary is the `north` boundary of `(x, y + 1)`). Call [`edge_key`][osrlib.crawl.dungeon.edge_key] to compute the canonical key from any cell and [`Direction`][osrlib.crawl.dungeon.Direction]. [`LevelSpec.edge`][osrlib.crawl.dungeon.LevelSpec.edge] looks up only canonical keys between two in-bounds cells. [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] rejects non-canonical keys (such as `"0,0:east"`) and keys with neither cell on the grid. It accepts a key on the perimeter, such as `"0,0:west"`, but the session treats that edge as a wall, so leave perimeter edges out of `edges`:

```{.python .no-run}
# A 4x1 corridor, entered at the west end, with a door at the far end.
corridor_edges = {
    "1,0:west": Edge(kind=EdgeKind.OPEN),
    "2,0:west": Edge(kind=EdgeKind.OPEN),
    "3,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec()),
}
level = LevelSpec(number=1, width=4, height=1, entrance=(0, 0), edges=corridor_edges)
```

Set [`Edge.kind`][osrlib.crawl.dungeon.Edge.kind] to `EdgeKind.OPEN`, `EdgeKind.WALL`, or `EdgeKind.DOOR`. When `kind` is `EdgeKind.DOOR`, pass a [`DoorSpec`][osrlib.crawl.dungeon.DoorSpec] to configure whether the door is `"normal"` or `"secret"`, `stuck`, `locked` (with a `key_item_id` for a key that opens the lock), `starts_open`, or guarded by a `requires` gate (see [Gates, triggers, and quests](../guides/gates-triggers-quests.md)).

## Keyed areas

Grid cells outside every [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec] are unkeyed corridors. Add an `AreaSpec` to group one or more cells into a named room and attach a `description` for the players to read, `referee_notes` for the referee, an `encounter`, `features`, a room `trap`, or area `treasure`. When the party steps into any cell of an area from outside it, the session rolls `AreaSpec.treasure` (on first entry), checks any `"enter"` room trap, and opens the keyed encounter if the area isn't cleared. A step between two cells of the same area opens nothing. If two areas include the same cell, that cell belongs to whichever area appears first in `level.areas`, and every area must include at least one cell not claimed by an earlier area:

```{.python .no-run}
guard_post = AreaSpec(
    id="guard_post",
    name="Guard post",
    description="Two goblins crouch over a game of knucklebones.",
    cells=((3, 0),),
    encounter=KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=2),)),
)
level = LevelSpec(
    number=1,
    width=4,
    height=1,
    entrance=(0, 0),
    edges=corridor_edges,
    areas=(guard_post,),
)
```

In [`KeyedEncounter`][osrlib.crawl.dungeon.KeyedEncounter], pass one or more [`KeyedMonster`][osrlib.crawl.dungeon.KeyedMonster] entries (up to 100 monsters total across the encounter), each specifying a `template_id` and either `count_fixed` or `count_dice`. Pass any ID from [`load_monsters`][osrlib.data.load_monsters] (listed in [the monster id index][monsters-index]) or a monster ID bundled on `Adventure.monsters` (see [Bundling custom monsters with an adventure](../guides/authoring-custom-content.md#bundling-custom-monsters-with-an-adventure)). You can also override `aware` (`True` prevents the monsters from being surprised), `stance` (fixing the reaction instead of rolling), `alignment`, `hoard` (`True` by default, which rolls the monsters' lair treasure onto the area's first cell), and `carried_treasure` (`True` by default, which rolls the treasure each monster carries, or `False` when you list the room's treasure yourself).

### How a keyed room behaves across visits

You can key a room of any size and shape, and the monsters behave the same way on every visit:

- The session spawns the monsters the first time the party walks into the area, and it remembers them. When the encounter ends with some monsters still standing, they stay in the area, and the next time the party meets them it meets those survivors, with the wounds the party gave them, less 1d3 hit points of natural healing for each full day since, and with the treasure they carry. The session doesn't roll the count, the hit points, or the carried treasure again.
- A keyed group remembers its stance. When the encounter ends and the group is indifferent or friendly, the party can come and go without meeting it again: the player view lists the group in the area, and the players go up to it with [`Approach`][osrlib.crawl.commands.Approach]. Any other group is met again when the party leaves the area and comes back. So is a group the party has fought, which meets the party hostile from then on, whatever its `stance` says. An `EndEncounter` with `outcome="parley"`, from the referee or a trigger, makes a truce: the group is left at least indifferent, even after a fight. To let a friendly answer clear the room, give the adventure a trigger that ends the encounter with `resolve_area=True`, as [Talking past a group](../guides/gates-triggers-quests.md#talking-past-a-group) shows.
- A party that evades the monsters, or escapes a chase, goes back to the cell it stepped into the area from. A party that came in by stairs, a passage, or a slide has no such cell, so it stays where it is. A party that flees through a door with `Evade.through` ends on the cell beyond that door instead, and arrives there as a step would, so it can run into the next room's monsters.
- Once the party has met the area's monsters, and while any of them stand there, they guard every treasure cache in the area, whatever their stance: the `"treasure_cache"` features you wrote, the treasure rolled for `AreaSpec.treasure`, and the lair hoard. The session refuses `TakeTreasure`, `InspectTreasure`, and `RemoveTreasureTrap` on those caches with `exploration.feature.guarded`, and the player view marks each with `guarded`, so the players see that the monsters are in the way. The caches become available when the party slays or routs the last of the area's monsters, or when a referee's [`EndEncounter`][osrlib.crawl.commands.EndEncounter] with `resolve_area=True` or [`ResolveArea`][osrlib.crawl.commands.ResolveArea] clears the area. For a cache that isn't the monsters', such as treasure under a flagstone they never found or an offering a friendly hermit invites the party to take, set `guarded=False` on its [`FeatureSpec`][osrlib.crawl.dungeon.FeatureSpec].

More fields shape the room for a printed adventure:

- `requires` takes a condition, such as a [`FlagEqualsCondition`][osrlib.crawl.gates.FlagEqualsCondition], that has to hold for the monsters to be home. The session reads it each time the party walks in, and the answer holds until the party leaves the area. When it fails, the room is empty: nothing spawns, nothing is rolled, and the caches aren't guarded. When it holds on a later visit, the party meets the monsters, or the survivors of an earlier visit. A failed condition doesn't clear the room. To send the monsters away for good, resolve the area with [`ResolveArea`][osrlib.crawl.commands.ResolveArea] from a trigger.
- `party_aware=True` says the party knows the monsters are there, so the party can't be surprised and the players get their decision before a fight. Use it when the key says the creature is in plain sight, asleep, chained, or expecting visitors. `stance_fixed=True` keeps your `stance` for the whole encounter: a parley takes its round, and the monsters answer with the same stance. Use it for mindless guardians, or for a creature whose answers your triggers write.
- `description` tells the players what the monsters are doing as the party meets them, such as "Two goblins heave at a cart stuck in the mud." Give `description_when` variants for a text that changes with the adventure, as [Change a description as the adventure changes](../guides/module-text.md#change-a-description-as-the-adventure-changes) shows.
- `hit_points` on a [`KeyedMonster`][osrlib.crawl.dungeon.KeyedMonster] gives each monster its listed hit points, such as `(3, 5, 5, 7)` for "4 goblins: 3, 5, 5, 7 hp". Set `count_fixed` to the number of values. The session takes the numbers as printed, even one above what the Hit Dice could roll, and the line stays one group.
- `leader_line` on a `KeyedMonster` names the line of the same encounter that leads it, by its index in `monsters`. Some monsters fight harder with their leader: the OSE SRD gives an orc "6 (8 with leader)" and a kobold "6 (8 with chieftain)". Key the leader as a line of its own and point the followers at it, so `monsters=(KeyedMonster(template_id="kobold", count_fixed=6, leader_line=1), KeyedMonster(template_id="kobold", count_fixed=1, hit_points=(9,)))` gives six kobolds their chieftain. In a battle, the followers check morale at 8 while the chieftain is alive and hasn't run, and at 6 once he falls or flees, on this visit and every later one. The leader is whatever monster you key, so a hobgoblin can lead goblins. A line that leads itself, a leader that isn't one of the lines, and a chain of leaders that loops are refused when the document loads.
- `in_lair=True` says the party meets the monsters in their lair, such as rocs in their nest. A roc's morale is "10 (12 in lair)", so the encounter's own rocs then fight to the death. It's a separate fact from `hoard`, because a lair can have no hoard. A group that a referee's `SpawnMonsters` adds to the encounter isn't the area's, so it checks at its usual score.

An `AreaSpec` also accepts features, traps, and area treasure:

- [`FeatureSpec`][osrlib.crawl.dungeon.FeatureSpec]: Defines a `"treasure_cache"` (looted with [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure]), a `"construction_trick"`, or a `"custom"` feature. Give a custom feature a [`use`][osrlib.crawl.dungeon.FeatureSpec.use] to make it something the players work with [`UseFeature`][osrlib.crawl.commands.UseFeature], such as a lever whose trigger raises a portcullis, as [Pulling a lever](../guides/gates-triggers-quests.md#pulling-a-lever) shows, or several [`uses`][osrlib.crawl.dungeon.FeatureSpec.uses], such as the questions a hermit answers and the goods they sell, as [Offering several acts](../guides/gates-triggers-quests.md#offering-several-acts) shows. A cache can contain mundane `item_ids`, `magic_item_ids` (from [the magic item id index][magic-items-index], such as `"sword_plus_1"`), `coins`, named `valuables` ([`ValuableSpec`][osrlib.crawl.dungeon.ValuableSpec], with an optional `id` that a trigger, a condition, or a removal can name), and a treasure `trap`. On an `AreaSpec`, `cell` is optional: omit `cell` to make the feature reachable from every cell owned by that area, or set `cell` to one specific cell belonging to that area. You can also place corridor features directly on `LevelSpec.features`, where `cell` is required. The players read a feature's `description`, so write what the party sees and put what only the referee reads in `referee_notes`, as [Describe a treasure cache for the players](../guides/authoring-custom-content.md#describe-a-treasure-cache-for-the-players) shows. Set [`hidden=True`][osrlib.crawl.dungeon.FeatureSpec.hidden] on a cache the party has to find first, such as coins under a loose flagstone, as [Hide a cache or a way down](#hide-a-cache-or-a-way-down) describes.
- [`TrapSpec`][osrlib.crawl.dungeon.TrapSpec]: Specifies a room trap (`kind="room"` on `AreaSpec.trap`) or a treasure trap (`kind="treasure"` on `FeatureSpec.trap`). Room traps have a 2-in-6 chance by default to spring when the party steps into the area (`trigger="enter"`) or opens a door on one of the area's cells (`trigger="open"`), or when the party steps or climbs out of the area (`trigger="leave"`). The party can find a `leave` trap only with a search from a cell inside its area. Set `chance_in_six` to give a trap the adventure's own odds, and set `resets` on a room trap that arms itself again after it springs, such as a pit whose lid swings shut. Write `sprung_text` and `found_text` for what the players read when the trap springs and when the party finds it. A trap on a `"custom"` feature springs when the party works the feature, as [Trapping a feature](../guides/gates-triggers-quests.md#trapping-a-feature) shows.
- [`AreaTreasureSpec`][osrlib.crawl.dungeon.AreaTreasureSpec]: Specifies area treasure rolled on first entry, using either explicit B/X treasure type `letters` (see [the treasure type index][treasure-types-index]) or `unguarded=True` for the level-scaled unguarded treasure table. The session rolls `AreaSpec.treasure` independently of `AreaSpec.encounter`, so use it for rooms without monsters (or set `KeyedEncounter(hoard=False)` if you don't want both caches).

Connections between levels and wandering-monster checks belong on `LevelSpec` rather than `AreaSpec`:

- [`TransitionSpec`][osrlib.crawl.dungeon.TransitionSpec]: Connects cells across levels or dungeons via `"stairs_up"`, `"stairs_down"`, `"trapdoor"`, or `"chute"` (used with [`UseStairs`][osrlib.crawl.commands.UseStairs]), or `"passage"` (crossed by walking across a walled `side` with [`MoveParty`][osrlib.crawl.commands.MoveParty], useful when two levels meet horizontally). Transitions are one-way, so add a reverse `TransitionSpec` on the destination level when you want two-way travel. Set [`hidden=True`][osrlib.crawl.dungeon.TransitionSpec.hidden] on a transition the party has to find first, such as a trapdoor under a rug.
- [`WanderingSpec`][osrlib.crawl.dungeon.WanderingSpec]: Specifies the level's wandering-monster check parameters (`chance_in_six=1` every `interval_turns=2` exploration turns by default) and an optional custom encounter `table`, which can roll the d6, 2d6, or other dice a printed module uses. Set `enabled=False` for a level that no wandering monster reaches, however much noise the party makes.

A level is dark by default, so the party needs a torch to search and sees only as far as its light reaches. For a place open to the sky, such as a hillside or a ruined courtyard by day, set [`LevelSpec.light`][osrlib.crawl.dungeon.LevelSpec.light] to `"daylight"`. The party is then lit without a torch and sees as far as the walls allow.

### Hide a cache or a way down

A printed module often hides treasure or a way down until the party searches for it: coins under a loose flagstone, a secret compartment in a desk, a trapdoor under a rug, or a shaft behind a panel. Set `hidden=True` on the cache's `FeatureSpec` or on the `TransitionSpec`, on the cell where the module puts it. You don't need a secret door or an extra cell for it.

Until the party finds a hidden thing, the player view doesn't show it, and the commands that would use it refuse it as they refuse a cell where nothing stands. `TakeTreasure`, `InspectTreasure`, and `RemoveTreasureTrap` get `exploration.feature.unknown`, `UseStairs` gets `exploration.stairs.none`, and a `MoveParty` across a hidden passage's side gets `exploration.move.blocked`. The party finds it with a [`Search`][osrlib.crawl.commands.Search] for `secret_doors` on its cell, by the roll that finds a secret door there. A cache without a `cell` is found from any cell of its area. One roll finds every hidden thing on the cell. Once the party finds a hidden thing, it behaves as if it had never been hidden: a cache in an area whose monsters remain is guarded, and a transition's `requires` gate still applies.

A hidden thing can also be found without a search:

- To reveal it when something happens in play, such as stairs that appear when the party turns a statue, write a trigger whose consequence is [`SetHiddenState`][osrlib.crawl.commands.SetHiddenState] with `found=True`. Name a cache by its `feature_id`, and a transition by its cell's `x` and `y`, with `side` for a passage.
- A transition is one end of a way between two cells, so `hidden` hides only that end. A party that arrives at a hidden end by taking the other end has used the way, so the session records the hidden end as found. A party that a trap's slide or a referee's `PlaceParty` puts on the cell hasn't used it, so the hidden end stays hidden.

`validate_adventure` reports a hidden stairs, trapdoor, or chute that shares its cell with another one, because a search on the cell couldn't tell the party which one it found. A trap's transition can't be hidden, and only a `treasure_cache` feature can be.

## Assemble the dungeon, town, and adventure

Group your levels into a [`DungeonSpec`][osrlib.crawl.dungeon.DungeonSpec], define the base [`TownSpec`][osrlib.crawl.adventure.TownSpec], and pass both to [`Adventure`][osrlib.crawl.adventure.Adventure]. A new party starts in town, where it can rest, buy equipment, sell treasure, and pay for temple healing. To name the places that serve the party, or to leave one out, list them in [`offered_services`][osrlib.crawl.adventure.TownSpec.offered_services]. To give the players a patron to talk to, list a `custom` feature in [`features`][osrlib.crawl.adventure.TownSpec.features], as [An act in town](../guides/gates-triggers-quests.md#an-act-in-town) shows. Without a hex map, `TownSpec.travel_turns` maps each dungeon `id` to the exploration turns elapsed on each trip between town and that dungeon (`EnterDungeon`, and [`TravelToTown`][osrlib.crawl.commands.TravelToTown] when the party stands on the level's `entrance` cell). The barrow is two turns from town.

```{.python .no-run}
barrow = DungeonSpec(id="barrow", name="The Barrow", levels=(level,))
town = TownSpec(name="Startingdale", travel_turns={"barrow": 2})
adventure = Adventure(
    name="The Barrow of the Knucklebone Goblins",
    town=town,
    dungeons=(barrow,),
)
```

`Adventure` also accepts bundled content templates on `monsters`, `items`, and `spells` (see [Authoring custom classes, spells, monsters, and items](../guides/authoring-custom-content.md)), authored event logic on `triggers` and `quests` (see [Gates, triggers, and quests](../guides/gates-triggers-quests.md)), and the referee's headed sections and roster of NPCs and factions on `referee_sections` and `roster` (see [Putting a module's text in an adventure](../guides/module-text.md)).

To place the barrow on a [hex map](../guides/settings-and-hex-maps.md), use `"barrow"` as the key in [`AdventurePlacement.dungeons`][osrlib.crawl.adventure.AdventurePlacement.dungeons]. Choose a home town by its ID in the setting. You can store the placement separately or bundle both `setting` and `placement` with the adventure.

## Validate before play

Call [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] with the base monster and equipment catalogs to check cross-references and local grid rules across the entire adventure. If any check fails, `validate_adventure` raises a single [`ContentValidationError`][osrlib.errors.ContentValidationError] listing every problem found, including unknown monster, item, or treasure-type IDs, out-of-bounds positions, non-canonical edge keys or keys with neither cell on the grid, areas whose cells are all claimed by earlier areas, misplaced features, invalid transitions (on levels or inside trap effects), and dungeons with no level `entrance`. [`GameSession.new`][osrlib.crawl.session.GameSession.new] runs the same validation automatically, so calling `validate_adventure` in your authoring scripts or tests catches errors before starting a session:

```{.python .no-run}
# Validation catches unknown ids and broken geometry before play ever starts.
validate_adventure(adventure, load_monsters(), load_equipment())
```

`validate_adventure` does not pathfind from `entrance` to verify that every room can be reached on foot. [Review the adventure](#review-the-adventure) to find a last quest the party can't reach or complete, and drive a test session through your doors and corridors, as in the complete program, to verify the rest.

### Find misspelled fields

When you write the adventure as JSON, a field that the models don't define loads without an error and does nothing in play. A trap written with `"target": "party"` instead of `"affects": "party"` loads as a trap with the default `affects`, and a save of the loaded adventure doesn't contain the field. Call [`find_unknown_fields`][osrlib.crawl.adventure.find_unknown_fields] on the parsed document before you validate it. It returns one [`UnknownField`][osrlib.crawl.adventure.UnknownField] for each field that the adventure's models don't define, with the field's `path` in the document, the `model` that doesn't define it, and a `location` string to show:

```{.python .no-run}
import json

from osrlib.crawl.adventure import Adventure, find_unknown_fields

with open("barrow.json") as file:
    document = json.load(file)
for warning in find_unknown_fields(document):
    print(f"{warning.location}: {warning.model} has no field {warning.path[-1]!r}")
# dungeons[0].levels[0].areas[2].trap.target: TrapSpec has no field 'target'
adventure = Adventure.model_validate(document)
```

The example reads a bare adventure payload. If your file has a `schema_version` and a `payload`, first call [`check_document(document, "adventure")`][osrlib.versioning.check_document] and use its return value for both checks. This preserves [when older adventures end](../guides/gates-triggers-quests.md#load-an-older-adventure).

The default `kind="adventure"` includes a bundled setting and placement. For [separate drafts](../guides/settings-and-hex-maps.md#check-a-draft-before-publishing), pass `kind="setting"` or `kind="placement"`.

`find_unknown_fields` reports the fields and refuses nothing. The document still loads and plays as it did, so a document written for a newer osrlib still loads in an older one, and the older osrlib reports the fields it doesn't know. The function checks the whole document, including the commands that triggers and quests run. It skips a part of the document with the wrong structure, such as a string where a model is expected, and validating the document reports that part as an error.

### Review the adventure

An adventure can pass `validate_adventure` and still have a last quest nobody can complete, a trigger that waits for a flag nothing sets, or notes that nobody at the table would ever read. Call [`review_adventure`][osrlib.crawl.review.review_adventure] to find those problems before play. Pass it the ruleset the table will use, because most of the answers depend on [`Ruleset.referee`][osrlib.core.ruleset.Ruleset.referee]. It returns one [`ReviewFinding`][osrlib.crawl.review.ReviewFinding] for each problem, and [`format_finding`][osrlib.messages.format_finding] turns a finding into a sentence:

```python
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.dungeon import AreaSpec, Direction, DoorSpec, DungeonSpec, Edge, EdgeKind, LevelSpec, edge_key
from osrlib.crawl.gates import FlagEqualsCondition, GateSpec
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.review import review_adventure
from osrlib.crawl.triggers import AreaEnteredPattern
from osrlib.data import load_equipment, load_monsters
from osrlib.messages import format_finding

rung = GateSpec(condition=FlagEqualsCondition(key="bell", value="rung"))
barrow = LevelSpec(
    number=1,
    width=2,
    height=1,
    entrance=(0, 0),
    edges={edge_key((0, 0), Direction.EAST): Edge(kind=EdgeKind.DOOR, door=DoorSpec(requires=rung))},
    areas=(AreaSpec(id="tomb", cells=((1, 0),), referee_notes="The king wakes at dusk."),),
)
last_quest = QuestSpec(
    id="find-the-king",
    name="Find the king",
    objectives=(
        ObjectiveSpec(
            id="enter-the-tomb",
            when=TriggerClause(pattern=AreaEnteredPattern(dungeon_id="barrow", level_number=1, area_id="tomb")),
        ),
    ),
    concludes_adventure=True,
)
adventure = Adventure(
    name="The Barrow",
    town=TownSpec(name="Ford"),
    dungeons=(DungeonSpec(id="barrow", levels=(barrow,)),),
    quests=(last_quest,),
)

for finding in review_adventure(adventure, load_monsters(), load_equipment(), Ruleset(referee="absent")):
    print(f"{finding.severity}: {format_finding(finding)}")
# unfinishable: Nothing in the adventure can open this gate, and something the quest find-the-king needs lies behind it.
# never_happens: This reads the flag bell, and nothing in the adventure sets it.
# needs_referee: This note is for a referee, and the players have nothing to read in its place.
```

A trigger that sets `bell` to `"rung"` clears the first two findings, and a `description` on the tomb clears the third.

The quest uses the default `wins_on="return"`. The party must reach the tomb and get home. With `referee="absent"`, `review.quest.no_way_home` means the party can meet the objectives only by going somewhere it can't get back from. Add a route back, [send the party home with a reward](../guides/gates-triggers-quests.md#bring-the-party-home), or choose `wins_on="completion"` if the tomb itself is safe. The finding has severity `never_happens` if another ending can win the adventure and `unfinishable` otherwise.

Use the finding's [`severity`][osrlib.crawl.review.ReviewSeverity] to decide what to check first.

- `unfinishable` means the party can't win through any concluding quest.
- `not_checked` means the adventure is too large for the review to determine whether the party can finish it.
- `never_happens` means this part of the adventure can't happen in play. The party might still be able to finish.
- `needs_referee` means the party might need a referee's guidance, description, or ruling.

With a referee at the table (`Ruleset(referee="present")`, the default), the tomb example gets no findings because a referee can open the door, set the flag, and read the notes. The review still reports a pattern that matches no event of the game.

With a bundled map, [check the dungeon entrances](../guides/settings-and-hex-maps.md#check-a-draft-before-publishing) in either referee mode. The review flags missing sites and sites cut off by water. If the placement has no guide and the party can walk from home to terrain where it could get lost, the review also checks for reachable dungeons the party might miss. This advice (`review.dungeon.hard_to_find`) has severity `needs_referee` even with a referee present. A nearby landmark, a trail, or a guide can help the party find its way.

Choose how much to show each audience.

- **An author** needs every finding, with its [`location`][osrlib.crawl.review.ReviewFinding.location] in the document, such as `dungeons[0].levels[0].areas[0].referee_notes`.
- **Players choosing an adventure** need a summary without spoilers. With `referee="absent"`, warn first if the party can't finish (`unfinishable`), then if the review couldn't tell (`not_checked`). Otherwise, count the `needs_referee` findings as places where a referee might help. A `never_happens` finding alone needn't stop play.
- **A shelf of adventures** can store the answer for each kind of table beside the adventure. Review it again when the document changes or when you upgrade osrlib, because a later version can check more.

An empty result doesn't guarantee the adventure works. When the review can't tell whether a quest step is possible, it assumes the party can complete it. The review leaves these checks to you.

- Whether the party is strong enough, or has the right class, level, or coin.
- Conditions that get in each other's way, such as a quest that needs one flag to have two values, a key that another door uses up first, or a deadline that comes too soon.
- Whether the trigger that sets a flag can fire, when it reports flags. It does check that for the last quest.
- A quest that doesn't conclude the adventure, or an adventure with no quest that does.
- The abilities of a monster that osrlib leaves to a referee, such as a dragon's spells.
- Whether a chain of triggers that set each other off is longer than the [`Interpreter`][osrlib.crawl.interpreter.Interpreter] follows.
- Whether the session refuses a consequence where its trigger fires, such as a [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] when the party enters the town.
- Whether what completes an objective also matches the quest's own [`failure`][osrlib.crawl.quests.QuestSpec.failure].
- Whether an [`ItemAcquiredPattern`][osrlib.crawl.triggers.ItemAcquiredPattern] waits for an item that only a companion brings. The item arrives with the companion, and the pattern never matches it.
- Whether a condition can hold, when it waits for a room's trap to be `removed`, for an effect that nothing in the adventure causes, or for a group that always attacks to be `calm`.
- Whether a [`MemberJoinedPattern`][osrlib.crawl.triggers.MemberJoinedPattern] waits for a retainer in a town with no hiring hall.

A server can review an adventure inside a request: one with 75 rooms on three levels takes about 30 milliseconds. A search for a way to finish the adventure stops after [`ROUTE_SEARCH_LIMIT`][osrlib.crawl.review.ROUTE_SEARCH_LIMIT] steps, which takes up to about two seconds on a laptop. If the review can't tell by then whether the adventure can be finished, you get the `not_checked` finding. The rest of the time, validation included, grows in step with the document: one of 8 MB with 20,000 triggers takes under a second. Limit the size of the documents a server accepts. In a document that parses, validation refuses an id longer than [`MAX_ID_LENGTH`][osrlib.crawl.adventure.MAX_ID_LENGTH], 200 characters, and a [name][osrlib.crawl.adventure.MAX_NAME_LENGTH], a [text][osrlib.crawl.adventure.MAX_TEXT_LENGTH], or a [template][osrlib.crawl.adventure.MAX_TEMPLATE_LENGTH] over its limit, before it checks anything else, and [`load_game`][osrlib.persistence.load_game] refuses a saved game for the same ones.

A document that doesn't parse costs a server much more than one that does, because pydantic records every problem it finds. The worst document in osrlib's own measurements, a list of thousands of empty objects where spells or monsters belong, takes about 2.5 GB of memory for each megabyte in `Adventure.model_validate`, and about 5 GB in [`load_game`][osrlib.persistence.load_game]. Set the size limit for uploads with that in mind, or parse them in a process with a memory limit. To report the error from `Adventure.model_validate`, give the number of problems from `error.error_count()`, which takes no more memory. `error.errors()` and `str(error)` each take about as much again as the error itself, so call them only for a small document. `load_game` raises a [`ContentValidationError`][osrlib.errors.ContentValidationError] whose message is always short, with the first 20 problems. Both refuse a document that has a key of more than 200 characters with many values under it before they parse it, because every problem under a key repeats the key.

Validate an uploaded document before you call `find_unknown_fields` on it, because the location of each unknown field repeats every key on the way to it.

A server that plays adventures other people wrote also needs to know how large a game can get. An adventure's triggers create at most 1,000 monsters for one command, and issue at most 1,000 commands, each of which can repeat a long text. This table shows the size of the save for adventures written to make it as large as the limits allow, with a party of four. The referee view is about the same size:

| Size of the adventure | After one command | After 100 commands |
| --- | --- | --- |
| 0.1 MB | 76 MB | 7.6 GB |
| 1 MB | 166 MB | 17 GB |
| 8 MB | 190 MB | 19 GB |

The first column of results is measured, and the second is the first multiplied by 100. To build and load the save of the last row after one command took 2.7 GB of memory. A larger party raises these numbers, because an event repeats a hazard's modifier for each member. One [`Rest`][osrlib.crawl.commands.Rest] of several days counts as a command for each day, except for what the triggers create. The largest player view measured was 19 MB after one command. An ordinary adventure comes nowhere near any of this: 1,000 goblins take about 3 MB in a save.

So check the size of a save before you keep it, and end a game whose save passes a limit you choose. To keep the event log out of the save, which is up to half of it here, pass `include_event_log=False` to [`save_game`][osrlib.persistence.save_game].

## The complete program

The party enters the barrow, walks east to the door, opens it, and steps into the guard post, where the encounter begins:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import EnterDungeon, MoveParty, OpenDoor, SessionMode
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    KeyedEncounter,
    KeyedMonster,
    LevelSpec,
)
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.data import load_equipment, load_monsters

# A 4x1 corridor, entered at the west end, with a door at the far end.
corridor_edges = {
    "1,0:west": Edge(kind=EdgeKind.OPEN),
    "2,0:west": Edge(kind=EdgeKind.OPEN),
    "3,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec()),
}
guard_post = AreaSpec(
    id="guard_post",
    name="Guard post",
    description="Two goblins crouch over a game of knucklebones.",
    cells=((3, 0),),
    encounter=KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=2),)),
)
level = LevelSpec(
    number=1,
    width=4,
    height=1,
    entrance=(0, 0),
    edges=corridor_edges,
    areas=(guard_post,),
)

barrow = DungeonSpec(id="barrow", name="The Barrow", levels=(level,))
town = TownSpec(name="Startingdale", travel_turns={"barrow": 2})
adventure = Adventure(
    name="The Barrow of the Knucklebone Goblins",
    town=town,
    dungeons=(barrow,),
)

# Validation catches unknown ids and broken geometry before play ever starts.
validate_adventure(adventure, load_monsters(), load_equipment())

rules = Ruleset()
creation = RngStreams(master_seed=11).get(CHARACTER_CREATION_STREAM)
hero = create_character(name="Brakka", class_id="dwarf", alignment=Alignment.LAWFUL, ruleset=rules, stream=creation)
session = GameSession.new(Party(members=[hero.character]), adventure, seed=11, ruleset=rules)

session.execute(EnterDungeon(dungeon_id="barrow"))
session.execute(MoveParty(direction=Direction.EAST))
session.execute(MoveParty(direction=Direction.EAST))

opened = session.execute(OpenDoor(direction=Direction.EAST))
assert opened.accepted

result = session.execute(MoveParty(direction=Direction.EAST))
assert result.accepted

# Stepping into the keyed area creates the goblins and starts an encounter.
assert session.mode is SessionMode.ENCOUNTER
assert len(session.monsters) == 2
```

## Credit the author and list the adventure

An [`Adventure`][osrlib.crawl.adventure.Adventure] has fields for what a person reads before they choose to play it. Each one is optional, and a session ignores them all:

| Field | What to write |
| --- | --- |
| [`author`][osrlib.crawl.adventure.Adventure.author] | One line of credit for whoever wrote or produced the adventure. |
| [`based_on`][osrlib.crawl.adventure.Adventure.based_on] | One line that says what the adventure is based on. |
| [`license_notice`][osrlib.crawl.adventure.Adventure.license_notice] | The license text or notice that has to travel with the document, such as the Section 15 notice of the Open Game License. It can have many lines. |
| [`document_version`][osrlib.crawl.adventure.Adventure.document_version] | Your version of the document, such as `"1.2"`, so a person can tell two editions apart. |
| [`cover`][osrlib.crawl.adventure.Adventure.cover] | The relative file name of a cover picture beside the document, such as `"cover.png"`. The document never contains the picture. |
| [`party`][osrlib.crawl.adventure.Adventure.party] | The number and levels of the characters the adventure is written for. |

The document is refused when it's loaded if a line of credit or the version contains a line break, if one of those or the license notice contains a control character (the notice can have tabs and either kind of line ending), or if `cover` is an absolute path, a URL, or a path with a `..` segment, a backslash, or a drive letter.

A client can show these texts to the players before play as well as during it:

- The adventure's `name`, `description`, and `hooks`. The `description` is the text to show in a list of adventures.
- The town's `name` and `description`.

So never put a secret in one of them, such as how the adventure ends. The `referee_sections`, the `roster`, and every `referee_notes` are for the referee alone.

Call [`measure_adventure`][osrlib.crawl.adventure.measure_adventure] to find out how long an adventure is. Its `size` is `"small"`, `"medium"`, or `"large"`, and a player may see it. Its counts of levels, areas, and keyed encounters are for you and the referee, because the players find out how deep a dungeon goes by playing:

```python
from osrlib.crawl.adventure import Adventure, PartySpec, TownSpec, measure_adventure
from osrlib.crawl.dungeon import AreaSpec, DungeonSpec, LevelSpec

tomb = AreaSpec(id="tomb", name="The tomb", cells=((0, 0),))
level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), areas=(tomb,))
adventure = Adventure(
    name="The Barrow",
    description="Lights have been seen on the old hill above Startingdale.",
    hooks=("The reeve pays 20 gp to anyone who finds out who lights them.",),
    author="Written by Orla Finch",
    based_on="Based on the author's own campaign",
    document_version="1.2",
    cover="cover.png",
    party=PartySpec(min_level=1, max_level=2),
    town=TownSpec(name="Startingdale", description="A walled market town."),
    dungeons=(DungeonSpec(id="barrow", name="The Barrow", levels=(level,)),),
)

length = measure_adventure(adventure)
print(length.size)  # what a player may see
# small
print(length.level_count, length.area_count, length.keyed_encounter_count)  # what the author and the referee may see
# 1 1 0
```

## Where next

- [Gates, triggers, and quests](../guides/gates-triggers-quests.md) - gating doors and transitions, scripting triggers, and defining quests.
- [Putting a module's text in an adventure](../guides/module-text.md) - the field for each part of a printed module, and who reads it.
- [Generating dungeons](../guides/dungeon-generation.md) - generating a stocked adventure from a seed instead of drawing it by hand, or stocking the rooms of a level you drew.
- [The TUI crawler](../front-ends/tui-crawler.md) - inspecting a two-level barrow with a fetch quest, custom wandering table, and bundled quest item, plus [The FastAPI pattern](../front-ends/fastapi-pattern.md), which serves the same adventure over HTTP.
- [Sessions, commands, and events](../guides/sessions-commands-events.md) - executing commands, handling rejections, and reading the event log.
- [Carrying a party between adventures](../guides/carrying-a-party.md) - starting your adventure with an existing party.
- [Authoring custom classes, spells, monsters, and items](../guides/authoring-custom-content.md) - bundling custom monsters, items, and spells or extending class catalogs.

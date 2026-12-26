# Settings and hex maps

A [`Setting`][osrlib.crawl.adventure.Setting] describes a region you can reuse across adventures. Draw its terrain, roads, rivers, and towns once. For each adventure, write an [`AdventurePlacement`][osrlib.crawl.adventure.AdventurePlacement] to choose a home town and mark dungeon entrances. You can place a published adventure without editing it. To play through the trip from Alder to Crow Tor, see [Overland travel](overland-travel.md).

## Start with a grid of letters

Lay out the Ashvale with five columns and three rows of open country. Each letter represents one hex six miles across. Write each row west to east, starting with the northernmost row. Give every row the same width, up to 99 columns and 99 rows.

```python
from osrlib.crawl.region import HexDirection, RegionSpec, hex_address, parse_address

plain = RegionSpec(rows=("PPPPP", "PPPPP", "PPPPP"), legend={"P": "clear"})
at = hex_address(2, 1)
print(at, parse_address(at))
# 0201 (2, 1)
print(plain.neighbour(at, HexDirection.NORTHEAST), plain.neighbour(at, HexDirection.SOUTHEAST))
# 0301 0302
```

An address is a four-digit string. The first two digits give the column and the last two give the row. Both start at `01`. Preserve the leading zero when you store an address.

Draw even-numbered columns **half a hex lower** than odd-numbered columns. The stagger affects which hexes touch. From `0201`, both `0301` and `0302` are neighbours. From `0101`, the only neighbour in column 2 is `0201`.

```text
 ____      ____      ____
/0101\____/0301\____/0501\
\____/0201\____/0401\____/
/0102\____/0302\____/0502\
\____/0202\____/0402\____/
/0103\____/0303\____/0503\
\____/0203\____/0403\____/
     \____/    \____/
```

Leave the strings flush left. Replace some `P`s with `F` for forest and `H` for hills. In the [`legend`][osrlib.crawl.region.RegionSpec.legend], map each letter to a [`Terrain`][osrlib.core.wilderness.Terrain] value. For instance, the fourth letter of the first row puts hills at `0401`.

```text
FFPHH
FPPPH
PPPPP
```

## Trace the road and river

Run the King's Road along the third row from Alder at `0103` to Bell at `0503`. The road zigzags southeast and northeast as it crosses the staggered columns. Trace the River Ash south through column 3. Both routes pass through `0303`.

Give each [`RouteSpec`][osrlib.crawl.region.RouteSpec] a path of at least two addresses. Include every step, even on a straight stretch. Consecutive hexes must touch and all must be dry. A river marks a route along its banks. Use `"water"` for a hex the party can't enter on foot. Use `"trail"` for a path through the woods.

Allow for the slowest member when you space towns along a route. In eight hours the party in the [travel example](overland-travel.md#read-the-end-of-a-march) covers six hexes by road or four on clear ground at a base rate of 120 feet. At 60 feet in heavy armour, it covers three by road or two on clear ground. The four stretches of road between Alder and Bell then take a forced march or a stop overnight.

Mark Crow Tor as a [named place][osrlib.crawl.region.HexSpec] at `0401` and set its landmark range to two hexes. Put the three forest hexes in a [zone][osrlib.crawl.region.ZoneSpec] called Old Wood. A zone can change the encounter chance, the [wandering table][osrlib.crawl.dungeon.WanderingTable], or both. Here the chance becomes 3 in 6 and the forest table still applies.

## Choose what the party can meet

**The SRD's wilderness tables don't scale to the party's level.** A first-level party can meet a dragon. Lowering the chance makes encounters rarer, but it leaves the dragon on the table. To limit the danger near Alder, choose both the creatures and how many appear.

Add one [`ZoneSpec`][osrlib.crawl.region.ZoneSpec] per group of hexes to `RegionSpec.zones`. Hexes in a zone can have different terrain and needn't touch. Each hex can belong to at most one zone. The game checks the hex where the party is [when the encounter falls](overland-travel.md#meet-wandering-monsters).

- Set `chance_in_six=0` along a patrolled road to prevent wandering encounters. Use `1` for a 1-in-6 chance or `6` to roll on the table at every check. Omit the chance to use each hex's [terrain chance](../adaptations.md#terrain-on-a-six-mile-hex-map).
- Set `table` to choose the local monsters. Omit it to use the SRD table for each terrain. Supply at least one of the two fields.

For a gentler Old Wood, replace the zone in the Ashvale example with `old_wood` below. At each check there's a 1-in-6 chance of meeting a lone goblin scout or a pair of wolves. The scout appears twice as often as the wolves.

```python
from osrlib.core.tables import MonsterEncounterEntry
from osrlib.crawl.dungeon import WanderingRow, WanderingTable
from osrlib.crawl.region import ZoneSpec

scout = MonsterEncounterEntry(monster_ids=("goblin",))
wolves = MonsterEncounterEntry(monster_ids=("normal_wolf",))
wood = WanderingTable(
    id="wood",
    label="Old Wood",
    dice="1d6",
    min_level=1,
    rows=(
        WanderingRow(roll=1, roll_max=4, name="Goblin scout", count_fixed=1, entry=scout),
        WanderingRow(roll=5, roll_max=6, name="Wolves", count_fixed=2, entry=wolves),
    ),
)
old_wood = ZoneSpec(id="old-wood", hexes=("0101", "0201", "0102"), chance_in_six=1, table=wood)
```

Cover every possible roll exactly once. The table's `min_level` doesn't restrict who can meet these monsters. Use built-in monster IDs or bundle your creatures in [`Setting.monsters`][osrlib.crawl.adventure.Setting.monsters]. To stop the scout appearing once the goblins leave, add a [`requires`][osrlib.crawl.dungeon.WanderingRow.requires] condition on a setting flag. If the game rolls that row when its condition is false, the party meets nobody. The game doesn't roll again.

When you playtest the table, check [how the party can leave](overland-travel.md#get-away-before-the-fight). If the scout is indifferent or friendly, [`PartWays()`][osrlib.crawl.commands.PartWays] ends the meeting peacefully. If the scout is still uncertain, the safest choice is [`Evade()`][osrlib.crawl.commands.Evade]. The scout lets the party go now but might turn hostile if the party waits.

## Put towns and an adventure on the map

Give each [`SettingTown`][osrlib.crawl.adventure.SettingTown] a unique ID, a dry hex with at least one dry neighbour, and a [`TownSpec`][osrlib.crawl.adventure.TownSpec]. Use the ID `"alder"` to choose the home town for *The Mine at Crow Tor*. The setting supplies Alder's name, descriptions, services, prices, and hiring rules. The adventure adds its town features and named candidates for hire. Where IDs match, the adventure's entry wins. Inspect the result with [`home_town`][osrlib.crawl.adventure.home_town].

Mark the mine entrance on two grids. Use [`SitePlacement(at="0401")`][osrlib.crawl.adventure.SitePlacement] for its hex on Crow Tor. Set [`LevelSpec.entrance`][osrlib.crawl.dungeon.LevelSpec.entrance] to `(0, 0)` for the first cell inside the mine. Dungeon cells count from zero.

To [play several adventures on the same map](campaigns.md#play-on-a-map), pass the setting once to [`Campaign.start`][osrlib.crawl.campaign.Campaign.start] and a placement for each adventure to [`add_adventure`][osrlib.crawl.campaign.Campaign.add_adventure]. Adventures based in Alder share its applicants and hiring history. Look them up in `campaign.setting_state.towns["ashvale:alder"]` after a hand-off. The adventure's extra features and candidates appear only while you play that adventure.

To let one adventure change another town, pair an adventure flag with a setting flag in [`AdventurePlacement.flags`][osrlib.crawl.adventure.AdventurePlacement.flags]. For example, `flags={"beacon_lit": "bell_warned"}` lets a referee in Alder's adventure change Bell's description. Use `bell_warned` in the town's `description_when`. Each setting flag can appear only once per placement. Other adventures can [share it under different names](gates-triggers-quests.md#share-a-flag-between-adventures).

## Choose what the players know

[`RegionSpec.charted`][osrlib.crawl.region.RegionSpec.charted] controls how much of the map you give the players. Set `charted=road.path` to show the King's Road and both towns. Each hex reveals its terrain, routes, shore, town, and any place name and description. Put secrets in `HexSpec.referee_notes`. Use `"all"` for the whole region or omit `charted` to let the party fill in the map as it travels. The party sees its starting hex either way.

Mark dungeon entrances independently with [`SitePlacement.charted`][osrlib.crawl.adventure.SitePlacement.charted]. The default (`True`) puts the mine at `0401` even when the surrounding hills are blank. Set `charted=False` for discovery on the spot. In either case, `shown_when` must hold for the party to see the entrance. If the condition later fails, the chart still shows the discovery, but the party can't enter.

### Choose how the party finds its way

A party can stay mistaken about its position for days in blank country. There's no time limit. Tomorrow's march might follow the intended direction while the players still mark every discovery a hex too far east.

In a playtest, the party made 200 trips on each of three versions of the same wilderness map, 20 hexes wide and 15 high. We counted trips where the party went **five days or more in a row** without discovering its mistake.

| Map | Trips with at least one such stretch |
| --- | --- |
| Blank wilderness | 93 |
| Three landmarks added | 7 |
| All terrain charted | 1 |

Use the approaches to the dungeon to decide how much help to give the players.

- Draw a road, trail, or river along a safe approach. Following it prevents a wrong turn on that step. Crossing it doesn't tell a lost party where it is unless what the party sees contradicts the chart.
- Chart enough terrain for players to recognize a mistake. If the chart shows hills and the party finds forest, it regains its bearings. Even on blank terrain, the party gets its bearings if it expects the mine at `0401` and finds no entrance, unless `shown_when` hides it.
- Set [`HexSpec.landmark_range`][osrlib.crawl.region.HexSpec.landmark_range] to the greatest distance in hexes at which the party can see a landmark, from `0` to `99`. Use `0` for a milestone visible only on its hex and `2` for Crow Tor. Omit the field for an ordinary named place. Give each landmark a unique name if you want it to restore bearings on sight. Players can still follow a landmark that shares its name with another.
- Set [`AdventurePlacement.guided_when`][osrlib.crawl.adventure.AdventurePlacement.guided_when] to one or more conditions on the adventure's flags, items, or characters. All must hold and none can consume an item. An empty sequence gives the party no guide. A guide restores bearings and prevents wrong turns in any direction.

For example, an informant can reveal the mine and give the party a reliable map at the same time. Have a [trigger](gates-triggers-quests.md#patterns-and-conditions) set `map_found` to `True`.

```python
from osrlib.crawl.adventure import AdventurePlacement, SitePlacement
from osrlib.crawl.gates import FlagEqualsCondition

has_map = FlagEqualsCondition(key="map_found", value=True)
placement = AdventurePlacement(
    town="alder",
    dungeons={"mine": SitePlacement(at="0401", shown_when=has_map)},
    guided_when=(has_map,),
)
```

To let the party [lose its way](overland-travel.md#lose-the-way-and-get-your-bearings-back) even after learning where the mine is, leave out `guided_when`.

## Validate and save the Ashvale

Run this program in an empty directory. It writes the setting to `ashvale.json` and the placement to `mine-placement.json`, then reads both back and bundles them with a copy of the adventure.

```python
import json
from pathlib import Path

from osrlib.crawl.adventure import (
    Adventure,
    AdventurePlacement,
    Setting,
    SettingTown,
    SitePlacement,
    TownSpec,
    home_town,
    validate_adventure,
    validate_placement,
    validate_setting,
)
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.crawl.region import HexSpec, RegionSpec, RouteSpec, ZoneSpec
from osrlib.data import load_equipment, load_monsters
from osrlib.persistence import load_setting, save_setting

road = RouteSpec(kind="road", name="The King's Road", path=("0103", "0203", "0303", "0403", "0503"))
river = RouteSpec(kind="river", name="River Ash", path=("0301", "0302", "0303"))
region = RegionSpec(
    rows=("FFPHH", "FPPPH", "PPPPP"),
    legend={"F": "forest", "P": "clear", "H": "hills"},
    routes=(road, river),
    places=(HexSpec(at="0401", name="Crow Tor", landmark_range=2),),
    zones=(ZoneSpec(id="old-wood", hexes=("0101", "0201", "0102"), chance_in_six=3),),
    charted=road.path,
)
vale = Setting(
    id="ashvale",
    name="The Ashvale",
    region=region,
    towns=(
        SettingTown(id="alder", at="0103", town=TownSpec(name="Alder")),
        SettingTown(id="bell", at="0503", town=TownSpec(name="Bell")),
    ),
)
validate_setting(vale)

level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
mine = Adventure(
    name="The Mine at Crow Tor",
    town=TownSpec(name="Startingdale"),
    dungeons=(DungeonSpec(id="mine", levels=(level,)),),
)
placement = AdventurePlacement(town="alder", dungeons={"mine": SitePlacement(at="0401")})
validate_placement(mine, vale, placement)
print(home_town(mine, vale, placement).name, placement.dungeons["mine"].at)
# Alder 0401

map_file = Path("ashvale.json")
sites_file = Path("mine-placement.json")
map_file.write_text(json.dumps(save_setting(vale), indent=2), encoding="utf-8")
sites_file.write_text(placement.model_dump_json(indent=2), encoding="utf-8")

restored = load_setting(json.loads(map_file.read_text(encoding="utf-8")))
sites = AdventurePlacement.model_validate_json(sites_file.read_text(encoding="utf-8"))
assert restored == vale and sites == placement

# To distribute one adventure document, include both fields in a copy.
bundled = mine.model_copy(update={"setting": restored, "placement": sites})
validate_adventure(bundled, load_monsters(), load_equipment())
assert Adventure.model_validate_json(bundled.model_dump_json()) == bundled
```

[`save_setting`][osrlib.persistence.save_setting] returns a dictionary with `kind` set to `"setting"`. Pass the whole decoded document to [`load_setting`][osrlib.persistence.load_setting]. An editor can load a draft before all the references resolve. Store it with the referee because it includes uncharted terrain and private notes.

For a single adventure document, include both `setting` and `placement`. You still need `Adventure.town`, but you can omit `dungeons` for an adventure set entirely outdoors. Versions before 3.2 require at least one dungeon.

## Check a draft before publishing

Check for misspelled fields in the JSON before loading a draft into a model. Pass a raw setting to [`find_unknown_fields`][osrlib.crawl.adventure.find_unknown_fields] with `kind="setting"` or a separate placement with `kind="placement"`. You can pass the entire decoded `save_setting` document without a `kind` argument. The function checks its payload and includes `payload` in each warning's path.

```python
from osrlib.crawl.adventure import find_unknown_fields

setting = {"region": {"routes": [{"paht": ["0103", "0203"]}]}}
placement = {"dungeons": {"mine": {"at": "0401", "chated": False}}}
print(find_unknown_fields(setting, kind="setting")[0].location)
# region.routes[0].paht
print(find_unknown_fields({"kind": "setting", "payload": setting})[0].location)
# payload.region.routes[0].paht
print(find_unknown_fields(placement, kind="placement")[0].location)
# dungeons.mine.chated
```

Correct `paht` to `path` and `chated` to `charted`. Without that second correction, the entrance appears on the initial chart because `charted` defaults to `True`.

The validators return `None` on success and raise [`ContentValidationError`][osrlib.errors.ContentValidationError] with a line for each reported problem. For separate documents, run both checks in order.

1. [`validate_setting`][osrlib.crawl.adventure.validate_setting] checks the setting alone. If you skip `0302` in the river path, for example, the error identifies `0301` and `0303` as non-neighbours. Zone tables can use built-in monsters and [monsters bundled with the setting](authoring-custom-content.md#bundling-custom-monsters-with-an-adventure).
2. [`validate_placement`][osrlib.crawl.adventure.validate_placement] checks the adventure in its new location. It catches a misspelled town ID, an entrance on water, or a trigger that requires a treasure buyer in a town without one.

For a bundled map, [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] runs both checks. Then [review the adventure](../getting-started/building-an-adventure.md#review-the-adventure) with [`review_adventure`][osrlib.crawl.review.review_adventure]. Check each dungeon even if a referee runs the game.

| Finding | What to check |
| --- | --- |
| `review.dungeon.not_placed` | The placement omits the dungeon. Can the party enter through another dungeon? |
| `review.dungeon.cut_off` | Water blocks every path on foot from home. Is there another way in? |
| `review.dungeon.hard_to_find` | The party can walk to the site, but neither its hex nor any neighbour has a town, a route, or a visible landmark. Could a lost party find the entrance? |

The first two findings have severity `never_happens`. Test any alternative entrance yourself because the quest review assumes every dungeon entrance is reachable.

The third is advice (`needs_referee`). It applies only if the party can walk from home to terrain where it risks losing direction. For example, if the party can reach only settled land and the forest lies across water, the review skips this check. Charting the whole region can help players spot a mistake, but it doesn't prevent a wrong turn.

Try extending a trail to the mine, making Crow Tor visible from the approach, or [giving the party a guide](#choose-how-the-party-finds-its-way). The review skips this advice whenever `guided_when` has any conditions. Check that the party can meet them before it sets out.

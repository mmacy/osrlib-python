# Settings and hex maps

A [`Setting`][osrlib.crawl.adventure.Setting] describes a region you can reuse across adventures. Draw its terrain, roads, rivers, and towns once. For each adventure, write an [`AdventurePlacement`][osrlib.crawl.adventure.AdventurePlacement] to choose a home town and mark dungeon entrances. You can place a published adventure without editing it.

[`GameSession`][osrlib.crawl.session.GameSession] currently uses only the monsters from a bundled setting and ignores the map and placement.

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

Mark Crow Tor as a [named place][osrlib.crawl.region.HexSpec] at `0401` and set its landmark range to two hexes. Put the three forest hexes in a [zone][osrlib.crawl.region.ZoneSpec] called Old Wood. A zone can change the encounter chance, the [wandering table][osrlib.crawl.dungeon.WanderingTable], or both. Here the chance becomes 3 in 6 and the forest table still applies.

## Put towns and an adventure on the map

Give each [`SettingTown`][osrlib.crawl.adventure.SettingTown] a unique ID, a dry hex with at least one dry neighbour, and a [`TownSpec`][osrlib.crawl.adventure.TownSpec]. Use the ID `"alder"` to choose the home town for *The Mine at Crow Tor*. The setting supplies Alder's name, descriptions, services, prices, and hiring rules. The adventure adds its town features and named candidates for hire. Where IDs match, the adventure's entry wins. Inspect the result with [`home_town`][osrlib.crawl.adventure.home_town].

Mark the mine entrance on two grids. Use [`SitePlacement(at="0401")`][osrlib.crawl.adventure.SitePlacement] for its hex on Crow Tor. Set [`LevelSpec.entrance`][osrlib.crawl.dungeon.LevelSpec.entrance] to `(0, 0)` for the first cell inside the mine. Dungeon cells count from zero.

Use `region.charted` for the terrain on the players' starting chart. Use `"all"` to reveal the whole region or omit the field to start with no terrain marked. Entrances have a separate `charted` switch that defaults to `True`. Set it to `False` for discovery on arrival. To hide the entrance until an informant reveals it, use `shown_when` with an adventure flag.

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

The validators return `None` on success and raise [`ContentValidationError`][osrlib.errors.ContentValidationError] with a line for each reported problem. For separate documents, run both checks in order.

1. [`validate_setting`][osrlib.crawl.adventure.validate_setting] checks the setting alone. If you skip `0302` in the river path, for example, the error identifies `0301` and `0303` as non-neighbours. Zone tables can use built-in monsters and [monsters bundled with the setting](authoring-custom-content.md#bundling-custom-monsters-with-an-adventure).
2. [`validate_placement`][osrlib.crawl.adventure.validate_placement] checks the adventure in its new location. It catches a misspelled town ID, an entrance on water, or a trigger that requires a treasure buyer in a town without one.

For a bundled map, [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] runs both checks. Then [review the adventure](../getting-started/building-an-adventure.md#review-the-adventure) with [`review_adventure`][osrlib.crawl.review.review_adventure]. A dungeon missing from the placement produces `review.dungeon.not_placed`. A site the party can't walk to from home produces `review.dungeon.cut_off`. Both are valid if you intended another way in, such as a tunnel from a second dungeon. Check that route yourself because the quest review assumes every dungeon entrance is reachable.

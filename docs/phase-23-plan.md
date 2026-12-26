# Phase 23 plan: the setting and overland travel

**Proposed for osrlib 3.2.** A party can travel from town to town, get lost, evade wandering monsters, and enter dungeons along the way. All travel takes place one hex at a time in a `GameSession`. A campaign can put several adventures on the same map. The party's position persists from one adventure to the next.

This design answers #1001 and replaces the sketch in step 3 of the [phase 22 plan](phase-22-plan.md) wherever the two differ. The baseline is osrlib 3.1.0 (`f296aa0a`).

## The design in brief

- **`Setting` is a separate document.** It contains a map at 6 miles per hex, all the towns on it, zones with their own encounters, and bundled monsters. An adventure can bundle a setting so a hex crawl fits in one document.
- **A placement puts an adventure on the map.** It identifies the adventure's home town and the hex of each dungeon you place. You can place a published adventure without editing it.
- **A game without a setting plays as it does in 3.1.** It still uses `travel_turns` and produces the same saves and events. The one exception is a fix that applies everywhere: treasure earns experience only once, even if the party drops it and picks it up again (#1021).
- **The current hex determines the party's speed, chance of losing direction, and encounters.** The party can see the terrain there. Neither the cost of a move nor a refusal reveals an unseen hex.
- **A lost party has two positions.** The referee knows the true position. Players see the address where they believe they are until something they observe contradicts their map.
- **One march order takes the party at most one hex.** The march stops at the day's limit or when a death or other event interrupts it. The session logs each order so triggers and replays follow the march step by step.
- **Outdoor battles use feet.** Triple movement and ranges to account for yards. Leave areas unchanged.
- **Version 3.2 uses schema 6.** All schema changes are additive.

## Decided

- **Players discover in play that the party is lost.** Only the referee learns when it goes off course.
- **Use the SRD's wilderness encounter tables as written by default,** regardless of party level. An author can change the chance or the table for any part of the map.
- **A setting of the game decides which town wins an adventure that's won on the return:** its home town or any town.
- **Travel is on foot in 3.2.** Mounts, wagons, and hunting come later.
- **The setting is optional.** Towns remain on its map between adventures, and the campaign records changes in each town. A game can still start with a party and an adventure alone.

## Words

| Word | Meaning here |
| --- | --- |
| Setting | A document containing a map, its towns, its zones, and its monsters. |
| Region | The hex map in a setting. |
| Address | Four digits identifying a hex, column first and row second, such as `0304`. |
| Placement | The home town and dungeon sites of one adventure on a map. |
| Home town | The town in the setting where an adventure is based. |
| Chart | The players' map, including what they've recorded while lost. |
| Site | A dungeon entrance on a hex. Use a dungeon with an outdoor level for an outdoor site. |
| Bearings | A party has its bearings when it knows where it is. |

## The setting document

```python
Setting(
    id="ashvale",
    name="The Ashvale",
    region=RegionSpec(
        rows=("FFPHH", "FPPPH", "PPPPP", "HPPFF", "HHPFF"),
        legend={"F": "forest", "P": "clear", "H": "hills"},
        routes=(
            RouteSpec(kind="road", name="The King's Road", path=("0103", "0203", "0303", "0403", "0503")),
            RouteSpec(kind="river", name="The Ash", path=("0301", "0302", "0303", "0304")),
        ),
        places=(HexSpec(at="0401", name="Crow Tor", landmark_range=2),),
        zones=(ZoneSpec(id="old-wood", hexes=("0404", "0405", "0504", "0505"), chance_in_six=3),),
        charted=("0103", "0203"),
    ),
    towns=(SettingTown(id="alder", at="0103", town=TownSpec(name="Alder")), SettingTown(id="bell", at="0503", town=TownSpec(name="Bell"))),
)
```

- **Terrain** uses a grid of letters and a legend. An author can see the outline of a forest in the grid. Everything else refers to hexes by address.
- **The map has one layout.** Columns run north to south. Even-numbered columns on the printed map sit half a hex lower than odd ones. The six directions are north, northeast, southeast, south, southwest, and northwest. Four digits allow up to 99 columns and 99 rows. A later version can add a field for the layout.
- **Each hex has one terrain type.** The choices are `clear`, `grassland`, `settled`, `city`, `forest`, `hills`, `barren`, `desert`, `jungle`, `swamp`, `mountains`, and `water`. The SRD groups terrain differently for speed, losing direction, encounter chance, and encounter table. One table in `osrlib.core` maps each terrain type to all four. A party on foot can't enter `water`.
- **Routes** are roads, trails, and rivers. Each follows a path of neighbouring hexes. Following any route prevents the party from straying. Only roads increase its speed.
- **Places** give a hex a name, a description for players, and notes for the referee. The `landmark_range` is the greatest distance in hexes from which everyone can recognize the place.
- **Zones** group hexes and replace the encounter chance, the table, or both. A zone uses the same table model as a dungeon level.
- **`charted`** lists the hexes on the players' chart at the start of play. Use `"all"` for the whole map. By default the setting supplies no charted hexes.
- **The setting's hours of dawn and dusk** override the adventure's.

Versions of osrlib before 3.2 ignore a bundled setting and use the adventure's `travel_turns`. They refuse an adventure with no dungeons.

`validate_setting` checks the setting independently of any adventure. Every address must be on the map. Routes and towns must be on dry land, and consecutive hexes on a route must be neighbours. IDs must be unique, and conditions can refer only to things defined for the setting. `save_setting` and `load_setting` use the usual document envelope with the kind `setting`.

Triggers, quests, and keyed encounters belong to adventures. To put a lair on the map, make it a small dungeon in an adventure. Bundling items and spells with a setting would require qualifying their names when a party leaves the setting. A later release can add all of these to the setting without changing the design.

## Placing an adventure

A `AdventurePlacement` connects an adventure to a setting. In this example, Alder is the home town and the mine entrance is at Crow Tor.

```python
AdventurePlacement(
    town="alder",
    dungeons={"mine": SitePlacement(at="0401"), "vault": SitePlacement(at="0205", shown_when=FlagEqualsCondition(...))},
    flags={"idol_returned": "alder_grateful"},
    guided_when=(HasItemCondition(...),),
)
```

- **The setting defines every town on the map.** It determines the home town's name, services, prices, and hiring rules. To use a published adventure's town, give the setting a `SettingTown` with the adventure's `TownSpec`.
- **The adventure adds its town features and named candidates** to the home town while that adventure is in play. Quests can depend on them, so the adventure's feature or candidate takes precedence when IDs match. Ignore the adventure's town description, services, and `travel_turns`. When a candidate is turned away or lost, the town records which adventure or setting supplied that candidate. Two adventures can each have a Hild.
- **Each placed dungeon has one hex.** By default the site appears on the chart at the start of play, since the party usually knows where to go. With `charted=False`, the party discovers the site by reaching its hex. A site with `shown_when` stays hidden until the condition holds. For example, an old map or an informant might set a flag that reveals it. If you omit a dungeon from the placement, the party can reach it only from inside another dungeon. `review_adventure` flags the omission.
- **`guided_when` lists the conditions for a reliable guide.** While all of them hold, the party can't lose its way. The guide might be a companion who knows the country or a good map.
- **The placement pairs shared flags by name.** The example pairs the adventure's `idol_returned` with the setting's `alder_grateful`. When the session opens, the adventure's flag takes the setting's value. Setting the adventure's flag then updates both. Conditions in the setting's towns read the setting's flags. Returning the idol can change Alder's description for good, and a later adventure can react to the change. Only the placement needs both names.

`validate_placement(adventure, setting, placement)` returns any problems it finds. It runs the adventure's checks against the home town as it will be in play. For example, it rejects an adventure that needs a treasure buyer if the town has none. It also rejects a pairing if the adventure and the setting bundle monsters with the same ID.

`GameSession.new` accepts `setting` and `placement`. If the caller passes neither, the session uses the pair bundled with the adventure, if present. An adventure that bundles a setting can omit dungeons entirely.

## Where the party is

`PartyLocation.kind` gains `"wilderness"`, and the session gains the mode `traveling`. `PartyLocation` also gains an optional `town_id` that's unset in a game without a map. Never store a hex address in the location because the player view copies it in full.

`PartyState.journey` records the party's position and progress. It's `None` in a game without a map.

| Field | Meaning |
| --- | --- |
| `setting` | The ID of the current setting. |
| `at` | The true address, including while the party is in town or in a dungeon. |
| `town` | The town the party is in, if any. |
| `reckoned` | Where a lost party believes it is, or `None` when it has its bearings. |
| `notes` | Each hex charted since the party last had its bearings, with both the believed and true addresses. |
| `crossed` | The fraction of the current hex already crossed, stored exactly as a whole number of subdivisions. |
| `day` | When the travel day began, time spent marching, whether the party has slept, today's error in direction, and when the encounter check falls. |
| `days_marched`, `overmarched` | How much rest the party owes. |

Time in town or underground doesn't reset the travel day. Entering a dungeon and leaving by the same entrance changes neither the party's hex nor where it believes it is. A tunnel into another placed dungeon changes `at` to that dungeon's hex. The party gets its bearings when it emerges there. In a dungeon without a placement, the party stays on the hex it came from.

`SettingState.regions` records changes to the map under the setting's ID. Each entry includes the charted hexes, known sites and their names, piles on hexes, the setting's flags, and definitions of authored items in the piles. As in the other states, `hand_off` qualifies authored names throughout the entry.

On a map, the key for a town's `TownState` is `<setting>:<town>`. An adventure key can't take that form. `MemberRecord.town` uses the same key. A character left behind on this map can rejoin only in that town.

## Moving

| Command | Legal in | What it does |
| --- | --- | --- |
| `SetOut` | `town` | Leaves town, stays on the town's hex, and opens a trip. |
| `Travel(direction, forced=False)` | `traveling` | Marches until the party reaches a neighbouring hex, uses up the day's march, or has to stop for an event. |
| `EnterTown` | `traveling` | Enters the town on the current hex and settles the trip. |
| `EnterDungeon` | `traveling` | Enters a site on the current hex. The trip stays open. |
| `LeaveDungeon` | `exploring` | Leaves through the entrance onto the dungeon's hex. |
| `Rest` | Also `traveling` | Rests for a turn, a night in camp, or one or more full days. |

With a map, the session refuses `EnterDungeon` from town and `TravelToTown` with `travel.map.use_road`. Commands the party can use anywhere become legal in `traveling`. These include commands for spells, gear, light, marching order, piles, and paying retainers. Allow a referee command in `traveling` only if it explicitly lists that mode. `PlaceParty` gains a `town_id` and a `hex`. The party has its bearings after placement.

**One function advances the clock for all time spent outdoors,** including marches, nights in camp, and days of flight. It advances at most an hour at a time and stops for the encounter check or a death. It records each death at the round it occurs.

### Distance and time

The SRD bases miles per day on movement rate. Terrain can make travel "33% slower" or "50% slower", and roads make it "50% faster". With 6 miles per hex, the session can use whole numbers for the cost of crossing a hex.

Leaving a hex costs 60 in open country, 90 in slower terrain, 120 in the slowest terrain, or 40 along a road. To find the time for a whole hex, divide the cost by the party's movement rate and multiply by 4 hours. A party with a movement rate of 120' crosses a clear hex in 2 hours and four clear hexes in an 8-hour day.

- **Charge for the hex the party leaves.** There and back, the total is the same as charging for the hex it enters. Players can always see the terrain that determines the cost, even when they're lost.
- **A road replaces the underlying terrain for speed.** The SRD lists roads as a terrain type.
- **Progress through a hex counts in any direction.** A party moving at 30' needs two days to leave a mountain hex. After the first day, `crossed` records half a hex. If the party turns onto a road halfway through a hex, it needs only half the usual time by road to leave.
- **The slowest member sets the pace.** Account for encumbrance and conditions as in a dungeon.
- **A day's march lasts 8 hours, or 12 with `forced`.** Once the party reaches the limit, the session refuses `Travel` with `travel.day.spent`. A new marching day requires both a dawn and a completed night's or day's rest. The party can rest anywhere. Rest alone doesn't give it a second day's march before dawn.

### Rest and food

- **A night in camp lasts until dawn** and takes at least 8 hours.
- **The party owes a full day's rest after six days of marching or one forced march.** It can continue at a normal march, but it can't force another march until it rests for a full day. Until then, apply −1 to hit and damage rolls. The penalty applies only once, however much rest the party owes.
- **Dungeon fatigue** after six turns doesn't apply on the road.
- **The party forages on every marching day,** including a forced march. The SRD allows foraging "alongside normal movement", so it costs no time. Once a day the party has a 1-in-6 chance of feeding 1d6 people without using their rations. It can't store the food.

### Losing the way

Roll for losing direction once a day, on the first unsafe step out of a hex. Use the SRD's chance for the terrain of the hex the party leaves. If the roll sends the party off course, the party veers 60° left or right on every unsafe step that day, always to the same side.

A step is safe if the party follows a road, trail, or river, heads toward a visible landmark, or has a guide. Steps in settled land and cities are always safe because the SRD lists no chance of losing direction there.

`reckoned` follows the intended direction and `at` follows the actual direction. The next day's roll can put the party back on course without revealing that it's in the wrong hex. If a step off course would leave the map or enter water, take the nearest open direction. Break a tie in favour of the direction closer to the one the party intended.

**Any one of four conditions restores the party's bearings.**

- The party reaches a hex with a town, comes within sight of a landmark, or gains a guide.
- What the party sees contradicts the chart at its believed address. Compare everything visible, including terrain, routes and where they lead, the shore, the edge of the map, named places, sites, and piles. Players know the map's dimensions, so its edge counts even in an uncharted hex.
- The party sees a named place, site, or pile that the chart shows at a different address.
- A `HexEnteredPattern` in the adventure matches entry into this hex. What happens next would reveal the party's position.

On arrival, before the view offers a move, compare the party's surroundings with the chart the players see, including entries they made while lost. A refusal or a preview never corrects the chart.

While the party is lost, record what it sees at the address where it believes it is. When it gets its bearings, move the entries in `notes` to their true addresses, correct the chart, and tell the players in an event.

**Nothing else may reveal the true position.** One function determines what the party can see from a hex. Use it for the view, events, legal directions, costs, and comparison with the chart. Compute what the party sees from the true hex and label it with the believed address. Only referee events include the roll, the deviation from the intended course, and the true address while lost.

Test this with pairs of games that differ only in the party's true position. Send the same orders to both. Every player event, refusal, and player view must match until the party can observe a difference for itself.

### The day's encounter

The SRD's usual frequency is one check per day. Count days from dawn to dawn. The first time the clock advances outdoors each day, the session rolls a d12 and schedules the check that many hours later. Make the check whether the party is marching, resting, or in camp at that hour. Skip it if the party is in town or in a dungeon.

A party that sets out at dawn faces a check on the march or in the evening. Reaching town or a dungeon early can spare it the check. A party that spends all day in camp still faces the check.

Use the encounter chance and table for the hex the party occupies at the time of the check. Apply any overrides for its zone.

## Encounters outdoors

- **Both sides roll for surprise.** The encounter distance is 4d6 × 10 yards, or 1d4 × 10 yards if either side is surprised. The rule in the adaptations register that wandering monsters are never surprised comes from the SRD's dungeon rules and applies only in dungeons.
- **The party decides first if the attackers haven't surprised it.** Wait for the party's first order. The party can choose `Evade` before battle begins. Any other order starts the battle. At 240 yards the party has time to run.
- **Daylight lets the party see** without a light penalty. In camp, the fire gives as much light as a torch.
- **Outdoor battles are always abstract,** regardless of `combat_mode`.

### Yards

The SRD says that outdoors, ranges and movement rates "are tripled" and areas "are still measured in feet". Continue to use feet for all distances, including fields named in feet. An encounter can start at 720 feet.

The battle's new `range_scale` is 1 indoors and 3 outdoors. Apply the scale to movement, missile ranges, and spell ranges. It also scales the 120-foot limit beyond which a routed group escapes. Leave areas, touch spells, and the 5-foot reach of melee unchanged. The range of *control weather* is already in yards, so don't scale it again. Use one pair of functions to apply the scale and show the resulting distances in the views.

### How many can reach the party

Dungeon walls limit how many enemies can fight side by side. Without a limit in the open, 60 orcs could attack at once.

Use the width the players chose for the front row, or three abreast by default. Enemies can reach the party from the 5-foot squares that touch the front row along its front and at both ends. That gives the row's width plus four squares. A party marching three abreast faces at most seven enemies in melee at once.

### Getting away

`Evade` uses the SRD's wilderness procedure. Surprise determines whether the party needs to roll.

1. **Check surprise.** If only the monsters are surprised, the party gets away. If only the party is surprised, it has a 10% chance to evade in forest or jungle and can't evade elsewhere. Use the table if neither side is surprised or if both are. In the latter case, "neither side has any advantage".
2. **Roll for evasion.** Use the sizes of both groups to find the base chance. Increase it by 25% if the party is twice as fast as the pursuers. Decrease it by 25% if the pursuers are twice as fast. Add 25% in forest or jungle. The minimum chance is 5%. Only hostile or attacking monsters give chase. The others let the party go.
3. **A failed evasion leads to a day of pursuit.** The party runs for 24 hours and ends one hex away. Roll a d6 for one of the six directions. Turn aside as for a step off course, and stay in place if there's no way out. The party eats but gets no sleep and uses up its march for the day. Skip checks for other monsters. Reaching a hex with a town ends the chase.
4. **Faster monsters have a 50% chance of catching the party.** Slower monsters never catch up. If the pursuers haven't caught the party, the players can choose `Evade` again or stop and face them. A caught party can fight or talk but can't use `Evade` again against the same monsters.

The SRD gives no distance for a day's flight. Moving one hex gives the party one arrival, one set of triggers, and one chance to get its bearings. The party knows which way it ran. Flight itself neither makes the party lose its way nor restores its bearings.

A party fleeing a battle starts at step 2, even if the monsters caught it earlier. The SRD allows evasion only "before combat has begun". Applying the procedure to flight from battle is osrlib's ruling, as it is in a dungeon.

### What's left behind

A hex can have a pile, just as a dungeon cell can. Put the treasure slain monsters carried and anything the party drops in that pile. The party can use the pile commands while it's on that hex.

Treasure earns experience only once, so when the party picks it up again on a hex or in a dungeon, only treasure it never got credit for still earns experience (#1021). Otherwise the party could drop gold at the town gate and earn experience for it again on every trip.

If everyone falls on the road, the phase 22 rules apply. The party loses everything it carried except items an unfinished adventure needs. Put those items in a pile on the hex where the party fell and mark the hex on the chart. `CarryOn` must name characters who are all in the same town. The new party starts there.

## Trips and winning

A trip starts when the party leaves any town and settles when it enters any town. Entering a dungeon from the road continues the open trip, so the party still gets credit for what it earned on the way.

Winning on the road settles the trip there. If the next session starts on the road without an open trip, open one immediately. The party can pay retainers their shares from the win on the road with `SettleRetainers`. As in town, the party can't set out again until it pays them.

**A ruleset option says which town counts as the return.** When an adventure is won on the return, the new `Ruleset.winning_town` decides where. With `"home"`, the default, the party has to reach the adventure's home town. Another town settles the trip and awards experience, but doesn't win the adventure. With `"any"`, any town on the map wins it. Without a map the option changes nothing, because there's only one town.

`TownEnteredPattern` gains an optional `town_id`. Omit it to match the home town. The new `HexEnteredPattern` lets a quest or trigger wait for the party to reach a particular hex, so an adventure can be won anywhere on the map.

**The party can use `LeaveAdventure` on the road** when no encounter is open. The trip continues in the next adventure's session. When the party returns to an adventure, `ResumeAdventure` uses the party's current position on the map and then checks for a win. A party that already brought the idol home wins when it reopens that adventure there, or in any town with `"any"`.

A party with an open trip can start a session only on the same map and with the region's state. Starting a game without a map clears `journey` from `PartyState`.

## Campaigns on a map

- **Choose the setting when the campaign starts.** `Campaign.start` accepts an optional `setting` that can't change later. `add_adventure` accepts a `placement`. Use `place_adventure` to change it before the adventure is first played. In a campaign with a setting, `check_open` refuses an adventure without a placement. In a campaign without a setting, `add_adventure` refuses an adventure that bundles one. To play that adventure, start the campaign with its setting.
- **The first session opens in the adventure's home town.** Later sessions open where the party stopped, in town or on the road with its trip still open. Travel to the next adventure's town or dungeon takes place in that adventure's session. No travel happens between sessions. Players can reopen a won adventure and keep exploring even after winning every adventure.
- **The chart retains sites from every adventure the party has played.** Players can see sites from other adventures but can't enter them. The view includes each site's adventure key so the game can offer to switch adventures.
- **`close` compares the session's setting and placement** with the campaign's setting and the placement for that adventure, just as it compares the adventure documents. `hand_off` preserves the region's state and qualifies authored names in every town that changed during the session.

A campaign without a setting works as it does in 3.1.

## What players see

`PlayerView.travel` is `None` without a map. With a map, a client can use it after reconnecting to draw the chart and offer the next move.

- **The map** includes its name and dimensions. Each charted hex shows its terrain, routes, shore, name, description, town, and sites. Routes stop at the edge of the chart.
- **The party's position** includes its believed address, progress across the hex, visible landmarks and their directions, and the town, sites, and piles here.
- **The day** shows hours marched and hours left, whether the party can force a march, days since the last full rest, and rest owed.
- **The moves** show whether each of the six directions is open, the destination address, whether the move follows a route, how long it takes, and whether the party can arrive today.

The referee view adds the true position, the deviation from the intended course, the hour of the encounter check, and the whole setting.

## Compatibility

- **New fields are optional.** Omit unset fields from saves and events. Apart from the version stamp and the fix for #1021, a game without a map must make the same draws and produce the same save and events as in 3.1. No golden files change. List each new state field among the optional fields in `persistence.py` and test loading a 3.1 save.
- **Version 3.1 refuses a save from a game on a map** because it doesn't recognize the mode, location, or town key. It reads a party document from such a game and drops the party's position on the map, unless a character is waiting in one of the setting's towns. Then it refuses the document because of the town key.
- **Save the setting and placement once each,** whether the caller supplied them or the adventure bundled them.
- **If a session began on the road,** `replay_session` starts the replay at the position recorded in the opening.
- **Add two random streams.** Use one for direction and food and the other for wilderness encounters.

## Work

Use one pull request per item. Follow the order below where one item depends on another. Release all eight together in 3.2 so parties face wilderness encounters from the start and can evade them.

1. **Wilderness tables and rules in `osrlib.core`.** Implement terrain, hex costs, losing direction, foraging, and the evasion table. Compile the encounter tables, including high-level NPC parties. This work has no dependencies.
2. **The setting document.** Add `Setting`, `RegionSpec`, addresses and neighbours, `AdventurePlacement`, validation, and the document functions. This needs the terrain list from item 1.
3. **Travel.** Add `setting` and `placement` to the session. Support several towns, the new mode and commands, time outdoors, distance, rest, and trips on the road. Cover opening and resuming sessions on the road, saves, and replay. This needs item 2.
4. **Hex piles.** Add piles on hexes with their authored names and definitions. Prevent experience awards for picking up what the party dropped (#1021). Handle `CarryOn` when the party falls on the road. This needs item 3.
5. **Losing the way and the travel view.** Add bearings, the chart, foraging, `HexEnteredPattern`, `PlayerView.travel`, and the test that checks what players can learn while lost. This needs item 3.
6. **Battles in the open.** Apply the range scale, frontage, and light rules. Support every battle command away from a dungeon cell. This needs items 3 and 4.
7. **Meeting and fleeing monsters.** Implement the day's check, zones, distance and surprise, the party's first decision, evasion, and pursuit. This needs items 1, 5, and 6.
8. **Campaigns on a map.** Add the campaign's setting, placements, trips that stay open between adventures, shared flags, and sites that remain on the chart. This needs items 4 and 5.

## Left for later

- **Mounts and wagons.** The SRD gives costs, speeds, and loads. It leaves open what happens to a horse at a dungeon entrance, who feeds it, and what it does in a fight. Travel on foot can proceed without those rules. NPC parties travel on foot even when the SRD allows mounts.
- **Hunting.** A day's hunt gives a 1-in-6 chance of meeting animals. It needs rules for how many people a kill feeds and how to store fresh food. Until then, the party relies on foraging and rations.
- **Searching a hex.** The SRD gives no procedure for finding hidden sites. Authors can use `shown_when` to reveal them.
- **Map features and scale.** Defer barriers between hexes, river crossings, 24-mile hexes, and other hex layouts.
- **Settings.** Defer triggers, items, and spells defined by the setting. A campaign already in play can't add a setting.
- **Everything outside the scope of #1001.** This includes travel by water or air, strongholds, mercenaries, random regions, and tactical battles outdoors.

## Rulings for the adaptations register

Give each ruling that fills a gap in the SRD its own entry with the relevant quote.

- **Travel and rest.** Record the terrain table, charging for the hex the party leaves, roads overriding terrain, the 8- and 12-hour marches, camping until dawn, the penalty for missing a day's rest, and free foraging even on a forced march.
- **Losing direction.** Record the 60° error and how long it lasts, what counts as a guide or landmark, and how the party discovers it's lost.
- **Encounters.** Record the hour of the check, surprise for wandering monsters outdoors, the party's first decision, and how many enemies can reach it. The SRD says that three or more monsters that surprise the party "may have moved to encircle the party". Record that osrlib doesn't model encirclement.
- **Evasion and pursuit.** Record which monsters pursue, the distance of one hex per day of flight, and how the party flees a battle.
- **Returning to safety.** Record why any town settles a trip and that a win on return needs the home town unless the ruleset says otherwise.

## What is least certain

- **How the party discovers it's lost.** Players should learn from what the party sees, but a party shouldn't spend a week mistaken about its position. Playtest a few seeded journeys to settle the four conditions before releasing 3.2.
- **How many enemies can reach the party in the open.** The front row's width plus four follows from the geometry of the squares. The SRD gives no formula for this limit.
- **Large bands.** A caravan or a goblin tribe adds about 200 KB to a save. Dead monsters remain in the save (#976).

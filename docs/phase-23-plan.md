# Phase 23 plan: the setting and overland travel

**Status: design. Nothing here is built yet.** This is step 3 of the [phase 22 plan](phase-22-plan.md) and the design that #1001 asks for. It replaces that plan's sketch of the setting wherever the two differ.

A setting is a document with a hex map, its towns, and its wandering monsters. A party crosses the map hex by hex inside a `GameSession`, gets lost, runs from what it meets, and finds its way to towns and dungeons. A campaign places its adventures on one map, and the party keeps its place on it from one adventure to the next.

The code was read at `f296aa0a` (3.1.0).

## The design in brief

- **`Setting` is a document of its own.** It has a hex map at 6 miles to the hex, every town on that map, zones with their own encounters, and bundled monsters. An adventure can bundle one, so a hex crawl can still be a single document.
- **A placement joins an adventure to a map.** It says which of the setting's towns the adventure is based in and which hex each dungeon is on. The adventure itself isn't edited.
- **A game with no setting plays exactly as it does now,** `travel_turns` included, and its saves and events don't change.
- **Everything is measured from the hex the party is in:** the terrain that sets its speed, its chance of getting lost, and what it meets. The party can see that hex, so no cost or refusal ever gives away a hex it can't see.
- **The party has a true position and, while it's lost, a believed one.** Players see only the second. They learn the truth when what they see contradicts their map.
- **One march order moves the party one hex, or to the end of the day.** Each order is logged, so triggers and replays work step by step, and a death stops the march when it happens.
- **Outdoor battles stay in feet.** Movement and ranges are tripled, which is what yards mean, and areas are left alone.
- **It's additive in schema 6 and ships as 3.2.**

## Decided

The maintainer has ruled on these:

- **Lost parties find out in play.** Only the referee is told.
- **The SRD's wilderness encounter tables are the default as written,** whatever the party's level. An author can change the chance or the table for any part of the map.
- The setting is its own optional document, towns stay on it, and the campaign remembers what changed in them. A game can still start from a party and an adventure alone.

## Words

| Word | Meaning here |
| --- | --- |
| Setting | The document: a map, its towns, its zones, and its monsters. |
| Region | The hex map inside a setting. |
| Address | A hex's four-digit name, column then row, such as `0304`. |
| Placement | Where one adventure goes on a map. |
| Home town | The setting's town that an adventure is based in. |
| Chart | What the players' map shows. |
| Site | The entrance of a dungeon, on its hex. An outdoor place is a dungeon with an outdoor level. |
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

- **Terrain is a grid of letters with a legend.** It's compact, and an author can see the forest in it. Everything else names a hex by its address.
- **One hex layout.** Columns are vertical, so a hex has neighbours to the north, northeast, southeast, south, southwest, and northwest. The even columns, as printed, sit half a hex lower. A map has at most 99 columns and 99 rows, which four digits can address. Another layout can be added later as a field.
- **Terrain** is one of `clear`, `grassland`, `settled`, `city`, `forest`, `hills`, `barren`, `desert`, `jungle`, `swamp`, `mountains`, and `water`. The SRD's lists for speed, losing direction, encounter chance, and encounter table don't quite match, so one table in `osrlib.core` maps each terrain to all four. Nobody walks into `water`.
- **Routes** are roads, trails, and rivers, each a path of neighbouring hexes. All three keep a party on course. Only a road makes it faster.
- **Places** give a hex a name, a description for the players, notes for the referee, and `landmark_range`, the number of hexes away that everyone can recognize it from.
- **Zones** group hexes and replace the encounter chance, the table, or both. A zone's table is the same model as a dungeon level's own table.
- **`charted`** lists the hexes on the players' map when play starts, or `"all"`. The default is none.
- **The setting has the hours of dawn and dusk.** They replace the adventure's.

An osrlib before 3.2 ignores a setting that an adventure bundles, and plays the adventure with its `travel_turns`.

`validate_setting` checks the document by itself: every address is on the map, routes and towns are on dry land, routes connect, ids are unique, and conditions refer only to things a setting has. `save_setting` and `load_setting` use the usual envelope with the kind `setting`.

A setting has no triggers, quests, or keyed encounters of its own. Those belong to adventures, and a lair on the map is a small dungeon in one. Bundled items and spells wait too, because their names would have to be qualified for a party that leaves the setting. A later release can add all of these without changing what's here.

## Placing an adventure

```python
Placement(
    town="alder",
    dungeons={"mine": SitePlacement(at="0401"), "vault": SitePlacement(at="0205", shown_when=FlagEqualsCondition(...))},
    flags={"idol_returned": "alder_grateful"},
    guided_when=(HasItemCondition(...),),
)
```

- **Every town on a map is the setting's.** The setting has the last word on the name, services, prices, and hiring of a home town. To put a published adventure's own town on a map, give the setting a `SettingTown` with that adventure's `TownSpec`.
- **An adventure still brings its people.** During its games, its own town's features and named candidates are in the home town too, because its quests may depend on them. When a feature or a candidate has the same id in both, the adventure's is used. Its description of the town, its services, and its `travel_turns` aren't. A town remembers whose candidate it turned away or lost, so two adventures can each have a Hild.
- **Each dungeon is on one hex.** Its site is on the players' chart from the start, because they've usually been told where to go. With `charted=False`, they find it by reaching its hex. A site with `shown_when` looks like any other hex until the condition holds, such as a flag that an old map or an informant sets. A dungeon left out of the placement can be reached only from inside another one, and `review_adventure` points that out.
- **`guided_when`** lists conditions. While they all hold, the party has a reliable guide and can't lose its way: a companion who knows the country, or a good map.
- **Shared flags are paired by name.** The example ties this adventure's flag `idol_returned` to the setting's flag `alder_grateful`. When the game opens, the adventure's flag takes the setting's value, and setting it sets both. So Alder's description can change for good when the idol comes back, a later adventure can react to that, and neither document has to know the other's names. The conditions in a setting's towns read the setting's flags.

`validate_placement(adventure, setting, placement)` returns the problems. It runs the adventure's own checks against the home town as it will be, so an adventure that needs a treasure buyer is refused in a town without one. An adventure and a setting that bundle a monster with the same id don't go together either.

`GameSession.new` takes `setting` and `placement`. An adventure can bundle both, and those apply when the caller passes neither. An adventure may have no dungeons if it bundles a setting.

## Where the party is

`PartyLocation.kind` gains `"wilderness"`, and the session gains the mode `traveling`. `PartyLocation` also gains an optional `town_id`, which is unset in a game with no map. It never contains a hex, because the player view copies it whole.

The hex is in `PartyState.journey`, a new record that's `None` in a game with no map:

| Field | Meaning |
| --- | --- |
| `setting` | The id of the setting the party is in. |
| `at` | The true address of the hex. It stays right in a town and in a dungeon. |
| `town` | The town the party is in, if any. |
| `reckoned` | The address where a lost party believes it is, or `None` when it has its bearings. |
| `notes` | The hexes charted since the party was last sure, each as the believed address and the true one. |
| `crossed` | The fraction of the current hex the party has crossed, kept exactly as a whole number of small parts. |
| `day` | The current day on the road: when it began, how long the party has marched, whether it has slept, today's error, and when the encounter check falls. |
| `days_marched`, `overmarched` | What the party owes in rest. |

It stays with the party in town and underground, so a day continues where it left off. A dungeon doesn't change the hex or a lost party's belief: coming out where it went in, the party is as lost as before. Reaching another placed dungeon through a tunnel moves `at` to that dungeon's hex, and coming out there gives the party its bearings. A dungeon with no placement keeps the hex the party came from.

What the world remembers is in `SettingState.regions`, keyed by the setting's id: the charted hexes, the sites the party knows with their names, the piles left on hexes, the setting's flags, and the definitions of any authored items in those piles, as the other states have. `hand_off` qualifies the names in all of it. A setting's town keeps its `TownState` under `<setting>:<town>`, a form no adventure's key can have. `MemberRecord.town` uses the same key, and with a map, somebody left in a town rejoins only in that town.

## Moving

| Command | Legal in | What it does |
| --- | --- | --- |
| `SetOut` | `town` | Leaves the town for its hex. Opens a trip. |
| `Travel(direction, forced=False)` | `traveling` | Marches toward a neighbouring hex until it's reached, the day's march is over, or something happens. |
| `EnterTown` | `traveling` | Enters the town on this hex. Settles the trip. |
| `EnterDungeon` | `traveling` | Enters a site on this hex. The trip stays open. |
| `LeaveDungeon` | `exploring` | Leaves by the entrance, onto the dungeon's hex. |
| `Rest` | also `traveling` | A turn, a night in camp, or full days. |

With a map, `EnterDungeon` from town and `TravelToTown` are refused with `travel.map.use_road`. Commands that make sense anywhere, such as those for spells, gear, light, marching order, piles, and paying retainers, become legal in `traveling`. Each referee command says whether it is, and none becomes legal by default. `PlaceParty` gains a `town_id` and a `hex`, and a placed party has its bearings.

**All time that passes outdoors goes through one function.** It moves the clock in steps of an hour at most, stops for the encounter check and for a death, and records each death at its own round. A march, a camp, and a day of flight all use it.

### Distance and time

The SRD gives miles a day by movement rate, "33% slower" and "50% slower" terrain, and roads that are "50% faster". Hexes of 6 miles make the arithmetic whole. A party with a movement rate of 120' crosses a clear hex in 2 hours and four of them in an 8-hour day. Leaving a hex costs 60 in open country, 90 in slower terrain, 120 in the slowest, and 40 along a road, and a party covers its movement rate every 4 hours.

- **The cost is for the hex the party is in,** not the one it's going to. Over a journey it comes to the same, and players always know it, because they can see where they are.
- **A road replaces the terrain.** The SRD lists it as one kind of terrain among the others.
- **Unfinished distance is kept.** A party at 30' needs two days to leave a mountain hex. `crossed` keeps the first day's work as a fraction of the hex, whichever way the party goes next, so turning onto a road halfway costs half of the road's time.
- **The pace is the slowest member's,** encumbrance and conditions included, as in a dungeon.
- **A day's march is 8 hours, or 12 with `forced`.** Past that, `Travel` is refused with `travel.day.spent`. A new day needs both a completed night's or day's rest, taken anywhere, and a dawn, so a party can't march, sleep, and march again within a day.

### Rest and food

- **A night in camp lasts until dawn,** and at least 8 hours.
- **After six days of marching, or one forced march, the party owes a full day's rest.** Until it takes one, it has −1 to hit and damage, once, however much it owes, and it can't force another march. It can always go on.
- **The dungeon's fatigue every six turns doesn't apply** on the road.
- **Foraging happens on every marching day** because the SRD lets it be done "alongside normal movement" at no cost: a 1-in-6 chance to feed 1d6 people that day in place of their rations. Nothing is stored.

### Losing the way

The first time each day that the party leaves a hex by an unsafe way, the session rolls the SRD's chance for the terrain. If the party goes wrong, every unsafe step that day goes 60° to the left or to the right of the way it meant, the same side all day. A step is safe when it follows a road, a trail, or a river, when it goes toward a landmark in sight, or while the party has a guide. Settled land and cities are always safe, because the SRD gives them no chance.

`reckoned` follows the way the party meant to go, and `at` the way it went. The next morning's roll can put a party back on course without telling it that it's in the wrong place. A stray step that would leave the map or enter water turns to the nearest open way, toward the direction the party meant if two are as near.

**The party gets its bearings when:**

1. It's in a hex with a town, in sight of a landmark, or gains a guide.
2. What it sees doesn't match the chart at the place where it believes it is. Everything it can see counts: terrain, routes and where they lead, the shore, the edge of the map, named places, sites, and piles. The edge counts even for a hex that isn't charted, because the players know the size of their map.
3. The chart shows this hex's named place, site, or pile somewhere else.
4. The adventure waits for the party at this hex, with a `HexEnteredPattern`. What happens next would tell them anyway.

The comparison is with the chart as the players see it, so it includes what they noted down while lost. It's made on arrival, before the view offers a move. No refusal and no preview ever corrects the chart.

Then `notes` moves to the right hexes, the chart is corrected, and an event tells the players. Until then, what they see is entered on the chart where they believe they are.

**Nothing else may tell them.** One function computes what the party sees from a hex. The view, the events, the legal directions, the costs, and the test for a contradiction all use that function, applied to the true hex and labelled with the believed address. The roll, the stray, and the true address go only into events for the referee. A test plays pairs of games that differ only in the true position, sends both the same orders, and compares every player event, refusal, and view until the first thing that a party in that place could see for itself.

### The day's encounter

One check is made for each day outdoors, as the SRD says is typical. Days run from dawn to dawn. The first time that time passes outdoors in a day, the session rolls a d12, and the check falls that many hours later, whether the party is marching, resting, or in camp by then. If it's in a town or a dungeon at that moment, there's no check. So a party that sets out at dawn is checked on the march or in the evening, one that reaches its goal early may avoid it, and staying in camp all day doesn't.

The chance and the table are those of the hex the party is in at that moment, or of its zone.

## Encounters outdoors

- **Distance** is 4d6 × 10 yards, or 1d4 × 10 yards if either side is surprised. **Both sides roll for surprise.** The register's rule that wandering monsters are never surprised rests on the SRD's text for dungeons and stays there.
- **The party decides first.** When monsters attack a party that they haven't surprised, the encounter waits for the party's first order. It can `Evade`, and any other order starts the battle. At 240 yards, there's time to run.
- **Daylight counts.** By day the party can see and has no light penalty. A camp has a fire, which gives light as a torch does.
- **Battles are abstract,** whatever `combat_mode` says.

### Yards

The SRD says that outdoors, ranges and movement "are tripled" and areas "are still measured in feet". So distances stay in feet, the fields named in feet stay true, and an encounter can open at 720 feet. The battle has a new `range_scale`, 1 indoors and 3 outdoors. It multiplies movement, missile ranges, spell ranges, and the 120-foot limit past which a routed group is gone. It doesn't touch areas, touch spells, the 5-foot reach of a melee, or *control weather*, whose range is already in yards. One pair of functions applies it, and views report the distances as they work out.

### How many can reach the party

In a dungeon, the walls decide how many fight side by side. In the open there are none, and with no limit 60 orcs would attack at once. The party's front row is as wide as the players chose, or three abreast if they didn't. The enemies who can reach it are those in the 5-foot squares that touch that row in front and at both ends, which is the row's width plus four. Three abreast face at most seven.

### Getting away

`Evade` uses the SRD's wilderness procedure:

1. **Surprise first.** A party that has surprised the monsters gets away. A surprised party can't evade, except for a 10% chance in forest and jungle. When both or neither are surprised, the table decides, because then "neither side has any advantage".
2. **The roll:** the base chance by the size of both groups, 25% up or down when one side is twice as fast, 25% up in forest and jungle, and never under 5%. Only monsters that are hostile or attacking give chase. The others let the party go.
3. **If it fails, the chase lasts a day.** The party runs for 24 hours and ends one hex away, in one of the six directions, rolled on a d6. It turns aside as a stray does, and stays where it is if there's no way out. It eats, but gets no sleep, and its march for the day is spent. No check for other monsters is made. If the hex has a town, the chase is over.
4. **Faster monsters have a 50% chance to catch it.** If they don't, the players choose: `Evade` again, or stop and face them. Slower monsters never catch up. A caught party can fight or talk, but can't `Evade` the same monsters again.

The SRD gives no distance for a day's flight. One hex keeps each day a single step, with one arrival, one set of triggers, and one chance to get its bearings. The party knows which way it ran, so a flight doesn't make it lost, and it doesn't cure it either. A party that flees from a battle uses the same procedure from step 2, even after it was caught. The SRD allows evasion only "before combat has begun", so that's osrlib's own rule, as it is in a dungeon.

### What's left behind

A hex can hold a pile, which gets what a dungeon's pile gets today: the treasure that slain monsters carried and what the party drops. The pile commands work on it while the party is in that hex. Picking up something that the party itself put down earns no experience, on a hex or in a dungeon, which fixes #1021. Otherwise a party could drop its gold at the town gate and earn it again on every trip.

When everybody falls on the road, the rules of phase 22 hold: what they carried is lost, except what an unfinished adventure needs, which goes in a pile on that hex, and the hex is put on the chart. `CarryOn` names characters who are in the same town, and the new party starts there.

## Trips and winning

A trip runs from leaving any town to entering any town. Entering a dungeon from the road joins the open trip and never starts a new one, so nothing earned on the way is lost. A session that opens on the road with no open trip, because the last one was settled by a win out there, opens one at once. Retainers owed a share from that win can be paid on the road with `SettleRetainers`, and the party can't go on until they are, just as it can't leave a town.

**An adventure that's won on the return is won in its home town.** Another town settles the trip and pays its experience, but it isn't where the party promised to bring the idol. `TownEnteredPattern` gains an optional `town_id`, and without one it means the home town. A new `HexEnteredPattern` lets a quest or a trigger wait for a hex, so an author can put a win anywhere on the map.

**`LeaveAdventure` also works on the road,** with no encounter open. The trip stays open and goes on in the next adventure's session. When the party returns to an adventure, `ResumeAdventure` puts it where it is on the map and then checks for a win, so a party that already brought the idol home wins when it reopens that adventure there.

A party with an open trip can start a game only on the same map, with the region's state. In a game with no map, a `PartyState` loses its `journey`.

## Campaigns on a map

- `Campaign.start` takes an optional `setting`, and it can't be changed later. `add_adventure` takes a `placement`, and `place_adventure` changes one until the adventure is first played. In a campaign with a setting, `check_open` refuses an adventure without a placement. In one without, `add_adventure` refuses an adventure that bundles a setting: start the campaign with that setting instead.
- **A session opens where the party is:** in the town where it stopped, or on the road with its trip still open. The first one opens in the home town of its adventure. The party travels to the next adventure's town or dungeon inside that adventure's session, so nothing special happens between adventures. A won adventure can be opened again, so a party with nothing left to win can still wander.
- **The chart remembers the sites** of every adventure that the party has played. A site belonging to another adventure is marked on the map but can't be entered. The view names its adventure's key, so a game can offer to switch.
- `close` checks that the session has the campaign's setting and this adventure's placement, by comparing the documents, as it does for the adventure. `hand_off` keeps the region's state, and qualifies authored names in every town the session changed.

A campaign without a setting works as it does in 3.1.

## What players see

`PlayerView.travel` is `None` without a map. With one, it holds everything a client needs to draw the map and offer the next move after a reconnect:

- **The map:** its name, its size, and each charted hex with its terrain, routes, shore, name, description, town, and sites. Routes stop at the edge of the chart.
- **The party:** its believed address, how far across the hex it is, the landmarks in sight with their directions, and the town, sites, and piles here.
- **The day:** the hours marched and left, whether a forced march is open, days since a full rest, and what it owes.
- **The moves:** for each of the six directions, whether it's open, the address it leads to, whether it follows a route, the time it needs, and whether the party gets there today.

The referee view adds the true position, the stray, the hour of the check, and the whole setting.

## Compatibility

- New fields are optional and left out of saves and events when unset. A game with no map draws the same dice and writes the same save and events as in 3.1, apart from the version stamp, and no golden file changes. Each new state field is listed in `persistence.py`'s optional fields, and a test loads a 3.1 save.
- 3.1 refuses a save of a game on a map, because of the mode, the place, or the key of a setting's town. It reads a party document from such a game and drops the party's place on the map.
- Saves contain the setting and the placement once, whether passed in or bundled.
- `replay_session` starts a game on the road where its opening says the party was.
- Two new random streams, one for the way and food, one for wilderness encounters.

## Work

Each item is one pull request, in this order where one depends on another. They ship together as 3.2, because a wilderness without monsters, or with monsters and no way to run, isn't the game.

1. **Wilderness tables and rules in `osrlib.core`.** Terrain, hex costs, losing direction, foraging, the evasion table, and the compiled encounter tables with the high-level NPC parties. Needs nothing else.
2. **The setting document.** `Setting`, `RegionSpec`, addresses and neighbours, `Placement`, validation, and the document functions. Needs the terrain list from item 1.
3. **Travel.** `setting` and `placement` in the session, several towns, the new mode and commands, time outdoors, distance, rest, trips on the road, opening and returning on the road, saves, and replay. Needs item 2.
4. **Hex piles.** Piles on a hex with their names and definitions, what the party put down earning nothing (#1021), and `CarryOn` after a fall on the road. Needs item 3.
5. **Losing the way and the travel view.** Bearings, the chart, foraging, `HexEnteredPattern`, `PlayerView.travel`, and the secrecy test. Needs item 3.
6. **Battles in the open.** The range scale, frontage, light, and every battle command away from a dungeon cell. Needs items 3 and 4.
7. **Meeting and fleeing monsters.** The day's check, zones, distance and surprise, the first decision, evasion, and pursuit. Needs items 1, 5, and 6.
8. **Campaigns on a map.** The campaign's setting, placements, open trips between adventures, shared flags, and remembered sites. Needs items 4 and 5.

## Left for later

- **Mounts and wagons.** The SRD gives costs, speeds, and loads, but not what happens to a horse at a dungeon's entrance, who feeds it, or what it does in a fight. It needs a design of its own, and travel on foot doesn't depend on it. NPC parties that the SRD says may be mounted are on foot until then.
- Hunting, which takes a day for a 1-in-6 chance to meet animals. It needs a rule for what a kill feeds and a store of fresh food. Foraging and rations cover food until then.
- Searching a hex for what's hidden in it, for which the SRD has no rule. `shown_when` covers what an author wants found.
- Barriers between two hexes, crossing rivers, 24-mile maps, and other hex layouts.
- Triggers, items, and spells that belong to a setting, and adding a setting to a campaign that has already started.
- Everything #1001 puts out of scope: water and air, strongholds, mercenaries, random regions, and tactical battles outdoors.

## Rulings for the adaptations register

Each of these fills a gap in the SRD and gets an entry with its quote: the terrain table, the cost of the hex left behind, road over terrain, the 8- and 12-hour march, camp until dawn, what an owed rest costs, foraging at no cost and on a forced march, the 60° error and how long it lasts, what counts as a guide and a landmark, how a lost party finds out, the hour of the check, surprise for wandering monsters outdoors, the first decision, the reach of a crowd, who gives chase, a day's flight of one hex, fleeing from a battle, and any town as safety while only the home town wins. Monsters that surprise a party "may have moved to encircle the party", and the register says that osrlib doesn't do that.

## What is least certain

- **The rule for finding out.** It has to be strict enough that players learn from play and forgiving enough that a party isn't wrong for a week. A playtest of a few seeded journeys should settle the four conditions before 3.2 is released.
- **The number who reach the party in the open.** Row plus four is geometry, not a rule of the game.
- **Large bands.** A caravan or a goblin tribe adds about 200 KB to a save, and the dead stay in it (#976).

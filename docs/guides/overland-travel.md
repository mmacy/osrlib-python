# Overland travel

A party can walk north all afternoon and end up miles west of where the players marked their camp. As the party travels, the players fill in their map. A familiar landmark or an unexpected stretch of shoreline can reveal a wrong turn.

## Draw the players' map

Read [`PlayerView.travel`][osrlib.crawl.views.PlayerView.travel] after each command and whenever a player reconnects. It's available even in town and underground. In a game without a map it's `None`.

**The player view and player events report where the party *believes* it is. Never show players anything from the referee's view or events, even to correct a marker or suggest a route.** Send only the copies that [`player_copy`][osrlib.crawl.events.player_copy] returns. Skip `None`.

Suppose a player reconnects after the party leaves Alder (`T`) and follows a trail through the forest (`F`) to a mine. The players' map, or **chart**, already shows two hexes of clear ground (`C`). The party marker (`@`) covers the mine. A `?` marks unknown terrain.

The client needs only `travel` to redraw the map and rebuild the travel menu. In this example, `draw` returns the map as text and `orders` yields the commands the players can choose now. Run the whole block to try both functions.

```python
from osrlib.core.character import CHARACTER_CREATION_STREAM
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, AdventurePlacement, Setting, SettingTown, SitePlacement, TownSpec
from osrlib.crawl.commands import EnterDungeon, EnterTown, LeaveDungeon, Rest, SetOut, Travel
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.crawl.party import Party
from osrlib.crawl.party_generation import generate_party
from osrlib.crawl.region import RegionSpec, RouteSpec, parse_address
from osrlib.crawl.session import GameSession


def draw(travel):
    chart = travel.chart
    grid = [["?"] * chart.width for _ in range(chart.height)]
    for tile in chart.hexes:
        col, row = parse_address(tile.at)
        grid[row - 1][col - 1] = "T" if tile.town_id else tile.terrain.value[0].upper()
    col, row = parse_address(travel.at)
    grid[row - 1][col - 1] = "@"
    lines = []
    for cells in grid:
        lines.append("   ".join(cells[::2]))
        lines.append("  " + "   ".join(cells[1::2]))
    return "\n".join(lines)


def orders(travel):
    if not travel.set_out_rejections:
        yield SetOut()
    if not travel.enter_town_rejections:
        yield EnterTown()
    for entrance in travel.entrances:
        if not entrance.rejections:
            yield EnterDungeon(dungeon_id=entrance.dungeon_id)
    if not travel.leave_dungeon_rejections:
        yield LeaveDungeon()
    if not travel.rest_rejections:
        for kind in ("turn", "night", "day"):
            yield Rest(kind=kind)
    for move in travel.moves:
        if not move.rejections:
            yield Travel(direction=move.direction)
        if not move.forced_rejections:
            yield Travel(direction=move.direction, forced=True)


trail = RouteSpec(kind="trail", path=("0102", "0101", "0201"))
region = RegionSpec(
    rows=("FFPPP", "PPPPP"),
    legend={"F": "forest", "P": "clear"},
    routes=(trail,),
    charted=("0301", "0302"),
)
town = TownSpec(name="Alder")
vale = Setting(id="vale", name="The Vale", region=region, towns=(SettingTown(id="alder", at="0102", town=town),))
level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
mine = DungeonSpec(id="mine", name="Old Mine", levels=(level,))
placement = AdventurePlacement(town="alder", dungeons={"mine": SitePlacement(at="0201", charted=False)})
walk = Adventure(name="The trail", town=town, dungeons=(mine,), setting=vale, placement=placement)
rules = Ruleset(encumbrance="none")
stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
party = Party(members=list(generate_party(count=4, ruleset=rules, stream=stream).characters))
game = GameSession.new(party, walk, seed=7, ruleset=rules)


def choose(order):
    assert order in orders(game.view("player").travel)
    result = game.execute(order)
    assert result.accepted, result.rejections


choose(SetOut())
assert EnterTown() in orders(game.view("player").travel)
choose(Travel(direction="north"))
choose(Travel(direction="southeast"))

# A player reconnects at the mine.
travel = game.view("player").travel
print(draw(travel))
# F   C   ?
#   @   ?
# T   C   ?
#   ?   ?
menu = list(orders(travel))
print([order.direction.value for order in menu if isinstance(order, Travel) and not order.forced])
# ['northeast', 'southeast', 'south', 'southwest', 'northwest']
print([order.dungeon_id for order in menu if isinstance(order, EnterDungeon)])
# ['mine']

choose(EnterDungeon(dungeon_id="mine"))
choose(LeaveDungeon())
choose(Rest(kind="night"))
choose(Travel(direction="northwest"))
```

Draw a grid of flat-topped hexes at the dimensions in [`travel.chart`][osrlib.crawl.views.ChartView], with even columns half a hex lower. Draw each route from the centre of its hex to the sides in `route.directions`. Stop at the edge of the charted area. Mark water along the sides in `tile.shore`. Draw `chart.sites` separately because the party can know a dungeon's address before it knows the terrain there.

### Offer the next move

Check each command separately. **An empty rejection tuple means the party can start that action now.** Otherwise, use the [rejection codes](../reference/rejection-codes.md) to explain why it's unavailable. For example, the party can see the mine entrance while a member is unable to walk.

| Action | Command to offer | Offer when this tuple is empty |
| --- | --- | --- |
| Leave town | `SetOut()` | `travel.set_out_rejections` |
| Enter the town on this hex | `EnterTown()` | `travel.enter_town_rejections` |
| Enter a dungeon | `EnterDungeon(dungeon_id=entrance.dungeon_id)` | `entrance.rejections` for that entry in `travel.entrances` |
| Step outside from a dungeon | `LeaveDungeon()` | `travel.leave_dungeon_rejections` |
| Camp overnight | `Rest(kind="night")` | `travel.rest_rejections` (also applies to `"turn"` and `"day"`) |
| March | `Travel(direction=move.direction)` | `move.rejections` for that direction in `travel.moves` |
| Force a march | `Travel(direction=move.direction, forced=True)` | `move.forced_rejections` for that direction |

Use `travel.town_id` to identify the town on the party's hex while outdoors. Label each dungeon choice with `entrance.name`. Use [`travel.entrances`][osrlib.crawl.views.TravelView.entrances] for the menu because `travel.chart.sites` can include distant or currently hidden entrances.

In `traveling` mode, [`travel.moves`][osrlib.crawl.views.TravelView.moves] lists six directions clockwise from north. In other modes it's empty. Each [`MoveView`][osrlib.crawl.views.MoveView] gives the intended destination (`to`), whether the way leads to dry land (`open`), and any route the party would follow (`follows`). A water hex has an address. Only a direction off the map has `to=None`.

**Can we lose the way?** Check `move.can_lose_way`. A guide, a route or a visible landmark can keep the party on course. The field tells players the risk even after the referee has rolled for the day. It never tells them whether they took a wrong turn.

**Can we finish today?** Check `move.arrives_today` or `move.arrives_today_forced`. Both use `move.rounds`, the estimated time left to cross the hex at the current pace. A meal or a missed meal can change that pace. The party can start a march even if it needs another day to finish. Read [`MarchEndedEvent`][osrlib.crawl.events.MarchEndedEvent] for the outcome.

Use `travel.crossed_percent` for progress across this hex. [`travel.day`][osrlib.crawl.views.MarchDayView] shows the time spent marching, time left on a normal or forced march, and whether the party owes rest. Divide rounds by 360 for hours.

## Start a game on a map

Pass a [setting and placement](settings-and-hex-maps.md) together to [`GameSession.new`][osrlib.crawl.session.GameSession.new]. They override any pair bundled with the adventure. Omit both to use the bundled pair. Passing just one raises `ValueError`, even in [`GameSession.check_new`][osrlib.crawl.session.GameSession.check_new].

The [walk from Alder to the mine](#walk-from-alder-to-the-mine-and-back) uses the Ashvale from the settings guide and adds one objective to *The Mine at Crow Tor*. The party must enter the mine and return home. Register [`Interpreter`][osrlib.crawl.interpreter.Interpreter] so entering the mine counts toward the quest. Set `encumbrance="none"` so everyone has a base movement rate of 120 feet regardless of armour.

## Walk from Alder to the mine and back

Leave Alder at 8 in the morning, reach the mine at Crow Tor by 4, and camp outside. The next day the party can stop in Bell or push on along the King's Road to Alder. **Entering either town settles the trip.** Under the default rules the party must return to Alder to win.

With this seed the party stays on course both days. The `send` helper checks every command. The `march` helper checks how each march ended, since an accepted command can leave the party partway across a hex.

```python
from osrlib.core.character import CHARACTER_CREATION_STREAM
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, AdventurePlacement, Setting, SettingTown, SitePlacement, TownSpec
from osrlib.crawl.commands import EnterDungeon, EnterTown, LeaveDungeon, Rest, SessionMode, SetOut, Travel
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.crawl.events import MarchEndedEvent
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.party import Party
from osrlib.crawl.party_generation import generate_party
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.region import HexDirection, HexSpec, RegionSpec, RouteSpec, ZoneSpec
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import DungeonEnteredPattern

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

visit = ObjectiveSpec(id="visit", when=TriggerClause(pattern=DungeonEnteredPattern(dungeon_id="mine")))
quest = QuestSpec(id="survey", name="Survey the mine", objectives=(visit,), concludes_adventure=True)
level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
mine = Adventure(
    name="The Mine at Crow Tor",
    town=TownSpec(name="Startingdale"),
    quests=(quest,),
    dungeons=(DungeonSpec(id="mine", levels=(level,)),),
)
placement = AdventurePlacement(town="alder", dungeons={"mine": SitePlacement(at="0401")})

rules = Ruleset(encumbrance="none")
stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
party = Party(members=list(generate_party(count=4, ruleset=rules, stream=stream).characters))
game = GameSession.new(party, mine, seed=7, ruleset=rules, setting=vale, placement=placement)
game.register_listener(Interpreter(game))


def send(command):
    result = game.execute(command)
    assert result.accepted, result.rejections
    return result.events


def march(direction, *, forced=False, ending="travel.march.arrived"):
    events = send(Travel(direction=HexDirection(direction), forced=forced))
    step = next(event for event in events if isinstance(event, MarchEndedEvent))
    assert step.code == ending, step
    return step.rounds


# Day one. Leave Alder and cross four clear hexes to reach Crow Tor.
send(SetOut())
assert game.mode is SessionMode.TRAVELING
for way in ("northeast", "northeast", "southeast", "north"):
    elapsed = march(way)
    assert elapsed == 720
send(EnterDungeon(dungeon_id="mine"))
assert game.mode is SessionMode.EXPLORING
send(LeaveDungeon())  # The mine has just one cell, the entrance.
print(game.hour, game.view("player").location.kind)
# 16 wilderness
send(Rest(kind="night"))
assert game.hour == 6

# Day two. Descend the hill to Bell and settle the first trip.
march("south")
march("southeast")
send(EnterTown())
print(game.view("player").town_name, game.mode.value)
# Bell town

# Take the King's Road west. The eight hours run out partway across 0303.
send(SetOut())
march("southwest")
march("northwest")
march("southwest", ending="travel.march.spent")
elapsed = march("southwest", forced=True)
assert elapsed == 360
march("northwest", forced=True)
send(EnterTown())
print(game.view("player").town_name, game.mode.value)
# Alder victory
```

## Read the end of a march

[`SetOut`][osrlib.crawl.commands.SetOut] opens a trip on the town's hex. [`Travel`][osrlib.crawl.commands.Travel] takes one [hex direction][osrlib.crawl.region.HexDirection] and moves at most one hex. Read [`MarchEndedEvent.rounds`][osrlib.crawl.events.MarchEndedEvent.rounds] for the time spent on this command (360 rounds per hour) and `code` for the outcome.

| Code | What to do next |
| --- | --- |
| `travel.march.arrived` | Read the following [`HexEnteredEvent`][osrlib.crawl.events.HexEnteredEvent] for the address, terrain, place name, town (`town_id` and `town_name`) and visible dungeon entrances (`entrances`, keyed by dungeon ID). Choose another direction or enter a site or town here. |
| `travel.march.spent` | The party used the remaining time without reaching the next hex. Camp or extend the march if you can. |
| `travel.march.stopped` | Check the events and refresh the player view. The party might have [met monsters](#meet-wandering-monsters), lost a member, or become unable to walk. |

A refusal such as `travel.day.spent` costs no time. It means the party had already reached the limit for that order. [Other travel refusals](../reference/rejection-codes.md) cover water, the map edge, and missing entrances.

The slowest member sets the pace. The time depends on the **hex the party leaves**, unless the party follows a road. Progress counts even if the party changes direction.

| Base movement rate | One clear hex | One hill or forest hex | One hex along a road | Clear ground in eight hours |
| --- | --- | --- | --- | --- |
| 120 feet | 2 hours | 3 hours | 1 hour 20 minutes | 4 hexes (24 miles) |
| 60 feet | 4 hours | 6 hours | 2 hours 40 minutes | 2 hexes (12 miles) |

The examples use 120 feet. With basic encumbrance, a member in heavy armour carrying no treasure sets a pace of 60 feet unless someone is slower. At 60 feet, the party needs two full days of marching to reach Crow Tor from Alder by the same route. Plan a night in camp after the second hex.

**An encounter on the last step leaves the party on the old hex with `travel.crossed_percent == 100`.** If the party is still there when travel resumes, offer `Travel` in any available direction. Check `move.rejections` even when the party has no marching time left. The crossing takes zero rounds and needs no forced march. A pending encounter check still comes first, so read the outcome even when `move.rounds == 0`.

Even if the party camps first, finishing the crossing starts no new marching day. The party can still stray. The game uses the course of the day the party marched there and rolls if this is that day's first risky crossing.

## Lose the way and get your bearings back

Suppose the players choose north twice in a forest. The party might walk northwest twice. If the forest looks the same in every direction, the players see two new forest hexes due north of their starting point. They get no warning. Even if they walk due north tomorrow, they'll still be west of where they think they are.

The game rolls once per marching day, on the first crossing where the party could stray. The [terrain the party leaves](../adaptations.md#terrain-on-a-six-mile-hex-map) sets the chance. On a failed check, the party veers 60° to the same side on each risky crossing until it regains its bearings or the marching day ends. If that would take the party into water or off the map, it takes the nearest open direction, favouring the intended course.

Following a road, trail, or river prevents a wrong turn. So does leaving a city or settled land, travelling with a guide, or moving closer to a landmark in sight. Taking a safe step doesn't by itself fix an earlier mistake.

A lost party gets its bearings when any of these things happens.

- It reaches a town hex, gains a guide, or sees a landmark with a unique name.
- The land contradicts the chart. In wild country the most common clue is a missing dungeon. The players think they've reached the hex marked with the mine, but there's no entrance. That counts even if the terrain is blank, unless `shown_when` currently hides the entrance. A road that ends too soon, an unexpected shore, a missing landmark or pile, or the edge of the map can also give the mistake away.
- It recognizes a dungeon entrance, a pile of goods, or a named place marked elsewhere on the chart. To recognize a place, the party must be able to distinguish it by its name and description together.
- It reaches a hex named in a [trigger or quest](gates-triggers-quests.md#reaching-a-hex).

Regaining bearings cancels the day's wrong turn. If the party has already rolled for direction, it stays on course for the rest of that marching day. The party can even get its bearings in camp. For example, if a guide joins at dusk, the game checks the party's surroundings then, even during an overnight rest.

When [`BearingsFoundEvent`][osrlib.crawl.events.BearingsFoundEvent] arrives, **redraw the whole chart** from the next player view. In the forest example, both discoveries move to their true addresses, along with any sites or piles the party marked there. Moving only the party marker would leave the old trail on the map. If the party gets its bearings as a game opens, the first view already shows the correction and there's no event.

## Give the party a guide or a landmark

To give players a reliable way through a forest, draw a trail they can follow. To let them choose their route, give them a guide. For example, set `guided_when` on the adventure's placement to require a flag that an informant sets when they give the party a surveyor's map. The guide works as long as all the conditions hold.

Set `landmark_range=2` so the party can see Crow Tor from two hexes away. If two landmarks share that name, the party can walk toward either one without straying. The name alone can't tell them which one they see. Read `travel.landmarks` for each visible landmark's name and the directions that lead closer. Check those directions in `travel.moves` before offering them. See [how to set up the chart and guides](settings-and-hex-maps.md#choose-what-the-players-know).

## Camp or force the march

A normal march lasts up to eight hours. Start a new marching day after **both** a dawn and a completed night's or day's [`Rest`][osrlib.crawl.commands.Rest] since the first march of the current day. The party can rest anywhere. Camping with `Rest(kind="night")` lasts until dawn or for eight hours, whichever takes longer. Get `view = game.view("player")` and check `view.rests` for the end time and `view.supplies` for food and water.

Entering Bell closes the first trip but leaves only three hours to march that day. From Bell, alternate southwest and northwest to follow the road west. The first two stretches of road take two hours and 40 minutes. The party spends the last 20 minutes on the third stretch. It can camp there, or send `forced=True` on each order that needs time beyond the eighth hour, up to 12 hours total.

Before the players choose, warn them when `move.forced_may_owe_rest` is true. At the current pace, the forced march would run past eight hours unless something interrupts it. For the regular rest schedule, `travel.day.days_until_rest` counts down to zero. Once the party owes rest, look for the entry in `view.rests` with `clears_rest_owed`. A night in camp can last 24 hours and still leave the party owing rest.

Marching past eight hours or sleeping after six days of marching brings a [`RestOwedEvent`][osrlib.crawl.events.RestOwedEvent] with `travel.rest.owed`. The party can finish today's forced march and march normally on later days. Until it completes `Rest(kind="day")`, members take −1 on attack and damage rolls and the party can't force another day's march. The penalty applies once. Read its name and penalties from `label` and `modifiers` on the member's `march_fatigue` effect. A full day's rest lifts it (`travel.rest.taken`).

## Forage on the march

The party automatically forages once per marching day, even on a forced march. It costs no time. At the next daily meal outside town, even underground, the party has a 1-in-6 chance of finding food for 1d6 people. A meal in town cancels any pending foraging rolls.

Read [`ForagingEvent`][osrlib.crawl.events.ForagingEvent] for the result before the individual [`ProvisionsEvent`][osrlib.crawl.events.ProvisionsEvent]s. If food is scarce, the hungriest members eat first, with ties in marching order. Among those who eat, members without rations get the foraged food first. The rest use packed rations as needed. The party can't save surplus foraged food. `view.supplies.food_days` counts only the food in the packs.

## Meet wandering monsters

The party can meet monsters on the march or in camp, even if it spends the whole day resting. The first time the clock advances outdoors after dawn, the game schedules a check 1d12 hours later. There's at most one from each dawn to the next, so a party that sets out late might not face one before dawn. Reaching a town hex still leaves the party exposed. If the check comes due while the party is inside a town or dungeon, the party skips it. If it comes due during an encounter or [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime], it waits for the next outdoor march or rest. The check lapses at dawn or when the party enters a town or dungeon.

The game uses the [terrain and encounter zone](settings-and-hex-maps.md#choose-what-the-party-can-meet) where the party stands when the check falls. **The SRD's wilderness tables don't scale to party level.** Four new adventurers might meet ten thouls. Check whether the players can run before committing them to a fight.

- **On the march**, an encounter stops the party on its current hex. If the party gets away there, [check its progress](#read-the-end-of-a-march) and send `Travel` again to finish crossing.
- **In camp**, an encounter interrupts the rest. The party gets no sleep or healing for the interrupted night or day. Start a fresh `Rest` when the party is safe. A night or day in camp gives the party a fire that lights 30 feet and can give it away in the dark. A one-turn rest has no fire.

Read [`EncounterStartedEvent`][osrlib.crawl.events.EncounterStartedEvent] for surprise, numbers and distance. Either side can be surprised. The groups start 120-720 feet apart, or 30-120 feet if either side is surprised. **Check the new mode before offering orders.** If only the party is surprised, attackers can start a battle at once, except in forest and jungle, where the party gives one order first. Otherwise even a wandering group with the stance `"attacks"` gives the players a first decision in `encounter` mode.

### Get away before the fight

In `encounter` mode, read `met = view.encounter` and check `met.stance` before spending a round.

| Stance | How to leave |
| --- | --- |
| `"indifferent"` or `"friendly"` | Send [`PartWays()`][osrlib.crawl.commands.PartWays]. The monsters go their way after one round. The party stays on its hex. |
| `"uncertain"` | **The safest choice is to leave now.** Send [`Evade()`][osrlib.crawl.commands.Evade] while the monsters will let the party go without a roll. Waiting gives them a chance to turn hostile. |
| `"hostile"` or `"attacks"` | These are the only stances that can lead to pursuit. Check surprise before deciding whether to run. |

Offer `Evade()` when `met.evade_rejections["none"]` is empty. Read [`met.party_surprised`][osrlib.crawl.views.EncounterView.party_surprised] and [`met.monsters_surprised`][osrlib.crawl.views.EncounterView.monsters_surprised] for the surprise that still affects this choice, even after reconnecting.

- If only the monsters are surprised, run before they recover to get away automatically.
- If only the party is surprised, it has a 10% chance to evade pursuers in forest or jungle and no chance elsewhere. Against attackers in that cover, use the first order to run. Spending a round on another order gives the attackers their free round and the order has no effect.
- If both sides or neither side are surprised, the odds depend on numbers, speed and cover. Only the referee sees the exact chance because it can reveal the pursuers' speed.

Three hours north of Alder, the party spots two hostile wereboars 150 yards away. With seed 1188 the party slips away and finishes the march.

```python
from osrlib.core.character import CHARACTER_CREATION_STREAM
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, AdventurePlacement, Setting, SettingTown, TownSpec
from osrlib.crawl.commands import Evade, SetOut, Travel
from osrlib.crawl.party import Party
from osrlib.crawl.party_generation import generate_party
from osrlib.crawl.region import RegionSpec, RouteSpec
from osrlib.crawl.session import GameSession

alder = TownSpec(name="Alder")
trail = RouteSpec(kind="trail", path=("0103", "0102", "0101"))
vale = Setting(
    id="vale",
    name="The Vale",
    region=RegionSpec(rows=("P", "P", "P"), legend={"P": "clear"}, routes=(trail,)),
    towns=(SettingTown(id="alder", at="0103", town=alder),),
)
walk = Adventure(name="Outside Alder", town=alder, setting=vale, placement=AdventurePlacement(town="alder"))
rules = Ruleset(encumbrance="none")
stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
party = Party(members=list(generate_party(count=4, ruleset=rules, stream=stream).characters))
game = GameSession.new(party, walk, seed=1188, ruleset=rules)


def send(command):
    result = game.execute(command)
    assert result.accepted, result.rejections
    return game.view("player")


send(SetOut())
north = Travel(direction="north")
send(north)
view = send(north)
assert view.mode == "encounter"
group = view.encounter.groups[0]
print(group.count, group.label_plural, group.distance_feet, view.encounter.stance)
# 2 wereboars 450 hostile

assert not view.encounter.evade_rejections["none"]
view = send(Evade())
print(view.mode, view.travel.at, view.travel.crossed_percent)
# traveling 0102 50
view = send(north)
print(view.travel.at)
# 0101
```

### Decide whether to keep running

**Each failed evasion costs a day.** The party runs for 24 hours, eats as usual, gets no sleep and uses up its march. No other wandering group interrupts the chase. The party runs in a random direction to an adjacent hex if it can. The players know the direction even if they're lost. Refresh the chart and check the mode again.

Read [`FlightEvent`][osrlib.crawl.events.FlightEvent] at the end of each full day of flight. Faster pursuers have a 50% chance of catching the party. Others can't close the gap while the party runs.

| Code | What the players can do |
| --- | --- |
| `encounter.flight.pursued` | Try `Evade()` again or stop and face the pursuers at the new distance. Spending a round, even on `Wait()`, means stopping. |
| `encounter.flight.caught` | The pursuers are 5 feet away. Try to talk or fight. With tactical combat enabled, the fight can start on the grid. The party can't evade again while those monsters threaten it. |
| `encounter.flight.sheltered` | The party reached a town hex and the chase ended. Send `EnterTown()` to go inside. |

Before sending an order during a chase, check whether its `command_type` appears in [`met.round_commands`][osrlib.crawl.views.EncounterView.round_commands]. Those orders cost time and stop the flight. For example, `ready_item` appears only when readying takes an action. Choosing `engage_battle` stops the flight immediately by starting a battle.

If the last pursuer dies partway through the day, the chase ends on the current hex without a `FlightEvent`, and the hours the party ran count toward its march. After a full day's flight, [rest before marching again](#camp-or-force-the-march). Scattering food or coins won't distract pursuers outdoors.

## Fight in the open

A referee or an adventure trigger can start an encounter on the party's current hex. In `traveling` mode, send [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] for monsters or [`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty] for adventurers. Give the distance in feet. For example, `SpawnNpcParty(party_kind="basic", count_fixed=2, distance_feet=240)` puts two adventurers 80 yards away. Set `stance="attacks"` on `SpawnMonsters` to start a battle immediately. Only `SpawnMonsters` can bring reinforcements into an open encounter or battle, and it can't add them during a chase.

Check the mode after every command. In `encounter`, the party can talk or send [`EngageBattle`][osrlib.crawl.commands.EngageBattle]. Attackers can start a battle before the party gives an order.

- In `battle`, send one [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] per round. With the default `combat_mode="abstract"`, the whole battle plays out this way.
- With `combat_mode="tactical"`, the fight [moves to a grid](tactical-combat.md#switch-to-the-grid-on-a-hex) as soon as a group willing to fight comes within 120 feet of a living member. A fight that starts that close can go straight to `tactical`. Use the [tactical turn loop](tactical-combat.md#build-a-turn-loop-from-the-previews) from then on.

After a win, play resumes in `traveling` on the same hex. Look in [the pile here](#leave-things-on-a-hex) for treasure the slain carried.

### Escape from battle

A formation retreat in `battle` or [leaving the field by an exit](tactical-combat.md#leave-the-battle-by-an-exit) in `tactical` gives the party another chance to escape, even after capture. Read the events after `battle.ended.fled` in the same command. The monsters count as attackers, so you might see `encounter.stance.changed`. Surprise no longer applies. Groups still approaching or waiting to enter can pursue too.

1. If nobody pursues, the party gets away without a roll. Otherwise the game rolls for wilderness evasion. Only the referee sees `encounter.evasion.rolled`. If the party gets away, `encounter.evasion.succeeded` ends the encounter on this hex.
2. If the roll fails, `encounter.evasion.pursuit` starts [a day of flight](#decide-whether-to-keep-running). The party runs in a random direction regardless of which edge it crossed. Only the referee sees `encounter.flight.rolled`, which includes the direction and any roll for faster pursuers to catch up. Refresh the chart and check the mode again. The party leaves the treasure of slain monsters behind.

### Close with an orc on the road

An orc attacks outside Alder. Both sides move 120 feet per round, so the gap falls from 420 feet to 180 in the first round. In the second round they stop 120 feet apart. Each member can now move 40 feet per round on the grid. The first round you declare there is round 3.

Read `member_distance_feet` to see how close each member is to the orc. The group's `distance_feet` in an abstract battle measures from the party's starting line. On the grid, the player view shows the [distance to the nearest visible monster](views-and-visibility.md#distances-on-a-hex) in the group.

```python
from osrlib.core.character import CHARACTER_CREATION_STREAM
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, AdventurePlacement, Setting, SettingTown, TownSpec
from osrlib.crawl.commands import (
    BattleDeclaration,
    DeclareTacticalRound,
    ResolveBattleRound,
    SetOut,
    SpawnMonsters,
)
from osrlib.crawl.party import Party
from osrlib.crawl.party_generation import generate_party
from osrlib.crawl.region import RegionSpec
from osrlib.crawl.session import GameSession

alder = TownSpec(name="Alder")
vale = Setting(
    id="vale",
    name="The Vale",
    region=RegionSpec(rows=("P", "P"), legend={"P": "clear"}),
    towns=(SettingTown(id="alder", at="0101", town=alder),),
)
road = Adventure(name="Outside Alder", town=alder, setting=vale, placement=AdventurePlacement(town="alder"))
rules = Ruleset(combat_mode="tactical", encumbrance="none")
stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
party = Party(members=list(generate_party(count=4, ruleset=rules, stream=stream).characters))
game = GameSession.new(party, road, seed=3, ruleset=rules)


def send(command):
    result = game.execute(command)
    assert result.accepted, result.rejections
    return game.view("player")


send(SetOut())
view = send(
    SpawnMonsters(template_id="orc", count_fixed=1, distance_feet=420, stance="attacks", party_aware=True, aware=True)
)
print(view.mode, view.encounter.groups[0].distance_feet, view.party[0].encounter_rate_feet)
# battle 420 120

while view.mode == "battle":
    group = view.encounter.groups[0]
    orders = tuple(
        BattleDeclaration(character_id=who, action="move", move="close", target_group_id=group.id)
        for who in view.encounter.declarers
    )
    view = send(ResolveBattleRound(declarations=orders))

    if view.mode == "battle":
        assert min(abs(feet) for feet in view.encounter.groups[0].member_distance_feet.values()) == 180

assert view.mode == "tactical" and view.encounter.in_battle
print(view.mode, view.encounter.groups[0].distance_feet, view.party[0].encounter_rate_feet)
# tactical 120 40
assert not view.encounter.tactical.round_open
view = send(DeclareTacticalRound())
print(view.encounter.tactical.round)
# 3
```

### Shoot a short bow at 150 yards

Hild sees a goblin as she leaves Alder. A short bow reaches 450 feet while the fight is abstract, so Hild can shoot before the grid opens. Compare the group's distance directly with the bow's long range in the player view. With this seed, Hild hits on the first shot and finds nine electrum pieces.

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, AdventurePlacement, Setting, SettingTown, TownSpec
from osrlib.crawl.commands import (
    BattleDeclaration,
    EngageBattle,
    EquipItem,
    GrantItem,
    ResolveBattleRound,
    SessionMode,
    SetOut,
    SpawnMonsters,
)
from osrlib.crawl.party import Party
from osrlib.crawl.region import RegionSpec
from osrlib.crawl.session import GameSession

alder = TownSpec(name="Alder")
road = Adventure(
    name="The road north",
    town=alder,
    setting=Setting(
        id="vale",
        name="The Vale",
        region=RegionSpec(rows=("P", "P"), legend={"P": "clear"}),
        towns=(SettingTown(id="alder", at="0102", town=alder),),
    ),
    placement=AdventurePlacement(town="alder"),
)
rules = Ruleset(combat_mode="tactical", encumbrance="none")
archer = create_character(
    name="Hild",
    class_id="fighter",
    alignment=Alignment.LAWFUL,
    ruleset=rules,
    stream=RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM),
).character
game = GameSession.new(Party(members=[archer]), road, ruleset=rules, seed=3)


def send(command):
    result = game.execute(command)
    assert result.accepted, result.rejections


send(GrantItem(character_id=archer.id, item_id="short_bow"))
send(GrantItem(character_id=archer.id, item_id="arrows"))
send(EquipItem(character_id=archer.id, item_id="short_bow"))
send(SetOut())
send(
    SpawnMonsters(
        template_id="goblin",
        count_fixed=1,
        hit_points=(1,),
        distance_feet=450,
        stance="indifferent",
        aware=True,
        party_aware=True,
    )
)
assert game.mode is SessionMode.ENCOUNTER
send(EngageBattle())

view = game.view("player")
assert view.mode == "battle"
group = view.encounter.groups[0]
bow = view.party[0].inventory["wielded"][0]["template"]
assert group.distance_feet == bow["missile_ranges"]["long"]["max_feet"] == 450
shot = BattleDeclaration(character_id=archer.id, action="attack", target_group_id=group.id)
send(ResolveBattleRound(declarations=(shot,)))
print(game.mode.value, game.view("player").piles["pile"].coins.ep)
# traveling 9
```

### Read distances in feet

Use the [rates and ranges in the views](views-and-visibility.md#distances-on-a-hex) directly. Until the grid opens on a hex, the game triples movement rates, missile ranges and spell ranges given in feet. On the grid, both sides use dungeon distances. A dungeon level open to the sky uses dungeon distances throughout.

| Measure | On a hex before the grid opens | On the grid |
| --- | --- | --- |
| Movement at a base rate of 120 feet | 120 feet per round | 40 feet per round (8 straight steps) |
| Short bow at long range | Up to 450 feet | Up to 150 feet |
| *Fire ball* | 720 feet | 240 feet |

A shot can change range bands even as the target gets closer. A short bow shoots at short range at 125 feet before the switch and at long range at 120 feet on the grid. Areas stay the same size, so a *fire ball* still has a 20-foot radius. Ranges already in yards convert to feet only once. Melee attacks and touch spells reach 5 feet, or an adjacent square on the grid. The [marching pace](#read-the-end-of-a-march) still depends on the base rate.

## Leave things on a hex

If the party needs to travel light, use [`DropItems`][osrlib.crawl.commands.DropItems] to leave gear or treasure on the current hex. Anything the party drops joins the same pile as treasure left by slain monsters. A pile outside the mine at Crow Tor stays outside, even when the party steps into the entrance.

Mark each address in [`travel.chart.piles`][osrlib.crawl.views.ChartView.piles] on the map. While the party is lost, these markers show where it believes it left the goods. For the contents of the pile here, check `game.view("player").piles.get("pile")` while outdoors.

Dropping goods takes no time. [`TakeTreasure(feature_id="pile")`][osrlib.crawl.commands.TakeTreasure] takes one turn and leaves behind anything that won't fit. The party can come back for the rest on another trip. [Treasure earns XP only once](../adaptations.md#what-the-party-picks-up-again). With awards on return, a find left here still counts when the party brings it home.

If everyone falls on the road, [`CarryOn`][osrlib.crawl.commands.CarryOn] adds any items an unfinished adventure needs to the pile where the party fell. The rest of what the fallen carried is lost. The new party [starts in town](carrying-a-party.md#decide-when-to-hand-off) and can return for the required items.

If `CarryOn` corrects the fallen party's chart, `BearingsFoundEvent` has `reason="fall"`. Its `at` gives the hex where the party fell outdoors or where it went underground. Use `travel.at` for the new party's marker.

## Enter a dungeon or a town

Use [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] on the entrance hex. A hidden entrance, a distant dungeon, and an unknown ID all give `travel.site.none_here`. Use [`LeaveDungeon`][osrlib.crawl.commands.LeaveDungeon] at an entrance cell to step outside. Both commands take no travel time and leave the trip open.

A tunnel into another placed dungeon changes the exit hex to that dungeon's site. An unplaced dungeon leaves the exit hex unchanged. The marker stays where the players think they went in until the party emerges. Coming out on a different hex restores bearings. Returning to the same hex can leave the party lost.

Send [`EnterTown`][osrlib.crawl.commands.EnterTown] on the town's hex to settle the trip and award XP under the default rules. Pay unsettled retainers before setting out again. With [`winning_town="any"`](ruleset-options.md#documented-adaptations), the example ends in victory at Bell. Stop there instead of sending `SetOut`.

To [switch adventures on the road](campaigns.md#play-on-a-map), send [`LeaveAdventure`][osrlib.crawl.commands.LeaveAdventure] in `traveling`, close the run, and open the next adventure. The trip stays open, including the time marched and progress across the current hex. On a return visit, send [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure] first. Read the new travel view before offering a move. A new guide can restore the party's bearings, and `travel.entrances` lists only sites in the active adventure even when the chart shows others. Without a campaign, [hand off the party and map state](carrying-a-party.md#continue-on-the-same-map).

Winning on the road or underground settles the trip. The next game opens a fresh trip outdoors. If the party won after taking a tunnel to another site, the campaign chart still shows the entrance where the party went underground. The players learn where they emerged when the next game opens.

In a game without a map, send `EnterDungeon` from town and `TravelToTown` at the dungeon entrance. Only that route uses `TownSpec.travel_turns`.

# Overland travel

The party leaves Alder at 8 in the morning, reaches the mine at Crow Tor by 4, and camps outside. Next day the players have a choice. They can stop in Bell or push on along the King's Road to Alder. **Entering either town settles the trip.** Under the default rules the party must return to Alder to win.

## Start a game on a map

Pass a [setting and placement](settings-and-hex-maps.md) together to [`GameSession.new`][osrlib.crawl.session.GameSession.new]. They override any pair bundled with the adventure. Omit both to use the bundled pair. Passing just one raises `ValueError`, even in [`GameSession.check_new`][osrlib.crawl.session.GameSession.check_new].

The example uses the Ashvale from the settings guide and adds one objective to *The Mine at Crow Tor*. The party must enter the mine and return home. Register [`Interpreter`][osrlib.crawl.interpreter.Interpreter] so entering the mine counts toward the quest. Set `encumbrance="none"` so everyone has a base movement rate of 120 feet regardless of armour.

## Walk from Alder to the mine and back

Run the whole block with osrlib 3.2. The `send` helper checks every command. The `march` helper checks how each march ended, since an accepted command can leave the party partway across a hex.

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
| `travel.march.arrived` | Read the following [`HexEnteredEvent`][osrlib.crawl.events.HexEnteredEvent] for the address, terrain, and place name. Choose another direction or enter a site or town here. |
| `travel.march.spent` | The party used the remaining time without reaching the next hex. Camp or extend the march if you can. |
| `travel.march.stopped` | Check the events and refresh the player view. A member may have died or the party may be unable to walk. |

A refusal such as `travel.day.spent` costs no time. It means the party had already reached the limit for that order. [Other travel refusals](../reference/rejection-codes.md) cover water, the map edge, and missing entrances.

The slowest member sets the pace. The time depends on the **hex the party leaves**. At a base rate of 120 feet, it takes two hours to leave clear ground, three hours to leave the hills at Crow Tor, and an hour and 20 minutes to follow each stretch of the King's Road. A road replaces the terrain cost. Progress counts even if the party changes direction.

## Camp or force the march

A normal march lasts up to eight hours. Start a new marching day after **both** a dawn and a completed night's or day's [`Rest`][osrlib.crawl.commands.Rest] since the first march of the current day. The party can rest anywhere. Camping with `Rest(kind="night")` lasts until dawn or for eight hours, whichever takes longer. Get `view = game.view("player")` and check `view.rests` for the end time and `view.supplies` for food and water.

Entering Bell closes the first trip but leaves only three hours to march that day. From Bell, alternate southwest and northwest to follow the road west. The first two stretches of road take two hours and 40 minutes. The party spends the last 20 minutes on the third stretch. It can camp there, or send `forced=True` on each order that needs time beyond the eighth hour, up to 12 hours total.

Marching past eight hours or sleeping after six days of marching brings a [`RestOwedEvent`][osrlib.crawl.events.RestOwedEvent] with `travel.rest.owed`. The party can finish today's forced march and march normally on later days. Until it completes `Rest(kind="day")`, members take −1 on attack and damage rolls and the party can't force another day's march. The penalty applies once. A full day's rest lifts it (`travel.rest.taken`).

## Fight in the open

A referee or an adventure trigger can start an encounter on the party's current hex. In `traveling` mode, send [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] for monsters or [`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty] for adventurers. Give the distance in feet. For example, `SpawnNpcParty(party_kind="basic", count_fixed=2, distance_feet=240)` puts two adventurers 80 yards away. Only `SpawnMonsters` can also bring reinforcements into an open encounter or battle.

Check the mode after the command. In `encounter`, the party can talk or send [`EngageBattle`][osrlib.crawl.commands.EngageBattle]. If the monsters attack, the game can go straight to `battle`. **Battles on a hex are always abstract**, even with `combat_mode="tactical"`. Send one [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] per round. When the party wins, play resumes in `traveling` on the same hex. Look in [the pile here](#leave-things-on-a-hex) for treasure the slain carried.

### Shoot a short bow at 150 yards

Hild sees a goblin as she leaves Alder. A short bow reaches 150 feet in a dungeon and 450 feet in the open. Compare the group's distance directly with the bow's long range in the player view. With this seed, Hild hits on the first shot and finds nine electrum pieces.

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

Use the [ranges and movement rates in the views](views-and-visibility.md#distances-on-a-hex) as they are. On a wilderness hex, osrlib triples encounter movement and missile and spell ranges. An archer who normally moves 40 feet per round can move 120. The [marching pace](#read-the-end-of-a-march) still depends on the base rate.

Areas stay the same size. A *fire ball* reaches 720 feet and still has a 20-foot radius. Melee attacks and touch spells still reach 5 feet. A dungeon level open to the sky uses dungeon distances, even in daylight.

## Leave things on a hex

If the party needs to travel light, use [`DropItems`][osrlib.crawl.commands.DropItems] to leave gear or treasure on the current hex. Anything the party drops joins the same pile as treasure left by slain monsters. A pile outside the mine at Crow Tor stays outside, even when the party steps into the entrance.

While traveling, check `game.view("player").piles.get("pile")` for the pile here. Dropping goods takes no time. [`TakeTreasure(feature_id="pile")`][osrlib.crawl.commands.TakeTreasure] takes one turn and leaves behind anything that won't fit. The party can come back for the rest on another trip. [Treasure earns XP only once](../adaptations.md#what-the-party-picks-up-again). With awards on return, a find left here still counts when the party brings it home.

If everyone falls on the road, [`CarryOn`][osrlib.crawl.commands.CarryOn] adds any items an unfinished adventure needs to the pile where the party fell. The rest of what the fallen carried is lost. The new party [starts in town](carrying-a-party.md#decide-when-to-hand-off) and can return for them.

## Enter a dungeon or a town

Use [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] on the entrance hex. A hidden entrance, a distant dungeon, and an unknown ID all give `travel.site.none_here`. Use [`LeaveDungeon`][osrlib.crawl.commands.LeaveDungeon] at an entrance cell to step outside. Both commands take no travel time and leave the trip open. A tunnel into another placed dungeon changes the exit hex to that dungeon's site. An unplaced dungeon leaves the hex unchanged.

Send [`EnterTown`][osrlib.crawl.commands.EnterTown] on the town's hex to settle the trip and award XP under the default rules. Pay unsettled retainers before setting out again. With [`winning_town="any"`](ruleset-options.md#documented-adaptations), the example ends in victory at Bell. Stop there instead of sending `SetOut`. To leave an adventure on the road and continue the trip in another, [hand off the party and map state](carrying-a-party.md).

In a game without a map, send `EnterDungeon` from town and `TravelToTown` at the dungeon entrance. Only that route uses `TownSpec.travel_turns`.

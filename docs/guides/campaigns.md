# Campaigns

Use a [`Campaign`][osrlib.crawl.campaign.Campaign] in osrlib 3.1 or later to track one party's progress across adventures. Give each adventure a **key**, a short name such as `mines`. Open a game by key and close it when play ends. From 3.2, you can [play on one map](#play-on-a-map) and walk from one adventure to the next.

If you've already played a standalone game, [turn the finished game into a campaign](#turn-a-finished-game-into-a-campaign) to return to the same adventure. To take only the party to another adventure, [hand it off](carrying-a-party.md).

## Decide what to save

A **run** is one game in the campaign's history. Start a run with [`campaign.open`][osrlib.crawl.campaign.Campaign.open] and close or abandon it when you're done. Only one run can be open at a time. While it's open, store two documents.

| Document | When to save | What you can recover |
| --- | --- | --- |
| [`save_campaign(campaign)`][osrlib.persistence.save_campaign] | After setup and each campaign change, including immediately after `open`, `close`, or `abandon`. | The ruleset, prepared adventures, and run history, including which run is open. The party, towns, chart, shared flags, and adventure progress reflect the last hand-off. |
| [`save_game(game)`][osrlib.persistence.save_game] | When the run opens and between commands, as often as you want. Save the ending too if you want a replay. | The live [`GameSession`][osrlib.crawl.session.GameSession], including progress since the run opened, random streams, and logs. |

Keep both documents on the server or with the referee because they contain secrets. Find the game save by campaign ID and [`campaign.open_run.number`][osrlib.crawl.campaign.CampaignRun.number].

Leave the run open when players stop for the evening. Resume with [`load_campaign`][osrlib.persistence.load_campaign] and [`load_game`][osrlib.persistence.load_game]. Register your [listeners](listeners-and-flags.md) and custom monster policies again before the next command. After you close the run and save the campaign, you need only the campaign document to play on.

A campaign can include up to [100 adventures][osrlib.persistence.MAX_CAMPAIGN_ADVENTURES]. If [`load_campaign`][osrlib.persistence.load_campaign] raises [`ContentValidationError`][osrlib.errors.ContentValidationError], check the message for inconsistent data or a limit and recover a valid copy. A [`SaveVersionError`][osrlib.errors.SaveVersionError] means you need a newer osrlib.

## Play two adventures

This campaign has no map, so each adventure has a separate town. The players pause at the entrance to the Salt Mines. When they resume, they return to Clayford and leave the mines unfinished. In Hollin, they win their second adventure by scouting the barrow and reporting back.

1. Give [`Campaign.start`][osrlib.crawl.campaign.Campaign.start] an ID unique among your campaigns. It copies the characters. The first adventure sets their starting hour.
2. Call [`add_adventure`][osrlib.crawl.campaign.Campaign.add_adventure] with a unique key for each adventure and its town. Use 1 to 40 lowercase ASCII letters, digits, hyphens, or underscores, starting with a letter or digit.
3. Open the first game with a seed, then send commands to that game. The trip to the mines takes 180 rounds. The campaign clock stays at zero until the hand-off.
4. Once `game.mode.terminal` is true and play is over, pass the game to [`close`][osrlib.crawl.campaign.Campaign.close]. The next run starts in its own town at the same round and hour. The party's effects, belongings, debts, and ID counters go with it. Clayford's ill will stays in Clayford.

```python
import json

from osrlib.core.character import CHARACTER_CREATION_STREAM
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import TownSpec
from osrlib.crawl.campaign import Campaign
from osrlib.crawl.commands import EnterDungeon, LeaveAdventure, SetHiringIllWill, TravelToTown
from osrlib.crawl.generation import generate_adventure
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.party import Party
from osrlib.crawl.party_generation import generate_party
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.triggers import DungeonEnteredPattern
from osrlib.persistence import load_campaign, load_game, save_campaign, save_game

rules = Ruleset()
stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
rolled = generate_party(count=4, ruleset=rules, stream=stream)
party = Party(members=list(rolled.characters))
campaign = Campaign.start("The Salt Road", party, id="road-31", ruleset=rules)

clayford = TownSpec(name="Clayford", travel_turns={"dungeon": 3})
mines = generate_adventure(name="Salt Mines", town=clayford, seed=11).adventure
barrow = generate_adventure(name="The Barrow", town=TownSpec(name="Hollin"), seed=2026).adventure
enter = TriggerClause(pattern=DungeonEnteredPattern(dungeon_id="dungeon"))
scout = QuestSpec(
    id="scout",
    name="Scout the barrow and report back",
    objectives=(ObjectiveSpec(id="enter", name="Find the entrance", when=enter),),
    concludes_adventure=True,
)
campaign.add_adventure(mines, key="mines")
campaign.add_adventure(barrow.model_copy(update={"quests": (scout,)}), key="barrow")

# Save the campaign as soon as the run opens.
assert campaign.check_open("mines", seed=17) == ()
game = campaign.open("mines", seed=17)
campaign_json = json.dumps(save_campaign(campaign))
game_json = json.dumps(save_game(game))
game.register_listener(Interpreter(game))
for order in (SetHiringIllWill(ill_will=True), EnterDungeon(dungeon_id="dungeon")):
    result = game.execute(order)
    assert result.accepted, result.rejections
game_json = json.dumps(save_game(game))

# Resume the same run after a break.
campaign = load_campaign(json.loads(campaign_json))
game = load_game(json.loads(game_json))
game.register_listener(Interpreter(game))
print(campaign.open_run.key, game.mode.value, campaign.party_state.clock.rounds, game.clock.rounds)
# mines exploring 0 180
for order in (TravelToTown(), LeaveAdventure()):
    result = game.execute(order)
    assert result.accepted, result.rejections
assert campaign.check_close(game) == ()
campaign.close(game)
campaign_json = json.dumps(save_campaign(campaign))

# Start the second run in Hollin.
campaign = load_campaign(json.loads(campaign_json))
game = campaign.open("barrow", seed=18)
campaign_json = json.dumps(save_campaign(campaign))
game_json = json.dumps(save_game(game))
game.register_listener(Interpreter(game))
print(campaign.runs[0].closed_round, game.clock.rounds)
# 360 360
print(game.setting_state.towns["mines"].ill_will, game.hiring.ill_will)
# True False
for order in (EnterDungeon(dungeon_id="dungeon"), TravelToTown()):
    result = game.execute(order)
    assert result.accepted, result.rejections
assert campaign.check_close(game) == ()
campaign.close(game)
campaign_json = json.dumps(save_campaign(campaign))
print([(run.key, run.outcome) for run in campaign.runs])
# [('mines', 'left'), ('barrow', 'won')]
print([entry.status for entry in campaign.adventures])
# ['unfinished', 'won']
```

Between runs you can assign a new [`Ruleset`][osrlib.core.ruleset.Ruleset] to `campaign.ruleset`. Leave `xp_award_timing` and `deprivation_penalties` unchanged. Assignment doesn't convert the party's records, so a change can cost the party treasure experience, pay it twice or leave a character with an attack penalty after eating and drinking. Assigning a ruleset while a run is open raises `ValueError` with `campaign.run.open`. If you play without a map, you can charge travel time between towns by sending [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime] once the next game is in `town`.

## Play on a map

The party leaves Alder and lights a beacon at the ford. The players switch adventures there and walk on to Bell. When they arrive, the market is empty and the old shelter is open.

Use osrlib 3.2 or later. Choose one [setting](settings-and-hex-maps.md) when you call `Campaign.start`. You can't add or replace it later. The party starts in the first adventure's home town. **Switching adventures takes no time and doesn't move the party to the next home town.** Play out the rest of the trip in the next game.

### Place the adventures

Give each adventure a key for its progress and an [`AdventurePlacement`][osrlib.crawl.adventure.AdventurePlacement] for its home town and dungeon entrances. You can use published adventures unchanged. The campaign stores a copy with its setting and the placement you chose.

- Pass `placement` to `add_adventure`, or add an adventure without a map and call [`place_adventure`][osrlib.crawl.campaign.Campaign.place_adventure] before opening it. You can change the placement until the first successful `open`. Even [abandoning](#recover-when-the-game-save-is-lost) that run leaves the placement fixed.
- If the adventure bundles the same setting, `add_adventure` uses its placement by default. If it bundles a different setting, supply a replacement placement when you add it. A campaign without a setting refuses both bundled maps and explicit placements.

### Walk from Alder to Bell

Run the whole block to play both adventures on [the Ashvale](settings-and-hex-maps.md#validate-and-save-the-ashvale). The King's Road crosses the River Ash at `0303`, halfway to Bell. Both adventures [share a flag](gates-triggers-quests.md#share-a-flag-between-adventures) through their placements. The referee records the party's signal by setting `beacon_lit` in *The River Watch*. Bell's description depends on `bell_warned` in the setting. In *The Siege*, the same signal reveals the shelter through `alarm`.

```python
from osrlib.core.character import CHARACTER_CREATION_STREAM
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, AdventurePlacement, Setting, SettingTown, SitePlacement, TownSpec
from osrlib.crawl.campaign import Campaign
from osrlib.crawl.commands import EnterDungeon, EnterTown, LeaveAdventure, LeaveDungeon, SetFlag, SetOut, Travel
from osrlib.crawl.dungeon import DescriptionVariant, DungeonSpec, LevelSpec
from osrlib.crawl.gates import FlagEqualsCondition
from osrlib.crawl.party import Party
from osrlib.crawl.party_generation import generate_party
from osrlib.crawl.region import HexSpec, RegionSpec, RouteSpec, ZoneSpec
from osrlib.persistence import load_campaign, save_campaign

road = RouteSpec(kind="road", name="The King's Road", path=("0103", "0203", "0303", "0403", "0503"))
river = RouteSpec(kind="river", name="River Ash", path=("0301", "0302", "0303"))
region = RegionSpec(
    rows=("FFPHH", "FPPPH", "PPPPP"),
    legend={"F": "forest", "P": "clear", "H": "hills"},
    routes=(road, river),
    places=(HexSpec(at="0401", name="Crow Tor", landmark_range=2),),
    zones=(
        ZoneSpec(id="old-wood", hexes=("0101", "0201", "0102"), chance_in_six=3),
        ZoneSpec(id="patrol", hexes=road.path, chance_in_six=0),
    ),
    charted=road.path,
)
alarm = DescriptionVariant(
    condition=FlagEqualsCondition(key="bell_warned", value=True),
    text="The market is empty. The watch has opened the old shelter.",
)
bell = TownSpec(name="Bell", description="Stalls fill the market square.", description_when=(alarm,))
vale = Setting(
    id="ashvale",
    name="The Ashvale",
    region=region,
    towns=(
        SettingTown(id="alder", at="0103", town=TownSpec(name="Alder")),
        SettingTown(id="bell", at="0503", town=bell),
    ),
)

level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
tower = DungeonSpec(id="tower", name="Signal Tower", levels=(level,))
shelter = DungeonSpec(id="shelter", name="Old Shelter", levels=(level,))
watch = Adventure(name="The River Watch", town=TownSpec(name="Ford"), dungeons=(tower,))
siege = Adventure(name="The Siege", town=TownSpec(name="Highgate"), dungeons=(shelter,))

rules = Ruleset(encumbrance="none")
stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
party = Party(members=list(generate_party(count=4, ruleset=rules, stream=stream).characters))
campaign = Campaign.start("The Ashvale", party, id="vale-32", ruleset=rules, setting=vale)
ford = AdventurePlacement(
    town="alder",
    dungeons={"tower": SitePlacement(at="0303", charted=False)},
    flags={"beacon_lit": "bell_warned"},
)
campaign.add_adventure(watch, key="watch", placement=ford)
campaign.add_adventure(siege, key="siege")
open_shelter = FlagEqualsCondition(key="alarm", value=True)
gates = AdventurePlacement(
    town="bell",
    dungeons={"shelter": SitePlacement(at="0503", shown_when=open_shelter)},
    flags={"alarm": "bell_warned"},
)
campaign.place_adventure("siege", gates)


def play(game, *orders):
    for order in orders:
        result = game.execute(order)
        assert result.accepted, result.rejections


# Reach the tower at the ford. Light the beacon inside the tower.
first = campaign.open("watch", seed=17)
east = (Travel(direction="southeast"), Travel(direction="northeast"))
play(first, SetOut(), *east, EnterDungeon(dungeon_id="tower"))
play(first, SetFlag(key="beacon_lit", value=True), LeaveDungeon(), LeaveAdventure())
campaign.close(first)
campaign = load_campaign(save_campaign(campaign))
view = campaign.view("player")
print(view.at, [site.name for site in view.chart.sites])
# 0303 ['Signal Tower']

# Continue the same trip from the tower to Bell.
second = campaign.open("siege", seed=18)
player = second.view("player")
assert second.flags["alarm"] is True
print(player.travel.at, player.expedition_open)
# 0303 True
print([(site.adventure, site.name) for site in player.travel.chart.sites])
# [('watch', 'Signal Tower'), ('siege', 'Old Shelter')]
play(second, *east, EnterTown())
print(second.view("player").town_description)
# The market is empty. The watch has opened the old shelter.
play(second, LeaveAdventure())
campaign.close(second)
assert campaign.party_state.expedition is None
print(campaign.view("player").town_id)
# bell
```

Send [`LeaveAdventure`][osrlib.crawl.commands.LeaveAdventure] on the road, then call `close` to end the run. The campaign save includes the open trip and the tower the party discovered. The next game starts in `traveling` at `0303`. Entering Bell settles the whole trip. Under the default rules, new treasure the party brings back from either adventure counts toward the award.

The chart shows known entrances from both adventures. Use [`site.adventure`][osrlib.crawl.views.SiteView.adventure] to offer a switch. The party can enter the tower again only while playing `watch`. To go back, leave the current adventure, close the run, and [reopen the other adventure](#return-to-an-adventure) by key.

## Show the campaign to players

Send players [`campaign.view(Visibility.PLAYER)`][osrlib.crawl.campaign.Campaign.view] between games. The history includes any open run, but the [party summary](views-and-visibility.md#show-a-party-between-games) and clock reflect the last hand-off or the start of the campaign. If `view.run_open` is true, use [`game.view(Visibility.PLAYER)`][osrlib.crawl.session.GameSession.view] for live play.

On a map, draw [`view.chart`][osrlib.crawl.views.CampaignView.chart] and place the party at `view.at` once it has a position. The chart includes discoveries the party made while lost. Use `view.town_id` to tell whether the party stopped inside a town. Standing on its hex still leaves the party outside.

Kell stays in Clayford while the others visit Hollin. Only adventures the party has opened appear, so the Old Keep stays hidden. The summary shows each run's opening day, counting from day 1 with 360 rounds per hour.

```python
from osrlib.core.character import CHARACTER_CREATION_STREAM
from osrlib.core.events import Visibility
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import TownSpec
from osrlib.crawl.campaign import Campaign
from osrlib.crawl.commands import AdvanceTime, LeaveAdventure, LeaveBehind
from osrlib.crawl.generation import generate_adventure
from osrlib.crawl.party import Party
from osrlib.crawl.party_generation import generate_party

stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
rolled = generate_party(count=3, ruleset=Ruleset(), stream=stream)
campaign = Campaign.start("The Salt Road", Party(members=list(rolled.characters)), id="road-35")
for key, name, town, seed in (
    ("mines", "Salt Mines", "Clayford", 11),
    ("barrow", "The Barrow", "Hollin", 2026),
    ("keep", "The Old Keep", "Fordham", 42),
):
    adventure = generate_adventure(name=name, town=TownSpec(name=town), seed=seed).adventure
    campaign.add_adventure(adventure, key=key)

game = campaign.open("mines", seed=17)
kell = game.view(Visibility.PLAYER).party[0]
for order in (LeaveBehind(character_id=kell.id), AdvanceTime(n=1, unit="day"), LeaveAdventure()):
    result = game.execute(order)
    assert result.accepted, result.rejections
campaign.close(game)
game = campaign.open("barrow", seed=18)
assert game.execute(LeaveAdventure()).accepted
campaign.close(game)

view = campaign.view(Visibility.PLAYER)
party = view.party
names = {member.id: member.name for member in (*party.members, *party.companions)}
lines = [view.name, "Party: " + ", ".join(names[key] for key in party.marching_order)]
lines.append("Away: " + (", ".join(member.name for member in party.away) or "nobody"))
for run in view.runs:
    day = 1 + (party.start_hour + run.opened_round // 360) // 24
    lines.append(f"Day {day} - {run.adventure_name} ({run.outcome or 'open'})")
options = [entry.name for entry in view.adventures if not campaign.check_open(entry.key, seed=19)]
lines.append("Next: " + (", ".join(options) or "none"))
print(*lines, sep="\n")
# The Salt Road
# Party: Maren, Aldith
# Away: Kell
# Day 1 - Salt Mines (left)
# Day 2 - The Barrow (left)
# Next: Salt Mines, The Barrow
```

Offer new adventures separately. For example, if [`campaign.check_open("keep", seed=19)`][osrlib.crawl.campaign.Campaign.check_open] returns an empty tuple on the server, ask players “Explore the Old Keep?” If they accept, call `campaign.open("keep", seed=19)`. Opening reveals the adventure permanently, even if you abandon the run. Its [status][osrlib.crawl.views.CampaignAdventureView.status] stays `"new"` until you close a run there.

## Return to an adventure

Reopen an adventure by key after closing a run there. The game starts in `returning` mode. Register your listeners, including the [`Interpreter`][osrlib.crawl.interpreter.Interpreter] for triggers and quests, then send [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure]. It's the only command you can send first, even if no time passed.

On a map, the party resumes at its current location, even if it left this adventure elsewhere. Check the mode after `ResumeAdventure`. The party might be on the road, in town, or already victorious if it returned to a [qualifying town](gates-triggers-quests.md#the-completion-rule-and-the-ending) with its quest complete.

After a day in Hollin, the party returns to Clayford and a trigger adds news to the journal.

```python
from osrlib.core.character import CHARACTER_CREATION_STREAM
from osrlib.core.events import Visibility
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import TownSpec
from osrlib.crawl.campaign import Campaign
from osrlib.crawl.commands import AdvanceTime, LeaveAdventure, ResumeAdventure
from osrlib.crawl.events import player_copy
from osrlib.crawl.generation import generate_adventure
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.party import Party
from osrlib.crawl.party_generation import generate_party
from osrlib.crawl.triggers import TimeElapsedPattern, TriggerSpec

stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
rolled = generate_party(count=4, ruleset=Ruleset(), stream=stream)
campaign = Campaign.start("The Salt Road", Party(members=list(rolled.characters)), id="road-33")
mines = generate_adventure(name="Salt Mines", town=TownSpec(name="Clayford"), seed=11).adventure
barrow = generate_adventure(name="The Barrow", town=TownSpec(name="Hollin"), seed=2026).adventure
news = TriggerSpec(
    id="flood",
    when=TimeElapsedPattern(turns=6),
    narrative=NarrativeBlock(journal="The miners say the lower shaft flooded."),
)
campaign.add_adventure(mines.model_copy(update={"triggers": (news,)}), key="mines")
campaign.add_adventure(barrow, key="barrow")
first = campaign.open("mines", seed=17)
assert first.execute(LeaveAdventure()).accepted
campaign.close(first)
second = campaign.open("barrow", seed=18)
assert second.execute(AdvanceTime(n=1, unit="day")).accepted
assert second.execute(LeaveAdventure()).accepted
campaign.close(second)

game = campaign.open("mines", seed=19)
assert game.mode.value == "returning"
game.register_listener(Interpreter(game))
result = game.execute(ResumeAdventure())
assert result.accepted, result.rejections
visible = [copy for event in result.events if (copy := player_copy(event)) is not None]
print(game.mode.value, visible[0].rounds_away)
# town 8640
print(game.view(Visibility.PLAYER).journal[-1].text)
# The miners say the lower shaft flooded.
```

The party's clock already includes the day in Hollin. `ResumeAdventure` takes no extra time.

- The party retains its map and quest progress. Dropped items stay where they fell. Time alone doesn't restock treasure or replace slain monsters. When the party next meets the survivors of a keyed encounter, each wounded survivor recovers 1d3 hit points per full day since the encounter ended, up to its maximum.
- Effects left on creatures and places run for the time away. A troll can regenerate, a light can burn out, and a spell with time left continues. Unwedged doors the party opened swing shut when it leaves the level. A *hold portal* that ran out while the party was away ends on return.
- The game reports [missed time marks](gates-triggers-quests.md#marks-missed-while-the-party-is-away) in order, including each one-time mark and only the latest occurrence of each repeating mark, dawn, and dusk.

Pass events through [`player_copy`][osrlib.crawl.events.player_copy] and show only the copies it returns. Players see [`AdventureResumedEvent`][osrlib.crawl.events.AdventureResumedEvent] with the rounds away. Only the referee sees events from the time away, even for a known light or door. Refresh the [player view](views-and-visibility.md) to show new journal entries. To keep the flood a surprise, set a hidden flag instead and reveal the damage at the shaft.

You can revisit a won adventure to collect treasure you left behind. You can't win it twice. Send `LeaveAdventure()` in town or on the road to end the visit. The run ends as `"left"` and the adventure stays `"won"`. For a fresh start, [add the adventure][osrlib.crawl.campaign.Campaign.add_adventure] under another key, such as `mines-2`. On a map, the new adventure still shares the towns and any flags you pair in its placement.

## Handle a refusal

To start with a finished game, call [`Campaign.check_from_game`][osrlib.crawl.campaign.Campaign.check_from_game] with the game and any replacement key or ruleset. For an existing campaign, call [`check_open`][osrlib.crawl.campaign.Campaign.check_open] with the key, seed, and optional player-handle key you plan to use. Call [`check_close`][osrlib.crawl.campaign.Campaign.check_close] with the game you want to close. These checks leave the campaign and game unchanged. An empty tuple means you can proceed. Otherwise, inspect each reason's `code` and `params`.

| Code | What to do |
| --- | --- |
| `campaign.game.in_campaign` | Close `params["run"]` in the campaign with ID `params["campaign"]`. If that campaign no longer exists, [start from the game's party alone](#start-from-a-hand-off). |
| `campaign.game.earlier_runs` | The game began as a return or includes towns, chart entries or travel notes from earlier games. Continue the adventures in `params["adventures"]` separately or [start with the party alone](#start-from-a-hand-off). |
| `campaign.game.inconsistent` | Read the `StartRefused` message from `Campaign.from_game`. Check for a malformed opening, conflicting state or a save limit. Restore an unedited save. |
| `campaign.ruleset.field_fixed` | Use the game's values for the rules in `params["fields"]`. |
| `session.start.setting_invalid` | Call [`validate_setting`][osrlib.crawl.adventure.validate_setting] for details. After settling any open trip, start with the party alone on a corrected map. |
| `session.hand_off.key_in_use` | Omit the replacement `key` or choose an unused one. |
| `campaign.adventure.unknown` | Check the spelling against `entry.key` in `campaign.adventures`. Add the adventure if it's missing. |
| `campaign.adventure.unplaced` | Call `campaign.place_adventure(params["key"], placement)` with a placement for this map, then check again. |
| `campaign.run.open` | Find the saved game for `params["run"]`. Resume it, close it if play has ended, or [abandon a lost game](#recover-when-the-game-save-is-lost). |
| `campaign.run.limit` | The history is full at `params["limit"]` runs (10,000 including abandoned runs). You can still save and read the campaign. |
| `campaign.over` | [Start a new campaign](#when-the-campaign-ends) with new characters. |
| `session.start.*` | Look up [the code and how to respond](carrying-a-party.md#handle-a-refusal). For `session.start.key_in_use`, choose another key. `add_adventure` raises `ValueError` if the party, a town, or an adventure state already uses the key in a qualified ID or if the key appears in `party_state.needed` or as a town in `party_state.away`. |
| `campaign.run.mismatch` | Check `campaign.open_run`. Load the game whose [opening](determinism-saves-replay.md#replay-a-save) matches the campaign ID and run number. The adventure, setting, and placement must match the campaign's copies. A game from a closed or abandoned run can't close another run. |
| `session.hand_off.still_playing` | In `returning`, register listeners and send `ResumeAdventure()` first. Continue play to a terminal mode. To leave voluntarily, [leave in town or on the road](carrying-a-party.md#decide-when-to-hand-off). |
| `campaign.party.can_carry_on` | [Choose who carries on](#when-the-campaign-ends) before closing the game or turning it into a campaign. |
| `session.hand_off.reserved_id` | The game uses a reserved ID. Preserve the game save. You can't transfer that progress. |

If you call `Campaign.from_game` or `open` directly, catch [`StartRefused`][osrlib.errors.StartRefused] and inspect its `rejections`. A refused `close` raises `ValueError`. A refusal leaves the game and any existing campaign unchanged. An invalid seed or a supplied player-handle key shorter than 32 bytes can raise `ValueError` even in `check_open`.

## When the campaign ends

**The campaign ends when you close a game with the party still fallen.** If everyone on a trip dies or turns to stone, you can [rescue a member who fell](sessions-commands-events.md#rescue-a-fallen-party) and resume the trip. Newcomers can help with the rescue but can't take over. If the rescue fails or the players decide against it, characters who [stayed in town](retainers-and-companions.md#leave-a-character-in-town) can continue the campaign.

During a rescue in town, `campaign.check_close(game)` returns `session.hand_off.still_playing`. Send `LeaveAdventure()` to give up and return to `game_over`.

If the party is still fallen at hand-off, `check_close` returns one `campaign.party.can_carry_on` refusal for each town with eligible characters. Each refusal lists the IDs of characters who can return as standing player characters in `params["characters"]`. On a map, `params["town"]` identifies the town. Offer each group separately. Choose at least one character from one group and send [`CarryOn`][osrlib.crawl.commands.CarryOn] before closing the game. The replay includes the choice and healing rolls.

Kell stays in Clayford. When Maren dies in the mines, Kell can go on alone.

```python
from osrlib.core.character import CHARACTER_CREATION_STREAM
from osrlib.core.events import Visibility
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import TownSpec
from osrlib.crawl.campaign import Campaign
from osrlib.crawl.commands import CarryOn, DamageMember, EnterDungeon, LeaveBehind
from osrlib.crawl.generation import generate_adventure
from osrlib.crawl.party import Party
from osrlib.crawl.party_generation import generate_party

stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
rolled = generate_party(count=2, ruleset=Ruleset(), stream=stream)
party = Party(members=list(rolled.characters))
mines = generate_adventure(name="Salt Mines", town=TownSpec(name="Clayford"), seed=11).adventure
campaign = Campaign.start("The Salt Road", party, id="road-34")
campaign.add_adventure(mines, key="mines")
game = campaign.open("mines", seed=17)
kell, maren = game.view(Visibility.PLAYER).party
for order in (
    LeaveBehind(character_id=kell.id),
    EnterDungeon(dungeon_id="dungeon"),
    DamageMember(character_id=maren.id, amount=maren.current_hp),
):
    result = game.execute(order)
    assert result.accepted, result.rejections

(reason,) = campaign.check_close(game)
assert reason.code == "campaign.party.can_carry_on"
assert kell.id in reason.params["characters"]
result = game.execute(CarryOn(character_ids=(kell.id,)))
assert result.accepted, result.rejections
assert campaign.check_close(game) == ()
campaign.close(game)
print(campaign.runs[-1].outcome, campaign.over)
# fallen False
print([member.name for member in campaign.party_state.party.members])
# ['Kell']
```

Pass 1 to 100 distinct IDs from `PlayerView.away` in marching order. At least one must return as a player character who's alive and free of petrification. `CarryOn` ignores the adventure's `max_size`. Choose characters waiting in one town on the current map. Those waiting off the map can join them. If everyone you choose waited off the map, the party starts in the home town. The selected characters start a fresh journey with their belongings and the same [rest and effects](retainers-and-companions.md#what-happens-while-theyre-away) as for `Rejoin`. Anyone you omit stays away and can rejoin later.

The party forfeits any open trip's award. Everyone in the fallen party leaves for good, including statues and anyone who joined the rescue. Their coin and gear are lost **except for items an unfinished adventure needs**. Those items join any pile on the dungeon cell or [hex](overland-travel.md#leave-things-on-a-hex) where the party fell. The new party can [return for them](#return-to-an-adventure). In town they pass to the first player character you named who can stand.

| If `CarryOn` returns | What to do |
| --- | --- |
| `session.command.wrong_mode` | Finish play first. The command works in `game_over`, `victory`, or `left`. |
| `party.carry_on.not_fallen` | Check `PlayerView.party_fallen`. If it's false, skip `CarryOn` and check whether you can close. |
| `party.rejoin.not_away` | Choose only IDs still in `PlayerView.away`. |
| `party.rejoin.employer_away` | Include the retainer's employer from `params["employer"]`, or leave the retainer in town. A retainer whose employer is gone for good returns as a player character and can carry on alone if able. |
| `party.carry_on.apart` | Choose characters from just one of the towns in `params["towns"]`. |
| `party.carry_on.nobody_stands` | Include an ID from `campaign.party.can_carry_on`. On a map, `params["town"]` identifies the selected town. A poison can kill someone who looked healthy at departure. If nobody qualifies and the game passes `check_close`, closing ends the fallen party's campaign. |

`CarryOn` clears `party_fallen` without changing the run's outcome. A `"fallen"` run can leave the campaign open, and a `"won"` run can end it if the party fell after victory. Check [`campaign.over`][osrlib.crawl.campaign.Campaign.over] after closing. If false, open another run. If true, you can still read the history, but play starts over with a new campaign ID and new 1st-level characters.

## Turn a finished game into a campaign

Use [`Campaign.from_game`][osrlib.crawl.campaign.Campaign.from_game] in osrlib 4.1 or later when the players want to continue after a standalone game. Give it the finished [`GameSession`][osrlib.crawl.session.GameSession], either live or from [`load_game`][osrlib.persistence.load_game]. The game becomes run 1, already closed. The campaign includes the party, towns, adventure progress and any map, chart and placement. If the party left on the road, the next run starts on the same hex with the trip still open.

1. Finish the game in `left`, `victory` or `game_over`. If the party fell, [rescue someone or carry on](#when-the-campaign-ends) first. A party that recovers in `game_over` can continue even though the outcome of run 1 is `"fallen"`.
2. Call [`Campaign.check_from_game`][osrlib.crawl.campaign.Campaign.check_from_game] and [handle any refusals](#handle-a-refusal). A game that another campaign opened or that began as a return visit can't become run 1.
3. Pass the same game and options to `Campaign.from_game` with a name and a unique campaign ID. Save the campaign. Add another adventure or [return to the first](#return-to-an-adventure).

The party leaves Clayford after angering the locals. When the players return to the mines, the hiring penalty still applies.

```python
from osrlib.core.character import CHARACTER_CREATION_STREAM
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import TownSpec
from osrlib.crawl.campaign import Campaign
from osrlib.crawl.commands import LeaveAdventure, ResumeAdventure, SetHiringIllWill
from osrlib.crawl.generation import generate_adventure
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.party import Party
from osrlib.crawl.party_generation import generate_party
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_campaign, load_game, save_campaign, save_game

stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
rolled = generate_party(count=4, ruleset=Ruleset(), stream=stream)
party = Party(members=list(rolled.characters))
mines = generate_adventure(name="Salt Mines", town=TownSpec(name="Clayford"), seed=11).adventure
game = GameSession.new(party, mines, seed=17)
assert game.execute(SetHiringIllWill(ill_will=True)).accepted
assert game.execute(LeaveAdventure()).accepted
ending = save_game(game)

finished = load_game(ending)
reasons = Campaign.check_from_game(finished, key="mines")
assert not reasons, reasons
campaign = Campaign.from_game("The Salt Road", finished, id="road-34", key="mines")
document = save_campaign(campaign)
print(campaign.runs[0].key, campaign.runs[0].outcome, campaign.open_run)
# mines left None

campaign = load_campaign(document)
back = campaign.open("mines", seed=18)
document = save_campaign(campaign)
back.register_listener(Interpreter(back))
assert back.execute(ResumeAdventure()).accepted
current = save_game(back)
print(campaign.open_run.number, back.mode.value, back.hiring.ill_will)
# 2 town True
```

The campaign uses the game's key and ruleset by default. A replacement `key` renames the adventure throughout the hand-off, including item IDs and chart entries. Your listeners still see any old keys they stored themselves. A replacement `ruleset` applies to later runs. It must match the game's `xp_award_timing` and `deprivation_penalties`.

Both calls leave the original game unchanged. Save a link to it if you need to replay run 1 or prevent a second conversion. Its [opening](determinism-saves-replay.md#replay-a-save) has no campaign ID. For games without an opening, osrlib can't check how the game began.

## Start from a hand-off

To start with the party alone, pass `game.hand_off().party_state` or the result of [`load_party_state`][osrlib.persistence.load_party_state] to `Campaign.start`. Supply the ruleset you want to use. The party retains its clock, starting hour, effects, characters who stayed in town, and items needed by earlier adventures. Finish any open trip first. On a map, the party starts in the first adventure's home town with the same marching day and any rest it still owes. Even if you supply the same setting, `Campaign.start` begins with fresh town records and the initial chart, without any adventures or run history. Keep the earlier game save if you need those records.

## Recover when the game save is lost

If the campaign still has an open run and you can't recover its game, call [`abandon()`][osrlib.crawl.campaign.Campaign.abandon] and save the campaign. **You lose all progress in that run**, including departures and returns. The abandoned run stays in the history. Its number is never reused, and you can't close it if the save turns up later.

This party leaves the mines in a standalone game. Its first campaign run starts at round 180. When the game save is lost, the replacement run starts at the same round with a different run number.

```python
from osrlib.core.character import CHARACTER_CREATION_STREAM
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import TownSpec
from osrlib.crawl.campaign import Campaign
from osrlib.crawl.commands import AdvanceTime, LeaveAdventure
from osrlib.crawl.generation import generate_adventure
from osrlib.crawl.party import Party
from osrlib.crawl.party_generation import generate_party
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_campaign, save_campaign

stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
rolled = generate_party(count=4, ruleset=Ruleset(), stream=stream)
party = Party(members=list(rolled.characters))
mines = generate_adventure(name="Salt Mines", town=TownSpec(name="Clayford"), seed=11).adventure
first = GameSession.new(party, mines, key="mines", seed=17)
for order in (AdvanceTime(n=3, unit="turn"), LeaveAdventure()):
    result = first.execute(order)
    assert result.accepted, result.rejections

state = first.hand_off().party_state
campaign = Campaign.start("The Salt Road", state, id="road-32", ruleset=first.ruleset)
print(campaign.party_state.clock.rounds, campaign.runs, campaign.setting_state.towns)
# 180 [] {}

barrow = generate_adventure(name="The Barrow", town=TownSpec(name="Hollin"), seed=2026).adventure
campaign.add_adventure(barrow, key="barrow")
game = campaign.open("barrow", seed=18)
document = save_campaign(campaign)

# Only the campaign document survived.
restored = load_campaign(document)
print(restored.check_open("barrow")[0].code)
# campaign.run.open
restored.abandon()
document = save_campaign(restored)
print(restored.runs[0].outcome, restored.party_state.clock.rounds)
# abandoned 180

replacement = restored.open("barrow", seed=19)
document = save_campaign(restored)
print(restored.open_run.number, replacement.clock.rounds)
# 2 180
```

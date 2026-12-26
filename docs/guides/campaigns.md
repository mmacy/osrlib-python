# Campaigns

Use a [`Campaign`][osrlib.crawl.campaign.Campaign] to take one party through several adventures in osrlib 3.1 or later. Add each adventure once and give it a short name, or **key**, such as `mines`. Open a game by key. When play ends, close the game to update the party, its towns, the adventure it just left, and the campaign's history.

If you only need to start the next adventure with the same party, see [Carrying a party between adventures](carrying-a-party.md). You can also [start a campaign from that hand-off](#start-from-a-hand-off).

## Decide what to save

A **run** begins when you call [`campaign.open`][osrlib.crawl.campaign.Campaign.open]. It lasts until you close or abandon it, even if the players take several evenings to finish. Only one run can be open at a time. While it's open, store two documents.

| Document | When to save | What you can recover |
| --- | --- | --- |
| [`save_campaign(campaign)`][osrlib.persistence.save_campaign] | After setup and each campaign change, including immediately after `open`, `close`, or `abandon`. | The ruleset, prepared adventures, and run history, including which run is open. The party, towns, and adventure progress reflect the last hand-off. |
| [`save_game(game)`][osrlib.persistence.save_game] | When the run opens and between commands, as often as you want. Save the ending too if you want a replay. | The live [`GameSession`][osrlib.crawl.session.GameSession], including progress since the run opened, random streams, and logs. |

Store each entire dictionary. Use the campaign ID and [`campaign.open_run.number`][osrlib.crawl.campaign.CampaignRun.number] together to find the game save. Keep both documents with the referee or on the server. They can reveal secrets, including adventures the party hasn't seen. Show players the [player view](views-and-visibility.md) during play.

When the players stop for the evening, leave the run open. Restore the two documents with [`load_campaign`][osrlib.persistence.load_campaign] and [`load_game`][osrlib.persistence.load_game]. Register your [listeners](listeners-and-flags.md) and custom monster policies on the restored game before the next command. Once you've closed the run and stored the updated campaign, you can start the next adventure from the campaign document alone.

A campaign can include up to [100 adventures][osrlib.persistence.MAX_CAMPAIGN_ADVENTURES]. If [`load_campaign`][osrlib.persistence.load_campaign] raises [`ContentValidationError`][osrlib.errors.ContentValidationError], check the message for inconsistent data or a limit and recover a valid copy. A [`SaveVersionError`][osrlib.errors.SaveVersionError] means you need a newer osrlib.

## Play two adventures

Four new characters visit the Salt Mines outside Clayford, where the party has earned the locals' ill will. The players pause at the mine entrance. When play resumes, they walk back to Clayford and leave the adventure unfinished. In Hollin they take a scouting job. Entering the barrow completes the quest, and returning to town wins the adventure.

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

Read [`campaign.runs`][osrlib.crawl.campaign.Campaign.runs] for what happened on each run. Read [`entry.status`][osrlib.crawl.campaign.CampaignAdventure.status] for the result at the last hand-off. A first visit still shows as `"new"` until you close it.

Between runs you can assign a new [`Ruleset`][osrlib.core.ruleset.Ruleset] to `campaign.ruleset`. Assigning one while a run is open raises `ValueError` with `campaign.run.open`. To spend time traveling between towns, send [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime] once the next game is in `town`.

## Return to an adventure

Open the same key to start a new run in the adventure's town. The game starts in `returning`. Register your listeners, including the [`Interpreter`][osrlib.crawl.interpreter.Interpreter] for triggers and quests, then send [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure]. It's the only command the game accepts until it has accounted for the time away, even if no time passed.

This party leaves the mines, spends a day in Hollin, then returns to Clayford. A trigger adds news to the journal when the party returns.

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

Players see [`AdventureResumedEvent`][osrlib.crawl.events.AdventureResumedEvent] with the number of rounds away. Only the referee sees what happened in their absence, even to a light or door the party knew about. Pass each event through [`player_copy`][osrlib.crawl.events.player_copy] and show only the copies it returns. Refresh the [player view](views-and-visibility.md) after the command. To leave the flood a surprise, have the trigger set a hidden flag and reveal the damage when the party reaches the shaft.

You can revisit a won adventure to collect treasure you left behind. You can't win it twice. Send `LeaveAdventure()` in town to end the visit. The run ends as `"left"` and the adventure stays `"won"`. For a fresh start, [add the adventure][osrlib.crawl.campaign.Campaign.add_adventure] under another key, such as `mines-2`.

## Handle a refusal

Call [`check_open`][osrlib.crawl.campaign.Campaign.check_open] with the key, seed, and optional player-handle key you plan to use. Call [`check_close`][osrlib.crawl.campaign.Campaign.check_close] with the game you want to close. Neither check changes the campaign or game. An empty tuple means you can proceed. Otherwise, inspect each reason's `code` and `params`.

| Code | What to do |
| --- | --- |
| `campaign.adventure.unknown` | Check the spelling against `entry.key` in `campaign.adventures`. Add the adventure if it's missing. |
| `campaign.run.open` | Find the saved game for `params["run"]`. Resume it, close it if play has ended, or [abandon a lost game](#recover-when-the-game-save-is-lost). |
| `campaign.run.limit` | The history is full at `params["limit"]` runs (10,000 including abandoned runs). You can still save and read the campaign. |
| `campaign.over` | [Start a new campaign](#when-the-campaign-ends) with new characters. |
| `session.start.*` | Look up [the code and how to respond](carrying-a-party.md#handle-a-refusal). For `session.start.key_in_use`, choose another key. `add_adventure` raises `ValueError` if the party, a town, or an adventure state already uses the key in a qualified ID or if the key appears in `party_state.needed` or as a town in `party_state.away`. |
| `campaign.run.mismatch` | Check `campaign.open_run`. Load the game whose [opening](determinism-saves-replay.md#replay-a-save) matches the campaign ID and run number. A game from a closed or abandoned run can't close another run. |
| `session.hand_off.still_playing` | In `returning`, register listeners and send `ResumeAdventure()` first. Continue play to a terminal mode. To leave voluntarily, [finish the trip and leave in town](carrying-a-party.md#decide-when-to-hand-off). |
| `campaign.party.can_carry_on` | The party fell, but the characters in `params["characters"]` are away in a town and can go on. Send [`CarryOn`][osrlib.crawl.commands.CarryOn] with one or more of them, and then close the game. |
| `session.hand_off.reserved_id` | The game uses a reserved ID. Preserve the game save. You can't transfer that progress. |

If you call `open` directly, catch [`StartRefused`][osrlib.errors.StartRefused] and inspect its `rejections`. A refused `close` raises `ValueError`. Both leave the campaign unchanged. An invalid seed or a supplied player-handle key shorter than 32 bytes can raise `ValueError` even in `check_open`.

## When the campaign ends

**The campaign ends when you close a game with the party still fallen.** If everyone on a trip dies or turns to stone, you can [rescue a member who fell](sessions-commands-events.md#rescue-a-fallen-party) and resume the trip. Newcomers can help with the rescue but can't take over. If the rescue fails or the players decide against it, characters who [stayed in town](retainers-and-companions.md#leave-a-character-in-town) can continue the campaign.

During a rescue in town, `campaign.check_close(game)` returns `session.hand_off.still_playing`. Send `LeaveAdventure()` to give up and return to `game_over`.

Once the game is ready for hand-off, `check_close` checks which characters in town could return as standing player characters. If anyone qualifies, it returns `campaign.party.can_carry_on` with their IDs in `params["characters"]`. **`close` refuses until you send [`CarryOn`][osrlib.crawl.commands.CarryOn]** so you can't accidentally end their campaign. Send it to the game so the healing rolls and choice of characters are part of the replay.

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

Pass 1 to 100 distinct IDs from `PlayerView.away` in marching order. At least one must return as a player character who's alive and free of petrification. `CarryOn` ignores the adventure's `max_size`. The selected characters form the party in town with their belongings and the same [rest and effects](retainers-and-companions.md#what-happens-while-theyre-away) as for `Rejoin`. Anyone you omit stays away and can rejoin later.

The party forfeits any open trip's award. Everyone in the fallen party leaves for good, including statues and anyone who joined the rescue. Their coin and gear are lost **except for items an unfinished adventure needs**. If the party lies in a dungeon, those items stay in a pile there. You can [return for them](#return-to-an-adventure). In town they pass to the first player character you named who can stand.

| If `CarryOn` returns | What to do |
| --- | --- |
| `session.command.wrong_mode` | Finish play first. The command works in `game_over`, `victory`, or `left`. |
| `party.carry_on.not_fallen` | Check `PlayerView.party_fallen`. If it's false, skip `CarryOn` and check whether you can close. |
| `party.rejoin.not_away` | Choose only IDs still in `PlayerView.away`. |
| `party.rejoin.employer_away` | Include the retainer's employer from `params["employer"]`, or leave the retainer in town. A retainer whose employer is gone for good returns as a player character and can carry on alone if able. |
| `party.carry_on.nobody_stands` | Include an ID from `campaign.party.can_carry_on`. A poison can kill someone who looked healthy at departure. If nobody qualifies and the game passes `check_close`, closing ends the fallen party's campaign. |

`CarryOn` clears `party_fallen` and leaves the ending unchanged. Close the game and open another run to play on. A run in `game_over` still ends as `"fallen"` even when the campaign continues.

After closing, read [`campaign.over`][osrlib.crawl.campaign.Campaign.over]. Even a run recorded as `"won"` can end the campaign if the party fell after victory. If `over` is true, retain the campaign for its history and start a new one with new 1st-level characters and a new ID.

## Start from a hand-off

If you already ended a standalone game, pass `game.hand_off().party_state` or the result of [`load_party_state`][osrlib.persistence.load_party_state] to `Campaign.start`. Supply the ruleset you want to use. The party retains its clock, starting hour, effects, characters who stayed in town, and items needed by earlier adventures. The campaign starts without any towns, adventures, or run history. Keep the earlier game save if you need those records.

## Recover when the game save is lost

If the campaign still has an open run and you can't recover its game, call [`abandon()`][osrlib.crawl.campaign.Campaign.abandon] and save the campaign. **All progress in that run is lost.** The party, clock, and list of characters away revert to their state at the start of the run. The history includes the abandoned run, and its number is never reused. If the save turns up later, you can't close it.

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

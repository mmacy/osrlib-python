# Carrying a party between adventures

After victory or a voluntary departure from town or the road, call [`GameSession.hand_off`][osrlib.crawl.session.GameSession.hand_off]. Pass the resulting `party_state` to [`GameSession.new`][osrlib.crawl.session.GameSession.new] with the next adventure and a seed. For [an open trip](#continue-on-the-same-map), include the map and `setting_state` too. The party continues at the same hour, with the same members, belongings, debts, and active effects.

A [campaign](campaigns.md) manages these hand-offs for you, with or without a map. On a [campaign map](campaigns.md#play-on-a-map), you can switch adventures on the road without ending the trip. To [start a campaign with the party alone](campaigns.md#start-from-a-hand-off), settle the trip first. To continue an open trip with the same map, towns and adventure progress, [turn the finished standalone game into a campaign](campaigns.md#turn-a-finished-game-into-a-campaign).

If the players are stopping for the evening and want to pick up where they left off, [save the game](determinism-saves-replay.md#saves) instead.

## Decide when to hand off

Check `game.mode.terminal` after each command. It becomes true in three modes.

| Mode | What happened | What to do |
| --- | --- | --- |
| `victory` | The party won [on return or on completion](gates-triggers-quests.md#the-completion-rule-and-the-ending). | Hand off immediately, even if the party won in a dungeon. |
| `left` | The players sent [`LeaveAdventure`][osrlib.crawl.commands.LeaveAdventure] in town or on the road to end the visit. | Hand off after you receive [`AdventureLeftEvent`][osrlib.crawl.events.AdventureLeftEvent]. |
| `game_over` | The party fell or gave up on a rescue. | You can hand off the outcome, but a fallen party can't start another adventure. [Rescue someone who fell](sessions-commands-events.md#rescue-a-fallen-party) in the original game, [carry on with characters in town](campaigns.md#when-the-campaign-ends), or start with new characters. |

To finish the trip before leaving, return to town. If `PlayerView.expedition_open` is true and `PlayerView.party_fallen` is false, send [`EndExpedition`][osrlib.crawl.commands.EndExpedition] and check the mode again. Settling the trip can win the adventure. Send `LeaveAdventure()` only if the mode is still `town` and the players want to move on.

**If `PlayerView.party_fallen` is true, leaving means giving up on the rescue.** In town, `LeaveAdventure` then discards even an open trip without paying its award and returns the game to `game_over`.

To continue with characters who stayed in town, send [`CarryOn`][osrlib.crawl.commands.CarryOn] in the original game before you hand off. You can do this in any terminal mode, even after a win. Choose at least one character who returns as a player character able to stand. Choose only one town on the current map. Characters waiting off the map can join that group or start on their own in the home town.

The new party starts a fresh journey in that town. If the old party fell on the road, `CarryOn` adds any items an unfinished adventure needs to the [pile on that hex](overland-travel.md#leave-things-on-a-hex). Pass the latest `setting_state` so the new party can find them. For a fall in a dungeon, pass that adventure's `adventure_state` when you return to recover the items.

## Start the next adventure

A referee blinds the leader for 600 rounds in the mining town of Clayford. The party leaves after three turns (180 rounds). The example saves the party as JSON, starts The Barrow with the same retainer and 420 rounds of blindness remaining, then returns the party to the mines.

```python
import json

from osrlib.core.character import CHARACTER_CREATION_STREAM
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import TownSpec
from osrlib.crawl.commands import (
    AdvanceTime,
    EnterDungeon,
    LeaveAdventure,
    ResumeAdventure,
    SetMemberCondition,
    SetRetainer,
    TravelToTown,
)
from osrlib.crawl.generation import generate_adventure
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.party import Party
from osrlib.crawl.party_generation import generate_party
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_party_state, save_party_state

rules = Ruleset()
stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
rolled = generate_party(count=4, ruleset=rules, stream=stream)
party = Party(members=list(rolled.characters))
mines = generate_adventure(name="Salt Mines", town=TownSpec(name="Clayford"), seed=11).adventure
barrow = generate_adventure(name="The Barrow", town=TownSpec(name="Hollin"), seed=2026).adventure

first = GameSession.new(party, mines, seed=7, ruleset=rules)
first.register_listener(Interpreter(first))
leader, helper = first.party.members[:2]
for command in (
    SetRetainer(member_id=helper.id, employer_id=leader.id),
    SetMemberCondition(character_id=leader.id, condition="blind", rounds=600),
    AdvanceTime(n=3, unit="turn"),
    LeaveAdventure(),
):
    result = first.execute(command)
    assert result.accepted, result.rejections

assert first.check_hand_off() == ()
handoff = first.hand_off()
stored = json.dumps(save_party_state(handoff.party_state))

state = load_party_state(json.loads(stored))
second = GameSession.new(state, barrow, seed=8, ruleset=rules, setting_state=handoff.setting_state)
second.register_listener(Interpreter(second))
assert second.party.retainers == first.party.retainers
blindness = second.ledger.effects[0]
print(first.mode.value, second.mode.value, blindness.expires_round - second.clock.rounds)
# left town 420

entered = second.execute(EnterDungeon(dungeon_id="dungeon"))
assert entered.accepted, entered.rejections
print(second.mode.value)
# exploring

# Leave the barrow and return to the mines.
for command in (TravelToTown(), LeaveAdventure()):
    result = second.execute(command)
    assert result.accepted, result.rejections
latest = second.hand_off()
back = GameSession.new(
    latest.party_state,
    mines,
    seed=9,
    ruleset=rules,
    setting_state=latest.setting_state,
    adventure_state=handoff.adventure_state,
)
back.register_listener(Interpreter(back))
resumed = back.execute(ResumeAdventure())
assert resumed.accepted, resumed.rejections
print(back.mode.value, back.clock.rounds == latest.party_state.clock.rounds)
# town True
```

The party can leave with unpaid retainers. If a retainer in service is still unsettled after a trip, `SetOut` on a map or `EnterDungeon` without one returns `town.retainers.unsettled` in the next town. Send [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] there before setting out.

## Continue on the same map

Send `LeaveAdventure()` in `traveling` to leave the adventure with the trip open. Pass both `party_state` and `setting_state` from the hand-off to `GameSession.new`. Use the same [setting](settings-and-hex-maps.md) and the next adventure's placement. The party starts on the hex where it stopped, with the same progress and marching time. If the party was lost, the hand-off preserves its [chart](overland-travel.md#draw-the-players-map), including misplaced discoveries. Read the first player view again because the new adventure can give the party a guide. New treasure from both adventures counts when the party enters town. Coins and valuables already credited earn nothing again. A find left behind before the return award still counts when the party brings it home.

After a victory on the road or in a dungeon on that map, the next game opens a fresh trip on the party's hex. If any retainer in service is still unsettled, send [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] before marching or entering a town or dungeon. The loyalty check is due even if the trip earned nothing. Starting a game without a map clears [`PartyState.journey`][osrlib.crawl.states.PartyState.journey] and requires a closed trip.

## Choose what to save

[`Handoff`][osrlib.crawl.states.Handoff] contains three independent copies. Calling `hand_off()` leaves the original game unchanged, takes no time, and rolls no dice.

- **`party_state`** includes the formation, retainers, companions, employer reputations, inventory, clock, ID counters, and effects on members. Pass it directly to `GameSession.new` if you're starting the next adventure now.
- **`setting_state`** includes each town's applicants, ill will, and waiting recruit, plus [`regions`][osrlib.crawl.states.SettingState.regions] indexed by setting ID. Each region includes the party's confirmed discoveries, [shared flags](gates-triggers-quests.md#share-a-flag-between-adventures), the [piles on its hexes][osrlib.crawl.states.RegionState.piles], and the item and spell definitions they need. Pass it as the `setting_state` argument to preserve those records. The example keeps it in memory.
- **`adventure_state`** records the dungeon and its piles, quests, and effects on monsters, doors, and cells. Pass it to `GameSession.new` to return to that adventure. Omit it to start a fresh adventure. To preserve all three blocks and the logs, save the original game. You can load it later and call `hand_off()` again.

[`PartyState.away`][osrlib.crawl.states.PartyState.away] goes with the party even if you omit `setting_state`. Each [`MemberRecord`][osrlib.crawl.states.MemberRecord] includes the character, equipment, effects, town key, and round they left. You can [bring them back](retainers-and-companions.md#leave-a-character-in-town) in the town where they stayed if it's on the current map, or in any town otherwise. A plain `Party` omits everyone who's away.

For the party alone, store the whole dictionary from [`save_party_state`][osrlib.persistence.save_party_state] and pass it to [`load_party_state`][osrlib.persistence.load_party_state]. The `party_state` document excludes towns, adventure progress, ruleset, seed, random streams, and player-handle key. Supply your ruleset again and register listeners on the new game. Keep the document with the referee or server because it can reveal unidentified items and disguised companions. To [show the party between adventures](views-and-visibility.md#show-a-party-between-games), call [`state.view(ruleset=rules)`][osrlib.crawl.states.PartyState.view] on the loaded party state.

`load_party_state` accepts up to [5,000 items and valuables][osrlib.persistence.MAX_PARTY_STATE_ITEMS] across all members and characters who are away, counting each stack once. Only loading a separate party document enforces this limit. Both `load_game` and `load_party_state` reject a `PartyState` if two magic items or two valuables share an instance ID. Handle [`ContentValidationError`][osrlib.errors.ContentValidationError] for an invalid, oversized, or deeply nested document and [`SaveVersionError`][osrlib.errors.SaveVersionError] if you need a newer engine.

## Return without a campaign

In osrlib 3.1 or later, give `GameSession.new` the party and towns from the party's latest hand-off (`latest` in the example). Pass the original adventure and the `adventure_state` from the last time the party left **that adventure** (`handoff` for the mines). Omit `key` to reuse the state's key. A different `key` raises `ValueError` in both `new` and `check_new`.

**Replace the saved state for that key after each hand-off.** An older copy can pass validation and let the party collect the same reward or win the same adventure twice. A [campaign](campaigns.md) tracks the latest copy for you.

The game starts in `returning`. Register listeners, then send [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure] to [settle the time away](campaigns.md#return-to-an-adventure). On a map the party resumes at its current position, even if it left this adventure elsewhere. Returning to a qualifying town with a completed concluding quest can win the adventure immediately. Check the resulting player view before offering the next command. Items from this adventure have their local IDs again. For example, `@mines/silver-key` becomes `silver-key`.

## Handle a refusal

Call [`check_hand_off()`][osrlib.crawl.session.GameSession.check_hand_off] before offering a transfer. An empty tuple means you can proceed. Otherwise `hand_off()` raises `ValueError`.

| Code | What to do |
| --- | --- |
| `session.hand_off.still_playing` | In `returning`, send `ResumeAdventure()` after registering listeners. Continue to a terminal mode. |
| `session.hand_off.key_in_use` | Omit the override or choose an unused key. |
| `session.hand_off.key_fixed` | Omit the override. After a return the key must stay the same because items left elsewhere can already use it. Read the original key from `params["key"]`. |
| `session.hand_off.reserved_id` | A pre-3.0 save with a reserved ID still plays, but you can't hand it off. |

To check a destination, pass the same arguments you would use for `new` to [`GameSession.check_new`][osrlib.crawl.session.GameSession.check_new]. It leaves the inputs unchanged. You can also call `new` directly and catch [`StartRefused`][osrlib.errors.StartRefused], a subclass of `ContentValidationError`. Inspect each `rejection.code` in the returned tuple or the exception's `rejections`.

| Code | What to do |
| --- | --- |
| `session.start.adventure_invalid` | Check the exception message or run [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] and correct the adventure. |
| `session.start.adventure_state_invalid` | Use the state from the latest hand-off of this adventure. The hand-off copy includes the departure round (`left_round`). Check the exception message for other invalid data or more than 1,000 effects left on creatures. |
| `session.start.wrong_adventure` | Pass the original adventure unchanged. Check the quest and objective IDs, characters, explored levels, and items listed for this key in `PartyState.needed`. |
| `session.start.wrong_party` | Use the latest `PartyState` for this party. A plain `Party` can't return. The clock must have reached `left_round`, the ID counters and effects must agree, and effects on members belong with the party. |
| `session.start.party_invalid` | Check the exception message for duplicate member IDs, invalid party or town data, conflicting item definitions, or a limit. Allow room for new IDs so no counter exceeds `10**12`. In a `PartyState`, check for duplicate magic item or valuable IDs and effects on targets outside the party. |
| `session.start.party_fallen` | In the original game, restore someone who fell or use `CarryOn` with eligible characters who are away. Then hand off again. Adding a newcomer won't clear the fall. |
| `session.start.setting_invalid` | Check the supplied map with `validate_setting`. |
| `session.start.placement_invalid` | Check the adventure on that map with `validate_placement`. |
| `session.start.wrong_setting` | Check the saved hexes and towns against the map you're opening, including each town where a character stayed behind. |
| `session.start.expedition_open` | Continue on the same map with its `setting_state` or finish the trip before leaving. |
| `session.start.key_in_use` | Omit `key` or choose an unused key. |

An adventure key also identifies its town in a game without a map. On a map the town key combines the setting and town IDs, for example `ashvale:alder`. Each adventure in `RegionState.sites` reserves its adventure key. For a fresh start, osrlib derives it by default from the name and adds a suffix such as `-2` to avoid conflicts. Every town in `setting_state` or `PartyState.away` reserves its key, even after victory. A fresh start also needs a key absent from `PartyState.needed` and from qualified IDs in the party, towns, and regions.

If you supply `key`, use a string of 1 to 40 lowercase ASCII letters, digits, hyphens, or underscores, starting with a letter or digit. The start and hand-off methods raise `ValueError` for any other type or format. The start methods also raise `ValueError` for a `player_handle_key` shorter than 32 bytes.

## Use items from an earlier adventure

An item called `silver-key` from the adventure with key `mines` becomes `@mines/silver-key`. Use the full ID from the player view in commands. The key won't open another adventure's `silver-key` lock. If both adventures leave a key on the same hex, the pile lists them separately. When you return to the mines, only the mines' key becomes `silver-key` again. [`PartyState.needed`][osrlib.crawl.states.PartyState.needed] also protects items an unfinished adventure requires when the party sells treasure or a member leaves.

## When to pass a plain party

Pass a [`Party`][osrlib.crawl.party.Party] for newly rolled characters or a fresh start at round zero. `GameSession.new` uses those character objects directly, assigns missing IDs after the highest existing number, and replaces duplicate magic item and valuable IDs. If the same object appears twice in a pack or in two packs, the game makes two independent copies.

The game clears old effect references and stat modifiers and reapplies worn item effects. A staff of healing forgets the days it healed each target. Dead members stay dead. Each statue gets a new petrification effect that a cure can end.

Use [`party_to_document`][osrlib.core.character.party_to_document] to store characters alone. To continue the same party with the remaining duration of a spell, use [`PartyState`][osrlib.crawl.states.PartyState] from the hand-off. `GameSession.new` copies that state, so playing the next adventure leaves your hand-off intact.

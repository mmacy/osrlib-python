# Carrying a party between adventures

After victory or a voluntary departure from town, call [`GameSession.hand_off`][osrlib.crawl.session.GameSession.hand_off]. Pass the resulting `party_state` to [`GameSession.new`][osrlib.crawl.session.GameSession.new] with the next adventure and a seed. The party starts in the new town at the same hour, with the same members, belongings, debts, and active effects.

Use this hand-off for a single transfer. To track the party, its towns, adventures, and run history together, use a [campaign](campaigns.md). You can [start one from a hand-off](campaigns.md#start-from-a-hand-off) you already have.

If the players are stopping for the evening and want to pick up where they left off, [save the game](determinism-saves-replay.md#saves) instead.

## Decide when to hand off

Check `game.mode.terminal` after each command. It becomes true in three modes.

| Mode | What happened | What to do |
| --- | --- | --- |
| `victory` | The party won [on return or on completion](gates-triggers-quests.md#the-completion-rule-and-the-ending). | Hand off immediately, even if the party won in a dungeon. |
| `left` | The players sent [`LeaveAdventure`][osrlib.crawl.commands.LeaveAdventure] in town without winning. | Hand off after you receive [`AdventureLeftEvent`][osrlib.crawl.events.AdventureLeftEvent]. |
| `game_over` | The party fell or gave up on a rescue. | You can hand off the outcome, but a fallen party can't start another adventure. [Rescue someone who fell](sessions-commands-events.md#rescue-a-fallen-party) in the original game or start with new characters. |

To leave voluntarily, return to town. If `PlayerView.expedition_open` is true and `PlayerView.party_fallen` is false, send [`EndExpedition`][osrlib.crawl.commands.EndExpedition] and check the mode again. Settling the trip can win the adventure. Send `LeaveAdventure()` only if the mode is still `town` and the players want to move on.

**If `PlayerView.party_fallen` is true, leaving means giving up on the rescue.** In town, `LeaveAdventure` then discards even an open trip without paying its award and returns the game to `game_over`.

## Start the next adventure

A referee blinds the leader for 600 rounds in the mining town of Clayford. The party leaves after three turns (180 rounds). The example saves the party as JSON, starts The Barrow with the same retainer and 420 rounds of blindness remaining, and sends the first order.

```python
import json

from osrlib.core.character import CHARACTER_CREATION_STREAM
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import TownSpec
from osrlib.crawl.commands import AdvanceTime, EnterDungeon, LeaveAdventure, SetMemberCondition, SetRetainer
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
```

The party can leave with unpaid retainers. If a retainer in service is still unsettled after a trip, `EnterDungeon` returns `town.retainers.unsettled` in the next town. Send [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] there before setting out.

## Choose what to save

[`Handoff`][osrlib.crawl.states.Handoff] contains three independent copies. Calling `hand_off()` leaves the original game unchanged, takes no time, and rolls no dice.

- **`party_state`** includes the formation, retainers, companions, employer reputations, inventory, clock, ID counters, and effects on members. Pass it directly to `GameSession.new` if you're starting the next adventure now.
- **`setting_state`** includes each town's applicants, ill will, and waiting recruit. Pass it as the `setting_state` argument to preserve those records. The example keeps it in memory.
- **`adventure_state`** records the dungeon, quests, and effects on monsters, doors, and cells. `GameSession.new` starts a fresh adventure and doesn't accept this block. To preserve all three blocks and the logs, save the original game. You can load it later and call `hand_off()` again.

For the party alone, store the whole dictionary from [`save_party_state`][osrlib.persistence.save_party_state] and pass it to [`load_party_state`][osrlib.persistence.load_party_state]. The `party_state` document excludes towns, adventure progress, ruleset, seed, random streams, and player-handle key. Supply your ruleset again and register listeners on the new game. Keep the document with the referee or server because it can reveal unidentified items and disguised companions. Use the [player view](views-and-visibility.md) for display.

`load_party_state` accepts up to [5,000 items and valuables][osrlib.persistence.MAX_PARTY_STATE_ITEMS] across all members, counting each stack once. Only loading a separate party document enforces this limit. Both `load_game` and `load_party_state` reject a `PartyState` if two magic items or two valuables share an instance ID. Handle [`ContentValidationError`][osrlib.errors.ContentValidationError] for an invalid, oversized, or deeply nested document and [`SaveVersionError`][osrlib.errors.SaveVersionError] if you need a newer engine.

## Handle a refusal

Call [`check_hand_off()`][osrlib.crawl.session.GameSession.check_hand_off] before offering a transfer. An empty tuple means you can proceed. Otherwise `hand_off()` raises `ValueError`. For `session.hand_off.still_playing`, wait for a terminal mode. For `session.hand_off.key_in_use`, omit the override or choose another key. A pre-3.0 save with a reserved ID (`session.hand_off.reserved_id`) still plays, but you can't hand it off.

To check a destination, pass the same arguments you would use for `new` to [`GameSession.check_new`][osrlib.crawl.session.GameSession.check_new]. It leaves the inputs unchanged. You can also call `new` directly and catch [`StartRefused`][osrlib.errors.StartRefused], a subclass of `ContentValidationError`. Inspect each `rejection.code` in the returned tuple or the exception's `rejections`.

| Code | What to do |
| --- | --- |
| `session.start.adventure_invalid` | Check the exception message or run [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] and correct the adventure. |
| `session.start.party_invalid` | Check the exception message for duplicate member IDs, invalid party or town data, or a limit. Allow room for new IDs so no counter exceeds `10**12`. In a `PartyState`, check for duplicate magic item or valuable IDs and effects on targets outside the party. |
| `session.start.party_fallen` | Restore a member who fell in the original game before handing off again. Adding a newcomer won't clear the fall. |
| `session.start.expedition_open` | Finish the trip and end the original game, then hand off. |
| `session.start.key_in_use` | Omit `key` or choose an unused key. |

A key identifies the adventure and its town. By default osrlib derives it from the name and adds a suffix such as `-2` to avoid conflicts. Every town in `setting_state` reserves its key, even after victory. A fresh start also needs a key absent from `PartyState.needed` and from qualified IDs in the party and towns.

If you supply `key`, use a string of 1 to 40 lowercase ASCII letters, digits, hyphens, or underscores, starting with a letter or digit. The start and hand-off methods raise `ValueError` for any other type or format. The start methods also raise `ValueError` for a `player_handle_key` shorter than 32 bytes.

## Use items from an earlier adventure

An item called `silver-key` from the adventure with key `mines` becomes `@mines/silver-key`. Use the full ID from the player view in commands. The key won't open another adventure's `silver-key` lock. [`PartyState.needed`][osrlib.crawl.states.PartyState.needed] also protects items an unfinished adventure requires when the party sells treasure or a member leaves.

## When to pass a plain party

Pass a [`Party`][osrlib.crawl.party.Party] for newly rolled characters or a fresh start at round zero. `GameSession.new` uses those character objects directly, assigns missing IDs after the highest existing number, and replaces duplicate magic item and valuable IDs. If the same object appears twice in a pack or in two packs, the game makes two independent copies.

The game clears old effect references and stat modifiers and reapplies worn item effects. A staff of healing forgets the days it healed each target. Dead members stay dead. Each statue gets a new petrification effect that a cure can end.

Use [`party_to_document`][osrlib.core.character.party_to_document] to store characters alone. To continue the same party with the remaining duration of a spell, use [`PartyState`][osrlib.crawl.states.PartyState] from the hand-off. `GameSession.new` copies that state, so playing the next adventure leaves your hand-off intact.

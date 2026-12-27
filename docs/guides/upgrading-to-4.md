# Upgrading to osrlib 4.0

## Move your files from 3.2.0

1. **Upgrade readers first.** Back up your files. Upgrade every game, editor and service that reads them before writing with 4.0. Earlier engines raise [`SaveVersionError`][osrlib.errors.SaveVersionError] for every schema 7 document, even an adventure. Retain the originals if you still support older readers.
2. **Load saves with [`load_game`][osrlib.persistence.load_game].** The engine migrates a copy, applying [earlier migrations](determinism-saves-replay.md#load-an-older-save) before `migrate_6_to_7` updates the event log in `run`. The save keeps the same [five blocks](determinism-saves-replay.md#read-the-save-payload) and the command log is unchanged. Call [`save_game`][osrlib.persistence.save_game] to write the upgraded save.
3. **Use the same loaders for other files.** Schema 6 characters, parties, party states, campaigns, settings, adventures and content packs load unchanged. You don't need to rewrite them.

## Update your game

### If you handle game endings

Replace `GameOverEvent.reason` with a check for [`event.cause == "party_fallen"`][osrlib.crawl.events.GameOverEvent.cause]. This covers both a fall and an abandoned rescue. Call [`format_message(event)`][osrlib.messages.format_message] for the English text.

When you build a [`GameOverEvent`][osrlib.crawl.events.GameOverEvent], pass `cause="party_fallen"` for either outcome. The constructor silently discards custom `reason` text. When reading older events, `load_game` and `parse_any_event` infer a missing cause from `"the party has fallen"`. With a custom reason and no cause, `cause` stays `None`, the text is lost and `format_message` returns "The game is over."

### If you count purchased items

Read one ID per unit in [`ItemAcquiredEvent.item_ids`][osrlib.crawl.events.ItemAcquiredEvent.item_ids]. If you used to multiply by the lot size, stop doing so or you'll count the same items several times. A listener that builds a purchase event must list one ID per unit in purchase order and set `item_quantities` to the totals by ID.

[`PurchaseEquipment`][osrlib.crawl.commands.PurchaseEquipment] and the price are unchanged. One `"torch"` in `PurchaseEquipment.item_ids` still buys one lot of six torches for 1 gp. Only the event's `item_ids` changes for this purchase.

| Field | 3.2.0 | 4.0 |
| --- | --- | --- |
| `PurchaseEquipment.item_ids` | `("torch",)` | `("torch",)` |
| `ItemAcquiredEvent.item_ids` | `("torch",)` | `("torch",) * 6` |
| `ItemAcquiredEvent.item_quantities` | `{"torch": 6}` | `{"torch": 6}` |

### If you store events separately

Pass each record to [`parse_any_event`][osrlib.crawl.events.parse_any_event]. Both `TypeAdapter(AnyEvent).validate_python(record)` and `ItemAcquiredEvent.model_validate(record)` accept an old purchase but leave one ID per lot.

`parse_any_event` and `load_game` expand lots in order using the recorded totals. If the IDs disagree or the totals don't divide evenly into lots of 1 to 30 units per ID, the readers leave the IDs as recorded. Check how the purchase was recorded before relying on those totals.

- Before 2.19.0, purchases omitted `item_quantities`. Both readers use the shop's lot sizes when the field is missing.
- Re-saving one of those purchases with 2.19.0 through 3.2.0 added `"item_quantities": {}`. Only `load_game` can match the buyer and ordered IDs to a logged `purchase_equipment` command. Each command accounts for one event, in log order. An unmatched purchase or one read separately with `parse_any_event` still lists lots and has empty totals.
- Records from 1.x lack `origin`, so a purchase can look identical to a grant. Both readers leave those IDs unchanged.

### If you show opened caches

Replace `PlayerView.emptied_caches` with [`MapFeatureView.emptied`][osrlib.crawl.views.MapFeatureView.emptied] on the cache with the matching public [`id`][osrlib.crawl.views.MapFeatureView.id]. An emptied authored cache stays on the map. A generated cache disappears when the party takes it. The dungeon state still records the authored references.

## Follow the battle through both modes

Update your battle loop if you use [`Ruleset(combat_mode="tactical")`][osrlib.core.ruleset.Ruleset.combat_mode] with a hex map. In 3.2.0, fights on a wilderness hex stayed abstract. In 4.0, a fight moves to a grid when a group willing to fight comes within 120 feet of a living member. Dungeon fights and games with the default `"abstract"` setting play as before. Every serialized `EncounterGroupView` now includes `approaching`. In those games it's always false.

A loop that sends `ResolveBattleRound` while the mode is `battle` can stop halfway through a fight or miss one that starts on the grid. Check [`GameSession.mode`][osrlib.crawl.session.GameSession.mode] after every command, including `SpawnMonsters`.

- In `battle`, [closing stops at 120 feet](tactical-combat.md#close-to-120-feet) from a group with a living monster willing to fight. A melee attack from farther away gets `combat.attack.out_of_reach` even with `move="close"`. Offer a move alone or a ranged attack. A member can still close to strike a fleeing group or a fallen monster in a group with no survivors.
- In `tactical`, another `ResolveBattleRound` gets `session.command.wrong_mode`. Reread the view for positions, bodies, rates, ranges and group distances. Leave [approaching groups](tactical-combat.md#track-approaching-groups) out of target lists, even during the round at 120 feet. Use [the tactical turn loop](tactical-combat.md#build-a-turn-loop-from-the-previews), starting with `DeclareTacticalRound` between rounds.

In 3.2.0, an [`ActionPolicy`][osrlib.crawl.battle.ActionPolicy] you registered for a group applied throughout a hex fight. In 4.0, the session stops calling it as soon as the grid opens. Monsters then use the same [built-in behavior](tactical-combat.md#monster-behavior-and-battle-endings) as on a dungeon grid.

Check how your client handles referee commands and events on a hex with tactical combat enabled.

- A referee can now [supply a battlefield](tactical-combat.md#a-battlefield-the-referee-supplies) in `encounter` or `battle` mode. In 3.2.0, the session refused `SetBattlefield` in both modes on a hex.
- If you match every event type and code, handle [`GroupApproachedEvent`][osrlib.crawl.events.GroupApproachedEvent] (`tactical.group.approached`) and the `tactical.field.open` code on [`BattlefieldSetEvent`][osrlib.crawl.events.BattlefieldSetEvent].
- Groups that won't fight leave before the [opening `PartyRanksChangedEvent`](views-and-visibility.md#render-maps-encounters-and-battle-positions). If the battle starts on the grid, use the field and placement events instead.

See [a fight that switches after two rounds](overland-travel.md#close-with-an-orc-on-the-road).

## Resume a save or replay a log

Use `load_game` to continue a 3.2.0 fight in its saved mode. For an exact replay, run 3.2.0. Under 4.0, [a log of a tactical game on a hex](determinism-saves-replay.md#resume-a-battle-on-a-hex) can fail on a refused command or finish with a different result.

[`replay_session`][osrlib.persistence.replay_session] uses the opening and command log to regenerate purchases and game endings under the installed rules. It doesn't need the saved event log and omits events returned directly by listeners. For a separate command log or a save without an opening, use [`replay_game` with the original starting inputs](determinism-saves-replay.md#replay-from-a-seed-and-command-log).

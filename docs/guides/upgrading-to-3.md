# Upgrading to osrlib 3.0

## Move your files from 2.38.0

1. **Upgrade readers first.** Back up your files. Upgrade every game, editor, and service that reads them before writing with 3.0. osrlib 3.x writes schema 6 for all documents, including saves, adventures, characters, parties, and content packs. Readers from 2.x raise `SaveVersionError`. Retain the originals for those readers. If you're moving on to [osrlib 4.0](upgrading-to-4.md), upgrade readers again before writing schema 7. Never change a version stamp by hand.
2. **Load each save with `load_game` and write a new file with `save_game`.** The engine upgrades a copy, including the embedded adventure. You don't need to replay any commands.
3. **Read separate adventure files through `check_document`.** Pass the whole document so the engine can recognize an older adventure and preserve its ending.

### Convert a save

Call `upgrade_save(Path("save.json"), Path("save-3.json"))` with a new destination for each save. The function refuses to overwrite a file and reloads the result from disk.

```python
import json
from pathlib import Path

from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game, save_game


def upgrade_save(source: Path, destination: Path) -> GameSession:
    game = load_game(json.loads(source.read_text(encoding="utf-8")))
    with destination.open("x", encoding="utf-8") as output:
        json.dump(save_game(game), output)
    return load_game(json.loads(destination.read_text(encoding="utf-8")))
```

Check the restored party, clock, and mode before switching files. If `load_game` raises [`ContentValidationError`][osrlib.errors.ContentValidationError], inspect the field or reference in the error and retain the original. Register your listeners and custom monster policies again before resuming play. Calling `check_document` alone won't migrate a save.

Keep your original starting inputs and engine version for [replaying old logs](determinism-saves-replay.md#replay-from-a-seed-and-command-log) with `replay_game`. `GameSession.new` now records an opening, the state before the first command. Resaving an older game can't supply it.

The migration counts all current members as participants in an open trip. If the party is in a dungeon or has recorded defeats but lacks a starting treasure value, the engine uses its current coins and valuables. Recorded defeats still count.

### Preserve an adventure's ending

Call `read_adventure(Path("adventure.json"))` for each stamped adventure. For schema 5 and earlier, `check_document` sets `wins_on="completion"` on each quest with `concludes_adventure=True` in the returned copy.

```python
import json
from pathlib import Path

from osrlib.crawl.adventure import Adventure, validate_adventure
from osrlib.data import load_equipment, load_monsters
from osrlib.versioning import check_document


def read_adventure(source: Path) -> Adventure:
    document = json.loads(source.read_text(encoding="utf-8"))
    adventure = Adventure.model_validate(check_document(document, "adventure"))
    validate_adventure(adventure, load_monsters(), load_equipment())
    return adventure
```

If you have only the payload or build quests in Python, set `wins_on="completion"` yourself on concluding quests to preserve the old ending. New quests default to `"return"`.

## Update your game

### If you show a victory screen on `QuestCompletedEvent`

Show it on [`AdventureCompletedEvent`][osrlib.crawl.events.AdventureCompletedEvent]. A quest can finish while the party still has to fight its way home.

If you check for **`victory`** or pin **`osrlib<3`**, update your game loop before you change the dependency to `osrlib>=3,<4`. By default, the party wins once the concluding quest is complete and the party is in town with no trip open. With `wins_on="completion"`, the party can win where it stands. Use `game.mode.terminal` to stop the play loop and check the mode to choose the screen. Only `victory` means a win. Handle `left` for a voluntary departure with `LeaveAdventure()` in town and `game_over` for a fallen party or an abandoned rescue.

If a concluding quest with `wins_on="completion"` finishes during an encounter, the encounter ends as a departure and costs the usual turn. If the party survives, the engine settles the trip before victory and quest rewards, even in a dungeon. Settlement closes the trip, awards any outstanding XP, and makes retainers' shares due. A party that falls during that turn can still win after a rescue and a safe return.

An old save already in `victory` stays won. If its last trip is still open, [`game.hand_off()`](carrying-a-party.md) closes it on the exported party without a retroactive award. Skip `EndExpedition` and `LeaveAdventure` in `victory`.

### If you move the party with `PlaceParty`

`EnterDungeon` starts an expedition, one trip into a dungeon. A dungeon placement opens a trip if needed. `TravelToTown` settles it on a safe return. A town placement leaves it open unless you set `ends_expedition=True`.

In town, offer [`EndExpedition`](sessions-commands-events.md#settle-a-trip) before shopping when `PlayerView.expedition_open` is true and `party_fallen` is false. Spending coin first reduces the treasure gain. While the trip is open, `EnterDungeon` and `LeaveAdventure` can return `town.expedition.open`. After settlement, a second `EndExpedition` in town returns `town.expedition.none_open`. Check the mode again after settlement because the party may have won.

Only living participants still in the party share the default `on_return` XP award. A recruit who joins during a stop in town has to enter the dungeon to count. Participating retainers in service earn treasure shares under either XP timing. For `town.retainers.unsettled`, use `SettleRetainers` in town before setting out again.

### If you replace a fallen party

When everyone dies or turns to stone, a referee can place the party in town for a [rescue](sessions-commands-events.md#rescue-a-fallen-party). Even `ends_expedition=True` leaves the trip open. Newcomers can help, but someone who fell must recover before the party can win, settle, or return to the dungeon. Handle `party.fallen` on attempts to set out or settle before a rescue. While `party_fallen` is true, `LeaveAdventure` in town forfeits the trip and ends the game in `game_over`.

### If you script a return or grant quest rewards

Run [`review_adventure`][osrlib.crawl.review.review_adventure] with `Ruleset(referee="absent")`. For `review.quest.no_way_home`, provide a way out or [bring the party home](gates-triggers-quests.md#bring-the-party-home) with a town placement that ends the trip. During combat the interpreter holds that placement until no encounter is open. Allow `CommandHeldEvent.character_ref` to be `None` for `place_party`.

`CompleteQuest(grant_rewards=True)` resolves each reward's effects before the next. A return can settle the trip before a later coin grant, so those coins earn no treasure XP.

### If you edit `session.hiring`

Each read returns a fresh, frozen snapshot. Send `SeekRetainers` or `OfferRetainer`, or use the referee commands `SetReputation` and `SetHiringIllWill`. Read `session.hiring` again after the command.

Assignments to [attributes forwarded to state models](sessions-commands-events.md#inspect-game-state) now validate values and copy lists and dictionaries. Changing `d` after `session.flags = d` no longer changes the flags. Use `SetFlag` for replayable changes.

Without an open trip (`session.party_state.expedition is None`), assigning `treasure_snapshot_cp`, `treasure_baselines_cp`, `adventure_wages_cp`, or `defeated_monsters` raises `ValueError`. Editing the empty dictionary or list in place raises `TypeError`.

### If you read save JSON

Update readers of `session_state(game)` and `save_game(game)["payload"]`. Schema 6 introduced the [five blocks of the save payload](determinism-saves-replay.md#read-the-save-payload) that schema 7 still uses. You can still read `game.mode` and `game.clock.rounds` directly. Use `save_game` for storage because a `RefereeView` dump no longer matches the save.

| Schema 5 | Schema 6 |
| --- | --- |
| `party`, `allocator`, `ledger`, death records, deprivation, player effect IDs | Same names under `party_state` |
| `clock_rounds`, `hiring.reputation`, rest, sleep, and food counters | `party_state.clock.rounds`, `party_state.reputation` and counters under `party_state` |
| Treasure snapshot, baselines, defeats, `adventure_wages_cp` | `party_state.expedition` (`null` between trips), with wages renamed to `wages_cp` |
| Other hiring fields and `town_recruit` | `setting_state.towns[key]` using `adventure_state.key`, with `town_recruit` renamed to `recruit` |
| `dungeon_state`, monsters, NPCs, remaining exploration fields, flags, quests and progress | `adventure_state`, with `dungeon` for the map state and `monsters` and `npcs` indexed by ID |
| `adventure` | `adventure` |
| Mode, encounter, battle, ruleset, seed, streams, handle key, held commands and logs | Same names under `run` |

Preserve the full document, including optional `items` and `spells` definitions in party, town, and adventure state. Test `game.adventure_state.won_round is not None` because round zero counts.

### If you store IDs or look up equipment and spells

Refresh cached IDs after [migration](determinism-saves-replay.md#load-an-older-save). For duplicate magic item or valuable IDs, only the first in lookup order retains the ID. The engine updates references in sword light effects and tactical declarations, removes stale effect links, and leaves logged IDs unchanged.

`validate_adventure` reserves `@<key>/<id>` for content from other adventures. The key matches `[a-z0-9][a-z0-9_-]{0,39}` and the ID is nonempty. Rename a local `@mines/silver-key` to an unused ID such as `silver-key` and update every reference. Check spell effect kinds and monster disease kinds too. Older saves with reserved IDs still play, but `check_hand_off()` reports `session.hand_off.reserved_id`.

Preserve the full IDs from [`PlayerView`](views-and-visibility.md) in commands and storage, allowing up to 242 characters for qualified item and spell IDs. Use `item_names` and `spell_names` for display. `GameSession.effective_equipment` and `effective_spells` omit definitions from other adventures.

### If you copy characters into a new game

A plain `Party` starts at round zero. `GameSession.new` assigns missing IDs past existing numbers, replaces duplicate magic item and valuable IDs, clears old effect links and stat modifiers, and reapplies worn effects. Read IDs after starting. Death and petrification persist. To continue with the same clock and active effects, [hand off the party](carrying-a-party.md#start-the-next-adventure).

## What to adopt next

- [Replay a save](determinism-saves-replay.md#replay-a-save) with `replay_session(document)` when `game.opening is not None`.
- [Carry a party between adventures](carrying-a-party.md) after a win or voluntary departure by passing the hand-off's `party_state` and `setting_state` to `GameSession.new`.
- [Check a start](carrying-a-party.md#handle-a-refusal) with `GameSession.check_new` or catch `StartRefused`, a subclass of `ContentValidationError`, and inspect its `rejections`.
- [Save the party on its own](carrying-a-party.md#choose-what-to-save) with `save_party_state` and `load_party_state` when you don't need the towns, adventure progress, or logs.

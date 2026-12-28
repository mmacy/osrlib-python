# Determinism, saves, and replay

To reproduce a bug, pass the whole save document to [`replay_session`][osrlib.persistence.replay_session]. To continue playing from the point where you saved, pass it to [`load_game`][osrlib.persistence.load_game].

## Replay a save

[`GameSession.new`][osrlib.crawl.session.GameSession.new] records the **opening**, a snapshot of the game before the first command. `replay_session` starts a new [`GameSession`][osrlib.crawl.session.GameSession] from that opening and runs the accepted commands in order. You don't need a separate copy of the party, the adventure, or the seed.

This example checks whether replay reaches the same state as the original game. The [complete program](#the-complete-program) defines `new_party` and `build_adventure`.

```{.python .no-run}
from osrlib.persistence import replay_session, save_game

session = GameSession.new(new_party(7), build_adventure(), seed=7)
entered = session.execute(EnterDungeon(dungeon_id="crypt"))
moved = session.execute(MoveParty(direction=Direction.EAST))
assert entered.accepted and moved.accepted

document = save_game(session)
replayed = replay_session(document)
assert save_game(replayed) == document
```

You can inspect the opening through [`GameSession.opening`][osrlib.crawl.session.GameSession.opening] or `document["payload"]["run"]["opening"]`. It includes the starting party, setting, and adventure states, the adventure key and digest, the seed, the ruleset, and the engine version. If the party started two abreast, replay starts two abreast even if the party later changed formation. The opening adds a copy of the starting states to each save, including any progress from earlier visits, even if you omit the event log. Neither the player view nor the referee view includes it.

For a game started with [`Campaign.open`][osrlib.crawl.campaign.Campaign.open], the opening also includes `campaign_id` and `run_number`. [`Campaign.close`][osrlib.crawl.campaign.Campaign.close] checks those fields and a digest of the opening, without its listener data, against the open run. The adventure, setting, and placement must also match the campaign's copies. A standalone game's opening has neither identifier, even after you [turn the game into run 1](campaigns.md#turn-a-finished-game-into-a-campaign). Replay that run from the original game save.

A [return visit](campaigns.md#return-to-an-adventure) starts in `returning`. You can save before or after `ResumeAdventure`. After loading, register listeners and send it only if the game is still in `returning`. Replay starts in that mode and repeats the command if the log includes it.

Each [random stream](../reference/rng-streams.md) starts from the master seed, so the same commands under the same rules draw the same rolls. Replay uses the player-handle key from the save, or derives it from the seed if you omitted it. For an exact replay, use the same osrlib version. `replay_session` doesn't require a version match or compare the final states for you. Custom monster action policies and direct edits to the game aren't in the log. [Listeners](#listeners-during-replay) can also affect what matches.

`load_game` checks the structure of an opening when present. For example, if the opening lacks `party_state`, the save won't load. `replay_session` also validates the starting state and requires the opening's seed, ruleset, and adventure key to match the save's. It compares the adventure digest only when the installed osrlib version matches the one that recorded the opening. A missing opening or a failed check raises [`ContentValidationError`][osrlib.errors.ContentValidationError] during replay.

**Saves from before 3.0 have no opening.** Loading and saving them again leaves `GameSession.opening` set to `None`. You can still [replay the log](#replay-from-a-seed-and-command-log) if you saved the starting inputs separately.

## Saves

Call [`save_game`][osrlib.persistence.save_game] between any two commands, even [in the middle of a tactical round](tactical-combat.md#save-in-the-middle-of-a-round). Store the whole dictionary as JSON. Pass the decoded document to `load_game` to restore the [`GameSession`][osrlib.crawl.session.GameSession] with each random stream at the point where it stopped.

```{.python .no-run}
document = save_game(session)
restored = load_game(json.loads(json.dumps(document)))
assert save_game(restored) == document
```

`load_game` restores the game directly from saved state. If you don't need the event history, pass `include_event_log=False` to `save_game` for a smaller file. Register your [listeners](listeners-and-flags.md) and custom monster action policies again before the next command. The save includes each listener's data, but you supply the Python code.

### Read the save payload

If you read JSON fields directly, check the document's [schema version](#schema-versions-and-migrations) first. In schema 7, `document["payload"]` contains five blocks. [`session_state`][osrlib.persistence.session_state] returns the same five blocks without the document envelope.

| Block | What to read here |
| --- | --- |
| [`party_state`][osrlib.crawl.states.PartyState] | The current `party`, `clock.rounds`, starting hour, ID counters, active effects, employer reputations, rest and food counters, and `expedition` (`null` when no trip is open). |
| [`setting_state`][osrlib.crawl.states.SettingState] | Look up applicants, departed candidates, ill will, and the waiting recruit in `towns`. Use `adventure_state.key` without a map or `"<setting ID>:<town ID>"` on one. The `regions` dictionary indexes map changes by setting ID. |
| [`adventure_state`][osrlib.crawl.states.AdventureState] | The explored `dungeon` and the party's location. This block also includes `monsters` and `npcs` indexed by ID, `flags`, `flag_rounds`, `listener_state`, `fired_triggers`, `journal`, and [`quests`](gates-triggers-quests.md). |
| [`adventure`][osrlib.crawl.adventure.Adventure] | The adventure, including the setting and placement used for play. The save stores the pair once even when you supplied it separately. You don't need a separate adventure file to resume play. |
| `run` | The ruleset, mode, open encounter or battle, held commands, master seed, RNG stream positions, supplied player-handle key in hex, `command_log`, and optional `event_log` and `opening`. |

For [overland travel](overland-travel.md), keep [`party_state.journey`][osrlib.crawl.states.Journey] on the server. It records the party's true hex (`at`), its estimate while lost (`reckoned`), and discoveries made while lost (`notes`). Underground, `entered` preserves the true entry hex even if a tunnel changes `at`.

The journey also records progress across the hex, time marched, rest owed, the day's deviation (`day.veer`), and pending foraging rolls (`forages`). [`replay_session`][osrlib.persistence.replay_session] starts from the opening position, including a start on the road. You can still load games saved by osrlib 3.2 on a map and games saved by 3.1 without one. Every save that osrlib 4.0 writes uses schema 7, whether or not the party [fights on a hex](#resume-a-battle-on-a-hex).

For example, read the mode from `document["payload"]["run"]["mode"]` and the elapsed rounds from `document["payload"]["party_state"]["clock"]["rounds"]`. In Python you can still read `restored.mode` and `restored.clock.rounds` directly.

Keep the complete save on the server or with the referee. It includes hidden content and the seed that determines future rolls. Use the [player view](views-and-visibility.md) for a player's screen.

## Save a party between adventures

Call [`save_campaign`][osrlib.persistence.save_campaign] after adding or placing an adventure and after opening, closing, or abandoning a run. [Save the open game separately](campaigns.md#decide-what-to-save) to resume play. A campaign save includes the latest hand-off, even when the party left an adventure on the road with a trip still open.

On a [campaign map](campaigns.md#play-on-a-map), `payload.setting` contains the setting once. Each placed entry in `payload.adventures` has its `placement` alongside `adventure`, even if the author bundled both documents. [`load_campaign`][osrlib.persistence.load_campaign] restores the pair on each placed adventure and checks the party's journey, open trip, towns, and known sites against the map and run history. You can still load campaigns saved by 3.2 on a map and campaigns saved by 3.1 without one.

Look up changes in `campaign.setting_state.regions[setting.id]`. [`RegionState.flags`][osrlib.crawl.states.RegionState.flags] contains the setting's flag values and [`flag_rounds`][osrlib.crawl.states.RegionState.flag_rounds] records when each was last written. An adventure's saved values reflect its last visit. Opening it again updates [shared flags](gates-triggers-quests.md#share-a-flag-between-adventures) from the region.

For a single hand-off after victory or a voluntary departure, call [`GameSession.hand_off`][osrlib.crawl.session.GameSession.hand_off]. Pass the result's `party_state` to [`save_party_state`][osrlib.persistence.save_party_state] and store the complete `party_state` document. Pass it to [`load_party_state`][osrlib.persistence.load_party_state] when you're ready to [start the next adventure](carrying-a-party.md). The party retains its clock, effects, items, retainers, and companions. The document can reveal hidden information, so store it with the referee.

Save the whole game if you need the towns, map, or logs too. A party document alone can't [continue an open trip](carrying-a-party.md#continue-on-the-same-map). To replay an adventure that started from a hand-off, use `replay_session` on that adventure's save. The opening includes the incoming state, so you don't have to replay earlier adventures.

## Save a setting for reuse

Store the dictionary from [`save_setting`][osrlib.persistence.save_setting] as JSON. Its `kind` is `"setting"`. The [setting document](settings-and-hex-maps.md#validate-and-save-the-ashvale) contains the original hex map, towns, and monsters. Save each adventure's placement separately or bundle it with the setting in the adventure. Pass the decoded setting document to [`load_setting`][osrlib.persistence.load_setting], then call [`validate_setting`][osrlib.crawl.adventure.validate_setting] to check the map and references.

## Replay from a seed and command log

Use [`replay_game`][osrlib.persistence.replay_game] for a command log you stored without a save or a game you started before 3.0. If you have an older save, load it with `load_game` to get `master_seed`, `adventure`, `ruleset`, and `command_log`. You still need the starting characters, since the party can change during play.

To record a separate log for a game that starts with a plain `Party`, call [`party_to_document`][osrlib.core.character.party_to_document] before `GameSession.new` assigns member IDs. Store the result with the seed, adventure, ruleset, and log.

```{.python .no-run}
party = new_party(7)
starting_party = party_to_document(party.members)
game = GameSession.new(party, build_adventure(), seed=7)
entered = game.execute(EnterDungeon(dungeon_id="crypt"))
assert entered.accepted

from_log = replay_game(
    seed=7,
    party_document=starting_party,
    adventure=game.adventure,
    ruleset=game.ruleset,
    commands=game.command_log,
)
assert save_game(from_log) == save_game(game)
```

The `party` document from `party_to_document` contains only the characters. If the party starts with retainer or companion records, copy them before play and pass them to `replay_game` as `retainers` and `companions`. The log already includes commands that added members during play. Only the opening records the starting formation.

Pass the original `player_handle_key` if you supplied one and the log includes feature handles. If you omit the key, `replay_game` derives it from the master seed.

For a networked game, generate an independent random key of at least 32 bytes and keep it on the server. osrlib uses HMAC-SHA-256 to turn a fully qualified authored feature reference or a generated cache key into an opaque `feature:` handle. A server key prevents a client that supplies the master seed from controlling the handles. The seed-derived fallback is a deterministic pseudonym, not confidential from someone who knows or can guess the seed.

Pass `recorded_engine_version` to `replay_game` to require the same osrlib version that recorded the log. A mismatch raises [`ReplayVersionError`][osrlib.errors.ReplayVersionError]. Both replay functions raise `ContentValidationError` if the game rejects a logged command.

## Listeners during replay

Both replay functions run without listeners. The log already includes commands that listeners issued, such as trigger consequences from [`Interpreter`][osrlib.crawl.interpreter.Interpreter] or XP awards from a custom listener. Registering those listeners in a manual replay loop would issue the commands twice.

A multi-day [`Rest`][osrlib.crawl.commands.Rest] appears in the log as individual one-day rests. A [`Wait`][osrlib.crawl.commands.Wait] with `until_pursuit_ends` appears as one-round waits. The log includes any commands that listeners issued between those steps. After a long rest, the engine logs [`ConcludeRest`][osrlib.crawl.commands.ConcludeRest] so replay also emits [`RestEndedEvent`][osrlib.crawl.events.RestEndedEvent]. Your client never sends `ConcludeRest`.

Use `load_game` if you need a listener's private `listener_state` or the events it returned directly from `handle`. Replay omits both. To make a listener's changes reproducible, record them with commands such as [`SetFlag`][osrlib.crawl.commands.SetFlag]. See [Listeners and flags](listeners-and-flags.md).

If you replay commands yourself with `GameSession.execute`, you can register listeners that only observe the game, for example to annotate events. If your game uses custom monster action policies, install them in your loop at the same point as in the original game.

## Schema versions and migrations

Follow [Upgrading to osrlib 4.0](upgrading-to-4.md) before writing schema 7 documents, reading older event logs or resuming a tactical game on a hex map.

If you're moving from 2.38.0, follow [Upgrading to osrlib 3.0](upgrading-to-3.md) to convert your saves and preserve the endings of your adventures.

Every stamped document has four keys, `kind`, `schema_version`, `engine_version`, and `payload`. [`stamp_document`][osrlib.versioning.stamp_document] creates this envelope and [`check_document`][osrlib.versioning.check_document] checks it.

- [`SCHEMA_VERSION`][osrlib.versioning.SCHEMA_VERSION] is `7` for every document kind, including adventures, settings, characters, parties, campaigns, content packs, and saves. New optional fields can use the same version. Renaming a field, removing one, or changing its meaning requires a new version.
- [`engine_version`][osrlib.versioning.engine_version] identifies the installed package. Loading can work across releases even when a rules change would alter the outcome of a replay.

**Engines before osrlib 4.0 refuse schema 7 documents** with [`SaveVersionError`][osrlib.errors.SaveVersionError], even for an adventure whose content hasn't changed. If you publish adventures for older games, retain the original documents for those readers.

### Load an older save

Pass the original document to `load_game`. It runs [`MIGRATIONS`][osrlib.persistence.MIGRATIONS] on a copy of the payload, one schema version at a time. To store the upgraded document, call `save_game` on the result. Changing the version stamp alone leaves the old fields in place.

[`migrate_6_to_7`][osrlib.persistence.migrate_6_to_7] changes only the saved event log. It removes the English `reason` from game endings and expands purchase lots to individual units in purchase order. The command log still lists lots.

If you store events separately, [`parse_any_event`][osrlib.crawl.events.parse_any_event] reads the old records too. Both readers recognize `"the party has fallen"` as `cause="party_fallen"` and use the shop's lot sizes for purchases that omit `item_quantities`. Records from osrlib 1.x lack `origin`, so a purchase can look identical to a grant. Both readers leave those IDs unchanged.

Re-saving a pre-2.19.0 purchase with osrlib 2.19.0 through 3.2.0 added `"item_quantities": {}` but kept one ID per lot. `load_game` expands the purchase by matching the buyer and ordered IDs to a logged `purchase_equipment` command. On a separate event log, `parse_any_event` has no command log to compare and leaves the re-saved purchase listed by lot.

[`migrate_5_to_6`][osrlib.persistence.migrate_5_to_6] groups the flat fields into the five blocks and repairs older saves as it goes.

- **Trips.** The migration fills in missing treasure baselines, the value each member brought on the trip. If the party is in a dungeon or has pending monster defeats but lacks a treasure snapshot, the trip starts with the value of the party's current coins and valuables. Recorded defeats still count.
- **Item IDs.** When magic items or valuables share an instance ID, the first in the engine's lookup order retains it. The others get fresh IDs. For example, if two members each have one flaming sword and both swords have the same ID, the light on the second member follows that sword's new ID. The command and event logs retain the original IDs.
- **Effects.** The migration drops stale references on equipment and removes conditions and modifiers that the referenced effect doesn't grant to that creature. If two characters refer to one blindness effect, only its target stays blind. A petrified creature with a stale reference gets a new petrification effect and stays a statue.

`load_game` validates each block against its model and checks references across blocks. Without a map, `setting_state.towns` must include the town named by `adventure_state.key`. With a map, it must include the home town and any town the party is visiting. A game in `traveling` needs a `wilderness` location and a journey on that map. If a block or reference fails validation, `load_game` raises [`ContentValidationError`][osrlib.errors.ContentValidationError].

### Resume a battle on a hex

A [fight on a hex](overland-travel.md#fight-in-the-open) keeps the `wilderness` location through `encounter`, `battle` and `tactical`. Read the mode after loading to resume in the right phase.

- In `battle` on a hex, [`BattleState.range_scale`][osrlib.crawl.battle.BattleState.range_scale] is 3 and there's no grid. The referee can already have supplied a field.
- In `tactical` on a hex, the ruleset must allow tactical combat. The grid has no underlying dungeon map (`field` is `None`). The scale is 1, as in a dungeon, so the save omits it.
- [`TacticalBattle.opened_after`][osrlib.crawl.tactical.TacticalBattle.opened_after] counts completed rounds before the grid opened. It must be less than `battle.round` while a round is open. [`approaching`][osrlib.crawl.tactical.TacticalBattle.approaching] maps each approaching group ID to its distance from the party's anchor in feet. Saves omit a zero count and an empty map. An approaching group must still be in the fight, at least 120 feet away, with nobody placed, waiting or gone by an exit. A save at exactly 120 feet preserves [the round of warning before entry](tactical-combat.md#track-approaching-groups).

**Loading a 3.2.0 save doesn't open the grid.** Under `combat_mode="tactical"`, the next abstract round or a group joining can [trigger the switch](tactical-combat.md#switch-to-the-grid-on-a-hex). Members already in melee can still strike that round. If the fight ends first, no grid opens. Keep the original if you need to go back to 3.2.0. That version can't read schema 7, so it refuses every save written by 4.0.

**Replay a 3.2.0 fight with 3.2.0 for the same result.** [`replay_session`][osrlib.persistence.replay_session] applies the installed rules. A logged melee attack can get `combat.attack.out_of_reach` or a `ResolveBattleRound` after the switch can get `session.command.wrong_mode`. Either refusal raises `ContentValidationError`. Even if every command succeeds, the new closing limit can change the outcome. A log that never reaches the limit or triggers the switch plays as before. To [check the version before replay](#replay-from-a-seed-and-command-log), pass `recorded_engine_version` to `replay_game`.

### Limits on older saves

Four limits can keep a save from loading. The first is on the ids in an adventure. Up to 2.36.0, an id in an adventure could have any length, and `load_game` now refuses a save whose adventure has an id or a flag key longer than [`MAX_ID_LENGTH`][osrlib.crawl.adventure.MAX_ID_LENGTH], 200 characters. It raises the [`ContentValidationError`][osrlib.errors.ContentValidationError] that [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] raises for that adventure, with the path of each such id. A flag key that a command sets during play has no such limit.

The second is on the party. `load_game` refuses a save whose party has more than [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members, 100, or a member with an id longer than [`MAX_ID_LENGTH`][osrlib.crawl.adventure.MAX_ID_LENGTH]. It raises [`ContentValidationError`][osrlib.errors.ContentValidationError], as [`GameSession.new`][osrlib.crawl.session.GameSession.new] does for a starting party over either limit. osrlib 2.37.0 and earlier could write such a save.

The third applies to each town. It can have at most 120 applicants for hire, each with an ID no longer than [`MAX_ID_LENGTH`][osrlib.crawl.adventure.MAX_ID_LENGTH].

The fourth is on what a game repeats. Up to 2.37.0, a name, a text, or a template could have any length, and `load_game` now refuses a save whose adventure has a name over [`MAX_NAME_LENGTH`][osrlib.crawl.adventure.MAX_NAME_LENGTH], 200 characters, a text over [`MAX_TEXT_LENGTH`][osrlib.crawl.adventure.MAX_TEXT_LENGTH], 20,000, or a bundled monster, item, or spell over [`MAX_TEMPLATE_LENGTH`][osrlib.crawl.adventure.MAX_TEMPLATE_LENGTH], 20,000 as JSON. It refuses the same in the template that each monster and each stack of items in the save has of its own. To rescue an older one, shorten what the error lists in the save's JSON.

## The complete program

```python
import json

from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character, party_to_document
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EnterDungeon, MoveParty
from osrlib.crawl.dungeon import Direction, DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game, replay_game, replay_session, save_game
from osrlib.versioning import SCHEMA_VERSION, engine_version


def build_adventure() -> Adventure:
    # The smallest adventure: a town and a one-corridor dungeon, two cells joined west-east.
    passage = LevelSpec(number=1, width=2, height=1, entrance=(0, 0), edges={"1,0:west": Edge(kind=EdgeKind.OPEN)})
    crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(passage,))
    town = TownSpec(name="Startingdale", travel_turns={"crypt": 1})
    return Adventure(name="A First Delve", town=town, dungeons=(crypt,))


def new_party(seed: int) -> Party:
    # Create the character before starting the game.
    rules = Ruleset()
    creation = RngStreams(master_seed=seed).get(CHARACTER_CREATION_STREAM)
    fighter = create_character(
        name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=creation
    )
    return Party(members=[fighter.character])


session = GameSession.new(new_party(7), build_adventure(), seed=7)
entered = session.execute(EnterDungeon(dungeon_id="crypt"))
moved = session.execute(MoveParty(direction=Direction.EAST))
assert entered.accepted and moved.accepted

# Replay the save without supplying any starting inputs.
document = save_game(session)
replayed = replay_session(document)
assert save_game(replayed) == document

# Resume from the saved state without executing commands.
restored = load_game(json.loads(json.dumps(document)))
assert save_game(restored) == document
assert document["schema_version"] == SCHEMA_VERSION
assert document["engine_version"] == engine_version()

# Compare the save payload with the restored GameSession.
payload = document["payload"]
assert payload["run"]["mode"] == restored.mode.value
assert payload["run"]["opening"] == restored.opening
assert payload["party_state"]["clock"]["rounds"] == restored.clock.rounds
assert payload["adventure_state"]["key"] in payload["setting_state"]["towns"]
assert payload["adventure"]["name"] == restored.adventure.name

# Record the starting characters separately when you store only a command log.
party = new_party(7)
starting_party = party_to_document(party.members)
game = GameSession.new(party, build_adventure(), seed=7)
entered = game.execute(EnterDungeon(dungeon_id="crypt"))
assert entered.accepted

from_log = replay_game(
    seed=7,
    party_document=starting_party,
    adventure=game.adventure,
    ruleset=game.ruleset,
    commands=game.command_log,
)
assert save_game(from_log) == save_game(game)
```

## Where next

- [Using the rules without a session](rules-without-a-session.md) - calling kernel functions directly with `RngStreams`.
- [RNG streams](../reference/rng-streams.md) - named RNG streams used by `GameSession`.
- [Sessions, commands, and events](sessions-commands-events.md) - executing commands that record to `command_log`.
- [Carrying a party between adventures](carrying-a-party.md) - saving a party and starting another adventure.

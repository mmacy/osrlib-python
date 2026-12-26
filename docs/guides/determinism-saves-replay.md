# Determinism, saves, and replay

Every random draw in osrlib comes from an explicit, named [`RngStream`][osrlib.core.rng.RngStream] forked from a session's master seed rather than from Python's `random` module or global state (see [RNG streams](../reference/rng-streams.md)). Given the same master seed, starting party, adventure, `Ruleset`, accepted command sequence, player-handle key, and engine version, osrlib produces an identical game state every time. Omitting `player_handle_key` from [`GameSession.new`][osrlib.crawl.session.GameSession.new] deterministically derives it from the seed:

```{.python .no-run}
def play(seed: int) -> tuple[dict, GameSession]:
    party = new_party(seed)
    pre_session_party = party_to_document(party.members)  # capture before GameSession.new assigns IDs
    session = GameSession.new(party, build_adventure(), seed=seed)
    session.execute(EnterDungeon(dungeon_id="crypt"))
    session.execute(MoveParty(direction=Direction.EAST))
    return pre_session_party, session


pre_session_party, session_a = play(seed=7)
_, session_b = play(seed=7)
assert save_game(session_a) == save_game(session_b)
```

Use [`load_game`][osrlib.persistence.load_game] to resume play. Use [`replay_game`][osrlib.persistence.replay_game] to reproduce a bug or audit a game by running the accepted commands again.

## Saves

Call [`save_game`][osrlib.persistence.save_game] between any two commands, even [in the middle of a tactical round](tactical-combat.md#save-in-the-middle-of-a-round). Store the whole dictionary as JSON. Pass the decoded document to `load_game` to restore the [`GameSession`][osrlib.crawl.session.GameSession] with each random stream at the point where it stopped.

```{.python .no-run}
document = save_game(session_a)
restored = load_game(json.loads(json.dumps(document)))
assert save_game(restored) == document
```

`load_game` restores the game directly from saved state. If you don't need the event history, pass `include_event_log=False` to `save_game` for a smaller file. Register your [listeners](listeners-and-flags.md) and custom monster action policies again before the next command. The save includes each listener's data, but you supply the Python code.

### Read the save payload

If you read JSON fields directly, check the document's [schema version](#schema-versions-and-migrations) first. In schema 6, `document["payload"]` contains five blocks. [`session_state`][osrlib.persistence.session_state] returns the same five blocks without the document envelope.

| Block | What to read here |
| --- | --- |
| [`party_state`][osrlib.crawl.states.PartyState] | The current `party`, `clock.rounds`, starting hour, ID counters, active effects, employer reputations, rest and food counters, and `expedition` (`null` when no trip is open). |
| [`setting_state`][osrlib.crawl.states.SettingState] | Look up the current town in `towns` by `adventure_state.key` for its applicants, departed candidates, ill will, and waiting recruit. |
| [`adventure_state`][osrlib.crawl.states.AdventureState] | The explored `dungeon` and the party's location. This block also includes `monsters` and `npcs` indexed by ID, `flags`, `flag_rounds`, `listener_state`, `fired_triggers`, `journal`, and [`quests`](gates-triggers-quests.md). |
| [`adventure`][osrlib.crawl.adventure.Adventure] | The adventure as written, including its town, dungeon maps, and quest definitions. You don't need a separate adventure file to resume play. |
| `run` | The ruleset, mode, open encounter or battle, held commands, master seed, RNG stream positions, supplied player-handle key in hex, `command_log`, and optional `event_log`. |

For example, read the mode from `document["payload"]["run"]["mode"]` and the elapsed rounds from `document["payload"]["party_state"]["clock"]["rounds"]`. In Python you can still read `restored.mode` and `restored.clock.rounds` directly.

Keep the complete save on the server or with the referee. It includes hidden content and the seed that determines future rolls. Use the [player view](views-and-visibility.md) for a player's screen.

## Replay from a seed and command log

Call [`replay_game`][osrlib.persistence.replay_game] with the master seed, the pre-session party document, the adventure, the `Ruleset`, and the recorded `command_log` to rebuild a session from scratch without a save file. When the log contains feature handles created under a supplied key, pass that key as `player_handle_key`. A replay with no key derives one from the master seed, which matches old sessions and new sessions that omitted the key. Capture `pre_session_party = party_to_document(party.members)` ([`party_to_document`][osrlib.core.character.party_to_document]) *before* passing `party` to [`GameSession.new`][osrlib.crawl.session.GameSession.new], because `GameSession.new` assigns session-scoped member IDs in party order when play begins:

```{.python .no-run}
replayed = replay_game(
    seed=7,
    party_document=pre_session_party,
    adventure=build_adventure(),
    ruleset=Ruleset(),
    commands=session_a.command_log,
)
assert save_game(replayed, include_event_log=False) == save_game(session_a, include_event_log=False)
```

For a networked game, generate an independent random key of at least 32 bytes and keep it on the server. osrlib uses HMAC-SHA-256 to turn a fully qualified authored feature reference or a generated cache key into an opaque `feature:` handle. A server key prevents a client that supplies the master seed from controlling the handles. The seed-derived fallback is a deterministic pseudonym, not confidential from someone who knows or can guess the seed.

`replay_game` builds the starting party from the members you pass, which makes each one a player character. When the game started from a [`Party`][osrlib.crawl.party.Party] with retainer or companion records, pass the same records in `retainers` and `companions`, and keep them with the seed and the command log. A companion who joined during play through `JoinParty` needs nothing extra, because the command that added them is in the log.

Pass `recorded_engine_version` to `replay_game` when you want it to verify that the installed engine version matches the version that recorded the log. On a mismatch, `replay_game` raises [`ReplayVersionError`][osrlib.errors.ReplayVersionError]. If any logged command is rejected during replay, `replay_game` raises [`ContentValidationError`][osrlib.errors.ContentValidationError], because `command_log` records only accepted commands.

### Listeners during replay

`replay_game` runs with no listeners registered. Commands that listeners issued during original play (such as trigger consequences from [`Interpreter`][osrlib.crawl.interpreter.Interpreter] or XP awards from a custom listener) are already in `command_log`, so re-executing the log reproduces all state changes those commands caused.

The log never contains a command that does the work of several, which is a [`Rest`][osrlib.crawl.commands.Rest] with `days` above 1 or a [`Wait`][osrlib.crawl.commands.Wait] with `until_pursuit_ends`. It contains the one-day rests or the one-round waits that ran, with any commands that listeners ran between them. After a long rest, the session writes a [`ConcludeRest`][osrlib.crawl.commands.ConcludeRest] to the log, which emits the [`RestEndedEvent`][osrlib.crawl.events.RestEndedEvent] in the replay as it did in the game. The session writes that command itself, so your client never sends it.

Replay does not rebuild two listener outputs that bypass `command_log`: a listener's private `listener_state` dict and any events a listener returned directly from `handle`. In a replayed session, `listener_state` is empty and `event_log` omits listener-returned events:

- Use [`load_game`][osrlib.persistence.load_game] instead of `replay_game` when resuming play and preserving `listener_state` and `event_log`.
- Have listeners record durable state through referee commands such as [`SetFlag`][osrlib.crawl.commands.SetFlag] when `replay_game` must reproduce that state (see [Listeners and flags](listeners-and-flags.md)).

If you write a custom replay loop that creates a `GameSession` and feeds logged commands to `execute` manually, you may register purely observational listeners (listeners that update `listener_state` or return annotation events without calling `execute`). Do not register command-issuing listeners (especially [`Interpreter`][osrlib.crawl.interpreter.Interpreter]) during a manual replay, because `command_log` already includes the commands they issued during play and running them again would duplicate those commands.

## Schema versions and migrations

Every stamped document has four keys, `kind`, `schema_version`, `engine_version`, and `payload`. [`stamp_document`][osrlib.versioning.stamp_document] creates this envelope and [`check_document`][osrlib.versioning.check_document] checks it.

- [`SCHEMA_VERSION`][osrlib.versioning.SCHEMA_VERSION] is `6` for every document kind, including adventures, characters, parties, content packs, and saves. New optional fields can use the same version. Renaming a field, removing one, or changing its meaning requires a new version.
- [`engine_version`][osrlib.versioning.engine_version] identifies the installed package. Loading can work across releases even when a rules change would alter the outcome of a replay.

**Engines before osrlib 3.0 refuse schema 6 documents** with [`SaveVersionError`][osrlib.errors.SaveVersionError], even for an adventure whose content hasn't changed. If you publish adventures for older games, retain the original documents for those readers.

### Load an older save

Pass the original document to `load_game`. It runs [`MIGRATIONS`][osrlib.persistence.MIGRATIONS] on a copy of the payload, one schema version at a time. To store the upgraded document, call `save_game` on the result. Changing the version stamp alone leaves the old fields in place.

[`migrate_5_to_6`][osrlib.persistence.migrate_5_to_6] groups the flat fields into the five blocks and repairs older saves as it goes.

- **Trips.** The migration fills in missing treasure baselines, the value each member brought on the trip. If the party is in a dungeon or has pending monster defeats but lacks a treasure snapshot, the trip starts with the value of the party's current coins and valuables. Recorded defeats still count.
- **Item IDs.** When magic items or valuables share an instance ID, the first in the engine's lookup order retains it. The others get fresh IDs. For example, if two members each have one flaming sword and both swords have the same ID, the light on the second member follows that sword's new ID. The command and event logs retain the original IDs.
- **Effects.** The migration drops stale references on equipment and removes conditions and modifiers that the referenced effect doesn't grant to that creature. If two characters refer to one blindness effect, only its target stays blind. A petrified creature with a stale reference gets a new petrification effect and stays a statue.

`load_game` validates each block against its model and checks references across blocks. For example, `setting_state.towns` must include the town named by `adventure_state.key`. If a block or reference fails validation, `load_game` raises [`ContentValidationError`][osrlib.errors.ContentValidationError].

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
from osrlib.persistence import load_game, replay_game, save_game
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


def play(seed: int) -> tuple[dict, GameSession]:
    party = new_party(seed)
    pre_session_party = party_to_document(party.members)  # capture before GameSession.new assigns IDs
    session = GameSession.new(party, build_adventure(), seed=seed)
    session.execute(EnterDungeon(dungeon_id="crypt"))
    session.execute(MoveParty(direction=Direction.EAST))
    return pre_session_party, session


# Both games use the same seed and commands.
pre_session_party, session_a = play(seed=7)
_, session_b = play(seed=7)
assert save_game(session_a) == save_game(session_b)

# Resume from JSON and check that the save is unchanged.
document = save_game(session_a)
restored = load_game(json.loads(json.dumps(document)))
assert save_game(restored) == document
assert document["schema_version"] == SCHEMA_VERSION
assert document["engine_version"] == engine_version()

# load(save) and replay(seed, commands) reach identical state from the pre-session party document.
replayed = replay_game(
    seed=7,
    party_document=pre_session_party,
    adventure=build_adventure(),
    ruleset=Ruleset(),
    commands=session_a.command_log,
)
assert save_game(replayed, include_event_log=False) == save_game(session_a, include_event_log=False)

# Inspect the same game through the schema 6 payload and the restored GameSession.
payload = document["payload"]
assert payload["run"]["mode"] == restored.mode.value
assert payload["party_state"]["clock"]["rounds"] == restored.clock.rounds
assert payload["adventure_state"]["key"] in payload["setting_state"]["towns"]
assert payload["adventure"]["name"] == restored.adventure.name
```

## Where next

- [Using the rules without a session](rules-without-a-session.md) - calling kernel functions directly with `RngStreams`.
- [RNG streams](../reference/rng-streams.md) - named RNG streams used by `GameSession`.
- [Sessions, commands, and events](sessions-commands-events.md) - executing commands that record to `command_log`.

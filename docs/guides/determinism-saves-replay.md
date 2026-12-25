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

You can inspect the opening through [`GameSession.opening`][osrlib.crawl.session.GameSession.opening] or `document["payload"]["run"]["opening"]`. It includes the starting party, setting, and adventure states, the adventure key and digest, the seed, the ruleset, and the engine version. If the party started two abreast, replay starts two abreast even if the party later changed formation. The opening adds roughly the size of the starting party to each save, even if you omit the event log. Neither the player view nor the referee view includes it.

Each [random stream](../reference/rng-streams.md) starts from the master seed, so the same commands under the same rules draw the same rolls. Replay uses the player-handle key from the save, or derives it from the seed if you omitted it. For an exact replay, use the same osrlib version. `replay_session` doesn't require a version match or compare the final states for you. Custom monster action policies and direct edits to the game aren't in the log. [Listeners](#listeners-during-replay) can also affect what matches.

`load_game` checks the structure of an opening when present. For example, if the opening lacks `party_state`, the save won't load. Only `replay_session` checks whether that starting party is valid. It also checks the adventure digest if the installed engine version matches the one that recorded the opening. A missing or invalid opening or a rejected command raises [`ContentValidationError`][osrlib.errors.ContentValidationError] during replay.

**Saves from before 3.0 have no opening.** Loading and saving them again leaves `GameSession.opening` set to `None`. You can still [replay the log](#replay-from-a-seed-and-command-log) if you saved the starting inputs separately.

## Saves

Call [`save_game`][osrlib.persistence.save_game] to serialize a running [`GameSession`][osrlib.crawl.session.GameSession] to a JSON-compatible dict. The save includes the party, the embedded adventure, dungeon exploration state, the clock, the master seed, every RNG stream's current position, referee and authored progress (`flags`, the round of each flag's last write in `flag_rounds`, `listener_state`, `fired_triggers`, `journal`, and `quests`), `command_log`, and `event_log` (see [Listeners and flags](listeners-and-flags.md) and [Gates, triggers, and quests](gates-triggers-quests.md)). If the session has a supplied `player_handle_key`, the save stores it as hex so a restore produces the same opaque feature handles. A save can fall between any two commands, in the middle of a battle included. A tactical battle's round spans many commands, and the save contains the whole round in progress, so a game loaded mid-round plays on as the uninterrupted game ([Tactical combat](tactical-combat.md#save-in-the-middle-of-a-round)). A full save is a server or referee artifact because it also contains the master seed and other hidden state. Don't send it as a player export.

Call [`load_game`][osrlib.persistence.load_game] to restore a `GameSession` from that dict (or decoded JSON), including its exact RNG stream positions, so play continues drawing from where it stopped:

```{.python .no-run}
document = save_game(session)
restored = load_game(json.loads(json.dumps(document)))
assert save_game(restored) == document
```

`load_game` rebuilds the session directly from saved state rather than from `event_log`. Pass `include_event_log=False` to `save_game` when you want smaller save files and do not need the past event transcript. Because listeners are Python objects rather than JSON data, `load_game` returns a session with no registered listeners. Re-register your listeners on the restored session before executing new commands.

## Replay from a seed and command log

Use [`replay_game`][osrlib.persistence.replay_game] for a command log you stored without a save or a game you started before 3.0. If you have an older save, load it with `load_game` to get `master_seed`, `adventure`, `ruleset`, and `command_log`. You still need the starting characters, since the party can change during play.

When recording a separate log, call [`party_to_document`][osrlib.core.character.party_to_document] before `GameSession.new` assigns member IDs. Store the result with the seed, adventure, ruleset, and log.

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

A party document contains only the characters. If the party starts with retainer or companion records, copy them before play and pass them to `replay_game` as `retainers` and `companions`. The log already includes commands that added members during play. Only the opening records the starting formation.

Pass the original `player_handle_key` if you supplied one and the log includes feature handles. If you omit the key, `replay_game` derives it from the master seed.

For a networked game, generate an independent random key of at least 32 bytes and keep it on the server. osrlib uses HMAC-SHA-256 to turn a fully qualified authored feature reference or a generated cache key into an opaque `feature:` handle. A server key prevents a client that supplies the master seed from controlling the handles. The seed-derived fallback is a deterministic pseudonym, not confidential from someone who knows or can guess the seed.

Pass `recorded_engine_version` to `replay_game` to require the same osrlib version that recorded the log. A mismatch raises [`ReplayVersionError`][osrlib.errors.ReplayVersionError]. Both replay functions raise `ContentValidationError` if the game rejects a logged command.

## Listeners during replay

Both replay functions run without listeners. The log already includes commands that listeners issued, such as trigger consequences from [`Interpreter`][osrlib.crawl.interpreter.Interpreter] or XP awards from a custom listener. Registering those listeners in a manual replay loop would issue the commands twice.

A multi-day [`Rest`][osrlib.crawl.commands.Rest] appears in the log as individual one-day rests. A [`Wait`][osrlib.crawl.commands.Wait] with `until_pursuit_ends` appears as one-round waits. The log includes any commands that listeners issued between those steps. After a long rest, the engine logs [`ConcludeRest`][osrlib.crawl.commands.ConcludeRest] so replay also emits [`RestEndedEvent`][osrlib.crawl.events.RestEndedEvent]. Your client never sends `ConcludeRest`.

Use `load_game` if you need a listener's private `listener_state` or the events it returned directly from `handle`. Replay omits both. To make a listener's changes reproducible, record them with commands such as [`SetFlag`][osrlib.crawl.commands.SetFlag]. See [Listeners and flags](listeners-and-flags.md).

If you replay commands yourself with `GameSession.execute`, you can register listeners that only observe the game, for example to annotate events. If your game uses custom monster action policies, install them in your loop at the same point as in the original game.

## Schema versions and migrations

Serialized saves, characters, parties, and content packs use a four-key envelope (`kind`, `schema_version`, `engine_version`, and `payload`) managed by [`stamp_document`][osrlib.versioning.stamp_document] and [`check_document`][osrlib.versioning.check_document] in [`osrlib.versioning`][osrlib.versioning].

The two version stamps check different guarantees:

- [`SCHEMA_VERSION`][osrlib.versioning.SCHEMA_VERSION] (currently `6`) tracks the serialized data format across all document kinds. Additive changes (new event classes, new message codes, or new optional fields) retain the same `SCHEMA_VERSION`, whereas breaking format changes (renames, removals, or semantic changes) increment it and add an upgrade step to [`MIGRATIONS`][osrlib.persistence.MIGRATIONS].
- [`engine_version`][osrlib.versioning.engine_version] records the installed osrlib package version. Loading a save works across engine versions because `load_game` restores stored state, whereas `replay_game` checks `recorded_engine_version` because rule changes between releases can alter RNG draws or outcomes.

Four limits can keep a save from loading. The first is on the ids in an adventure. Up to 2.36.0, an id in an adventure could have any length, and `load_game` now refuses a save whose adventure has an id or a flag key longer than [`MAX_ID_LENGTH`][osrlib.crawl.adventure.MAX_ID_LENGTH], 200 characters. It raises the [`ContentValidationError`][osrlib.errors.ContentValidationError] that [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] raises for that adventure, with the path of each such id. A flag key that a command sets during play has no such limit.

The second is on the party. `load_game` refuses a save whose party has more than [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members, 100, or a member with an id longer than [`MAX_ID_LENGTH`][osrlib.crawl.adventure.MAX_ID_LENGTH]. It raises [`ContentValidationError`][osrlib.errors.ContentValidationError], as [`GameSession.new`][osrlib.crawl.session.GameSession.new] does for a starting party over either limit. osrlib 2.37.0 and earlier could write such a save.

The third is on the applicants for hire: at most 120, the most a town can have, each with an id no longer than [`MAX_ID_LENGTH`][osrlib.crawl.adventure.MAX_ID_LENGTH]. Play can't write a save over it, so only an edited save is refused.

The fourth is on what a game repeats. Up to 2.37.0, a name, a text, or a template could have any length, and `load_game` now refuses a save whose adventure has a name over [`MAX_NAME_LENGTH`][osrlib.crawl.adventure.MAX_NAME_LENGTH], 200 characters, a text over [`MAX_TEXT_LENGTH`][osrlib.crawl.adventure.MAX_TEXT_LENGTH], 20,000, or a bundled monster, item, or spell over [`MAX_TEMPLATE_LENGTH`][osrlib.crawl.adventure.MAX_TEMPLATE_LENGTH], 20,000 as JSON. It refuses the same in the template that each monster and each stack of items in the save has of its own. To rescue an older one, shorten what the error lists in the save's JSON.

When `load_game` reads a save with an older `schema_version`, it copies `payload` (leaving the caller's dict unchanged) and runs the migration chain in `MIGRATIONS` up to the current `SCHEMA_VERSION`. If a document has a `schema_version` newer than `SCHEMA_VERSION`, `load_game` raises [`SaveVersionError`][osrlib.errors.SaveVersionError]:

```{.python .no-run}
# The first migration adds the list of NPCs and drops the old treasure ledger.
legacy = {"recovered_treasure": {"gp": 100}}
assert MIGRATIONS[1](legacy) == {"npcs": []}
assert legacy == {"recovered_treasure": {"gp": 100}}
```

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
from osrlib.persistence import MIGRATIONS, load_game, replay_game, replay_session, save_game
from osrlib.versioning import SCHEMA_VERSION, engine_version


def build_adventure() -> Adventure:
    # The smallest adventure: a town and a one-corridor dungeon, two cells joined west-east.
    passage = LevelSpec(number=1, width=2, height=1, entrance=(0, 0), edges={"1,0:west": Edge(kind=EdgeKind.OPEN)})
    crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(passage,))
    town = TownSpec(name="Startingdale", travel_turns={"crypt": 1})
    return Adventure(name="A First Delve", town=town, dungeons=(crypt,))


def new_party(seed: int) -> Party:
    # Rolling from the same seed always rolls the same character: no session involved yet.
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

# The first migration adds the list of NPCs and drops the old treasure ledger.
legacy = {"recovered_treasure": {"gp": 100}}
assert MIGRATIONS[1](legacy) == {"npcs": []}
assert legacy == {"recovered_treasure": {"gp": 100}}
```

## Where next

- [Using the rules without a session](rules-without-a-session.md) - calling kernel functions directly with `RngStreams`.
- [RNG streams](../reference/rng-streams.md) - named RNG streams used by `GameSession`.
- [Sessions, commands, and events](sessions-commands-events.md) - executing commands that record to `command_log`.

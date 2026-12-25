"""Save a game, load it back, or rebuild it by replaying what the player did.

A stored game becomes a running [`GameSession`][osrlib.crawl.session.GameSession] again in
one of two ways: load or replay. Save with `save_game`, then restore with one of the other two:

- [`save_game`][osrlib.persistence.save_game]: a session in, a save document out.
- [`load_game`][osrlib.persistence.load_game]: a save document in, a session ready to
  continue out. Use this to resume play.
- [`replay_game`][osrlib.persistence.replay_game]: the seed, the starting party, the
  adventure, the ruleset, and the command log in, the same session rebuilt out. Use this
  to check that the commands reproduce the game.

These members are for special cases:

- [`session_state`][osrlib.persistence.session_state]: a session in, the save's contents
  without the version stamps out.
- [`MIGRATIONS`][osrlib.persistence.MIGRATIONS]: the steps `load_game` runs to upgrade
  an older save.

Most of the time you save and load. [`save_game`][osrlib.persistence.save_game] turns a
session into a plain dictionary you can write as JSON.
[`load_game`][osrlib.persistence.load_game] turns that dictionary back into a session that
continues from where it was. A save includes the adventure content, so you don't need any
other file to load it, and you can give a player a save without the adventure file it came from.

The other way is replay. [`replay_game`][osrlib.persistence.replay_game] starts from the
master seed, the party as it was before play began, the adventure, the ruleset, and the list
of commands the session accepted. It runs the whole game again from the first command.
Every random draw in osrlib comes from a seeded stream, so the second run makes the same
rolls as the first. The replayed session matches a load of the same game, except for what
listeners added: the events they wrote themselves and their saved state. The match also
requires that you made the party document before any session used the party, because
[`GameSession.new`][osrlib.crawl.session.GameSession.new] assigns the member ids itself. Use
replay to audit a game, to reproduce a bug report, or to check that a rules change changed
nothing it shouldn't have.

A save contains the session's state: the party, the adventure content, the ruleset, the
explored dungeon, the clock, the id allocator, the active effects, the spawned monsters and
NPCs, flags and the round each was last written, fired triggers, the journal, quest progress,
listener state, death records, defeated monsters, the session mode, the exploration counters, any encounter or battle in
progress, every RNG stream's position, the master seed, and a supplied player-handle key. The
save also contains two logs of what happened: the accepted commands and the events, unless
you leave the events out. `load_game` rebuilds the session from the state and doesn't re-run
logged commands.

The two logs have different uses. [`replay_game`][osrlib.persistence.replay_game] runs the
command log, which every save includes. The event log is the transcript you show the player.
Leave it out with `include_event_log=False` when the save is only for resuming play.

A save is a stamped document of kind `"save"`, the envelope that
[`osrlib.versioning`][osrlib.versioning] describes. The envelope has two version stamps.
`schema_version` is the save format. [`load_game`][osrlib.persistence.load_game] runs an
older payload through [`MIGRATIONS`][osrlib.persistence.MIGRATIONS], one step at a time,
until it reaches the format this osrlib reads. `engine_version` is the osrlib version that
wrote the save, and `replay_game` checks it, because the same commands under different rules
can produce a different game. [`replay_game`][osrlib.persistence.replay_game] raises
[`ReplayVersionError`][osrlib.errors.ReplayVersionError] when you pass it the recorded
version and it doesn't match. Loading works across engine versions, because `load_game` reads
the saved state instead of re-running the commands. You can't load a save with a newer
`schema_version` than this osrlib reads.

Typical usage:

```python
import json

from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character, party_to_document
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EnterDungeon
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game, replay_game, save_game, session_state

rules = Ruleset()
roll = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
pc = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=roll)

# Keep the party as it is before any session uses it. A replay starts from this document.
starting_party = party_to_document([pc.character])

level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
town = TownSpec(name="Startingdale", travel_turns={"crypt": 1})
adventure = Adventure(name="A First Delve", town=town, dungeons=(crypt,))

session = GameSession.new(Party(members=[pc.character]), adventure, seed=7, ruleset=rules)
session.execute(EnterDungeon(dungeon_id="crypt"))

# Save, write it out, read it back, and continue from where the party stood.
document = save_game(session)
restored = load_game(json.loads(json.dumps(document)))
print(restored.mode.value)
# exploring

# Replay reaches the same session from the seed and the commands alone.
replayed = replay_game(7, starting_party, adventure, rules, session.command_log)
print(session_state(replayed) == session_state(session))
# True
```
"""

import copy
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from types import MappingProxyType
from typing import Annotated, cast

from pydantic import ConfigDict, Field, ValidationError

from osrlib._parsing import _costly_keys_problem, _parse_problems, _quoted
from osrlib.core.character import AbilityScoreRolls, Character
from osrlib.core.clock import GameClock
from osrlib.core.effects import Condition, EffectsLedger, has_condition
from osrlib.core.frozen import _Model
from osrlib.core.items import ItemInstance, MagicItemInstance
from osrlib.core.monsters import IdAllocator, MonsterInstance
from osrlib.core.rng import RngStreams, RngStreamState
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.crawl import _companions, _peril
from osrlib.crawl._feature_handles import _dungeon_state_reference_problems
from osrlib.crawl._light import _mark_lights_without_lanterns
from osrlib.crawl._limits import _refuse_over_limits, _template_lines
from osrlib.crawl._player_effect_ids import _map_live_effects_to_themselves
from osrlib.crawl.adventure import Adventure, _disguise_problem, _validate_canonical_references
from osrlib.crawl.battle import BattleState
from osrlib.crawl.commands import Command, JoinParty, LeaveParty, SessionMode, parse_command
from osrlib.crawl.dungeon import DroppedItem, DungeonState
from osrlib.crawl.encounter import EncounterState, _restore_chase_distances
from osrlib.crawl.events import parse_any_event
from osrlib.crawl.hiring import HiringState, _refuse_oversized_hiring
from osrlib.crawl.party import CompanionRecord, Party, RetainerRecord
from osrlib.crawl.session import GameSession, _take_catalog_item_names
from osrlib.crawl.states import (
    DeathRecord,
    DefeatedMonsterRecord,
    DeprivationState,
    Expedition,
    JournalEntry,
    QuestState,
    TownState,
)
from osrlib.crawl.tactical import TacticalBattle
from osrlib.crawl.views import ExplorationCounters
from osrlib.errors import ContentValidationError, ReplayVersionError
from osrlib.versioning import SCHEMA_VERSION, check_document, engine_version, stamp_document

__all__ = [
    "MIGRATIONS",
    "load_game",
    "migrate_1_to_2",
    "migrate_2_to_3",
    "migrate_3_to_4",
    "migrate_4_to_5",
    "replay_game",
    "save_game",
    "session_state",
]


def migrate_1_to_2(payload: dict) -> dict:
    """Migrate a schema 1 payload to schema 2 by dropping the recovered-treasure ledger.

    The session works out the end-of-adventure award from the valuation it records when the
    party leaves town, so a version-1 save drops the ledger field. A version-1 save has no NPC
    adventurers, which arrived with version 2, so the NPC list starts empty.

    [`load_game`][osrlib.persistence.load_game] runs this step for you through
    [`MIGRATIONS`][osrlib.persistence.MIGRATIONS].

    Args:
        payload: The `payload` of a save document stamped with schema version 1. It isn't changed.

    Returns:
        A new payload in the schema 2 format.
    """
    # osrlib never read the ledger back, so the migration drops the field instead of converting
    # it to a format that osrlib would never read.
    payload = copy.deepcopy(payload)
    payload.pop("recovered_treasure", None)
    payload["npcs"] = []
    return payload


def migrate_2_to_3(payload: dict) -> dict:
    """Migrate a schema 2 payload to schema 3 by rewriting a treasure trap's trigger to `"open"`.

    In schema 3, [`TrapSpec`][osrlib.crawl.dungeon.TrapSpec] rejects `trigger="enter"` on
    `kind="treasure"`. The cache code never read that value, so rewriting it to
    `"open"`, the one action that springs a cache, loses nothing. The embedded adventure is
    the only part of a save with trap specs in it, and a treasure trap sits on a feature,
    either on an area or on a level.

    [`load_game`][osrlib.persistence.load_game] runs this step for you through
    [`MIGRATIONS`][osrlib.persistence.MIGRATIONS].

    Args:
        payload: The `payload` of a save document stamped with schema version 2. It isn't changed.

    Returns:
        A new payload in the schema 3 format.
    """
    payload = copy.deepcopy(payload)
    # The step passes over a value of the wrong JSON type and leaves it as it is, for load_game to refuse.
    for dungeon in _dicts(_entries(payload.get("adventure"), "dungeons")):
        for level in _dicts(dungeon.get("levels")):
            feature_lists = [level.get("features")]
            feature_lists.extend(area.get("features") for area in _dicts(level.get("areas")))
            for features in feature_lists:
                for feature in _dicts(features):
                    trap = feature.get("trap")
                    if isinstance(trap, dict) and trap.get("kind") == "treasure" and trap.get("trigger") == "enter":
                        trap["trigger"] = "open"
    return payload


def _entries(block: object, key: str) -> object:
    """The value under `key` when `block` is a dict, or None."""
    return block.get(key) if isinstance(block, dict) else None


def _dicts(entries: object) -> list[dict]:
    """The dicts in `entries` when it's a list or a tuple, or none."""
    return [entry for entry in entries if isinstance(entry, dict)] if isinstance(entries, (list, tuple)) else []


def migrate_3_to_4(payload: dict) -> dict:
    """Migrate a schema 3 payload to schema 4 by clearing a logged `withdraw` off every declaration.

    Schema 4 drops `"withdraw"` from
    [`BattleDeclaration.move`][osrlib.crawl.commands.BattleDeclaration.move], leaving the two
    defensive moves the OSE SRD prints, so a declaration that still has the value no longer
    parses. Schema 3 accepted it on any declaration, since no validator checked `move` against
    `action`, and the migration clears it wherever it sits. A `move` declaration becomes
    `action="hold"` with no move, which is how that round played: the round resolver had no
    branch for a `withdraw`, so the member who declared one stood there. On any other action osrlib
    never read the `move` field, so the migration clears it and leaves the action as it is. The command log is the
    only place a declaration is stored, since a battle's state contains its round bookkeeping and not
    the round's declarations.

    Schema 4 also drops two fields that osrlib never wrote: the boolean on
    [`EncounterGroup`][osrlib.crawl.encounter.EncounterGroup] that marked a monster group as having
    given itself up, and `discovered_features` on the dungeon state. It also drops a character's
    computed `literacy` property, which was never a field and never reached a payload.
    This migration doesn't clear either field. The models that read those payloads ignore a key they
    don't declare, so a schema 3 save with either one loads with the value dropped and nothing else
    changed. The message code for that outcome, `battle.side` followed by the name of the removed
    `EncounterGroup` field, is gone too.
    [`MonsterFledEvent`][osrlib.crawl.events.MonsterFledEvent] no longer accepts the code, so an
    event with it fails to parse. No log contains one, because osrlib never set the field.

    [`load_game`][osrlib.persistence.load_game] runs this step for you through
    [`MIGRATIONS`][osrlib.persistence.MIGRATIONS].

    Args:
        payload: The `payload` of a save document stamped with schema version 3. It isn't changed.

    Returns:
        A new payload in the schema 4 format.
    """
    payload = copy.deepcopy(payload)
    # The step passes over a value of the wrong JSON type and leaves it as it is, for load_game to refuse.
    for entry in _dicts(payload.get("command_log")):
        if entry.get("command_type") != "resolve_battle_round":
            continue
        for declaration in _dicts(entry.get("declarations")):
            if declaration.get("move") != "withdraw":
                continue
            if declaration.get("action") == "move":
                declaration["action"] = "hold"
            declaration["move"] = None
    return payload


def migrate_4_to_5(payload: dict) -> dict:
    """Migrate a schema 4 payload to schema 5 by renaming the ruleset's `combat_mode` value `"range_track"`.

    Schema 5 renames the default value of
    [`Ruleset.combat_mode`][osrlib.core.ruleset.Ruleset.combat_mode] from `"range_track"` to `"abstract"`, so a
    ruleset that still has the old value no longer parses. The migration rewrites it to `"abstract"`, the same mode
    under its new name, so the game plays on as it did. A `"tactical"` value stays as it is, and a save written
    before `combat_mode` existed has no value to rewrite and loads with the default. The ruleset is the only part
    of a save with a `combat_mode` in it.

    [`load_game`][osrlib.persistence.load_game] runs this step for you through
    [`MIGRATIONS`][osrlib.persistence.MIGRATIONS].

    Args:
        payload: The `payload` of a save document stamped with schema version 4. It isn't changed.

    Returns:
        A new payload in the schema 5 format.
    """
    payload = copy.deepcopy(payload)
    # The step passes over a value of the wrong JSON type and leaves it as it is, for load_game to refuse.
    ruleset = payload.get("ruleset")
    if isinstance(ruleset, dict) and ruleset.get("combat_mode") == "range_track":
        ruleset["combat_mode"] = "abstract"
    return payload


MIGRATIONS: Mapping[int, Callable[[dict], dict]] = MappingProxyType(
    {1: migrate_1_to_2, 2: migrate_2_to_3, 3: migrate_3_to_4, 4: migrate_4_to_5}
)
"""The steps that upgrade an old save payload, one schema version at a time.

Each key is a schema version `n`, and its value is a function that takes a payload written
at version `n` and returns a new payload in the format of version `n + 1`. A step doesn't
change the payload you pass it. Each step is a function of this module too, like
[`migrate_4_to_5`][osrlib.persistence.migrate_4_to_5], and its entry says what the step changes.
[`load_game`][osrlib.persistence.load_game] runs the steps for you, from the version the
document was stamped with up to [`SCHEMA_VERSION`][osrlib.versioning.SCHEMA_VERSION], so a
save from an older release loads without any code from you.

Read it to see which versions a save can be upgraded from. It has a step for every schema
version from 1 up to the one before `SCHEMA_VERSION`. The mapping is read-only, so assigning
or deleting an entry raises `TypeError`.
"""


def session_state(session: GameSession, *, include_event_log: bool = True) -> dict:
    """Serialize a session's whole state, without the document envelope around it.

    This is the payload that [`save_game`][osrlib.persistence.save_game] wraps in its
    envelope. Use it when you don't want the envelope: to embed a session in a larger document
    of your own, to compare two sessions field by field, or to inspect what a session contains.
    Call `save_game` instead whenever you store the result. A payload with no envelope has no
    version stamps, so [`load_game`][osrlib.persistence.load_game] can't read it, and nobody
    can tell later which osrlib wrote it.

    The call doesn't change the session, and the result shares nothing with it. You can keep
    the result, edit it, and serialize it whenever you like, and the session stays as it was.

    Args:
        session: The session to serialize, in any mode, including during an encounter or a
            battle.
        include_event_log: Whether to include the event log. Pass False to leave it out, which
            makes a long game's payload much smaller. The command log is included either way,
            because a replay needs it.

    Returns:
        A new dict of JSON-compatible values, ready for `json.dumps`. It contains the session's
            state, the accepted commands under `command_log`, and, when `include_event_log` is
            True, the events under `event_log`.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession
        from osrlib.persistence import session_state

        rules = Ruleset()
        roll = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        pc = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=roll)

        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        town = TownSpec(name="Startingdale", travel_turns={"crypt": 1})
        adventure = Adventure(name="A First Delve", town=town, dungeons=(crypt,))

        session = GameSession.new(Party(members=[pc.character]), adventure, seed=7, ruleset=rules)

        state = session_state(session, include_event_log=False)
        print(state["master_seed"], state["mode"], "event_log" in state)
        # 7 town False
        ```
    """
    payload: dict = {
        "master_seed": session.master_seed,
        "ruleset": session.ruleset.model_dump(mode="json"),
        "party": session.party.model_dump(mode="json"),
        "adventure": session.adventure.model_dump(mode="json"),
        "mode": session.mode.value,
        "clock_rounds": session.clock.rounds,
        "allocator": session.allocator.model_dump(mode="json"),
        "ledger": session.ledger.model_dump(mode="json"),
        "player_effect_ids": dict(session.player_effect_ids),
        "dungeon_state": session.dungeon_state.model_dump(mode="json"),
        "monsters": [instance.model_dump(mode="json") for instance in session.monsters.values()],
        "npcs": [npc.model_dump(mode="json") for npc in session.npcs.values()],
        "flags": dict(session.flags),
        "flag_rounds": dict(session.flag_rounds),
        "fired_triggers": list(session.fired_triggers),
        "journal": [entry.model_dump(mode="json") for entry in session.journal],
        "quests": {quest_id: state.model_dump(mode="json") for quest_id, state in session.quests.items()},
        "listener_state": {key: copy.deepcopy(value) for key, value in session.listener_state.items()},
        "death_records": {key: record.model_dump(mode="json") for key, record in session.death_records.items()},
        "defeated_monsters": [record.model_dump(mode="json") for record in session.defeated_monsters],
        "deprivation": {key: state.model_dump(mode="json") for key, state in session.deprivation.items()},
        "treasure_snapshot_cp": session.treasure_snapshot_cp,
        "exploration": {
            "odometer_thirds": session.odometer_thirds,
            "turns_since_rest": session.turns_since_rest,
            "wandering_counter": session.wandering_counter,
            "noise_since_check": session.noise_since_check,
            "sleep_count": session.sleep_count,
            "last_prepared_sleep": dict(session.last_prepared_sleep),
            "alerted_areas": list(session.alerted_areas),
            "heard_areas": list(session.heard_areas),
            "provisions_day": session.party_state.provisions_day,
        },
        "encounter": session.encounter.model_dump(mode="json") if session.encounter is not None else None,
        "battle": session.battle.model_dump(mode="json") if session.battle is not None else None,
        "rng_streams": {key: state.model_dump(mode="json") for key, state in session.streams.export_states().items()},
        "command_log": [command.model_dump(mode="json") for command in session.command_log],
    }
    hiring = session.hiring
    if not hiring.is_empty:
        # A game that never looks for retainers saves as it did before osrlib had them.
        payload["hiring"] = hiring.model_dump(mode="json")
    if session.town_recruit is not None:
        # And only a game with a recruit waiting writes the recruit's scores.
        payload["town_recruit"] = session.town_recruit.model_dump(mode="json")
    if session.adventure_wages_cp:
        # So does a game that pays no wages during an adventure.
        payload["adventure_wages_cp"] = session.adventure_wages_cp
    baselines = _baselines_to_save(session)
    if baselines:
        # Only the baselines a load couldn't work out, so a save in town, and a save during a delve in which nobody's
        # treasure has changed, have the shape they had before the block existed.
        payload["treasure_baselines_cp"] = baselines
    if session._player_handle_key is not None:
        payload["player_handle_key"] = session._player_handle_key.hex()
    if session.joined_characters:
        # A game no character has joined writes its state as it did before the block existed.
        payload["joined_characters"] = dict(session.joined_characters)
    if session.held_commands:
        # Only while an encounter is open and a trigger has held a companion's joining or leaving.
        payload["held_commands"] = [command.model_dump(mode="json") for command in session.held_commands]
    if include_event_log:
        payload["event_log"] = [
            copy.deepcopy(entry) if isinstance(entry, dict) else entry.model_dump(mode="json")
            for entry in session.event_log
        ]
    return payload


def save_game(session: GameSession, *, include_event_log: bool = True) -> dict:
    """Serialize a session to a save document you can store.

    To write a game to disk, pass the result to `json.dumps` and store the string wherever
    you keep saves. Restore it later with [`load_game`][osrlib.persistence.load_game]. Call
    this as often as you like. It reads the session and changes nothing, so you can save in
    any mode, including during an encounter or a battle.

    The result is a stamped document of kind `"save"`, the envelope that
    [`osrlib.versioning`][osrlib.versioning] describes. The session state is under `payload`,
    beside the schema and engine versions. `load_game` checks the schema version before it
    reads the payload. [`session_state`][osrlib.persistence.session_state] gives you the
    payload without the envelope, for when you embed it in a document of your own instead
    of storing it. When the session has an explicit player-handle key, the payload stores its hex
    encoding. A full save therefore belongs on the server or with the referee, not in a player
    export.

    Args:
        session: The session to save.
        include_event_log: Whether to include the event log. Pass False to include only the
            state and the command log, which is all `load_game` needs. A save doesn't contain
            the starting party, and a replay needs it.

    Returns:
        A new dict of JSON-compatible values with `kind`, `schema_version`, `engine_version`,
            and `payload` keys.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession
        from osrlib.persistence import save_game

        rules = Ruleset()
        roll = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        pc = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=roll)

        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        town = TownSpec(name="Startingdale", travel_turns={"crypt": 1})
        adventure = Adventure(name="A First Delve", town=town, dungeons=(crypt,))

        session = GameSession.new(Party(members=[pc.character]), adventure, seed=7, ruleset=rules)

        document = save_game(session)
        print(document["kind"], sorted(document))
        # save ['engine_version', 'kind', 'payload', 'schema_version']
        ```
    """
    return stamp_document("save", session_state(session, include_event_log=include_event_log))


def _migrate(payload: dict, from_version: int) -> dict:
    """Run the steps of [`MIGRATIONS`][osrlib.persistence.MIGRATIONS] from `from_version` to the current schema.

    Args:
        payload: The save payload at `from_version`.
        from_version: The document's recorded schema version.

    Returns:
        The payload at the current schema version.

    Raises:
        ContentValidationError: If a required migration step is missing.
    """
    for version in range(from_version, SCHEMA_VERSION):
        step = MIGRATIONS.get(version)
        if step is None:
            raise ContentValidationError(f"no migration from schema version {version} to {version + 1}")
        payload = step(payload)
    return payload


def _open_state_problems(session: GameSession) -> list[str]:
    """Return a message for each way the mode, the open encounter, and the open battle of a save disagree.

    The session opens an encounter whenever it enters `encounter` mode, and an encounter and a battle whenever it
    enters `battle` or `tactical` mode, and only a battle in `tactical` mode has a grid, so these come from a
    hand-edited or damaged save. The grid's own checks are those of `_grid_problems`. In such a session, the
    encounter and battle commands refuse with `encounter.none_active` or `battle.none_active`, and play can't go on.
    The session also closes both before it enters any other mode, gives each group an id of its own, puts each monster
    in one group, and gives an encounter a stance as it opens. A save that breaks one of these makes a later view or
    battle round raise.
    """
    problems = []
    if session.mode in _BATTLE_MODES + (SessionMode.ENCOUNTER,) and session.encounter is None:
        problems.append(f"mode is {session.mode.value!r}, and the save has no open encounter")
    if session.mode in _BATTLE_MODES and session.battle is None:
        problems.append(f"mode is {session.mode.value!r}, and the save has no open battle")
    if session.mode not in _BATTLE_MODES + (SessionMode.ENCOUNTER,) and session.encounter is not None:
        problems.append(f"mode is {session.mode.value!r}, and the save has an open encounter")
    if session.mode not in _BATTLE_MODES and session.battle is not None:
        problems.append(f"mode is {session.mode.value!r}, and the save has an open battle")
    if session.battle is not None:
        if session.mode is SessionMode.TACTICAL and session.battle.grid is None:
            problems.append("mode is 'tactical', and the save's battle has no grid")
        if session.mode is SessionMode.BATTLE and session.battle.grid is not None:
            problems.append("mode is 'battle', and the save's battle has a grid, which only a tactical battle has")
        if session.battle.grid is not None and session.encounter is not None:
            problems.extend(_grid_problems(session, session.encounter, session.battle.grid))
    if session.mode in _DUNGEON_MODES and session.dungeon_state.location.kind != "dungeon":
        problems.append(f"mode is {session.mode.value!r}, and the party location isn't in a dungeon")
    if session.encounter is not None and session.encounter.started_round > session.clock.rounds:
        # Closing the encounter runs the clock on to at least one turn after it opened, so a start in the future would
        # run it on for as many rounds as the start lies ahead.
        problems.append(
            f"the encounter started at round {session.encounter.started_round}, "
            f"after the clock's round {session.clock.rounds}"
        )
    if session.encounter is not None:
        if session.encounter.stance not in _STANCES:
            problems.append(f"the encounter's stance is {session.encounter.stance!r}, which is no reaction result")
        party_ids = {member.id for member in session.party.members}
        group_ids: set[str] = set()
        grouped: set[str] = set()
        for group in session.encounter.groups:
            if not group.id:
                problems.append("an encounter group has an empty id")
            if group.id in group_ids:
                problems.append(f"the encounter has two groups with the id {group.id!r}")
            group_ids.add(group.id)
            if group.id in party_ids:
                problems.append(f"the encounter has a group with the id {group.id!r}, which a party member has")
            for combatant_id in group.monster_ids:
                if combatant_id in grouped:
                    problems.append(
                        f"encounter group {_quoted(group.id)} names {combatant_id!r}, which a group names already"
                    )
                grouped.add(combatant_id)
                if session.combatant(combatant_id) is None:
                    problems.append(
                        f"encounter group {_quoted(group.id)} names {combatant_id!r}, "
                        "which is no monster or NPC in the save"
                    )
    for area_ref, groups in session.dungeon_state.keyed_groups.items():
        for kept in groups:
            for monster_id in kept.monster_ids:
                if monster_id not in session.monsters:
                    problems.append(
                        f"keyed_groups entry {_quoted(area_ref)} names {monster_id!r}, which is no monster in the save"
                    )
    if session.battle is not None:
        member_ids = {member.id for member in session.party.members}
        for member_id in session.battle.hiding:
            if member_id not in member_ids:
                problems.append(f"battle hiding names {member_id!r}, which is no party member in the save")
    return problems


def _declared_cast_problems(session: GameSession, grid: TacticalBattle) -> list[str]:
    """The problems of an open tactical round's declared spells, disruptions, and phase.

    Each stored declaration of a spell or a scroll passes the checks `DeclareTacticalRound` gives it that still hold
    while the round plays on. A member whose turn is still to come and whose spell wasn't disrupted has to hold the
    memorized copy, because only the cast and the disruption take it, and the others spent theirs. A declared scroll
    need not be carried, because a referee's `RemoveItem` or a death that destroys equipment can take it before the
    reader's turn, and the read then refuses, but an item the member carries under its id must be a scroll. Each id in
    `disrupted` names a member who declared a spell from memory or an NPC adventurer
    who declared a spell (see `_npc_cast_problems`), each id in `averting` names a member who declared `avert_eyes`
    and has the `averted_eyes` condition, each id in `npc_casts_seen` names, once, an NPC adventurer in `npc_casts`,
    the monsters' free round holds no declarations, and the round has a phase
    only under the ruleset's `tactical_side_turns` of `"phases"` with side initiative.
    """
    from osrlib.crawl import _tactical_magic
    from osrlib.crawl._tactical_battle import _members_by_id
    from osrlib.crawl._tactical_turns import _by_phases

    round_ = grid.round
    if round_ is None:
        return []
    problems: list[str] = []
    members = _members_by_id(session)
    for member_id, declaration in round_.declarations.items():
        member = members.get(member_id)
        if member is None:
            continue
        pending = member_id not in round_.finished and member_id not in round_.disrupted
        refused = _tactical_magic._declaration_rejections(
            session, member, declaration, memorized=pending, carried=False
        )
        if refused:
            problems.append(f"battle grid round declaration of {member_id!r} is refused with {refused[0].code!r}")
    problems.extend(_npc_cast_problems(session, grid))
    for member_id in round_.disrupted:
        if member_id in round_.npc_casts:
            continue
        if not _tactical_magic._casts_from_memory(round_.declarations.get(member_id)):
            problems.append(f"battle grid round disrupted {member_id!r}, who declared no spell from memory")
    for member_id in round_.averting:
        member = members.get(member_id)
        declaration = round_.declarations.get(member_id)
        if member is None or declaration is None or declaration.gaze_defense != "avert_eyes":
            problems.append(f"battle grid round has {member_id!r} averting, who declared no avert_eyes")
        elif not has_condition(member, Condition.AVERTED_EYES):
            problems.append(f"battle grid round has {member_id!r} averting, who has no averted_eyes condition")
    if len(set(round_.npc_casts_seen)) != len(round_.npc_casts_seen):
        problems.append("battle grid round npc_casts_seen names an NPC adventurer twice")
    for npc_id in round_.npc_casts_seen:
        if npc_id not in round_.npc_casts:
            problems.append(f"battle grid round npc_casts_seen names {npc_id!r}, who declared no spell")
    if round_.free and (round_.declarations or round_.npc_casts):
        problems.append("battle grid round is the monsters' free round, and it holds declarations")
    if round_.phase is not None and not _by_phases(session):
        problems.append(f"battle grid round has phase {round_.phase!r}, which only side turns by phases have")
    return problems


def _npc_cast_problems(session: GameSession, grid: TacticalBattle) -> list[str]:
    """The problems of the spells the NPC adventurers declared in an open tactical round.

    Each key of `npc_casts` names an NPC adventurer of the encounter, each cast names a spell and a mode of the
    session's catalog, its `aim` is a square of the field that isn't blocked, its `target_id` names a combatant of the
    battle, and an NPC whose turn is still to come and
    whose spell wasn't disrupted holds a memorized copy of the spell.
    """
    round_ = grid.round
    if round_ is None:
        return []
    encounter = session.encounter
    npc_ids = set(session.npcs)
    in_battle = set() if encounter is None else {m for group in encounter.groups for m in group.monster_ids}
    combatants = in_battle | {member.id for member in session.party.members}
    problems: list[str] = []
    for npc_id, declared in round_.npc_casts.items():
        if npc_id not in npc_ids or npc_id not in in_battle:
            problems.append(f"battle grid round npc_casts names {npc_id!r}, which is no NPC adventurer of the battle")
            continue
        try:
            session.effective_spells.get(declared.spell_id).mode(declared.spell_mode)
        except ValueError:
            unknown_spell = f"{declared.spell_id!r} in mode {declared.spell_mode!r}"
            problems.append(f"battle grid round npc_casts gives {npc_id!r} the unknown spell {unknown_spell}")
            continue
        battlefield = grid.battlefield
        if declared.aim is not None and (
            not battlefield.in_bounds(declared.aim) or declared.aim in set(battlefield.blocked)
        ):
            problems.append(f"battle grid round npc_casts aims {npc_id!r} at {declared.aim}, off the field or blocked")
        if declared.target_id is not None and declared.target_id not in combatants:
            problems.append(f"battle grid round npc_casts aims {npc_id!r} at {declared.target_id!r}, no combatant")
        pending = npc_id not in round_.finished and npc_id not in round_.disrupted
        npc = session.combatant(npc_id)
        holds = any(copy.spell_id == declared.spell_id for copy in getattr(npc, "memorized_spells", ()))
        if pending and not holds:
            problems.append(f"battle grid round npc_casts has {npc_id!r} casting {declared.spell_id!r}, not memorized")
    return problems


def _grid_problems(session: GameSession, encounter: EncounterState, grid: TacticalBattle) -> list[str]:
    """Return a message for each way a tactical battle's grid disagrees with the rest of the save.

    Every id the grid holds must be a party member or a monster of the open encounter, and every group id a group of
    it. A field built from the dungeon map must be of the party's level, with the grid's battlefield, and its doors
    open and shut as the dungeon's door states say (see `_tactical_doors._field_problems`). Every square a combatant
    stands on, or a monster remembers as blocked, must be on the field, the first not blocked, and no two living
    combatants may share a square. The round may only name combatants, its acting member must be in its order with a
    turn not yet over, no movement it records may be below zero, and an open round must be waiting on a party member
    who can act now, because the session settles the order after every command and never saves a round that is
    waiting on nobody.
    """
    from osrlib.crawl import _tactical_doors
    from osrlib.crawl._tactical_battle import _present
    from osrlib.crawl._tactical_turns import _acting_members

    member_ids = {member.id for member in session.party.members}
    combatant_ids = member_ids | {monster_id for group in encounter.groups for monster_id in group.monster_ids}
    battlefield = grid.battlefield
    problems = []

    def unknown(where: str, ids) -> None:
        for combatant_id in ids:
            if combatant_id not in combatant_ids:
                problems.append(f"battle grid {where} names {combatant_id!r}, which is no combatant of the battle")

    for name, anchor in (("party", grid.party_anchor), ("monster", grid.monster_anchor)):
        if not battlefield.in_bounds(anchor) or anchor in set(battlefield.blocked):
            problems.append(f"battle grid {name} anchor {anchor} is off the field or blocked")
    location = session.dungeon_state.location
    dungeon = next((found for found in session.adventure.dungeons if found.id == location.dungeon_id), None)
    level = (
        next((found for found in dungeon.levels if found.number == location.level_number), None) if dungeon else None
    )
    if grid.field is not None and level is not None:
        for found in grid.field.exits:
            if not level.in_bounds(found.cell):
                problems.append(f"battle grid field has an exit from cell {found.cell}, which is off the level")
    problems.extend(_tactical_doors._field_problems(session, grid))
    unknown("positions", grid.positions)
    unknown("waiting", grid.waiting)
    unknown("left", [left.id for left in grid.left])
    unknown("struck_at", grid.struck_at)
    for attackers in grid.struck_at.values():
        unknown("struck_at attackers", attackers)
    unknown("turned", grid.turned)
    unknown("blocked_memory", grid.blocked_memory)
    for squares in grid.blocked_memory.values():
        for square in squares:
            if not battlefield.in_bounds(square):
                problems.append(f"battle grid blocked_memory holds {square}, which is off the field")
    blocked = set(battlefield.blocked)
    for combatant_id, where in grid.positions.items():
        if not battlefield.in_bounds(where.square) or where.square in blocked:
            problems.append(f"battle grid puts {combatant_id!r} on {where.square}, which is off the field or blocked")
    if problems:
        return problems
    holders: dict[tuple[int, int], str] = {}
    for combatant_id, square in _present(session, grid).items():
        if square in holders:
            problems.append(f"battle grid puts {holders[square]!r} and {combatant_id!r} on the same square {square}")
        holders[square] = combatant_id
    round_ = grid.round
    if round_ is not None:
        unknown("round order", round_.order)
        unknown("round finished", round_.finished)
        unknown("round started", round_.started)
        unknown("round delayed", round_.delayed)
        unknown("round movement", round_.movement_spent)
        unknown("round declarations", round_.declarations)
        unknown("round fired", round_.fired)
        unknown("round averting", round_.averting)
        unknown("round disrupted", round_.disrupted)
        unknown("round confusion_checked", round_.confusion_checked)
        for combatant_id in round_.free_will:
            if combatant_id not in round_.confusion_checked:
                problems.append(f"battle grid round gives {combatant_id!r} free will, whose save isn't settled")
        problems.extend(_declared_cast_problems(session, grid))
        group_ids = {group.id for group in encounter.groups}
        for group_id in (*round_.fire_damaged, *round_.groups_attacked):
            if group_id not in group_ids:
                problems.append(f"battle grid round names group {group_id!r}, which is no group of the battle")
        if round_.acting is not None and (round_.acting not in member_ids or round_.acting not in round_.order):
            problems.append(f"battle grid round has {round_.acting!r} acting, which is no member in its order")
        unknown("round disengaging", round_.disengaging)
        for record in round_.disengaging.values():
            unknown("round disengaging enemies", record.enemies)
        if round_.acting is not None and round_.acting in round_.finished:
            problems.append(f"battle grid round has {round_.acting!r} acting, whose turn has finished")
        if not set(round_.order) - set(round_.finished):
            problems.append("battle grid round is open with no combatant left to act")
        elif not _acting_members(session, grid):
            problems.append("battle grid round is open with no party member who can act now")
        for combatant_id, spent in round_.movement_spent.items():
            if spent < 0:
                problems.append(f"battle grid round has {combatant_id!r} spending {spent} movement points")
        if len(set(round_.order)) != len(round_.order):
            problems.append("battle grid round order names a combatant twice")
    return problems


_BATTLE_MODES = (SessionMode.BATTLE, SessionMode.TACTICAL)
"""The modes the session is in only while a battle is open."""

_DUNGEON_MODES = (SessionMode.EXPLORING, SessionMode.ENCOUNTER, SessionMode.BATTLE, SessionMode.TACTICAL)
"""The modes the session is in only while the party stands in a dungeon."""

_STANCES = frozenset(ReactionResult)
"""The stances an open encounter can have. The session gives it one as it opens, before any command ends."""


class _SavePayload(_Model):
    """The JSON type of every field of a save payload that `load_game` reads.

    The blocks that the session stores as models are declared as those models. The blocks that it stores as plain
    dicts and lists are declared with the types the session gives them, which are the types `RefereeView` checks when
    it's built, and the exploration counters are the view's `ExplorationCounters`. A block that a release added after
    schema version 1 has a default, so a save that an older release wrote loads without it. A key the model doesn't
    declare is ignored.
    """

    model_config = ConfigDict(title="save payload")

    master_seed: int
    """The seed every RNG stream of the session derives from."""
    player_handle_key: str | None = None
    """The hex encoding of the session's player-handle key, when the session has one."""
    ruleset: Ruleset
    """The ruleset the session plays under."""
    party: Party
    """The party, with each member's state."""
    adventure: Adventure
    """The adventure content the session plays."""
    mode: SessionMode
    """The session's mode."""
    clock_rounds: int
    """The game clock, in rounds."""
    allocator: IdAllocator
    """The id allocator."""
    ledger: EffectsLedger
    """The active effects."""
    player_effect_ids: dict[str, str] = {}
    """The id the players know each effect by, keyed by effect id. A save written before player ids existed lacks it,
    and the load then maps each live effect to its own id."""
    dungeon_state: DungeonState
    """The explored dungeon and the party's location."""
    monsters: list[MonsterInstance]
    """The spawned monsters."""
    npcs: list[Character]
    """The NPC adventurers."""
    flags: dict[str, str | int | bool]
    """The session's flags, by key."""
    flag_rounds: dict[str, int] = {}
    """The round of each flag's most recent write, by key. A save that osrlib 2.28.0 or earlier wrote lacks it."""
    fired_triggers: list[str] = []
    """The ids of the triggers that have fired. A save that osrlib 1.4.0 or earlier wrote lacks it."""
    journal: list[JournalEntry] = []
    """The journal entries. A save that osrlib 1.4.0 or earlier wrote lacks it."""
    joined_characters: dict[str, str] = {}
    """The member each of the adventure's characters became when they joined, by the character's id. A save of a
    game no character has joined lacks it, and so does every save that osrlib 2.33.0 or earlier wrote."""
    held_commands: list[Annotated[JoinParty | LeaveParty, Field(discriminator="command_type")]] = []
    """The `JoinParty` and `LeaveParty` commands held until the open encounter closes, in order. A save lacks it
    while nothing is held, and so does every save that osrlib 2.33.0 or earlier wrote."""
    quests: dict[str, QuestState] = {}
    """Quest progress, by quest id. A save that osrlib 1.4.0 or earlier wrote lacks it."""
    listener_state: dict[str, dict]
    """Each listener's state, by listener key."""
    death_records: dict[str, DeathRecord]
    """How and when each dead creature died, by id."""
    defeated_monsters: list[DefeatedMonsterRecord]
    """The monsters the party has defeated since it left town."""
    deprivation: dict[str, DeprivationState]
    """Each member's food and water deprivation, by member id."""
    hiring: HiringState = Field(default_factory=HiringState)
    """The applicants for hire in town, each member's reputation as an employer, and the town's ill will. A save
    leaves it out while it's empty, as every save that osrlib 2.33.0 or earlier wrote does."""
    town_recruit: AbilityScoreRolls | None = None
    """The ability scores of the recruit waiting in town. A save leaves it out while nobody waits, as every save that
    osrlib 2.36.0 or earlier wrote does."""
    treasure_snapshot_cp: int | None = None
    """The party's valuation when it left town, in copper pieces, or null in town."""
    adventure_wages_cp: int = Field(default=0, ge=0)
    """The retainers' wages paid since the party left town, in copper pieces. A save leaves it out while it's 0, as
    every save that osrlib 2.33.0 or earlier wrote does, and a save with it above 0 and no `treasure_snapshot_cp`
    doesn't load."""
    treasure_baselines_cp: dict[str, Annotated[int, Field(ge=0)]] = {}
    """What members brought on the delve under way, in copper pieces, by member id, for each member whose baseline
    the load couldn't work out otherwise. A save leaves it out while it would be empty. One with an entry and no
    `treasure_snapshot_cp` doesn't load, nor does one with an entry for an id that is no member's.

    While a snapshot stands, a member with no entry gets a baseline as the save loads: the `treasure_baseline_cp`
    of their retainer record when it has one, and otherwise what they carry at the load, valued as the return
    award values treasure. When the records come to more than the snapshot, each of those retainers gets the
    snapshot's share of their record instead, rounded down. When the members without a record carry more than the
    part of the snapshot the records don't account for, each of them gets that part's share of what they carry
    instead, rounded down. A save leaves out each member whose baseline that rule gives back, so it has entries
    only once a member carries something other than what they brought. Every save that osrlib 2.34.0 or earlier
    wrote lacks it."""
    exploration: ExplorationCounters
    """The exploration counters, as the referee view reads them."""
    encounter: EncounterState | None = None
    """The open encounter, or null."""
    battle: BattleState | None = None
    """The open battle, or null."""
    rng_streams: dict[str, RngStreamState]
    """Each RNG stream's position, by stream name."""
    command_log: list[object]
    """The accepted commands. The load checks each entry."""
    event_log: list[object] = []
    """The events, when the save includes them. The load checks each entry."""


_OPAQUE_BLOCKS = frozenset({"listener_state", "command_log", "event_log"})
"""The blocks of a save that `_SavePayload` doesn't look into, so no parse error copies the keys inside them. A
listener's state can have any keys. `parse_command` and `parse_any_event` check each entry of the logs."""


def _flag_round_problems(flag_rounds: dict[str, int], flags: dict[str, str | int | bool], clock: int) -> list[str]:
    """What's wrong with a save's flag rounds: a round for a flag the save doesn't hold, or a round off the clock.

    The session records a flag's round as it writes the flag, so each round names a flag the save holds and falls
    between round 0 and the clock. A round past the clock would start a count in the future.
    """
    problems = []
    for key, at in flag_rounds.items():
        if key not in flags:
            problems.append(f"flag_rounds names {key!r}, a flag the save doesn't hold")
        elif not 0 <= at <= clock:
            problems.append(f"flag_rounds puts {key!r} at round {at}, outside rounds 0 to {clock}")
    return problems


def _inferred_baselines(party: Party, snapshot_cp: int) -> dict[str, int]:
    """The treasure baseline a load gives each member a save has no entry for, by member id, in marching order.

    A retainer whose record has a `treasure_baseline_cp` gets it, because a save that osrlib 2.34.0 wrote meant the
    same thing by it, unless the records together come to more than the snapshot (or the snapshot is below zero).
    Then each such retainer gets the snapshot's share of their record, rounded down, and nothing is left for the
    other members. Every other member gets what they carry, valued as the return award values treasure, unless
    those members together carry more than the part of `snapshot_cp` the records don't account for. Then each gets
    that part's share of what they carry, rounded down. So the inferred baselines never add up to more than the
    snapshot, or to more than 0 when it's below zero, and a departure they govern never takes a snapshot of 0 or
    more below zero. The result depends on the party and the snapshot alone, never on a save's entries, so a save
    can leave out each entry that matches it.
    """
    from osrlib.crawl.session import _member_valuation_cp

    members = {member.id: member for member in party.members if member.id is not None}
    known: dict[str, int] = {}
    if party.retainers:
        for member_id in members:
            record = party.retainer_record(member_id)
            if record is not None and record.treasure_baseline_cp is not None:
                known[member_id] = record.treasure_baseline_cp
    carried = {
        member_id: _member_valuation_cp(member) for member_id, member in members.items() if member_id not in known
    }
    available = max(0, snapshot_cp)
    recorded = sum(known.values())
    if recorded > available:
        known = {member_id: value * available // recorded for member_id, value in known.items()}
    room = available - sum(known.values())
    total = sum(carried.values())
    if total > room:
        carried = {member_id: value * room // total for member_id, value in carried.items()}
    return {member_id: known[member_id] if member_id in known else carried[member_id] for member_id in members}


def _baselines_to_save(session: GameSession) -> dict[str, int]:
    """The members' treasure baselines a save writes: each one that `_inferred_baselines` wouldn't give back."""
    snapshot_cp = session.treasure_snapshot_cp
    if snapshot_cp is None:
        return {}
    inferred = _inferred_baselines(session.party, snapshot_cp)
    return {
        member_id: baseline_cp
        for member_id, baseline_cp in session.treasure_baselines_cp.items()
        if inferred.get(member_id) != baseline_cp
    }


def _treasure_baselines(saved: _SavePayload) -> dict[str, int]:
    """Each member's treasure baseline from a save, in marching order, or an empty dict with no snapshot.

    A member the save gives no baseline gets the one `_inferred_baselines` works out, as every member of a save that
    osrlib 2.34.0 or earlier wrote during a delve does.

    Raises:
        ContentValidationError: The save has baselines and no snapshot, or a baseline for an id that is no member's.
    """
    recorded = saved.treasure_baselines_cp
    if saved.treasure_snapshot_cp is None:
        if recorded:
            # The session records baselines only while a snapshot stands, so the pair can't come from a game.
            raise ContentValidationError("save treasure_baselines_cp is set with no treasure_snapshot_cp")
        return {}
    party = saved.party
    member_ids = [member.id for member in party.members if member.id is not None]
    strangers = sorted(set(recorded) - set(member_ids))
    if strangers:
        raise ContentValidationError(f"save treasure_baselines_cp names {strangers!r}, who are no party members")
    inferred = _inferred_baselines(party, saved.treasure_snapshot_cp)
    return {member_id: recorded.get(member_id, inferred_cp) for member_id, inferred_cp in inferred.items()}


_NUMBER_LIMIT = 10**1000
"""Past this, a whole number in a save's state is refused. Python refuses to write a number of more than 4,300 digits as
text, and play adds and multiplies what a save holds, so the limit leaves the results room."""

_MOST_ITEMS = 1_000_000
"""The most items a save can hold, with each item of a stack counted. An event lists an id for each item that changes
hands, so a stack of any size would let one command use all the memory there is. A grant gives at most 1,000 items."""

_UNREAD_NUMBERS = frozenset({"master_seed", "adventure", "flags", "listener_state", "command_log", "event_log"})
"""The fields of a save whose numbers play never computes with. A flag and a listener's state can hold any number."""


def _number_problem(saved: _SavePayload) -> str | None:
    """Return what's wrong when a whole number in a save's state is past `_NUMBER_LIMIT`, or its stacks hold too much.

    A stack is an item in a pack, a pile, or a cache, and it counts for its `quantity`.

    It reads the validated payload, because a number can also arrive as text. The walk keeps its own stack, so it
    doesn't matter how deep the payload nests.
    """
    waiting: list[tuple[str, object]] = [
        (name, getattr(saved, name)) for name in type(saved).model_fields if name not in _UNREAD_NUMBERS
    ]
    items = 0
    while waiting:
        path, value = waiting.pop()
        if isinstance(value, ItemInstance | MagicItemInstance | DroppedItem):
            items += value.quantity
            if items > _MOST_ITEMS:
                return f"its stacks hold more than {_MOST_ITEMS:,} items, counting {path}"
        if isinstance(value, int):
            if not -_NUMBER_LIMIT <= value <= _NUMBER_LIMIT:
                return f"{path} is a number of more than 1,000 digits"
        elif isinstance(value, _Model):
            waiting.extend((f"{path}.{name}", field) for name, field in value.__dict__.items())
        elif isinstance(value, Mapping):
            waiting.extend((f"{path}.{key}", entry) for key, entry in value.items())
        elif isinstance(value, list | tuple):
            waiting.extend((f"{path}.{index}", entry) for index, entry in enumerate(value))
    return None


_MOST_IDS = 10**12
"""The highest id counter a save can have, far past what any game reaches. Each new id has the counter's digits in it,
so a counter of any size would let a save make ids too long to use, or a number too long for Python to write as text."""


def _id_counter_problems(saved: _SavePayload) -> list[str]:
    """What's wrong with a save's id counters: one out of range, or one behind an id the session gave out.

    The session counts up from each counter, so a counter lower than an id in use makes the session give that id again:
    a new monster group would share its id with one in the encounter, and a new monster would take the place of one that
    is still alive. The check covers what only the session creates, by the ids of the session's own form, such as
    `monster-0012`. Members, applicants, and generated caches need no check, because the session skips an id that one
    of them has. Magic items and valuables can't have one, because a party can bring its own into a new session.
    """
    counters = saved.allocator.counters
    problems = [
        f"the counter of {prefix!r} ids is out of range: it can be from 0 to {_MOST_IDS}"
        for prefix, count in counters.items()
        if not 0 <= count <= _MOST_IDS
    ]
    if problems:
        return problems
    given_out: dict[str, Iterable[str | None]] = {
        "monster": (monster.id for monster in saved.monsters),
        "npc": (npc.id for npc in saved.npcs),
        "group": () if saved.encounter is None else (group.id for group in saved.encounter.groups),
        "effect": (effect.effect_id for effect in saved.ledger.effects),
        "player-effect": saved.player_effect_ids.values(),
    }
    for prefix, ids in given_out.items():
        # A longer number is past any counter, so the session never gives that id out.
        numbers = [int(own[1]) for id_ in ids if (own := re.fullmatch(rf"{prefix}-([0-9]{{4,13}})", id_ or ""))]
        highest = max(numbers, default=0)
        if highest > counters.get(prefix, 0):
            problems.append(
                f"the counter of {prefix!r} ids is {counters.get(prefix, 0)}, and the save already has"
                f" {f'{prefix}-{highest:04d}'!r}"
            )
    return problems


def _joined_character_problems(
    joined: dict[str, str], adventure: Adventure, member_ids: set[str], allocator: IdAllocator
) -> list[str]:
    """What's wrong with a save's joined characters: an unknown character, a member named twice, or an unissued id.

    The session records the member a character became as the character joins, so each key is the id of one of the
    adventure's characters and each member is recorded once. A member who has left the party is still recorded, so
    an id that names no member now is no problem as long as the session gave it out: it's an id of the form
    `character-NNNN` at or below the allocator's count of `character` ids. An id above the count is one the session
    would later give another member, and the save it then wrote would record two characters as one member.
    """
    defined = {character.id for character in adventure.characters}
    problems = [
        f"joined_characters names {character_ref!r}, a character the adventure doesn't define"
        for character_ref in joined
        if character_ref not in defined
    ]
    seen: set[str] = set()
    issued = allocator.counters.get("character", 0)
    for character_ref, member_id in joined.items():
        if member_id in seen:
            problems.append(f"joined_characters gives {character_ref!r} the member {member_id!r}, who is another's")
        seen.add(member_id)
        number = re.fullmatch(r"character-(\d+)", member_id)
        if member_id not in member_ids and (number is None or int(number.group(1)) > issued):
            problems.append(
                f"joined_characters gives {character_ref!r} the member {member_id!r}, an id that is no member's and"
                f" that the session hasn't given out (it has given out {issued} character ids)"
            )
    return problems


def _restore_morale_checks_held(session: GameSession) -> None:
    """Copy the checks each group held from a save's open battle into the group, for a save from 2.18.0 or before.

    A save that this osrlib wrote has the same counts in both places, so the copy changes nothing for it.
    """
    if session.encounter is None or session.battle is None:
        return
    passed = session.battle.morale.passed
    for group in session.encounter.groups:
        held = min(passed.get(group.id, 0), 2)
        if held > group.morale_checks_held:
            group.morale_checks_held = held


def load_game(document: Mapping[str, object]) -> GameSession:
    """Restore a session from a save document.

    Pass it the save document, parsed back from JSON, and you get a
    [`GameSession`][osrlib.crawl.session.GameSession] in the state it had when
    [`save_game`][osrlib.persistence.save_game] wrote it. The party is in the same place, with
    the same clock, hit points, and RNG streams, so the next roll is the roll the saved game
    was about to make.

    Code you attached to the session doesn't come back, because a save can't contain code. The
    restored session has no listeners and no
    [`action_policies`][osrlib.crawl.session.GameSession.action_policies]. Before you execute
    another command, call [`register_listener`][osrlib.crawl.session.GameSession.register_listener]
    again for each listener, including the [`Interpreter`][osrlib.crawl.interpreter.Interpreter]
    if you use it, and set your action policies again. Each listener's state is in the save,
    under its key, and the restored session passes it to the listener on its next call.

    You don't need to do anything for an older save. The call checks the document, then
    upgrades a copy of the payload through [`MIGRATIONS`][osrlib.persistence.MIGRATIONS], one
    schema version at a time, before it rebuilds anything. The call doesn't change `document`,
    and the restored session shares nothing with it. Each item template that a party member's or
    an NPC adventurer's stack embeds takes the display names of the session's catalog, as
    [`ItemInstance.template`][osrlib.core.items.ItemInstance.template] describes, so the gear in a
    save that osrlib 2.7.0 wrote is named as a new session names it, and the next save writes those
    names. A save that this osrlib wrote loads to a session that saves the same document again, except in the case
    the next paragraph describes.

    Up to 2.16.0, an unidentified bag of holding took its carrier's treasure, so a save from 2.16.0 or before can
    hold an unidentified bag whose carrier's treasure weighs more than 600 coins outside the identified bags. The
    call identifies each such bag as it loads, by the rule the session applies after every command, so the member
    weighs what the save showed and can move as before. No event records this identification, so the restored
    `event_log` has no [`ItemIdentifiedEvent`][osrlib.crawl.events.ItemIdentifiedEvent] for that bag, and a
    client that rebuilds what the party knows from the log takes the bag's name from the view. A
    [`replay_game`][osrlib.persistence.replay_game] of the same command log starts from the party before any
    command and identifies the bag at its first accepted command after the treasure passes 600 coins, with the
    event, so the replay and the load agree that the bag is identified. A party that comes into a new session with
    such a bag has it identified as the session is created, so a replay of that session identifies it there too.

    Up to 2.18.0, a lantern's light stayed on the member a lantern left, so a save from 2.18.0 or before can hold a
    lantern light on a member who carries no lantern for it. The call marks each such light as it loads. A marked
    light burns on its holder until it runs out and lights the party as before, but it never moves with another
    item, never goes out with one, and never counts against a lantern the member carries, so that lantern can still
    be lit.

    Up to 2.18.0, the morale checks a monster group had held lived only in the open battle's
    [`BattleState.morale`][osrlib.crawl.battle.BattleState.morale]. The call copies each group's count from there into
    [`EncounterGroup.morale_checks_held`][osrlib.crawl.encounter.EncounterGroup.morale_checks_held] as it loads, so a
    group that held two checks keeps fighting after the battle ends and in a later battle of the same encounter.

    During a delve, the session keeps what each member brought on it in
    [`treasure_baselines_cp`][osrlib.crawl.session.GameSession.treasure_baselines_cp], and a save writes only the
    entries the call can't work out as it loads. A member with no entry gets the
    [`RetainerRecord.treasure_baseline_cp`][osrlib.crawl.party.RetainerRecord.treasure_baseline_cp] of their
    retainer record when it has one, and otherwise what they carry at the load. When the records come to more than
    the snapshot, each of those retainers gets the snapshot's share of their record instead, rounded down. When the
    members without a record carry more than the part of the snapshot the records don't account for, which means
    some of it is treasure found in the dungeon, each of them gets that part's share of what they carry, rounded
    down. So the baselines never add up to more than the snapshot, or to more than 0 when a 2.34.0 removal took the
    snapshot below zero. A save that osrlib 2.34.0 or earlier wrote during a delve has no entries, so every
    member of it gets a baseline this way: coin a member carried at the load counts as brought as far as the snapshot
    covers it, and treasure found after the load that leaves with a member earns nothing. A save written outside a
    delve has no snapshot and loads as before.

    Some older saves don't load. Up to 2.36.0, an id in an adventure could have any length. The call refuses a
    save whose adventure has an id or a flag key longer than
    [`MAX_ID_LENGTH`][osrlib.crawl.adventure.MAX_ID_LENGTH], 200 characters, with the error that
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] raises for that adventure. A flag key that a
    command sets has no such limit.

    A save with a very large party doesn't load either, though osrlib 2.37.0 and earlier could write one. The call
    refuses a party with more than [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members, 100, the dead
    included, and a member whose id is longer than `MAX_ID_LENGTH`. It also refuses a save with more than 120 applicants
    for hire, the most a town can have, or an applicant whose id is longer than `MAX_ID_LENGTH`. Play can't write either
    of those.

    Up to 2.37.0, a name, a text, or a template in an adventure could have any length too. The call refuses
    a save whose adventure has a name longer than [`MAX_NAME_LENGTH`][osrlib.crawl.adventure.MAX_NAME_LENGTH], a text
    that play repeats longer than [`MAX_TEXT_LENGTH`][osrlib.crawl.adventure.MAX_TEXT_LENGTH], or a bundled monster,
    item, spell, or lasting modifier longer than
    [`MAX_TEMPLATE_LENGTH`][osrlib.crawl.adventure.MAX_TEMPLATE_LENGTH]. It refuses the same in the template that each
    monster and each stack of items in the save has.

    A newer osrlib can add event types and message codes within the same schema version. The
    call keeps an event as a dict when this osrlib doesn't define its type, or defines the type
    but not its code. The next save writes the dict back out unchanged, so the log loses no
    entries when an older osrlib loads it.

    Args:
        document: A document that [`save_game`][osrlib.persistence.save_game] produced,
            usually parsed back from JSON.

    Returns:
        The restored session, with no listeners or action policies registered.

    Raises:
        ContentValidationError: If the document isn't a save, if the envelope or the payload
            is malformed, if its schema version is below 1, if its adventure, or the template of a
            monster or an item in it, has something longer than the limits above, or if a logged command is
            of a type this osrlib doesn't define. It's raised for a party with more than
            [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members, for more than 120
            applicants for hire, and for a member or an applicant whose id is longer than `MAX_ID_LENGTH`.
            When a save breaks several limits, the error reports the first in this order: the lengths in
            the adventure, the applicants, the templates of the monsters, the NPC adventurers, and the applicants'
            items, the number of members, the length of their ids, a member with no id or a repeated one, the
            party's `columns`, and the templates of the party's items. The checks of the id counters and the dungeon
            state come after. It's also raised when the dungeon state names something the
            adventure doesn't have: a party location on a missing dungeon, level, or cell, a generated
            cache whose `cell_ref` names no cell, a generated cache whose `lair_area_ref` doesn't fit
            its `origin` and its cell, a drop pile keyed by a cell reference that names no cell, or a
            `trap_beliefs` entry keyed by a reference that names no trapped area or cache. The
            message identifies each such entry and its reference. It's raised for a `trap_beliefs`
            entry about a trap in `unnoticed_traps`, which the party never knew of. It's raised too for a save whose
            `mode` is `encounter` with no open encounter, or `battle` without both an open encounter
            and an open battle, and for one whose `mode` is `exploring`, `encounter`, or `battle`
            while the party's location is the town. It's raised for a save in which an encounter
            group lists a monster or NPC adventurer that the save doesn't have, an open battle lists a
            hiding member who isn't in the party, a party member, a monster, an NPC adventurer, or an
            encounter group has no id or an empty one, or
            `exploration.provisions_day` isn't the clock's day, since the session settles food and water
            for each day the clock enters and the next command would settle every day between them. A
            number that `int()` can't read, such as an infinity, is refused too.

            The call also raises it for a save that no session could have written and that would make a view or a
            later command raise or run without end:

            - An open encounter in a mode other than `encounter`, `battle`, and `tactical`, or an open battle in a
              mode other than `battle` and `tactical`.
            - An encounter whose `stance` isn't a [`ReactionResult`][osrlib.core.tables.ReactionResult], two encounter
              groups with the same id, a group with a party member's id, or a monster or NPC adventurer listed twice
              in the encounter's groups.
            - A `columns` of the party above 100, the most members a party can have.
            - A counter of the [`IdAllocator`][osrlib.core.monsters.IdAllocator] below 0 or above 10**12, or one lower
              than the number in an id the session has given to a monster, an NPC adventurer, an encounter group, or an
              effect. The session would give that id out again.
            - More than 1,000,000 items in the stacks that the party, the NPC adventurers, the applicants, and the
              dungeons hold together.
            - A whole number of more than 1,000 digits in the state of the party, the dungeons, or play. The
              adventure, the flags, the listeners' state, and the logs can contain one.

            It's raised for a save with a mapping that has a key of more than 200 characters and many values under
            it, because every error about one of those values would repeat the key. A long key with a few values,
            such as a flag's, loads. When the payload doesn't fit its models, the message lists the first 20
            problems.

            The models also refuse
            other values that play couldn't use, and the call raises this error for them: a
            [`MagicItemInstance`][osrlib.core.items.MagicItemInstance] whose template or base item isn't
            in the built-in catalogs, a malformed
            [`DungeonState`][osrlib.crawl.dungeon.DungeonState] key, and the params that
            [`MonsterAbility`][osrlib.core.monsters.MonsterAbility] and
            [`ClassAbility`][osrlib.core.classes.ClassAbility] check. The saved adventure gets the
            checks of [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] whose failure
            would make a command raise, and the call raises this error when one fails: a bundled
            monster's or an area's treasure type letter that isn't a treasure type, an entrance off the
            grid, a keyed encounter's or a wandering table's unknown monster, a keyed encounter's
            alignment outside its monster's options, a feature's unknown item or magic item, or a
            transition, or a trap's transition, that leads to a level that doesn't exist or to a cell
            off its grid, or a hidden stairs, trapdoor, or chute that shares its cell with another. The
            template stored in each saved monster gets the same check of its
            [`appears_as`][osrlib.core.monsters.MonsterTemplate.appears_as] as the adventure's templates, against
            the session's catalog, and the call raises this error for one that names no template, the template's
            own id, or a disguised template. A saved adventure that breaks only an authoring rule that play
            tolerates, such as an area with no cell of its own, still loads. A retry with the same document fails
            the same way. The call checks the JSON type of every field it reads, at every depth, before it restores any
            of them. A value of the wrong type anywhere in the payload, such as a `quests` that is a list,
            a `listener_state` entry that is a number, or an `exploration.heard_areas` that holds numbers,
            raises this error, and the message states the path of each such field. The fields that the
            session stores as plain dicts and lists are checked against the types that
            [`RefereeView`][osrlib.crawl.views.RefereeView] reads, so a value that passes the load
            doesn't make a view raise later. A field that an older release didn't write still loads with
            its default. It's raised for a save with `treasure_baselines_cp` and no `treasure_snapshot_cp`, or with a
            `treasure_baselines_cp` entry for an id that is no member's.
        osrlib.errors.SaveVersionError: If the document's schema version is newer than this osrlib
            reads. Tell the player to upgrade osrlib. The file itself is fine.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession
        from osrlib.persistence import load_game, save_game

        rules = Ruleset()
        roll = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        pc = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=roll)
        party = Party(members=[pc.character])

        level = LevelSpec(number=1, width=2, height=1, entrance=(0, 0), edges={"1,0:west": Edge(kind=EdgeKind.OPEN)})
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        town = TownSpec(name="Startingdale", travel_turns={"crypt": 1})
        adventure = Adventure(name="A First Delve", town=town, dungeons=(crypt,))

        session = GameSession.new(party, adventure, seed=7)
        document = save_game(session)
        restored = load_game(document)
        assert save_game(restored) == document
        ```
    """
    payload = check_document(document, "save")
    try:
        payload = _migrate(payload, int(cast(int, document["schema_version"])))
        # Every field's JSON type is checked here, before any of it reaches a session, so a wrong type anywhere in
        # the payload is refused with its path, and the views, which read the same types, can't fail on it later.
        if problem := _costly_keys_problem({key: payload[key] for key in payload if key not in _OPAQUE_BLOCKS}):
            raise ContentValidationError(f"save payload failed validation: {problem}")
        saved = _SavePayload.model_validate(payload)
        problem = _number_problem(saved)
        if problem is not None:
            raise ContentValidationError(f"save failed validation: {problem}")
        player_handle_key = bytes.fromhex(saved.player_handle_key) if saved.player_handle_key is not None else None
        adventure = saved.adventure
        # Everything below, the views, and play copy the adventure's ids into keys and references, and repeat its names,
        # texts, and templates.
        _refuse_over_limits(adventure)
        _validate_canonical_references(adventure)
        _refuse_oversized_hiring(saved.hiring)
        carried = _template_lines(monsters=saved.monsters, npcs=saved.npcs, hiring=saved.hiring)
        if carried:
            raise ContentValidationError("a template in the save is over a limit:\n" + "\n".join(carried))
        session = GameSession(
            party=saved.party,
            adventure=adventure,
            ruleset=saved.ruleset,
            streams=RngStreams(master_seed=saved.master_seed),
            master_seed=saved.master_seed,
            player_handle_key=player_handle_key,
        )
        session.mode = saved.mode
        session.clock = GameClock(rounds=saved.clock_rounds)
        problems = _id_counter_problems(saved)
        if problems:
            raise ContentValidationError("save allocator failed validation:\n" + "\n".join(problems))
        session.allocator = saved.allocator
        session.ledger = saved.ledger
        session.dungeon_state = saved.dungeon_state
        problems = _dungeon_state_reference_problems(session)
        if problems:
            raise ContentValidationError("save dungeon_state failed validation:\n" + "\n".join(problems))
        if not all(instance.id for instance in saved.monsters):
            raise ContentValidationError("a monster in the save carries no id")
        session.monsters = {instance.id: instance for instance in saved.monsters}
        catalog = {template.id: template for template in session.effective_monsters.monsters}
        problems = sorted(
            {
                f"{instance.id}: {problem}"
                for instance in saved.monsters
                if (problem := _disguise_problem(instance.template, catalog)) is not None
            }
        )
        if problems:
            raise ContentValidationError("save monsters failed validation:\n" + "\n".join(problems))
        session.npcs = {}
        for npc in saved.npcs:
            if not npc.id:
                raise ContentValidationError("an NPC in the save carries no id")
            session.npcs[npc.id] = npc
        for npc in session.npcs.values():
            _take_catalog_item_names(session.effective_equipment, npc)
        session.flags = saved.flags
        problems = _flag_round_problems(saved.flag_rounds, saved.flags, saved.clock_rounds)
        if problems:
            raise ContentValidationError("save flag_rounds failed validation:\n" + "\n".join(problems))
        session.flag_rounds = saved.flag_rounds
        session.fired_triggers = saved.fired_triggers
        member_ids = {member.id for member in saved.party.members if member.id is not None}
        problems = _joined_character_problems(saved.joined_characters, adventure, member_ids, saved.allocator)
        if problems:
            raise ContentValidationError("save joined_characters failed validation:\n" + "\n".join(problems))
        session.joined_characters = dict(saved.joined_characters)
        if saved.held_commands and saved.mode not in _companions._HOLDING_MODES:
            # The session runs or drops every held command as the encounter closes, so it never saves one outside it.
            raise ContentValidationError(
                f"save held_commands holds {len(saved.held_commands)} command(s) in the mode"
                f" {saved.mode.value!r}, and only an open encounter holds any"
            )
        session.held_commands = list(saved.held_commands)
        session.journal = saved.journal
        if "quests" in saved.model_fields_set:
            # For a payload without the block, the session keeps the block the constructor seeded from
            # the save's adventure, which is right for a save from a release whose
            # adventures had no quests: that seed is the empty block anyway.
            session.quests = saved.quests
        session.listener_state = saved.listener_state
        session.death_records = saved.death_records
        session.deprivation = saved.deprivation
        session.party_state.reputation = saved.hiring.reputation
        session.setting_state.towns[session.adventure_state.key] = TownState(
            applicants=saved.hiring.applicants,
            ill_will=saved.hiring.ill_will,
            departed_candidates=saved.hiring.departed_candidates,
            recruit=saved.town_recruit,
        )
        for applicant in saved.hiring.applicants:
            _take_catalog_item_names(session.effective_equipment, applicant.character)
        if saved.adventure_wages_cp and saved.treasure_snapshot_cp is None:
            # The session counts wages only while a snapshot stands, so the pair can't come from a game.
            raise ContentValidationError("save adventure_wages_cp is above 0 with no treasure_snapshot_cp")
        baselines = _treasure_baselines(saved)
        if saved.treasure_snapshot_cp is not None or saved.defeated_monsters:
            # A party that a referee placed in a dungeon has no snapshot, and what it has defeated still counts.
            session.party_state.expedition = Expedition(
                treasure_snapshot_cp=saved.treasure_snapshot_cp,
                treasure_baselines_cp=baselines,
                wages_cp=saved.adventure_wages_cp,
                defeated_monsters=saved.defeated_monsters,
            )
        # A retainer's record contains a copy of their baseline, so the two agree as the save loads.
        _peril._sync_treasure_baselines(session)
        exploration = saved.exploration
        session.odometer_thirds = exploration.odometer_thirds
        session.turns_since_rest = exploration.turns_since_rest
        session.wandering_counter = exploration.wandering_counter
        session.noise_since_check = exploration.noise_since_check
        session.sleep_count = exploration.sleep_count
        session.last_prepared_sleep = dict(exploration.last_prepared_sleep)
        session.alerted_areas = list(exploration.alerted_areas)
        session.heard_areas = list(exploration.heard_areas)
        session.party_state.provisions_day = exploration.provisions_day
        if exploration.provisions_day != session.clock.days:
            # The session settles food and water for each day the clock enters, in the same call that moves the
            # clock, so the two agree after every command. The next command would settle every day between them.
            raise ContentValidationError(
                f"save exploration failed validation: provisions_day is {exploration.provisions_day}, "
                f"and the clock is on day {session.clock.days}"
            )
        session.encounter = saved.encounter
        if session.encounter is not None:
            # A chase saved before groups kept their distances in step with it resumes from the gap.
            _restore_chase_distances(session.encounter)
        session.battle = saved.battle
        if session.encounter is not None and session.battle is not None:
            # A save from before `EncounterState.fought` existed says nothing of the fight its open battle shows.
            session.encounter.fought = True
        _restore_morale_checks_held(session)
        problems = _open_state_problems(session)
        if problems:
            raise ContentValidationError("save mode failed validation:\n" + "\n".join(problems))
        session.streams.restore_states(saved.rng_streams)
        session.command_log = []
        for entry in saved.command_log:
            if not isinstance(entry, Mapping):
                raise ContentValidationError(f"save command log has an entry that isn't a mapping: {entry!r}")
            command = parse_command(entry)
            if command is None:
                raise ContentValidationError(f"save command log carries unknown command type {entry!r}")
            session.command_log.append(command)
        session.event_log = []
        for entry in saved.event_log:
            if not isinstance(entry, Mapping):
                raise ContentValidationError(f"save event log has an entry that isn't a mapping: {entry!r}")
            event = parse_any_event(entry)
            session.event_log.append(event if event is not None else dict(entry))
        if "player_effect_ids" in saved.model_fields_set:
            session.player_effect_ids = saved.player_effect_ids
        else:
            _map_live_effects_to_themselves(session)
        session._identify_packed_bags()
        _mark_lights_without_lanterns(session)
    except (ArithmeticError, KeyError, TypeError, ValueError) as error:
        if isinstance(error, ContentValidationError):
            raise
        raise ContentValidationError(f"save payload failed validation: {_parse_problems(error)}") from error
    return session


def replay_game(
    seed: int,
    party_document: Mapping[str, object],
    adventure: Adventure,
    ruleset: Ruleset,
    commands: Sequence[Command | Mapping[str, object]],
    *,
    player_handle_key: bytes | None = None,
    recorded_engine_version: str | None = None,
    retainers: Sequence[RetainerRecord] = (),
    companions: Sequence[CompanionRecord] = (),
) -> GameSession:
    """Rebuild a session by running its recorded commands again from the seed.

    [`load_game`][osrlib.persistence.load_game] restores a stored state. This call plays the
    game a second time instead: it starts a new session on the same master seed, then
    executes every command in the log, in order. Each random draw comes from a seeded stream,
    so the rolls come out the same, and the session you get back matches a load of the same
    save, apart from the state and the events that listeners returned.

    Use it to audit a game, to reproduce a player's bug report from their save, or to check
    that a rules change you made changed nothing it shouldn't have. Use `load_game` for
    everything else, including resuming play. A replay re-runs the whole game, and gives you
    nothing a load doesn't.

    To replay a stored game, load its save with `load_game` first. Take the seed, the
    adventure, the ruleset, and the command log from the restored session's `master_seed`,
    `adventure`, `ruleset`, and `command_log`. If its commands carry opaque feature handles,
    pass the original `player_handle_key` from server-side state. `load_game` upgrades an
    older save to the current schema, so those values are in the format this osrlib reads. Take
    `recorded_engine_version` from the save document's `engine_version`.

    The save doesn't contain the starting party, so keep it yourself. `party_document` must be
    the party as it was before any session used it, because
    [`GameSession.new`][osrlib.crawl.session.GameSession.new] assigns member ids itself, in
    party order, the same way both times. Make that document with
    [`party_to_document`][osrlib.core.character.party_to_document] when you create the party,
    and keep it beside your saves.

    A party document holds the characters and nothing else. If the game started from a
    [`Party`][osrlib.crawl.party.Party] built with retainer or companion records, keep those records as they were
    before play too, and pass them in `retainers` and `companions`. Play changes the records, so the ones in a
    save aren't the starting ones. A game whose retainers and companions all joined during play needs neither
    argument, because the commands that made them are in the log.

    A replay runs with no listeners registered. The original session accepted and logged each
    command a listener executed, like an [`Interpreter`][osrlib.crawl.interpreter.Interpreter]
    running a trigger's consequences, so the replay executes it again from the log. A listener
    registered on a replay would execute those commands a second time, and the replay would no
    longer match the original game.

    That's a limit of replay: the replayed session has no listener state and none of the
    events a listener returned. Its `listener_state` is empty, and its `event_log` lacks those
    events. If your game needs that state, load the save with `load_game`, which restores
    `listener_state` and the event log. If a replay has to rebuild something a listener
    tracks, have the listener record it with a command, like
    [`SetFlag`][osrlib.crawl.commands.SetFlag], so the command log contains it.

    Args:
        seed: The master seed the original session ran under, from the save's `master_seed`.
        party_document: The starting party, from
            [`party_to_document`][osrlib.core.character.party_to_document], made before the
            party joined any session.
        adventure: The adventure the game was played in.
        ruleset: The ruleset the game was played under. A different one can change outcomes,
            and this call doesn't detect that.
        commands: The accepted commands, in order, either as
            [`Command`][osrlib.crawl.commands.Command] objects or as the dicts a save contains
            under `command_log`.
        player_handle_key: The original server-side feature handle key. Pass it when the log
            contains opaque handles from that session. Leave it out to deterministically derive
            handles from `seed`, as old sessions do.
        recorded_engine_version: The `engine_version` from the save the log came from. Pass
            it to make `replay_game` raise an error under a different osrlib version. Leave it
            out and the replay runs without that check.
        retainers: The retainer records the starting party was built with, as
            [`Party.retainers`][osrlib.crawl.party.Party.retainers] had them before play. Leave it out for a
            party that started with none.
        companions: The companion records the starting party was built with, as
            [`Party.companions`][osrlib.crawl.party.Party.companions] had them before play. Leave it out for a
            party that started with none.

    Returns:
        The replayed session, in the state the original reached, with no listeners registered.

    Raises:
        ReplayVersionError: If `recorded_engine_version` is given and doesn't match the
            installed [`engine_version`][osrlib.versioning.engine_version]. The call raises
            before it runs any command. Load the save instead, which works across engine
            versions.
        ContentValidationError: If `party_document` isn't a valid party document, if `retainers` or `companions`
            has a record the party refuses, such as one that names no member, if `adventure` or the starting party
            fails the checks [`GameSession.new`][osrlib.crawl.session.GameSession.new] runs, if `commands` is a string,
            a mapping, or a value that can't be iterated, if a logged command isn't a mapping, is of a type this
            osrlib doesn't define, or has fields that don't fit that type, or if the session rejects
            a logged command. The log contains
            only commands the original session accepted, so a rejection means the replay no
            longer matches the game it was meant to reproduce. Check that you passed the
            starting party, the same ruleset and seed, and the original player-handle key
            when the log contains handles. The checks of the party refuse one with more than
            [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members, 100, a member who arrives with an id
            longer than [`MAX_ID_LENGTH`][osrlib.crawl.adventure.MAX_ID_LENGTH], 200 characters, and two members who
            arrive with the same id.
        osrlib.errors.SaveVersionError: If a newer osrlib wrote `party_document`.

    Examples:
        ```python
        import json

        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character, party_to_document
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import EnterDungeon
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession
        from osrlib.persistence import load_game, replay_game, save_game, session_state

        rules = Ruleset()
        roll = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        pc = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=roll)
        # Keep the party document from before play: the save doesn't contain it.
        starting_party = party_to_document([pc.character])

        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        town = TownSpec(name="Startingdale", travel_turns={"crypt": 1})
        adventure = Adventure(name="A First Delve", town=town, dungeons=(crypt,))

        session = GameSession.new(Party(members=[pc.character]), adventure, seed=7, ruleset=rules)
        session.execute(EnterDungeon(dungeon_id="crypt"))
        stored = json.dumps(save_game(session))

        # Later: read the save back, load it, and replay its command log from the seed.
        document = json.loads(stored)
        saved = load_game(document)
        replayed = replay_game(
            saved.master_seed,
            starting_party,
            saved.adventure,
            saved.ruleset,
            saved.command_log,
            recorded_engine_version=document["engine_version"],
        )
        print(session_state(replayed) == session_state(saved))
        # True
        ```
    """
    if recorded_engine_version is not None and recorded_engine_version != engine_version():
        raise ReplayVersionError(
            f"command log recorded under engine {recorded_engine_version}, running {engine_version()}"
        )
    if isinstance(commands, (str, bytes, Mapping)) or not isinstance(commands, Iterable):
        # A string or a mapping is iterable, and neither is a command log. Any other iterable replays, as it always has.
        raise ContentValidationError(f"replay commands must be a list, not {type(commands).__name__}")
    from osrlib.core.character import party_from_document

    members = party_from_document(party_document)
    try:
        party = Party(members=members, retainers=list(retainers), companions=list(companions))
    except ValidationError as error:
        raise ContentValidationError(
            f"the replay's starting party failed validation: {_parse_problems(error)}"
        ) from error
    session = GameSession.new(
        party,
        adventure,
        seed=seed,
        ruleset=ruleset,
        player_handle_key=player_handle_key,
    )
    for entry in commands:
        if isinstance(entry, Command):
            command = entry
        else:
            command = parse_command(entry)
            if command is None:
                raise ContentValidationError(f"replay log carries unknown command type {entry!r}")
        result = session.execute(command)
        if not result.accepted:
            codes = [rejection.code for rejection in result.rejections]
            raise ContentValidationError(f"replayed command {command.command_type!r} was rejected: {codes}")
    return session

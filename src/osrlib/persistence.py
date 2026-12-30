"""Save and restore a game, party, campaign, or setting, or replay a game from its accepted commands.

Call [`save_game`][osrlib.persistence.save_game] on a
[`GameSession`][osrlib.crawl.session.GameSession] and store the result as JSON.
Pass the decoded document to [`load_game`][osrlib.persistence.load_game] to resume play.
Keep the save on the server or with the referee because it includes hidden information
and the seed for future rolls.

To inspect the data without the document envelope, call
[`session_state`][osrlib.persistence.session_state]. The schema 7 payload has five blocks.

- `party_state` contains the party, clock, ID counters, effects, current trip, and any journey on a map.
- `setting_state` records changes to towns and regions.
- `adventure_state` records changes to the dungeon, creatures, flags, and quest progress.
- `adventure` includes the setting and placement used for play, if any.
- `run` includes the ruleset, seed, random streams, mode, encounter, battle, logs, and any opening.

Every game save includes the accepted commands. Pass `include_event_log=False` to omit the event
history. To display events to players, filter them through
[`player_copy`][osrlib.crawl.events.player_copy] first.

To store a party between adventures, call [`save_party_state`][osrlib.persistence.save_party_state] with the
[`PartyState`][osrlib.crawl.states.PartyState] from
[`GameSession.hand_off`][osrlib.crawl.session.GameSession.hand_off]. Read it back with
[`load_party_state`][osrlib.persistence.load_party_state] and pass the result to
[`GameSession.new`][osrlib.crawl.session.GameSession.new]. Keep this document with the referee too.
It omits the seed and player-handle key but can reveal hidden items and companions.

To store a [`Campaign`][osrlib.crawl.campaign.Campaign], use
[`save_campaign`][osrlib.persistence.save_campaign] and [`load_campaign`][osrlib.persistence.load_campaign].
The campaign records which run is open. Store the matching game save separately to resume play.

Use [`save_setting`][osrlib.persistence.save_setting] and [`load_setting`][osrlib.persistence.load_setting] for a
reusable [`Setting`][osrlib.crawl.adventure.Setting]. This document contains the map and towns as you wrote them.
Changes during play belong in the game save.

To reproduce a bug, pass the save to [`replay_session`][osrlib.persistence.replay_session].
It runs the commands from the [`opening`][osrlib.crawl.session.GameSession.opening], a snapshot
of the game before the first command. For a separate log or a save from before 3.0, call
[`replay_game`][osrlib.persistence.replay_game] with the original seed, starting party document,
adventure, ruleset, and command log. Both functions omit private listener state and events
that listeners returned directly.

The envelope described in [`osrlib.versioning`][osrlib.versioning] includes two version stamps. `load_game` uses
`schema_version` to select [`MIGRATIONS`][osrlib.persistence.MIGRATIONS] for older saves.
Pass the original `engine_version` to `replay_game` as `recorded_engine_version` to detect
a change in engine version that could affect the outcome. A mismatch raises
[`ReplayVersionError`][osrlib.errors.ReplayVersionError].

Typical usage:

```python
import json

from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EnterDungeon
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game, replay_session, save_game, session_state

rules = Ruleset()
roll = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
pc = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=roll)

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

replayed = replay_session(document)
print(session_state(replayed) == session_state(restored))
# True
```
"""

import copy
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from types import MappingProxyType
from typing import Annotated, cast

from pydantic import ConfigDict, Field, ValidationError
from pydantic_core import to_jsonable_python

from osrlib import _schema_6
from osrlib._parsing import _MOST_IDS, _costly_keys_problem, _parse_problems, _quoted
from osrlib.core.effects import Condition, has_condition
from osrlib.core.frozen import _Model
from osrlib.core.items import ItemInstance, MagicItemInstance
from osrlib.core.monsters import IdAllocator
from osrlib.core.rng import RngStreams, RngStreamState
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.crawl import _companions, _journey, _peril
from osrlib.crawl._feature_handles import _dungeon_state_reference_problems
from osrlib.crawl._light import _mark_lights_without_lanterns
from osrlib.crawl._limits import _refuse_over_limits, _refuse_overlong_names, _template_lines
from osrlib.crawl._names import _qualified_id
from osrlib.crawl._player_effect_ids import _map_live_effects_to_themselves
from osrlib.crawl._start import _instances, _region_instances
from osrlib.crawl.adventure import (
    _CANDIDATES_LIMIT,
    MAX_ID_LENGTH,
    Adventure,
    AdventurePlacement,
    Setting,
    _bundled_place,
    _disguise_problem,
    _validate_canonical_references,
    validate_setting,
)
from osrlib.crawl.battle import BattleState
from osrlib.crawl.campaign import Campaign, CampaignAdventure
from osrlib.crawl.commands import Command, JoinParty, LeaveParty, PlaceParty, SessionMode, parse_command
from osrlib.crawl.dungeon import DroppedItem, DropPile, _PartyDrop
from osrlib.crawl.encounter import EncounterState, _restore_chase_distances
from osrlib.crawl.events import GameOverEvent, ItemAcquiredEvent, parse_any_event
from osrlib.crawl.hiring import _refuse_oversized_hiring
from osrlib.crawl.party import CompanionRecord, Party, RetainerRecord
from osrlib.crawl.session import GameSession, _adventure_digest, _check_party
from osrlib.crawl.states import (
    AdventureState,
    Expedition,
    PartyState,
    RegionState,
    SettingState,
    TownState,
    _adventure_state_data,
    _Opening,
)
from osrlib.crawl.tactical import OPEN_FIELD_FEET, TacticalBattle
from osrlib.errors import ContentValidationError, ReplayVersionError
from osrlib.versioning import SCHEMA_VERSION, check_document, engine_version, stamp_document

__all__ = [
    "MAX_CAMPAIGN_ADVENTURES",
    "MAX_CAMPAIGN_RUNS",
    "MAX_PARTY_STATE_ITEMS",
    "MIGRATIONS",
    "load_campaign",
    "load_game",
    "load_party_state",
    "load_setting",
    "migrate_1_to_2",
    "migrate_2_to_3",
    "migrate_3_to_4",
    "migrate_4_to_5",
    "migrate_5_to_6",
    "migrate_6_to_7",
    "replay_game",
    "replay_session",
    "save_campaign",
    "save_game",
    "save_party_state",
    "save_setting",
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


_BAD_SAVE = (ArithmeticError, AttributeError, LookupError, RecursionError, TypeError, ValueError)


def migrate_5_to_6(payload: dict) -> dict:
    """Convert a flat schema 5 save payload to the five blocks of schema 6.

    [`load_game`][osrlib.persistence.load_game] runs this step automatically through
    [`MIGRATIONS`][osrlib.persistence.MIGRATIONS] and validates the result. Call this function
    directly to inspect the conversion before validation.

    The migration fills in missing treasure baselines. If a party in a dungeon or one with pending
    monster defeats lacks a treasure snapshot, its current coins and valuables set the starting
    value for the trip. Recorded defeats still count toward the next award.

    When magic items or valuables share an instance ID, the first in lookup order retains it.
    Later instances get new IDs. A sword light follows a sword that can produce it, preferring
    the current bearer. In a pending tactical declaration, `item_id` follows the first matching
    item the member carries and `weapon_id` follows the first matching weapon they wield.

    The migration drops stale effect references on equipment and removes
    conditions and modifiers the referenced effect doesn't grant to that creature. A petrified
    creature with a stale reference gets a new petrification effect. Logged IDs stay unchanged.

    All current members count as participants in an open trip. If every member is dead or petrified,
    the party counts as fallen unless the adventure is already won. Every concluding quest gets
    [`wins_on`][osrlib.crawl.quests.QuestSpec.wins_on] set to `"completion"`. A victory stays won, with
    the saved round as both the completion and victory round, and awards no XP retroactively.

    Args:
        payload: The `payload` dictionary from a schema 5 save. The migration leaves it unchanged.

    Returns:
        A new dictionary with `party_state`, `setting_state`, `adventure_state`, `adventure`, and `run`.

    Raises:
        ContentValidationError: If a required field is missing or malformed, or if the migration
            finds duplicate effect IDs in the ledger or duplicate IDs in the monster or NPC list.

    Examples:
        ```python
        def migrated_trip(document: dict) -> dict | None:
            from osrlib.persistence import migrate_5_to_6
            from osrlib.versioning import check_document

            payload = check_document(document, "save")
            if document["schema_version"] != 5:
                raise ValueError("Expected a schema 5 save")
            return migrate_5_to_6(payload)["party_state"]["expedition"]
        ```
    """
    try:
        return _schema_6._blocks(copy.deepcopy(payload))
    except _BAD_SAVE as error:
        raise ContentValidationError(f"save payload failed validation: {_parse_problems(error)}") from error


def _purchase_key(entry: dict) -> tuple[str, tuple[str, ...]] | None:
    """Match the buyer and ordered lots, leaving malformed records for the parsers."""
    buyer = entry.get("character_id")
    items = entry.get("item_ids")
    if isinstance(buyer, str) and isinstance(items, (list, tuple)) and all(isinstance(item, str) for item in items):
        return buyer, tuple(items)
    return None


def migrate_6_to_7(payload: dict) -> dict:
    """Update game endings and purchases in a schema 6 save's event log.

    [`load_game`][osrlib.persistence.load_game] runs this step automatically. It uses the same
    [`parse_any_event`][osrlib.crawl.events.parse_any_event] reader as a standalone log. A game ending
    loses its English `reason` after the reader infers any missing `cause`. A purchase lists each unit
    in lot order. The command still lists lots and identifies purchases re-saved with empty counts.

    Args:
        payload: The payload of a schema 6 save. The migration leaves it unchanged.

    Returns:
        A copy in schema 7 format. A save without an event log still omits it.

    Raises:
        ContentValidationError: If a known game ending or purchase fails validation.
    """
    payload = copy.deepcopy(payload)
    run = payload.get("run")
    purchases = Counter(
        key
        for command in _dicts(_entries(run, "command_log"))
        if command.get("command_type") == "purchase_equipment" and (key := _purchase_key(command)) is not None
    )
    for entry in _dicts(_entries(run, "event_log")):
        if entry.get("event_type") == "game_over":
            event = parse_any_event(entry)
            if isinstance(event, GameOverEvent):
                entry["cause"] = event.cause
                entry.pop("reason", None)
        elif entry.get("event_type") == "item_acquired" and entry.get("origin") == "purchase":
            # Re-saving a pre-2.19 purchase filled in {} without expanding its lots. Each command
            # accounts for one event. If a listener logged an identical record, the first one in the log wins.
            key = _purchase_key(entry)
            matched = key if key is not None and purchases[key] > 0 else None
            record = entry
            if matched is not None and entry.get("item_quantities") == {}:
                record = entry.copy()
                del record["item_quantities"]
            event = parse_any_event(record)
            if isinstance(event, ItemAcquiredEvent):
                if matched is not None:
                    purchases[matched] -= 1
                entry["item_ids"] = list(event.item_ids)
                entry["item_quantities"] = dict(event.item_quantities)
    return payload


MIGRATIONS: Mapping[int, Callable[[dict], dict]] = MappingProxyType(
    {
        1: migrate_1_to_2,
        2: migrate_2_to_3,
        3: migrate_3_to_4,
        4: migrate_4_to_5,
        5: migrate_5_to_6,
        6: migrate_6_to_7,
    }
)
"""The steps that upgrade an old save payload, one schema version at a time.

Each key is a schema version `n`, and its value is a function that takes a payload written
at version `n` and returns a new payload in the format of version `n + 1`. A step doesn't
change the payload you pass it. Each step is a function of this module too, such as
[`migrate_5_to_6`][osrlib.persistence.migrate_5_to_6], and its entry says what the step changes.
[`load_game`][osrlib.persistence.load_game] runs the steps for you, from the version the
document was stamped with up to [`SCHEMA_VERSION`][osrlib.versioning.SCHEMA_VERSION], so a
save from an older release loads without any code from you.

Read it to see which versions a save can be upgraded from. It has a step for every schema
version from 1 up to the one before `SCHEMA_VERSION`. The mapping is read-only, so assigning
or deleting an entry raises `TypeError`.
"""


def session_state(session: GameSession, *, include_event_log: bool = True) -> dict:
    """Return the five blocks of a save payload without the document envelope.

    Use this to inspect or compare games. To store a game, call [`save_game`][osrlib.persistence.save_game]
    for the complete document, including the version stamps [`load_game`][osrlib.persistence.load_game]
    needs. A [`RefereeView`][osrlib.crawl.views.RefereeView] has a separate, flat layout.

    Editing the result leaves the [`GameSession`][osrlib.crawl.session.GameSession] unchanged.

    Args:
        session: The game to inspect, in any mode, including during a battle.
        include_event_log: Pass False to omit the event history for a smaller payload.

    Returns:
        A JSON-compatible dictionary with `party_state`, `setting_state`, `adventure_state`,
            `adventure`, and `run`. The `run` block contains `command_log`, `event_log` by default,
            and the [`opening`][osrlib.crawl.session.GameSession.opening] when available.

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
        print(state["run"]["master_seed"], state["run"]["mode"], "event_log" in state["run"])
        # 7 town False
        ```
    """
    run: dict = {
        "master_seed": session.master_seed,
        "ruleset": session.ruleset.model_dump(mode="json"),
        "mode": session.mode.value,
        "encounter": session.encounter.model_dump(mode="json") if session.encounter is not None else None,
        "battle": session.battle.model_dump(mode="json") if session.battle is not None else None,
        "rng_streams": {key: state.model_dump(mode="json") for key, state in session.streams.export_states().items()},
        "command_log": [command.model_dump(mode="json") for command in session.command_log],
    }
    if session.opening is not None:
        # As with listener state, copy the opening without turning non-finite floats into nulls.
        run["opening"] = copy.deepcopy(session.opening)
    if session._player_handle_key is not None:
        run["player_handle_key"] = session._player_handle_key.hex()
    if session.held_commands:
        # Only while an encounter is open and a trigger has held a companion's joining or leaving.
        run["held_commands"] = [command.model_dump(mode="json") for command in session.held_commands]
    if include_event_log:
        run["event_log"] = [
            copy.deepcopy(entry) if isinstance(entry, dict) else entry.model_dump(mode="json")
            for entry in session.event_log
        ]
    return {
        "party_state": session.party_state.model_dump(mode="json"),
        "setting_state": session.setting_state.model_dump(mode="json"),
        "adventure_state": _adventure_state_data(session.adventure_state),
        "adventure": session.adventure.model_dump(mode="json"),
        "run": run,
    }


def save_game(session: GameSession, *, include_event_log: bool = True) -> dict:
    """Serialize a [`GameSession`][osrlib.crawl.session.GameSession] to a complete save document.

    Call this between commands in any mode, including during a battle. Store the result with
    `json.dumps` and pass the decoded document to [`load_game`][osrlib.persistence.load_game]
    to resume play. Saving leaves the game unchanged.

    The `payload` contains the five blocks from [`session_state`][osrlib.persistence.session_state].
    Keep it on the server or with the referee. The `run` block includes the master seed, RNG
    stream positions, and any supplied player-handle key encoded as hex.

    Args:
        session: The game to save.
        include_event_log: Pass False to omit the event transcript. The save still includes
            the command log and any [`opening`][osrlib.crawl.session.GameSession.opening].
            [`replay_session`][osrlib.persistence.replay_session] works without the transcript.

    Returns:
        A JSON-compatible dictionary with `kind` set to `"save"`, `schema_version`,
            `engine_version`, and `payload`.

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
    hand-edited or damaged save. On a hex a tactical battle has no dungeon map under its grid, and its range scale is 3
    until the grid opens. The grid's own checks are those of `_grid_problems`. In such a session, the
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
    location = session.dungeon_state.location.kind
    outdoors = location == "wilderness"
    if session.battle is not None:
        if (session.battle.range_scale == 3) != (outdoors and session.battle.grid is None):
            problems.append("the battle's range_scale disagrees with the party location")
        if session.mode is SessionMode.TACTICAL and session.battle.grid is None:
            problems.append("mode is 'tactical', and the save's battle has no grid")
        if session.mode is SessionMode.BATTLE and session.battle.grid is not None:
            problems.append("mode is 'battle', and the save's battle has a grid, which only a tactical battle has")
        if session.battle.grid is not None and session.encounter is not None:
            problems.extend(_grid_problems(session, session.encounter, session.battle.grid))
    if session.mode is SessionMode.EXPLORING and location != "dungeon":
        problems.append(f"mode is {session.mode.value!r}, and the party location isn't in a dungeon")
    if session.mode is SessionMode.TACTICAL and location != "dungeon":
        if not outdoors:
            problems.append("mode is 'tactical', and the party location isn't in a dungeon or on a hex")
        elif session.ruleset.combat_mode != "tactical":
            problems.append("mode is 'tactical' on a hex, and the ruleset's combat_mode is 'abstract'")
    if session.mode in (SessionMode.ENCOUNTER, SessionMode.BATTLE) and location == "town":
        problems.append(f"mode is {session.mode.value!r}, and the party location isn't in a dungeon")
    if session.encounter is not None:
        if session.encounter.campfire and not outdoors:
            problems.append("a campfire needs a wilderness encounter")
        if outdoors and (
            session.encounter.area_ref is not None
            or session.encounter.entered_from is not None
            or session.encounter.fled_through is not None
        ):
            problems.append("a wilderness encounter cannot have a dungeon area or door")
        if outdoors and session.encounter.pursuit is not None:
            problems.append("a wilderness encounter cannot have a pursuit in rounds")
        if session.encounter.flight is not None and not outdoors:
            problems.append("a flight in days needs a wilderness encounter")
    problems.extend(_journey._session_place_problems(session))
    if session.mode is SessionMode.TRAVELING and not outdoors:
        problems.append("mode is 'traveling', and the party location isn't on the road")
    if session.mode is SessionMode.TOWN and session.dungeon_state.location.kind == "wilderness":
        problems.append("mode is 'town', and the party location is on the road")
    away = session.adventure_state
    if session.mode is SessionMode.RETURNING:
        if away.left_round is None:
            problems.append("mode is 'returning', and adventure_state has no left_round")
        if away.dungeon.location.kind == "dungeon":
            problems.append("mode is 'returning', and the party location is in a dungeon")
    elif away.left_round is not None or away.parked_effects or away.parked_player_effect_ids:
        problems.append(
            f"mode is {session.mode.value!r}, and only a party in 'returning' has a left_round or parked effects"
        )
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
        for thrower_id, index, _ in session.battle.thrown_weapons:
            if index < 0:
                problems.append("a thrown weapon has a negative wielded index")
            if thrower_id not in member_ids and thrower_id not in session.npcs:
                problems.append(f"battle thrower {thrower_id!r} is neither a party member nor an NPC")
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
            session._all_spells.get(declared.spell_id).mode(declared.spell_mode)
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


def _approach_problems(
    session: GameSession, encounter: EncounterState, battle: BattleState, grid: TacticalBattle
) -> list[str]:
    """Return a message for each way a grid on a hex disagrees with the battle about the rounds and groups before it.

    A group still on its way to the field hasn't fled, is at least 120 feet away, and has no monster on the field,
    waiting, or gone by an exit. Every monster of any other group that hasn't fled is in one of those places, because
    nothing would ever bring it into the battle. That includes the dead, who can rise again. A grid in a dungeon has
    no such group, and it opens before the battle's first round.
    """
    outdoors = session.dungeon_state.location.kind == "wilderness"
    problems = []
    if outdoors and grid.field is not None:
        problems.append("battle grid on a hex has a field built from a dungeon map")
    if grid.opened_after > battle.round:
        problems.append(f"battle grid opened_after is {grid.opened_after}, after the battle's round {battle.round}")
    elif grid.round is not None and grid.opened_after == battle.round:
        problems.append(f"battle grid opened_after is {grid.opened_after}, the round being played on the grid")
    if grid.opened_after and not outdoors:
        problems.append(f"battle grid opened_after is {grid.opened_after}, and the party location isn't on a hex")
    if grid.approaching and not outdoors:
        problems.append("battle grid has a group approaching, and the party location isn't on a hex")
    groups = {group.id: group for group in encounter.groups if not group.fled}
    placed = {*grid.positions, *grid.waiting, *(left.id for left in grid.left)}
    for group_id, feet in grid.approaching.items():
        if group_id not in groups:
            problems.append(f"battle grid has {group_id!r} approaching, which is no group still in the battle")
        elif feet < OPEN_FIELD_FEET:
            problems.append(
                f"battle grid has {group_id!r} approaching from {feet} feet, near enough to be on the field"
            )
        elif not placed.isdisjoint(groups[group_id].monster_ids):
            problems.append(
                f"battle grid has {group_id!r} approaching with a monster already on the field, waiting, or escaped"
            )
    if outdoors:
        for group_id, group in groups.items():
            for monster_id in group.monster_ids if group_id not in grid.approaching else ():
                if monster_id not in placed:
                    problems.append(f"battle grid has no place for {monster_id!r}, which is still in the battle")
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
    waiting on nobody. A waiting combatant is listed once and isn't on the field, and on a hex every monster of a
    group that hasn't fled is somewhere (see `_approach_problems`).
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
    if len(set(grid.waiting)) != len(grid.waiting) or not grid.positions.keys().isdisjoint(grid.waiting):
        problems.append("battle grid waiting names a combatant twice, or one who is on the field")
    if session.battle is not None:
        problems.extend(_approach_problems(session, encounter, session.battle, grid))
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

_STANCES = frozenset(ReactionResult)
"""The stances an open encounter can have. The session gives it one as it opens, before any command ends."""


class _Run(_Model):
    """What belongs to this playthrough alone."""

    master_seed: int
    """The seed every RNG stream of the session derives from."""
    player_handle_key: str | None = None
    """The hex encoding of the session's player-handle key, when the session has one."""
    ruleset: Ruleset
    """The ruleset the session plays under."""
    mode: SessionMode
    """The session's mode."""
    held_commands: list[Annotated[JoinParty | LeaveParty | PlaceParty, Field(discriminator="command_type")]] = []
    """Companion changes and returns to town waiting for combat to end, in order. Omitted when empty."""
    encounter: EncounterState | None
    """The open encounter, or null."""
    battle: BattleState | None
    """The open battle, or null."""
    opening: _Opening | None = None
    """The state before the first command, absent from saves written before schema 6."""
    rng_streams: dict[str, RngStreamState]
    """Each RNG stream's position, by stream name."""
    command_log: list[object]
    """The accepted commands. The load checks each entry."""
    event_log: list[object] = []
    """The events, when the save includes them. The load checks each entry."""


class _SavePayload(_Model):
    """The five blocks of a schema 7 save, each read directly into its model."""

    model_config = ConfigDict(title="save payload")

    party_state: PartyState
    """The people, clock and current trip."""
    setting_state: SettingState
    """What the towns remember."""
    adventure_state: AdventureState
    """What has changed in the adventure."""
    adventure: Adventure
    """The adventure as written."""
    run: _Run
    """The seed, streams, rules, open play and logs."""


def _parsed_blocks(payload: dict) -> dict:
    """Exclude listener data, logs, and the opening from the estimate of parse error size."""
    blocks = payload.copy()
    for key, opaque in (("adventure_state", ("listener_state",)), ("run", ("command_log", "event_log", "opening"))):
        if isinstance(block := payload.get(key), dict):
            blocks[key] = {k: v for k, v in block.items() if k not in opaque}
    return blocks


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


_OPTIONAL_STATE_FIELDS: dict[type[_Model], frozenset[str]] = {
    EncounterState: frozenset({"campfire", "flight", "party_skip_rounds"}),
    BattleState: frozenset({"range_scale"}),
    _Opening: frozenset({"campaign_id", "run_number"}),
    Campaign: frozenset({"setting", "from_party_state"}),
    CampaignAdventure: frozenset({"placement"}),
    PartyState: frozenset({"items", "spells", "player_effect_ids", "away", "journey"}),
    SettingState: frozenset({"regions"}),
    RegionState: frozenset({"items", "spells", "piles", "flags", "flag_rounds"}),
    DropPile: frozenset({"party_drops"}),
    _PartyDrop: frozenset({"coins", "valuable_ids", "brought_cp"}),
    TownState: frozenset({"items", "spells", "met_candidates"}),
    AdventureState: frozenset(
        {"items", "spells", "flag_rounds", "fired_triggers", "journal", "quests", "joined_characters"}
    ),
}
"""Saves omit empty definitions and an empty list of characters who are away, games without a map omit a journey and
regions, and standalone games omit campaign fields. Older saves can lack other fields."""


def _require_saved_fields(block: _Model, path: str) -> None:
    """Refuse missing state even when a new game would supply a default."""
    model = type(block)
    missing = model.model_fields.keys() - block.model_fields_set - _OPTIONAL_STATE_FIELDS.get(model, frozenset())
    if missing:
        raise ContentValidationError(f"save {path} is missing required fields: {', '.join(sorted(missing))}")


def _check_party_state(state: PartyState) -> int:
    """Validate a party block on its own or in a save. Return its contribution to the save's item count."""
    _require_saved_fields(state, "party_state")
    items = _check_numbers(party_state=state)
    _check_party(state.party)
    _check_away(state)
    _refuse_overlong_names(state)
    _check_counters(state.allocator.counters)
    # Each kind on its own, as the schema 6 migration gives new ids to repeated instances.
    seen: set[tuple[str, str]] = set()
    for member in state._characters():
        for prefix, thing in _instances(member):
            if (prefix, thing.instance_id) in seen:
                raise ContentValidationError(
                    "save party_state failed validation: "
                    f"more than one {prefix} has the id {_quoted(thing.instance_id)}"
                )
            seen.add((prefix, thing.instance_id))
    _check_issued_ids(
        state.allocator,
        {
            "effect": (
                effect.effect_id
                for effects in (state.ledger.effects, *(record.effects for record in state.away))
                for effect in effects
            ),
            "player-effect": (
                player_id
                for known in (state.player_effect_ids, *(record.player_effect_ids for record in state.away))
                for player_id in known.values()
            ),
        },
    )
    if state.provisions_day != state.clock.days:
        raise ContentValidationError(
            f"save party_state failed validation: provisions_day is {state.provisions_day}, "
            f"and the clock is on day {state.clock.days}"
        )
    if state.expedition is not None:
        _check_expedition(state.expedition, state.party)
    return items


def _check_away(state: PartyState) -> None:
    """Check that each character who is away has an id of their own, and that their record is about them."""
    problems: list[str] = []
    taken = {member.id for member in state.party.members}
    for index, record in enumerate(state.away):
        where = f"away {index}"
        character_id = record.character.id
        if not character_id or len(character_id) > MAX_ID_LENGTH:
            problems.append(f"{where}: the character needs an id of at most {MAX_ID_LENGTH} characters")
            continue
        if character_id in taken:
            problems.append(f"{where}: more than one character has the id {_quoted(character_id)}")
        taken.add(character_id)
        if any(effect.target_ref != character_id for effect in record.effects):
            problems.append(f"{where}: an effect is on someone else")
        terms = [found for found in (record.retainer, record.companion) if found is not None]
        if len(terms) > 1 or any(found.member_id != character_id for found in terms):
            problems.append(f"{where}: the character has two records, or a record of someone else")
        retainer = record.retainer
        if retainer is not None and (
            retainer.employer_id == character_id or retainer.controller_id not in (None, retainer.employer_id)
        ):
            problems.append(f"{where}: the retainer is their own employer, or somebody else controls them")
        if record.left_round > state.clock.rounds:
            problems.append(f"{where}: left_round is {record.left_round}, after the clock's {state.clock.rounds}")
    if lines := _template_lines(away=[record.character for record in state.away]):
        problems.extend(lines)
    if problems:
        raise ContentValidationError("save party_state.away failed validation:\n" + "\n".join(problems[:20]))


def _check_counters(counters: Mapping[str, int]) -> None:
    """Raise `ContentValidationError` if any ID counter falls outside the range 0 to `_MOST_IDS`."""
    problems = [
        f"the counter of {prefix!r} ids is out of range: it can be from 0 to {_MOST_IDS}"
        for prefix, count in counters.items()
        if not 0 <= count <= _MOST_IDS
    ]
    if problems:
        raise ContentValidationError("save allocator failed validation:\n" + "\n".join(problems))


def _check_expedition(trip: Expedition, party: Party) -> None:
    """Check the trip's snapshot and the starting value recorded for each member."""
    _require_saved_fields(trip, "party_state.expedition")
    ids = {member.id for member in party.members if member.id is not None}
    strangers = sorted(trip.treasure_baselines_cp.keys() - ids)
    if strangers:
        raise ContentValidationError(f"save treasure_baselines_cp names {strangers!r}, who are no party members")
    missing = sorted(ids - trip.treasure_baselines_cp.keys())
    if missing:
        raise ContentValidationError(f"save treasure_baselines_cp is missing party members {missing!r}")


def _check_remembered_candidates(town: TownState) -> None:
    """Check for duplicate applicant and candidate IDs and enforce the candidate limit per adventure."""
    people = town._people()
    named = [applicant.candidate_id for applicant in people if applicant.candidate_id is not None]
    if len({applicant.id for applicant in people}) != len(people) or len(set(named)) != len(named):
        raise ContentValidationError("save setting_state has a candidate for hire twice in one town")
    met = [applicant.candidate_id for applicant in town.met_candidates]
    if None in met:
        raise ContentValidationError("save setting_state has a met candidate with no candidate_id")
    if any(len(applicant.id) > MAX_ID_LENGTH for applicant in town.met_candidates):
        raise ContentValidationError("save setting_state has a met candidate with an id that's too long")
    for remembered in (named, town.departed_candidates):
        by_adventure = Counter(parts[0] if (parts := _qualified_id(name)) else None for name in remembered)
        if any(count > _CANDIDATES_LIMIT for count in by_adventure.values()):
            raise ContentValidationError(
                f"save setting_state remembers more than {_CANDIDATES_LIMIT} candidates of one adventure in a town"
            )


def _check_setting_state(state: SettingState, clock: int) -> None:
    """Check the flags on each map and the applicants of each saved town."""
    _require_saved_fields(state, "setting_state")
    for key, region in state.regions.items():
        _require_saved_fields(region, f"setting_state.regions.{key}")
        if problems := _flag_round_problems(region.flag_rounds, region.flags, clock):
            raise ContentValidationError(f"save region {key!r} failed validation:\n" + "\n".join(problems))
        _refuse_overlong_names(region)
    for key, town in state.towns.items():
        _require_saved_fields(town, f"setting_state.towns.{key}")
        _refuse_oversized_hiring(town.applicants)
        if ":" in key:
            _check_remembered_candidates(town)
        _refuse_overlong_names(town)
        if lines := _template_lines(applicants=town._people()):
            raise ContentValidationError("a template in the save is over a limit:\n" + "\n".join(lines))


_MOST_PARKED_ON_CREATURES = 1_000
"""The most effects on creatures that an adventure keeps while the party is away. Effects on one creature depend on each
other, so the time to settle them grows faster than their number. A fight that ends takes the effects on its creatures
with it, and a party leaves or wins an adventure outside a fight, so play leaves few or none. An effect on a place, such
as a light or a web, only runs out, and those have no limit."""


def _check_adventure_state(state: AdventureState) -> None:
    """Check creature ids, the templates carried by monsters and adventurers, and the number of parked effects."""
    _require_saved_fields(state, "adventure_state")
    _refuse_overlong_names(state)
    monsters, npcs = list(state.monsters.values()), list(state.npcs.values())
    if lines := _template_lines(monsters=monsters, npcs=npcs):
        raise ContentValidationError("a template in the save is over a limit:\n" + "\n".join(lines))
    for key, monster in state.monsters.items():
        if not monster.id or key != monster.id:
            raise ContentValidationError(f"a monster in the save carries no id or an id different from {key!r}")
    for key, npc in state.npcs.items():
        if not npc.id or key != npc.id:
            raise ContentValidationError(f"an NPC in the save carries no id or an id different from {key!r}")
    creatures = state.monsters.keys() | state.npcs.keys()
    if sum(effect.target_ref in creatures for effect in state.parked_effects) > _MOST_PARKED_ON_CREATURES:
        raise ContentValidationError(
            f"save parked_effects has more than {_MOST_PARKED_ON_CREATURES:,} effects on creatures"
        )


def _check_ending(state: AdventureState, adventure: Adventure, clock: int) -> None:
    """Check that the quest an adventure ends by concludes it and is complete, and that no round is after the clock's.

    The party's return to town wins by that quest, and a round of winning means that the adventure is won already.
    """
    ending = state.concluded_by
    if ending is not None:
        if not any(quest.id == ending and quest.concludes_adventure for quest in adventure.quests):
            raise ContentValidationError(
                f"save concluded_by names {ending!r}, which is no quest that concludes the adventure"
            )
        if ending not in state.quests or state.quests[ending].status != "completed":
            raise ContentValidationError(f"save concluded_by names {ending!r}, a quest that isn't completed")
    for field in ("opened_round", "left_round", "concluded_round", "won_round"):
        at = getattr(state, field)
        if at is not None and at > clock:
            raise ContentValidationError(f"save {field} is {at}, after the clock's round {clock}")


_NUMBER_LIMIT = 10**1000
"""Past this, a whole number in a save's state is refused. Python refuses to write a number of more than 4,300 digits as
text, and play adds and multiplies what a save holds, so the limit leaves the results room."""

_MOST_ITEMS = 1_000_000
"""The most items a save can hold, with each item of a stack counted. An event lists an id for each item that changes
hands, so a stack of any size would let one command use all the memory there is. A grant gives at most 1,000 items."""

_UNREAD_NUMBERS = frozenset({"master_seed", "flags", "listener_state", "command_log", "event_log", "opening"})
"""The fields of a save whose numbers play never computes with. A flag and a listener's state can hold any number."""


def _check_numbers(*, items: int = 0, **blocks: _Model) -> int:
    """Check number and stack limits, returning the cumulative item count across the blocks checked so far.

    A stack is an item in a pack, a pile, or a cache, and it counts for its `quantity`.

    It reads the validated payload, because a number can also arrive as text. The walk keeps its own stack, so it
    doesn't matter how deep the payload nests.
    """
    waiting: list[tuple[str, object]] = [
        (f"{key}.{name}", value)
        for key, block in blocks.items()
        for name, value in block.__dict__.items()
        if name not in _UNREAD_NUMBERS
    ]
    while waiting:
        path, value = waiting.pop()
        if isinstance(value, ItemInstance | MagicItemInstance | DroppedItem):
            items += value.quantity
            if items > _MOST_ITEMS:
                raise ContentValidationError(
                    f"save failed validation: its stacks hold more than {_MOST_ITEMS:,} items, counting {path}"
                )
        if isinstance(value, int):
            if not -_NUMBER_LIMIT <= value <= _NUMBER_LIMIT:
                raise ContentValidationError(f"save failed validation: {path} is a number of more than 1,000 digits")
        elif isinstance(value, _Model):
            waiting.extend((f"{path}.{name}", field) for name, field in value.__dict__.items())
        elif isinstance(value, Mapping):
            waiting.extend((f"{path}.{key}", entry) for key, entry in value.items())
        elif isinstance(value, list | tuple):
            waiting.extend((f"{path}.{index}", entry) for index, entry in enumerate(value))
    return items


def _check_issued_ids(allocator: IdAllocator, given_out: Mapping[str, Iterable[str | None]]) -> None:
    """Reject a counter behind an id the session gave out.

    The session counts up from each counter, so a counter lower than an id in use makes the session give that id again:
    a new monster group would share its id with one in the encounter, and a new monster would take the place of one that
    is still alive. Check only IDs in the allocator's format, such as `monster-0012`. Include magic items and
    valuables in hex piles because a party can pick them up in a different adventure. The game skips occupied IDs
    for members, applicants, and generated caches.
    """
    counters = allocator.counters
    problems = []
    for prefix, ids in given_out.items():
        # A longer number is past any counter, so the session never gives that id out.
        numbers = [int(own[1]) for id_ in ids if (own := re.fullmatch(rf"{prefix}-([0-9]{{4,13}})", id_ or ""))]
        highest = max(numbers, default=0)
        if highest > counters.get(prefix, 0):
            problems.append(
                f"the counter of {prefix!r} ids is {counters.get(prefix, 0)}, and the save already has"
                f" {f'{prefix}-{highest:04d}'!r}"
            )
    if problems:
        raise ContentValidationError("save allocator failed validation:\n" + "\n".join(problems))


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


def _check_adventure_references(session: GameSession) -> None:
    """Raise `ContentValidationError` if the adventure's state names something the adventure doesn't have."""
    if problems := _dungeon_state_reference_problems(session):
        raise ContentValidationError("save dungeon_state failed validation:\n" + "\n".join(problems))
    catalog = {template.id: template for template in session.effective_monsters.monsters}
    problems = sorted(
        {
            f"{instance.id}: {problem}"
            for instance in session.monsters.values()
            if (problem := _disguise_problem(instance.template, catalog)) is not None
        }
    )
    if problems:
        raise ContentValidationError("save monsters failed validation:\n" + "\n".join(problems))


def _check_party_references(session: GameSession, *, at_rest: bool = False) -> None:
    """Raise `ContentValidationError` if the adventure's state doesn't fit the party's clock, counters, and members.

    A saved campaign entry has no writes after `left_round`. When a game opens for a return, the
    adventure already includes shared flag changes made while the party was away.
    """
    party, state = session.party_state, session.adventure_state
    clock = party.clock.rounds if state.left_round is None else state.left_round
    parked = [effect.effect_id for effect in state.parked_effects]
    piles: dict[str, list[str]] = {"magic-item": [], "valuable": []}
    for prefix, instance_id in _region_instances(session.setting_state):
        piles[prefix].append(instance_id)
    _check_issued_ids(
        party.allocator,
        {
            **piles,
            "monster": state.monsters,
            "npc": state.npcs,
            "effect": parked,
            "player-effect": state.parked_player_effect_ids.values(),
        },
    )
    running = {effect.effect_id for effect in party.ledger.effects}
    if shared := sorted(running.intersection(parked)):
        raise ContentValidationError(f"save parked_effects has effects the party's ledger already has: {shared!r}")
    rounds = state.flag_rounds
    placement, setting = session.adventure.placement, session.adventure.setting
    if not at_rest and state.left_round is not None and placement is not None and setting is not None:
        region = session.setting_state.regions.get(setting.id)
        if region is not None:
            for own, key in placement.flags.items():
                if rounds.get(own) != region.flag_rounds.get(key) or state.flags.get(own) != region.flags.get(key):
                    raise ContentValidationError(f"shared flag {own!r} disagrees with the map on return")
            # The region's rounds were checked against the party's clock by _check_setting_state.
            rounds = {key: at for key, at in rounds.items() if key not in placement.flags}
    if problems := _flag_round_problems(rounds, state.flags, clock):
        raise ContentValidationError("save flag_rounds failed validation:\n" + "\n".join(problems))
    member_ids = {member.id for member in party.party.members if member.id is not None}
    # A hand-off leaves the effects on a member with the party.
    if theirs := [effect.effect_id for effect in state.parked_effects if effect.target_ref in member_ids]:
        raise ContentValidationError(f"save parked_effects has effects on members of the party: {theirs!r}")
    problems = _joined_character_problems(state.joined_characters, session.adventure, member_ids, party.allocator)
    if problems:
        raise ContentValidationError("save joined_characters failed validation:\n" + "\n".join(problems))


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


def _loaded_opening(opening: Mapping | None) -> dict | None:
    """Normalize a checked opening's containers without dropping unknown fields or replacing non-finite floats.

    The listeners' data can be anything, so it's copied as it is.
    """
    if opening is None:
        return None
    state = dict(opening["adventure_state"])
    listeners = {"listener_state": copy.deepcopy(state.pop("listener_state"))} if "listener_state" in state else {}
    loaded = to_jsonable_python({**opening, "adventure_state": state}, inf_nan_mode="constants")
    loaded["adventure_state"].update(listeners)
    return loaded


def load_game(document: Mapping[str, object]) -> GameSession:
    """Restore a [`GameSession`][osrlib.crawl.session.GameSession] from a saved game.

    Pass the complete document from [`save_game`][osrlib.persistence.save_game] after decoding
    it from JSON. Play resumes at the saved location and round with the random streams at
    their saved positions. Loading runs no commands and leaves `document` unchanged.

    Before the next command, call [`register_listener`][osrlib.crawl.session.GameSession.register_listener]
    for each listener, including the [`Interpreter`][osrlib.crawl.interpreter.Interpreter] if you
    use it. Restore your [`action_policies`][osrlib.crawl.session.GameSession.action_policies] too.
    The save includes listener state under `adventure_state.listener_state`, but you supply the code.

    For older saves, `load_game` runs [`MIGRATIONS`][osrlib.persistence.MIGRATIONS] on a copy of
    the payload. [`migrate_5_to_6`][osrlib.persistence.migrate_5_to_6] repairs duplicate item IDs
    and stale effect references and restores missing trips. [`migrate_6_to_7`][osrlib.persistence.migrate_6_to_7]
    removes the English reason from game endings and expands purchase lots in the event log.
    The loader validates each block against its model and checks references across blocks.
    Without a map, `adventure_state.key` must identify a town in `setting_state.towns`.
    On a map the loader checks the party's journey
    against the region, town, and location. Call `save_game` on the result to write the
    current format.

    Items carried by party members, NPC adventurers, and applicants in the current town
    take their display names from the game's catalog when available, as
    [`ItemInstance.template`][osrlib.core.items.ItemInstance.template] describes. This supplies
    names missing from saves written by osrlib 2.7.0.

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

    Saves from schema 6 onward record each member's
    [`treasure_baselines_cp`][osrlib.crawl.session.GameSession.treasure_baselines_cp] entry
    when the trip has a treasure snapshot. Schema 5 saves can omit entries, and saves from
    osrlib 2.34.0 and earlier omit all of them. The migration first uses each retainer's
    [`RetainerRecord.treasure_baseline_cp`][osrlib.crawl.party.RetainerRecord.treasure_baseline_cp]
    when available, then the value of each other member's coins and valuables. If either group
    exceeds the amount left in the snapshot, the migration scales that group's values down
    proportionally and rounds each down to whole copper pieces. It treats a negative snapshot
    as zero for this calculation. An explicit entry in the save overrides the inferred value.

    Some older saves don't load. Up to 2.36.0, an id in an adventure could have any length. The call refuses a
    save whose adventure has an id or a flag key longer than
    [`MAX_ID_LENGTH`][osrlib.crawl.adventure.MAX_ID_LENGTH], 200 characters, with the error that
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] raises for that adventure. A flag key that a
    command sets has no such limit.

    A save with a very large party doesn't load either, though osrlib 2.37.0 and earlier could write one. The call
    refuses a party with more than [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members, 100, the dead
    included, and a member whose id is longer than `MAX_ID_LENGTH`. It also refuses a town with more than 120 applicants
    for hire, or an applicant whose id is longer than `MAX_ID_LENGTH`. Play can't write either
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
        The restored `GameSession`, with no listeners or action policies registered.

    Raises:
        ContentValidationError: If the document isn't a save, if the envelope or the payload
            is malformed, if its schema version is below 1, if its adventure, or the template of a
            monster or an item in it, has something longer than the limits above, or if a logged command is
            of a type this osrlib doesn't define. It's raised for a party with more than
            [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members and
            for a member or an applicant whose id is longer than `MAX_ID_LENGTH`.
            Each town must have at most 120 applicants. Each key in `adventure_state.monsters`
            and `adventure_state.npcs` must match the creature's ID. A game without a map needs a town
            for `adventure_state.key`. On a map, both the home town and the current town need records.
            A game in `traveling` requires a `wilderness` location. The loader also rejects references to things the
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
            `party_state.provisions_day` isn't the clock's day, since the session settles food and water
            for each day the clock enters and the next command would settle every day between them. A
            number that `int()` can't read, such as an infinity, is refused too.

            A missing or null `run.opening` is valid. A malformed opening raises this error.
            For a game from [`Campaign.open`][osrlib.crawl.campaign.Campaign.open], the opening includes
            both `campaign_id` and `run_number`. If one has a value, the other must have one too.
            For example, its `party_state` must be a dictionary. Only
            [`replay_session`][osrlib.persistence.replay_session] validates the starting state
            inside that dictionary.

            The call also raises it for a save that no session could have written and that would make a view or a
            later command raise or run without end:

            - An open encounter in a mode other than `encounter`, `battle`, and `tactical`, or an open battle in a
              mode other than `battle` and `tactical`.
            - An encounter whose `stance` isn't a [`ReactionResult`][osrlib.core.tables.ReactionResult], two encounter
              groups with the same id, a group with a party member's id, or a monster or NPC adventurer listed twice
              in the encounter's groups.
            - A `columns` of the party above 100, the most members a party can have.
            - Two magic items or two valuables in the party's inventories with the same instance ID.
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
            the same way. Model validation errors include the field path, for example
            `adventure_state.heard_areas` for an invalid list of area references. An error during
            migration can occur before model validation and omit the path. The state blocks require
            every field except `player_effect_ids`, `flag_rounds`, `fired_triggers`, `journal`, `quests`,
            and `joined_characters`, which older saves can lack. An open trip's `treasure_baselines_cp` must have
            exactly one entry per party member. `concluded_by` must name a completed quest that concludes the
            adventure, `opened_round`, `left_round`, `concluded_round`, and `won_round` can't be after the clock's
            round, and a held `PlaceParty` must set `ends_expedition`. A save has a `left_round` exactly when its
            mode is `returning`, and only then can it have parked effects.
        osrlib.errors.SaveVersionError: If the schema version exceeds
            [`SCHEMA_VERSION`][osrlib.versioning.SCHEMA_VERSION]. Upgrade osrlib before retrying.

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
    try:
        payload = check_document(document, "save")
        payload = _migrate(payload, int(cast(int, document["schema_version"])))
        # Limit the cost of reporting invalid keys before parsing the blocks. The log parsers check entries later.
        if problem := _costly_keys_problem(_parsed_blocks(payload)):
            raise ContentValidationError(f"save payload failed validation: {problem}")
        saved = _SavePayload.model_validate(payload)
        party, setting, state, run = saved.party_state, saved.setting_state, saved.adventure_state, saved.run
        if run.opening is not None:
            _require_saved_fields(run.opening, "run.opening")
        player_handle_key = bytes.fromhex(run.player_handle_key) if run.player_handle_key is not None else None
        adventure = saved.adventure
        # Everything below, the views, and play copy the adventure's ids into keys and references, and repeat its names,
        # texts, and templates.
        _refuse_over_limits(adventure)
        _validate_canonical_references(adventure, placed=_bundled_place(adventure))
        items = _check_party_state(party)
        _check_numbers(items=items, setting_state=setting, adventure_state=state, run=run)
        _check_setting_state(setting, party.clock.rounds)
        _check_adventure_state(state)
        _check_ending(state, adventure, party.clock.rounds)
        if adventure.setting is None and state.key not in setting.towns:
            raise ContentValidationError(f"save setting_state has no town for adventure_state.key {state.key!r}")
        session = GameSession(
            party=party.party,
            adventure=adventure,
            ruleset=run.ruleset,
            streams=RngStreams(master_seed=run.master_seed),
            master_seed=run.master_seed,
            player_handle_key=player_handle_key,
            _saved_states=(party, setting, state),
        )
        session._check_packs_against_piles()
        session.mode = run.mode
        session.opening = _loaded_opening(payload["run"].get("opening"))
        if run.encounter is not None:
            _check_issued_ids(party.allocator, {"group": (group.id for group in run.encounter.groups)})
        _check_adventure_references(session)
        _check_party_references(session)
        if run.held_commands and run.mode not in _companions._HOLDING_MODES:
            raise ContentValidationError(
                f"save held_commands holds {len(run.held_commands)} command(s) in the mode"
                f" {run.mode.value!r}, and only an open encounter holds any"
            )
        if any(isinstance(held, PlaceParty) and not held.ends_expedition for held in run.held_commands):
            raise ContentValidationError("save held_commands holds a place_party that doesn't set ends_expedition")
        session.held_commands = list(run.held_commands)
        _peril._sync_treasure_baselines(session)
        session.encounter = run.encounter
        if session.encounter is not None:
            # A chase saved before groups kept their distances in step with it resumes from the gap.
            _restore_chase_distances(session.encounter)
        session.battle = run.battle
        if session.encounter is not None and session.battle is not None:
            # A save from before `EncounterState.fought` existed says nothing of the fight its open battle shows.
            session.encounter.fought = True
        _restore_morale_checks_held(session)
        problems = _open_state_problems(session)
        if problems:
            raise ContentValidationError("save mode failed validation:\n" + "\n".join(problems))
        session.streams.restore_states(run.rng_streams)
        session.command_log = []
        for entry in run.command_log:
            if not isinstance(entry, Mapping):
                raise ContentValidationError(f"save command log has an entry that isn't a mapping: {entry!r}")
            command = parse_command(entry)
            if command is None:
                raise ContentValidationError(f"save command log carries unknown command type {entry!r}")
            session.command_log.append(command)
        session.event_log = []
        for entry in run.event_log:
            if not isinstance(entry, Mapping):
                raise ContentValidationError(f"save event log has an entry that isn't a mapping: {entry!r}")
            event = parse_any_event(entry)
            session.event_log.append(event if event is not None else dict(entry))
        if "player_effect_ids" not in party.model_fields_set:
            _map_live_effects_to_themselves(session)
        session._identify_packed_bags()
        _mark_lights_without_lanterns(session)
    except _BAD_SAVE as error:
        raise ContentValidationError(f"save payload failed validation: {_parse_problems(error)}") from error
    return session


MAX_PARTY_STATE_ITEMS = 5_000
"""Maximum number of inventory entries and valuables [`load_party_state`][osrlib.persistence.load_party_state] accepts.

Count characters in [`PartyState.away`][osrlib.crawl.states.PartyState.away] too. Each stack counts once.
A party in a running game has no such limit, and neither does one you pass
straight from [`GameSession.hand_off`][osrlib.crawl.session.GameSession.hand_off] to
[`GameSession.new`][osrlib.crawl.session.GameSession.new]."""


def save_party_state(state: PartyState) -> dict:
    """Save the party between adventures as a JSON-compatible document.

    Read it back with [`load_party_state`][osrlib.persistence.load_party_state]. Only the loader enforces
    [`MAX_PARTY_STATE_ITEMS`][osrlib.persistence.MAX_PARTY_STATE_ITEMS]. The document includes the party's
    belongings, clock, ID counters, effects, characters who stayed in town, and definitions from other
    adventures. It omits the seed,
    random streams, and player-handle key but can reveal secrets such as an unidentified ring's powers.

    To store only the characters, call [`party_to_document`][osrlib.core.character.party_to_document].
    To resume the same adventure, use [`save_game`][osrlib.persistence.save_game].

    Args:
        state: The `party_state` from [`GameSession.hand_off`][osrlib.crawl.session.GameSession.hand_off].

    Returns:
        A JSON-compatible dictionary with `kind` set to `"party_state"`, `schema_version`, `engine_version`, and
            `payload`.

    Examples:
        ```python
        import json

        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import AdvanceTime, LeaveAdventure
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession
        from osrlib.persistence import load_party_state, save_party_state

        rules = Ruleset()
        roll = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        pc = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=roll)
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        first = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        second = first.model_copy(update={"name": "A Second Delve"})

        session = GameSession.new(Party(members=[pc.character]), first, seed=7, ruleset=rules)
        session.execute(AdvanceTime(n=3, unit="day"))
        session.execute(LeaveAdventure())
        stored = json.dumps(save_party_state(session.hand_off().party_state))

        party = load_party_state(json.loads(stored))
        session = GameSession.new(party, second, seed=8, ruleset=rules)
        print(session.clock.days, session.party.members[0].name)
        # 3 Hild
        ```
    """
    return stamp_document("party_state", state.model_dump(mode="json"))


def load_party_state(document: Mapping[str, object]) -> PartyState:
    """Read a party back from a document that [`save_party_state`][osrlib.persistence.save_party_state] wrote.

    Pass the result to [`GameSession.new`][osrlib.crawl.session.GameSession.new] to start an adventure with the party.
    Use [`GameSession.check_new`][osrlib.crawl.session.GameSession.check_new] to check eligibility first.
    A party that fell or has an open trip can load but can't start another adventure.

    Args:
        document: The complete document from `save_party_state`.

    Returns:
        A [`PartyState`][osrlib.crawl.states.PartyState] with the saved clock, effects, and member records.

    Raises:
        ContentValidationError: The envelope is invalid, the document is nested too deeply, or the party has
            more than [`MAX_PARTY_STATE_ITEMS`][osrlib.persistence.MAX_PARTY_STATE_ITEMS] items and valuables (5,000).
            The party must also pass the same checks as a save's `party_state` in
            [`load_game`][osrlib.persistence.load_game]. Both loaders refuse two magic items or two valuables
            with the same instance ID.
        osrlib.errors.SaveVersionError: If the schema version exceeds
            [`SCHEMA_VERSION`][osrlib.versioning.SCHEMA_VERSION]. Upgrade osrlib before retrying.

    Examples:
        ```python
        from osrlib.errors import ContentValidationError
        from osrlib.persistence import load_party_state

        try:
            load_party_state({"kind": "save", "schema_version": 7, "payload": {}})
        except ContentValidationError as error:
            print(error)
        # expected a 'party_state' document, got kind 'save'
        ```
    """
    try:
        payload = check_document(document, "party_state")
        if problem := _costly_keys_problem(payload):
            raise ContentValidationError(f"party_state document failed validation: {problem}")
        state = PartyState.model_validate(payload)
        packs = [character.inventory for character in state._characters()]
        items = sum(len(pack.all_instances()) + len(pack.valuables) for pack in packs)
        if items > MAX_PARTY_STATE_ITEMS:
            raise ContentValidationError(
                f"the party has {items:,} separate items and valuables, and a party_state document can have at most "
                f"{MAX_PARTY_STATE_ITEMS:,}"
            )
        _check_party_state(state)
    except _BAD_SAVE as error:
        raise ContentValidationError(f"party_state document failed validation: {_parse_problems(error)}") from error
    return state


def save_setting(setting: Setting) -> dict:
    """Save a setting as a JSON-compatible document.

    Store the whole dictionary as JSON and read it back with [`load_setting`][osrlib.persistence.load_setting].
    You can save a draft with unresolved references. Call [`validate_setting`][osrlib.crawl.adventure.validate_setting]
    before publishing. The document includes referee notes and uncharted hexes, so give players a separate map.

    Args:
        setting: The [`Setting`][osrlib.crawl.adventure.Setting] to serialize independently of any adventure.

    Returns:
        A JSON-compatible dictionary with `kind` set to `"setting"`, `schema_version`, `engine_version`, and `payload`.

    Examples:
        ```python
        import json

        from osrlib.crawl.adventure import Setting, SettingTown, TownSpec, validate_setting
        from osrlib.crawl.region import RegionSpec
        from osrlib.persistence import load_setting, save_setting

        vale = Setting(
            id="ashvale",
            name="The Ashvale",
            region=RegionSpec(rows=("FP", "FP"), legend={"F": "forest", "P": "clear"}),
            towns=(SettingTown(id="alder", at="0201", town=TownSpec(name="Alder")),),
        )
        stored = json.dumps(save_setting(vale))

        setting = load_setting(json.loads(stored))
        validate_setting(setting)
        print(setting == vale)
        # True
        ```
    """
    return stamp_document("setting", setting.model_dump(mode="json"))


def load_setting(document: Mapping[str, object]) -> Setting:
    """Load a setting or draft from a decoded JSON document.

    The loader checks the envelope, field formats, and length limits. A draft can still contain a town off the map
    or a reference to a missing monster. Call [`validate_setting`][osrlib.crawl.adventure.validate_setting] to check
    these before placing an adventure.

    Args:
        document: The complete dictionary from [`save_setting`][osrlib.persistence.save_setting], including
            `kind="setting"`, the version stamps, and `payload`.

    Returns:
        A frozen [`Setting`][osrlib.crawl.adventure.Setting] with the authored map, towns, and monsters.

    Raises:
        ContentValidationError: If the kind or envelope is invalid, nesting exceeds 128 levels, a field has an
            invalid format, or a string or template exceeds its length limit.
        osrlib.errors.SaveVersionError: If the schema version exceeds
            [`SCHEMA_VERSION`][osrlib.versioning.SCHEMA_VERSION]. Upgrade osrlib before retrying.

    Examples:
        ```python
        import json

        from osrlib.crawl.adventure import validate_setting
        from osrlib.persistence import load_setting

        draft = '''{
            "kind": "setting",
            "schema_version": 7,
            "engine_version": "4.0.0",
            "payload": {
                "id": "vale",
                "name": "The Vale",
                "region": {"rows": ["FP"], "legend": {"F": "forest", "P": "clear"}},
                "towns": [{"id": "ford", "at": "0201", "town": {"name": "Ash Ford"}}]
            }
        }'''
        setting = load_setting(json.loads(draft))
        validate_setting(setting)
        print(setting.town("ford").at, setting.region.terrain("0101").value)
        # 0201 forest
        ```
    """
    try:
        setting = Setting.model_validate(check_document(document, "setting"))
        _refuse_over_limits(setting, "setting")
    except _BAD_SAVE as error:
        raise ContentValidationError(f"setting document failed validation: {_parse_problems(error)}") from error
    return setting


def _session_from_opening(saved: GameSession) -> GameSession:
    """Rebuild and validate the starting session without running the command log."""
    opening = _Opening.model_validate(saved.opening)
    if (opening.seed, Ruleset.model_validate(opening.ruleset), opening.key) != (
        saved.master_seed,
        saved.ruleset,
        saved.adventure_state.key,
    ):
        raise ContentValidationError("the save's opening has a seed, ruleset, or key that isn't the save's")
    # A newer engine adds fields to a saved adventure, so only the same one can compare the digest.
    if opening.engine_version == engine_version() and opening.adventure_digest != _adventure_digest(saved.adventure):
        raise ContentValidationError("the save's opening was taken with a different adventure")

    # Load the starting state as a save so it passes the same checks as the current state. A game that began with a
    # return began with the round the party had left in.
    started = AdventureState.model_validate(opening.adventure_state)
    if started.left_round is not None:
        mode = SessionMode.RETURNING
    elif started.dungeon.location.kind == "wilderness":
        mode = SessionMode.TRAVELING
    else:
        mode = SessionMode.TOWN
    run = {
        "master_seed": opening.seed,
        "ruleset": opening.ruleset,
        "mode": mode.value,
        "encounter": None,
        "battle": None,
        "opening": saved.opening,
        "rng_streams": {},
        "command_log": [],
    }
    if saved._player_handle_key is not None:
        run["player_handle_key"] = saved._player_handle_key.hex()
    start = {
        "party_state": opening.party_state,
        "setting_state": opening.setting_state,
        "adventure_state": opening.adventure_state,
        "adventure": saved.adventure.model_dump(mode="json"),
        "run": run,
    }
    session = load_game(stamp_document("save", start))
    if opening.key != session.adventure_state.key:
        raise ContentValidationError("the save's opening has a key that isn't its adventure_state's")
    return session


def replay_session(document: Mapping[str, object]) -> GameSession:
    """Replay a game from its save by running every accepted command in order.

    Use this to reproduce a bug or check a game's outcome. To resume play where you stopped,
    call [`load_game`][osrlib.persistence.load_game].

    Replay starts from the [`opening`][osrlib.crawl.session.GameSession.opening] that
    [`GameSession.new`][osrlib.crawl.session.GameSession.new] recorded before the first command.
    The save includes the starting formation, retainer and companion records, and any player-handle
    key you supplied. For a save from before 3.0 or a separate command log, use
    [`replay_game`][osrlib.persistence.replay_game] with the original starting party document.

    Replay uses the installed rules and built-in monster policies. Results can differ if you changed
    osrlib versions, registered custom [`action_policies`][osrlib.crawl.session.GameSession.action_policies],
    or edited the game directly. Replay executes commands that listeners issued, but doesn't run the
    listeners, restore their private state, or include events they returned directly.

    Args:
        document: The complete document from [`save_game`][osrlib.persistence.save_game],
            with or without the event log.

    Returns:
        A new [`GameSession`][osrlib.crawl.session.GameSession] after the last logged command.
            Compare it with the loaded game using [`session_state`][osrlib.persistence.session_state]
            if you need to check the result.

    Raises:
        ContentValidationError: If the save or its starting state fails validation, the opening is
            missing, its seed, ruleset, or adventure key differs from the save's, or the game rejects
            a logged command. Replay also checks the adventure digest and rejects a mismatch, but only
            when the installed osrlib version matches the one that recorded the opening.
        osrlib.errors.SaveVersionError: If the save uses a newer schema than this version can read.

    Examples:
        ```python
        import json

        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import EnterDungeon
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession
        from osrlib.persistence import replay_session, save_game, session_state

        rules = Ruleset()
        roll = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        pc = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=roll)

        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        town = TownSpec(name="Startingdale", travel_turns={"crypt": 1})
        adventure = Adventure(name="A First Delve", town=town, dungeons=(crypt,))

        session = GameSession.new(Party(members=[pc.character]), adventure, seed=7, ruleset=rules)
        session.execute(EnterDungeon(dungeon_id="crypt"))

        replayed = replay_session(json.loads(json.dumps(save_game(session))))
        print(session_state(replayed) == session_state(session))
        # True
        ```
    """
    saved = load_game(document)
    if saved.opening is None:
        raise ContentValidationError(
            "the save has no opening, so replay_session can't rebuild it: replay its command log with replay_game"
        )
    try:
        session = _session_from_opening(saved)
    except _BAD_SAVE as error:
        raise ContentValidationError(f"the save's opening failed validation: {_parse_problems(error)}") from error
    _execute_log(session, saved.command_log)
    return session


def _execute_log(session: GameSession, commands: Iterable[Command | Mapping[str, object]]) -> None:
    """Run the recorded commands in order and stop at the first rejection."""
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
    """Replay a command log from the original seed and starting party document.

    Use this for a log you stored separately or a save from before 3.0. If the save has an
    [`opening`][osrlib.crawl.session.GameSession.opening], pass the document to
    [`replay_session`][osrlib.persistence.replay_session] to replay it with the starting formation
    and all starting records.

    Before calling [`GameSession.new`][osrlib.crawl.session.GameSession.new], use
    [`party_to_document`][osrlib.core.character.party_to_document] to record the starting characters.
    Copy any retainer and companion records at the same time. Play can change those records,
    and the party document contains only characters.

    For an older save, call [`load_game`][osrlib.persistence.load_game] first. Read `master_seed`,
    `adventure`, `ruleset`, and `command_log` from the resulting
    [`GameSession`][osrlib.crawl.session.GameSession]. You still need the starting party document
    and any starting records you stored separately.

    Replay runs the commands in order using the installed rules and built-in monster policies.
    It can't reproduce direct edits. It repeats commands that listeners issued, including those from
    [`Interpreter`][osrlib.crawl.interpreter.Interpreter], without running the listeners again.
    Use [`SetFlag`][osrlib.crawl.commands.SetFlag] to record facts that replay needs to reproduce.
    To resume play with saved listener state and any saved events, use `load_game`.

    Args:
        seed: The original master seed.
        party_document: The characters you recorded before play with `party_to_document`.
        adventure: The adventure the game was played in.
        ruleset: The ruleset the game was played under. A different one can change outcomes,
            and this call doesn't detect that.
        commands: The accepted commands, in order, either as
            [`Command`][osrlib.crawl.commands.Command] objects or as the dicts a save contains
            under `run.command_log`.
        player_handle_key: The original server-side key if you supplied one and the log includes
            feature handles. Omit it to derive the key from `seed`.
        recorded_engine_version: The osrlib version that recorded the log. Pass it to require
            the same version for replay. Omit it to skip this check.
        retainers: The retainer records the starting party was built with, as
            [`Party.retainers`][osrlib.crawl.party.Party.retainers] had them before play. Leave it out for a
            party that started with none.
        companions: The companion records the starting party was built with, as
            [`Party.companions`][osrlib.crawl.party.Party.companions] had them before play. Leave it out for a
            party that started with none.

    Returns:
        A new `GameSession` after the last logged command, with no listeners registered.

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
            a logged command. A rejection means the replay diverged. Check that you passed the
            starting party, the same ruleset and seed, and the original player-handle key
            when the log contains handles. The checks of the party refuse one with more than
            [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members, 100, a member who arrives with an id
            longer than [`MAX_ID_LENGTH`][osrlib.crawl.adventure.MAX_ID_LENGTH], 200 characters, and two members who
            arrive with the same id.
        osrlib.errors.SaveVersionError: If `party_document` uses a newer schema than this version can read.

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
        from osrlib.persistence import replay_game, session_state
        from osrlib.versioning import engine_version

        rules = Ruleset()
        roll = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        pc = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=roll)
        # Record the characters before GameSession.new assigns member IDs.
        starting_party = party_to_document([pc.character])

        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        town = TownSpec(name="Startingdale", travel_turns={"crypt": 1})
        adventure = Adventure(name="A First Delve", town=town, dungeons=(crypt,))

        session = GameSession.new(Party(members=[pc.character]), adventure, seed=7, ruleset=rules)
        session.execute(EnterDungeon(dungeon_id="crypt"))
        # Store the log separately from the game.
        log = json.dumps([command.model_dump(mode="json") for command in session.command_log])
        version = engine_version()

        replayed = replay_game(7, starting_party, adventure, rules, json.loads(log), recorded_engine_version=version)
        print(session_state(replayed) == session_state(session))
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
    _execute_log(session, commands)
    return session


MAX_CAMPAIGN_ADVENTURES = 100
"""Maximum number of adventure entries in one campaign (100).

[`Campaign.add_adventure`][osrlib.crawl.campaign.Campaign.add_adventure] and
[`load_campaign`][osrlib.persistence.load_campaign] count each key separately, even when several keys
refer to the same adventure.
"""

MAX_CAMPAIGN_RUNS = 10_000
"""Maximum number of runs in one campaign (10,000), including open and abandoned runs.

[`Campaign.check_open`][osrlib.crawl.campaign.Campaign.check_open] returns `campaign.run.limit` at this
count. [`load_campaign`][osrlib.persistence.load_campaign] accepts a full history but refuses a longer one.
"""


def save_campaign(campaign: Campaign) -> dict:
    """Return a snapshot of a campaign, including all its adventures and run history.

    Store the dictionary after adding or placing adventures, changing rules, or opening, closing,
    or abandoning a run. The payload includes the campaign setting once and each placement alongside
    its adventure, even if the adventure originally bundled them.
    Pass it to [`load_campaign`][osrlib.persistence.load_campaign] to restore the campaign.
    Keep it with the referee or on the server because it includes hidden content.

    While a run is open, the campaign records its number and opening digest. The party, towns, chart,
    shared flags, and adventure progress still reflect the start of the campaign or the last hand-off.
    A hand-off on the road can include an open trip.
    Use [`save_game`][osrlib.persistence.save_game] separately for the current game and its logs.
    If you store either document as JSON, supply JSON-compatible listener data.

    Args:
        campaign: The [`Campaign`][osrlib.crawl.campaign.Campaign] to copy.

    Returns:
        A dictionary with `kind` set to `"campaign"`, `schema_version`, `engine_version`, and `payload`.
        Your application writes it to storage.

    Examples:
        ```python
        import json

        from osrlib.core.character import CHARACTER_CREATION_STREAM
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import TownSpec
        from osrlib.crawl.campaign import Campaign
        from osrlib.crawl.generation import generate_adventure
        from osrlib.crawl.party import Party
        from osrlib.crawl.party_generation import generate_party
        from osrlib.persistence import save_campaign, save_game

        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        rolled = generate_party(count=4, ruleset=Ruleset(), stream=stream)
        party = Party(members=list(rolled.characters))
        campaign = Campaign.start("The Salt Road", party, id="road-31")
        mines = generate_adventure(name="Salt Mines", town=TownSpec(name="Clayford"), seed=11).adventure
        campaign.add_adventure(mines, key="mines")
        game = campaign.open("mines", seed=17)
        campaign_json = json.dumps(save_campaign(campaign))
        game_json = json.dumps(save_game(game))
        print(json.loads(campaign_json)["kind"], json.loads(game_json)["kind"])
        # campaign save
        ```
    """
    # Each adventure plays with the campaign's map. Store it once, even for a bundled adventure.
    omit = {"state": {"listener_state"}, "adventure": {"setting", "placement"}}
    payload = campaign.model_dump(mode="json", exclude={"adventures": {"__all__": omit}})
    for entry, saved in zip(campaign.adventures, payload["adventures"], strict=True):
        if entry.state is not None:
            # As in a game save, listener data may contain non-finite numbers. The envelope copies it.
            saved["state"]["listener_state"] = entry.state.listener_state
    return stamp_document("campaign", payload)


def _check_campaign_size(payload: Mapping) -> None:
    """Bound the work of copying and parsing input, including lists of malformed entries."""
    for name, limit in (("adventures", MAX_CAMPAIGN_ADVENTURES), ("runs", MAX_CAMPAIGN_RUNS)):
        entries = payload.get(name)
        if isinstance(entries, list | tuple) and len(entries) > limit:
            raise ContentValidationError(f"a campaign document can have at most {limit:,} {name}")


def _parsed_campaign(payload: dict) -> dict:
    """Exclude opaque listener data from the estimate of parse error size, as for a save."""
    entries = payload.get("adventures")
    if not isinstance(entries, list | tuple):
        return payload
    parsed = []
    for entry in entries:
        if isinstance(entry, dict) and isinstance(state := entry.get("state"), dict):
            entry = {**entry, "state": {key: value for key, value in state.items() if key != "listener_state"}}
        parsed.append(entry)
    return {**payload, "adventures": parsed}


def _restore_campaign_map(payload: dict) -> None:
    """Reassemble placed adventures on the private copy returned by `check_document`.

    An adventure without dungeons needs its setting even for model validation. Parse the map once.
    """
    setting = payload.get("setting")
    if setting is not None:
        setting = Setting.model_validate(setting)
        validate_setting(setting)
        payload["setting"] = setting
    entries = payload.get("adventures")
    if not isinstance(entries, list | tuple):
        return
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(adventure := entry.get("adventure"), dict):
            continue
        if adventure.get("setting") is not None or adventure.get("placement") is not None:
            raise ContentValidationError("a campaign stores the setting and placement outside the adventure")
        if entry.get("placement") is not None:
            if setting is None:
                raise ContentValidationError("a placement needs a campaign setting")
            placement = AdventurePlacement.model_validate(entry["placement"])
            entry["placement"] = placement
            entry["adventure"] = {**adventure, "setting": setting, "placement": placement}


def _check_campaign_states(campaign: Campaign) -> None:
    """Check each state at rest against its adventure and the common ID counters."""
    party, setting = campaign.party_state, campaign.setting_state
    items = _check_party_state(party)
    items = _check_numbers(items=items, setting_state=setting, ruleset=campaign.ruleset)
    _check_setting_state(setting, party.clock.rounds)
    members = {member.id for member in party.party.members}
    if any(effect.target_ref not in members for effect in party.ledger.effects):
        raise ContentValidationError("campaign party ledger has effects on nonmembers")
    # Attaching states links doors and refreshes item names. Keep those changes out of the document.
    # Copy the party just once, regardless of how many adventures it has played.
    people = party.model_copy(deep=True)
    regional = setting.model_copy(deep=True)
    for entry in campaign.adventures:
        _refuse_over_limits(entry.adventure, checked_setting=campaign.setting)
        placed = _bundled_place(entry.adventure, checked_setting=campaign.setting)
        state = entry.state
        saved_states = None
        if state is not None:
            _check_numbers(items=items, adventure_state=state)
            _check_adventure_state(state)
            progress = state.model_copy(deep=True)
            if people.journey is not None:
                # History checks each departure. A return starts where the party is now, even after a win
                # underground. Check the recorded chart before emerging from a tunnel can correct it.
                assert placed is not None
                if people.journey.entered is not None and (
                    problems := _journey._map_state_problems(people, regional, placed)
                ):
                    raise ContentValidationError("\n".join(problems))
                _journey._open_place(people, regional, progress, placed)
            saved_states = (people, regional, progress)
        # The constructor checks play references such as entrances, including in unplayed adventures.
        game = GameSession(
            party=people.party,
            adventure=entry.adventure,
            ruleset=campaign.ruleset,
            master_seed=0,
            streams=RngStreams(master_seed=0),
            _saved_states=saved_states,
            _campaign_place=placed,
        )
        if state is None:
            continue
        assert state.left_round is not None  # Checked against the history.
        _check_ending(state, entry.adventure, state.left_round)
        # A state at rest is what a return starts with.
        game.mode = SessionMode.RETURNING
        game._check_packs_against_piles()
        _check_adventure_references(game)
        _check_party_references(game, at_rest=True)
        if problems := _open_state_problems(game):
            raise ContentValidationError("campaign adventure failed validation:\n" + "\n".join(problems))


def load_campaign(document: Mapping[str, object]) -> Campaign:
    """Validate a campaign document and restore the party, towns, adventures, and run history.

    If [`Campaign.open_run`][osrlib.crawl.campaign.Campaign.open_run] is set, use
    [`load_game`][osrlib.persistence.load_game] on the separate game save for that campaign ID and run number.
    If you lost that save, [`Campaign.abandon`][osrlib.crawl.campaign.Campaign.abandon] discards the run's
    progress. Between runs, call [`Campaign.open`][osrlib.crawl.campaign.Campaign.open] to play.

    Loading restores each placed adventure with the campaign's setting and its placement. It checks
    the run history against the clock, towns, and adventure states. On a map, it also checks the
    party's journey, open trip, known sites, and shared flag rounds. It checks references
    needed for play even in adventures the party hasn't visited. Opening an adventure also runs full
    authoring validation, so a new authoring rule can prevent one adventure from starting while the rest
    of the campaign remains available.

    Args:
        document: The entire dictionary from [`save_campaign`][osrlib.persistence.save_campaign],
            decoded first if you stored it as JSON.

    Returns:
        An independent [`Campaign`][osrlib.crawl.campaign.Campaign], including any open run record.

    Raises:
        ContentValidationError: The document has the wrong kind, is malformed or inconsistent, exceeds
            [`MAX_CAMPAIGN_ADVENTURES`][osrlib.persistence.MAX_CAMPAIGN_ADVENTURES] (100) or
            [`MAX_CAMPAIGN_RUNS`][osrlib.persistence.MAX_CAMPAIGN_RUNS] (10,000), or violates a save limit
            on names, numbers, templates, or stack quantities. Check the message for the failing field or limit.
        osrlib.errors.SaveVersionError: The schema is newer than this engine supports. Upgrade osrlib to read it.

    Examples:
        ```python
        import json

        from osrlib.core.character import CHARACTER_CREATION_STREAM
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import TownSpec
        from osrlib.crawl.campaign import Campaign
        from osrlib.crawl.generation import generate_adventure
        from osrlib.crawl.party import Party
        from osrlib.crawl.party_generation import generate_party
        from osrlib.persistence import load_campaign, load_game, save_campaign, save_game

        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        rolled = generate_party(count=4, ruleset=Ruleset(), stream=stream)
        party = Party(members=list(rolled.characters))
        campaign = Campaign.start("The Salt Road", party, id="road-31")
        mines = generate_adventure(name="Salt Mines", town=TownSpec(name="Clayford"), seed=11).adventure
        campaign.add_adventure(mines, key="mines")
        game = campaign.open("mines", seed=17)
        campaign_json = json.dumps(save_campaign(campaign))
        game_json = json.dumps(save_game(game))

        restored = load_campaign(json.loads(campaign_json))
        resumed = load_game(json.loads(game_json))
        print(restored.id, restored.open_run.number, resumed.mode.value)
        # road-31 1 town
        ```
    """
    try:
        if isinstance(document, Mapping) and isinstance(raw := document.get("payload"), Mapping):
            _check_campaign_size(raw)
        payload = check_document(document, "campaign")
        if problem := _costly_keys_problem(_parsed_campaign(payload)):
            raise ContentValidationError(f"campaign document failed validation: {problem}")
        _restore_campaign_map(payload)
        campaign = Campaign.model_validate(payload)
        campaign._check_history()
        _check_campaign_states(campaign)
    except _BAD_SAVE as error:
        raise ContentValidationError(f"campaign document failed validation: {_parse_problems(error)}") from error
    return campaign

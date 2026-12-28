"""The exceptions osrlib raises, and the failures they stand for.

Three kinds of thing can go wrong when you call this library, and each needs a different
response. Something a player tried that the rules forbid, like walking into a wall or choosing
a class their scores don't qualify for, isn't an exception at all. The call returns a
refusal, a [`Rejection`][osrlib.core.validation.Rejection], with a code and the facts behind
it, so you can tell the player why. A mistake in your own code, like an ability score outside
3 to 18 or a seed out of range, raises the standard `ValueError` or `TypeError`, because it's
a bug to fix, not a state to handle. Everything else raises an exception from this module.

These exceptions are for failures that come from outside the running game: a save file
someone truncated or hand-edited, a document written by a newer version of the library than
the one reading it, a dice expression that doesn't parse, a command log replayed under
different rules. [`OsrlibError`][osrlib.errors.OsrlibError] is the base class, so one
`except OsrlibError` catches all of them. Catch the subclasses to handle each case
differently.

Each subclass stands for one failure, with the response it needs:

- [`ContentValidationError`][osrlib.errors.ContentValidationError]: a document, dice
  expression, or adventure is malformed, or the session rejects a command during a replay. For malformed input,
  show the message and stop, because the same input fails the same way. For a refused replay,
  check the opening and engine version. If you supplied the starting party, adventure, ruleset,
  and seed separately, check them against the original game.
- [`StartRefused`][osrlib.errors.StartRefused]: a game or campaign couldn't start.
  Use the codes in `rejections` to decide what to offer the player.
- [`SaveVersionError`][osrlib.errors.SaveVersionError]: the document uses a newer schema than
  this library supports. Tell the player to upgrade.
- [`ReplayVersionError`][osrlib.errors.ReplayVersionError]: the version you passed to
  [`replay_game`][osrlib.persistence.replay_game] differs from the installed version.
  Use the recorded version for replay or load the save to resume play.

How you report a failure is up to you: an HTTP status code, a process exit code, a dialog.
A later version can add an exception type but won't remove or repurpose one, so an
`except OsrlibError` you write today keeps catching every osrlib exception.

Examples:
    ```python
    from osrlib.errors import OsrlibError, SaveVersionError
    from osrlib.versioning import check_document

    future = {"kind": "save", "schema_version": 999, "payload": {}}
    try:
        check_document(future, "save")
    except SaveVersionError as error:
        print(f"too new: {error}")
    except OsrlibError:
        print("unreadable")
    # too new: document schema_version 999 is newer than the supported 7
    ```
"""

from collections.abc import Iterable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from osrlib.core.validation import Rejection

__all__ = [
    "ContentValidationError",
    "OsrlibError",
    "ReplayVersionError",
    "SaveVersionError",
    "StartRefused",
]


class OsrlibError(Exception):
    """The base class every osrlib exception inherits from.

    Catch this when you want one handler for every osrlib exception, at the edge of a web
    request or a command-line program, and you don't need to tell the cases apart. Catch a
    subclass instead when you do. You can offer the player a fix for
    [`SaveVersionError`][osrlib.errors.SaveVersionError], [`ReplayVersionError`][osrlib.errors.ReplayVersionError],
    and [`StartRefused`][osrlib.errors.StartRefused].

    osrlib raises only the subclasses, never `OsrlibError` itself. Don't raise it from your own
    code either, because a handler that catches a bare `OsrlibError` can't tell what happened.

    It doesn't cover a player choice that a validator refuses, which comes back as a
    [`Rejection`][osrlib.core.validation.Rejection] instead of being raised. It doesn't cover
    a mistake in your own call either, which raises the standard `ValueError` or `TypeError`.
    An `except OsrlibError` lets those two through, so a bug in your call still shows up as a
    bug.

    Examples:
        ```python
        from osrlib.errors import OsrlibError
        from osrlib.persistence import load_game

        try:
            load_game({"kind": "save", "schema_version": 4})  # truncated: no payload
        except OsrlibError as error:
            print(f"{type(error).__name__}: {error}")
        # ContentValidationError: document is missing required key 'payload'
        ```
    """


class ContentValidationError(OsrlibError):
    """Raised when osrlib rejects content or can't replay a game.

    Check the message for the invalid input or the command that failed.

    osrlib raises it where it reads input from outside the library:

    - [`parse`][osrlib.core.dice.parse], on a dice expression that doesn't match the grammar.
    - [`load_game`][osrlib.persistence.load_game],
      [`load_party_state`][osrlib.persistence.load_party_state],
      [`load_campaign`][osrlib.persistence.load_campaign],
      [`check_document`][osrlib.versioning.check_document],
      [`Character.from_document`][osrlib.core.character.Character.from_document],
      [`party_from_document`][osrlib.core.character.party_from_document], and
      [`ContentPack.from_document`][osrlib.crawl.content_pack.ContentPack.from_document], on a
      document whose envelope, kind, or payload doesn't match what they accept.
    - [`parse_command`][osrlib.crawl.commands.parse_command],
      [`parse_event`][osrlib.core.events.parse_event], and
      [`parse_any_event`][osrlib.crawl.events.parse_any_event], on a command or event of a
      known type whose fields don't fit that type.
    - [`validate_adventure`][osrlib.crawl.adventure.validate_adventure], on an invalid adventure.
    - [`GameSession.new`][osrlib.crawl.session.GameSession.new], which raises the subclass
      [`StartRefused`][osrlib.errors.StartRefused] for an invalid adventure, party, or setting, a fallen party,
      an open trip, or a key conflict.
    - [`Campaign.start`][osrlib.crawl.campaign.Campaign.start] and
      [`Campaign.open`][osrlib.crawl.campaign.Campaign.open], which raise `StartRefused` when the
      party can't start a campaign or the campaign can't open a run.
    - The loaders in [`osrlib.data`][osrlib.data], when the data included in the package fails
      model validation.
    - [`replay_session`][osrlib.persistence.replay_session], when the save is invalid or its
      [`opening`][osrlib.crawl.session.GameSession.opening] is missing or invalid. For a save
      from before 3.0, use [`replay_game`][osrlib.persistence.replay_game] with the starting party document.
    - Both replay functions, when a logged command is unknown, malformed, or rejected.
      A rejection means play has diverged from the original game.

    A document that's well formed but stamped with a newer schema version raises
    [`SaveVersionError`][osrlib.errors.SaveVersionError] instead, and the player can fix that
    one by upgrading.

    Examples:
        ```python
        from osrlib.core.dice import parse
        from osrlib.errors import ContentValidationError

        try:
            parse("2d")
        except ContentValidationError as error:
            print(error)
        # invalid dice expression: '2d'
        ```
    """


class StartRefused(ContentValidationError):
    """Raised when a game or campaign can't start.

    Catch this before [`ContentValidationError`][osrlib.errors.ContentValidationError] to handle a refused start
    separately. Log the message for the developer. To decide what to offer players, check each rejection's `code`.
    To preview a refusal from [`GameSession.new`][osrlib.crawl.session.GameSession.new] or
    [`Campaign.open`][osrlib.crawl.campaign.Campaign.open], call
    [`GameSession.check_new`][osrlib.crawl.session.GameSession.check_new] or
    [`Campaign.check_open`][osrlib.crawl.campaign.Campaign.check_open], respectively.
    For a finished standalone game, call [`Campaign.check_from_game`][osrlib.crawl.campaign.Campaign.check_from_game]
    before [`Campaign.from_game`][osrlib.crawl.campaign.Campaign.from_game].
    [`Campaign.start`][osrlib.crawl.campaign.Campaign.start] lists its party refusals separately.

    Attributes:
        rejections: Reasons for refusal, each a [`Rejection`][osrlib.core.validation.Rejection].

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
        from osrlib.errors import StartRefused

        rules = Ruleset()
        roll = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        pc = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=roll)

        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        town = TownSpec(name="Startingdale", travel_turns={"tomb": 1})  # there's no dungeon with the id "tomb"
        adventure = Adventure(name="A First Delve", town=town, dungeons=(crypt,))
        try:
            GameSession.new(Party(members=[pc.character]), adventure, seed=7, ruleset=rules)
        except StartRefused as refused:
            print([rejection.code for rejection in refused.rejections])
        # ['session.start.adventure_invalid']
        ```
    """

    def __init__(self, message: str, rejections: Iterable[Rejection] = ()) -> None:
        """Record the diagnostic message and the reasons for refusal."""
        super().__init__(message)
        self.rejections: tuple[Rejection, ...] = tuple(rejections)
        """The reasons the game or campaign refused to start. Check each `code` and its `params`."""


class SaveVersionError(OsrlibError):
    """Raised when a document's schema version exceeds the version this library supports.

    [`check_document`][osrlib.versioning.check_document] checks `schema_version` against
    [`SCHEMA_VERSION`][osrlib.versioning.SCHEMA_VERSION] before reading the payload.
    This applies to every document kind, including adventures. A newer `engine_version`
    alone doesn't cause this error.

    Catch this separately from [`ContentValidationError`][osrlib.errors.ContentValidationError].
    Ask the player to upgrade osrlib and retry. The payload still needs validation.

    You get it from [`load_game`][osrlib.persistence.load_game],
    [`load_campaign`][osrlib.persistence.load_campaign],
    [`replay_session`][osrlib.persistence.replay_session],
    [`Character.from_document`][osrlib.core.character.Character.from_document],
    [`party_from_document`][osrlib.core.character.party_from_document],
    [`replay_game`][osrlib.persistence.replay_game] by way of its party document,
    [`ContentPack.from_document`][osrlib.crawl.content_pack.ContentPack.from_document], and
    any other reader that calls `check_document` first.

    Examples:
        ```python
        from osrlib.errors import SaveVersionError
        from osrlib.persistence import load_game

        from_the_future = {"kind": "save", "schema_version": 999, "engine_version": "99.0.0", "payload": {}}
        try:
            load_game(from_the_future)
        except SaveVersionError:
            print("This save needs a newer osrlib. Upgrade and try again.")
        # This save needs a newer osrlib. Upgrade and try again.
        ```
    """


class ReplayVersionError(OsrlibError):
    """Raised when a command log is replayed under an engine version other than the one that recorded it.

    Only [`replay_game`][osrlib.persistence.replay_game] raises it, and only when you pass
    `recorded_engine_version`. Leave that argument out and the replay runs without the check.

    A replay runs the recorded commands again from the same seed, and the result matches the
    original game only if osrlib resolves each command the same way. A rules change between
    releases can change an outcome, and the replayed game would then differ from the game that
    was played, with no error. The
    version check raises this exception before the first command runs instead.

    When you catch it, load the save instead of replaying its log.
    [`load_game`][osrlib.persistence.load_game] restores the recorded state directly and
    works across engine versions. A retry under the same installed version fails the same way.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character, party_to_document
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.errors import ReplayVersionError
        from osrlib.persistence import replay_game

        rules = Ruleset()
        roll = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        pc = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=roll)
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        adventure = Adventure(
            name="A First Delve",
            town=TownSpec(name="Startingdale"),
            dungeons=(DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,)),),
        )

        try:
            replay_game(7, party_to_document([pc.character]), adventure, rules, [], recorded_engine_version="0.0.1")
        except ReplayVersionError:
            print("Recorded under another engine version; load the save instead.")
        # Recorded under another engine version; load the save instead.
        ```
    """

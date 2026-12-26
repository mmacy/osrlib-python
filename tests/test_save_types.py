"""A save whose fields have the wrong JSON type is refused when it loads, or it loads and plays (#451).

A save is client input. In 2.13.0, `load_game` raised `AttributeError` for a `listener_state`, `quests`,
`rng_streams`, `deprivation`, `death_records`, or `exploration.last_prepared_sleep` of the wrong JSON type, and it
loaded an `exploration.heard_areas` that held numbers, so the referee view then raised `pydantic.ValidationError`.
The sweep here takes a small save and a save in a battle, with an active effect, an active quest, a flag, and a
listener's state, and replaces each node of each payload, one at a time, with each JSON type it doesn't have. It
also gives each empty list and map one entry of each type. Each case ends in one of two outcomes: `load_game`
refuses the save with `ContentValidationError`, or the loaded session builds both views, plays a command, and saves
and loads again.

The sweep changes a node once for each kind of list entry that contains it, not once for each entry. Each type of
command and event, each class of character, each template of item and monster, and each kind of effect is its own
kind. In a second command of the same type, the sweep changes a field only to a JSON type that it didn't already
apply to the same field of the first command.
"""

import copy
import functools
import signal

import pytest

import positions_fixtures as pf
import sweep_patterns
from crawl_fixtures import schema_five_delve
from osrlib.core.character import party_to_document
from osrlib.core.events import Visibility, parse_event
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    ActivateQuest,
    BattleDeclaration,
    Direction,
    EngageBattle,
    EnterDungeon,
    MoveParty,
    ResolveBattleRound,
    SessionMode,
    SetFlag,
    SpawnMonsters,
    Wait,
    parse_command,
)
from osrlib.crawl.dungeon import AreaSpec, DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.events import parse_any_event
from osrlib.crawl.party import Party
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import TownEnteredPattern
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, replay_game, save_game

WRONG: dict[str, object] = {"null": None, "bool": True, "number": 7, "string": "x", "list": [], "object": {}}
"""One value of each JSON type."""


def _json_type(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    return "list" if isinstance(value, list) else "object"


def _adventure() -> Adventure:
    quest = QuestSpec(
        id="q",
        name="Q",
        objectives=(ObjectiveSpec(id="back", when=TriggerClause(pattern=TownEnteredPattern())),),
    )
    room = AreaSpec(id="hall", name="Hall", cells=((0, 0), (1, 0)))
    level = LevelSpec(
        number=1, width=2, height=1, entrance=(0, 0), edges={"1,0:west": Edge(kind=EdgeKind.OPEN)}, areas=(room,)
    )
    return Adventure(
        name="A",
        town=TownSpec(name="T", travel_turns={"crypt": 1}),
        dungeons=(DungeonSpec(id="crypt", name="Crypt", levels=(level,)),),
        quests=(quest,),
    )


def _small() -> dict:
    """One fighter in the two-cell dungeon, as the issue's reproduction has it."""
    game = GameSession.new(Party(members=[pf.character("Hild", "fighter")]), _adventure(), seed=1)
    assert game.execute(EnterDungeon(dungeon_id="crypt")).accepted
    return save_game(game)


def _battle() -> dict:
    """Two members with a lit torch, an active quest, and a flag, a round into a battle with a goblin.

    The event log keeps one event of each type, and the listener state is set by hand, as a listener would set it.
    """
    for seed in range(300):
        game = pf.session(seed, (pf.HILD, pf.TAM), light=True, adventure=_adventure())
        game.execute(ActivateQuest(quest_id="q"))
        assert game.execute(SetFlag(key="lever", value=True)).accepted
        if not game.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=30)).accepted:
            continue
        if game.mode is not SessionMode.ENCOUNTER or not game.execute(EngageBattle()).accepted:
            continue
        if game.mode is not SessionMode.BATTLE:
            continue
        pf.hold_monsters(game)
        if not pf.round_(game, pf.close(game, pf.named(game, "Hild"))).accepted or game.battle is None:
            continue
        game.listener_state["probe"] = {"count": 2, "seen": ["a", "b"], "nested": {"x": None}}
        document = save_game(game)
        kinds: dict[object, dict] = {}
        for entry in document["payload"]["run"]["event_log"]:
            kinds.setdefault(entry["event_type"], entry)
        document["payload"]["run"]["event_log"] = list(kinds.values())
        payload = document["payload"]
        assert (
            payload["party_state"]["ledger"]["effects"]
            and payload["adventure_state"]["quests"]
            and payload["adventure_state"]["flags"]
        ), "precondition"
        return document
    raise AssertionError("precondition: no seed opened the battle")


BASES = {"small": _small, "battle": _battle}


@functools.cache
def _base(name: str) -> dict:
    return BASES[name]()


def _nodes(node, path=()):
    if isinstance(node, dict):
        for key, value in node.items():
            yield (*path, key), value
            yield from _nodes(value, (*path, key))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield (*path, index), value
            yield from _nodes(value, (*path, index))


def _changed(document: dict, path: tuple, new: object, *, add: bool = False) -> dict:
    """The document with the node at `path` replaced by `new`, or with `new` added to the empty list or map there."""
    document = copy.deepcopy(document)
    node = document["payload"]
    for step in path if add else path[:-1]:
        node = node[step]
    if not add:
        node[path[-1]] = copy.deepcopy(new)
    elif isinstance(node, list):
        node.append(copy.deepcopy(new))
    else:
        node["zz"] = copy.deepcopy(new)
    return document


KIND = sweep_patterns.kind_by(
    "command_type", "event_type", "template_id", "template.id", "class_id", "definition.kind", "tag", "kind", "id"
)
"""What a list entry in a save is: a command's or an event's type, an item's or a monster's template, a character's
class, an effect's kind, a monster ability's tag, or, in the adventure, a kind of feature or anything with an id."""


def _cases(document: dict):
    """Each change of a node to another JSON type, and each entry added to an empty list or map, skipping a change
    that repeats an earlier one: the same change at a path with the same pattern."""
    swept: set[tuple] = set()

    def first(*key: object) -> bool:
        if key in swept:
            return False
        swept.add(key)
        return True

    for path, value in _nodes(document["payload"]):
        # A load checks the opening's own fields and stores the states inside them unread. `replay_session` sends those
        # states through `load_game`, so the cases for the live blocks cover them.
        if path[:2] == ("run", "opening") and len(path) > 3:
            continue
        pattern = sweep_patterns.pattern(document["payload"], path, KIND)
        where = "/".join(map(str, path))
        for label, new in WRONG.items():
            if label != _json_type(value) and first(pattern, label):
                yield f"{where} = {label}", _changed(document, path, new)
        if value in ([], {}):
            for label, new in WRONG.items():
                if first(pattern, label, "entry"):
                    yield f"{where} gets a {label} entry", _changed(document, path, new, add=True)


def _play(game: GameSession) -> None:
    game.view(Visibility.PLAYER)
    game.view(Visibility.REFEREE)
    if game.mode is SessionMode.BATTLE:
        members = game.party.living_members()
        game.execute(
            ResolveBattleRound(declarations=tuple(BattleDeclaration(character_id=m.id, action="hold") for m in members))
        )
    elif game.mode is SessionMode.ENCOUNTER:
        game.execute(Wait())
    elif game.mode is SessionMode.EXPLORING:
        game.execute(MoveParty(direction=Direction.EAST))
    elif game.mode is SessionMode.TOWN:
        game.execute(EnterDungeon(dungeon_id="crypt"))
    game.view(Visibility.PLAYER)
    game.view(Visibility.REFEREE)
    load_game(save_game(game))


CASE_SECONDS = 5
"""How long one case may take before the sweep calls it a hang."""


def _outcome(document: dict) -> str:
    """`refused` or `played`, or an exception: `TimeoutError` when the case runs past `CASE_SECONDS`."""

    def expire(signum, frame):
        raise TimeoutError(f"the case ran past {CASE_SECONDS} seconds")

    previous = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, CASE_SECONDS)
    try:
        try:
            game = load_game(document)
        except ContentValidationError:
            return "refused"
        _play(game)
        return "played"
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


@pytest.mark.parametrize("name", BASES)
def test_the_base_save_plays(name):
    assert _outcome(_base(name)) == "played"


@pytest.mark.parametrize(
    "name", [pytest.param(name, marks=pytest.mark.slow) if name == "battle" else name for name in BASES]
)
def test_a_wrong_json_type_anywhere_in_a_save_is_refused_or_plays(name):
    outcomes = {"refused": 0, "played": 0}
    for case, document in _cases(_base(name)):
        try:
            outcomes[_outcome(document)] += 1
        except Exception as error:
            raise AssertionError(f"{name}: {case} raised {error!r}") from error
    assert outcomes["refused"] and outcomes["played"]


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("adventure_state", "listener_state"), []),
        (("adventure_state", "listener_state"), 1),
        (("adventure_state", "listener_state"), None),
        (("adventure_state", "quests"), "x"),
        (("adventure_state", "quests"), []),
        (("run", "rng_streams"), 0),
        (("run", "rng_streams"), "x"),
        (("party_state", "deprivation"), 0.5),
        (("party_state", "deprivation"), "x"),
        (("party_state", "death_records"), 1),
        (("party_state", "last_prepared_sleep"), "x"),
        (("party_state", "last_prepared_sleep"), False),
        (("adventure_state", "heard_areas"), [99, 99]),
        (("adventure_state", "alerted_areas"), [0, 0]),
        (("adventure_state", "flags"), {"lever": [1]}),
    ],
)
def test_the_reported_wrong_types_are_refused_and_name_the_field(path, value):
    """Each field from the issue's reproduction, and a flag the referee view would refuse."""
    document = _changed(_base("small"), path, value)
    with pytest.raises(ContentValidationError, match=r"save payload failed validation[\s\S]*" + path[-1]):
        load_game(document)


@pytest.mark.parametrize("schema_version", [1, 2, 3, 4, 5])
@pytest.mark.parametrize(
    ("block", "value"),
    [("adventure", []), ("adventure", {"dungeons": 7}), ("command_log", 7), ("command_log", [7, "x", None])],
)
def test_an_older_save_with_a_wrong_type_is_refused_where_its_migrations_read(schema_version, block, value):
    """Either the migration or the block parser refuses the damaged document."""
    document = _changed(schema_five_delve(), (block,), value)
    document["schema_version"] = schema_version
    with pytest.raises(ContentValidationError):
        load_game(document)


def test_an_older_save_still_migrates_and_loads():
    document = schema_five_delve()
    document["schema_version"] = 1
    assert load_game(document).mode is SessionMode.EXPLORING


def test_a_save_without_the_blocks_newer_than_schema_version_1_still_loads():
    document = schema_five_delve()
    for block in (
        "fired_triggers",
        "journal",
        "quests",
        "treasure_snapshot_cp",
        "treasure_baselines_cp",
        "player_handle_key",
        "player_effect_ids",
        "event_log",
    ):
        document["payload"].pop(block, None)
    game = load_game(document)
    game.view(Visibility.PLAYER)
    game.view(Visibility.REFEREE)


@pytest.mark.parametrize("value", [None, True, 7, "x", []])
def test_parsing_a_command_or_an_event_that_isnt_a_mapping_is_refused(value):
    for parse in (parse_command, parse_any_event, parse_event):
        with pytest.raises(ContentValidationError, match="must be a mapping"):
            parse(value)


@pytest.mark.parametrize("command_type", [[], {}, 7, None])
def test_a_command_whose_type_isnt_a_string_is_unknown(command_type):
    assert parse_command({"command_type": command_type}) is None


@pytest.mark.parametrize("commands", [None, 7, "enter_dungeon", {}])
def test_replaying_commands_that_arent_a_list_is_refused(commands):
    party = party_to_document([pf.character("Hild", "fighter")])
    with pytest.raises(ContentValidationError, match="replay commands must be a list"):
        replay_game(1, party, _adventure(), Ruleset(), commands)


@pytest.mark.parametrize(
    "wrap", [tuple, iter, lambda log: (entry for entry in log)], ids=["tuple", "iterator", "generator"]
)
def test_replaying_commands_from_any_iterable_still_works(wrap):
    party = party_to_document([pf.character("Hild", "fighter")])
    game = replay_game(1, party, _adventure(), Ruleset(), wrap([]))
    assert game.command_log == []


@pytest.mark.parametrize("entry", [None, 7, "x", []])
def test_replaying_a_command_that_isnt_a_mapping_is_refused(entry):
    party = party_to_document([pf.character("Hild", "fighter")])
    with pytest.raises(ContentValidationError, match="must be a mapping"):
        replay_game(1, party, _adventure(), Ruleset(), [entry])

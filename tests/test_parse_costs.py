"""Refusing a document that doesn't parse costs time and memory in step with its size, and the message stays short.

Pydantic copies the path to a value into each problem it reports, so a long key with many bad values under it cost the
key's length for each of them (issue #973).
"""

import copy
import json
import subprocess
import sys

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_party
from osrlib._parsing import _ALWAYS_COPIED, _FREE_KEY_LENGTH, _costly_keys_problem, _parse_problems
from osrlib.core.character import Character, party_from_document, party_to_document
from osrlib.core.events import parse_event
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import SetFlag, parse_command
from osrlib.crawl.content_pack import ContentPack
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.crawl.events import parse_any_event
from osrlib.crawl.session import GameSession
from osrlib.data import load_monsters
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, replay_game, replay_session, save_game
from osrlib.versioning import check_document, stamp_document

KEY = "k" * 20_000
SHORT = 8_000
"""More characters than any message here has."""


def _adventure(**fields) -> Adventure:
    level = LevelSpec(number=1, width=2, height=1, entrance=(0, 0))
    town = TownSpec(name="T")
    return Adventure(name="A", town=town, dungeons=(DungeonSpec(id="d", levels=(level,)),), **fields)


def _monster(params: dict) -> dict:
    template = json.loads(load_monsters().get("goblin").model_dump_json())
    return {**template, "id": "own", "abilities": [{"name": "x", "tag": "y", "prose": "z", "params": params}]}


def _saved(adventure: Adventure | None = None) -> dict:
    session = GameSession.new(build_party(), adventure or _adventure(), seed=1)
    return json.loads(json.dumps(save_game(session, include_event_log=True)))


# ------------------------------------------------------------------ the memory of the process

_PEAK = """
import json, resource, sys
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game
document = json.load(sys.stdin)
def peak():
    # Linux gives kilobytes, and macOS gives bytes.
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)
before = peak()
try:
    load_game(document)
except ContentValidationError as error:
    print(peak() - before, len(str(error)))
"""


@pytest.mark.skipif(sys.platform == "win32", reason="the resource module is Unix only")
def test_a_long_key_with_many_bad_values_costs_little_real_memory():
    """The process itself is measured, because `tracemalloc` doesn't see the memory that pydantic's own code holds.

    This took 2 GB for 0.2 MB of document.
    """
    document = _saved()
    document["payload"]["adventure"]["monsters"] = [_monster({"k" * 200_000: [None] * 1000})]
    result = subprocess.run(
        [sys.executable, "-c", _PEAK], input=json.dumps(document), capture_output=True, text=True, check=True
    )
    grown, length = map(int, result.stdout.split())
    assert grown < 40_000_000, "in bytes"
    assert length < SHORT


# ------------------------------------------------------------------ what is refused


def test_deep_payloads_are_refused_by_every_document_loader():
    def nested(levels):
        value = None
        for _ in range(levels):
            value = [value]
        return value

    adventure = _adventure()
    document = stamp_document("adventure", adventure.model_dump(mode="json"))
    document["payload"]["extra"] = nested(127)
    assert Adventure.model_validate(check_document(document, "adventure")) == adventure
    document["payload"]["extra"] = nested(128)
    with pytest.raises(ContentValidationError, match="depth"):
        check_document(document, "adventure")

    member = build_party().members[0]
    party = party_to_document([member])
    extra = nested(600)
    for load, stamped in (
        (lambda doc: check_document(doc, "adventure"), document),
        (Character.from_document, member.to_document()),
        (ContentPack.from_document, ContentPack().to_document()),
        (party_from_document, party),
        (lambda doc: replay_game(1, doc, adventure, Ruleset(), []), party),
    ):
        stamped["payload"]["extra"] = extra
        with pytest.raises(ContentValidationError, match="depth"):
            load(stamped)

    save = _saved()
    save["payload"]["extra"] = extra
    for load in (load_game, replay_session):
        with pytest.raises(ContentValidationError, match="^save payload failed validation: maximum recursion depth"):
            load(save)


def _with(document: dict, path: tuple, entry: object) -> dict:
    changed = copy.deepcopy(document)
    target = changed
    for step in path:
        target = target[step]
    target[KEY] = entry
    return changed


LEVEL = ("dungeons", 0, "levels", 0)


@pytest.mark.parametrize(
    ("path", "bad"),
    [
        (("adventure_state", "dungeon", "piles"), {"items": [{}] * 1000}),
        (("adventure", *LEVEL, "edges"), {f"{index}": None for index in range(1000)}),
        (("adventure", "monsters", 0, "abilities", 0, "params"), [None] * 1000),
    ],
    ids=["piles", "edges", "params"],
)
def test_a_costly_key_is_refused_before_the_parse(path, bad, monkeypatch):
    document = _saved(_adventure(monsters=(_monster({}),)))
    monkeypatch.setattr("osrlib.persistence._SavePayload.model_validate", lambda *args: pytest.fail("it was parsed"))
    with pytest.raises(ContentValidationError, match="too many values under them") as caught:
        load_game({**document, "payload": _with(document["payload"], path, bad)})
    assert len(str(caught.value)) < SHORT


def test_an_adventure_refuses_the_same_with_pydantic_alone():
    changed = _with(json.loads(_adventure().model_dump_json()), (*LEVEL, "edges"), [None] * 1000)
    for parse in (Adventure.model_validate, lambda value: Adventure.model_validate_json(json.dumps(value))):
        with pytest.raises(ValidationError, match="too many values under them") as caught:
            parse(changed)
        assert caught.value.error_count() == 1


def _records():
    """Each function that parses a document, a good document for it, and the words its refusal starts with."""
    member = build_party().members[0]
    character = json.loads(json.dumps(member.to_document()))
    party = json.loads(json.dumps(party_to_document([member])))
    pack = stamp_document("content_pack", {"name": "P", "sections": []})
    command = json.loads(SetFlag(key="a", value=1).model_dump_json())
    event = {"event_type": "damage_dealt", "code": "combat.damage.dealt", "visibility": "player"}
    moved = {"event_type": "party_moved"}
    return {
        "character": (Character.from_document, character, ("payload",), "character document payload failed"),
        "party": (party_from_document, party, ("payload", "characters", 0), "party document member failed"),
        "pack": (ContentPack.from_document, pack, ("payload",), "content pack document payload failed"),
        "command": (parse_command, command, (), "malformed command: "),
        "event": (parse_event, event, (), "malformed "),
        "crawl event": (parse_any_event, moved, (), "malformed "),
    }


@pytest.mark.parametrize("name", list(_records()))
def test_every_function_that_parses_a_document_refuses_a_costly_key(name):
    parse, document, path, words = _records()[name]
    with pytest.raises(ContentValidationError, match=f"^{words}.*too many values under them") as caught:
        parse(_with(document, path, [None] * 1000))
    assert len(str(caught.value)) < SHORT


def test_the_message_names_the_costliest_keys():
    piles = {"b" * 300: {"items": ["x"] * 9}, "c" * 5000: {"items": ["x"] * 700}, "d" * 900: 1, "e" * 901: 2}
    problem = _costly_keys_problem({"piles": piles})
    assert problem is not None
    first, *keys, rest = problem.split("\n")
    # The key of 5,000 characters is over the limit by 4,800, for the object, its list, and the 700 entries.
    assert first.startswith("its keys of more than 200 characters have too many values under them: ")
    assert keys[0] == f"piles.{'c' * 40}…: a key of 5000 characters with 702 values"
    assert len(keys) == 3
    assert rest == "and 1 more long key"


# ------------------------------------------------------------------ what still loads


def test_a_long_key_with_a_few_values_always_loads():
    """The keys of flags and of listeners are the caller's, with no limit on their length.

    A key of an ability's params counts toward the limit on the whole monster, so this one is half as long as that.
    """
    adventure = _adventure(monsters=(_monster({KEY[:10_000]: [1, 2, 3]}),))
    session = GameSession.new(build_party(), adventure, seed=1)

    class Notes:
        key = "listener" * 1000

        def handle(self, events, state):
            return [], {"n" * 5000: [[index] for index in range(3000)]}

    session.register_listener(Notes())
    for letter in "abc":
        assert session.execute(SetFlag(key=letter * 2_000_000, value=letter)).accepted
    saved = json.loads(json.dumps(save_game(session, include_event_log=True)))
    assert load_game(saved).flags == session.flags


@pytest.mark.parametrize(("over", "refused"), [(0, False), (1, True)])
def test_the_allowance_is_a_million_characters_or_the_size_of_the_document(over, refused):
    # The key counts once for each entry of its list. The copy for the list itself is the one the document has.
    small = {"k" * (_FREE_KEY_LENGTH + 1000): [0] * (_ALWAYS_COPIED // 1000 + over)}
    assert (_costly_keys_problem(small) is not None) is refused
    text = "t" * 4_000_000
    large = {"k" * (_FREE_KEY_LENGTH + 1000): [0] * (4005 + over), "text": text}
    assert (_costly_keys_problem(large) is not None) is refused


def test_a_document_that_holds_itself_is_left_to_the_parse():
    document: dict = {"name": "A"}
    document["dungeons"] = [document]
    assert _costly_keys_problem(document) is None


# ------------------------------------------------------------------ the message


def test_a_message_lists_twenty_problems_and_counts_the_rest():
    document = _saved()
    document["payload"]["adventure_state"]["dungeon"]["piles"] = {"p" * 150: {"items": ["x"] * 500}}
    with pytest.raises(ContentValidationError) as caught:
        load_game(document)
    first, *problems, rest = str(caught.value).split("\n")
    assert first == "save payload failed validation: 500 validation errors for save payload"
    assert len(problems) == 20
    assert problems[0].startswith(f"adventure_state.dungeon.piles.{'p' * 40}….items.0: ")
    assert rest == "and 480 more"
    assert len(str(caught.value)) < SHORT


def test_a_long_reason_and_a_long_path_are_cut():
    with pytest.raises(ValidationError) as caught:
        LevelSpec.model_validate({"number": 1, "width": 1, "height": 1, "entrance": [0, 0], "edges": {"q" * 9000: 1}})
    assert len(_parse_problems(caught.value)) < 600


def test_the_replays_party_gets_the_same_message():
    party = party_to_document(build_party().members)
    with pytest.raises(ContentValidationError, match="^the replay's starting party failed validation: ") as caught:
        replay_game(1, party, _adventure(), Ruleset(), [], retainers=[{"member_id": "m"}] * 300)
    assert str(caught.value).endswith("more")
    assert "input_value" not in str(caught.value)

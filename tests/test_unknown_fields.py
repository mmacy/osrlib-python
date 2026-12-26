"""`find_unknown_fields` reports each field of an adventure document that no model defines (issue #536).

Validating an adventure document ignores a field that no model defines, so a misspelled field loads without an error
and does nothing in play. `find_unknown_fields` reports each one with its path and the model that doesn't know it, and
loading the document stays as it was.
"""

import copy
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, computed_field

import attempt_fixtures
import crawl_fixtures as cf
import positions_fixtures
from osrlib.crawl._unknown_fields import _unknown_fields
from osrlib.crawl.adventure import Adventure, UnknownField, find_unknown_fields, validate_adventure
from osrlib.crawl.commands import EnterDungeon, MoveParty
from osrlib.crawl.dungeon import Direction, KeyedEncounter, KeyedMonster, TrapEffect, TrapSpec
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import GameSession
from osrlib.data import load_equipment, load_monsters, load_spells

REPO_ROOT = Path(__file__).resolve().parent.parent
SAVES = REPO_ROOT / "tests" / "saves"


def _barrow() -> dict:
    """The barrow adventure as a JSON document, with a bundled monster and spell and a keyed encounter added."""
    document = cf.build_barrow_adventure().model_dump(mode="json")
    monster = load_monsters().get("goblin").model_dump(mode="json")
    document["monsters"] = [{**monster, "id": "barrow_goblin", "family_id": "barrow_goblin"}]
    spell = load_spells().get("sleep").model_dump(mode="json")
    document["spells"] = [{**spell, "id": "barrow_sleep"}]
    crypt = document["dungeons"][0]["levels"][0]["areas"][1]
    crypt["encounter"] = KeyedEncounter(
        monsters=(KeyedMonster(template_id="barrow_goblin", count_fixed=1),)
    ).model_dump(mode="json")
    return document


def _found(document: object) -> set[tuple[tuple[str | int, ...], str]]:
    return {(warning.path, warning.model) for warning in find_unknown_fields(document)}


def test_the_issue_trap_target_is_reported_and_dropped() -> None:
    document = _barrow()
    shrine = document["dungeons"][0]["levels"][0]["areas"][0]
    shrine["trap"] = {"kind": "room", "trigger": "enter", "effect": {"damage_dice": "1d6"}, "target": "party"}

    warnings = find_unknown_fields(document)

    assert warnings == (
        UnknownField(path=("dungeons", 0, "levels", 0, "areas", 0, "trap", "target"), model="TrapSpec"),
    )
    assert warnings[0].location == "dungeons[0].levels[0].areas[0].trap.target"
    trap = Adventure.model_validate(document).dungeon("barrow").level(1).areas[0].trap
    assert trap is not None
    assert trap.affects == TrapSpec(kind="room", trigger="enter", effect=TrapEffect(damage_dice="1d6")).affects


def test_a_clean_document_has_no_warnings() -> None:
    assert find_unknown_fields(_barrow()) == ()


def test_standalone_setting_and_placement_use_the_same_paths_as_a_bundled_pair() -> None:
    setting = {"region": {"routes": [{"paht": []}]}, "towns": [{"town": {"servces": []}}]}
    placement = {"dungeons": {"the vault": {"chated": False}}, "flags": {"gate": "bridge"}}
    warnings = find_unknown_fields({"kind": "setting", "payload": setting})
    assert [one.location for one in warnings] == ["payload.region.routes[0].paht", "payload.towns[0].town.servces"]
    assert [one.model for one in warnings] == ["RouteSpec", "TownSpec"]
    assert find_unknown_fields(placement, kind="placement") == (
        UnknownField(path=("dungeons", "the vault", "chated"), model="SitePlacement"),
    )
    for kind, data in (("setting", setting), ("placement", placement)):
        assert find_unknown_fields({kind: data}) == tuple(
            UnknownField(path=(kind, *one.path), model=one.model) for one in find_unknown_fields(data, kind=kind)
        )


_LEVEL = ("dungeons", 0, "levels", 0)


# Each case adds one unknown key under a container: the container's path, the key, the model reported, and a name.
_NESTING = [
    ((), "titel", "Adventure", "root"),
    (("town",), "innkeeper", "TownSpec", "nested-model"),
    (("dungeons", 0), "depth", "DungeonSpec", "array-item"),
    ((*_LEVEL, "areas", 1), "colour", "AreaSpec", "array-in-array"),
    ((*_LEVEL, "edges", "1,0:west"), "colour", "Edge", "mapping-value"),
    ((*_LEVEL, "wandering"), "chance", "WanderingSpec", "optional-model"),
    ((*_LEVEL, "areas", 0, "features", 0), "coin", "FeatureSpec", "feature-treasure"),
    ((*_LEVEL, "areas", 1, "encounter"), "require", "KeyedEncounter", "keyed-encounter"),
    ((*_LEVEL, "areas", 1, "encounter", "monsters", 0), "count", "KeyedMonster", "keyed-monster"),
    (("items", 0), "weight", "GearTemplate", "item-union"),
    (("monsters", 0), "hp", "MonsterTemplate", "bundled-monster"),
    (("monsters", 0, "saves"), "poison", "MonsterSaves", "bundled-monster-part"),
    (("spells", 0, "modes", 0, "effect"), "power", "SpellEffect", "bundled-spell-part"),
    (("triggers", 0), "once", "TriggerSpec", "trigger"),
    (("triggers", 0, "when"), "level", "DungeonEnteredPattern", "pattern-union"),
    (("quests", 0, "objectives", 1, "reveal_when"), "after", "TriggerClause", "quest-clause"),
    (("quests", 0, "rewards", 1), "gold", "GrantCoins", "consequence-command"),
    (("quests", 0, "rewards", 1, "coins"), "platinum", "Coins", "command-part"),
]


@pytest.mark.parametrize(("container", "key", "model"), [pytest.param(*case[:3], id=case[3]) for case in _NESTING])
def test_an_unknown_field_at_each_kind_of_nesting(container: tuple[str | int, ...], key: str, model: str) -> None:
    document = _barrow()
    target = document
    for step in container:
        target = target[step]
    target[key] = 1

    assert _found(document) == {((*container, key), model)}


def test_a_gate_condition_and_a_trigger_consequence_are_checked() -> None:
    document = _barrow()
    encounter = document["dungeons"][0]["levels"][0]["areas"][1]["encounter"]
    encounter["requires"] = {"condition_type": "flag_equals", "key": "rite", "value": "spoken", "negated": True}
    document["triggers"][0]["consequences"] = [
        {"command_type": "set_flag", "key": "entered", "value": True, "valu": False},
    ]

    assert _found(document) == {
        ((*_LEVEL, "areas", 1, "encounter", "requires", "negated"), "FlagEqualsCondition"),
        (("triggers", 0, "consequences", 0, "valu"), "SetFlag"),
    }


def test_the_keys_of_a_mapping_field_are_data() -> None:
    document = _barrow()
    document["town"]["travel_turns"]["somewhere"] = 2
    document["dungeons"][0]["levels"][0]["edges"]["0,0:north"] = {"kind": "wall"}

    assert find_unknown_fields(document) == ()


def test_warnings_come_in_document_order_with_unambiguous_locations() -> None:
    document = _barrow()
    document["titel"] = 1
    document["dungeons"][0]["levels"][0]["edges"]["1,0:west"]["colour"] = 1
    document["dungeons"][0]["levels"][0]["areas"][0]["trap door"] = 1

    assert [(warning.location, warning.model) for warning in find_unknown_fields(document)] == [
        ('dungeons[0].levels[0].edges["1,0:west"].colour', "Edge"),
        ('dungeons[0].levels[0].areas[0]["trap door"]', "AreaSpec"),
        ("titel", "Adventure"),
    ]


def test_an_unknown_field_is_dumped_for_a_client() -> None:
    warning = UnknownField(path=("dungeons", 0, "levels", 0, "areas", 2, "trap", "target"), model="TrapSpec")

    assert warning.model_dump(mode="json") == {
        "path": ["dungeons", 0, "levels", 0, "areas", 2, "trap", "target"],
        "model": "TrapSpec",
        "location": "dungeons[0].levels[0].areas[2].trap.target",
    }


def test_a_document_with_unknown_fields_loads_and_plays_as_before() -> None:
    clean = _barrow()
    document = copy.deepcopy(clean)
    for container, key, _, _ in _NESTING:
        target = document
        for step in container:
            target = target[step]
        target[key] = 1
    assert len(find_unknown_fields(document)) == len(_NESTING)

    adventure = Adventure.model_validate(document)
    assert adventure == Adventure.model_validate(clean)
    validate_adventure(adventure, load_monsters(), load_equipment())

    def play(adventure: Adventure) -> list[dict]:
        session = GameSession.new(cf.build_party(), adventure, seed=7)
        session.register_listener(Interpreter(session))
        events = list(session.execute(EnterDungeon(dungeon_id="barrow")).events)
        for _ in range(3):
            events.extend(session.execute(MoveParty(direction=Direction.EAST)).events)
        return [event.model_dump(mode="json") for event in events]

    assert play(adventure) == play(Adventure.model_validate(clean))


def _shipped_adventures() -> list[tuple[str, dict]]:
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from examples.tui_crawler.content import build_adventure as build_example_adventure

    built = {
        "example": build_example_adventure(),
        "build_adventure": cf.build_adventure(),
        "without_guards": cf.without_guards(cf.build_adventure()),
        "den": cf.build_den_adventure(KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=2),))),
        "blade": cf.build_blade_adventure(),
        "gated": cf.build_gated_adventure(),
        "portcullis": cf.build_portcullis_adventure(),
        "barrow": cf.build_barrow_adventure(),
        "open_door": cf.build_open_door_adventure(),
        "double_trap": cf.build_double_trap_adventure(
            TrapSpec(kind="room", trigger="enter", effect=TrapEffect(damage_dice="1d6")),
            TrapSpec(kind="room", trigger="enter", effect=TrapEffect(fall_feet=10)),
        ),
        "gas_trap": cf.build_gas_trap_adventure(),
        "lethal_coffer": cf.build_lethal_coffer_adventure(),
        "chute": cf.build_chute_adventure(),
        "sightline": cf.build_sightline_adventure(),
        "milestone": cf.build_milestone_adventure(),
        "vault": attempt_fixtures.vault_adventure(),
        "corridor": positions_fixtures.corridor(),
        "hall": positions_fixtures.hall(),
    }
    documents = [(name, adventure.model_dump(mode="json")) for name, adventure in built.items()]
    for path in sorted(SAVES.glob("*.json")):
        payload = json.loads(path.read_text()).get("payload")
        if isinstance(payload, dict) and isinstance(payload.get("adventure"), dict):
            documents.append((path.name, payload["adventure"]))
    return documents


def test_every_shipped_adventure_has_no_warnings() -> None:
    documents = _shipped_adventures()
    assert any(name.endswith(".json") for name, _ in documents)

    assert {name: find_unknown_fields(document) for name, document in documents if find_unknown_fields(document)} == {}


_WRONG_SHAPES = [None, True, 0, 1.5, "x", "", [], [None], [[]], [{}]]
_ODD_OBJECTS = [{}, {"command_type": []}, {"condition_type": {"a": 1}}, {"item_type": None}]


def test_a_document_of_any_shape_returns_warnings_without_raising() -> None:
    for value in _WRONG_SHAPES:
        assert find_unknown_fields(value) == ()
    base = _barrow()
    paths: list[tuple[str | int, ...]] = []
    stack: list[tuple[str | int, ...]] = [()]
    while stack:
        path = stack.pop()
        node = base
        for step in path:
            node = node[step]
        if isinstance(node, dict | list) and path:
            paths.append(path)
        if isinstance(node, dict | list):
            steps = node.keys() if isinstance(node, dict) else range(len(node))
            stack.extend((*path, step) for step in steps)
    # Put each odd value in place of an object or array of the document, at a spread of places.
    for path in paths[:: max(1, len(paths) // 25)]:
        for value in _WRONG_SHAPES + _ODD_OBJECTS:
            document = copy.deepcopy(base)
            node = document
            for step in path[:-1]:
                node = node[step]
            node[path[-1]] = value
            warnings = find_unknown_fields(document)
            # A part with the wrong shape is skipped. An object in place of a model can hold keys it doesn't know.
            assert all(warning.path[: len(path)] == path for warning in warnings)
            if not isinstance(value, dict):
                assert warnings == ()


def test_a_union_member_with_a_missing_or_unknown_tag_is_skipped() -> None:
    document = _barrow()
    document["triggers"][0]["consequences"] = [{"key": "a", "valu": 1}, {"command_type": "no_such", "valu": 1}]

    assert find_unknown_fields(document) == ()


class _Aliased(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(alias="Name")
    level: int = Field(default=1, validation_alias=AliasChoices("level", "lvl"))

    @computed_field
    @property
    def label(self) -> str:
        return self.name


class _Open(BaseModel):
    model_config = ConfigDict(extra="allow")

    inner: _Aliased | None = None


def test_aliases_computed_fields_and_open_models() -> None:
    assert _unknown_fields(_Aliased, {"Name": "a", "lvl": 2, "label": "a"}) == []
    assert _unknown_fields(_Aliased, {"name": "a", "level": 2}) == [(("name",), "_Aliased")]
    assert _unknown_fields(_Open, {"anything": 1, "inner": {"Name": "a", "bogus": 1}}) == [
        (("inner", "bogus"), "_Aliased")
    ]


class _Cat(BaseModel):
    kind: str
    lives: int


class _Dog(BaseModel):
    kind: str
    tricks: int


class _Pet(BaseModel):
    pet: _Cat | _Dog | None = None


def test_an_untagged_union_of_models_takes_the_member_the_value_fits() -> None:
    assert _unknown_fields(_Pet, {"pet": {"kind": "dog", "tricks": 3}}) == []
    assert _unknown_fields(_Pet, {"pet": {"kind": "dog", "tricks": 3, "bark": 1}}) == [(("pet", "bark"), "_Dog")]
    # A value that fits neither member is skipped, and validation reports it.
    assert _unknown_fields(_Pet, {"pet": {"kind": "fish", "fins": 2}}) == []


class _Inner(BaseModel):
    a: int = 0


class _Outer(BaseModel):
    inner: _Inner = _Inner()
    b: int = 0


def test_a_model_schema_the_walk_does_not_recognize_reports_nothing() -> None:
    schema = copy.deepcopy(_Outer.__pydantic_core_schema__)
    stack: list[object] = [schema]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if node.get("type") == "model":
                node["schema"] = {"type": "future-wrapper", "schema": node["schema"]}
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    edited = SimpleNamespace(__pydantic_core_schema__=schema)

    assert _unknown_fields(edited, {"b": 1, "inner": {"a": 1}}) == []  # type: ignore[arg-type]
    assert _unknown_fields(edited, {"b": 1, "zz": 1, "inner": {"a": 1, "zz": 1}}) == []  # type: ignore[arg-type]


def test_a_bracketed_key_is_a_json_string() -> None:
    newline = UnknownField(path=("town", "travel_turns", "a\nb", "x"), model="Thing")
    letter = UnknownField(path=("town", "café"), model="TownSpec")

    assert newline.location == 'town.travel_turns["a\\nb"].x'
    assert "\n" not in newline.location
    assert letter.location == 'town["café"]'

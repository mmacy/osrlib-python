"""The limits on what an adventure repeats, which validation and the load of a save enforce (#961, #974).

Validation, the views, and play put ids into keys, labels, and references. One very long id in a document of a few
megabytes used to be copied once for each area and feature, which took all the memory of the process.
"""

import json
import re
import tracemalloc
import typing
from collections.abc import Iterator
from pathlib import Path

import pytest
from pydantic import BaseModel

import osrlib.crawl._start as start_module
from crawl_fixtures import build_party, schema_five_delve
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import MonsterEncounterEntry
from osrlib.crawl import _limits
from osrlib.crawl.adventure import (
    MAX_ID_LENGTH,
    MAX_NAME_LENGTH,
    MAX_TEMPLATE_LENGTH,
    MAX_TEXT_LENGTH,
    Adventure,
    CharacterSpec,
    RetainerCandidate,
    RosterEntry,
    TownRetainers,
    TownSpec,
    validate_adventure,
)
from osrlib.crawl.commands import (
    ApplyHazard,
    EnterDungeon,
    GrantItem,
    GrantValuable,
    LiftModifier,
    RemoveItem,
    SetFlag,
)
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    FeatureSpec,
    FeatureUseSpec,
    KeyedEncounter,
    KeyedMonster,
    LastingModifier,
    LevelSpec,
    TrapEffect,
    ValuableSpec,
    WanderingRow,
    WanderingSpec,
    WanderingTable,
    edge_key,
)
from osrlib.crawl.gates import EffectActiveCondition, FlagEqualsCondition, HasItemCondition
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.review import review_adventure
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import (
    AreaEnteredPattern,
    FeatureUsedPattern,
    TimeElapsedPattern,
    TownEnteredPattern,
    TriggerSpec,
)
from osrlib.data import (
    load_equipment,
    load_monsters,
    load_spells,
)
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game

SAVES = Path(__file__).parent / "saves"

KINDS = (
    "area",
    "candidate",
    "character",
    "dungeon",
    "feature",
    "flag",
    "item",
    "modifier",
    "monster",
    "objective",
    "quest",
    "roster",
    "spell",
    "table",
    "town feature",
    "trigger",
    "use",
    "valuable",
    "granted valuable",
)
"""Every kind of thing an adventure gives an id."""

SAID_AT_PARSE = {"use", "granted valuable"}
"""The kinds whose own model limits the id, so that a longer one never makes an adventure."""

FREE = frozenset(
    # What the players or the referee read once in a view, and nothing else repeats.
    "Adventure.author Adventure.based_on Adventure.cover Adventure.description Adventure.document_version "
    "Adventure.hooks Adventure.license_notice AreaSpec.description AreaSpec.referee_notes DungeonSpec.description "
    "DungeonSpec.referee_notes FeatureSpec.description FeatureSpec.description_emptied FeatureSpec.referee_notes "
    "HexSpec.description HexSpec.referee_notes "
    "LevelSpec.description LevelSpec.guidance LevelSpec.referee_notes RefereeSection.text RefereeSection.title "
    "RosterEntry.referee_notes TownServiceSpec.description TownSpec.description TownSpec.referee_notes "
    "TownSpec.services "
    # Compared with a flag's value, and never written.
    "FlagEqualsCondition.value FlagSetPattern.value".split()
)
"""The texts of an adventure with no limit, by model and field."""

SIZED = frozenset(
    "categories condition description descriptor effects element intro letters overrides_applied page params "
    "parenthetical player_intro prose qualities role save_as save_categories shape special spell_list tag".split()
)
"""The other string fields of the models whose whole JSON has a limit."""

WORDS = frozenset(
    {"at", "charted", "duration", "hex", "hexes", "letters", "overrides_applied", "path", "range", "rows", "source"}
)
"""The other string fields that hold no text that play repeats.

The address of a hex has four digits, and a row of a map at most 99 letters. A spell's range and duration are inside its
limit, the models check the letters and the overrides against a list, and the interpreter writes its own stamp over an
authored `source`."""


def _string_fields(model: type[BaseModel], seen: set[type]) -> Iterator[tuple[type, str]]:
    """Yield each field of a model, and of the models in it, that can hold a string."""
    if model in seen:
        return
    seen.add(model)
    for name, field in model.model_fields.items():
        found: list[type] = []
        if _reaches_string(field.annotation, found):
            yield model, name
        for nested in found:
            yield from _string_fields(nested, seen)


def _reaches_string(annotation: object, models: list[type]) -> bool:
    if annotation is str:
        return True
    if isinstance(annotation, typing.TypeAliasType):
        return _reaches_string(annotation.__value__, models)
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        models.append(annotation)
        return False
    if typing.get_origin(annotation) is typing.Literal:
        return False
    arguments = typing.get_args(annotation)
    origin = typing.get_origin(annotation)
    if isinstance(origin, type) and issubclass(origin, typing.Mapping):
        arguments = arguments[1:]  # A load shortens the keys of every mapping.
    return any([_reaches_string(argument, models) for argument in arguments])


def _sized_models() -> set[type]:
    """The models under one whose JSON has a limit, itself included."""
    seen: set[type] = set()
    everything: set[type] = set()
    list(_string_fields(Adventure, everything))
    for model in everything:
        if issubclass(model, tuple(_limits._SIZED)):
            list(_string_fields(model, seen))
    return seen


def test_every_string_field_is_an_id_a_name_a_limited_text_or_a_free_text():
    """A new field has to go into one of the lists, so a text that play repeats can't be left without a limit."""
    fields = set(_string_fields(Adventure, set()))
    sized = _sized_models()
    unlisted = {
        f"{model.__name__}.{name}"
        for model, name in fields
        if _limits._limit(model, name) is None
        and f"{model.__name__}.{name}" not in FREE
        and name not in WORDS
        and not (model in sized and name in SIZED)
    }
    assert not unlisted, "add each to a limit in `_limits.py`, or to one of the lists here"
    named = {f"{model.__name__}.{name}" for model, name in fields}
    assert named >= FREE, "a listed field is gone"
    names = {name for _, name in fields}
    assert names >= _limits._ID_FIELDS | _limits._KIND_FIELDS | _limits._NAME_FIELDS | _limits._DICE_FIELDS | WORDS
    assert not any(_limits._limit(model, name) for model, name in fields if f"{model.__name__}.{name}" in FREE)
    for model, listed in _limits._TEXT_FIELDS.items():
        assert {(model, name) for name in listed} <= fields


def test_every_mapping_of_an_adventure_with_authored_keys_is_checked():
    seen: set[type] = set()
    list(_string_fields(Adventure, seen))
    keyed = {
        name
        for model in seen
        for name, field in model.model_fields.items()
        if "FrozenMap" in repr(field) and re.search(r"Mapping\[(typing\.)?(Annotated\[)?str", repr(field.annotation))
    }
    # A key of a map's legend is one letter. The keys of the other two are the names of an ability's, an item's, an
    # effect's, or a target's parameters.
    assert keyed == {*_limits._KEYED_FIELDS, "legend", "params", "dimensions"}


def _table(table_id: str, **fields) -> WanderingTable:
    entry = MonsterEncounterEntry(monster_ids=("goblin",))
    row = WanderingRow(**{"roll": 1, "roll_max": 20, "name": "Goblins", "count_fixed": 1, "entry": entry, **fields})
    return WanderingTable(id=table_id, label="T", min_level=1, rows=(row,))


def _adventure(ids: dict[str, str]) -> Adventure:
    """Build an adventure that names each of its things in more than one place."""
    monster = load_monsters().get("goblin").model_copy(update={"id": ids["monster"], "family_id": ids["monster"]})
    item = load_equipment().get("dagger").model_copy(update={"id": ids["item"]})
    spell = load_spells().get("fire_ball").model_copy(update={"id": ids["spell"]})
    arrow = load_equipment().get("arrows").model_copy(update={"id": "bolt9", "fired_by": (ids["item"],)})
    cure = load_spells().get("cure_light_wounds")
    modes = tuple(
        mode.model_copy(
            update={
                "effect": mode.effect.model_copy(
                    update={"cures_effect_kinds": (f"lasting_modifier:{ids['modifier']}",)}
                )
            }
        )
        for mode in cure.modes
        if mode.effect is not None and mode.effect.kind == "cure"
    )
    lift = cure.model_copy(update={"id": "lift9", "modes": modes})
    encounter = KeyedEncounter(monsters=(KeyedMonster(template_id=ids["monster"], count_fixed=1),))
    here = {"dungeon_id": ids["dungeon"], "level_number": 1}
    level = LevelSpec(
        number=1,
        width=3,
        height=1,
        entrance=(0, 0),
        edges={
            edge_key((0, 0), Direction.EAST): Edge(kind=EdgeKind.OPEN),
            edge_key((1, 0), Direction.EAST): Edge(
                kind=EdgeKind.DOOR, door=DoorSpec(locked=True, key_item_id=ids["item"])
            ),
        },
        wandering=WanderingSpec(enabled=False, table=_table(ids["table"])),
        areas=(
            AreaSpec(id=ids["area"], cells=((0, 0), (1, 0))),
            AreaSpec(id="den", cells=((2, 0),), encounter=encounter),
        ),
        features=(
            FeatureSpec(
                id=ids["feature"],
                kind="treasure_cache",
                cell=(0, 0),
                item_ids=(ids["item"],),
                valuables=(ValuableSpec(id=ids["valuable"], kind="gem", value_gp=5),),
            ),
        ),
    )
    gem = GrantValuable(character_id="@party", kind="gem", name="Opal", value_gp=1, id=ids["granted valuable"])
    modifiers = ({"kind": "attack_bonus", "value": -1},)
    curse = TrapEffect(modifier=LastingModifier(id=ids["modifier"], label="Curse", modifiers=modifiers))
    return Adventure(
        name="A",
        town=TownSpec(
            name="T",
            travel_turns={ids["dungeon"]: 1},
            retainers=TownRetainers(candidates=(RetainerCandidate(id=ids["candidate"], name="R", class_id="fighter"),)),
            features=(
                FeatureSpec(id=ids["town feature"], kind="custom", uses=(FeatureUseSpec(id=ids["use"], label="Ask"),)),
            ),
        ),
        dungeons=(DungeonSpec(id=ids["dungeon"], levels=(level,)),),
        monsters=(monster,),
        items=(item, arrow),
        spells=(spell, lift),
        characters=(CharacterSpec(id=ids["character"], name="C", class_id="thief", item_ids=(ids["item"],)),),
        roster=(RosterEntry(id=ids["roster"], name="N"),),
        triggers=(
            TriggerSpec(
                id=ids["trigger"],
                when=AreaEnteredPattern(area_id=ids["area"], **here),
                conditions=(
                    HasItemCondition(item_id=ids["valuable"]),
                    EffectActiveCondition(kind=f"lasting_modifier:{ids['modifier']}"),
                ),
                consequences=(
                    SetFlag(key=ids["flag"], value=1),
                    ApplyHazard(character_ids=("@party",), effect=curse),
                    LiftModifier(character_ids=("@party",), modifier_id=ids["modifier"]),
                    GrantItem(character_id="@party", item_id="spell_scroll_1", spell_ids=(ids["spell"],)),
                    gem,
                    RemoveItem(character_id="@party", item_id=ids["granted valuable"]),
                ),
            ),
            TriggerSpec(id="other", when=FeatureUsedPattern(feature_id=ids["town feature"], use_id=ids["use"])),
            TriggerSpec(id="late", when=TimeElapsedPattern(turns=6, since_flag=ids["flag"])),
        ),
        quests=(
            QuestSpec(
                id=ids["quest"],
                name="Q",
                objectives=(
                    ObjectiveSpec(
                        id=ids["objective"],
                        when=TriggerClause(
                            pattern=TownEnteredPattern(), conditions=(FlagEqualsCondition(key=ids["flag"], value=1),)
                        ),
                    ),
                ),
            ),
        ),
    )


def _ids(**changed: str) -> dict[str, str]:
    return {kind: kind.replace(" ", "_") + "9" for kind in KINDS} | changed


def _refusal(adventure: Adventure) -> list[str]:
    with pytest.raises(ContentValidationError) as caught:
        validate_adventure(adventure, load_monsters(), load_equipment())
    title, *lines = str(caught.value).split("\n")
    assert title == "adventure validation failed:"
    return lines


@pytest.mark.parametrize("kind", KINDS)
def test_the_longest_id_is_accepted_and_one_more_character_is_refused(kind):
    longest = "x" * MAX_ID_LENGTH
    validate_adventure(_adventure(_ids(**{kind: longest})), load_monsters(), load_equipment())
    if kind in SAID_AT_PARSE:
        with pytest.raises(ValueError, match="at most 200 characters"):
            _adventure(_ids(**{kind: longest + "x"}))
        return
    lines = _refusal(_adventure(_ids(**{kind: longest + "x"})))
    assert lines
    assert all(
        line.endswith(f" is 201 characters long, and an id has at most 200: it starts with {'x' * 40!r}")
        for line in lines
    )


@pytest.mark.parametrize(
    ("kind", "path"),
    [
        ("modifier", "spells[1].modes[0].effect.cures_effect_kinds[0]"),
        ("modifier", "triggers[0].conditions[1].kind"),
        ("modifier", "triggers[0].consequences[2].modifier_id"),
        ("item", "items[1].fired_by[0]"),
        ("flag", "triggers[2].when.since_flag"),
    ],
)
def test_a_field_that_names_an_id_has_the_limit_of_the_id(kind, path):
    """The id of a modifier counts without the prefix that an effect's kind has before it."""
    lines = _refusal(_adventure(_ids(**{kind: "x" * (MAX_ID_LENGTH + 1)})))
    assert f"{path} is 201 characters long, and an id has at most 200: it starts with {'x' * 40!r}" in lines


def test_the_public_limits_are_the_ones_that_are_checked():
    assert _limits._ID.most == MAX_ID_LENGTH
    assert _limits._NAME.most == MAX_NAME_LENGTH
    assert _limits._DICE.most == MAX_NAME_LENGTH
    assert _limits._TEXT.most == MAX_TEXT_LENGTH
    assert {limit.most for limit in _limits._SIZED.values()} == {MAX_TEMPLATE_LENGTH}
    for limit in (_limits._ID, _limits._NAME, _limits._DICE, _limits._TEXT, *_limits._SIZED.values()):
        assert limit.has.endswith(f" {limit.most}")


def test_an_overlong_id_is_reported_alone_with_its_path():
    long = "y" * 300
    adventure = _adventure(_ids(dungeon=long, trigger=long))
    # The unknown monster is a second problem, which the refusal leaves for the next validation.
    level = adventure.dungeons[0].levels[0].model_copy(update={"entrance": (9, 9)})
    dungeon = adventure.dungeons[0].model_copy(update={"levels": (level,)})
    problem = f"is 300 characters long, and an id has at most 200: it starts with {'y' * 40!r}"
    assert _refusal(adventure.model_copy(update={"dungeons": (dungeon,)})) == [
        f"a key of town.travel_turns {problem}",
        f"dungeons[0].id {problem}",
        f"triggers[0].id {problem}",
        f"triggers[0].when.dungeon_id {problem}",
    ]


@pytest.mark.parametrize(
    ("count", "last"), [(20, None), (21, "1 more is over its limit"), (50, "30 more are over their limits")]
)
def test_only_the_first_twenty_are_listed(count, last):
    flags = tuple(SetFlag(key="z" * 201, value=1) for _ in range(count))
    trigger = TriggerSpec(id="t", when=TownEnteredPattern(), consequences=flags)
    base = _adventure(_ids())
    lines = _refusal(base.model_copy(update={"triggers": (trigger,)}))
    assert len(lines) == 20 + (last is not None)
    if last is not None:
        assert lines[-1] == last


def _wide(length: int, count: int) -> Adventure:
    """One dungeon with an id of `length` characters and `count` areas, each with a cache."""
    areas = tuple(
        AreaSpec(id=f"a{x}", cells=((x, 0),), features=(FeatureSpec(id=f"f{x}", kind="treasure_cache", cell=(x, 0)),))
        for x in range(count)
    )
    edges = {edge_key((x, 0), Direction.EAST): Edge(kind=EdgeKind.OPEN) for x in range(count - 1)}
    level = LevelSpec(
        number=1,
        width=count,
        height=1,
        entrance=(0, 0),
        areas=areas,
        edges=edges,
        wandering=WanderingSpec(enabled=False),
    )
    return Adventure(name="A", town=TownSpec(name="T"), dungeons=(DungeonSpec(id="d" * length, levels=(level,)),))


def _peak(call) -> int:
    tracemalloc.start()
    try:
        call()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_a_refusal_takes_little_memory():
    # A copy of the id for each area and feature would come to 800 MB.
    adventure = _wide(400_000, 1_000)
    validate = lambda: _refusal(adventure)  # noqa: E731
    assert _peak(validate) < 20_000_000
    for start in (
        lambda: GameSession.new(build_party(), adventure, seed=1),
        lambda: review_adventure(adventure, load_monsters(), load_equipment(), Ruleset()),
    ):
        with pytest.raises(ContentValidationError, match="400000 characters long"):
            start()


def _save_from_before(monkeypatch, adventure: Adventure, *played) -> dict:
    """Return a save as a release without the limit wrote it, after some commands."""
    with monkeypatch.context() as patch:
        patch.setattr(start_module, "validate_adventure", lambda *_: None)
        session = GameSession.new(build_party(), adventure, seed=1)
    for command in played:
        assert session.execute(command).accepted
    return json.loads(json.dumps(save_game(session, include_event_log=True)))


def test_an_old_adventure_with_a_reserved_id_still_loads_and_plays():
    key = "@mines/key"
    saved = schema_five_delve()
    item = load_equipment().get("dagger").model_copy(update={"id": key})
    saved["payload"]["adventure"]["items"] = [item.model_dump(mode="json")]
    game = load_game(saved)
    assert any("reserved" in line for line in _refusal(game.adventure))
    assert _limits._reserved_id(game.adventure) == key
    assert game.execute(GrantItem(character_id="character-0001", item_id=key)).accepted


def _load_refusal(saved: dict) -> list[str]:
    with pytest.raises(ContentValidationError) as caught:
        load_game(saved)
    title, *lines = str(caught.value).split("\n")
    assert title == "adventure validation failed:"
    return lines


@pytest.mark.parametrize("kind", sorted(set(KINDS) - SAID_AT_PARSE))
def test_a_save_is_refused_for_the_same_ids_as_its_adventure(kind, monkeypatch):
    longest = _adventure(_ids(**{kind: "x" * MAX_ID_LENGTH}))
    saved = _save_from_before(monkeypatch, longest)
    assert save_game(load_game(saved), include_event_log=True) == saved
    adventure = _adventure(_ids(**{kind: "x" * (MAX_ID_LENGTH + 1)}))
    assert _load_refusal(_save_from_before(monkeypatch, adventure)) == _refusal(adventure)


def test_a_save_with_an_overlong_id_gets_no_other_check(monkeypatch):
    saved = _save_from_before(monkeypatch, _wide(300, 2), EnterDungeon(dungeon_id="d" * 300))
    saved["payload"]["adventure_state"]["dungeon"]["location"]["position"] = [9, 9]
    problem = f"is 300 characters long, and an id has at most 200: it starts with {'d' * 40!r}"
    assert _load_refusal(saved) == [f"dungeons[0].id {problem}"]


def _with_objectives(length: int, count: int) -> Adventure:
    """One quest with an id of `length` characters and `count` objectives."""
    when = TriggerClause(pattern=TownEnteredPattern())
    objectives = tuple(ObjectiveSpec(id=f"o{index}", when=when) for index in range(count))
    quest = QuestSpec(id="q" * length, name="Q", objectives=objectives)
    return _adventure(_ids()).model_copy(update={"quests": (quest,), "triggers": ()})


@pytest.mark.parametrize("build", [_wide, _with_objectives])
def test_the_refusal_of_a_save_takes_little_memory(build, monkeypatch):
    # The load copies the document, so the bound leaves room for the id a few times over. Once for each area or
    # objective would come to 120 MB.
    saved = _save_from_before(monkeypatch, build(400_000, 300))

    def refuse() -> None:
        # The state of the quest has the quest's id as its key, so the check of the keys refuses that save first.
        with pytest.raises(ContentValidationError, match="adventure validation failed|too many values under them"):
            load_game(saved)

    assert _peak(refuse) < 20_000_000


def test_what_a_command_brings_has_no_limit():
    """A session that starts from an adventure within the limit always writes a save that loads."""
    long = "k" * 5_000
    # A member's id has the limit too, which `test_party_limit.py` covers, so this one is as long as it can be.
    member = "m" * MAX_ID_LENGTH
    party = build_party()
    party.members[0].id = member
    session = GameSession.new(party, _adventure(_ids()), seed=1)
    for command in (
        SetFlag(key=long, value=long),
        GrantValuable(character_id=member, kind="gem", name=long[:200], value_gp=5),
        GrantItem(character_id=member, item_id="torch"),
        EnterDungeon(dungeon_id="dungeon9"),
    ):
        assert session.execute(command).accepted
    saved = json.loads(json.dumps(save_game(session, include_event_log=True)))
    loaded = load_game(saved)
    assert save_game(loaded, include_event_log=True) == saved
    assert loaded.view("player") == session.view("player")

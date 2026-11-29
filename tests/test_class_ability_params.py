"""A custom class's ability param that play reads as a whole number is refused when it isn't one.

A character's `custom_class` is client input: a party document, a save, and `AddMember` include the whole class
definition. A detection chance, an infravision range, a bonus, a back stab multiplier, or a scroll-use level that
`int()` couldn't read used to load, and the `Search`, the battle round, or the `UseItem` that read it raised
`ValueError` from `GameSession.execute`. The class definition now refuses it when it's built.
"""

import pytest
from pydantic import ValidationError

from osrlib.core.abilities import AbilityScore
from osrlib.core.character import Character
from osrlib.core.classes import ClassDefinition
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EnterDungeon, Search
from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.data import load_classes
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game

WHOLE_NUMBER_PARAMS = {
    "listening_at_doors": ("chance_in_six",),
    "detect_secret_doors": ("chance_in_six",),
    "detect_room_traps": ("chance_in_six",),
    "detect_construction_tricks": ("chance_in_six",),
    "infravision": ("range_feet",),
    "initiative_bonus": ("bonus",),
    "missile_attack_bonus": ("bonus",),
    "back_stab": ("attack_bonus", "damage_multiplier"),
    "defensive_bonus": ("ac_bonus",),
    "scroll_use": ("min_level", "error_pct"),
}
"""The params play reads with `int()`, by tag, from the audit of the readers."""


def _class_document(base_id: str, tag: str, key: str, value: object) -> dict:
    document = load_classes().get(base_id).model_dump(mode="json")
    document.update(id=f"custom_{base_id}", name=f"Custom {base_id}")
    for ability in document["abilities"]:
        if ability["tag"] == tag:
            ability["params"] = {**ability["params"], key: value}
    return document


def _cases():
    for definition in load_classes().classes:
        for ability in definition.abilities:
            for key in WHOLE_NUMBER_PARAMS.get(ability.tag, ()):
                yield definition.id, ability.tag, key


CASES = list(_cases())


def test_every_tag_with_whole_number_params_is_on_a_built_in_class():
    assert {tag for _, tag, _ in CASES} == set(WHOLE_NUMBER_PARAMS)


@pytest.mark.parametrize(("class_id", "tag", "key"), CASES)
@pytest.mark.parametrize("value", ["two", "", "9.5", "2 feet"])
def test_a_whole_number_param_int_cant_read_is_refused(class_id, tag, key, value):
    with pytest.raises(ValidationError, match=f"the {key} param has to be a whole number"):
        ClassDefinition.model_validate(_class_document(class_id, tag, key, value))


@pytest.mark.parametrize(("class_id", "tag", "key"), CASES)
@pytest.mark.parametrize("value", ["2", " 3 ", -1, 0, 4])
def test_a_whole_number_param_int_reads_still_loads(class_id, tag, key, value):
    definition = ClassDefinition.model_validate(_class_document(class_id, tag, key, value))
    assert next(ability for ability in definition.abilities if ability.tag == tag).params[key] == value


def test_a_key_or_tag_the_readers_ignore_can_have_any_value():
    document = _class_document("dwarf", "detect_room_traps", "flavour", "two")
    document["abilities"].append({"tag": "house_rule", "name": "House rule", "prose": "", "params": {"bonus": "two"}})
    ClassDefinition.model_validate(document)


def _member(definition: ClassDefinition) -> Character:
    return Character(
        name="Durin",
        class_id=definition.id,
        custom_class=definition,
        race=definition.race,
        level=3,
        xp=definition.row(3).xp,
        scores={ability: 10 for ability in AbilityScore},
        alignment="lawful",
        max_hp=20,
        current_hp=20,
    )


def test_a_save_whose_custom_class_has_an_unreadable_param_is_refused_when_it_loads():
    """A `"3"` searches as before, and the same save with `"three"` is refused by `load_game`, not by `Search`."""
    definition = ClassDefinition.model_validate(_class_document("dwarf", "detect_room_traps", "chance_in_six", "3"))
    level = LevelSpec(number=1, width=2, height=1, entrance=(0, 0), edges={"1,0:west": Edge(kind=EdgeKind.OPEN)})
    adventure = Adventure(
        name="A",
        town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}),
        dungeons=(DungeonSpec(id="crypt", name="Crypt", levels=(level,)),),
    )
    game = GameSession.new(Party(members=[_member(definition)]), adventure, seed=7)
    assert game.execute(EnterDungeon(dungeon_id="crypt")).accepted
    document = save_game(game)
    searched = game.execute(Search(character_id=game.party.members[0].id, kind="room_traps"))
    assert searched.accepted

    swapped = 0

    def swap(node):
        nonlocal swapped
        if isinstance(node, dict):
            if node.get("tag") == "detect_room_traps" and node.get("params", {}).get("chance_in_six") == "3":
                node["params"]["chance_in_six"] = "three"
                swapped += 1
            for value in node.values():
                swap(value)
        elif isinstance(node, list):
            for value in node:
                swap(value)

    swap(document)
    assert swapped
    with pytest.raises(ContentValidationError):
        load_game(document)

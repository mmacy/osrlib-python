"""The limits on the names, the texts, and the templates of an adventure, which a new game and a load enforce (#974).

`test_id_lengths.py` checks that every string field of an adventure has a limit or is a text that nothing repeats.
"""

import json

import pytest

from crawl_fixtures import build_party
from osrlib.core.items import ItemInstance
from osrlib.crawl import adventure as adventure_module
from osrlib.crawl.adventure import (
    MAX_NAME_LENGTH,
    MAX_TEMPLATE_LENGTH,
    MAX_TEXT_LENGTH,
    Adventure,
    TownSpec,
    validate_adventure,
)
from osrlib.crawl.commands import AddMember, ApplyHazard, GrantItem
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec, TrapEffect
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import TownEnteredPattern, TriggerSpec
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game

TORCH = load_equipment().get("torch")
ITEM = TORCH.model_copy(update={"id": "i9"})


def _item(length: int):
    """A bundled item whose JSON is `length` characters long."""
    item = TORCH.model_copy(update={"id": "i9", "description": "d"})
    return item.model_copy(update={"description": "d" * (1 + length - len(item.model_dump_json()))})


def _adventure(*, name: str = "T", text: str = "A click.", item=ITEM) -> Adventure:
    return Adventure(
        name="A",
        town=TownSpec(name=name),
        dungeons=(DungeonSpec(id="d", levels=(LevelSpec(number=1, width=1, height=1, entrance=(0, 0)),)),),
        items=(item,),
        triggers=(TriggerSpec(id="t", when=TownEnteredPattern(), narrative=NarrativeBlock(fired=text)),),
    )


@pytest.mark.parametrize(
    ("longest", "over", "line"),
    [
        (
            {"name": "n" * MAX_NAME_LENGTH},
            {"name": "n" * (MAX_NAME_LENGTH + 1)},
            f"town.name is 201 characters long, and a name has at most 200: it starts with {'n' * 40!r}",
        ),
        (
            {"text": "t" * MAX_TEXT_LENGTH},
            {"text": "t" * (MAX_TEXT_LENGTH + 1)},
            "triggers[0].narrative.fired is 20001 characters long, and a text has at most 20000: "
            f"it starts with {'t' * 40!r}",
        ),
        (
            {"item": _item(MAX_TEMPLATE_LENGTH)},
            {"item": _item(MAX_TEMPLATE_LENGTH + 1)},
            "items[0] is 20001 characters long as JSON, and an item has at most 20000: "
            f"it starts with {_item(1_000).model_dump_json()[:40]!r}",
        ),
    ],
    ids=["name", "text", "template"],
)
def test_the_longest_is_accepted_and_one_more_character_is_refused(longest, over, line):
    validate_adventure(_adventure(**longest), load_monsters(), load_equipment())
    with pytest.raises(ContentValidationError) as caught:
        validate_adventure(_adventure(**over), load_monsters(), load_equipment())
    assert str(caught.value).splitlines() == ["adventure validation failed:", line]


def test_the_texts_that_real_adventures_make_long_are_not_names():
    """A quest's offer and a trap's manual have the limit of a text, and a hook and a town's service have none."""
    text, longer = "t" * MAX_TEXT_LENGTH, "t" * (MAX_TEXT_LENGTH + 1)
    hazard = ApplyHazard(character_ids=("@party",), effect=TrapEffect(manual=text))
    objective = ObjectiveSpec(id="o", when=TriggerClause(pattern=TownEnteredPattern()))
    quest = QuestSpec(
        id="q", name="Q", objectives=(objective,), narrative=NarrativeBlock(offer=text), rewards=(hazard,)
    )
    town = TownSpec(name="T", services=(longer,))
    adventure = _adventure().model_copy(update={"hooks": (longer,), "town": town, "quests": (quest,)})
    validate_adventure(adventure, load_monsters(), load_equipment())


def test_a_load_has_the_same_limits(monkeypatch):
    longest = _adventure(name="n" * MAX_NAME_LENGTH, text="t" * MAX_TEXT_LENGTH, item=_item(MAX_TEMPLATE_LENGTH))
    saved = save_game(GameSession.new(build_party(), longest, seed=1))
    assert save_game(load_game(saved)) == saved
    # An osrlib without the limits started this game.
    monkeypatch.setattr(adventure_module, "_refuse_over_limits", lambda adventure: None)
    saved = save_game(GameSession.new(build_party(), _adventure(name="n" * (MAX_NAME_LENGTH + 1)), seed=1))
    with pytest.raises(ContentValidationError, match="town.name is 201 characters long"):
        load_game(saved)


def test_a_load_checks_the_templates_that_the_monsters_and_the_items_of_the_save_have():
    session = GameSession.new(build_party(), _adventure(), seed=1)
    session.spawn("goblin", 2)
    session.execute(GrantItem(character_id="character-0001", item_id="torch"))
    saved = json.loads(json.dumps(save_game(session)))
    template = saved["payload"]["adventure_state"]["monsters"]["monster-0002"]["template"]
    template["name"] = "m" * 201
    with pytest.raises(ContentValidationError, match=r"monsters\[1\].template.name is 201 characters long"):
        load_game(saved)
    template["name"] = "Goblin"
    saved["payload"]["party_state"]["party"]["members"][0]["inventory"]["items"][0]["template"]["description"] = (
        "d" * 20_000
    )
    with pytest.raises(ContentValidationError, match=r"party.members\[0\].inventory.items\[0\].template is 2"):
        load_game(saved)


def test_a_party_and_a_new_member_bring_no_item_that_a_load_would_refuse():
    party = build_party()
    party.members[0].inventory.items.append(ItemInstance(template=_item(MAX_TEMPLATE_LENGTH + 1)))
    with pytest.raises(ContentValidationError, match="the party carries an item over a limit"):
        GameSession.new(party, _adventure(), seed=1)
    session = GameSession.new(build_party(), _adventure(), seed=1)
    result = session.execute(AddMember(character=party.members[0].model_copy(update={"id": None})))
    assert [rejection.code for rejection in result.rejections] == ["party.add.item_over_limit"]


def test_the_plural_that_osrlib_makes_from_the_longest_name_is_accepted():
    fields = TORCH.model_dump(exclude={"display_name", "display_name_plural"}) | {"id": "i9", "name": "x" * 200}
    item = type(TORCH).model_validate(fields)
    assert len(item.display_name_plural) == 202
    validate_adventure(_adventure(item=item), load_monsters(), load_equipment())

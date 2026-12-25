"""A value stated in two presentations must agree in both (#505).

Armour class prints as `AC 9 [10]`: the descending value and the ascending one add up to 19. An attack prints as
`THAC0 19 [0]`: the attack bonus is 19 minus THAC0. A model that carries both presentations refuses a pair that
disagrees, so the number a client shows is the number the dice use.
"""

import json

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_adventure
from osrlib.core.abilities import AbilityScore
from osrlib.core.alignment import Alignment
from osrlib.core.character import (
    CHARACTER_CREATION_STREAM,
    Character,
    create_character,
    party_from_document,
    party_to_document,
)
from osrlib.core.classes import ClassDefinition, ProgressionRow
from osrlib.core.items import ArmourTemplate, MagicItemTemplate
from osrlib.core.monsters import AcAlternate, MonsterTemplate
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import AttackMatrixRow
from osrlib.crawl.adventure import Adventure
from osrlib.crawl.commands import GrantItem
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.data import load_classes, load_combat_tables, load_equipment, load_magic_items, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game


def _goblin(**update) -> MonsterTemplate:
    document = load_monsters().get("goblin").model_dump()
    return MonsterTemplate.model_validate({**document, "id": "marsh_lurker", "name": "Marsh Lurker", **update})


def test_the_issue_repro_is_refused_with_both_pairs_named():
    with pytest.raises(ValidationError) as refused:
        _goblin(ac=2, ac_ascending=12, thac0=10, attack_bonus=3)
    message = str(refused.value)
    assert "marsh_lurker" in message
    assert "ac 2" in message and "ac_ascending 12" in message


@pytest.mark.parametrize(
    ("update", "names"),
    [
        ({"ac": 2, "ac_ascending": 12}, ("marsh_lurker", "ac 2", "ac_ascending 12")),
        ({"thac0": 10, "attack_bonus": 3}, ("marsh_lurker", "thac0 10", "attack_bonus 3")),
    ],
)
def test_a_monster_template_refuses_a_pair_that_disagrees(update, names):
    with pytest.raises(ValidationError) as refused:
        _goblin(**update)
    for name in names:
        assert name in str(refused.value)


def test_a_monster_template_accepts_pairs_that_agree():
    lurker = _goblin(ac=2, ac_ascending=17, thac0=10, attack_bonus=9)
    assert (lurker.ac, lurker.ac_ascending, lurker.thac0, lurker.attack_bonus) == (2, 17, 10, 9)


def test_a_monster_hit_without_a_roll_has_no_armour_class_to_check():
    slime = load_monsters().get("green_slime")
    assert slime.ac is None and slime.ac_ascending is None
    assert MonsterTemplate.model_validate(slime.model_dump()) == slime


def test_a_copy_that_changes_one_presentation_is_refused():
    goblin = load_monsters().get("goblin")
    with pytest.raises(ValidationError, match="ac_ascending"):
        goblin.model_copy(update={"id": "marsh_lurker", "ac": 2})
    with pytest.raises(ValidationError, match="attack_bonus"):
        goblin.model_copy(update={"id": "marsh_lurker", "thac0": 10})


def test_an_alternate_armour_class_must_agree():
    assert AcAlternate(ac=4, ac_ascending=15).ac_ascending == 15
    with pytest.raises(ValidationError, match="ac 4 and ac_ascending 14"):
        AcAlternate(ac=4, ac_ascending=14)


def test_body_armour_must_agree():
    document = load_equipment().get("chainmail").model_dump()
    with pytest.raises(ValidationError, match="chainmail"):
        ArmourTemplate.model_validate({**document, "ac_ascending": 13})


def test_a_forced_armour_class_on_a_magic_item_must_agree():
    document = load_magic_items().get("cursed_armour_ac_9").model_dump()
    with pytest.raises(ValidationError, match="cursed_armour_ac_9"):
        MagicItemTemplate.model_validate({**document, "ac_set_ascending": 11})


def test_a_class_progression_row_must_agree():
    document = load_classes().get("fighter").progression[0].model_dump()
    with pytest.raises(ValidationError, match="thac0 19 and attack_bonus 1"):
        ProgressionRow.model_validate({**document, "attack_bonus": 1})


def test_an_attack_matrix_row_must_agree():
    document = load_combat_tables().attack_matrix.rows[0].model_dump()
    with pytest.raises(ValidationError, match="attack_bonus"):
        AttackMatrixRow.model_validate({**document, "attack_bonus": document["attack_bonus"] + 1})


def test_every_built_in_value_agrees_in_both_presentations():
    for monster in load_monsters().monsters:
        assert monster.attack_bonus == 19 - monster.thac0, monster.id
        if monster.ac is not None and monster.ac_ascending is not None:
            assert monster.ac + monster.ac_ascending == 19, monster.id
        for alternate in monster.ac_alternates:
            assert alternate.ac + alternate.ac_ascending == 19, monster.id
    for definition in load_classes().classes:
        for row in definition.progression:
            assert row.attack_bonus == 19 - row.thac0, (definition.id, row.level)
    for row in load_combat_tables().attack_matrix.rows:
        assert row.attack_bonus == 19 - row.thac0, row.hd_label


def test_an_adventure_and_a_save_with_a_monster_that_disagrees_are_refused_when_they_load():
    lurker = _goblin()
    adventure = build_adventure().model_copy(update={"monsters": (lurker,)})
    bad = json.loads(adventure.model_dump_json())
    bad["monsters"][0]["ac"] = 2
    with pytest.raises(ValidationError, match="marsh_lurker"):
        Adventure.model_validate(bad)

    rng = RngStreams(master_seed=1).get(CHARACTER_CREATION_STREAM)
    hero = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=rng)
    document = save_game(GameSession.new(Party(members=[hero.character]), adventure, seed=1))
    load_game(json.loads(json.dumps(document)))
    document["payload"]["adventure"]["monsters"][0]["ac"] = 2
    with pytest.raises(ContentValidationError, match="marsh_lurker"):
        load_game(document)


def test_a_save_whose_custom_class_has_a_row_that_disagrees_is_refused_when_it_loads():
    document = {**load_classes().get("fighter").model_dump(), "id": "sellsword", "name": "Sellsword"}
    sellsword = ClassDefinition.model_validate(document)
    character = Character.model_validate(
        {
            "name": "Brask",
            "class_id": "sellsword",
            "custom_class": sellsword,
            "race": sellsword.race,
            "level": 1,
            "xp": 0,
            "scores": {ability: 12 for ability in AbilityScore},
            "alignment": "lawful",
            "max_hp": 8,
            "current_hp": 8,
        }
    )
    save = save_game(GameSession.new(Party(members=[character]), build_adventure(), seed=1))
    rows = save["payload"]["party_state"]["party"]["members"][0]["custom_class"]["progression"]
    load_game(json.loads(json.dumps(save)))
    rows[0]["attack_bonus"] = 1
    with pytest.raises(ContentValidationError, match="attack_bonus"):
        load_game(save)


def test_a_class_row_with_thac0_20_takes_an_attack_bonus_of_minus_1():
    """The SRD prints `THAC0 20 [-1]` for a normal human, so a row of a class that attacks as one loads."""
    document = load_classes().get("fighter").progression[0].model_dump()
    row = ProgressionRow.model_validate({**document, "thac0": 20, "attack_bonus": -1})
    assert (row.thac0, row.attack_bonus) == (20, -1)
    with pytest.raises(ValidationError, match="thac0 20 and attack_bonus 0"):
        ProgressionRow.model_validate({**document, "thac0": 20, "attack_bonus": 0})


@pytest.mark.parametrize("thac0", range(2, 21))
def test_every_thac0_has_an_attack_bonus_each_model_accepts(thac0):
    goblin = load_monsters().get("goblin").model_dump()
    assert MonsterTemplate.model_validate({**goblin, "thac0": thac0, "attack_bonus": 19 - thac0}).thac0 == thac0
    row = load_classes().get("fighter").progression[0].model_dump()
    assert ProgressionRow.model_validate({**row, "thac0": thac0, "attack_bonus": 19 - thac0}).thac0 == thac0
    matrix_row = load_combat_tables().attack_matrix.rows[0].model_dump()
    cells = {ac: min(20, max(2, thac0 - ac)) for ac in range(-3, 10)}
    matrix = AttackMatrixRow.model_validate({**matrix_row, "thac0": thac0, "attack_bonus": 19 - thac0, "by_ac": cells})
    assert matrix.attack_bonus == 19 - thac0


@pytest.mark.parametrize("ac", range(-6, 10))
def test_every_armour_class_has_an_ascending_partner_each_model_accepts(ac):
    assert AcAlternate(ac=ac, ac_ascending=19 - ac).ac == ac
    goblin = load_monsters().get("goblin").model_dump()
    assert MonsterTemplate.model_validate({**goblin, "ac": ac, "ac_ascending": 19 - ac}).ac == ac
    chainmail = load_equipment().get("chainmail").model_dump()
    assert ArmourTemplate.model_validate({**chainmail, "ac": ac, "ac_ascending": 19 - ac}).ac == ac
    cursed = load_magic_items().get("cursed_armour_ac_9").model_dump()
    assert MagicItemTemplate.model_validate({**cursed, "ac_set": ac, "ac_set_ascending": 19 - ac}).ac_set == ac


def test_a_save_and_a_party_document_whose_member_carries_armour_that_disagrees_are_refused():
    """An item instance contains its whole template, so the armour's pair is checked wherever the member goes."""
    bog_mail = load_equipment().get("chainmail").model_copy(update={"id": "bog_mail", "name": "Bog mail"})
    adventure = build_adventure().model_copy(update={"items": (bog_mail,)})
    rng = RngStreams(master_seed=1).get(CHARACTER_CREATION_STREAM)
    hero = create_character(name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=rng)
    session = GameSession.new(Party(members=[hero.character]), adventure, seed=1)
    assert session.execute(GrantItem(character_id=session.party.members[0].id, item_id="bog_mail")).accepted
    save = json.loads(json.dumps(save_game(session)))
    party = json.loads(json.dumps(party_to_document(session.party.members)))
    load_game(json.loads(json.dumps(save)))
    party_from_document(json.loads(json.dumps(party)))

    def break_armour(node) -> int:
        broken = 0
        if isinstance(node, dict):
            if node.get("id") == "bog_mail" and "ac" in node:
                node["ac"] = 4
                broken += 1
            broken += sum(break_armour(value) for value in node.values())
        elif isinstance(node, list):
            broken += sum(break_armour(value) for value in node)
        return broken

    assert break_armour(save) == 2  # the adventure's bundle and the member's copy
    assert break_armour(party) == 1
    with pytest.raises(ContentValidationError, match="bog_mail"):
        load_game(save)
    with pytest.raises(ContentValidationError, match="bog_mail"):
        party_from_document(party)

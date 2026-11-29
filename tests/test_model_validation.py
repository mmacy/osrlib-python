"""Models refuse what the engine can't use, and the catalogs can't be changed (issues #162 and #166).

A model that builds also works: the failure comes when the content is read, not partway through a
battle. A refused assignment leaves the model as it was. The built-in catalogs are shared by every
session in the process, so nothing in them can be changed, at any depth.
"""

from collections.abc import Mapping

import pytest
from pydantic import BaseModel, ValidationError

import osrlib.data
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.classes import ClassDefinition
from osrlib.core.items import CombatFacet, WeaponQuality
from osrlib.core.monsters import MONSTER_SPAWN_STREAM, spawn_monster
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import TargetingMode, TargetingSpec
from osrlib.core.treasure import MagicAllotment, MagicItemType
from osrlib.data import load_classes, load_equipment, load_monsters

LOADERS = sorted(name for name in osrlib.data.__all__ if name.startswith("load_"))


def hero():
    stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
    return create_character(
        name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=stream
    ).character


def goblin():
    stream = RngStreams(master_seed=3).get(MONSTER_SPAWN_STREAM)
    return spawn_monster(load_monsters().get("goblin"), id="monster-0001", stream=stream)


# ---------------------------------------------------------------------- CombatFacet (#166, item 22)


def test_combat_facet_needs_missile_ranges_exactly_when_it_has_the_missile_quality():
    with pytest.raises(ValidationError):
        CombatFacet(damage="1d4", qualities=(WeaponQuality.MISSILE,))
    sling = load_equipment().get("sling")
    with pytest.raises(ValidationError):
        CombatFacet(damage="1d4", qualities=(WeaponQuality.MELEE,), missile_ranges=sling.missile_ranges)
    assert CombatFacet(damage="1d4", qualities=(WeaponQuality.MISSILE,), missile_ranges=sling.missile_ranges)
    assert CombatFacet(damage="1d4", qualities=(WeaponQuality.MELEE,)).missile_ranges is None


# ---------------------------------------------------------------------- ClassDefinition (#166, item 24)


@pytest.mark.parametrize(("class_id", "tag"), [("magic_user", "arcane_magic"), ("cleric", "divine_magic")])
def test_a_casting_class_needs_a_spell_list(class_id, tag):
    document = load_classes().get(class_id).model_dump()
    casting = [ability for ability in document["abilities"] if ability["tag"] == tag]
    assert casting, f"{class_id} has a {tag} ability"
    for ability in casting:
        ability["params"] = {key: value for key, value in ability["params"].items() if key != "spell_list"}
    with pytest.raises(ValidationError):
        ClassDefinition.model_validate({**document, "id": "hedge_caster"})


@pytest.mark.parametrize(
    "tags", [("arcane_magic", "divine_magic"), ("divine_magic", "arcane_magic"), ("arcane_magic", "arcane_magic")]
)
def test_a_class_casts_from_one_spell_list_at_most(tags):
    document = load_classes().get("fighter").model_dump()
    casting = [{"tag": tag, "name": tag, "prose": "Casts spells.", "params": {"spell_list": "cleric"}} for tag in tags]
    with pytest.raises(ValidationError, match="at most one"):
        ClassDefinition.model_validate({**document, "id": "mystic", "abilities": [*document["abilities"], *casting]})


def test_the_built_in_classes_round_trip():
    for definition in load_classes().classes:
        assert ClassDefinition.model_validate(definition.model_dump()) == definition


# ---------------------------------------------------- hit points above the maximum (#166 item 25, #162 item 4)


def test_a_monster_cant_have_more_hit_points_than_its_maximum():
    monster = goblin()
    with pytest.raises(ValidationError):
        monster.current_hp = monster.max_hp + 50
    with pytest.raises(ValidationError):
        type(monster).model_validate({**monster.model_dump(), "current_hp": monster.max_hp + 50})


@pytest.mark.parametrize("build", [hero, goblin], ids=["a character", "a monster"])
def test_a_refused_assignment_leaves_the_old_value(build):
    creature = build()
    before = creature.current_hp
    with pytest.raises(ValidationError):
        creature.current_hp = creature.max_hp + 50
    assert creature.current_hp == before


def test_a_refused_level_leaves_the_old_level():
    character = hero()
    with pytest.raises(ValidationError):
        character.level = 99
    assert character.level == 1


def test_an_assignment_that_passes_still_applies():
    character, monster = hero(), goblin()
    character.current_hp = 1
    monster.current_hp = 1
    assert (character.current_hp, monster.current_hp) == (1, 1)


# ---------------------------------------------------------------------- targeting and allotments


@pytest.mark.parametrize(
    "fields",
    [
        {"mode": TargetingMode.UP_TO_N, "count": 0},
        {"mode": TargetingMode.UP_TO_N, "count": -2},
        {"mode": TargetingMode.UP_TO_N, "count_dice": "1d4-4"},
        {"mode": TargetingMode.HD_BUDGET},
        {"mode": TargetingMode.HD_BUDGET, "hd_budget_dice": "1d4-4"},
    ],
    ids=[
        "a count of zero",
        "a negative count",
        "count dice that can roll below one",
        "a Hit Dice budget with no dice",
        "budget dice that can roll below one",
    ],
)
def test_a_targeting_spec_that_can_pick_nobody_is_refused(fields):
    with pytest.raises(ValidationError):
        TargetingSpec(**fields)


def test_targeting_specs_that_work_are_accepted():
    assert TargetingSpec(mode=TargetingMode.UP_TO_N, count=3).count == 3
    assert TargetingSpec(mode=TargetingMode.UP_TO_N, count_dice="2d4").count_dice == "2d4"
    assert TargetingSpec(mode=TargetingMode.HD_BUDGET, hd_budget_dice="2d8").hd_budget_dice == "2d8"
    assert TargetingSpec(mode=TargetingMode.SINGLE).count is None


def test_a_spell_mode_for_up_to_n_targets_says_how_many():
    """*Magic missile* takes its count from the caster's level, so the targeting alone can leave it out."""
    from osrlib.core.spells import SpellMode
    from osrlib.data import load_spells

    missiles = load_spells().get("magic_missile").modes[0]
    assert missiles.targeting.mode is TargetingMode.UP_TO_N
    assert missiles.targeting.count is None
    document = missiles.model_dump()
    document["effect"]["params"] = {
        key: value for key, value in document["effect"]["params"].items() if key != "missiles_base"
    }
    with pytest.raises(ValidationError):
        SpellMode.model_validate(document)


def test_a_magic_allotment_cant_exclude_every_kind():
    with pytest.raises(ValidationError):
        MagicAllotment(kind="any", count=1, exclude=tuple(MagicItemType))
    some = tuple(kind for kind in MagicItemType if kind is not MagicItemType.POTION)
    assert MagicAllotment(kind="any", count=1, exclude=some).exclude == some


# ---------------------------------------------------------------------- catalogs nobody can change (#166, item 36)


def mutable_containers(value, path: str, found: list[str]) -> None:
    """Collect the path of every dict, list, set, or bytearray reachable from `value`."""
    if isinstance(value, (dict, list, set, bytearray)):
        found.append(f"{path}: {type(value).__name__}")
    elif isinstance(value, BaseModel):
        for name in type(value).model_fields:
            mutable_containers(getattr(value, name), f"{path}.{name}", found)
    elif isinstance(value, Mapping):
        for key, item in value.items():
            mutable_containers(item, f"{path}[{key!r}]", found)
    elif isinstance(value, (tuple, frozenset)):
        for index, item in enumerate(value):
            mutable_containers(item, f"{path}[{index}]", found)


@pytest.mark.parametrize("loader", LOADERS)
def test_a_catalog_has_nothing_that_can_be_changed(loader):
    found: list[str] = []
    mutable_containers(getattr(osrlib.data, loader)(), loader, found)
    assert found[:5] == [], f"{len(found)} mutable containers"


def test_the_trolls_regeneration_cant_be_rewritten():
    params = load_monsters().get("troll").ability("regeneration").params
    try:
        with pytest.raises(TypeError):
            params["per_round"] = 99  # type: ignore[index]
    finally:
        if params["per_round"] != 3:
            # The write went through. Undo it, so the shared catalog doesn't spoil the tests after this one.
            params["per_round"] = 3  # type: ignore[index]
    assert load_monsters().get("troll").ability("regeneration").params["per_round"] == 3


@pytest.mark.parametrize("loader", LOADERS)
def test_a_catalog_still_dumps_and_loads(loader):
    catalog = getattr(osrlib.data, loader)()
    as_json = catalog.model_dump(mode="json")
    assert type(catalog).model_validate(as_json) == catalog
    assert type(catalog).model_validate(catalog.model_dump()) == catalog


def test_a_template_you_copy_is_still_yours_to_change():
    """An adventure builds its own monster from a built-in one, with params of its own."""
    troll = load_monsters().get("troll")
    document = troll.model_dump()
    for ability in document["abilities"]:
        if ability["tag"] == "regeneration":
            ability["params"]["per_round"] = 5
    custom = type(troll).model_validate({**document, "id": "bog_troll", "name": "Bog Troll"})
    assert custom.ability("regeneration").params["per_round"] == 5
    assert troll.ability("regeneration").params["per_round"] == 3


# ---------------------------------------------------------------------- adventures nobody can change


@pytest.mark.parametrize("build", ["build_milestone_adventure", "build_gated_adventure", "build_barrow_adventure"])
def test_an_adventure_has_nothing_that_can_be_changed(build):
    """A game can start many sessions from one `Adventure`, so its content is shared the way a catalog is."""
    import crawl_fixtures

    found: list[str] = []
    mutable_containers(getattr(crawl_fixtures, build)(), "adventure", found)
    assert found[:5] == [], f"{len(found)} mutable containers"


def test_an_adventure_still_dumps_and_loads():
    import crawl_fixtures

    adventure = crawl_fixtures.build_milestone_adventure()
    assert type(adventure).model_validate(adventure.model_dump(mode="json")) == adventure
    assert type(adventure).model_validate(adventure.model_dump()) == adventure


# ---------------------------------------------------------------------- MonsterTemplate.name (#257)


def bundled(**fields):
    """A template made from the goblin's, with the display names left to their defaults unless `fields` set them."""
    document = {**load_monsters().get("goblin").model_dump(), "display_name": "", "display_name_plural": ""}
    return type(load_monsters().get("goblin")).model_validate({**document, **fields})


@pytest.mark.parametrize("name", ["", "   "])
def test_a_nameless_template_is_called_by_the_words_of_its_id(name):
    template = bundled(id="cave_goblin", name=name)
    assert template.name == name
    assert (template.display_name, template.display_name_plural) == ("cave goblin", "cave goblins")


def test_a_nameless_template_from_2_11_0_loses_its_s_plural():
    template = bundled(id="mud_puppy", name="", display_name="", display_name_plural="s")
    assert (template.display_name, template.display_name_plural) == ("mud puppy", "mud puppies")


def test_a_named_template_still_gets_its_display_names():
    template = bundled(id="bogle", name="Bogle")
    assert (template.display_name, template.display_name_plural) == ("Bogle", "Bogles")


def test_a_nameless_bundled_monster_is_named_by_its_id_in_play():
    from osrlib.crawl.adventure import Adventure, TownSpec
    from osrlib.crawl.commands import EnterDungeon, SpawnMonsters
    from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
    from osrlib.crawl.party import Party
    from osrlib.crawl.session import GameSession
    from osrlib.messages import format_message

    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
    adventure = Adventure(
        name="A",
        town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}),
        dungeons=(DungeonSpec(id="crypt", name="Crypt", levels=(level,)),),
        monsters=(bundled(id="cave_goblin", name=""),),
    )
    game = GameSession.new(Party(members=[hero()]), adventure, seed=4)
    assert game.execute(EnterDungeon(dungeon_id="crypt")).accepted
    result = game.execute(SpawnMonsters(template_id="cave_goblin", count_fixed=2, distance_feet=60))
    assert result.accepted

    group = game.view("player").encounter.groups[0]
    assert (group.label, group.label_plural) == ("cave goblin", "cave goblins")
    started = next(event for event in result.events if event.code == "encounter.started")
    assert "cave goblins" in format_message(started)


# ---------------------------------------------------------------------- MonsterInstance.drained_hd (#257)


def ogre():
    stream = RngStreams(master_seed=3).get(MONSTER_SPAWN_STREAM)
    return spawn_monster(load_monsters().get("ogre"), id="monster-0002", stream=stream)


@pytest.mark.parametrize("drained", [4, 5])
def test_a_monster_cant_be_drained_of_every_hit_die(drained):
    monster = ogre()
    with pytest.raises(ValidationError, match="drained_hd"):
        monster.drained_hd = drained
    assert monster.drained_hd == 0
    with pytest.raises(ValidationError, match="drained_hd"):
        type(monster).model_validate({**monster.model_dump(), "drained_hd": drained})


def test_a_monster_drained_to_one_hit_die_still_saves():
    monster = ogre()
    monster.drained_hd = 3
    assert monster.hit_dice_count == 1
    assert monster.saves.death == 12

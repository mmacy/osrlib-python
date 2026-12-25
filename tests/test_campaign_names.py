"""Authored names, carried definitions, and what the player can learn about them."""

import re
import typing

import pytest
from pydantic import BaseModel, ValidationError

from crawl_fixtures import build_party
from osrlib.core.effects import ModifierSpec
from osrlib.core.items import GearTemplate
from osrlib.core.spells import MemorizedSpell, SpellTemplate
from osrlib.crawl._limits import _reserved_id
from osrlib.crawl._names import _AdventureNames, _places, _qualified_id, _restore_names
from osrlib.crawl.adventure import Adventure, RetainerCandidate, TownRetainers, TownSpec, validate_adventure
from osrlib.crawl.commands import (
    ApplyHazard,
    CastSpell,
    DropItems,
    EnterDungeon,
    GrantItem,
    GrantValuable,
    SeekRetainers,
)
from osrlib.crawl.dungeon import DoorSpec, DungeonSpec, Edge, LastingModifier, LevelSpec, TrapEffect, WanderingSpec
from osrlib.crawl.gates import GateSpec, HasItemCondition
from osrlib.crawl.session import GameSession
from osrlib.crawl.states import AdventureState, PartyState, SettingState
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError

LEAD = "character-0001"
MAGE = "character-0004"
GLOW = "@mines/zq-glow"


def _spell(name, **effect):
    return SpellTemplate(
        id=name,
        name="Silver light",
        spell_list="magic_user",
        level=1,
        duration="1 day",
        duration_spec={"kind": "fixed", "amount": 1, "unit": "day"},
        range="30 feet",
        range_spec={"kind": "feet", "feet": 30},
        modes=[{"key": "cast", "targeting": {"mode": "single"}, "effect": effect}],
    )


def _adventure(prefix="zq-"):
    gear = load_equipment()
    bow = gear.get("short_bow").model_copy(update={"id": prefix + "bow"})
    arrows = gear.get("arrows").model_copy(update={"id": prefix + "arrows", "fired_by": (bow.id, "dagger")})
    key = GearTemplate(id=prefix + "key", name="Key", cost_gp=0)
    gate = GateSpec(condition=HasItemCondition(item_id=key.id))
    level = LevelSpec(
        number=1,
        width=2,
        height=1,
        light="daylight",
        entrance=(0, 0),
        edges={"1,0:west": Edge(kind="door", door=DoorSpec(requires=gate))},
        wandering=WanderingSpec(chance_in_six=0),
    )
    bonus = {"kind": "modifiers", "modifiers": [{"kind": "attack_bonus", "value": 1}]}
    return Adventure(
        name="Mines",
        town=TownSpec(name="Home", travel_turns={prefix + "vault": 0}),
        dungeons=(DungeonSpec(id=prefix + "vault", levels=(level,)),),
        items=(bow, arrows, key),
        spells=(
            _spell(prefix + "glow", **bonus),
            _spell(prefix + "ward", **bonus, params={"effect_kind": prefix + "warded"}),
            _spell(prefix + "dispel", kind="cure", cures_effect_kinds=(prefix + "warded",)),
            _spell(prefix + "lost", **bonus),
        ),
    )


def _play(game, *commands):
    for command in commands:
        result = game.execute(command)
        assert result.accepted, (command, result.rejections)


def _cast(spell=GLOW):
    return CastSpell(character_id=MAGE, spell_id=spell, mode="cast", targets=(LEAD,))


def test_every_authored_name_is_qualified_and_returns_to_its_original_spelling():
    adventure = _adventure()
    candidate = RetainerCandidate(id="zq-guide", name="Arlo", class_id="fighter", item_ids=("zq-bow",))
    town = adventure.town.model_copy(
        update={"retainers": TownRetainers(applicants_dice="1d4-4", candidates=(candidate,))}
    )
    adventure = adventure.model_copy(update={"town": town})
    game = GameSession.new(build_party(), adventure, seed=1)
    mage = game.member(MAGE)
    mage.spell_book = ("sleep", "zq-dispel")
    mage.memorized_spells = tuple(MemorizedSpell(spell_id="zq-" + name) for name in ("glow", "ward", "dispel"))
    curse = LastingModifier(
        id="zq-hex", label="Cursed", curse=True, modifiers=(ModifierSpec(kind="attack_bonus", value=-2),)
    )
    _play(
        game,
        GrantItem(character_id=LEAD, item_id="zq-key"),
        GrantItem(character_id=LEAD, item_id="spell_scroll_1", spell_ids=("zq-ward",)),
        GrantValuable(character_id=LEAD, kind="gem", id="zq-idol", value_gp=10),
        SeekRetainers(),
        EnterDungeon(dungeon_id="zq-vault"),
        ApplyHazard(character_ids=(LEAD,), effect=TrapEffect(modifier=curse)),
        _cast("zq-glow"),
        _cast("zq-ward"),
        DropItems(character_id=LEAD, item_ids=("zq-key",)),
    )
    names = _AdventureNames(adventure, "mines")
    before = [state.model_dump_json() for state in (game.party_state, game._town_state, game.adventure_state)]
    party, town, floor = (names.qualify(state) for state in (game.party_state, game._town_state, game.adventure_state))
    names.collect_definitions(party, town, floor)
    assert [s.id for s in party.spells] == ["@mines/zq-dispel", GLOW, "@mines/zq-ward"]
    assert [t.id for t in town.items] == ["@mines/zq-arrows", "@mines/zq-bow"]
    assert [t.id for t in floor.items] == ["@mines/zq-key"]
    assert "lasting_modifier:@mines/zq-hex" in party.model_dump_json()
    for state, original in zip((party, town, floor), before, strict=True):
        text = state.model_dump_json()
        # Dungeon coordinates and the town's candidate id are local to their respective blocks.
        portable = text.replace("zq-vault", "vault").replace("zq-guide", "guide")
        assert "zq-" in portable and not re.search(r"(?<!@mines/)zq-", portable)
        assert _restore_names(type(state).model_validate_json(text), "mines").model_dump_json() == original
        assert _restore_names(state, "tomb") == state


def test_the_reserved_form_is_checked_only_on_ids():
    assert _qualified_id("@1_-/@key/with/slashes") == ("1_-", "@key/with/slashes")
    assert _qualified_id("@" + "a" * 40 + "/b") == ("a" * 40, "b")
    for plain in ("@", "@key", "@key/", "@_key/a", "@Key/a", "@a b/c", "@" + "a" * 41 + "/b"):
        assert _qualified_id(plain) is None
    adventure = _adventure().model_copy(update={"name": GLOW, "description": GLOW})
    validate_adventure(adventure, load_monsters(), load_equipment())
    forged = _spell("local", kind="modifiers", params={"effect_kind": GLOW})
    for spell in (forged, forged.model_copy(update={"id": GLOW})):
        bad = adventure.model_copy(update={"spells": (spell,)})
        assert _reserved_id(bad) == GLOW
        with pytest.raises(ContentValidationError, match="reserved"):
            validate_adventure(bad, load_monsters(), load_equipment())


def test_a_qualifier_costs_no_characters_and_cannot_hide_an_overlong_id():
    key = "x" * 40
    local = "a" * 200
    item = GearTemplate(id=local, name="Key", cost_gp=0)
    adventure = _adventure().model_copy(update={"items": (*_adventure().items, item)})
    game = GameSession.new(build_party(), adventure, seed=1)
    _play(game, GrantItem(character_id=LEAD, item_id=local))
    names = _AdventureNames(adventure, key)
    party = names.qualify(game.party_state)
    names.collect_definitions(party)
    assert PartyState.model_validate_json(party.model_dump_json()) == party
    assert party.items[0].id == f"@{key}/{local}"
    for bad in (party.items[0].id + "b", "@key/" + party.items[0].id):
        data = party.model_dump(mode="json")
        data["items"][0]["id"] = bad
        with pytest.raises(ValidationError, match="an id has at most 200"):
            PartyState.model_validate(data)


# All string fields that don't hold a portable name, including mapping keys, enums and literals.
_OTHER = {
    "WeaponTemplate": (
        "item_type name display_name display_name_plural damage qualities material description overrides_applied"
    ),
    "ArmourTemplate": "item_type name display_name display_name_plural category description overrides_applied",
    "CombatFacet": "damage qualities",
    "GearTemplate": "item_type name display_name display_name_plural params description overrides_applied",
    "AmmunitionTemplate": "item_type name display_name display_name_plural material description overrides_applied",
    "DurationSpec": "kind unit dice concentration_cap_unit",
    "RangeSpec": "kind",
    "TargetingSpec": "mode count_dice hd_budget_dice shape dimensions",
    "SaveSpec": "category on_save",
    "ModifierSpec": "kind dice element save_categories",
    "SpellEffect": "kind condition cures_conditions",
    "SpellMode": "key display_name manual_target prose",
    "ReversedForm": "name prose duration range",
    "AcAlternate": "condition",
    "MonsterAttack": "name damage effects",
    "AttackRoutine": "use",
    "MovementMode": "descriptor",
    "MonsterSaves": "save_as",
    "MoraleAlternate": "condition",
    "AlignmentSpec": "options usual",
    "XpNote": "role",
    "NumberAppearingValue": "dice",
    "TreasureRef": "letters parenthetical special",
    "MonsterAbility": "tag name prose params",
    "DamageReduction": "keys",
    "EnergyDefense": "immunity",
    "Defenses": "harmed_only_by energy condition_immunities",
    "MonsterTemplate": (
        "id name display_name display_name_plural family_id appears_as page intro player_intro categories "
        "overrides_applied"
    ),
    "SpellTemplate": "name spell_list duration range intro conjured_monster_ids overrides_applied",
    "XpTier": "minimums",
    "ArmourPolicy": "kind",
    "WeaponPolicy": "kind manual_notes",
    "ClassAbility": "tag name prose params",
    "ClassDefinition": (
        "id name race requirements prime_requisites languages may_not_lower level_titles overrides_applied"
    ),
    "ItemInstance": "instance_type",
    "SwordSentience": "communication alignment sensory_powers extraordinary_powers special_purpose",
    "MagicItemInstance": "instance_type instance_id template_id",
    "ValuableInstance": "instance_type instance_id kind name phrase",
    "ActiveCondition": "condition effect_id",
    "ActiveModifier": "kind dice element save_categories effect_id",
    "Character": "id name class_id race scores alignment extra_languages",
    "RetainerRecord": "member_id employer_id controller_id",
    "CompanionRecord": "member_id controller_id",
    "IdAllocator": "counters",
    "EffectDefinition": "duration_unit duration_dice tick stacking expiry condition params",
    "ActiveEffect": "effect_id target_ref state",
    "DeathRecord": "cause",
    "DefeatedMonsterRecord": "monster_id template_id outcome",
    "Expedition": "treasure_baselines_cp",
    "PartyState": "player_effect_ids death_records deprivation reputation last_prepared_sleep",
    "PartyLocation": "kind dungeon_id facing",
    "DoorState": "wizard_lock_caster_id wizard_lock_pick_failures",
    "GeneratedCache": "cell_ref treasure_types origin lair_area_ref",
    "KeyedGroupState": "monster_ids member_treasure stance",
    "DungeonState": (
        "explored seen doors sprung_traps removed_traps found_traps trap_doors unnoticed_traps reset_traps "
        "trap_beliefs found_tricks found_caches found_transitions emptied_caches piles generated_caches "
        "generated_treasure_areas "
        "generated_lair_hoards resolved_encounters keyed_groups entry_checked_area entry_found_away listen_attempts "
        "search_attempts inspect_attempts removal_attempts lock_failures"
    ),
    "MonsterInstance": "id alignment",
    "QuestState": "status objectives",
    "JournalEntry": "text speaker",
    "AdventureState": (
        "key monsters npcs flags flag_rounds fired_triggers quests joined_characters listener_state "
        "alerted_areas heard_areas"
    ),
    "Applicant": "id candidate_id refused",
    "AbilityScoreRolls": "scores rolls dropped",
    "TownState": "departed_candidates",
    "SettingState": "towns",
}


def test_every_string_field_in_a_block_is_listed():
    seen = set()
    fields = set()
    portable = set()

    def visit(annotation):
        if isinstance(annotation, typing.TypeAliasType):
            return visit(annotation.__value__)
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            if annotation not in seen:
                seen.add(annotation)
                portable.update((annotation.__name__, name) for name in _places(annotation))
                for name, field in annotation.model_fields.items():
                    if visit(field.annotation):
                        fields.add((annotation.__name__, name))
            return False
        if annotation is typing.Any or annotation is dict:
            return True
        if isinstance(annotation, type) and issubclass(annotation, str):
            return True
        if typing.get_origin(annotation) is typing.Literal:
            return any(isinstance(option, str) for option in typing.get_args(annotation))
        # Visit every argument, including the value type when a mapping's keys are strings.
        return any([visit(argument) for argument in typing.get_args(annotation)])

    for block in (PartyState, SettingState, AdventureState):
        visit(block)
    other = {(model, field) for model, names in _OTHER.items() for field in names.split()}
    assert portable.isdisjoint(other)
    assert fields == portable | other

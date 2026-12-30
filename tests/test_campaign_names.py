"""Authored names, carried definitions, and what the player can learn about them."""

import ast
import re
import typing
from importlib import import_module
from pathlib import Path

import pytest
from pydantic import BaseModel

from crawl_fixtures import build_party, schema_five_delve
from osrlib.core.effects import EffectDefinition, ModifierSpec
from osrlib.core.items import GearTemplate
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MemorizedSpell, SpellTemplate
from osrlib.crawl._limits import _reserved_id
from osrlib.crawl._names import _AdventureNames, _places, _qualified_id, _restore_names, _shared_kinds
from osrlib.crawl.adventure import Adventure, RetainerCandidate, TownRetainers, TownSpec, validate_adventure
from osrlib.crawl.battle import _apply_hit_effects, _needs_ammunition
from osrlib.crawl.commands import (
    ApplyHazard,
    BattleDeclaration,
    CastSpell,
    DeclareTacticalRound,
    DropItems,
    EngageBattle,
    EnterDungeon,
    GrantItem,
    GrantValuable,
    LearnSpell,
    OpenDoor,
    PrepareSpells,
    PurchaseEquipment,
    ResolveBattleRound,
    Rest,
    RollRecruit,
    SeekRetainers,
    SetBattlefield,
    SpawnMonsters,
    TakeTreasure,
    UseItem,
)
from osrlib.crawl.dungeon import DoorSpec, DungeonSpec, Edge, LastingModifier, LevelSpec, TrapEffect, WanderingSpec
from osrlib.crawl.gates import GateSpec, HasItemCondition
from osrlib.crawl.party import CompanionRecord
from osrlib.crawl.session import GameSession
from osrlib.crawl.states import AdventureState, PartyState, SettingState
from osrlib.crawl.tactical import Battlefield
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.persistence import _check_party_state, load_game, save_game
from pair_worlds import observed, player_view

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


def _attach(state, adventure=None, *, tactical=False, home=False):
    """Start another adventure with the party, or the same one again with `home`."""
    rules = Ruleset(combat_mode="tactical") if tactical else Ruleset()
    destination = adventure or _adventure("other-")
    if not home:
        destination = destination.model_copy(update={"name": "Tomb"})
    # These tests qualify a party in the middle of a trip, and a hand-off closes the trip as well.
    return GameSession.new(state.model_copy(update={"expedition": None}), destination, seed=2, ruleset=rules)


def _cast(spell=GLOW):
    return CastSpell(character_id=MAGE, spell_id=spell, mode="cast", targets=(LEAD,))


def _beast(kind):
    mummy = load_monsters().get("mummy")
    disease = mummy.ability("disease").model_copy(update={"params": {"kind": kind}})
    return mummy.model_copy(update={"id": "zq-beast", "abilities": (disease,)})


def test_every_authored_name_is_qualified_and_returns_to_its_original_spelling():
    adventure = _adventure()
    candidate = RetainerCandidate(id="zq-guide", name="Arlo", class_id="fighter", item_ids=("zq-bow",))
    town = adventure.town.model_copy(
        update={"retainers": TownRetainers(applicants_dice="1d4-4", candidates=(candidate,))}
    )
    adventure = adventure.model_copy(update={"town": town, "monsters": (_beast("zq-rot"),)})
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
    (beast,) = game.spawn("zq-beast", 1)
    _apply_hit_effects(game, beast, game.member(LEAD), beast.template.attacks[0].attacks[0])
    assert game.ledger.active_on(LEAD, "zq-rot")
    names = _AdventureNames(adventure, "mines")
    before = [state.model_dump_json() for state in (game.party_state, game._town_state, game.adventure_state)]
    party, town, floor = (names.qualify(state) for state in (game.party_state, game._town_state, game.adventure_state))
    names.collect_definitions(party, town, floor)
    assert [s.id for s in party.spells] == ["@mines/zq-dispel", GLOW, "@mines/zq-ward"]
    assert [t.id for t in town.items] == ["@mines/zq-arrows", "@mines/zq-bow"]
    assert [t.id for t in floor.items] == ["@mines/zq-key"]
    assert "lasting_modifier:@mines/zq-hex" in party.model_dump_json()
    assert party.ledger.active_on(LEAD, "@mines/zq-rot")
    for state, original in zip((party, town, floor), before, strict=True):
        text = state.model_dump_json()
        # Dungeon coordinates, monster template IDs and the town's candidate ID stay local.
        portable = text.replace("zq-vault", "vault").replace("zq-guide", "guide").replace("zq-beast", "beast")
        assert "zq-" in portable and not re.search(r"(?<!@mines/)zq-", portable)
        assert _restore_names(type(state).model_validate_json(text), "mines").model_dump_json() == original
        assert _restore_names(state, "tomb") == state
    elsewhere = _attach(party, adventure)
    elsewhere.setting_state.towns["tomb"] = town
    elsewhere.adventure_state = floor.model_copy(update={"key": "tomb"})
    elsewhere.mode = game.mode
    saved = save_game(elsewhere)
    elsewhere = load_game(saved)
    assert save_game(elsewhere) == saved
    assert elsewhere._all_equipment.get("@mines/zq-bow") in town.items
    assert elsewhere._all_equipment.get("@mines/zq-key") in floor.items
    assert player_view(elsewhere)["spell_names"][GLOW] == "Silver light"
    _play(elsewhere, _cast("@mines/zq-dispel"))
    assert not elsewhere.ledger.active_on(LEAD, "@mines/zq-warded")
    with pytest.raises(ValueError):
        elsewhere.effective_spells.get(GLOW)


def test_an_at_sign_is_an_ordinary_part_of_an_id_and_cannot_open_another_adventures_lock():
    adventure = _adventure("@")
    game = GameSession.new(build_party(), adventure, seed=1)
    _play(game, GrantItem(character_id=LEAD, item_id="@key"))
    game.member(MAGE).spell_book = ("@glow",)
    names = _AdventureNames(adventure, "mines")
    party = names.qualify(game.party_state)
    names.collect_definitions(party)
    assert party.items[0].id == "@mines/@key"
    assert party.spells[0].id == "@mines/@glow"
    other = _attach(party, adventure)
    _play(other, EnterDungeon(dungeon_id="@vault"))
    assert other.execute(OpenDoor(direction="east")).rejections[0].code == "exploration.door.gate_refused"
    home = _attach(_restore_names(party, "mines"), adventure, home=True)
    _play(home, EnterDungeon(dungeon_id="@vault"), OpenDoor(direction="east"))


def test_the_reserved_form_is_checked_only_on_ids():
    assert _qualified_id("@1_-/@key/with/slashes") == ("1_-", "@key/with/slashes")
    assert _qualified_id("@" + "a" * 40 + "/b") == ("a" * 40, "b")
    for plain in ("@", "@key", "@key/", "@_key/a", "@Key/a", "@a b/c", "@" + "a" * 41 + "/b"):
        assert _qualified_id(plain) is None
    adventure = _adventure().model_copy(update={"name": GLOW, "description": GLOW})
    validate_adventure(adventure, load_monsters(), load_equipment())
    forged = _spell("local", kind="modifiers", params={"effect_kind": GLOW})
    for fields in ({"spells": (forged,)}, {"spells": (_spell(GLOW, kind="modifiers"),)}, {"monsters": (_beast(GLOW),)}):
        bad = adventure.model_copy(update=fields)
        assert _reserved_id(bad) == GLOW
        with pytest.raises(ContentValidationError, match="reserved"):
            validate_adventure(bad, load_monsters(), load_equipment())


def test_a_long_effect_kind_still_loads_from_schema_five_and_travels():
    kind = "k" * 250
    spell = _spell("glow", kind="modifiers", params={"effect_kind": kind})
    saved = schema_five_delve()
    saved["payload"]["adventure"]["spells"] = [spell.model_dump(mode="json")]
    game = load_game(saved)
    validate_adventure(game.adventure, load_monsters(), load_equipment())
    game.member(MAGE).spell_book = ("glow",)
    names = _AdventureNames(game.adventure, "mines")
    party = names.qualify(game.party_state)
    names.collect_definitions(party)
    other = load_game(save_game(_attach(party)))
    assert other.party_state.spells[0].modes[0].effect.params["effect_kind"] == "@mines/" + kind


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
    other = _attach(party)
    assert load_game(save_game(other)).party_state == party
    assert party.items[0].id == f"@{key}/{local}"
    for bad in (party.items[0].id + "b", "@key/" + party.items[0].id):
        data = save_game(other)
        data["payload"]["party_state"]["items"][0]["id"] = bad
        with pytest.raises(ContentValidationError, match="an id has at most 200"):
            load_game(data)
        data = save_game(other)
        data["payload"]["party_state"]["party"]["members"][0]["spell_book"] = [bad]
        with pytest.raises(ContentValidationError, match="an id has at most 200") as alone:
            _check_party_state(PartyState.model_validate(data["payload"]["party_state"]))
        with pytest.raises(ContentValidationError) as saved:
            load_game(data)
        assert str(alone.value) == str(saved.value)


def test_shared_kinds_survive_both_an_override_and_a_spell_named_for_an_engine_kind():
    spell = _spell("fatigue", kind="modifiers", modifiers=[{"kind": "attack_bonus", "value": 1}])
    silence = _spell("quiet", kind="modifiers", params={"effect_kind": "silence"})
    adventure = _adventure().model_copy(update={"spells": (spell, silence)})
    game = GameSession.new(build_party(), adventure, seed=1)
    game.member(MAGE).memorized_spells = (MemorizedSpell(spell_id="fatigue"), MemorizedSpell(spell_id="quiet"))
    names = _AdventureNames(adventure, "mines")
    party = names.qualify(game.party_state)
    names.collect_definitions(party)
    other = _attach(party)
    _play(other, _cast("@mines/fatigue"), _cast("@mines/quiet"))
    assert [e.definition.kind for e in other.ledger.effects] == ["fatigue", "silence"]


def test_the_engines_literal_and_constant_effect_kinds_are_shared():
    src = Path(__file__).resolve().parents[1] / "src"
    kinds = set()
    for path in (src / "osrlib").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        if "EffectDefinition" not in source:
            continue
        for call in ast.walk(ast.parse(source)):
            if (
                not isinstance(call, ast.Call)
                or not isinstance(call.func, ast.Name)
                or call.func.id != "EffectDefinition"
            ):
                continue
            kind = next((arg.value for arg in call.keywords if arg.arg == "kind"), None)
            if isinstance(kind, ast.Constant):
                kinds.add(kind.value)
            elif isinstance(kind, ast.Name) and kind.id.isupper():
                module = import_module(".".join(path.relative_to(src).with_suffix("").parts))
                kinds.add(getattr(module, kind.id))
    # Names leave the penalty of a tired march alone, because `ActiveEffect.rule` marks it as osrlib's own.
    assert {"deprivation", "splash_douse", "march_fatigue"} <= kinds <= _shared_kinds() | {"march_fatigue"}


def test_a_foreign_bow_keeps_its_ammunition_through_a_pile_and_takes_no_place_in_the_shop():
    game = GameSession.new(build_party(), _adventure(), seed=1)
    _play(game, GrantItem(character_id=LEAD, item_id="zq-bow"))
    mines = _AdventureNames(game.adventure, "mines")
    party = mines.qualify(game.party_state)
    mines.collect_definitions(party)
    other = _attach(party, _adventure("other-").model_copy(update={"items": (_adventure("other-").items[2],)}))
    bow = "@mines/zq-bow"
    with pytest.raises(ValueError):
        other.effective_equipment.get(bow)
    assert _needs_ammunition(other, other._all_equipment.get(bow))
    assert not _needs_ammunition(other, load_equipment().get("dagger"))
    for command in (GrantItem(character_id=LEAD, item_id=bow), PurchaseEquipment(character_id=LEAD, item_ids=(bow,))):
        assert other.execute(command).rejections[0].code == "session.command.unknown_item"
    _play(other, EnterDungeon(dungeon_id="other-vault"), DropItems(character_id=LEAD, item_ids=(bow,)))
    tomb = _AdventureNames(other.adventure, "tomb")
    tomb.collect_definitions(other.party_state, other._town_state, other.adventure_state)
    assert not other.party_state.items
    assert [item.id for item in other.adventure_state.items] == ["@mines/zq-arrows", bow]
    other = load_game(save_game(other))
    _play(other, TakeTreasure(feature_id="pile", recipient_id=LEAD))
    assert other.member(LEAD).inventory.items[0].template.id == bow
    tomb.collect_definitions(other.party_state, other._town_state, other.adventure_state)
    assert not other.adventure_state.items
    assert other.party_state.items == party.items


def _secret_game(secret, *, companion=None, tactical=False):
    game = GameSession.new(build_party(), _adventure(), seed=1)
    if companion is not None:
        game.party.companions = [CompanionRecord(member_id=companion)]
        game.member(companion).spell_book = (secret,)
        if companion == MAGE:
            game.member(MAGE).memorized_spells = (MemorizedSpell(spell_id=secret),)
        game.ledger.attach(
            EffectDefinition(kind=secret),
            companion,
            clock=game.clock,
            registry=game.registry(),
            allocator=game.allocator,
        )
    else:
        _play(game, GrantItem(character_id=MAGE, item_id="spell_scroll_1", spell_ids=(secret,)))
        assert not game.member(MAGE).inventory.items[0].identified
    names = _AdventureNames(game.adventure, "mines")
    party = names.qualify(game.party_state)
    names.collect_definitions(party)
    return load_game(save_game(_attach(party, tactical=tactical)))


@pytest.mark.parametrize("source", ["scroll", "fighter", "magic-user", "tactical"])
def test_no_guess_reveals_a_hidden_spell(source):
    tactical = source == "tactical"
    companion = {"fighter": LEAD, "magic-user": MAGE}.get(source)
    left, right = (_secret_game(secret, companion=companion, tactical=tactical) for secret in ("zq-glow", "sleep"))
    assert GLOW in left._carried_spells and GLOW not in right._carried_spells
    assert GLOW not in player_view(left)["spell_names"]
    assert player_view(left) == player_view(right)

    def compare(command):
        first, second = left.execute(command), right.execute(command)
        assert observed(first) == observed(second)
        assert player_view(left) == player_view(right)
        return first

    assert compare(_cast()).rejections[0].code == "magic.cast.unknown_spell"
    assert compare(Rest(kind="night")).accepted
    prepare = PrepareSpells(character_id=MAGE, selections=(MemorizedSpell(spell_id=GLOW),))
    assert compare(prepare).rejections[0].code == "magic.memorize.unknown_spell"
    for guess in (GLOW, "@mines/nope"):
        result = compare(LearnSpell(character_id=MAGE, spell_id=guess))
        assert result.rejections[0].code == "magic.book.unknown_spell"
        assert result.rejections[0].params == {"spell": guess}
    assert not compare(GrantItem(character_id=MAGE, item_id="spell_scroll_1", spell_ids=(GLOW,))).accepted
    assert compare(RollRecruit()).accepted
    assert compare(EnterDungeon(dungeon_id="other-vault")).accepted
    if companion is not None:
        return
    assert compare(SpawnMonsters(template_id="ogre", count_fixed=1, distance_feet=30)).accepted
    if tactical:
        field = Battlefield(width=12, height=4, exits=("0,1:west", "0,2:west"))
        assert compare(SetBattlefield(battlefield=field, party_anchor=(2, 1), monster_anchor=(9, 1))).accepted
    assert compare(EngageBattle()).accepted
    if tactical:
        guess = DeclareTacticalRound(declarations=({"character_id": MAGE, "spell_id": GLOW},))
    else:
        guess = ResolveBattleRound(
            declarations=tuple(
                BattleDeclaration(character_id=member.id, action="hold")
                if member.id != MAGE
                else BattleDeclaration(
                    character_id=MAGE, action="cast", spell_id=GLOW, spell_mode="cast", target_id=LEAD
                )
                for member in left.party.members
            )
        )
    assert compare(guess).rejections[0].code == "magic.cast.unknown_spell"


def test_a_read_without_a_guess_uses_the_hidden_inscription_then_the_effect_names_the_spell():
    game = _secret_game("zq-glow")
    assert GLOW not in player_view(game)["spell_names"]
    _play(
        game,
        EnterDungeon(dungeon_id="other-vault"),
        UseItem(character_id=MAGE, item_id="magic-item-0001", targets=(LEAD,)),
    )
    assert game.ledger.active_on(LEAD, GLOW)
    assert player_view(game)["spell_names"][GLOW] == "Silver light"
    assert game.member(MAGE).inventory.items == []
    tomb = _AdventureNames(game.adventure, "tomb")
    tomb.collect_definitions(game.party_state)
    assert [spell.id for spell in game.party_state.spells] == [GLOW]
    game.ledger.release(game.ledger.active_on(LEAD, GLOW)[0].effect_id, game.registry())
    tomb.collect_definitions(game.party_state)
    assert not game.party_state.spells


def test_collecting_after_a_departure_with_no_local_names_leaves_the_live_state_alone():
    game = _secret_game("zq-glow")
    game.member(MAGE).inventory.items.clear()
    names = _AdventureNames(game.adventure, "tomb")
    party = names.qualify(game.party_state)
    names.collect_definitions(party)
    assert not party.spells
    assert [spell.id for spell in game.party_state.spells] == [GLOW]
    assert party.party is not game.party


def test_a_shown_spell_can_be_named_but_only_its_owner_can_prepare_it():
    game = _secret_game("zq-glow")
    game.member(MAGE).inventory.items[0].identified = True
    assert player_view(game)["spell_names"][GLOW] == "Silver light"
    assert game.execute(_cast()).rejections[0].code == "magic.cast.not_memorized"
    assert not game.execute(LearnSpell(character_id=MAGE, spell_id=GLOW)).accepted
    _play(game, RollRecruit(), Rest(kind="night"))
    view = player_view(game)
    assert all(GLOW not in member["learnable_spells"] for member in view["party"])
    assert all(GLOW not in option["starting_spell_ids"] for option in view["town_recruit"]["classes"])
    game.member(MAGE).spell_book = (GLOW,)
    assert GLOW in player_view(game)["party"][-1]["preparable_spells"]
    _play(game, PrepareSpells(character_id=MAGE, selections=(MemorizedSpell(spell_id=GLOW),)), _cast())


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
    "MonsterAbility": "tag name prose",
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
    "CompanionRecord": "member_id controller_id appears_as",
    "IdAllocator": "counters",
    "EffectDefinition": "duration_unit duration_dice tick stacking expiry condition params",
    "ActiveEffect": "effect_id target_ref state rule",
    "DeathRecord": "cause",
    "DefeatedMonsterRecord": "monster_id template_id outcome",
    "Expedition": "members treasure_baselines_cp",
    "_PartyDrop": "valuable_ids",
    "MemberRecord": "player_effect_ids refused_by town",
    "PartyState": "player_effect_ids death_records deprivation reputation last_prepared_sleep fallen needed",
    "PartyLocation": "kind dungeon_id facing town_id",
    "DoorState": "lock_observation wizard_lock_caster_id wizard_lock_pick_failures",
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
        "alerted_areas heard_areas concluded_by parked_player_effect_ids"
    ),
    "Applicant": "id candidate_id refused",
    "AbilityScoreRolls": "scores rolls dropped",
    "TownState": "departed_candidates",
    "SettingState": "towns regions",
    "Journey": "setting at town reckoned entered",
    "ChartNote": "reckoned at sites",
    "RegionState": "charted sites piles flags flag_rounds",
    "KnownSite": "dungeon_id name at",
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

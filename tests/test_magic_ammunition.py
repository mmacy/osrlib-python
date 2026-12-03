"""Firing enchanted arrows and crossbow bolts (issue #384).

The SRD's magic weapons table rolls arrows +1 and +2 and crossbow bolts +1 and +2, and its enchanted weapons rule says
"**Bonus:** Enchanted weapons specify a bonus that is applied to both attack rolls and damage rolls made with the
weapon." The SRD doesn't say which weapon fires which ammunition, how a stack is used up, or how a magic bow's bonus
combines with a magic arrow's. osrlib's readings, recorded in the adaptations register: each ammunition template's
`fired_by` lists the weapons that fire it, a shot with a magic bow and magic arrows takes both bonuses, each shot uses
up one unit whether it hits or misses, the last unit removes the stack, and fired ammunition isn't recovered.
"""

import pytest

from osrlib.core.abilities import AbilityScore
from osrlib.core.alignment import Alignment
from osrlib.core.character import Character
from osrlib.core.combat import (
    COMBAT_STREAM,
    AttackContext,
    attack_roll,
    check_immunity,
    damage_roll,
    damage_source_for,
    resolve_attack,
    validate_attack,
)
from osrlib.core.items import MagicItemInstance
from osrlib.core.monsters import MONSTER_SPAWN_STREAM, spawn_monster
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.data import load_classes, load_equipment, load_monsters

RULES = Ruleset()


def _fighter() -> Character:
    definition = load_classes().get("fighter")
    return Character(
        id="character-0001",
        name="Hild",
        class_id="fighter",
        race=definition.race,
        level=1,
        xp=0,
        scores={ability: 10 for ability in AbilityScore},
        alignment=Alignment.NEUTRAL,
        max_hp=8,
        current_hp=8,
    )


def _monster(template_id: str = "goblin", seed: int = 1):
    stream = RngStreams(master_seed=seed).get(MONSTER_SPAWN_STREAM)
    return spawn_monster(load_monsters().get(template_id), id=f"{template_id}-1", stream=stream)


def _stack(template_id: str, quantity: int = 5, instance_id: str = "magic-item-0001") -> MagicItemInstance:
    return MagicItemInstance(instance_id=instance_id, template_id=template_id, quantity=quantity)


def _bow_plus_1() -> MagicItemInstance:
    return MagicItemInstance(instance_id="magic-item-0009", template_id="bow_plus_1")


def _modifier(attack, ammunition, seed: int = 3) -> int:
    stream = RngStreams(master_seed=seed).get(COMBAT_STREAM)
    context = AttackContext(distance_feet=60, ammunition=ammunition)
    return attack_roll(_fighter(), _monster(), attack, context=context, ruleset=RULES, stream=stream).modifier


def _damage(attack, ammunition, seed: int = 3) -> int:
    stream = RngStreams(master_seed=seed).get(COMBAT_STREAM)
    context = AttackContext(distance_feet=60, ammunition=ammunition)
    return damage_roll(_fighter(), attack, context=context, ruleset=RULES, stream=stream, defender=_monster()).total


class TestTheKernel:
    def test_the_bonus_applies_to_the_attack_roll_and_the_damage(self):
        bow = load_equipment().get("long_bow")
        plain_hit, plain_damage = _modifier(bow, None), _damage(bow, None)
        for template_id, bonus in (("arrows_plus_1", 1), ("arrows_plus_2", 2)):
            assert _modifier(bow, _stack(template_id)) == plain_hit + bonus
            assert _damage(bow, _stack(template_id)) == plain_damage + bonus

    def test_a_magic_bow_and_magic_arrows_add_their_bonuses(self):
        bow = load_equipment().get("long_bow")
        assert _modifier(_bow_plus_1(), _stack("arrows_plus_2")) == _modifier(bow, None) + 3
        assert _damage(_bow_plus_1(), _stack("arrows_plus_2")) == _damage(bow, None) + 3

    def test_crossbow_bolts_fire_from_a_crossbow(self):
        crossbow = load_equipment().get("crossbow")
        assert (
            validate_attack(
                _fighter(),
                _monster(),
                crossbow,
                AttackContext(distance_feet=60, ammunition=_stack("crossbow_bolts_plus_2")),
                ruleset=RULES,
            )
            == []
        )
        assert _modifier(crossbow, _stack("crossbow_bolts_plus_2")) == _modifier(crossbow, None) + 2

    def test_a_shot_with_magic_arrows_is_a_magic_weapon(self):
        # The wight's page: "Only harmed by silver weapons or magic."
        bow = load_equipment().get("long_bow")
        fighter, wight = _fighter(), _monster("wight")
        plain = damage_source_for(fighter, bow, AttackContext(distance_feet=60))
        enchanted = damage_source_for(fighter, bow, AttackContext(distance_feet=60, ammunition=_stack("arrows_plus_1")))
        assert check_immunity(wight, plain, ruleset=RULES, attacker=fighter)
        assert enchanted.magical and "magic" in enchanted.keys
        assert not check_immunity(wight, enchanted, ruleset=RULES, attacker=fighter)

    @pytest.mark.parametrize(
        ("attack_id", "distance", "ammunition", "codes"),
        [
            ("sword", 5, "arrows_plus_1", ["combat.attack.no_launcher"]),
            (None, 5, "arrows_plus_1", ["combat.attack.no_launcher"]),
            ("dagger", 5, "arrows_plus_1", ["combat.attack.no_launcher"]),
            ("dagger", 20, "arrows_plus_1", ["combat.attack.wrong_ammunition"]),
            ("crossbow", 60, "arrows_plus_1", ["combat.attack.wrong_ammunition"]),
            ("long_bow", 60, "crossbow_bolts_plus_1", ["combat.attack.wrong_ammunition"]),
            ("sling", 60, "arrows_plus_2", ["combat.attack.wrong_ammunition"]),
            ("short_bow", 60, "arrows_plus_1", []),
        ],
    )
    def test_validate_attack_refuses_ammunition_the_weapon_does_not_fire(self, attack_id, distance, ammunition, codes):
        attack = load_equipment().get(attack_id) if attack_id is not None else None
        context = AttackContext(distance_feet=distance, ammunition=_stack(ammunition))
        assert [
            rejection.code for rejection in validate_attack(_fighter(), _monster(), attack, context, ruleset=RULES)
        ] == codes

    def test_a_spent_stack_is_refused(self):
        context = AttackContext(distance_feet=60, ammunition=_stack("arrows_plus_1", quantity=0))
        rejections = validate_attack(_fighter(), _monster(), load_equipment().get("long_bow"), context, ruleset=RULES)
        assert [(rejection.code, rejection.params) for rejection in rejections] == [
            ("combat.attack.ammunition_spent", {"attacker": "character-0001", "item": "magic-item-0001"})
        ]

    def test_the_wrong_weapon_is_named(self):
        context = AttackContext(distance_feet=60, ammunition=_stack("arrows_plus_1"))
        rejection = validate_attack(_fighter(), _monster(), load_equipment().get("crossbow"), context, ruleset=RULES)[0]
        assert rejection.params == {"attacker": "character-0001", "item": "magic-item-0001", "weapon": "crossbow"}

    @pytest.mark.parametrize("template_id", ["potion_of_healing", "sword_plus_1", "bow_plus_1"])
    def test_a_context_refuses_a_magic_item_that_is_not_ammunition(self, template_id):
        with pytest.raises(ValueError, match="isn't enchanted ammunition"):
            AttackContext(ammunition=MagicItemInstance(instance_id="magic-item-0002", template_id=template_id))

    @pytest.mark.parametrize(("attack_id", "quantity"), [("crossbow", 5), ("sword", 5), ("long_bow", 0)])
    def test_the_rolls_raise_before_they_draw(self, attack_id, quantity):
        attack = load_equipment().get(attack_id)
        context = AttackContext(distance_feet=60, ammunition=_stack("arrows_plus_1", quantity=quantity))
        for call in (
            lambda stream, goblin: resolve_attack(
                _fighter(), goblin, attack, context=context, ruleset=RULES, stream=stream
            ),
            lambda stream, goblin: attack_roll(
                _fighter(), goblin, attack, context=context, ruleset=RULES, stream=stream
            ),
            lambda stream, goblin: damage_roll(_fighter(), attack, context=context, ruleset=RULES, stream=stream),
        ):
            stream, goblin = RngStreams(master_seed=5).get(COMBAT_STREAM), _monster()
            before = (stream.export_state(), goblin.model_dump(mode="json"))
            with pytest.raises(ValueError, match="can't fire magic-item-0001"):
                call(stream, goblin)
            assert (stream.export_state(), goblin.model_dump(mode="json")) == before

    def test_the_kernel_does_not_use_up_the_stack(self):
        stack = _stack("arrows_plus_1", quantity=3)
        stream = RngStreams(master_seed=5).get(COMBAT_STREAM)
        context = AttackContext(distance_feet=60, ammunition=stack)
        resolve_attack(
            _fighter(), _monster(), load_equipment().get("long_bow"), context=context, ruleset=RULES, stream=stream
        )
        assert stack.quantity == 3 and not stack.identified

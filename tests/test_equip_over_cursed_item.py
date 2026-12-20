"""Equipping into an occupied slot goes through the checks that taking the worn item off makes (#824).

`EquipItem` of a shield while a shield is worn, or of body armour while body armour is worn, puts the worn item in the
pack. A worn item whose curse has been revealed can't come off (`items.curse.stuck`), so the equip is refused with the
rejection `validate_unequip` gives, by `validate_equip`, the `equip` kernel, and the command alike, and nothing changes.
When the worn item can come off, the swap releases its worn effects as `UnequipItem` does. Weapons, rings, and the
two-handed-weapon-and-shield clash displace nothing, so a revealed cursed item stays where it is for each of them.
"""

import json

import pytest

from crawl_fixtures import build_party
from osrlib.core.items import (
    CoinPurse,
    Coins,
    Inventory,
    ItemInstance,
    MagicItemInstance,
    equip,
    validate_equip,
    validate_unequip,
)
from osrlib.crawl import _items
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EquipItem, GrantCoins, GrantItem, IdentifyItem, PurchaseHealing, UnequipItem
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.crawl.events import ItemAcquiredEvent
from osrlib.crawl.session import GameSession
from osrlib.data import load_classes, load_equipment, load_magic_items
from osrlib.persistence import session_state

FIGHTER = "character-0001"


def town() -> GameSession:
    """The stock party in a town with a temple, with gold for *remove curse* in the fighter's purse."""
    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    temple = TownSpec(name="Startingdale", services=("temple",), travel_turns={"crypt": 1})
    game = GameSession.new(build_party(), Adventure(name="A", town=temple, dungeons=(crypt,)), seed=5)
    assert game.execute(GrantCoins(character_id=FIGHTER, coins=Coins(gp=1000))).accepted
    return game


def grant(game: GameSession, item_id: str) -> str:
    """Grant the item to the fighter and return the id a command names it by."""
    result = game.execute(GrantItem(character_id=FIGHTER, item_id=item_id))
    assert result.accepted, result.rejections
    (acquired,) = [event for event in result.events if isinstance(event, ItemAcquiredEvent)]
    return acquired.item_ids[0]


def wear(game: GameSession, item_id: str, *, revealed: bool = False) -> str:
    """Grant and equip the item, reveal its curse when asked, and return the id a command names it by."""
    named = grant(game, item_id)
    assert game.execute(EquipItem(character_id=FIGHTER, item_id=named)).accepted
    if revealed:
        assert game.execute(IdentifyItem(character_id=FIGHTER, item_id=named)).accepted
    return named


def fingerprint(game: GameSession) -> dict:
    """Everything a refused command must leave alone."""
    return {
        "state": json.loads(json.dumps(session_state(game))),
        "streams": {key: state.model_dump(mode="json") for key, state in game.streams.export_states().items()},
        "rounds": game.clock.rounds,
        "turns": game.clock.turns,
        "log": len(game.command_log),
    }


def codes(result) -> list[str]:
    return [rejection.code for rejection in result.rejections]


def refuse_equip(game: GameSession, item_id: str, expected: list[str]) -> None:
    """Send an `EquipItem` that the session refuses with `expected`, and check that nothing moved."""
    before = fingerprint(game)
    result = game.execute(EquipItem(character_id=FIGHTER, item_id=item_id))
    assert codes(result) == expected
    assert fingerprint(game) == before


def gear(game: GameSession) -> dict:
    """What the fighter holds, by instance id for a magic item and by catalog id for a mundane one."""
    inventory = game.member(FIGHTER).inventory

    def named(item):
        return item.instance_id if isinstance(item, MagicItemInstance) else item.template.id

    return {
        "armour": None if inventory.worn_armour is None else named(inventory.worn_armour),
        "shield": None if inventory.shield is None else named(inventory.shield),
        "wielded": [named(item) for item in inventory.wielded],
        "rings": [named(item) for item in inventory.rings],
        "pack": [named(item) for item in inventory.items],
    }


SLOTS = [
    pytest.param("cursed_shield_minus_2", ("shield_plus_1", "shield"), id="shield"),
    pytest.param("cursed_armour_minus_1", ("chainmail", "armour_plus_1"), id="armour"),
]
"""A cursed item that fills a slot, and what the fighter can try to put on over it, a mundane one and a magic one."""


def test_the_catalog_has_what_the_tests_assume():
    magic, equipment = load_magic_items(), load_equipment()
    for item_id in ("cursed_shield_minus_2", "cursed_armour_minus_1", "sword_minus_1_cursed", "ring_of_weakness"):
        assert magic.get(item_id).cursed
    for item_id in ("shield_plus_1", "armour_plus_1", "ring_of_regeneration"):
        assert not magic.get(item_id).cursed
    assert magic.get("cursed_shield_minus_2").base_item_id == "shield"
    assert [equipment.get(item_id).is_shield for item_id in ("shield",)] == [True]
    for item_id in ("chainmail", "dagger", "two_handed_sword"):
        assert equipment.get(item_id) is not None


class TestTheCommand:
    def test_a_revealed_cursed_shield_stays_when_another_shield_is_equipped(self):
        game = town()
        cursed = wear(game, "cursed_shield_minus_2", revealed=True)
        magic, mundane = grant(game, "shield_plus_1"), grant(game, "shield")
        control = game.execute(UnequipItem(character_id=FIGHTER, item_id=cursed))
        assert codes(control) == ["items.curse.stuck"]
        before = gear(game)
        for item_id in (magic, mundane):
            refuse_equip(game, item_id, ["items.curse.stuck"])
        assert gear(game) == before
        assert before["shield"] == cursed

    def test_a_revealed_cursed_suit_stays_when_another_suit_is_equipped(self):
        game = town()
        cursed = wear(game, "cursed_armour_minus_1", revealed=True)
        suits = [grant(game, "chainmail"), grant(game, "plate_mail")]
        control = game.execute(UnequipItem(character_id=FIGHTER, item_id=cursed))
        assert codes(control) == ["items.curse.stuck"]
        before = gear(game)
        for item_id in suits:
            refuse_equip(game, item_id, ["items.curse.stuck"])
        assert gear(game) == before
        assert before["armour"] == cursed

    @pytest.mark.parametrize(("cursed_id", "replacements"), SLOTS)
    def test_the_rejection_names_the_worn_item_as_unequip_does(self, cursed_id, replacements):
        game = town()
        cursed = wear(game, cursed_id, revealed=True)
        unequip = game.execute(UnequipItem(character_id=FIGHTER, item_id=cursed))
        result = game.execute(EquipItem(character_id=FIGHTER, item_id=grant(game, replacements[0])))
        assert (
            [(rejection.code, dict(rejection.params)) for rejection in result.rejections]
            == [(rejection.code, dict(rejection.params)) for rejection in unequip.rejections]
            == [("items.curse.stuck", {"item": cursed})]
        )

    @pytest.mark.parametrize(("cursed_id", "replacements"), SLOTS)
    def test_a_curse_that_is_not_revealed_does_not_stop_the_swap_as_it_does_not_stop_unequip(
        self, cursed_id, replacements
    ):
        game = town()
        cursed = wear(game, cursed_id)
        assert game.execute(UnequipItem(character_id=FIGHTER, item_id=cursed)).accepted
        assert game.execute(EquipItem(character_id=FIGHTER, item_id=cursed)).accepted
        replacement = grant(game, replacements[0])
        result = game.execute(EquipItem(character_id=FIGHTER, item_id=replacement))
        assert result.accepted, result.rejections
        held = gear(game)
        assert replacement in (held["shield"], held["armour"])
        assert cursed in held["pack"]
        (instance,) = [item for item in game.member(FIGHTER).inventory.items if isinstance(item, MagicItemInstance)]
        assert instance.instance_id == cursed
        assert not instance.identified and not instance.cursed_revealed

    @pytest.mark.parametrize(("cursed_id", "replacements"), SLOTS)
    def test_the_swap_works_once_remove_curse_frees_the_bearer(self, cursed_id, replacements):
        game = town()
        cursed = wear(game, cursed_id, revealed=True)
        replacement = grant(game, replacements[0])
        refuse_equip(game, replacement, ["items.curse.stuck"])
        assert game.execute(PurchaseHealing(character_id=FIGHTER, service="remove_curse")).accepted
        result = game.execute(EquipItem(character_id=FIGHTER, item_id=replacement))
        assert result.accepted, result.rejections
        assert cursed in gear(game)["pack"]

    @pytest.mark.parametrize(
        ("worn_id", "replacement"),
        [("shield_plus_1", "shield"), ("armour_plus_1", "chainmail"), ("shield_plus_1", "shield_plus_1")],
    )
    def test_the_swap_releases_the_worn_effects_of_the_item_it_displaces(self, monkeypatch, worn_id, replacement):
        """No built-in shield or suit has a worn effect, so the test records the release a worn effect would get."""
        game = town()
        worn = wear(game, worn_id)
        released: list[str] = []
        release = _items._release_instance_effects

        def releasing(session, instance):
            released.append(instance.instance_id)
            return release(session, instance)

        monkeypatch.setattr(_items, "_release_instance_effects", releasing)
        new = grant(game, replacement)
        result = game.execute(EquipItem(character_id=FIGHTER, item_id=new))
        assert result.accepted, result.rejections
        assert released == [worn]
        assert worn in gear(game)["pack"]

    def test_the_swap_clears_the_effect_ids_a_worn_item_recorded(self):
        game = town()
        worn = wear(game, "shield_plus_1")
        shield = game.member(FIGHTER).inventory.shield
        assert isinstance(shield, MagicItemInstance)
        shield.state = {"effect_ids": ("effect-9999",)}
        grant(game, "shield")
        assert game.execute(EquipItem(character_id=FIGHTER, item_id="shield")).accepted
        (displaced,) = [item for item in game.member(FIGHTER).inventory.items if isinstance(item, MagicItemInstance)]
        assert displaced.instance_id == worn
        assert "effect_ids" not in displaced.state

    def test_a_swap_over_a_mundane_item_releases_nothing(self, monkeypatch):
        game = town()
        wear(game, "shield")
        released: list[object] = []
        monkeypatch.setattr(_items, "_release_instance_effects", lambda session, instance: released.append(instance))
        new = grant(game, "shield_plus_1")
        assert game.execute(EquipItem(character_id=FIGHTER, item_id=new)).accepted
        assert released == []
        assert gear(game)["shield"] == new


def candidates(item_id: str) -> list[ItemInstance | MagicItemInstance]:
    """The instance a catalog id names, built by hand: a mundane item, or a magic shield or suit over its base."""
    catalog = load_magic_items()
    if item_id not in {template.id for template in catalog.items}:
        return [ItemInstance(template=load_equipment().get(item_id))]
    base = catalog.get(item_id).base_item_id or "chainmail"
    return [MagicItemInstance(instance_id="magic-item-9000", template_id=item_id, base_item_id=base)]


class TestTheJudgement:
    @pytest.mark.parametrize(("cursed_id", "replacements"), SLOTS)
    def test_validate_equip_reports_the_refusal_the_command_gives(self, cursed_id, replacements):
        game = town()
        cursed = wear(game, cursed_id, revealed=True)
        member = game.member(FIGHTER)
        (worn,) = [item for item in member.inventory.equipped_instances() if getattr(item, "instance_id", "") == cursed]
        expected = validate_unequip(member.inventory, worn)
        assert [(rejection.code, dict(rejection.params)) for rejection in expected] == [
            ("items.curse.stuck", {"item": cursed})
        ]
        for item_id in replacements:
            for instance in candidates(item_id):
                assert validate_equip(member.definition, instance, member.inventory) == expected

    def test_without_an_inventory_there_is_nothing_worn_to_judge(self):
        classes = load_classes()
        shield = ItemInstance(template=load_equipment().get("shield"))
        assert validate_equip(classes.get("fighter"), shield) == []

    def test_an_unrevealed_curse_is_no_refusal(self):
        game = town()
        wear(game, "cursed_shield_minus_2")
        member = game.member(FIGHTER)
        shield = ItemInstance(template=load_equipment().get("shield"))
        assert validate_equip(member.definition, shield, member.inventory) == []


class TestTheKernel:
    def test_equip_raises_and_changes_nothing_when_the_worn_item_cannot_come_off(self):
        game = town()
        wear(game, "cursed_shield_minus_2", revealed=True)
        member = game.member(FIGHTER)
        shield = ItemInstance(template=load_equipment().get("shield"))
        member.inventory.items.append(shield)
        before = member.inventory.model_dump(mode="json")
        with pytest.raises(ValueError, match="items.curse.stuck"):
            equip(member.inventory, member.definition, shield)
        assert member.inventory.model_dump(mode="json") == before
        assert any(item is shield for item in member.inventory.items)

    def test_equip_swaps_when_the_worn_item_can_come_off(self):
        inventory = Inventory(purse=CoinPurse(gp=0))
        fighter = load_classes().get("fighter")
        catalog = load_equipment()
        first, second = ItemInstance(template=catalog.get("chainmail")), ItemInstance(template=catalog.get("leather"))
        inventory.items.extend([first, second])
        equip(inventory, fighter, first)
        equip(inventory, fighter, second)
        assert inventory.worn_armour is second
        assert [item for item in inventory.items] == [first]


class TestSlotsThatDisplaceNothing:
    """`equip` appends a weapon, adds a ring, and refuses a two-handed weapon beside a shield, so no worn item moves."""

    def test_a_second_weapon_leaves_a_revealed_cursed_sword_wielded(self):
        game = town()
        cursed = wear(game, "sword_minus_1_cursed", revealed=True)
        grant(game, "dagger")
        result = game.execute(EquipItem(character_id=FIGHTER, item_id="dagger"))
        assert result.accepted, result.rejections
        assert gear(game)["wielded"] == [cursed, "dagger"]

    def test_a_third_ring_is_refused_and_the_worn_cursed_rings_stay(self):
        game = town()
        cursed = wear(game, "ring_of_weakness", revealed=True)
        other = wear(game, "ring_of_weakness", revealed=True)
        third = grant(game, "ring_of_regeneration")
        refuse_equip(game, third, ["items.ring.hands_full"])
        assert gear(game)["rings"] == [cursed, other]

    def test_a_two_handed_weapon_is_refused_beside_a_revealed_cursed_shield(self):
        game = town()
        cursed = wear(game, "cursed_shield_minus_2", revealed=True)
        grant(game, "two_handed_sword")
        refuse_equip(game, "two_handed_sword", ["items.equip.two_handed_with_shield"])
        assert gear(game)["shield"] == cursed

    def test_a_shield_is_refused_beside_a_two_handed_weapon_and_a_cursed_suit_stays(self):
        game = town()
        suit = wear(game, "cursed_armour_minus_1", revealed=True)
        wear(game, "two_handed_sword")
        grant(game, "shield")
        refuse_equip(game, "shield", ["items.equip.two_handed_with_shield"])
        assert gear(game)["armour"] == suit

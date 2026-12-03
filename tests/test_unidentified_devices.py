"""A use of an unidentified rod, staff, or wand that the device can't make does nothing (#635), and a device that
needs a monster group says so when a declaration names none (#641).

The OSE SRD's Magic Items page says "The most common way of identifying magic items is by trial and error". A use
of an unidentified device that its own checks would refuse is accepted, costs what a use costs, and reports
`items.device.unusable`. It spends no charge, and the device stays unidentified. A refusal that rests only on what the
players can see stays a refusal.
"""

import positions_fixtures as pf
from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.events import AttackRolledEvent, Visibility
from osrlib.core.items import MagicItemInstance
from osrlib.crawl.commands import UseItem
from osrlib.crawl.events import ItemUsedEvent

ROSTER = (pf.HILD, pf.WREN, pf.TAM)
DEVICE = "magic-item-9001"


def carrying(game, name: str, template_id: str, *, identified: bool = False, charges: int | None = 5):
    member = game.member(pf.named(game, name))
    device = MagicItemInstance(
        instance_id=DEVICE, template_id=template_id, charges_remaining=charges, identified=identified
    )
    member.inventory.items.append(device)
    return member.id, device


def in_battle(distance: int = 5):
    game = pf.battle(ROSTER, count=2, distance=distance, light=True)
    pf.hold_monsters(game)
    return game


def outcomes(events) -> list[str]:
    return [event.code for event in events if isinstance(event, ItemUsedEvent)]


def test_a_cleric_tries_an_unidentified_staff_of_striking_outside_a_battle():
    """In 2.19.0 this was refused with `items.use.battle_only`, which told the cleric it was a striking staff."""
    game = pf.session(1, ROSTER, light=True)
    tam, staff = carrying(game, "Tam", "staff_of_striking")
    before = game.clock.rounds

    result = game.execute(UseItem(character_id=tam, item_id=DEVICE))

    assert result.accepted
    assert outcomes(result.events) == ["items.device.unusable"]
    assert (staff.charges_remaining, staff.identified) == (5, False)
    assert game.clock.rounds == before + 1


def test_a_fighter_tries_an_unidentified_wand_outside_a_battle():
    game = pf.session(1, ROSTER, light=True)
    hild, wand = carrying(game, "Hild", "wand_of_cold")

    result = game.execute(UseItem(character_id=hild, item_id=DEVICE))

    assert outcomes(result.events) == ["items.device.unusable"]
    assert (wand.charges_remaining, wand.identified) == (5, False)


def test_an_unidentified_device_with_no_charges_left_does_nothing():
    game = pf.session(1, ROSTER, light=True)
    wren, wand = carrying(game, "Wren", "wand_of_cold", charges=0)

    result = game.execute(UseItem(character_id=wren, item_id=DEVICE))

    assert outcomes(result.events) == ["items.device.unusable"]
    assert (wand.charges_remaining, wand.identified) == (0, False)


def test_a_use_that_names_nothing_is_still_refused_at_no_cost():
    game = pf.session(1, ROSTER, light=True)
    tam, staff = carrying(game, "Tam", "staff_of_striking")
    state = pf.state_without_logs(game)

    result = game.execute(UseItem(character_id=tam, item_id=DEVICE, target_id="nobody"))

    assert [rejection.code for rejection in result.rejections] == ["items.use.unknown_target"]
    assert pf.state_without_logs(game) == state


def test_an_unidentified_staff_that_can_be_used_still_works():
    game = pf.session(1, ROSTER, light=True)
    tam, staff = carrying(game, "Tam", "staff_of_healing", charges=None)

    result = game.execute(UseItem(character_id=tam, item_id=DEVICE))

    assert outcomes(result.events) == ["items.device.activated"]
    assert staff.identified


def test_a_fighters_unidentified_wand_in_a_battle_does_nothing_and_takes_the_action():
    game = in_battle()
    hild, wand = carrying(game, "Hild", "wand_of_fire_balls")

    events = pf.play(game, pf.declare(hild, "use_item", item_id=DEVICE, target_group_id=pf.group_id(game)))

    assert outcomes(events) == ["items.device.unusable"]
    assert (wand.charges_remaining, wand.identified) == (5, False)
    assert not [event for event in events if event.code.startswith("magic.save") or event.code == "combat.damage"]


def test_an_unidentified_staff_of_striking_that_cant_reach_does_nothing():
    """The cleric stands behind the front rank. An identified staff would be refused with `not_in_front_rank`."""
    game = in_battle()
    tam, staff = carrying(game, "Tam", "staff_of_striking")
    assert tam not in game.view(Visibility.PLAYER).encounter.front_rank, (
        "precondition: the cleric stands behind the front rank"
    )

    events = pf.play(game, pf.declare(tam, "use_item", item_id=DEVICE, target_group_id=pf.group_id(game)))

    assert outcomes(events) == ["items.device.unusable"]
    assert pf.attacks_by(events, tam) == []
    assert (staff.charges_remaining, staff.identified) == (5, False)


def test_a_use_that_does_nothing_leaves_the_member_invisible():
    game = in_battle()
    hild, _ = carrying(game, "Hild", "staff_of_healing", charges=None)
    pf.attach(game, EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE, permanent=True), hild)

    events = pf.play(game, pf.declare(hild, "use_item", item_id=DEVICE))

    assert outcomes(events) == ["items.device.unusable"]
    assert has_condition(game.member(hild), Condition.INVISIBLE)


def test_an_unidentified_device_aimed_at_a_group_that_isnt_there_is_refused():
    game = in_battle()
    wren, _ = carrying(game, "Wren", "wand_of_cold")

    refused = pf.refused(game, pf.declare(wren, "use_item", item_id=DEVICE, target_group_id="group-9999"))

    assert refused == [("battle.declaration.unknown_group", {"character": wren})]


def test_an_identified_staff_of_striking_aimed_at_a_member_needs_a_group():
    """In 2.19.0 this got `battle.declaration.unknown_group`, the code for a group that left the fight (#641)."""
    game = in_battle()
    wren, staff = carrying(game, "Wren", "staff_of_striking", identified=True)
    hild = pf.named(game, "Hild")

    refused = pf.refused(game, pf.declare(wren, "use_item", item_id=DEVICE, targets=(hild,)))

    assert refused == [("battle.declaration.item_needs_group", {"character": wren, "item": DEVICE})]
    assert staff.charges_remaining == 5


def test_an_identified_area_wand_with_no_group_needs_a_group():
    game = in_battle()
    wren, _ = carrying(game, "Wren", "wand_of_cold", identified=True)

    refused = pf.refused(game, pf.declare(wren, "use_item", item_id=DEVICE))

    assert refused == [("battle.declaration.item_needs_group", {"character": wren, "item": DEVICE})]


def test_an_identified_device_aimed_at_a_group_that_isnt_there_keeps_its_code():
    game = in_battle()
    wren, _ = carrying(game, "Wren", "wand_of_cold", identified=True)

    refused = pf.refused(game, pf.declare(wren, "use_item", item_id=DEVICE, target_group_id="group-9999"))

    assert refused == [("battle.declaration.unknown_group", {"character": wren})]


def test_an_unidentified_staff_of_striking_aimed_at_a_member_does_nothing():
    game = in_battle()
    wren, staff = carrying(game, "Wren", "staff_of_striking")
    hild = pf.named(game, "Hild")

    events = pf.play(game, pf.declare(wren, "use_item", item_id=DEVICE, targets=(hild,)))

    assert outcomes(events) == ["items.device.unusable"]
    assert not [event for event in events if isinstance(event, AttackRolledEvent) and event.attacker_id == wren]
    assert (staff.charges_remaining, staff.identified) == (5, False)

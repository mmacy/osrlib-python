"""The commands that drop, give, take, equip, and unequip items.

A drop during an encounter and a battle's `give_item` declaration use the same checks and moves as these commands.
"""

from collections.abc import Mapping
from typing import Any

from osrlib.core.combat import incapacitated
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import Event
from osrlib.core.items import (
    Coins,
    ItemInstance,
    MagicItemInstance,
    ValuableInstance,
    _goods_name_fields,
    _is_body_armour_instance,
    _is_shield_instance,
    equip,
    unequip,
    validate_equip,
    validate_unequip,
)
from osrlib.core.validation import Rejection
from osrlib.crawl._hauling import _DENOMINATIONS, _add_to_pile, _record_drop
from osrlib.crawl._light import _burning_torches, _carry_lantern_lights, _douse_dropped_lanterns, _lanterns_carried
from osrlib.crawl._magic_items import _attach_worn_item_effects, _release_instance_effects
from osrlib.crawl._party_members import _consume_item, _find_item, _grant_mundane, _member_able, _remove_instance
from osrlib.crawl.commands import DropItems, EquipItem, GiveItems, SessionMode, TakeItems, UnequipItem
from osrlib.crawl.dungeon import DroppedItem, DropPile
from osrlib.crawl.events import ItemsDroppedEvent, ItemsGivenEvent, ItemsTakenEvent
from osrlib.crawl.party import _member_valuation_cp
from osrlib.data import load_equipment


def _handle_drop_items(session, command: DropItems) -> tuple[list[Rejection], list[Event]]:
    if session.mode is SessionMode.ENCOUNTER:
        from osrlib.crawl import encounter as encounter_module

        return encounter_module._handle_drop_during_encounter(session, command)
    member, rejections = _member_able(session, command.character_id, afraid_may_act=True)
    if rejections:
        return rejections, []
    rejections = _validate_carried(member, command.item_ids, command.coins)
    if rejections:
        return rejections, []
    events = _apply_drop(session, member, command, to_pile=True)
    return [], events


def _validate_carried(
    member, item_ids: tuple[str, ...], coins: Coins, *, burning: Mapping[str, int] | None = None
) -> list[Rejection]:
    """Guard the item/coin handout shared by drop, give, and take.

    The command must name at least one item or one coin, so a hand-over always moves something. The member must
    carry every named item and coin, and no revealed cursed item may leave its bearer.

    The instance id of a magic item or a valuable identifies one object, so a command
    that lists it twice requests something the member doesn't carry: the object leaves
    on the first listing, and nothing is left for the second.

    `burning` counts lights that the command can take as items although no item is left for them, keyed by catalog
    id: a take counts the burning torches in a helpless member's hand as torches.
    """
    if not item_ids and coins.total_coins == 0:
        return [Rejection(code="exploration.item.nothing_named", params={"character": member.id})]
    counts: dict[str, int] = {}
    named_instances: set[str] = set()
    for item_id in item_ids:
        magic = member.inventory.magic_item(item_id)
        if magic is not None and magic.cursed_revealed:
            # A revealed cursed item stays with its bearer until *remove curse*.
            return [Rejection(code="items.curse.stuck", params={"item": item_id})]
        if magic is not None or any(valuable.instance_id == item_id for valuable in member.inventory.valuables):
            if item_id in named_instances:
                return [Rejection(code="exploration.item.not_carried", params={"item": item_id})]
            named_instances.add(item_id)
            continue
        counts[item_id] = counts.get(item_id, 0) + 1
    for item_id, needed in counts.items():
        held = (burning or {}).get(item_id, 0) + sum(
            instance.quantity
            for instance in member.inventory.all_instances()
            if not isinstance(instance, MagicItemInstance) and instance.template.id == item_id
        )
        if held < needed:
            return [Rejection(code="exploration.item.not_carried", params={"item": item_id})]
    purse = member.inventory.purse
    for denomination in ("pp", "gp", "ep", "sp", "cp"):
        if getattr(coins, denomination) > getattr(purse, denomination):
            return [Rejection(code="exploration.item.not_carried", params={"item": denomination})]
    return []


def _handle_give_items(session, command: GiveItems) -> tuple[list[Rejection], list[Event]]:
    giver, rejections = _member_able(session, command.character_id)
    if rejections:
        return rejections, []
    if command.recipient_id == command.character_id:
        return [Rejection(code="exploration.give.same_member", params={"character": command.character_id})], []
    recipient, rejections = _member_able(session, command.recipient_id)
    if rejections:
        return rejections, []
    burning = {"torch": len(_burning_torches(session, giver.id))}
    rejections = _validate_carried(giver, command.item_ids, command.coins, burning=burning)
    if rejections:
        return rejections, []
    events = _apply_give(session, giver, recipient, command.item_ids, command.coins)
    if session.mode is SessionMode.ENCOUNTER:
        from osrlib.crawl import encounter as encounter_module

        events.extend(encounter_module._pass_round(session))
    return [], events


def _take_rejections(session, taker_id: str, source_id: str) -> tuple[Any, Any, list[Rejection]]:
    """The checks [`TakeItems`][osrlib.crawl.commands.TakeItems] makes of its two members, before the goods.

    `_handle_take_items` asks this for its one pair. The player view's `PlayerView.take_items_rejections` combines the
    same two checks, one answer for each taker and one for each source, so the view and the command can't disagree. The
    taker must be a party member who can act. The source must be a party member who passes `_take_source_rejection`. A
    taker named as their own source, who can act by then, doesn't. The call reads state and takes no draw.

    Returns:
        `(taker, source, [])` when both members pass, else `(None, None, rejections)`.
    """
    taker, rejections = _member_able(session, taker_id)
    if rejections:
        return None, None, rejections
    try:
        source = session.member(source_id)
    except ValueError:
        return None, None, [Rejection(code="session.command.unknown_member", params={"character": source_id})]
    refused = _take_source_rejection(source)
    if refused is not None:
        return None, None, [refused]
    return taker, source, []


def _take_source_rejection(source) -> Rejection | None:
    """Why nobody can take goods from `source` now, or `None` when they're dead, paralysed, or asleep.

    A petrified member's equipment is stone with them. A member who can act gives with `GiveItems` instead. The call
    reads the member and takes no draw.
    """
    if has_condition(source, Condition.PETRIFIED):
        return Rejection(code="exploration.take.source_petrified", params={"character": source.id})
    if not incapacitated(source):
        return Rejection(code="exploration.take.source_able", params={"character": source.id})
    return None


def _handle_take_items(session, command: TakeItems) -> tuple[list[Rejection], list[Event]]:
    taker, source, rejections = _take_rejections(session, command.character_id, command.from_id)
    if rejections:
        return rejections, []
    burning = {"torch": len(_burning_torches(session, source.id))}
    rejections = _validate_carried(source, command.item_ids, command.coins, burning=burning)
    if rejections:
        return rejections, []
    events = _apply_give(session, source, taker, command.item_ids, command.coins, taken=True)
    if session.mode is SessionMode.ENCOUNTER:
        from osrlib.crawl import encounter as encounter_module

        events.extend(encounter_module._pass_round(session))
    return [], events


def _apply_give(
    session,
    giver,
    recipient,
    item_ids: tuple[str, ...],
    coins: Coins,
    *,
    taken: bool = False,
    keeps_rest: bool = False,
) -> list[Event]:
    """Move the named goods and coins from giver to recipient, and take no time.

    [`GiveItems`][osrlib.crawl.commands.GiveItems], [`TakeItems`][osrlib.crawl.commands.TakeItems], and a battle's
    `give_item` declaration hand goods over through this, after their checks have passed. A given magic item
    releases any worn effects first, then arrives unequipped in the recipient's pack. Mundane items merge into a like
    stack, and coins move purse to purse. The closing event is an `ItemsGivenEvent`, or with `taken` an
    `ItemsTakenEvent` whose `character_id` is the recipient, who took the goods from a helpless giver.

    A lit torch is a light on its bearer, because lighting a torch uses the item up, and a burning lantern is a light
    that the lantern holds. Which of them a `"torch"` or a `"lantern"` in `item_ids` names depends on who chooses:

    - With `taken`, the taker reaches for what burns. Each `"torch"` takes one of the giver's burning torches while
      they hold one, because a burning torch is in the hand, and an unlit torch from the pack after that. Each
      `"lantern"` takes a burning lantern while the giver has one, and an unlit one after that.
    - Otherwise the giver chooses and keeps their light. Each `"torch"` gives an unlit torch from the pack while they
      have one, and the burning one in the hand after that. Each `"lantern"` gives an unlit spare first, and a member
      with two burning lanterns who gives one keeps the older light.

    A light that leaves moves to the recipient with the time it has left. The event's `lit_item_ids` lists each torch
    and lantern that arrived burning.

    During a delve, what the coins and valuables are worth moves from the giver's treasure baseline to the
    recipient's, up to the giver's baseline, through `session._move_treasure_baseline`. With `keeps_rest`, for a
    leaving member who hands over only what the adventure depends on and takes the rest away, what the giver still
    carries afterwards counts against their baseline first, and only the part it can't cover moves.
    """
    events: list[Event] = []
    given: list = []
    lit: list[str] = []
    lanterns_before = _lanterns_carried(giver)
    burning_torches = _burning_torches(session, giver.id)
    for item_id in item_ids:
        if item_id == "torch" and burning_torches and (taken or _find_item(giver, "torch") is None):
            burning_torches.pop().target_ref = recipient.id
            given.append(load_equipment().get("torch"))
            lit.append("torch")
            continue
        magic = giver.inventory.magic_item(item_id)
        if magic is not None:
            events.extend(_release_instance_effects(session, magic))
            _remove_instance(giver, magic)
            recipient.inventory.items.append(magic)
            given.append(magic)
            continue
        valuable = next(
            (candidate for candidate in giver.inventory.valuables if candidate.instance_id == item_id), None
        )
        if valuable is not None:
            giver.inventory.valuables.remove(valuable)
            recipient.inventory.valuables.append(valuable)
            given.append(valuable)
            continue
        # The giver's instance brings its template across: no catalog
        # resolution, so an adventure-bundled item hands over like any other. One
        # lookup takes it and returns what was taken, so nothing can shift between.
        carried = _consume_item(giver, item_id)
        if not isinstance(carried, ItemInstance):  # unreachable: magic left through the branch above
            raise ValueError(f"{giver.name} does not carry {item_id!r}")
        _grant_mundane(recipient, carried.template)
        given.append(carried)
    giver_purse = giver.inventory.purse
    recipient_purse = recipient.inventory.purse
    for denomination in ("pp", "gp", "ep", "sp", "cp"):
        moved = getattr(coins, denomination)
        setattr(giver_purse, denomination, getattr(giver_purse, denomination) - moved)
        setattr(recipient_purse, denomination, getattr(recipient_purse, denomination) + moved)
    # What the giver brought on the delve moves with the treasure, before anything they found.
    from osrlib.crawl import session as session_module

    given_cp = coins.value_cp + sum(item.value_gp * 100 for item in given if isinstance(item, ValuableInstance))
    kept_cp = session_module._member_valuation_cp(giver) if keeps_rest else None
    session_module._move_treasure_baseline(session, giver.id, recipient.id, given_cp, kept_cp=kept_cp)
    lanterns_left = lanterns_before - _lanterns_carried(giver)
    lit.extend(["lantern"] * _carry_lantern_lights(session, giver, recipient, lanterns_left, burning_first=taken))
    names = _goods_name_fields(given)
    if taken:
        events.append(
            ItemsTakenEvent(
                character_id=recipient.id,
                from_id=giver.id,
                item_ids=tuple(item_ids),
                lit_item_ids=tuple(lit),
                coins_gp_value=coins.value_gp,
                coins=coins,
                **names,
            )
        )
    else:
        events.append(
            ItemsGivenEvent(
                character_id=giver.id,
                recipient_id=recipient.id,
                item_ids=tuple(item_ids),
                lit_item_ids=tuple(lit),
                coins_gp_value=coins.value_gp,
                coins=coins,
                **names,
            )
        )
    return events


def _apply_drop(session, member, command: DropItems, *, to_pile: bool, keeps_rest: bool = False) -> list[Event]:
    """Move the goods to the pile on the current cell or hex, or scatter them during a chase.

    A dropped lantern that was burning goes out. The member chooses what to drop, so an unlit spare lantern goes
    before a burning one, as in a give.
    """
    lanterns_before = _lanterns_carried(member)
    goods = DropPile(coins=command.coins)
    events: list[Event] = []
    dropped: list = []
    for item_id in command.item_ids:
        magic = member.inventory.magic_item(item_id)
        if magic is not None:
            events.extend(_release_instance_effects(session, magic))
            _remove_instance(member, magic)
            goods.magic_items.append(magic)
            dropped.append(magic)
            continue
        valuable = next(
            (candidate for candidate in member.inventory.valuables if candidate.instance_id == item_id), None
        )
        if valuable is not None:
            member.inventory.valuables.remove(valuable)
            goods.valuables.append(valuable)
            dropped.append(valuable)
            continue
        carried = _consume_item(member, item_id)
        if isinstance(carried, ItemInstance):
            dropped.append(carried)
            if to_pile:
                session._define_dropped(carried.template)
        existing = next((entry for entry in goods.items if entry.item_id == item_id), None)
        if existing is None:
            goods.items.append(DroppedItem(item_id=item_id, quantity=1))
        else:
            existing.quantity += 1
    purse = member.inventory.purse
    for denomination in _DENOMINATIONS:
        setattr(purse, denomination, getattr(purse, denomination) - getattr(command.coins, denomination))
    if to_pile:
        kept_cp = _member_valuation_cp(member) if keeps_rest else 0
        _record_drop(session, member.id, goods, kept_cp=kept_cp)
        _add_to_pile(session, goods)
    return [
        *events,
        ItemsDroppedEvent(
            character_id=member.id,
            item_ids=tuple(command.item_ids),
            coins_gp_value=command.coins.value_gp,
            coins=command.coins,
            **_goods_name_fields(dropped),
        ),
        *_douse_dropped_lanterns(session, member, lanterns_before - _lanterns_carried(member)),
    ]


def _handle_equip_item(session, command: EquipItem) -> tuple[list[Rejection], list[Event]]:
    member, rejections = _member_able(session, command.character_id)
    if rejections:
        return rejections, []
    instance = next(
        (
            candidate
            for candidate in member.inventory.items
            if (
                candidate.instance_id == command.item_id
                if isinstance(candidate, MagicItemInstance)
                else candidate.template.id == command.item_id
            )
        ),
        None,
    )
    if instance is None:
        return [Rejection(code="exploration.item.not_carried", params={"item": command.item_id})], []
    definition = member.definition
    equip_rejections = validate_equip(definition, instance, member.inventory)
    if equip_rejections:
        return equip_rejections, []
    # A shield or a suit goes into a slot that holds one item: the worn one goes back to the pack as `UnequipItem` puts
    # it there, releasing its worn effects first. `validate_equip` has refused the swap when it can't come off.
    displaced = _displaced_item(member.inventory, instance)
    events: list[Event] = []
    if isinstance(displaced, MagicItemInstance):
        events.extend(_release_instance_effects(session, displaced))
    equip(member.inventory, definition, instance)
    if isinstance(instance, MagicItemInstance):
        events.extend(_attach_worn_item_effects(session, member, instance))
    return [], events


def _displaced_item(inventory, instance: ItemInstance | MagicItemInstance) -> ItemInstance | MagicItemInstance | None:
    """The worn item that equipping `instance` sends back to the pack: the shield or suit it replaces, or `None`."""
    if _is_shield_instance(instance):
        return inventory.shield
    if _is_body_armour_instance(instance):
        return inventory.worn_armour
    return None


def _handle_unequip_item(session, command: UnequipItem) -> tuple[list[Rejection], list[Event]]:
    member, rejections = _member_able(session, command.character_id)
    if rejections:
        return rejections, []
    inventory = member.inventory
    instance = next(
        (
            candidate
            for candidate in inventory.equipped_instances()
            if (
                candidate.instance_id == command.item_id
                if isinstance(candidate, MagicItemInstance)
                else candidate.template.id == command.item_id
            )
        ),
        None,
    )
    if instance is None:
        return [Rejection(code="exploration.item.not_equipped", params={"item": command.item_id})], []
    unequip_rejections = validate_unequip(inventory, instance)
    if unequip_rejections:
        return unequip_rejections, []
    events: list[Event] = []
    if isinstance(instance, MagicItemInstance):
        events.extend(_release_instance_effects(session, instance))
    unequip(inventory, instance)
    return [], events

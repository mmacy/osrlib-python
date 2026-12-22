"""Readying a carried weapon or shield in a fight, osrlib's ruling where the SRD has no rule for changing weapons.

[`ReadyItem`][osrlib.crawl.commands.ReadyItem] in an encounter, a battle's `ready_item` declaration, and a tactical
battle's `ready_item` action all judge a readying with `_ready_rejections` and carry it out with `_ready`, so the three
can't disagree. The player view's `EncounterView.ready_items` and the tactical preview's `ready_item` options list the
items `_readyable_ids` gives and judge each one with the same check.

Readying gives what [`EquipItem`][osrlib.crawl.commands.EquipItem] gives while exploring, with the same class checks of
[`validate_equip`][osrlib.core.items.validate_equip] and the same worn effects, except that it first puts away what
the item would displace or conflict with: a shield puts away the shield already worn and every wielded two-handed
weapon, and a two-handed weapon puts away the shield. Each goes back to the pack in the same action, through what
[`UnequipItem`][osrlib.crawl.commands.UnequipItem] does. Neither equip command is legal in a fight,
so a refusal would leave a fighter with a sword and shield no way to draw a bow. Readying takes no draw on any stream.
"""

from typing import NamedTuple

from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import Event
from osrlib.core.items import (
    AmmunitionTemplate,
    ArmourTemplate,
    GearTemplate,
    ItemInstance,
    MagicItemCategory,
    MagicItemInstance,
    WeaponQuality,
    WeaponTemplate,
    _item_name_fields,
    _magic_base_item_id,
    _wielded_qualities,
    equip,
    magic_item_template,
    unequip,
    validate_equip,
    validate_unequip,
)
from osrlib.core.validation import Rejection
from osrlib.crawl._magic_items import _attach_worn_item_effects, _release_instance_effects
from osrlib.crawl._party_members import _member_able
from osrlib.crawl.commands import ReadyItem
from osrlib.crawl.events import ItemReadiedEvent

_READYABLE_MAGIC = frozenset(
    {MagicItemCategory.SWORD, MagicItemCategory.WEAPON, MagicItemCategory.STAFF, MagicItemCategory.ARMOUR}
)
"""The magic item categories whose items can be readied when the mundane item underneath is a weapon or a shield."""


class _Readying(NamedTuple):
    """The judgement of a readying: the item from the pack, the equipped items it puts away first, and the refusals."""

    instance: ItemInstance | MagicItemInstance | None
    """The item to ready, the object itself in the member's pack, or `None` when the pack has nothing by the id."""
    put_away: tuple[ItemInstance | MagicItemInstance, ...]
    """The equipped items that go back to the pack first, in the order they go: the shield for a two-handed weapon, or
    for a shield the shield already worn and then every wielded two-handed weapon, in the order they were equipped.
    Empty when nothing conflicts,
    and when the checks refuse the item before they reach the conflict. It's filled whatever the later checks say,
    so a refusal of a conflicting item that can't come off still names that item here."""
    rejections: list[Rejection]
    """Every reason the session refuses the readying. Empty when it accepts it."""

    @property
    def put_away_ids(self) -> tuple[str, ...]:
        """The ids of the items in `put_away`, as a command would name them."""
        return tuple(_item_id(item) for item in self.put_away)


def _item_id(instance: ItemInstance | MagicItemInstance) -> str:
    """The id a command names an item by: a magic item's instance id, or a mundane item's catalog id."""
    return instance.instance_id if isinstance(instance, MagicItemInstance) else instance.template.id


def _readyable(instance: ItemInstance | MagicItemInstance) -> bool:
    """Whether the item is one that a fight lets a member ready: a weapon, gear with a combat use, or a shield.

    An enchanted weapon, a magic staff, and a magic shield count by the mundane item underneath them, which the
    player view names an unidentified one by, so the answer never tells the players more than the view does. Armour,
    a ring, a wand, a rod, and a miscellaneous magic item don't count, and neither does anything that `validate_equip`
    calls not equippable.
    """
    if isinstance(instance, MagicItemInstance):
        if magic_item_template(instance).category not in _READYABLE_MAGIC:
            return False
        base_id = _magic_base_item_id(instance)
        if base_id is None:
            return False
        from osrlib.data import load_equipment

        base = load_equipment().get(base_id)
        return (isinstance(base, WeaponTemplate) and not isinstance(base, AmmunitionTemplate)) or (
            isinstance(base, ArmourTemplate) and base.is_shield
        )
    template = instance.template
    if isinstance(template, ArmourTemplate):
        return template.is_shield
    if isinstance(template, WeaponTemplate):
        return True
    return isinstance(template, GearTemplate) and template.combat is not None


def _is_shield(instance: ItemInstance | MagicItemInstance) -> bool:
    """Whether a readyable item is a shield, mundane or magic, rather than a weapon."""
    if isinstance(instance, MagicItemInstance):
        return magic_item_template(instance).category is MagicItemCategory.ARMOUR
    return isinstance(instance.template, ArmourTemplate)


def _two_handed(instance: ItemInstance | MagicItemInstance) -> bool:
    """Whether an item needs both hands, by its own qualities or those of the mundane item underneath."""
    return WeaponQuality.TWO_HANDED in _wielded_qualities(instance)


def _pack_item(member, item_id: str | None) -> ItemInstance | MagicItemInstance | None:
    """The item in the member's pack that `item_id` names, found as `EquipItem` finds it, or `None`."""
    if item_id is None:
        return None
    return next(
        (
            candidate
            for candidate in member.inventory.items
            if (
                candidate.instance_id == item_id
                if isinstance(candidate, MagicItemInstance)
                else candidate.template.id == item_id
            )
        ),
        None,
    )


def _ready_rejections(member, item_id: str | None) -> _Readying:
    """Judge a readying of the item `item_id` names by `member`, after the checks of whether the member can act.

    The checks, in order:

    1. `exploration.item.not_carried` when nothing by that id is in the member's pack, as for `EquipItem`. An item the
       member already has equipped isn't in the pack, so it gets this code too.
    2. `items.equip.not_equippable` for an item that `validate_equip` calls not equippable, such as a potion, a scroll,
       ammunition, or gear with no combat use, and `items.ready.not_weapon_or_shield` for any other item that isn't a
       weapon, gear with a combat use, or a shield (see `_readyable`), such as armour or a ring. Both have the id as
       `item`.
    3. The class checks of `validate_equip`, made as if the items the readying puts away were in the pack already.
       So a member never gets `items.equip.two_handed_with_shield`. The items put away are the shield for a
       two-handed weapon, and for a shield the shield already worn and then every wielded two-handed weapon.
    4. The rejection of `validate_unequip` for each item the readying puts away, `items.curse.stuck` for one whose
       curse has been revealed. A curse that hasn't been revealed doesn't stop the item going back to the pack, as it
       doesn't stop an `UnequipItem`.

    The call reads state, changes nothing, and takes no draw.

    The items the readying would put away are worked out once the item passes the first two checks, so the judgement
    names them whatever the later checks say. They follow from the item's base and the member's equipped items, which
    the player view shows, so naming them reveals nothing the view masks.

    Returns:
        The judgement. It's accepted when its `rejections` is empty.
    """
    instance = _pack_item(member, item_id)
    if instance is None:
        return _Readying(None, (), [Rejection(code="exploration.item.not_carried", params={"item": item_id or ""})])
    definition = member.definition
    if not _readyable(instance):
        unequippable = [
            rejection
            for rejection in validate_equip(definition, instance)
            if rejection.code == "items.equip.not_equippable"
        ]
        refused = unequippable or [
            Rejection(code="items.ready.not_weapon_or_shield", params={"item": _item_id(instance)})
        ]
        return _Readying(instance, (), refused)
    inventory = member.inventory
    put_away: tuple[ItemInstance | MagicItemInstance, ...] = ()
    if _is_shield(instance):
        # The shield already worn comes off first, then each two-handed weapon, so the shield slot is empty for `equip`.
        worn = () if inventory.shield is None else (inventory.shield,)
        put_away = (*worn, *(wielded for wielded in inventory.wielded if _two_handed(wielded)))
    elif _two_handed(instance) and inventory.shield is not None:
        put_away = (inventory.shield,)
    # The class checks read what is equipped, so they run on the inventory as the put-away leaves it.
    cleared = inventory.model_copy(
        update={
            "shield": None if any(item is inventory.shield for item in put_away) else inventory.shield,
            "wielded": [wielded for wielded in inventory.wielded if not any(item is wielded for item in put_away)],
        }
    )
    rejections = validate_equip(definition, instance, cleared)
    if not rejections:
        for item in put_away:
            rejections = validate_unequip(inventory, item)
            if rejections:
                break
    return _Readying(instance, put_away, rejections)


def _ready(session, member, readying: _Readying) -> list[Event]:
    """Carry out an accepted readying, one whose `rejections` is empty, and return its events. It takes no draw.

    Each item the readying puts away goes back to the pack as `UnequipItem` puts it there, releasing a magic item's
    worn effects first. The readied item is then equipped as `EquipItem` equips it, attaching a magic item's worn
    effects. An `ItemReadiedEvent` closes the events.
    """
    instance = readying.instance
    if instance is None or readying.rejections:
        raise ValueError("only an accepted readying can be carried out")
    events: list[Event] = []
    inventory = member.inventory
    for item in readying.put_away:
        if isinstance(item, MagicItemInstance):
            events.extend(_release_instance_effects(session, item))
        unequip(inventory, item)
    equip(inventory, member.definition, instance)
    if isinstance(instance, MagicItemInstance):
        events.extend(_attach_worn_item_effects(session, member, instance))
    events.append(
        ItemReadiedEvent(
            character_id=member.id,
            item_id=_item_id(instance),
            put_away_ids=readying.put_away_ids,
            **_item_name_fields([instance, *readying.put_away]),
        )
    )
    return events


def _readyable_ids(member) -> list[str]:
    """The ids of the items in the member's pack that a fight lets them ready, in pack order, each id once.

    They're the items `_readyable` accepts: weapons, gear with a combat use, and shields, mundane or magic, whether or
    not the member's class may use them. A mundane stack is listed by its catalog id.
    """
    ids: list[str] = []
    for instance in member.inventory.items:
        item_id = _item_id(instance)
        if _readyable(instance) and item_id not in ids:
            ids.append(item_id)
    return ids


def _ready_item_rejections(session, character_id: str, item_id: str) -> tuple[_Readying | None, list[Rejection]]:
    """The checks [`ReadyItem`][osrlib.crawl.commands.ReadyItem] makes, as a `(judgement, rejections)` pair.

    The checks depend on the session's mode, and every mode ends with `_ready_rejections`:

    - In `encounter`, the member has to be able to act (see `_member_able`).
    - In `battle`, which accepts the command only with the ruleset's `readying_takes_action` off, the member has to be
      a declarer, so `_member_able` refuses a member who isn't. A confused member gets
      `session.command.member_confused`, because the free readying would come before the round's confusion roll. The
      checks of a `ready_item` declaration from the member follow, from `battle._judge_declaration`, so the command
      and the declaration get the same rejections for any other declarer, each with the member's id as `character`.
    - In `tactical`, which also accepts the command only with the flag off, a round has to be open
      (`tactical.round.not_open`), and the member has to pass the actor and turn checks that a
      [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction] takes, which pass exactly for a member in
      [`TacticalView.acting`][osrlib.crawl.views.TacticalView.acting]. A confused member who hasn't made the round's
      saving throw gets `session.command.member_confused`, and the checks of a `ready_item` action from the member
      that don't read the turn's phase or a declared cast follow, from `battle._validate_declaration`.

    `_handle_ready_item` asks this for its one item, and the player view's `EncounterView.ready_items` for each item
    in each member's pack, so the view and the command can't disagree. The judgement is `None` only when the checks
    refuse the command before they reach the item. The call reads state and takes no draw.
    """
    from osrlib.crawl.commands import SessionMode

    if session.mode is SessionMode.BATTLE:
        return _battle_rejections(session, character_id, item_id)
    if session.mode is SessionMode.TACTICAL:
        return _tactical_rejections(session, character_id, item_id)
    member, rejections = _member_able(session, character_id)
    if member is None:
        try:
            member = session.member(character_id)
        except ValueError:
            return None, rejections
    readying = _ready_rejections(member, item_id)
    return readying, rejections or readying.rejections


def _confused_rejection(member) -> list[Rejection]:
    """`session.command.member_confused` for a confused member, whom a free readying in a battle can't wait for."""
    if has_condition(member, Condition.CONFUSED):
        return [Rejection(code="session.command.member_confused", params={"character": member.id})]
    return []


def _battle_rejections(session, character_id: str, item_id: str) -> tuple[_Readying | None, list[Rejection]]:
    """The checks of a `ReadyItem` sent between the rounds of an abstract battle (see `_ready_item_rejections`)."""
    from osrlib.crawl import battle
    from osrlib.crawl.commands import BattleDeclaration

    member, rejections = _member_able(session, character_id)
    if member is None:
        try:
            member = session.member(character_id)
        except ValueError:
            return None, rejections
        return _ready_rejections(member, item_id), rejections
    readying = _ready_rejections(member, item_id)
    confused = _confused_rejection(member)
    if confused:
        return readying, confused
    declaration = BattleDeclaration(character_id=member.id, action="ready_item", item_id=item_id)
    judged = battle._judge_declaration(session, declaration, member, battle._placement(session))
    return readying, list(judged.rejections)


def _tactical_rejections(session, character_id: str, item_id: str) -> tuple[_Readying | None, list[Rejection]]:
    """The checks of a `ReadyItem` sent during a tactical battle (see `_ready_item_rejections`)."""
    from osrlib.crawl import battle
    from osrlib.crawl._tactical_battle import _grid
    from osrlib.crawl._tactical_turns import _actor_rejection, _turn_rejection
    from osrlib.crawl.commands import BattleDeclaration

    grid = _grid(session)
    if grid is None or grid.round is None:
        return None, [Rejection(code="tactical.round.not_open")]
    refused = _actor_rejection(session, grid, character_id) or _turn_rejection(session, grid, character_id)
    if refused is not None:
        return None, [refused]
    member = session.member(character_id)
    readying = _ready_rejections(member, item_id)
    if battle._by_table(session, member):
        return readying, _confused_rejection(member)
    declaration = BattleDeclaration(character_id=member.id, action="ready_item", item_id=item_id)
    return readying, battle._validate_declaration(session, declaration, member)


def _handle_ready_item(session, command: ReadyItem) -> tuple[list[Rejection], list[Event]]:
    readying, rejections = _ready_item_rejections(session, command.character_id, command.item_id)
    if rejections or readying is None:
        return rejections, []
    from osrlib.crawl import encounter as encounter_module
    from osrlib.crawl.commands import SessionMode

    events = _ready(session, session.member(command.character_id), readying)
    if session.mode is SessionMode.ENCOUNTER and session.ruleset.readying_takes_action:
        # A readying that takes the member's action takes the encounter round, as a `UseItem` does. A free one
        # passes no time, and in a battle it's legal only when it's free.
        events.extend(encounter_module._pass_round(session))
    return [], events

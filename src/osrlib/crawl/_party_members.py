"""The party member or creature a command names, and the helpers that find, take, add, and remove a member's items."""

from typing import Any

from osrlib.core._params import _flag_param
from osrlib.core.combat import incapacitated
from osrlib.core.effects import Condition, _movement_pct_param, has_condition
from osrlib.core.items import (
    ItemInstance,
    ItemTemplate,
    MagicItemInstance,
    ValuableInstance,
    _max_load_coins,
    _movement_bands,
    _remove_by_identity,
    tracked_weight_coins,
)
from osrlib.core.ruleset import EncumbranceMode
from osrlib.core.validation import Rejection
from osrlib.crawl.party import MAX_PARTY_MEMBERS


def _afraid(creature) -> bool:
    """Whether a creature is in the grip of fear and must flee, for the party's members and the monsters alike.

    The OSE SRD's *cause fear* "Causes a target within 120’ to flee for the duration", and its wand of fear's
    creatures "will flee from the wielder of the wand at maximum speed". It's the `afraid` condition, from any
    source: a spell, a device, or a referee's [`SetMemberCondition`][osrlib.crawl.commands.SetMemberCondition]. A
    monster that is afraid breaks away from its group and runs (see `battle._shaken`). A party member is a player's
    character, so the fear limits what the player can order instead: in a battle only a retreat, and in an encounter
    no command that the member carries out. The call reads state and takes no draw.
    """
    return has_condition(creature, Condition.AFRAID)


def _party_full(session) -> Rejection | None:
    """The refusal of a command that would add a member to a party already at `MAX_PARTY_MEMBERS`, or `None`.

    Each handler that calls `session._join_party` asks this among its refusals, before its first draw. The dead count,
    because they're still in the party.
    """
    members = len(session.party.members)
    if members < MAX_PARTY_MEMBERS:
        return None
    return Rejection(code="party.full", params={"members": members, "limit": MAX_PARTY_MEMBERS})


def _member_able(session, character_id: str, *, afraid_may_act: bool = False) -> tuple[Any, list[Rejection]]:
    """Return the party member a command names to act, or the reason they can't, as a `(member, rejections)` pair.

    Every command that names a member to act, or to take something into their hands, asks this, so the commands and
    the player view's rejection maps share one test. The checks, in order:

    1. `session.command.unknown_member` for an id that names no party member.
    2. `session.command.member_incapacitated` for a member who is dead, paralysed, petrified, or asleep.
    3. Outside a battle, `session.command.member_confused` for a confused member. The OSE SRD's Confusion page says
       its subjects "become unable to control their actions", so a confused member can't be told to do anything. In
       a battle the behaviour table chooses a confused member's action instead.
    4. While an encounter is open and no battle is, `session.command.member_afraid` for a member who is afraid (see
       `_afraid`), because the member is fleeing. In a battle the fear limits the member's declaration instead, and
       while exploring there is nothing to flee from, so the fear limits nothing. A command that a fleeing member
       still carries out passes `afraid_may_act=True` to skip this check: [`DropItems`][osrlib.crawl.commands.DropItems]
       does, because the OSE SRD's Evasion and Pursuit page tells of "treasure dropped by fleeing characters".
    5. While an encounter is open and no battle is, `session.command.member_deserting` for a retainer who is
       deserting while a player character stands (see `_peril._flees_service`), because the retainer is fleeing. In a
       battle the desertion limits the retainer's declaration instead, and with no encounter open the retainer
       leaves the party. `afraid_may_act` doesn't skip this check, because a deserter keeps what they carry.

    Each rejection has the member's id as `character`. Checks 2 to 5 are `_member_unable` for the session's moment.
    While a player view is being built, the answer comes from the session's `_MemberFacts` after the first time.
    The call reads state and takes no draw.
    """
    facts = session._member_facts
    if facts is None:
        return _read_member_able(session, character_id, afraid_may_act)
    key = (character_id, afraid_may_act)
    known = facts.able.get(key)
    if known is None:
        member, rejections = _read_member_able(session, character_id, afraid_may_act)
        known = facts.able[key] = (member, tuple(rejections))
    return known[0], list(known[1])


def _read_member_able(session, character_id: str, afraid_may_act: bool) -> tuple[Any, list[Rejection]]:
    """Work out `_member_able`'s answer from the session."""
    from osrlib.crawl import _peril

    try:
        member = session.member(character_id)
    except ValueError:
        return None, [Rejection(code="session.command.unknown_member", params={"character": character_id})]
    refused = _member_unable(
        member,
        in_battle=session.battle is not None,
        in_encounter=session.encounter is not None,
        afraid_may_act=afraid_may_act,
        deserting=_peril._flees_service(session, character_id),
    )
    if refused is not None:
        return None, [refused]
    return member, []


def _member_unable(
    member, *, in_battle: bool, in_encounter: bool, afraid_may_act: bool = False, deserting: bool = False
) -> Rejection | None:
    """Return why a party member can't be told to act at a moment, or `None` when they can.

    These are checks 2 to 5 of `_member_able`, for a moment given as whether a battle and an encounter are open
    (a battle is always inside an encounter). `_member_able` passes the session's own moment. A view flag that
    describes a command legal only at another moment passes that moment, so the flag reads the command's own test:
    `SuppliesView.light_reserve_usable` passes the moment of town and exploring, where `LightSource` is legal.
    `afraid_may_act` skips the fear check, as `_member_able` describes. `deserting` says the member is a retainer
    who is deserting, which the member's sheet doesn't record, so the caller reads it from the party's records. The
    call reads the member and takes no draw.
    """
    params = {"character": member.id}
    if incapacitated(member):
        return Rejection(code="session.command.member_incapacitated", params=params)
    if not in_battle and has_condition(member, Condition.CONFUSED):
        return Rejection(code="session.command.member_confused", params=params)
    if not in_battle and in_encounter and not afraid_may_act and _afraid(member):
        return Rejection(code="session.command.member_afraid", params=params)
    if not in_battle and in_encounter and deserting:
        return Rejection(code="session.command.member_deserting", params=params)
    return None


def _weakened_rejection(member) -> Rejection | None:
    """The refusal of a class ability for a member weakened by *raise dead*, or `None` when the member isn't weakened.

    The OSE SRD's Raise Dead page says the subject "cannot attack, cast spells, or use other class abilities" until
    the weakness ends. Attacking, casting, and turning undead have codes of their own. A thief skill that the member
    chooses to use, picking a lock, finding or removing a treasure trap, and hiding in shadows, gets
    `session.command.member_weakened`, with the member's id as `character`. The call reads the member and takes no
    draw.
    """
    if has_condition(member, Condition.WEAKENED):
        return Rejection(code="session.command.member_weakened", params={"character": member.id})
    return None


_WEAKENED_PCT = 50
"""The share of their rate, in percent, that a `weakened` member moves at: the OSE SRD's Raise Dead page says the
subject will "move at half the normal rate"."""


def _movement_pct(session, member) -> int:
    """The percentage of their rate that a member's state lets them move at: 100, or less while something slows them.

    The `weakened` condition halves it, whatever set it: *raise dead*, or a referee's `SetMemberCondition`. An effect
    can also slow its bearer with a `movement_multiplier_pct` param, as *raise dead*'s weakness has 50. The smallest
    of these counts, because two slowing effects don't slow the member twice. The call reads the member and the
    ledger and takes no draw.
    """
    percentages = [
        value
        for effect in session.ledger.active_on(member.id)
        if (value := _movement_pct_param(effect.definition.params)) is not None
    ]
    if has_condition(member, Condition.WEAKENED):
        percentages.append(_WEAKENED_PCT)
    return min(percentages, default=100)


def _slowed_rate(session, member, rate: int) -> int:
    """A movement rate for the member's load, slowed by what slows the member, rounded down at each step.

    The steps come in one order everywhere: first the load sets `rate`, then the member's slowing effects take it to
    `_movement_pct` percent, as *raise dead*'s weakness halves it, then a member two or more days into the worse of
    their food and water tracks moves at half that under the `deprivation_penalties` flag. *Haste*'s doubling comes
    last, and the caller applies it, to a member alone or, for a party or a group that moves as one, only when all of
    them are hasted. The call reads state and takes no draw.
    """
    rate = rate * _movement_pct(session, member) // 100
    if session.ruleset.deprivation_penalties:
        state = session.deprivation.get(member.id)
        if state is not None and state.worst >= 2:
            rate //= 2
    return rate


def _member_movement_rate(session, member) -> int:
    """How far a party member moves in one exploration turn, in feet: their rate for their load, slowed.

    It's [`Character.movement_rate`][osrlib.core.character.Character.movement_rate] under the session's ruleset,
    slowed as `_slowed_rate` says, before any *haste*. A member who can't carry heavy items and carries a heavy load
    (see `_over_heavy_limit`) can't move, so the rate is 0, as it is past the maximum load. The party's exploration
    and running rates, a member's encounter rate in a battle, an NPC adventurer group's running rate, the check of an
    `Evade`, and the player view's `MemberView.movement_rate_feet` all read this, so they agree.
    """
    if _over_heavy_limit(session, member):
        return 0
    return _slowed_rate(session, member, member.movement_rate(session.ruleset))


def _cannot_carry_heavy(session, member) -> bool:
    """Whether the member is barred from carrying heavy items, as the subject of *raise dead* is.

    The OSE SRD's Raise Dead page says its subject "cannot carry heavy items" until two full weeks of bed rest. It's
    the `weakened` condition, whatever set it, or an effect with the `cannot_carry_heavy` param, as *raise dead*'s
    weakness has, so the condition limits the load as it halves the rate (see `_movement_pct`). The call reads the
    member and the ledger and takes no draw.
    """
    return has_condition(member, Condition.WEAKENED) or any(
        _flag_param(effect.definition.params, "cannot_carry_heavy") for effect in session.ledger.active_on(member.id)
    )


def _heavy_limit_coins(session, member) -> int | None:
    """The most weight a member who can't carry heavy items carries and still moves under detailed encumbrance.

    osrlib reads "heavy" as a load in the detailed table's heaviest band, "Up to 1,600 coins", so the limit is the top
    of the band before it, 800 coins, raised as every band is by worn gauntlets of ogre power. None for a member who
    can carry heavy items, and under the other options, which have no weight bands.
    """
    mode = session.ruleset.encumbrance
    if mode is not EncumbranceMode.DETAILED or not _cannot_carry_heavy(session, member):
        return None
    return _movement_bands(member.inventory, mode)[-2][0]


def _load_limit_coins(session, member) -> int | None:
    """The most weight the member can carry and still move, in coins, or None with encumbrance off.

    It's the maximum load, lowered for a member who can't carry heavy items under detailed encumbrance (see
    `_heavy_limit_coins`). The player view's `EncumbranceView.max_load_coins` and the haul spreader read it.
    """
    mode = session.ruleset.encumbrance
    if mode is EncumbranceMode.NONE:
        return None
    limit = _max_load_coins(member.inventory, mode)
    heavy = _heavy_limit_coins(session, member)
    return limit if heavy is None else min(limit, heavy)


def _over_heavy_limit(session, member) -> bool:
    """Whether a member who can't carry heavy items carries a heavy load, so can't move.

    The OSE SRD's encumbrance rules measure what a character carries as a load, and "Characters carrying more than
    this cannot move" is their mechanism, so osrlib reads "cannot carry heavy items" as a lower limit on the load.
    Under basic encumbrance, a member the referee judges to be "carrying a significant amount of treasure" (the
    `carrying_treasure` flag) is over it. Under detailed encumbrance, a load past `_heavy_limit_coins` is. With
    encumbrance off, nothing is. The call reads state and takes no draw.
    """
    mode = session.ruleset.encumbrance
    if mode is EncumbranceMode.NONE or not _cannot_carry_heavy(session, member):
        return False
    if mode is EncumbranceMode.BASIC:
        return member.carrying_treasure
    limit = _heavy_limit_coins(session, member)
    return limit is not None and tracked_weight_coins(member.inventory, mode) > limit


def _living_member(session, character_id: str) -> Any:
    """Return the party member with `character_id` when they are alive, else `None`.

    A check of a member's class that comes before `_member_able` asks this, because a class is a permanent fact and
    a sleeping fighter can no more cast or turn undead than an awake one. It answers `None` for an id that names no
    party member and for a dead member, so those keep the refusals that `_member_able` gives them: a class refusal
    says nothing true about someone who isn't there or who has died. A paralysed, petrified, or sleeping member
    counts as alive. The call reads state and takes no draw.
    """
    try:
        member = session.member(character_id)
    except ValueError:
        return None
    return None if has_condition(member, Condition.DEAD) else member


def _actable_target(session, target_id: str) -> tuple[Any, Any]:
    """Return the creature with `target_id` that the party can act on now, and its encounter group.

    A command can name as a target only a party member, in any state, or a creature in a group of the open encounter
    that hasn't fled: the members in [`PlayerView.party`][osrlib.crawl.views.PlayerView.party], and the creatures
    in [`EncounterGroupView.members`][osrlib.crawl.views.EncounterGroupView.members] of a group whose `fled` is
    false. A monster or an NPC adventurer
    of an encounter that has ended, a monster of a group that fled, and a monster spawned into no encounter stay in
    `session.registry()`, but this returns `(None, None)` for them, as it does for an id that matches nothing, so
    a command's refusal reveals nothing about a creature the party can't see.

    Returns:
        `(member, None)` for a party member, `(creature, group)` for a creature of the open encounter, and
            `(None, None)` for any other id. The call reads state and takes no draw.
    """
    for member in session.party.members:
        if member.id == target_id:
            return member, None
    if session.encounter is None:
        return None, None
    group = next((group for group in session.encounter.groups if target_id in group.monster_ids), None)
    creature = session.registry().get(target_id) if group is not None and not group.fled else None
    return (creature, group) if creature is not None else (None, None)


def _spell_target(session, target_id: str) -> tuple[Any, Any]:
    """Return the creature with `target_id` that a spell or a scroll can name, and its encounter group.

    This is `_actable_target` without the dead creatures of the encounter, because a spell can't name a dead enemy.
    A party member counts in any state, so *raise dead* and *stone to flesh* can name a dead or petrified member.
    `CastSpell`, a scroll read with `UseItem`, and a battle's `cast` and scroll declarations use this lookup, and
    each refuses with `magic.cast.unknown_target` any id for which it returns `(None, None)`.
    """
    creature, group = _actable_target(session, target_id)
    if group is not None and has_condition(creature, Condition.DEAD):
        return None, None
    return creature, group


def _spell_cell(session, target_ref: str) -> str | None:
    """Return `target_ref` when it names a cell a spell or a scroll can be aimed at, or None when it doesn't.

    That's a cell of the level the party stands on, in the canonical form
    [`cell_ref`][osrlib.crawl.dungeon.cell_ref] builds. A reference that doesn't parse, names no cell of the
    adventure, or names a cell of another level or another dungeon gives None, and so does every reference while the
    party isn't in a dungeon. `CastSpell`, a scroll read with `UseItem`, and a battle's `cast` and scroll
    declarations use this check, and each refuses with `magic.cast.unknown_target` any reference for which it
    returns None. Which cells of the party's level are in reach is left open, so any cell of the level passes. The
    call reads state and takes no draw.
    """
    from osrlib.crawl._feature_handles import _parse_cell_location

    location = session.dungeon_state.location
    if location.kind != "dungeon":
        return None
    parsed = _parse_cell_location(session, target_ref)
    if parsed is None or parsed[:2] != (location.dungeon_id, location.level_number):
        return None
    return target_ref


def _named_spell_target(
    session, target_ref: str, *, in_battle: bool, caster_id: str | None = None, by_npc: bool = False
) -> tuple[Any, Any, Rejection | None]:
    """Resolve one target a spell or a scroll names, as a `(target, group, rejection)` triple.

    A `door:` reference resolves outside a battle, to the canonical reference of the door it names, when
    `_doors._spell_door` finds that door on a side of the party's cell. A `cell:` reference resolves to itself when
    `_spell_cell` accepts it, and any other id to the creature `_spell_target` returns, with its encounter group. A
    reference or id that neither accepts gets `magic.cast.unknown_target`. A creature with the `invisible` condition
    can be refused too:

    - With `in_battle`, for a battle's `cast` and scroll declarations, an invisible creature other than the caster
      gets `battle.declaration.invisible_target`: a monster, an NPC adventurer, or another member. The caster, whose
      id is `caster_id`, can name themself while invisible, because a caster doesn't have to see themself to touch
      themself. For a party member's declaration, a creature of a group that the living members can't see isn't refused
      for its invisibility, because the player view shows no conditions for such a group (see
      `battle._invisible_to_party`). An NPC adventurer's cast, `by_npc`, is refused for any invisible target.
    - Without it, for `CastSpell` and a scroll read with `UseItem`, an invisible monster or NPC adventurer of the
      open encounter gets `magic.cast.invisible_target`. An invisible party member is still a target. `CastSpell`
      is never legal while an encounter is open, so only a scroll read can get this code.

    A dead creature of the encounter gets `magic.cast.unknown_target` from `_spell_target` before the visibility
    check, so its invisibility is never reported.

    Each rejection has the reference or id as `target`. The target and group are None when there's a rejection, and
    the group is None for a cell or a party member. The call reads state and takes no draw.
    """
    if target_ref.startswith("door:"):
        from osrlib.crawl._doors import _spell_door

        # A battle names creatures and groups, so a door is a target only outside one.
        found = None if in_battle else _spell_door(session, target_ref)
        if found is None:
            return None, None, Rejection(code="magic.cast.unknown_target", params={"target": target_ref})
        return found[1], None, None
    if target_ref.startswith("cell:"):
        if _spell_cell(session, target_ref) is None:
            return None, None, Rejection(code="magic.cast.unknown_target", params={"target": target_ref})
        return target_ref, None, None
    creature, group = _spell_target(session, target_ref)
    if creature is None:
        return None, None, Rejection(code="magic.cast.unknown_target", params={"target": target_ref})
    if has_condition(creature, Condition.INVISIBLE):
        # The player view shows that the group has an invisible member, in `visible_conditions` and
        # `condition_counts`, and a party member's conditions. A refusal tells the players which member it is.
        if in_battle:
            from osrlib.crawl.battle import _invisible_to_party

            if creature.id == caster_id or (not by_npc and not _invisible_to_party(session, creature, group)):
                return creature, group, None
            return None, None, Rejection(code="battle.declaration.invisible_target", params={"target": target_ref})
        if group is not None:
            return None, None, Rejection(code="magic.cast.invisible_target", params={"target": target_ref})
    return creature, group, None


def _consume_item(member, item_id: str, quantity: int = 1) -> ItemInstance | MagicItemInstance | None:
    """Take units of a carried item and return the instance they came from.

    The lookup is
    [`Inventory.carried_item`][osrlib.core.items.Inventory.carried_item], which searches
    everything the member carries, mundane and magic alike. A `has_item` gate checks
    with the same lookup, so the engine can take as a toll any item that satisfies
    the gate. A stack spent to zero leaves the inventory, and a larger stack goes down
    by the quantity taken.

    Args:
        member (osrlib.core.character.Character): The carrier.
        item_id: The catalog id to take.
        quantity: How many units.

    Returns:
        The instance the units came from, or `None` when the member carries no
        such item or too few of it (in which case nothing is taken).
    """
    instance = member.inventory.carried_item(item_id)
    if instance is None or instance.quantity < quantity:
        return None
    _take_units(member, instance, quantity)
    return instance


def _take_units(member, instance: ItemInstance | MagicItemInstance, quantity: int) -> None:
    """Take a known number of available units from the selected stack, removing it when spent."""
    if instance.quantity == quantity:
        _remove_instance(member, instance)
    else:
        instance.quantity -= quantity


def _find_item(member, item_id: str):
    """The mundane-item lookup: presence checks for standard equipment.

    Narrower than
    [`Inventory.carried_item`][osrlib.core.items.Inventory.carried_item] on
    purpose. A torch to light, a tinder box to strike it with, and thieves' tools
    to pick a lock with are mundane equipment by definition, and a caller that
    goes on to read `instance.template` needs the mundane instance this returns.
    Anything that finds an item in order to *take* one uses the wider lookup, so
    a found item is always one that can be taken.
    """
    for instance in member.inventory.all_instances():
        if not isinstance(instance, MagicItemInstance) and instance.template.id == item_id:
            return instance
    return None


def _remove_instance(member, instance: ItemInstance | MagicItemInstance) -> None:
    """Take one instance out of wherever it is carried: pack, hands, slot, or ring."""
    inventory = member.inventory
    if any(existing is instance for existing in inventory.items):
        _remove_by_identity(inventory.items, instance)
    elif any(existing is instance for existing in inventory.wielded):
        _remove_by_identity(inventory.wielded, instance)
    elif isinstance(instance, MagicItemInstance) and any(existing is instance for existing in inventory.rings):
        _remove_by_identity(inventory.rings, instance)
    elif inventory.worn_armour is instance:
        inventory.worn_armour = None
    elif inventory.shield is instance:
        inventory.shield = None


def _held_item(member, item_id: str) -> ItemInstance | MagicItemInstance | ValuableInstance | None:
    """Return what a member carries under the id an item event lists it by, or `None`.

    A magic item's or a valuable's instance id identifies that item, and any other id is a mundane item's catalog id,
    which names the member's first stack of it.
    """
    inventory = member.inventory
    magic = inventory.magic_item(item_id)
    if magic is not None:
        return magic
    valuable = next((piece for piece in inventory.valuables if piece.instance_id == item_id), None)
    if valuable is not None:
        return valuable
    carried = inventory.carried_item(item_id)
    return carried if isinstance(carried, ItemInstance) else None


def _consumed_item_id(instance) -> str:
    """What a consumption reports: a magic item's instance id, else the catalog id.

    A player-visible event never includes an unidentified item's true identity, so
    the event for a consumed magic item contains only its session-scoped instance id.
    """
    return instance.instance_id if isinstance(instance, MagicItemInstance) else instance.template.id


def _grant_mundane(member, template: ItemTemplate, quantity: int = 1) -> None:
    """Add a mundane equipment item to a member's pack, merging with any like stack."""
    existing = next(
        (
            instance
            for instance in member.inventory.items
            if not isinstance(instance, MagicItemInstance) and instance.template.id == template.id
        ),
        None,
    )
    if existing is not None:
        existing.quantity += quantity
    else:
        member.inventory.items.append(ItemInstance(template=template, quantity=quantity))

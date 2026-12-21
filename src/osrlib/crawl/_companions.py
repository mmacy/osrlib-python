"""Companions from an adventure: the commands that bring one in, take one out, and pass one between players (#799).

An adventure lists the people who can join the party in `Adventure.characters`. `JoinParty` builds one and adds them
as a companion, `LeaveParty` takes them out through the one path every departure takes, and `TakeControl` lets the
players settle who runs a companion a player controls. The module also holds the rule for the events the players
don't see about a companion the referee controls, beside `osrlib.crawl._stated_hit_points`, which holds the list of
the members whose sheets the players see.
"""

from collections.abc import Iterable

from osrlib.core.character import Character
from osrlib.core.combat import incapacitated
from osrlib.core.events import (
    Event,
    LevelDrainedEvent,
    SpellBookUpdatedEvent,
    SpellForgottenEvent,
    SpellsMemorizedEvent,
    Visibility,
)
from osrlib.core.items import (
    ArmourTemplate,
    Coins,
    ItemInstance,
    MagicItemInstance,
    WeaponTemplate,
    _goods_name_fields,
    equip,
    validate_equip,
)
from osrlib.core.npc import NPC_PARTY_STREAM, generate_npc_adventurer
from osrlib.core.validation import Rejection
from osrlib.crawl import _control
from osrlib.crawl._party_members import _grant_mundane
from osrlib.crawl._stated_hit_points import _referee_companion_ids
from osrlib.crawl.commands import JoinParty, LeaveParty, TakeControl
from osrlib.crawl.events import (
    CharacterLeveledUpEvent,
    ItemAcquiredEvent,
    ItemsGivenEvent,
    ItemsRemovedEvent,
    MemberAddedEvent,
    XpAwardedEvent,
)
from osrlib.crawl.party import MemberKind, MemberLeaveReason, Party, _stands

__all__ = []


# ---------------------------------------------------------------------------- joining


def _outfit(character: Character, item_ids: Iterable[str], equipment) -> None:
    """Give a new character the gear an adventure lists for them, and put on what they can wear and wield.

    Each id adds one lot of the item, so a second listing of an id adds a second lot. The character then wears each
    suit of armour and each shield, and takes in hand each weapon, that their class and their hands allow, in the
    order the ids are listed, and carries the rest. The caller has checked every id against `equipment`.
    """
    listed = list(item_ids)
    for item_id in listed:
        template = equipment.get(item_id)
        _grant_mundane(character, template, getattr(template, "lot_size", 1))
    definition = character.definition
    for item_id in dict.fromkeys(listed):
        instance = next(
            (
                held
                for held in character.inventory.items
                if isinstance(held, ItemInstance) and held.template.id == item_id
            ),
            None,
        )
        if instance is None or not isinstance(instance.template, ArmourTemplate | WeaponTemplate):
            continue
        if not validate_equip(definition, instance, character.inventory):
            equip(character.inventory, definition, instance)


def _companion_controller(session) -> str | None:
    """Who controls a companion who joins now, under the ruleset's `companion_control`.

    `referee` gives `None`. `player` gives the first living player character in marching order, then the first
    player character at all, whose player is still at the table, and `None` when the party has none.
    """
    if session.ruleset.companion_control != "player":
        return None
    party: Party = session.party
    player_characters = [
        member_id
        for member_id in (_control._member_id(member) for member in party.members)
        if party.kind_of(member_id) is MemberKind.PLAYER_CHARACTER
    ]
    living = {member.id for member in party.living_members()}
    for member_id in player_characters:
        if member_id in living:
            return member_id
    return player_characters[0] if player_characters else None


def _handle_join_party(session, command: JoinParty) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl import session as session_module

    character_ref = command.character_ref
    try:
        spec = session.adventure.character(character_ref)
    except ValueError:
        return [Rejection(code="party.join.unknown_character", params={"character_ref": character_ref})], []
    joined = session.joined_characters.get(character_ref)
    if joined is not None:
        return [
            Rejection(code="party.join.already_joined", params={"character_ref": character_ref, "character": joined})
        ], []
    # Every refusal comes before the stream is fetched, so a refused command creates no stream and makes no draw.
    member = generate_npc_adventurer(
        spec.class_id,
        spec.level,
        stream=session.streams.get(NPC_PARTY_STREAM),
        alignment=spec.alignment,
        name=spec.name,
        scores=None if spec.scores is None else dict(spec.scores),
        kit=spec.item_ids is None,
    )
    if spec.item_ids is not None:
        _outfit(member, spec.item_ids, session.effective_equipment)
    if spec.hit_points is not None:
        # A character refuses an assignment that leaves `current_hp` above `max_hp`, so the order matters.
        member.current_hp = min(member.current_hp, spec.hit_points)
        member.max_hp = spec.hit_points
        member.current_hp = spec.hit_points
    # The controller is chosen from the party as it was before the companion joined.
    controller_id = _companion_controller(session)
    member_id = _control._member_id(session_module._join_party(session, member))
    _control._join_as_companion(session.party, member_id, controller_id=controller_id, xp_share_pct=spec.xp_share_pct)
    session.joined_characters[character_ref] = member_id
    joined_event: Event = MemberAddedEvent(
        character_id=member_id,
        name=member.name,
        class_id=member.class_id,
        level=member.level,
        kind=MemberKind.COMPANION,
        controller_id=controller_id,
        shown_class_id=None if controller_id is not None else (spec.appears_as or member.class_id),
    )
    return [], [joined_event]


# ---------------------------------------------------------------------------- leaving


def _hand_over_party_goods(session, giver: Character, recipient: Character) -> list[Event]:
    """Move what a leaving companion carries for the party to `recipient`, and leave the companion their own gear.

    The party's goods are every coin, every valuable, every magic item, and each mundane item the adventure depends
    on, as `_quest_item_ids` counts them. An equipped magic item releases its effects first, with events, and every
    item arrives unequipped in the recipient's pack, as after `_hand_over_everything`. The companion keeps the rest
    of their mundane gear, a burning lantern or torch included. Returns the releases and one `ItemsGivenEvent`, or
    no events when the companion carried nothing of the party's.
    """
    from osrlib.crawl import _magic_items
    from osrlib.crawl import session as session_module

    needed = session_module._quest_item_ids(session) - set(session.valuable_ids)
    inventory = giver.inventory
    moved: list[ItemInstance | MagicItemInstance] = []
    events: list[Event] = []
    item_ids: list[str] = []
    for instance in inventory.all_instances():
        if isinstance(instance, MagicItemInstance):
            events.extend(_magic_items._release_instance_effects(session, instance))
            instance.cursed_revealed = False
            recipient.inventory.items.append(instance)
            item_ids.append(instance.instance_id)
            moved.append(instance)
        elif instance.template.id in needed and instance.quantity >= 1:
            _grant_mundane(recipient, instance.template, instance.quantity)
            item_ids.extend([instance.template.id] * instance.quantity)
            moved.append(instance)

    def stays(instance) -> bool:
        return not any(instance is gone for gone in moved)

    inventory.items = [instance for instance in inventory.items if stays(instance)]
    inventory.wielded = [instance for instance in inventory.wielded if stays(instance)]
    inventory.rings = [instance for instance in inventory.rings if stays(instance)]
    if inventory.worn_armour is not None and not stays(inventory.worn_armour):
        inventory.worn_armour = None
    if inventory.shield is not None and not stays(inventory.shield):
        inventory.shield = None
    valuables = list(inventory.valuables)
    for valuable in valuables:
        recipient.inventory.valuables.append(valuable)
        item_ids.append(valuable.instance_id)
    inventory.valuables = []
    purse = inventory.purse
    coins = Coins(pp=purse.pp, gp=purse.gp, ep=purse.ep, sp=purse.sp, cp=purse.cp)
    recipient_purse = recipient.inventory.purse
    for denomination in ("pp", "gp", "ep", "sp", "cp"):
        setattr(recipient_purse, denomination, getattr(recipient_purse, denomination) + getattr(purse, denomination))
        setattr(purse, denomination, 0)
    if item_ids or coins.total_coins:
        events.append(
            ItemsGivenEvent(
                character_id=_control._member_id(giver),
                recipient_id=_control._member_id(recipient),
                item_ids=tuple(item_ids),
                coins_gp_value=coins.value_gp,
                coins=coins,
                **_goods_name_fields([*moved, *valuables]),
            )
        )
    return events


def _goods_recipient(staying: list[Character]) -> Character:
    """Who takes what a leaving companion carried for the party: the first who can act, else the first who stands.

    The caller has checked that somebody who stays is standing.
    """
    for member in staying:
        if not incapacitated(member):
            return member
    return next(member for member in staying if _stands(member))


def _handle_leave_party(session, command: LeaveParty) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl import session as session_module

    character_ref = command.character_ref
    party: Party = session.party
    try:
        session.adventure.character(character_ref)
    except ValueError:
        return [Rejection(code="party.leave.unknown_character", params={"character_ref": character_ref})], []
    member_id = session.joined_characters.get(character_ref)
    member = next((candidate for candidate in party.members if candidate.id == member_id), None)
    if member_id is None or member is None:
        return [Rejection(code="party.leave.not_in_party", params={"character_ref": character_ref})], []
    kind = party.kind_of(member_id)
    if kind is not MemberKind.COMPANION:
        return [Rejection(code="party.leave.not_companion", params={"character": member_id, "kind": kind.value})], []
    staying = [other for other in party.members if other is not member]
    if not any(_stands(other) for other in staying):
        return [Rejection(code="party.remove.last_standing", params={"character": member_id})], []
    recipient = _goods_recipient(staying)
    _control._drop_record(party, member_id)
    return [], session_module._remove_one_member(
        session, member, recipient, removed_with=None, reason=MemberLeaveReason.LEFT, keeps_own_gear=True
    )


# ---------------------------------------------------------------------------- control


def _handle_take_control(session, command: TakeControl) -> tuple[list[Rejection], list[Event]]:
    party: Party = session.party
    for character_id in (command.member_id, command.character_id):
        if not _control._is_member(party, character_id):
            return _control._unknown_member(character_id), []
    kind = party.kind_of(command.member_id)
    if kind is MemberKind.PLAYER_CHARACTER:
        return [Rejection(code="party.control.player_character", params={"character": command.member_id})], []
    retainer = party.retainer_record(command.member_id)
    if retainer is not None:
        return [
            Rejection(
                code="party.control.retainer", params={"character": command.member_id, "employer": retainer.employer_id}
            )
        ], []
    if party.controller_of(command.member_id) is None:
        return [Rejection(code="party.control.referee_controls", params={"character": command.member_id})], []
    controller_kind = party.kind_of(command.character_id)
    if controller_kind is not MemberKind.PLAYER_CHARACTER:
        return [
            Rejection(
                code="party.control.controller_not_player_character",
                params={"character": command.character_id, "kind": controller_kind.value},
            )
        ], []
    if party.controller_of(command.member_id) == command.character_id:
        return [Rejection(code="party.control.unchanged", params={"character": command.member_id})], []
    return [], _control._set_controller(party, command.member_id, command.character_id)


_HANDLERS = {
    JoinParty: _handle_join_party,
    LeaveParty: _handle_leave_party,
    TakeControl: _handle_take_control,
}


# ---------------------------------------------------------------------------- what the players don't see


_SHEET_EVENTS: dict[type[Event], str] = {
    XpAwardedEvent: "character_id",
    CharacterLeveledUpEvent: "character_id",
    LevelDrainedEvent: "target_id",
    SpellsMemorizedEvent: "caster_id",
    SpellBookUpdatedEvent: "caster_id",
    SpellForgottenEvent: "caster_id",
    ItemsRemovedEvent: "character_id",
}
"""The player events that state what is on a member's sheet, with the field that names the member.

An experience award states the award after the class's adjustment, which the prime requisites set, and the level it
leaves. A new level and an energy drain state the level and the hit points gained or lost. The three spell events
state what is in a caster's memory or book. A referee's removal states what was in the pack. A grant is here too, by
its origin: see `_states_a_hidden_sheet`.

What a companion does in front of the party isn't on the list, because the party watches it happen, as it watches a
monster's: a blow, a save, a spell cast, a condition, an item used, dropped, or handed over."""
# tests/test_companion_views.py sweeps a played scenario for the values these events would leak, so an event class that
# comes to state part of a sheet fails there until it joins this table.


def _states_a_hidden_sheet(event: Event, hidden: frozenset[str]) -> bool:
    """Whether a player event states what is on the sheet of one of the `hidden` members.

    `hidden` is `_referee_companion_ids`: the companions the referee controls. Besides the classes of
    `_SHEET_EVENTS`, a referee's grant counts, because it puts something in the pack that the party didn't see
    arrive. Goods the party hands the companion, a purchase, and a share of a haul the party named them for are
    things the party did or watched, and their events stay.
    """
    if isinstance(event, ItemAcquiredEvent):
        return event.origin == "grant" and event.character_id in hidden
    for cls, field in _SHEET_EVENTS.items():
        if isinstance(event, cls):
            return getattr(event, field) in hidden
    return False


def _withhold_hidden_sheets(session, events: Iterable[Event]) -> list[Event]:
    """Give referee visibility to each player event that states what is on the sheet of a companion the referee runs.

    `GameSession.execute` calls it on every accepted command's events before they go to the event log, after
    `_show_stated_hit_points`, so the two read one list at one moment: the party's after the command. A game with
    no companion under the referee's control gets its events back untouched. The call takes no draw and changes
    only the visibility of the events it withholds.
    """
    hidden = _referee_companion_ids(session)
    if not hidden:
        return list(events)
    kept: list[Event] = []
    for event in events:
        if event.visibility is Visibility.PLAYER and _states_a_hidden_sheet(event, hidden):
            event = event.model_copy(update={"visibility": Visibility.REFEREE})
        kept.append(event)
    return kept

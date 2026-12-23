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
    AttackRolledEvent,
    Event,
    LevelDrainedEvent,
    SavingThrowRolledEvent,
    SpellBookUpdatedEvent,
    SpellCastEvent,
    SpellForgottenEvent,
    SpellsMemorizedEvent,
    Visibility,
)
from osrlib.core.items import (
    _ARMS_CATEGORIES,
    ArmourTemplate,
    ItemInstance,
    MagicItemInstance,
    WeaponQuality,
    WeaponTemplate,
    _magic_base_item_id,
    equip,
    magic_item_template,
    validate_equip,
)
from osrlib.core.npc import NPC_PARTY_STREAM, generate_npc_adventurer
from osrlib.core.treasure import TREASURE_STREAM, _instantiate_magic_item
from osrlib.core.validation import Rejection
from osrlib.crawl import _control
from osrlib.crawl._party_members import _grant_mundane
from osrlib.crawl._spells import _REMOVE_CURSE_SPELL_IDS
from osrlib.crawl._stated_hit_points import _referee_companion_ids
from osrlib.crawl._treasure import _treasure_tier
from osrlib.crawl.commands import (
    CommandResult,
    HoldUntilEncounterEnds,
    JoinParty,
    LeaveParty,
    SessionMode,
    TakeControl,
)
from osrlib.crawl.events import (
    CharacterLeveledUpEvent,
    ClassChosenEvent,
    CombatantMovedEvent,
    CommandHeldEvent,
    ItemAcquiredEvent,
    ItemsRemovedEvent,
    MemberAddedEvent,
    ProvisionsEvent,
    XpAwardedEvent,
)
from osrlib.crawl.party import MemberKind, MemberLeaveReason, Party, _stands
from osrlib.data import load_equipment, load_magic_items

__all__ = []


# ---------------------------------------------------------------------------- joining


def _outfit(session, character: Character, item_ids: Iterable[str]) -> None:
    """Give a new character the gear an adventure lists for them, and put on what they can wear and wield.

    Each id adds one lot of the item, so a second listing of an id adds a second lot. A magic item is made as a grant
    makes one, with its rolls drawn on the treasure stream in the order listed, and it arrives identified, with the
    curse of a cursed one revealed. Then, going through the ids in the order they're listed, each listing once, the
    character wears the first suit of armour and the first shield their class allows, and takes in hand each weapon
    their class allows while their two hands have room: a two-handed weapon takes both, any other weapon one, and a
    shield one. A magic suit, shield, weapon, or staff goes by the mundane item underneath it. What doesn't fit
    stays in the pack, so a shield listed after a two-handed weapon is carried, and so is a third weapon, and so is
    every other magic item, such as a ring or a wand. The caller has checked every id against the session's
    equipment and the magic-item catalog.
    """
    listed = list(item_ids)
    definition = character.definition
    inventory = character.inventory
    magic_ids = {template.id for template in load_magic_items().items}
    arrivals: list[MagicItemInstance | None] = []
    for item_id in listed:
        if item_id not in magic_ids:
            template = session.effective_equipment.get(item_id)
            _grant_mundane(character, template, getattr(template, "lot_size", 1))
            arrivals.append(None)
            continue
        instance = _instantiate_magic_item(
            item_id,
            tier=_treasure_tier(session),
            stream=session.streams.get(TREASURE_STREAM),
            allocator=session.allocator,
        )
        instance.identified = True
        instance.cursed_revealed = magic_item_template(instance).cursed
        inventory.items.append(instance)
        arrivals.append(instance)
    hands = 2
    for item_id, arrived in zip(listed, arrivals, strict=True):
        instance = arrived or next(
            (held for held in inventory.items if isinstance(held, ItemInstance) and held.template.id == item_id),
            None,
        )
        if instance is None:
            continue
        if isinstance(instance, ItemInstance):
            template = instance.template
        else:
            base_id = _magic_base_item_id(instance)
            if magic_item_template(instance).category not in _ARMS_CATEGORIES or base_id is None:
                continue
            template = load_equipment().get(base_id)
        if isinstance(template, ArmourTemplate):
            if template.is_shield:
                wanted = inventory.shield is None and hands >= 1
            else:
                wanted = inventory.worn_armour is None
        elif isinstance(template, WeaponTemplate):
            wanted = hands >= _hands_for(template)
        else:
            continue
        if wanted and not validate_equip(definition, instance, inventory):
            if isinstance(instance, ItemInstance) and instance.quantity > 1:
                # Two of an item listed make one stack, and the kernel's `equip` takes up the whole stack, so one comes
                # off it to be worn or held.
                instance.quantity -= 1
                instance = ItemInstance(template=template, quantity=1)
                inventory.items.append(instance)
            equip(inventory, definition, instance)
            if isinstance(template, WeaponTemplate):
                hands -= _hands_for(template)
            elif template.is_shield:
                hands -= 1


def _hands_for(template: WeaponTemplate) -> int:
    """The hands a weapon takes: both for a two-handed weapon, one for any other."""
    return 2 if WeaponQuality.TWO_HANDED in template.qualities else 1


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
        _outfit(session, member, spec.item_ids)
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
        session, member, recipient, removed_with=None, reason=MemberLeaveReason.LEFT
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


# ---------------------------------------------------------------------------- holding until a fight is over


_HOLDING_MODES = frozenset({SessionMode.ENCOUNTER, SessionMode.BATTLE, SessionMode.TACTICAL})
"""The modes in which the session holds an authored `JoinParty` or `LeaveParty`: the modes of an open encounter."""


def _handle_hold(session, command: HoldUntilEncounterEnds) -> tuple[list[Rejection], list[Event]]:
    # The command's modes are the holding modes, so the session has refused it already outside an encounter.
    held = command.command
    session.held_commands.append(held)
    return [], [CommandHeldEvent(command_type=held.command_type, character_ref=held.character_ref)]


def _run_held_commands(session) -> list[Event]:
    """Run each held command, in the order held, inside the command that closed the encounter, and empty the list.

    `GameSession.execute` calls it once a command leaves the session in a mode that isn't an encounter's. Each held
    command goes through the mode check and the handler that `execute` would run for it, without a log entry of its
    own, as `_pay_rewards_inline` applies a quest's rewards: the command that closed the encounter stands for it in
    the log, and a replay of that command runs it again from the saved list. One the session refuses is dropped with
    the note the interpreter records for a consequence it drops. When the party has been wiped, the session is in
    `game_over`, and every held command is dropped with a note that says so.
    """
    from osrlib.crawl import session as session_module

    held, session.held_commands = session.held_commands, []
    events: list[Event] = []

    def apply(command) -> CommandResult:
        if (refused := session_module._wrong_mode(session, command)) is not None:
            return refused
        rejections, applied = session._handler_table()[type(command)](session, command)
        if rejections:
            return CommandResult(accepted=False, rejections=tuple(rejections))
        # As after a reward applied inline: a light that left with a companion, or a bag a newcomer fills.
        applied.extend(session._settle_lantern_lights())
        applied.extend(session._identify_filled_bags())
        session._persist_sight()
        events.extend(applied)
        return CommandResult(accepted=True, events=tuple(applied))

    for position, command in enumerate(held):
        label = (command.source or "referee").replace(":", " ", 1)
        site = f"held command {position}"
        if session.mode is SessionMode.GAME_OVER:
            session_module._note_drop(label, site, command, "the party was wiped before the encounter ended", apply)
            continue
        result = apply(command)
        if not result.accepted:
            session_module._note_drop(label, site, command, result.rejections[0].code, apply)
    return events


_HANDLERS = {
    JoinParty: _handle_join_party,
    LeaveParty: _handle_leave_party,
    TakeControl: _handle_take_control,
    HoldUntilEncounterEnds: _handle_hold,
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
    ClassChosenEvent: "character_id",
}
"""The player events that state what is on a member's sheet, with the field that names the member.

An experience award states the award after the class's adjustment, which the prime requisites set, and the level it
leaves. A new level and an energy drain state the level and the hit points gained or lost. The three spell events
state what is in a caster's memory or book. A referee's removal states what was in the pack. A normal human's choice
of a class states the class, the experience, and the hit points; the party sees the new class in the companion's
`CompanionView`, under the class the author wrote for the players to see when there is one. A grant is here too, by
its origin, and so is the daily feeding of a companion, which states what is in their pack: see
`_states_a_hidden_sheet`.

What a companion does in front of the party isn't on the list, because the party watches it happen, as it watches a
monster's: a blow, a save, a spell cast, a condition, an item used, dropped, or handed over."""
# tests/test_companion_views.py sweeps a played scenario for the values these events would leak, so an event class that
# comes to state part of a sheet fails there until it joins this table.


def _states_a_hidden_sheet(event: Event, hidden: frozenset[str]) -> bool:
    """Whether a player event states what is on the sheet of one of the `hidden` members.

    `hidden` is `_referee_companion_ids`: the companions the referee controls. Besides the classes of
    `_SHEET_EVENTS`, a referee's grant counts, because it puts something in the pack that the party didn't see
    arrive, and so does the companion's own daily food and water, because whether they ate from their pack or went
    short states what it holds. Goods the party hands the companion, a purchase, and a share of a haul the party named
    them for are things the party did or watched, and their events stay.
    """
    if isinstance(event, ItemAcquiredEvent):
        return event.origin == "grant" and event.character_id in hidden
    if isinstance(event, ProvisionsEvent):
        return event.character_id in hidden
    for cls, field in _SHEET_EVENTS.items():
        if isinstance(event, cls):
            return getattr(event, field) in hidden
    return False


def _sheet_flags(event: Event, hidden: frozenset[str]) -> dict[str, bool]:
    """The flags that make `player_copy` leave a hidden sheet's numbers out of a player event the party watches.

    An attack, a save, and a tactical move by such a companion happen in front of the party, so their events stay
    the players', but some of their numbers come from the sheet: an attack's modifier and the total needed to hit
    state the attacker's level and Strength, the defender's armour class and the total needed state a defender's
    armour, a save's modifier and target state class, level, and Wisdom, and the movement left states the load. The
    event keeps every number for the referee and carries a flag, and `player_copy` blanks the numbers the flag names.
    A *remove curse* cast at such a companion is another: whether the session resolved it states whether they carried
    a cursed item. A member's meal from a hidden companion's pack is the same kind of event: the party sees the member
    fed, and the flag keeps the giver out of the copy.
    """
    if isinstance(event, AttackRolledEvent):
        flags = {
            "attacker_sheet_hidden": event.attacker_id in hidden,
            "defender_sheet_hidden": event.defender_id in hidden,
        }
    elif isinstance(event, SavingThrowRolledEvent):
        flags = {"target_sheet_hidden": event.target_id in hidden}
    elif isinstance(event, SpellCastEvent):
        # The session clears `manual` when *remove curse* finds a curse, which would tell the players what is in the
        # pack. The flag goes on every such cast at a hidden companion, cursed or not.
        removes = event.spell_id in _REMOVE_CURSE_SPELL_IDS and not event.reversed
        flags = {"target_sheet_hidden": removes and not hidden.isdisjoint(event.target_ids)}
    elif isinstance(event, CombatantMovedEvent):
        flags = {"sheet_hidden": event.combatant_id in hidden}
    elif isinstance(event, ProvisionsEvent):
        flags = {"source_hidden": event.from_id in hidden}
    else:
        return {}
    return {flag: True for flag, set_ in flags.items() if set_}


def _withhold_hidden_sheets(
    session, events: Iterable[Event], hidden_before: frozenset[str] = frozenset()
) -> list[Event]:
    """Keep what is on the sheet of a companion the referee runs out of what the players get from each event.

    A player event that states part of such a sheet gets referee visibility (`_states_a_hidden_sheet`), and a player
    event the party watches that carries a number from the sheet gets the flag that makes `player_copy` leave the
    number out (`_sheet_flags`). `GameSession.execute` calls it on every accepted command's events before they go to
    the event log, after `_show_stated_hit_points`, so the two read one list at one moment: the party's after the
    command. `hidden_before` adds the companions the referee controlled before the command's held commands ran, so
    the events of a command that closed an encounter stay withheld for a companion a held `LeaveParty` then took
    out. A game with no companion under the referee's control gets its events back untouched. The call takes no
    draw and changes only the visibility and the flags of the events it changes.
    """
    hidden = _referee_companion_ids(session) | hidden_before
    if not hidden:
        return list(events)
    kept: list[Event] = []
    for event in events:
        if event.visibility is Visibility.PLAYER:
            if _states_a_hidden_sheet(event, hidden):
                event = event.model_copy(update={"visibility": Visibility.REFEREE})
            else:
                flags = _sheet_flags(event, hidden)
                if flags:
                    event = event.model_copy(update=flags)
        kept.append(event)
    return kept

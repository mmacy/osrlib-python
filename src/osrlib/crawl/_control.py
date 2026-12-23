"""Retainers, companions, and control: the referee commands that write the party's records, and what reads them.

A retainer and a companion are ordinary party members with one record each on the
[`Party`][osrlib.crawl.party.Party], which says who gives their orders and how much of an experience award they
keep. This module holds the handlers of the four referee commands that write those records, the share of an award
each member keeps, and the table behind
[`GameSession.ordered_members`][osrlib.crawl.session.GameSession.ordered_members], which names the members a
command gives orders to.
"""

from collections.abc import Callable

from osrlib.core.abilities import AbilityScore
from osrlib.core.character import ADVANCEMENT_STREAM, Character
from osrlib.core.classes import apply_xp, level_title
from osrlib.core.events import Event
from osrlib.core.retainers import starting_loyalty
from osrlib.core.validation import Rejection
from osrlib.crawl import commands as _commands
from osrlib.crawl.commands import (
    Command,
    DeclareTacticalRound,
    DismissRetainer,
    EndTacticalTurn,
    Evade,
    GrantControl,
    MakePlayerCharacter,
    PromoteRetainer,
    ResolveBattleRound,
    RevokeControl,
    SetRetainer,
    TakeTacticalAction,
    TakeTreasure,
)
from osrlib.crawl.events import (
    CharacterLeveledUpEvent,
    ControlChangedEvent,
    LoyaltyChangedEvent,
    MemberKindChangedEvent,
    RetainerSetEvent,
    XpAwardedEvent,
)
from osrlib.crawl.party import (
    CompanionRecord,
    MemberKind,
    Party,
    RetainerRecord,
    _drop_record,
    _put_companion,
    _put_retainer,
)

__all__ = []

_STANDARD_WAGE_CP_PER_DAY = 100
"""The daily fee a new retainer gets when the command that makes them names none, in copper pieces: the OSE SRD's
example of a standard rate, "a fee of 1gp per day"."""

_STANDARD_TREASURE_SHARE_PCT = 50
"""The share of treasure a new retainer gets when the command that makes them names none: the "half share of treasure"
of the SRD's standard rate."""


def _unknown_member(character_id: str) -> list[Rejection]:
    return [Rejection(code="session.command.unknown_member", params={"character": character_id})]


def _is_member(party: Party, character_id: str) -> bool:
    return any(member.id == character_id for member in party.members)


# ---------------------------------------------------------------------------- experience


def _award_member_xp(session, member: Character, award: int) -> list[Event]:
    """Give one member an experience award, less what their kind doesn't keep, and return the events.

    Every award a session makes comes through here: each survivor's share of the award for an adventure or of an
    immediate award, and a referee's `AwardXP`. A player character keeps the whole award. A retainer or a companion
    keeps `Party.xp_share_pct` percent of it, rounded down, and the rest is lost. The class's experience modifier
    then applies to what the member kept, inside `apply_xp`. The award event states the award before the share and
    the percentage, and the level event follows it when the award crossed a threshold, so no call site repeats that
    order. The hit die of a new level is the only draw, on the advancement stream.
    """
    member_id = _member_id(member)
    share_pct = session.party.xp_share_pct(member_id)
    result = apply_xp(member, member.definition, award * share_pct // 100, session.streams.get(ADVANCEMENT_STREAM))
    events: list[Event] = [
        XpAwardedEvent(
            character_id=member_id,
            award=award,
            modified_award=result.modified_award,
            level_after=result.level_after,
            gained=result.xp_after - result.xp_before,
            clamped=result.clamped,
            xp_share_pct=share_pct,
        )
    ]
    if result.level_up is not None:
        events.append(
            CharacterLeveledUpEvent(
                character_id=member_id,
                level_before=result.level_before,
                level_after=result.level_after,
                hp_gained=result.level_up.hp_gained,
                hp_roll=result.level_up.hp_roll,
                con_applied=result.level_up.con_applied,
                title=level_title(member.definition, result.level_after),
            )
        )
    return events


def _member_id(member: Character) -> str:
    """Return a member's session id, which every member in a session has."""
    if member.id is None:
        raise ValueError(f"{member.name} has no session-assigned id")
    return member.id


# ---------------------------------------------------------------------------- control


def _control_event(member_id: str, controller_id: str | None, previous: str | None) -> ControlChangedEvent:
    return ControlChangedEvent(character_id=member_id, controller_id=controller_id, previous_controller_id=previous)


def _set_controller(party: Party, member_id: str, controller_id: str | None) -> list[Event]:
    """Give a retainer's or a companion's orders to `controller_id`, and return the event when that changes anything.

    The caller has checked that the member has a record and that the party's rules allow the controller. The record
    is replaced, so the party validates the change.
    """
    previous = party.controller_of(member_id)
    if previous == controller_id:
        return []
    retainer = party.retainer_record(member_id)
    if retainer is not None:
        _put_retainer(party, retainer.model_copy(update={"controller_id": controller_id}))
    else:
        companion = party.companion_record(member_id)
        if companion is None:
            raise ValueError(f"{member_id!r} is a player character, whose control doesn't change")
        _put_companion(party, companion.model_copy(update={"controller_id": controller_id}))
    return [_control_event(member_id, controller_id, previous)]


def _return_companions_to_referee(party: Party, controller_id: str) -> list[Event]:
    """Give the referee every companion that `controller_id` controls, and return one event for each.

    A companion's controller is a player character in the party, so the companions of a member who is about to leave
    the party or to become a retainer go back to the referee first. The events come in the order of the party's
    companion records.
    """
    controlled = [record.member_id for record in party.companions if record.controller_id == controller_id]
    events: list[Event] = []
    for member_id in controlled:
        events.extend(_set_controller(party, member_id, None))
    return events


def _handle_grant_control(session, command: GrantControl) -> tuple[list[Rejection], list[Event]]:
    party: Party = session.party
    for character_id in (command.member_id, command.character_id):
        if not _is_member(party, character_id):
            return _unknown_member(character_id), []
    if party.kind_of(command.member_id) is MemberKind.PLAYER_CHARACTER:
        return [Rejection(code="party.control.player_character", params={"character": command.member_id})], []
    controller_kind = party.kind_of(command.character_id)
    if controller_kind is not MemberKind.PLAYER_CHARACTER:
        return [
            Rejection(
                code="party.control.controller_not_player_character",
                params={"character": command.character_id, "kind": controller_kind.value},
            )
        ], []
    retainer = party.retainer_record(command.member_id)
    if retainer is not None and retainer.employer_id != command.character_id:
        return [
            Rejection(
                code="party.control.not_employer",
                params={"character": command.member_id, "employer": retainer.employer_id},
            )
        ], []
    if party.controller_of(command.member_id) == command.character_id:
        return [Rejection(code="party.control.unchanged", params={"character": command.member_id})], []
    return [], _set_controller(party, command.member_id, command.character_id)


def _handle_revoke_control(session, command: RevokeControl) -> tuple[list[Rejection], list[Event]]:
    party: Party = session.party
    if not _is_member(party, command.member_id):
        return _unknown_member(command.member_id), []
    if party.kind_of(command.member_id) is MemberKind.PLAYER_CHARACTER:
        return [Rejection(code="party.control.player_character", params={"character": command.member_id})], []
    if party.controller_of(command.member_id) is None:
        return [Rejection(code="party.control.unchanged", params={"character": command.member_id})], []
    return [], _set_controller(party, command.member_id, None)


# ---------------------------------------------------------------------------- kind


def _retainer_set_event(record: RetainerRecord) -> RetainerSetEvent:
    return RetainerSetEvent(
        character_id=record.member_id,
        employer_id=record.employer_id,
        wage_cp_per_day=record.wage_cp_per_day,
        treasure_share_pct=record.treasure_share_pct,
        xp_share_pct=record.xp_share_pct,
        owed_cp=record.owed_cp,
        deserting=record.deserting,
    )


def _new_retainer_record(session, command: SetRetainer, employer_id: str) -> RetainerRecord:
    """The record of a member who becomes a retainer, with the starting value of each field the command leaves unset.

    Loyalty starts at the score `starting_loyalty` gives the employer's Charisma, the wage and the treasure share
    at the SRD's example of a standard rate, and the experience share at the ruleset's `retainer_xp_pct`. The
    employer is the controller.
    """
    employer = session.party.member(employer_id)
    loyalty = starting_loyalty(employer.scores[AbilityScore.CHA])
    return RetainerRecord(
        member_id=command.member_id,
        employer_id=employer_id,
        controller_id=employer_id,
        loyalty=command.loyalty if command.loyalty is not None else loyalty,
        wage_cp_per_day=_STANDARD_WAGE_CP_PER_DAY if command.wage_cp_per_day is None else command.wage_cp_per_day,
        treasure_share_pct=(
            _STANDARD_TREASURE_SHARE_PCT if command.treasure_share_pct is None else command.treasure_share_pct
        ),
        xp_share_pct=session.ruleset.retainer_xp_pct if command.xp_share_pct is None else command.xp_share_pct,
        owed_cp=0 if command.owed_cp is None else command.owed_cp,
        deserting=bool(command.deserting),
    )


def _changed_retainer_record(command: SetRetainer, record: RetainerRecord) -> RetainerRecord:
    """A retainer's record with each field the command sets, and the controller moved with a change of employer.

    The controller follows the retainer to a new employer when it was the old one. When the referee had the
    retainer's orders, the referee keeps them.
    """
    updates: dict[str, object] = {
        name: value
        for name in ("loyalty", "wage_cp_per_day", "treasure_share_pct", "xp_share_pct", "owed_cp", "deserting")
        if (value := getattr(command, name)) is not None
    }
    if command.employer_id is not None and command.employer_id != record.employer_id:
        updates["employer_id"] = command.employer_id
        if record.controller_id is not None:
            updates["controller_id"] = command.employer_id
    changed = {name: value for name, value in updates.items() if getattr(record, name) != value}
    return record.model_copy(update=changed) if changed else record


def _handle_set_retainer(session, command: SetRetainer) -> tuple[list[Rejection], list[Event]]:
    party: Party = session.party
    member_id = command.member_id
    if not _is_member(party, member_id):
        return _unknown_member(member_id), []
    employer_id = command.employer_id
    if employer_id is not None:
        if not _is_member(party, employer_id):
            return _unknown_member(employer_id), []
        if employer_id == member_id:
            return [Rejection(code="party.retainer.own_employer", params={"character": member_id})], []
        employer_kind = party.kind_of(employer_id)
        if employer_kind is not MemberKind.PLAYER_CHARACTER:
            return [
                Rejection(
                    code="party.retainer.employer_not_player_character",
                    params={"character": employer_id, "kind": employer_kind.value},
                )
            ], []
    before = party.retainer_record(member_id)
    if before is not None:
        record = _changed_retainer_record(command, before)
        if record == before:
            return [Rejection(code="party.retainer.unchanged", params={"character": member_id})], []
        _put_retainer(party, record)
        events: list[Event] = []
        if _retainer_set_event(record) != _retainer_set_event(before):
            events.append(_retainer_set_event(record))
        if record.controller_id != before.controller_id:
            events.append(_control_event(member_id, record.controller_id, before.controller_id))
        if record.loyalty != before.loyalty:
            events.append(
                LoyaltyChangedEvent(character_id=member_id, loyalty=record.loyalty, previous_loyalty=before.loyalty)
            )
        return [], events
    if employer_id is None:
        return [Rejection(code="party.retainer.no_employer", params={"character": member_id})], []
    if party.retainers_of(member_id):
        return [Rejection(code="party.retainer.employs_retainers", params={"character": member_id})], []
    previous_kind = party.kind_of(member_id)
    previous_controller = party.controller_of(member_id)
    record = _new_retainer_record(session, command, employer_id)
    # A companion's controller is a player character, so the companions this member ran go back to the referee
    # before the member stops being one.
    returned = _return_companions_to_referee(party, member_id)
    _put_retainer(party, record)
    events = [
        MemberKindChangedEvent(
            character_id=member_id, kind=MemberKind.RETAINER, previous_kind=previous_kind, employer_id=employer_id
        ),
        _retainer_set_event(record),
    ]
    if record.controller_id != previous_controller:
        events.append(_control_event(member_id, record.controller_id, previous_controller))
    events.append(LoyaltyChangedEvent(character_id=member_id, loyalty=record.loyalty))
    events.extend(returned)
    return [], events


def _handle_make_player_character(session, command: MakePlayerCharacter) -> tuple[list[Rejection], list[Event]]:
    party: Party = session.party
    member_id = command.member_id
    if not _is_member(party, member_id):
        return _unknown_member(member_id), []
    previous_kind = party.kind_of(member_id)
    if previous_kind is MemberKind.PLAYER_CHARACTER:
        return [Rejection(code="party.kind.unchanged", params={"character": member_id})], []
    previous_controller = party.controller_of(member_id)
    _drop_record(party, member_id)
    return [], [
        MemberKindChangedEvent(character_id=member_id, kind=MemberKind.PLAYER_CHARACTER, previous_kind=previous_kind),
        _control_event(member_id, member_id, previous_controller),
    ]


def _join_as_companion(party: Party, member_id: str, *, controller_id: str | None, xp_share_pct: int | None) -> None:
    """Make a member who has just joined the party a companion, with the given controller and experience share.

    The command that adds a companion calls this after it appends the member, and reports the join itself. The
    member mustn't have a record, and the controller is a player character or `None` for the referee. `None` for the
    share gives the record's default. The party validates the new record.
    """
    fields: dict[str, object] = {"member_id": member_id, "controller_id": controller_id}
    if xp_share_pct is not None:
        fields["xp_share_pct"] = xp_share_pct
    _put_companion(party, CompanionRecord.model_validate(fields))


_HANDLERS = {
    GrantControl: _handle_grant_control,
    RevokeControl: _handle_revoke_control,
    SetRetainer: _handle_set_retainer,
    MakePlayerCharacter: _handle_make_player_character,
}


# ---------------------------------------------------------------------------- the members a command orders


def _nobody(session, command: Command) -> tuple[str, ...]:
    return ()


def _the_character(session, command) -> tuple[str, ...]:
    return (command.character_id,)


def _the_retainer(session, command: DismissRetainer | PromoteRetainer) -> tuple[str, ...]:
    """The retainer a dismissal or a promotion names, whose controller's player decides it.

    Neither command has the retainer act, but each is the controller's decision, so a server that refuses a
    player's order to a member another player or the referee runs refuses these the same way.
    """
    return (command.member_id,)


def _treasure_taker(session, command: TakeTreasure) -> tuple[str, ...]:
    return () if command.recipient_id is None else (command.recipient_id,)


def _door_caster(session, command: Evade) -> tuple[str, ...]:
    return () if command.caster_id is None else (command.caster_id,)


def _declarers(session, command: ResolveBattleRound | DeclareTacticalRound) -> tuple[str, ...]:
    return tuple(declaration.character_id for declaration in command.declarations)


def _tactical_actor(session, command: TakeTacticalAction) -> tuple[str, ...]:
    return (command.action.character_id,)


def _turn_enders(session, command: EndTacticalTurn) -> tuple[str, ...]:
    """The members whose turns the command ends, read from the function its handler ends them with."""
    if command.character_id is not None:
        return (command.character_id,)
    if session.battle is None or session.battle.grid is None:
        return ()
    from osrlib.crawl import _tactical_turns

    return _tactical_turns._turn_enders(session, session.battle.grid, None)


_Orders = Callable[..., tuple[str, ...]]

_PARTY_COMMANDS: tuple[str, ...] = (
    "MoveParty",
    "TurnParty",
    "ReorderParty",
    "SetPartyColumns",
    "OpenDoor",
    "CloseDoor",
    "WedgeDoor",
    "UseFeature",
    "UseStairs",
    "EnterDungeon",
    "TravelToTown",
    "Rest",
    "SellTreasure",
    "PurchaseHealing",
    "EngageBattle",
    "Wait",
    "PartWays",
    "Approach",
    "SeekRetainers",
    "SettleRetainers",
)
"""The play commands the party carries out as a group, which give no one member an order. `ReorderParty` names every
member and gives none of them an action, and `PurchaseHealing` names the member the temple treats, who does nothing."""

_MEMBER_COMMANDS: tuple[str, ...] = (
    "ForceDoor",
    "ListenAtDoor",
    "PickLock",
    "Search",
    "InspectTreasure",
    "RemoveTreasureTrap",
    "DropItems",
    "GiveItems",
    "TakeItems",
    "WakeMember",
    "LightSource",
    "ExtinguishSource",
    "EquipItem",
    "UnequipItem",
    "PrepareSpells",
    "LearnSpell",
    "CastSpell",
    "UseItem",
    "ReadyItem",
    "PurchaseEquipment",
    "ExchangeCoins",
    "Parley",
    "TurnUndead",
    "MoveCombatant",
    "OfferRetainer",
    "TakeControl",
    "ChooseClass",
)
"""The play commands whose `character_id` is the one member who carries the command out. For `TakeControl` that is
the player character who takes a companion's orders, so a server accepts it only from that character's player."""

_REFEREE_COMMANDS: tuple[str, ...] = (
    "GrantItem",
    "GrantCoins",
    "GrantValuable",
    "RemoveItem",
    "RemoveCoins",
    "SetCarryingTreasure",
    "DamageMember",
    "HealMember",
    "SetMemberCondition",
    "ClearMemberCondition",
    "AddMember",
    "RemoveMember",
    "AwardXP",
    "IdentifyItem",
    "SetFlag",
    "IncrementFlag",
    "RollFlag",
    "SetDoorState",
    "SetTrapState",
    "SetHiddenState",
    "PlaceParty",
    "AdvanceTime",
    "RollDice",
    "SpawnMonsters",
    "SpawnNpcParty",
    "EndEncounter",
    "SetGroupMorale",
    "SetBattlefield",
    "ResolveArea",
    "RecordNote",
    "AddJournalEntry",
    "MarkTriggerFired",
    "ActivateQuest",
    "RevealObjective",
    "CompleteObjective",
    "CompleteQuest",
    "FailQuest",
    "GrantControl",
    "RevokeControl",
    "SetRetainer",
    "MakePlayerCharacter",
    "SetReputation",
    "SetHiringIllWill",
    "CheckLoyalty",
    "JoinParty",
    "LeaveParty",
    "HoldUntilEncounterEnds",
)
"""The referee commands. Each is a ruling about a member or the game, not an order to a member."""

# tests/test_member_control.py::TestTheCommandCensus fails until every command class has an entry, and
# TestEndingEveryTurnOrdersTheMembersWhoseTurnsEnd in the same file compares the one entry that reads the session
# with the turns its handler ends. An entry that comes to read the session needs a test like the second.
_ORDERS: dict[type[Command], _Orders] = {
    **{getattr(_commands, name): _nobody for name in (*_PARTY_COMMANDS, *_REFEREE_COMMANDS)},
    **{getattr(_commands, name): _the_character for name in _MEMBER_COMMANDS},
    TakeTreasure: _treasure_taker,
    DismissRetainer: _the_retainer,
    PromoteRetainer: _the_retainer,
    Evade: _door_caster,
    ResolveBattleRound: _declarers,
    DeclareTacticalRound: _declarers,
    TakeTacticalAction: _tactical_actor,
    EndTacticalTurn: _turn_enders,
}
"""How to read the members each command gives orders to, for every class in `ALL_COMMAND_CLASSES`.

A new command needs an entry here, in one of the three lists above or by name, so no command can be left out without
a decision about whom it orders.

Every entry but one reads the command alone. `EndTacticalTurn` with no `character_id` reads the session, and it calls
the function its handler ends the turns with. An entry that comes to depend on the session's state has to read what
the handler reads, not what a view lists."""


def _ordered_members(session, command: Command) -> tuple[str, ...]:
    """The ids of the party members `command` gives orders to, in the order it names them, each once.

    `GameSession.ordered_members` documents the contract. An id the command names that is no party member is left
    out, because the session refuses the command for it.
    """
    orders = _ORDERS.get(type(command))
    if orders is None:
        raise ValueError(f"no handler for command type {getattr(command, 'command_type', type(command).__name__)!r}")
    member_ids = {member.id for member in session.party.members}
    return tuple(member_id for member_id in dict.fromkeys(orders(session, command)) if member_id in member_ids)

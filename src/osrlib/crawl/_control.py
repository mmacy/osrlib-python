"""Retainers, companions, and control: the referee commands that write the party's records, and what reads them.

A retainer and a companion are ordinary party members with one record each on the
[`Party`][osrlib.crawl.party.Party], which says who gives their orders and how much of an experience award they
keep. This module holds the handlers of the four referee commands that write those records, the share of an award
each member keeps, who controls a member nobody was given to, and what answers
[`GameSession.ordered_members`][osrlib.crawl.session.GameSession.ordered_members] and
[`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission].
"""

from collections.abc import Callable

from osrlib.core.abilities import AbilityScore
from osrlib.core.character import ADVANCEMENT_STREAM, Character
from osrlib.core.classes import apply_xp, level_title
from osrlib.core.events import Event
from osrlib.core.retainers import starting_loyalty
from osrlib.core.validation import Rejection
from osrlib.crawl.commands import (
    ALL_COMMAND_CLASSES,
    Command,
    CommandKind,
    CommandPermission,
    DeclareTacticalRound,
    EndTacticalTurn,
    GrantControl,
    MakePlayerCharacter,
    OrderedMember,
    ResolveBattleRound,
    RevokeControl,
    SellTreasure,
    SetRetainer,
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


def _companion_controller(session, *, without: str | None = None) -> str | None:
    """Who controls a companion nobody was given to, under the ruleset's `companion_control`.

    `referee` gives `None`. `player` gives the first living player character in marching order, then the first
    player character at all, whose player is still at the table, and `None` when the party has none. `without` is a
    member to pass by, because they're about to leave the party or to stop being a player character.
    """
    if session.ruleset.companion_control != "player":
        return None
    party: Party = session.party
    player_characters = [
        member_id
        for member_id in (_member_id(member) for member in party.members)
        if member_id != without and party.kind_of(member_id) is MemberKind.PLAYER_CHARACTER
    ]
    living = {member.id for member in party.living_members()}
    return next(
        (member_id for member_id in player_characters if member_id in living), next(iter(player_characters), None)
    )


def _pass_on_companions(session, controller_id: str) -> list[Event]:
    """Give each companion that `controller_id` controls their next controller, and return one event for each.

    A companion's controller is a player character in the party, so the companions of a member who is about to leave
    the party or to become a retainer pass on first, to whoever `_companion_controller` chooses among the others.
    The events come in the order of the party's companion records.
    """
    party: Party = session.party
    controlled = [record.member_id for record in party.companions if record.controller_id == controller_id]
    if not controlled:
        return []
    next_id = _companion_controller(session, without=controller_id)
    events: list[Event] = []
    for member_id in controlled:
        events.extend(_set_controller(party, member_id, next_id))
    return events


def _player_controller(session, member_id: str) -> str | None:
    """Who gives a retainer's or a companion's orders at a table with no referee, when nobody was given them.

    A retainer's employer, and for a companion whoever `_companion_controller` chooses.
    """
    retainer = session.party.retainer_record(member_id)
    return retainer.employer_id if retainer is not None else _companion_controller(session)


def _settle_control(session) -> list[Event]:
    """At a table with no referee, give each member nobody controls to a player, and return the events.

    `GameSession.new` calls it for the records a party starts with, and `GameSession.execute` at the end of each
    accepted command, for a companion who had no player character to go to until this command brought one in. The
    party's kinds and controllers decide it alone, so it takes no draw. With a referee at the table it does nothing.
    """
    if not _referee_absent(session):
        return []
    party: Party = session.party
    events: list[Event] = []
    for member_id in [_member_id(member) for member in party.members]:
        if party.controller_of(member_id) is None:
            events.extend(_set_controller(party, member_id, _player_controller(session, member_id)))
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
    # With no referee to take the orders, they go back to the player who has them by default.
    controller_id = _player_controller(session, command.member_id) if _referee_absent(session) else None
    if party.controller_of(command.member_id) == controller_id:
        return [Rejection(code="party.control.unchanged", params={"character": command.member_id})], []
    return [], _set_controller(party, command.member_id, controller_id)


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
    # A companion's controller is a player character, so the companions this member ran pass on before the member
    # stops being one.
    passed_on = _pass_on_companions(session, member_id)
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
    events.extend(passed_on)
    return [], events


def _handle_make_player_character(session, command: MakePlayerCharacter) -> tuple[list[Rejection], list[Event]]:
    party: Party = session.party
    member_id = command.member_id
    if not _is_member(party, member_id):
        return _unknown_member(member_id), []
    if party.kind_of(member_id) is MemberKind.PLAYER_CHARACTER:
        return [Rejection(code="party.kind.unchanged", params={"character": member_id})], []
    return [], _become_player_character(party, member_id)


def _become_player_character(party: Party, member_id: str) -> list[Event]:
    """Delete the record of a retainer or a companion, which makes them a player character, and return the events.

    `MakePlayerCharacter` and `PromoteRetainer` both come here once their checks have passed. What the record held
    goes with it: the pay owed, the unsettled flag, and a desertion.
    """
    previous_kind = party.kind_of(member_id)
    previous_controller = party.controller_of(member_id)
    _drop_record(party, member_id)
    return [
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


def _named_at(command: Command, path: str) -> tuple[str, ...]:
    """The ids at one path of `command_order_fields`, in the command's order, without the `None` of an unset field."""
    found: list = [command]
    for step in path.split("."):
        name = step.removesuffix("[]")
        found = [getattr(value, name) for value in found]
        if step.endswith("[]"):
            found = [entry for entries in found for entry in entries]
    return tuple(value for value in found if value is not None)


def _sellers(session, command: SellTreasure) -> tuple[str, ...]:
    """The members who carry the valuables a sale names, in marching order, found as the handler finds them."""
    from osrlib.crawl import _town

    carriers = {_town._valuable_carrier(session, item_id)[0] for item_id in command.item_ids}
    return tuple(member_id for member_id in map(_member_id, session.party.members) if member_id in carriers)


def _turn_enders(session, command: EndTacticalTurn) -> tuple[str, ...]:
    """The members whose turns the command ends, read from the function its handler ends them with."""
    if command.character_id is not None:
        return (command.character_id,)
    if session.battle is None or session.battle.grid is None:
        return ()
    from osrlib.crawl import _tactical_turns

    return _tactical_turns._turn_enders(session, session.battle.grid, None)


# tests/test_member_control.py::TestEndingEveryTurnOrdersTheMembersWhoseTurnsEnd and
# tests/test_command_permission.py::TestASaleOrdersTheCarriers compare these two with what their handlers do. An entry
# added here needs a test like them, and has to read what the handler reads, not what a view lists.
_ORDERS_FROM_THE_SESSION: dict[type[Command], Callable[..., tuple[str, ...]]] = {
    SellTreasure: _sellers,
    EndTacticalTurn: _turn_enders,
}
"""The commands whose members the session has to work out. Every other command orders the members its
`command_order_fields` identify, so the published path and the answer come from one place."""


def _ordered_members(session, command: Command) -> tuple[str, ...]:
    """The ids of the party members `command` gives orders to, each once.

    `GameSession.ordered_members` documents the contract. An id the command names that is no party member is left
    out, because the session refuses the command for it. For `DismissRetainer` and `PromoteRetainer` the member is
    the retainer, who does nothing: the command is their controller's decision, so it's authorized as an order to them.
    """
    if type(command) not in ALL_COMMAND_CLASSES:
        raise ValueError(f"no handler for command type {getattr(command, 'command_type', type(command).__name__)!r}")
    read = _ORDERS_FROM_THE_SESSION.get(type(command))
    if read is not None:
        named = read(session, command)
    else:
        named = tuple(member_id for path in command.command_order_fields for member_id in _named_at(command, path))
    member_ids = {member.id for member in session.party.members}
    return tuple(member_id for member_id in dict.fromkeys(named) if member_id in member_ids)


# ---------------------------------------------------------------------------- whether a player may give an order


def _referee_absent(session) -> bool:
    """Whether the ruleset says that no referee runs this table."""
    return session.ruleset.referee == "absent"


def _referee_controls(session, member_id: str) -> bool:
    """Whether the referee gives a member's orders: nobody controls the member, at a table that has a referee."""
    return session.party.controller_of(member_id) is None and not _referee_absent(session)


def _order_refusal(session, member_id: str) -> Rejection | None:
    """Why no player may give a member orders, or `None` when a player may.

    This is the one rule behind `GameSession.command_permission` and the `ordered_by` of the player view.
    """
    if not _referee_controls(session, member_id):
        return None
    record = session.party.retainer_record(member_id)
    if record is not None and record.deserting:
        return Rejection(code="party.control.deserting", params={"character": member_id})
    return Rejection(code="party.control.referee_controls", params={"character": member_id})


def _ordered_by(session, member_id: str) -> str | None:
    """The player character whose player may give a member's orders, or `None` when there is none."""
    return None if _order_refusal(session, member_id) is not None else session.party.controller_of(member_id)


def _closes_the_round(command: Command, member_id: str) -> bool:
    """Whether the command gives a deserter only what a battle's round needs from them to close.

    That's their own entry among the round's declarations, or the end of their turn on the grid. A round never closes
    without it, so any player may send it for a deserter whose orders the referee has. The referee gives every other
    order: a move on the grid, and a trade of places with a member who falls back and names the deserter, whether or
    not the deserter has an entry of their own in the same round.
    """
    if isinstance(command, ResolveBattleRound):
        return all(declaration.replacement_id != member_id for declaration in command.declarations)
    return isinstance(command, DeclareTacticalRound | EndTacticalTurn)


def _command_permission(session, command: Command) -> CommandPermission:
    """Whether a player may send `command` now. `GameSession.command_permission` documents the contract."""
    ordered = session.ordered_members(command)
    rejections: list[Rejection] = []
    if command.command_kind is CommandKind.REFEREE:
        rejections.append(Rejection(code="session.command.referee_only", params={"command_type": command.command_type}))
    for member_id in ordered:
        refusal = _order_refusal(session, member_id)
        if refusal is None or (refusal.code == "party.control.deserting" and _closes_the_round(command, member_id)):
            continue
        rejections.append(refusal)
    return CommandPermission(
        allowed=not rejections,
        members=tuple(
            OrderedMember(member_id=member_id, controller_id=session.party.controller_of(member_id))
            for member_id in ordered
        ),
        rejections=tuple(rejections),
    )

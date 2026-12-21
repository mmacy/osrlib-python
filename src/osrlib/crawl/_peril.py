"""Retainers in peril: the loyalty checks a session rolls, desertion, and a deserter's departure.

The OSE SRD's Retainers page says "Retainers do not make morale checks in combat, but a loyalty check may be
required in extreme peril", has the check made "In situations of unexpectedly great danger", and says of a retainer
who fails that "the retainer will likely flee". This module is where the session acts on those three sentences:

- `_after_command` runs at the end of every accepted command. It rolls the checks the session calls for itself,
  while [`Ruleset.retainer_peril_checks`][osrlib.core.ruleset.Ruleset.retainer_peril_checks] is on, and then has
  each deserter who can leave do so.
- `_handle_check_loyalty` is the referee's [`CheckLoyalty`][osrlib.crawl.commands.CheckLoyalty], which rolls one
  check whenever the referee or an adventure's trigger calls for it.
- `_deserting` is what the battle and the encounter read to refuse a deserter's orders.

A party with no retainers leaves every function here at its first line, so it rolls nothing and never creates the
`"loyalty"` stream, which a save would otherwise list.
"""

from collections.abc import Callable, Sequence

from osrlib.core.combat import incapacitated
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import ConditionGainedEvent, Event
from osrlib.core.items import Coins, MagicItemInstance
from osrlib.core.retainers import LOYALTY_STREAM, check_loyalty
from osrlib.core.validation import Rejection
from osrlib.crawl.commands import CheckLoyalty, SessionMode
from osrlib.crawl.events import ControlChangedEvent, RetainerSetEvent
from osrlib.crawl.party import (
    LoyaltyCheckCause,
    MemberLeaveReason,
    RetainerRecord,
    _drop_record,
    _put_retainer,
    _stands,
)

__all__ = []

_FELLED = (Condition.DEAD.value, Condition.PETRIFIED.value)
"""The conditions that count as an employer's fall: killed, or turned to stone."""

_NO_ENCOUNTER_MODES = (SessionMode.TOWN, SessionMode.EXPLORING)
"""The modes a deserter leaves in: the two with no encounter open, which are the modes `RemoveMember` is legal in."""


def _deserting(session, member_id: str) -> bool:
    """Whether a member is a retainer who is deserting. The call reads the party's records and takes no draw."""
    party = session.party
    if not party.retainers:
        return False
    record = party.retainer_record(member_id)
    return record is not None and record.deserting


def _selected(session) -> list[str]:
    """The ids the retainers selector stands for: each retainer who is alive and isn't deserting, in marching order.

    These are the retainers a `CheckLoyalty` accepts, so the session never refuses a command the selector expanded to.
    """
    party = session.party
    if not party.retainers:
        return []
    selected = []
    for member in party.members:
        record = party.retainer_record(member.id)
        if record is not None and not record.deserting and not has_condition(member, Condition.DEAD):
            selected.append(member.id)
    return selected


# ---------------------------------------------------------------------------- the checks


def _open_battle(session) -> None:
    """Record who begins a battle, for the retainers' loyalty checks in it.

    `start_battle` calls this as the battle opens, before anyone has fallen in it. It records nothing for a party
    with no retainers, or with the session's own checks turned off, so such a battle serializes as it did before the
    record existed.
    """
    state = session.battle
    if state is None or not session.party.retainers or not session.ruleset.retainer_peril_checks:
        return
    state.peril = _new_record(session)


def _new_record(session):
    from osrlib.crawl.battle import BattlePeril

    return BattlePeril(began=[member.id for member in session.party.members if _stands(member)])


def _after_command(session, events: Sequence[Event]) -> list[Event]:
    """Roll the loyalty checks this command called for, have the deserters who can leave do so, and return the events.

    `GameSession.execute` calls this once for each accepted command, after the handler and before the steps that
    settle the party's light and check for a wipe. `events` is what the command has reported so far, which is where
    an employer's fall is read from. The call draws from the `"loyalty"` stream only when a retainer checks.
    """
    if not session.party.retainers or session.mode in (SessionMode.GAME_OVER, SessionMode.VICTORY):
        return []
    reported: list[Event] = []
    if session.ruleset.retainer_peril_checks:
        reported.extend(_checks_in_peril(session, events))
    reported.extend(_departures(session))
    return reported


def _checks_in_peril(session, events: Sequence[Event]) -> list[Event]:
    """Roll each loyalty check the session owes after a command, in the order the adaptations register states.

    Outside a battle, the retainers of an employer who fell in this command check, in marching order. In a battle,
    the battle's record says which employers have fallen and who has checked, so each retainer checks once for each
    cause, and one who couldn't act when the cause arose checks when they can. The `employer_fell` checks come first,
    then the `half_fallen` checks, each in marching order, and a retainer who failed the first makes no second.
    """
    party = session.party
    felled = _employers_felled(party, events)
    state = session.battle
    if state is None:
        if not felled:
            return []
        return _roll_each(session, LoyaltyCheckCause.EMPLOYER_FELL, lambda record: record.employer_id in felled, None)
    if state.peril is None:
        # The first member became a retainer after the battle opened, so the members standing now began it.
        state.peril = _new_record(session)
    peril = state.peril
    newly = [employer_id for employer_id in felled if employer_id not in peril.employers_fallen]
    if newly:
        peril.employers_fallen = [*peril.employers_fallen, *newly]
    # An employer brought back before a helpless retainer could check is no longer a cause.
    down = [member.id for member in party.members if member.id in peril.employers_fallen and not _stands(member)]
    reported = _roll_each(session, LoyaltyCheckCause.EMPLOYER_FELL, lambda record: record.employer_id in down, peril)
    began = [member for member in party.members if member.id in peril.began]
    if began and 2 * sum(incapacitated(member) for member in began) >= len(began):
        reported.extend(_roll_each(session, LoyaltyCheckCause.HALF_FALLEN, lambda record: True, peril))
    return reported


def _employers_felled(party, events: Sequence[Event]) -> list[str]:
    """The members with a retainer whom these events killed or turned to stone, and who are still down, in event order.

    A monster's id is never a member's, so its death never counts.
    """
    employers = {record.employer_id for record in party.retainers}
    members = {member.id: member for member in party.members}
    felled: list[str] = []
    for event in events:
        if not isinstance(event, ConditionGainedEvent) or event.condition not in _FELLED:
            continue
        target_id = event.target_id
        if target_id in employers and target_id not in felled and not _stands(members[target_id]):
            felled.append(target_id)
    return felled


def _roll_each(session, cause: LoyaltyCheckCause, applies: Callable[[RetainerRecord], bool], peril) -> list[Event]:
    """Roll one cause's check for each retainer it applies to who can check, in marching order.

    A retainer can check when they're alive, aren't deserting, and can act: one who is asleep, paralysed, or turned to
    stone doesn't know the danger they're in. With a battle's record in `peril`, a retainer who has checked for the
    cause in this battle doesn't check again, and each check rolled is recorded.
    """
    party = session.party
    reported: list[Event] = []
    for member in party.members:
        record = party.retainer_record(member.id)
        if record is None or record.deserting or incapacitated(member) or not applies(record):
            continue
        if peril is not None:
            done = peril.checked.get(member.id, [])
            if cause.value in done:
                continue
            peril.checked = {**peril.checked, member.id: [*done, cause.value]}
        reported.extend(_roll(session, record, cause))
    return reported


def _roll(session, record: RetainerRecord, cause: LoyaltyCheckCause, modifier: int = 0) -> list[Event]:
    """Roll one retainer's loyalty check, have them desert if it fails, and return the events."""
    result = check_loyalty(
        record.member_id,
        record.loyalty,
        modifier=modifier,
        cause=cause.value,
        stream=session.streams.get(LOYALTY_STREAM),
    )
    reported: list[Event] = list(result.events)
    if not result.passed:
        reported.extend(_desert(session, record, cause))
    return reported


def _desert(session, record: RetainerRecord, cause: LoyaltyCheckCause) -> list[Event]:
    """Set a retainer deserting, give their orders to the referee, and return the events that tell the players.

    The retainer's terms come first, with `deserting` set, and then the change of control with the cause of the
    check. A retainer the referee already ran has no orders to change hands, so only the terms are reported. Neither
    event contains the roll or the loyalty score.
    """
    deserter = record.model_copy(update={"deserting": True, "controller_id": None})
    _put_retainer(session.party, deserter)
    reported: list[Event] = [
        RetainerSetEvent(
            character_id=deserter.member_id,
            employer_id=deserter.employer_id,
            wage_cp_per_day=deserter.wage_cp_per_day,
            treasure_share_pct=deserter.treasure_share_pct,
            xp_share_pct=deserter.xp_share_pct,
            owed_cp=deserter.owed_cp,
            deserting=True,
        )
    ]
    if record.controller_id is not None:
        reported.append(
            ControlChangedEvent(
                code="session.retainer.deserting",
                character_id=deserter.member_id,
                controller_id=None,
                previous_controller_id=record.controller_id,
                cause=cause,
            )
        )
    return reported


def _handle_check_loyalty(session, command: CheckLoyalty) -> tuple[list[Rejection], list[Event]]:
    party = session.party
    member = next((member for member in party.members if member.id == command.member_id), None)
    params: dict[str, int | str | tuple[int | str, ...]] = {"character": command.member_id}
    if member is None:
        return [Rejection(code="session.command.unknown_member", params=params)], []
    record = party.retainer_record(command.member_id)
    if record is None:
        kind = party.kind_of(command.member_id).value
        return [Rejection(code="party.loyalty.not_a_retainer", params={**params, "kind": kind})], []
    if has_condition(member, Condition.DEAD):
        return [Rejection(code="party.member.dead", params=params)], []
    if record.deserting:
        return [Rejection(code="party.loyalty.already_deserting", params=params)], []
    return [], _roll(session, record, LoyaltyCheckCause.RULING, command.modifier)


_HANDLERS = {CheckLoyalty: _handle_check_loyalty}


# ---------------------------------------------------------------------------- the departure


def _departures(session) -> list[Event]:
    """Take each deserter who can leave out of the party, in marching order, and return the events.

    A deserter leaves when no encounter is open, they can walk, and another member would still stand once they're
    gone. One who is dead never leaves, one who is asleep, paralysed, or turned to stone waits until they can walk,
    and one who is the only member standing stays, because a party with nobody standing has lost the game and a
    desertion doesn't decide that. Each stays deserting, so each leaves at the end of the first command after which
    they can.
    """
    party = session.party
    if session.mode not in _NO_ENCOUNTER_MODES or not any(record.deserting for record in party.retainers):
        return []
    reported: list[Event] = []
    for member in list(party.members):
        if not _deserting(session, member.id) or incapacitated(member):
            continue
        staying = [other for other in party.members if other is not member]
        if not any(_stands(other) for other in staying):
            continue
        reported.extend(_leave(session, member, staying))
    return reported


def _leave(session, deserter, staying: list) -> list[Event]:
    """Take one deserter out of the party through the session's one removal path, and return the events.

    What the adventure depends on passes to the first member still standing first, and everything else the deserter
    carries leaves with them.
    """
    from osrlib.crawl import session as session_module

    # The first member who can act takes what the adventure needs, and when none can, the first who stands.
    recipient = next((other for other in staying if not incapacitated(other)), None)
    if recipient is None:
        recipient = next(other for other in staying if _stands(other))
    reported = _hand_over_needed(session, deserter, recipient)
    _drop_record(session.party, deserter.id)
    reported.extend(
        session_module._remove_one_member(session, deserter, None, removed_with=None, reason=MemberLeaveReason.DESERTED)
    )
    return reported


def _hand_over_needed(session, deserter, recipient) -> list[Event]:
    """Give `recipient` each thing the deserter carries that the adventure depends on, and return the events.

    The things are the ones `RemoveMember` refuses to let leave the game: `_quest_item_ids` lists them, and they're
    matched as `_quest_item_carried` matches them. The hand-over is a `GiveItems` of them all, so a worn magic item's
    effects end with events and a burning lantern arrives burning. A cursed item moves too, with its curse hidden
    again, because the curse held only its wearer, who has left.
    """
    from osrlib.crawl import _items
    from osrlib.crawl import session as session_module
    from osrlib.crawl._magic_items import _carry_sword_flames

    needed = session_module._quest_item_ids(session)
    if not needed:
        return []
    item_ids: list[str] = []
    for instance in deserter.inventory.all_instances():
        if instance.quantity < 1:
            continue
        if isinstance(instance, MagicItemInstance):
            if instance.template_id in needed and instance.template_id not in session.valuable_ids:
                instance.cursed_revealed = False
                item_ids.append(instance.instance_id)
        elif instance.template.id in needed and instance.template.id not in session.valuable_ids:
            item_ids.extend([instance.template.id] * instance.quantity)
    item_ids.extend(
        valuable.instance_id
        for valuable in deserter.inventory.valuables
        if valuable.authored_id and valuable.authored_id in needed
    )
    if not item_ids:
        return []
    reported = _items._apply_give(session, deserter, recipient, tuple(item_ids), Coins())
    # A burning sword's light goes to the recipient with the sword, before the deserter's effects leave.
    reported.extend(_carry_sword_flames(session))
    return reported

"""Retainers in peril: the loyalty checks a session rolls, desertion, and a deserter's departure.

The OSE SRD's Morale page says "Retainers do not make morale checks in combat, but a loyalty check may be required
in extreme peril". Its Retainers page has the check made "In situations of unexpectedly great danger", and says of
a retainer who fails that "the retainer will likely flee". This module is where the session acts on those three
sentences:

- `_after_command` runs at the end of every accepted command. It rolls the checks the session calls for itself,
  while [`Ruleset.retainer_peril_checks`][osrlib.core.ruleset.Ruleset.retainer_peril_checks] is on, and then has
  each deserter who can leave do so.
- `_sync_treasure_baselines` copies each retainer's entry in `GameSession.treasure_baselines_cp`, what they
  brought on the adventure, into their record's `treasure_baseline_cp`, where the referee reads it.
- `_handle_check_loyalty` is the referee's [`CheckLoyalty`][osrlib.crawl.commands.CheckLoyalty], which rolls one
  check whenever the referee or an adventure's trigger calls for it.
- `_flees_service` is what the battle and the encounter read to refuse a deserter's orders.

A party with no retainers leaves every function here at its first line, so it rolls nothing and never creates the
`"loyalty"` stream, which a save would otherwise list.
"""

from collections.abc import Callable, Sequence

from osrlib.core.combat import cannot_move, incapacitated
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import ConditionGainedEvent, Event
from osrlib.core.retainers import LOYALTY_STREAM, check_loyalty
from osrlib.core.validation import Rejection
from osrlib.crawl._member_facts import _player_character_stands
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


def _flees_service(session, member_id: str) -> bool:
    """Whether a member is a deserter whom the desertion binds: one who only flees, and leaves when they can.

    A deserter flees from the player characters they worked for. While no player character stands, there's nobody to
    flee from and nobody else to carry the party home, so a deserter takes orders as a retainer in service does, in a
    battle of either kind and in an encounter. The record keeps `deserting`, so they're bound again as soon as a
    player character stands. Every check that refuses a deserter's order asks this and not `_deserting`. The call
    reads the party and takes no draw.
    """
    return _deserting(session, member_id) and _player_character_stands(session)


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

    `start_battle` calls this as the battle opens, before anyone has fallen in it. A member who is already dead,
    paralysed, turned to stone, or asleep doesn't begin the battle, so the opening itself is never half the party
    fallen. It records nothing for a party with no retainers, or with the session's own checks turned off, so such
    a battle serializes as it did before the record existed.
    """
    state = session.battle
    if state is None or not session.party.retainers or not session.ruleset.retainer_peril_checks:
        return
    state.peril = _new_record(session)


def _new_record(session):
    from osrlib.crawl.battle import BattlePeril

    return BattlePeril(began=[member.id for member in session.party.members if not incapacitated(member)])


def _after_command(session, events: Sequence[Event]) -> list[Event]:
    """Roll the loyalty checks this command called for, have the deserters who can leave do so, and return the events.

    `GameSession.execute` calls this once for each accepted command, after the handler and before the steps that
    settle the party's light and check for a wipe. `events` is what the command has reported so far, which is where
    an employer's fall is read from. The call draws from the `"loyalty"` stream only when a retainer checks.
    """
    if not session.party.retainers:
        return []
    # A member this command made a retainer gets their baseline in their record, even in a game that has ended, so
    # the record and the session agree in every save.
    _sync_treasure_baselines(session)
    if session.mode in (SessionMode.GAME_OVER, SessionMode.VICTORY):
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

    A retainer who is deserting when the cause arises has already fled from the danger, so the cause is recorded as
    checked for them with no roll. A referee who then rules that they stay, by clearing `deserting`, isn't
    overruled by a check for it in the same command or later in the battle. A retainer who can't act is different:
    their check stays owed until they can.
    """
    party = session.party
    reported: list[Event] = []
    for member in party.members:
        record = party.retainer_record(member.id)
        if record is None or not applies(record):
            continue
        if not record.deserting and incapacitated(member):
            continue
        if peril is not None:
            done = peril.checked.get(member.id, [])
            if cause.value in done:
                continue
            peril.checked = {**peril.checked, member.id: [*done, cause.value]}
        if not record.deserting:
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

    The retainer's terms come first, with `deserting` set and the cause of the check, and then the change of control
    with the same cause. A retainer the referee already ran has no orders to change hands, so only the terms are
    reported. The same goes at a table with no referee, where the employer's player keeps the orders until the deserter
    leaves. Neither event contains the roll or the loyalty score.
    """
    controller_id = record.controller_id if session.ruleset.referee == "absent" else None
    deserter = record.model_copy(update={"deserting": True, "controller_id": controller_id})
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
            cause=cause,
        )
    ]
    if record.controller_id != controller_id:
        reported.append(
            ControlChangedEvent(
                code="session.retainer.deserting",
                character_id=deserter.member_id,
                controller_id=controller_id,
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

    A deserter leaves when no encounter is open, they can move, and a player character stands. One who is dead never
    leaves, and one who is asleep, paralysed, turned to stone, or caught in a *web* waits until they can move, which
    is the test a battle uses to let a deserter hold instead of retreat. While no player character stands, nobody
    leaves, because the players may need any of them to go on, and a party with nobody standing has lost the game,
    which a desertion doesn't decide. Each stays deserting, so each leaves at the end of the first command after
    which they can: the one that promotes, enrols, or revives a player character sends the deserters away.
    """
    party = session.party
    if session.mode not in _NO_ENCOUNTER_MODES or not any(record.deserting for record in party.retainers):
        return []
    # The player character who stands is no deserter, so one still stands after each departure.
    if not _player_character_stands(session):
        return []
    reported: list[Event] = []
    for member in list(party.members):
        if not _deserting(session, member.id) or cannot_move(member):
            continue
        reported.extend(_leave(session, member))
    return reported


def _leave(session, deserter) -> list[Event]:
    """Take one deserter out of the party through the session's one removal path, and return the events.

    The removal path gives what the adventure depends on to the first member still standing, and everything else
    the deserter carries leaves with them. Their record is deleted first, as the path expects. The path takes off
    the treasure snapshot only what the deserter brought on the adventure, from `GameSession.treasure_baselines_cp`.

    A deserter who is still owed pay has left their employer unpaid, which costs the employer 1 reputation, to -2
    at worst, while the employer is a member of the party. That event follows the removal's.
    """
    from osrlib.crawl import hiring
    from osrlib.crawl import session as session_module

    party = session.party
    record = party.retainer_record(deserter.id)
    _drop_record(party, deserter.id)
    reported = session_module._remove_one_member(
        session,
        deserter,
        None,
        removed_with=None,
        reason=MemberLeaveReason.DESERTED,
    )
    if record.owed_cp > 0 and any(member.id == record.employer_id for member in party.members):
        reported.extend(hiring._lower_reputation(session, record.employer_id))
    return reported


# ---------------------------------------------------------------------------- the treasure baseline


def _sync_treasure_baselines(session) -> None:
    """Copy each retainer's entry in `GameSession.treasure_baselines_cp` into their record's `treasure_baseline_cp`.

    The session's entries are the one source of what each member brought on the adventure under way, and a
    retainer's record contains a copy of theirs for the referee. With no snapshot taken, which is the state in
    town, every record's baseline is `None`. A member who became a retainer during the adventure keeps the entry
    they already had, so their record gets what they brought, and nothing they found since.

    `_after_command` calls this at the end of each accepted command of a game with retainers, so a command that
    writes a record doesn't have to. It takes no draw, and it writes a record only when the baseline changes.
    """
    party = session.party
    if not party.retainers:
        return
    tracking = session.treasure_snapshot_cp is not None
    for record in list(party.retainers):
        baseline_cp = session.treasure_baselines_cp.get(record.member_id) if tracking else None
        if baseline_cp != record.treasure_baseline_cp:
            _put_retainer(party, record.model_copy(update={"treasure_baseline_cp": baseline_cp}))


def _lower_treasure_baseline(session, member_id: str, amount_cp: int) -> None:
    """Lower a member's treasure baseline by what they paid, because what they brought is spent before what they found.

    The baseline, the member's entry in `GameSession.treasure_baselines_cp`, is what they brought on the adventure, and
    a member who leaves takes no more than that off the treasure snapshot. This function changes only the baseline.
    The caller decides whether the payment lowers the return award. Two callers use it:

    - `_pay._pay`, for a retainer's wage. A wage isn't treasure lost: the caller adds it to
      `GameSession.adventure_wages_cp`, which the award adds back. Without the lower baseline, a payer who leaves
      later would take the wage off the snapshot a second time.
    - `_feature_use._pay_price`, for the coin and the valuables a member gives as the price of a use. A price is
      treasure lost: nothing adds it back, so the award is smaller by it. Without the lower baseline, a payer who
      leaves later would take brought value they had already spent off the snapshot, and the award would get the price
      back.

    The baseline stops at zero. With no adventure under way, or for a member with no baseline, nothing changes.
    """
    from osrlib.crawl import session as session_module

    if amount_cp <= 0 or member_id not in session.treasure_baselines_cp:
        return
    session_module._set_treasure_baseline(session, member_id, session.treasure_baselines_cp[member_id] - amount_cp)

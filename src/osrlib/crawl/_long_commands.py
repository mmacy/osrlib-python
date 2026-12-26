"""The commands that run several short ones: a rest of several days, and a wait until a pursuit ends.

`GameSession.execute` hands such a command here. The session carries out one short command after another, a one-day
`Rest` or a one-round `Wait`, each with everything `execute` does for a command: the retainers' loyalty checks, the
death records, the held commands, and the listeners. So a long command draws the dice and emits the events of the
short ones by construction, and this module decides only when to stop.

The command log gets the short commands, with whatever the listeners ran between them, and never the long command. A
replay has no listeners, so it has to run each day and each listener's command in the order they happened. A long rest
then runs a `ConcludeRest`, which emits the rest's ending event, so the log has that event's command too.
"""

from typing import Literal

from osrlib.core.combat import incapacitated
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import Event
from osrlib.crawl._party_members import _afraid
from osrlib.crawl.commands import Command, CommandResult, ConcludeRest, Rest, SessionMode, Wait
from osrlib.crawl.events import RestedEvent

__all__ = []


def _is_long(command: Command) -> bool:
    """Whether the command stands for several short ones."""
    return (isinstance(command, Rest) and command.days > 1) or (
        isinstance(command, Wait) and command.until_pursuit_ends
    )


def _run(session, command: Command) -> CommandResult:
    """Carry out a long command, and return the result with every short command's events."""
    if isinstance(command, Rest):
        return _run_rest(session, command)
    assert isinstance(command, Wait)
    return _run_pursuit(session, command)


# ---------------------------------------------------------------------- a rest of several days


def _run_rest(session, command: Rest) -> CommandResult:
    """Rest one day at a time until the days asked for have passed or something ends the rest.

    A day that ends the session ends the rest with nothing after the session's ending event.
    """
    day = command.model_copy(update={"days": 1})
    events: list[Event] = []
    days = 0
    reason: Literal["completed", "interrupted", "death", "changed", "food", "water"] | None = None
    while reason is None:
        before, party = _whereabouts(session), _living_and_dead(session)
        result = session._execute_one(day)
        if not result.accepted:
            # The mode check is the one refusal, and a rest that changed the mode has already ended.
            return result
        events.extend(result.events)
        if session.mode.terminal:
            return CommandResult(accepted=True, events=tuple(events))
        rested = next(event for event in result.events if isinstance(event, RestedEvent))
        now = _living_and_dead(session)
        died = any(dead and not party.get(member_id, False) for member_id, dead in now.items())
        if rested.code == "exploration.rest.interrupted":
            # On the road only a death cuts a day short.
            reason = "death" if died and session.mode is SessionMode.TRAVELING else "interrupted"
            break
        days += 1
        if days == command.days:
            reason = "completed"
        elif died:
            reason = "death"
        elif _whereabouts(session) != before or not party.keys() <= now.keys():
            reason = "changed"
        else:
            reason = _provisions_short(session)
    conclusion = ConcludeRest(
        reason=reason, days=days, days_asked=command.days, rounds_total=session.clock.rounds, source=command.source
    )
    events.extend(session._execute_one(conclusion).events)
    return CommandResult(accepted=True, events=tuple(events))


def _living_and_dead(session) -> dict[str, bool]:
    """Whether each member is dead, by id, so a day's end shows who died and who left."""
    return {member.id: has_condition(member, Condition.DEAD) for member in session.party.members}


def _whereabouts(session) -> tuple:
    """The session's mode and the party's place: what a day of rest leaves as it was."""
    location, journey = session.dungeon_state.location, session.party_state.journey
    on_map = None if journey is None else (journey.at, journey.town)
    return session.mode, location.kind, location.dungeon_id, location.level_number, location.position, on_map


def _provisions_short(session) -> Literal["food", "water"] | None:
    """What the party will go short of at the next feeding, food first, or `None` in town or when it has enough.

    It asks the functions `consume_provisions` feeds and waters the party with, so the two can't disagree.
    """
    from osrlib.crawl import exploration

    if session.dungeon_state.location.kind == "town":
        return None
    members = exploration._provisioned_members(session)
    if sum(sum(exploration._ration_counts(member).values()) for member in members) < len(members):
        return "food"
    if members and not any(exploration._carries_water(member) for member in members):
        return "water"
    return None


# ---------------------------------------------------------------------- a pursuit


def _run_pursuit(session, command: Wait) -> CommandResult:
    """Wait one round at a time until the pursuit ends or changes.

    The first round goes with the command's own checks, so a refusal comes before anything runs. A pursuit ends after
    `PURSUIT_ROUND_CAP` rounds at most.
    """
    from osrlib.crawl import encounter

    refused = _pursuit_refusal(session, command)
    if refused is not None:
        return refused
    round_ = command.model_copy(update={"until_pursuit_ends": False})
    events: list[Event] = []
    while True:
        pursuit = session.encounter.pursuit
        before = _chase(session)
        result = session._execute_one(round_)
        events.extend(result.events)
        state = session.encounter
        if session.mode is not SessionMode.ENCOUNTER or state is None or state.pursuit is not pursuit:
            break
        # With no pursuer left, the next round is the party's escape, and there's nothing to choose.
        if _chase(session) != before and encounter._chase_pursuers(session, pursuit):
            break
    return CommandResult(accepted=True, events=tuple(events))


def _pursuit_refusal(session, command: Wait) -> CommandResult | None:
    """Refuse the command as `execute` would, through the mode check and the handler, when no pursuit is running."""
    if (
        session.mode is SessionMode.ENCOUNTER
        and session.encounter is not None
        and session.encounter.pursuit is not None
    ):
        return None
    return session._execute_one(command)


def _chase(session) -> tuple:
    """What the players weigh in a chase, apart from the gap: who can act, how fast each side runs, and who pursues."""
    from osrlib.crawl import battle, encounter

    party = session.party
    members = []
    for member in party.members:
        record = party.retainer_record(member.id)
        members.append(
            (
                member.id,
                has_condition(member, Condition.DEAD),
                incapacitated(member),
                has_condition(member, Condition.CONFUSED),
                _afraid(member),
                record is not None and record.deserting,
            )
        )
    pursuers = encounter._chase_pursuers(session, session.encounter.pursuit)
    rates = [(group.id, battle._group_run_rate(session, group)) for group in pursuers]
    return tuple(members), encounter._party_run_rate(session), tuple(rates)

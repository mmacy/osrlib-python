"""The party's trips from town: who is on one, what settles it, and whether it ends in a win or a fall.

A trip opens when the party goes into a dungeon, by `EnterDungeon` or by a `PlaceParty`, and stays open until
`_settle_expedition` pays for it. `TravelToTown`, `EndExpedition`, a `PlaceParty` with `ends_expedition`, and a quest
that wins on completion all settle it there, so a trip pays the same whichever of them closes it. The adventure is won
here too, because a win waits for the trip to be settled, and so are the refusals that a fallen party gets.
"""

from osrlib.core.events import Event
from osrlib.core.ruleset import XpAwardTiming
from osrlib.core.validation import Rejection
from osrlib.crawl import _pay
from osrlib.crawl.commands import CompleteQuest, EndExpedition, EnterDungeon, SessionMode
from osrlib.crawl.events import AdventureCompletedEvent
from osrlib.crawl.narrative import _speaker
from osrlib.crawl.party import _anyone_standing, _stands
from osrlib.crawl.quests import QuestSpec

# ---------------------------------------------------------------------------- setting out


def _join_expedition(session) -> None:
    """Put everyone in the party on the open trip.

    The session calls it when a member joins in a dungeon, and when the party goes back into one with a trip open.
    """
    trip = session.party_state.expedition
    if trip is not None:
        trip.members.extend(member.id for member in session.party.members if member.id not in trip.members)


def _fallen_refusal(session) -> Rejection | None:
    """The refusal of an order that carries on, while nobody the party had when it fell stands again, or `None`."""
    return Rejection(code="party.fallen") if session.party_state.fallen else None


def _setting_out_refusal(session) -> Rejection | None:
    """Why the party can't set out for any dungeon now, or `None` when it can.

    A party that has fallen goes nowhere, and neither does one that can't walk. Then a trip that's still open has to be
    ended, and the retainers who came back from the last one have to be settled with. The check reads state and takes no
    draw.
    """
    from osrlib.crawl._arrival import _cannot_move_rejection

    if (refusal := _fallen_refusal(session) or _cannot_move_rejection(session)) is not None:
        return refusal
    if session.party_state.expedition is not None:
        return Rejection(code="town.expedition.open")
    return _pay._unsettled_refusal(session)


def _town_enter_dungeon_rejections(session) -> tuple[Rejection, ...]:
    """The view's `town_enter_dungeon_rejections`: what any `EnterDungeon` would get now, whatever dungeon it names."""
    if session.mode not in EnterDungeon.allowed_modes:
        return ()
    refusal = _setting_out_refusal(session)
    return () if refusal is None else (refusal,)


# ---------------------------------------------------------------------------- settling


def _settle_expedition(session) -> list[Event]:
    """Pay what the open trip earned to those who were on it, close it, and return the events.

    The return award comes first, when the ruleset pays on the return, and then the retainers' shares of the treasure
    come due. With no trip open, nothing happens.
    """
    trip = session.party_state.expedition
    if trip is None:
        return []
    # The shares divide the gain that the return award counts, read before the award closes the trip, so each share is
    # worked out once, whichever award timing is in force.
    gain_cp = _pay._treasure_gain_cp(session)
    events: list[Event] = []
    if session.ruleset.xp_award_timing is XpAwardTiming.ON_RETURN:
        events.extend(session.award_adventure_xp())
    else:
        from osrlib.crawl.session import _end_expedition

        # The party had its experience as it went.
        _end_expedition(session)
    events.extend(_pay._shares_come_due(session, gain_cp, trip.members))
    return events


def _come_home(session, *, settle: bool) -> list[Event]:
    """Do what follows once the party is in town: settle its trip when `settle` is set, and win if it can.

    A party that fell keeps its trip open, for the experience to be paid once somebody is brought back.
    """
    events: list[Event] = []
    if settle and _can_carry_on(session):
        events.extend(_settle_expedition(session))
    events.extend(_win_if_home(session))
    return events


def _handle_end_expedition(session, command: EndExpedition) -> tuple[list[Rejection], list[Event]]:
    if (fallen := _fallen_refusal(session)) is not None:
        return [fallen], []
    if session.party_state.expedition is None:
        return [Rejection(code="town.expedition.none_open")], []
    return [], _come_home(session, settle=True)


# ---------------------------------------------------------------------------- winning


def _can_carry_on(session) -> bool:
    """Whether the party can earn, win, or go on: it hasn't fallen, and somebody stands."""
    return not session.party_state.fallen and _anyone_standing(session.party)


def _conclude_adventure(session, quest: QuestSpec) -> list[Event]:
    """Record the completion of a concluding quest, end the fight if the quest wins here, and return the events.

    `_win_by_completion` follows once the session has settled everything that closing the fight sets off: a deserter
    leaves with what they carry, and a party that the closing turn fells has fallen.
    """
    state = session.adventure_state
    if state.won_round is not None:
        return []
    if state.concluded_by is None:
        state.concluded_by = quest.id
        state.concluded_round = session.clock.rounds
    if session.encounter is None or not _wins_here(session, quest):
        return []
    from osrlib.crawl import encounter

    return encounter.end_encounter(session, "departed")


def _wins_here(session, quest: QuestSpec) -> bool:
    """Whether completing the quest wins the adventure where the party stands.

    A quest that wins on completion doesn't when the session has ended or the party has fallen. Then it counts as one
    that wins on the return.
    """
    return quest.wins_on == "completion" and not session.mode.terminal and _can_carry_on(session)


def _win_by_completion(session, command: CompleteQuest, *, completed_round: int) -> tuple[list[Rejection], list[Event]]:
    """Win the adventure by the concluding quest that this command completed, if it wins now, and return the events.

    A quest that wins on completion settles the trip where the party stands and wins. It takes the place of an earlier
    quest that was still waiting for the party to come home, with `completed_round`, the round before the fight's
    closing turn. Any other wins now only when the party is in town with no trip open.
    """
    state = session.adventure_state
    quest = session.adventure.quest(command.quest_id)
    if state.won_round is not None or not _wins_here(session, quest):
        return [], _win_if_home(session)
    if state.concluded_by != quest.id:
        state.concluded_by = quest.id
        state.concluded_round = completed_round
    return [], [*_settle_expedition(session), *_win(session)]


def _win_if_home(session) -> list[Event]:
    """Win the adventure if its concluding quest is complete and the party is in town with no trip open."""
    state = session.adventure_state
    if (
        state.concluded_by is None
        or state.won_round is not None
        or session.mode is not SessionMode.TOWN
        or session.party_state.expedition is not None
        or not _can_carry_on(session)
    ):
        return []
    return _win(session)


def _win(session) -> list[Event]:
    """Win the adventure by the quest that concluded it. This is the only path into `victory`."""
    state = session.adventure_state
    quest = session.adventure.quest(state.concluded_by)
    state.won_round = session.clock.rounds
    session.mode = SessionMode.VICTORY
    narrative = quest.narrative.completion if quest.narrative is not None else ""
    return [
        AdventureCompletedEvent(
            quest_id=quest.id,
            name=quest.name,
            narrative=narrative or None,
            speaker=_speaker(quest.narrative) or None,
        )
    ]


# ---------------------------------------------------------------------------- falling


def _record_fall(session) -> None:
    """Record who the party's members were when nobody was left standing.

    A newcomer who joined for a rescue and fell too isn't who the party was, so a record that's there already stays.
    """
    if not session.party_state.fallen:
        session.party_state.fallen = [member.id for member in session.party.members]


def _lift_fall(session) -> list[Event]:
    """Let a fallen party go on when somebody who fell stands again, and win what it had only to come home for."""
    fallen = session.party_state.fallen
    if not any(member.id in fallen and _stands(member) for member in session.party.members):
        return []
    session.party_state.fallen = []
    return _win_if_home(session)


_HANDLERS = {
    EndExpedition: _handle_end_expedition,
}

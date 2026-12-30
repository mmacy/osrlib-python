"""Track who took part in a trip, settle its awards, and check for victory or a fall.

Walking home, entering a town from the road, ending a trip in town, a return by placement, and winning on completion
all use `_settle_expedition`. A temporary visit to town leaves the trip open. A fallen party needs a
rescue before it can settle the trip or win. Leaving the adventure ends the session, from town or from the road.
"""

from osrlib.core.character import Character
from osrlib.core.events import Event
from osrlib.core.ruleset import XpAwardTiming
from osrlib.core.validation import Rejection
from osrlib.crawl import _pay
from osrlib.crawl.commands import CompleteQuest, EndExpedition, LeaveAdventure, SessionMode
from osrlib.crawl.events import AdventureCompletedEvent, AdventureLeftEvent, GameOverEvent
from osrlib.crawl.narrative import _speaker
from osrlib.crawl.party import _anyone_standing, _stands
from osrlib.crawl.quests import QuestSpec

# ---------------------------------------------------------------------------- setting out


def _join_expedition(session) -> None:
    """Count new members when they join outside town or leave town on the same trip."""
    trip = session.party_state.expedition
    if trip is not None:
        trip.members.extend(member.id for member in session.party.members if member.id not in trip.members)


def _fallen_refusal(session) -> Rejection | None:
    """Return `party.fallen` until a member present at the fall stands again."""
    return Rejection(code="party.fallen") if session.party_state.fallen else None


def _setting_out_refusal(session) -> Rejection | None:
    """Return the first obstacle to setting out or going on, before checking the destination."""
    from osrlib.crawl._arrival import _cannot_move_rejection

    if (refusal := _fallen_refusal(session) or _cannot_move_rejection(session)) is not None:
        return refusal
    if session.mode is SessionMode.TOWN and session.party_state.expedition is not None:
        return Rejection(code="town.expedition.open")
    return _pay._unsettled_refusal(session)


def _town_enter_dungeon_rejections(session) -> tuple[Rejection, ...]:
    """Show the player the first refusal that applies to every dungeon in town mode."""
    if session.mode is not SessionMode.TOWN:
        return ()
    if session._placed is not None:
        return (Rejection(code="travel.map.use_road"),)
    refusal = _setting_out_refusal(session)
    return () if refusal is None else (refusal,)


# ---------------------------------------------------------------------------- settling


def _award_survivors(session) -> list[Character]:
    """Living members still with the party who took part in the open trip, in marching order."""
    trip = session.party_state.expedition
    if trip is None:
        return []
    return [member for member in session.party.living_members() if member.id in trip.members]


def _settle_expedition(session) -> list[Event]:
    """Award any remaining XP, close the trip, and mark retainer shares due."""
    trip = session.party_state.expedition
    if trip is None:
        return []
    # Calculate shares from the same gain under either XP timing, before the award clears the snapshot.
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
    """Settle a safe return if requested, then check for a pending win."""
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
    """Require someone standing and a successful rescue after a fall."""
    return not session.party_state.fallen and _anyone_standing(session.party)


def _conclude_adventure(session, quest: QuestSpec) -> list[Event]:
    """Record the first concluding quest and close any fight if the party can win here.

    Defer the award until after deserters leave and the engine checks for deaths during the closing turn.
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
    """Return whether the party can win here. After a fall the win waits for a safe return."""
    return quest.wins_on == "completion" and not session.mode.terminal and _can_carry_on(session)


def _win_by_completion(session, command: CompleteQuest, completed_round: int) -> list[Event]:
    """Settle a win on completion, or check for a win in town, if the quest concludes the adventure.

    A quest that wins here takes precedence over a pending return. Record its completion
    before the encounter's closing turn and its victory after that turn.
    """
    state = session.adventure_state
    quest = session.adventure.quest(command.quest_id)
    if not quest.concludes_adventure or state.won_round is not None:
        return []
    if not _wins_here(session, quest):
        return _win_if_home(session)
    if state.concluded_by != quest.id:
        state.concluded_by = quest.id
        state.concluded_round = completed_round
    return [*_settle_expedition(session), *_win(session)]


def _win_if_home(session) -> list[Event]:
    """Win the adventure if its concluding quest is complete and the party is back in town with no trip open."""
    state = session.adventure_state
    if state.concluded_by is None or state.won_round is not None or not _home_to_win(session):
        return []
    return _win(session)


def _home_to_win(session) -> bool:
    """Whether a concluding quest would count as a win on return at this moment."""
    return (
        session.mode is SessionMode.TOWN
        and _town_wins(session)
        and session.party_state.expedition is None
        and _can_carry_on(session)
    )


def _winning_quests(session) -> tuple[str, ...]:
    """The referee's active quests whose completion would call for victory immediately."""
    if session.adventure_state.won_round is not None or session.mode not in CompleteQuest.allowed_modes:
        return ()
    home = _home_to_win(session)
    return tuple(
        quest.id
        for quest in session.adventure.quests
        if quest.concludes_adventure
        and (state := session.quests.get(quest.id)) is not None
        and state.status == "active"
        and (home or _wins_here(session, quest))
    )


def _town_wins(session) -> bool:
    """Return whether the town the party is in counts as the return that wins the adventure."""
    return (
        session._placed is None or session.ruleset.winning_town == "any" or session._town_id == session._placed.home_id
    )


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
    """Record the party at its first fall so a rescuer who also falls can't replace it."""
    if not session.party_state.fallen:
        session.party_state.fallen = [member.id for member in session.party.members]


def _lift_fall(session) -> list[Event]:
    """Clear the fall after a rescue and check whether the party has already met the return conditions."""
    fallen = session.party_state.fallen
    if not any(member.id in fallen and _stands(member) for member in session.party.members):
        return []
    session.party_state.fallen = []
    return _win_if_home(session)


def _end_in_defeat(session) -> list[Event]:
    """End the session in `game_over`. The caller has recorded the fall."""
    session.mode = SessionMode.GAME_OVER
    return [GameOverEvent(cause="party_fallen")]


# ---------------------------------------------------------------------------- leaving


def _handle_leave_adventure(session, command: LeaveAdventure) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl.session import _end_expedition

    if not _can_carry_on(session):
        # Nobody was brought back, so what the open trip would have earned is lost.
        _record_fall(session)
        _end_expedition(session)
        return [], _end_in_defeat(session)
    # On the road the trip goes on in the next adventure on the map.
    if session.mode is SessionMode.TOWN and session.party_state.expedition is not None:
        return [Rejection(code="town.expedition.open")], []
    session.mode = SessionMode.LEFT
    return [], [AdventureLeftEvent()]


_HANDLERS = {
    EndExpedition: _handle_end_expedition,
    LeaveAdventure: _handle_leave_adventure,
}

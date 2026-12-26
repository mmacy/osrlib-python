"""Settle what happened in an adventure while the party was away, when it comes back."""

from osrlib.core.clock import ROUNDS_PER_DAY, GameClock
from osrlib.core.effects import EffectsLedger
from osrlib.core.events import Event
from osrlib.core.validation import Rejection
from osrlib.crawl import _doors
from osrlib.crawl.commands import ResumeAdventure, SessionMode
from osrlib.crawl.events import AdventureResumedEvent


def _handle_resume_adventure(session, command: ResumeAdventure) -> tuple[list[Rejection], list[Event]]:
    """Run the parked effects through the time away, end overdue holds, and report the marks that were missed."""
    state = session.adventure_state
    left, now = state.left_round, session.clock.rounds
    events: list[Event] = [AdventureResumedEvent(rounds_away=now - left)]
    session.player_effect_ids = {**session.player_effect_ids, **state.parked_player_effect_ids}
    parked = EffectsLedger(effects=state.parked_effects)
    events.extend(session._advance_effects(parked, GameClock(rounds=left), now - left))
    # The ledger lists effects in the order they were attached, and the ids of one round tell their order.
    session.ledger.effects = sorted(
        [*session.ledger.effects, *parked.effects],
        key=lambda effect: (effect.attached_round, len(effect.effect_id), effect.effect_id),
    )
    events.extend(_doors._expire_holds(session))
    # A trigger can keep a flag for night and day, so the latest dusk and the latest dawn count as missed marks. Any 24
    # hours have one of each.
    moments = [
        *session._dawn_and_dusk(max(left, now - ROUNDS_PER_DAY), now, sky=False),
        *session._time_elapsed(left, now, missed=True),
    ]
    for _, group in sorted(moments, key=lambda moment: moment[0]):
        events.extend(group)
    state.left_round = None
    state.parked_effects = []
    state.parked_player_effect_ids = {}
    session.mode = SessionMode.TOWN
    return [], events


_HANDLERS = {ResumeAdventure: _handle_resume_adventure}

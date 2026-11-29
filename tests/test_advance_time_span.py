"""`AdvanceTime` in turns or days advances exactly that span from wherever the clock stands (issue #572)."""

import pytest

from osrlib.core.clock import ROUNDS_PER_DAY, ROUNDS_PER_TURN, TimeUnit
from osrlib.core.effects import Condition
from osrlib.crawl.commands import AdvanceTime, SetMemberCondition
from positions_fixtures import WALK, session


@pytest.mark.parametrize(
    ("start", "n", "unit", "span"),
    [
        (61, 1, TimeUnit.TURN, ROUNDS_PER_TURN),
        (61, 2, TimeUnit.TURN, 2 * ROUNDS_PER_TURN),
        (61, 1, TimeUnit.DAY, ROUNDS_PER_DAY),
        (61, 28, TimeUnit.DAY, 28 * ROUNDS_PER_DAY),
        (119, 1, TimeUnit.TURN, ROUNDS_PER_TURN),
        (120, 1, TimeUnit.TURN, ROUNDS_PER_TURN),
        (61, 0, TimeUnit.TURN, 0),
        (61, 0, TimeUnit.DAY, 0),
    ],
)
def test_the_clock_moves_by_exactly_the_span_asked_for(start, n, unit, span):
    game = session(3, WALK)
    game.execute(AdvanceTime(n=start - game.clock.rounds, unit=TimeUnit.ROUND))
    assert game.clock.rounds == start
    result = game.execute(AdvanceTime(n=n, unit=unit))
    assert result.accepted
    assert game.clock.rounds == start + span
    assert result.events[-1].rounds_total == start + span


def test_a_partial_turn_crosses_the_day_boundary_once_and_eats_that_days_rations():
    game = session(3, WALK)
    game.execute(AdvanceTime(n=1, unit=TimeUnit.ROUND))
    result = game.execute(AdvanceTime(n=1, unit=TimeUnit.DAY))
    consumed = [event for event in result.events if event.code.startswith("exploration.provisions.")]
    one_day = session(3, WALK).execute(AdvanceTime(n=1, unit=TimeUnit.DAY))
    assert len(consumed) == len([event for event in one_day.events if event.code.startswith("exploration.provisions.")])
    assert consumed


def test_an_effect_as_long_as_the_span_expires_within_it():
    game = session(3, WALK)
    game.execute(AdvanceTime(n=1, unit=TimeUnit.ROUND))
    member = game.party.members[0]
    assert game.execute(
        SetMemberCondition(character_id=member.id, condition=Condition.BLIND, rounds=28 * ROUNDS_PER_DAY)
    ).accepted
    game.execute(AdvanceTime(n=28, unit=TimeUnit.DAY))
    assert not game.ledger.active_on(member.id, "blind")


def test_from_a_turn_boundary_the_span_is_the_turn_by_turn_one():
    """A clock on a boundary advances in the same steps, with the same events, as `advance_turns` makes."""
    by_command = session(3, WALK)
    by_turns = session(3, WALK)
    result = by_command.execute(AdvanceTime(n=3, unit=TimeUnit.DAY))
    events, _ = by_turns.advance_turns(3 * 144, field=False)
    assert [event.model_dump() for event in result.events[:-1]] == [event.model_dump() for event in events]
    assert by_command.clock.rounds == by_turns.clock.rounds

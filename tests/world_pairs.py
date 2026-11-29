"""Pairs of worlds that differ in one hidden fact, run on the same seed with the same commands.

A claim that the players can't tell two things apart is a claim about two worlds. `run_pair` executes each command in
both worlds and compares what a player can see after it: whether it was accepted, its rejections, the player copy of
each of its events, the whole player view, and the player view of each world after a save and a load. It also
compares the worlds' random streams, because a hidden fact that moves a draw changes every roll after it.

A pair is allowed to come apart only where the players meet the hidden thing, which the caller decides with `meets`.
A command that meets it ends the comparison. When the command's outputs and streams still match, the comparison
carries on past it, so it stops as late as the worlds allow.
"""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from osrlib.core.events import Visibility
from osrlib.crawl.commands import Command, CommandResult
from osrlib.crawl.events import player_copy
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game, save_game


def player_events(result: CommandResult) -> list[dict]:
    return [copy.model_dump(mode="json") for event in result.events if (copy := player_copy(event)) is not None]


def player_view(session: GameSession) -> dict:
    return session.view(Visibility.PLAYER).model_dump(mode="json")


def streams(session: GameSession) -> dict:
    return {key: state.model_dump(mode="json") for key, state in session.streams.export_states().items()}


def reloaded(session: GameSession) -> GameSession:
    return load_game(json.loads(json.dumps(save_game(session))))


def seen(result: CommandResult) -> tuple:
    return (
        result.accepted,
        [rejection.model_dump(mode="json") for rejection in result.rejections],
        player_events(result),
    )


@dataclass
class PairRun:
    """How far a pair ran: the commands compared, and the command that ended the comparison, if one did."""

    compared: int
    stopped_at: str | None = None
    """`None` when the pair ran to the end identical, or the command's type and why it stopped (`meet` or `draw`)."""


Step = Command | Callable[[GameSession], Command]


def run_pair(
    first: GameSession,
    second: GameSession,
    steps: Sequence[Step],
    *,
    meets: Callable[[CommandResult, CommandResult], bool],
    check_reload: bool = True,
) -> PairRun:
    """Run `steps` in both worlds and assert that the players see the same thing after each one.

    `meets` says whether a command met the hidden thing in either world. Such a command may give the worlds different
    outputs or streams, and the comparison stops there, naming it. Any other difference fails the assertion.
    """
    assert player_view(first) == player_view(second), "the worlds differ before the first command"
    assert streams(first) == streams(second), "the worlds' streams differ before the first command"
    for index, step in enumerate(steps):
        command_a = step(first) if callable(step) else step
        command_b = step(second) if callable(step) else step
        result_a, result_b = first.execute(command_a), second.execute(command_b)
        name = type(command_a).__name__
        same = seen(result_a) == seen(result_b) and player_view(first) == player_view(second)
        if meets(result_a, result_b):
            if not same:
                return PairRun(index, f"{name}: meet")
            if streams(first) != streams(second):
                return PairRun(index + 1, f"{name}: draw")
            continue
        assert seen(result_a) == seen(result_b), (index, name, seen(result_a), seen(result_b))
        assert player_view(first) == player_view(second), (index, name)
        assert streams(first) == streams(second), (index, name, "a hidden fact moved a draw")
        if check_reload:
            assert player_view(reloaded(first)) == player_view(reloaded(second)), (index, name, "after a load")
    return PairRun(len(steps))

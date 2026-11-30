"""Pairs of worlds that differ in one hidden fact, run on the same seed with the same commands.

A claim that the players can't tell two things apart is a claim about two worlds. `run_pair` executes each command in
both worlds and compares what a player can see after it: whether it was accepted, its rejections, the player copy of
each of its events, the whole player view, and the player view of each world after a save and a load. It also
compares the worlds' random streams, because a hidden fact that moves a draw changes every roll after it.

A pair is allowed to come apart only where the players meet the hidden thing, which the caller decides with `meets`.
A command that meets it ends the comparison. When the command's outputs and streams still match, the comparison
carries on past it, so it stops as late as the worlds allow. The run returns the two results of the command it stopped
at, so a test can check what the first difference was, with `trap_stop` for a trap.

With `check_reload`, each command is followed by a save and a load of both worlds: each world's player view after the
load must equal its own view before the save, and the two worlds' reloaded views must match.
"""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from osrlib.core.events import Visibility
from osrlib.crawl.commands import Command, CommandResult
from osrlib.crawl.events import DetectionRolledEvent, player_copy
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
    results: tuple[CommandResult, CommandResult] | None = None
    """The two worlds' results of the command the pair stopped at, or `None` when it ran to the end."""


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
                return PairRun(index, f"{name}: meet", (result_a, result_b))
            if streams(first) != streams(second):
                return PairRun(index + 1, f"{name}: draw", (result_a, result_b))
        else:
            assert seen(result_a) == seen(result_b), (index, name, seen(result_a), seen(result_b))
            assert player_view(first) == player_view(second), (index, name)
            assert streams(first) == streams(second), (index, name, "a hidden fact moved a draw")
        if check_reload:
            view_a, view_b = player_view(reloaded(first)), player_view(reloaded(second))
            assert view_a == player_view(first), (index, name, "the first world's view changed across a load")
            assert view_b == player_view(second), (index, name, "the second world's view changed across a load")
            assert view_a == view_b, (index, name, "after a load")
    return PairRun(len(steps))


def _spring_rolled(result: CommandResult) -> bool:
    return any(isinstance(event, DetectionRolledEvent) and event.kind == "trap_spring" for event in result.events)


def _trap_codes(result: CommandResult, trap_ref: str) -> list[str]:
    return [event.code for event in result.events if getattr(event, "trap_ref", None) == trap_ref]


def meets_trap(trap_ref: str) -> Callable[[CommandResult, CommandResult], bool]:
    """A `meets` for a pair about one trap: a command meets it when either world rolled a spring die or reported the
    trap by its reference. The spring die's event names no trap, so a pair that uses this keeps one trap in its
    documents."""

    def met(first: CommandResult, second: CommandResult) -> bool:
        return any(_spring_rolled(result) or _trap_codes(result, trap_ref) for result in (first, second))

    return met


def trap_stop(first: CommandResult, second: CommandResult, trap_ref: str) -> str | None:
    """How the trap `trap_ref` explains the first difference between two worlds, or `None` when it doesn't.

    A pair about a trap may stop only where the two worlds reported different things about the trap by its reference
    (it sprang, a member found it, or a thief took it out in one world and not in the other), or where one world rolled
    the trap's spring die and the other didn't while the players saw the same thing in both. A pass over a trap that
    didn't spring shows the players nothing, so `exploration.trap.safe` alone never explains a difference.
    """

    def told(result: CommandResult) -> list[str]:
        return [code for code in _trap_codes(result, trap_ref) if code != "exploration.trap.safe"]

    if told(first) != told(second):
        return f"first world {told(first)}, second world {told(second)}"
    if _spring_rolled(first) != _spring_rolled(second) and seen(first) == seen(second):
        return "first world rolled" if _spring_rolled(first) else "second world rolled"
    return None

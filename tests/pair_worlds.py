"""Compare two worlds that differ only in a fact the players haven't been shown.

A claim that the players can't tell two states apart is tested by playing both. `run_pair` builds two sessions with
the same seed that differ in one hidden fact, sends both the same commands, and records every difference in what the
players get: the player view, the player's copy of each event, and each rejection with its params. It compares them
after each command, and again after a save and a load, and goes on playing the loaded sessions, so a difference that
only a restored session shows is caught too.

The commands come from a chooser that reads only world A's player view, so the commands never depend on the hidden
fact. While the two views agree, the chooser would have picked the same command in world B.
"""

import random
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from osrlib.core.events import Visibility
from osrlib.crawl.commands import Command, CommandResult
from osrlib.crawl.events import player_copy
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game, save_game

Chooser = Callable[[GameSession, random.Random], Command | None]
"""Returns the next command from what the players see of a session, or `None` to stop."""


@dataclass
class Difference:
    """One place where the players' two worlds disagree."""

    step: int
    command: str
    where: str
    path: str
    a: object
    b: object

    def __str__(self) -> str:
        return f"step {self.step} ({self.command}) {self.where} at {self.path}: {self.a!r} != {self.b!r}"


@dataclass
class PairRun:
    """What `run_pair` saw: the differences and the commands it sent, with how many each world accepted."""

    differences: list[Difference] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    accepted: int = 0


def _diff(a: object, b: object, path: str = "") -> Iterator[tuple[str, object, object]]:
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b), key=str):
            if key not in a or key not in b:
                yield f"{path}.{key}", a.get(key, "<missing>"), b.get(key, "<missing>")
            else:
                yield from _diff(a[key], b[key], f"{path}.{key}")
    elif isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        if len(a) != len(b):
            yield f"{path}[len]", len(a), len(b)
        for index, (left, right) in enumerate(zip(a, b, strict=False)):
            yield from _diff(left, right, f"{path}[{index}]")
    elif a != b:
        yield path, a, b


def player_events(result: CommandResult) -> list[dict]:
    """The player's copy of each event in `result`, dumped to JSON-mode dicts, in order."""
    copies = (player_copy(event) for event in result.events)
    return [copy.model_dump(mode="json") for copy in copies if copy is not None]


def player_view(game: GameSession) -> dict:
    """The whole player view of `game`, dumped to a JSON-mode dict."""
    return game.view(Visibility.PLAYER).model_dump(mode="json")


def observed(result: CommandResult) -> dict:
    """What the players learn from one command's result: acceptance, every rejection, and every player event."""
    return {
        "accepted": result.accepted,
        "rejections": [rejection.model_dump(mode="json") for rejection in result.rejections],
        "events": player_events(result),
    }


def run_pair(
    make_a: Callable[[], GameSession],
    make_b: Callable[[], GameSession],
    choose: Chooser,
    *,
    steps: int,
    seed: int,
    reload_every: int = 5,
    stop_at_first: bool = False,
    probe: Callable[[GameSession], object] | None = None,
) -> PairRun:
    """Play the same commands in two worlds and record every difference the players could see.

    Args:
        make_a: Builds world A.
        make_b: Builds world B, the same as A except for the hidden fact.
        choose: Picks each command from world A's player view.
        steps: The most commands to send.
        seed: Seeds the chooser's own `random.Random`, which is the tests' and never the session's.
        reload_every: After every this many commands, both worlds are saved and loaded, their views compared, and
            play goes on in the loaded sessions.
        stop_at_first: Stop after the first command that shows a difference.
        probe: Asks each world something more that the players could ask, such as the candidate judgements of
            `preview_battle_round`, before the first command and after each one. Its JSON-mode answers are compared
            too.

    Returns:
        The differences, in order, and the commands sent.
    """
    run = PairRun()
    a, b = make_a(), make_b()

    def compare(step: int, label: str) -> None:
        for path, left, right in _diff(player_view(a), player_view(b), "view"):
            run.differences.append(Difference(step, label, "view", path, left, right))
        if probe is not None:
            for path, left, right in _diff(probe(a), probe(b), "probe"):
                run.differences.append(Difference(step, label, "probe", path, left, right))

    compare(0, "<start>")
    chooser = random.Random(seed)
    for step in range(1, steps + 1):
        command = choose(a, chooser)
        if command is None:
            break
        label = f"{type(command).__name__} {command.model_dump(exclude_defaults=True)}"
        run.commands.append(label)
        result_a, result_b = a.execute(command), b.execute(command)
        run.accepted += result_a.accepted
        before = len(run.differences)
        for path, left, right in _diff(observed(result_a), observed(result_b), "result"):
            run.differences.append(Difference(step, label, "result", path, left, right))
        compare(step, label)
        if step % reload_every == 0:
            a, b = load_game(save_game(a)), load_game(save_game(b))
            compare(step, f"{label} then save and load")
        if stop_at_first and len(run.differences) > before:
            break
    return run

"""The server example for several players in the guide to retainers and companions.

The docs harness runs the example. This test runs the one branch the example's own play doesn't reach.
"""

from pathlib import Path

from pytest_examples import find_examples

from osrlib.core.events import Visibility
from osrlib.crawl.commands import ResolveBattleRound
from test_battle import battle_session
from test_tactical_battle import paralyse

_GUIDE = Path(__file__).resolve().parent.parent / "docs" / "guides" / "retainers-and-companions.md"


def test_the_example_sends_a_round_in_which_nobody_can_declare():
    (example,) = [found for found in find_examples(str(_GUIDE)) if "def resolve_when_ready" in found.source]
    namespace: dict = {"__name__": "__guide_example__"}
    exec(compile(example.source, str(example), "exec"), namespace)
    session = battle_session()
    for member in session.party.members:
        paralyse(member)
    assert session.view(Visibility.PLAYER).encounter.declarers == (), "precondition"

    assert namespace["resolve_when_ready"](session) == ()

    assert session.command_log[-1] == ResolveBattleRound(declarations=())

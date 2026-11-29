"""`GameSession.view` gives the players' view for the value `"player"`, not only for the enum member.

`Visibility` is a string enum, so a client that reads the value from JSON or configuration passes a plain string
that equals `Visibility.PLAYER` without being it. In 2.16.0 the method compared by identity, so that string got the
referee's view.
"""

import pytest

from crawl_fixtures import build_adventure, build_party
from osrlib.core.events import Visibility
from osrlib.crawl.session import GameSession
from osrlib.crawl.views import PlayerView, RefereeView


def make_session() -> GameSession:
    return GameSession.new(build_party(), build_adventure(), seed=7)


def test_the_value_player_gets_the_players_view():
    session = make_session()
    view = session.view("player")  # pyright: ignore[reportCallIssue, reportArgumentType]
    assert isinstance(view, PlayerView)
    assert view == session.view(Visibility.PLAYER)


def test_the_value_referee_gets_the_referees_view():
    session = make_session()
    view = session.view("referee")  # pyright: ignore[reportCallIssue, reportArgumentType]
    assert isinstance(view, RefereeView)
    assert view == session.view(Visibility.REFEREE)


@pytest.mark.parametrize("value", ["", "Player", "PLAYER", "spectator", None, 1])
def test_any_other_value_is_refused(value):
    session = make_session()
    with pytest.raises(ValueError):
        session.view(value)  # pyright: ignore[reportCallIssue, reportArgumentType]

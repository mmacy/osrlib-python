"""A trigger's referee-facing name (#561).

`TriggerSpec.name` is the referee's label for a trigger. The engine never reads it, so play is the same with or without
it. It reaches the referee-only `TriggerFiredEvent` and the referee view's copy of the adventure, and never the player
view or a player event.
"""

import pytest
from pydantic import ValidationError

from crawl_fixtures import RITE_KEY, build_barrow_adventure, build_party
from osrlib.core.events import Visibility
from osrlib.crawl.adventure import Adventure
from osrlib.crawl.commands import EnterDungeon, MarkTriggerFired, MoveParty, SetFlag, TakeTreasure
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.events import TriggerFiredEvent, player_copy
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import FlagSetPattern, TriggerSpec

NAME = "The barrow breathes out as the party crosses the threshold"

SCRIPT = (
    EnterDungeon(dungeon_id="barrow"),
    MoveParty(direction=Direction.EAST),
    MoveParty(direction=Direction.EAST),
    TakeTreasure(feature_id="reliquary"),
    MoveParty(direction=Direction.EAST),
    SetFlag(key=RITE_KEY, value="spoken"),
)


def named(adventure: Adventure) -> Adventure:
    triggers = tuple(
        trigger.model_copy(update={"name": f"{NAME} ({index})"}) for index, trigger in enumerate(adventure.triggers)
    )
    return adventure.model_copy(update={"triggers": triggers})


def played(adventure: Adventure) -> GameSession:
    session = GameSession.new(build_party(), adventure, seed=15)
    session.register_listener(Interpreter(session))
    for command in SCRIPT:
        assert session.execute(command).accepted
    return session


def test_the_player_view_and_every_player_copy_are_the_same_with_and_without_names():
    plain = played(build_barrow_adventure())
    labelled = played(named(build_barrow_adventure()))
    assert labelled.view(Visibility.PLAYER) == plain.view(Visibility.PLAYER)
    assert [player_copy(event) for event in labelled.event_log] == [player_copy(event) for event in plain.event_log]
    assert NAME not in labelled.view(Visibility.PLAYER).model_dump_json()


def test_the_referee_sees_the_name_on_the_firing_and_in_the_adventure():
    session = played(named(build_barrow_adventure()))
    fired = [event for event in session.event_log if isinstance(event, TriggerFiredEvent)]
    assert fired and all(event.name == f"{NAME} (0)" for event in fired)
    assert all(player_copy(event) is None for event in fired)
    marks = [command for command in session.command_log if isinstance(command, MarkTriggerFired)]
    assert [mark.name for mark in marks] == [f"{NAME} (0)"]
    assert session.view(Visibility.REFEREE).adventure.triggers[0].name == f"{NAME} (0)"


def test_an_unnamed_trigger_names_none_on_its_firing():
    session = played(build_barrow_adventure())
    assert [event.name for event in session.event_log if isinstance(event, TriggerFiredEvent)] == [None]


def test_the_name_is_bounded_and_defaults_to_empty():
    trigger = TriggerSpec(id="t", when=FlagSetPattern(key="k"))
    assert trigger.name == ""
    assert TriggerSpec(id="t", when=FlagSetPattern(key="k"), name="n" * 200).name == "n" * 200
    with pytest.raises(ValidationError):
        TriggerSpec(id="t", when=FlagSetPattern(key="k"), name="n" * 201)

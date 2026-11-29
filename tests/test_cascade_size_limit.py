"""The interpreter issues at most 1,000 commands for one command (#585).

The depth limit bounds how deep a trigger cascade goes, and nothing bounded how wide it went: two repeatable triggers
that set each other's flag, with ten consequences each, issued 222,222 commands for one `SetFlag` in 2.16.0. The test
counts commands rather than timing them, so it can't leave a thread spinning.
"""

from crawl_fixtures import build_adventure, build_party
from osrlib.crawl.commands import IncrementFlag, SetFlag
from osrlib.crawl.events import NoteRecordedEvent
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import FlagSetPattern, TriggerSpec
from osrlib.persistence import load_game, save_game

LIMIT = 1_000


def feeding(fan_out: int, consequence=lambda key: SetFlag(key=key, value=1)) -> GameSession:
    a = TriggerSpec(id="a", when=FlagSetPattern(key="a"), repeatable=True, consequences=(consequence("b"),) * fan_out)
    b = TriggerSpec(id="b", when=FlagSetPattern(key="b"), repeatable=True, consequences=(consequence("a"),) * fan_out)
    adventure = build_adventure(wandering_chance=0).model_copy(update={"triggers": (a, b)})
    session = GameSession.new(build_party(), adventure, seed=1)
    session.register_listener(Interpreter(session))
    return session


def test_two_triggers_that_feed_each_other_stop_at_the_limit_with_one_note():
    session = feeding(10)
    result = session.execute(SetFlag(key="a", value=1))
    issued = session.command_log[1:]
    assert len(issued) == LIMIT + 1, "the limit's commands and its one note"
    notes = [event.text for event in result.events if isinstance(event, NoteRecordedEvent)]
    assert (
        notes[-1]
        == "trigger b: record_note not issued, the interpreter issued 1000 commands for one command, the limit"
    )
    assert [note for note in notes if "the limit" in note and "depth" not in note] == [notes[-1]]
    assert all(command.source in ("trigger:a", "trigger:b") for command in issued)


def test_the_counter_form_stops_too_and_what_was_issued_stands():
    session = feeding(20, lambda key: IncrementFlag(key=key))
    session.execute(SetFlag(key="a", value=1))
    assert len(session.command_log) == 1 + LIMIT + 1
    restored = load_game(save_game(session))
    assert restored.flags == session.flags


def test_each_command_gets_a_fresh_count():
    session = feeding(10)
    session.execute(SetFlag(key="a", value=1))
    before = len(session.command_log)
    session.execute(SetFlag(key="a", value=1))
    assert len(session.command_log) - before == 1 + LIMIT + 1

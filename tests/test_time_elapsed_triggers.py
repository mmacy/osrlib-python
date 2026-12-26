"""A trigger a number of turns after the start of play or after a flag's last write (#794).

The session records the round of each flag's write in `GameSession.flag_rounds`, and emits a referee
`TimeElapsedEvent` when the clock passes a mark that one of the adventure's `TimeElapsedPattern`s names: `turns` turns
after round 0, or after the most recent write of `since_flag`. A `TimeElapsedPattern` matches the event. The emission
lives where the clock moves, in `GameSession.advance_rounds`, so it runs in town, on the road, underground, in a battle,
in a tactical battle, and after the game has ended.
"""

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_party
from osrlib.core.character import party_to_document
from osrlib.core.clock import _ADVANCE_DAYS_LIMIT, ROUNDS_PER_TURN, TURNS_PER_DAY, TimeUnit
from osrlib.core.events import Visibility
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.core.tactical import Battlefield
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    AdvanceTime,
    BattleDeclaration,
    DamageMember,
    DeclareTacticalRound,
    EndTacticalTurn,
    EngageBattle,
    EnterDungeon,
    IncrementFlag,
    ResolveBattleRound,
    Rest,
    SessionMode,
    SetBattlefield,
    SetFlag,
    SpawnMonsters,
    TravelToTown,
)
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec, WanderingSpec
from osrlib.crawl.events import NoteRecordedEvent, TimeElapsedEvent, TriggerFiredEvent
from osrlib.crawl.gates import TimeOfDayCondition
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import (
    DungeonEnteredPattern,
    FlagSetPattern,
    TimeElapsedPattern,
    TriggerSpec,
)
from osrlib.crawl.views import build_referee_view
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game

TURN = ROUNDS_PER_TURN
SEED = 3


def _adventure(*triggers: TriggerSpec, travel_turns: int = 1, **fields) -> Adventure:
    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), wandering=WanderingSpec(chance_in_six=0))
    mine = DungeonSpec(id="mine", name="Mine", levels=(level,))
    town = TownSpec(name="Startingdale", travel_turns={"mine": travel_turns})
    return Adventure(name="A", town=town, dungeons=(mine,), triggers=triggers, **fields)


def _game(adventure: Adventure, *, ruleset: Ruleset | None = None, seed: int = SEED) -> GameSession:
    game = GameSession.new(build_party(), adventure, seed=seed, ruleset=ruleset or Ruleset())
    game.register_listener(Interpreter(game))
    return game


def _after(
    turns: int, since_flag: str | None = None, trigger_id: str | None = None, *, repeats: bool = False, **fields
) -> TriggerSpec:
    """A trigger on the mark that sets a flag of its own id, so a test reads whether it fired from the flags."""
    trigger_id = trigger_id or f"after-{turns}-{since_flag}"
    fields.setdefault("consequences", (SetFlag(key=trigger_id, value=True),))
    pattern = TimeElapsedPattern(turns=turns, since_flag=since_flag, repeats=repeats)
    return TriggerSpec(id=trigger_id, when=pattern, **fields)


def _marks(result) -> list[TimeElapsedEvent]:
    return [event for event in result.events if isinstance(event, TimeElapsedEvent)]


def _firings(result, trigger_id: str) -> int:
    return sum(1 for event in result.events if isinstance(event, TriggerFiredEvent) and event.trigger_id == trigger_id)


def _turns(game: GameSession, n: int, unit: TimeUnit = TimeUnit.TURN):
    result = game.execute(AdvanceTime(n=n, unit=unit))
    assert result.accepted, result.rejections
    return result


class TestThePattern:
    def test_its_document_form(self):
        assert TimeElapsedPattern(turns=6).model_dump(mode="json") == {
            "pattern_type": "time_elapsed",
            "turns": 6,
            "since_flag": None,
            "repeats": False,
        }
        assert TimeElapsedPattern(turns=6, since_flag="mine.workers").model_dump(mode="json")["since_flag"] == (
            "mine.workers"
        )

    @pytest.mark.parametrize("turns", [0, -1, 4033, True, 1.5, "6"])
    def test_a_count_outside_one_to_twenty_eight_days_is_refused(self, turns):
        with pytest.raises(ValidationError):
            TimeElapsedPattern.model_validate({"pattern_type": "time_elapsed", "turns": turns})

    def test_the_longest_count_is_the_longest_advance_time(self):
        assert TimeElapsedPattern(turns=_ADVANCE_DAYS_LIMIT * TURNS_PER_DAY).turns == 4032

    def test_an_empty_flag_is_refused(self):
        with pytest.raises(ValidationError):
            TimeElapsedPattern(turns=1, since_flag="")

    def test_it_round_trips_in_an_adventure_document(self):
        adventure = _adventure(_after(6), _after(3, "mine.workers"))
        assert Adventure.model_validate_json(adventure.model_dump_json()) == adventure

    def test_the_event_tells_only_the_referee_and_formats_both_counts(self):
        from_flag = TimeElapsedEvent(turns=6, since_flag="mine.workers", rounds_total=420)
        from_start = TimeElapsedEvent(turns=1, rounds_total=60)
        assert (from_flag.code, from_flag.visibility) == ("session.time.elapsed", Visibility.REFEREE)
        assert format_message(from_flag) == "6 turn(s) have passed since flag mine.workers was written, at round 420."
        assert format_message(from_start) == "1 turn(s) have passed since the adventure began, at round 60."
        fourth = TimeElapsedEvent(turns=3, since_flag="sluice", occurrence=4, rounds_total=720)
        assert format_message(fourth) == (
            "12 turn(s) have passed since flag sluice was written, mark 4 of a count every 3 turn(s), at round 720."
        )
        assert from_start.occurrence == 1
        with pytest.raises(ValidationError):
            TimeElapsedEvent(turns=1, occurrence=0, rounds_total=60)


class TestACountFromTheStartOfPlay:
    def test_it_fires_on_the_turn_it_ends_and_not_before(self):
        game = _game(_adventure(_after(6)))
        assert not _marks(_turns(game, 6 * TURN - 1, TimeUnit.ROUND))
        result = _turns(game, 1, TimeUnit.ROUND)
        (mark,) = _marks(result)
        assert (mark.turns, mark.since_flag, mark.rounds_total) == (6, None, 6 * TURN)
        assert game.flags == {"after-6-None": True}

    def test_a_mark_already_passed_never_comes_again(self):
        game = _game(_adventure(_after(1, repeatable=True)))
        assert len(_marks(_turns(game, 3))) == 1
        assert not _marks(_turns(game, 3))


class TestACountFromAFlag:
    def test_a_flag_never_written_starts_no_count(self):
        game = _game(_adventure(_after(1, "mine.workers")))
        assert not _marks(_turns(game, 1, TimeUnit.DAY))
        assert game.flag_rounds == {}

    def test_every_write_records_its_round_whatever_the_value(self):
        game = _game(_adventure())
        _turns(game, 7, TimeUnit.ROUND)
        game.execute(SetFlag(key="a", value=False))
        _turns(game, 5, TimeUnit.ROUND)
        game.execute(IncrementFlag(key="b"))
        assert game.flag_rounds == {"a": 7, "b": 12}
        assert build_referee_view(game).flag_rounds == {"a": 7, "b": 12}

    def test_the_mark_is_turns_after_the_write_and_falls_exactly_at_the_end_of_an_advance(self):
        game = _game(_adventure(_after(2, "mine.workers")))
        _turns(game, 5, TimeUnit.ROUND)
        game.execute(SetFlag(key="mine.workers", value="digging"))
        assert not _marks(_turns(game, 0, TimeUnit.ROUND))
        assert not _marks(_turns(game, 2 * TURN - 1, TimeUnit.ROUND))
        (mark,) = _marks(_turns(game, 1, TimeUnit.ROUND))
        assert mark.rounds_total == 5 + 2 * TURN == game.clock.rounds

    def test_writing_the_flag_again_postpones_a_mark_not_yet_reached(self):
        game = _game(_adventure(_after(2, "mine.workers")))
        game.execute(SetFlag(key="mine.workers", value=1))
        _turns(game, 1)
        game.execute(SetFlag(key="mine.workers", value=1))
        assert not _marks(_turns(game, 1))
        (mark,) = _marks(_turns(game, 1))
        assert mark.rounds_total == 3 * TURN

    def test_writing_the_flag_again_after_its_mark_runs_the_count_again(self):
        game = _game(_adventure(_after(1, "mine.workers", repeatable=True)))
        game.execute(SetFlag(key="mine.workers", value=True))
        assert len(_marks(_turns(game, 2))) == 1
        game.execute(IncrementFlag(key="other"))
        assert not _marks(_turns(game, 2))
        game.execute(SetFlag(key="mine.workers", value=True))
        (mark,) = _marks(_turns(game, 1))
        assert mark.rounds_total == 5 * TURN

    def test_a_trigger_that_writes_the_flag_starts_its_count_when_the_command_that_fired_it_ends(self):
        # The `start` trigger fires after the write of `go` at round 0, and its first consequence passes 10 rounds, so
        # its second writes `count` at round 10, and the count runs from there.
        starter = TriggerSpec(
            id="start",
            when=FlagSetPattern(key="go"),
            consequences=(AdvanceTime(n=10, unit=TimeUnit.ROUND), SetFlag(key="count", value=True)),
        )
        game = _game(_adventure(starter, _after(1, "count")))
        game.execute(SetFlag(key="go", value=True))
        assert game.flag_rounds["count"] == 10
        assert not _marks(_turns(game, TURN - 1, TimeUnit.ROUND))
        (mark,) = _marks(_turns(game, 1, TimeUnit.ROUND))
        assert mark.rounds_total == 10 + TURN


class TestOneAdvanceAcrossSeveralMarks:
    def test_each_mark_gets_one_event_in_the_order_of_its_round(self):
        game = _game(_adventure(_after(5, "b"), _after(2), _after(3, "a")))
        game.execute(SetFlag(key="a", value=True))
        game.execute(SetFlag(key="b", value=True))
        result = game.execute(Rest(kind="night"))
        assert [(mark.turns, mark.since_flag) for mark in _marks(result)] == [(2, None), (3, "a"), (5, "b")]
        assert [mark.rounds_total for mark in _marks(result)] == [2 * TURN, 3 * TURN, 5 * TURN]
        fired = [event.trigger_id for event in result.events if isinstance(event, TriggerFiredEvent)]
        assert fired == ["after-2-None", "after-3-a", "after-5-b"]

    def test_marks_on_one_round_come_in_the_order_their_pairs_first_appear(self):
        game = _game(_adventure(_after(2, "b"), _after(2, "a")))
        game.execute(SetFlag(key="a", value=True))
        game.execute(SetFlag(key="b", value=True))
        result = _turns(game, 3)
        assert [mark.since_flag for mark in _marks(result)] == ["b", "a"]

    def test_marks_and_dawn_and_dusk_come_in_the_order_of_their_rounds(self):
        # Play starts at hour 8, so dusk is 10 hours in.
        game = _game(_adventure(_after(11 * 6), _after(9 * 6, "a")))
        game.execute(SetFlag(key="a", value=True))
        result = _turns(game, 12 * 6 * TURN, TimeUnit.ROUND)
        codes = [event.code for event in result.events if event.code.startswith("session.time.")]
        assert codes == ["session.time.elapsed", "session.time.dusk", "session.time.elapsed", "session.time.advanced"]

    def test_a_long_command_passes_every_mark_of_a_repeating_count(self):
        every_turn = _after(1, "tick", "tick", repeats=True, repeatable=True, consequences=(IncrementFlag(key="n"),))
        game = _game(_adventure(every_turn))
        game.execute(SetFlag(key="tick", value=0))
        result = game.execute(Rest(kind="night"))
        assert [mark.occurrence for mark in _marks(result)] == list(range(1, 49))
        assert [mark.rounds_total for mark in _marks(result)] == [n * TURN for n in range(1, 49)]
        assert _firings(result, "tick") == 48
        assert game.flags["n"] == 48

    def test_twenty_eight_days_over_a_one_turn_series_emits_every_mark_and_the_interpreter_stops_at_its_limit(self):
        every_turn = _after(1, trigger_id="tick", repeats=True, repeatable=True, consequences=(IncrementFlag(key="n"),))
        game = _game(_adventure(every_turn))
        result = _turns(game, 28, TimeUnit.DAY)
        assert [mark.occurrence for mark in _marks(result)] == list(range(1, 28 * TURNS_PER_DAY + 1))
        notes = [event.text for event in result.events if isinstance(event, NoteRecordedEvent)]
        assert any("the limit" in note for note in notes)
        assert 0 < game.flags["n"] < 28 * TURNS_PER_DAY


class TestTheRepeatingForm:
    """A 6-turn repeating count fires a repeatable trigger at each mark, however the turns pass."""

    def _game(self) -> GameSession:
        return _game(_adventure(_after(6, trigger_id="every-hour", repeats=True, repeatable=True), travel_turns=6))

    def _night(self, game):
        return [game.execute(Rest(kind="night"))]

    def _ten_spans_of_five_turns(self, game):
        return [_turns(game, 5) for _ in range(10)]

    def _round_trip(self, game):
        there = game.execute(EnterDungeon(dungeon_id="mine"))
        back = game.execute(TravelToTown())
        assert back.accepted, back.rejections
        return [there, back]

    def _single_turns(self, game):
        return [game.execute(Rest(kind="turn")) for _ in range(48)]

    @pytest.mark.parametrize(
        ("play", "firings"),
        [("_night", 8), ("_ten_spans_of_five_turns", 8), ("_round_trip", 2), ("_single_turns", 8)],
    )
    def test_the_firings_match_the_marks_the_time_passes(self, play, firings):
        game = self._game()
        results = getattr(self, play)(game)
        assert all(result.accepted for result in results)
        assert sum(_firings(result, "every-hour") for result in results) == firings
        marks = [mark for result in results for mark in _marks(result)]
        assert [mark.occurrence for mark in marks] == list(range(1, firings + 1))
        assert [mark.rounds_total for mark in marks] == [n * 6 * TURN for n in range(1, firings + 1)]

    def test_writing_the_flag_again_restarts_the_series(self):
        game = _game(_adventure(_after(2, "sluice", repeats=True, repeatable=True)))
        game.execute(SetFlag(key="sluice", value="open"))
        assert [mark.occurrence for mark in _marks(_turns(game, 5))] == [1, 2]
        game.execute(SetFlag(key="sluice", value="open"))
        result = _turns(game, 4)
        assert [(mark.occurrence, mark.rounds_total) for mark in _marks(result)] == [(1, 7 * TURN), (2, 9 * TURN)]


class TestTwoTriggersAndRepeats:
    def test_two_triggers_on_one_pair_share_one_event_and_both_fire(self):
        game = _game(_adventure(_after(1, trigger_id="first"), _after(1, trigger_id="second")))
        result = _turns(game, 1)
        assert len(_marks(result)) == 1
        assert game.flags == {"first": True, "second": True}

    def test_a_repeating_pattern_fires_a_repeatable_trigger_at_each_mark_and_the_others_once(self):
        repeat = _after(2, "water", "repeat", repeats=True, repeatable=True)
        once_only = _after(2, "water", "once-only", repeats=True)
        single_mark = _after(2, "water", "single-mark", repeatable=True)
        game = _game(_adventure(repeat, once_only, single_mark))
        game.execute(SetFlag(key="water", value=0))
        fired = {"repeat": 0, "once-only": 0, "single-mark": 0}
        occurrences = []
        for _ in range(8):
            result = _turns(game, 1)
            occurrences.extend(mark.occurrence for mark in _marks(result))
            for trigger_id in fired:
                fired[trigger_id] += _firings(result, trigger_id)
        assert occurrences == [1, 2, 3, 4]
        assert fired == {"repeat": 4, "once-only": 1, "single-mark": 1}

    def test_a_pair_no_repeating_pattern_names_has_one_mark(self):
        game = _game(_adventure(_after(2, "water", repeatable=True)))
        game.execute(SetFlag(key="water", value=0))
        assert [mark.occurrence for mark in _marks(_turns(game, 10))] == [1]

    def test_conditions_read_the_state_at_the_end_of_the_command(self):
        # Play starts at hour 8, so the mark falls in the morning and a 12-hour advance ends at night.
        game = _game(_adventure(_after(1, conditions=(TimeOfDayCondition(period="night"),))))
        result = _turns(game, 12 * 6)
        assert len(_marks(result)) == 1
        assert game.flags == {"after-1-None": True}


class TestWhereverTheClockMoves:
    def test_on_the_road_to_the_dungeon(self):
        game = _game(_adventure(_after(3), travel_turns=4))
        result = game.execute(EnterDungeon(dungeon_id="mine"))
        assert [mark.rounds_total for mark in _marks(result)] == [3 * TURN]

    def test_underground_on_a_turn_of_rest(self):
        game = _game(_adventure(_after(2)))
        game.execute(EnterDungeon(dungeon_id="mine"))
        result = game.execute(Rest(kind="turn"))
        assert len(_marks(result)) == 1

    def test_in_a_battle_round(self):
        game = _game(_adventure(_after(1, "fight")))
        game.execute(EnterDungeon(dungeon_id="mine"))
        assert game.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=60)).accepted
        if game.mode is SessionMode.ENCOUNTER:
            assert game.execute(EngageBattle()).accepted
        assert game.mode is SessionMode.BATTLE
        game.execute(SetFlag(key="fight", value=True))
        _turns(game, TURN - 1, TimeUnit.ROUND)
        holds = tuple(
            BattleDeclaration(character_id=member.id, action="hold") for member in game.party.living_members()
        )
        result = game.execute(ResolveBattleRound(declarations=holds))
        assert result.accepted, result.rejections
        (mark,) = _marks(result)
        assert mark.rounds_total == game.flag_rounds["fight"] + TURN

    def test_in_a_tactical_round(self):
        game = _game(_adventure(_after(1, "fight")), ruleset=Ruleset(combat_mode="tactical"))
        game.execute(EnterDungeon(dungeon_id="mine"))
        encounter_module.start_encounter(
            game,
            groups=[("goblin", game.spawn("goblin", 1))],
            kind="spawned",
            distance_feet=20,
            monsters_roll_surprise=False,
            party_aware=True,
            pinned_stance=ReactionResult.HOSTILE,
        )
        field = Battlefield(width=12, height=4, exits=("0,1:west",))
        assert game.execute(SetBattlefield(battlefield=field, party_anchor=(2, 1), monster_anchor=(9, 1))).accepted
        assert game.execute(EngageBattle()).accepted
        assert game.mode is SessionMode.TACTICAL
        game.execute(SetFlag(key="fight", value=True))
        _turns(game, TURN - 1, TimeUnit.ROUND)
        assert game.execute(DeclareTacticalRound(declarations=())).accepted
        marks = []
        for _ in range(20):
            if game.battle is None or game.battle.grid is None or game.battle.grid.round is None:
                break
            result = game.execute(EndTacticalTurn())
            assert result.accepted, result.rejections
            marks.extend(_marks(result))
        assert [mark.rounds_total for mark in marks] == [game.flag_rounds["fight"] + TURN]

    def test_after_the_adventure_ends(self):
        quest = QuestSpec(
            id="done",
            name="Done",
            concludes_adventure=True,
            objectives=(ObjectiveSpec(id="o", when=TriggerClause(pattern=FlagSetPattern(key="won"))),),
        )
        game = _game(_adventure(_after(1, "won"), quests=(quest,)))
        game.execute(SetFlag(key="won", value=True))
        assert game.mode is SessionMode.VICTORY
        result = _turns(game, 1)
        assert len(_marks(result)) == 1
        assert game.flags["after-1-won"] is True


class TestAQuest:
    def test_an_objective_completes_and_a_hidden_one_is_revealed_on_the_turn_count(self):
        quest = QuestSpec(
            id="hold-out",
            name="Hold out",
            activation=TriggerClause(pattern=FlagSetPattern(key="siege")),
            objectives=(
                ObjectiveSpec(
                    id="dawn-relief",
                    hidden=True,
                    reveal_when=TriggerClause(pattern=TimeElapsedPattern(turns=1, since_flag="siege")),
                    when=TriggerClause(pattern=TimeElapsedPattern(turns=3, since_flag="siege")),
                ),
            ),
        )
        game = _game(_adventure(quests=(quest,)))
        game.execute(SetFlag(key="siege", value=True))
        assert game.quests["hold-out"].status == "active"
        _turns(game, 1)
        assert game.quests["hold-out"].objectives["dawn-relief"].revealed
        assert game.quests["hold-out"].status == "active"
        _turns(game, 2)
        assert game.quests["hold-out"].status == "completed"


class TestRegressions:
    def test_a_quest_activates_on_a_mark(self):
        quest = QuestSpec(
            id="relief",
            name="Relief",
            activation=TriggerClause(pattern=TimeElapsedPattern(turns=2)),
            objectives=(ObjectiveSpec(id="o", when=TriggerClause(pattern=FlagSetPattern(key="relieved"))),),
        )
        game = _game(_adventure(quests=(quest,)))
        _turns(game, 1)
        assert game.quests["relief"].status == "inactive"
        _turns(game, 1)
        assert game.quests["relief"].status == "active"

    def test_a_series_whose_trigger_passes_time_stops_at_the_depth_limit(self):
        onward = _after(1, trigger_id="onward", repeats=True, repeatable=True)
        onward = onward.model_copy(update={"consequences": (AdvanceTime(n=1, unit=TimeUnit.TURN),)})
        game = _game(_adventure(onward))
        result = _turns(game, 1)
        assert 1 <= _firings(result, "onward") <= 5
        notes = [event.text for event in result.events if isinstance(event, NoteRecordedEvent)]
        assert any("trigger onward: not fired" in note for note in notes)

    def test_a_preview_leaves_the_rounds_alone(self):
        game = _game(_adventure(_after(1, "a")))
        game.execute(SetFlag(key="a", value=1))
        _turns(game, 3, TimeUnit.ROUND)
        assert game.preview(SetFlag(key="a", value=2)) == ()
        assert game.preview(IncrementFlag(key="b")) == ()
        assert game.flag_rounds == {"a": 0}

    def test_a_refused_increment_leaves_the_rounds_alone(self):
        game = _game(_adventure())
        game.execute(SetFlag(key="s", value="text"))
        _turns(game, 3, TimeUnit.ROUND)
        result = game.execute(IncrementFlag(key="s"))
        assert [rejection.code for rejection in result.rejections] == ["session.command.flag_not_a_count"]
        assert game.flag_rounds == {"s": 0}

    def test_in_town(self):
        game = _game(_adventure(_after(1, "a")))
        game.execute(SetFlag(key="a", value=True))
        assert game.mode is SessionMode.TOWN
        assert len(_marks(_turns(game, 1))) == 1

    def test_in_an_encounter(self):
        game = _game(_adventure(_after(1, "a")))
        game.execute(EnterDungeon(dungeon_id="mine"))
        spawn = SpawnMonsters(
            template_id="goblin", count_fixed=1, distance_feet=60, stance=ReactionResult.FRIENDLY, stance_fixed=True
        )
        assert game.execute(spawn).accepted
        assert game.mode is SessionMode.ENCOUNTER
        game.execute(SetFlag(key="a", value=True))
        (mark,) = _marks(_turns(game, 1))
        assert mark.rounds_total == game.flag_rounds["a"] + TURN

    def test_in_game_over(self):
        game = _game(_adventure(_after(1, "a")))
        for member in game.party.members:
            game.execute(DamageMember(character_id=member.id, amount=1_000))
        assert game.mode is SessionMode.GAME_OVER
        game.execute(SetFlag(key="a", value=True))
        assert len(_marks(_turns(game, 1))) == 1
        assert game.flags["after-1-a"] is True


class TestNoPatternNoEvent:
    def test_an_adventure_that_names_no_count_gets_no_event(self):
        game = _game(_adventure())
        game.execute(SetFlag(key="a", value=True))
        assert not _marks(_turns(game, 3, TimeUnit.DAY))


def _dungeon_idiom() -> Adventure:
    workers_start = TriggerSpec(
        id="workers-start",
        when=DungeonEnteredPattern(dungeon_id="mine"),
        consequences=(SetFlag(key="mine.workers", value="digging"),),
    )
    wall_breached = _after(6, "mine.workers", "wall-breached")
    return _adventure(workers_start, wall_breached, travel_turns=2)


class TestTheIdiomsInPlay:
    def test_six_turns_after_the_party_first_enters_the_dungeon(self):
        game = _game(_dungeon_idiom())
        game.execute(EnterDungeon(dungeon_id="mine"))
        arrived = game.flag_rounds["mine.workers"]
        assert arrived == 2 * TURN
        for _ in range(5):
            assert not _marks(game.execute(Rest(kind="turn")))
        result = game.execute(Rest(kind="turn"))
        (mark,) = _marks(result)
        assert mark.rounds_total == arrived + 6 * TURN
        assert game.flags["wall-breached"] is True

    def test_a_repeating_event_every_two_turns_once_the_sluice_opens(self):
        rises = _after(2, "sluice", "rises", repeats=True, repeatable=True, consequences=(IncrementFlag(key="water"),))
        game = _game(_adventure(rises))
        _turns(game, 3)
        game.execute(SetFlag(key="sluice", value="open"))
        for _ in range(6):
            _turns(game, 1)
        assert game.flags["water"] == 3
        assert game.flag_rounds["sluice"] == 3 * TURN


class TestSavesAndReplay:
    def _mid_count(self) -> GameSession:
        game = _game(_dungeon_idiom())
        game.execute(EnterDungeon(dungeon_id="mine"))
        for _ in range(3):
            game.execute(Rest(kind="turn"))
        return game

    def test_a_replay_rebuilds_the_rounds_and_fires_the_same(self):
        game = self._mid_count()
        for _ in range(3):
            game.execute(Rest(kind="turn"))
        party = party_to_document(build_party().members)
        replayed = replay_game(SEED, party, game.adventure, Ruleset(), game.command_log)
        assert replayed.flag_rounds == game.flag_rounds
        assert replayed.flags == game.flags
        assert replayed.flags["wall-breached"] is True

    def test_a_save_in_the_middle_of_a_count_finishes_it_after_a_load(self):
        game = self._mid_count()
        document = save_game(game)
        assert document["payload"]["adventure_state"]["flag_rounds"] == {"mine.workers": 2 * TURN}
        loaded = load_game(document)
        loaded.register_listener(Interpreter(loaded))
        for session in (game, loaded):
            for _ in range(3):
                session.execute(Rest(kind="turn"))
        assert loaded.flags == game.flags
        assert loaded.flags["wall-breached"] is True

    def test_a_save_without_the_rounds_loads_and_a_flag_it_holds_starts_no_count_until_written_again(self):
        game = self._mid_count()
        document = save_game(game)
        del document["payload"]["adventure_state"]["flag_rounds"]
        loaded = load_game(document)
        loaded.register_listener(Interpreter(loaded))
        assert loaded.flag_rounds == {}
        assert loaded.flags["mine.workers"] == "digging"
        assert not _marks(loaded.execute(AdvanceTime(n=1, unit=TimeUnit.DAY)))
        loaded.execute(SetFlag(key="mine.workers", value="digging"))
        result = loaded.execute(AdvanceTime(n=6, unit=TimeUnit.TURN))
        assert len(_marks(result)) == 1
        assert loaded.flags["wall-breached"] is True

    @pytest.mark.parametrize(
        ("rounds", "problem"),
        [({"nowhere": 0}, "a flag the save doesn't hold"), ({"mine.workers": 10**9}, "outside rounds 0 to")],
    )
    def test_a_save_whose_rounds_contradict_its_flags_or_its_clock_is_refused(self, rounds, problem):
        document = save_game(self._mid_count())
        document["payload"]["adventure_state"]["flag_rounds"] = rounds
        with pytest.raises(ContentValidationError, match=problem):
            load_game(document)

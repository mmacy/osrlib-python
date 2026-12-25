"""A chance on a trigger and dice for the span of `AdvanceTime` (#549).

`TriggerSpec.chance_in_six` rolls a d6 through a logged `RollDice` each time the trigger would otherwise fire, after the
pattern, the fired state, the conditions, and the depth limit have all let it, so a trigger without a chance draws
nothing and a failed roll leaves a once-only trigger unfired. `AdvanceTime.n_dice` rolls the span on the adjudication
stream only when the command asks for it.
"""

import copy
import json

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_adventure, build_party
from osrlib.core.character import party_to_document
from osrlib.core.clock import ROUNDS_PER_TURN, TimeUnit
from osrlib.core.effects import EFFECTS_STREAM
from osrlib.core.events import Visibility
from osrlib.crawl.adventure import Adventure
from osrlib.crawl.commands import AdvanceTime, RollDice, SetFlag
from osrlib.crawl.events import DiceRolledEvent, NoteRecordedEvent, TimeAdvancedEvent, TriggerFiredEvent
from osrlib.crawl.gates import FlagEqualsCondition
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import ADJUDICATION_STREAM, GameSession
from osrlib.crawl.triggers import FlagSetPattern, TriggerSpec
from osrlib.persistence import replay_game, save_game


def _streams(game: GameSession) -> dict:
    return {key: state.model_dump() for key, state in game.streams.export_states().items()}


def _adjudication(game: GameSession) -> dict | None:
    state = game.streams.export_states().get(ADJUDICATION_STREAM)
    return None if state is None else state.model_dump()


def _saved(game: GameSession) -> dict:
    """The save without the listener entries, which a replay that registers no listener doesn't have."""
    payload = save_game(game, include_event_log=False)["payload"]
    payload["adventure_state"].pop("listener_state")
    return payload


def _game(*triggers: TriggerSpec, seed: int = 5) -> GameSession:
    adventure = build_adventure(wandering_chance=0).model_copy(update={"triggers": triggers})
    game = GameSession.new(build_party(), adventure, seed=seed)
    game.register_listener(Interpreter(game))
    return game


def _lurker(chance: int | None = 2, **fields) -> TriggerSpec:
    return TriggerSpec(
        id="lurker",
        when=FlagSetPattern(key="enter"),
        chance_in_six=chance,
        consequences=(SetFlag(key="lurker", value=True),),
        **fields,
    )


def _rolls(game: GameSession) -> list:
    return [command for command in game.command_log if isinstance(command, RollDice)]


class TestTheField:
    @pytest.mark.parametrize("chance", [1, 3, 5])
    def test_a_chance_from_1_to_5_is_accepted(self, chance):
        assert _lurker(chance).chance_in_six == chance

    @pytest.mark.parametrize("chance", [0, 6, -1, 2.5, 2.0, True, "2"])
    def test_any_other_value_is_refused_when_the_document_loads(self, chance):
        document = _lurker(None).model_dump(mode="json")
        document["chance_in_six"] = chance
        with pytest.raises(ValidationError):
            TriggerSpec.model_validate(document)

    def test_it_defaults_to_none_and_round_trips_through_a_document(self):
        assert _lurker(None).model_dump(mode="json")["chance_in_six"] is None
        adventure = build_adventure().model_copy(update={"triggers": (_lurker(1),)})
        loaded = Adventure.model_validate_json(adventure.model_dump_json())
        assert loaded.triggers[0].chance_in_six == 1

    def test_a_document_written_before_the_field_loads_with_no_chance(self):
        document = _lurker(None).model_dump(mode="json")
        del document["chance_in_six"]
        assert TriggerSpec.model_validate(json.loads(json.dumps(document))).chance_in_six is None


class TestTheRoll:
    def test_the_trigger_fires_exactly_when_the_d6_rolls_under_or_equal_to_the_chance(self):
        outcomes = set()
        for seed in range(30):
            game = _game(_lurker(2), seed=seed)
            result = game.execute(SetFlag(key="enter", value=True))
            (rolled,) = [event for event in result.events if isinstance(event, DiceRolledEvent)]
            assert rolled.expression == "1d6" and rolled.visibility is Visibility.REFEREE
            fired = "lurker" in game.fired_triggers
            assert fired == (rolled.total <= 2)
            assert game.flags.get("lurker", False) is fired
            outcomes.add(fired)
        assert outcomes == {True, False}

    def test_the_roll_is_a_logged_command_stamped_with_the_trigger_before_the_firing(self):
        for seed in range(30):
            game = _game(_lurker(5), seed=seed)
            result = game.execute(SetFlag(key="enter", value=True))
            if game.fired_triggers:
                break
        assert [command.source for command in _rolls(game)] == ["trigger:lurker"]
        assert [event.code for event in result.events][:4] == [
            "session.flag.set",
            "adjudication.dice_rolled",
            "session.trigger.fired",
            "session.flag.set",
        ]

    def test_a_failed_roll_leaves_a_once_only_trigger_to_fire_on_a_later_match(self):
        seed = next(seed for seed in range(100) if not self._fires_first_time(seed))
        game = _game(_lurker(2), seed=seed)
        result = game.execute(SetFlag(key="enter", value=True))
        assert game.fired_triggers == []
        assert not [event for event in result.events if isinstance(event, TriggerFiredEvent | NoteRecordedEvent)]
        for _ in range(40):
            game.execute(SetFlag(key="enter", value=True))
            if game.fired_triggers:
                break
        assert game.fired_triggers == ["lurker"]
        rolls = len(_rolls(game))
        game.execute(SetFlag(key="enter", value=True))
        assert len(_rolls(game)) == rolls, "a fired once-only trigger rolls no more"

    @staticmethod
    def _fires_first_time(seed: int) -> bool:
        game = _game(_lurker(2), seed=seed)
        game.execute(SetFlag(key="enter", value=True))
        return bool(game.fired_triggers)

    def test_a_repeatable_trigger_rolls_on_each_match(self):
        game = _game(_lurker(3, repeatable=True))
        for _ in range(6):
            game.execute(SetFlag(key="enter", value=True))
        assert len(_rolls(game)) == 6

    def test_a_condition_that_fails_draws_nothing(self):
        game = _game(_lurker(2, conditions=(FlagEqualsCondition(key="door", value="open"),)))
        before = _streams(game)
        game.execute(SetFlag(key="enter", value=True))
        assert _rolls(game) == [] and _streams(game) == before

    def test_a_match_past_the_depth_limit_draws_nothing(self):
        chain = [
            TriggerSpec(
                id=f"step-{n}", when=FlagSetPattern(key=f"f{n}"), consequences=(SetFlag(key=f"f{n + 1}", value=True),)
            )
            for n in range(5)
        ]
        chain.append(TriggerSpec(id="deep", when=FlagSetPattern(key="f5"), chance_in_six=3))
        game = _game(*chain)
        before = _adjudication(game)
        result = game.execute(SetFlag(key="f0", value=True))
        assert _rolls(game) == []
        assert _adjudication(game) == before
        assert any(
            "trigger deep: not fired" in event.text for event in result.events if isinstance(event, NoteRecordedEvent)
        )

    def test_a_replay_rolls_the_same(self):
        party = build_party()
        starting = copy.deepcopy(party_to_document(party.members))
        adventure = build_adventure(wandering_chance=0).model_copy(update={"triggers": (_lurker(2, repeatable=True),)})
        game = GameSession.new(party, adventure, seed=8)
        game.register_listener(Interpreter(game))
        for _ in range(5):
            game.execute(SetFlag(key="enter", value=True))
        replayed = replay_game(8, starting, adventure, game.ruleset, list(game.command_log))
        assert _saved(replayed) == _saved(game)

    def test_the_players_see_neither_the_chance_nor_the_roll(self):
        for seed in range(10):
            game = _game(_lurker(3), seed=seed)
            result = game.execute(SetFlag(key="enter", value=True))
            players = [event for event in result.events if event.visibility is Visibility.PLAYER]
            assert not [event for event in players if isinstance(event, DiceRolledEvent)]
            assert "chance_in_six" not in game.view(Visibility.PLAYER).model_dump_json()


class TestNoChanceDrawsNothing:
    def test_a_trigger_without_a_chance_fires_as_before_and_draws_nothing(self):
        game = _game(_lurker(None, repeatable=True))
        before = _streams(game)
        for _ in range(3):
            game.execute(SetFlag(key="enter", value=True))
        assert _rolls(game) == []
        assert _streams(game) == before
        assert game.flags["lurker"] is True

    def test_a_trigger_without_a_chance_draws_as_a_session_without_triggers(self):
        plain = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=5)
        game = _game(_lurker(None, repeatable=True))
        for session in (plain, game):
            session.execute(SetFlag(key="enter", value=True))
            session.execute(AdvanceTime(n=3, unit=TimeUnit.TURN))
        assert _streams(game) == _streams(plain)


class TestADiceSpan:
    def test_the_span_rolls_on_the_adjudication_stream(self):
        game = _game()
        before = _streams(game)
        start = game.clock.rounds
        result = game.execute(AdvanceTime(n_dice="1d4", unit=TimeUnit.TURN))
        rolled, advanced = result.events[0], result.events[-1]
        assert isinstance(rolled, DiceRolledEvent) and rolled.visibility is Visibility.REFEREE
        assert rolled.expression == "1d4"
        assert isinstance(advanced, TimeAdvancedEvent) and advanced.n == rolled.total
        assert game.clock.rounds == start + rolled.total * ROUNDS_PER_TURN
        after = _streams(game)
        assert {key for key in after if after[key] != before.get(key)} <= {ADJUDICATION_STREAM, EFFECTS_STREAM}
        assert after[ADJUDICATION_STREAM] != before.get(ADJUDICATION_STREAM)
        assert after.get(EFFECTS_STREAM) == _streams(self._fixed_span(rolled.total)).get(EFFECTS_STREAM)

    @staticmethod
    def _fixed_span(n: int) -> GameSession:
        game = _game()
        game.execute(AdvanceTime(n=n, unit=TimeUnit.TURN))
        return game

    def test_a_roll_below_1_counts_as_1(self):
        for seed in range(20):
            game = _game(seed=seed)
            start = game.clock.rounds
            result = game.execute(AdvanceTime(n_dice="1d4-2", unit=TimeUnit.ROUND))
            assert game.clock.rounds == start + max(1, result.events[0].total)
            assert result.events[-1].n == max(1, result.events[0].total)

    def test_a_fixed_span_draws_nothing(self):
        game = _game()
        before = _adjudication(game)
        game.execute(AdvanceTime(n=2, unit=TimeUnit.TURN))
        assert _adjudication(game) == before

    @pytest.mark.parametrize(
        "fields",
        [
            {},
            {"n": 1, "n_dice": "1d4"},
            {"n_dice": "1d4-4"},
            {"n_dice": "five"},
            {"n_dice": "5d6", "unit": TimeUnit.DAY},
            {"n_dice": "1d6x50000", "unit": TimeUnit.ROUND},
        ],
    )
    def test_a_span_that_play_cant_use_is_refused_when_it_is_built(self, fields):
        fields = {"unit": TimeUnit.TURN, **fields}
        with pytest.raises(ValidationError):
            AdvanceTime(**fields)

    def test_the_longest_rolled_spans_that_fit_are_accepted(self):
        AdvanceTime(n_dice="1d4x7", unit=TimeUnit.DAY)
        AdvanceTime(n_dice="1d4x1008", unit=TimeUnit.TURN)

    def test_a_consequence_rolls_its_span_and_a_replay_rolls_the_same(self):
        party = build_party()
        starting = copy.deepcopy(party_to_document(party.members))
        trigger = TriggerSpec(
            id="lost",
            when=FlagSetPattern(key="maze"),
            repeatable=True,
            consequences=(AdvanceTime(n_dice="1d4", unit=TimeUnit.TURN),),
        )
        adventure = build_adventure(wandering_chance=0).model_copy(update={"triggers": (trigger,)})
        loaded = Adventure.model_validate_json(adventure.model_dump_json())
        assert loaded.triggers[0].consequences[0].n_dice == "1d4"
        game = GameSession.new(party, adventure, seed=2)
        game.register_listener(Interpreter(game))
        start = game.clock.rounds
        result = game.execute(SetFlag(key="maze", value=True))
        (rolled,) = [event for event in result.events if isinstance(event, DiceRolledEvent)]
        assert game.clock.rounds == start + rolled.total * ROUNDS_PER_TURN
        game.execute(SetFlag(key="maze", value=True))
        replayed = replay_game(2, starting, adventure, game.ruleset, list(game.command_log))
        assert _saved(replayed) == _saved(game)

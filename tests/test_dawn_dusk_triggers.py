"""A trigger at dawn and at dusk, wherever the party is (#548).

The session emits a referee `DawnDuskEvent` at each dawn and dusk the clock passes, in town, underground, and on a level
open to the sky, and a `DawnDuskPattern` matches it. The interpreter reads a command's events after the command, so a
command that passes several dawns and dusks fires a repeatable trigger once for each, after the command's own events.
"""

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_party
from osrlib.core.clock import ROUNDS_PER_TURN, TimeUnit
from osrlib.core.events import Visibility
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import AdvanceTime, EnterDungeon, Rest, RollDice, SetFlag
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec, WanderingSpec
from osrlib.crawl.events import DawnDuskEvent, LightEvent, NoteRecordedEvent, TriggerFiredEvent
from osrlib.crawl.gates import TimeOfDayCondition
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import DawnDuskPattern, TriggerSpec
from osrlib.messages import format_message

HOUR = 6 * ROUNDS_PER_TURN


def _adventure(*triggers: TriggerSpec, light: str = "dark", travel_turns: int = 1, **fields) -> Adventure:
    level = LevelSpec(
        number=1, width=1, height=1, entrance=(0, 0), light=light, wandering=WanderingSpec(chance_in_six=0)
    )
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    town = TownSpec(name="Startingdale", travel_turns={"crypt": travel_turns})
    return Adventure(name="A", town=town, dungeons=(crypt,), triggers=triggers, **fields)


def _game(adventure: Adventure, seed: int = 3) -> GameSession:
    game = GameSession.new(build_party(), adventure, seed=seed)
    game.register_listener(Interpreter(game))
    return game


def _at(moment: str, trigger_id: str | None = None, **fields) -> TriggerSpec:
    trigger_id = trigger_id or f"at-{moment}"
    return TriggerSpec(
        id=trigger_id,
        when=DawnDuskPattern(moment=moment),
        consequences=(SetFlag(key=trigger_id, value=True),),
        **fields,
    )


def _firings(result, trigger_id: str) -> int:
    return sum(1 for event in result.events if isinstance(event, TriggerFiredEvent) and event.trigger_id == trigger_id)


class TestThePattern:
    def test_its_document_form(self):
        assert DawnDuskPattern(moment="dusk").model_dump(mode="json") == {"pattern_type": "dawn_dusk", "moment": "dusk"}

    @pytest.mark.parametrize("moment", ["noon", "", None])
    def test_another_moment_is_refused(self, moment):
        with pytest.raises(ValidationError):
            DawnDuskPattern.model_validate({"pattern_type": "dawn_dusk", "moment": moment})

    def test_the_events_code_follows_its_moment_and_a_contradicting_code_is_refused(self):
        assert DawnDuskEvent(moment="dusk", rounds_total=0).code == "session.time.dusk"
        assert DawnDuskEvent(moment="dawn", rounds_total=0).code == "session.time.dawn"
        with pytest.raises(ValidationError, match="doesn't match moment"):
            DawnDuskEvent(moment="dusk", code="session.time.dawn", rounds_total=0)
        with pytest.raises(ValidationError, match="doesn't match moment"):
            DawnDuskEvent.model_validate({"moment": "dawn", "code": "session.time.dusk", "rounds_total": 0})

    def test_it_round_trips_in_an_adventure_document(self):
        adventure = _adventure(_at("dawn"))
        assert Adventure.model_validate_json(adventure.model_dump_json()) == adventure

    def test_a_day_with_no_dawn_or_dusk_refuses_a_trigger_that_waits_for_one(self):
        with pytest.raises(ValidationError, match="neither dawn nor dusk"):
            _adventure(_at("dusk"), dawn_hour=0, dusk_hour=24)

    def test_a_day_with_no_dawn_or_dusk_refuses_a_quest_clause_that_waits_for_one(self):
        quest = QuestSpec(
            id="vigil",
            name="Vigil",
            objectives=(ObjectiveSpec(id="wait", when=TriggerClause(pattern=DawnDuskPattern(moment="dawn"))),),
        )
        with pytest.raises(ValidationError, match="neither dawn nor dusk"):
            _adventure(dawn_hour=0, dusk_hour=24, quests=(quest,))
        _adventure(dawn_hour=0, dusk_hour=24)


class TestWhereverThePartyIs:
    def test_dusk_in_town_fires_the_trigger_and_tells_only_the_referee(self):
        game = _game(_adventure(_at("dusk")))
        game.execute(AdvanceTime(n=9 * 6, unit=TimeUnit.TURN))  # five in the afternoon
        assert game.flags == {}
        result = game.execute(AdvanceTime(n=2 * 6, unit=TimeUnit.TURN))
        (dusk,) = [event for event in result.events if isinstance(event, DawnDuskEvent)]
        assert (dusk.code, dusk.moment, dusk.visibility) == ("session.time.dusk", "dusk", Visibility.REFEREE)
        assert dusk.rounds_total == 10 * HOUR
        assert format_message(dusk) == f"Dusk comes, at round {10 * HOUR}."
        assert not [event for event in result.events if isinstance(event, LightEvent)]
        assert game.flags == {"at-dusk": True}

    def test_dusk_underground_fires_the_trigger_and_the_players_learn_only_what_its_consequences_show(self):
        game = _game(_adventure(_at("dusk")))
        game.execute(EnterDungeon(dungeon_id="crypt"))
        result = game.execute(AdvanceTime(n=10 * 6, unit=TimeUnit.TURN))
        assert game.flags == {"at-dusk": True}
        players = [event for event in result.events if event.visibility is Visibility.PLAYER]
        assert not [event for event in players if isinstance(event, LightEvent | DawnDuskEvent)]
        assert not [event for event in players if "dusk" in event.code or "dawn" in event.code]

    def test_on_a_level_open_to_the_sky_the_players_hear_of_dusk_first(self):
        game = _game(_adventure(_at("dusk"), light="open_sky"))
        game.execute(EnterDungeon(dungeon_id="crypt"))
        result = game.execute(AdvanceTime(n=10 * 6, unit=TimeUnit.TURN))
        codes = [event.code for event in result.events]
        at = codes.index("exploration.light.dusk")
        assert codes[at + 1] == "session.time.dusk"
        assert result.events[at].visibility is Visibility.PLAYER
        assert game.flags == {"at-dusk": True}

    def test_travel_that_passes_dusk_fires_the_trigger(self):
        game = _game(_adventure(_at("dusk"), travel_turns=12, start_hour=17))
        result = game.execute(EnterDungeon(dungeon_id="crypt"))
        assert _firings(result, "at-dusk") == 1

    def test_a_dawn_trigger_waits_for_dawn(self):
        game = _game(_adventure(_at("dawn")))
        game.execute(AdvanceTime(n=12 * 6, unit=TimeUnit.TURN))
        assert game.flags == {}
        game.execute(AdvanceTime(n=12 * 6, unit=TimeUnit.TURN))
        assert game.flags == {"at-dawn": True}


class TestOneCommandAcrossSeveralBoundaries:
    def test_a_day_of_rest_fires_dusk_then_dawn_after_the_rests_own_events(self):
        game = _game(_adventure(_at("dawn"), _at("dusk")))
        result = game.execute(Rest(kind="day"))
        codes = [event.code for event in result.events]
        assert [code for code in codes if code.startswith("session.time.")] == [
            "session.time.dusk",
            "session.time.dawn",
        ]
        fired = [event.trigger_id for event in result.events if isinstance(event, TriggerFiredEvent)]
        assert fired == ["at-dusk", "at-dawn"]
        assert codes.index("session.trigger.fired") > codes.index("exploration.rest.rested")

    def test_a_repeatable_trigger_fires_at_each_dusk_and_a_once_only_trigger_at_the_first(self):
        game = _game(_adventure(_at("dusk", "every", repeatable=True), _at("dusk", "once")))
        result = game.execute(AdvanceTime(n=3, unit=TimeUnit.DAY))
        assert _firings(result, "every") == 3
        assert _firings(result, "once") == 1

    def test_conditions_read_the_state_at_the_end_of_the_command(self):
        night_only = _at("dusk", conditions=(TimeOfDayCondition(period="night"),))
        game = _game(_adventure(night_only))
        game.execute(AdvanceTime(n=1, unit=TimeUnit.DAY))  # past dusk, ending at eight the next morning
        assert game.flags == {}
        game.execute(AdvanceTime(n=12 * 6, unit=TimeUnit.TURN))  # past dusk, ending at eight at night
        assert game.flags == {"at-dusk": True}

    def test_a_dusk_trigger_with_a_chance_rolls_at_each_dusk(self):
        game = _game(_adventure(_at("dusk", repeatable=True, chance_in_six=3)))
        result = game.execute(AdvanceTime(n=4, unit=TimeUnit.DAY))
        rolls = [command for command in game.command_log if isinstance(command, RollDice)]
        assert [command.source for command in rolls] == ["trigger:at-dusk"] * 4
        dice = [event.total for event in result.events if event.code == "adjudication.dice_rolled"]
        assert _firings(result, "at-dusk") == sum(1 for total in dice if total <= 3)

    def test_a_dawn_trigger_that_passes_another_dawn_stops_at_the_depth_limit(self):
        again = TriggerSpec(
            id="again",
            when=DawnDuskPattern(moment="dawn"),
            repeatable=True,
            consequences=(AdvanceTime(n=1, unit=TimeUnit.DAY),),
        )
        game = _game(_adventure(again))
        result = game.execute(AdvanceTime(n=1, unit=TimeUnit.DAY))
        assert result.accepted
        assert 1 <= _firings(result, "again") <= 5
        notes = [event.text for event in result.events if isinstance(event, NoteRecordedEvent)]
        assert any("trigger again: not fired" in note for note in notes)


class TestAQuest:
    def test_an_objective_completes_at_dawn(self):
        quest = QuestSpec(
            id="vigil",
            name="Vigil",
            objectives=(ObjectiveSpec(id="wait", when=TriggerClause(pattern=DawnDuskPattern(moment="dawn"))),),
        )
        game = _game(_adventure(quests=(quest,)))
        game.execute(AdvanceTime(n=1, unit=TimeUnit.DAY))
        assert game.quests["vigil"].status == "completed"

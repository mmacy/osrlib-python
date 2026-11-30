"""The hour of the day, day and night, and a level open to the sky (#548).

The OSE SRD gives no hours for day and night, so `Adventure.dawn_hour` and `Adventure.dusk_hour`, 6 and 18 by default,
are osrlib's, as is `Adventure.start_hour`, 8 by default. A `time_of_day` condition reads them wherever a condition is
read, and a level whose `light` is `"open_sky"` is lit by daylight by day and dark by night.
"""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

import positions_fixtures as pf
from crawl_fixtures import DEN_REF, build_den_adventure, build_party
from osrlib.core.clock import ROUNDS_PER_TURN, TimeUnit
from osrlib.core.effects import EffectsLedger
from osrlib.core.events import Visibility
from osrlib.core.tables import ReactionResult
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import AdvanceTime, EnterDungeon, MoveParty, OpenDoor, SessionMode, SetFlag
from osrlib.crawl.dungeon import (
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    KeyedEncounter,
    KeyedMonster,
    LevelSpec,
)
from osrlib.crawl.events import LightEvent
from osrlib.crawl.gates import GateSpec, TimeOfDayCondition, condition_holds
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import FlagSetPattern, TriggerSpec
from osrlib.persistence import load_game, save_game

HOUR = 6 * ROUNDS_PER_TURN
NIGHT = TimeOfDayCondition(period="night")


def _level(light: str = "dark", **fields) -> LevelSpec:
    return LevelSpec(number=1, width=2, height=1, entrance=(0, 0), light=light, **fields)


def _adventure(level: LevelSpec | None = None, **fields) -> Adventure:
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level or _level(),))
    return Adventure(name="A", town=TownSpec(name="Startingdale"), dungeons=(crypt,), **fields)


def _game(adventure: Adventure | None = None, *, interpreter: bool = False) -> GameSession:
    game = GameSession.new(build_party(), adventure or _adventure(), seed=3)
    if interpreter:
        game.register_listener(Interpreter(game))
    return game


def _hours(game: GameSession, hours: int):
    return game.execute(AdvanceTime(n=hours * 6, unit=TimeUnit.TURN))


class TestTheHour:
    def test_play_starts_at_eight_in_the_morning_by_default(self):
        game = _game()
        view = game.view(Visibility.PLAYER)
        assert (game.clock.rounds, game.hour, game.daytime) == (0, 8, True)
        assert (view.hour, view.daytime) == (8, True)

    def test_the_hour_follows_the_clock_and_wraps_at_midnight(self):
        game = _game(_adventure(start_hour=20))
        assert (game.hour, game.daytime) == (20, False)
        _hours(game, 5)
        assert (game.hour, game.daytime) == (1, False)
        _hours(game, 5)
        assert (game.hour, game.daytime) == (6, True)
        game.execute(AdvanceTime(n=HOUR - 1, unit=TimeUnit.ROUND))
        assert game.hour == 6

    def test_dawn_and_dusk_are_the_adventures(self):
        game = _game(_adventure(start_hour=4, dawn_hour=5, dusk_hour=24))
        assert not game.daytime
        _hours(game, 1)
        assert game.daytime
        _hours(game, 18)
        assert (game.hour, game.daytime) == (23, True)

    @pytest.mark.parametrize(("dawn", "dusk"), [(18, 6), (6, 6)])
    def test_a_dawn_no_earlier_than_dusk_is_refused_when_the_document_loads(self, dawn, dusk):
        document = json.loads(_adventure().model_dump_json())
        document.update(dawn_hour=dawn, dusk_hour=dusk)
        with pytest.raises(ValidationError):
            Adventure.model_validate(document)

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("start_hour", 24),
            ("start_hour", -1),
            ("dawn_hour", 24),
            ("start_hour", True),
            ("start_hour", "8"),
            ("start_hour", 8.0),
            ("dawn_hour", False),
            ("dusk_hour", "18"),
        ],
    )
    def test_an_hour_out_of_bounds_is_refused(self, field, value):
        document = json.loads(_adventure().model_dump_json())
        document[field] = value
        with pytest.raises(ValidationError):
            Adventure.model_validate(document)

    def test_a_document_without_the_fields_gets_the_defaults(self):
        document = json.loads(_adventure().model_dump_json())
        for field in ("start_hour", "dawn_hour", "dusk_hour"):
            del document[field]
        adventure = Adventure.model_validate(document)
        assert (adventure.start_hour, adventure.dawn_hour, adventure.dusk_hour) == (8, 6, 18)

    def test_the_day_boundary_still_falls_24_hours_after_play_starts(self):
        game = _game()
        result = game.execute(AdvanceTime(n=143, unit=TimeUnit.TURN))
        assert not [event for event in result.events if event.code.startswith("exploration.provisions.")]
        result = game.execute(AdvanceTime(n=1, unit=TimeUnit.TURN))
        assert [event for event in result.events if event.code.startswith("exploration.provisions.")]
        assert game.hour == 8

    def test_a_save_round_trips_the_hour(self):
        game = _game(_adventure(start_hour=21))
        _hours(game, 2)
        loaded = load_game(save_game(game))
        assert (loaded.hour, loaded.daytime) == (23, False)


class TestTheCondition:
    def test_negate_inverts_it(self):
        ledger = EffectsLedger()
        for daytime in (True, False):
            held = condition_holds(NIGHT, members=[], flags={}, ledger=ledger, daytime=daytime)
            negated = TimeOfDayCondition(period="night", negate=True)
            day = TimeOfDayCondition(period="day")
            assert held is not daytime
            assert condition_holds(negated, members=[], flags={}, ledger=ledger, daytime=daytime) is daytime
            assert condition_holds(day, members=[], flags={}, ledger=ledger, daytime=daytime) is daytime

    @pytest.mark.parametrize("negate", ["yes", 1, "true"])
    def test_negate_takes_only_a_boolean(self, negate):
        with pytest.raises(ValidationError):
            TimeOfDayCondition.model_validate({"condition_type": "time_of_day", "period": "night", "negate": negate})

    def test_it_needs_to_know_whether_its_day(self):
        with pytest.raises(ValueError, match="daytime"):
            condition_holds(NIGHT, members=[], flags={}, ledger=EffectsLedger())

    def test_a_gate_opens_only_at_night(self):
        door = Edge(kind=EdgeKind.DOOR, door=DoorSpec(requires=GateSpec(condition=NIGHT)))
        game = _game(_adventure(_level(edges={"1,0:west": door})))
        assert game.execute(EnterDungeon(dungeon_id="crypt")).accepted
        refused = game.execute(OpenDoor(direction=Direction.EAST))
        assert [rejection.code for rejection in refused.rejections] == ["exploration.door.gate_refused"]
        _hours(game, 10)
        assert not game.daytime
        assert game.execute(OpenDoor(direction=Direction.EAST)).accepted

    def test_a_trigger_fires_only_at_night(self):
        trigger = TriggerSpec(
            id="owls",
            when=FlagSetPattern(key="listen"),
            conditions=(NIGHT,),
            repeatable=True,
            consequences=(SetFlag(key="owls", value=True),),
        )
        game = _game(_adventure(triggers=(trigger,)), interpreter=True)
        game.execute(SetFlag(key="listen", value=True))
        assert "owls" not in game.flags
        _hours(game, 12)
        game.execute(SetFlag(key="listen", value=True))
        assert game.flags["owls"] is True

    def test_a_quest_objective_completes_only_at_night(self):
        quest = QuestSpec(
            id="vigil",
            name="Vigil",
            objectives=(
                ObjectiveSpec(id="watch", when=TriggerClause(pattern=FlagSetPattern(key="watch"), conditions=(NIGHT,))),
            ),
        )
        game = _game(_adventure(quests=(quest,)), interpreter=True)
        game.execute(SetFlag(key="watch", value=True))
        assert not game.quests["vigil"].objectives["watch"].complete
        _hours(game, 12)
        game.execute(SetFlag(key="watch", value=True))
        assert game.quests["vigil"].objectives["watch"].complete


def _night_goblins() -> Adventure:
    encounter = KeyedEncounter(
        monsters=(KeyedMonster(template_id="goblin", count_fixed=3),),
        stance=ReactionResult.INDIFFERENT,
        aware=True,
        requires=NIGHT,
    )
    return build_den_adventure(encounter).model_copy(update={"start_hour": 17})


class TestAKeyedEncounter:
    def _enter_den(self, game: GameSession):
        while game.dungeon_state.location.position[0] < 6:
            assert game.execute(MoveParty(direction=Direction.EAST)).accepted

    def test_a_den_found_empty_by_day_stays_empty_through_dusk_and_is_read_again_on_the_next_entry(self):
        game = GameSession.new(build_party(), _night_goblins(), seed=7)
        assert game.execute(EnterDungeon(dungeon_id="den")).accepted
        assert game.daytime
        self._enter_den(game)
        assert game.encounter is None
        assert game.dungeon_state.entry_checked_area == DEN_REF
        _hours(game, 2)
        assert not game.daytime
        assert game.execute(MoveParty(direction=Direction.EAST)).accepted
        assert game.encounter is None, "the condition is read on entry and held for the stay"
        assert game.execute(MoveParty(direction=Direction.WEST)).accepted
        assert game.execute(MoveParty(direction=Direction.WEST)).accepted
        result = game.execute(MoveParty(direction=Direction.EAST))
        assert "encounter.started" in [event.code for event in result.events]


def _open_sky(start_hour: int = 17) -> Adventure:
    return pf.corridor().model_copy(update={"start_hour": start_hour})


class TestAnOpenSkyLevel:
    @staticmethod
    def _session(light: str = "open_sky", start_hour: int = 17, seed: int = 1) -> GameSession:
        adventure = pf.corridor()
        dungeon = adventure.dungeons[0]
        levels = tuple(level.model_copy(update={"light": light}) for level in dungeon.levels)
        adventure = adventure.model_copy(
            update={"start_hour": start_hour, "dungeons": (dungeon.model_copy(update={"levels": levels}),)}
        )
        return pf.session(seed, (pf.HILD, pf.OSRIC), adventure=adventure)

    def test_it_is_lit_by_day_and_dark_by_night(self):
        game = self._session()
        assert game.daytime
        assert game.party_light() == (True, True)
        result = _hours(game, 1)
        assert not game.daytime
        assert game.party_light() == (False, True)
        dusk = [event for event in result.events if isinstance(event, LightEvent)]
        assert [(event.code, event.source, event.character_id) for event in dusk] == [
            ("exploration.light.dusk", "daylight", None)
        ]
        assert dusk[0].visibility is Visibility.PLAYER
        result = _hours(game, 12)
        assert game.party_light() == (True, True)
        assert [event.code for event in result.events if isinstance(event, LightEvent)] == ["exploration.light.dawn"]

    def test_the_view_shows_the_level_as_open_to_the_sky(self):
        game = self._session()
        assert [level.light for level in game.view(Visibility.PLAYER).explored] == ["open_sky"]

    @pytest.mark.parametrize(("n", "unit"), [(1, TimeUnit.DAY), (8640, TimeUnit.ROUND)])
    def test_a_whole_day_tells_of_each_dusk_and_dawn(self, n, unit):
        game = self._session()
        result = game.execute(AdvanceTime(n=n, unit=unit))
        codes = [event.code for event in result.events if isinstance(event, LightEvent)]
        assert codes == ["exploration.light.dusk", "exploration.light.dawn"]

    @pytest.mark.parametrize("light", ["dark", "daylight"])
    def test_dusk_says_nothing_on_another_level(self, light):
        game = self._session(light)
        result = _hours(game, 1)
        assert not [event for event in result.events if isinstance(event, LightEvent)]

    def test_cells_seen_by_day_stay_seen_after_dusk(self):
        game = self._session()
        seen = {tuple(cell) for level in game.view(Visibility.PLAYER).explored for cell in level.cells}
        assert len(seen) > 1
        _hours(game, 1)
        after = {tuple(cell) for level in game.view(Visibility.PLAYER).explored for cell in level.cells}
        assert seen <= after

    def test_orcs_take_the_penalty_by_day_and_not_after_dusk(self):
        for start_hour, expected in ((12, {-1}), (22, {0})):
            adventure = pf.corridor()
            dungeon = adventure.dungeons[0]
            levels = tuple(level.model_copy(update={"light": "open_sky"}) for level in dungeon.levels)
            adventure = adventure.model_copy(
                update={"start_hour": start_hour, "dungeons": (dungeon.model_copy(update={"levels": levels}),)}
            )
            game = pf.battle((pf.HILD, pf.OSRIC), template_id="orc", distance=5, adventure=adventure)
            attacks = []
            for _ in range(6):
                attacks.extend(pf.monster_attacks(game, pf.play(game)))
                if attacks or game.mode is not SessionMode.BATTLE:
                    break
            assert attacks
            assert {attack.modifier for attack in attacks} == expected, start_hour


def test_a_day_that_never_ends_has_no_dawn_or_dusk():
    adventure = pf.corridor()
    dungeon = adventure.dungeons[0]
    levels = tuple(level.model_copy(update={"light": "open_sky"}) for level in dungeon.levels)
    adventure = adventure.model_copy(
        update={"dawn_hour": 0, "dusk_hour": 24, "dungeons": (dungeon.model_copy(update={"levels": levels}),)}
    )
    game = pf.session(1, (pf.HILD, pf.OSRIC), adventure=adventure)
    result = game.execute(AdvanceTime(n=2, unit=TimeUnit.DAY))
    assert game.daytime
    assert not [event for event in result.events if isinstance(event, LightEvent)]


OLD_SAVE = Path(__file__).parent / "saves" / "time_of_day_2.18.0.json"
"""A save that osrlib 2.18.0 wrote: two members on a daylight level, 121 rounds in. Its adventure has no hours."""


def test_a_2_18_0_save_loads_with_the_default_hours():
    session = load_game(json.loads(OLD_SAVE.read_text()))
    assert (session.adventure.start_hour, session.adventure.dawn_hour, session.adventure.dusk_hour) == (8, 6, 18)
    view = session.view(Visibility.PLAYER)
    assert (view.clock_rounds, view.hour, view.daytime) == (121, 8, True)
    assert session.party_light() == (True, True)

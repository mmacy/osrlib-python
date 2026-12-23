"""The referee's `PlaceParty` reports only what the placement changed (#479).

The shared delve has a corridor on level 1 from (0, 0) east to (2, 0), the pit room at (1, 1), and room_a, the guard
room with a keyed goblin encounter, at (2, 1) to (3, 2). A stuck door joins (2, 0) to room_a. Level 2 has the crypt at
(2, 0), with a keyed skeleton encounter.
"""

from crawl_fixtures import build_adventure, build_party
from osrlib.crawl.commands import EndEncounter, EnterDungeon, ForceDoor, GrantItem, MoveParty, PlaceParty, SetFlag
from osrlib.crawl.dungeon import Direction, PartyLocation
from osrlib.crawl.events import (
    DetectionRolledEvent,
    DoorEvent,
    EncounterStartedEvent,
    FlagSetEvent,
    LocationEnteredEvent,
    PartyMovedEvent,
    TrapEvent,
)
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import GameSession, SessionMode
from osrlib.crawl.triggers import (
    AreaEnteredPattern,
    DungeonEnteredPattern,
    LevelEnteredPattern,
    TownEnteredPattern,
    TriggerSpec,
)

FIGHTER = "character-0001"


def _counter(trigger_id: str, pattern) -> TriggerSpec:
    return TriggerSpec(
        id=trigger_id, when=pattern, repeatable=True, consequences=(SetFlag(key=trigger_id, value=True),)
    )


def _session(seed: int = 5) -> GameSession:
    adventure = build_adventure(wandering_chance=0).model_copy(
        update={
            "triggers": (
                _counter("dungeon", DungeonEnteredPattern(dungeon_id="delve")),
                _counter("level_1", LevelEnteredPattern(dungeon_id="delve", level_number=1)),
                _counter("level_2", LevelEnteredPattern(dungeon_id="delve", level_number=2)),
                _counter("town", TownEnteredPattern()),
                _counter("room_a", AreaEnteredPattern(dungeon_id="delve", level_number=1, area_id="room_a")),
            )
        }
    )
    session = GameSession.new(build_party(), adventure, seed=seed)
    session.register_listener(Interpreter(session))
    assert session.execute(GrantItem(character_id=FIGHTER, item_id="iron_spikes")).accepted
    return session


def _place(session, position, *, level_number: int = 1, facing: Direction = Direction.EAST):
    return session.execute(
        PlaceParty(
            location=PartyLocation(
                kind="dungeon", dungeon_id="delve", level_number=level_number, position=position, facing=facing
            )
        )
    )


def _fired(result) -> list[str]:
    return [event.key for event in result.events if isinstance(event, FlagSetEvent)]


def _entries(result) -> list[tuple[str, str | None]]:
    return [
        (event.location_kind, event.via if event.location_kind in ("dungeon", "level") else None)
        for event in result.events
        if isinstance(event, LocationEnteredEvent)
    ]


class TestWithinOneLevel:
    def test_a_placement_on_the_same_level_reports_a_step_and_fires_no_entry_trigger(self):
        session = _session()
        assert _fired(session.execute(EnterDungeon(dungeon_id="delve"))) == ["dungeon", "level_1"]
        result = _place(session, (1, 0), facing=Direction.SOUTH)
        assert result.accepted
        assert _entries(result) == []
        assert _fired(result) == []
        moved = [event for event in result.events if isinstance(event, PartyMovedEvent)]
        assert [(event.code, event.x, event.y, event.facing) for event in moved] == [
            ("exploration.party.placed", 1, 0, "south")
        ]
        assert session.mode is SessionMode.EXPLORING

    def test_a_placement_into_an_area_reports_the_area_and_opens_no_encounter(self):
        session = _session()
        session.execute(EnterDungeon(dungeon_id="delve"))
        result = _place(session, (2, 1))
        assert _entries(result) == [("area", None)]
        assert _fired(result) == ["room_a"]
        assert session.encounter is None
        assert session.mode is SessionMode.EXPLORING
        assert not any(isinstance(event, EncounterStartedEvent) for event in result.events)
        # Another cell of the same area is no new entry.
        again = _place(session, (3, 2))
        assert _entries(again) == []
        assert _fired(again) == []

    def test_a_placement_into_a_trapped_room_rolls_no_spring_die(self):
        session = _session()
        session.execute(EnterDungeon(dungeon_id="delve"))
        result = _place(session, (1, 1))
        assert _entries(result) == [("area", None)]
        assert not any(isinstance(event, (DetectionRolledEvent, TrapEvent)) for event in result.events)
        assert session.dungeon_state.sprung_traps == []

    def test_the_doors_the_party_left_open_swing_shut_behind_a_placement(self):
        session = _session(seed=3)
        session.execute(EnterDungeon(dungeon_id="delve"))
        _place(session, (2, 0))
        while session.execute(ForceDoor(direction=Direction.SOUTH, character_id=FIGHTER)).events[0].code != (
            "exploration.door.forced"
        ):
            pass
        result = _place(session, (0, 0))
        shut = [
            (event.code, event.x, event.y, event.direction) for event in result.events if isinstance(event, DoorEvent)
        ]
        assert shut == [("exploration.door.swung_shut", 2, 1, "north")]
        assert not session.dungeon_state.doors["delve:1:2,1:north"].open

    def test_a_placement_next_to_the_open_door_leaves_it_open(self):
        session = _session(seed=3)
        session.execute(EnterDungeon(dungeon_id="delve"))
        _place(session, (2, 0))
        while session.execute(ForceDoor(direction=Direction.SOUTH, character_id=FIGHTER)).events[0].code != (
            "exploration.door.forced"
        ):
            pass
        result = _place(session, (2, 1))
        assert not any(event.code == "exploration.door.swung_shut" for event in result.events)
        assert session.dungeon_state.doors["delve:1:2,1:north"].open


class TestAcrossLevelsAndDungeons:
    def test_a_placement_on_another_level_reports_a_level_entry(self):
        session = _session()
        session.execute(EnterDungeon(dungeon_id="delve"))
        result = _place(session, (0, 0), level_number=2)
        assert _entries(result) == [("level", "placed")]
        assert _fired(result) == ["level_2"]
        assert not any(isinstance(event, PartyMovedEvent) for event in result.events)
        back = _place(session, (1, 0))
        assert _entries(back) == [("level", "placed")]
        assert _fired(back) == ["level_1"]

    def test_a_placement_on_another_level_shuts_the_doors_on_the_level_it_leaves(self):
        session = _session(seed=3)
        session.execute(EnterDungeon(dungeon_id="delve"))
        _place(session, (2, 0))
        while session.execute(ForceDoor(direction=Direction.SOUTH, character_id=FIGHTER)).events[0].code != (
            "exploration.door.forced"
        ):
            pass
        result = _place(session, (0, 0), level_number=2)
        assert [event.code for event in result.events if event.code.startswith("exploration.door")] == [
            "exploration.door.swung_shut"
        ]

    def test_a_placement_into_a_keyed_area_on_another_level_opens_no_encounter(self):
        session = _session()
        session.execute(EnterDungeon(dungeon_id="delve"))
        result = _place(session, (2, 0), level_number=2)
        assert _entries(result) == [("level", "placed"), ("area", None)]
        assert session.encounter is None
        # Walking out and back in opens the crypt's encounter, as it always did.
        session.execute(MoveParty(direction=Direction.WEST))
        session.execute(MoveParty(direction=Direction.EAST))
        assert session.encounter is not None

    def test_a_placement_from_town_reports_a_dungeon_entry(self):
        session = _session()
        result = _place(session, (1, 0))
        assert _entries(result) == [("dungeon", "placed")]
        assert _fired(result) == ["dungeon", "level_1"]


class TestTown:
    def test_a_placement_in_town_from_a_dungeon_reports_the_town_entry(self):
        session = _session()
        session.execute(EnterDungeon(dungeon_id="delve"))
        result = session.execute(PlaceParty(location=PartyLocation(kind="town")))
        assert _entries(result) == [("town", None)]
        assert _fired(result) == ["town"]
        assert session.mode is SessionMode.TOWN

    def test_a_placement_in_town_while_in_town_changes_nothing(self):
        session = _session()
        result = session.execute(PlaceParty(location=PartyLocation(kind="town")))
        assert result.accepted
        assert result.events == ()
        assert session.mode is SessionMode.TOWN
        assert session.command_log[-1] == PlaceParty(location=PartyLocation(kind="town"))


class TestKeyedAreas:
    """A placement runs no arrival checks, but it decides where the party's next step enters from (#476, #479)."""

    def _met_room_a(self):
        session = _session()
        session.execute(EnterDungeon(dungeon_id="delve"))
        _place(session, (2, 1))
        assert session.execute(MoveParty(direction=Direction.EAST)).accepted
        assert session.encounter is not None, "precondition: the step inside room_a opened its encounter"
        assert session.execute(EndEncounter(outcome="parley")).accepted
        return session

    def test_a_placement_back_into_the_met_area_and_a_step_inside_open_nothing(self):
        session = self._met_room_a()
        _place(session, (2, 2))
        session.execute(MoveParty(direction=Direction.EAST))
        assert session.encounter is None

    def test_a_placement_outside_and_a_step_back_in_open_the_encounter_again(self):
        session = _session()
        session.execute(EnterDungeon(dungeon_id="delve"))
        _place(session, (1, 0), level_number=2)
        session.execute(MoveParty(direction=Direction.EAST))
        assert session.encounter is not None, "precondition: the crypt's encounter opened"
        assert session.execute(EndEncounter(outcome="departed")).accepted
        _place(session, (1, 0), level_number=2)
        session.execute(MoveParty(direction=Direction.EAST))
        assert session.encounter is not None

"""Adventure documents whose relocations lead back where they started end their command.

A trap's chute moves the party, and the arrival runs the room traps of the cell it lands on. A resetting trap whose
chute lands in its own area, or two whose chutes land in each other's areas, once sprang without end and raised
`RecursionError`. A trap now rolls at most once in a command. The other ways a relocation could lead back (stairs onto
stairs, a passage onto a passage, a leave trap's chute into an area whose enter trap chutes back, and an authored
trigger or quest reward that places the party where it fires again) are built here too, and each command ends.

Each level is one row of cells joined by open sides:

```text
    x0    x1    x2    x3     x4
y0  ENT - [a] - [b] - corr | wall
```
"""

import json

from crawl_fixtures import build_party
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EnterDungeon, MoveParty, OpenDoor, PlaceParty, UseStairs
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    LevelSpec,
    PartyLocation,
    TransitionSpec,
    TrapEffect,
    TrapSpec,
    WanderingSpec,
    edge_key,
)
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import AreaEnteredPattern, TriggerSpec
from osrlib.persistence import load_game, save_game

EAST, WEST, SOUTH = Direction.EAST, Direction.WEST, Direction.SOUTH


def chute_to(x: int, level: int = 1) -> TrapEffect:
    return TrapEffect(
        transition=TransitionSpec(
            kind="chute", position=(0, 0), to_dungeon_id="d", to_level_number=level, to_position=(x, 0), to_facing=EAST
        )
    )


def trap(trigger: str, effect: TrapEffect, *, chance: int = 6, resets: bool = True) -> TrapSpec:
    return TrapSpec(kind="room", trigger=trigger, chance_in_six=chance, resets=resets, effect=effect)


def level(
    number: int = 1,
    *,
    a: TrapSpec | None = None,
    b: TrapSpec | None = None,
    entrance=(0, 0),
    transitions=(),
    door=False,
):
    edges = {edge_key((x, 0), EAST): Edge(kind=EdgeKind.OPEN) for x in range(3)}
    if door:
        edges[edge_key((1, 0), EAST)] = Edge(kind=EdgeKind.DOOR, door=DoorSpec())
    areas = (AreaSpec(id="a", name="A", cells=((1, 0),), trap=a), AreaSpec(id="b", name="B", cells=((2, 0),), trap=b))
    return LevelSpec(
        number=number,
        width=5,
        height=1,
        edges=edges,
        areas=areas,
        entrance=entrance,
        wandering=WanderingSpec(chance_in_six=0),
        transitions=transitions,
    )


def session_for(*levels: LevelSpec, triggers=(), quests=(), seed: int = 1) -> GameSession:
    adventure = Adventure(
        name="Loops",
        description="Ways that lead back.",
        town=TownSpec(name="Startingdale", travel_turns={"d": 1}),
        dungeons=(DungeonSpec(id="d", name="D", levels=levels),),
        triggers=triggers,
        quests=quests,
    )
    session = GameSession.new(build_party(), adventure, seed=seed)
    session.register_listener(Interpreter(session))
    return session


def codes(result) -> list[str]:
    return [event.code for event in result.events]


def spring_rolls(result) -> int:
    return sum(1 for event in result.events if getattr(event, "kind", None) == "trap_spring")


def position(session: GameSession) -> tuple:
    location = session.dungeon_state.location
    return location.level_number, location.position


def reloads(session: GameSession) -> None:
    load_game(json.loads(json.dumps(save_game(session))))


def test_a_resetting_trap_whose_chute_lands_in_its_own_area_springs_once():
    """The crash: the trap's area holds the entrance, so `EnterDungeon` lands on it and the chute lands on it again."""
    session = session_for(level(a=trap("enter", chute_to(1)), entrance=(1, 0)))
    entered = session.execute(EnterDungeon(dungeon_id="d"))
    assert entered.accepted
    assert codes(entered).count("exploration.trap.sprung") == 1
    assert position(session) == (1, (1, 0))
    walked = session.execute(MoveParty(direction=EAST))
    back = session.execute(MoveParty(direction=WEST))
    assert walked.accepted and back.accepted
    assert codes(back).count("exploration.trap.sprung") == 1
    reloads(session)


def test_two_resetting_traps_whose_chutes_land_in_each_others_areas_each_spring_once():
    session = session_for(level(a=trap("enter", chute_to(2)), b=trap("enter", chute_to(1))))
    assert session.execute(EnterDungeon(dungeon_id="d")).accepted
    walked = session.execute(MoveParty(direction=EAST))
    assert walked.accepted
    assert codes(walked).count("exploration.trap.sprung") == 2
    assert position(session) == (1, (1, 0))
    reloads(session)


def test_a_resetting_trap_with_a_lower_chance_rolls_once_in_a_command():
    """A trap that springs on a 1 in 6 is bounded too, not merely unlikely to run long."""
    for seed in range(1, 25):
        session = session_for(level(a=trap("enter", chute_to(1), chance=1)), seed=seed)
        assert session.execute(EnterDungeon(dungeon_id="d")).accepted
        walked = session.execute(MoveParty(direction=EAST))
        assert spring_rolls(walked) == 1


def test_a_leave_trap_whose_chute_lands_in_an_area_whose_enter_trap_chutes_back_ends():
    """A leave trap never rolls on arrival, so the second chute's landing in its area rolls nothing."""
    session = session_for(level(a=trap("leave", chute_to(2)), b=trap("enter", chute_to(1))))
    assert session.execute(EnterDungeon(dungeon_id="d")).accepted
    assert session.execute(MoveParty(direction=EAST)).accepted
    out = session.execute(MoveParty(direction=WEST))
    assert codes(out).count("exploration.trap.sprung") == 2
    assert position(session) == (1, (1, 0))
    reloads(session)


def test_stairs_that_land_on_stairs_back_move_the_party_once():
    """Landing on a staircase doesn't climb it: the party takes another `UseStairs` to go back."""
    down = TransitionSpec(
        kind="stairs_down", position=(0, 0), to_dungeon_id="d", to_level_number=2, to_position=(0, 0), to_facing=EAST
    )
    up = TransitionSpec(
        kind="stairs_up", position=(0, 0), to_dungeon_id="d", to_level_number=1, to_position=(0, 0), to_facing=EAST
    )
    session = session_for(level(transitions=(down,)), level(2, transitions=(up,)))
    assert session.execute(EnterDungeon(dungeon_id="d")).accepted
    climbed = session.execute(UseStairs())
    assert climbed.accepted and position(session) == (2, (0, 0))
    assert codes(climbed).count("exploration.location.entered") == 1


def test_a_passage_that_lands_beside_a_passage_back_crosses_once():
    """Landing beside a passage doesn't walk it: the party takes another step across its side."""
    there = TransitionSpec(
        kind="passage", position=(3, 0), side=EAST, to_dungeon_id="d", to_level_number=2, to_position=(3, 0),
        to_facing=WEST,
    )  # fmt: skip
    back = TransitionSpec(
        kind="passage", position=(3, 0), side=EAST, to_dungeon_id="d", to_level_number=1, to_position=(3, 0),
        to_facing=WEST,
    )  # fmt: skip
    session = session_for(level(transitions=(there,)), level(2, transitions=(back,)))
    assert session.execute(EnterDungeon(dungeon_id="d")).accepted
    location = PartyLocation(kind="dungeon", dungeon_id="d", level_number=1, position=(3, 0), facing=EAST)
    assert session.execute(PlaceParty(location=location)).accepted
    crossed = session.execute(MoveParty(direction=EAST))
    assert crossed.accepted and position(session) == (2, (3, 0))
    assert codes(crossed).count("exploration.location.entered") == 1


def _place(x: int) -> PlaceParty:
    return PlaceParty(
        location=PartyLocation(kind="dungeon", dungeon_id="d", level_number=1, position=(x, 0), facing=EAST)
    )


def _on_entering(area_id: str, x: int) -> TriggerSpec:
    return TriggerSpec(
        id=f"to-{x}",
        when=AreaEnteredPattern(dungeon_id="d", level_number=1, area_id=area_id),
        repeatable=True,
        consequences=(_place(x),),
    )


def test_a_repeatable_trigger_that_places_the_party_in_the_area_that_fires_it_ends():
    """Placing the party in the area it already stands in is no entry, so the trigger fires once."""
    session = session_for(level(), triggers=(_on_entering("a", 1),))
    assert session.execute(EnterDungeon(dungeon_id="d")).accepted
    walked = session.execute(MoveParty(direction=EAST))
    assert walked.accepted and codes(walked).count("session.trigger.fired") == 1
    assert position(session) == (1, (1, 0))
    reloads(session)


def test_two_repeatable_triggers_that_place_the_party_in_each_others_areas_end():
    """A placement runs no arrival checks, and the interpreter stops a chain of reactions at its depth limit."""
    session = session_for(level(), triggers=(_on_entering("a", 2), _on_entering("b", 1)))
    assert session.execute(EnterDungeon(dungeon_id="d")).accepted
    walked = session.execute(MoveParty(direction=EAST))
    assert walked.accepted
    assert 1 < codes(walked).count("session.trigger.fired") < 10
    reloads(session)


def test_a_quest_reward_that_places_the_party_in_the_area_that_completes_it_ends():
    """A quest completes once, so its reward runs once."""
    again = PlaceParty(
        location=PartyLocation(kind="dungeon", dungeon_id="d", level_number=1, position=(1, 0), facing=EAST)
    )
    objective = ObjectiveSpec(
        id="reach", when=TriggerClause(pattern=AreaEnteredPattern(dungeon_id="d", level_number=1, area_id="a"))
    )
    quest = QuestSpec(id="q", name="Q", objectives=(objective,), rewards=(again,))
    session = session_for(level(), quests=(quest,))
    assert session.execute(EnterDungeon(dungeon_id="d")).accepted
    walked = session.execute(MoveParty(direction=EAST))
    assert walked.accepted
    assert position(session) == (1, (1, 0))
    reloads(session)


def test_a_door_trap_whose_chute_lands_on_the_cell_the_party_left_stops_the_other_door_trap():
    """The far side's trap rolls first, and its chute takes the party away from the door even onto the same cell."""
    session = session_for(
        level(a=trap("open", chute_to(3), resets=False), b=trap("open", chute_to(1), resets=False), door=True)
    )
    assert session.execute(EnterDungeon(dungeon_id="d")).accepted
    assert session.execute(MoveParty(direction=EAST)).accepted
    opened = session.execute(OpenDoor(direction=EAST))
    assert opened.accepted
    assert spring_rolls(opened) == 1
    assert codes(opened).count("exploration.trap.sprung") == 1
    assert position(session) == (1, (1, 0))

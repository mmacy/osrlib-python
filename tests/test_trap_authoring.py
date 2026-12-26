"""Room traps an author can shape: a trap's own chance to spring and a trap that resets (#489).

The hall is one level, five cells wide and two deep, with the entrance at (0,0):

```text
    x0       x1        x2       x3        x4
y0  ENT ---- corr ---- [pit] -- corr -D- [vault]
             |D                 |S
y1           [cellar]           [crypt]
```

The pit at (2,0) springs on entry, and the vault at (4,0) springs when its door opens. The cellar lies behind a
normal door and the crypt behind a secret door, each with a trap that springs on entry. Each test sets the traps it
needs, and a trap a test doesn't set is absent.

A test that claims the player view shows nothing of a trap, or nothing of how far a trapped room reaches, compares
the whole player view with the view of a second world that differs only in the trap or in the room's cells. One
world alone can't catch a leak, because a leak is a difference the players could see between two worlds.
"""

import json

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_double_trap_adventure, build_party
from osrlib.core.events import Visibility
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    CloseDoor,
    EnterDungeon,
    GrantItem,
    LightSource,
    MoveParty,
    OpenDoor,
    PlaceParty,
    Search,
    SetTrapState,
)
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    FeatureSpec,
    LevelSpec,
    PartyLocation,
    TrapEffect,
    TrapSpec,
    WanderingSpec,
    edge_key,
)
from osrlib.crawl.events import DetectionRolledEvent
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game, save_game

PIT = "hall:1:pit"
VAULT = "hall:1:vault"
CELLAR = "hall:1:cellar"
CRYPT = "hall:1:crypt"


def _trap(trigger: str = "enter", **fields) -> TrapSpec:
    return TrapSpec(kind="room", trigger=trigger, effect=TrapEffect(damage_dice="1d2"), **fields)


def build_hall(*, pit=None, vault=None, cellar=None, crypt=None) -> Adventure:
    """Build the hall level with the traps given."""
    edges: dict[str, Edge] = {}
    for x in range(3):
        edges[edge_key((x, 0), Direction.EAST)] = Edge(kind=EdgeKind.OPEN)
    edges[edge_key((3, 0), Direction.EAST)] = Edge(kind=EdgeKind.DOOR, door=DoorSpec())
    edges[edge_key((1, 0), Direction.SOUTH)] = Edge(kind=EdgeKind.DOOR, door=DoorSpec())
    edges[edge_key((3, 0), Direction.SOUTH)] = Edge(kind=EdgeKind.DOOR, door=DoorSpec(kind="secret"))
    level = LevelSpec(
        number=1,
        width=5,
        height=2,
        edges=edges,
        areas=(
            AreaSpec(id="pit", name="Pit", cells=((2, 0),), trap=pit),
            AreaSpec(id="vault", name="Vault", cells=((4, 0),), trap=vault),
            AreaSpec(id="cellar", name="Cellar", cells=((1, 1),), trap=cellar),
            AreaSpec(id="crypt", name="Crypt", cells=((3, 1),), trap=crypt),
        ),
        entrance=(0, 0),
        wandering=WanderingSpec(chance_in_six=0),
    )
    return Adventure(
        name="The Trapped Hall",
        description="A hall of traps.",
        town=TownSpec(name="Startingdale", travel_turns={"hall": 1}),
        dungeons=(DungeonSpec(id="hall", name="Hall", levels=(level,)),),
    )


def hall_session(seed: int = 1, **traps) -> GameSession:
    """A session in the lit hall, standing on the entrance."""
    session = GameSession.new(build_party(), build_hall(**traps), seed=seed)
    for item_id in ("torch", "tinder_box"):
        assert session.execute(GrantItem(character_id="character-0001", item_id=item_id, quantity=20)).accepted
    assert session.execute(EnterDungeon(dungeon_id="hall")).accepted
    relight(session)
    return session


def place(session, position, facing=Direction.EAST) -> None:
    location = PartyLocation(kind="dungeon", dungeon_id="hall", level_number=1, position=position, facing=facing)
    assert session.execute(PlaceParty(location=location)).accepted


def spring_rolls(result) -> list[DetectionRolledEvent]:
    return [event for event in result.events if getattr(event, "kind", None) == "trap_spring"]


def sprang(result) -> bool:
    return any(event.code == "exploration.trap.sprung" for event in result.events)


def state(session):
    return session.view(Visibility.REFEREE).dungeon_state


def area_trap_state(session, area_id: str):
    for level in session.view(Visibility.PLAYER).explored:
        for area in level.areas:
            if area.id == area_id:
                return area.trap_state
    raise AssertionError(f"the player view lists no area {area_id!r}")


def edge_trap_state(session, key: str):
    for level in session.view(Visibility.PLAYER).explored:
        if key in level.edges:
            return level.edges[key].trap_state
    raise AssertionError(f"the player view lists no edge {key!r}")


def relight(session) -> None:
    """Light a fresh torch, so a run of searches doesn't outlast the light."""
    for _ in range(20):
        lit = session.execute(LightSource(character_id="character-0001", item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lit.events):
            return
    raise AssertionError("the torch never lit")


def search_all(session):
    relight(session)
    return [session.execute(Search(character_id=member.id, kind="room_traps")) for member in session.party.members]


# The chance in six.


@pytest.mark.parametrize("chance", [1, 2, 6])
def test_the_spring_roll_uses_the_traps_own_chance(chance):
    """The referee's spring roll states the trap's chance, and the trap springs on a roll equal to or under it."""
    for seed in range(12):
        session = hall_session(seed, pit=_trap(chance_in_six=chance))
        result = session.execute(MoveParty(direction=Direction.EAST))
        assert result.accepted
        step = session.execute(MoveParty(direction=Direction.EAST))
        (roll,) = spring_rolls(step)
        assert roll.chance == chance
        assert roll.roll is not None
        assert roll.passed == (roll.roll <= chance)
        assert sprang(step) == roll.passed


def test_the_spring_roll_stays_with_the_referee():
    """The spring roll, with its chance, is a referee event, and the player events don't state the chance."""
    session = hall_session(2, pit=_trap(chance_in_six=6))
    place(session, (1, 0))
    result = session.execute(MoveParty(direction=Direction.EAST))
    (roll,) = spring_rolls(result)
    assert roll.visibility == Visibility.REFEREE
    player_events = [event for event in result.events if event.visibility == Visibility.PLAYER]
    assert player_events
    assert not any(hasattr(event, "chance") for event in player_events)


@pytest.mark.parametrize("chance", [0, 7, -1])
def test_a_chance_out_of_range_is_refused_at_load(chance):
    with pytest.raises(ValidationError, match="chance_in_six"):
        _trap(chance_in_six=chance)
    document = build_hall().model_dump(mode="json")
    document["dungeons"][0]["levels"][0]["areas"][0]["trap"] = {
        "kind": "room",
        "trigger": "enter",
        "effect": {"damage_dice": "1d2"},
        "chance_in_six": chance,
    }
    with pytest.raises(ValidationError, match="chance_in_six"):
        Adventure.model_validate(document)


# A trap that resets.


def test_a_trap_that_resets_springs_again_on_the_next_trigger():
    """The pit catches the party each time it steps in, and the view shows the party saw it spring."""
    session = hall_session(1, pit=_trap(chance_in_six=6, resets=True))
    place(session, (1, 0))
    assert sprang(session.execute(MoveParty(direction=Direction.EAST)))
    assert PIT in state(session).reset_traps
    assert PIT not in state(session).sprung_traps
    assert area_trap_state(session, "pit") == "sprung"
    assert session.execute(MoveParty(direction=Direction.EAST)).accepted
    assert sprang(session.execute(MoveParty(direction=Direction.WEST)))
    assert state(session).reset_traps == [PIT]
    assert area_trap_state(session, "pit") == "sprung"


def test_a_trap_that_does_not_reset_springs_once():
    session = hall_session(1, pit=_trap(chance_in_six=6))
    place(session, (1, 0))
    assert sprang(session.execute(MoveParty(direction=Direction.EAST)))
    assert session.execute(MoveParty(direction=Direction.EAST)).accepted
    assert spring_rolls(session.execute(MoveParty(direction=Direction.WEST))) == []
    assert state(session).reset_traps == []
    assert area_trap_state(session, "pit") == "sprung"


def test_a_door_trap_that_resets_springs_on_every_opening():
    session = hall_session(1, vault=_trap("open", chance_in_six=6, resets=True))
    place(session, (3, 0))
    assert sprang(session.execute(OpenDoor(direction=Direction.EAST)))
    assert session.execute(CloseDoor(direction=Direction.EAST)).accepted
    assert sprang(session.execute(OpenDoor(direction=Direction.EAST)))
    assert edge_trap_state(session, "4,0:west") == "sprung"


def test_a_trap_that_resets_can_be_found_after_it_springs_and_then_never_rolls():
    """A search finds a resetting trap the party saw spring, and a found room trap never springs."""
    for seed in range(80):
        session = hall_session(seed, pit=_trap(chance_in_six=6, resets=True))
        place(session, (1, 0))
        assert sprang(session.execute(MoveParty(direction=Direction.EAST)))
        search_all(session)
        if PIT in state(session).found_traps:
            break
    else:
        raise AssertionError("no seed below 80 finds the pit")
    assert area_trap_state(session, "pit") == "found"
    assert session.execute(MoveParty(direction=Direction.EAST)).accepted
    assert spring_rolls(session.execute(MoveParty(direction=Direction.WEST))) == []


def test_a_treasure_trap_cannot_reset():
    with pytest.raises(ValidationError, match="only a room trap can reset"):
        TrapSpec(kind="treasure", trigger="open", resets=True, effect=TrapEffect(damage_dice="1d4"))
    needle = {"kind": "treasure", "trigger": "open", "effect": {"damage_dice": "1d4"}, "resets": True}
    document = build_hall().model_dump(mode="json")
    document["dungeons"][0]["levels"][0]["features"] = [
        FeatureSpec(id="chest", kind="treasure_cache", cell=(0, 0)).model_dump(mode="json") | {"trap": needle}
    ]
    with pytest.raises(ValidationError, match="only a room trap can reset"):
        Adventure.model_validate(document)


def test_a_referee_who_springs_a_resetting_trap_jams_it_and_arming_it_makes_the_party_forget():
    session = hall_session(1, pit=_trap(chance_in_six=6, resets=True))
    place(session, (1, 0))
    assert sprang(session.execute(MoveParty(direction=Direction.EAST)))
    assert session.execute(MoveParty(direction=Direction.WEST)).accepted

    jam = session.execute(SetTrapState(dungeon_id="hall", level_number=1, area_id="pit", state="sprung"))
    assert [(event.previous_state, event.state) for event in jam.events] == [("armed", "sprung")]
    assert spring_rolls(session.execute(MoveParty(direction=Direction.EAST))) == []
    assert area_trap_state(session, "pit") == "sprung"

    arm = session.execute(SetTrapState(dungeon_id="hall", level_number=1, area_id="pit", state="armed"))
    assert [(event.previous_state, event.state) for event in arm.events] == [("sprung", "armed")]
    assert state(session).reset_traps == []
    assert area_trap_state(session, "pit") is None


def test_arming_a_resetting_trap_the_party_saw_spring_makes_the_party_forget_it():
    """The trap reads as armed, but the party knows of it, so arming it is a change the players see."""
    session = hall_session(1, pit=_trap(chance_in_six=6, resets=True))
    place(session, (1, 0))
    assert sprang(session.execute(MoveParty(direction=Direction.EAST)))
    arm = session.execute(SetTrapState(dungeon_id="hall", level_number=1, area_id="pit", state="armed"))
    assert [(event.previous_state, event.state) for event in arm.events] == [("armed", "armed")]
    assert area_trap_state(session, "pit") is None
    assert all(search.accepted for search in search_all(session))


def test_disarming_a_resetting_trap_the_party_saw_spring_shows_it_removed():
    session = hall_session(1, pit=_trap(chance_in_six=6, resets=True))
    place(session, (1, 0))
    assert sprang(session.execute(MoveParty(direction=Direction.EAST)))
    assert session.execute(SetTrapState(dungeon_id="hall", level_number=1, area_id="pit", state="disarmed")).accepted
    assert area_trap_state(session, "pit") == "removed"
    assert state(session).unnoticed_traps == []


def test_a_save_from_before_reset_traps_loads_with_none():
    """A save from osrlib 2.16.0 has no `reset_traps`, and it loads with the list empty."""
    session = hall_session(1, pit=_trap(chance_in_six=6, resets=True))
    document = json.loads(json.dumps(save_game(session)))
    stack: list = [document["payload"]["adventure_state"]]
    removed = 0
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if "reset_traps" in node and "unnoticed_traps" in node:
                del node["reset_traps"]
                removed += 1
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    assert removed == 1
    loaded = load_game(document)
    assert loaded.dungeon_state.reset_traps == []
    place(loaded, (1, 0))
    assert sprang(loaded.execute(MoveParty(direction=Direction.EAST)))
    assert loaded.dungeon_state.reset_traps == [PIT]


# Searching the threshold (#544).


def _search_until_found(seed_range, ref, *, at, **traps):
    """A session whose party, standing at `at`, found the trap `ref` with its `room_traps` searches."""
    for seed in seed_range:
        session = hall_session(seed, **traps)
        place(session, at)
        results = search_all(session)
        if ref in state(session).found_traps:
            return session, results
    raise AssertionError(f"no seed finds {ref}")


def _finds(results):
    return [find for result in results for event in result.events for find in getattr(event, "finds", ())]


def test_a_search_finds_an_entry_trap_across_an_open_edge_before_the_party_steps_in():
    """The issue's corridor: the party beside the pit finds it, names its direction, and then walks in safely."""
    session, results = _search_until_found(range(80), PIT, at=(1, 0), pit=_trap(chance_in_six=6))
    (find,) = [find for find in _finds(results) if find.kind == "room_trap"]
    assert find.direction == "east"
    found = [event for result in results for event in result.events if event.code == "exploration.trap.found"]
    assert [event.direction for event in found] == ["east"]
    # The open side the party found the trap across shows it, before the party steps in.
    assert edge_trap_state(session, edge_key((1, 0), Direction.EAST)) == "found"
    assert spring_rolls(session.execute(MoveParty(direction=Direction.EAST))) == []
    assert area_trap_state(session, "pit") == "found"
    # From the pit's other side, the open side into the pit shows it too, because the party knows that cell.
    assert session.execute(MoveParty(direction=Direction.EAST)).accepted
    assert edge_trap_state(session, edge_key((3, 0), Direction.WEST)) == "found"


def test_a_search_finds_an_entry_trap_through_an_open_door_but_not_a_shut_one():
    shut = hall_session(1, cellar=_trap())
    place(shut, (1, 0))
    for seed in range(80):
        session = hall_session(seed, cellar=_trap())
        place(session, (1, 0))
        assert session.execute(OpenDoor(direction=Direction.SOUTH)).accepted
        results = search_all(session)
        if CELLAR in state(session).found_traps:
            break
    else:
        raise AssertionError("no seed finds the cellar through its open door")
    assert [find.direction for find in _finds(results) if find.kind == "room_trap"] == ["south"]
    for seed in range(80):
        session = hall_session(seed, cellar=_trap())
        place(session, (1, 0))
        search_all(session)
        assert CELLAR not in state(session).found_traps


def test_a_shut_door_hides_the_threshold_and_a_spent_attempt_stays_spent_when_it_opens():
    """A member who searched the cell while the door was shut doesn't get the attempt back when it opens."""
    session = hall_session(1, cellar=_trap())
    place(session, (1, 0))
    first = session.party.members[0].id
    assert session.execute(Search(character_id=first, kind="room_traps")).accepted
    assert session.execute(OpenDoor(direction=Direction.SOUTH)).accepted
    again = session.execute(Search(character_id=first, kind="room_traps"))
    assert [rejection.code for rejection in again.rejections] == ["exploration.search.already_tried"]
    other = session.party.members[1].id
    assert session.execute(Search(character_id=other, kind="room_traps")).accepted


def test_a_found_threshold_trap_shows_on_the_open_door_it_lies_beyond_and_not_on_a_shut_one():
    """The view shows a found threshold trap on the door while the door stands open, after a save and load too."""
    door = edge_key((1, 0), Direction.SOUTH)
    for seed in range(80):
        session = hall_session(seed, cellar=_trap(chance_in_six=6))
        place(session, (1, 0))
        assert session.execute(OpenDoor(direction=Direction.SOUTH)).accepted
        search_all(session)
        if CELLAR in state(session).found_traps:
            break
    else:
        raise AssertionError("no seed finds the cellar")
    assert edge_trap_state(session, door) == "found"
    session = load_game(json.loads(json.dumps(save_game(session))))
    assert edge_trap_state(session, door) == "found"
    assert session.execute(CloseDoor(direction=Direction.SOUTH)).accepted
    assert CELLAR in state(session).found_traps
    assert edge_trap_state(session, door) is None
    # With the door shut, the view is the view of the same hall with no cellar trap after the same commands.
    bare = hall_session(seed)
    place(bare, (1, 0))
    assert bare.execute(OpenDoor(direction=Direction.SOUTH)).accepted
    search_all(bare)
    assert bare.execute(CloseDoor(direction=Direction.SOUTH)).accepted
    assert session.view(Visibility.PLAYER) == bare.view(Visibility.PLAYER)
    assert session.execute(OpenDoor(direction=Direction.SOUTH)).accepted
    assert edge_trap_state(session, door) == "found"
    assert spring_rolls(session.execute(MoveParty(direction=Direction.SOUTH))) == []
    assert area_trap_state(session, "cellar") == "found"
    assert edge_trap_state(session, door) == "found"


def test_a_party_that_has_not_found_a_threshold_trap_sees_nothing_of_it():
    """With the trap unfound, the whole player view is the view of the same level with no trap."""
    trapped = hall_session(4, cellar=_trap(), pit=_trap())
    bare = hall_session(4)
    for session in (trapped, bare):
        place(session, (1, 0))
        assert session.execute(OpenDoor(direction=Direction.SOUTH)).accepted
    assert edge_trap_state(trapped, edge_key((1, 0), Direction.SOUTH)) is None
    assert edge_trap_state(trapped, edge_key((1, 0), Direction.EAST)) is None
    assert trapped.view(Visibility.PLAYER) == bare.view(Visibility.PLAYER)


def test_a_referee_ruling_on_a_found_threshold_trap_shows_on_its_edge():
    """The edge shows the trap's current state while the party knows of it, and nothing once it's armed again.

    Arming a trap the party knows of gives back searches, which the players see, so the last check reads the edge
    alone and isn't a claim that the view shows nothing.
    """
    session, _ = _search_until_found(range(80), PIT, at=(1, 0), pit=_trap())
    edge = edge_key((1, 0), Direction.EAST)
    assert session.execute(SetTrapState(dungeon_id="hall", level_number=1, area_id="pit", state="disarmed")).events
    assert edge_trap_state(session, edge) == "removed"
    assert session.execute(SetTrapState(dungeon_id="hall", level_number=1, area_id="pit", state="sprung")).events
    assert edge_trap_state(session, edge) == "sprung"
    assert session.execute(SetTrapState(dungeon_id="hall", level_number=1, area_id="pit", state="armed")).events
    assert edge_trap_state(session, edge) is None
    assert state(session).trap_doors == {}


def test_a_trap_the_referee_springs_unnoticed_shows_on_no_edge():
    session = hall_session(1, pit=_trap())
    bare = hall_session(1)
    place(session, (1, 0))
    place(bare, (1, 0))
    assert session.execute(SetTrapState(dungeon_id="hall", level_number=1, area_id="pit", state="sprung")).events
    assert edge_trap_state(session, edge_key((1, 0), Direction.EAST)) is None
    assert session.view(Visibility.PLAYER) == bare.view(Visibility.PLAYER)


def _room_level(*, area_cells, open_sides=(), doors=(), entrance=(0, 0), width=3, height=3, trap=None) -> Adventure:
    """A level with one trapped area over `area_cells`, open between the `open_sides` pairs.

    The trap is `trap`, or an enter-trigger trap with the default chance.
    """
    edges: dict[str, Edge] = {}
    for position, direction in open_sides:
        edges[edge_key(position, direction)] = Edge(kind=EdgeKind.OPEN)
    for position, direction, spec in doors:
        edges[edge_key(position, direction)] = Edge(kind=EdgeKind.DOOR, door=spec)
    level = LevelSpec(
        number=1,
        width=width,
        height=height,
        edges=edges,
        areas=(AreaSpec(id="room", name="Room", cells=area_cells, trap=trap or _trap()),),
        entrance=entrance,
        wandering=WanderingSpec(chance_in_six=0),
    )
    return Adventure(
        name="The Room",
        description="One trapped room.",
        town=TownSpec(name="Startingdale", travel_turns={"hall": 1}),
        dungeons=(DungeonSpec(id="hall", name="Hall", levels=(level,)),),
    )


def _room_start(adventure, seed: int, at) -> GameSession:
    session = GameSession.new(build_party(), adventure, seed=seed)
    for item_id in ("torch", "tinder_box"):
        assert session.execute(GrantItem(character_id="character-0001", item_id=item_id, quantity=20)).accepted
    assert session.execute(EnterDungeon(dungeon_id="hall")).accepted
    place(session, at)
    return session


def _room_session(adventure, at):
    """A session whose party, standing at `at`, has found the room's trap, and the searches that found it."""
    for seed in range(80):
        session = _room_start(adventure, seed, at)
        results = search_all(session)
        if "hall:1:room" in state(session).found_traps:
            return session, results
    raise AssertionError("no seed finds the room's trap")


def _room_pair(first, second, at):
    """Two sessions on the same seed, one in each world, whose parties found the room's trap from `at`."""
    for seed in range(80):
        sessions = [_room_start(adventure, seed, at) for adventure in (first, second)]
        for session in sessions:
            search_all(session)
        if all("hall:1:room" in state(session).found_traps for session in sessions):
            return sessions
    raise AssertionError("no seed finds the room's trap in both worlds")


_OPEN_GRID = [((x, y), Direction.EAST) for x in range(2) for y in range(2)] + [
    ((x, 0), Direction.SOUTH) for x in range(3)
]
"""Every side open in a three-by-two grid."""


def test_the_marks_of_a_threshold_trap_never_show_how_far_its_room_reaches():
    """A room of one cell and the same room with a second cell give the same view after a find and after a walk.

    The trap is found from (0,0) on (1,0). In the second world (1,1) is part of the room too. The party has only
    seen (1,1), so no side of it may say whether it belongs to the room.
    """
    one = _room_level(area_cells=((1, 0),), open_sides=_OPEN_GRID, width=3, height=2)
    two = _room_level(area_cells=((1, 0), (1, 1)), open_sides=_OPEN_GRID, width=3, height=2)
    first, second = _room_pair(one, two, (0, 0))
    assert edge_trap_state(first, edge_key((0, 0), Direction.EAST)) == "found"
    assert first.view(Visibility.PLAYER) == second.view(Visibility.PLAYER)
    for session in (first, second):
        assert spring_rolls(session.execute(MoveParty(direction=Direction.EAST))) == []
    assert first.view(Visibility.PLAYER) == second.view(Visibility.PLAYER)


def test_a_threshold_find_marks_only_the_edges_into_the_cell_it_was_found_on():
    """A three-cell room found from one threshold doesn't show the rest of the room's openings on the map."""
    open_sides = [((0, y), Direction.EAST) for y in range(3)]
    open_sides += [
        ((0, 0), Direction.SOUTH),
        ((0, 1), Direction.SOUTH),
        ((1, 0), Direction.SOUTH),
        ((1, 1), Direction.SOUTH),
    ]
    three = _room_level(area_cells=((1, 0), (1, 1), (1, 2)), open_sides=open_sides)
    one = _room_level(area_cells=((1, 0),), open_sides=open_sides)
    session, single = _room_pair(three, one, (0, 0))
    for each in (session, single):
        place(each, (0, 1))
        place(each, (0, 2))
    assert edge_trap_state(session, edge_key((0, 0), Direction.EAST)) == "found"
    assert edge_trap_state(session, edge_key((0, 1), Direction.EAST)) is None
    assert edge_trap_state(session, edge_key((0, 2), Direction.EAST)) is None
    # The side between two of the room's cells is inside the room.
    assert edge_trap_state(session, edge_key((1, 0), Direction.SOUTH)) is None
    # The view is the view of the world where the room is the found cell alone.
    assert session.view(Visibility.PLAYER) == single.view(Visibility.PLAYER)


def test_a_room_beside_the_searched_cell_on_two_sides_is_found_once_across_the_first_side():
    """The search walks the sides in `Direction` order (north, east, south, west), so the find names east."""
    open_sides = [
        ((0, 0), Direction.EAST),
        ((0, 0), Direction.SOUTH),
        ((1, 0), Direction.SOUTH),
        ((0, 1), Direction.EAST),
    ]
    adventure = _room_level(area_cells=((1, 0), (0, 1), (1, 1)), open_sides=open_sides)
    session, results = _room_session(adventure, (0, 0))
    assert [(find.kind, find.direction) for find in _finds(results)] == [("room_trap", "east")]
    found = [event for result in results for event in result.events if event.code == "exploration.trap.found"]
    assert [event.direction for event in found] == ["east"]
    assert edge_trap_state(session, edge_key((0, 0), Direction.EAST)) == "found"
    # The cell to the south is in the same room, but the party learned only of the cell to the east, so the view
    # is the view of a world where the south cell isn't part of the room.
    assert edge_trap_state(session, edge_key((0, 0), Direction.SOUTH)) is None
    without_south = _room_level(area_cells=((1, 0), (1, 1)), open_sides=open_sides)
    first, second = _room_pair(adventure, without_south, (0, 0))
    assert first.view(Visibility.PLAYER) == second.view(Visibility.PLAYER)


def test_a_door_that_starts_open_lets_a_search_see_the_threshold():
    adventure = _room_level(
        area_cells=((0, 1),),
        doors=[((0, 0), Direction.SOUTH, DoorSpec(starts_open=True))],
        width=1,
        height=2,
    )
    session, results = _room_session(adventure, (0, 0))
    assert [find.direction for find in _finds(results)] == ["south"]
    assert edge_trap_state(session, edge_key((0, 0), Direction.SOUTH)) == "found"


def test_an_undiscovered_secret_door_hides_the_trap_behind_it():
    for seed in range(40):
        session = hall_session(seed, crypt=_trap())
        place(session, (3, 0))
        results = search_all(session)
        assert CRYPT not in state(session).found_traps
        assert not [find for find in _finds(results) if find.kind == "room_trap"]


def test_a_search_that_finds_nothing_reads_the_same_beside_a_trap_and_beside_none():
    """A passing roll beside an untrapped cell and a failing roll beside the pit both report nothing."""

    def outcome(result):
        (completed,) = [event for event in result.events if event.code.startswith("exploration.search.")]
        return completed.code, completed.found, completed.finds

    empty = []
    trapped = []
    for seed in range(60):
        for traps, bucket in (({}, empty), ({"pit": _trap()}, trapped)):
            session = hall_session(seed, **traps)
            place(session, (1, 0))
            result = session.execute(Search(character_id=session.party.members[0].id, kind="room_traps"))
            (roll,) = [event for event in result.events if isinstance(event, DetectionRolledEvent)]
            if traps and roll.passed:
                continue
            bucket.append(outcome(result))
    assert empty and trapped
    assert set(empty) == set(trapped) == {("exploration.search.nothing", (), ())}


def test_arming_a_threshold_trap_gives_back_the_searches_of_the_cell_it_was_found_from():
    """The refund covers the cells the party knows lie at the trap, so the cell beside the pit gets its searches."""
    session, _ = _search_until_found(range(80), PIT, at=(1, 0), pit=_trap())
    arm = session.execute(SetTrapState(dungeon_id="hall", level_number=1, area_id="pit", state="armed"))
    assert arm.accepted and arm.events
    assert all(result.accepted for result in search_all(session))


def test_the_arming_refund_gives_back_the_threshold_searched_through_a_door_that_has_since_shut():
    """The refund reads where the party met the trap, not whether the door is open when the trap is armed."""
    for seed in range(80):
        session = hall_session(seed, cellar=_trap())
        place(session, (1, 0))
        assert session.execute(OpenDoor(direction=Direction.SOUTH)).accepted
        search_all(session)
        if CELLAR in state(session).found_traps:
            break
    else:
        raise AssertionError("no seed finds the cellar")
    assert session.execute(CloseDoor(direction=Direction.SOUTH)).accepted
    assert session.execute(SetTrapState(dungeon_id="hall", level_number=1, area_id="cellar", state="armed")).events
    assert session.execute(OpenDoor(direction=Direction.SOUTH)).accepted
    assert all(result.accepted for result in search_all(session))


def _arm(session):
    arm = session.execute(SetTrapState(dungeon_id="hall", level_number=1, area_id="room", state="armed"))
    assert arm.accepted and arm.events
    return arm


def test_the_arming_refund_never_shows_how_far_an_entry_trap_room_reaches():
    """A searched cell beside the room's unwalked second cell gets the same refund in both worlds.

    The party searches from (2,1), beside (1,1), and finds nothing. It then walks into (1,0) and the trap springs.
    The referee arms the trap, and the party stands on (2,1) again. In the second world (1,1) is part of the room.
    """
    pit = _trap(chance_in_six=6)
    one = _room_level(area_cells=((1, 0),), open_sides=_OPEN_GRID, width=3, height=2, trap=pit)
    two = _room_level(area_cells=((1, 0), (1, 1)), open_sides=_OPEN_GRID, width=3, height=2, trap=pit)
    for seed in range(80):
        sessions = [_room_start(adventure, seed, (2, 1)) for adventure in (one, two)]
        for session in sessions:
            search_all(session)
        if not any("hall:1:room" in state(session).found_traps for session in sessions):
            break
    else:
        raise AssertionError("no seed finds nothing from (2,1) in both worlds")
    for session in sessions:
        place(session, (0, 0))
        assert sprang(session.execute(MoveParty(direction=Direction.EAST)))
        place(session, (0, 0))
    events = [
        [event.model_dump(mode="json") for event in _arm(session).events if event.visibility == Visibility.PLAYER]
        for session in sessions
    ]
    assert events[0] == events[1]
    for session in sessions:
        place(session, (2, 1))
        relight(session)
    first, second = sessions
    assert first.view(Visibility.PLAYER) == second.view(Visibility.PLAYER)


def test_the_arming_refund_never_shows_how_far_a_door_trap_room_reaches():
    """The #579 level: a door trap room of one cell against the same room with a second cell behind another door.

    Doors join (0,0) to (1,0) and (1,1) to (2,1), and open sides join (1,0) to (1,1) and (2,0) to (2,1). The party
    searches from (2,1) and finds nothing, finds the trap from inside (1,0), the referee arms it, and the party
    stands on (2,1) again.
    """
    open_sides = [((1, 0), Direction.SOUTH), ((2, 0), Direction.SOUTH)]
    doors = [((0, 0), Direction.EAST, DoorSpec()), ((1, 1), Direction.EAST, DoorSpec())]
    blade = _trap("open")
    worlds = [
        _room_level(area_cells=cells, open_sides=open_sides, doors=doors, width=3, height=2, trap=blade)
        for cells in (((1, 0),), ((1, 0), (1, 1)))
    ]
    for seed in range(200):
        sessions = [_room_start(adventure, seed, (2, 1)) for adventure in worlds]
        for session in sessions:
            search_all(session)
        if any("hall:1:room" in state(session).found_traps for session in sessions):
            continue
        for session in sessions:
            place(session, (1, 0))
            search_all(session)
        if all("hall:1:room" in state(session).found_traps for session in sessions):
            break
    else:
        raise AssertionError("no seed finds nothing from (2,1) and then the trap from (1,0) in both worlds")
    for session in sessions:
        _arm(session)
        place(session, (2, 1))
        relight(session)
    first, second = sessions
    assert first.view(Visibility.PLAYER) == second.view(Visibility.PLAYER)


# Two known traps on one edge.


def test_an_edge_with_two_known_traps_shows_the_one_that_can_still_hurt():
    """A disarmed door trap doesn't hide the resetting trap the party saw spring behind the same door.

    The guard room at (1,0) has a trap on its door to the east. Beyond the door, the room at (2,0) has a trap that
    springs on entry and resets. The party finds the door trap, walks through the door, and sees the room's trap
    spring. Then the referee disarms the door trap.
    """
    adventure = _room_level(
        area_cells=((2, 0),),
        open_sides=[((0, 0), Direction.EAST)],
        doors=[((1, 0), Direction.EAST, DoorSpec())],
        width=3,
        height=1,
        trap=_trap(chance_in_six=6, resets=True),
    )
    level = adventure.dungeons[0].levels[0]
    blade = AreaSpec(id="guard", name="Guard room", cells=((1, 0),), trap=_trap("open", chance_in_six=1))
    level = level.model_copy(update={"areas": (*level.areas, blade)})
    adventure = adventure.model_copy(
        update={"dungeons": (adventure.dungeons[0].model_copy(update={"levels": (level,)}),)}
    )
    door = edge_key((1, 0), Direction.EAST)
    for seed in range(80):
        session = _room_start(adventure, seed, (1, 0))
        search_all(session)
        if "hall:1:guard" in state(session).found_traps:
            break
    else:
        raise AssertionError("no seed finds the guard room's door trap")
    assert session.execute(OpenDoor(direction=Direction.EAST)).accepted
    assert sprang(session.execute(MoveParty(direction=Direction.EAST)))
    assert session.execute(MoveParty(direction=Direction.WEST)).accepted
    assert edge_trap_state(session, door) == "sprung"
    assert session.execute(SetTrapState(dungeon_id="hall", level_number=1, area_id="guard", state="disarmed")).events
    # The door's own trap is removed, but the trap beyond it resets and still rolls, so the door shows it.
    assert edge_trap_state(session, door) == "sprung"
    assert sprang(session.execute(MoveParty(direction=Direction.EAST)))


def test_a_door_between_a_found_trap_and_a_removed_one_shows_the_found_one():
    """2.16.0 showed `"removed"` here. A found trap outranks a removed one."""
    trap = _trap("open", chance_in_six=1)
    for seed in range(80):
        session = GameSession.new(build_party(), build_double_trap_adventure(trap, trap), seed=seed)
        for item_id in ("torch", "tinder_box"):
            assert session.execute(GrantItem(character_id="character-0001", item_id=item_id, quantity=20)).accepted
        assert session.execute(EnterDungeon(dungeon_id="double")).accepted
        search_all(session)
        if {"double:1:inner", "double:1:outer"} <= set(state(session).found_traps):
            break
    else:
        raise AssertionError("no seed finds both blades")
    door = edge_key((0, 0), Direction.EAST)
    assert edge_trap_state(session, door) == "found"
    disarm = SetTrapState(dungeon_id="double", level_number=1, area_id="inner", state="disarmed")
    assert session.execute(disarm).events
    assert edge_trap_state(session, door) == "found"

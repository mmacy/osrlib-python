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
"""

import json

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_party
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
        town=TownSpec(name="Threshold", travel_turns={"hall": 1}),
        dungeons=(DungeonSpec(id="hall", name="Hall", levels=(level,)),),
    )


def hall_session(seed: int = 1, **traps) -> GameSession:
    """A session in the lit hall, standing on the entrance."""
    session = GameSession.new(build_party(), build_hall(**traps), seed=seed)
    for item_id in ("torch", "tinder_box"):
        assert session.execute(GrantItem(character_id="character-0001", item_id=item_id, quantity=6)).accepted
    assert session.execute(EnterDungeon(dungeon_id="hall")).accepted
    for _ in range(20):
        lit = session.execute(LightSource(character_id="character-0001", item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lit.events):
            return session
    raise AssertionError("the torch never lit")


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


def search_all(session):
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
    stack: list = [document]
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

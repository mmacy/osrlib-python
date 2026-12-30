"""A key that opens a door's lock (issue #490).

`DoorSpec.key_item_id` names the item that opens the lock. While any member carries it, the dead included, `OpenDoor`
and `ForceDoor` pass the lock check, and the accepted command unlocks the door with an `exploration.door.unlocked` event
that names the member who turns the key, before the door's own event. The SRD has no keys, so this is an authoring
fact. The tests play in the vault of `attempt_fixtures`, whose hall has a north door with no lock and an east door with
a lock.
"""

import json

import pytest
from pydantic import ValidationError

from attempt_fixtures import EAST_DOOR, vault_adventure, vault_session
from crawl_fixtures import GATE_KEY, build_party
from osrlib.core.effects import Condition, grant_condition
from osrlib.core.events import Visibility
from osrlib.crawl.commands import ForceDoor, GrantItem, OpenDoor, PickLock, RemoveMember
from osrlib.crawl.dungeon import Direction, DoorSpec
from osrlib.crawl.events import DetectionRolledEvent, DoorEvent, player_copy
from osrlib.crawl.gates import GateSpec, HasItemCondition
from osrlib.crawl.session import GameSession
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game

FIGHTER, THIEF = "character-0001", "character-0002"
KEY = GATE_KEY.id


def keyed_adventure(door: DoorSpec | None = None):
    adventure = vault_adventure(east_door=door or DoorSpec(locked=True, key_item_id=KEY))
    return adventure.model_copy(update={"items": (GATE_KEY,)})


def session_with(door: DoorSpec | None = None, *, key_to: str | None = THIEF, seed: int = 5) -> GameSession:
    session = vault_session(seed=seed, adventure=keyed_adventure(door))
    if key_to is not None:
        assert session.execute(GrantItem(character_id=key_to, item_id=KEY)).accepted
    return session


def streams(session: GameSession) -> dict:
    return {key: state.model_dump(mode="json") for key, state in session.streams.export_states().items()}


def east(session: GameSession):
    return session.dungeon_state.door(f"vault:1:{EAST_DOOR}")


def test_a_key_needs_a_locked_door():
    with pytest.raises(ValidationError, match="isn't locked"):
        DoorSpec(key_item_id=KEY)
    with pytest.raises(ValidationError):
        DoorSpec(locked=True, key_item_id="")


def test_validation_refuses_a_key_that_names_no_item():
    adventure = vault_adventure(east_door=DoorSpec(locked=True, key_item_id="no_such_key"))
    with pytest.raises(ContentValidationError, match="door 2,1:west key references unknown item 'no_such_key'"):
        GameSession.new(build_party(), adventure, seed=1)


def test_open_door_with_the_key_unlocks_and_opens_at_no_cost():
    session = session_with(key_to=THIEF)
    clock, draws = session.clock.model_copy(), streams(session)

    result = session.execute(OpenDoor(direction=Direction.EAST))

    assert result.accepted, result.rejections
    unlocked, opened = result.events[0], result.events[1]
    assert isinstance(unlocked, DoorEvent) and isinstance(opened, DoorEvent)
    assert (unlocked.code, unlocked.character_id, unlocked.visibility) == (
        "exploration.door.unlocked",
        THIEF,
        Visibility.PLAYER,
    )
    assert player_copy(unlocked) == unlocked
    assert opened.code == "exploration.door.opened"
    assert east(session).unlocked and east(session).open
    assert session.clock == clock, "unlocking takes no extra time"
    assert streams(session) == draws
    assert session.member(THIEF).inventory.carried_item(KEY) is not None, "the key isn't consumed"
    # The lock stays open after the door shuts.
    assert session.execute(PickLock(character_id=THIEF, direction=Direction.EAST)).rejections[0].code == (
        "exploration.lock.not_locked"
    )


def test_the_holder_is_the_first_living_member_carrying_the_key():
    session = session_with(key_to=FIGHTER)
    assert session.execute(GrantItem(character_id=THIEF, item_id=KEY)).accepted
    result = session.execute(OpenDoor(direction=Direction.EAST))
    assert result.events[0].character_id == FIGHTER


def test_without_the_key_the_lock_holds():
    session = session_with(key_to=None)
    assert session.execute(OpenDoor(direction=Direction.EAST)).events[0].code == "exploration.door.locked"
    assert session.view(Visibility.PLAYER).explored[0].edges[EAST_DOOR].door_locked
    before = save_game(session)
    refused = session.execute(OpenDoor(direction=Direction.EAST))
    assert [rejection.code for rejection in refused.rejections] == ["exploration.door.locked"]
    assert save_game(session) == before


def test_a_key_on_a_corpse_still_opens_the_door_and_a_living_member_turns_it():
    """The key counts in a dead member's pack, as a gate's item does, so a door with both opens once the holder dies."""
    gate = GateSpec(condition=HasItemCondition(item_id=KEY))
    session = session_with(DoorSpec(locked=True, key_item_id=KEY, requires=gate), key_to=FIGHTER)
    grant_condition(session.member(FIGHTER), Condition.DEAD, None)
    result = session.execute(OpenDoor(direction=Direction.EAST))
    assert result.accepted, result.rejections
    unlocked = result.events[0]
    assert unlocked.code == "exploration.door.unlocked"
    assert unlocked.character_id == THIEF, "the first living member turns the key"


def test_force_door_with_the_key_unlocks_before_the_attempt_whether_or_not_it_gives():
    outcomes = set()
    for seed in range(1, 60):
        session = session_with(DoorSpec(locked=True, stuck=True, key_item_id=KEY), seed=seed)
        result = session.execute(ForceDoor(direction=Direction.EAST, character_id=FIGHTER))
        assert result.accepted, result.rejections
        codes = [event.code for event in result.events]
        assert codes[0] == "exploration.door.unlocked"
        assert result.events[0].character_id == THIEF
        assert codes[1] in ("exploration.door.forced", "exploration.door.stuck")
        assert east(session).unlocked
        outcomes.add(codes[1])
        if len(outcomes) == 2:
            break
    assert outcomes == {"exploration.door.forced", "exploration.door.stuck"}


def test_trying_a_known_stuck_door_with_its_key_changes_nothing():
    session = session_with(DoorSpec(locked=True, stuck=True, key_item_id=KEY))
    assert session.execute(OpenDoor(direction=Direction.EAST)).events[0].code == "exploration.door.stuck"
    before = save_game(session)
    refused = session.execute(OpenDoor(direction=Direction.EAST))
    assert [rejection.code for rejection in refused.rejections] == ["exploration.door.stuck"]
    assert save_game(session) == before


def test_the_gate_still_applies_after_the_key_turns():
    seal = GateSpec(condition=HasItemCondition(item_id="iron_spikes"))
    session = session_with(DoorSpec(locked=True, key_item_id=KEY, requires=seal))
    before = save_game(session)
    refused = session.execute(OpenDoor(direction=Direction.EAST))
    assert [rejection.code for rejection in refused.rejections] == ["exploration.door.gate_refused"]
    assert save_game(session) == before


def test_a_picked_lock_opens_without_the_key():
    for seed in range(1, 200):
        session = session_with(key_to=None, seed=seed)
        result = session.execute(PickLock(character_id=THIEF, direction=Direction.EAST))
        if any(event.code == "exploration.door.unlocked" for event in result.events):
            opened = session.execute(OpenDoor(direction=Direction.EAST))
            assert [event.code for event in opened.events] == ["exploration.door.opened"]
            return
    raise AssertionError("no seed picked the lock")


def test_a_has_item_gate_on_a_locked_door_is_not_a_key():
    gate = GateSpec(condition=HasItemCondition(item_id=KEY))
    session = session_with(DoorSpec(locked=True, requires=gate))
    assert session.execute(OpenDoor(direction=Direction.EAST)).events[0].code == "exploration.door.locked"


def test_the_view_never_shows_the_key_before_the_party_tries_the_door():
    """Carrying the key changes nothing in the view of the door, and a keyed door reads as a door with no lock."""
    keyed = session_with()
    plain = session_with(DoorSpec(locked=True))
    unlocked_door = session_with(DoorSpec())

    def door_view(session):
        (level,) = session.view(Visibility.PLAYER).explored
        return level.edges[EAST_DOOR]

    assert door_view(keyed) == door_view(plain) == door_view(unlocked_door)
    assert session_with().view(Visibility.PLAYER) == unlocked_door.view(Visibility.PLAYER)
    # A pick at the keyed door rolls, as at any locked door.
    result = keyed.execute(PickLock(character_id=THIEF, direction=Direction.EAST))
    assert isinstance(result.events[0], DetectionRolledEvent)


def test_a_member_cant_leave_with_the_key():
    session = session_with(key_to=THIEF)
    refused = session.execute(RemoveMember(character_id=THIEF))
    assert [(rejection.code, rejection.params.get("item")) for rejection in refused.rejections] == [
        ("party.remove.carries_quest_item", KEY)
    ]


def test_the_key_survives_a_save():
    session = session_with()
    loaded = load_game(json.loads(json.dumps(save_game(session))))
    result = loaded.execute(OpenDoor(direction=Direction.EAST))
    assert [event.code for event in result.events][:2] == ["exploration.door.unlocked", "exploration.door.opened"]

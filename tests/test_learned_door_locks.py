"""What the party has learned about a door's lock is game state (issue #473).

A thief's `PickLock` at a door with no lock, which the party hadn't learned was unlocked, is accepted: it rolls nothing,
spends no time, records `DoorState.known_not_locked`, and reports `exploration.door.not_locked`. From then on the view's
`pick_lock_rejections` gives `exploration.lock.not_locked` at that door, and a `PickLock` there is refused with it, for
every thief. Opening or forcing the door teaches the party the same thing. The record survives a save and a replay.
Until the party learns it, the player view is the same for a door with a lock and a door without one, and the command
gives the answer the view gives.

The tests play in the vault of `attempt_fixtures`, whose hall has a north door with no lock and an east door with one.
"""

import json

from attempt_fixtures import EAST_DOOR, HALL, NORTH_DOOR, vault_adventure, vault_session
from crawl_fixtures import build_party
from osrlib.core.character import party_to_document
from osrlib.core.events import Visibility
from osrlib.core.validation import Rejection
from osrlib.crawl.commands import (
    CloseDoor,
    ForceDoor,
    GrantItem,
    OpenDoor,
    PickLock,
    SetDoorState,
)
from osrlib.crawl.dungeon import Direction, DoorSpec, edge_ref
from osrlib.crawl.events import DoorEvent, player_copy
from osrlib.crawl.session import GameSession
from osrlib.crawl.views import ExploredLevelView, PlayerView
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game

FIGHTER, THIEF = "character-0001", "character-0002"
NOT_LOCKED = (Rejection(code="exploration.lock.not_locked"),)
NORTH_REF = edge_ref("vault", 1, HALL, Direction.NORTH)
EAST_REF = edge_ref("vault", 1, HALL, Direction.EAST)


def view(session: GameSession) -> PlayerView:
    view = session.view(Visibility.PLAYER)
    assert isinstance(view, PlayerView)
    return view


def level(session: GameSession) -> ExploredLevelView:
    (explored,) = view(session).explored
    return explored


def picks(session: GameSession, key: str = NORTH_DOOR) -> dict[str, tuple[Rejection, ...]]:
    return level(session).edges[key].pick_lock_rejections


def streams(session: GameSession) -> dict:
    return {key: state.model_dump(mode="json") for key, state in session.streams.export_states().items()}


def learned(session: GameSession) -> list:
    """Pick the north door's lock with the thief, check the pick was the free finding, and return its events."""
    clock = session.clock.model_copy()
    draws = streams(session)
    result = session.execute(PickLock(character_id=THIEF, direction=Direction.NORTH))
    assert result.accepted, result.rejections
    assert [event.code for event in result.events] == ["exploration.door.not_locked"]
    assert session.clock == clock, "finding no lock takes no time"
    assert streams(session) == draws, "finding no lock rolls nothing"
    return list(result.events)


def test_a_pick_at_a_door_with_no_lock_tells_the_party_and_costs_nothing():
    session = vault_session()
    assert picks(session)[THIEF] == ()

    (event,) = learned(session)

    assert isinstance(event, DoorEvent)
    assert (event.visibility, event.character_id, event.direction, (event.x, event.y)) == (
        Visibility.PLAYER,
        THIEF,
        "north",
        HALL,
    )
    assert player_copy(event) == event
    assert format_message(event) == f"{THIEF} finds that the door north of (1, 1) isn't locked."
    assert session.dungeon_state.doors[NORTH_REF].known_not_locked
    assert not session.dungeon_state.doors[NORTH_REF].open, "the door stays closed"


def test_once_learned_the_map_and_the_command_refuse_every_thief():
    party = build_party((("Wren", "thief"), ("Sam", "thief"), ("Hild", "fighter")))
    session = vault_session(party=party)
    assert session.execute(GrantItem(character_id=FIGHTER, item_id="thieves_tools")).accepted
    assert picks(session)[FIGHTER] == picks(session)[THIEF] == ()

    learned(session)

    for thief in (FIGHTER, THIEF):
        assert picks(session)[thief] == NOT_LOCKED, thief
        assert session.execute(PickLock(character_id=thief, direction=Direction.NORTH)).rejections == NOT_LOCKED
    hild = "character-0003"
    not_a_thief = (Rejection(code="exploration.lock.not_a_thief", params={"character": hild}),)
    assert picks(session)[hild] == not_a_thief, "the member steps still come first"


def test_the_record_survives_a_save_and_a_replay():
    session = vault_session()
    learned(session)

    loaded = load_game(json.loads(json.dumps(save_game(session))))
    replayed = replay_game(
        session.master_seed,
        party_to_document(build_party().members),
        session.adventure,
        session.ruleset,
        list(session.command_log),
    )

    for again in (loaded, replayed):
        assert again.dungeon_state.doors[NORTH_REF].known_not_locked
        assert view(again) == view(session)
        assert again.execute(PickLock(character_id=THIEF, direction=Direction.NORTH)).rejections == NOT_LOCKED


def test_a_save_from_before_the_record_loads_with_nothing_learned():
    """A 2.15.0 save has no `known_not_locked` on its doors, and it loads with the field false."""
    session = vault_session()
    # A referee write stores an entry for the north door, as a 2.15.0 save could have.
    wedge = SetDoorState(dungeon_id="vault", level_number=1, x=1, y=1, direction=Direction.NORTH, wedged=False)
    assert session.execute(wedge).accepted
    document = json.loads(json.dumps(save_game(session)))
    del _find_door(document, NORTH_REF)["known_not_locked"]

    loaded = load_game(document)

    assert not loaded.dungeon_state.doors[NORTH_REF].known_not_locked
    assert picks(loaded)[THIEF] == ()


def test_an_older_save_of_a_door_the_party_opened_and_shut_matches_its_replay():
    """A save from osrlib 2.16.0 or earlier has `opened_by_party` and no record on a door the party opened."""
    session = vault_session()
    assert session.execute(OpenDoor(direction=Direction.NORTH)).accepted
    assert session.execute(CloseDoor(direction=Direction.NORTH)).accepted
    document = json.loads(json.dumps(save_game(session)))
    door = _find_door(document, NORTH_REF)
    del door["known_not_locked"]
    assert door["opened_by_party"] and not door["open"]

    loaded = load_game(document)
    replayed = replay_game(
        session.master_seed,
        party_to_document(build_party().members),
        session.adventure,
        session.ruleset,
        list(session.command_log),
    )

    assert not loaded.dungeon_state.doors[NORTH_REF].known_not_locked
    assert view(loaded) == view(replayed)
    assert picks(loaded)[THIEF] == NOT_LOCKED


def _find_door(document: dict, ref: str) -> dict:
    """The saved state of the door at `ref`, wherever the save document keeps the dungeon state."""
    stack: list = [document]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            doors = node.get("doors")
            if isinstance(doors, dict) and ref in doors:
                return doors[ref]
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    raise AssertionError(f"no saved door {ref}")


def test_opening_the_door_teaches_the_same_thing():
    session = vault_session()
    assert session.execute(OpenDoor(direction=Direction.NORTH)).accepted
    assert session.execute(CloseDoor(direction=Direction.NORTH)).accepted

    assert picks(session)[THIEF] == NOT_LOCKED
    assert session.execute(PickLock(character_id=THIEF, direction=Direction.NORTH)).rejections == NOT_LOCKED


def test_forcing_a_stuck_door_teaches_it_even_when_the_door_holds():
    """A lock stops a shove before the roll, so a failed roll still shows the door has no lock."""
    adventure = vault_adventure(east_door=DoorSpec(stuck=True))
    for seed in range(1, 60):
        session = vault_session(seed=seed, adventure=adventure)
        result = session.execute(ForceDoor(character_id=FIGHTER, direction=Direction.EAST))
        assert result.accepted
        if result.events[0].code == "exploration.door.stuck":
            break
    else:
        raise AssertionError("no seed failed to force the door")

    assert not level(session).edges[EAST_DOOR].door_open
    assert level(session).edges[EAST_DOOR].door_stuck
    assert not level(session).edges[EAST_DOOR].door_locked
    assert picks(session, EAST_DOOR)[THIEF] == NOT_LOCKED


def test_a_referee_lock_on_a_door_with_no_lock_leaves_the_record():
    """`SetDoorState` can't lock a door that has no lock, so the party still knows it isn't locked."""
    session = vault_session()
    learned(session)

    assert session.execute(
        SetDoorState(dungeon_id="vault", level_number=1, x=1, y=1, direction=Direction.NORTH, unlocked=False)
    ).accepted

    assert picks(session)[THIEF] == NOT_LOCKED
    assert session.execute(OpenDoor(direction=Direction.NORTH)).accepted


def test_a_referee_lock_on_a_picked_door_offers_the_pick_again():
    session = vault_session(seed=3)
    assert session.execute(OpenDoor(direction=Direction.EAST)).events[0].code == "exploration.door.locked"
    result = session.execute(PickLock(character_id=THIEF, direction=Direction.EAST))
    assert any(event.code == "exploration.door.unlocked" for event in result.events)
    assert not level(session).edges[EAST_DOOR].door_locked
    assert picks(session, EAST_DOOR)[THIEF] == NOT_LOCKED

    assert session.execute(
        SetDoorState(dungeon_id="vault", level_number=1, x=1, y=1, direction=Direction.EAST, unlocked=False)
    ).accepted

    assert not session.dungeon_state.doors[EAST_REF].known_not_locked
    assert picks(session, EAST_DOOR)[THIEF] == ()
    assert session.execute(OpenDoor(direction=Direction.EAST)).events[0].code == "exploration.door.locked"


def _twins(*, light: bool) -> tuple[GameSession, GameSession]:
    """Two sessions on the same seed whose east doors differ only in whether they're locked."""
    locked = vault_session(light=light)
    plain = vault_session(light=light, adventure=vault_adventure(east_door=DoorSpec()))
    return locked, plain


def test_the_player_view_is_the_same_for_a_door_with_a_lock_and_one_without_until_the_party_acts():
    for light in (True, False):
        locked, plain = _twins(light=light)
        assert view(locked) == view(plain), light
        if not light:
            # In the dark the pick is refused at both doors with the same code, which tells nothing about the lock.
            dark = (Rejection(code="exploration.action.requires_light", params={"character": THIEF}),)
            for session in (locked, plain):
                result = session.execute(PickLock(character_id=THIEF, direction=Direction.EAST))
                assert result.rejections == dark
            assert view(locked) == view(plain)

    locked, plain = _twins(light=True)
    locked_result = locked.execute(PickLock(character_id=THIEF, direction=Direction.EAST))
    plain_result = plain.execute(PickLock(character_id=THIEF, direction=Direction.EAST))
    assert locked_result.events[0].code == "exploration.detection.rolled"
    assert [event.code for event in plain_result.events] == ["exploration.door.not_locked"]
    assert picks(plain, EAST_DOOR)[THIEF] == NOT_LOCKED


def _assert_view_matches_commands(session: GameSession) -> None:
    current = level(session).edges
    for key, direction in ((NORTH_DOOR, Direction.NORTH), (EAST_DOOR, Direction.EAST)):
        for member, expected in current[key].pick_lock_rejections.items():
            trial = load_game(json.loads(json.dumps(save_game(session))))
            assert trial.execute(PickLock(character_id=member, direction=direction)).rejections == expected, key


def test_the_view_and_the_command_agree_at_every_door_before_and_after_the_party_learns():
    for light in (True, False):
        session = vault_session(light=light)
        _assert_view_matches_commands(session)
        if light:
            learned(session)
            _assert_view_matches_commands(session)


def test_a_pick_in_the_dark_learns_nothing():
    """Without light the pick is refused, as it is at a locked door, and the door's state isn't stored."""
    session = vault_session(light=False)
    result = session.execute(PickLock(character_id=THIEF, direction=Direction.NORTH))
    assert result.rejections == (Rejection(code="exploration.action.requires_light", params={"character": THIEF}),)
    assert NORTH_REF not in session.dungeon_state.doors

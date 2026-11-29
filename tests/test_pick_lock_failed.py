"""A failed lock pick tells the players that the lock held (issue #499).

The SRD's thief has the referee hide only some rolls: "The referee should roll for hear noise, hide in shadows and move
silently on the player's behalf, as the thief does not immediately know if the attempt was successful." Open locks isn't
among them, so a failed `PickLock` emits a player `DoorEvent` at `exploration.door.pick_failed` after the referee's
roll event.
"""

from attempt_fixtures import vault_session
from osrlib.core.events import Visibility
from osrlib.crawl.commands import PickLock
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.events import DetectionRolledEvent, DoorEvent, player_copy
from osrlib.messages import format_message

THIEF = "character-0002"


def first_pick(passed: bool):
    """The events of the thief's first pick of the vault's locked east door, on the first seed that gives `passed`."""
    for seed in range(1, 200):
        session = vault_session(seed=seed)
        result = session.execute(PickLock(character_id=THIEF, direction=Direction.EAST))
        assert result.accepted, result.rejections
        roll = next(event for event in result.events if isinstance(event, DetectionRolledEvent))
        if roll.passed is passed:
            return session, list(result.events)
    raise AssertionError(f"no seed gave a pick with passed={passed}")


def test_a_failed_pick_emits_a_player_event_naming_the_thief_and_the_door():
    _, events = first_pick(passed=False)

    roll, failed = events[0], events[1]
    assert isinstance(roll, DetectionRolledEvent) and roll.visibility is Visibility.REFEREE
    assert isinstance(failed, DoorEvent)
    assert (failed.code, failed.visibility, failed.character_id, failed.x, failed.y, failed.direction) == (
        "exploration.door.pick_failed",
        Visibility.PLAYER,
        THIEF,
        1,
        1,
        "east",
    )
    assert failed.narrative is None
    assert player_copy(failed) == failed
    assert format_message(failed) == f"{THIEF} fails to pick the lock of the door east of (1, 1)."
    # The turn's events follow the door event, as they follow the unlocked event on a success.
    assert [event.code for event in events].index("exploration.door.pick_failed") == 1


def test_a_successful_pick_emits_no_failure():
    _, events = first_pick(passed=True)

    codes = [event.code for event in events]
    assert "exploration.door.unlocked" in codes
    assert "exploration.door.pick_failed" not in codes

"""*Dispel magic* ends a *hold portal* and a *wizard lock* on the doors its area covers (issue #570).

The OSE SRD's *Dispel Magic*: "*Dispel magic* ends spell effects within a 20’ cube area." "Effects created by lower
level casters are automatically dispelled. Effects created by higher level casters have a 5% chance per level
difference of not being dispelled." A dispel cast at a cell reaches the doors on that cell's sides. The tests play in
the vault of `attempt_fixtures`, from `test_door_spells`.
"""

from attempt_fixtures import NORTH_DOOR
from osrlib.core.events import Visibility
from osrlib.crawl.commands import CastSpell, OpenDoor, SetDoorState
from osrlib.crawl.dungeon import Direction, DoorSpec, cell_ref
from osrlib.crawl.events import DoorEvent, player_copy
from osrlib.messages import format_message
from osrlib.persistence import save_game
from test_door_spells import cast, door, edge_view, game, member

HERE = cell_ref("vault", 1, (1, 1))


def dispel(session, targets=(HERE,)):
    wren = member(session, "Wren")
    return session.execute(CastSpell(character_id=wren, spell_id="dispel_magic", mode="dispel", targets=targets))


def wizard(**options):
    """A level 6 magic-user with *hold portal*, *wizard lock*, and *dispel magic* prepared."""
    return game(
        wizard_level=6,
        prepared=("hold_portal", "wizard_lock", "dispel_magic"),
        **options,
    )


def door_codes(result):
    return [(event.code, event.visibility) for event in result.events if isinstance(event, DoorEvent)]


def streams(session):
    return {key: state.model_dump(mode="json") for key, state in session.streams.export_states().items()}


def test_a_dispel_at_the_cell_ends_a_known_hold_and_a_known_lock():
    session = wizard()
    cast(session, "hold_portal", Direction.NORTH)
    cast(session, "wizard_lock", Direction.EAST)
    draws = streams(session)
    result = dispel(session)
    assert result.accepted, result.rejections
    assert door_codes(result) == [
        ("exploration.door.hold_ended", Visibility.PLAYER),
        ("exploration.door.wizard_lock_dispelled", Visibility.PLAYER),
    ]
    lock = [event for event in result.events if getattr(event, "code", "") == "exploration.door.wizard_lock_dispelled"]
    assert player_copy(lock[0]) == lock[0]
    assert format_message(lock[0]) == "The wizard lock on the door east of (1, 1) is dispelled."
    assert door(session, Direction.NORTH).held_until_round is None
    assert door(session, Direction.EAST).wizard_lock_level is None
    assert edge_view(session, NORTH_DOOR).door_held is False
    # The caster's own effects are of the dispeller's level, so nothing was rolled for them.
    assert streams(session).keys() == draws.keys()


def test_an_unknown_hold_and_lock_end_with_referee_events():
    session = wizard(north=DoorSpec(wizard_lock_level=2))
    hold = SetDoorState(dungeon_id="vault", level_number=1, x=1, y=1, direction=Direction.EAST, held_turns=9)
    assert session.execute(hold).accepted
    result = dispel(session)
    assert door_codes(result) == [
        ("exploration.door.wizard_lock_dispelled", Visibility.REFEREE),
        ("exploration.door.hold_ended", Visibility.REFEREE),
    ]
    assert session.execute(OpenDoor(direction=Direction.NORTH)).accepted


def test_a_higher_level_effect_can_survive():
    survived = ended = 0
    for seed in range(1, 40):
        session = wizard(seed=seed, north=DoorSpec(wizard_lock_level=20))  # 14 levels above: 70% to survive
        result = dispel(session)
        if door(session, Direction.NORTH).wizard_lock_level == 20:
            survived += 1
            assert door_codes(result) == []
        else:
            ended += 1
    assert survived and ended


def test_a_dispel_with_no_cell_reaches_no_door():
    session = wizard()
    cast(session, "hold_portal", Direction.NORTH)
    before = door(session, Direction.NORTH).held_until_round
    result = dispel(session, targets=(member(session, "Hild"),))
    assert result.accepted, result.rejections
    assert door_codes(result) == []
    assert door(session, Direction.NORTH).held_until_round == before


def test_a_dispel_where_no_door_is_held_or_locked_draws_nothing_more():
    plain = wizard()
    before = save_game(plain)
    result = dispel(plain)
    assert result.accepted
    assert door_codes(result) == []
    assert save_game(plain) != before  # the copy is spent and a round passes


def test_a_dispel_that_ends_a_known_hold_reports_a_cast_that_worked():
    session = wizard()
    cast(session, "hold_portal", Direction.NORTH)
    result = dispel(session)
    cast_codes = [event.code for event in result.events if event.code.startswith("magic.cast.")]
    assert cast_codes == ["magic.cast.cast"]


def test_a_dispel_that_ends_only_an_unknown_hold_reports_no_effect():
    session = wizard()
    hold = SetDoorState(dungeon_id="vault", level_number=1, x=1, y=1, direction=Direction.NORTH, held_turns=9)
    assert session.execute(hold).accepted
    result = dispel(session)
    cast_codes = [event.code for event in result.events if event.code.startswith("magic.cast.")]
    assert cast_codes == ["magic.cast.no_effect"]
    assert [code for code, _ in door_codes(result)] == ["exploration.door.hold_ended"]

"""The refusals of `OpenDoor` and `ForceDoor` say nothing about a lock until the lock is the only obstacle (#537).

`OpenDoor` checks a known hold, a stuck door or a hold the party doesn't know of, and the gate before the lock, and
`ForceDoor` checks the hold, whether the door is stuck, and the gate before it. Each refusal states one true fact, and
none of them tells the players that a door has no lock. A refused command records nothing, so the pick-lock map keeps
offering the pick it offered before.

At a door that stands open, the party sees whether it has a lock: the pick-lock map and `PickLock` count an open door
with no lock as known not locked, and an accepted `CloseDoor` records that so it survives shutting the door.

The vault is the attempt fixtures' hall at (1, 1), with the door under test on its east side.
"""

import random

import pytest

from attempt_fixtures import EAST_DOOR, HALL, vault_adventure
from osrlib.core.events import Visibility
from osrlib.core.spells import MemorizedSpell
from osrlib.core.validation import Rejection
from osrlib.crawl.commands import (
    CastSpell,
    CloseDoor,
    EnterDungeon,
    ForceDoor,
    GrantItem,
    LightSource,
    ListenAtDoor,
    MoveParty,
    OpenDoor,
    PickLock,
    PrepareSpells,
    Rest,
    SetDoorState,
    SetFlag,
)
from osrlib.crawl.dungeon import Direction, DoorSpec, door_ref
from osrlib.crawl.events import DoorEvent
from osrlib.crawl.gates import FlagEqualsCondition, GateSpec, HasItemCondition
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game, save_game
from positions_fixtures import character
from world_pairs import run_pair

EAST, WEST = Direction.EAST, Direction.WEST
GATE = GateSpec(condition=FlagEqualsCondition(key="bell_rung", value=True), narrative=NarrativeBlock(refusal="No."))
NOT_LOCKED = (Rejection(code="exploration.lock.not_locked"),)


def game(east: DoorSpec, *, seed: int = 5, key: str | None = None) -> GameSession:
    wren = character("Wren", "magic_user", level=4).model_copy(
        update={"spell_book": ("hold_portal", "knock", "wizard_lock", "light_mu")}
    )
    party = Party(members=[character("Tam", "thief"), character("Hild", "fighter", level=7), wren])
    session = GameSession.new(party, vault_adventure(east_door=east), seed=seed)
    tam, hild, wren_id = (member(session, name) for name in ("Tam", "Hild", "Wren"))
    for item in ("thieves_tools", "torch", "tinder_box"):
        assert session.execute(GrantItem(character_id=tam, item_id=item, quantity=4)).accepted
    if key is not None:
        assert session.execute(GrantItem(character_id=hild, item_id=key)).accepted
    assert session.execute(Rest(kind="night")).accepted
    spells = tuple(MemorizedSpell(spell_id=spell) for spell in ("hold_portal", "knock", "wizard_lock"))
    assert session.execute(PrepareSpells(character_id=wren_id, selections=spells)).accepted
    assert session.execute(EnterDungeon(dungeon_id="vault")).accepted
    for _ in range(20):
        lit = session.execute(LightSource(character_id=tam, item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lit.events):
            break
    return session


def member(session: GameSession, name: str) -> str:
    return next(str(m.id) for m in session.party.members if m.name == name)


def picks(session: GameSession) -> dict[str, tuple[Rejection, ...]]:
    (level,) = session.view(Visibility.PLAYER).explored
    return level.edges[EAST_DOOR].pick_lock_rejections


def codes(result) -> list[str]:
    return [rejection.code for rejection in result.rejections]


def refused_unchanged(session: GameSession, command) -> list[str]:
    before = save_game(session)
    offered = picks(session)
    result = session.execute(command)
    assert not result.accepted
    assert save_game(session) == before
    assert picks(session) == offered
    return codes(result)


def hold(session: GameSession) -> None:
    x, y = HALL
    held = SetDoorState(
        dungeon_id="vault", level_number=1, x=x, y=y, direction=EAST, held_turns=50, hold_caster_level=20
    )
    assert session.execute(held).accepted


def cast(session: GameSession, spell_id: str) -> None:
    result = session.execute(
        CastSpell(
            character_id=member(session, "Wren"),
            spell_id=spell_id,
            mode="cast",
            targets=(door_ref("vault", 1, HALL, EAST),),
        )
    )
    assert result.accepted, result.rejections


# What each refusal says.


@pytest.mark.parametrize("locked", [True, False])
def test_opening_a_stuck_door_hears_stuck_whether_or_not_it_is_locked(locked):
    session = game(DoorSpec(stuck=True, locked=locked))
    command = OpenDoor(direction=EAST)
    before = save_game(session)
    assert session.preview(command) == ()
    assert save_game(session) == before
    clock, draws = session.clock.rounds, session.streams.export_states()
    result = session.execute(command)
    assert result.accepted and (session.clock.rounds, session.streams.export_states()) == (clock, draws)
    (event,) = result.events
    assert (event.code, event.visibility, event.direction) == ("exploration.door.stuck", Visibility.PLAYER, "east")
    session = load_game(save_game(session))
    edge = session.view(Visibility.PLAYER).explored[0].edges[EAST_DOOR]
    assert edge.door_stuck and not edge.door_open and not edge.door_locked
    assert refused_unchanged(session, command) == ["exploration.door.stuck"]
    assert picks(session)[member(session, "Tam")] == ()


def test_the_key_holder_hears_stuck_too_and_the_key_does_not_turn():
    session = game(DoorSpec(stuck=True, locked=True, key_item_id="iron_spikes"), key="iron_spikes")
    assert session.execute(OpenDoor(direction=EAST)).events[0].code == "exploration.door.stuck"
    assert not session.dungeon_state.door(f"vault:1:{EAST_DOOR}").unlocked


@pytest.mark.parametrize("locked", [True, False])
def test_forcing_a_door_that_is_not_stuck_hears_not_stuck_whether_or_not_it_is_locked(locked):
    session = game(DoorSpec(locked=locked))
    assert refused_unchanged(session, ForceDoor(direction=EAST, character_id=member(session, "Hild"))) == [
        "exploration.door.not_stuck"
    ]


def test_forcing_a_locked_door_that_is_not_stuck_turns_no_key():
    session = game(DoorSpec(locked=True, key_item_id="iron_spikes"), key="iron_spikes")
    assert refused_unchanged(session, ForceDoor(direction=EAST, character_id=member(session, "Hild"))) == [
        "exploration.door.not_stuck"
    ]
    assert not session.dungeon_state.door(f"vault:1:{EAST_DOOR}").unlocked


def test_forcing_a_locked_stuck_door_finds_the_lock_and_with_the_key_the_attempt_goes_ahead():
    session = game(DoorSpec(stuck=True, locked=True))
    command = ForceDoor(direction=EAST, character_id=member(session, "Hild"))
    assert session.execute(OpenDoor(direction=EAST)).accepted
    draws = session.streams.export_states()
    assert session.execute(command).events[0].code == "exploration.door.locked"
    assert session.streams.export_states() == draws and not session.noise_since_check
    edge = session.view(Visibility.PLAYER).explored[0].edges[EAST_DOOR]
    assert edge.door_stuck and edge.door_locked
    assert refused_unchanged(session, command) == ["exploration.door.locked"]
    cast(session, "knock")
    edge = session.view(Visibility.PLAYER).explored[0].edges[EAST_DOOR]
    assert edge.door_open and not edge.door_stuck and not edge.door_locked
    keyed = game(DoorSpec(stuck=True, locked=True, key_item_id="iron_spikes"), key="iron_spikes")
    result = keyed.execute(ForceDoor(direction=EAST, character_id=member(keyed, "Hild")))
    assert result.accepted
    assert keyed.dungeon_state.door(f"vault:1:{EAST_DOOR}").unlocked


@pytest.mark.parametrize("locked", [True, False])
def test_a_gate_refuses_before_the_lock_is_read(locked):
    session = game(DoorSpec(locked=locked, requires=GATE))
    assert refused_unchanged(session, OpenDoor(direction=EAST)) == ["exploration.door.gate_refused"]
    assert refused_unchanged(session, ForceDoor(direction=EAST, character_id=member(session, "Hild"))) == [
        "exploration.door.not_stuck"
    ]
    assert session.execute(SetFlag(key="bell_rung", value=True)).accepted
    opened = session.execute(OpenDoor(direction=EAST))
    assert opened.events[0].code == ("exploration.door.locked" if locked else "exploration.door.opened")


def test_a_toll_gate_keeps_its_item_when_the_lock_refuses():
    toll = GateSpec(condition=HasItemCondition(item_id="iron_spikes", consumes=True))
    session = game(DoorSpec(locked=True, requires=toll), key="iron_spikes")
    assert session.execute(OpenDoor(direction=EAST)).events[0].code == "exploration.door.locked"
    assert refused_unchanged(session, OpenDoor(direction=EAST)) == ["exploration.door.locked"]


@pytest.mark.parametrize("locked", [True, False])
def test_a_hold_the_party_cast_is_heard_as_held_whether_or_not_the_door_is_locked(locked):
    session = game(DoorSpec(locked=locked))
    cast(session, "hold_portal")
    assert refused_unchanged(session, OpenDoor(direction=EAST)) == ["exploration.door.held"]
    assert refused_unchanged(session, ForceDoor(direction=EAST, character_id=member(session, "Tam"))) == [
        "exploration.door.held"
    ]


# The door that stands open.


def test_an_open_door_with_no_lock_is_known_not_locked_and_shutting_it_keeps_that():
    session = game(DoorSpec(starts_open=True))
    tam = member(session, "Tam")
    assert picks(session)[tam] == NOT_LOCKED
    before = save_game(session)
    assert session.execute(PickLock(character_id=tam, direction=EAST)).rejections == NOT_LOCKED
    assert save_game(session) == before
    assert session.execute(CloseDoor(direction=EAST)).accepted
    assert picks(session)[tam] == NOT_LOCKED
    assert session.dungeon_state.door(f"vault:1:{EAST_DOOR}").known_not_locked


def test_an_open_door_with_a_lock_still_offers_the_pick():
    session = game(DoorSpec(starts_open=True, locked=True, key_item_id="iron_spikes"))
    assert picks(session)[member(session, "Tam")] == ()
    assert session.execute(CloseDoor(direction=EAST)).accepted
    assert picks(session)[member(session, "Tam")] == ()


def test_a_door_the_referee_opened_shows_its_lock_while_it_stands_open():
    for locked, expected in ((False, NOT_LOCKED), (True, ())):
        session = game(DoorSpec(locked=locked))
        x, y = HALL
        assert session.execute(
            SetDoorState(dungeon_id="vault", level_number=1, x=x, y=y, direction=EAST, open=True)
        ).accepted
        assert picks(session)[member(session, "Tam")] == expected
        # The referee shuts it again while the party looks on elsewhere: only a door the party shut records the fact.
        assert session.execute(
            SetDoorState(dungeon_id="vault", level_number=1, x=x, y=y, direction=EAST, open=False)
        ).accepted
        assert picks(session)[member(session, "Tam")] == ()


def test_a_door_opened_by_knock_reads_as_an_open_door():
    session = game(DoorSpec(stuck=True))
    cast(session, "knock")
    assert picks(session)[member(session, "Tam")] == NOT_LOCKED


def test_an_open_door_shows_nothing_of_a_wizard_lock_the_party_does_not_know_of():
    plain, warded = game(DoorSpec(starts_open=True)), game(DoorSpec(starts_open=True, wizard_lock_level=12))
    (level_a,) = plain.view(Visibility.PLAYER).explored
    (level_b,) = warded.view(Visibility.PLAYER).explored
    assert level_a.edges[EAST_DOOR] == level_b.edges[EAST_DOOR]


def test_a_discovered_secret_door_that_stands_open_is_known_not_locked():
    session = game(DoorSpec(kind="secret"))
    x, y = HALL
    assert session.execute(
        SetDoorState(dungeon_id="vault", level_number=1, x=x, y=y, direction=EAST, discovered=True, open=True)
    ).accepted
    assert picks(session)[member(session, "Tam")] == NOT_LOCKED


def test_an_open_door_seen_from_its_far_side_is_known_not_locked_from_there():
    session = game(DoorSpec(starts_open=True))
    assert session.execute(MoveParty(direction=EAST)).accepted
    (level,) = session.view(Visibility.PLAYER).explored
    far = level.edges[EAST_DOOR]
    assert far.pick_lock_rejections[member(session, "Tam")] == NOT_LOCKED


# Pairs of worlds: a door with a lock and one without, until the party learns which it is.


def door_steps(session: GameSession, rng: random.Random, count: int = 16) -> list:
    tam, hild = member(session, "Tam"), member(session, "Hild")
    pool = [
        OpenDoor(direction=EAST),
        CloseDoor(direction=EAST),
        ForceDoor(direction=EAST, character_id=hild),
        ForceDoor(direction=EAST, character_id=tam),
        PickLock(character_id=tam, direction=EAST),
        ListenAtDoor(character_id=tam, direction=EAST),
        MoveParty(direction=WEST),
        MoveParty(direction=EAST),
        SetFlag(key="unrelated", value=True),
    ]
    return [rng.choice(pool) for _ in range(count)]


def learns(first, second) -> bool:
    """Only a pick or a shove can reach the lock in these pairs of worlds.

    Every door is stuck, gated, or held. Compare the first OpenDoor discovery as well as every refusal, so a
    difference in either one gives the lock away and fails the test.
    """
    for result in (first, second):
        if result.accepted and any(isinstance(event, DoorEvent) and event.character_id for event in result.events):
            return True
    return False


PAIRS = {
    "stuck": (DoorSpec(stuck=True, locked=True), DoorSpec(stuck=True), None),
    "stuck, key not carried": (
        DoorSpec(stuck=True, locked=True, key_item_id="iron_spikes"),
        DoorSpec(stuck=True),
        None,
    ),
    "gated": (DoorSpec(locked=True, requires=GATE), DoorSpec(requires=GATE), None),
    "held unknown": (DoorSpec(locked=True), DoorSpec(), hold),
    "stuck and held unknown": (DoorSpec(stuck=True, locked=True), DoorSpec(stuck=True), hold),
}


@pytest.mark.parametrize("name", list(PAIRS))
def test_no_refusal_tells_a_locked_door_from_one_with_no_lock(name):
    locked, plain, setup = PAIRS[name]
    for seed in range(1, 16):
        first, second = game(locked, seed=seed), game(plain, seed=seed)
        if setup is not None:
            setup(first)
            setup(second)
        run_pair(first, second, door_steps(first, random.Random(seed)), meets=learns, check_reload=seed % 5 == 0)

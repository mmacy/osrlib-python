"""A stuck door stays free once it has been opened, under `Ruleset.forced_doors_stay_unstuck` (issue #803).

The OSE SRD's Dungeon Adventuring page: "Doors opened by adventurers (by whatever means) are likely to swing shut after
they pass." It doesn't say whether a stuck door sticks again when it does. The contract these tests pin:

- With the flag off, the default, a forced door is stuck again each time it shuts, and nothing records that it was
  forced.
- With it on, whatever opens the door in play frees it for good: a `ForceDoor` that succeeds or breaks a hold, a
  *knock*, and a monster in a chase or a tactical battle. The door still swings shut, `OpenDoor` opens it, and
  `ForceDoor` is refused as at a door that was never stuck. A failed attempt frees nothing.
- A referee's `SetDoorState` that opens the door doesn't free it. Its `unstuck` field frees a door, or makes it stick
  again, under either setting.
- The fact survives a save and a replay, and a 2.35.0 save loads with it false.

The exploration tests play in the vault of `attempt_fixtures`, with the hall's east door stuck. The chase is
`test_pursuit_doors`'s, and the tactical battle is `test_tactical_doors`'s.
"""

import json
from pathlib import Path

import pytest

from attempt_fixtures import EAST_DOOR, vault_adventure
from osrlib.core.character import party_to_document
from osrlib.core.clock import ROUNDS_PER_TURN
from osrlib.core.events import Visibility
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MemorizedSpell
from osrlib.crawl.commands import (
    CastSpell,
    CloseDoor,
    EnterDungeon,
    Evade,
    ForceDoor,
    MoveParty,
    OpenDoor,
    PrepareSpells,
    Rest,
    SetDoorState,
    TravelToTown,
    Wait,
)
from osrlib.crawl.dungeon import Direction, DoorSpec, DoorState, door_ref
from osrlib.crawl.session import GameSession
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game, session_state
from test_door_spells import member, party
from test_pursuit_doors import DOOR as CHASE_DOOR
from test_pursuit_doors import at_the_door, meet
from test_tactical_battle import COMBATANTS, FIGHTER
from test_tactical_doors import (
    codes,
    declare,
    door_action,
    door_session,
    end_round,
    stage,
    until_acting,
)

SAVE_2_35_0 = Path(__file__).parent / "saves" / "forced_door_2.35.0.json"
"""A save written by osrlib 2.35.0, which had no `forced_doors_stay_unstuck`: the party of `vault` below, seed 5, in the
hall after it forced the stuck east door and shut it."""

STAY = Ruleset(forced_doors_stay_unstuck=True)
STUCK = DoorSpec(stuck=True)
EAST = Direction.EAST
WEST = Direction.WEST
VAULT_DOOR = {"dungeon_id": "vault", "level_number": 1, "x": 1, "y": 1, "direction": EAST}
"""The hall's east door, for `SetDoorState`."""


def vault(ruleset: Ruleset | None = STAY, *, spec: DoorSpec = STUCK, seed: int = 5) -> GameSession:
    """The party of `test_door_spells` in the vault's hall, with *knock* and *hold portal* prepared."""
    session = GameSession.new(party(), vault_adventure(east_door=spec), seed=seed, ruleset=ruleset)
    assert session.execute(Rest(kind="night")).accepted
    selections = tuple(MemorizedSpell(spell_id=spell_id) for spell_id in ("hold_portal", "knock"))
    assert session.execute(PrepareSpells(character_id=member(session, "Wren"), selections=selections)).accepted
    assert session.execute(EnterDungeon(dungeon_id="vault")).accepted
    return session


def door(session: GameSession) -> DoorState:
    return session.dungeon_state.door(f"vault:1:{EAST_DOOR}")


def attempt(session: GameSession, direction: Direction = EAST):
    return session.execute(ForceDoor(direction=direction, character_id=member(session, "Hild")))


def force(session: GameSession, direction: Direction = EAST) -> None:
    """Force the door until it gives."""
    for _ in range(60):
        result = attempt(session, direction)
        assert result.accepted, result.rejections
        if "exploration.door.forced" in codes(result):
            return
    raise AssertionError("the door never gave")


def cast(session: GameSession, spell_id: str):
    target = door_ref("vault", 1, (1, 1), EAST)
    result = session.execute(
        CastSpell(character_id=member(session, "Wren"), spell_id=spell_id, mode="cast", targets=(target,))
    )
    assert result.accepted, result.rejections
    return result


def shut(session: GameSession) -> None:
    result = session.execute(CloseDoor(direction=EAST))
    assert result.accepted, result.rejections


def refusal(result) -> str:
    assert not result.accepted
    (rejection,) = result.rejections
    return rejection.code


def assert_free(session: GameSession, direction: Direction = EAST) -> None:
    """The shut door plays as one that was never stuck: forcing is refused at no cost, and it opens with no draw."""
    before = session_state(session)
    assert refusal(attempt(session, direction)) == "exploration.door.not_stuck"
    assert session_state(session) == before
    streams, rounds, noise = before["run"]["rng_streams"], session.clock.rounds, session.noise_since_check
    result = session.execute(OpenDoor(direction=direction))
    assert result.accepted, result.rejections
    assert "exploration.door.opened" in codes(result)
    assert session_state(session)["run"]["rng_streams"] == streams
    assert (session.clock.rounds, session.noise_since_check) == (rounds, noise)


# ---------------------------------------------------------------------- the flag off


class TestTheFlagOff:
    def test_it_is_off_by_default(self):
        assert Ruleset().forced_doors_stay_unstuck is False

    @pytest.mark.parametrize("way", ["force", "knock", "break_hold"])
    def test_an_opened_door_is_stuck_again_once_it_shuts_and_nothing_is_recorded(self, way):
        session = vault(None)
        open_by(session, way)
        assert not door(session).unstuck
        shut(session)
        assert codes(session.execute(OpenDoor(direction=EAST))) == ["exploration.door.stuck"]
        assert attempt(session).accepted

    def test_a_save_from_osrlib_2_35_0_loads_with_the_flag_off_and_the_forced_door_stuck(self):
        document = json.loads(SAVE_2_35_0.read_text(encoding="utf-8"))
        assert document["engine_version"] == "2.35.0"
        assert "forced_doors_stay_unstuck" not in document["payload"]["ruleset"]
        assert "unstuck" not in json.dumps(document)
        session = load_game(document)
        assert session.ruleset == Ruleset()
        state = door(session)
        assert state.opened_by_party and not state.open and not state.unstuck
        # Nothing was recorded with the flag off, so the save equals a run of the same commands today.
        played = forced_and_shut(None)
        played.opening = None  # A migrated save has none.
        assert session_state(session) == session_state(played)
        assert codes(session.execute(OpenDoor(direction=EAST))) == ["exploration.door.stuck"]


def open_by(session: GameSession, way: str) -> None:
    """Open the stuck door by one of the party's ways."""
    if way == "force":
        force(session)
    elif way == "knock":
        assert "exploration.door.knocked" in codes(cast(session, "knock"))
    else:
        # Hild is level 7, so a hold of a level-4 caster gives way to one round of effort.
        assert session.execute(SetDoorState(**VAULT_DOOR, held_turns=2, hold_caster_level=4)).accepted
        assert "exploration.door.hold_broken" in codes(attempt(session))
    assert door(session).open


def forced_and_shut(ruleset: Ruleset | None) -> GameSession:
    session = vault(ruleset)
    force(session)
    shut(session)
    return session


# ---------------------------------------------------------------------- the party's ways


class TestThePartyFreesTheDoor:
    @pytest.mark.parametrize("way", ["force", "knock", "break_hold"])
    def test_a_door_the_party_opens_stays_free_after_it_shuts(self, way):
        session = vault()
        open_by(session, way)
        assert door(session).unstuck
        shut(session)
        assert_free(session)

    def test_the_door_still_swings_shut_and_opens_from_the_other_side(self):
        session = vault()
        force(session)
        assert session.execute(MoveParty(direction=EAST)).accepted
        assert door(session).open, "the party stands beside it"
        assert session.execute(CloseDoor(direction=WEST)).accepted
        assert_free(session, WEST)

    def test_the_door_swings_shut_behind_the_party_and_stays_free_when_it_comes_back(self):
        session = vault()
        force(session)
        moved = session.execute(MoveParty(direction=WEST))
        assert moved.accepted, moved.rejections
        assert "exploration.door.swung_shut" in codes(moved)
        assert not door(session).open and door(session).unstuck
        assert session.execute(MoveParty(direction=EAST)).accepted
        assert_free(session)

    def test_the_door_stays_free_on_the_next_delve(self):
        session = vault()
        force(session)
        assert "exploration.door.swung_shut" in codes(session.execute(TravelToTown()))
        assert session.execute(EnterDungeon(dungeon_id="vault")).accepted
        assert_free(session)

    def test_a_failed_attempt_frees_nothing(self):
        for seed in range(30):
            session = vault(seed=seed)
            if "exploration.door.stuck" in codes(attempt(session)):
                break
        else:
            raise AssertionError("no seed failed the first attempt")
        assert not door(session).unstuck
        assert refusal(session.execute(OpenDoor(direction=EAST))) == "exploration.door.stuck"

    def test_the_flag_changes_no_draw_and_no_event_of_the_forcing(self):
        off, on = forced_and_shut(None), forced_and_shut(STAY)
        assert session_state(off)["run"]["rng_streams"] == session_state(on)["run"]["rng_streams"]
        assert [event.model_dump() for event in off.event_log] == [event.model_dump() for event in on.event_log]

    def test_a_door_that_was_never_stuck_records_nothing(self):
        session = vault(spec=DoorSpec())
        cast(session, "knock")
        assert not door(session).unstuck

    def test_a_lock_a_referee_restores_still_holds_a_freed_door(self):
        session = vault(spec=DoorSpec(stuck=True, locked=True))
        cast(session, "knock")
        shut(session)
        assert session.execute(SetDoorState(**VAULT_DOOR, unlocked=False)).accepted
        assert codes(session.execute(OpenDoor(direction=EAST))) == ["exploration.door.locked"]
        assert refusal(attempt(session)) == "exploration.door.not_stuck"
        assert session.execute(SetDoorState(**VAULT_DOOR, unlocked=True)).accepted
        assert door(session).lock_observation is None

    def test_a_hold_the_party_doesn_t_know_of_plays_as_a_stuck_door_until_it_ends(self):
        session = forced_and_shut(STAY)
        assert session.execute(SetDoorState(**VAULT_DOOR, held_turns=1, hold_caster_level=9)).accepted
        assert codes(session.execute(OpenDoor(direction=EAST))) == ["exploration.door.stuck"]
        assert "exploration.door.stuck" in codes(attempt(session))
        session.advance_rounds(ROUNDS_PER_TURN)
        assert_free(session)


# ---------------------------------------------------------------------- the referee


class TestTheReferee:
    def test_a_door_the_referee_opens_isn_t_freed(self):
        session = vault()
        assert session.execute(SetDoorState(**VAULT_DOOR, open=True)).accepted
        assert not door(session).unstuck
        assert session.execute(SetDoorState(**VAULT_DOOR, open=False)).accepted
        assert codes(session.execute(OpenDoor(direction=EAST))) == ["exploration.door.stuck"]

    def test_a_freed_door_the_referee_shuts_stays_free_until_the_referee_makes_it_stick(self):
        session = vault()
        force(session)
        assert session.execute(SetDoorState(**VAULT_DOOR, open=False)).accepted
        assert door(session).unstuck
        result = session.execute(SetDoorState(**VAULT_DOOR, unstuck=False))
        assert result.accepted and result.events == ()
        assert codes(session.execute(OpenDoor(direction=EAST))) == ["exploration.door.stuck"]
        force(session)
        shut(session)
        assert_free(session)

    @pytest.mark.parametrize("ruleset", [None, STAY], ids=["off", "on"])
    def test_the_referee_frees_a_door_under_either_setting(self, ruleset):
        session = vault(ruleset)
        assert codes(session.execute(OpenDoor(direction=EAST))) == ["exploration.door.stuck"]
        assert session.execute(SetDoorState(**VAULT_DOOR, unstuck=True)).accepted
        assert not door(session).known_stuck
        assert not door(session).open
        assert_free(session)

    def test_a_write_that_names_nothing_leaves_no_entry(self):
        session = vault()
        assert session.execute(SetDoorState(**VAULT_DOOR)).accepted
        assert session.dungeon_state.doors == {}


# ---------------------------------------------------------------------- monsters


class TestMonsters:
    @pytest.mark.parametrize("flag", [False, True])
    @pytest.mark.parametrize("held", [False, True], ids=["stuck", "held"])
    def test_a_pursuer_that_opens_a_stuck_door_frees_it_under_the_flag(self, flag, held):
        # `at_the_door` has the referee open the stuck door, so only the pursuers can free it.
        session = at_the_door(stuck=True, ruleset=Ruleset(forced_doors_stay_unstuck=flag))
        if held:
            assert session.execute(SetDoorState(**CHASE_DOOR, held_turns=3, hold_caster_level=1)).accepted
        assert not session.dungeon_state.door("hall:1:4,0:west").unstuck
        meet(session, "hellhound_4" if held else "orc", count=1, distance=60)
        result = session.execute(Evade(through=EAST))
        assert "exploration.door.opened" in codes(result)
        assert ("exploration.door.hold_broken" in codes(result)) is held
        state = session.dungeon_state.door("hall:1:4,0:west")
        assert state.open and state.unstuck is flag

    def test_a_freed_door_costs_pursuers_what_a_stuck_one_does(self):
        chases = []
        for unstuck in (False, True):
            session = at_the_door(stuck=True, ruleset=STAY)
            assert session.execute(SetDoorState(**CHASE_DOOR, unstuck=unstuck)).accepted
            meet(session, distance=60)
            result = session.execute(Evade(through=EAST))
            assert "exploration.door.opened" in codes(result), "precondition: the pursuers opened the door"
            chases.append([event.model_dump() for event in result.events])
        assert chases[0] == chases[1]

    def test_a_spike_still_holds_a_freed_door_against_pursuers(self):
        session = at_the_door(stuck=True, ruleset=STAY)
        assert session.execute(SetDoorState(**CHASE_DOOR, unstuck=True)).accepted
        meet(session)
        assert session.execute(Evade(through=EAST, spike=True)).accepted
        assert "encounter.pursuit.blocked" in codes(session.execute(Wait()))

    @pytest.mark.parametrize("flag", [False, True])
    def test_a_monster_that_opens_a_stuck_door_in_a_tactical_battle_frees_it_under_the_flag(self, flag):
        ruleset = COMBATANTS.model_copy(update={"forced_doors_stay_unstuck": flag})
        session = door_session(ruleset, door=STUCK, hold=False)
        stage(session, fighter=(8, 0), monster=(10, 0))
        declare(session)
        assert "exploration.door.opened" in codes_of(end_round(session))
        state = session.dungeon_state.door("crypt:1:5,0:west")
        assert state.open and state.unstuck is flag


def codes_of(events) -> list[str]:
    return [event.code for event in events]


class TestATacticalBattle:
    @pytest.mark.parametrize("unstuck", [False, True])
    def test_a_member_opens_a_freed_door_and_not_a_stuck_one(self, unstuck):
        session = door_session(COMBATANTS, door=STUCK)
        assert session.execute(
            SetDoorState(dungeon_id="crypt", level_number=1, x=5, y=0, direction=WEST, unstuck=unstuck)
        ).accepted
        stage(session, fighter=(9, 0))
        declare(session)
        until_acting(session, FIGHTER)
        result = door_action(session, FIGHTER, "open_door", "east")
        if unstuck:
            assert result.accepted, result.rejections
            assert "exploration.door.opened" in codes(result)
        else:
            assert refusal(result) == "exploration.door.stuck"


# ---------------------------------------------------------------------- saves, replays, and what the players see


class TestSavesAndViews:
    def test_a_freed_door_survives_a_save_and_a_replay(self):
        session = forced_and_shut(STAY)
        document = json.loads(json.dumps(save_game(session)))
        loaded = load_game(document)
        assert session_state(loaded) == session_state(session)
        replayed = replay_game(
            5, party_to_document(party().members), vault_adventure(east_door=STUCK), STAY, session.command_log
        )
        assert session_state(replayed) == session_state(session)
        for copy in (loaded, replayed):
            assert door(copy).unstuck
            assert_free(copy)

    def test_the_player_view_and_the_door_s_text_read_as_for_a_door_that_was_never_stuck(self):
        freed, plain = vault(), vault(spec=DoorSpec())
        force(freed)
        shut(freed)
        assert plain.execute(OpenDoor(direction=EAST)).accepted
        shut(plain)
        shown, expected = (
            session.view(Visibility.PLAYER).explored[0].edges[EAST_DOOR].model_dump() for session in (freed, plain)
        )
        assert shown == expected
        texts = [
            [format_message(event) for event in session.execute(OpenDoor(direction=EAST)).events]
            for session in (freed, plain)
        ]
        assert texts[0] == texts[1]
        assert not any("budge" in text for text in texts[0])

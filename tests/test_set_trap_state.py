"""The referee's `SetTrapState`: arm, disarm, or spring a room trap or a treasure trap (#507).

The delve's pit room (`pit_room`, one cell at (1, 1)) has an enter-trigger room trap, and room_a's chest has a
treasure trap. The blade delve's `blade_room` has an open-trigger room trap behind a door, which a search from the
corridor finds, so the party can know of a room trap without walking into it.
"""

import json

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_adventure, build_blade_adventure, build_party, without_guards
from osrlib.core.character import party_to_document
from osrlib.core.events import Visibility
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import validate_adventure
from osrlib.crawl.commands import (
    CONSEQUENCE_COMMAND_CLASSES,
    EnterDungeon,
    GrantItem,
    InspectTreasure,
    LightSource,
    MoveParty,
    OpenDoor,
    PlaceParty,
    RemoveTreasureTrap,
    Search,
    SetFlag,
    SetTrapState,
    TakeTreasure,
)
from osrlib.crawl.dungeon import Direction, FeatureSpec, PartyLocation
from osrlib.crawl.events import TrapStateSetEvent
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import FlagSetPattern, TriggerSpec
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game, session_state

PIT = "delve:1:pit_room"
CHEST = "delve:1:chest"
BLADE = "blades:1:blade_room"
THIEF = "character-0002"


def _session(seed: int = 5, *, adventure=None) -> GameSession:
    session = GameSession.new(
        build_party(), adventure or without_guards(build_adventure(wandering_chance=0)), seed=seed
    )
    for item_id in ("torch", "tinder_box"):
        assert session.execute(GrantItem(character_id="character-0001", item_id=item_id, quantity=6)).accepted
    assert session.execute(GrantItem(character_id=THIEF, item_id="thieves_tools")).accepted
    return session


def _enter(session, dungeon_id: str = "delve") -> None:
    assert session.execute(EnterDungeon(dungeon_id=dungeon_id)).accepted
    _light(session)


def _light(session) -> None:
    """Light a fresh torch."""
    for _ in range(20):
        lit = session.execute(LightSource(character_id="character-0001", item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lit.events):
            return
    raise AssertionError("the torch never lit")


def _place(session, position, *, dungeon_id: str = "delve", facing=Direction.EAST) -> None:
    location = PartyLocation(kind="dungeon", dungeon_id=dungeon_id, level_number=1, position=position, facing=facing)
    assert session.execute(PlaceParty(location=location)).accepted


def _set(session, state: str, **name):
    dungeon_id = "blades" if name.get("area_id") == "blade_room" else "delve"
    return session.execute(SetTrapState(dungeon_id=dungeon_id, level_number=1, state=state, **name))


def _spring_rolls(result) -> int:
    return sum(1 for event in result.events if getattr(event, "kind", None) == "trap_spring")


def _streams(session) -> dict:
    return session.streams.export_states()


def _walk_into_pit(session):
    """Walk from the entrance into the pit room, and return the step's result."""
    _place(session, (1, 0), facing=Direction.SOUTH)
    return session.execute(MoveParty(direction=Direction.SOUTH))


def _area_view(session, area_id: str):
    for level in session.view(Visibility.PLAYER).explored:
        for area in level.areas:
            if area.id == area_id:
                return area
    raise AssertionError(f"the player view lists no area {area_id!r}")


def _chest_view(session):
    for level in session.view(Visibility.PLAYER).explored:
        for feature in level.features:
            if feature.kind == "treasure_cache":
                return feature
    raise AssertionError("the player view lists no chest")


def _blade_door_view(session):
    for level in session.view(Visibility.PLAYER).explored:
        if "2,0:west" in level.edges:
            return level.edges["2,0:west"]
    raise AssertionError("the player view lists no blade room door")


def _sprung_pit_session() -> GameSession:
    """A session whose pit room trap sprang when the party walked in."""
    for seed in range(60):
        session = _session(seed)
        _enter(session)
        if any(event.code == "exploration.trap.sprung" for event in _walk_into_pit(session).events):
            return session
    raise AssertionError("no seed below 60 springs the pit")


def _found_blade_session() -> GameSession:
    """A session whose party found the blade room's trap through its door, from the corridor."""
    for seed in range(60):
        session = _session(seed, adventure=build_blade_adventure())
        _enter(session, "blades")
        _place(session, (1, 0), dungeon_id="blades")
        for member in session.party.members:
            session.execute(Search(character_id=member.id, kind="room_traps"))
        if BLADE in session.view(Visibility.REFEREE).dungeon_state.found_traps:
            return session
    raise AssertionError("no seed below 60 finds the blade")


def _at_chest(seed: int = 5) -> GameSession:
    session = _session(seed)
    _enter(session)
    _place(session, (3, 2))
    return session


def _found_chest_session() -> GameSession:
    """A session at the chest whose thief found its trap with `InspectTreasure`."""
    for seed in range(200):
        session = _at_chest(seed)
        result = session.execute(InspectTreasure(character_id=THIEF, feature_id="chest"))
        if any(event.code == "exploration.trap.found" for event in result.events):
            return session
    raise AssertionError("no seed below 200 finds the chest's trap")


# ---------------------------------------------------------------------- the command and its event


def test_the_command_names_exactly_one_trap_and_one_known_state():
    with pytest.raises(ValidationError, match="exactly one"):
        SetTrapState(dungeon_id="delve", level_number=1, state="armed")
    with pytest.raises(ValidationError, match="exactly one"):
        SetTrapState(dungeon_id="delve", level_number=1, area_id="pit_room", feature_id="chest", state="armed")
    with pytest.raises(ValidationError):
        SetTrapState(dungeon_id="delve", level_number=1, area_id="pit_room", state="removed")


def test_a_change_emits_one_referee_event_and_draws_nothing_and_spends_no_time():
    session = _session()
    _enter(session)
    streams, rounds = _streams(session), session.clock.rounds
    result = _set(session, "disarmed", area_id="pit_room")
    assert result.accepted
    assert list(result.events) == [
        TrapStateSetEvent(trap_ref=PIT, kind="room", state="disarmed", previous_state="armed"),
    ]
    assert result.events[0].visibility is Visibility.REFEREE
    assert format_message(result.events[0]) == (
        "The referee sets the room trap (delve:1:pit_room) from armed to disarmed."
    )
    assert _streams(session) == streams
    assert session.clock.rounds == rounds


@pytest.mark.parametrize("state", ["armed", "disarmed", "sprung"])
def test_setting_the_state_a_trap_already_has_changes_nothing(state):
    session = _session()
    _enter(session)
    if state != "armed":
        assert _set(session, state, feature_id="chest").accepted
    before = session.view(Visibility.REFEREE).dungeon_state
    result = _set(session, state, feature_id="chest")
    assert result.accepted
    assert result.events == ()
    assert session.view(Visibility.REFEREE).dungeon_state == before


@pytest.mark.parametrize(
    ("command", "code"),
    [
        (SetTrapState(dungeon_id="nowhere", level_number=1, area_id="pit_room", state="disarmed"), "unknown_location"),
        (SetTrapState(dungeon_id="delve", level_number=9, area_id="pit_room", state="disarmed"), "unknown_location"),
        (SetTrapState(dungeon_id="delve", level_number=1, area_id="nowhere", state="disarmed"), "unknown_area"),
        (SetTrapState(dungeon_id="delve", level_number=1, feature_id="nowhere", state="disarmed"), "unknown_feature"),
        (SetTrapState(dungeon_id="delve", level_number=1, area_id="room_a", state="disarmed"), "no_trap"),
        (SetTrapState(dungeon_id="delve", level_number=1, area_id="chest", state="disarmed"), "unknown_area"),
        (SetTrapState(dungeon_id="delve", level_number=1, feature_id="pit_room", state="disarmed"), "unknown_feature"),
    ],
)
def test_a_refusal_draws_nothing_spends_no_time_and_changes_nothing(command, code):
    session = _session()
    _enter(session)
    streams, rounds = _streams(session), session.clock.rounds
    before = session.view(Visibility.REFEREE).dungeon_state
    result = session.execute(command)
    assert not result.accepted
    assert [rejection.code for rejection in result.rejections] == [f"session.command.{code}"]
    assert result.events == ()
    assert _streams(session) == streams
    assert session.clock.rounds == rounds
    assert session.view(Visibility.REFEREE).dungeon_state == before


def test_a_cache_without_a_trap_is_refused_with_no_trap():
    adventure = build_adventure(wandering_chance=0)
    dungeon = adventure.dungeons[0]
    level = dungeon.levels[0]
    coffer = FeatureSpec(id="coffer", kind="treasure_cache", cell=(2, 1))
    level = level.model_copy(update={"features": (*level.features, coffer)})
    dungeon = dungeon.model_copy(update={"levels": (level, *dungeon.levels[1:])})
    session = _session(adventure=adventure.model_copy(update={"dungeons": (dungeon,)}))
    result = _set(session, "disarmed", feature_id="coffer")
    assert [rejection.code for rejection in result.rejections] == ["session.command.no_trap"]


def test_the_command_is_legal_in_town():
    session = _session()
    assert session.mode.value == "town"
    assert _set(session, "sprung", area_id="pit_room").accepted


# ---------------------------------------------------------------------- room traps


@pytest.mark.parametrize("state", ["disarmed", "sprung"])
def test_a_disarmed_or_sprung_room_trap_rolls_on_no_later_entry(state):
    session = _session()
    _enter(session)
    assert _set(session, state, area_id="pit_room").accepted
    streams = _streams(session)
    result = _walk_into_pit(session)
    assert result.accepted
    assert _spring_rolls(result) == 0
    assert session.streams.get("exploration").export_state() == streams["exploration"]


@pytest.mark.parametrize("state", ["disarmed", "sprung"])
def test_a_room_trap_the_party_never_met_shows_no_state(state):
    session = _session()
    _enter(session)
    assert _set(session, state, area_id="pit_room").accepted
    _walk_into_pit(session)
    assert _area_view(session, "pit_room").trap_state is None
    assert PIT in session.view(Visibility.REFEREE).dungeon_state.unnoticed_traps


def test_a_search_finds_no_room_trap_that_a_referee_disarmed():
    session = _session(adventure=build_blade_adventure())
    _enter(session, "blades")
    _place(session, (1, 0), dungeon_id="blades")
    assert _set(session, "disarmed", area_id="blade_room").accepted
    for member in session.party.members:
        result = session.execute(Search(character_id=member.id, kind="room_traps"))
        assert result.accepted
        assert not any(event.code == "exploration.trap.found" for event in result.events)
    assert BLADE not in session.view(Visibility.REFEREE).dungeon_state.found_traps
    assert _blade_door_view(session).trap_state is None


@pytest.mark.parametrize(("state", "shown"), [("disarmed", "removed"), ("sprung", "sprung")])
def test_a_found_room_trap_shows_its_new_state_at_once(state, shown):
    session = _found_blade_session()
    assert _blade_door_view(session).trap_state == "found"
    assert _set(session, state, area_id="blade_room").accepted
    assert _blade_door_view(session).trap_state == shown
    assert BLADE not in session.view(Visibility.REFEREE).dungeon_state.unnoticed_traps
    streams = _streams(session)
    assert session.execute(OpenDoor(direction=Direction.EAST)).accepted
    assert _streams(session)["exploration"] == streams["exploration"]


def test_a_found_room_trap_armed_again_rolls_when_its_door_opens():
    session = _found_blade_session()
    result = _set(session, "armed", area_id="blade_room")
    assert list(result.events) == [
        TrapStateSetEvent(trap_ref=BLADE, kind="room", state="armed", previous_state="armed")
    ]
    assert _blade_door_view(session).trap_state is None
    opened = session.execute(OpenDoor(direction=Direction.EAST))
    assert _spring_rolls(opened) == 1


def test_a_room_trap_armed_again_lets_the_party_search_for_it_again():
    session = _found_blade_session()
    assert _set(session, "armed", area_id="blade_room").accepted
    _light(session)
    for member in session.party.members:
        assert session.execute(Search(character_id=member.id, kind="room_traps")).accepted


def test_a_sprung_room_trap_armed_again_rolls_on_the_next_entry():
    session = _sprung_pit_session()
    assert _area_view(session, "pit_room").trap_state == "sprung"
    result = _set(session, "armed", area_id="pit_room")
    assert list(result.events) == [TrapStateSetEvent(trap_ref=PIT, kind="room", state="armed", previous_state="sprung")]
    assert _area_view(session, "pit_room").trap_state is None
    _place(session, (1, 0), facing=Direction.SOUTH)
    assert _spring_rolls(session.execute(MoveParty(direction=Direction.SOUTH))) == 1


def test_a_sprung_room_trap_disarmed_still_shows_to_the_party_that_saw_it_spring():
    session = _sprung_pit_session()
    assert _set(session, "disarmed", area_id="pit_room").accepted
    assert _area_view(session, "pit_room").trap_state == "removed"


# ---------------------------------------------------------------------- treasure traps


@pytest.mark.parametrize("state", ["disarmed", "sprung"])
def test_a_disarmed_or_sprung_treasure_trap_rolls_on_no_take(state):
    session = _at_chest()
    assert _set(session, state, feature_id="chest").accepted
    streams = _streams(session)["exploration"]
    result = session.execute(TakeTreasure(feature_id="chest"))
    assert result.accepted
    assert _spring_rolls(result) == 0
    assert not any(event.code.startswith("exploration.trap.") for event in result.events)
    assert session.streams.get("exploration").export_state() == streams
    assert _chest_view(session).trap_state is None


def test_an_inspection_finds_no_treasure_trap_that_a_referee_disarmed():
    session = _at_chest()
    assert _set(session, "disarmed", feature_id="chest").accepted
    result = session.execute(InspectTreasure(character_id=THIEF, feature_id="chest"))
    assert result.accepted
    assert not any(event.code == "exploration.trap.found" for event in result.events)
    rejection = session.execute(RemoveTreasureTrap(character_id=THIEF, feature_id="chest")).rejections
    assert [entry.code for entry in rejection] == ["exploration.feature.unknown"]


@pytest.mark.parametrize(("state", "shown"), [("disarmed", "removed"), ("sprung", "sprung")])
def test_a_found_treasure_trap_shows_its_new_state_and_cant_be_removed(state, shown):
    session = _found_chest_session()
    assert _chest_view(session).trap_state == "found"
    assert _set(session, state, feature_id="chest").accepted
    assert _chest_view(session).trap_state == shown
    removal = session.execute(RemoveTreasureTrap(character_id=THIEF, feature_id="chest"))
    assert [entry.code for entry in removal.rejections] == ["exploration.trap.already_resolved"]
    result = session.execute(TakeTreasure(feature_id="chest"))
    assert result.accepted and _spring_rolls(result) == 0


def test_a_treasure_trap_armed_again_rolls_and_the_thief_tries_again():
    session = _found_chest_session()
    assert _set(session, "sprung", feature_id="chest").accepted
    result = _set(session, "armed", feature_id="chest")
    assert list(result.events) == [
        TrapStateSetEvent(trap_ref=CHEST, kind="treasure", state="armed", previous_state="sprung"),
    ]
    assert _chest_view(session).trap_state is None
    assert session.execute(InspectTreasure(character_id=THIEF, feature_id="chest")).accepted
    take = session.execute(TakeTreasure(feature_id="chest"))
    assert _spring_rolls(take) == 1


# ---------------------------------------------------------------------- the log, saves, and triggers


def _ruled_session():
    """A session that disarms the pit and springs the chest, then walks into the pit room and opens the chest."""
    session = _session(seed=11)
    _enter(session)
    assert _set(session, "disarmed", area_id="pit_room").accepted
    assert _set(session, "sprung", feature_id="chest").accepted
    return session


def _play_on(session) -> None:
    assert _spring_rolls(_walk_into_pit(session)) == 0
    _place(session, (3, 2))
    assert _spring_rolls(session.execute(TakeTreasure(feature_id="chest"))) == 0


def test_a_replay_of_the_command_log_reproduces_the_trap_states():
    session = _ruled_session()
    _play_on(session)
    replayed = replay_game(
        11,
        party_to_document(build_party().members),
        without_guards(build_adventure(wandering_chance=0)),
        Ruleset(),
        list(session.command_log),
    )
    assert session_state(replayed) == session_state(session)
    state = replayed.view(Visibility.REFEREE).dungeon_state
    assert (state.removed_traps, state.sprung_traps) == ([PIT], [CHEST])


def test_a_save_and_load_in_the_middle_plays_on_the_same():
    session = _ruled_session()
    restored = load_game(json.loads(json.dumps(save_game(session))))
    assert session_state(restored) == session_state(session)
    _play_on(session)
    _play_on(restored)
    assert session_state(restored) == session_state(session)


def test_a_save_without_the_new_record_loads_with_no_unnoticed_traps():
    session = _session()
    document = json.loads(json.dumps(save_game(session)))
    del document["payload"]["adventure_state"]["dungeon"]["unnoticed_traps"]
    assert load_game(document).view(Visibility.REFEREE).dungeon_state.unnoticed_traps == []


def test_a_trigger_can_arm_a_trap_again():
    assert SetTrapState in CONSEQUENCE_COMMAND_CLASSES
    rearm = SetTrapState(dungeon_id="delve", level_number=1, area_id="pit_room", state="armed")
    trigger = TriggerSpec(id="keepers", when=FlagSetPattern(key="keepers", value=True), consequences=(rearm,))
    adventure = build_adventure(wandering_chance=0).model_copy(update={"triggers": (trigger,)})
    validate_adventure(adventure, load_monsters(), load_equipment())
    session = _session(adventure=adventure)
    session.register_listener(Interpreter(session))
    _enter(session)
    assert _set(session, "sprung", area_id="pit_room").accepted
    session.execute(SetFlag(key="keepers", value=True))
    rearmed = TrapStateSetEvent(trap_ref=PIT, kind="room", state="armed", previous_state="sprung")
    assert rearmed in session.event_log
    assert _spring_rolls(_walk_into_pit(session)) == 1


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ({"area_id": "nowhere"}, "unknown area 'nowhere'"),
        ({"area_id": "room_a"}, "names area 'room_a', which has no trap"),
        ({"feature_id": "nowhere"}, "unknown feature 'nowhere'"),
    ],
)
def test_an_authored_consequence_must_name_a_trap(name, message):
    consequence = SetTrapState(dungeon_id="delve", level_number=1, state="armed", **name)
    trigger = TriggerSpec(id="keepers", when=FlagSetPattern(key="keepers", value=True), consequences=(consequence,))
    adventure = build_adventure(wandering_chance=0).model_copy(update={"triggers": (trigger,)})
    with pytest.raises(ContentValidationError, match=message):
        validate_adventure(adventure, load_monsters(), load_equipment())


# ---------------------------------------------------------------------- traps the party doesn't know of


def _player_json(session) -> str:
    return session.view(Visibility.PLAYER).model_dump_json()


def _searched_without_finding(session, *, kind: str, refs: tuple[str, ...]) -> bool:
    """Have every member search the party's cell for `kind`, and say whether none of `refs` was found."""
    for member in session.party.members:
        session.execute(Search(character_id=member.id, kind=kind))
    return not set(refs) & set(session.view(Visibility.REFEREE).dungeon_state.found_traps)


def _unknown_pit() -> GameSession:
    """The party stands in the pit room, placed there without a roll, and every member searched and found nothing."""
    for seed in range(60):
        session = _session(seed)
        _enter(session)
        _place(session, (1, 1))
        if _searched_without_finding(session, kind="room_traps", refs=(PIT,)):
            return session
    raise AssertionError("every seed below 60 finds the pit")


def _unknown_blades() -> GameSession:
    """The party stands before the blade room's door and the vault's secret door, and found neither trap."""
    for seed in range(60):
        session = _session(seed, adventure=build_blade_adventure())
        _enter(session, "blades")
        _place(session, (1, 0), dungeon_id="blades")
        if _searched_without_finding(session, kind="room_traps", refs=(BLADE, "blades:1:vault")):
            return session
    raise AssertionError("every seed below 60 finds the blade")


def _unknown_chest() -> GameSession:
    """The party stands at the chest, and the thief inspected it and found nothing."""
    for seed in range(60):
        session = _at_chest(seed)
        result = session.execute(InspectTreasure(character_id=THIEF, feature_id="chest"))
        if not any(event.code == "exploration.trap.found" for event in result.events):
            return session
    raise AssertionError("every seed below 60 finds the chest's trap")


def test_arming_a_treasure_trap_the_party_never_found_gives_no_inspection_back():
    """The reviewer's case A: an inspection that came back would tell the players the chest is trapped."""
    session = _unknown_chest()
    before = _player_json(session)
    assert _set(session, "sprung", feature_id="chest").accepted
    assert _set(session, "armed", feature_id="chest").accepted
    assert _player_json(session) == before


def test_arming_a_trap_behind_an_undiscovered_secret_door_gives_no_search_back():
    """The reviewer's case B: a search that came back would reveal the secret door and the trapped vault behind it."""
    session = _unknown_blades()
    before = _player_json(session)
    vault = {"dungeon_id": "blades", "level_number": 1, "area_id": "vault"}
    assert session.execute(SetTrapState(**vault, state="sprung")).accepted
    assert session.execute(SetTrapState(**vault, state="armed")).accepted
    assert _player_json(session) == before


_STATES = ("armed", "disarmed", "sprung")
_SEQUENCES = [(first,) for first in _STATES] + [(first, second) for first in _STATES for second in _STATES]
_UNKNOWN_TRAPS = {
    "pit": (_unknown_pit, {"dungeon_id": "delve", "area_id": "pit_room"}),
    "blade": (_unknown_blades, {"dungeon_id": "blades", "area_id": "blade_room"}),
    "vault": (_unknown_blades, {"dungeon_id": "blades", "area_id": "vault"}),
    "chest": (_unknown_chest, {"dungeon_id": "delve", "feature_id": "chest"}),
}


@pytest.mark.parametrize("trap", sorted(_UNKNOWN_TRAPS))
def test_no_ruling_on_a_trap_the_party_doesnt_know_of_changes_the_player_view(trap):
    """The whole player view is the same before and after every sequence of up to two rulings."""
    build, name = _UNKNOWN_TRAPS[trap]
    for sequence in _SEQUENCES:
        session = build()
        before = _player_json(session)
        for state in sequence:
            assert session.execute(SetTrapState(level_number=1, state=state, **name)).accepted
        assert _player_json(session) == before, sequence


def test_arming_a_known_trap_gives_its_attempts_back_and_shows_the_reset():
    session = _found_chest_session()
    before = _chest_view(session)
    assert before.trap_state == "found"
    assert [rejection.code for rejection in before.inspect_rejections[THIEF]] == ["exploration.search.already_tried"]
    assert _set(session, "armed", feature_id="chest").accepted
    after = _chest_view(session)
    assert after.trap_state is None
    assert after.inspect_rejections[THIEF] == ()

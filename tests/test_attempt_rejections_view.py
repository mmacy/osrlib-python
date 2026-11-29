"""Which members the session would refuse for a listen, a search, a pick, or a treasure trap, in the view (#438).

`EdgeView.listen_rejections` and `EdgeView.pick_lock_rejections` answer for the doors of the party's cell,
`PlayerView.search_rejections` for the cell, and `MapFeatureView.inspect_rejections` and
`MapFeatureView.remove_trap_rejections` for the caches in `PlayerView.features_here`. Each comes from the check the
command makes, so the tests compare the view's answer with what the real command returns, reaching each state through
play. Others pin what the maps must not reveal: whether a door is locked, whether a secret door is there, whether a
cache is trapped, and whether a roll succeeded.
"""

import json
from pathlib import Path

import pytest

from attempt_fixtures import (
    EAST_DOOR,
    HALL,
    NORTH_DOOR,
    SECRET_DOOR,
    WEST,
    vault_adventure,
    vault_session,
)
from crawl_fixtures import build_party
from osrlib.core.effects import Condition, grant_condition, kill
from osrlib.core.events import Visibility
from osrlib.core.ruleset import Ruleset
from osrlib.core.validation import Rejection
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.commands import (
    AwardXP,
    CloseDoor,
    Command,
    InspectTreasure,
    ListenAtDoor,
    MoveParty,
    OpenDoor,
    PickLock,
    RemoveTreasureTrap,
    Search,
    SessionMode,
    SetDoorState,
    TravelToTown,
)
from osrlib.crawl.dungeon import Direction, DoorSpec
from osrlib.crawl.events import TrapEvent
from osrlib.crawl.session import GameSession
from osrlib.crawl.views import ExploredLevelView, MapFeatureView, PlayerView
from osrlib.persistence import load_game, save_game, session_state

FIGHTER, THIEF, CLERIC, MAGIC_USER = "character-0001", "character-0002", "character-0003", "character-0004"
MEMBERS = (FIGHTER, THIEF, CLERIC, MAGIC_USER)
KINDS = ("secret_doors", "room_traps", "construction")
DOOR_DIRECTIONS = {NORTH_DOOR: Direction.NORTH, EAST_DOOR: Direction.EAST, SECRET_DOOR: Direction.SOUTH}
SEEDS = range(1, 200)

VIEW_2_13_0 = Path(__file__).parent / "saves" / "view_attempt_rejections_player_view_2.13.0.json"
"""A `PlayerView` of the stock party on the vault's hall, after the thief listened at the north door and the fighter
searched for secret doors, dumped as JSON by osrlib 2.13.0. osrlib 2.13.0 had none of the attempt-rejection maps."""


def view(session: GameSession) -> PlayerView:
    view = session.view(Visibility.PLAYER)
    assert isinstance(view, PlayerView)
    return view


def level(session: GameSession) -> ExploredLevelView:
    (explored,) = view(session).explored
    return explored


def feature(session: GameSession, feature_id: str) -> MapFeatureView:
    return next(entry for entry in level(session).features if entry.id == feature_id)


def caches(session: GameSession) -> tuple[str, str]:
    """The coffer's and the urn's handles, in the order the level lists them."""
    coffer, urn = view(session).features_here
    assert feature(session, coffer).trap_state is None
    return coffer, urn


def clone(session: GameSession) -> GameSession:
    return load_game(json.loads(json.dumps(save_game(session))))


def command_answer(session: GameSession, command: Command) -> tuple[Rejection, ...]:
    """The rejections the command gets, run on a copy so the session itself doesn't change."""
    return clone(session).execute(command).rejections


def assert_view_matches_commands(session: GameSession) -> None:
    """Every map in the view gives, for every member, what the command it answers for gets."""
    current = view(session)
    (explored,) = current.explored
    for member in MEMBERS:
        for kind in KINDS:
            expected = command_answer(session, Search(character_id=member, kind=kind))
            assert current.search_rejections[member][kind] == expected, (member, kind)
        for key, direction in DOOR_DIRECTIONS.items():
            edge = explored.edges[key]
            if edge.kind != "door":
                continue
            listen = command_answer(session, ListenAtDoor(character_id=member, direction=direction))
            assert edge.listen_rejections[member] == listen, (member, key)
            pick = command_answer(session, PickLock(character_id=member, direction=direction))
            assert edge.pick_lock_rejections[member] == pick, (member, key)
        for handle in current.features_here:
            cache = next(entry for entry in explored.features if entry.id == handle)
            inspect = command_answer(session, InspectTreasure(character_id=member, feature_id=handle))
            assert cache.inspect_rejections[member] == inspect, (member, handle)
            remove = command_answer(session, RemoveTreasureTrap(character_id=member, feature_id=handle))
            assert cache.remove_trap_rejections[member] == remove, (member, handle)


def tried(member: str) -> tuple[Rejection, ...]:
    return (Rejection(code="exploration.search.already_tried", params={"character": member}),)


def unknown(handle: str) -> tuple[Rejection, ...]:
    return (Rejection(code="exploration.feature.unknown", params={"feature": handle}),)


def not_a_thief(prefix: str, member: str) -> tuple[Rejection, ...]:
    return (Rejection(code=f"exploration.{prefix}.not_a_thief", params={"character": member}),)


def failed_pick(seed_range=SEEDS, **session_options) -> GameSession:
    """A session in which the thief's first pick of the east door's lock failed."""
    for seed in seed_range:
        session = vault_session(seed=seed, **session_options)
        result = session.execute(PickLock(character_id=THIEF, direction=Direction.EAST))
        assert result.accepted
        if not any(event.code == "exploration.door.unlocked" for event in result.events):
            return session
    raise AssertionError("no seed gave a failed pick")


def found_coffer_trap(seed_range=SEEDS, **session_options) -> GameSession:
    """A session in which the thief's inspection found the coffer's trap."""
    for seed in seed_range:
        session = vault_session(seed=seed, **session_options)
        coffer, _ = caches(session)
        result = session.execute(InspectTreasure(character_id=THIEF, feature_id=coffer))
        assert result.accepted
        if any(isinstance(event, TrapEvent) and event.code == "exploration.trap.found" for event in result.events):
            return session
    raise AssertionError("no seed found the coffer's trap")


class TestListening:
    def test_the_issue_repro_a_second_listen_shows_in_the_view_before_it_is_sent(self):
        session = vault_session()
        before = level(session).edges[NORTH_DOOR]
        assert before.listen_rejections == {member: () for member in MEMBERS}
        assert session.execute(ListenAtDoor(character_id=THIEF, direction=Direction.NORTH)).accepted
        after = level(session).edges[NORTH_DOOR]
        again = session.execute(ListenAtDoor(character_id=THIEF, direction=Direction.NORTH))
        assert not again.accepted
        assert after.listen_rejections[THIEF] == again.rejections
        assert again.rejections[0].code == "exploration.listen.already_tried"
        assert again.rejections[0].params == {"character": THIEF}
        assert all(after.listen_rejections[member] == () for member in MEMBERS if member != THIEF)

    def test_another_door_is_a_new_door(self):
        session = vault_session()
        assert session.execute(ListenAtDoor(character_id=THIEF, direction=Direction.NORTH)).accepted
        assert level(session).edges[EAST_DOOR].listen_rejections[THIEF] == ()
        assert session.execute(ListenAtDoor(character_id=THIEF, direction=Direction.EAST)).accepted

    def test_the_refusal_survives_leaving_and_coming_back(self):
        session = vault_session()
        assert session.execute(ListenAtDoor(character_id=THIEF, direction=Direction.NORTH)).accepted
        assert session.execute(MoveParty(direction=Direction.WEST)).accepted
        assert session.execute(MoveParty(direction=Direction.EAST)).accepted
        rejections = level(session).edges[NORTH_DOOR].listen_rejections[THIEF]
        assert rejections == session.execute(ListenAtDoor(character_id=THIEF, direction=Direction.NORTH)).rejections
        assert rejections[0].code == "exploration.listen.already_tried"

    def test_the_refusal_holds_from_the_other_side_of_the_door(self):
        session = vault_session()
        assert session.execute(ListenAtDoor(character_id=THIEF, direction=Direction.NORTH)).accepted
        assert session.execute(OpenDoor(direction=Direction.NORTH)).accepted
        assert session.execute(MoveParty(direction=Direction.NORTH)).accepted
        assert view(session).location.position == (1, 0)
        far_side = level(session).edges[NORTH_DOOR]
        command = session.execute(ListenAtDoor(character_id=THIEF, direction=Direction.SOUTH))
        assert far_side.listen_rejections[THIEF] == command.rejections
        assert command.rejections[0].code == "exploration.listen.already_tried"
        assert far_side.listen_rejections[FIGHTER] == ()


class TestSearching:
    @pytest.mark.parametrize("kind", KINDS)
    def test_a_member_who_searched_for_a_kind_is_refused_for_that_kind_alone(self, kind):
        session = vault_session()
        assert view(session).search_rejections == {member: dict.fromkeys(KINDS, ()) for member in MEMBERS}
        assert session.execute(Search(character_id=FIGHTER, kind=kind)).accepted
        after = view(session).search_rejections
        again = session.execute(Search(character_id=FIGHTER, kind=kind))
        assert after[FIGHTER][kind] == again.rejections == tried(FIGHTER)
        assert all(after[FIGHTER][other] == () for other in KINDS if other != kind)
        assert all(after[member] == dict.fromkeys(KINDS, ()) for member in MEMBERS if member != FIGHTER)

    def test_a_new_cell_lifts_the_refusal_and_the_old_cell_keeps_it(self):
        session = vault_session()
        assert session.execute(Search(character_id=FIGHTER, kind="secret_doors")).accepted
        assert session.execute(MoveParty(direction=Direction.WEST)).accepted
        assert view(session).location.position == WEST
        assert view(session).search_rejections[FIGHTER]["secret_doors"] == ()
        assert session.execute(MoveParty(direction=Direction.EAST)).accepted
        assert view(session).search_rejections[FIGHTER]["secret_doors"] == tried(FIGHTER)

    def test_finding_a_secret_door_gives_back_the_room_trap_searches(self):
        session = vault_session()
        assert session.execute(Search(character_id=FIGHTER, kind="room_traps")).accepted
        assert view(session).search_rejections[FIGHTER]["room_traps"] == tried(FIGHTER)
        # The referee's discovery refunds the room-trap searches as a search's discovery does.
        assert session.execute(
            SetDoorState(dungeon_id="vault", level_number=1, x=1, y=1, direction=Direction.SOUTH, discovered=True)
        ).accepted
        assert view(session).search_rejections[FIGHTER]["room_traps"] == ()
        assert session.execute(Search(character_id=FIGHTER, kind="room_traps")).accepted

    def test_a_failed_search_looks_the_same_as_a_search_of_an_empty_cell(self):
        # The hall hides a secret door and the west cell hides nothing. A member's failed search of the hall and their
        # search of the west cell leave the same answer, so the map says only that the member searched.
        for seed in SEEDS:
            session = vault_session(seed=seed)
            result = session.execute(Search(character_id=FIGHTER, kind="secret_doors"))
            if any(event.code == "exploration.search.nothing" for event in result.events):
                break
        else:
            raise AssertionError("no seed failed the search")
        hall_answer = view(session).search_rejections
        empty = vault_session(seed=seed)
        assert empty.execute(MoveParty(direction=Direction.WEST)).accepted
        assert empty.execute(Search(character_id=FIGHTER, kind="secret_doors")).accepted
        assert view(empty).search_rejections == hall_answer


class TestPickingLocks:
    def test_before_any_pick_only_the_thief_may_try(self):
        roster = (("Brakk", "fighter"), ("Sable", "thief"), ("Wynn", "cleric"), ("Nim", "thief"))
        session = vault_session(party=build_party(roster))
        picks = level(session).edges[EAST_DOOR].pick_lock_rejections
        assert picks[THIEF] == ()
        assert picks[FIGHTER] == not_a_thief("lock", FIGHTER)
        assert picks["character-0004"] == (
            Rejection(code="exploration.lock.no_tools", params={"character": "character-0004"}),
        )
        assert_view_matches_commands(session)

    def test_a_failed_pick_locks_the_thief_out_until_a_level_gain(self):
        session = failed_pick()
        locked_out = level(session).edges[EAST_DOOR].pick_lock_rejections[THIEF]
        assert locked_out == (Rejection(code="exploration.lock.locked_out", params={"character": THIEF}),)
        assert session.execute(PickLock(character_id=THIEF, direction=Direction.EAST)).rejections == locked_out
        assert level(session).edges[NORTH_DOOR].pick_lock_rejections[THIEF] == ()
        assert session.execute(AwardXP(character_id=THIEF, amount=1200)).accepted
        assert session.member(THIEF).level == 2
        assert level(session).edges[EAST_DOOR].pick_lock_rejections[THIEF] == ()
        assert session.execute(PickLock(character_id=THIEF, direction=Direction.EAST)).accepted

    def test_an_unlocked_door_refuses_every_thief(self):
        for seed in SEEDS:
            session = vault_session(seed=seed)
            result = session.execute(PickLock(character_id=THIEF, direction=Direction.EAST))
            if any(event.code == "exploration.door.unlocked" for event in result.events):
                break
        else:
            raise AssertionError("no seed picked the lock")
        picks = level(session).edges[EAST_DOOR].pick_lock_rejections
        assert picks[THIEF] == (Rejection(code="exploration.lock.not_locked"),)
        assert session.execute(PickLock(character_id=THIEF, direction=Direction.EAST)).rejections == picks[THIEF]

    def test_the_map_never_says_that_a_door_has_no_lock(self):
        # The north door has no lock and the east door has one. Before anyone tries either, the maps are the same.
        session = vault_session()
        edges = level(session).edges
        assert edges[NORTH_DOOR].pick_lock_rejections == edges[EAST_DOOR].pick_lock_rejections
        # The command gives the view's answer, and the pick at the door with no lock is how the party learns (#473).
        north = session.execute(PickLock(character_id=THIEF, direction=Direction.NORTH))
        assert [event.code for event in north.events] == ["exploration.door.not_locked"]
        assert session.execute(OpenDoor(direction=Direction.EAST)).rejections[0].code == "exploration.door.locked"

    def test_an_open_door_gets_the_answer_the_command_gives(self):
        # The players can see that an open door isn't locked, so the view checks it as the command does.
        session = vault_session()
        assert session.execute(OpenDoor(direction=Direction.NORTH)).accepted
        north = level(session).edges[NORTH_DOOR]
        assert north.door_open
        command = session.execute(PickLock(character_id=THIEF, direction=Direction.NORTH))
        assert (
            north.pick_lock_rejections[THIEF] == command.rejections == (Rejection(code="exploration.lock.not_locked"),)
        )
        assert_view_matches_commands(session)

    def test_an_open_door_in_the_dark_gets_the_command_answer_in_its_order(self):
        # The lock step comes before the light step, so the thief gets not_locked in the dark, as the command answers.
        session = vault_session(light=False)
        assert session.execute(OpenDoor(direction=Direction.NORTH)).accepted
        command = session.execute(PickLock(character_id=THIEF, direction=Direction.NORTH))
        assert command.rejections == (Rejection(code="exploration.lock.not_locked"),)
        assert level(session).edges[NORTH_DOOR].pick_lock_rejections[THIEF] == command.rejections
        dark = (Rejection(code="exploration.action.requires_light", params={"character": THIEF}),)
        assert level(session).edges[EAST_DOOR].pick_lock_rejections[THIEF] == dark
        assert_view_matches_commands(session)

    def test_a_door_that_started_open_shows_whether_it_has_a_lock(self):
        # The party standing at an open door sees its edge, so the map and the command agree on its lock (#537).
        locked = vault_session(adventure=vault_adventure(east_door=DoorSpec(starts_open=True, locked=True)))
        plain = vault_session(adventure=vault_adventure(east_door=DoorSpec(starts_open=True)))
        for session in (locked, plain):
            assert level(session).edges[EAST_DOOR].door_open
            assert_view_matches_commands(session)
        assert level(locked).edges[EAST_DOOR].pick_lock_rejections[THIEF] == ()
        assert level(plain).edges[EAST_DOOR].pick_lock_rejections[THIEF] == (
            Rejection(code="exploration.lock.not_locked"),
        )

    def test_a_door_the_referee_opened_shows_whether_it_has_a_lock_while_it_stands_open(self):
        locked = vault_session()
        plain = vault_session(adventure=vault_adventure(east_door=DoorSpec()))
        for session in (locked, plain):
            assert session.execute(
                SetDoorState(dungeon_id="vault", level_number=1, x=1, y=1, direction=Direction.EAST, open=True)
            ).accepted
            assert level(session).edges[EAST_DOOR].door_open
            assert_view_matches_commands(session)
        assert level(locked).edges[EAST_DOOR].pick_lock_rejections[THIEF] == ()
        assert level(plain).edges[EAST_DOOR].pick_lock_rejections[THIEF] == (
            Rejection(code="exploration.lock.not_locked"),
        )

    def test_a_door_the_party_opened_gets_the_command_answer(self):
        session = vault_session(adventure=vault_adventure(east_door=DoorSpec()))
        assert session.execute(OpenDoor(direction=Direction.EAST)).accepted
        command = session.execute(PickLock(character_id=THIEF, direction=Direction.EAST))
        assert level(session).edges[EAST_DOOR].pick_lock_rejections[THIEF] == command.rejections
        assert command.rejections == (Rejection(code="exploration.lock.not_locked"),)

    def test_a_door_the_party_opened_and_closed_stays_known_to_have_no_lock(self):
        # Opening the north door showed the party it has no lock, and closing it doesn't hide that again (#473).
        session = vault_session()
        assert session.execute(OpenDoor(direction=Direction.NORTH)).accepted
        assert session.execute(CloseDoor(direction=Direction.NORTH)).accepted
        edges = level(session).edges
        assert edges[NORTH_DOOR].pick_lock_rejections[THIEF] == (Rejection(code="exploration.lock.not_locked"),)
        assert_view_matches_commands(session)

    def test_closed_doors_the_party_has_not_tried_look_the_same(self):
        session = vault_session()
        edges = level(session).edges
        assert edges[NORTH_DOOR].pick_lock_rejections == edges[EAST_DOOR].pick_lock_rejections
        dark = vault_session(light=False)
        edges = level(dark).edges
        assert edges[NORTH_DOOR].pick_lock_rejections == edges[EAST_DOOR].pick_lock_rejections


class TestTreasureTraps:
    def test_a_trapped_cache_and_an_untrapped_one_have_the_same_maps(self):
        session = vault_session()
        coffer, urn = caches(session)
        for handle in (coffer, urn):
            cache = feature(session, handle)
            assert cache.inspect_rejections == {
                FIGHTER: not_a_thief("trap", FIGHTER),
                THIEF: (),
                CLERIC: not_a_thief("trap", CLERIC),
                MAGIC_USER: not_a_thief("trap", MAGIC_USER),
            }
            assert cache.remove_trap_rejections == {
                FIGHTER: not_a_thief("trap", FIGHTER),
                THIEF: unknown(handle),
                CLERIC: not_a_thief("trap", CLERIC),
                MAGIC_USER: not_a_thief("trap", MAGIC_USER),
            }
        assert_view_matches_commands(session)

    def test_a_failed_find_looks_the_same_as_inspecting_a_cache_with_no_trap(self):
        for seed in SEEDS:
            session = vault_session(seed=seed)
            coffer, urn = caches(session)
            result = session.execute(InspectTreasure(character_id=THIEF, feature_id=coffer))
            if not any(isinstance(event, TrapEvent) for event in result.events):
                break
        else:
            raise AssertionError("no seed failed the find")
        after = feature(session, coffer)
        assert after.trap_state is None
        assert after.inspect_rejections[THIEF] == tried(THIEF)
        assert session.execute(InspectTreasure(character_id=THIEF, feature_id=coffer)).rejections == tried(THIEF)
        assert feature(session, urn).inspect_rejections[THIEF] == ()
        assert after.remove_trap_rejections[THIEF] == unknown(coffer)
        assert session.execute(InspectTreasure(character_id=THIEF, feature_id=urn)).accepted
        urn_after = feature(session, urn)
        assert urn_after.inspect_rejections == after.inspect_rejections
        assert urn_after.remove_trap_rejections[THIEF] == unknown(urn)

    def test_a_found_trap_opens_removal_and_a_failed_removal_bars_the_thief(self):
        # With failed_trap_removal_springs off, a failed removal leaves the trap armed, and only that thief is barred.
        rules = Ruleset(failed_trap_removal_springs=False)
        for seed in SEEDS:
            session = found_coffer_trap(range(seed, seed + 200), ruleset=rules)
            coffer = view(session).features_here[0]
            assert feature(session, coffer).trap_state == "found"
            assert feature(session, coffer).remove_trap_rejections[THIEF] == ()
            result = session.execute(RemoveTreasureTrap(character_id=THIEF, feature_id=coffer))
            if any(event.code == "exploration.trap.removal_failed" for event in result.events):
                break
        else:
            raise AssertionError("no seed failed the removal")
        barred = feature(session, coffer).remove_trap_rejections[THIEF]
        assert barred == tried(THIEF)
        assert session.execute(RemoveTreasureTrap(character_id=THIEF, feature_id=coffer)).rejections == barred
        assert_view_matches_commands(session)

    def test_a_removed_or_sprung_trap_refuses_every_thief(self):
        session = found_coffer_trap()
        coffer = view(session).features_here[0]
        assert session.execute(RemoveTreasureTrap(character_id=THIEF, feature_id=coffer)).accepted
        cache = feature(session, coffer)
        assert cache.trap_state in ("removed", "sprung")
        resolved = (Rejection(code="exploration.trap.already_resolved", params={"feature": coffer}),)
        assert cache.remove_trap_rejections[THIEF] == resolved
        assert session.execute(RemoveTreasureTrap(character_id=THIEF, feature_id=coffer)).rejections == resolved


class TestMemberState:
    def test_a_dead_or_paralysed_member_is_refused_everywhere(self):
        session = vault_session()
        kill(session.member(FIGHTER))
        grant_condition(session.member(THIEF), Condition.PARALYSED, None)
        current = view(session)
        (explored,) = current.explored
        for member in (FIGHTER, THIEF):
            refused = (Rejection(code="session.command.member_incapacitated", params={"character": member}),)
            assert current.search_rejections[member] == dict.fromkeys(KINDS, refused)
            for key in (NORTH_DOOR, EAST_DOOR):
                assert explored.edges[key].listen_rejections[member] == refused
                assert explored.edges[key].pick_lock_rejections[member] == refused
            for handle in current.features_here:
                cache = next(entry for entry in explored.features if entry.id == handle)
                assert cache.inspect_rejections[member] == refused
                assert cache.remove_trap_rejections[member] == refused
        assert_view_matches_commands(session)

    @pytest.mark.parametrize("condition", [Condition.ASLEEP, Condition.PARALYSED, Condition.PETRIFIED])
    def test_a_member_who_is_not_a_thief_is_refused_as_one_whether_or_not_they_can_act(self, condition):
        """#512: the class comes before the member's state, so a sleeping fighter is not a thief, not incapacitated."""
        session = vault_session()
        for member in (FIGHTER, CLERIC):
            grant_condition(session.member(member), condition, None)
        grant_condition(session.member(THIEF), condition, None)
        current = view(session)
        (explored,) = current.explored
        incapacitated = (Rejection(code="session.command.member_incapacitated", params={"character": THIEF}),)
        for member in (FIGHTER, CLERIC):
            for key in (NORTH_DOOR, EAST_DOOR):
                assert explored.edges[key].pick_lock_rejections[member] == not_a_thief("lock", member)
            for handle in current.features_here:
                cache = next(entry for entry in explored.features if entry.id == handle)
                assert cache.inspect_rejections[member] == not_a_thief("trap", member)
                assert cache.remove_trap_rejections[member] == not_a_thief("trap", member)
            direction = {NORTH_DOOR: Direction.NORTH, EAST_DOOR: Direction.EAST}
            for bearing in direction.values():
                refused = session.execute(PickLock(character_id=member, direction=bearing)).rejections
                assert refused == not_a_thief("lock", member)
            for handle in current.features_here:
                inspected = session.execute(InspectTreasure(character_id=member, feature_id=handle)).rejections
                removed = session.execute(RemoveTreasureTrap(character_id=member, feature_id=handle)).rejections
                assert inspected == removed == not_a_thief("trap", member)
        for key in (NORTH_DOOR, EAST_DOOR):
            assert explored.edges[key].pick_lock_rejections[THIEF] == incapacitated
        for handle in current.features_here:
            cache = next(entry for entry in explored.features if entry.id == handle)
            assert cache.inspect_rejections[THIEF] == incapacitated
            assert cache.remove_trap_rejections[THIEF] == incapacitated
        assert session.execute(PickLock(character_id=THIEF, direction=Direction.EAST)).rejections == incapacitated
        coffer, _ = current.features_here
        assert session.execute(InspectTreasure(character_id=THIEF, feature_id=coffer)).rejections == incapacitated
        assert session.execute(RemoveTreasureTrap(character_id=THIEF, feature_id=coffer)).rejections == incapacitated
        assert_view_matches_commands(session)

    def test_a_dead_member_who_is_not_a_thief_is_still_incapacitated_and_an_unknown_id_is_unknown(self):
        session = vault_session()
        kill(session.member(FIGHTER))
        current = view(session)
        (explored,) = current.explored
        dead = (Rejection(code="session.command.member_incapacitated", params={"character": FIGHTER}),)
        assert explored.edges[EAST_DOOR].pick_lock_rejections[FIGHTER] == dead
        for handle in current.features_here:
            cache = next(entry for entry in explored.features if entry.id == handle)
            assert cache.inspect_rejections[FIGHTER] == dead
            assert cache.remove_trap_rejections[FIGHTER] == dead
        coffer, _ = current.features_here
        assert session.execute(PickLock(character_id=FIGHTER, direction=Direction.EAST)).rejections == dead
        assert session.execute(InspectTreasure(character_id=FIGHTER, feature_id=coffer)).rejections == dead
        assert session.execute(RemoveTreasureTrap(character_id=FIGHTER, feature_id=coffer)).rejections == dead
        nobody = (Rejection(code="session.command.unknown_member", params={"character": "character-9999"}),)
        assert session.execute(PickLock(character_id="character-9999", direction=Direction.EAST)).rejections == nobody
        assert session.execute(InspectTreasure(character_id="character-9999", feature_id=coffer)).rejections == nobody
        assert (
            session.execute(RemoveTreasureTrap(character_id="character-9999", feature_id=coffer)).rejections == nobody
        )

    def test_the_maps_follow_from_what_the_player_view_shows_of_each_member(self):
        """A refusal turns on the class and the conditions that `PlayerView.party` lists, and on nothing else."""
        session = vault_session()
        grant_condition(session.member(FIGHTER), Condition.ASLEEP, None)
        grant_condition(session.member(CLERIC), Condition.PARALYSED, None)
        kill(session.member(MAGIC_USER))
        current = view(session)
        (explored,) = current.explored
        coffer, _ = current.features_here
        cache = next(entry for entry in explored.features if entry.id == coffer)
        for member in current.party:
            if Condition.DEAD.value in member.conditions:
                expected = "session.command.member_incapacitated"
            elif not member.thief_skills:
                expected = "exploration.trap.not_a_thief"
            elif {Condition.ASLEEP.value, Condition.PARALYSED.value, Condition.PETRIFIED.value} & set(
                member.conditions
            ):
                expected = "session.command.member_incapacitated"
            else:
                expected = None
            shown = cache.inspect_rejections[member.id]
            assert (shown[0].code if shown else None) == expected, member.id

    def test_without_light_the_view_agrees_with_each_command(self):
        roster = (("Brakk", "fighter"), ("Sable", "thief"), ("Gimli", "dwarf"), ("Elara", "magic_user"))
        session = vault_session(party=build_party(roster), light=False)
        current = view(session)
        dark = (Rejection(code="exploration.action.requires_light", params={"character": FIGHTER}),)
        assert current.search_rejections[FIGHTER]["secret_doors"] == dark
        assert current.search_rejections[CLERIC]["secret_doors"] == (), "the dwarf searches by infravision"
        assert_view_matches_commands(session)

    def test_a_spread_of_attempts_agrees_with_each_command(self):
        session = failed_pick()
        assert session.execute(ListenAtDoor(character_id=FIGHTER, direction=Direction.NORTH)).accepted
        assert session.execute(Search(character_id=CLERIC, kind="construction")).accepted
        coffer, _ = view(session).features_here
        assert session.execute(InspectTreasure(character_id=THIEF, feature_id=coffer)).accepted
        assert_view_matches_commands(session)


class TestWhereTheMapsAppear:
    def test_only_the_doors_of_the_party_cell_and_the_caches_here_have_entries(self):
        session = vault_session()
        assert session.execute(MoveParty(direction=Direction.WEST)).accepted
        current = view(session)
        (explored,) = current.explored
        assert all(not edge.listen_rejections and not edge.pick_lock_rejections for edge in explored.edges.values())
        assert current.features_here == ()
        assert all(not entry.inspect_rejections and not entry.remove_trap_rejections for entry in explored.features)
        assert set(current.search_rejections) == set(MEMBERS)

    def test_an_undiscovered_secret_door_is_a_wall_with_no_entries(self):
        session = vault_session()
        secret = level(session).edges[SECRET_DOOR]
        assert secret.kind == "wall"
        assert not secret.listen_rejections and not secret.pick_lock_rejections
        assert session.execute(
            SetDoorState(dungeon_id="vault", level_number=1, x=1, y=1, direction=Direction.SOUTH, discovered=True)
        ).accepted
        found = level(session).edges[SECRET_DOOR]
        assert found.kind == "door"
        assert found.listen_rejections == {member: () for member in MEMBERS}

    def test_the_view_is_the_same_whether_or_not_the_wall_hides_a_door(self):
        with_door = vault_session(adventure=vault_adventure(secret_door=True))
        without = vault_session(adventure=vault_adventure(secret_door=False))
        for session in (with_door, without):
            assert session.execute(Search(character_id=FIGHTER, kind="room_traps")).accepted
            assert session.execute(ListenAtDoor(character_id=THIEF, direction=Direction.NORTH)).accepted
        assert view(with_door).model_dump() == view(without).model_dump()

    def test_every_map_is_empty_outside_the_exploring_mode(self):
        session = vault_session()
        wolves = session.spawn("normal_wolf", 2)
        encounter_module.start_encounter(session, groups=[("normal_wolf", wolves)], kind="spawned", distance_feet=40)
        assert session.mode is SessionMode.ENCOUNTER
        encounter = view(session)
        assert encounter.search_rejections == {}
        assert all(not edge.listen_rejections for edge in encounter.explored[0].edges.values())
        town = vault_session()
        assert town.execute(TravelToTown()).accepted
        assert view(town).mode == "town"
        assert view(town).search_rejections == {}
        assert all(
            not edge.listen_rejections and not edge.pick_lock_rejections
            for edge in view(town).explored[0].edges.values()
        )

    def test_building_the_view_draws_nothing_and_changes_nothing(self):
        session = failed_pick()
        before = session_state(session)
        streams = json.dumps(save_game(session))
        view(session)
        view(session)
        assert session_state(session) == before
        assert json.dumps(save_game(session)) == streams


def test_a_player_view_from_osrlib_2_13_0_validates_with_the_maps_empty():
    document = json.loads(VIEW_2_13_0.read_text(encoding="utf-8"))
    assert "search_rejections" not in document, "precondition: osrlib 2.13.0 had no attempt rejections"
    (stored,) = document["explored"]
    assert "listen_rejections" not in stored["edges"][NORTH_DOOR]
    restored = PlayerView.model_validate(document)
    assert restored.search_rejections == {}
    (explored,) = restored.explored
    assert all(not edge.listen_rejections and not edge.pick_lock_rejections for edge in explored.edges.values())
    assert all(not entry.inspect_rejections and not entry.remove_trap_rejections for entry in explored.features)
    assert restored.location.position == HALL

"""A referee's change to a trap that the party doesn't see (#526).

`SetTrapState` with `witnessed=False` changes a trap's true state and leaves what the players are told alone: the
player view and the refusals answer from what the party last learned, in `DungeonState.trap_beliefs`, until the party
meets the trap again. The level is one row with a storeroom below it:

```text
    x0      x1       x2       x3        x4
y0  ENT --- corr --- [pit] -- corr -D- [vault]
            |
y1          [store: chest]
```

The pit springs on entry, the vault when its door opens, and the chest when the party opens it. Each test sets the
chances it needs.

A claim that the players can't tell is tested as a pair of worlds with `world_pairs.run_pair`: the same seed and the
same random commands in a world with the unseen change and in one without it. A pair may come apart only at a command
that meets the trap.
"""

import json
import random
from pathlib import Path

import pytest

from crawl_fixtures import build_party
from osrlib.core.events import Visibility
from osrlib.core.ruleset import Ruleset
from osrlib.core.validation import Rejection
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    CloseDoor,
    EnterDungeon,
    GrantItem,
    InspectTreasure,
    LightSource,
    MoveParty,
    OpenDoor,
    PlaceParty,
    RemoveTreasureTrap,
    Search,
    SetTrapState,
    TakeTreasure,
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
    cell_ref,
    edge_key,
)
from osrlib.crawl.events import DetectionRolledEvent, TrapEvent
from osrlib.crawl.session import GameSession
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game
from world_pairs import player_view, reloaded, run_pair, streams

EAST, WEST, NORTH, SOUTH = Direction.EAST, Direction.WEST, Direction.NORTH, Direction.SOUTH
PIT, VAULT, CHEST = "yard:1:pit", "yard:1:vault", "yard:1:chest"
FIGHTER, THIEF = "character-0001", "character-0002"


def room_trap(trigger: str, chance: int = 6, **fields) -> TrapSpec:
    return TrapSpec(kind="room", trigger=trigger, chance_in_six=chance, effect=TrapEffect(damage_dice="1d2"), **fields)


def chest_trap(chance: int = 6) -> TrapSpec:
    return TrapSpec(kind="treasure", trigger="open", chance_in_six=chance, effect=TrapEffect(damage_dice="1d2"))


def build_yard(*, pit: TrapSpec | None = None, vault: TrapSpec | None = None, chest: TrapSpec | None = None):
    edges = {edge_key((x, 0), EAST): Edge(kind=EdgeKind.OPEN) for x in range(3)}
    edges[edge_key((3, 0), EAST)] = Edge(kind=EdgeKind.DOOR, door=DoorSpec())
    edges[edge_key((1, 0), SOUTH)] = Edge(kind=EdgeKind.OPEN)
    cache = FeatureSpec(id="chest", kind="treasure_cache", description="A chest.", cell=(1, 1), trap=chest)
    level = LevelSpec(
        number=1,
        width=5,
        height=2,
        edges=edges,
        areas=(
            AreaSpec(id="pit", name="Pit", cells=((2, 0),), trap=pit),
            AreaSpec(id="vault", name="Vault", cells=((4, 0),), trap=vault),
            AreaSpec(id="store", name="Store", cells=((1, 1),), features=(cache,)),
        ),
        entrance=(0, 0),
        wandering=WanderingSpec(chance_in_six=0),
    )
    return Adventure(
        name="The Yard",
        description="A yard of traps.",
        town=TownSpec(name="Startingdale", travel_turns={"yard": 1}),
        dungeons=(DungeonSpec(id="yard", name="Yard", levels=(level,)),),
    )


TWO_THIEVES = (("Brakk", "fighter"), ("Sable", "thief"), ("Wynn", "cleric"), ("Vex", "thief"))
SECOND_THIEF = "character-0004"


def yard(seed: int = 1, ruleset: Ruleset | None = None, roster=None, **traps) -> GameSession:
    party = build_party() if roster is None else build_party(roster)
    session = GameSession.new(party, build_yard(**traps), seed=seed, ruleset=ruleset)
    for item_id in ("torch", "tinder_box"):
        assert session.execute(GrantItem(character_id=FIGHTER, item_id=item_id, quantity=40)).accepted
    assert session.execute(EnterDungeon(dungeon_id="yard")).accepted
    relight(session)
    return session


def relight(session: GameSession) -> None:
    for _ in range(20):
        lit = session.execute(LightSource(character_id=FIGHTER, item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lit.events):
            return
    raise AssertionError("the torch never lit")


def place(session: GameSession, position) -> None:
    location = PartyLocation(kind="dungeon", dungeon_id="yard", level_number=1, position=position, facing=EAST)
    assert session.execute(PlaceParty(location=location)).accepted


def unseen(area: str | None = None, feature: str | None = None, state: str = "armed", **fields) -> SetTrapState:
    return SetTrapState(
        dungeon_id="yard", level_number=1, area_id=area, feature_id=feature, state=state, witnessed=False, **fields
    )


def ruling(area: str | None = None, feature: str | None = None, state: str = "armed") -> SetTrapState:
    return SetTrapState(dungeon_id="yard", level_number=1, area_id=area, feature_id=feature, state=state)


def area_state(session: GameSession, area_id: str):
    for level in session.view(Visibility.PLAYER).explored:
        for area in level.areas:
            if area.id == area_id:
                return area.trap_state
    return None


def door_state(session: GameSession):
    for level in session.view(Visibility.PLAYER).explored:
        edge = level.edges.get(edge_key((3, 0), EAST))
        if edge is not None:
            return edge.trap_state
    return None


def chest_view(session: GameSession):
    (feature,) = [f for level in session.view(Visibility.PLAYER).explored for f in level.features]
    return feature


def codes(result) -> list[str]:
    return [event.code for event in result.events]


def sprang(result) -> bool:
    return "exploration.trap.sprung" in codes(result)


def spring_pit(session: GameSession) -> None:
    place(session, (1, 0))
    assert sprang(session.execute(MoveParty(direction=EAST)))
    assert session.execute(MoveParty(direction=WEST)).accepted


def search_all(session: GameSession) -> bool:
    relight(session)
    found = False
    for member in session.party.members:
        result = session.execute(Search(character_id=str(member.id), kind="room_traps"))
        found = found or "exploration.trap.found" in codes(result)
    return found


def find_chest(session: GameSession) -> bool:
    place(session, (1, 1))
    return "exploration.trap.found" in codes(session.execute(InspectTreasure(character_id=THIEF, feature_id="chest")))


def seeds_where(predicate, count: int, start: int = 1, **traps) -> list[int]:
    chosen = []
    seed = start
    while len(chosen) < count and seed < start + 2000:
        if predicate(yard(seed, **traps)):
            chosen.append(seed)
        seed += 1
    return chosen


# The issue's repro, and what a witnessed ruling still does.


def test_an_unseen_reset_leaves_a_sprung_trap_sprung_to_the_players_and_gives_back_no_search():
    session = yard(pit=room_trap("enter"))
    spring_pit(session)
    search_all(session)
    spent = dict(session.dungeon_state.search_attempts)
    before = player_view(session)
    result = session.execute(unseen(area="pit"))
    assert result.accepted and [event.visibility for event in result.events] == [Visibility.REFEREE]
    assert player_view(session) == before
    assert area_state(session, "pit") == "sprung"
    assert session.dungeon_state.search_attempts == spent
    assert session.dungeon_state.trap_beliefs == {PIT: "sprung"}
    assert PIT not in session.dungeon_state.sprung_traps


def test_a_witnessed_reset_shows_at_once_as_in_the_release():
    session = yard(pit=room_trap("enter"))
    spring_pit(session)
    search_all(session)
    assert session.execute(ruling(area="pit")).accepted
    assert area_state(session, "pit") is None
    assert not any(key.endswith(":room_traps") for key in session.dungeon_state.search_attempts)
    assert session.dungeon_state.trap_beliefs == {}


def test_the_re_armed_trap_springs_on_the_next_entry_and_the_belief_catches_up():
    session = yard(pit=room_trap("enter"))
    spring_pit(session)
    session.execute(unseen(area="pit"))
    entered = session.execute(MoveParty(direction=EAST))
    assert sprang(entered)
    assert session.dungeon_state.trap_beliefs == {}
    assert area_state(session, "pit") == "sprung"


def test_a_safe_pass_over_the_re_armed_trap_tells_the_party_nothing():
    for seed in range(1, 200):
        session = yard(seed, pit=room_trap("enter", chance=2))
        place(session, (1, 0))
        if not sprang(session.execute(MoveParty(direction=EAST))):
            continue
        session.execute(MoveParty(direction=WEST))
        session.execute(unseen(area="pit"))
        entered = session.execute(MoveParty(direction=EAST))
        rolls = [event for event in entered.events if getattr(event, "kind", None) == "trap_spring"]
        if len(rolls) == 1 and not rolls[0].passed:
            assert area_state(session, "pit") == "sprung"
            assert session.dungeon_state.trap_beliefs == {PIT: "sprung"}
            return
    raise AssertionError("no seed rolled a spring and then a miss")


def test_a_member_who_has_not_searched_can_find_the_re_armed_trap():
    for seed in range(1, 300):
        session = yard(seed, pit=room_trap("enter"))
        spring_pit(session)
        session.execute(unseen(area="pit"))
        relight(session)
        result = session.execute(Search(character_id=FIGHTER, kind="room_traps"))
        if "exploration.trap.found" in codes(result):
            assert area_state(session, "pit") == "found"
            assert session.dungeon_state.trap_beliefs == {}
            assert not sprang(session.execute(MoveParty(direction=EAST)))
            return
    raise AssertionError("no seed found the trap")


def test_an_unseen_disarm_of_a_resetting_trap_keeps_it_sprung_to_the_players():
    session = yard(pit=room_trap("enter", resets=True))
    spring_pit(session)
    assert area_state(session, "pit") == "sprung"
    session.execute(unseen(area="pit", state="disarmed"))
    assert area_state(session, "pit") == "sprung"
    assert not [e for e in session.execute(MoveParty(direction=EAST)).events if getattr(e, "kind", "") == "trap_spring"]
    assert session.execute(MoveParty(direction=WEST)).accepted
    # The referee now arms it in front of the party: the party learns, forgets it, and gets its searches back.
    assert session.execute(ruling(area="pit")).accepted
    assert area_state(session, "pit") is None and session.dungeon_state.trap_beliefs == {}
    assert sprang(session.execute(MoveParty(direction=EAST)))


def test_an_unseen_change_back_to_what_the_party_believes_drops_the_belief():
    session = yard(pit=room_trap("enter"))
    spring_pit(session)
    session.execute(unseen(area="pit"))
    assert session.execute(unseen(area="pit", state="sprung")).accepted
    assert session.dungeon_state.trap_beliefs == {}
    assert area_state(session, "pit") == "sprung"


def test_a_witnessed_ruling_of_the_true_state_tells_the_party_and_refunds_as_an_arming_does():
    session = yard(pit=room_trap("enter"))
    spring_pit(session)
    search_all(session)
    session.execute(unseen(area="pit"))
    told = session.execute(ruling(area="pit"))
    assert told.accepted and [event.code for event in told.events] == ["session.trap.state_set"]
    assert session.dungeon_state.trap_beliefs == {}
    assert area_state(session, "pit") is None
    assert not any(key.endswith(":room_traps") for key in session.dungeon_state.search_attempts)


def test_a_door_trap_believed_sprung_and_truly_re_armed_springs_on_the_next_opening():
    session = yard(vault=room_trap("open"))
    place(session, (3, 0))
    assert sprang(session.execute(OpenDoor(direction=EAST)))
    assert session.execute(CloseDoor(direction=EAST)).accepted
    session.execute(unseen(area="vault"))
    assert door_state(session) == "sprung"
    assert sprang(session.execute(OpenDoor(direction=EAST)))
    assert session.dungeon_state.trap_beliefs == {} and door_state(session) == "sprung"


# Treasure traps.


@pytest.fixture
def found_chest_seed() -> int:
    return seeds_where(find_chest, 1, chest=chest_trap())[0]


def test_a_found_chest_trap_disarmed_unseen_still_offers_its_removal(found_chest_seed):
    session = yard(found_chest_seed, chest=chest_trap())
    find_chest(session)
    session.execute(unseen(feature="chest", state="disarmed"))
    assert chest_view(session).trap_state == "found"
    assert chest_view(session).remove_trap_rejections[THIEF] == ()


def test_the_masked_removal_makes_the_draw_of_a_real_attempt_and_shows_the_trap_gone(found_chest_seed):
    gentle = Ruleset(failed_trap_removal_springs=False)
    changed, plain = (
        yard(found_chest_seed, gentle, chest=chest_trap()),
        yard(found_chest_seed, gentle, chest=chest_trap()),
    )
    for session in (changed, plain):
        find_chest(session)
    changed.execute(unseen(feature="chest", state="disarmed"))
    masked = changed.execute(RemoveTreasureTrap(character_id=THIEF, feature_id="chest"))
    real = plain.execute(RemoveTreasureTrap(character_id=THIEF, feature_id="chest"))
    assert masked.accepted and real.accepted
    assert streams(changed) == streams(plain)
    assert changed.clock == plain.clock
    assert "exploration.search.nothing" in codes(masked)
    assert changed.dungeon_state.trap_beliefs == {}
    assert chest_view(changed).trap_state == "removed"


def test_opening_a_believed_trapped_chest_whose_trap_is_gone_throws_the_die_and_reads_as_safe(found_chest_seed):
    changed, plain = yard(found_chest_seed, chest=chest_trap(1)), yard(found_chest_seed, chest=chest_trap(1))
    for session in (changed, plain):
        find_chest(session)
    changed.execute(unseen(feature="chest", state="disarmed"))
    opened = changed.execute(TakeTreasure(feature_id="chest"))
    real = plain.execute(TakeTreasure(feature_id="chest"))
    assert "exploration.trap.safe" in codes(opened)
    if not sprang(real):
        assert streams(changed) == streams(plain)


def test_a_chest_trap_believed_removed_and_truly_re_armed_is_refused_as_resolved_and_springs_when_opened(
    found_chest_seed,
):
    session = yard(found_chest_seed, chest=chest_trap())
    find_chest(session)
    session.execute(ruling(feature="chest", state="disarmed"))
    assert chest_view(session).trap_state == "removed"
    session.execute(unseen(feature="chest"))
    assert chest_view(session).trap_state == "removed"
    resolved = (Rejection(code="exploration.trap.already_resolved", params={"feature": "chest"}),)
    assert session.execute(RemoveTreasureTrap(character_id=THIEF, feature_id="chest")).rejections == resolved
    opened = session.execute(TakeTreasure(feature_id="chest"))
    assert sprang(opened)
    assert session.dungeon_state.trap_beliefs == {}
    assert chest_view(session).trap_state == "sprung"


def test_an_inspection_after_an_unseen_re_arm_finds_the_trap_only_for_a_thief_who_has_not_tried(found_chest_seed):
    session = yard(found_chest_seed, chest=chest_trap())
    find_chest(session)
    session.execute(ruling(feature="chest", state="sprung"))
    session.execute(unseen(feature="chest"))
    assert chest_view(session).trap_state == "sprung"
    assert session.dungeon_state.inspect_attempts[CHEST] == [THIEF]
    refused = session.execute(InspectTreasure(character_id=THIEF, feature_id="chest"))
    assert [rejection.code for rejection in refused.rejections] == ["exploration.search.already_tried"]


def test_a_found_pit_sprung_before_the_party_and_re_armed_unseen_springs_on_the_next_entry():
    session = yard(pit=room_trap("enter"))
    place(session, (1, 0))
    assert search_all(session)
    session.execute(ruling(area="pit", state="sprung"))
    session.execute(unseen(area="pit"))
    assert session.dungeon_state.trap_beliefs == {PIT: "sprung"}
    entered = session.execute(MoveParty(direction=EAST))
    assert sprang(entered)
    assert session.dungeon_state.trap_beliefs == {}
    assert area_state(session, "pit") == "sprung"


def _searched_once_seed() -> int:
    """A seed on which the first member's search finds the pit, and a later member's search finds it once re-armed."""

    def finds(session) -> bool:
        place(session, (1, 0))
        relight(session)
        first = session.execute(Search(character_id=FIGHTER, kind="room_traps"))
        if "exploration.trap.found" not in codes(first):
            return False
        session.execute(ruling(area="pit", state="sprung"))
        session.execute(unseen(area="pit"))
        later = session.execute(Search(character_id=THIEF, kind="room_traps"))
        return "exploration.trap.found" in codes(later)

    return seeds_where(finds, 1, pit=room_trap("enter", 1))[0]


def test_a_member_who_has_not_searched_finds_a_found_trap_re_armed_unseen_after_it_sprang():
    seed = _searched_once_seed()
    session = yard(seed, pit=room_trap("enter", 1))
    place(session, (1, 0))
    relight(session)
    session.execute(Search(character_id=FIGHTER, kind="room_traps"))
    session.execute(ruling(area="pit", state="sprung"))
    session.execute(unseen(area="pit"))
    refused = session.execute(Search(character_id=FIGHTER, kind="room_traps"))
    assert [rejection.code for rejection in refused.rejections] == ["exploration.search.already_tried"]
    found = session.execute(Search(character_id=THIEF, kind="room_traps"))
    assert "exploration.trap.found" in codes(found)
    assert session.dungeon_state.trap_beliefs == {}
    assert session.dungeon_state.found_traps.count(PIT) == 1
    assert not sprang(session.execute(MoveParty(direction=EAST)))
    assert area_state(session, "pit") == "found"


def _removed_chest(session) -> bool:
    """The first thief finds the chest's trap and takes it out, so the party has seen it removed."""
    if not find_chest(session):
        return False
    removed = session.execute(RemoveTreasureTrap(character_id=THIEF, feature_id="chest"))
    return "exploration.trap.removed" in codes(removed)


def test_a_thief_who_has_not_tried_finds_a_removed_chest_trap_re_armed_unseen():
    seed = seeds_where(
        lambda session: (
            _removed_chest(session)
            and not session.execute(unseen(feature="chest")).rejections
            and "exploration.trap.found"
            in codes(session.execute(InspectTreasure(character_id=SECOND_THIEF, feature_id="chest")))
        ),
        1,
        chest=chest_trap(),
        roster=TWO_THIEVES,
    )[0]
    session = yard(seed, roster=TWO_THIEVES, chest=chest_trap())
    assert _removed_chest(session)
    session.execute(unseen(feature="chest"))
    assert chest_view(session).trap_state == "removed"
    found = session.execute(InspectTreasure(character_id=SECOND_THIEF, feature_id="chest"))
    assert "exploration.trap.found" in codes(found)
    assert session.dungeon_state.trap_beliefs == {}
    assert chest_view(session).trap_state == "found"
    # The party now knows the trap is armed again, so the first thief's removal attempt comes back.
    assert chest_view(session).remove_trap_rejections[THIEF] == ()
    assert session.dungeon_state.found_traps.count(CHEST) == 1


def _ruled_removed_chest(session) -> bool:
    """The thief finds the chest's trap, and the referee disarms it in front of the party."""
    return find_chest(session) and session.execute(ruling(feature="chest", state="disarmed")).accepted


def test_opening_a_chest_believed_removed_whose_trap_was_re_armed_shows_no_safe_pass():
    """An armed trap the party believes gone that doesn't spring shows the players nothing, as an unknown one."""
    for seed in range(1, 40):
        session = yard(seed, roster=TWO_THIEVES, chest=chest_trap(1))
        if not _ruled_removed_chest(session):
            continue
        session.execute(unseen(feature="chest"))
        opened = session.execute(TakeTreasure(feature_id="chest"))
        if sprang(opened):
            continue
        assert "exploration.trap.safe" not in codes(opened)
        assert session.dungeon_state.trap_beliefs == {CHEST: "removed"}
        return
    raise AssertionError("no seed reached a pass over the re-armed trap")


# Saves.


def test_a_belief_survives_a_save_and_plays_on():
    session = yard(pit=room_trap("enter"))
    spring_pit(session)
    session.execute(unseen(area="pit"))
    loaded = reloaded(session)
    assert loaded.dungeon_state.trap_beliefs == {PIT: "sprung"}
    assert player_view(loaded) == player_view(session)
    assert sprang(loaded.execute(MoveParty(direction=EAST)))


SAVES = Path(__file__).parent / "saves"


def test_a_save_from_the_release_before_loads_and_takes_an_unseen_reset():
    """`sprung_pit_2.18.0.json` was written by `origin/main` at the 2.18.0 release commit, whose stamp reads 2.17.0.

    The party sprang the pit and every member searched the cell beside it.
    """
    session = load_game(json.loads((SAVES / "sprung_pit_2.18.0.json").read_text()))
    assert session.dungeon_state.trap_beliefs == {}
    assert area_state(session, "pit") == "sprung"
    spent = dict(session.dungeon_state.search_attempts)
    assert session.execute(unseen(area="pit")).accepted
    assert area_state(session, "pit") == "sprung"
    assert session.dungeon_state.search_attempts == spent
    assert sprang(session.execute(MoveParty(direction=EAST)))
    assert session.dungeon_state.trap_beliefs == {}


def test_a_save_with_no_beliefs_loads_with_none():
    session = yard(pit=room_trap("enter"))
    spring_pit(session)
    document = json.loads(json.dumps(save_game(session)))
    document["payload"]["dungeon_state"].pop("trap_beliefs")
    assert load_game(document).dungeon_state.trap_beliefs == {}


def test_a_save_whose_belief_names_no_trap_or_holds_another_value_is_refused():
    session = yard(pit=room_trap("enter"))
    spring_pit(session)
    session.execute(unseen(area="pit"))
    document = json.loads(json.dumps(save_game(session)))
    beliefs = document["payload"]["dungeon_state"]["trap_beliefs"]
    beliefs["yard:1:store"] = "found"
    with pytest.raises(ContentValidationError, match="trap_beliefs key 'yard:1:store' names no trap"):
        load_game(document)
    del beliefs["yard:1:store"]
    beliefs[PIT] = "armed"
    with pytest.raises(ContentValidationError):
        load_game(document)


def test_a_save_that_holds_a_belief_about_a_trap_the_party_never_knew_of_is_refused():
    """A referee's ruling on a trap the party doesn't know of puts it in `unnoticed_traps` and leaves no belief."""
    session = yard(pit=room_trap("enter", 1))
    session.execute(unseen(area="pit", state="disarmed"))
    assert session.dungeon_state.unnoticed_traps == [PIT] and session.dungeon_state.trap_beliefs == {}
    document = json.loads(json.dumps(save_game(session)))
    load_game(document)
    document["payload"]["dungeon_state"]["trap_beliefs"] = {PIT: "found"}
    with pytest.raises(ContentValidationError, match="trap_beliefs key 'yard:1:pit' names a trap in unnoticed_traps"):
        load_game(document)


# Pairs of worlds.

MOVES = (EAST, WEST, NORTH, SOUTH)


def random_steps(rng: random.Random, count: int) -> list:
    pool = [
        *(MoveParty(direction=direction) for direction in MOVES),
        *(Search(character_id=f"character-000{n}", kind="room_traps") for n in range(1, 5)),
        InspectTreasure(character_id=THIEF, feature_id="chest"),
        RemoveTreasureTrap(character_id=THIEF, feature_id="chest"),
        TakeTreasure(feature_id="chest"),
        OpenDoor(direction=EAST),
        CloseDoor(direction=EAST),
        LightSource(character_id=FIGHTER, item_id="torch"),
    ]
    return [rng.choice(pool) for _ in range(count)]


def meets(trap_ref: str):
    """Whether a command met the trap in either world: a die for it, an event about it, or a roll at its cache."""

    def met(*results) -> bool:
        for result in results:
            for event in result.events:
                if isinstance(event, TrapEvent):
                    return True
                if isinstance(event, DetectionRolledEvent) and event.kind in ("trap_spring", "treasure_traps"):
                    return True
                if getattr(event, "kind", None) == "treasure_traps":
                    return True
        return False

    return met


def pair_outcomes(make, setup, change, trap_ref: str, seeds, *, other=None, steps: int = 24) -> dict[str, int]:
    """Run the pair on each seed: `change` in the first world, `other` (or nothing) in the second. Tally the stops."""
    tally: dict[str, int] = {}
    for seed in seeds:
        first, second = make(seed), make(seed)
        if not (setup(first) and setup(second)):
            continue
        assert first.execute(change).accepted
        if other is not None:
            assert second.execute(other).accepted
        rng = random.Random(seed)
        outcome = run_pair(first, second, random_steps(rng, steps), meets=meets(trap_ref), check_reload=seed % 4 == 0)
        key = outcome.stopped_at or "identical to the end"
        tally[key] = tally.get(key, 0) + 1
    return tally


def _sprung_pit(session) -> bool:
    place(session, (1, 0))
    sprung = sprang(session.execute(MoveParty(direction=EAST)))
    session.execute(MoveParty(direction=WEST))
    return sprung


def _found_pit(session) -> bool:
    place(session, (1, 0))
    return search_all(session)


def _sprung_vault(session) -> bool:
    place(session, (3, 0))
    sprung = sprang(session.execute(OpenDoor(direction=EAST)))
    session.execute(CloseDoor(direction=EAST))
    return sprung


def _found_chest(session) -> bool:
    return find_chest(session)


def _found_then_sprung_pit(session) -> bool:
    if not _found_pit(session):
        return False
    return session.execute(ruling(area="pit", state="sprung")).accepted


PAIRS = {
    "pit sprung, re-armed unseen": (dict(pit=room_trap("enter", 2)), _sprung_pit, unseen(area="pit"), PIT),
    "pit sprung, disarmed unseen": (
        dict(pit=room_trap("enter", 2)),
        _sprung_pit,
        unseen(area="pit", state="disarmed"),
        PIT,
    ),
    "resetting pit seen, disarmed unseen": (
        dict(pit=room_trap("enter", 2, resets=True)),
        _sprung_pit,
        unseen(area="pit", state="disarmed"),
        PIT,
    ),
    "pit found, sprung unseen": (dict(pit=room_trap("enter", 2)), _found_pit, unseen(area="pit", state="sprung"), PIT),
    "pit found, disarmed unseen": (
        dict(pit=room_trap("enter", 2)),
        _found_pit,
        unseen(area="pit", state="disarmed"),
        PIT,
    ),
    "vault sprung, re-armed unseen": (dict(vault=room_trap("open", 3)), _sprung_vault, unseen(area="vault"), VAULT),
    "chest found, disarmed unseen": (
        dict(chest=chest_trap(2)),
        _found_chest,
        unseen(feature="chest", state="disarmed"),
        CHEST,
    ),
    "pit found, sprung by a ruling, re-armed unseen": (
        dict(pit=room_trap("enter", 2)),
        _found_then_sprung_pit,
        unseen(area="pit"),
        PIT,
    ),
    "chest found and removed, re-armed unseen": (
        dict(chest=chest_trap(2)),
        _ruled_removed_chest,
        unseen(feature="chest"),
        CHEST,
    ),
    "chest found, sprung unseen": (
        dict(chest=chest_trap(2)),
        _found_chest,
        unseen(feature="chest", state="sprung"),
        CHEST,
    ),
}


@pytest.mark.parametrize("name", list(PAIRS))
def test_an_unseen_change_is_invisible_until_the_party_meets_the_trap(name):
    traps, setup, change, trap_ref = PAIRS[name]
    tally = pair_outcomes(lambda seed: yard(seed, **traps), setup, change, trap_ref, range(1, 25))
    assert sum(tally.values()) > 0, "no seed reached the setup"


@pytest.mark.parametrize("state", ["disarmed", "sprung"])
def test_an_unwitnessed_and_a_witnessed_ruling_on_a_trap_the_party_does_not_know_are_alike(state):
    for traps, area, feature, ref in (
        (dict(pit=room_trap("enter", 2)), "pit", None, PIT),
        (dict(vault=room_trap("open", 2)), "vault", None, VAULT),
        (dict(chest=chest_trap(2)), None, "chest", CHEST),
    ):
        tally = pair_outcomes(
            lambda seed, traps=traps: yard(seed, **traps),
            lambda session: True,
            unseen(area=area, feature=feature, state=state),
            ref,
            range(1, 13),
            other=ruling(area=area, feature=feature, state=state),
        )
        assert tally.get("identical to the end", 0) + sum(n for key, n in tally.items() if "meet" in key) > 0


def test_a_belief_record_and_its_absence_read_the_same_at_every_cell_the_refund_would_reach():
    """Which search attempts an unseen re-arm keeps is the whole map of attempts, so it can't show the room's cells."""
    session = yard(pit=room_trap("enter"))
    spring_pit(session)
    search_all(session)
    kept = dict(session.dungeon_state.search_attempts)
    session.execute(unseen(area="pit"))
    assert session.dungeon_state.search_attempts == kept
    assert cell_ref("yard", 1, (1, 0)) + ":room_traps" in kept

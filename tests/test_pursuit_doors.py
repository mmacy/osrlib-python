"""A party that flees through a door shuts it, and each chase round reads it (issue #569).

The OSE SRD's Monsters and Doors rule: "Monsters that live in the dungeon can usually open doors (even stuck doors),
unless they are blocked, magically closed, or wedged shut with spikes." The contract these tests pin:

- `Evade.through` names an open door on a side of the party's cell. The party runs through it and shuts it.
- `Evade.spike` wedges it shut too. The party spends the chase's first round at the door, and a pursuer that reaches
  it in that round catches the party before the spike goes in.
- A shut door that is wedged, wizard-locked, or held stops every pursuer: `encounter.pursuit.blocked`, outcome
  `"escaped"`. A plain or stuck shut door costs the pursuers nothing, and they leave it open.
- A party that gets away ends on the cell beyond the door, and its arrival there is a step's arrival: the reveal, the
  area entry, the area's trap, and the area's own encounter.
- An `Evade` without `through` plays as before.

The corridor runs west to east along y0. Cells (0, 0) to (3, 0) are a corridor, a door on (3, 0)'s east side leads
into the lair, (4, 0) and (5, 0), and an open edge leads on to (6, 0). The stock party runs at 120' a round, as orcs
do, so a chase against orcs keeps its gap. Goblins run at 60', so the party outruns them.
"""

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_party
from osrlib.core.events import Visibility
from osrlib.core.tables import ReactionResult
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    EngageBattle,
    EnterDungeon,
    Evade,
    GrantItem,
    LightSource,
    MoveParty,
    OpenDoor,
    SessionMode,
    SetDoorState,
    Wait,
)
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    KeyedEncounter,
    KeyedMonster,
    LevelSpec,
    TrapEffect,
    TrapSpec,
    edge_key,
    edge_ref,
)
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game, save_game

EAST = Direction.EAST
WEST = Direction.WEST
DOOR = {"dungeon_id": "hall", "level_number": 1, "x": 3, "y": 0, "direction": EAST}
"""The door on (3, 0)'s east side, for `SetDoorState`."""


def build_hall(*, lair: KeyedEncounter | None = None, lair_trap: TrapSpec | None = None, stuck: bool = False):
    edges: dict[str, Edge] = {}
    for x in (0, 1, 2, 4, 5):
        edges[edge_key((x, 0), EAST)] = Edge(kind=EdgeKind.OPEN)
    edges[edge_key((3, 0), EAST)] = Edge(kind=EdgeKind.DOOR, door=DoorSpec(stuck=stuck))
    areas = ()
    if lair is not None or lair_trap is not None:
        areas = (AreaSpec(id="lair", name="Lair", cells=((4, 0), (5, 0)), encounter=lair, trap=lair_trap),)
    level = LevelSpec(number=1, width=7, height=1, entrance=(0, 0), edges=edges, areas=areas)
    hall = DungeonSpec(id="hall", name="Hall", levels=(level,))
    return Adventure(name="Doors", town=TownSpec(name="Startingdale", travel_turns={"hall": 1}), dungeons=(hall,))


def at_the_door(seed: int = 7, *, spikes: bool = True, **hall_fields) -> GameSession:
    """Walk to (3, 0) with a torch lit and spikes carried, and open the east door without stepping through."""
    session = GameSession.new(build_party(), build_hall(**hall_fields), seed=seed)
    session.execute(GrantItem(character_id="character-0001", item_id="torch", quantity=6))
    session.execute(GrantItem(character_id="character-0001", item_id="tinder_box"))
    if spikes:
        session.execute(GrantItem(character_id="character-0002", item_id="iron_spikes"))
    assert session.execute(EnterDungeon(dungeon_id="hall")).accepted
    for _ in range(20):
        lit = session.execute(LightSource(character_id="character-0001", item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lit.events):
            break
    for _ in range(3):
        assert session.execute(MoveParty(direction=EAST)).accepted
    if hall_fields.get("stuck"):
        assert session.execute(SetDoorState(**DOOR, open=True)).accepted
    else:
        assert session.execute(OpenDoor(direction=EAST)).accepted
    return session


def meet(session: GameSession, template_id: str = "orc", count: int = 2, distance: int = 150) -> None:
    encounter_module.start_encounter(
        session,
        groups=[(template_id, session.spawn(template_id, count))],
        kind="spawned",
        distance_feet=distance,
        pinned_stance=ReactionResult.HOSTILE,
        party_aware=True,
    )


def codes(result) -> list[str]:
    return [event.code for event in result.events]


def _door_state(session: GameSession):
    return session.dungeon_state.door(edge_ref("hall", 1, (3, 0), EAST))


def test_a_spiked_door_stops_every_pursuer_and_the_party_ends_beyond_it():
    session = at_the_door()
    meet(session)
    first = session.execute(Evade(through=EAST, spike=True))
    assert first.accepted
    assert codes(first)[:2] == ["exploration.door.closed", "encounter.evasion.pursuit"]
    assert codes(first)[-3:] == ["encounter.pursuit.round", "exploration.item.consumed", "exploration.door.wedged"]
    assert session.encounter.pursuit.gap_feet == 30, "the party stood at the door while the orcs ran 120'"
    assert _door_state(session).wedged and not _door_state(session).open
    second = session.execute(Wait())
    assert "encounter.pursuit.blocked" in codes(second)
    assert "encounter.pursuit.distracted" not in codes(second)
    assert session.encounter is None
    ended = next(event for event in second.events if event.code == "encounter.ended")
    assert ended.outcome == "escaped"
    assert session.dungeon_state.location.position == (4, 0)
    assert session.dungeon_state.location.facing is EAST
    assert session.dungeon_state.is_explored("hall", 1, (4, 0))
    assert not any(event.code == "encounter.exhaustion.gained" for event in second.events)


def test_a_pursuer_that_reaches_the_door_in_the_wedging_round_catches_the_party_and_no_spike_is_used():
    session = at_the_door()
    meet(session, distance=100)
    result = session.execute(Evade(through=EAST, spike=True))
    assert "encounter.pursuit.caught" in codes(result)
    assert "exploration.item.consumed" not in codes(result)
    assert session.mode is SessionMode.BATTLE
    assert session.encounter.fled_through is None
    assert not _door_state(session).wedged
    assert session.dungeon_state.location.position == (3, 0)


def test_a_plain_shut_door_costs_the_pursuers_nothing_and_they_leave_it_open():
    session = at_the_door()
    meet(session, distance=60)
    result = session.execute(Evade(through=EAST))
    opened = [event for event in result.events if event.code == "exploration.door.opened"]
    assert len(opened) == 1 and opened[0].visibility is Visibility.REFEREE
    assert codes(result)[-1] == "encounter.pursuit.round"
    assert session.encounter.pursuit.gap_feet == 60
    assert _door_state(session).open


def test_a_stuck_door_costs_the_pursuers_nothing():
    session = at_the_door(stuck=True)
    meet(session, distance=60)
    result = session.execute(Evade(through=EAST))
    assert codes(result)[-1] == "encounter.pursuit.round"
    assert session.encounter.pursuit.gap_feet == 60
    assert _door_state(session).open


@pytest.mark.parametrize("magic", [{"wizard_lock_level": 3}, {"held_turns": 3, "hold_caster_level": 1}])
def test_a_magically_closed_door_stops_every_pursuer_at_once(magic):
    session = at_the_door()
    assert session.execute(SetDoorState(**DOOR, **magic)).accepted
    meet(session, distance=60)
    result = session.execute(Evade(through=EAST))
    assert "encounter.pursuit.blocked" in codes(result)
    assert session.encounter is None
    assert session.dungeon_state.location.position == (4, 0)


def test_the_blocked_event_says_nothing_about_the_groups():
    session = at_the_door()
    meet(session)
    session.execute(Evade(through=EAST, spike=True))
    blocked = next(event for event in session.execute(Wait()).events if event.code == "encounter.pursuit.blocked")
    assert blocked.visibility is Visibility.PLAYER
    assert (blocked.round, blocked.gap_feet) == (2, 30)
    assert not {"group_id", "group_ids", "hit_dice", "monster_id"} & set(blocked.model_dump())


def test_a_party_that_outruns_its_pursuers_still_goes_through_the_door_and_uses_no_spike():
    session = at_the_door()
    meet(session, "goblin", distance=60)
    result = session.execute(Evade(through=EAST, spike=True))
    assert "encounter.evasion.succeeded" in codes(result)
    assert "exploration.item.consumed" not in codes(result)
    assert session.dungeon_state.location.position == (4, 0)
    assert not _door_state(session).open and not _door_state(session).wedged


def test_the_flight_arrives_as_a_step_does_and_can_meet_the_next_areas_monsters():
    trap = TrapSpec(kind="room", trigger="enter", effect=TrapEffect(fall_feet=10), chance_in_six=6)
    lair = KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=2),))
    session = at_the_door(lair=lair, lair_trap=trap)
    assert not session.dungeon_state.is_explored("hall", 1, (4, 0))
    meet(session)
    session.execute(Evade(through=EAST, spike=True))
    result = session.execute(Wait())
    order = codes(result)
    assert order.index("encounter.pursuit.blocked") < order.index("encounter.ended")
    assert order.index("encounter.ended") < order.index("exploration.party.moved")
    assert any(event.event_type == "location_entered" for event in result.events)
    assert any("trap" in code for code in order), order
    assert "encounter.started" in order
    assert session.dungeon_state.is_explored("hall", 1, (4, 0))
    assert session.mode is SessionMode.ENCOUNTER
    assert session.encounter.area_ref is not None and session.encounter.area_ref.endswith("lair")
    assert session.encounter.entered_from == (3, 0)


def test_turning_to_fight_forgets_the_door():
    session = at_the_door()
    meet(session, distance=60)
    session.execute(Evade(through=EAST))
    assert session.encounter.fled_through is EAST
    assert session.execute(EngageBattle()).accepted
    assert session.encounter.fled_through is None


@pytest.mark.parametrize(
    ("prepare", "command", "code"),
    [
        (None, Evade(through=WEST), "exploration.door.no_door"),
        ("shut", Evade(through=EAST), "encounter.evade.door_shut"),
        ("wedged", Evade(through=EAST), "exploration.door.wedged"),
        ("no_spikes", Evade(through=EAST, spike=True), "exploration.door.no_spike"),
    ],
)
def test_a_refused_flight_through_a_door_changes_nothing(prepare, command, code):
    session = at_the_door(spikes=prepare != "no_spikes")
    if prepare == "shut":
        assert session.execute(SetDoorState(**DOOR, open=False)).accepted
    if prepare == "wedged":
        assert session.execute(SetDoorState(**DOOR, wedged=True)).accepted
    meet(session)
    before = save_game(session)
    result = session.execute(command)
    assert [rejection.code for rejection in result.rejections] == [code]
    assert save_game(session) == before
    assert session.view(Visibility.PLAYER).encounter is not None


def test_a_spike_without_a_door_fails_validation():
    with pytest.raises(ValidationError):
        Evade(spike=True)


def test_a_chase_through_a_door_saved_and_loaded_plays_on_the_same():
    def play(reload: bool):
        session = at_the_door()
        meet(session)
        session.execute(Evade(through=EAST, spike=True))
        if reload:
            session = load_game(save_game(session))
            assert session.encounter.fled_through is EAST
        return codes(session.execute(Wait())), save_game(session)

    straight, reloaded = play(False), play(True)
    assert straight[0] == reloaded[0]


def test_an_encounter_saved_without_the_door_loads_with_none():
    session = at_the_door()
    meet(session, distance=60)
    session.execute(Evade())
    saved = save_game(session)
    encounter = saved["payload"]["encounter"]
    assert encounter["fled_through"] is None
    del encounter["fled_through"]
    restored = load_game(saved)
    assert restored.encounter.fled_through is None
    assert codes(restored.execute(Wait())) == codes(session.execute(Wait()))

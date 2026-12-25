"""A party that flees through a door shuts it, and each chase round reads it (issues #569 and #649).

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
- `Evade.door_spell` casts *hold portal* or *wizard lock* on the door at the end of the chase's first round, which
  the party spends at the door. The *hold portal* duration is the only new draw.
- A pursuer with at least 3 Hit Dice more than the hold's caster breaks the hold: every pursuer spends the round at the
  door, and only a referee event says so. NPC adventurers with a magic-user 3 or more levels above a wizard lock's
  caster pass the lock.

The corridor runs west to east along y0. Cells (0, 0) to (3, 0) are a corridor, a door on (3, 0)'s east side leads
into the lair, (4, 0) and (5, 0), and an open edge leads on to (6, 0). A side passage runs 150' south from (3, 0) to
(3, 15), so a group can open an encounter up to 150' from the party at the door. The stock party runs at 120' a round,
as orcs do, so a chase against orcs keeps its gap. Goblins run at 60', so the party outruns them.
"""

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_party
from osrlib.core.dice import roll
from osrlib.core.effects import EFFECTS_STREAM
from osrlib.core.events import SpellCastEvent, Visibility
from osrlib.core.rng import RngStream
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MemorizedSpell
from osrlib.core.tables import ReactionResult
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    CloseDoor,
    EndEncounter,
    EngageBattle,
    EnterDungeon,
    Evade,
    GrantItem,
    LightSource,
    MoveParty,
    OpenDoor,
    PrepareSpells,
    Rest,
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
CASTER = "character-0004"
"""Elara, the stock party's magic-user."""
DOOR_SPELLS = ("hold_portal", "wizard_lock")
SIDE_PASSAGE_CELLS = 15
"""The side passage runs 150' south from (3, 0), so the party at the door sees a group 150' away."""


def build_hall(
    *, lair: KeyedEncounter | None = None, lair_trap: TrapSpec | None = None, stuck: bool = False, spells=()
):
    edges: dict[str, Edge] = {}
    for x in (0, 1, 2, 4, 5):
        edges[edge_key((x, 0), EAST)] = Edge(kind=EdgeKind.OPEN)
    edges[edge_key((3, 0), EAST)] = Edge(kind=EdgeKind.DOOR, door=DoorSpec(stuck=stuck))
    for y in range(SIDE_PASSAGE_CELLS):
        edges[edge_key((3, y), Direction.SOUTH)] = Edge(kind=EdgeKind.OPEN)
    areas = ()
    if lair is not None or lair_trap is not None:
        areas = (AreaSpec(id="lair", name="Lair", cells=((4, 0), (5, 0)), encounter=lair, trap=lair_trap),)
    level = LevelSpec(number=1, width=7, height=SIDE_PASSAGE_CELLS + 1, entrance=(0, 0), edges=edges, areas=areas)
    hall = DungeonSpec(id="hall", name="Hall", levels=(level,))
    return Adventure(
        name="Doors",
        town=TownSpec(name="Startingdale", travel_turns={"hall": 1}),
        dungeons=(hall,),
        spells=tuple(spells),
    )


def at_the_door(
    seed: int = 7,
    *,
    spikes: bool = True,
    caster_level: int | None = None,
    prepared=DOOR_SPELLS,
    book=DOOR_SPELLS,
    ruleset: Ruleset | None = None,
    **hall_fields,
) -> GameSession:
    """Walk to (3, 0) with a torch lit and spikes carried, and open the east door without stepping through.

    With `caster_level`, Elara, `character-0004`, is a magic-user of that level with `book` in her spell book, who has
    `prepared` memorized.
    """
    party = build_party()
    if caster_level is not None:
        party.members[3] = party.members[3].model_copy(update={"level": caster_level, "spell_book": book})
    session = GameSession.new(party, build_hall(**hall_fields), seed=seed, ruleset=ruleset)
    if caster_level is not None and prepared:
        assert session.execute(Rest(kind="night")).accepted
        selections = tuple(MemorizedSpell(spell_id=spell_id) for spell_id in prepared)
        assert session.execute(PrepareSpells(character_id=CASTER, selections=selections)).accepted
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
    assert len(opened) == 1 and opened[0].visibility is Visibility.PLAYER
    assert codes(result)[-1] == "encounter.pursuit.round"
    assert session.encounter.pursuit.gap_feet == 60
    assert _door_state(session).open


def _step_away_from_the_door(session: GameSession) -> list[str]:
    """Step west twice, out of the door's two cells, and return the codes of both steps."""
    steps = [session.execute(MoveParty(direction=WEST)) for _ in range(2)]
    assert all(step.accepted for step in steps)
    return [code for step in steps for code in codes(step)]


def test_a_door_a_pursuer_opens_stays_open_when_the_party_had_opened_it_first():
    session = at_the_door()
    assert _door_state(session).opened_by_party
    meet(session, distance=60)
    session.execute(Evade(through=EAST))
    assert _door_state(session).open
    assert session.execute(EndEncounter(outcome="departed")).accepted
    assert "exploration.door.swung_shut" not in _step_away_from_the_door(session)
    assert _door_state(session).open and not _door_state(session).opened_by_party


def test_a_hold_a_pursuer_breaks_leaves_the_door_open_when_the_party_had_opened_it_first():
    session = at_the_door(caster_level=3)
    meet(session, "hellhound_6", count=1)
    session.execute(Evade(through=EAST, door_spell="hold_portal", caster_id=CASTER))
    session.execute(Wait())
    assert _door_state(session).open
    assert session.execute(EndEncounter(outcome="departed")).accepted
    assert "exploration.door.swung_shut" not in _step_away_from_the_door(session)
    assert _door_state(session).open and not _door_state(session).opened_by_party


def test_a_door_the_party_opens_again_after_a_pursuer_opened_it_swings_shut():
    session = at_the_door()
    meet(session, distance=60)
    session.execute(Evade(through=EAST))
    assert session.execute(EndEncounter(outcome="departed")).accepted
    assert session.execute(CloseDoor(direction=EAST)).accepted
    assert session.execute(OpenDoor(direction=EAST)).accepted
    assert _door_state(session).opened_by_party
    assert "exploration.door.swung_shut" in _step_away_from_the_door(session)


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
    encounter = saved["payload"]["run"]["encounter"]
    assert encounter["fled_through"] is None
    del encounter["fled_through"]
    restored = load_game(saved)
    assert restored.encounter.fled_through is None
    assert codes(restored.execute(Wait())) == codes(session.execute(Wait()))


# Door spells cast as the party flees (issue #649). The OSE SRD's Hold Portal page: "Creatures with at least 3 Hit
# Dice more than the caster can open the held portal with one round of effort." Its Wizard Lock page: "Magic-using
# characters 3 or more levels higher than the caster of wizard lock may pass."


def memorized(session: GameSession, spell_id: str) -> int:
    return sum(1 for copy in session.member(CASTER).memorized_spells if copy.spell_id == spell_id)


def player_events(result):
    return [event for event in result.events if event.visibility is Visibility.PLAYER]


@pytest.mark.parametrize(("spell_id", "code"), [("hold_portal", "held"), ("wizard_lock", "wizard_locked")])
def test_a_door_spell_cast_as_the_party_flees_stops_every_pursuer(spell_id, code):
    session = at_the_door(caster_level=3)
    meet(session)
    first = session.execute(Evade(through=EAST, door_spell=spell_id, caster_id=CASTER))
    assert first.accepted, first.rejections
    order = codes(first)
    assert order[:2] == ["exploration.door.closed", "encounter.evasion.pursuit"]
    assert order.index("encounter.pursuit.round") < order.index(f"exploration.door.{code}")
    cast = next(event for event in first.events if isinstance(event, SpellCastEvent))
    assert (cast.caster_id, cast.spell_id) == (CASTER, spell_id)
    assert session.encounter.pursuit.gap_feet == 30, "the party stood at the door while the orcs ran 120'"
    assert memorized(session, spell_id) == 0
    second = session.execute(Wait())
    assert "encounter.pursuit.blocked" in codes(second)
    assert session.encounter is None
    assert session.dungeon_state.location.position == (4, 0)


def test_a_spike_and_a_spell_both_go_in_at_the_end_of_the_round():
    session = at_the_door(caster_level=3)
    meet(session)
    result = session.execute(Evade(through=EAST, spike=True, door_spell="hold_portal", caster_id=CASTER))
    assert codes(result)[-4:-2] == ["exploration.item.consumed", "exploration.door.wedged"]
    assert codes(result)[-1] == "exploration.door.held"
    assert _door_state(session).wedged and _door_state(session).held_until_round is not None


def test_a_pursuer_that_reaches_the_door_in_the_casting_round_catches_the_party_and_nothing_is_cast():
    def evade(command):
        session = at_the_door(caster_level=3)
        meet(session, distance=100)
        return session, session.execute(command)

    cast_session, result = evade(Evade(through=EAST, door_spell="hold_portal", caster_id=CASTER))
    spike_session, _ = evade(Evade(through=EAST, spike=True))
    assert "encounter.pursuit.caught" in codes(result)
    assert not any(isinstance(event, SpellCastEvent) for event in result.events)
    assert memorized(cast_session, "hold_portal") == 1
    assert _door_state(cast_session).held_until_round is None
    assert cast_session.streams.export_states() == spike_session.streams.export_states()


def test_the_hold_portal_duration_is_the_only_new_draw():
    def evade(**spell):
        session = at_the_door(caster_level=3)
        meet(session)
        result = session.execute(Evade(through=EAST, spike=True, **spell))
        assert result.accepted, result.rejections
        # A stream comes into being, at its seed's start, the first time a roll asks for it, so the comparison
        # makes every stream it reads.
        for name in ("magic", EFFECTS_STREAM):
            session.streams.get(name)
        return session

    plain = evade().streams.export_states()
    locked = evade(door_spell="wizard_lock", caster_id=CASTER).streams.export_states()
    held = evade(door_spell="hold_portal", caster_id=CASTER).streams.export_states()
    assert locked == plain, "a wizard lock draws nothing"
    expected = RngStream.restore(plain[EFFECTS_STREAM])
    roll("2d6", expected)
    assert held[EFFECTS_STREAM] == expected.export_state()
    assert {key: state for key, state in held.items() if key != EFFECTS_STREAM} == {
        key: state for key, state in plain.items() if key != EFFECTS_STREAM
    }


@pytest.mark.parametrize(("hit_dice", "breaks"), [(6, True), (5, False)])
def test_a_pursuer_three_hit_dice_above_the_caster_breaks_the_hold(hit_dice, breaks):
    session = at_the_door(caster_level=3)
    meet(session, f"hellhound_{hit_dice}", count=1)
    session.execute(Evade(through=EAST, door_spell="hold_portal", caster_id=CASTER))
    result = session.execute(Wait())
    if not breaks:
        assert "encounter.pursuit.blocked" in codes(result)
        return
    assert session.encounter is not None and session.encounter.pursuit is not None
    assert session.encounter.pursuit.gap_feet == 150, "the hellhound spent the round at the door"
    assert session.encounter.groups[0].distance_feet == 150
    broken = next(event for event in result.events if event.code == "exploration.door.hold_broken")
    assert broken.visibility is Visibility.REFEREE
    assert broken.character_id == session.encounter.groups[0].monster_ids[0]
    state = _door_state(session)
    assert state.open and state.held_until_round is None and not state.known_held
    seen = player_events(result)
    assert [
        (event.code, getattr(event, "character_id", None)) for event in seen if event.event_type in ("door", "pursuit")
    ] == [
        ("exploration.door.opened", None),
        ("encounter.pursuit.round", None),
    ]
    for event in seen:
        assert not {"group_id", "group_ids", "hit_dice", "monster_id"} & set(event.model_dump())
    after = session.execute(Wait())
    assert "exploration.door.opened" not in codes(after), "the door stands open, so the next round reads nothing"


def test_a_referee_hold_breaks_by_its_own_caster_level():
    session = at_the_door()
    assert session.execute(SetDoorState(**DOOR, held_turns=3, hold_caster_level=1)).accepted
    session.execute(SetDoorState(**DOOR, open=True))
    meet(session, "hellhound_4", count=1, distance=60)
    result = session.execute(Evade(through=EAST))
    assert "exploration.door.hold_broken" in codes(result)
    assert session.encounter.pursuit.gap_feet == 180


def test_a_chase_behind_a_held_door_saved_and_loaded_plays_on_the_same():
    def play(reload: bool):
        session = at_the_door(caster_level=3)
        meet(session, "hellhound_6", count=1)
        session.execute(Evade(through=EAST, door_spell="hold_portal", caster_id=CASTER))
        if reload:
            session = load_game(save_game(session))
        return codes(session.execute(Wait())), save_game(session)["payload"]["adventure_state"]["dungeon"]

    straight = play(False)
    assert "exploration.door.hold_broken" in straight[0]
    assert straight == play(True)


def _npc_chase(lock_offset: int) -> tuple[GameSession, object]:
    """A hostile NPC party in a chase behind a wizard-locked door, the lock `lock_offset` levels below its best
    magic-user. The party wears plate mail, so the NPCs keep pace with it."""
    from osrlib.core.spells import caster_profile
    from osrlib.crawl.commands import EquipItem, SpawnNpcParty

    for seed in range(40):
        session = at_the_door(seed)
        assert session.execute(GrantItem(character_id="character-0001", item_id="plate_mail")).accepted
        assert session.execute(EquipItem(character_id="character-0001", item_id="plate_mail")).accepted
        session.execute(SpawnNpcParty(party_kind="expert", count_fixed=4, distance_feet=150))
        if session.mode is not SessionMode.ENCOUNTER or session.encounter.stance != "hostile":
            continue
        npcs = [session.combatant(i) for i in session.encounter.groups[0].monster_ids]
        levels = [npc.level for npc in npcs if (p := caster_profile(npc.definition)) and p.kind == "arcane"]
        if not levels or max(levels) - lock_offset < 1:
            continue
        assert session.execute(SetDoorState(**DOOR, wizard_lock_level=max(levels) - lock_offset)).accepted
        assert session.execute(SetDoorState(**DOOR, open=True)).accepted
        return session, session.execute(Evade(through=EAST))
    raise AssertionError("no seed gave a hostile NPC party with a magic-user")


def test_npc_adventurers_with_a_magic_user_three_levels_above_the_lock_pass_it():
    session, result = _npc_chase(3)
    assert result.accepted, result.rejections
    assert "encounter.evasion.pursuit" in codes(result), codes(result)
    assert "encounter.pursuit.blocked" not in codes(result)
    opened = next(event for event in result.events if event.code == "exploration.door.opened")
    assert opened.visibility is Visibility.PLAYER
    assert _door_state(session).open and _door_state(session).wizard_lock_level is not None


def test_npc_adventurers_whose_magic_user_is_two_levels_above_the_lock_are_stopped():
    _, result = _npc_chase(2)
    assert "encounter.pursuit.blocked" in codes(result), codes(result)


@pytest.mark.parametrize(
    "fields",
    [
        {"door_spell": "hold_portal", "caster_id": CASTER},
        {"through": EAST, "door_spell": "hold_portal"},
        {"through": EAST, "caster_id": CASTER},
        {"caster_id": CASTER},
    ],
)
def test_a_door_spell_field_without_its_partners_fails_validation(fields):
    with pytest.raises(ValidationError):
        Evade(**fields)


@pytest.mark.parametrize(
    ("caster_level", "prepared", "command", "code"),
    [
        (
            3,
            DOOR_SPELLS,
            Evade(through=EAST, door_spell="hold_portal", caster_id="character-0099"),
            "session.command.unknown_member",
        ),
        (
            3,
            ("hold_portal",),
            Evade(through=EAST, door_spell="wizard_lock", caster_id=CASTER),
            "magic.cast.not_memorized",
        ),
        (
            None,
            (),
            Evade(through=EAST, door_spell="hold_portal", caster_id="character-0001"),
            "magic.cast.not_memorized",
        ),
        (3, DOOR_SPELLS, Evade(through=WEST, door_spell="hold_portal", caster_id=CASTER), "exploration.door.no_door"),
        (
            3,
            DOOR_SPELLS,
            Evade(through=EAST, door_spell="no_such_spell", caster_id=CASTER),
            "magic.cast.unknown_spell",
        ),
        (3, DOOR_SPELLS, Evade(through=EAST, door_spell="knock", caster_id=CASTER), "encounter.evade.not_a_door_spell"),
        (3, DOOR_SPELLS, Evade(through=EAST, door_spell="sleep", caster_id=CASTER), "encounter.evade.not_a_door_spell"),
    ],
)
def test_a_refused_door_spell_changes_nothing(caster_level, prepared, command, code):
    session = at_the_door(caster_level=caster_level, prepared=prepared)
    meet(session)
    before = save_game(session)
    result = session.execute(command)
    assert [rejection.code for rejection in result.rejections] == [code]
    assert save_game(session) == before


def test_an_asleep_caster_is_refused():
    from osrlib.core.effects import Condition, grant_condition

    session = at_the_door(caster_level=3)
    meet(session)
    grant_condition(session.member(CASTER), Condition.ASLEEP, None)
    before = save_game(session)
    result = session.execute(Evade(through=EAST, door_spell="hold_portal", caster_id=CASTER))
    assert [rejection.code for rejection in result.rejections] == ["session.command.member_incapacitated"]
    assert save_game(session) == before


def test_a_sleeping_caster_whose_class_casts_nothing_gets_what_cast_spell_gives():
    from osrlib.core.effects import Condition, grant_condition

    session = at_the_door(caster_level=3)
    meet(session)
    grant_condition(session.member("character-0001"), Condition.ASLEEP, None)
    before = save_game(session)
    result = session.execute(Evade(through=EAST, door_spell="hold_portal", caster_id="character-0001"))
    assert [rejection.code for rejection in result.rejections] == ["magic.cast.not_memorized"]
    assert save_game(session) == before


def _bundled(spell_id: str, mode_key: str):
    from osrlib.core.spells import SpellTemplate
    from osrlib.data import load_spells

    document = load_spells().get(spell_id).model_dump(mode="json")
    document["id"] = "bundled_" + spell_id
    document["modes"][0]["key"] = mode_key
    return SpellTemplate.model_validate(document)


@pytest.mark.parametrize(("spell_id", "code"), [("hold_portal", "held"), ("wizard_lock", "wizard_locked")])
def test_a_spell_an_adventure_bundles_with_a_door_effect_can_be_cast_as_the_party_flees(spell_id, code):
    spell = _bundled(spell_id, "seal")
    session = at_the_door(caster_level=3, book=(spell.id,), prepared=(spell.id,), spells=(spell,))
    meet(session)
    result = session.execute(Evade(through=EAST, door_spell=spell.id, caster_id=CASTER))
    assert result.accepted, result.rejections
    cast = next(event for event in result.events if isinstance(event, SpellCastEvent))
    assert (cast.spell_id, cast.mode) == (spell.id, "seal")
    assert codes(result)[-1] == f"exploration.door.{code}"
    assert "encounter.pursuit.blocked" in codes(session.execute(Wait()))


def test_a_caster_who_dies_in_the_casting_round_casts_nothing():
    from osrlib.core.clock import TimeUnit
    from osrlib.core.effects import EffectDefinition

    session = at_the_door(caster_level=3)
    meet(session)
    session.ledger.attach(
        EffectDefinition(kind="spider_poison", duration_unit=TimeUnit.ROUND, duration_amount=1, expiry="death"),
        CASTER,
        clock=session.clock,
        allocator=session.allocator,
    )
    result = session.execute(Evade(through=EAST, door_spell="hold_portal", caster_id=CASTER))
    assert result.accepted, result.rejections
    assert session.member(CASTER) not in session.party.living_members()
    assert not any(isinstance(event, SpellCastEvent) for event in result.events)
    assert _door_state(session).held_until_round is None
    assert memorized(session, "hold_portal") == 1
    assert session.encounter is not None and session.encounter.pursuit is not None

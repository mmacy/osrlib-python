"""*Knock*, *hold portal*, and *wizard lock* act on a door (issue #503).

The three spells target a door by the reference `door_ref` builds, on a side of the party's cell, and act on the door's
state. The OSE SRD's pages:

- *Knock*: "Causes locked, barred, secured, or stuck doors, gates, chests, and so forth to open." "Magically held
  doors: Are affected (e.g. hold portal, wizard lock)." "Secret doors: May be opened, but they must be known to the
  caster."
- *Hold portal*: "Magically prevents a portal (e.g. door, gate, etc.) from being opened." "A knock spell opens the held
  portal instantly." "Creatures with at least 3 Hit Dice more than the caster can open the held portal with one round
  of effort."
- *Wizard lock*: "A wizard lock spell magically locks a door". "The caster: Can freely pass through any portals locked
  by their own spell." "A knock spell: Allows passage." "Higher level casters: Magic-using characters 3 or more levels
  higher than the caster of wizard lock may pass." "Bypassing does not destroy a wizard lock."

The tests play in the vault of `attempt_fixtures`: the hall at (1, 1) has a plain north door, a locked east door, and a
secret south door.
"""

import json

import pytest
from pydantic import ValidationError

from attempt_fixtures import EAST_DOOR, NORTH_DOOR, SECRET_DOOR, vault_adventure
from osrlib.core.clock import ROUNDS_PER_TURN
from osrlib.core.events import SpellCastEvent, Visibility
from osrlib.core.spells import MemorizedSpell
from osrlib.crawl.commands import (
    CastSpell,
    CloseDoor,
    EnterDungeon,
    ForceDoor,
    GrantItem,
    LightSource,
    MoveParty,
    OpenDoor,
    PickLock,
    PrepareSpells,
    Rest,
    SetDoorState,
)
from osrlib.crawl.dungeon import Direction, DoorSpec, door_ref
from osrlib.crawl.events import DoorEvent, player_copy
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.crawl.views import PlayerView
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game
from positions_fixtures import character

SPELLS = ("hold_portal", "knock", "wizard_lock")
HALL = (1, 1)


def ref(direction: Direction) -> str:
    return door_ref("vault", 1, HALL, direction)


def party(*, fighter_level: int = 7, wizard_level: int = 4, elf_level: int | None = None) -> Party:
    book = (*SPELLS, "light_mu", "dispel_magic")
    wren = character("Wren", "magic_user", level=wizard_level).model_copy(update={"spell_book": book})
    members = [character("Tam", "thief"), character("Hild", "fighter", level=fighter_level), wren]
    if elf_level is not None:
        members.append(character("Elowen", "elf", level=elf_level))
    return Party(members=members)


def game(
    *,
    east: DoorSpec | None = None,
    north: DoorSpec | None = None,
    seed: int = 5,
    prepared: tuple[str, ...] = SPELLS,
    **party_options,
) -> GameSession:
    adventure = vault_adventure(east_door=east)
    if north is not None:
        level = adventure.dungeons[0].levels[0]
        edges = dict(level.edges)
        edges[NORTH_DOOR] = edges[NORTH_DOOR].model_copy(update={"door": north})
        level = level.model_copy(update={"edges": edges})
        dungeon = adventure.dungeons[0].model_copy(update={"levels": (level,)})
        adventure = adventure.model_copy(update={"dungeons": (dungeon,)})
    session = GameSession.new(party(**party_options), adventure, seed=seed)
    tam, wren = member(session, "Tam"), member(session, "Wren")
    for item in ("thieves_tools", "torch", "tinder_box"):
        assert session.execute(GrantItem(character_id=tam, item_id=item)).accepted
    assert session.execute(Rest(kind="night")).accepted
    if prepared:
        selections = tuple(MemorizedSpell(spell_id=spell_id) for spell_id in prepared)
        result = session.execute(PrepareSpells(character_id=wren, selections=selections))
        assert result.accepted, result.rejections
    assert session.execute(EnterDungeon(dungeon_id="vault")).accepted
    for _ in range(20):
        lit = session.execute(LightSource(character_id=tam, item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lit.events):
            return session
    raise AssertionError("the torch never lit")


def member(session: GameSession, name: str) -> str:
    return next(m.id for m in session.party.members if m.name == name)


def cast(session: GameSession, spell_id: str, direction: Direction | None = None, *, targets=None):
    chosen = targets if targets is not None else ((ref(direction),) if direction is not None else ())
    return session.execute(
        CastSpell(character_id=member(session, "Wren"), spell_id=spell_id, mode="cast", targets=chosen)
    )


def door(session: GameSession, direction: Direction):
    return session.dungeon_state.door(f"vault:1:{EAST_DOOR if direction is Direction.EAST else NORTH_DOOR}")


def edge_view(session: GameSession, key: str = EAST_DOOR):
    view = session.view(Visibility.PLAYER)
    assert isinstance(view, PlayerView)
    (level,) = view.explored
    return level.edges[key]


def door_events(result) -> list[DoorEvent]:
    return [event for event in result.events if isinstance(event, DoorEvent)]


def codes(result) -> list[str]:
    return [event.code for event in result.events]


# ---------------------------------------------------------------------- targets and refusals


def test_the_door_reference_names_the_door_from_either_side():
    assert door_ref("vault", 1, (1, 1), Direction.EAST) == door_ref("vault", 1, (2, 1), Direction.WEST)
    assert door_ref("vault", 1, (1, 1), Direction.EAST) == "door:vault:1:2,1:west"


@pytest.mark.parametrize(
    ("targets", "code"),
    [
        ((), "magic.cast.target_count"),
        (("cell:vault:1:1,1",), "magic.cast.target_must_be_door"),
        (("character-0001",), "magic.cast.target_must_be_door"),
        (("door:vault:1:9,9:west",), "magic.cast.unknown_target"),
        ((ref(Direction.SOUTH),), "magic.cast.unknown_target"),  # the undiscovered secret door is a wall
        ((door_ref("vault", 1, (0, 1), Direction.WEST),), "magic.cast.unknown_target"),  # a wall
    ],
)
def test_a_cast_with_no_door_target_is_refused_before_the_copy_is_spent(targets, code):
    session = game()
    before = save_game(session)
    for spell_id in SPELLS:
        result = cast(session, spell_id, targets=targets)
        assert code in [rejection.code for rejection in result.rejections], (spell_id, result.rejections)
    assert save_game(session) == before


def test_a_door_not_on_the_party_cell_is_out_of_reach():
    session = game()
    assert session.execute(MoveParty(direction=Direction.WEST)).accepted
    result = cast(session, "knock", Direction.EAST)
    assert [rejection.code for rejection in result.rejections] == ["magic.cast.unknown_target"]


def test_a_spell_that_doesnt_act_on_doors_refuses_a_door_reference():
    session = game(prepared=("light_mu",))
    before = save_game(session)
    result = session.execute(
        CastSpell(
            character_id=member(session, "Wren"), spell_id="light_mu", mode="illuminate", targets=(ref(Direction.EAST),)
        )
    )
    assert [rejection.code for rejection in result.rejections] == ["magic.cast.unknown_target"]
    assert save_game(session) == before


def test_each_spell_refuses_an_open_door():
    session = game()
    assert session.execute(OpenDoor(direction=Direction.NORTH)).accepted
    before = save_game(session)
    for spell_id in SPELLS:
        result = cast(session, spell_id, Direction.NORTH)
        assert [rejection.code for rejection in result.rejections] == ["exploration.door.already_open"], spell_id
    assert save_game(session) == before


def test_the_view_says_how_to_target_the_three():
    view = game().view(Visibility.PLAYER)
    assert isinstance(view, PlayerView)
    for spell_id in SPELLS:
        (mode,) = view.spell_modes[spell_id]
        assert (mode.manual, mode.manual_target, mode.targeting) == (False, None, "single"), spell_id
        assert (mode.min_targets, mode.max_targets, mode.accepts_cells, mode.accepts_doors) == (1, 1, False, True)
        assert mode.target_group == "none"


# ---------------------------------------------------------------------- knock


def test_knock_opens_a_locked_stuck_door_and_the_door_is_stuck_again_once_shut():
    session = game(east=DoorSpec(locked=True, stuck=True))
    result = cast(session, "knock", Direction.EAST)
    assert result.accepted, result.rejections
    cast_event = next(event for event in result.events if isinstance(event, SpellCastEvent))
    assert (cast_event.code, cast_event.manual, cast_event.target_ids) == (
        "magic.cast.cast",
        False,
        (ref(Direction.EAST),),
    )
    (knocked,) = door_events(result)
    assert (knocked.code, knocked.character_id, knocked.visibility, knocked.direction) == (
        "exploration.door.knocked",
        member(session, "Wren"),
        Visibility.PLAYER,
        "east",
    )
    assert player_copy(knocked) == knocked
    assert format_message(knocked) == f"{knocked.character_id} casts knock, and the door east of (1, 1) opens."
    state = door(session, Direction.EAST)
    assert state.open and state.unlocked and state.opened_by_party
    # The door swings shut behind the party, stays unlocked, and is stuck again.
    assert session.execute(MoveParty(direction=Direction.WEST)).accepted
    assert session.execute(MoveParty(direction=Direction.EAST)).accepted
    assert not door(session, Direction.EAST).open
    found = session.execute(OpenDoor(direction=Direction.EAST))
    assert codes(found) == ["exploration.door.stuck"]


def test_knock_opens_a_known_secret_door():
    session = game()
    assert session.execute(
        SetDoorState(dungeon_id="vault", level_number=1, x=1, y=1, direction=Direction.SOUTH, discovered=True)
    ).accepted
    result = cast(session, "knock", Direction.SOUTH)
    assert result.accepted, result.rejections
    assert session.dungeon_state.door(f"vault:1:{SECRET_DOOR}").open


def test_knock_ends_a_hold_and_passes_a_wizard_lock_that_applies_again_once_shut():
    session = game(east=DoorSpec(wizard_lock_level=2))
    hold = SetDoorState(dungeon_id="vault", level_number=1, x=1, y=1, direction=Direction.EAST, held_turns=6)
    assert session.execute(hold).accepted
    result = cast(session, "knock", Direction.EAST)
    assert result.accepted, result.rejections
    state = door(session, Direction.EAST)
    assert state.open and state.held_until_round is None
    assert state.wizard_lock_level == 2, "bypassing does not destroy a wizard lock"
    assert session.execute(CloseDoor(direction=Direction.EAST)).accepted
    # Wren is level 4, only 2 above the lock's caster, and nobody else casts arcane spells.
    found = session.execute(OpenDoor(direction=Direction.EAST))
    assert codes(found) == ["exploration.door.locked"]


# ---------------------------------------------------------------------- hold portal


def test_hold_portal_holds_the_door_for_2d6_turns():
    session = game()
    clock = session.clock.rounds
    result = cast(session, "hold_portal", Direction.NORTH)
    assert result.accepted, result.rejections
    (held,) = door_events(result)
    assert (held.code, held.character_id, held.visibility) == (
        "exploration.door.held",
        member(session, "Wren"),
        "player",
    )
    state = door(session, Direction.NORTH)
    turns = (state.held_until_round - clock) // ROUNDS_PER_TURN
    assert 2 <= turns <= 12 and (state.held_until_round - clock) % ROUNDS_PER_TURN == 0
    assert state.hold_caster_level == 4
    assert edge_view(session, NORTH_DOOR).door_held is True
    for command in (
        OpenDoor(direction=Direction.NORTH),
        ForceDoor(direction=Direction.NORTH, character_id=member(session, "Tam")),
    ):
        before = save_game(session)
        refused = session.execute(command)
        assert [rejection.code for rejection in refused.rejections] == ["exploration.door.held"]
        assert save_game(session) == before
    # The hold ends with its duration, with a player event, and the door opens again.
    end = state.held_until_round
    ended = []
    while session.clock.rounds < end:
        rest = session.execute(Rest(kind="turn"))
        assert rest.accepted
        ended.extend(event for event in rest.events if event.code == "exploration.door.hold_ended")
    (event,) = ended
    assert (event.visibility, event.x, event.y, event.direction) == ("player", 1, 1, "north")
    assert (event.dungeon_id, event.level_number) == ("vault", 1)
    assert format_message(event) == "The hold on the door north of (1, 1) on level 1 of vault ends."
    stale = door(session, Direction.NORTH)
    assert (stale.held_until_round, stale.hold_caster_level, stale.known_held) == (None, None, False)
    assert edge_view(session, NORTH_DOOR).door_held is False
    assert session.execute(OpenDoor(direction=Direction.NORTH)).accepted


def test_the_hold_duration_is_drawn_on_the_effects_stream():
    durations = set()
    for seed in range(1, 12):
        session = game(seed=seed)
        cast(session, "hold_portal", Direction.NORTH)
        state = door(session, Direction.NORTH)
        durations.add(state.held_until_round - session.clock.rounds)
    assert len(durations) > 1, "the duration is rolled"


def test_a_member_three_levels_above_the_caster_forces_the_held_door_in_one_round():
    session = game(east=DoorSpec(), fighter_level=7)  # Wren casts at level 4, Hild is level 7
    cast(session, "hold_portal", Direction.EAST)
    clock = session.clock.rounds
    result = session.execute(ForceDoor(direction=Direction.EAST, character_id=member(session, "Hild")))
    assert result.accepted, result.rejections
    (broken,) = door_events(result)
    assert (broken.code, broken.character_id) == ("exploration.door.hold_broken", member(session, "Hild"))
    assert session.clock.rounds == clock + 1, "one round of effort"
    state = door(session, Direction.EAST)
    assert state.open and state.held_until_round is None
    assert not any(event.code == "exploration.detection.rolled" for event in result.events), "no roll"


def test_a_member_less_than_three_levels_above_cant_force_the_held_door():
    session = game(east=DoorSpec(stuck=True), fighter_level=6)
    cast(session, "hold_portal", Direction.EAST)
    refused = session.execute(ForceDoor(direction=Direction.EAST, character_id=member(session, "Hild")))
    assert [rejection.code for rejection in refused.rejections] == ["exploration.door.held"]


def test_knock_opens_a_held_door_instantly():
    session = game(east=DoorSpec())
    cast(session, "hold_portal", Direction.EAST)
    result = cast(session, "knock", Direction.EAST)
    assert result.accepted, result.rejections
    assert door(session, Direction.EAST).open
    assert door(session, Direction.EAST).held_until_round is None


# ---------------------------------------------------------------------- wizard lock


def test_wizard_lock_locks_a_door_with_no_lock_and_its_caster_passes():
    session = game()
    result = cast(session, "wizard_lock", Direction.NORTH)
    assert result.accepted, result.rejections
    (locked,) = door_events(result)
    assert (locked.code, locked.character_id) == ("exploration.door.wizard_locked", member(session, "Wren"))
    state = door(session, Direction.NORTH)
    assert (state.wizard_lock_level, state.wizard_lock_caster_id) == (4, member(session, "Wren"))
    assert edge_view(session, NORTH_DOOR).door_wizard_locked is True
    # The caster is in the party, so the party passes.
    opened = session.execute(OpenDoor(direction=Direction.NORTH))
    assert codes(opened)[:2] == ["exploration.door.wizard_lock_passed", "exploration.door.opened"]
    assert opened.events[0].character_id == member(session, "Wren")
    assert door(session, Direction.NORTH).wizard_lock_level == 4


def test_without_its_caster_the_wizard_lock_refuses_the_door():
    """The lock is checked last, so forcing a wizard-locked door that isn't stuck hears that it isn't stuck (#537)."""
    for stuck, force_code in ((False, "exploration.door.not_stuck"), (True, "exploration.door.locked")):
        session = game(north=DoorSpec(wizard_lock_level=4, stuck=stuck))
        open_code = "exploration.door.stuck" if stuck else "exploration.door.locked"
        assert codes(session.execute(OpenDoor(direction=Direction.NORTH))) == [open_code]
        if stuck:
            force = ForceDoor(direction=Direction.NORTH, character_id=member(session, "Hild"))
            assert codes(session.execute(force)) == [force_code]
        for command, code in (
            (OpenDoor(direction=Direction.NORTH), open_code),
            (ForceDoor(direction=Direction.NORTH, character_id=member(session, "Hild")), force_code),
        ):
            before = save_game(session)
            refused = session.execute(command)
            assert [rejection.code for rejection in refused.rejections] == [code]
            assert save_game(session) == before


def test_a_magic_user_three_levels_above_passes_and_learns_of_the_lock():
    session = game(north=DoorSpec(wizard_lock_level=1))  # Wren is level 4
    assert edge_view(session, NORTH_DOOR).door_wizard_locked is False
    opened = session.execute(OpenDoor(direction=Direction.NORTH))
    assert codes(opened)[:2] == ["exploration.door.wizard_lock_passed", "exploration.door.opened"]
    assert edge_view(session, NORTH_DOOR).door_wizard_locked is True


def test_a_fighter_three_levels_above_doesnt_pass():
    session = game(north=DoorSpec(wizard_lock_level=1), wizard_level=3, fighter_level=9, prepared=())
    found = session.execute(OpenDoor(direction=Direction.NORTH))
    assert codes(found) == ["exploration.door.locked"]


def test_an_unknown_wizard_lock_reads_as_a_lock_and_a_pick_fails_without_a_roll():
    plain = game(east=DoorSpec(locked=True), prepared=())
    wizard = game(east=DoorSpec(wizard_lock_level=12), prepared=())
    assert edge_view(plain) == edge_view(wizard), "the view of the door doesn't show the wizard lock"
    assert plain.view(Visibility.PLAYER) == wizard.view(Visibility.PLAYER)
    tam = member(wizard, "Tam")
    plain.execute(PickLock(character_id=tam, direction=Direction.EAST))
    result = wizard.execute(PickLock(character_id=tam, direction=Direction.EAST))
    assert result.accepted
    roll = result.events[0]
    assert (roll.code, roll.visibility, roll.chance, roll.passed) == (
        "exploration.detection.rolled",
        "referee",
        0,
        False,
    )
    assert codes(result)[1] == "exploration.door.pick_failed"
    assert edge_view(wizard).door_locked and not edge_view(wizard).door_wizard_locked
    assert wizard.preview(OpenDoor(direction=Direction.EAST))[0].code == "exploration.door.locked"
    assert wizard.clock == plain.clock, "the attempt takes the time a pick takes"
    assert wizard.streams.export_states() == plain.streams.export_states(), "the lock never moves a draw"
    again = wizard.execute(PickLock(character_id=tam, direction=Direction.EAST))
    assert [rejection.code for rejection in again.rejections] == ["exploration.lock.locked_out"]


def test_a_known_wizard_lock_refuses_every_thief():
    session = game()
    cast(session, "wizard_lock", Direction.EAST)
    tam = member(session, "Tam")
    assert edge_view(session).pick_lock_rejections[tam][0].code == "exploration.lock.wizard_locked"
    refused = session.execute(PickLock(character_id=tam, direction=Direction.EAST))
    assert [rejection.code for rejection in refused.rejections] == ["exploration.lock.wizard_locked"]


# ---------------------------------------------------------------------- the referee, saves, and authoring


def test_the_referee_places_and_lifts_a_hold_and_a_wizard_lock():
    session = game()
    hold = SetDoorState(
        dungeon_id="vault", level_number=1, x=1, y=1, direction=Direction.NORTH, held_turns=3, hold_caster_level=2
    )
    result = session.execute(hold)
    assert [(event.code, event.visibility) for event in result.events] == [("exploration.door.held", "referee")]
    assert edge_view(session, NORTH_DOOR).door_held is False, "the party doesn't know of the referee's hold"
    assert codes(session.execute(OpenDoor(direction=Direction.NORTH))) == ["exploration.door.stuck"], (
        "an unknown hold reads as a stuck door"
    )
    lift = SetDoorState(dungeon_id="vault", level_number=1, x=1, y=1, direction=Direction.NORTH, held_turns=0)
    assert codes(session.execute(lift)) == ["exploration.door.hold_ended"]
    lock = SetDoorState(dungeon_id="vault", level_number=1, x=1, y=1, direction=Direction.NORTH, wizard_lock_level=9)
    assert codes(session.execute(lock)) == ["exploration.door.wizard_locked"]
    assert codes(session.execute(OpenDoor(direction=Direction.NORTH))) == ["exploration.door.locked"]
    unlock = SetDoorState(dungeon_id="vault", level_number=1, x=1, y=1, direction=Direction.NORTH, wizard_lock_level=0)
    assert codes(session.execute(unlock)) == ["exploration.door.wizard_lock_lifted"]
    assert edge_view(session, NORTH_DOOR).door_locked  # The referee lifted a hidden lock.
    assert session.execute(OpenDoor(direction=Direction.NORTH)).accepted
    assert not edge_view(session, NORTH_DOOR).door_locked
    with pytest.raises(ValidationError):
        SetDoorState(dungeon_id="vault", level_number=1, x=1, y=1, direction=Direction.NORTH, hold_caster_level=2)


@pytest.mark.parametrize("discover_first", [False, True])
def test_lifting_a_known_wizard_lock_keeps_only_an_earlier_lock_discovery(discover_first):
    session = game(east=DoorSpec(locked=True))
    command = OpenDoor(direction=Direction.EAST)
    if discover_first:
        assert codes(session.execute(command)) == ["exploration.door.locked"]
    cast(session, "wizard_lock", Direction.EAST)
    if not discover_first:
        assert codes(session.execute(command)) == ["exploration.door.locked"]
    assert edge_view(session).door_locked and edge_view(session).door_wizard_locked
    session = load_game(save_game(session))
    lift = SetDoorState(dungeon_id="vault", level_number=1, x=1, y=1, direction=Direction.EAST, wizard_lock_level=0)
    assert session.execute(lift).accepted
    assert edge_view(session).door_locked is discover_first
    assert not edge_view(session).door_wizard_locked
    assert session.execute(command).accepted is not discover_first


def test_the_referee_lifts_an_authored_wizard_lock():
    session = game(north=DoorSpec(wizard_lock_level=12))
    unlock = SetDoorState(dungeon_id="vault", level_number=1, x=1, y=1, direction=Direction.NORTH, wizard_lock_level=0)
    assert codes(session.execute(unlock)) == ["exploration.door.wizard_lock_lifted"]
    assert session.execute(OpenDoor(direction=Direction.NORTH)).accepted


def test_the_door_spells_survive_a_save():
    session = game()
    cast(session, "hold_portal", Direction.NORTH)
    cast(session, "wizard_lock", Direction.EAST)
    loaded = load_game(json.loads(json.dumps(save_game(session))))
    assert loaded.dungeon_state.door(f"vault:1:{NORTH_DOOR}") == door(session, Direction.NORTH)
    assert loaded.view(Visibility.PLAYER) == session.view(Visibility.PLAYER)


def test_wizard_lock_level_has_bounds():
    with pytest.raises(ValidationError):
        DoorSpec(wizard_lock_level=0)
    with pytest.raises(ValidationError):
        DoorSpec(wizard_lock_level=37)


def test_a_save_from_before_the_door_spells_loads_with_no_hold_or_wizard_lock():
    """A 2.16.0 save has none of the new door fields, and it loads with the defaults."""
    session = game()
    assert session.execute(OpenDoor(direction=Direction.NORTH)).accepted
    document = json.loads(json.dumps(save_game(session)))
    new_fields = (
        "held_until_round",
        "hold_caster_level",
        "known_held",
        "wizard_lock_level",
        "wizard_lock_caster_id",
        "known_wizard_locked",
    )

    def strip(node):
        if isinstance(node, dict):
            if "known_not_locked" in node:
                for field in new_fields:
                    del node[field]
            for value in node.values():
                strip(value)
        elif isinstance(node, list):
            for value in node:
                strip(value)

    strip(document)
    loaded = load_game(document)
    state = loaded.dungeon_state.door(f"vault:1:{NORTH_DOOR}")
    assert state.open and state.held_until_round is None and state.wizard_lock_level is None
    assert loaded.view(Visibility.PLAYER) == session.view(Visibility.PLAYER)


def test_a_scroll_of_wizard_lock_casts_at_the_lowest_level_that_could_cast_it():
    from osrlib.core.items import MagicItemInstance
    from osrlib.crawl.commands import UseItem

    session = game(prepared=(), wizard_level=9)
    wren = member(session, "Wren")
    scroll = MagicItemInstance(
        instance_id="magic-item-9101",
        template_id="spell_scroll_1",
        identified=True,
        state={"spell_list": "magic_user", "spells": ("wizard_lock",)},
    )
    session.member(wren).inventory.items.append(scroll)
    before = save_game(session)
    refused = session.execute(UseItem(character_id=wren, item_id=scroll.instance_id, mode="cast", targets=()))
    assert [rejection.code for rejection in refused.rejections] == ["magic.cast.target_count"]
    assert save_game(session) == before, "the refusal spends no scroll"
    result = session.execute(
        UseItem(character_id=wren, item_id=scroll.instance_id, mode="cast", targets=(ref(Direction.NORTH),))
    )
    assert result.accepted, result.rejections
    state = door(session, Direction.NORTH)
    assert (state.wizard_lock_level, state.wizard_lock_caster_id) == (3, wren)


def test_knock_honours_the_gate_and_pays_its_toll():
    from osrlib.crawl.gates import GateSpec, HasItemCondition

    toll = GateSpec(condition=HasItemCondition(item_id="iron_spikes", consumes=True))
    session = game(east=DoorSpec(locked=True, requires=toll))
    before = save_game(session)
    refused = cast(session, "knock", Direction.EAST)
    assert [rejection.code for rejection in refused.rejections] == ["exploration.door.gate_refused"]
    assert save_game(session) == before
    assert session.execute(GrantItem(character_id=member(session, "Hild"), item_id="iron_spikes")).accepted
    result = cast(session, "knock", Direction.EAST)
    assert result.accepted, result.rejections
    assert codes(result)[1:3] == ["exploration.item.consumed", "exploration.door.knocked"]


# ---------------------------------------------------------------------- naming a door


def test_either_cell_beside_the_door_names_it_and_the_event_records_one_reference():
    session = game()
    from_hall = "door:vault:1:1,1:east"
    assert from_hall != ref(Direction.EAST), "precondition: door_ref names the door from its west cell"
    result = cast(session, "knock", targets=(from_hall,))
    assert result.accepted, result.rejections
    cast_event = next(event for event in result.events if isinstance(event, SpellCastEvent))
    assert cast_event.target_ids == (ref(Direction.EAST),)
    assert door(session, Direction.EAST).open


@pytest.mark.parametrize("malformed", ["door:vault:1:+1,1:east", "door:vault:01:1,1:east", "door:vault:1:1,1:up"])
def test_a_malformed_door_reference_is_unknown(malformed):
    session = game()
    result = cast(session, "knock", targets=(malformed,))
    assert [rejection.code for rejection in result.rejections] == ["magic.cast.unknown_target"]


def test_the_view_lists_the_doors_a_spell_can_name():
    session = game()
    view = session.view(Visibility.PLAYER)
    assert isinstance(view, PlayerView)
    listed = [(target.direction, target.ref, target.door_open) for target in view.door_targets]
    assert listed == [("north", ref(Direction.NORTH), False), ("east", ref(Direction.EAST), False)]
    for target in view.door_targets:
        assert cast(game(), "knock", targets=(target.ref,)).accepted, target.ref
    assert session.execute(OpenDoor(direction=Direction.NORTH)).accepted
    view = session.view(Visibility.PLAYER)
    assert isinstance(view, PlayerView)
    assert view.door_targets[0].door_open is True


def test_the_list_leaves_out_an_undiscovered_secret_door_as_a_pair_of_worlds():
    """A hall with an undiscovered secret door and one with blank wall give the same list and the same view."""

    def world(secret: bool) -> GameSession:
        session = GameSession.new(party(), vault_adventure(secret_door=secret), seed=5)
        tam = member(session, "Tam")
        for item in ("torch", "tinder_box"):
            assert session.execute(GrantItem(character_id=tam, item_id=item)).accepted
        assert session.execute(EnterDungeon(dungeon_id="vault")).accepted
        return session

    hidden, wall = world(True), world(False)
    assert hidden.view(Visibility.PLAYER) == wall.view(Visibility.PLAYER)
    assert [target.direction for target in hidden.view(Visibility.PLAYER).door_targets] == ["north", "east"]
    found = SetDoorState(dungeon_id="vault", level_number=1, x=1, y=1, direction=Direction.SOUTH, discovered=True)
    assert hidden.execute(found).accepted
    assert [target.direction for target in hidden.view(Visibility.PLAYER).door_targets] == ["north", "east", "south"]


def test_the_list_is_empty_in_town():
    session = game()
    from osrlib.crawl.commands import TravelToTown

    assert session.execute(TravelToTown()).accepted
    view = session.view(Visibility.PLAYER)
    assert isinstance(view, PlayerView)
    assert view.door_targets == ()


# ---------------------------------------------------------------------- a hold the party doesn't know of


def referee_hold(session: GameSession, direction: Direction = Direction.EAST, *, level: int = 20, turns: int = 50):
    hold = SetDoorState(
        dungeon_id="vault",
        level_number=1,
        x=1,
        y=1,
        direction=direction,
        held_turns=turns,
        hold_caster_level=level,
    )
    assert session.execute(hold).accepted


def test_an_unknown_hold_plays_as_a_stuck_door():
    """A held door the party doesn't know of answers every command as a stuck door does, and draws what it draws."""
    held, stuck = game(east=DoorSpec()), game(east=DoorSpec(stuck=True))
    referee_hold(held)
    tam = member(held, "Tam")
    assert held.view(Visibility.PLAYER) == stuck.view(Visibility.PLAYER)
    for session in (held, stuck):
        found = session.execute(OpenDoor(direction=Direction.EAST))
        assert codes(found) == ["exploration.door.stuck"]
    # Tam is level 3, far below the hold's caster. The held world's attempt rolls as the stuck world's does and fails.
    forced = held.execute(ForceDoor(direction=Direction.EAST, character_id=tam))
    stuck.execute(ForceDoor(direction=Direction.EAST, character_id=tam))
    assert forced.accepted
    assert [(event.code, event.character_id) for event in forced.events] == [("exploration.door.stuck", tam)]
    assert held.streams.export_states() == stuck.streams.export_states()
    assert held.noise_since_check


def test_a_member_three_levels_above_breaks_an_unknown_hold():
    session = game(east=DoorSpec())
    referee_hold(session, level=4)  # Hild is level 7
    result = session.execute(ForceDoor(direction=Direction.EAST, character_id=member(session, "Hild")))
    assert [event.code for event in door_events(result)] == ["exploration.door.hold_broken"]
    assert door(session, Direction.EAST).open


def test_an_unknown_hold_ends_with_a_referee_event():
    session = game(east=DoorSpec(locked=True))
    referee_hold(session, turns=1)
    command = OpenDoor(direction=Direction.EAST)
    assert codes(session.execute(command)) == ["exploration.door.stuck"]
    force = ForceDoor(direction=Direction.EAST, character_id=member(session, "Hild"))
    assert codes(session.execute(force)) == ["exploration.door.locked"]
    end = door(session, Direction.EAST).held_until_round
    ended = []
    while session.clock.rounds < end:
        rest = session.execute(Rest(kind="turn"))
        ended.extend(event for event in rest.events if event.code == "exploration.door.hold_ended")
    assert [event.visibility for event in ended] == ["referee"]
    assert player_copy(ended[0]) is None
    assert edge_view(session).door_locked and edge_view(session).door_stuck
    assert codes(session.execute(command)) == ["exploration.door.locked"]
    assert edge_view(session).door_locked and not edge_view(session).door_stuck
    assert not session.execute(command).accepted


def test_a_hold_ends_on_time_while_the_party_is_in_town():
    from osrlib.crawl.commands import TravelToTown

    session = game(east=DoorSpec())
    cast(session, "hold_portal", Direction.EAST)
    end = door(session, Direction.EAST).held_until_round
    assert session.execute(TravelToTown()).accepted
    ended = []
    while session.clock.rounds < end:
        rest = session.execute(Rest(kind="turn"))
        assert rest.accepted
        ended.extend(event for event in rest.events if event.code == "exploration.door.hold_ended")
    assert [event.visibility for event in ended] == ["player"]
    assert door(session, Direction.EAST).held_until_round is None


def test_ending_holds_costs_nothing_where_no_door_is_held():
    """A turn's events are the same with and without the hold check when no door is held."""
    session = game()
    assert session.execute(OpenDoor(direction=Direction.NORTH)).accepted
    before = save_game(session)
    rest = session.execute(Rest(kind="turn"))
    assert rest.accepted
    assert not any(event.code == "exploration.door.hold_ended" for event in rest.events)
    assert save_game(session) != before  # the turn passed


def test_a_referee_hold_on_a_known_hold_stays_known():
    session = game(east=DoorSpec())
    cast(session, "hold_portal", Direction.EAST)
    assert edge_view(session).door_held is True
    referee_hold(session, level=2, turns=4)
    assert edge_view(session).door_held is True


def test_the_map_and_open_door_agree_at_a_knocked_wizard_lock():
    """An authored wizard lock on a door with no lock: knock, shut, and the map offers the pick that fails."""
    session = game(north=DoorSpec(wizard_lock_level=12))
    assert cast(session, "knock", Direction.NORTH).accepted
    tam = member(session, "Tam")
    # While the knock holds the door open, the map reads as for a door whose lock a knock opened.
    assert edge_view(session, NORTH_DOOR).pick_lock_rejections[tam][0].code == "exploration.lock.not_locked"
    assert session.execute(CloseDoor(direction=Direction.NORTH)).accepted
    assert codes(session.execute(OpenDoor(direction=Direction.NORTH))) == ["exploration.door.locked"]
    assert edge_view(session, NORTH_DOOR).pick_lock_rejections[tam] == ()
    result = session.execute(PickLock(character_id=tam, direction=Direction.NORTH))
    assert codes(result)[:2] == ["exploration.detection.rolled", "exploration.door.pick_failed"]


# ---------------------------------------------------------------------- spells an adventure bundles


def _bundled(spell_id: str, **changes) -> dict:
    from osrlib.data import load_spells

    document = load_spells().get(spell_id).model_dump(mode="json")
    document["id"] = "bundled_" + spell_id
    for path, value in changes.items():
        node = document
        *parents, last = path.split(".")
        for part in parents:
            node = node[int(part)] if part.isdigit() else node[part]
        node[last] = value
    return document


@pytest.mark.parametrize("mode", ["self", "area", "up_to_n"])
def test_a_door_effect_must_target_one_door(mode):
    from osrlib.core.spells import SpellTemplate

    targeting = {"mode": mode}
    if mode == "area":
        targeting.update(shape="cube", dimensions={"side_feet": 10})
    if mode == "up_to_n":
        targeting["count"] = 2
    with pytest.raises(ValidationError, match="targeting must be single"):
        SpellTemplate.model_validate(_bundled("knock", **{"modes.0.targeting": targeting}))


@pytest.mark.parametrize("duration", ["Instant", "Permanent", "Special"])
def test_a_hold_needs_a_fixed_duration(duration):
    from osrlib.core.spells import SpellTemplate

    spec = {"kind": duration.lower(), "amount": None, "dice": None, "unit": None, "per_level": 0}
    document = _bundled(
        "hold_portal", duration=duration, duration_spec={**_bundled("hold_portal")["duration_spec"], **spec}
    )
    with pytest.raises(ValidationError, match="must be a fixed length"):
        SpellTemplate.model_validate(document)


def test_a_bundled_hold_lasts_its_own_duration():
    from osrlib.core.spells import SpellTemplate

    base = _bundled("hold_portal")
    spec = {**base["duration_spec"], "dice": None, "amount": 3, "per_level": 1}
    bundled = SpellTemplate.model_validate({**base, "duration": "3 turns +1 per level", "duration_spec": spec})
    adventure = vault_adventure().model_copy(update={"spells": (bundled,)})
    wren = character("Wren", "magic_user", level=4).model_copy(update={"spell_book": (bundled.id,)})
    session = GameSession.new(Party(members=[character("Tam", "thief"), wren]), adventure, seed=5)
    assert session.execute(Rest(kind="night")).accepted
    caster = member(session, "Wren")
    prepared = session.execute(PrepareSpells(character_id=caster, selections=(MemorizedSpell(spell_id=bundled.id),)))
    assert prepared.accepted, prepared.rejections
    assert session.execute(EnterDungeon(dungeon_id="vault")).accepted
    clock = session.clock.rounds
    result = session.execute(
        CastSpell(character_id=caster, spell_id=bundled.id, mode="cast", targets=(ref(Direction.NORTH),))
    )
    assert result.accepted, result.rejections
    assert door(session, Direction.NORTH).held_until_round == clock + (3 + 4) * ROUNDS_PER_TURN


def test_a_party_lock_doesnt_take_over_a_stronger_one():
    weaker, plain = game(north=DoorSpec(wizard_lock_level=20)), game()
    for session in (weaker, plain):
        result = cast(session, "wizard_lock", Direction.NORTH)
        assert [event.code for event in door_events(result)] == ["exploration.door.wizard_locked"]
    state = door(weaker, Direction.NORTH)
    assert (state.wizard_lock_level, state.wizard_lock_caster_id) == (20, None)
    found = weaker.execute(OpenDoor(direction=Direction.NORTH))
    assert codes(found) == ["exploration.door.locked"]
    # A stronger new lock replaces a weaker one.
    stronger = game(north=DoorSpec(wizard_lock_level=2))
    cast(stronger, "wizard_lock", Direction.NORTH)
    assert door(stronger, Direction.NORTH).wizard_lock_level == 4


def test_a_masked_pick_is_given_back_when_a_known_wizard_lock_is_lifted():
    session = game(east=DoorSpec(locked=True, wizard_lock_level=20))
    tam = member(session, "Tam")
    assert "exploration.door.pick_failed" in codes(
        session.execute(PickLock(character_id=tam, direction=Direction.EAST))
    )
    # The party learns of the lock by casting its own over it, and the referee then lifts it.
    cast(session, "wizard_lock", Direction.EAST)
    assert edge_view(session).pick_lock_rejections[tam][0].code == "exploration.lock.wizard_locked"
    lift = SetDoorState(dungeon_id="vault", level_number=1, x=1, y=1, direction=Direction.EAST, wizard_lock_level=0)
    assert session.execute(lift).accepted
    assert edge_view(session).pick_lock_rejections[tam] == (), "the attempt at the wizard lock is given back"


def test_a_masked_pick_stays_used_when_an_unknown_wizard_lock_is_lifted():
    session = game(east=DoorSpec(locked=True, wizard_lock_level=20))
    tam = member(session, "Tam")
    session.execute(PickLock(character_id=tam, direction=Direction.EAST))
    lift = SetDoorState(dungeon_id="vault", level_number=1, x=1, y=1, direction=Direction.EAST, wizard_lock_level=0)
    assert session.execute(lift).accepted
    assert edge_view(session).pick_lock_rejections[tam][0].code == "exploration.lock.locked_out"


# ---------------------------------------------------------------------- the second review


def test_a_party_hold_keeps_a_stronger_hold_it_doesnt_know_of():
    session = game(east=DoorSpec())
    referee_hold(session, level=20, turns=50)
    end = door(session, Direction.EAST).held_until_round
    result = cast(session, "hold_portal", Direction.EAST)
    assert [event.code for event in door_events(result)] == ["exploration.door.held"]
    state = door(session, Direction.EAST)
    assert (state.held_until_round, state.hold_caster_level, state.known_held) == (end, 20, True)
    assert edge_view(session).door_held is True
    refused = session.execute(ForceDoor(direction=Direction.EAST, character_id=member(session, "Hild")))
    assert [rejection.code for rejection in refused.rejections] == ["exploration.door.held"], "Hild can't break it"


def test_a_party_hold_over_a_weaker_hold_takes_the_higher_level_and_the_later_end():
    session = game(east=DoorSpec())
    referee_hold(session, level=1, turns=1)
    cast(session, "hold_portal", Direction.EAST)
    state = door(session, Direction.EAST)
    assert state.hold_caster_level == 4 and state.held_until_round > session.clock.rounds + 60


def test_a_referee_hold_over_a_party_hold_replaces_it_and_stays_known():
    for level, turns in ((20, 50), (1, 1)):
        session = game(east=DoorSpec())
        cast(session, "hold_portal", Direction.EAST)
        referee_hold(session, level=level, turns=turns)
        state = door(session, Direction.EAST)
        assert state.hold_caster_level == level
        assert state.known_held and edge_view(session).door_held is True


def test_door_targets_and_a_scroll_read_in_an_encounter():
    from osrlib.core.items import MagicItemInstance
    from osrlib.crawl.commands import SpawnMonsters, UseItem

    session = game(prepared=(), wizard_level=9)
    wren = member(session, "Wren")
    scroll = MagicItemInstance(
        instance_id="magic-item-9101",
        template_id="spell_scroll_1",
        identified=True,
        state={"spell_list": "magic_user", "spells": ("hold_portal",)},
    )
    session.member(wren).inventory.items.append(scroll)
    assert session.execute(SpawnMonsters(template_id="goblin", count_fixed=3, distance_feet=60)).accepted
    view = session.view(Visibility.PLAYER)
    assert isinstance(view, PlayerView)
    assert [target.direction for target in view.door_targets] == ["north", "east"]
    result = session.execute(
        UseItem(character_id=wren, item_id=scroll.instance_id, mode="cast", targets=(view.door_targets[0].ref,))
    )
    assert result.accepted, result.rejections
    assert door(session, Direction.NORTH).known_held


def test_the_key_turner_is_a_member_who_can_act():
    from osrlib.core.effects import Condition, grant_condition

    session = game(north=DoorSpec(locked=True, key_item_id="iron_spikes"))
    hild, tam = member(session, "Hild"), member(session, "Tam")
    assert session.execute(GrantItem(character_id=hild, item_id="iron_spikes")).accepted
    grant_condition(session.member(hild), Condition.PETRIFIED, None)
    result = session.execute(OpenDoor(direction=Direction.NORTH))
    assert result.accepted, result.rejections
    assert result.events[0].code == "exploration.door.unlocked" and result.events[0].character_id == tam


def test_holds_cost_nothing_where_no_door_is_held():
    session = game()
    assert session._held_door_refs == set()
    cast(session, "hold_portal", Direction.NORTH)
    assert len(session._held_door_refs) == 1
    loaded = load_game(json.loads(json.dumps(save_game(session))))
    assert loaded._held_door_refs == session._held_door_refs, "the set is rebuilt from the doors on load"
    end = door(session, Direction.NORTH).held_until_round
    while session.clock.rounds < end:
        assert session.execute(Rest(kind="turn")).accepted
    assert session._held_door_refs == set()


def test_the_duration_refusal_quotes_the_spec():
    from osrlib.core.spells import SpellTemplate

    base = _bundled("hold_portal")
    spec = {**base["duration_spec"], "kind": "instant", "dice": None, "unit": None, "amount": None}
    with pytest.raises(ValidationError, match="duration_spec has kind 'instant'"):
        SpellTemplate.model_validate({**base, "duration_spec": spec})

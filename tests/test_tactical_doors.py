"""Doors in a tactical battle: members opening and closing them, monsters opening them, flight, and saves.

The battles here are fought on fields the session builds from a small level, a loop of two corridors. The north
corridor runs from cell 1 to cell 8 with a door between cells 4 and 5, and the south corridor runs beside it and on
into cell 9. The two join at cells 1 and 8, so the session's flood takes the whole loop and the door is a door between
two cells of the field. Another door on the west side of cell 1 leads off the field, so it's a door exit. The field's
squares match the level's: square `(x, y)` lies in cell `(x // 2, y // 2)`.

Squares that matter:

- The interior door is on the west side of square column 10, between squares `(9, 0)` and `(10, 0)` and between
  `(9, 1)` and `(10, 1)`.
- The door exit is on the west side of squares `(2, 0)` and `(2, 1)`.
- The south corridor is square rows 2 and 3, and a wall runs between it and the north corridor except at cells 1 and 8.
"""

import json

import pytest

from crawl_fixtures import GATE_KEY, build_party
from osrlib.core import tactical as kernel
from osrlib.core.character import party_to_document
from osrlib.core.events import Visibility
from osrlib.core.tables import ReactionResult
from osrlib.core.tactical import Battlefield
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    DeclareTacticalRound,
    EndTacticalTurn,
    EngageBattle,
    EnterDungeon,
    GrantItem,
    MoveCombatant,
    PlaceParty,
    SessionMode,
    SetBattlefield,
    SetDoorState,
    SpawnMonsters,
    TacticalAction,
    TakeTacticalAction,
    Wait,
)
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    LevelSpec,
    PartyLocation,
    TransitionSpec,
    TrapEffect,
    TrapSpec,
)
from osrlib.crawl.events import DoorEvent
from osrlib.crawl.gates import GateSpec, HasItemCondition
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.session import GameSession
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, replay_game, save_game, session_state
from test_tactical_battle import (
    ALL_RULESETS,
    CLERIC,
    COMBATANTS,
    FIGHTER,
    MAGIC_USER,
    PHASES,
    RULESET_IDS,
    THIEF,
    afflict,
    codes,
    monster_ids,
    put,
    refused_without_change,
    where,
)

DOOR = "crypt:1:5,0:west"
"""The interior door, between cells 4 and 5 of the north corridor."""

EXIT_DOOR = "crypt:1:1,0:west"
"""The door exit, on the west side of cell 1."""

WEST_OF_DOOR, EAST_OF_DOOR = (9, 0), (10, 0)
"""The squares on either side of the interior door's north half."""

OPEN = DoorSpec(starts_open=True)
"""A door that stands open when play begins."""


def loop_adventure(
    door: DoorSpec | None = None, exit_door: DoorSpec | None = None, areas: tuple[AreaSpec, ...] = ()
) -> Adventure:
    """The loop of two corridors, lit by daylight, with the party's entrance at cell 1 of the south corridor.

    The south corridor runs on past the loop's corner into cell 9, so the party's sight line from its entrance is 80
    feet, the eight cells east to cell 9. That's room for an encounter 80 feet off, and a flood that far takes the
    whole loop.
    """
    edges = {}
    for x in range(2, 9):
        edges[f"{x},0:west"] = Edge(kind=EdgeKind.OPEN)
        edges[f"{x},1:west"] = Edge(kind=EdgeKind.OPEN)
    edges["9,1:west"] = Edge(kind=EdgeKind.OPEN)
    edges["5,0:west"] = Edge(kind=EdgeKind.DOOR, door=door or DoorSpec())
    edges["1,0:west"] = Edge(kind=EdgeKind.DOOR, door=exit_door or DoorSpec())
    edges["1,1:north"] = Edge(kind=EdgeKind.OPEN)
    edges["8,1:north"] = Edge(kind=EdgeKind.OPEN)
    level = LevelSpec(number=1, width=10, height=2, entrance=(1, 1), edges=edges, light="daylight", areas=areas)
    return Adventure(
        name="Loop",
        town=TownSpec(name="Town", travel_turns={"crypt": 1}),
        dungeons=(DungeonSpec(id="crypt", name="Crypt", levels=(level,)),),
        items=(GATE_KEY,),
    )


def door_session(
    ruleset=PHASES,
    *,
    door: DoorSpec | None = None,
    exit_door: DoorSpec | None = None,
    template="goblin",
    seed=3,
    hold=True,
    supplied: Battlefield | None = None,
    areas: tuple[AreaSpec, ...] = (),
    discovered: bool = False,
) -> GameSession:
    """A tactical battle on the loop's derived field, or on `supplied`, with the monsters held for the first round.

    With `discovered` set, the party has found the interior door before the battle, for a secret one.
    """
    session = GameSession.new(build_party(), loop_adventure(door, exit_door, areas), seed=seed, ruleset=ruleset)
    session.execute(EnterDungeon(dungeon_id="crypt"))
    if discovered:
        assert session.execute(
            SetDoorState(dungeon_id="crypt", level_number=1, x=5, y=0, direction=Direction.WEST, discovered=True)
        ).accepted
    instances = session.spawn(template, 1)
    encounter_module.start_encounter(
        session,
        groups=[(template, instances)],
        kind="spawned",
        distance_feet=80,
        monsters_roll_surprise=False,
        party_aware=True,
        pinned_stance=ReactionResult.HOSTILE,
    )
    if supplied is not None:
        result = session.execute(SetBattlefield(battlefield=supplied, party_anchor=(2, 1), monster_anchor=(9, 1)))
        assert result.accepted, result.rejections
    assert session.execute(EngageBattle()).accepted
    assert session.mode is SessionMode.TACTICAL
    if hold:
        session.battle.monsters_hold_rounds = 1
    return session


def stage(session, *, fighter=(8, 0), monster=(14, 0)) -> str:
    """Stand the party west of the door, the fighter in front, and the monster east of it. Returns the monster's id."""
    goblin = monster_ids(session)[0]
    put(session, fighter=fighter, thief=(6, 0), cleric=(6, 1), magic_user=(7, 1))
    put(session, **{goblin.replace("-", "_"): monster})
    return goblin


def declare(session) -> None:
    result = session.execute(DeclareTacticalRound())
    assert result.accepted, result.rejections


def door_action(session, member_id: str, action: str, side: str | None):
    return session.execute(
        TakeTacticalAction(action=TacticalAction(character_id=member_id, action=action, door_side=side))
    )


def until_acting(session, member_id: str) -> None:
    """End the turns of the members ahead of `member_id` in the order."""
    for _ in range(4):
        acting = session.view(Visibility.PLAYER).encounter.tactical.acting
        if member_id in acting:
            return
        assert session.execute(EndTacticalTurn(character_id=acting[0])).accepted
    raise AssertionError("the member's turn never came")


def end_round(session) -> list:
    """End the party's turns until a new round has to be declared, and return the events."""
    events = []
    for _ in range(10):
        grid = session.battle.grid if session.battle is not None else None
        if grid is None or grid.round is None:
            return events
        result = session.execute(EndTacticalTurn())
        assert result.accepted, result.rejections
        events.extend(result.events)
    raise AssertionError("the round never ended")


def door_open(session, ref: str = DOOR) -> bool:
    return session.battle.grid.field.door_is_open(ref)


def dungeon_open(session, x: int = 5, direction: Direction = Direction.WEST) -> bool:
    from osrlib.crawl._doors import _door_state

    return _door_state(session, (x, 0), direction).open


def saved(session) -> dict:
    return json.loads(json.dumps(save_game(session)))


# ---------------------------------------------------------------------- members open and close doors


class TestAMemberOpensADoor:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_opening_the_door_lets_sight_and_movement_through(self, ruleset):
        session = door_session(ruleset)
        stage(session, fighter=WEST_OF_DOOR)
        grid = session.battle.grid
        goblin_square = where(session, monster_ids(session)[0])
        assert not kernel.has_line_of_sight(grid.battlefield, WEST_OF_DOOR, goblin_square)
        assert kernel.check_step(grid.battlefield, WEST_OF_DOOR, kernel.Facing.EAST) is kernel.MoveProblem.WALL
        declare(session)
        until_acting(session, FIGHTER)
        result = door_action(session, FIGHTER, "open_door", "east")
        assert result.accepted, result.rejections
        opened = [event for event in result.events if isinstance(event, DoorEvent)]
        assert [(event.code, event.x, event.y, event.direction, event.character_id) for event in opened] == [
            ("exploration.door.opened", 4, 0, "east", FIGHTER)
        ]
        assert "tactical.turn.ended" in codes(result)
        grid = session.battle.grid
        assert door_open(session) and dungeon_open(session)
        assert grid.battlefield == grid.field.battlefield
        assert kernel.has_line_of_sight(grid.battlefield, WEST_OF_DOOR, goblin_square)
        assert kernel.check_step(grid.battlefield, WEST_OF_DOOR, kernel.Facing.EAST) is None
        # The view draws the battlefield's walls, so the door's edge is gone from it.
        view = session.view(Visibility.PLAYER).encounter.tactical
        assert "10,0:west" not in view.walls

    def test_a_member_after_the_opener_walks_through_in_the_same_movement_phase(self):
        session = door_session(PHASES)
        stage(session, fighter=WEST_OF_DOOR)
        put(session, thief=(9, 1))
        declare(session)
        assert door_action(session, FIGHTER, "open_door", "east").accepted
        assert session.battle.grid.round.phase == "movement"
        result = session.execute(MoveCombatant(character_id=THIEF, path=((9, 1), (10, 1))))
        assert result.accepted, result.rejections

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_closing_the_door_shuts_sight_and_movement_out(self, ruleset):
        session = door_session(ruleset, door=DoorSpec(starts_open=True))
        stage(session, fighter=WEST_OF_DOOR)
        assert door_open(session)
        declare(session)
        until_acting(session, FIGHTER)
        result = door_action(session, FIGHTER, "close_door", "east")
        assert result.accepted, result.rejections
        assert [event.code for event in result.events if isinstance(event, DoorEvent)] == ["exploration.door.closed"]
        grid = session.battle.grid
        assert not door_open(session) and not dungeon_open(session)
        assert kernel.check_step(grid.battlefield, WEST_OF_DOOR, kernel.Facing.EAST) is kernel.MoveProblem.WALL


class TestTheRefusals:
    @pytest.mark.parametrize(
        ("door", "setup", "code"),
        [
            (DoorSpec(), None, "exploration.door.no_door"),
            (DoorSpec(starts_open=True), None, "exploration.door.already_open"),
            (DoorSpec(), "known_hold", "exploration.door.held"),
            (DoorSpec(), "hold", "exploration.door.stuck"),
            (DoorSpec(stuck=True), None, "exploration.door.stuck"),
            (
                DoorSpec(
                    requires=GateSpec(
                        condition=HasItemCondition(item_id=GATE_KEY.id),
                        narrative=NarrativeBlock(refusal="The door has no handle on this side."),
                    )
                ),
                None,
                "exploration.door.gate_refused",
            ),
            (DoorSpec(locked=True), None, "exploration.door.locked"),
            (DoorSpec(), "wizard_lock", "exploration.door.locked"),
        ],
        ids=["no-door", "already-open", "held", "unknown-hold", "stuck", "gate", "locked", "wizard-locked"],
    )
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_each_open_door_refusal_costs_nothing(self, door, setup, code, ruleset):
        session = door_session(ruleset, door=door)
        stage(session, fighter=WEST_OF_DOOR)
        if setup == "hold" or setup == "known_hold":
            assert session.execute(
                SetDoorState(dungeon_id="crypt", level_number=1, x=5, y=0, direction=Direction.WEST, held_turns=5)
            ).accepted
            if setup == "known_hold":
                from osrlib.crawl._doors import _materialize_door

                _materialize_door(session, (5, 0), Direction.WEST).known_held = True
        if setup == "wizard_lock":
            assert session.execute(
                SetDoorState(
                    dungeon_id="crypt", level_number=1, x=5, y=0, direction=Direction.WEST, wizard_lock_level=12
                )
            ).accepted
        declare(session)
        until_acting(session, FIGHTER)
        side = "north" if code == "exploration.door.no_door" else "east"
        rejection = refused_without_change(
            session,
            TakeTacticalAction(action=TacticalAction(character_id=FIGHTER, action="open_door", door_side=side)),
            code,
        )
        if code == "exploration.door.no_door":
            assert rejection.params == {"direction": "north"}

    def test_a_gate_refusal_carries_its_line(self):
        gate = GateSpec(
            condition=HasItemCondition(item_id=GATE_KEY.id),
            narrative=NarrativeBlock(refusal="The door has no handle on this side."),
        )
        session = door_session(door=DoorSpec(requires=gate))
        stage(session, fighter=WEST_OF_DOOR)
        declare(session)
        result = door_action(session, FIGHTER, "open_door", "east")
        assert result.rejections[0].params == {"direction": "east", "refusal": "The door has no handle on this side."}

    def test_the_checks_come_in_open_door_s_order(self):
        # A stuck, locked door is refused as stuck, because the lock is checked last.
        session = door_session(door=DoorSpec(stuck=True, locked=True))
        stage(session, fighter=WEST_OF_DOOR)
        declare(session)
        refused_without_change(
            session,
            TakeTacticalAction(action=TacticalAction(character_id=FIGHTER, action="open_door", door_side="east")),
            "exploration.door.stuck",
        )

    def test_a_member_away_from_the_door_finds_no_door(self):
        session = door_session()
        stage(session)
        declare(session)
        refused_without_change(
            session,
            TakeTacticalAction(action=TacticalAction(character_id=FIGHTER, action="open_door", door_side="east")),
            "exploration.door.no_door",
        )

    def test_an_unfound_secret_door_is_a_wall(self):
        session = door_session(door=DoorSpec(kind="secret"))
        stage(session, fighter=WEST_OF_DOOR)
        assert session.battle.grid.field.door_on(WEST_OF_DOOR, "east") is None
        declare(session)
        rejection = refused_without_change(
            session,
            TakeTacticalAction(action=TacticalAction(character_id=FIGHTER, action="open_door", door_side="east")),
            "exploration.door.no_door",
        )
        assert rejection.params == {"direction": "east"}

    @pytest.mark.parametrize(
        ("door", "code"),
        [(DoorSpec(), "exploration.door.already_closed"), (DoorSpec(starts_open=True), "exploration.door.wedged")],
        ids=["already-closed", "wedged"],
    )
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_each_close_door_refusal_costs_nothing(self, door, code, ruleset):
        session = door_session(ruleset, door=door)
        stage(session, fighter=WEST_OF_DOOR)
        if code == "exploration.door.wedged":
            from osrlib.crawl._doors import _materialize_door

            _materialize_door(session, (5, 0), Direction.WEST).wedged = True
        declare(session)
        until_acting(session, FIGHTER)
        refused_without_change(
            session,
            TakeTacticalAction(action=TacticalAction(character_id=FIGHTER, action="close_door", door_side="east")),
            code,
        )

    def test_a_door_action_needs_a_side(self):
        session = door_session()
        stage(session, fighter=WEST_OF_DOOR)
        declare(session)
        refused_without_change(
            session,
            TakeTacticalAction(action=TacticalAction(character_id=FIGHTER, action="open_door")),
            "tactical.door.no_side",
        )

    def test_a_door_action_after_an_attack_under_phases_is_refused(self):
        session = door_session(PHASES)
        stage(session, fighter=WEST_OF_DOOR)
        declare(session)
        session.battle.grid.round = session.battle.grid.round.model_copy(update={"phase": "melee"})
        refused_without_change(
            session,
            TakeTacticalAction(action=TacticalAction(character_id=FIGHTER, action="open_door", door_side="east")),
            "tactical.phase.passed",
        )

    def test_a_supplied_field_has_no_doors(self):
        session = door_session(supplied=Battlefield(width=12, height=4, exits=("0,1:west",)))
        declare(session)
        for action in ("open_door", "close_door"):
            refused_without_change(
                session,
                TakeTacticalAction(action=TacticalAction(character_id=FIGHTER, action=action, door_side="east")),
                "tactical.door.supplied_field",
            )


class TestTheMemberAtTheDoor:
    def test_a_member_with_the_key_opens_a_locked_door(self):
        session = door_session(door=DoorSpec(locked=True, key_item_id=GATE_KEY.id))
        assert session.execute(GrantItem(character_id=FIGHTER, item_id=GATE_KEY.id)).accepted
        stage(session, fighter=WEST_OF_DOOR)
        declare(session)
        result = door_action(session, FIGHTER, "open_door", "east")
        assert result.accepted, result.rejections
        doors = [(event.code, event.character_id) for event in result.events if isinstance(event, DoorEvent)]
        assert doors == [("exploration.door.unlocked", FIGHTER), ("exploration.door.opened", FIGHTER)]
        assert door_open(session)

    @pytest.mark.parametrize("leaves", [False, True], ids=["elsewhere-on-the-field", "left-the-field"])
    def test_a_key_another_member_carries_doesn_t_open_the_door(self, leaves):
        session = door_session(COMBATANTS, door=DoorSpec(locked=True, key_item_id=GATE_KEY.id))
        assert session.execute(GrantItem(character_id=MAGIC_USER, item_id=GATE_KEY.id)).accepted
        stage(session, fighter=WEST_OF_DOOR)
        put(session, magic_user=(2, 0))
        declare(session)
        if leaves:
            result = session.execute(MoveCombatant(character_id=MAGIC_USER, path=((2, 0),), exit="2,0:west"))
            assert not result.accepted  # the door exit is shut, so the magic-user stays
            from osrlib.crawl.tactical import LeftField

            grid = session.battle.grid
            grid.left = (*grid.left, LeftField(id=MAGIC_USER, exit="2,0:west"))
            grid.positions = {key: value for key, value in grid.positions.items() if key != MAGIC_USER}
        until_acting(session, FIGHTER)
        refused_without_change(
            session,
            TakeTacticalAction(action=TacticalAction(character_id=FIGHTER, action="open_door", door_side="east")),
            "exploration.door.locked",
        )

    def _wizard_locked(self, ruleset=COMBATANTS):
        session = door_session(ruleset)
        stage(session, fighter=(7, 0))
        put(session, magic_user=WEST_OF_DOOR)
        from osrlib.crawl._doors import _materialize_door

        stored = _materialize_door(session, (5, 0), Direction.WEST)
        stored.wizard_lock_level = 1
        stored.wizard_lock_caster_id = MAGIC_USER
        return session

    def test_the_caster_passes_their_wizard_lock_in_battle(self):
        session = self._wizard_locked()
        declare(session)
        until_acting(session, MAGIC_USER)
        result = door_action(session, MAGIC_USER, "open_door", "east")
        assert result.accepted, result.rejections
        doors = [(event.code, event.character_id) for event in result.events if isinstance(event, DoorEvent)]
        assert doors == [("exploration.door.wizard_lock_passed", MAGIC_USER), ("exploration.door.opened", MAGIC_USER)]
        assert door_open(session)

    def test_a_member_who_doesn_t_pass_the_wizard_lock_is_refused(self):
        session = self._wizard_locked()
        put(session, magic_user=(7, 1), fighter=WEST_OF_DOOR)
        declare(session)
        until_acting(session, FIGHTER)
        refused_without_change(
            session,
            TakeTacticalAction(action=TacticalAction(character_id=FIGHTER, action="open_door", door_side="east")),
            "exploration.door.locked",
        )


def blade(**fields) -> TrapSpec:
    """An open-trigger room trap that always springs, on the room east of the interior door."""
    return TrapSpec(kind="room", trigger="open", chance_in_six=6, **fields)


def trapped(trap: TrapSpec) -> tuple[AreaSpec, ...]:
    return (AreaSpec(id="hall", cells=((5, 0), (6, 0)), trap=trap),)


CHUTE = TransitionSpec(
    kind="chute",
    position=(6, 0),
    to_dungeon_id="crypt",
    to_level_number=1,
    to_position=(1, 1),
    to_facing=Direction.EAST,
)


class TestTraps:
    def test_a_door_trap_springs_on_the_member_who_opens_the_door(self):
        session = door_session(areas=trapped(blade(effect=TrapEffect(damage_dice="1d4"))))
        stage(session, fighter=WEST_OF_DOOR)
        declare(session)
        fighter = next(member for member in session.party.members if member.id == FIGHTER)
        before = fighter.current_hp
        result = door_action(session, FIGHTER, "open_door", "east")
        assert result.accepted, result.rejections
        assert "exploration.trap.sprung" in codes(result)
        assert fighter.current_hp < before
        assert all(member.current_hp == member.max_hp for member in session.party.members if member.id != FIGHTER)

    @pytest.mark.parametrize(
        "trap",
        [blade(effect=TrapEffect(transition=CHUTE)), blade(effect=TrapEffect(damage_dice="1d4"), affects="party")],
        ids=["chute", "whole-party"],
    )
    def test_a_trap_that_would_move_or_hit_the_party_stays_armed(self, trap):
        session = door_session(areas=trapped(trap))
        stage(session, fighter=WEST_OF_DOOR)
        declare(session)
        result = door_action(session, FIGHTER, "open_door", "east")
        assert result.accepted, result.rejections
        assert not [code for code in codes(result) if code.startswith("exploration.trap")]
        assert "crypt:1:hall" not in session.dungeon_state.sprung_traps
        assert session.mode is SessionMode.TACTICAL

    def test_a_monster_opening_the_door_springs_nothing(self):
        session = door_session(areas=trapped(blade(effect=TrapEffect(damage_dice="1d4"))))
        stage(session)
        session.battle.monsters_hold_rounds = 0
        events = monster_turns(session)
        assert door_open(session)
        assert not [event.code for event in events if event.code.startswith("exploration.trap")]
        assert "crypt:1:hall" not in session.dungeon_state.sprung_traps


# ---------------------------------------------------------------------- monsters and doors


def monster_turns(session) -> list:
    """Declare a round and end the party's turns, so the monsters take theirs. Returns the events."""
    result = session.execute(DeclareTacticalRound())
    assert result.accepted, result.rejections
    return [*result.events, *end_round(session)]


class TestAMonsterOpensADoor:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_monster_opens_a_door_the_party_shut_and_comes_through_the_turn_after(self, ruleset):
        session = door_session(ruleset, door=DoorSpec(starts_open=True))
        goblin = stage(session, fighter=(7, 0))
        declare(session)
        until_acting(session, FIGHTER)
        put(session, fighter=WEST_OF_DOOR)
        assert door_action(session, FIGHTER, "close_door", "east").accepted
        put(session, fighter=(7, 0))
        end_round(session)
        assert not door_open(session)
        events = monster_turns(session)
        opened = [event for event in events if isinstance(event, DoorEvent)]
        assert [(event.code, event.character_id, event.visibility) for event in opened] == [
            ("exploration.door.opened", None, Visibility.PLAYER)
        ]
        assert door_open(session) and dungeon_open(session)
        assert where(session, goblin) in session.battle.grid.field.door_squares(DOOR)
        assert where(session, goblin)[0] >= 10
        monster_turns(session)
        assert where(session, goblin)[0] < 10

    @pytest.mark.parametrize(
        "door", [DoorSpec(stuck=True), DoorSpec(), DoorSpec(locked=True)], ids=["stuck", "plain", "locked"]
    )
    def test_a_monster_opens_a_plain_stuck_or_locked_door(self, door):
        # The chase lets a pursuer through a locked door (see `encounter._door_check`), and so does the grid.
        session = door_session(door=door)
        goblin = stage(session)
        session.battle.monsters_hold_rounds = 0
        monster_turns(session)
        assert door_open(session)
        assert where(session, goblin) in session.battle.grid.field.door_squares(DOOR)

    def test_a_monster_with_the_hit_dice_breaks_a_hold(self):
        # An ogre counts 4 Hit Dice, 3 more than the hold's level 1 caster, as a pursuer breaking it would.
        session = door_session(template="ogre")
        ogre = stage(session)
        assert session.execute(
            SetDoorState(dungeon_id="crypt", level_number=1, x=5, y=0, direction=Direction.WEST, held_turns=5)
        ).accepted
        session.battle.monsters_hold_rounds = 0
        events = monster_turns(session)
        doors = [(event.code, event.character_id, event.visibility) for event in events if isinstance(event, DoorEvent)]
        assert doors == [
            ("exploration.door.hold_broken", ogre, Visibility.REFEREE),
            ("exploration.door.opened", None, Visibility.PLAYER),
        ]
        from osrlib.crawl._doors import _door_state

        assert _door_state(session, (5, 0), Direction.WEST).held_until_round is None

    def test_a_door_a_monster_opens_no_longer_swings_shut_behind_the_party(self):
        session = door_session(COMBATANTS)
        session.battle.monsters_hold_rounds = 2
        goblin = stage(session, fighter=WEST_OF_DOOR)
        declare(session)
        assert door_action(session, FIGHTER, "open_door", "east").accepted
        end_round(session)
        declare(session)
        assert door_action(session, FIGHTER, "close_door", "east").accepted
        put(session, fighter=(7, 0))
        end_round(session)
        monster_turns(session)
        from osrlib.crawl._doors import _door_state

        state = _door_state(session, (5, 0), Direction.WEST)
        assert state.open and not state.opened_by_party
        assert where(session, goblin)[0] >= 9

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_monster_that_opens_a_door_doesn_t_attack_that_turn(self, ruleset):
        # The goblin stands at the door with the fighter across it, so it opens the door and stops there.
        from osrlib.core.events import AttackRolledEvent

        session = door_session(ruleset)
        goblin = stage(session, fighter=WEST_OF_DOOR, monster=EAST_OF_DOOR)
        session.battle.monsters_hold_rounds = 0
        events = monster_turns(session)
        assert door_open(session)
        assert not [event for event in events if isinstance(event, AttackRolledEvent) and event.attacker_id == goblin]
        assert where(session, goblin) == EAST_OF_DOOR

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_monster_at_a_door_with_a_member_beside_it_strikes_instead(self, ruleset):
        from osrlib.core.events import AttackRolledEvent

        session = door_session(ruleset)
        goblin = stage(session, fighter=WEST_OF_DOOR, monster=EAST_OF_DOOR)
        put(session, thief=(11, 1))
        session.battle.monsters_hold_rounds = 0
        events = monster_turns(session)
        assert not door_open(session)
        assert [
            event.defender_id
            for event in events
            if isinstance(event, AttackRolledEvent) and event.attacker_id == goblin
        ] == [THIEF]

    @pytest.mark.parametrize("setup", ["wedged", "held", "wizard_lock", "hidden"])
    def test_a_monster_stands_at_a_door_it_cannot_open(self, setup):
        # The shut door hides the party, and the way round the loop is too long to plan, so the goblin stands.
        # A hidden door is a secret door the party found before the battle and a referee hid again in it.
        door = DoorSpec(kind="secret") if setup == "hidden" else DoorSpec()
        session = door_session(door=door, discovered=setup == "hidden")
        goblin = stage(session)
        if setup == "hidden":
            assert session.battle.grid.field.door_on(WEST_OF_DOOR, "east") == DOOR
            assert session.execute(
                SetDoorState(dungeon_id="crypt", level_number=1, x=5, y=0, direction=Direction.WEST, discovered=False)
            ).accepted
        if setup == "wedged":
            from osrlib.crawl._doors import _materialize_door

            _materialize_door(session, (5, 0), Direction.WEST).wedged = True
        if setup == "held":
            assert session.execute(
                SetDoorState(dungeon_id="crypt", level_number=1, x=5, y=0, direction=Direction.WEST, held_turns=5)
            ).accepted
        if setup == "wizard_lock":
            assert session.execute(
                SetDoorState(
                    dungeon_id="crypt", level_number=1, x=5, y=0, direction=Direction.WEST, wizard_lock_level=1
                )
            ).accepted
        session.battle.monsters_hold_rounds = 0
        start = where(session, goblin)
        events = monster_turns(session)
        assert not door_open(session)
        assert not [event for event in events if isinstance(event, DoorEvent)]
        assert where(session, goblin) == start

    def test_a_monster_that_sees_a_member_another_way_goes_that_way(self):
        # The magic-user stands where the south corridor turns north, in the goblin's sight round the corner. The
        # fighter is nearer through the wedged door, which the goblin can't open, so it heads for the magic-user.
        session = door_session()
        from osrlib.crawl._doors import _materialize_door

        _materialize_door(session, (5, 0), Direction.WEST).wedged = True
        goblin = stage(session, monster=(16, 0))
        put(session, magic_user=(17, 3))
        session.battle.monsters_hold_rounds = 0
        monster_turns(session)
        assert not door_open(session)
        assert kernel.adjacent(session.battle.grid.battlefield, where(session, goblin), (17, 3))


# ---------------------------------------------------------------------- door exits and flight


class TestADoorExit:
    def test_an_opened_door_exit_is_an_exit_the_party_flees_through_and_shuts(self):
        # A wolf keeps pace with the party, so the flight becomes a chase.
        session = door_session(COMBATANTS, template="normal_wolf")
        stage(session, fighter=(2, 0), monster=(14, 0))
        put(session, thief=(3, 0), cleric=(3, 1), magic_user=(2, 1))
        declare(session)
        assert door_action(session, FIGHTER, "open_door", "west").accepted
        grid = session.battle.grid
        assert "2,0:west" in grid.battlefield.exits
        record = next(found for found in grid.field.exits if found.door_ref == EXIT_DOOR)
        assert record.cell == (1, 0)
        result = session.execute(MoveCombatant(character_id=MAGIC_USER, path=((2, 1),), exit="2,1:west"))
        assert result.accepted, result.rejections
        for member, path in ((THIEF, ((3, 0), (2, 0))), (CLERIC, ((3, 1), (2, 1)))):
            result = session.execute(
                MoveCombatant(character_id=member, path=path, exit=f"{path[-1][0]},{path[-1][1]}:west")
            )
            assert result.accepted, result.rejections
        # The door was the fighter's action, so the fighter leaves in the next round.
        declare(session)
        result = session.execute(MoveCombatant(character_id=FIGHTER, path=((2, 0),), exit="2,0:west"))
        assert result.accepted, result.rejections
        assert session.encounter.pursuit is not None
        assert session.encounter.fled_through is Direction.WEST
        # The party shut the door behind it, as an `Evade` through a door does, so the chase reads the door.
        assert "exploration.door.closed" in codes(result)
        assert not dungeon_open(session, 1)
        # The chase reads the shut door as `encounter._door_check` reads it, and the wolf opens it.
        chase = session.execute(Wait())
        assert chase.accepted, chase.rejections
        assert codes(chase)[0] == "exploration.door.opened"

    def test_a_wedged_door_exit_stays_open_behind_the_party(self):
        session = door_session(COMBATANTS, template="normal_wolf")
        stage(session, fighter=(2, 0))
        put(session, thief=(3, 0), cleric=(3, 1), magic_user=(2, 1))
        declare(session)
        assert door_action(session, FIGHTER, "open_door", "west").accepted
        from osrlib.crawl._doors import _materialize_door

        _materialize_door(session, (1, 0), Direction.WEST).wedged = True
        for member, path in ((MAGIC_USER, ((2, 1),)), (THIEF, ((3, 0), (2, 0))), (CLERIC, ((3, 1), (2, 1)))):
            result = session.execute(
                MoveCombatant(character_id=member, path=path, exit=f"{path[-1][0]},{path[-1][1]}:west")
            )
            assert result.accepted, result.rejections
        declare(session)
        result = session.execute(MoveCombatant(character_id=FIGHTER, path=((2, 0),), exit="2,0:west"))
        assert result.accepted, result.rejections
        assert session.encounter.pursuit is not None
        assert "exploration.door.closed" not in codes(result)
        assert dungeon_open(session, 1)

    def test_a_fleeing_monster_opens_a_door_exit_and_leaves_by_it(self):
        session = door_session(PHASES)
        goblin = stage(session, fighter=(14, 0), monster=(3, 0))
        put(session, thief=(15, 0), cleric=(15, 1), magic_user=(14, 1))
        session.battle.monsters_hold_rounds = 0
        session.encounter.groups[0].fleeing = True
        events = monster_turns(session)
        assert door_open(session, EXIT_DOOR) and dungeon_open(session, 1)
        assert [event.code for event in events if isinstance(event, DoorEvent)] == ["exploration.door.opened"]
        assert where(session, goblin) in ((2, 0), (2, 1))
        events = monster_turns(session)
        assert any(event.code == "tactical.combatant.left" and event.combatant_id == goblin for event in events)

    def test_a_door_the_party_cannot_see_opened_is_the_referee_s_alone(self, monkeypatch):
        # The goblin is invisible, so the party doesn't see it, and the test narrows the squares the party has seen to
        # its own, so no square beside the door exit is one of them.
        from osrlib.core.effects import Condition
        from osrlib.crawl import _tactical_battle

        session = door_session(PHASES)
        goblin = stage(session, fighter=(14, 0), monster=(4, 0))
        afflict(session.combatant(goblin), Condition.INVISIBLE)
        put(session, thief=(15, 0), cleric=(15, 1), magic_user=(14, 1))
        monkeypatch.setattr(
            _tactical_battle, "_seen_squares", lambda session, grid: frozenset({(14, 0), (14, 1), (15, 0), (15, 1)})
        )
        session.battle.monsters_hold_rounds = 0
        session.encounter.groups[0].fleeing = True
        events = monster_turns(session)
        opened = [event for event in events if isinstance(event, DoorEvent)]
        assert [(event.code, event.visibility) for event in opened] == [("exploration.door.opened", Visibility.REFEREE)]
        assert dungeon_open(session, 1)


# ---------------------------------------------------------------------- the field follows the door state


class TestTheFieldFollowsTheDoors:
    def test_a_referee_s_set_door_state_changes_the_battlefield(self):
        session = door_session()
        stage(session, fighter=WEST_OF_DOOR)
        result = session.execute(
            SetDoorState(dungeon_id="crypt", level_number=1, x=5, y=0, direction=Direction.WEST, open=True)
        )
        assert result.accepted, result.rejections
        assert door_open(session)
        grid = session.battle.grid
        assert kernel.check_step(grid.battlefield, WEST_OF_DOOR, kernel.Facing.EAST) is None


def another_level(grid: dict) -> None:
    """Move a saved grid's field to level 2 of the dungeon, which the party isn't on."""
    moved = json.loads(json.dumps(grid["field"]).replace('"crypt:1:', '"crypt:2:'))
    moved["level_number"] = 2
    grid["field"] = moved


class TestAHiddenDoor:
    def test_a_secret_door_hidden_again_in_battle_is_a_wall_on_the_field(self):
        session = door_session(door=DoorSpec(kind="secret", starts_open=True), discovered=True)
        stage(session, fighter=WEST_OF_DOOR)
        assert door_open(session)
        result = session.execute(
            SetDoorState(dungeon_id="crypt", level_number=1, x=5, y=0, direction=Direction.WEST, discovered=False)
        )
        assert result.accepted, result.rejections
        grid = session.battle.grid
        assert not door_open(session)
        assert kernel.check_step(grid.battlefield, WEST_OF_DOOR, kernel.Facing.EAST) is kernel.MoveProblem.WALL
        assert "10,0:west" in session.view(Visibility.PLAYER).encounter.tactical.walls
        declare(session)
        for action in ("open_door", "close_door"):
            refused_without_change(
                session,
                TakeTacticalAction(action=TacticalAction(character_id=FIGHTER, action=action, door_side="east")),
                "exploration.door.no_door",
            )
        # Found again, it stands open on the field as the door state has it.
        assert session.execute(
            SetDoorState(dungeon_id="crypt", level_number=1, x=5, y=0, direction=Direction.WEST, discovered=True)
        ).accepted
        assert door_open(session)
        restored = load_game(saved(session))
        assert session_state(restored) == session_state(session)


class TestSaves:
    def test_an_opened_door_is_saved_with_the_field(self):
        session = door_session(COMBATANTS)
        stage(session, fighter=WEST_OF_DOOR)
        declare(session)
        assert door_action(session, FIGHTER, "open_door", "east").accepted
        restored = load_game(saved(session))
        assert session_state(restored) == session_state(session)
        assert restored.battle.grid.field.door_is_open(DOOR)

    @pytest.mark.parametrize(
        ("edit", "message"),
        [
            (
                lambda grid: grid["battlefield"].update({"walls": []}),
                "isn't the battlefield of its field",
            ),
            (another_level, "isn't the party's level"),
        ],
        ids=["battlefield", "level"],
    )
    def test_a_save_whose_field_disagrees_with_the_grid_is_refused(self, edit, message):
        session = door_session()
        document = saved(session)
        edit(document["payload"]["run"]["battle"]["grid"])
        with pytest.raises(ContentValidationError, match=message):
            load_game(document)

    def test_a_save_whose_field_has_a_door_the_door_state_shuts_is_refused(self):
        session = door_session(COMBATANTS)
        stage(session, fighter=WEST_OF_DOOR)
        declare(session)
        assert door_action(session, FIGHTER, "open_door", "east").accepted
        document = saved(session)
        doors = document["payload"]["adventure_state"]["dungeon"]
        text = json.dumps(doors)
        assert '"open": true' in text
        document["payload"]["adventure_state"]["dungeon"] = json.loads(text.replace('"open": true', '"open": false'))
        with pytest.raises(ContentValidationError, match="door state has it closed"):
            load_game(document)

    def test_a_save_whose_field_names_a_door_the_level_lacks_is_refused(self):
        session = door_session()
        document = saved(session)
        grid = document["payload"]["run"]["battle"]["grid"]
        # The open edge between cells 2 and 3 becomes a closed door on the field, a wall on both battlefields.
        grid["field"]["closed_doors"].append(
            {
                "edge_ref": "crypt:1:3,0:west",
                "cell": [3, 0],
                "direction": "west",
                "square_edges": ["6,0:west", "6,1:west"],
            }
        )
        for battlefield in (grid["battlefield"], grid["field"]["battlefield"]):
            battlefield["walls"] = [*battlefield["walls"], "6,0:west", "6,1:west"]
        with pytest.raises(ContentValidationError, match="no door of the level"):
            load_game(document)


# ---------------------------------------------------------------------- a scripted battle


def scripted_door_battle(ruleset=COMBATANTS, seed=11) -> GameSession:
    """Play a battle with doors by commands alone, and return the session.

    The party stands in the north corridor west of the open door, with the goblin east of it. The fighter walks to the
    open door and shuts it, the goblin opens it, and the fighter shuts it again whenever it stands at the open door on
    its turn. The other members end their turns. The script reads the session to choose each command, so it adapts to
    what the seed rolls, but every choice lands in the command log as an ordinary command.
    """
    session = GameSession.new(build_party(), loop_adventure(OPEN), seed=seed, ruleset=ruleset)
    session.execute(EnterDungeon(dungeon_id="crypt"))
    # The party stands west of the open door in the north corridor, and sees 50 feet east through it to cell 8.
    north_corridor = PartyLocation(
        kind="dungeon", dungeon_id="crypt", level_number=1, position=(3, 0), facing=Direction.NORTH
    )
    assert session.execute(PlaceParty(location=north_corridor)).accepted
    session.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=50))
    if session.mode is SessionMode.ENCOUNTER:
        session.execute(EngageBattle())
    for _ in range(40):
        if session.mode is not SessionMode.TACTICAL:
            break
        grid = session.battle.grid
        if grid.round is None:
            assert session.execute(DeclareTacticalRound()).accepted
            continue
        tactical = session.view(Visibility.PLAYER).encounter.tactical
        if FIGHTER in tactical.acting and FIGHTER in grid.positions:
            here = grid.positions[FIGHTER].square
            if grid.field.door_on(here, "east") == DOOR and grid.field.door_is_open(DOOR):
                result = door_action(session, FIGHTER, "close_door", "east")
                assert result.accepted, result.rejections
                continue
            taken = {
                square
                for combatant, square in ((c, p.square) for c, p in grid.positions.items())
                if combatant != FIGHTER
            }
            goal = next((square for square in (WEST_OF_DOOR, (9, 1)) if square not in taken), None)
            if goal is not None and here != goal:
                route = kernel.shortest_path(grid.battlefield, here, goal, blocking=frozenset(taken))
                if route is not None:
                    walked = [route[0]]
                    spent = 0
                    for square in route[1:]:
                        spent += kernel.distance_points(walked[-1], square)
                        if spent > tactical.movement_left[FIGHTER]:
                            break
                        walked.append(square)
                    if len(walked) > 1:
                        result = session.execute(MoveCombatant(character_id=FIGHTER, path=tuple(walked)))
                        if result.accepted:
                            continue
        assert session.execute(EndTacticalTurn()).accepted
    return session


@pytest.fixture(scope="module")
def played():
    return scripted_door_battle()


class TestAScriptedBattle:
    def test_the_fighter_shuts_the_door_and_the_goblin_opens_it(self, played):
        actions = [entry.action.action for entry in played.command_log if entry.command_type == "take_tactical_action"]
        assert actions.count("close_door") >= 2

    def test_the_log_replays_to_the_same_state(self, played):
        replayed = replay_game(
            11, party_to_document(build_party().members), loop_adventure(OPEN), COMBATANTS, played.command_log
        )
        assert session_state(replayed) == session_state(played)

    @pytest.mark.slow
    def test_a_save_at_every_command_boundary_loads_and_plays_on_identically(self, played):
        log = played.command_log
        for index in range(len(log) + 1):
            prefix = replay_game(
                11, party_to_document(build_party().members), loop_adventure(OPEN), COMBATANTS, log[:index]
            )
            restored = load_game(saved(prefix))
            assert session_state(restored) == session_state(prefix), index
            for entry in log[index:]:
                assert restored.execute(entry).accepted, (index, entry.command_type)
            assert session_state(restored) == session_state(played), index

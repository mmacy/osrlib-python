"""The skeleton of the tactical battle: the mode switch, the round, the turn orderings, movement, and flight.

Most tests hand the encounter an explicit battlefield with `SetBattlefield`, so the squares are known, and then put
combatants where a rule needs them by writing `session.battle.grid.positions`. The monsters' turns run inside the
command that hands the order to them, so a test that wants the party to act first holds the monsters for the round,
as the party's surprise does.
"""

import json

import pytest
from pydantic import ValidationError

from crawl_fixtures import STOCK_ROSTER, build_adventure, build_party
from osrlib.core import tactical as kernel
from osrlib.core.character import party_to_document
from osrlib.core.combat import COMBAT_STREAM
from osrlib.core.effects import ActiveCondition, Condition, EffectDefinition, grant_condition, kill
from osrlib.core.events import Visibility
from osrlib.core.items import Coins
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.core.tactical import Battlefield, Facing
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    AdvanceTime,
    BattleDeclaration,
    DamageMember,
    DeclareTacticalRound,
    EndTacticalTurn,
    EngageBattle,
    EnterDungeon,
    GrantCoins,
    GrantItem,
    LightSource,
    MoveCombatant,
    ResolveBattleRound,
    SessionMode,
    SetBattlefield,
    SetGroupMorale,
    SetMemberCondition,
    SetOut,
    SetRetainer,
    SpawnMonsters,
    TacticalAction,
    TacticalDeclaration,
    TakeTacticalAction,
    TurnParty,
    Wait,
)
from osrlib.crawl.dungeon import Direction, DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.events import (
    BattlefieldSetEvent,
    CombatantMovedEvent,
    TacticalInitiativeRolledEvent,
    TacticalRoundEvent,
    player_copy,
)
from osrlib.crawl.session import MONSTER_ACTION_STREAM
from osrlib.crawl.tactical import CombatantSquare, SuppliedField, open_field
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, replay_game, save_game, session_state
from test_battle import hold_all
from test_hand_off import play
from test_travel import attackers, start

PHASES = Ruleset(combat_mode="tactical")
COMBATANTS = Ruleset(combat_mode="tactical", tactical_side_turns="combatants")
INDIVIDUAL = Ruleset(combat_mode="tactical", individual_initiative=True)
SIDE_RULESETS = [PHASES, COMBATANTS]
ALL_RULESETS = [PHASES, COMBATANTS, INDIVIDUAL]
RULESET_IDS = ["phases", "combatants", "individual"]

ROOM = Battlefield(width=12, height=4, exits=("0,1:west", "0,2:west"))
"""An open room 60' by 20' with a way out on its west side."""

FIGHTER, THIEF, CLERIC, MAGIC_USER = (f"character-000{number}" for number in range(1, 5))


def lit(session) -> None:
    session.execute(GrantItem(character_id=FIGHTER, item_id="torch", quantity=6))
    session.execute(GrantItem(character_id=FIGHTER, item_id="tinder_box"))
    for _ in range(20):
        result = session.execute(LightSource(character_id=FIGHTER, item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in result.events):
            return


def tactical_session(
    ruleset=PHASES,
    *,
    template="goblin",
    count=2,
    field: Battlefield | None = ROOM,
    party_anchor=(2, 1),
    monster_anchor=(9, 1),
    seed=5,
    engage=True,
    hold=False,
):
    """A session in a tactical battle on an explicit field, the party lit, and nobody surprised.

    The encounter opens 20' away, the sight line from the delve's entrance, which is as far as the space allows.
    """
    session = GameSession_new(ruleset, seed)
    instances = session.spawn(template, count)
    encounter_module.start_encounter(
        session,
        groups=[(template, instances)],
        kind="spawned",
        distance_feet=20,
        monsters_roll_surprise=False,
        party_aware=True,
        pinned_stance=ReactionResult.HOSTILE,
    )
    assert session.mode is SessionMode.ENCOUNTER
    if field is not None:
        result = session.execute(
            SetBattlefield(battlefield=field, party_anchor=party_anchor, monster_anchor=monster_anchor)
        )
        assert result.accepted, result.rejections
    if engage:
        assert session.execute(EngageBattle()).accepted
        if hold:
            session.battle.monsters_hold_rounds = 1
    return session


def GameSession_new(ruleset, seed):
    from osrlib.crawl.session import GameSession

    session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=seed, ruleset=ruleset)
    session.execute(EnterDungeon(dungeon_id="delve"))
    lit(session)
    return session


def put(session, **squares) -> None:
    """Stand combatants on squares, keyed by a short name or id, facing as they were."""
    names = {"fighter": FIGHTER, "thief": THIEF, "cleric": CLERIC, "magic_user": MAGIC_USER}
    grid = session.battle.grid
    positions = dict(grid.positions)
    for name, square in squares.items():
        combatant_id = names.get(name, name.replace("_", "-"))
        facing = positions[combatant_id].facing if combatant_id in positions else Facing.EAST
        positions[combatant_id] = CombatantSquare(square=square, facing=facing)
    grid.positions = positions


def park(session) -> None:
    """Put the party in a column on the west and the monsters in the far east corner, apart from each other."""
    put(session, fighter=(2, 0), thief=(2, 1), cleric=(2, 2), magic_user=(2, 3))
    for index, monster_id in enumerate(monster_ids(session)):
        put(session, **{monster_id.replace("-", "_"): (11 - index, 3)})


def monster_ids(session) -> list[str]:
    return [monster_id for group in session.encounter.groups for monster_id in group.monster_ids]


def where(session, combatant_id) -> tuple[int, int]:
    return session.battle.grid.positions[combatant_id].square


def codes(result) -> list[str]:
    return [event.code for event in result.events]


def rejection_codes(result) -> list[str]:
    return [rejection.code for rejection in result.rejections]


def declare(session, *declarations) -> None:
    result = session.execute(
        DeclareTacticalRound(
            declarations=tuple(
                TacticalDeclaration(character_id=character_id, move=move) for character_id, move in declarations
            )
        )
    )
    assert result.accepted, result.rejections


def refused_without_change(session, command, code: str):
    """Execute a command that must be refused with `code`, and check that it changed nothing and drew nothing."""
    before = session_state(session)
    result = session.execute(command)
    assert rejection_codes(result) == [code], result.rejections
    assert session_state(session) == before
    return result.rejections[0]


def paralyse(member) -> None:
    member.conditions = (*member.conditions, ActiveCondition(condition=Condition.PARALYSED, effect_id="effect-9001"))


def afflict(creature, condition: Condition) -> None:
    """Give a member or a monster a condition directly, with no command and so no settling of the order."""
    creature.conditions = (*creature.conditions, ActiveCondition(condition=condition, effect_id="effect-9003"))


def acting(session) -> tuple[str, ...]:
    return session.view(Visibility.PLAYER).encounter.tactical.acting


def finish_round(session) -> list:
    """End turns until the round is over, and return every event."""
    events = []
    for _ in range(20):
        if session.battle is None or session.battle.grid is None or session.battle.grid.round is None:
            return events
        result = session.execute(EndTacticalTurn())
        assert result.accepted, result.rejections
        events.extend(result.events)
    raise AssertionError("the round never ended")


def stream_state(session, name):
    session.streams.get(name)
    return session.streams.export_states()[name.value]


def movement_left(session, member_id) -> int:
    return session.view(Visibility.PLAYER).encounter.tactical.movement_left[member_id]


# ---------------------------------------------------------------------- the mode switch


class TestTheModeSwitch:
    def test_a_tactical_ruleset_opens_the_battle_on_a_grid(self):
        session = tactical_session()
        assert session.mode is SessionMode.TACTICAL
        grid = session.battle.grid
        assert grid is not None and grid.battlefield == ROOM and grid.round is None
        assert {*grid.positions} == {FIGHTER, THIEF, CLERIC, MAGIC_USER, *monster_ids(session)}

    def test_the_default_ruleset_fights_an_abstract_battle(self):
        session = GameSession_new(Ruleset(), 5)
        instances = session.spawn("goblin", 2)
        encounter_module.start_encounter(
            session,
            groups=[("goblin", instances)],
            kind="spawned",
            distance_feet=40,
            monsters_roll_surprise=False,
            party_aware=True,
            pinned_stance=ReactionResult.HOSTILE,
        )
        session.execute(EngageBattle())
        assert session.mode is SessionMode.BATTLE
        assert session.battle.grid is None
        assert session.view(Visibility.PLAYER).encounter.tactical is None

    def test_the_default_combat_mode_is_abstract(self):
        assert Ruleset().combat_mode == "abstract"

    def test_the_retired_range_track_value_fails_validation(self):
        with pytest.raises(ValidationError):
            Ruleset(combat_mode="range_track")  # pyright: ignore[reportArgumentType]

    def test_a_save_whose_ruleset_holds_the_retired_value_is_refused(self):
        document = save_game(GameSession_new(Ruleset(), 5))
        document["payload"]["run"]["ruleset"]["combat_mode"] = "range_track"
        with pytest.raises(ContentValidationError, match="combat_mode"):
            load_game(document)

    def test_a_battle_round_is_refused_on_the_grid(self):
        session = tactical_session()
        hold = BattleDeclaration(character_id=FIGHTER, action="hold")
        refused_without_change(session, ResolveBattleRound(declarations=(hold,)), "session.command.wrong_mode")

    def test_the_tactical_commands_are_refused_in_an_abstract_battle(self):
        session = GameSession_new(Ruleset(), 5)
        session.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=40))
        for command in (
            DeclareTacticalRound(),
            MoveCombatant(character_id=FIGHTER, path=((0, 0), (1, 0))),
            EndTacticalTurn(),
        ):
            assert rejection_codes(session.execute(command)) == ["session.command.wrong_mode"]

    def test_a_derived_field_is_built_from_the_map_when_no_field_was_supplied(self):
        session = tactical_session(field=None)
        grid = session.battle.grid
        assert grid.field is not None
        assert grid.battlefield == grid.field.battlefield


# ---------------------------------------------------------------------- the round and initiative


class TestDeclaringARound:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_round_opens_with_initiative_on_the_combat_stream(self, ruleset):
        session = tactical_session(ruleset)
        combat = stream_state(session, COMBAT_STREAM)
        monsters = stream_state(session, MONSTER_ACTION_STREAM)
        result = session.execute(DeclareTacticalRound())
        assert result.accepted
        assert codes(result)[:2] == ["tactical.round.opened", "combat.initiative.rolled"]
        assert stream_state(session, COMBAT_STREAM) != combat
        assert stream_state(session, MONSTER_ACTION_STREAM) == monsters
        order = session.battle.grid.round.order if session.battle.grid.round else []
        assert set(order) <= {FIGHTER, THIEF, CLERIC, MAGIC_USER, *monster_ids(session)}
        assert session.battle.round == 1

    def test_a_second_declaration_in_the_round_is_refused(self):
        session = tactical_session(hold=True)
        declare(session)
        refused_without_change(session, DeclareTacticalRound(), "tactical.round.already_open")

    def test_a_withdrawal_needs_an_enemy_beside_the_member(self):
        session = tactical_session(hold=True)
        park(session)
        command = DeclareTacticalRound(
            declarations=(TacticalDeclaration(character_id=FIGHTER, move="fighting_withdrawal"),)
        )
        refused_without_change(session, command, "tactical.declaration.not_in_melee")

    def test_a_declaration_names_each_member_once(self):
        session = tactical_session(hold=True)
        twice = TacticalDeclaration(character_id=FIGHTER)
        refused_without_change(
            session, DeclareTacticalRound(declarations=(twice, twice)), "tactical.declaration.duplicate"
        )
        stranger = TacticalDeclaration(character_id="character-0099")
        refused_without_change(
            session, DeclareTacticalRound(declarations=(stranger,)), "tactical.declaration.unknown_member"
        )

    def test_a_member_who_cannot_move_declares_no_withdrawal(self):
        session = tactical_session(hold=True)
        park(session)
        put(session, monster_0001=(3, 0))
        paralyse(session.party.members[0])
        command = DeclareTacticalRound(declarations=(TacticalDeclaration(character_id=FIGHTER, move="retreat"),))
        refused_without_change(session, command, "tactical.declaration.cannot_move")


# ---------------------------------------------------------------------- the turn orderings


class TestFixedPlaces:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_monsters_that_always_lose_initiative_act_last_on_the_grid_too(self, ruleset):
        session = tactical_session(ruleset, template="zombie", hold=True)
        declare(session)
        order = session.battle.grid.round.order
        zombies = set(monster_ids(session))
        assert set(order[-len(zombies) :]) == zombies


class TestPhases:
    def test_every_member_may_act_and_moves_in_any_order(self):
        session = tactical_session(PHASES, hold=True)
        park(session)
        declare(session)
        view = session.view(Visibility.PLAYER).encounter.tactical
        assert view.acting == (FIGHTER, THIEF, CLERIC, MAGIC_USER)
        assert session.execute(MoveCombatant(character_id=CLERIC, path=((2, 2), (3, 2)))).accepted
        assert session.execute(MoveCombatant(character_id=FIGHTER, path=((2, 0), (3, 0)))).accepted
        assert session.execute(MoveCombatant(character_id=CLERIC, path=((3, 2), (4, 2)))).accepted

    def test_ending_the_turns_with_no_actor_ends_every_member_who_can_still_act(self):
        session = tactical_session(PHASES, hold=True)
        park(session)
        declare(session)
        session.execute(EndTacticalTurn(character_id=THIEF))
        result = session.execute(EndTacticalTurn())
        ended = [event.combatant_id for event in result.events if event.code == "tactical.turn.ended"]
        assert ended[:3] == [FIGHTER, CLERIC, MAGIC_USER]
        assert "tactical.round.ended" in codes(result)
        assert session.battle.grid.round is None

    def test_a_finished_member_is_refused(self):
        session = tactical_session(PHASES, hold=True)
        park(session)
        declare(session)
        session.execute(EndTacticalTurn(character_id=FIGHTER))
        refused_without_change(
            session, MoveCombatant(character_id=FIGHTER, path=((2, 0), (3, 0))), "tactical.turn.finished"
        )


class TestCombatants:
    def test_the_first_command_starts_a_turn_and_nobody_else_acts_until_it_ends(self):
        session = tactical_session(COMBATANTS, hold=True)
        park(session)
        declare(session)
        result = session.execute(MoveCombatant(character_id=THIEF, path=((2, 1), (3, 1))))
        assert codes(result)[0] == "tactical.turn.started"
        assert session.view(Visibility.PLAYER).encounter.tactical.acting == (THIEF,)
        refused_without_change(
            session, MoveCombatant(character_id=FIGHTER, path=((2, 0), (3, 0))), "tactical.turn.not_yours"
        )
        assert session.execute(MoveCombatant(character_id=THIEF, path=((3, 1), (4, 1)))).accepted
        assert session.execute(EndTacticalTurn(character_id=THIEF)).accepted
        assert session.execute(MoveCombatant(character_id=FIGHTER, path=((2, 0), (3, 0)))).accepted

    def test_ending_with_no_actor_passes_the_whole_party(self):
        session = tactical_session(COMBATANTS, hold=True)
        park(session)
        declare(session)
        result = session.execute(EndTacticalTurn())
        assert "tactical.round.ended" in codes(result)


class TestIndividual:
    def order(self, session):
        return session.battle.grid.round.order

    def test_only_the_combatant_whose_turn_it_is_may_act(self):
        session = tactical_session(INDIVIDUAL, hold=True)
        park(session)
        declare(session)
        acting = session.view(Visibility.PLAYER).encounter.tactical.acting
        assert len(acting) == 1
        other = next(member for member in (FIGHTER, THIEF, CLERIC, MAGIC_USER) if member not in acting)
        refused_without_change(session, EndTacticalTurn(character_id=other), "tactical.turn.not_yours")

    def test_a_delay_moves_the_member_to_the_end_once_a_round(self):
        session = tactical_session(INDIVIDUAL, hold=True)
        park(session)
        declare(session)
        (lead,) = session.view(Visibility.PLAYER).encounter.tactical.acting
        result = session.execute(EndTacticalTurn(character_id=lead, delay=True))
        assert codes(result)[0] == "tactical.turn.delayed"
        assert self.order(session)[-1] == lead
        while session.view(Visibility.PLAYER).encounter.tactical.acting != (lead,):
            (current,) = session.view(Visibility.PLAYER).encounter.tactical.acting
            assert session.execute(EndTacticalTurn(character_id=current)).accepted
        refused_without_change(session, EndTacticalTurn(character_id=lead, delay=True), "tactical.turn.already_delayed")

    def test_a_delay_needs_a_member_and_comes_before_any_move(self):
        session = tactical_session(INDIVIDUAL, hold=True)
        park(session)
        declare(session)
        refused_without_change(session, EndTacticalTurn(delay=True), "tactical.turn.delay_needs_actor")
        (lead,) = session.view(Visibility.PLAYER).encounter.tactical.acting
        x, y = where(session, lead)
        assert session.execute(MoveCombatant(character_id=lead, path=((x, y), (x + 1, y)))).accepted
        refused_without_change(session, EndTacticalTurn(character_id=lead, delay=True), "tactical.turn.already_acting")


# ---------------------------------------------------------------------- moving


class TestMovement:
    @pytest.fixture(params=ALL_RULESETS, ids=RULESET_IDS)
    def session(self, request):
        session = tactical_session(request.param, hold=True)
        park(session)
        declare(session)
        self.mover = session.view(Visibility.PLAYER).encounter.tactical.acting[0]
        x, y = 2, 1
        put(session, **{self.mover.replace("-", "_"): (x, y)})
        others = [member for member in (FIGHTER, THIEF, CLERIC, MAGIC_USER) if member != self.mover]
        for member, square in zip(others, [(0, 0), (0, 2), (0, 3)], strict=True):
            put(session, **{member.replace("-", "_"): square})
        return session

    def test_a_path_costs_two_a_straight_step_and_three_a_diagonal_and_the_mover_faces_its_last_step(self, session):
        budget = movement_left(session, self.mover)
        result = session.execute(MoveCombatant(character_id=self.mover, path=((2, 1), (3, 1), (4, 2))))
        assert result.accepted, result.rejections
        moved = next(event for event in result.events if event.code == "tactical.combatant.moved")
        assert moved.cost == 5 and moved.facing == "southeast"
        assert movement_left(session, self.mover) == budget - 5
        assert session.battle.grid.positions[self.mover].facing is Facing.SOUTHEAST

    def test_a_path_past_the_budget_is_refused_at_the_step_it_runs_out(self, session):
        budget = movement_left(session, self.mover)
        steps = budget // 2 + 1
        path = tuple((2 + index, 1) for index in range(steps + 1))
        rejection = refused_without_change(
            session, MoveCombatant(character_id=self.mover, path=path), "tactical.move.over_budget"
        )
        assert rejection.params["step"] == steps and rejection.params["left"] == budget

    def test_a_path_must_start_where_the_member_stands_and_take_a_step(self, session):
        refused_without_change(
            session, MoveCombatant(character_id=self.mover, path=((3, 1), (4, 1))), "tactical.move.wrong_start"
        )
        refused_without_change(
            session, MoveCombatant(character_id=self.mover, path=((2, 1),)), "tactical.move.no_steps"
        )

    def test_a_wall_a_cut_corner_and_a_blocked_square_stop_the_path(self, session):
        grid = session.battle.grid
        grid.battlefield = ROOM.model_copy(update={"blocked": ((3, 1),), "walls": ("3,2:west",)})
        rejection = refused_without_change(
            session, MoveCombatant(character_id=self.mover, path=((2, 1), (3, 1))), "tactical.move.illegal_step"
        )
        assert rejection.params == {"character": self.mover, "step": 1, "problem": "blocked"}
        rejection = refused_without_change(
            session, MoveCombatant(character_id=self.mover, path=((2, 1), (2, 2), (3, 2))), "tactical.move.illegal_step"
        )
        assert rejection.params["step"] == 2 and rejection.params["problem"] == "wall"
        rejection = refused_without_change(
            session, MoveCombatant(character_id=self.mover, path=((2, 1), (3, 0))), "tactical.move.illegal_step"
        )
        assert rejection.params["problem"] == "cut_corner"

    def test_an_ally_can_be_crossed_but_not_stopped_on(self, session):
        ally = next(member for member in (FIGHTER, THIEF) if member != self.mover)
        put(session, **{ally.replace("-", "_"): (3, 1)})
        rejection = refused_without_change(
            session, MoveCombatant(character_id=self.mover, path=((2, 1), (3, 1))), "tactical.move.illegal_step"
        )
        assert rejection.params["problem"] == "cannot_stop"
        assert session.execute(MoveCombatant(character_id=self.mover, path=((2, 1), (3, 1), (4, 1)))).accepted

    def test_a_move_stops_beside_an_able_enemy(self, session):
        put(session, monster_0001=(4, 1))
        rejection = refused_without_change(
            session,
            MoveCombatant(character_id=self.mover, path=((2, 1), (3, 1), (4, 1))),
            "tactical.move.illegal_step",
        )
        assert rejection.params["problem"] == "stopped"
        put(session, monster_0001=(4, 1))
        assert session.execute(MoveCombatant(character_id=self.mover, path=((2, 1), (3, 1)))).accepted

    def test_a_member_who_cannot_act_is_refused(self, session):
        member = next(member for member in session.party.members if member.id == self.mover)
        paralyse(member)
        refused_without_change(
            session, MoveCombatant(character_id=self.mover, path=((2, 1), (3, 1))), "tactical.actor.cannot_act"
        )

    def test_a_member_caught_in_a_web_can_act_but_not_move(self, session):
        member = next(member for member in session.party.members if member.id == self.mover)
        member.conditions = (
            *member.conditions,
            ActiveCondition(condition=Condition.ENTANGLED, effect_id="effect-9002"),
        )
        refused_without_change(
            session, MoveCombatant(character_id=self.mover, path=((2, 1), (3, 1))), "tactical.move.cannot_move"
        )

    def test_an_unknown_actor_is_refused(self, session):
        refused_without_change(
            session, MoveCombatant(character_id="character-0099", path=((2, 1), (3, 1))), "tactical.actor.unknown"
        )


class TestInMelee:
    """The SRD's "In Melee" rule: a combatant beside an enemy moves only by a fighting withdrawal or a retreat."""

    def engaged(self, ruleset, move=None):
        session = tactical_session(ruleset, hold=True)
        park(session)
        put(session, fighter=(4, 1), monster_0001=(5, 1))
        declare(session, *([(FIGHTER, move)] if move else []))
        lead = session.view(Visibility.PLAYER).encounter.tactical.acting
        if ruleset is INDIVIDUAL:
            while session.view(Visibility.PLAYER).encounter.tactical.acting != (FIGHTER,):
                session.execute(EndTacticalTurn(character_id=lead[0]))
                lead = session.view(Visibility.PLAYER).encounter.tactical.acting
        return session

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_member_in_melee_with_no_declaration_is_refused(self, ruleset):
        session = self.engaged(ruleset)
        rejection = refused_without_change(
            session, MoveCombatant(character_id=FIGHTER, path=((4, 1), (3, 1))), "tactical.move.in_melee"
        )
        assert rejection.params["enemy"] == "monster-0001"

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_withdrawal_moves_at_half_rate_and_never_nearer_the_enemy(self, ruleset):
        session = self.engaged(ruleset, "fighting_withdrawal")
        full = TestInMelee.full_budget(ruleset)
        assert movement_left(session, FIGHTER) == full // 2
        # The withdrawing member may step along the enemy, as long as no square is nearer it than the start.
        put(session, monster_0001=(5, 2))
        rejection = refused_without_change(
            session, MoveCombatant(character_id=FIGHTER, path=((4, 1), (4, 2), (3, 2))), "tactical.move.nearer_enemy"
        )
        assert rejection.params == {"character": FIGHTER, "step": 1, "enemy": "monster-0001"}
        assert session.execute(MoveCombatant(character_id=FIGHTER, path=((4, 1), (3, 1)))).accepted

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_retreat_moves_at_full_rate(self, ruleset):
        session = self.engaged(ruleset, "retreat")
        assert movement_left(session, FIGHTER) == TestInMelee.full_budget(ruleset)
        result = session.execute(MoveCombatant(character_id=FIGHTER, path=((4, 1), (3, 1), (3, 2))))
        assert result.accepted, result.rejections
        moved = next(event for event in result.events if event.code == "tactical.combatant.moved")
        assert moved.move == "retreat"

    @staticmethod
    def full_budget(ruleset) -> int:
        session = tactical_session(ruleset, hold=True)
        return movement_left(session, FIGHTER)


# ---------------------------------------------------------------------- the monsters


class TestMonsters:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_monsters_walk_to_the_nearest_member_they_see_and_draw_nothing(self, ruleset):
        session = tactical_session(ruleset)
        park(session)
        before = stream_state(session, MONSTER_ACTION_STREAM)
        declare(session)
        while session.battle.grid.round is not None:
            assert session.execute(EndTacticalTurn()).accepted
        assert stream_state(session, MONSTER_ACTION_STREAM) == before
        assert [where(session, monster) for monster in monster_ids(session)] != [(11, 3), (10, 3)]
        for monster in monster_ids(session):
            assert session.battle.grid.positions[monster].facing in {Facing.WEST, Facing.NORTHWEST, Facing.SOUTHWEST}

    def test_a_monster_beside_a_member_stays_put(self):
        session = tactical_session(PHASES)
        park(session)
        put(session, monster_0001=(3, 0))
        declare(session)
        while session.battle.grid.round is not None:
            session.execute(EndTacticalTurn())
        assert where(session, "monster-0001") == (3, 0)

    def test_a_monster_that_reaches_a_member_stops_beside_it(self):
        session = tactical_session(PHASES)
        park(session)
        put(session, monster_0001=(5, 0), monster_0002=(11, 3))  # the second stays far off
        declare(session)
        while session.battle.grid.round is not None:
            session.execute(EndTacticalTurn())
        assert where(session, "monster-0001") in {(3, 0), (3, 1)}

    def test_the_monsters_turns_do_the_same_work_on_a_bigger_field(self, monkeypatch):
        # The search for a monster's move stops at its target, so a field four times as wide costs no more steps
        # checked. Counting terrain checks, not time, keeps the test exact on any machine (#760).
        def round_on(side: int) -> tuple[int, dict]:
            walls = ("12,6:west", "12,7:west", "12,8:west", "12,9:west")
            field = Battlefield(width=side, height=side, walls=walls)
            session = tactical_session(PHASES, count=6, field=field, party_anchor=(6, 8), monster_anchor=(18, 8))
            checked = 0
            original = kernel._Grid.step_problem

            def counted(grid, square, facing):
                nonlocal checked
                checked += 1
                return original(grid, square, facing)

            monkeypatch.setattr(kernel._Grid, "step_problem", counted)
            declare(session)
            while session.battle.grid.round is not None:
                assert session.execute(EndTacticalTurn()).accepted
            monkeypatch.setattr(kernel._Grid, "step_problem", original)
            return checked, {monster: where(session, monster) for monster in monster_ids(session)}

        small, small_squares = round_on(32)
        large, large_squares = round_on(128)
        assert small_squares == large_squares
        assert any(square[0] < 18 for square in small_squares.values())
        assert large == small


# ---------------------------------------------------------------------- surprise


class TestSurprise:
    def test_the_monsters_free_round_runs_inside_the_start_of_the_battle(self):
        for seed in range(200):
            session = GameSession_new(PHASES, seed)
            instances = session.spawn("goblin", 2)
            events = encounter_module.start_encounter(
                session,
                groups=[("goblin", instances)],
                kind="spawned",
                distance_feet=10,
                monsters_roll_surprise=False,
                pinned_stance=ReactionResult.ATTACKS,
            )
            surprised = [event for event in events if event.code == "encounter.surprise.rolled"]
            if surprised and surprised[-1].surprised and session.mode is SessionMode.TACTICAL:
                break
        else:
            pytest.fail("no seed in range had the monsters surprise the party")
        event_codes = [event.code for event in events]
        opened = event_codes.index("tactical.round.opened")
        assert "tactical.round.ended" in event_codes[opened:]
        assert "combat.initiative.rolled" not in event_codes[opened:]
        turns = [event.combatant_id for event in events if event.code == "tactical.turn.started"]
        assert set(turns) <= set(monster_ids(session))
        assert session.battle.round == 1 and session.battle.grid.round is None

    def test_a_field_is_refused_after_the_free_round(self):
        session = tactical_session(PHASES)
        session.battle.round = 1
        refused_without_change(
            session,
            SetBattlefield(battlefield=ROOM, party_anchor=(2, 1), monster_anchor=(9, 1)),
            "tactical.field.round_declared",
        )

    def test_monsters_the_party_surprised_lose_their_first_round(self):
        session = tactical_session(PHASES, hold=True)
        declare(session)
        assert session.battle.grid.round.monsters_held
        while session.battle.grid.round is not None:
            result = session.execute(EndTacticalTurn())
            assert "tactical.combatant.moved" not in codes(result)
        declare(session)
        assert not session.battle.grid.round.monsters_held


# ---------------------------------------------------------------------- the explicit field


class TestTheExplicitField:
    def test_a_field_set_in_the_encounter_is_stored_for_the_battle(self):
        session = tactical_session(engage=False, field=None)
        small = Battlefield(width=6, height=2)
        result = session.execute(SetBattlefield(battlefield=small, party_anchor=(0, 0), monster_anchor=(5, 1)))
        assert codes(result) == ["tactical.field.stored"]
        session.execute(EngageBattle())
        grid = session.battle.grid
        assert grid.battlefield == small and grid.field is None
        assert grid.party_anchor == (0, 0) and grid.monster_anchor == (5, 1)

    def test_a_field_set_before_the_first_round_replaces_the_field_and_places_everyone_again(self):
        session = tactical_session(field=None)
        result = session.execute(SetBattlefield(battlefield=ROOM, party_anchor=(1, 1), monster_anchor=(10, 2)))
        assert codes(result)[0] == "tactical.field.supplied"
        assert session.battle.grid.battlefield == ROOM and session.battle.grid.field is None
        assert where(session, FIGHTER) == (1, 1)

    def test_a_field_is_refused_once_a_round_is_declared(self):
        session = tactical_session(hold=True)
        declare(session)
        refused_without_change(
            session,
            SetBattlefield(battlefield=ROOM, party_anchor=(1, 1), monster_anchor=(10, 2)),
            "tactical.field.round_declared",
        )

    def test_a_field_is_refused_under_the_abstract_combat_mode(self):
        session = GameSession_new(Ruleset(), 5)
        instances = session.spawn("goblin", 1)
        encounter_module.start_encounter(
            session,
            groups=[("goblin", instances)],
            kind="spawned",
            distance_feet=40,
            monsters_roll_surprise=False,
            party_aware=True,
            pinned_stance=ReactionResult.HOSTILE,
        )
        refused_without_change(
            session,
            SetBattlefield(battlefield=ROOM, party_anchor=(1, 1), monster_anchor=(10, 2)),
            "tactical.field.abstract",
        )
        assert session.execute(EngageBattle()).accepted
        refused_without_change(
            session,
            SetBattlefield(battlefield=ROOM, party_anchor=(1, 1), monster_anchor=(10, 2)),
            "session.command.wrong_mode",
        )

    def test_the_anchors_must_be_open_squares_apart(self):
        session = tactical_session(engage=False, field=None)
        blocked = Battlefield(width=6, height=2, blocked=((5, 1),))
        rejection = refused_without_change(
            session,
            SetBattlefield(battlefield=blocked, party_anchor=(0, 0), monster_anchor=(5, 1)),
            "tactical.field.bad_anchor",
        )
        assert rejection.params == {"anchor": "monsters"}
        refused_without_change(
            session,
            SetBattlefield(battlefield=blocked, party_anchor=(0, 0), monster_anchor=(0, 0)),
            "tactical.field.same_anchors",
        )


class TestEntering:
    def test_members_with_no_square_wait_and_enter_when_one_frees_up(self):
        corridor = Battlefield(width=3, height=1)
        session = tactical_session(field=corridor, party_anchor=(0, 0), monster_anchor=(2, 0), count=1, hold=True)
        grid = session.battle.grid
        assert grid.waiting, "a one-square-wide field can't take the whole party"
        waiting = list(grid.waiting)
        assert session.view(Visibility.PLAYER).encounter.tactical.waiting == tuple(
            member for member in waiting if member.startswith("character-")
        )
        placed = next(member for member in grid.positions if member.startswith("character"))
        positions = dict(grid.positions)
        positions.pop(placed)
        grid.positions = positions
        result = session.execute(DeclareTacticalRound())
        assert "tactical.combatant.entered" in codes(result)
        assert waiting[0] in session.battle.grid.positions


# ---------------------------------------------------------------------- a battle on a hex


def hex_session(*spawns, hold=False, seed=3):
    """A tactical game on a hex, with the monsters attacking and nobody surprised."""
    session = start(seed=seed, ruleset=PHASES)
    play(session, SetOut(), *spawns)
    if hold:
        session.battle.monsters_hold_rounds = 1
    return session


def reinforcements(distance: int, count: int = 1, template: str = "orc") -> SpawnMonsters:
    return SpawnMonsters(template_id=template, count_fixed=count, distance_feet=distance)


def approached(events) -> list[tuple[str, int]]:
    return [(event.group_id, event.distance_feet) for event in events if event.code == "tactical.group.approached"]


def shown(session) -> list[tuple[int | None, bool]]:
    """Each group's distance in the player view, and whether it's still on its way."""
    return [(group.distance_feet, group.approaching) for group in session.view(Visibility.PLAYER).encounter.groups]


def entered(events) -> list[str]:
    return [event.combatant_id for event in events if event.code == "tactical.combatant.entered"]


class TestApproaching:
    def test_a_group_comes_nearer_each_round_and_enters_the_round_after_it_reaches_120_feet(self):
        session = hex_session(attackers("orc", 1, 120), hold=True)
        play(session, reinforcements(300, count=2), reinforcements(60))
        grid = session.battle.grid
        _, far, near = session.encounter.groups
        assert (grid.approaching, grid.waiting) == ({far.id: 300}, near.monster_ids), "each monster is queued once"
        assert shown(session) == [(120, False), (300, True), (None, False)]
        seen = session.view(Visibility.PLAYER).encounter
        assert [group.waiting_or_unseen for group in seen.groups] == [False, False, True]
        assert seen.tactical.monster_entry == (36, 12)
        session = load_game(save_game(session))

        held = [*play(session, DeclareTacticalRound()), *finish_round(session)]
        assert (approached(held), entered(held)) == ([], near.monster_ids)
        assert not session.view(Visibility.PLAYER).encounter.groups[2].waiting_or_unseen
        moved = [*play(session, DeclareTacticalRound()), *finish_round(session)]
        assert (approached(moved), entered(moved)) == ([(far.id, 180)], [])
        assert (shown(session)[1], session.view(Visibility.REFEREE).battle.grid.approaching) == (
            (180, True),
            {far.id: 180},
        )
        arrived = [*play(session, DeclareTacticalRound()), *finish_round(session)]
        assert (approached(arrived), entered(arrived)) == ([(far.id, 120)], [])
        assert not any(getattr(event, "attacker_id", None) in far.monster_ids for event in arrived)
        assert (session.battle.grid.waiting, shown(session)[1]) == ([], (120, True)), "it's still on its way"
        views = [session.view(viewer) for viewer in Visibility]
        session = load_game(save_game(session))
        assert [session.view(viewer) for viewer in Visibility] == views
        came = play(session, DeclareTacticalRound())
        assert (approached(came), entered(came)) == ([], far.monster_ids)
        squares = [event.square for event in came if event.code == "tactical.combatant.entered"]
        assert squares == [(36, 12), (36, 11)], "they come on at the east edge, wherever the party is"
        assert "approaching" not in save_game(session)["payload"]["run"]["battle"]["grid"]

    def test_an_invisible_group_and_one_waiting_to_enter_look_alike(self):
        session = hex_session(attackers("orc", 1, 120))
        play(session, reinforcements(60))
        monster = session.combatant(session.encounter.groups[0].monster_ids[0])
        grant_condition(monster, Condition.INVISIBLE, None)
        assert [group.waiting_or_unseen for group in session.view(Visibility.PLAYER).encounter.groups] == [True, True]
        kill(monster)
        assert [group.waiting_or_unseen for group in session.view(Visibility.PLAYER).encounter.groups] == [False, True]

    def test_a_group_whose_survivor_has_left_the_grid_isnt_waiting(self):
        from osrlib.crawl._tactical_turns import _leave

        session = hex_session(attackers("orc", 2, 120), reinforcements(60))
        grid = session.battle.grid
        group = session.encounter.groups[0]
        runner, cornered = group.monster_ids
        group.fleeing = True
        _leave(session, grid, runner, grid.battlefield.exits[0])
        kill(session.combatant(cornered))
        view = session.view(Visibility.PLAYER).encounter.groups[0]
        assert view.count == 1 and not view.fled and not view.waiting_or_unseen

    def test_a_supplied_anchor_cannot_locate_an_unseen_monster(self):
        session = hex_session(attackers("pixie", 1, 120))
        play(session, SetBattlefield(battlefield=ROOM, party_anchor=(2, 1), monster_anchor=(9, 1)))
        pixie = session.combatant(session.encounter.groups[0].monster_ids[0])
        grant_condition(pixie, Condition.INVISIBLE, None)
        assert session.view(Visibility.PLAYER).encounter.tactical.monster_entry is None
        play(session, reinforcements(400))
        view = session.view(Visibility.PLAYER).encounter
        assert view.groups[0].waiting_or_unseen and view.groups[1].approaching
        assert view.tactical.monster_entry is None

    def test_the_nearest_group_arrives_at_once_when_no_monster_is_left_on_the_field(self):
        session = hex_session(attackers("orc", 1, 120))
        play(session, reinforcements(600), reinforcements(500), reinforcements(60))
        first, far, nearer, waiting = session.encounter.groups
        kill(session.combatant(first.monster_ids[0]))
        events = play(session, DeclareTacticalRound())
        assert approached(events) == [(far.id, 480), (nearer.id, 380)], "one is waiting"
        finish_round(session)
        for monster_id in waiting.monster_ids:
            kill(session.combatant(monster_id))
        events = [*play(session, DeclareTacticalRound()), *finish_round(session)]
        assert (approached(events), entered(events)) == ([(far.id, 360), (nearer.id, 120)], [])
        assert entered(play(session, DeclareTacticalRound())) == nearer.monster_ids

    def test_a_waiting_group_that_fled_doesnt_hold_up_the_next(self):
        session = hex_session(attackers("orc", 1, 120))
        play(session, reinforcements(600), reinforcements(60))
        near, far, waiting = session.encounter.groups
        play(session, *(SetGroupMorale(group_id=group.id, score=2) for group in (near, waiting)))
        assert session.battle.grid.waiting == waiting.monster_ids
        assert approached(play(session, DeclareTacticalRound())) == [(far.id, 120)]

    def test_the_players_hear_of_an_unseen_group_as_they_do_in_an_abstract_battle(self):
        """The abstract battle tells them the count and distance of every group, whatever they can see."""
        session = hex_session(attackers("orc", 1, 600), reinforcements(900, count=2))
        far = session.encounter.groups[1]
        for monster_id in far.monster_ids:
            grant_condition(session.combatant(monster_id), Condition.INVISIBLE, None)
        moves = play(session, ResolveBattleRound(declarations=hold_all(session)))
        moved = next(player_copy(event) for event in moves if getattr(event, "group_id", None) == far.id)
        assert (moved.code, moved.count, moved.distance_feet) == ("battle.group.moved", 2, 780)
        assert (session.view(Visibility.PLAYER).encounter.groups[1].count, shown(session)[1]) == (2, (780, False))
        play(session, reinforcements(90), DeclareTacticalRound())
        told = [player_copy(event) for event in session.event_log if event.code == "tactical.group.approached"]
        assert [(one.count, one.distance_feet) for one in told if one.group_id == far.id] == [(2, 780), (2, 660)]
        assert (session.view(Visibility.PLAYER).encounter.groups[1].count, shown(session)[1]) == (2, (660, True))

    def test_a_group_that_runs_escapes_and_leaves_its_helpless_behind(self):
        session = hex_session(attackers("orc", 1, 120))
        play(session, reinforcements(400, count=2))
        near, far = session.encounter.groups
        runner, helpless = far.monster_ids
        play(session, DeclareTacticalRound())
        finish_round(session)
        far.fleeing = True
        paralyse(session.combatant(helpless))
        events = play(session, DeclareTacticalRound())
        assert [event.group_id for event in events if event.code == "battle.side.escaped"] == [far.id]
        left = session.encounter.groups[-1]
        assert (left.monster_ids, session.battle.grid.approaching) == ([helpless], {left.id: 280})
        assert [event.distance_feet for event in events if event.code == "battle.group.left_behind"] == [280]
        assert not approached(events), "nobody in the group can move"
        load_game(save_game(session))
        finish_round(session)
        kill(session.combatant(near.monster_ids[0]))
        kill(session.combatant(helpless))
        events = play(session, AdvanceTime(n=1, unit="round"), DeclareTacticalRound())
        events.extend(finish_round(session))
        assert "battle.ended.victory" in [event.code for event in events]

    def test_monsters_turned_on_the_way_split_off_where_their_group_is(self):
        session = hex_session(attackers("orc", 1, 120))
        play(session, reinforcements(600, count=2), DeclareTacticalRound())
        finish_round(session)
        far = session.encounter.groups[1]
        grant_condition(session.combatant(far.monster_ids[0]), Condition.TURNED, None)
        events = [*play(session, DeclareTacticalRound()), *finish_round(session)]
        split = next(event for event in events if event.code == "battle.side.fled")
        assert (split.source_group_id, split.distance_feet) == (far.id, 360)
        assert session.battle.grid.approaching == {far.id: 360, split.group_id: 360}

    def test_a_monster_that_cant_walk_doesnt_escape(self):
        session = hex_session(attackers("yellow_mould", 1, 240))
        mould = session.encounter.groups[0]
        mould.fleeing = True
        events = play(session, reinforcements(90), DeclareTacticalRound())
        assert "battle.side.escaped" not in [event.code for event in events]
        assert session.battle.grid.approaching == {mould.id: 240}

    def test_a_group_the_referee_sends_away_stops_approaching(self):
        session = hex_session(attackers("orc", 1, 120))
        play(session, reinforcements(400))
        far = session.encounter.groups[1]
        play(session, SetGroupMorale(group_id=far.id, score=2))
        assert far.fled and not session.battle.grid.approaching
        load_game(save_game(session))

    def test_a_waiting_monster_enters_past_the_squares_around_the_anchor(self):
        session = hex_session(attackers("orc", 1, 120))
        play(session, reinforcements(60))
        grid = session.battle.grid
        x, y = grid.monster_anchor
        first = session.encounter.groups[0].monster_ids
        first += [session.spawn("goblin", 1)[0].id]
        crowd = [*(member.id for member in session.party.members), *first]
        ring = [(x + dx, y + dy) for dy in (-1, 0, 1) for dx in (-1, 0)]
        put(session, **{who.replace("-", "_"): square for who, square in zip(crowd, ring, strict=True)})
        late = session.encounter.groups[1].monster_ids
        assert entered(play(session, DeclareTacticalRound())) == late
        placed = next(event for event in session.event_log if event.code == "tactical.combatant.entered")
        assert placed.square == (x, y - 2), "the first of the nearest, by row and then column"

    @pytest.mark.parametrize(
        ("supplied", "taken", "expected"),
        [
            (False, [(36, 12), (36, 11), (36, 13), (35, 12)], [(36, 10), (36, 14), (36, 9)]),
            (False, [(36, y) for y in range(25)], [(35, 12), (35, 11), (35, 13)]),
            (True, [(36, 12), (36, 11), (36, 13), (35, 12)], [(35, 11), (35, 13), (36, 10)]),
        ],
        ids=["edge-first", "edge-full", "supplied"],
    )
    def test_later_monsters_fill_the_edge_of_the_open_field_first(self, supplied, taken, expected):
        session = hex_session(attackers("orc", max(1, len(taken) - 4), 120))
        if supplied:
            field = open_field()
            play(session, SetBattlefield(**{name: getattr(field, name) for name in SuppliedField.model_fields}))
        crowd = [who.replace("-", "_") for who in session.battle.grid.positions]
        put(session, **dict(zip(crowd, taken, strict=False)))
        play(session, reinforcements(60, count=3), DeclareTacticalRound())
        squares = [event.square for event in session.event_log if event.code == "tactical.combatant.entered"]
        assert squares == expected

    def test_a_save_without_the_referees_field_still_enters_by_its_grid(self):
        session = hex_session(attackers("orc", 1, 120))
        field = Battlefield(width=12, height=5, origin=(0, 10))
        play(session, SetBattlefield(battlefield=field, party_anchor=(2, 12), monster_anchor=(11, 12)))
        play(session, reinforcements(60))
        document = save_game(session)
        assert document["payload"]["run"]["encounter"].pop("supplied_field")
        session = load_game(document)
        play(session, DeclareTacticalRound())
        squares = [event.square for event in session.event_log if event.code == "tactical.combatant.entered"]
        assert squares == [(10, 12)]
        for viewer in Visibility:
            session.view(viewer)

    def test_a_group_with_no_free_square_to_enter_stays_120_feet_away(self):
        session = hex_session(attackers("orc", 1, 120))
        pair = Battlefield(width=2, height=1)
        play(session, SetBattlefield(battlefield=pair, party_anchor=(0, 0), monster_anchor=(1, 0)), reinforcements(600))
        play(session, SetGroupMorale(group_id=session.encounter.groups[0].id, score=2))
        for _ in range(3):
            events = [*play(session, DeclareTacticalRound()), *finish_round(session)]
            assert (shown(session)[1], session.battle.grid.waiting[2:]) == ((120, True), [])
        assert not approached(events)
        load_game(save_game(session))


class TestTheSwitch:
    def test_a_monster_that_fell_before_it_lies_on_the_field(self):
        session = hex_session(attackers("orc", 2, 180))
        group = session.encounter.groups[0]
        slain, other = group.monster_ids
        play(session, SetGroupMorale(group_id=group.id, score=12))
        kill(session.combatant(slain))
        round_ = play(session, ResolveBattleRound(declarations=hold_all(session)))
        placed = [event.combatant_id for event in round_ if event.code == "tactical.combatant.placed"]
        assert other in placed and slain not in placed
        tactical = session.view(Visibility.PLAYER).encounter.tactical
        assert where(session, slain) == where(session, other), "a body fills no square"
        assert [body.id for body in tactical.bodies] == [slain]
        load_game(save_game(session))
        session.battle.monsters_hold_rounds = 1
        x, y = where(session, slain)
        put(session, fighter=(x - 1, y))
        play(session, DeclareTacticalRound())
        blow = TacticalAction(character_id=FIGHTER, action="attack", targets=(slain,))
        struck = play(session, TakeTacticalAction(action=blow))
        assert "battle.fallen.struck" in [event.code for event in struck]

    def test_it_reports_how_far_a_group_is_from_the_member_who_went_to_meet_it(self):
        session = hex_session(attackers("orc", 1, 600))
        far = session.encounter.groups[0]
        ahead = BattleDeclaration(character_id=FIGHTER, action="move", move="close", target_group_id=far.id)
        play(session, ResolveBattleRound(declarations=hold_all(session, extra=(ahead,))))
        assert far.distance_feet == 480, "from the party line"
        assert approached(play(session, reinforcements(90))) == [(far.id, 360)]

    def test_a_spawn_near_the_party_causes_it(self):
        session = hex_session(attackers("orc", 1, 600))
        assert session.mode is SessionMode.BATTLE
        events = play(session, reinforcements(90))
        far, near = session.encounter.groups
        placed = [event.combatant_id for event in events if event.code == "tactical.combatant.placed"]
        assert placed == [*(member.id for member in session.party.members), *near.monster_ids]
        assert [event.code for event in events[-7:]] == [
            "tactical.field.open",
            *["tactical.combatant.placed"] * 5,
            "tactical.group.approached",
        ]
        assert (approached(events), session.battle.grid.waiting) == ([(far.id, 600)], [])
        field = next(event for event in events if event.code == "tactical.field.open")
        copy = player_copy(field)
        assert (copy.width, copy.height) == (37, 25)
        assert session.battle.grid.approaching == {far.id: 600}

    def test_the_referee_can_supply_the_field_until_the_first_round_on_the_grid(self):
        session = hex_session(attackers("orc", 1, 180))
        field = SetBattlefield(battlefield=ROOM, party_anchor=(2, 1), monster_anchor=(9, 1))
        assert [event.code for event in play(session, field)] == ["tactical.field.stored"]
        events = play(session, ResolveBattleRound(declarations=hold_all(session)), reinforcements(400))
        assert "tactical.field.supplied" in [event.code for event in events]
        approaching = dict(session.battle.grid.approaching)
        for anchor in ((10, 2), (9, 1)):
            play(session, field.model_copy(update={"monster_anchor": anchor}))
            grid = session.battle.grid
            assert (grid.monster_anchor, grid.opened_after, grid.approaching) == (anchor, 1, approaching)
            assert session.view(Visibility.PLAYER).encounter.tactical.monster_entry == anchor
        session.battle.monsters_hold_rounds = 1
        play(session, DeclareTacticalRound())
        refused_without_change(session, field, "tactical.field.round_declared")
        finish_round(session)
        refused_without_change(session, field, "tactical.field.round_declared")


# ---------------------------------------------------------------------- leaving by an exit


def corridor_adventure() -> Adventure:
    """A corridor 20 cells long running east and west, the party in its middle, lit by daylight."""
    edges = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 20)}
    level = LevelSpec(number=1, width=20, height=1, entrance=(10, 0), edges=edges, light="daylight")
    return Adventure(
        name="Corridor",
        town=TownSpec(name="Town", travel_turns={"crypt": 1}),
        dungeons=(DungeonSpec(id="crypt", name="Crypt", levels=(level,)),),
    )


def corridor_session(template: str, ruleset=PHASES, seed=3):
    from osrlib.crawl.session import GameSession

    session = GameSession.new(build_party(), corridor_adventure(), seed=seed, ruleset=ruleset)
    session.execute(EnterDungeon(dungeon_id="crypt"))
    session.execute(TurnParty(facing=Direction.EAST))
    instances = session.spawn(template, 1)
    encounter_module.start_encounter(
        session,
        groups=[(template, instances)],
        kind="spawned",
        distance_feet=40,
        monsters_roll_surprise=False,
        party_aware=True,
        pinned_stance=ReactionResult.HOSTILE,
    )
    session.execute(EngageBattle())
    session.battle.monsters_hold_rounds = 1
    assert session.mode is SessionMode.TACTICAL
    return session


def at(session, x: int, y: int) -> tuple[int, int]:
    """The square `x` squares east and `y` squares south of the battlefield's northwest square."""
    ox, oy = session.battle.grid.battlefield.origin
    return (ox + x, oy + y)


def west_exit(session, y: int = 0) -> str:
    """The key of the west edge of the battlefield's westernmost square in row `y` from its north edge."""
    ox, oy = session.battle.grid.battlefield.origin
    return f"{ox},{oy + y}:west"


def exit_cell(session, key: str) -> tuple[int, int]:
    return next(found.cell for found in session.battle.grid.field.exits if key in found.square_edges)


def run_west(session, exit_side: str = "west"):
    """Walk every member on the field to the west end and out, in one round if their budgets allow."""
    grid = session.battle.grid
    results = []
    for member in [member.id for member in session.party.members if member.id in grid.positions]:
        x, y = where(session, member)
        west = grid.battlefield.origin[0]
        path = tuple((column, y) for column in range(x, west - 1, -1))
        results.append(session.execute(MoveCombatant(character_id=member, path=path, exit=f"{west},{y}:{exit_side}")))
        if session.battle is None:
            break
    return results


class TestLeaving:
    def test_a_member_leaves_the_field_by_an_exit(self):
        session = corridor_session("goblin")
        declare(session)
        put(session, fighter=at(session, 1, 0))
        path = (at(session, 1, 0), at(session, 0, 0))
        result = session.execute(MoveCombatant(character_id=FIGHTER, path=path, exit=west_exit(session)))
        assert result.accepted, result.rejections
        assert codes(result)[:3] == ["tactical.combatant.moved", "tactical.combatant.left", "tactical.turn.ended"]
        assert FIGHTER not in session.battle.grid.positions
        assert session.view(Visibility.PLAYER).encounter.tactical.left == (FIGHTER,)

    def test_an_exit_must_be_beside_the_last_square(self):
        session = corridor_session("goblin")
        declare(session)
        put(session, fighter=at(session, 1, 0))
        refused_without_change(
            session,
            MoveCombatant(character_id=FIGHTER, path=(at(session, 1, 0),), exit=west_exit(session)),
            "tactical.move.no_exit",
        )

    def test_when_every_able_member_has_left_the_party_flees_and_evades_slower_monsters(self):
        session = corridor_session("goblin")
        declare(session)
        for member, square in zip((FIGHTER, THIEF, CLERIC, MAGIC_USER), [(1, 0), (0, 0), (1, 1), (0, 1)], strict=True):
            put(session, **{member.replace("-", "_"): at(session, *square)})
        cell = exit_cell(session, west_exit(session))
        results = run_west(session)
        assert "encounter.evasion.succeeded" in codes(results[-1])
        assert session.mode is SessionMode.EXPLORING
        # The party takes the cell inside the exit, then the evasion carries it on through the exit.
        assert session.dungeon_state.location.position == (cell[0] - 1, 0)

    def test_flight_from_faster_monsters_opens_a_pursuit_from_the_exit(self):
        session = corridor_session("normal_wolf")
        declare(session)
        for member, square in zip((FIGHTER, THIEF, CLERIC, MAGIC_USER), [(1, 0), (0, 0), (1, 1), (0, 1)], strict=True):
            put(session, **{member.replace("-", "_"): at(session, *square)})
        cell = exit_cell(session, west_exit(session))
        results = run_west(session)
        assert session.mode is SessionMode.ENCOUNTER
        assert session.battle is None
        pursuit = session.encounter.pursuit
        assert pursuit is not None
        assert session.encounter.fled_through is Direction.WEST
        assert session.dungeon_state.location.position == cell
        assert "tactical.combatant.left" in codes(results[-1])


# ---------------------------------------------------------------------- the view


class TestTheView:
    def test_the_view_shows_the_field_the_squares_and_whose_turn_it_is(self):
        session = tactical_session(PHASES, hold=True)
        park(session)
        declare(session)
        view = session.view(Visibility.PLAYER).encounter.tactical
        assert (view.width, view.height, view.exits, view.seen) == (12, 4, ROOM.exits, None)
        assert view.round_open
        listed = {combatant.id: combatant for combatant in view.combatants}
        assert listed[FIGHTER].square == (2, 0) and listed[FIGHTER].group_id is None
        assert set(view.movement_left) == {FIGHTER, THIEF, CLERIC, MAGIC_USER}

    def test_a_monster_behind_a_wall_is_listed_and_seen_by_nobody(self):
        session = tactical_session(PHASES, hold=True)
        park(session)
        grid = session.battle.grid
        grid.battlefield = ROOM.model_copy(update={"walls": tuple(f"10,{y}:west" for y in range(4))})
        view = session.view(Visibility.PLAYER).encounter
        listed = [combatant.id for combatant in view.tactical.combatants if combatant.group_id is not None]
        assert listed == monster_ids(session)
        assert view.groups[0].seen_by == ()
        assert view.groups[0].distance_feet is not None

    def test_an_invisible_monster_is_withheld(self):
        session = tactical_session(PHASES, hold=True)
        park(session)
        afflict(session.combatant("monster-0001"), Condition.INVISIBLE)
        view = session.view(Visibility.PLAYER).encounter.tactical
        assert [combatant.id for combatant in view.combatants if combatant.group_id is not None] == ["monster-0002"]

    def test_a_derived_field_shows_only_the_squares_of_cells_the_party_has_seen(self):
        session = tactical_session(PHASES, field=None)
        grid = session.battle.grid
        view = session.view(Visibility.PLAYER).encounter.tactical
        assert view.seen is not None
        memory = session.dungeon_state
        cells = {tuple(cell) for source in (memory.explored, memory.seen) for cell in source.get("delve:1", ())}
        shown = {member.square for member in view.combatants}
        for square in view.seen:
            assert grid.field.cell_of(square) in cells or square in shown
        assert set(view.blocked) <= set(view.seen)


# ---------------------------------------------------------------------- saves


def saved(session) -> dict:
    return json.loads(json.dumps(save_game(session)))


class TestSaves:
    def test_a_battle_saved_mid_round_loads_and_plays_on_identically(self):
        session = tactical_session(COMBATANTS, hold=True)
        park(session)
        declare(session)
        session.execute(MoveCombatant(character_id=THIEF, path=((2, 1), (3, 1))))
        restored = load_game(saved(session))
        assert session_state(restored) == session_state(session)
        for game in (session, restored):
            game.execute(EndTacticalTurn(character_id=THIEF))
            game.execute(EndTacticalTurn())
        assert session_state(restored) == session_state(session)

    @pytest.mark.parametrize(
        ("edit", "message"),
        [
            (
                lambda grid: grid["positions"].update({"monster-9999": {"square": [5, 1], "facing": "west"}}),
                "no combatant",
            ),
            (lambda grid: grid["positions"][FIGHTER].update({"square": [40, 1]}), "off the field"),
            (
                lambda grid: grid["positions"][THIEF].update({"square": list(grid["positions"][FIGHTER]["square"])}),
                "same square",
            ),
            (lambda grid: grid["round"]["order"].append("character-0099"), "round order"),
            (lambda grid: grid["waiting"].append("monster-9999"), "waiting"),
            (lambda grid: grid.update({"party_anchor": [99, 99]}), "anchor"),
            (lambda grid: grid.update({"opened_after": 1}), "isn't on a hex"),
        ],
        ids=[
            "unknown-id",
            "off-field",
            "shared-square",
            "order-names-nobody",
            "unknown-waiting",
            "bad-anchor",
            "opened-late",
        ],
    )
    def test_a_save_whose_grid_disagrees_is_refused(self, edit, message):
        session = tactical_session(PHASES, hold=True)
        declare(session)
        document = saved(session)
        edit(document["payload"]["run"]["battle"]["grid"])
        with pytest.raises(ContentValidationError, match=message):
            load_game(document)

    def test_a_save_in_tactical_mode_without_a_grid_is_refused(self):
        session = tactical_session(PHASES)
        document = saved(session)
        document["payload"]["run"]["battle"]["grid"] = None
        with pytest.raises(ContentValidationError, match="no grid"):
            load_game(document)

    def test_a_save_in_battle_mode_with_a_grid_is_refused(self):
        session = tactical_session(PHASES)
        document = saved(session)
        document["payload"]["run"]["mode"] = "battle"
        with pytest.raises(ContentValidationError, match="has a grid"):
            load_game(document)


# ---------------------------------------------------------------------- a scripted battle


def scripted_battle(seed: int = 11):
    """Play a whole tactical battle by commands alone, from the spawn to the party's flight, and return the session.

    The script reads the session to choose each command, so it adapts to the initiative the seed rolls, but every
    choice lands in the command log as an ordinary command.
    """
    from osrlib.crawl.session import GameSession

    session = GameSession.new(build_party(), corridor_adventure(), seed=seed, ruleset=PHASES)
    session.execute(EnterDungeon(dungeon_id="crypt"))
    session.execute(TurnParty(facing=Direction.EAST))
    session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=60))
    if session.mode is SessionMode.ENCOUNTER:
        session.execute(EngageBattle())
    for _ in range(30):
        if session.mode is not SessionMode.TACTICAL:
            break
        grid = session.battle.grid
        if grid.round is None:
            withdrawals = []
            assert session.execute(DeclareTacticalRound(declarations=tuple(withdrawals))).accepted
            continue
        acting = session.view(Visibility.PLAYER).encounter.tactical.acting
        west = grid.battlefield.origin[0]
        moved = False
        for member in acting:
            x, y = where(session, member)
            left = movement_left(session, member)
            steps = min(x - west, left // 2)
            if steps == 0 and x == west:
                result = session.execute(MoveCombatant(character_id=member, path=((x, y),), exit=f"{west},{y}:west"))
            else:
                path = tuple((x - step, y) for step in range(steps + 1))
                exit_key = f"{west},{y}:west" if steps == x - west and left >= 2 * steps + 2 else None
                result = session.execute(MoveCombatant(character_id=member, path=path, exit=exit_key))
            if result.accepted:
                moved = True
                break
        if not moved:
            assert session.execute(EndTacticalTurn()).accepted
    return session


@pytest.fixture(scope="module")
def played():
    session = scripted_battle()
    assert session.mode is not SessionMode.TACTICAL, "the scripted battle must end"
    return session


class TestAScriptedBattle:
    def test_the_battle_ends_in_the_party_s_flight(self, played):
        kinds = {entry.command_type for entry in played.command_log}
        assert {"declare_tactical_round", "move_combatant"} <= kinds
        assert played.battle is None and played.encounter is None
        assert played.mode is SessionMode.EXPLORING

    def test_a_replay_of_the_command_log_rebuilds_the_session(self, played):
        replayed = replay_game(
            11,
            party_to_document(build_party().members),
            corridor_adventure(),
            PHASES,
            played.command_log,
        )
        assert session_state(replayed) == session_state(played)

    def test_a_save_at_every_command_boundary_plays_on_identically(self, played):
        log = played.command_log
        for index in range(len(log) + 1):
            prefix = replay_game(
                11, party_to_document(build_party().members), corridor_adventure(), PHASES, log[:index]
            )
            restored = load_game(saved(prefix))
            assert session_state(restored) == session_state(prefix), index
            for entry in log[index:]:
                assert restored.execute(entry).accepted, (index, entry.command_type)
            assert session_state(restored) == session_state(played), index


# ---------------------------------------------------------------------- settling the order after any command


class TestSettlingTheOrder:
    def test_a_referee_kill_of_the_acting_member_hands_the_turn_on(self):
        session = tactical_session(INDIVIDUAL, hold=True)
        park(session)
        declare(session)
        (lead,) = acting(session)
        result = session.execute(DamageMember(character_id=lead, amount=500))
        assert result.accepted, result.rejections
        assert acting(session) != (lead,)
        refused_without_change(session, EndTacticalTurn(character_id=lead), "tactical.actor.cannot_act")
        finish_round(session)
        assert session.battle.grid.round is None

    def test_a_referee_sleep_on_every_member_of_the_run_ends_the_round(self):
        session = tactical_session(PHASES, hold=True)
        park(session)
        declare(session)
        for member in (FIGHTER, THIEF, CLERIC):
            session.execute(SetMemberCondition(character_id=member, condition=Condition.ASLEEP))
            assert session.battle.grid.round is not None
            refused_without_change(session, EndTacticalTurn(character_id=member), "tactical.actor.cannot_act")
        result = session.execute(SetMemberCondition(character_id=MAGIC_USER, condition=Condition.ASLEEP))
        assert result.accepted
        assert "tactical.round.ended" in codes(result)
        # Nobody in the party can act at the round's end and the goblins can, so the battle ends in defeat (#773).
        assert codes(result)[-2:] == ["battle.ended.defeat", "session.game_over"]
        assert session.mode is SessionMode.GAME_OVER

    def test_a_battle_with_every_member_helpless_plays_its_round_without_a_member_s_turn(self):
        session = tactical_session(PHASES)
        park(session)
        for member in session.party.members:
            afflict(member, Condition.ASLEEP)
        result = session.execute(DeclareTacticalRound())
        assert result.accepted, result.rejections
        rolled = next(event for event in result.events if isinstance(event, TacticalInitiativeRolledEvent))
        assert not {FIGHTER, THIEF, CLERIC, MAGIC_USER} & set(rolled.order)
        assert "tactical.round.ended" in codes(result)
        assert "tactical.combatant.moved" in codes(result)
        # The round's end finds nobody in the party able to act, so the sleepers are slain (#773).
        assert codes(result)[-2:] == ["battle.ended.defeat", "session.game_over"]

    def test_a_turn_command_with_nobody_able_to_act_is_refused(self):
        session = tactical_session(PHASES, hold=True)
        park(session)
        declare(session)
        for member in session.party.members:
            paralyse(member)
        refused_without_change(session, EndTacticalTurn(), "tactical.turn.nobody_acting")
        # The next accepted command settles the order.
        result = session.execute(GrantItem(character_id=FIGHTER, item_id="torch"))
        assert "tactical.round.ended" in codes(result)

    def test_a_member_who_dies_before_their_turn_gets_none(self):
        session = tactical_session(INDIVIDUAL, hold=True)
        park(session)
        declare(session)
        members = [entry for entry in session.battle.grid.round.order if entry.startswith("character-")]
        last = members[-1]
        session.execute(DamageMember(character_id=last, amount=500))
        events = finish_round(session)
        assert last not in [event.combatant_id for event in events if event.code == "tactical.turn.started"]

    def test_a_monster_whose_group_flees_before_its_turn_gets_none(self):
        session = tactical_session(INDIVIDUAL)
        park(session)
        declare(session)
        monsters = set(monster_ids(session))
        group = session.encounter.groups[0]
        group.fled = True
        events = finish_round(session)
        assert not monsters & {event.combatant_id for event in events if event.code == "tactical.turn.started"}


# ---------------------------------------------------------------------- the actor's codes, delays, and the round


class TestActorsAndDeclarations:
    def test_the_actor_codes_tell_apart_who_the_command_named(self):
        session = tactical_session(PHASES, hold=True)
        park(session)
        declare(session)
        refused_without_change(
            session, MoveCombatant(character_id="monster-0001", path=((11, 3), (10, 2))), "tactical.actor.monster"
        )
        refused_without_change(session, EndTacticalTurn(character_id="nobody-0001"), "tactical.actor.unknown")

    def test_a_member_who_left_or_waits_is_refused_with_their_own_code(self):
        session = corridor_session("goblin")
        declare(session)
        put(session, fighter=at(session, 1, 0))
        path = (at(session, 1, 0), at(session, 0, 0))
        assert session.execute(MoveCombatant(character_id=FIGHTER, path=path, exit=west_exit(session))).accepted
        refused_without_change(session, EndTacticalTurn(character_id=FIGHTER), "tactical.actor.left_field")
        corridor = Battlefield(width=3, height=1)
        session = tactical_session(field=corridor, party_anchor=(0, 0), monster_anchor=(2, 0), count=1, hold=True)
        declare(session)
        # The thief takes the one free square as the round opens, so the cleric still waits.
        assert CLERIC in session.battle.grid.waiting
        refused_without_change(session, EndTacticalTurn(character_id=CLERIC), "tactical.actor.waiting")

    def test_the_round_keeps_each_declaration_and_the_event_names_the_moves(self):
        session = tactical_session(PHASES, hold=True)
        park(session)
        put(session, fighter=(4, 1), monster_0001=(5, 1))
        withdrawal = TacticalDeclaration(character_id=FIGHTER, move="fighting_withdrawal")
        result = session.execute(
            DeclareTacticalRound(declarations=(withdrawal, TacticalDeclaration(character_id=THIEF)))
        )
        assert result.accepted, result.rejections
        assert session.battle.grid.round.declarations == {
            FIGHTER: withdrawal,
            THIEF: TacticalDeclaration(character_id=THIEF),
        }
        opened = next(event for event in result.events if isinstance(event, TacticalRoundEvent))
        assert opened.moves == {FIGHTER: "fighting_withdrawal"}

    @pytest.mark.parametrize("ruleset", SIDE_RULESETS, ids=["phases", "combatants"])
    def test_a_delay_under_side_initiative_is_refused(self, ruleset):
        session = tactical_session(ruleset, hold=True)
        park(session)
        declare(session)
        refused_without_change(
            session, EndTacticalTurn(character_id=FIGHTER, delay=True), "tactical.turn.delay_side_initiative"
        )

    def test_initiative_is_deterministic_and_ordered_by_the_rolls_through_ties(self):
        tied = False
        for seed in range(40):
            orders = []
            for _ in range(2):
                session = tactical_session(INDIVIDUAL, seed=seed, hold=True)
                result = session.execute(DeclareTacticalRound())
                rolled = next(event for event in result.events if isinstance(event, TacticalInitiativeRolledEvent))
                orders.append(rolled.order)
            assert orders[0] == orders[1]
            totals = {entry.key: entry.total for entry in rolled.entries}
            ranked = [totals[key] for key in rolled.order if key in totals]
            assert ranked == sorted(ranked, reverse=True)
            tied = tied or len(set(ranked)) < len(ranked)
        assert tied, "no seed in range rolled a tie"

    def test_a_party_of_one_plays_a_round(self):
        from osrlib.crawl.session import GameSession

        session = GameSession.new(
            build_party(STOCK_ROSTER[:1]), build_adventure(wandering_chance=0), seed=5, ruleset=PHASES
        )
        session.execute(EnterDungeon(dungeon_id="delve"))
        lit(session)
        instances = session.spawn("goblin", 1)
        encounter_module.start_encounter(
            session,
            groups=[("goblin", instances)],
            kind="spawned",
            distance_feet=40,
            monsters_roll_surprise=False,
            party_aware=True,
            pinned_stance=ReactionResult.HOSTILE,
        )
        session.execute(SetBattlefield(battlefield=ROOM, party_anchor=(2, 1), monster_anchor=(9, 1)))
        session.execute(EngageBattle())
        assert session.mode is SessionMode.TACTICAL
        declare(session)
        if acting(session):
            assert session.execute(MoveCombatant(character_id=FIGHTER, path=((2, 1), (3, 1)))).accepted
        finish_round(session)
        assert session.battle.grid.round is None and session.battle.round == 1


# ---------------------------------------------------------------------- the budget and moving in melee


class TestTheBudget:
    def test_haste_doubles_the_budget(self):
        session = tactical_session(PHASES, hold=True)
        before = movement_left(session, FIGHTER)
        haste = EffectDefinition(kind="haste", params={"attacks_multiplier": 2, "movement_multiplier": 2})
        session.ledger.attach(
            haste, FIGHTER, clock=session.clock, allocator=session.allocator, registry=session.registry()
        )
        assert movement_left(session, FIGHTER) == 2 * before

    def test_encumbrance_sets_the_budget(self):
        from osrlib.crawl import _party_members

        session = tactical_session(PHASES, hold=True)
        before = movement_left(session, FIGHTER)
        assert session.execute(GrantCoins(character_id=FIGHTER, coins=Coins(gp=3000))).accepted
        member = session.party.members[0]
        rate = _party_members._member_movement_rate(session, member) // 3
        assert movement_left(session, FIGHTER) == kernel.movement_points(rate) < before


class TestDisengaging:
    """A fighting withdrawal or a retreat is held to the enemies the member stood beside at their first move."""

    def engaged(self, ruleset, move):
        return TestInMelee().engaged(ruleset, move)

    @pytest.mark.parametrize("move", ["fighting_withdrawal", "retreat"])
    def test_a_member_who_breaks_off_cannot_come_straight_back(self, move):
        session = self.engaged(PHASES, move)
        assert session.execute(MoveCombatant(character_id=FIGHTER, path=((4, 1), (3, 1)))).accepted
        rejection = refused_without_change(
            session, MoveCombatant(character_id=FIGHTER, path=((3, 1), (4, 1))), "tactical.move.nearer_enemy"
        )
        assert rejection.params == {"character": FIGHTER, "step": 1, "enemy": "monster-0001"}

    @pytest.mark.parametrize("move", ["fighting_withdrawal", "retreat"])
    def test_a_member_cannot_circle_the_enemy(self, move):
        session = self.engaged(PHASES, move)
        rejection = refused_without_change(
            session,
            MoveCombatant(character_id=FIGHTER, path=((4, 1), (4, 2), (5, 2))),
            "tactical.move.nearer_enemy",
        )
        assert rejection.params["step"] == 2

    @pytest.mark.parametrize("move", ["fighting_withdrawal", "retreat"])
    def test_a_sidestep_that_stays_in_reach_has_no_clear_path(self, move):
        session = self.engaged(PHASES, move)
        rejection = refused_without_change(
            session, MoveCombatant(character_id=FIGHTER, path=((4, 1), (4, 0))), "tactical.move.no_clear_path"
        )
        assert rejection.params == {"character": FIGHTER, "enemy": "monster-0001"}

    def test_the_record_is_kept_for_the_round(self):
        session = self.engaged(PHASES, "retreat")
        assert session.execute(MoveCombatant(character_id=FIGHTER, path=((4, 1), (3, 1)))).accepted
        record = session.battle.grid.round.disengaging[FIGHTER]
        assert record.square == (4, 1) and record.enemies == ("monster-0001",)

    @pytest.mark.parametrize("condition", [Condition.ASLEEP, Condition.PARALYSED, None], ids=["asleep", "held", "fled"])
    def test_a_sleeping_held_or_fled_enemy_puts_nobody_in_melee(self, condition):
        session = tactical_session(PHASES, hold=True)
        park(session)
        put(session, fighter=(4, 1), monster_0001=(5, 1))
        if condition is None:
            session.encounter.groups[0].fled = True
        else:
            afflict(session.combatant("monster-0001"), condition)
        refused_without_change(
            session,
            DeclareTacticalRound(declarations=(TacticalDeclaration(character_id=FIGHTER, move="retreat"),)),
            "tactical.declaration.not_in_melee",
        )
        declare(session)
        assert session.execute(MoveCombatant(character_id=FIGHTER, path=((4, 1), (4, 2)))).accepted


# ---------------------------------------------------------------------- creatures a side can't see


class TestUnseen:
    def test_an_unseen_enemy_beside_a_member_puts_it_in_no_melee(self):
        session = tactical_session(PHASES, hold=True)
        park(session)
        put(session, monster_0001=(3, 0))
        afflict(session.combatant("monster-0001"), Condition.INVISIBLE)
        refused_without_change(
            session,
            DeclareTacticalRound(declarations=(TacticalDeclaration(character_id=FIGHTER, move="retreat"),)),
            "tactical.declaration.not_in_melee",
        )
        declare(session)
        result = session.execute(MoveCombatant(character_id=FIGHTER, path=((2, 0), (1, 0))))
        assert result.accepted, result.rejections

    def test_a_path_into_an_unseen_creature_stops_on_the_square_before_it(self):
        session = tactical_session(PHASES, hold=True)
        park(session)
        put(session, monster_0001=(5, 0))
        afflict(session.combatant("monster-0001"), Condition.INVISIBLE)
        declare(session)
        budget = movement_left(session, FIGHTER)
        result = session.execute(MoveCombatant(character_id=FIGHTER, path=((2, 0), (3, 0), (4, 0), (5, 0), (6, 0))))
        assert result.accepted, result.rejections
        assert codes(result)[:2] == ["tactical.combatant.moved", "tactical.combatant.blocked"]
        moved, blocked = result.events[:2]
        assert moved.path[-1] == (4, 0) and moved.cost == 4
        assert blocked.square == (5, 0)
        assert where(session, FIGHTER) == (4, 0)
        assert movement_left(session, FIGHTER) == budget - 4

    def test_a_blocked_path_backs_off_an_ally_and_crosses_no_exit(self):
        session = tactical_session(PHASES, hold=True)
        park(session)
        put(session, fighter=(3, 1), thief=(4, 3), cleric=(2, 1), monster_0001=(1, 1))
        afflict(session.combatant("monster-0001"), Condition.INVISIBLE)
        declare(session)
        result = session.execute(
            MoveCombatant(character_id=FIGHTER, path=((3, 1), (2, 1), (1, 1), (0, 1)), exit="0,1:west")
        )
        assert result.accepted, result.rejections
        assert codes(result)[0] == "tactical.combatant.blocked"
        assert where(session, FIGHTER) == (3, 1)
        assert FIGHTER not in [left.id for left in session.battle.grid.left]

    def test_a_monster_walking_into_a_member_it_cannot_see_stops_before_it(self):
        open_row = Battlefield(width=12, height=4, blocked=tuple((x, y) for x in range(3, 12) for y in range(1, 4)))
        session = tactical_session(PHASES, field=open_row, party_anchor=(0, 1), monster_anchor=(11, 0), count=1)
        grid = session.battle.grid
        positions = {
            FIGHTER: CombatantSquare(square=(2, 0), facing=Facing.EAST),
            THIEF: CombatantSquare(square=(6, 0), facing=Facing.EAST),
            CLERIC: CombatantSquare(square=(0, 2), facing=Facing.EAST),
            MAGIC_USER: CombatantSquare(square=(0, 3), facing=Facing.EAST),
            "monster-0001": CombatantSquare(square=(9, 0), facing=Facing.WEST),
        }
        grid.positions = positions
        grid.waiting = []
        afflict(session.party.members[1], Condition.INVISIBLE)
        events = list(session.execute(DeclareTacticalRound()).events)
        events.extend(finish_round(session))
        blocked = [event for event in events if event.code == "tactical.combatant.blocked"]
        assert [(event.combatant_id, event.square) for event in blocked] == [("monster-0001", (6, 0))]
        assert where(session, "monster-0001") == (7, 0)

    def test_the_players_initiative_leaves_out_a_monster_they_cannot_see(self):
        session = tactical_session(INDIVIDUAL, count=1, hold=True)
        park(session)
        afflict(session.combatant("monster-0001"), Condition.INVISIBLE)
        result = session.execute(DeclareTacticalRound())
        rolled = next(event for event in result.events if isinstance(event, TacticalInitiativeRolledEvent))
        assert rolled.unseen == ("monster-0001",) and "monster-0001" in rolled.order
        copy = player_copy(rolled)
        assert "monster-0001" not in copy.order
        assert "monster-0001" not in [entry.key for entry in copy.entries]
        assert copy.unseen == ()

    def test_a_sleeping_monster_does_not_roll(self):
        session = tactical_session(PHASES, hold=True)
        park(session)
        afflict(session.combatant("monster-0001"), Condition.ASLEEP)
        declare(session)
        assert "monster-0001" not in session.battle.grid.round.order

    def test_the_players_copy_of_a_monster_s_move_keeps_the_squares_they_saw(self):
        event = CombatantMovedEvent(
            combatant_id="monster-0001", path=((0, 0), (1, 0), (2, 0)), player_path=((2, 0),), facing="east", cost=4
        )
        copy = player_copy(event)
        assert copy.path == ((2, 0),) and copy.player_path is None

    def test_a_monster_s_seen_path_is_part_of_its_path_on_a_derived_field(self):
        session = tactical_session(PHASES, field=None)
        events = list(session.execute(DeclareTacticalRound()).events)
        events.extend(finish_round(session))
        for event in events:
            if isinstance(event, CombatantMovedEvent) and event.player_path is not None:
                assert set(event.player_path) <= set(event.path)


# ---------------------------------------------------------------------- what the players see of the field


class TestTheFieldSize:
    def test_a_derived_field_gives_the_players_no_size(self):
        session = tactical_session(PHASES, field=None)
        view = session.view(Visibility.PLAYER).encounter.tactical
        assert view.width is None and view.height is None
        built = next(event for event in session.event_log if isinstance(event, BattlefieldSetEvent))
        assert built.code == "tactical.field.derived" and built.width is not None
        copy = player_copy(built)
        assert copy.width is None and copy.height is None

    def test_a_supplied_field_keeps_its_size(self):
        session = tactical_session(PHASES)
        view = session.view(Visibility.PLAYER).encounter.tactical
        assert (view.width, view.height) == (12, 4)
        supplied = [event for event in session.event_log if isinstance(event, BattlefieldSetEvent)][-1]
        assert (player_copy(supplied).width, player_copy(supplied).height) == (12, 4)

    def test_the_abstract_battle_fields_are_empty_on_the_grid(self):
        session = tactical_session(PHASES, hold=True)
        view = session.view(Visibility.PLAYER).encounter
        assert view.declarers == () and view.front_rank == () and view.ranks == ()
        assert view.can_hide == () and view.can_back_stab == () and view.advance_feet == {}
        for group in view.groups:
            assert group.member_distance_feet == {} and group.front_rank == ()


# ---------------------------------------------------------------------- map memory


class TestMapMemory:
    def explored(self, session) -> set:
        return {tuple(cell) for cell in session.dungeon_state.explored.get("delve:1", ())}

    def test_the_cells_members_stand_and_walk_on_join_map_memory(self):
        session = tactical_session(PHASES, field=None, hold=True)
        grid = session.battle.grid
        for member in (FIGHTER, THIEF, CLERIC, MAGIC_USER):
            if member in grid.positions:
                assert grid.field.cell_of(grid.positions[member].square) in self.explored(session)
        declare(session)
        (mover, *_) = acting(session)
        start = where(session, mover)
        allies = frozenset(
            where.square for combatant, where in grid.positions.items() if combatant.startswith("character-")
        ) - {start}
        enemies = frozenset(
            where.square for combatant, where in grid.positions.items() if not combatant.startswith("character-")
        )
        budget = movement_left(session, mover)
        costs = dict(kernel.reachable(grid.battlefield, start, blocking=enemies, pass_through=allies))
        known = self.explored(session)
        targets = sorted(
            (cost, square)
            for square, cost in costs.items()
            if cost <= budget and square not in allies and grid.field.cell_of(square) not in known
        )
        for _, target in targets:
            path = kernel.shortest_path(grid.battlefield, start, target, blocking=enemies, pass_through=allies)
            result = session.execute(MoveCombatant(character_id=mover, path=tuple(path)))
            if result.accepted:
                walked = next(event for event in result.events if event.code == "tactical.combatant.moved").path
                assert {grid.field.cell_of(square) for square in walked} <= self.explored(session)
                assert not [code for code in codes(result) if code.startswith(("exploration.", "encounter."))]
                return
        pytest.fail("no unexplored square was in reach")


# ---------------------------------------------------------------------- the pursuit after a flight


class TestTheChase:
    def test_each_group_s_gap_is_its_walk_to_the_exit_and_across_it(self):
        session = corridor_session("normal_wolf")
        declare(session)
        for member, square in zip((FIGHTER, THIEF, CLERIC, MAGIC_USER), [(1, 0), (0, 0), (1, 1), (0, 1)], strict=True):
            put(session, **{member.replace("-", "_"): at(session, *square)})
        grid = session.battle.grid
        wolf = where(session, monster_ids(session)[0])
        # The magic-user leaves last, from (0, 1), so the party flees through that square's exit.
        walk = dict(kernel.reachable(grid.battlefield, wolf))[at(session, 0, 1)]
        expected = (walk + kernel.STRAIGHT_STEP_COST) * kernel.SQUARE_FEET // kernel.STRAIGHT_STEP_COST
        run_west(session)
        assert session.encounter.groups[0].distance_feet == expected
        assert session.encounter.pursuit.gap_feet == expected

    def test_a_chase_round_through_an_open_floor_exit_runs(self):
        session = corridor_session("normal_wolf")
        declare(session)
        for member, square in zip((FIGHTER, THIEF, CLERIC, MAGIC_USER), [(1, 0), (0, 0), (1, 1), (0, 1)], strict=True):
            put(session, **{member.replace("-", "_"): at(session, *square)})
        run_west(session)
        assert session.encounter.pursuit is not None and session.encounter.fled_through is Direction.WEST
        result = session.execute(Wait())
        assert result.accepted, result.rejections
        assert "encounter.pursuit.round" in codes(result)
        assert not [code for code in codes(result) if code.startswith("exploration.door")]


class TestLoadingARound:
    @pytest.mark.parametrize(
        ("edit", "message"),
        [
            (lambda round_: round_.update({"acting": THIEF, "finished": [*round_["finished"], THIEF]}), "finished"),
            (lambda round_: round_.update({"finished": list(round_["order"])}), "no combatant left"),
            (lambda round_: round_.update({"movement_spent": {THIEF: -2}}), "spending -2"),
            (
                lambda round_: round_.update(
                    {"acting": None, "order": [entry for entry in round_["order"] if entry.startswith("monster-")]}
                ),
                "no party member who can act",
            ),
        ],
        ids=["acting-finished", "nobody-pending", "negative-movement", "waiting-on-nobody"],
    )
    def test_a_save_whose_round_cannot_go_on_is_refused(self, edit, message):
        session = tactical_session(COMBATANTS, hold=True)
        park(session)
        declare(session)
        session.execute(MoveCombatant(character_id=THIEF, path=((2, 1), (3, 1))))
        document = saved(session)
        edit(document["payload"]["run"]["battle"]["grid"]["round"])
        with pytest.raises(ContentValidationError, match=message):
            load_game(document)


# ---------------------------------------------------------------------- two fleeing monsters (#735)

NARROW = Battlefield(width=14, height=5, blocked=((4, 1), (4, 2)), walls=("8,3:west", "8,4:west"), exits=("0,1:west",))
"""A field whose only way out is in the west, along a corridor of squares two fleeing monsters both run down."""


class TestTwoFleeingMonsters:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_fleeing_monsters_never_share_a_square_and_every_save_loads_735(self, ruleset):
        from osrlib.crawl._tactical_battle import _present

        session = tactical_session(ruleset, template="hobgoblin", count=2, field=NARROW, seed=1)
        assert session.execute(DamageMember(character_id=FIGHTER, amount=99)).accepted
        put(session, thief=(3, 2), cleric=(2, 2), magic_user=(3, 3))
        for index, monster_id in enumerate(monster_ids(session)):
            put(session, **{monster_id.replace("-", "_"): (6 + index, 0)})
        session.encounter.groups[0].fleeing = True
        for _ in range(12):
            if session.battle is None or session.battle.grid is None:
                break
            command = DeclareTacticalRound() if session.battle.grid.round is None else EndTacticalTurn()
            assert session.execute(command).accepted
            if session.battle is not None and session.battle.grid is not None:
                squares = list(_present(session, session.battle.grid).values())
                assert len(squares) == len(set(squares)), _present(session, session.battle.grid)
            assert session_state(load_game(saved(session))) == session_state(session)


# ---------------------------------------------------------------------- leaving by an exit (#741)


class TestLeavingByAnExit:
    def test_the_move_s_cost_counts_the_step_across_the_exit(self):
        session = tactical_session(PHASES, hold=True)
        park(session)
        put(session, fighter=(2, 1), thief=(4, 3))
        declare(session)
        budget = movement_left(session, FIGHTER)
        result = session.execute(MoveCombatant(character_id=FIGHTER, path=((2, 1), (1, 1), (0, 1)), exit="0,1:west"))
        assert result.accepted, result.rejections
        moved = next(event for event in result.events if isinstance(event, CombatantMovedEvent))
        # Two straight steps on the field and the straight step across the exit.
        assert moved.cost == 6
        assert moved.movement_left == budget - 6
        assert FIGHTER in [left.id for left in session.battle.grid.left]

    def test_a_member_leaving_from_a_fellow_member_s_square_walks_the_whole_path(self):
        session = tactical_session(PHASES, hold=True)
        park(session)
        put(session, fighter=(2, 1), thief=(0, 1), cleric=(4, 3))
        declare(session)
        budget = movement_left(session, FIGHTER)
        result = session.execute(MoveCombatant(character_id=FIGHTER, path=((2, 1), (1, 1), (0, 1)), exit="0,1:west"))
        assert result.accepted, result.rejections
        moved = next(event for event in result.events if isinstance(event, CombatantMovedEvent))
        assert moved.path == ((2, 1), (1, 1), (0, 1))
        assert moved.cost == 6 and moved.movement_left == budget - 6
        assert FIGHTER in [left.id for left in session.battle.grid.left]
        assert where(session, THIEF) == (0, 1)


# ---------------------------------------------------------------------- declarations of a member who can't act (#740)


class TestDeclarationsOfAMemberWhoCannotAct:
    @pytest.mark.parametrize("condition", [Condition.ASLEEP, Condition.PARALYSED, Condition.PETRIFIED])
    @pytest.mark.parametrize(
        ("kind", "code"),
        [
            ("spell", "magic.cast.caster_incapacitated"),
            ("scroll", "magic.cast.caster_incapacitated"),
            ("weapon", "combat.attack.attacker_incapacitated"),
        ],
    )
    def test_a_declaration_of_what_they_would_do_is_refused(self, condition, kind, code):
        from test_tactical_magic import give, magic_session

        # The magic-user has a full memory and wields a dagger.
        session = magic_session()
        mage = session.member(MAGIC_USER)
        scroll = give(session, MAGIC_USER, "spell_scroll_1", state={"spell_list": "magic_user", "spells": ("sleep",)})
        afflict(mage, condition)
        fields = {
            "spell": {"spell_id": "sleep"},
            "scroll": {"item_id": scroll.instance_id},
            "weapon": {"weapon_id": "dagger"},
        }
        declaration = TacticalDeclaration(character_id=MAGIC_USER, **fields[kind])
        result = session.execute(DeclareTacticalRound(declarations=(declaration,)))
        assert rejection_codes(result) == [code]
        assert result.rejections[0].params["condition"] == condition.value
        assert result.rejections[0].params["character"] == MAGIC_USER

    def test_a_round_that_leaves_them_out_is_accepted(self):
        session = tactical_session(PHASES, hold=True)
        park(session)
        afflict(session.member(MAGIC_USER), Condition.ASLEEP)
        result = session.execute(DeclareTacticalRound(declarations=(TacticalDeclaration(character_id=FIGHTER),)))
        assert result.accepted, result.rejections


# ---------------------------------------------------------------------- whose declaration was refused (#748)


class TestEveryDeclarationRejectionNamesTheMember:
    """Each rejection of one member's declaration carries that member's id as `character`."""

    def cases(self):
        from test_tactical_magic import MAGIC_USER as MAGE

        spell = {"spell_id": "sleep"}
        return {
            "tactical.declaration.unknown_member": ("character-9999", [{}]),
            "tactical.declaration.duplicate": (FIGHTER, [{}, {}]),
            "magic.cast.caster_incapacitated": (CLERIC, [{"spell_id": "bless"}]),
            "combat.attack.attacker_incapacitated": (CLERIC, [{"weapon_id": "torch"}]),
            "tactical.actor.cannot_act": (CLERIC, [{"gaze_defense": "avert_eyes"}]),
            # The test frightens the magic-user, or makes them a deserting retainer, for these two cases alone.
            "battle.declaration.member_afraid": (MAGE, [spell]),
            "battle.declaration.member_deserting": (MAGE, [spell]),
            "battle.declaration.weapon_not_wielded": (MAGE, [{"weapon_id": "sword"}]),
            "battle.declaration.no_mirror": (MAGE, [{"gaze_defense": "mirror"}]),
            "tactical.declaration.not_in_melee": (MAGE, [{"move": "retreat"}]),
            "tactical.declaration.cannot_move": (THIEF, [{"move": "retreat"}]),
            "battle.declaration.cast_cannot_move": (MAGE, [{**spell, "move": "retreat"}]),
            "tactical.declaration.cast_with_weapon": (MAGE, [{**spell, "weapon_id": "dagger"}]),
            "magic.cast.unknown_spell": (MAGE, [{"spell_id": "no_such_spell"}]),
            "magic.cast.not_reversible": (MAGE, [{"spell_id": "sleep", "reversed": True}]),
            "magic.cast.not_memorized": (MAGE, [{"spell_id": "magic_missile"}]),
            "tactical.declaration.not_a_scroll": (MAGE, [{"item_id": "magic-item-9999"}]),
        }

    def test_the_cases_cover_every_declaration_code_the_command_documents(self):
        import re

        documented = re.findall(r"^\s*- `([a-z_.]+)` - ", DeclareTacticalRound.__doc__ or "", re.MULTILINE)
        round_level = {"session.command.wrong_mode", "tactical.round.already_open"}
        assert set(documented) - round_level == set(self.cases())

    @pytest.mark.parametrize(
        "code",
        [
            "tactical.declaration.unknown_member",
            "tactical.declaration.duplicate",
            "magic.cast.caster_incapacitated",
            "combat.attack.attacker_incapacitated",
            "tactical.actor.cannot_act",
            "battle.declaration.member_afraid",
            "battle.declaration.member_deserting",
            "battle.declaration.weapon_not_wielded",
            "battle.declaration.no_mirror",
            "tactical.declaration.not_in_melee",
            "tactical.declaration.cannot_move",
            "battle.declaration.cast_cannot_move",
            "tactical.declaration.cast_with_weapon",
            "magic.cast.unknown_spell",
            "magic.cast.not_reversible",
            "magic.cast.not_memorized",
            "tactical.declaration.not_a_scroll",
        ],
    )
    def test_the_rejection_names_the_declaring_member(self, code):
        from test_tactical_magic import magic_session

        session = magic_session()
        park(session)
        afflict(session.member(CLERIC), Condition.ASLEEP)
        afflict(session.member(THIEF), Condition.PARALYSED)
        member_id, fields = self.cases()[code]
        if code == "battle.declaration.member_afraid":
            assert session.execute(SetMemberCondition(character_id=member_id, condition="afraid")).accepted
        if code == "battle.declaration.member_deserting":
            ruling = SetRetainer(member_id=member_id, employer_id=FIGHTER, deserting=True)
            assert session.execute(ruling).accepted
        declarations = tuple(TacticalDeclaration(character_id=member_id, **each) for each in fields)
        # A second member's good declaration comes first, so the refusal has to say whose declaration it was.
        result = session.execute(
            DeclareTacticalRound(
                declarations=(TacticalDeclaration(character_id=FIGHTER, weapon_id="sword"), *declarations)
            )
            if member_id != FIGHTER
            else DeclareTacticalRound(declarations=declarations)
        )
        assert rejection_codes(result) == [code]
        assert result.rejections[0].params["character"] == member_id

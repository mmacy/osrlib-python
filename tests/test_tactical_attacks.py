"""Attacks on the grid: the action command, melee and missiles, facing, the rear arc, the back-stab, and the phases.

The battles here are fought on battlefields the tests supply with `SetBattlefield`, and the tests stand combatants
where a rule needs them by writing `session.battle.grid.positions`, as the skeleton's tests do. Squares come from the
supplied field, so no test does arithmetic on where a field's squares start.
"""

import json

import pytest

from osrlib.core.character import party_to_document
from osrlib.core.effects import Condition, EffectDefinition
from osrlib.core.events import AttackRolledEvent, Visibility
from osrlib.core.items import MagicItemInstance
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.core.tactical import Battlefield, Facing
from osrlib.crawl import battle as battle_module
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl._tactical_actions import _ring_bonus
from osrlib.crawl._tactical_battle import _seen_monsters
from osrlib.crawl.commands import (
    DeclareTacticalRound,
    EndTacticalTurn,
    EngageBattle,
    EnterDungeon,
    EquipItem,
    GrantItem,
    LightSource,
    MoveCombatant,
    SessionMode,
    SetBattlefield,
    SetGroupMorale,
    SetMemberCondition,
    SpawnMonsters,
    TacticalAction,
    TacticalDeclaration,
    TakeTacticalAction,
    TurnParty,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.events import (
    BattleEndedEvent,
    CombatantFacedEvent,
    CombatantLeftEvent,
    HideAttemptedEvent,
    MonsterEscapedEvent,
)
from osrlib.crawl.tactical import CombatantSquare
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, replay_game, save_game, session_state
from test_tactical_battle import (
    ALL_RULESETS,
    CLERIC,
    COMBATANTS,
    FIGHTER,
    INDIVIDUAL,
    MAGIC_USER,
    PHASES,
    RULESET_IDS,
    THIEF,
    GameSession_new,
    afflict,
    corridor_adventure,
    monster_ids,
    park,
    put,
    refused_without_change,
    rejection_codes,
    where,
)

ROOM = Battlefield(width=12, height=4, exits=("0,1:west", "0,2:west"))
"""An open room 60' by 20' with a way out on its west side."""

ARMS = {FIGHTER: ("sword", "shield"), THIEF: ("short_sword",)}
"""What the members wield: the fighter a sword and a shield, the thief a short sword."""


def armed_session(
    ruleset=PHASES,
    *,
    template="goblin",
    count=1,
    field=ROOM,
    hold=True,
    seed=5,
    arms=ARMS,
):
    """A session in a tactical battle on `field` with the members armed, the monsters held for the first round."""
    session = GameSession_new(ruleset, seed)
    for member_id, items in arms.items():
        for item_id in items:
            quantity = 20 if item_id in ("arrows", "crossbow_bolts") else 1
            assert session.execute(GrantItem(character_id=member_id, item_id=item_id, quantity=quantity)).accepted
            if item_id not in ("arrows", "crossbow_bolts"):
                result = session.execute(EquipItem(character_id=member_id, item_id=item_id))
                assert result.accepted, result.rejections
    # The cleric carries the party's light, so the fighter's hands stay on the sword and the shield.
    session.execute(GrantItem(character_id=CLERIC, item_id="torch", quantity=6))
    session.execute(GrantItem(character_id=CLERIC, item_id="tinder_box"))
    for _ in range(20):
        lighting = session.execute(LightSource(character_id=CLERIC, item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lighting.events):
            break
    instances = session.spawn(template, count)
    encounter_module.start_encounter(
        session,
        groups=[(template, instances)],
        kind="spawned",
        distance_feet=40,
        monsters_roll_surprise=False,
        party_aware=True,
        pinned_stance=ReactionResult.HOSTILE,
    )
    result = session.execute(SetBattlefield(battlefield=field, party_anchor=(2, 1), monster_anchor=(9, 1)))
    assert result.accepted, result.rejections
    assert session.execute(EngageBattle()).accepted
    assert session.mode is SessionMode.TACTICAL
    if hold:
        session.battle.monsters_hold_rounds = 1
    park(session)
    return session


def face(session, combatant_id: str, facing: Facing) -> None:
    grid = session.battle.grid
    square = grid.positions[combatant_id].square
    grid.positions = {**grid.positions, combatant_id: CombatantSquare(square=square, facing=facing)}


def facing_of(session, combatant_id: str) -> Facing:
    return session.battle.grid.positions[combatant_id].facing


def open_round(session, *declarations: TacticalDeclaration) -> None:
    result = session.execute(DeclareTacticalRound(declarations=declarations))
    assert result.accepted, result.rejections


def act(session, member_id: str, action: str = "attack", **fields):
    return session.execute(TakeTacticalAction(action=TacticalAction(character_id=member_id, action=action, **fields)))


def attacks(result) -> list[AttackRolledEvent]:
    return [event for event in result.events if isinstance(event, AttackRolledEvent)]


@pytest.fixture
def contexts(monkeypatch):
    """Record the `AttackContext` of every attack roll the battle module makes."""
    seen = []
    original = battle_module.resolve_attack

    def recording(attacker, defender, attack, *, context, **kwargs):
        seen.append((attacker.id, defender.id, context))
        return original(attacker, defender, attack, context=context, **kwargs)

    monkeypatch.setattr(battle_module, "resolve_attack", recording)
    return seen


def until_acting(session, member_id: str) -> None:
    """End the turns of the members ahead of `member_id` in the order, while the monsters are held."""
    for _ in range(4):
        acting = session.view(Visibility.PLAYER).encounter.tactical.acting
        if member_id in acting:
            return
        assert session.execute(EndTacticalTurn(character_id=acting[0])).accepted
    raise AssertionError("the member's turn never came")


def goblin(session, index: int = 0) -> str:
    return monster_ids(session)[index]


def stand(session, combatant_id: str, square) -> None:
    put(session, **{combatant_id.replace("-", "_"): square})


# ---------------------------------------------------------------------- melee


class TestMelee:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_member_strikes_a_monster_on_a_square_next_to_them(self, ruleset):
        session = armed_session(ruleset, count=2)
        target = goblin(session)
        stand(session, FIGHTER, (5, 1))
        stand(session, target, (6, 2))
        open_round(session)
        until_acting(session, FIGHTER)
        result = act(session, FIGHTER, targets=(target,), weapon_id="sword")
        assert result.accepted, result.rejections
        rolled = attacks(result)
        assert [(event.attacker_id, event.defender_id) for event in rolled] == [(FIGHTER, target)]
        assert any(event.code == "tactical.turn.ended" and event.combatant_id == FIGHTER for event in result.events)

    def test_a_monster_two_squares_away_is_out_of_reach(self):
        session = armed_session()
        stand(session, FIGHTER, (5, 1))
        stand(session, goblin(session), (7, 1))
        open_round(session)
        refused_without_change(
            session,
            TakeTacticalAction(
                action=TacticalAction(character_id=FIGHTER, action="attack", targets=(goblin(session),))
            ),
            "tactical.action.not_adjacent",
        )

    def test_a_wall_between_the_squares_stops_a_blow(self):
        walled = Battlefield(width=12, height=4, walls=("6,1:west",), exits=("0,1:west",))
        session = armed_session(field=walled)
        stand(session, FIGHTER, (5, 1))
        stand(session, goblin(session), (6, 1))
        put(session, cleric=(6, 2))  # the cleric's torch shows the goblin past the wall
        open_round(session)
        refused_without_change(
            session,
            TakeTacticalAction(
                action=TacticalAction(character_id=FIGHTER, action="attack", targets=(goblin(session),))
            ),
            "tactical.action.not_adjacent",
        )

    def test_an_unseen_or_unknown_target_gets_one_code_that_echoes_the_id(self):
        session = armed_session()
        stand(session, FIGHTER, (5, 1))
        stand(session, goblin(session), (6, 1))
        open_round(session)
        rejection = refused_without_change(
            session,
            TakeTacticalAction(action=TacticalAction(character_id=FIGHTER, action="attack", targets=("monster-9999",))),
            "tactical.target.unknown",
        )
        assert rejection.params == {"character": FIGHTER, "target": "monster-9999"}

    def test_an_attack_without_a_target_is_refused(self):
        session = armed_session()
        open_round(session)
        refused_without_change(
            session,
            TakeTacticalAction(action=TacticalAction(character_id=FIGHTER, action="attack")),
            "tactical.action.no_target",
        )


# ---------------------------------------------------------------------- missiles


class TestMissiles:
    def bowman(self, field=ROOM):
        arms = {**ARMS, THIEF: ("short_bow", "arrows")}
        return armed_session(field=field, arms=arms)

    def test_a_shot_at_range_fires_an_arrow(self):
        session = self.bowman()
        stand(session, THIEF, (2, 1))
        stand(session, goblin(session), (7, 1))
        arrows = session.member(THIEF).inventory.items
        before = sum(item.quantity for item in arrows if item.template.id == "arrows")
        open_round(session)
        result = act(session, THIEF, targets=(goblin(session),), weapon_id="short_bow")
        assert result.accepted, result.rejections
        assert len(attacks(result)) == 1
        after = sum(item.quantity for item in session.member(THIEF).inventory.items if item.template.id == "arrows")
        assert after == before - 1

    def test_thrown_spears_return_to_their_place_when_the_party_holds_the_field(self):
        session = armed_session(arms={FIGHTER: ("spear", "sword")})
        stand(session, FIGHTER, (2, 1))
        stand(session, goblin(session), (6, 1))
        toughen(session.combatant(goblin(session)), 200)
        hasten(session, FIGHTER)
        inventory = session.member(FIGHTER).inventory
        inventory.wielded[0].quantity = 2
        weapons = inventory.model_copy(deep=True).wielded
        open_round(session)
        result = act(session, FIGHTER, targets=(goblin(session),), weapon_id="spear")
        assert [attack.missile for attack in attacks(result)] == [True, True]
        assert inventory.carried_item("spear") is None
        result = session.execute(SetGroupMorale(group_id=session.encounter.groups[0].id, score=2))
        assert any(event.code == "battle.ended.victory" for event in result.events)
        assert inventory.wielded == weapons

    def test_a_shot_at_a_monster_next_to_the_member_is_refused(self):
        session = self.bowman()
        stand(session, THIEF, (2, 1))
        stand(session, goblin(session), (3, 1))
        open_round(session)
        refused_without_change(
            session,
            TakeTacticalAction(
                action=TacticalAction(
                    character_id=THIEF, action="attack", targets=(goblin(session),), weapon_id="short_bow"
                )
            ),
            "tactical.action.missile_adjacent",
        )

    def test_a_shot_past_long_range_is_refused(self):
        long_hall = Battlefield(width=40, height=4, exits=("0,0:west",))
        session = self.bowman(field=long_hall)
        stand(session, THIEF, (0, 1))
        stand(session, goblin(session), (39, 1))
        put(session, cleric=(38, 2))  # the cleric's torch shows the goblin, 195' from the thief
        open_round(session)
        rejection = act(session, THIEF, targets=(goblin(session),), weapon_id="short_bow")
        assert rejection_codes(rejection) == ["combat.attack.out_of_range"]

    def test_a_shot_with_no_line_of_sight_is_refused(self):
        pillar = Battlefield(width=12, height=4, blocked=((5, 0), (5, 1), (5, 2)), exits=("0,1:west",))
        session = self.bowman(field=pillar)
        stand(session, THIEF, (2, 1))
        stand(session, goblin(session), (8, 1))
        # The goblin stays in the party's sight through the cleric, who stands past the wall's end.
        put(session, cleric=(6, 3))
        open_round(session)
        stand(session, goblin(session), (7, 1))
        assert goblin(session) in _seen_monsters(session, session.battle.grid)
        refused_without_change(
            session,
            TakeTacticalAction(
                action=TacticalAction(
                    character_id=THIEF, action="attack", targets=(goblin(session),), weapon_id="short_bow"
                )
            ),
            "tactical.action.out_of_sight",
        )


# ---------------------------------------------------------------------- the phases


class TestPhases:
    def test_a_move_after_a_blow_is_refused_at_no_cost(self):
        session = armed_session(PHASES)
        stand(session, FIGHTER, (5, 1))
        stand(session, goblin(session), (6, 1))
        open_round(session)
        assert act(session, FIGHTER, targets=(goblin(session),), weapon_id="sword").accepted
        assert session.view(Visibility.PLAYER).encounter.tactical.phase == "melee"
        rejection = refused_without_change(
            session, MoveCombatant(character_id=THIEF, path=((2, 1), (3, 1))), "tactical.phase.passed"
        )
        assert rejection.params == {"character": THIEF, "phase": "melee"}

    def test_a_shot_after_a_blow_and_a_hide_after_a_shot_are_refused(self):
        arms = {**ARMS, THIEF: ("short_bow", "arrows")}
        session = armed_session(PHASES, arms=arms, count=2)
        first, second = monster_ids(session)
        stand(session, THIEF, (2, 1))
        stand(session, first, (9, 1))
        stand(session, FIGHTER, (5, 3))
        stand(session, second, (6, 3))
        open_round(session)
        assert act(session, THIEF, targets=(first,), weapon_id="short_bow").accepted
        assert session.battle.grid.round.phase == "missiles"
        refused_without_change(
            session,
            TakeTacticalAction(action=TacticalAction(character_id=FIGHTER, action="hide")),
            "tactical.phase.passed",
        )
        assert act(session, FIGHTER, targets=(second,), weapon_id="sword").accepted
        assert session.battle.grid.round.phase == "melee"

    def test_the_view_shows_the_phase_only_under_phases(self):
        session = armed_session(COMBATANTS)
        open_round(session)
        assert session.view(Visibility.PLAYER).encounter.tactical.phase is None
        session = armed_session(PHASES)
        open_round(session)
        assert session.view(Visibility.PLAYER).encounter.tactical.phase == "movement"

    @pytest.mark.parametrize("ruleset", [COMBATANTS, INDIVIDUAL], ids=["combatants", "individual"])
    def test_a_member_moves_then_acts_and_cannot_move_after(self, ruleset):
        session = armed_session(ruleset, count=2)
        stand(session, FIGHTER, (4, 1))
        stand(session, goblin(session), (6, 1))
        open_round(session)
        until_acting(session, FIGHTER)
        assert session.execute(MoveCombatant(character_id=FIGHTER, path=((4, 1), (5, 1)))).accepted
        assert act(session, FIGHTER, targets=(goblin(session),), weapon_id="sword").accepted
        result = session.execute(MoveCombatant(character_id=FIGHTER, path=((5, 1), (5, 0))))
        assert rejection_codes(result) == ["tactical.turn.finished"]


# ---------------------------------------------------------------------- facing and the rear arc


class TestFacing:
    def test_the_attacker_faces_the_target_and_the_target_turns_to_face_it(self):
        session = armed_session()
        stand(session, FIGHTER, (5, 1))
        stand(session, goblin(session), (6, 2))
        face(session, FIGHTER, Facing.NORTH)
        face(session, goblin(session), Facing.SOUTHWEST)
        open_round(session)
        result = act(session, FIGHTER, targets=(goblin(session),), weapon_id="sword")
        turned = [event for event in result.events if isinstance(event, CombatantFacedEvent)]
        assert turned[0].combatant_id == FIGHTER and turned[0].facing == "southeast"
        if session.battle is not None and not has_died(session, goblin(session)):
            assert facing_of(session, goblin(session)) is Facing.NORTHWEST
            assert goblin(session) in session.battle.grid.turned

    def test_a_target_struck_from_its_rear_arc_doesnt_turn(self, contexts):
        session = armed_session()
        stand(session, FIGHTER, (5, 1))
        stand(session, goblin(session), (6, 1))
        face(session, goblin(session), Facing.EAST)
        open_round(session)
        assert act(session, FIGHTER, targets=(goblin(session),), weapon_id="sword").accepted
        assert facing_of(session, goblin(session)) is Facing.EAST
        assert contexts[0][2].behind_target

    def test_a_turned_target_stays_turned_so_a_flanker_strikes_from_behind(self, contexts):
        session = armed_session(count=1, arms={**ARMS, THIEF: ("short_sword",)})
        target = goblin(session)
        stand(session, FIGHTER, (5, 1))
        stand(session, target, (6, 1))
        stand(session, THIEF, (7, 1))
        face(session, target, Facing.EAST)
        open_round(session)
        # The thief strikes from the front, and the goblin turns east to face them; then the fighter is behind it.
        assert act(session, THIEF, targets=(target,), weapon_id="short_sword").accepted
        if session.battle is None or has_died(session, target):
            pytest.skip("the goblin fell to the first blow")
        assert facing_of(session, target) is Facing.EAST
        assert act(session, FIGHTER, targets=(target,), weapon_id="sword").accepted
        assert [context.behind_target for _, _, context in contexts] == [False, True]

    def test_a_shieldless_rear_attack_on_a_member_by_a_monster(self, contexts):
        session = armed_session(hold=False)
        stand(session, FIGHTER, (5, 1))
        stand(session, goblin(session), (4, 1))
        face(session, FIGHTER, Facing.EAST)
        open_round(session)
        for _ in range(4):
            if session.battle is None or any(attacker == goblin(session) for attacker, _, _ in contexts):
                break
            session.execute(EndTacticalTurn())
        blows = [context for attacker, _, context in contexts if attacker == goblin(session)]
        assert blows and blows[0].behind_target


def has_died(session, combatant_id) -> bool:
    creature = session.combatant(combatant_id)
    return any(condition.condition is Condition.DEAD for condition in creature.conditions)


# ---------------------------------------------------------------------- the back-stab


class TestBackStab:
    def test_the_free_round_route(self):
        session = armed_session()
        target = goblin(session)
        stand(session, THIEF, (5, 1))
        stand(session, target, (6, 1))
        open_round(session)
        result = act(session, THIEF, targets=(target,), weapon_id="short_sword", back_stab=True)
        assert result.accepted, result.rejections
        assert attacks(result)[0].back_stab

    def test_the_hiding_route(self):
        session = armed_session(ruleset=Ruleset(combat_mode="tactical", back_stab_needs_both_skills=False))
        target = goblin(session)
        stand(session, THIEF, (5, 1))
        stand(session, target, (6, 1))
        session.battle.monsters_hold_rounds = 0
        session.battle.hiding[THIEF] = True
        open_round(session)
        if THIEF not in session.view(Visibility.PLAYER).encounter.tactical.acting:
            pytest.skip("the monsters act first")
        result = act(session, THIEF, targets=(target,), weapon_id="short_sword", back_stab=True)
        assert result.accepted, result.rejections
        assert attacks(result)[0].back_stab
        assert THIEF not in session.battle.hiding

    @pytest.mark.parametrize("flag", [True, False])
    def test_the_engaged_foe_route_needs_the_flag(self, flag):
        rules = Ruleset(combat_mode="tactical", back_stab_engaged_foe=flag)
        session = armed_session(ruleset=rules)
        target = goblin(session)
        stand(session, FIGHTER, (5, 1))
        stand(session, target, (6, 1))
        stand(session, THIEF, (7, 1))
        face(session, target, Facing.WEST)
        open_round(session)
        session.battle.grid.round.monsters_held = False  # the free round's own route is tested on its own
        session.battle.grid.struck_at = {target: [FIGHTER]}
        result = act(session, THIEF, targets=(target,), weapon_id="short_sword", back_stab=True)
        if flag:
            assert result.accepted, result.rejections
            assert attacks(result)[0].back_stab
        else:
            assert rejection_codes(result) == ["battle.declaration.back_stab_target_aware"]

    def test_a_miss_counts_as_struck_at(self):
        session = armed_session()
        target = goblin(session)
        stand(session, FIGHTER, (5, 1))
        stand(session, target, (6, 1))
        open_round(session)
        result = act(session, FIGHTER, targets=(target,), weapon_id="sword")
        assert result.accepted
        assert session.battle is None or session.battle.grid.struck_at.get(target) == [FIGHTER]

    def test_the_record_clears_when_the_target_s_turn_starts(self):
        session = armed_session(hold=False)
        target = goblin(session)
        session.battle.grid.struck_at = {target: [FIGHTER]}
        open_round(session)
        events = []
        for _ in range(6):
            if session.battle is None or session.battle.grid.round is None:
                break
            events.extend(session.execute(EndTacticalTurn()).events)
        assert any(event.code == "tactical.turn.started" and event.combatant_id == target for event in events)
        assert target not in session.battle.grid.struck_at


# ---------------------------------------------------------------------- retreat, hide, slow weapons


class TestDeclarations:
    def test_a_retreating_member_cannot_attack(self):
        session = armed_session()
        stand(session, FIGHTER, (5, 1))
        stand(session, goblin(session), (6, 1))
        open_round(session, TacticalDeclaration(character_id=FIGHTER, move="retreat"))
        refused_without_change(
            session,
            TakeTacticalAction(
                action=TacticalAction(character_id=FIGHTER, action="attack", targets=(goblin(session),))
            ),
            "tactical.action.retreating",
        )

    def test_a_retreating_member_is_struck_at_plus_two_without_a_shield(self, contexts):
        session = armed_session(hold=False)
        stand(session, FIGHTER, (5, 1))
        stand(session, goblin(session), (6, 1))
        face(session, goblin(session), Facing.WEST)
        open_round(session, TacticalDeclaration(character_id=FIGHTER, move="retreat"))
        for _ in range(4):
            if session.battle is None or session.battle.grid.round is None:
                break
            session.execute(EndTacticalTurn())
        blows = [context for attacker, target, context in contexts if target == FIGHTER]
        assert blows and all(context.defender_retreating for context in blows)

    def test_a_thief_hides_away_from_the_enemy_and_not_beside_it(self):
        session = armed_session()
        open_round(session)
        result = act(session, THIEF, "hide")
        assert result.accepted, result.rejections
        assert any(isinstance(event, HideAttemptedEvent) for event in result.events)
        assert THIEF in session.battle.hiding
        session = armed_session()
        stand(session, THIEF, (5, 1))
        stand(session, goblin(session), (6, 1))
        open_round(session)
        refused_without_change(
            session,
            TakeTacticalAction(action=TacticalAction(character_id=THIEF, action="hide")),
            "battle.declaration.hide_in_front_rank",
        )

    def test_a_fighter_cannot_hide(self):
        session = armed_session()
        open_round(session)
        refused_without_change(
            session,
            TakeTacticalAction(action=TacticalAction(character_id=FIGHTER, action="hide")),
            "battle.declaration.hide_not_a_thief",
        )

    def test_a_declared_slow_weapon_puts_the_member_last(self):
        session = armed_session(INDIVIDUAL, arms={**ARMS, FIGHTER: ("two_handed_sword",)})
        open_round(session, TacticalDeclaration(character_id=FIGHTER, weapon_id="two_handed_sword"))
        assert session.battle.grid.round.order[-1] == FIGHTER

    def test_an_undeclared_slow_weapon_is_refused(self):
        session = armed_session(arms={**ARMS, FIGHTER: ("two_handed_sword",)})
        stand(session, FIGHTER, (5, 1))
        stand(session, goblin(session), (6, 1))
        open_round(session)
        refused_without_change(
            session,
            TakeTacticalAction(
                action=TacticalAction(
                    character_id=FIGHTER, action="attack", targets=(goblin(session),), weapon_id="two_handed_sword"
                )
            ),
            "tactical.action.slow_weapon_undeclared",
        )

    def test_a_declared_weapon_has_to_be_wielded(self):
        session = armed_session()
        result = session.execute(
            DeclareTacticalRound(declarations=(TacticalDeclaration(character_id=FIGHTER, weapon_id="long_bow"),))
        )
        assert rejection_codes(result) == ["battle.declaration.weapon_not_wielded"]


# ---------------------------------------------------------------------- the monsters


class TestMonsters:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_monster_next_to_a_member_attacks_after_its_move(self, ruleset):
        session = armed_session(ruleset, hold=False)
        stand(session, FIGHTER, (5, 1))
        stand(session, goblin(session), (7, 1))
        open_round(session)
        events = []
        for _ in range(6):
            if session.battle is None or session.battle.grid.round is None:
                break
            events.extend(session.execute(EndTacticalTurn()).events)
        assert any(isinstance(event, AttackRolledEvent) and event.attacker_id == goblin(session) for event in events)

    def test_a_monster_with_a_ranged_routine_shoots_from_where_it_stands(self):
        field = Battlefield(width=30, height=4, exits=("0,1:west",))
        session = armed_session(template="cyclops", field=field, hold=False)
        stand(session, goblin(session), (20, 1))
        open_round(session)
        events = []
        for _ in range(4):
            if session.battle is None or session.battle.grid.round is None:
                break
            events.extend(session.execute(EndTacticalTurn()).events)
        shots = [event for event in events if isinstance(event, AttackRolledEvent)]
        assert shots and shots[0].attacker_id == goblin(session)
        assert where(session, goblin(session)) == (20, 1)

    def test_a_ring_shields_a_member_next_to_its_wearer(self):
        session = armed_session()
        ring = MagicItemInstance(instance_id="magic-item-0900", template_id="ring_of_protection_5_radius")
        session.member(THIEF).inventory.rings.append(ring)
        stand(session, FIGHTER, (5, 1))
        stand(session, THIEF, (5, 2))
        assert _ring_bonus(session, session.battle.grid, FIGHTER) == 1
        stand(session, THIEF, (5, 3))
        assert _ring_bonus(session, session.battle.grid, FIGHTER) == 0

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_group_that_fails_morale_leaves_by_an_exit(self, ruleset):
        session = armed_session(ruleset, hold=False)
        target = goblin(session)
        stand(session, target, (1, 0))
        session.encounter.groups[0].fleeing = True
        open_round(session)
        events = []
        for _ in range(6):
            if session.battle is None:
                break
            if session.battle.grid.round is None:
                open_round(session)
                continue
            events.extend(session.execute(EndTacticalTurn()).events)
        assert any(isinstance(event, CombatantLeftEvent) and event.combatant_id == target for event in events)
        assert any(isinstance(event, MonsterEscapedEvent) for event in events)
        assert any(isinstance(event, BattleEndedEvent) and event.code == "battle.ended.victory" for event in events)

    def test_a_fleeing_monster_with_no_exit_stands_its_ground(self):
        closed = Battlefield(width=12, height=4)
        session = armed_session(field=closed, hold=False)
        stand(session, FIGHTER, (5, 1))
        stand(session, goblin(session), (6, 1))
        session.encounter.groups[0].fleeing = True
        open_round(session)
        for _ in range(4):
            if session.battle is None or session.battle.grid.round is None:
                break
            session.execute(EndTacticalTurn())
        if session.battle is not None:
            assert where(session, goblin(session)) == (6, 1)

    def test_a_blocked_monster_remembers_the_square_724(self):
        session = armed_session(hold=False)
        target = goblin(session)
        stand(session, target, (9, 1))
        session.execute(SetMemberCondition(character_id=THIEF, condition=Condition.INVISIBLE))
        grid = session.battle.grid
        grid.blocked_memory = {target: [(8, 1)]}
        from osrlib.crawl._tactical_turns import _monster_path

        path = _monster_path(session, grid, target)
        assert path is None or (8, 1) not in path


# ---------------------------------------------------------------------- winning


def won_battle(seed: int = 4, ruleset=PHASES):
    """Play a battle by commands alone until it ends: the fighter and thief stand and fight two goblins."""
    from crawl_fixtures import build_party
    from osrlib.crawl.session import GameSession

    session = GameSession.new(build_party(), corridor_adventure(), seed=seed, ruleset=ruleset)
    session.execute(EnterDungeon(dungeon_id="crypt"))
    session.execute(TurnParty(facing=Direction.EAST))
    for member_id, item_id in ((FIGHTER, "sword"), (FIGHTER, "shield"), (THIEF, "short_sword")):
        session.execute(GrantItem(character_id=member_id, item_id=item_id))
        session.execute(EquipItem(character_id=member_id, item_id=item_id))
    session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=20))
    if session.mode is SessionMode.ENCOUNTER:
        session.execute(EngageBattle())
    for _ in range(80):
        if session.mode is not SessionMode.TACTICAL:
            break
        grid = session.battle.grid
        if grid.round is None:
            assert session.execute(DeclareTacticalRound()).accepted
            continue
        acted = False
        for member in session.view(Visibility.PLAYER).encounter.tactical.acting:
            for monster_id in grid.positions:
                result = act(session, member, targets=(monster_id,))
                if result.accepted:
                    acted = True
                    break
            if acted:
                break
        if not acted:
            assert session.execute(EndTacticalTurn()).accepted
    return session


@pytest.fixture(scope="module")
def won():
    session = won_battle()
    assert session.mode is not SessionMode.TACTICAL
    return session


class TestAWonBattle:
    def test_the_battle_ends_with_experience_as_in_an_abstract_battle(self, won):
        codes = [event.code for event in won.event_log]
        assert "battle.ended.victory" in codes
        assert won.mode is SessionMode.EXPLORING
        records = {record.monster_id: (record.outcome, record.xp) for record in won.defeated_monsters}
        # One goblin is slain, and the other fails morale and runs out by an exit, which routs it.
        assert records == {"monster-0001": ("slain", 5), "monster-0002": ("routed", 5)}

    def test_the_command_log_replays(self, won):
        from crawl_fixtures import build_party

        replayed = replay_game(
            4, party_to_document(build_party().members), corridor_adventure(), PHASES, won.command_log
        )
        assert session_state(replayed) == session_state(won)

    @pytest.mark.slow
    def test_a_save_at_every_command_boundary_plays_on_identically(self, won):
        from crawl_fixtures import build_party

        log = won.command_log
        for index in range(len(log) + 1):
            prefix = replay_game(4, party_to_document(build_party().members), corridor_adventure(), PHASES, log[:index])
            restored = load_game(json.loads(json.dumps(save_game(prefix))))
            assert session_state(restored) == session_state(prefix), index
            for entry in log[index:]:
                assert restored.execute(entry).accepted, (index, entry.command_type)
            assert session_state(restored) == session_state(won), index


class TestSaves:
    @pytest.mark.parametrize(
        ("edit", "message"),
        [
            (lambda grid: grid.update({"struck_at": {"monster-9999": [FIGHTER]}}), "struck_at"),
            (lambda grid: grid.update({"turned": ["monster-9999"]}), "turned"),
            (lambda grid: grid.update({"blocked_memory": {"monster-0001": [[40, 1]]}}), "off the field"),
        ],
    )
    def test_a_save_with_a_bad_record_of_the_attacks_is_refused(self, edit, message):
        session = armed_session()
        document = json.loads(json.dumps(save_game(session)))
        edit(document["payload"]["run"]["battle"]["grid"])
        with pytest.raises(ContentValidationError, match=message):
            load_game(document)

    def test_the_records_survive_a_save(self):
        session = armed_session()
        grid = session.battle.grid
        grid.struck_at = {goblin(session): [FIGHTER]}
        grid.turned = [goblin(session)]
        grid.blocked_memory = {goblin(session): [(4, 1)]}
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert session_state(restored) == session_state(session)


# ---------------------------------------------------------------------- the fix round's cases


EAST = Battlefield(width=12, height=4, exits=("0,1:west", "12,1:west", "12,2:west"))
"""The room with a second way out, on its east side."""


def toughen(creature, hit_points: int) -> None:
    """Give a creature enough hit points to outlast the test."""
    creature.max_hp = hit_points
    creature.current_hp = hit_points


def hasten(session, combatant_id: str) -> None:
    definition = EffectDefinition(kind="haste", params={"attacks_multiplier": 2, "movement_multiplier": 2})
    session.ledger.attach(
        definition, combatant_id, clock=session.clock, allocator=session.allocator, registry=session.registry()
    )


def play_out(session, rounds: int = 6) -> list:
    """End turns, and open rounds, until the battle ends or `rounds` rounds pass, and return every event."""
    events = []
    for _ in range(rounds * 6):
        if session.mode is not SessionMode.TACTICAL:
            break
        if session.battle.grid.round is None:
            rounds -= 1
            if rounds < 0:
                break
            result = session.execute(DeclareTacticalRound())
        else:
            result = session.execute(EndTacticalTurn())
        assert result.accepted, result.rejections
        events.extend(result.events)
    return events


class TestEndings:
    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_a_group_partly_gone_and_partly_dead_ends_the_battle(self, ruleset):
        session = armed_session(ruleset, count=2, field=EAST, hold=False)
        runner, cornered = monster_ids(session)
        put(session, fighter=(5, 1), **{runner.replace("-", "_"): (11, 1), cornered.replace("-", "_"): (6, 1)})
        afflict(session.combatant(cornered), Condition.PARALYSED)
        session.encounter.groups[0].fleeing = True
        events = []
        for _ in range(30):
            if session.mode is not SessionMode.TACTICAL:
                break
            grid = session.battle.grid
            left = [entry.id for entry in grid.left]
            if grid.round is None:
                result = session.execute(DeclareTacticalRound())
            elif runner in left and FIGHTER in session.view(Visibility.PLAYER).encounter.tactical.acting:
                result = act(session, FIGHTER, targets=(cornered,), weapon_id="sword")
            else:
                result = session.execute(EndTacticalTurn())
            assert result.accepted, result.rejections
            events.extend(result.events)
        assert session.mode is SessionMode.EXPLORING
        assert [event.code for event in events if event.code.startswith("battle.ended")] == ["battle.ended.victory"]
        assert any(isinstance(event, MonsterEscapedEvent) for event in events)
        records = {record.monster_id: record.outcome for record in session.defeated_monsters}
        assert records == {runner: "routed", cornered: "slain"}

    def test_monsters_that_flee_in_their_move_phase_end_the_battle_at_once(self):
        for seed in range(1, 40):
            session = armed_session(PHASES, count=1, field=EAST, hold=False, seed=seed)
            (runner,) = monster_ids(session)
            put(session, **{runner.replace("-", "_"): (11, 1)})
            session.encounter.groups[0].fleeing = True
            result = session.execute(DeclareTacticalRound())
            rolled = next(event for event in result.events if event.code == "combat.initiative.rolled")
            if not rolled.order[0].startswith("monster"):
                continue
            codes = [event.code for event in result.events]
            ended = codes.index("battle.ended.victory")
            assert "tactical.turn.started" not in codes[codes.index("tactical.combatant.left") : ended]
            assert session.mode is SessionMode.EXPLORING
            return
        raise AssertionError("no seed gave the monsters the first turn")


class TestHaste:
    def test_a_hasted_member_swings_twice(self):
        session = armed_session(template="ogre", count=1)
        hasten(session, FIGHTER)
        stand(session, FIGHTER, (5, 1))
        stand(session, goblin(session), (6, 1))
        toughen(session.combatant(goblin(session)), 200)
        open_round(session)
        result = act(session, FIGHTER, targets=(goblin(session),), weapon_id="sword")
        assert [event.attacker_id for event in attacks(result)] == [FIGHTER, FIGHTER]

    def test_the_second_swing_isn_t_made_when_the_first_kills_the_last_monster(self):
        for seed in range(1, 40):
            session = armed_session(count=1, seed=seed)
            target = goblin(session)
            hasten(session, FIGHTER)
            stand(session, FIGHTER, (5, 1))
            stand(session, target, (6, 1))
            session.combatant(target).current_hp = 1
            open_round(session)
            result = act(session, FIGHTER, targets=(target,), weapon_id="sword")
            if not attacks(result)[0].code.endswith("hit"):
                continue
            assert len(attacks(result)) == 1
            assert session.mode is SessionMode.EXPLORING
            assert "battle.ended.victory" in [event.code for event in result.events]
            return
        raise AssertionError("no seed gave a first hit")

    def test_a_hasted_monster_strikes_twice(self):
        session = armed_session(hold=False)
        target = goblin(session)
        hasten(session, target)
        stand(session, FIGHTER, (5, 1))
        stand(session, target, (6, 1))
        toughen(session.member(FIGHTER), 200)
        open_round(session)
        events = []
        for _ in range(6):
            if session.battle is None or session.battle.grid.round is None:
                break
            events.extend(session.execute(EndTacticalTurn()).events)
        assert [event.attacker_id for event in events if isinstance(event, AttackRolledEvent)] == [target, target]


class TestMoreRules:
    def test_a_crossbow_fired_last_round_needs_a_round_to_reload(self):
        rules = Ruleset(combat_mode="tactical", weapon_reload=True)
        arms = {**ARMS, THIEF: ("crossbow", "crossbow_bolts")}
        session = armed_session(rules, arms=arms, count=2)
        target = goblin(session)
        stand(session, THIEF, (2, 1))
        stand(session, target, (7, 1))
        toughen(session.combatant(target), 200)
        session.battle.monsters_hold_rounds = 2
        crossbow = TacticalDeclaration(character_id=THIEF, weapon_id="crossbow")
        open_round(session, crossbow)
        until_acting(session, THIEF)
        assert act(session, THIEF, targets=(target,), weapon_id="crossbow").accepted
        # The thief's slow turn comes last, so the shot ends the round.
        while session.battle.grid.round is not None:
            assert session.execute(EndTacticalTurn()).accepted
        assert session.battle.fired_last_round == [THIEF]
        open_round(session, crossbow)
        until_acting(session, THIEF)
        result = act(session, THIEF, targets=(target,), weapon_id="crossbow")
        assert rejection_codes(result) == ["combat.attack.reload"]

    def test_a_member_in_a_fighting_withdrawal_can_attack(self):
        session = armed_session(count=2)
        target = goblin(session)
        stand(session, FIGHTER, (5, 1))
        stand(session, target, (6, 1))
        open_round(session, TacticalDeclaration(character_id=FIGHTER, move="fighting_withdrawal"))
        result = act(session, FIGHTER, targets=(target,), weapon_id="sword")
        assert result.accepted, result.rejections
        assert attacks(result)[0].attacker_id == FIGHTER

    def test_a_missile_back_stab_is_refused(self):
        session = armed_session(arms={**ARMS, THIEF: ("short_bow", "arrows")})
        stand(session, THIEF, (2, 1))
        stand(session, goblin(session), (7, 1))
        open_round(session)
        refused_without_change(
            session,
            TakeTacticalAction(
                action=TacticalAction(
                    character_id=THIEF,
                    action="attack",
                    targets=(goblin(session),),
                    weapon_id="short_bow",
                    back_stab=True,
                )
            ),
            "battle.declaration.back_stab_not_melee",
        )

    def test_an_attack_names_one_target(self):
        session = armed_session(count=2)
        open_round(session)
        rejection = refused_without_change(
            session,
            TakeTacticalAction(
                action=TacticalAction(character_id=FIGHTER, action="attack", targets=tuple(monster_ids(session)))
            ),
            "tactical.action.too_many_targets",
        )
        assert rejection.params == {"character": FIGHTER, "supplied": 2}

    def test_an_undeclared_slow_weapon_names_the_weapon(self):
        session = armed_session(arms={**ARMS, FIGHTER: ("two_handed_sword",)}, count=2)
        stand(session, FIGHTER, (5, 1))
        stand(session, goblin(session), (6, 1))
        open_round(session)
        result = act(session, FIGHTER, targets=(goblin(session),), weapon_id="two_handed_sword")
        assert result.rejections[0].params == {"character": FIGHTER, "item": "two_handed_sword"}

    def test_under_phases_the_monsters_move_then_shoot_then_strike(self):
        field = Battlefield(width=30, height=4, exits=("0,1:west",))
        session = armed_session(PHASES, template="cyclops", count=2, field=field, hold=False)
        striker, shooter = monster_ids(session)
        for member_id in (FIGHTER, THIEF, CLERIC, MAGIC_USER):
            toughen(session.member(member_id), 500)
        stand(session, FIGHTER, (5, 1))
        stand(session, striker, (6, 1))
        stand(session, shooter, (25, 1))
        open_round(session)
        events = []
        for _ in range(6):
            if session.battle is None or session.battle.grid.round is None:
                break
            events.extend(session.execute(EndTacticalTurn()).events)
        monster_attacks = [event.attacker_id for event in events if isinstance(event, AttackRolledEvent)]
        assert monster_attacks and monster_attacks[0] == shooter
        assert striker in monster_attacks

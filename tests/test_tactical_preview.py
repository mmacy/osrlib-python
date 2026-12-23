"""What the players are shown of a tactical battle: the previews, the view, and the players' copy of a monster's move.

The properties fuzz battles with the tactical fuzz's commands and check two things after each command. The previews
change nothing, the random streams included, and they agree with `execute`: every option a preview offers is accepted
on a copy of the session, and a sample of the choices it doesn't offer are refused. The tests after them check
each kind of option, the view's fields, and the players' copy of a monster's path, each on a battle set up for it.
"""

import json

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from osrlib.core import tactical as kernel
from osrlib.core.combat import TargetingMode, burning_oil_pool_definition
from osrlib.core.effects import ActiveCondition, Condition, EffectDefinition
from osrlib.core.events import SavingThrowRolledEvent, SpellCastEvent, TargetsSelectedEvent, Visibility
from osrlib.core.items import MagicItemCategory, MagicItemInstance, magic_item_template
from osrlib.core.spells import MemorizedSpell
from osrlib.crawl._tactical_actions import _moved
from osrlib.crawl._tactical_battle import _present, _seen_monsters, _seen_squares, _sides, _visible_enemies
from osrlib.crawl.commands import (
    DeclareTacticalRound,
    EndTacticalTurn,
    EnterDungeon,
    GrantItem,
    MoveCombatant,
    SessionMode,
    TacticalAction,
    TacticalDeclaration,
    TakeTacticalAction,
)
from osrlib.crawl.dungeon import Direction, DoorSpec, cell_ref
from osrlib.crawl.events import player_copy
from osrlib.crawl.tactical import (
    TacticalAimRule,
    preview_tactical_area,
    preview_tactical_declaration,
    preview_tactical_turn,
)
from osrlib.persistence import load_game, save_game
from test_crawl_properties import FUZZ_RULESETS, tactical_battle_session, tactical_command
from test_tactical_attacks import armed_session, face, open_round, stand, until_acting
from test_tactical_battle import (
    ALL_RULESETS,
    CLERIC,
    COMBATANTS,
    FIGHTER,
    INDIVIDUAL,
    MAGIC_USER,
    PHASES,
    THIEF,
    afflict,
    monster_ids,
    put,
    where,
)
from test_tactical_doors import OPEN, declare, door_session, stage
from test_tactical_magic import WALLED, enchant, give, magic_session

MEMBERS = (FIGHTER, THIEF, CLERIC, MAGIC_USER)
MAGIC_ROOM = kernel.Battlefield(width=12, height=4, exits=("0,1:west", "0,2:west"))


def frozen(session) -> str:
    """The whole saved state of the session, its random streams included, as one string."""
    return json.dumps(save_game(session), sort_keys=True)


def accepted(session, command) -> bool:
    copy = load_game(save_game(session))
    return copy.execute(command).accepted


def act(member_id: str, action: str, **fields) -> TakeTacticalAction:
    return TakeTacticalAction(action=TacticalAction(character_id=member_id, action=action, **fields))


def preview_everything(session) -> None:
    """Call every preview for every member and every option's path."""
    preview_tactical_declaration(session)
    for member_id in MEMBERS:
        preview = preview_tactical_turn(session, member_id)
        for move in preview.moves[:3]:
            preview.path(move.square)
    session.preview(EndTacticalTurn())


def check_agreement(session, data) -> None:
    """Every option a sample of the previews offers is accepted, and a sample of the choices left out are refused."""
    grid = session.battle.grid
    if grid.round is None:
        preview = preview_tactical_declaration(session)
        for option in preview.members:
            for move in option.moves:
                declaration = TacticalDeclaration(character_id=option.character_id, move=move)
                assert accepted(session, DeclareTacticalRound(declarations=(declaration,)))
            for move in ("fighting_withdrawal", "retreat"):
                if move not in option.moves:
                    declaration = TacticalDeclaration(character_id=option.character_id, move=move)
                    assert not accepted(session, DeclareTacticalRound(declarations=(declaration,)))
            for weapon_id in option.weapons:
                declaration = TacticalDeclaration(character_id=option.character_id, weapon_id=weapon_id)
                assert accepted(session, DeclareTacticalRound(declarations=(declaration,)))
        check_gaze_defenses(session)
        return
    seen_squares = _seen_squares(session, grid)
    seen_monsters = _seen_monsters(session, grid)
    for member_id in session.view(Visibility.PLAYER).encounter.tactical.acting:
        preview = preview_tactical_turn(session, member_id)
        assert preview.rejection is None
        # Nothing in the preview names a monster the party can't see or a square it hasn't seen.
        assert {option.target_id for option in preview.attacks} <= seen_monsters
        if seen_squares is not None:
            assert {move.square for move in preview.moves} <= seen_squares
            assert {option.square for option in preview.exits} <= seen_squares
        if preview.moves:
            move = data.draw(st.sampled_from(preview.moves))
            path = preview.path(move.square)
            assert path is not None and path[-1] == move.square
            assert accepted(session, MoveCombatant(character_id=member_id, path=path))
        if preview.exits:
            option = data.draw(st.sampled_from(preview.exits))
            path = preview.path(option.square, exit=option.exit)
            assert path is not None
            assert accepted(session, MoveCombatant(character_id=member_id, path=path, exit=option.exit))
        check_unoffered_move(session, member_id, preview, data)
        for option in preview.attacks:
            command = act(
                member_id,
                "attack",
                targets=(option.target_id,),
                weapon_id=option.weapon_id,
                ammunition_id=option.ammunition_id,
                back_stab=option.back_stab is not None,
            )
            assert accepted(session, command), option
        offered = {(option.target_id, option.weapon_id) for option in preview.attacks}
        for monster_id in sorted(seen_monsters & set(_present(session, grid))):
            if not any(target == monster_id for target, _ in offered):
                assert not accepted(session, act(member_id, "attack", targets=(monster_id,)))
        check_body_attacks(session, member_id, data)
        assert accepted(session, act(member_id, "hide")) is preview.can_hide
        doors = {(option.door_side, option.action) for option in preview.doors}
        for side in Direction:
            for kind in ("open_door", "close_door"):
                assert accepted(session, act(member_id, kind, door_side=side)) is ((side.value, kind) in doors)


def check_gaze_defenses(session) -> None:
    """Each guard against a gaze the declaration preview offers is accepted, and each it leaves out is refused.

    A member the preview leaves out, such as one who can't act, is offered no guard, so both are refused for them.
    """
    offered = {option.character_id: option.gaze_defenses for option in preview_tactical_declaration(session).members}
    for member in session.party.members:
        for defense in ("avert_eyes", "mirror"):
            declaration = TacticalDeclaration(character_id=member.id, gaze_defense=defense)
            expected = defense in offered.get(member.id, ())
            assert accepted(session, DeclareTacticalRound(declarations=(declaration,))) is expected, declaration


def check_body_attacks(session, member_id: str, data) -> None:
    """Every blow at a body the turn preview offers is accepted, and a sample of the blows it leaves out is refused.

    The view lists every body on the field, in the light or not, and the preview offers blows only at those.
    """
    from osrlib.crawl import _tactical_monsters

    grid = session.battle.grid
    preview = preview_tactical_turn(session, member_id)
    bodies = _tactical_monsters._bodies(session, grid)
    viewed = {body.id for body in session.view(Visibility.PLAYER).encounter.tactical.bodies}
    assert set(bodies) == viewed
    assert {option.target_id for option in preview.body_attacks} <= set(bodies)
    for option in preview.body_attacks:
        command = act(
            member_id,
            "attack",
            targets=(option.target_id,),
            weapon_id=option.weapon_id,
            ammunition_id=option.ammunition_id,
        )
        assert accepted(session, command), option
    offered = {(option.target_id, option.weapon_id) for option in preview.body_attacks}
    member = session.member(member_id)
    weapons = [None, "torch"] + [
        instance.instance_id if isinstance(instance, MagicItemInstance) else instance.template.id
        for instance in member.inventory.wielded
    ]
    left_out = [
        (body_id, weapon_id)
        for body_id in _tactical_monsters._bodies(session, grid)
        for weapon_id in weapons
        if (body_id, weapon_id) not in offered
        # A blow that names no weapon strikes with the one the member would choose, which may be offered.
        and not (weapon_id is None and any(target == body_id for target, _ in offered))
    ]
    for body_id, weapon_id in (
        data.draw(st.lists(st.sampled_from(left_out), max_size=2, unique=True)) if left_out else ()
    ):
        command = act(member_id, "attack", targets=(body_id,), weapon_id=weapon_id)
        assert not accepted(session, command), (body_id, weapon_id)


def check_unoffered_move(session, member_id: str, preview, data) -> None:
    """A path over seen squares to a seen square the preview doesn't offer is refused."""
    grid = session.battle.grid
    if preview.move_rejection is not None:
        start = grid.positions[member_id].square
        for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1)):
            there = (start[0] + dx, start[1] + dy)
            if grid.battlefield.in_bounds(there):
                command = MoveCombatant(character_id=member_id, path=(start, there))
                assert not accepted(session, command)
        return
    present = _present(session, grid)
    allies, _ = _sides(session, present, member_id)
    seen = _seen_squares(session, grid)
    offered = {move.square for move in preview.moves} | {present[member_id]}
    candidates = [
        square
        for square in (seen if seen is not None else _squares(grid.battlefield))
        if square not in offered and square not in grid.battlefield.blocked and square not in allies.values()
    ]
    if not candidates:
        return
    square = data.draw(st.sampled_from(sorted(candidates)))
    enemies = set(_visible_enemies(session, grid, member_id, present).values())
    unseen = set() if seen is None else set(_squares(grid.battlefield)) - set(seen)
    if square in enemies:
        return
    route = kernel.shortest_path(
        grid.battlefield,
        present[member_id],
        square,
        blocking=frozenset(enemies | (unseen - set(allies.values()) - {present[member_id]})),
        pass_through=frozenset(allies.values()),
    )
    if route is not None:
        assert not accepted(session, MoveCombatant(character_id=member_id, path=tuple(route)))


def to_a_door(session, member_id: str) -> None:
    """Stand a member on a free square beside a door of the field, when there is one."""
    grid = session.battle.grid
    if grid.field is None:
        return
    taken = set(_present(session, grid).values())
    for square in _squares(grid.battlefield):
        if square in taken or square in grid.battlefield.blocked:
            continue
        if any(grid.field.door_on(square, side.value) is not None for side in Direction):
            put(session, **{member_id: square})
            return


def _squares(battlefield):
    ox, oy = battlefield.origin
    return [(x, y) for y in range(oy, oy + battlefield.height) for x in range(ox, ox + battlefield.width)]


@pytest.mark.slow
@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    seed=st.integers(min_value=0, max_value=2**32),
    ruleset=st.sampled_from(FUZZ_RULESETS[1:]),
    supplied=st.booleans(),
    invisible=st.booleans(),
    doors=st.booleans(),
    armed=st.booleans(),
    data=st.data(),
)
def test_the_previews_change_nothing_and_agree_with_execute(seed, ruleset, supplied, invisible, doors, armed, data):
    session = tactical_battle_session(seed, ruleset, supplied, invisible, doors, armed)
    if doors and data.draw(st.booleans()):
        to_a_door(session, data.draw(st.sampled_from(MEMBERS)))
    for _ in range(data.draw(st.integers(1, 10))):
        if session.mode is not SessionMode.TACTICAL:
            break
        before = frozen(session)
        preview_everything(session)
        assert frozen(session) == before
        check_agreement(session, data)
        assert frozen(session) == before
        if session.battle.grid.round is None and data.draw(st.booleans()):
            # Declare a round from the preview's options, so the battles take in withdrawals, retreats, and slow
            # weapons, and the declarations together are accepted.
            declarations = []
            for option in preview_tactical_declaration(session).members:
                move = data.draw(st.sampled_from((None, *option.moves)))
                weapon_id = data.draw(st.sampled_from((None, *option.weapons)))
                if move is not None or weapon_id is not None:
                    declarations.append(
                        TacticalDeclaration(character_id=option.character_id, move=move, weapon_id=weapon_id)
                    )
            result = session.execute(DeclareTacticalRound(declarations=tuple(declarations)))
            assert result.accepted, result.rejections
        else:
            session.execute(data.draw(tactical_command(session)))


@pytest.mark.slow
@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    fighter=st.tuples(st.integers(1, 10), st.integers(0, 3)),
    offset=st.sampled_from([(dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if (dx, dy) != (0, 0)]),
    move=st.sampled_from(["fighting_withdrawal", "retreat"]),
    data=st.data(),
)
def test_a_withdrawal_preview_agrees_with_execute(fighter, offset, move, data):
    """The squares offered to a member who declared a withdrawal or a retreat are accepted, and others refused."""
    session = armed_session(COMBATANTS, count=2)
    goblin, other = monster_ids(session)
    there = (fighter[0] + offset[0], fighter[1] + offset[1])
    if not session.battle.grid.battlefield.in_bounds(there):
        return
    put(session, fighter=fighter, thief=(0, 0), cleric=(0, 1), magic_user=(0, 2))
    stand(session, goblin, there)
    stand(session, other, (11, 3) if there != (11, 3) and fighter != (11, 3) else (11, 0))
    if len(set(_present(session, session.battle.grid).values())) < 6:
        return
    open_round(session, TacticalDeclaration(character_id=FIGHTER, move=move))
    until_acting(session, FIGHTER)
    preview = preview_tactical_turn(session, FIGHTER)
    assert preview.rejection is None and preview.move_rejection is None
    for option in preview.moves:
        path = preview.path(option.square)
        assert path is not None and accepted(session, MoveCombatant(character_id=FIGHTER, path=path)), option
    for option in preview.exits:
        path = preview.path(option.square, exit=option.exit)
        assert path is not None
        assert accepted(session, MoveCombatant(character_id=FIGHTER, path=path, exit=option.exit)), option
    check_unoffered_move(session, FIGHTER, preview, data)


# ---------------------------------------------------------------------- the options, battle by battle


class TestTheTurnPreview:
    def test_a_member_whose_turn_it_isn_t_gets_the_command_s_rejection(self):
        session = armed_session(PHASES)
        preview = preview_tactical_turn(session, FIGHTER)
        assert preview.rejection is not None and preview.rejection.code == "tactical.round.not_open"
        assert preview.moves == () and preview.attacks == ()

    def test_moves_carry_cost_and_movement_left_and_say_where_a_move_stops(self):
        session = armed_session(COMBATANTS)
        goblin = monster_ids(session)[0]
        stand(session, goblin, (6, 1))
        open_round(session)
        preview = preview_tactical_turn(session, FIGHTER)
        by_square = {move.square: move for move in preview.moves}
        start = where(session, FIGHTER)
        step = (start[0] + 1, start[1])
        assert by_square[step].cost == 2
        assert by_square[step].movement_left == preview_tactical_turn(session, FIGHTER).moves[0].movement_left
        assert by_square[(5, 1)].ends_move and not by_square[step].ends_move
        # A square next to the goblin ends the move, so no square past it is offered through it.
        assert (7, 1) not in by_square or by_square[(7, 1)].cost > by_square[(5, 1)].cost

    def test_a_member_in_melee_with_no_withdrawal_can_t_move(self):
        session = armed_session(COMBATANTS)
        stand(session, monster_ids(session)[0], (3, 0))
        open_round(session)
        preview = preview_tactical_turn(session, FIGHTER)
        assert preview.move_rejection is not None and preview.move_rejection.code == "tactical.move.in_melee"
        assert preview.moves == () and preview.exits == ()

    def test_a_withdrawal_offers_only_squares_no_nearer_the_enemy(self):
        session = armed_session(COMBATANTS)
        goblin = monster_ids(session)[0]
        stand(session, goblin, (3, 0))
        open_round(session, TacticalDeclaration(character_id=FIGHTER, move="fighting_withdrawal"))
        preview = preview_tactical_turn(session, FIGHTER)
        assert preview.moves
        there = where(session, goblin)
        for move in preview.moves:
            path = preview.path(move.square)
            assert path is not None
            distances = [kernel.distance_points(square, there) for square in path]
            assert distances == sorted(distances)
            assert not kernel.adjacent(session.battle.grid.battlefield, move.square, there)
            assert accepted(session, MoveCombatant(character_id=FIGHTER, path=path))

    def test_attacks_name_the_weapon_kind_and_range_band(self):
        session = armed_session(
            COMBATANTS, arms={FIGHTER: ("sword", "shield"), THIEF: ("short_sword",), MAGIC_USER: ("dagger",)}
        )
        goblin = monster_ids(session)[0]
        stand(session, goblin, (3, 1))
        open_round(session)
        fighter = preview_tactical_turn(session, FIGHTER)
        # The fighter carries the party's lit torch, which is in their hand, so it's a weapon too.
        assert [(option.target_id, option.weapon_id, option.kind) for option in fighter.attacks] == [
            (goblin, "sword", "melee"),
            (goblin, "torch", "melee"),
        ]
        until_acting(session, MAGIC_USER)
        put(session, magic_user=(3, 3))
        thrown = [option for option in preview_tactical_turn(session, MAGIC_USER).attacks if option.target_id == goblin]
        assert [(option.weapon_id, option.kind, option.range_band) for option in thrown] == [
            ("dagger", "missile", "short")
        ]

    def test_a_back_stab_is_offered_in_the_free_round_and_on_an_engaged_foe_from_the_rear(self):
        session = armed_session(COMBATANTS)
        goblin = monster_ids(session)[0]
        stand(session, goblin, (5, 1))
        stand(session, FIGHTER, (4, 1))
        stand(session, THIEF, (6, 1))
        face(session, goblin, kernel.Facing.WEST)
        open_round(session)
        until_acting(session, THIEF)
        assert [option.back_stab for option in preview_tactical_turn(session, THIEF).attacks] == ["surprise"]
        # Out of the free round, the goblin is fair game from behind once the fighter has struck at it.
        grid = session.battle.grid
        grid.round = grid.round.model_copy(update={"monsters_held": False})
        assert [option.back_stab for option in preview_tactical_turn(session, THIEF).attacks] == [None]
        grid.struck_at = {goblin: [FIGHTER]}
        assert [option.back_stab for option in preview_tactical_turn(session, THIEF).attacks] == ["engaged"]
        # From the goblin's front, no back-stab.
        face(session, goblin, kernel.Facing.EAST)
        assert [option.back_stab for option in preview_tactical_turn(session, THIEF).attacks] == [None]

    def test_the_hide_answer_is_the_command_s(self):
        session = armed_session(COMBATANTS)
        open_round(session)
        assert preview_tactical_turn(session, THIEF).can_hide
        assert not preview_tactical_turn(session, FIGHTER).can_hide


class TestTheDeclarationPreview:
    def test_a_member_in_melee_may_withdraw_or_retreat_and_names_their_weapons(self):
        session = armed_session(COMBATANTS)
        stand(session, monster_ids(session)[0], (3, 0))
        preview = preview_tactical_declaration(session)
        options = {option.character_id: option for option in preview.members}
        assert options[FIGHTER].moves == ("fighting_withdrawal", "retreat")
        assert options[FIGHTER].weapons == ("sword", "torch")
        assert options[CLERIC].moves == ()

    def test_a_two_handed_sword_is_a_slow_weapon(self):
        session = armed_session(COMBATANTS, arms={FIGHTER: ("two_handed_sword",)})
        options = {option.character_id: option for option in preview_tactical_declaration(session).members}
        assert options[FIGHTER].slow_weapons == ("two_handed_sword",)

    def test_no_declaration_while_a_round_is_open(self):
        session = armed_session(COMBATANTS)
        open_round(session)
        assert preview_tactical_declaration(session).rejection.code == "tactical.round.already_open"


class TestTheCommandPreview:
    def test_it_gives_the_command_s_rejections_and_changes_nothing(self):
        session = armed_session(COMBATANTS)
        before = frozen(session)
        assert [rejection.code for rejection in session.preview(EndTacticalTurn())] == ["tactical.round.not_open"]
        assert session.preview(DeclareTacticalRound()) == ()
        assert frozen(session) == before

    def test_it_judges_a_command_in_any_mode(self):
        session = armed_session(COMBATANTS)
        command = EnterDungeon(dungeon_id="crypt")
        assert [rejection.code for rejection in session.preview(command)] == ["session.command.wrong_mode"]

    def test_a_command_class_with_no_handler_raises_as_execute_does(self):
        class Unknown(EndTacticalTurn):
            pass

        session = armed_session(COMBATANTS)
        with pytest.raises(ValueError, match="no handler"):
            session.preview(Unknown())

    def test_the_copy_leaves_out_the_event_log(self, monkeypatch):
        import osrlib.persistence as persistence

        calls = []
        real = persistence.save_game

        def spy(session, **kwargs):
            calls.append(kwargs)
            return real(session, **kwargs)

        monkeypatch.setattr(persistence, "save_game", spy)
        armed_session(COMBATANTS).preview(EndTacticalTurn())
        assert calls == [{"include_event_log": False}]


# ---------------------------------------------------------------------- the players' copy of a monster's path


def invisible(session, monster_id: str) -> None:
    creature = session.combatant(monster_id)
    held = ActiveCondition(condition=Condition.INVISIBLE, effect_id="effect-9100")
    creature.conditions = (*creature.conditions, held)


class TestThePlayersCopyOfAMonstersPath:
    """The players' copy of a monster's walk is the whole walk, because the party sees a monster on the field wherever
    it goes, and only an invisible monster's walk is the referee's alone (#778)."""

    def test_on_a_supplied_field_a_walk_behind_a_pillar_is_shown_whole(self):
        pillar = kernel.Battlefield(width=12, height=4, blocked=((5, 0), (5, 1), (5, 2)), exits=("0,1:west",))
        session = armed_session(PHASES, field=pillar)
        goblin = monster_ids(session)[0]
        put(session, fighter=(3, 3), thief=(3, 2), cleric=(2, 3), magic_user=(2, 2))
        stand(session, goblin, (6, 3))
        open_round(session)
        walked = [(6, 3), (7, 2), (7, 1), (7, 0)]
        (moved,) = _moved(session, session.battle.grid, goblin, walked, None)
        assert not kernel.has_line_of_sight(session.battle.grid.battlefield, (3, 3), (7, 0))
        assert moved.player_path is None and moved.visibility is Visibility.PLAYER
        copy = player_copy(moved)
        assert copy.path == tuple(walked) and copy.cost == moved.cost == 7 and copy.facing == "north"

    def test_on_a_derived_field_a_walk_behind_a_wall_is_shown_whole(self):
        session = door_session()
        goblin = stage(session, fighter=(12, 0), monster=(17, 1))
        put(session, thief=(12, 1), cleric=(13, 0), magic_user=(13, 1))
        declare(session)
        walked = [(17, 1), (17, 2), (16, 3), (15, 3), (14, 3)]
        (moved,) = _moved(session, session.battle.grid, goblin, walked, None)
        assert moved.player_path is None and moved.visibility is Visibility.PLAYER
        assert (14, 3) in _seen_squares(session, session.battle.grid)

    def test_a_walk_the_party_sees_whole_keeps_its_path(self):
        session = armed_session(PHASES)
        goblin = monster_ids(session)[0]
        stand(session, goblin, (6, 1))
        open_round(session)
        (moved,) = _moved(session, session.battle.grid, goblin, [(6, 1), (5, 1), (4, 1)], None)
        assert moved.player_path is None

    def test_a_walk_out_of_the_light_is_shown_whole(self):
        long_hall = kernel.Battlefield(width=40, height=4, exits=("0,0:west",))
        session = armed_session(PHASES, field=long_hall)
        goblin = monster_ids(session)[0]
        stand(session, goblin, (5, 1))
        open_round(session)
        walked = [(x, 1) for x in range(5, 13)]
        (moved,) = _moved(session, session.battle.grid, goblin, walked, None)
        # The cleric's torch lights 30 feet, six squares, and the goblin walks on past it.
        assert kernel.distance_feet(where(session, CLERIC), walked[-1]) > 30
        assert moved.player_path is None and moved.visibility is Visibility.PLAYER
        assert goblin in {combatant.id for combatant in tactical_view(session).combatants}

    def test_an_invisible_monster_s_walk_is_the_referee_s_alone(self):
        session = armed_session(PHASES)
        goblin = monster_ids(session)[0]
        stand(session, goblin, (6, 1))
        invisible(session, goblin)
        open_round(session)
        (moved,) = _moved(session, session.battle.grid, goblin, [(6, 1), (5, 1), (4, 1)], None)
        assert moved.visibility is Visibility.REFEREE
        assert player_copy(moved) is None


# ---------------------------------------------------------------------- the view


def tactical_view(session):
    return session.view(Visibility.PLAYER).encounter.tactical


class TestTheView:
    def test_combatants_carry_their_side_and_whether_they_can_act_and_have_acted(self):
        session = armed_session(COMBATANTS)
        goblin = monster_ids(session)[0]
        stand(session, goblin, (5, 1))
        view = tactical_view(session)
        assert view.round == 0 and view.side_acting is None and view.order == ()
        open_round(session)
        first = tactical_view(session).acting[0]
        assert session.execute(EndTacticalTurn(character_id=first)).accepted
        view = tactical_view(session)
        sides = {combatant.id: (combatant.side, combatant.able, combatant.turn_over) for combatant in view.combatants}
        assert sides[first] == ("party", True, True)
        assert [sides[member_id] for member_id in MEMBERS if member_id != first] == [("party", True, False)] * 3
        assert sides[goblin] == ("monsters", True, False)
        assert view.round == 1 and view.side_acting == "party" and view.order == ()

    def test_individual_initiative_shows_the_order_without_unseen_monsters(self):
        session = armed_session(INDIVIDUAL, count=2)
        seen_goblin, hidden_goblin = monster_ids(session)
        stand(session, seen_goblin, (5, 1))
        creature = session.combatant(hidden_goblin)
        creature.conditions = (
            *creature.conditions,
            ActiveCondition(condition=Condition.INVISIBLE, effect_id="effect-9100"),
        )
        open_round(session)
        view = tactical_view(session)
        order = session.battle.grid.round.order
        assert hidden_goblin in order
        assert view.order == tuple(combatant_id for combatant_id in order if combatant_id != hidden_goblin)
        assert view.side_acting is None

    def test_doors_show_their_squares_sides_and_state(self):
        session = door_session()
        stage(session)
        exit_door, door = tactical_view(session).doors
        # The door exit on the west of cell 1, and the closed door between cells 4 and 5 of the north corridor.
        assert exit_door.squares == ((2, 0), (2, 1)) and exit_door.sides == ("west", "west")
        assert door.open is False
        assert set(zip(door.squares, door.sides, strict=True)) <= {
            ((9, 0), "east"),
            ((9, 1), "east"),
            ((10, 0), "west"),
            ((10, 1), "west"),
        }
        assert ((9, 0), "east") in set(zip(door.squares, door.sides, strict=True))

    def test_a_secret_door_the_party_has_not_found_is_not_shown(self):
        session = door_session(door=DoorSpec(kind="secret"))
        stage(session)
        # Only the door exit is shown.
        assert [door.squares for door in tactical_view(session).doors] == [((2, 0), (2, 1))]

    def test_a_burning_pool_on_a_seen_cell_is_shown_and_one_on_an_unseen_cell_is_not(self):
        session = door_session()
        stage(session)
        # The party doesn't remember the cell at the east end of the south corridor.
        memory = session.dungeon_state
        memory.seen["crypt:1"] = [cell for cell in memory.seen["crypt:1"] if tuple(cell) != (8, 1)]
        for cell in ((4, 0), (8, 1)):
            session.ledger.attach(
                burning_oil_pool_definition(),
                cell_ref("crypt", 1, cell),
                clock=session.clock,
                allocator=session.allocator,
                registry=session.registry(),
            )
        (pool,) = tactical_view(session).effects
        assert pool.kind == "burning_oil_pool"
        assert pool.squares == ((8, 0), (9, 0), (8, 1), (9, 1))

    def test_a_supplied_field_has_no_doors_or_effects(self):
        session = armed_session(COMBATANTS)
        view = tactical_view(session)
        assert view.doors == () and view.effects == ()


# ---------------------------------------------------------------------- magic


def selected_ids(events) -> set[str] | None:
    """The creatures an executed action selected: its targets as the session chose them, before any dice decide.

    A `TargetsSelectedEvent` lists them where the kernel chose, and the referee's copy after a cast with an unseen
    target lists them all. A `SpellCastEvent` lists them otherwise. A device's area selects every creature on it, and
    each one rolls a saving throw, so those rolls list them. `None` when the events name no selection.
    """
    for event in events:
        if isinstance(event, TargetsSelectedEvent):
            return set(event.target_ids)
    for event in events:
        if isinstance(event, SpellCastEvent):
            return set(event.target_ids)
    saves = {event.target_id for event in events if isinstance(event, SavingThrowRolledEvent)}
    return saves or None


def targeting_of(session, member, option):
    """The targeting mode of an option's spell usage, or `None` for an action with no spell."""
    from osrlib.core.items import _scroll_spells

    spell_id = option.spell_id
    if spell_id is None and option.item_id is not None:
        instance = member.inventory.magic_item(option.item_id)
        if instance is None or magic_item_template(instance).category is not MagicItemCategory.SCROLL:
            return None
        inscribed = _scroll_spells(instance)
        spell_id = inscribed[0] if inscribed else None
    if spell_id is None or option.spell_mode is None:
        return None
    mode = session.effective_spells.get(spell_id).mode(option.spell_mode, reversed=option.reversed)
    return mode.targeting.mode if mode.targeting is not None else None


def meets_rule(session, member_id: str, rule, square) -> bool:
    """Whether `square` meets an aim rule as its documentation states it."""
    grid = session.battle.grid
    here = grid.positions[member_id].square
    if rule.kind == "direction":
        return square != here
    seen = _seen_squares(session, grid)
    if not grid.battlefield.in_bounds(square) or square in grid.battlefield.blocked:
        return False
    if seen is not None and square not in seen:
        return False
    if square != here and not kernel.has_line_of_sight(grid.battlefield, here, square):
        return False
    return rule.range_feet is None or square == here or kernel.distance_feet(here, square) <= rule.range_feet


def check_area(session, member_id: str, option, action, *, compare: bool = True) -> None:
    """The area preview gives the action's own rejections, and an accepted action's seen selection.

    The seen selection is the selected members and seen monsters, and a body from the view that the action names. A
    body that an area covers is left out, as the preview leaves it out (see `TacticalAreaPreview.affected`).
    """
    member = session.member(member_id)
    area = preview_tactical_area(session, action)
    copy = load_game(save_game(session))
    bodies = {body.id for body in session.view(Visibility.PLAYER).encounter.tactical.bodies}
    seen = (
        _seen_monsters(session, session.battle.grid)
        | {other.id for other in session.party.members}
        | (set(action.targets) & bodies)
    )
    result = copy.execute(TakeTacticalAction(action=action))
    assert tuple(result.rejections) == area.rejections, (action, area)
    if result.rejections or not compare:
        return
    # The monsters' turns that follow the member's can roll saving throws of their own, so only the events up to the
    # end of the member's turn tell what the action selected.
    events = list(result.events)
    ended = next(
        (
            index
            for index, event in enumerate(events)
            if event.code == "tactical.turn.ended" and getattr(event, "combatant_id", None) == member_id
        ),
        len(events),
    )
    selected = selected_ids(events[:ended])
    if selected is None:
        return
    shown = selected & seen
    mode = targeting_of(session, member, option)
    if mode in (TargetingMode.UP_TO_N, TargetingMode.HD_BUDGET):
        # A count or a budget is spent on the candidates in order, and the dice decide how far it goes.
        assert shown <= set(area.affected), (action, area, selected)
    else:
        assert shown == set(area.affected), (action, area, selected)


def check_magic(session, member_id: str, data) -> None:
    """Every magic option a member is offered is accepted, and the area preview agrees with each aim."""
    preview = preview_tactical_turn(session, member_id)
    grid = session.battle.grid
    for option in preview.magic:
        fields = {
            "character_id": member_id,
            "action": option.action,
            "spell_id": option.spell_id,
            "spell_mode": option.spell_mode,
            "reversed": option.reversed,
            "item_id": option.item_id,
        }
        base = TacticalAction(**fields)
        if option.accepted_untargeted:
            assert accepted(session, TakeTacticalAction(action=base)), option
            check_area(session, member_id, option, base)
        for target in option.targets[:3]:
            action = base.model_copy(update={"targets": (target,)})
            assert accepted(session, TakeTacticalAction(action=action)), (option, target)
            check_area(session, member_id, option, action)
        instance = session.member(member_id).inventory.magic_item(option.item_id) if option.item_id else None
        if not option.accepted_untargeted and option.aim is None and (instance is None or instance.identified):
            # The preview tried every creature the action could name, so one it left out is refused: a dead member,
            # a member off the field, and a monster the party doesn't see among them.
            names = [member.id for member in session.party.members] + [
                monster_id for group in session.encounter.groups for monster_id in group.monster_ids
            ]
            left_out = [name for name in names if name not in option.targets]
            for target in data.draw(st.lists(st.sampled_from(left_out), max_size=2, unique=True)) if left_out else ():
                action = base.model_copy(update={"targets": (target,)})
                assert not accepted(session, TakeTacticalAction(action=action)), (option, target)
        if option.aim is not None and option.rejection is None:
            here = grid.positions[member_id].square
            squares = [
                square for square in _squares(grid.battlefield) if meets_rule(session, member_id, option.aim, square)
            ]
            for square in data.draw(st.lists(st.sampled_from(squares), max_size=2, unique=True)) if squares else ():
                toward = None
                if option.aim.kind == "line":
                    toward = data.draw(st.sampled_from([other for other in squares if other != square] or [here]))
                    if toward == square:
                        continue
                action = base.model_copy(update={"aim": square, "toward": toward})
                area = preview_tactical_area(session, action)
                # An aim that meets the rule is never refused for its aim or its range.
                assert not [
                    rejection
                    for rejection in area.rejections
                    if rejection.code.startswith("tactical.aim.") or rejection.code == "magic.cast.out_of_range"
                ], (option, square, area)
                check_area(session, member_id, option, action)
            # A point out of sight or off the seen field is refused as the rule says.
            off = [
                square
                for square in _squares(grid.battlefield)
                if not meets_rule(session, member_id, option.aim, square)
            ]
            if off and option.aim.kind != "direction":
                square = data.draw(st.sampled_from(off))
                toward = here if option.aim.kind == "line" and here != square else None
                action = base.model_copy(update={"aim": square, "toward": toward})
                area = preview_tactical_area(session, action)
                assert area.rejections, (option, square)
                check_area(session, member_id, option, action, compare=False)
        if not option.accepted_untargeted and not option.targets and option.aim is None:
            assert option.rejection is not None
            assert not accepted(session, TakeTacticalAction(action=base))


def magic_battle(data):
    """A tactical battle with full spell memories, magic items, and the combatants on drawn squares."""
    ruleset = data.draw(st.sampled_from(ALL_RULESETS))
    template = data.draw(st.sampled_from(["goblin", "skeleton", "basilisk", "troll"]))
    count = data.draw(st.integers(1, 3))
    field = data.draw(st.sampled_from([MAGIC_ROOM, WALLED]))
    session = magic_session(ruleset, template=template, count=count, field=field, seed=data.draw(st.integers(0, 99)))
    open_squares = [square for square in _squares(field) if square not in field.blocked]
    combatants = [*MEMBERS, *monster_ids(session)]
    squares = data.draw(
        st.lists(st.sampled_from(open_squares), min_size=len(combatants), max_size=len(combatants), unique=True)
    )
    put(session, **dict(zip(combatants, squares, strict=True)))
    if data.draw(st.booleans()):
        give(session, MAGIC_USER, "wand_of_fire_balls", charges_remaining=5, instance_id="magic-item-9101")
    if data.draw(st.booleans()):
        give(session, THIEF, "wand_of_cold", charges_remaining=5, instance_id="magic-item-9102")
    if data.draw(st.booleans()):
        spells = data.draw(st.sampled_from([("fire_ball",), ("sleep",), ("lightning_bolt", "web")]))
        give(
            session,
            MAGIC_USER,
            "spell_scroll_1",
            instance_id="magic-item-9103",
            state={"spell_list": "magic_user", "spells": spells},
        )
    if data.draw(st.booleans()):
        give(session, THIEF, "potion_of_healing", instance_id="magic-item-9104")
    # The fighter and the magic-user carry flasks of oil, to throw at a monster or at a body.
    for member_id in (FIGHTER, MAGIC_USER):
        if data.draw(st.booleans()):
            assert session.execute(GrantItem(character_id=member_id, item_id="oil_flask", quantity=2)).accepted
    if data.draw(st.booleans()):
        enchant(session, FIGHTER, EffectDefinition(kind="sleep", condition=Condition.ASLEEP))
    if data.draw(st.booleans()):
        # The magic-user is paralysed, so can't declare the spells in memory or the scroll.
        mage = session.member(MAGIC_USER)
        mage.conditions = (*mage.conditions, ActiveCondition(condition=Condition.PARALYSED, effect_id="effect-9101"))
    match data.draw(st.sampled_from(["", "dead", "off"])):
        case "dead":
            thief = session.member(THIEF)
            thief.conditions = (*thief.conditions, ActiveCondition(condition=Condition.DEAD, effect_id="effect-9102"))
        case "off":
            grid = session.battle.grid
            grid.positions = {key: value for key, value in grid.positions.items() if key != THIEF}
    if data.draw(st.booleans()):
        monster = session.combatant(monster_ids(session)[0])
        monster.conditions = (
            *monster.conditions,
            ActiveCondition(condition=Condition.INVISIBLE, effect_id="effect-9100"),
        )
    if data.draw(st.booleans()):
        assert session.execute(GrantItem(character_id=data.draw(st.sampled_from(MEMBERS)), item_id="mirror")).accepted
    # Some of the monsters fall, and their bodies lie where they stood, seen or not. One stays up, so the battle runs.
    for index, monster_id in enumerate(monster_ids(session)[1:]):
        if data.draw(st.booleans()):
            body = session.combatant(monster_id)
            body.current_hp = 0
            body.conditions = (
                *body.conditions,
                ActiveCondition(condition=Condition.DEAD, effect_id=f"effect-92{index:02}"),
            )
            if data.draw(st.booleans()):
                # The body lies next to a member, where a blow can reach it.
                taken = {where.square for where in session.battle.grid.positions.values()}
                beside = data.draw(st.sampled_from([m for m in MEMBERS if m in session.battle.grid.positions]))
                bx, by = session.battle.grid.positions[beside].square
                free = [
                    (bx + dx, by + dy)
                    for dx in (-1, 0, 1)
                    for dy in (-1, 0, 1)
                    if (bx + dx, by + dy) in open_squares and (bx + dx, by + dy) not in taken
                ]
                if free:
                    put(session, **{monster_id.replace("-", "_"): data.draw(st.sampled_from(free))})
    return session


def check_unoffered_declarations(session, data) -> None:
    """A sample of the spells, scrolls, and weapons the declaration preview doesn't offer a member is refused.

    A member the preview leaves out, such as one who is asleep, paralysed, dead, or off the field, is offered nothing,
    so each of their declarations is in the sample's pool.
    """

    offered = {option.character_id: option for option in preview_tactical_declaration(session).members}
    for member in session.party.members:
        option = offered.get(member.id)
        pool = []
        for copy in getattr(member, "memorized_spells", ()):
            for reversed_form in (False, True):
                if option is None or (copy.spell_id, reversed_form) not in {
                    (spell.spell_id, spell.reversed) for spell in option.spells
                }:
                    pool.append({"spell_id": copy.spell_id, "reversed": reversed_form})
        for item in member.inventory.items:
            if isinstance(item, MagicItemInstance) and (option is None or item.instance_id not in option.scrolls):
                pool.append({"item_id": item.instance_id})
        for defense in ("avert_eyes", "mirror"):
            if option is None or defense not in option.gaze_defenses:
                pool.append({"gaze_defense": defense})
        for instance in member.inventory.wielded:
            weapon_id = instance.instance_id if isinstance(instance, MagicItemInstance) else instance.template.id
            if option is None or weapon_id not in option.weapons:
                pool.append({"weapon_id": weapon_id})
        if option is None or "torch" not in option.weapons:
            pool.append({"weapon_id": "torch"})
        unique = [dict(fields) for fields in {tuple(sorted(fields.items())) for fields in pool}]
        unique.sort(key=lambda fields: sorted(fields.items()))
        for fields in (
            data.draw(st.lists(st.sampled_from(unique), max_size=2, unique_by=lambda f: tuple(sorted(f.items()))))
            if unique
            else ()
        ):
            declaration = TacticalDeclaration(character_id=member.id, **fields)
            assert not accepted(session, DeclareTacticalRound(declarations=(declaration,))), declaration


def declare_magic(session, data) -> None:
    """Declare a round from the declaration preview's spells and scrolls, and check it's accepted."""
    declarations = []
    for option in preview_tactical_declaration(session).members:
        choices = [
            *({"spell_id": spell.spell_id, "reversed": spell.reversed} for spell in option.spells),
            *({"item_id": item_id} for item_id in option.scrolls),
            *({"gaze_defense": defense} for defense in option.gaze_defenses),
        ]
        choice = data.draw(st.sampled_from([None, *choices]))
        if choice is not None:
            declarations.append(TacticalDeclaration(character_id=option.character_id, **choice))
    result = session.execute(DeclareTacticalRound(declarations=tuple(declarations)))
    assert result.accepted, result.rejections


@pytest.mark.slow
@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
@given(data=st.data())
def test_the_magic_previews_change_nothing_and_agree_with_execute(data):
    session = magic_battle(data)
    for _ in range(data.draw(st.integers(1, 4))):
        if session.mode is not SessionMode.TACTICAL:
            break
        before = frozen(session)
        if session.battle.grid.round is None:
            preview_tactical_declaration(session)
            assert frozen(session) == before
            check_unoffered_declarations(session, data)
            check_gaze_defenses(session)
            declare_magic(session, data)
            continue
        acting = session.view(Visibility.PLAYER).encounter.tactical.acting
        for member_id in acting:
            check_magic(session, member_id, data)
            check_body_attacks(session, member_id, data)
        assert frozen(session) == before
        if acting and data.draw(st.booleans()):
            member_id = data.draw(st.sampled_from(acting))
            taken = [
                option
                for option in preview_tactical_turn(session, member_id).magic
                if option.accepted_untargeted or option.targets
            ]
            if taken:
                option = data.draw(st.sampled_from(taken))
                action = TacticalAction(
                    character_id=member_id,
                    action=option.action,
                    spell_id=option.spell_id,
                    spell_mode=option.spell_mode,
                    reversed=option.reversed,
                    item_id=option.item_id,
                    targets=() if option.accepted_untargeted else (option.targets[0],),
                )
                assert session.execute(TakeTacticalAction(action=action)).accepted
                continue
        session.execute(EndTacticalTurn())


class TestTheMagicPreviews:
    def test_the_declaration_preview_lists_memorized_spells_their_reverses_and_scrolls(self):
        session = magic_session()
        give(session, MAGIC_USER, "spell_scroll_1", state={"spell_list": "magic_user", "spells": ("sleep",)})
        options = {option.character_id: option for option in preview_tactical_declaration(session).members}
        cleric = {(spell.spell_id, spell.reversed) for spell in options[CLERIC].spells}
        # A cleric chooses the form when casting, so a reversible spell is offered both ways.
        assert {("cure_light_wounds", False), ("cure_light_wounds", True), ("silence_15_radius", False)} <= cleric
        assert ("fire_ball", False) in {(spell.spell_id, spell.reversed) for spell in options[MAGIC_USER].spells}
        assert options[MAGIC_USER].scrolls == ("magic-item-9001",)
        assert options[FIGHTER].spells == () and options[FIGHTER].scrolls == ()

    def test_a_declared_caster_is_offered_only_the_cast(self):
        session = magic_session()
        stand(session, monster_ids(session)[0], (3, 3))
        open_round(session, TacticalDeclaration(character_id=MAGIC_USER, spell_id="fire_ball"))
        until_acting(session, MAGIC_USER)
        preview = preview_tactical_turn(session, MAGIC_USER)
        assert session.view(Visibility.PLAYER).encounter.tactical.declarations[MAGIC_USER].spell_id == "fire_ball"
        assert not preview.disrupted
        assert preview.attacks == () and not preview.can_hide
        (fire_ball,) = [option for option in preview.magic if option.action == "cast"]
        assert fire_ball.aim == TacticalAimRule(kind="point", range_feet=240) and fire_ball.rejection is None
        assert preview.move_rejection.code == "tactical.move.casting"

    @pytest.mark.parametrize(
        ("caster", "spell_id", "spell_mode", "reversed_"),
        [(CLERIC, "cure_light_wounds", "harm", True), (MAGIC_USER, "magic_missile", "missiles", False)],
        ids=["touch", "missile"],
    )
    def test_a_spell_at_a_body_previews_what_execute_selects(self, caster, spell_id, spell_mode, reversed_):
        """The property's falsifying example of #841: a goblin's body beside the caster, named by a damaging spell."""
        session = magic_session(PHASES, template="goblin", count=3, field=MAGIC_ROOM, seed=0)
        put(session, fighter=(0, 0), thief=(1, 0), cleric=(2, 0), magic_user=(3, 0))
        first, body, last = monster_ids(session)
        for monster_id, square in ((first, (4, 0)), (body, (1, 1)), (last, (6, 0))):
            stand(session, monster_id, square)
        fallen = session.combatant(body)
        fallen.current_hp = 0
        afflict(fallen, Condition.DEAD)
        session.member(caster).memorized_spells = [MemorizedSpell(spell_id=spell_id)]
        open_round(session, TacticalDeclaration(character_id=caster, spell_id=spell_id, reversed=reversed_))
        until_acting(session, caster)
        (option,) = [
            option
            for option in preview_tactical_turn(session, caster).magic
            if option.action == "cast" and option.spell_mode == spell_mode
        ]
        action = TacticalAction(
            character_id=caster,
            action="cast",
            spell_id=spell_id,
            spell_mode=spell_mode,
            reversed=reversed_,
            targets=(body,),
        )

        assert body in option.targets
        assert preview_tactical_area(session, action).affected == (body,)
        check_area(session, caster, option, action)
        assert selected_ids(session.execute(TakeTacticalAction(action=action)).events) == {body}

    def test_a_disrupted_caster_is_told_so(self):
        session = magic_session()
        open_round(session, TacticalDeclaration(character_id=MAGIC_USER, spell_id="sleep"))
        until_acting(session, MAGIC_USER)
        grid = session.battle.grid
        grid.round = grid.round.model_copy(update={"disrupted": [MAGIC_USER]})
        preview = preview_tactical_turn(session, MAGIC_USER)
        assert preview.disrupted
        assert {option.rejection.code for option in preview.magic if option.action == "cast"} == {
            "tactical.cast.disrupted"
        }

    def test_aim_rules_follow_the_shape(self):
        session = magic_session()
        give(session, MAGIC_USER, "wand_of_cold", charges_remaining=5, instance_id="magic-item-9002")
        unknown = give(session, MAGIC_USER, "wand_of_fire_balls", charges_remaining=5, instance_id="magic-item-9003")
        unknown.identified = False
        open_round(session, TacticalDeclaration(character_id=MAGIC_USER, spell_id="lightning_bolt"))
        until_acting(session, MAGIC_USER)
        rules = {
            (option.action, option.item_id): option.aim for option in preview_tactical_turn(session, MAGIC_USER).magic
        }
        assert rules[("cast", None)] == TacticalAimRule(kind="line", range_feet=180)
        assert rules[("use_item", "magic-item-9002")] == TacticalAimRule(kind="direction")
        # The players don't know what an unidentified wand does, so its area isn't described.
        assert rules[("use_item", "magic-item-9003")] is None

    def test_an_area_over_only_unseen_creatures_looks_empty(self):
        session = magic_session(count=1)
        goblin = monster_ids(session)[0]
        stand(session, goblin, (8, 2))
        creature = session.combatant(goblin)
        creature.conditions = (
            *creature.conditions,
            ActiveCondition(condition=Condition.INVISIBLE, effect_id="effect-9100"),
        )
        open_round(session, TacticalDeclaration(character_id=MAGIC_USER, spell_id="fire_ball"))
        until_acting(session, MAGIC_USER)
        action = TacticalAction(
            character_id=MAGIC_USER, action="cast", spell_id="fire_ball", spell_mode="damage", aim=(8, 2)
        )
        area = preview_tactical_area(session, action)
        assert area.rejections == () and area.squares and area.affected == ()
        # The cast does catch the goblin.
        copy = load_game(save_game(session))
        assert goblin in selected_ids(copy.execute(TakeTacticalAction(action=action)).events)

    @pytest.mark.parametrize("friendly_fire", [True, False])
    def test_friendly_fire_decides_whether_a_member_is_caught(self, friendly_fire):
        from osrlib.core.ruleset import Ruleset

        session = magic_session(Ruleset(combat_mode="tactical", aoe_friendly_fire=friendly_fire), count=1)
        goblin = monster_ids(session)[0]
        stand(session, goblin, (5, 0))
        stand(session, FIGHTER, (4, 0))
        open_round(session, TacticalDeclaration(character_id=MAGIC_USER, spell_id="fire_ball"))
        until_acting(session, MAGIC_USER)
        action = TacticalAction(
            character_id=MAGIC_USER, action="cast", spell_id="fire_ball", spell_mode="damage", aim=(5, 0)
        )
        affected = set(preview_tactical_area(session, action).affected)
        assert goblin in affected
        assert (FIGHTER in affected) is friendly_fire

    def test_on_a_derived_field_the_area_shows_only_seen_squares(self):
        session = door_session()
        stage(session)
        session.member(MAGIC_USER).memorized_spells = [MemorizedSpell(spell_id="fire_ball")]
        memory = session.dungeon_state
        # The party forgets the two cells west of where it stands.
        memory.seen["crypt:1"] = [cell for cell in memory.seen["crypt:1"] if tuple(cell) not in ((1, 0), (2, 0))]
        memory.explored["crypt:1"] = [
            cell for cell in memory.explored["crypt:1"] if tuple(cell) not in ((1, 0), (2, 0))
        ]
        open_round(session, TacticalDeclaration(character_id=MAGIC_USER, spell_id="fire_ball"))
        until_acting(session, MAGIC_USER)
        action = TacticalAction(
            character_id=MAGIC_USER, action="cast", spell_id="fire_ball", spell_mode="damage", aim=(7, 0)
        )
        area = preview_tactical_area(session, action)
        assert area.squares
        assert set(area.squares) <= _seen_squares(session, session.battle.grid)


# ---------------------------------------------------------------------- webs and burning oil on a planned path

LOOP_CELLS = [(x, 0) for x in range(1, 9)] + [(x, 1) for x in range(1, 9)]
"""The cells of the loop's two corridors."""


def lay(session, kind: str, cell) -> None:
    """Lay a *web* or a pool of burning oil in a cell of the loop."""
    from osrlib.core.clock import TimeUnit

    definition = (
        burning_oil_pool_definition()
        if kind == "burning_oil_pool"
        else EffectDefinition(kind="web", duration_unit=TimeUnit.TURN, duration_amount=2)
    )
    session.ledger.attach(
        definition,
        cell_ref("crypt", 1, cell),
        clock=session.clock,
        allocator=session.allocator,
        registry=session.registry(),
    )


def hall_session():
    """A tactical battle in a hall of 3 by 2 open cells, the fighter at its northwest corner and a goblin far east."""
    from crawl_fixtures import build_party
    from osrlib.core.tables import ReactionResult
    from osrlib.crawl import encounter as encounter_module
    from osrlib.crawl.adventure import Adventure, TownSpec
    from osrlib.crawl.commands import EngageBattle
    from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec
    from osrlib.crawl.session import GameSession

    edges = {f"{x},{y}:west": Edge(kind=EdgeKind.OPEN) for x in (1, 2) for y in (0, 1)}
    edges.update({f"{x},1:north": Edge(kind=EdgeKind.OPEN) for x in range(3)})
    level = LevelSpec(number=1, width=3, height=2, entrance=(0, 0), edges=edges, light="daylight")
    adventure = Adventure(
        name="Hall",
        town=TownSpec(name="Town", travel_turns={"crypt": 1}),
        dungeons=(DungeonSpec(id="crypt", name="Crypt", levels=(level,)),),
    )
    session = GameSession.new(build_party(), adventure, seed=3, ruleset=PHASES)
    session.execute(EnterDungeon(dungeon_id="crypt"))
    instances = session.spawn("goblin", 1)
    encounter_module.start_encounter(
        session,
        groups=[("goblin", instances)],
        kind="spawned",
        distance_feet=20,
        monsters_roll_surprise=False,
        party_aware=True,
        pinned_stance=ReactionResult.HOSTILE,
    )
    assert session.execute(EngageBattle()).accepted
    session.battle.monsters_hold_rounds = 1
    put(session, fighter=(0, 0), thief=(0, 2), cleric=(0, 3), magic_user=(1, 3))
    put(session, **{instances[0].id.replace("-", "_"): (5, 3)})
    return session


def path_cost(path) -> int:
    return sum(kernel.distance_points(path[i - 1], path[i]) for i in range(1, len(path)))


def check_hazard_move(session, member_id: str, preview, move) -> None:
    """A planned move walks the path the option gives, at its cost, and meets what its `hazards` say."""
    from osrlib.core.events import DamageAbsorbedEvent, DamageDealtEvent
    from osrlib.crawl.events import CombatantMovedEvent

    path = preview.path(move.square)
    assert path is not None and path[0] == where(session, member_id) and path[-1] == move.square
    assert path_cost(path) == move.cost
    grid = session.battle.grid
    webbed = {
        grid.field.cell_of(square)
        for effect in tactical_view(session).effects
        if effect.kind == "web"
        for square in effect.squares
    }
    start = grid.field.cell_of(path[0])
    # Nothing past a seen web is offered through it.
    assert not any(grid.field.cell_of(square) in webbed - {start} for square in path[1:-1]), (move, path)
    if grid.field.cell_of(move.square) in webbed - {start}:
        assert move.ends_move
    copy = load_game(save_game(session))
    caught_before = bool(copy.ledger.active_on(member_id, "web"))
    result = copy.execute(MoveCombatant(character_id=member_id, path=path))
    assert result.accepted, (move, result.rejections)
    (moved,) = [event for event in result.events if isinstance(event, CombatantMovedEvent)][:1]
    assert moved.path == path and moved.cost == move.cost, (move, moved)
    burned = any(
        isinstance(event, (DamageDealtEvent, DamageAbsorbedEvent))
        and event.target_id == member_id
        and getattr(event, "attacker_id", None) is None
        for event in result.events
    )
    assert burned is ("burning_oil_pool" in move.hazards), (move, result.events)
    if "web" not in move.hazards and not caught_before:
        assert not copy.ledger.active_on(member_id, "web")


@pytest.mark.slow
@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(data=st.data())
def test_planned_moves_agree_with_execute_around_webs_and_burning_oil(data):
    session = door_session(door=OPEN, seed=data.draw(st.integers(0, 50)))
    goblin = stage(session, fighter=data.draw(st.sampled_from([(8, 0), (4, 1), (12, 2), (3, 3)])), monster=(17, 3))
    occupied = {grid_cell for grid_cell in (sq for sq in _present(session, session.battle.grid).values())}
    taken = {(x // 2, y // 2) for x, y in occupied}
    free = [cell for cell in LOOP_CELLS if cell not in taken]
    for cell in data.draw(st.lists(st.sampled_from(free), min_size=1, max_size=4, unique=True)):
        lay(session, data.draw(st.sampled_from(["web", "burning_oil_pool"])), cell)
    assert goblin
    declare(session)
    for member_id in session.view(Visibility.PLAYER).encounter.tactical.acting:
        preview = preview_tactical_turn(session, member_id)
        if not preview.moves:
            continue
        hazardous = [move for move in preview.moves if move.hazards]
        sample = data.draw(st.lists(st.sampled_from(preview.moves), max_size=4, unique=True))
        for move in [*sample, *hazardous[:3]]:
            check_hazard_move(session, member_id, preview, move)


class TestHazardsOnAPlannedPath:
    def test_the_plan_walks_around_a_pool_it_can_avoid(self):
        session = hall_session()
        # The pool fills the cell between the fighter and the square east of it. The way around through the hall's
        # south half costs more, and the fighter has the movement for it.
        lay(session, "burning_oil_pool", (1, 0))
        declare(session)
        preview = preview_tactical_turn(session, FIGHTER)
        by_square = {move.square: move for move in preview.moves}
        assert by_square[(4, 0)].hazards == () and by_square[(4, 0)].cost > 8
        assert not {(2, 0), (3, 0), (2, 1), (3, 1)} & set(preview.path((4, 0)))
        # A square in the pool can't be reached without entering it.
        assert by_square[(2, 0)].hazards == ("burning_oil_pool",)

    def test_a_web_square_ends_the_move_and_nothing_past_it_is_offered(self):
        session = door_session(door=OPEN)
        stage(session, fighter=(8, 0), monster=(17, 3))
        lay(session, "web", (5, 0))
        declare(session)
        preview = preview_tactical_turn(session, FIGHTER)
        by_square = {move.square: move for move in preview.moves}
        # The web fills squares (10, 0) to (11, 1). Its west squares end a move, and its east ones lie past them.
        for square in ((10, 0), (10, 1)):
            assert by_square[square].ends_move and by_square[square].hazards == ("web",)
        assert not {(11, 0), (11, 1), (12, 0)} & set(by_square)

    def test_via_and_passes_give_every_planned_path(self):
        session = armed_session(COMBATANTS)
        open_round(session)
        preview = preview_tactical_turn(session, FIGHTER)
        squares = {move.square for move in preview.moves}
        for move in preview.moves:
            assert move.via in squares or move.via in dict(preview.pass_through) or move.via == where(session, FIGHTER)
            path = preview.path(move.square)
            assert path_cost(path) == move.cost
        # The fighter's fellow members stand on squares a path crosses but no move ends on.
        assert {square for square, _ in preview.pass_through} <= {where(session, member) for member in MEMBERS}
        assert preview.path((40, 40)) is None


# ---------------------------------------------------------------------- what the previews keep to themselves


class TestUnidentifiedItems:
    def test_two_different_unidentified_scrolls_preview_alike(self):
        previews = []
        for spells in (("sleep",), ("fire_ball",)):
            session = magic_session()
            scroll = give(session, MAGIC_USER, "spell_scroll_1", state={"spell_list": "magic_user", "spells": spells})
            scroll.identified = False
            open_round(session, TacticalDeclaration(character_id=MAGIC_USER, item_id=scroll.instance_id))
            until_acting(session, MAGIC_USER)
            preview = preview_tactical_turn(session, MAGIC_USER)
            previews.append([option for option in preview.magic if option.item_id == scroll.instance_id])
            action = TacticalAction(character_id=MAGIC_USER, action="use_item", item_id=scroll.instance_id, aim=(9, 1))
            previews[-1].append(preview_tactical_area(session, action))
        assert previews[0] == previews[1]
        (option, area) = previews[0]
        assert option.spell_mode is None and option.aim is None and option.targets == ()
        assert area.squares == () and area.affected == ()


class TestAmmunition:
    def test_a_bow_with_only_enchanted_arrows_is_offered_the_shot_with_them(self):
        from osrlib.core.items import MagicItemInstance

        session = armed_session(arms={THIEF: ("short_bow",)})
        session.member(THIEF).inventory.items.append(
            MagicItemInstance(instance_id="magic-item-9400", template_id="arrows_plus_1", identified=True)
        )
        open_round(session)
        until_acting(session, THIEF)
        goblin = monster_ids(session)[0]
        stand(session, goblin, (6, 1))
        (shot,) = [option for option in preview_tactical_turn(session, THIEF).attacks if option.kind == "missile"]
        assert shot.weapon_id == "short_bow" and shot.ammunition_id == "magic-item-9400"
        command = act(THIEF, "attack", targets=(goblin,), weapon_id="short_bow", ammunition_id="magic-item-9400")
        assert accepted(session, command)

    def test_each_stack_a_bow_can_fire_is_its_own_option(self):
        from osrlib.core.items import MagicItemInstance

        session = armed_session(arms={THIEF: ("short_bow",)})
        assert session.execute(GrantItem(character_id=THIEF, item_id="arrows", quantity=5)).accepted
        session.member(THIEF).inventory.items.append(
            MagicItemInstance(instance_id="magic-item-9400", template_id="arrows_plus_1", identified=True)
        )
        open_round(session)
        until_acting(session, THIEF)
        stand(session, monster_ids(session)[0], (6, 1))
        stacks = [
            option.ammunition_id for option in preview_tactical_turn(session, THIEF).attacks if option.kind == "missile"
        ]
        assert sorted(stacks) == ["arrows", "magic-item-9400"]


class TestBadArguments:
    def test_the_previews_refuse_an_argument_they_can_t_use(self):
        session = armed_session(COMBATANTS)
        open_round(session)
        with pytest.raises(ValueError):
            preview_tactical_turn(session, ("character-0001",))  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            preview_tactical_area(session, EndTacticalTurn())  # type: ignore[arg-type]
        assert preview_tactical_turn(session, FIGHTER).path((1,)) is None  # type: ignore[arg-type]


@settings(max_examples=20, deadline=None, suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
@given(data=st.data())
def test_the_memo_changes_no_answer(data):
    import contextlib

    import osrlib.crawl._tactical_preview as previews

    session = magic_battle(data)
    declare_magic(session, data)

    def answers():
        acting = session.view(Visibility.PLAYER).encounter.tactical.acting
        found = [preview_tactical_turn(session, member_id) for member_id in MEMBERS]
        for member_id in acting:
            for option in preview_tactical_turn(session, member_id).magic:
                if option.aim is not None:
                    action = TacticalAction(
                        character_id=member_id,
                        action=option.action,
                        spell_id=option.spell_id,
                        spell_mode=option.spell_mode,
                        reversed=option.reversed,
                        item_id=option.item_id,
                        aim=(6, 1),
                        toward=(7, 1),
                    )
                    found.append(preview_tactical_area(session, action))
        return found

    remembered = answers()
    real = previews._memoized
    previews._memoized = contextlib.nullcontext
    try:
        assert answers() == remembered
    finally:
        previews._memoized = real


class TestTheMonsterPreviews:
    """The previews offer the guards against a gaze and the blows at a fallen creature's body."""

    def test_avert_eyes_is_offered_with_no_gazer_on_the_field_and_a_mirror_only_to_its_carrier(self):
        # The goblins have no gaze, and the guards are offered all the same, so the list tells nothing of gazers.
        session = magic_session()
        assert session.execute(GrantItem(character_id=THIEF, item_id="mirror")).accepted
        options = {
            option.character_id: option.gaze_defenses for option in preview_tactical_declaration(session).members
        }
        assert options[THIEF] == ("avert_eyes", "mirror")
        assert options[FIGHTER] == ("avert_eyes",)

    def test_a_member_who_cannot_act_is_offered_no_guard(self):
        session = magic_session()
        enchant(session, FIGHTER, EffectDefinition(kind="sleep", condition=Condition.ASLEEP))
        members = {option.character_id for option in preview_tactical_declaration(session).members}
        assert FIGHTER not in members
        declaration = TacticalDeclaration(character_id=FIGHTER, gaze_defense="avert_eyes")
        assert not accepted(session, DeclareTacticalRound(declarations=(declaration,)))

    def test_a_body_next_to_the_member_is_offered_with_each_weapon(self):
        from test_tactical_monsters import fell, troll_session

        session = troll_session()
        near, far = monster_ids(session)
        fell(session, near)
        session.battle.monsters_hold_rounds = 1
        open_round(session)
        until_acting(session, FIGHTER)
        preview = preview_tactical_turn(session, FIGHTER)
        assert [(option.target_id, option.weapon_id) for option in preview.body_attacks] == [
            (near, "sword"),
            (near, "torch"),
        ]
        assert near not in {option.target_id for option in preview.attacks}
        for option in preview.body_attacks:
            command = act(FIGHTER, "attack", targets=(near,), weapon_id=option.weapon_id)
            assert accepted(session, command)

    def test_a_body_out_of_reach_or_out_of_line_of_sight_is_not_offered(self):
        walled = kernel.Battlefield(
            width=40, height=4, exits=("0,1:west",), walls=tuple(f"10,{y}:west" for y in range(4))
        )
        session = magic_session(PHASES, template="troll", count=2, field=walled, hold=True)
        near, far = monster_ids(session)
        stand(session, near, (5, 0))
        stand(session, far, (11, 0))
        put(session, fighter=(4, 0), thief=(2, 3))
        afflict(session.combatant(near), Condition.DEAD)
        afflict(session.combatant(far), Condition.DEAD)
        put(session, magic_user=(10, 0))
        # The far body lies next to the magic-user, beyond the wall that keeps the light of the torch from it. The
        # view lists it all the same, and only the magic-user can reach it.
        assert {body.id for body in session.view(Visibility.PLAYER).encounter.tactical.bodies} == {near, far}
        open_round(session)
        assert {option.target_id for option in preview_tactical_turn(session, FIGHTER).body_attacks} == {near}
        assert preview_tactical_turn(session, THIEF).body_attacks == ()
        assert {option.target_id for option in preview_tactical_turn(session, MAGIC_USER).body_attacks} == {far}


@pytest.mark.slow
@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
@given(data=st.data())
def test_the_previews_of_flasks_and_blows_at_bodies_agree_with_execute(data):
    """With bodies on the field, every flask and blow at a body the previews offer is accepted, and others refused.

    Two of three monsters lie fallen on drawn squares, seen or not, and the fighter and the magic-user carry flasks of
    oil, so the turn preview's thrown flasks and `body_attacks` both meet bodies near, far, and out of sight.
    """
    field = data.draw(st.sampled_from([MAGIC_ROOM, WALLED]))
    template = data.draw(st.sampled_from(["goblin", "troll"]))
    session = magic_session(PHASES, template=template, count=3, field=field, seed=data.draw(st.integers(0, 99)))
    open_squares = [square for square in _squares(field) if square not in field.blocked]
    combatants = [*MEMBERS, *monster_ids(session)]
    squares = data.draw(
        st.lists(st.sampled_from(open_squares), min_size=len(combatants), max_size=len(combatants), unique=True)
    )
    put(session, **dict(zip(combatants, squares, strict=True)))
    for index, monster_id in enumerate(monster_ids(session)[1:]):
        body = session.combatant(monster_id)
        body.current_hp = 0
        body.conditions = (
            *body.conditions,
            ActiveCondition(condition=Condition.DEAD, effect_id=f"effect-93{index:02}"),
        )
    for member_id in (FIGHTER, MAGIC_USER):
        assert session.execute(GrantItem(character_id=member_id, item_id="oil_flask", quantity=2)).accepted
    open_round(session)
    before = frozen(session)
    for member_id in session.view(Visibility.PLAYER).encounter.tactical.acting:
        check_magic(session, member_id, data)
        check_body_attacks(session, member_id, data)
    assert frozen(session) == before

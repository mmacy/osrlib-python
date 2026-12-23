"""The ground a player's view shows on a battlefield built from the dungeon map (issues #783 and #784).

The party sees every monster on the field that isn't invisible (#778), so a monster beyond the torch stood on a lone
seen square with dark between it and the party. `TacticalView.seen` now also holds the squares along each open line of
sight from a member to a monster the party sees or to a body, for as long as the line is open, and those squares never
join the party's map memory (#783).

A battlefield built from the map records no wall where a cell of the field meets solid rock or the end of the field,
so a view couldn't tell rock from floor the party hasn't seen. `TacticalView.walls` now also lists each side of a seen
square where the ground ends (#784).

The battles are on the dark level of `test_tactical_unseen_ground`: two rows of cells, with the party at the west end
and one torch, which shows the squares up to x = 7.
"""

import copy
import re

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from osrlib.core import tactical as kernel
from osrlib.core.effects import Condition
from osrlib.core.tactical import Battlefield, Facing, edge_key
from osrlib.crawl._tactical_battle import _edge_between, _seen_monsters
from osrlib.crawl.commands import EndEncounter, MoveCombatant
from osrlib.crawl.session import GameSession, SessionMode
from osrlib.crawl.tactical import CombatantSquare, preview_tactical_turn
from test_crawl_properties import check_shown_edges
from test_tactical_battle import afflict, refused_without_change, tactical_session
from test_tactical_properties import segment_squares
from test_tactical_unseen_ground import (
    GOBLIN,
    HILD,
    WAT,
    answer,
    arranged,
    dark_battle,
    moves_and_blocks,
    seen_of,
    tactical_view,
    walk,
)

WOLVES = tuple(f"monster-000{number}" for number in range(1, 5))
LIT = frozenset((x, y) for x in range(8) for y in range(4))
"""The squares of the cells the torch shows, which are the party's map memory as the battle opens."""

CANONICAL = re.compile(r"(0|[1-9][0-9]*),(0|[1-9][0-9]*):(north|west)")


def row(y: int, first: int, last: int) -> set[tuple[int, int]]:
    return {(x, y) for x in range(first, last + 1)}


def stand(session, **squares) -> None:
    """Stand combatants on squares, keyed by an id with `_` for `-`, or by `hild` or `wat`."""
    names = {"hild": HILD, "wat": WAT}
    grid = session.battle.grid
    positions = dict(grid.positions)
    for name, square in squares.items():
        positions[names.get(name, name.replace("_", "-"))] = CombatantSquare(square=square, facing=Facing.EAST)
    grid.positions = positions


def wall_up(session, *keys: str) -> None:
    """Put walls on the battlefield, on the field's copy of it as well."""
    grid = session.battle.grid
    battlefield = grid.battlefield
    for key in keys:
        battlefield = battlefield.with_wall(key)
    grid.field = grid.field.model_copy(update={"battlefield": battlefield})
    grid.battlefield = battlefield


def memory(session) -> set[tuple[int, int]]:
    """The cells of the level in the party's map memory: the ones it has walked into or its light has shown it."""
    state = session.dungeon_state
    return {tuple(cell) for source in (state.explored, state.seen) for cell in source.get("crypt:1", ())}


@pytest.fixture(scope="module")
def pack_battle() -> GameSession:
    """The issue's battle: four wolves 60' up the corridor, beyond the torch, before the first round."""
    session = dark_battle(unseen=False, template_id="normal_wolf", count=4, declare=False)
    grid = session.battle.grid
    assert [grid.positions[wolf].square for wolf in WOLVES] == [(13, 0), (12, 0), (14, 0), (13, 1)]
    assert (grid.positions[HILD].square, grid.positions[WAT].square) == ((1, 0), (1, 1))
    assert set(_seen_monsters(session, grid)) == set(WOLVES)
    return session


@pytest.fixture
def pack(pack_battle) -> GameSession:
    return copy.deepcopy(pack_battle)


@pytest.fixture
def lone(pack) -> GameSession:
    """The battle with one wolf the party sees, on (13, 0), Hild on (1, 0), and Wat on (5, 1).

    Hild's line to the wolf runs along row 0. Wat's crosses from row 1 to row 0 between x = 9 and x = 10, beyond the
    light, so the two lines show different squares.
    """
    for wolf in WOLVES[1:]:
        afflict(pack.combatant(wolf), Condition.INVISIBLE)
    stand(pack, wat=(5, 1))
    return pack


HILDS_LINE = row(0, 8, 13)
WATS_LINE = {(8, 1), (9, 1)} | row(0, 9, 13)


class TestSightLines:
    def test_the_squares_between_the_members_and_the_wolves_are_seen(self, pack):
        grid = pack.battle.grid
        seen = set(tactical_view(pack).seen)
        assert seen == LIT | row(0, 8, 14) | row(1, 8, 13)
        for member in (HILD, WAT):
            for wolf in WOLVES:
                here, there = grid.positions[member].square, grid.positions[wolf].square
                assert kernel.has_line_of_sight(grid.battlefield, here, there)
                assert set(segment_squares(here, there)) <= seen, (member, wolf)
        # The ground no line crosses stays dark.
        assert not seen & (row(2, 8, 19) | row(3, 8, 19) | row(0, 15, 19) | row(1, 14, 19))
        assert seen == seen_of(pack)

    def test_each_member_s_line_shows_its_own_squares(self, lone):
        assert set(tactical_view(lone).seen) == LIT | HILDS_LINE | WATS_LINE
        assert (8, 0) in HILDS_LINE - WATS_LINE and (8, 1) in WATS_LINE - HILDS_LINE

    @pytest.mark.parametrize(
        ("blind", "shown"),
        [((HILD,), WATS_LINE), ((WAT,), HILDS_LINE), ((HILD, WAT), {(13, 0)})],
        ids=["hild", "wat", "both"],
    )
    def test_a_blind_member_gives_no_line(self, lone, blind, shown):
        for member in blind:
            afflict(lone.member(member), Condition.BLIND)
        # The wolf stays on the field for the players, on its own square.
        assert WOLVES[0] in {combatant.id for combatant in tactical_view(lone).combatants}
        assert set(tactical_view(lone).seen) == LIT | shown

    def test_a_dead_member_gives_no_line(self, lone):
        afflict(lone.member(WAT), Condition.DEAD)
        assert set(tactical_view(lone).seen) == LIT | HILDS_LINE

    def test_an_invisible_monster_gives_no_line(self, lone):
        afflict(lone.combatant(WOLVES[0]), Condition.INVISIBLE)
        view = tactical_view(lone)
        assert [combatant.id for combatant in view.combatants] == [HILD, WAT]
        assert set(view.seen) == LIT

    def test_a_body_beyond_the_light_gets_a_line(self, lone):
        afflict(lone.combatant(WOLVES[0]), Condition.DEAD)
        view = tactical_view(lone)
        assert [(body.id, body.square) for body in view.bodies] == [(WOLVES[0], (13, 0))]
        assert [combatant.id for combatant in view.combatants] == [HILD, WAT]
        assert set(view.seen) == LIT | HILDS_LINE | WATS_LINE

    def test_a_wall_across_a_line_takes_its_squares_out_of_sight(self, lone):
        wall_up(lone, "9,1:west")  # Between (8, 1) and (9, 1), across Wat's line alone.
        assert set(tactical_view(lone).seen) == LIT | HILDS_LINE
        wall_up(lone, "12,0:west")  # Between (11, 0) and (12, 0), across Hild's line as well.
        view = tactical_view(lone)
        assert set(view.seen) == LIT | {(13, 0)}
        # Neither wall touches a square the party sees any longer, so the view lists neither.
        assert not {"9,1:west", "12,0:west"} & set(view.walls)

    def test_a_monster_that_moves_takes_its_lines_with_it(self, lone):
        stand(lone, monster_0001=(13, 1))
        assert set(tactical_view(lone).seen) == LIT | row(1, 8, 13)
        stand(lone, monster_0001=(6, 2))
        assert set(tactical_view(lone).seen) == LIT

    def test_a_member_s_move_closes_the_line_it_had_and_opens_another(self):
        battle = dark_battle(solid=(), closed=("4,1:north",), unseen=False)
        session = arranged(battle, wat=(6, 1), hild=(1, 3), goblin=(13, 1))
        before = memory(session)
        assert row(1, 8, 12) <= seen_of(session) and (8, 3) not in seen_of(session)
        result, _ = walk(session, ((6, 1), (6, 2), (6, 3)))
        assert [event.code for event in moves_and_blocks(result)] == ["tactical.combatant.moved"]
        # Wat's line now runs from (6, 3) up to the goblin, and the squares only his old line along row 1 showed
        # are dark. Hild's line from (1, 3) reaches row 1 at (10, 1).
        seen = seen_of(session)
        assert not row(1, 8, 9) & seen
        assert {(8, 3), (8, 2), (11, 2), (11, 1), (12, 1), (13, 1)} <= seen
        assert set(segment_squares((6, 3), (13, 1))) <= seen
        # The walk added only the cells Wat walked into, which the torch had already shown.
        assert memory(session) == before

    def test_the_squares_of_a_line_never_join_the_map_memory(self, pack):
        lit_cells = {(x, y) for x in range(4) for y in range(2)}
        assert memory(pack) == lit_cells
        assert {pack.battle.grid.field.cell_of(square) for square in tactical_view(pack).seen} > lit_cells
        assert pack.execute(EndEncounter(outcome="departed")).accepted
        assert pack.mode is SessionMode.EXPLORING
        assert memory(pack) == lit_cells


@pytest.mark.slow
@settings(max_examples=80, deadline=None)
@given(data=st.data())
def test_seen_is_the_map_memory_the_creatures_and_the_open_lines(pack_battle, data):
    """Wherever the combatants stand, `seen` is the lit cells, the creatures' squares, and the open lines' squares."""
    session = copy.deepcopy(pack_battle)
    grid = session.battle.grid
    blocked = set(grid.battlefield.blocked)
    floor = [(x, y) for y in range(4) for x in range(20) if (x, y) not in blocked]
    places = data.draw(st.lists(st.sampled_from(floor), min_size=6, max_size=6, unique=True))
    stand(session, **dict(zip(("hild", "wat", *(wolf.replace("-", "_") for wolf in WOLVES)), places, strict=True)))
    edges = [f"{x},{y}:west" for x in (8, 10, 12) for y in (0, 1)]
    wall_up(session, *data.draw(st.lists(st.sampled_from(edges), unique=True)))
    eyes = []
    for member, square in zip((HILD, WAT), places, strict=False):
        if data.draw(st.booleans()):
            afflict(session.member(member), Condition.BLIND)
        else:
            eyes.append(square)
    targets = []
    for wolf, square in zip(WOLVES, places[2:], strict=True):
        state = data.draw(st.sampled_from(("standing", "dead", "invisible")))
        if state == "invisible":
            afflict(session.combatant(wolf), Condition.INVISIBLE)
            continue
        if state == "dead":
            afflict(session.combatant(wolf), Condition.DEAD)
        targets.append(square)
    expected = set(LIT) | set(places[:2]) | set(targets)
    for here in eyes:
        for there in targets:
            if kernel.has_line_of_sight(grid.battlefield, here, there):
                expected.update(segment_squares(here, there))
    view = tactical_view(session)
    assert set(view.seen) == expected == seen_of(session)
    assert list(view.seen) == sorted(view.seen, key=lambda square: (square[1], square[0]))
    check_shown_edges(grid.battlefield, expected, view.model_dump(mode="json"))


@pytest.fixture(scope="module")
def lined_battle() -> GameSession:
    """Wat on (6, 1) with a line along row 1 to the goblin on (13, 1), and Hild on (8, 2), beyond the light.

    A wall the level has between the cells (4, 0) and (4, 1) stands between (8, 1), on Wat's line, and Hild's square.
    """
    battle = dark_battle(solid=(), closed=("4,1:north",), unseen=False)
    session = arranged(battle, wat=(6, 1), hild=(8, 2), goblin=(13, 1))
    assert {"8,2:north", "9,2:north"} <= set(session.battle.grid.battlefield.walls)
    assert row(1, 8, 13) <= seen_of(session)
    return session


@pytest.fixture
def lined(lined_battle) -> GameSession:
    return copy.deepcopy(lined_battle)


ACROSS_THE_WALL = ((6, 1), (7, 1), (8, 1), (8, 2), (8, 3))


class TestMovesOverSightLines:
    def test_a_path_along_a_line_is_checked_whole_and_walked_whole(self, lined):
        path = tuple((x, 1) for x in range(6, 12))
        assert answer(lined.preview(MoveCombatant(character_id=WAT, path=path))) == []
        result, spent = walk(lined, path)
        (moved,) = moves_and_blocks(result)
        assert (moved.path, spent) == (path, 10)

    def test_a_step_across_a_wall_between_seen_squares_of_a_line_is_refused_and_changes_nothing(self, lined):
        command = MoveCombatant(character_id=WAT, path=ACROSS_THE_WALL)
        assert "8,2:north" in tactical_view(lined).walls
        refusal = [("tactical.move.illegal_step", {"character": WAT, "step": 3, "problem": "wall"})]
        assert answer(lined.preview(command)) == refusal
        rejection = refused_without_change(lined, command, "tactical.move.illegal_step")
        assert answer([rejection]) == refusal
        assert lined.battle.grid.positions[WAT].square == (6, 1)

    def test_with_no_line_the_wall_beside_a_member_is_still_listed_and_the_step_refused(self, lined):
        afflict(lined.combatant(GOBLIN), Condition.INVISIBLE)
        assert (8, 1) not in seen_of(lined) and (8, 2) in seen_of(lined)
        assert "8,2:north" in tactical_view(lined).walls
        command = MoveCombatant(character_id=WAT, path=ACROSS_THE_WALL)
        rejection = refused_without_change(lined, command, "tactical.move.illegal_step")
        assert (rejection.params["step"], rejection.params["problem"]) == (3, "wall")

    def test_with_no_line_and_no_one_beside_the_wall_the_path_is_accepted_and_the_wall_stops_the_walk(self, lined):
        session = arranged(lined, hild=(1, 0))
        afflict(session.combatant(GOBLIN), Condition.INVISIBLE)
        assert not {(8, 1), (8, 2)} & seen_of(session)
        assert "8,2:north" not in tactical_view(session).walls
        command = MoveCombatant(character_id=WAT, path=ACROSS_THE_WALL)
        assert answer(session.preview(command)) == []
        result, spent = walk(session, ACROSS_THE_WALL)
        moved, blocked = moves_and_blocks(result)
        assert (moved.path, blocked.square, blocked.problem, spent) == (((6, 1), (7, 1), (8, 1)), (8, 2), "wall", 6)

    def test_the_planned_moves_cover_a_line_s_squares_while_the_line_is_open(self, lined):
        offered = {move.square for move in preview_tactical_turn(lined, WAT).moves}
        assert row(1, 8, 12) <= offered <= seen_of(lined)
        afflict(lined.combatant(GOBLIN), Condition.INVISIBLE)
        offered = {move.square for move in preview_tactical_turn(lined, WAT).moves}
        assert offered and max(x for x, _ in offered) == 7

    def test_an_area_can_be_aimed_at_a_square_of_a_line(self, lined):
        from osrlib.crawl._tactical_magic import _aim_rejection

        grid = lined.battle.grid
        assert _aim_rejection(lined, grid, WAT, (10, 1), point=True) is None
        afflict(lined.combatant(GOBLIN), Condition.INVISIBLE)
        refused = _aim_rejection(lined, grid, WAT, (10, 1), point=True)
        assert refused is not None and refused.code == "tactical.aim.out_of_sight"


def edge_order(key: str) -> tuple[int, int, str]:
    square, side = key.split(":")
    x, y = square.split(",")
    return int(y), int(x), side


def test_the_key_of_the_edge_between_two_squares_is_the_kernel_s():
    # The check of a move looks a step's edge up in the walls the view lists, which are `edge_key`'s keys.
    for x in range(4):
        for y in range(4):
            for side in (Facing.NORTH, Facing.EAST, Facing.SOUTH, Facing.WEST):
                dx, dy = side.vector
                beyond = (x + dx, y + dy)
                assert _edge_between((x, y), beyond) == _edge_between(beyond, (x, y)) == edge_key((x, y), side)
    assert _edge_between((-1, 2), (-2, 2)) == "-1,2:west" and _edge_between((3, -1), (3, -2)) == "3,-1:north"


class TestWhereTheGroundEnds:
    def test_the_corridor_s_sides_are_walls_and_the_edge_of_the_dark_is_not(self, pack):
        view = tactical_view(pack)
        battlefield = pack.battle.grid.battlefield
        north = {f"{x},0:north" for x in range(15)}  # The north side of every seen square of row 0.
        west = {f"0,{y}:west" for y in range(4)}
        south = {f"{x},4:north" for x in range(8)}  # The south side of the lit squares of row 3.
        rock = {"12,2:north", "13,2:north"}  # The rock of cell (6, 1), under two squares of the wolves' lines.
        assert set(view.walls) == north | west | south | rock
        assert list(view.walls) == sorted(view.walls, key=edge_order)
        assert len(view.walls) == len(set(view.walls))
        # The battlefield records none of them: its boundary and its blocked squares stop a move without a wall.
        assert not set(view.walls) & set(battlefield.walls)
        assert {(12, 2), (13, 2)} <= set(battlefield.blocked) and not view.blocked
        # A side that faces floor the party hasn't seen is no wall.
        for square, side in (
            ((7, 2), Facing.EAST),
            ((7, 3), Facing.EAST),
            ((8, 1), Facing.SOUTH),
            ((11, 1), Facing.SOUTH),
            ((13, 1), Facing.EAST),
            ((14, 0), Facing.SOUTH),
            ((14, 0), Facing.EAST),
        ):
            dx, dy = side.vector
            beyond = (square[0] + dx, square[1] + dy)
            assert square in view.seen and beyond not in view.seen
            assert battlefield.in_bounds(beyond) and beyond not in battlefield.blocked
            assert edge_key(square, side) not in view.walls, (square, side)

    def test_an_exit_at_the_field_s_edge_is_an_exit_and_no_wall(self, pack):
        stand(pack, wat=(19, 0))
        view = tactical_view(pack)
        assert "20,0:west" in view.exits and "20,0:west" not in view.walls
        assert "19,0:north" in view.walls

    def test_only_an_exit_the_battlefield_walls_off_is_in_both_lists(self, pack):
        # The flood stopped at the open south side of the cell (9, 0), inside the field's rectangle. The battlefield
        # lists that exit as a wall too, as it does every exit off its boundary, and the view shows what it lists.
        stand(pack, wat=(19, 1))
        view = tactical_view(pack)
        battlefield = pack.battle.grid.battlefield
        assert set(view.exits) == {"20,1:west", "18,2:north", "19,2:north"}
        assert set(view.walls) & set(view.exits) == {"18,2:north", "19,2:north"} <= set(battlefield.walls)

    def test_every_key_is_the_edge_key_of_a_side_and_names_its_north_or_west(self):
        # The level is 6 cells wide, so the field ends at the level's east wall, with no exit there.
        session = arranged(dark_battle(solid=(), width=6, distance_feet=50), hild=(0, 0), wat=(11, 3))
        battlefield = session.battle.grid.battlefield
        assert (battlefield.width, battlefield.height, battlefield.origin) == (12, 4, (0, 0))
        view = tactical_view(session)
        # Ground ends on all four sides of seen squares, and at the south and east ends of the field the key names
        # a square one past it.
        for square, side, key in (
            ((0, 0), Facing.NORTH, "0,0:north"),
            ((0, 0), Facing.WEST, "0,0:west"),
            ((11, 3), Facing.EAST, "12,3:west"),
            ((11, 3), Facing.SOUTH, "11,4:north"),
            ((0, 3), Facing.SOUTH, "0,4:north"),
        ):
            assert square in view.seen
            assert edge_key(square, side) == key and key in view.walls, (square, side)
        assert view.walls and not view.exits
        assert all(CANONICAL.fullmatch(key) for key in view.walls)
        assert not [key for key in view.walls if key.endswith((":south", ":east"))]

    def test_the_keys_of_walls_and_exits_are_canonical_with_a_member_at_the_field_s_east_end(self, pack):
        stand(pack, wat=(19, 1), hild=(11, 2))
        view = tactical_view(pack)
        assert edge_key((19, 1), Facing.EAST) == "20,1:west" and "20,1:west" in view.exits
        assert edge_key((19, 1), Facing.SOUTH) == "19,2:north" and "19,2:north" in view.exits
        assert edge_key((11, 2), Facing.EAST) == "12,2:west" and "12,2:west" in view.walls
        for key in (*view.walls, *view.exits):
            assert CANONICAL.fullmatch(key), key
            assert key.endswith((":north", ":west")), key

    def test_a_seen_blocked_square_is_drawn_blocked_and_gets_no_walls(self, pack):
        # The party remembers the cell (6, 1), which is rock on this field, as it would a cell beyond a closed door.
        pack.dungeon_state.mark_seen("crypt", 1, [(6, 1)])
        view = tactical_view(pack)
        rock = {(12, 2), (13, 2), (12, 3), (13, 3)}
        assert rock <= set(view.seen) and set(view.blocked) == rock
        # The squares of the wolves' lines above it face a blocked square the view shows, so they need no wall.
        assert not {"12,2:north", "13,2:north"} & set(view.walls)
        # Nothing says what lies past a blocked square, so its own sides are no walls.
        for square in sorted(rock):
            for side in (Facing.NORTH, Facing.EAST, Facing.SOUTH, Facing.WEST):
                assert edge_key(square, side) not in view.walls, (square, side)

    def test_a_supplied_battlefield_s_view_is_the_battlefield_s_own(self):
        room = Battlefield(
            width=12, height=4, blocked=((5, 1),), walls=("6,0:west", "3,2:north"), exits=("0,1:west", "0,2:west")
        )
        session = tactical_session(field=room)
        view = tactical_view(session)
        assert view.seen is None
        assert (view.width, view.height, view.origin) == (12, 4, (0, 0))
        assert (view.walls, view.exits, view.blocked) == (room.walls, room.exits, room.blocked)

    def test_a_derived_battle_with_its_field_taken_away_shows_the_battlefield_s_own_walls(self, pack):
        battlefield = pack.battle.grid.battlefield
        pack.battle.grid.field = None
        view = tactical_view(pack)
        assert view.seen is None
        assert (view.walls, view.exits, view.blocked) == (battlefield.walls, battlefield.exits, battlefield.blocked)

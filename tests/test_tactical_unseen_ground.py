"""A member's move across ground the party hasn't seen, on a battlefield built from the dungeon map (issue #761).

`MoveCombatant`'s rejections never depend on terrain the player view doesn't show. From a path's first step into
unseen ground, the check reads only what the view shows, and the walk stops on the square before the first step the
terrain refuses, with a `CombatantBlockedEvent` that says why.

The battle is the issue's: a dark level two cells high, with the party at its west end and one torch, which shows
the squares up to x = 7. The tests build the battle on levels that differ only beyond the light, in rock, walls, and
where the field ends, and check that the players' views of them are equal, so the sessions differ only in what the
player view doesn't show. A view lists a wall on each side of a seen square where the ground ends (#784), and a step
across a listed wall is refused whatever lies past it. So the levels come in two sets that each look alike: on "rock"
and "thin" the view lists a wall on the east side of the last lit squares of row 1, with rock past it on one and
floor on the other, and on the rest it lists none there. The party sees every monster on the field that isn't
invisible (#778), so the goblin is invisible unless a test reveals it.
"""

import copy
import itertools

import pytest

from osrlib.core import tactical as kernel
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.effects import ActiveCondition, Condition
from osrlib.core.events import Visibility
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.tactical import Facing
from osrlib.crawl._tactical_battle import _seen_monsters, _seen_squares
from osrlib.crawl._tactical_turns import _move_rejections
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    DeclareTacticalRound,
    EngageBattle,
    EnterDungeon,
    GrantItem,
    LightSource,
    MoveCombatant,
    SpawnMonsters,
    TacticalDeclaration,
    TurnParty,
)
from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.events import CombatantBlockedEvent, parse_any_event
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession, SessionMode
from osrlib.crawl.tactical import CombatantSquare, preview_tactical_turn
from osrlib.crawl.views import build_player_view
from osrlib.messages import format_message
from test_tactical_battle import refused_without_change

HILD = "character-0001"
WAT = "character-0002"
GOBLIN = "monster-0001"
BUDGET = 16  # A fighter's movement points in a round.
SHOWN_WALL = "3,1:north"  # A closed edge between two seen cells: walls between (6, 1) and (6, 2), (7, 1) and (7, 2).

# Levels that differ only beyond the torch's light: the cells of row 1 that are rock, the edges that are closed, and
# the width in cells. "issue" is the issue's level. The goblin opens as far away as each level's sight line from the
# party's cell allows, up to 60': the wall across row 0 of "walls" stops the line at 40', and "narrow" ends at 50'.
LEVELS = {
    "issue": {"solid": (6, 7)},
    "open": {"solid": ()},
    "rock": {"solid": (4, 5, 6, 7, 8, 9)},
    "thin": {"solid": (), "closed": ("4,1:west",)},
    "walls": {"solid": (), "closed": ("5,0:west", "4,1:north"), "distance_feet": 40},
    "narrow": {"solid": (), "width": 6, "distance_feet": 50},
}

# The walls the view lists on the east sides of (7, 2) and (7, 3), the last lit squares of row 1, on "rock" and
# "thin". Rock stands past them on "rock", and floor the party hasn't seen on "thin".
EAST_FACES = ("8,2:west", "8,3:west")


def twin(name: str) -> str:
    """The level whose battle has to look the same to the players as the battle on level `name`."""
    return "rock" if name in ("rock", "thin") else "open"


def dark_battle(
    solid=(6, 7), closed=(), width=20, *, unseen=True, template_id="goblin", count=1, distance_feet=60, declare=True
) -> GameSession:
    """The issue's battle: the party at the west end of a dark level, with one torch lit, in a tactical round.

    The level is two rows of `width` cells. The cells of row 1 that `solid` names are rock, and the edges `closed`
    names are walls. The goblin 60' away is invisible when `unseen` is set, so the party doesn't see it. The other
    keywords spawn other monsters, and leave the battle before its first round when `declare` isn't set.
    """
    rules = Ruleset(combat_mode="tactical")
    stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
    party = [
        create_character(
            name=name, class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=stream
        ).character
        for name in ("Hild", "Wat")
    ]
    edges = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, width)}
    edges |= {f"{x},1:west": Edge(kind=EdgeKind.OPEN) for x in range(1, width) if x not in solid and x - 1 not in solid}
    edges |= {f"{x},1:north": Edge(kind=EdgeKind.OPEN) for x in range(width) if x not in solid}
    edges = {key: edge for key, edge in edges.items() if key not in closed}
    level = LevelSpec(number=1, width=width, height=2, entrance=(0, 0), edges=edges)
    adventure = Adventure(
        name="A", town=TownSpec(name="T"), dungeons=(DungeonSpec(id="crypt", name="C", levels=(level,)),)
    )
    session = GameSession.new(Party(members=party), adventure, seed=9, ruleset=rules)
    for item in ("torch", "tinder_box"):
        assert session.execute(GrantItem(character_id=HILD, item_id=item)).accepted
    assert session.execute(EnterDungeon(dungeon_id="crypt")).accepted
    assert session.execute(TurnParty(facing="east")).accepted
    while True:  # Lighting a torch takes a roll.
        result = session.execute(LightSource(character_id=HILD, item_id="torch"))
        assert result.accepted, result.rejections
        if any(event.code == "exploration.light.lit" for event in result.events):
            break
    spawned = SpawnMonsters(template_id=template_id, count_fixed=count, distance_feet=distance_feet)
    assert session.execute(spawned).accepted
    assert session.encounter.groups[-1].distance_feet == distance_feet, "precondition: the level holds the distance"
    if unseen:
        goblin = session.combatant(GOBLIN)
        goblin.conditions = (
            *goblin.conditions,
            ActiveCondition(condition=Condition.INVISIBLE, effect_id="effect-9004"),
        )
    if session.mode is SessionMode.ENCOUNTER:
        assert session.execute(EngageBattle()).accepted
    assert session.mode is SessionMode.TACTICAL
    if declare:
        assert session.execute(DeclareTacticalRound()).accepted
    return session


@pytest.fixture(scope="module")
def issue_battle() -> GameSession:
    return dark_battle()


@pytest.fixture(scope="module")
def battles() -> dict[str, GameSession]:
    """The battle on each of `LEVELS`, with `SHOWN_WALL` closed on every one."""
    return {
        name: dark_battle(**{**level, "closed": (SHOWN_WALL, *level.get("closed", ()))})
        for name, level in LEVELS.items()
    }


def arranged(base: GameSession, *, revealed=False, **squares) -> GameSession:
    """A copy of the battle with the combatants moved, and the goblin's invisibility gone when `revealed` is set."""
    session = copy.deepcopy(base)
    if revealed:
        goblin = session.combatant(GOBLIN)
        goblin.conditions = tuple(held for held in goblin.conditions if held.condition is not Condition.INVISIBLE)
    grid = session.battle.grid
    places = {"hild": HILD, "wat": WAT, "goblin": GOBLIN}
    positions = dict(grid.positions)
    for name, square in squares.items():
        positions[places[name]] = CombatantSquare(square=square, facing=Facing.EAST)
    grid.positions = positions
    return session


def seen_of(session) -> frozenset | None:
    return _seen_squares(session, session.battle.grid)


def answer(rejections) -> list[tuple[str, dict]]:
    return [(rejection.code, dict(rejection.params)) for rejection in rejections]


def checked(session, command) -> list[tuple[str, dict]]:
    """The rejections of a move from the check `preview` and `execute` run, without the preview's save and load."""
    return answer(_move_rejections(session, session.battle.grid, command))


def tactical_view(session):
    return build_player_view(session).encounter.tactical


def sweep_paths(start: tuple[int, int]) -> list[tuple[tuple[int, int], ...]]:
    """Every path of up to three steps to a neighbour from `start`, and each two-step one with a jump at its end."""
    moves = [(dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if (dx, dy) != (0, 0)]
    paths = []
    for length in (1, 2, 3):
        for steps in itertools.product(moves, repeat=length):
            path = [start]
            for dx, dy in steps:
                path.append((path[-1][0] + dx, path[-1][1] + dy))
            paths.append(tuple(path))
            if length == 2:
                paths.append((*path, (path[-1][0] + 2, path[-1][1])))
    return paths


# Paths for Wat from (6, 1), with Hild on (2, 3) and the goblin, unseen, on (9, 0).
SPREAD = [
    ((6, 1), (7, 1), (8, 1)),  # one step into the dark
    tuple((x, 1) for x in range(6, 22)),  # east past the field's edge, longer than Wat can walk
    tuple((x, 1) for x in range(6, 12)),  # east to the walls of "walls" and the edge of "narrow"
    ((6, 1), (7, 1), (8, 2), (9, 3)),  # diagonal steps into the rock of "rock"
    ((6, 1), (7, 1), (8, 1), (9, 2)),  # a diagonal step past the corner of a wall on "walls"
    ((6, 1), (7, 1), (8, 0), (9, 0), (10, 0)),  # onto the goblin no one sees
    ((6, 1), (7, 1), (8, 1), (8, 2), (7, 2), (7, 1)),  # back onto seen ground and across the shown wall
    ((6, 1), (7, 1), (8, 1), (10, 1)),  # a jump after the dark part
    ((6, 1), (7, 1), (8, 1), (8, 1)),  # the same square twice after the dark part
    ((6, 1), (7, 1), (7, 2)),  # across the shown wall on seen ground
    ((6, 1), (7, 0), (8, -1)),  # diagonally off the field's north edge
    ((6, 1), (7, 0), (7, -1), (7, -2)),  # straight off the north edge and on
    ((6, 1), (7, 1), (8, 1), (8, 2), (7, 3), (6, 3), (5, 3), (4, 3), (3, 3), (2, 3)),  # ends on Hild's square
]


def variants_of(battles: dict[str, GameSession], *, revealed=False, **squares) -> dict[str, GameSession]:
    """The battle on each level with the combatants moved as `squares` say, checked to look alike to the players.

    Each level's view equals its `twin`'s, and the two sets differ only in the walls of `EAST_FACES`.
    """
    sessions = {name: arranged(battle, revealed=revealed, **squares) for name, battle in battles.items()}
    views = {name: tactical_view(session) for name, session in sessions.items()}
    for name, view in views.items():
        assert view == views[twin(name)], f"the {name} battle has to look like the {twin(name)} one to the players"
    if "rock" in views and "open" in views:
        assert set(views["rock"].walls) == {*views["open"].walls, *EAST_FACES}
        assert views["rock"].model_copy(update={"walls": views["open"].walls}) == views["open"]
    return sessions


class TestTheIssue:
    def test_a_long_path_across_the_dark_is_over_budget_wherever_it_ends(self, issue_battle):
        session = issue_battle
        start = session.battle.grid.positions[WAT].square
        assert start == (1, 1)
        open_ground = dark_battle(solid=())
        assert tactical_view(open_ground) == tactical_view(session)
        for row, last in ((1, 20), (1, 23), (2, 12), (2, 16)):
            path = (start, *((start[0] + step, row) for step in range(1, last - start[0] + 1)))
            command = MoveCombatant(character_id=WAT, path=path)
            refused = answer(session.preview(command))
            assert refused == answer(open_ground.preview(command))
            assert refused[0][0] == "tactical.move.over_budget"
            assert answer(copy.deepcopy(session).execute(command).rejections) == refused

    def test_the_path_the_issue_executes_is_over_budget_and_changes_nothing(self, issue_battle):
        session = copy.deepcopy(issue_battle)
        start = session.battle.grid.positions[WAT].square
        path = (start, *((start[0] + step, start[1] + 1) for step in range(1, 12)))
        result = session.execute(MoveCombatant(character_id=WAT, path=path))
        assert answer(result.rejections) == [("tactical.move.over_budget", {"character": WAT, "step": 8, "left": 16})]
        assert session.battle.grid.positions[WAT].square == start


@pytest.fixture(scope="module")
def sessions(battles) -> dict[str, GameSession]:
    """The battle on each level, with Wat on (6, 1), Hild on (2, 3), and the goblin, unseen, on (9, 0)."""
    return variants_of(battles, wat=(6, 1), hild=(2, 3), goblin=(9, 0))


@pytest.fixture(scope="module")
def beside_a_hidden_wall():
    """Wat on (6, 3), and a goblin the party sees on (7, 1). The square (8, 2) is unseen and diagonal to it.

    On "walls", a wall the party hasn't seen stands between (8, 1) and (8, 2), so the goblin's melee doesn't reach
    (8, 2) there. On "open", it does.
    """
    battles = {
        "open": dark_battle(solid=(), unseen=False),
        "walls": dark_battle(solid=(), closed=("4,1:north",), unseen=False),
    }
    sessions = variants_of(battles, wat=(6, 3), hild=(5, 1), goblin=(7, 1))
    assert GOBLIN in _seen_monsters(sessions["open"], sessions["open"].battle.grid)
    assert (8, 2) not in seen_of(sessions["open"])
    assert not kernel.adjacent(sessions["walls"].battle.grid.battlefield, (7, 1), (8, 2))
    assert kernel.adjacent(sessions["open"].battle.grid.battlefield, (7, 1), (8, 2))
    return sessions


class TestTheRule:
    def test_the_levels_differ_only_in_the_dark(self, sessions):
        fields = {name: session.battle.grid.battlefield for name, session in sessions.items()}
        assert len({(field.width, field.blocked, field.walls, field.exits) for field in fields.values()}) == len(fields)
        session = sessions["open"]
        assert not _seen_monsters(session, session.battle.grid)
        assert max(x for x, _ in seen_of(session)) == 7
        assert {"6,2:north", "7,2:north"} <= set(fields["open"].walls)

    @pytest.mark.parametrize("path", SPREAD)
    def test_preview_and_execute_refuse_alike_on_every_level(self, sessions, path):
        command = MoveCombatant(character_id=WAT, path=path)
        for name, session in sessions.items():
            expected = answer(sessions[twin(name)].preview(command))
            assert answer(session.preview(command)) == expected, name
            result = copy.deepcopy(session).execute(command)
            assert answer(result.rejections) == expected, name

    @pytest.mark.slow
    @pytest.mark.parametrize("start", [(6, 1), (7, 0), (6, 3), (7, 2)])
    def test_every_short_path_gets_the_same_answer_on_every_level_that_looks_the_same(self, sessions, start):
        placed = {name: arranged(session, wat=start) for name, session in sessions.items()}
        for path in sweep_paths(start):
            command = MoveCombatant(character_id=WAT, path=path)
            expected = {name: checked(placed[name], command) for name in ("open", "rock")}
            for name, session in placed.items():
                assert checked(session, command) == expected[twin(name)], (name, path)

    def test_the_answers_of_the_spread(self, sessions):
        session = sessions["issue"]

        def refused(path):
            return answer(session.preview(MoveCombatant(character_id=WAT, path=path)))

        assert refused(((6, 1), (7, 1), (8, 1), (8, 2), (7, 2), (7, 1))) == [
            ("tactical.move.illegal_step", {"character": WAT, "step": 5, "problem": "wall"})
        ]
        assert refused(((6, 1), (7, 1), (8, 1), (10, 1))) == [
            ("tactical.move.illegal_step", {"character": WAT, "step": 3, "problem": "not_a_step"})
        ]
        assert refused(((6, 1), (7, 1), (7, 2))) == [
            ("tactical.move.illegal_step", {"character": WAT, "step": 2, "problem": "wall"})
        ]
        assert refused(((6, 1), (7, 1), (8, 1), (8, 2), (7, 3), (6, 3), (5, 3), (4, 3), (3, 3), (2, 3))) == [
            ("tactical.move.illegal_step", {"character": WAT, "step": 9, "problem": "cannot_stop"})
        ]
        assert refused(((6, 1), (7, 0), (8, -1))) == [
            ("tactical.move.illegal_step", {"character": WAT, "step": 2, "problem": "cut_corner"})
        ]
        assert refused(((6, 1), (7, 0), (7, -1), (7, -2))) == [
            ("tactical.move.illegal_step", {"character": WAT, "step": 2, "problem": "wall"})
        ]
        assert refused(((6, 1), (7, 1), (8, 1), (8, 0), (8, -1))) == []

    def test_an_exit_on_an_unseen_square_is_no_exit_whether_it_is_there_or_not(self, sessions):
        path = tuple((x, 1) for x in range(6, 20))
        assert "20,1:west" in sessions["issue"].battle.grid.battlefield.exits
        assert "20,1:west" not in sessions["narrow"].battle.grid.battlefield.exits
        for name, session in sessions.items():
            refused = answer(session.preview(MoveCombatant(character_id=WAT, path=path, exit="20,1:west")))
            assert refused == [("tactical.move.no_exit", {"character": WAT, "exit": "20,1:west"})], name

    def test_a_diagonal_step_between_seen_squares_is_judged_by_the_walls_the_view_lists(self, battles):
        # Wat stands on (9, 1) and Hild on (10, 2), so both squares are seen, but the corners (10, 1) and (9, 2)
        # aren't. Under the pillar, (9, 2) is rock, and the view lists the pillar's faces beside the two members, so
        # the step between them is refused for the corner the view shows. With no pillar, the view lists no wall at
        # the corner, and the step is refused only for ending on Hild's square.
        pillar = arranged(dark_battle(solid=(4,), closed=(SHOWN_WALL,)), wat=(9, 1), hild=(10, 2), goblin=(2, 3))
        bare = arranged(battles["open"], wat=(9, 1), hild=(10, 2), goblin=(2, 3))
        assert not {(10, 1), (9, 2)} & seen_of(pillar) and seen_of(pillar) == seen_of(bare)
        assert (9, 2) in pillar.battle.grid.battlefield.blocked
        assert set(tactical_view(pillar).walls) - set(tactical_view(bare).walls) == {
            *EAST_FACES,
            "9,2:north",
            "10,2:west",
        }
        for path in (((9, 1), (10, 2), (11, 2)), ((9, 1), (10, 2), (11, 3)), ((9, 1), (10, 2))):
            command = MoveCombatant(character_id=WAT, path=path)
            assert answer(pillar.preview(command)) == [
                ("tactical.move.illegal_step", {"character": WAT, "step": 1, "problem": "cut_corner"})
            ]
            rejection = refused_without_change(copy.deepcopy(pillar), command, "tactical.move.illegal_step")
            assert rejection.params["problem"] == "cut_corner"
        assert answer(bare.preview(MoveCombatant(character_id=WAT, path=((9, 1), (10, 2), (11, 2))))) == []
        assert answer(bare.preview(MoveCombatant(character_id=WAT, path=((9, 1), (10, 2))))) == [
            ("tactical.move.illegal_step", {"character": WAT, "step": 1, "problem": "cannot_stop"})
        ]

    @pytest.mark.parametrize(
        ("path", "exit_key", "problem"),
        [
            (((6, 3), (7, 3), (8, 2), (9, 2)), None, "stopped"),
            (((6, 3), (7, 3), (8, 2), (9, 1), (10, 1)), "11,1:west", "stopped"),
            # A step that ends the move comes before a jump after it, as in `check_path`.
            (((6, 3), (7, 3), (8, 2), (10, 2)), None, "stopped"),
            (((6, 3), (7, 3), (9, 3), (10, 2)), None, "not_a_step"),
        ],
    )
    def test_a_square_next_to_a_seen_enemy_stops_the_move_whatever_hidden_wall_stands_between(
        self, beside_a_hidden_wall, path, exit_key, problem
    ):
        command = MoveCombatant(character_id=WAT, path=path, exit=exit_key)
        for name, session in beside_a_hidden_wall.items():
            refused = answer(session.preview(command))
            assert refused == [
                (
                    "tactical.move.illegal_step",
                    {"character": WAT, "step": 3 if problem == "stopped" else 2, "problem": problem},
                )
            ], name

    def test_an_enemy_the_party_sees_still_stops_and_blocks_a_path_in_the_dark(self, battles):
        sessions = variants_of(battles, revealed=True, wat=(6, 1), hild=(1, 2), goblin=(4, 0))
        assert GOBLIN in _seen_monsters(sessions["open"], sessions["open"].battle.grid)
        path = ((6, 1), (7, 1), (8, 1), (8, 0), (7, 0), (6, 0), (5, 0), (4, 0))
        for name, session in sessions.items():
            assert answer(session.preview(MoveCombatant(character_id=WAT, path=path))) == [
                ("tactical.move.illegal_step", {"character": WAT, "step": 7, "problem": "stopped"})
            ], name
            goblin = session.combatant(GOBLIN)
            goblin.conditions = (
                *goblin.conditions,
                ActiveCondition(condition=Condition.ASLEEP, effect_id="effect-9003"),
            )
            assert answer(session.preview(MoveCombatant(character_id=WAT, path=path))) == [
                ("tactical.move.illegal_step", {"character": WAT, "step": 7, "problem": "occupied"})
            ], name

    def test_a_supplied_battlefield_checks_the_terrain_of_every_step(self, battles):
        session = arranged(battles["rock"], wat=(6, 1), hild=(2, 3), goblin=(9, 0))
        session.battle.grid.field = None
        assert seen_of(session) is None
        refused = answer(session.preview(MoveCombatant(character_id=WAT, path=((6, 1), (7, 1), (8, 2)))))
        assert refused == [("tactical.move.illegal_step", {"character": WAT, "step": 2, "problem": "blocked"})]
        refused = answer(session.preview(MoveCombatant(character_id=WAT, path=((6, 1), (7, 0), (7, -1)))))
        assert refused == [("tactical.move.illegal_step", {"character": WAT, "step": 2, "problem": "out_of_bounds"})]


def walk(session, path, exit_key=None):
    """Execute Wat's move, check it was accepted, and return the result and the movement it spent."""
    left = tactical_view(session).movement_left[WAT]
    result = session.execute(MoveCombatant(character_id=WAT, path=path, exit=exit_key))
    assert result.accepted, result.rejections
    spent = left - tactical_view(session).movement_left[WAT]
    # The check counted the whole path against the budget, so the walk never spends more than Wat had left.
    assert session.battle.grid.round.movement_spent[WAT] <= BUDGET
    assert 0 <= spent <= left
    return result, spent


def moves_and_blocks(result) -> list:
    return [
        event for event in result.events if event.code in ("tactical.combatant.moved", "tactical.combatant.blocked")
    ]


class TestTheWalk:
    @pytest.mark.parametrize(
        ("level", "path", "stop", "bump", "problem", "cost"),
        [
            ("issue", ((9, 2), (10, 2), (11, 2), (12, 2)), (11, 2), (12, 2), "blocked", 4),
            ("issue", ((10, 1), (11, 1), (12, 2)), (11, 1), (12, 2), "blocked", 2),
            ("rock", ((6, 1), (7, 1), (8, 1), (8, 2)), (8, 1), (8, 2), "blocked", 4),
            ("walls", ((6, 1), (7, 1), (8, 1), (9, 1), (10, 1)), (9, 1), (10, 1), "wall", 6),
            ("walls", ((6, 1), (7, 1), (8, 1), (9, 2)), (8, 1), (9, 2), "cut_corner", 4),
            (
                "narrow",
                ((6, 1), (7, 1), (8, 1), (9, 1), (10, 1), (11, 1), (12, 1)),
                (11, 1),
                (12, 1),
                "out_of_bounds",
                10,
            ),
            ("issue", ((6, 1), (7, 0), (8, 0), (9, -1)), (8, 0), (9, -1), "out_of_bounds", 5),
        ],
    )
    def test_the_member_stops_before_the_terrain_the_party_had_not_seen(
        self, battles, level, path, stop, bump, problem, cost
    ):
        session = arranged(battles[level], wat=path[0], hild=(1, 0), goblin=(11, 0))
        result, spent = walk(session, path)
        moved, blocked = moves_and_blocks(result)
        assert moved.path == path[: path.index(stop) + 1]
        assert isinstance(blocked, CombatantBlockedEvent)
        assert (blocked.combatant_id, blocked.square, blocked.problem) == (WAT, bump, problem)
        assert blocked.cost == kernel.distance_points(stop, bump)
        assert moved.cost == cost and spent == cost + blocked.cost
        assert blocked.visibility is Visibility.PLAYER
        assert session.battle.grid.positions[WAT].square == stop
        assert bump not in seen_of(session)

    def test_the_same_path_on_open_ground_walks_whole(self, battles):
        session = arranged(battles["open"], wat=(6, 1), hild=(1, 0), goblin=(11, 0))
        result, spent = walk(session, ((6, 1), (7, 1), (8, 1), (9, 1), (10, 1)))
        assert [event.code for event in moves_and_blocks(result)] == ["tactical.combatant.moved"]
        assert spent == 8 and session.battle.grid.positions[WAT].square == (10, 1)

    @pytest.mark.parametrize(
        ("wat", "path"),
        [
            ((10, 1), ((10, 1), (10, 0), (10, -1), (10, -2))),  # north
            ((10, 2), ((10, 2), (10, 3), (10, 4))),  # south
            ((19, 0), ((19, 0), (20, 0))),  # east, across an exit the move doesn't name
            ((17, 1), ((17, 1), (18, 0), (19, -1))),  # northeast
            ((10, 2), ((10, 2), (9, 3), (8, 4))),  # southwest
            ((10, 1), ((10, 1), (9, 0), (8, -1), (7, -2))),  # northwest
            ((17, 1), ((17, 1), (18, 1), (19, 1), (20, 2))),  # southeast, after two steps
        ],
    )
    def test_a_step_off_an_edge_of_the_field_from_unseen_ground_stops_the_member_before_it(self, battles, wat, path):
        session = arranged(battles["open"], wat=wat, hild=(1, 2), goblin=(11, 0))
        assert "20,0:west" in session.battle.grid.battlefield.exits
        assert answer(session.preview(MoveCombatant(character_id=WAT, path=path))) == []
        result, spent = walk(session, path)
        *moved, blocked = moves_and_blocks(result)
        off = next(square for square in path if not session.battle.grid.battlefield.in_bounds(square))
        assert (blocked.square, blocked.problem) == (off, "out_of_bounds")
        assert blocked.cost == kernel.distance_points(path[path.index(off) - 1], off)
        assert spent == sum(event.cost for event in moved) + blocked.cost
        assert session.battle.grid.positions[WAT].square == path[path.index(off) - 1]
        data = blocked.model_dump(mode="json")
        assert data["square"] == list(off) and data["problem"] == "out_of_bounds"
        assert parse_any_event(data) == blocked
        assert CombatantBlockedEvent.model_validate_json(blocked.model_dump_json()) == blocked
        assert format_message(blocked) == f"{WAT} is stopped by the edge of the fight at ({off[0]}, {off[1]})."

    def test_a_walk_the_terrain_cuts_short_crosses_no_exit(self, battles):
        session = arranged(battles["issue"], wat=(19, 0), hild=(1, 0), goblin=(11, 0))
        assert "20,0:west" in session.battle.grid.battlefield.exits
        assert (19, 2) in session.battle.grid.battlefield.blocked
        result, spent = walk(session, ((19, 0), (19, 1), (19, 2), (19, 1), (19, 0)), exit_key="20,0:west")
        moved, blocked = moves_and_blocks(result)
        assert (moved.path, blocked.cost, spent) == (((19, 0), (19, 1)), 2, 4)
        assert (blocked.square, blocked.problem) == ((19, 2), "blocked")
        assert session.battle.grid.positions[WAT].square == (19, 1)
        assert WAT not in [left.id for left in session.battle.grid.left]
        assert "tactical.combatant.left" not in [event.code for event in result.events]

    def test_a_walk_the_terrain_cuts_short_backs_off_an_ally(self, battles):
        # The view lists the sides of Hild's square where the ground ends, so only a diagonal step from it bumps.
        session = arranged(battles["issue"], wat=(9, 1), hild=(11, 1), goblin=(11, 0))
        result, spent = walk(session, ((9, 1), (10, 1), (11, 1), (12, 2)))
        moved, blocked = moves_and_blocks(result)
        # Wat backs off Hild's square, and pays for the squares he walked and for the step into the rock.
        assert (moved.path, moved.cost, blocked.cost, spent) == (((9, 1), (10, 1)), 2, 3, 5)
        assert (blocked.square, blocked.problem) == ((12, 2), "blocked")
        assert session.battle.grid.positions[WAT].square == (10, 1)

    def test_a_retreat_that_ends_off_the_field_stops_at_the_edge(self, issue_battle):
        session = arranged(issue_battle, revealed=True, wat=(6, 0), hild=(1, 0), goblin=(5, 0))
        grid = session.battle.grid
        assert GOBLIN in _seen_monsters(session, grid)
        grid.round.declarations = {WAT: TacticalDeclaration(character_id=WAT, move="retreat")}
        result, spent = walk(session, ((6, 0), (7, 0), (8, 0), (8, -1)))
        moved, blocked = moves_and_blocks(result)
        assert moved.path == ((6, 0), (7, 0), (8, 0)) and (blocked.cost, spent) == (2, 6)
        assert (blocked.square, blocked.problem) == ((8, -1), "out_of_bounds")

    @pytest.mark.parametrize(
        ("path", "problem", "cost"),
        [
            # A diagonal step into rock that touches no side of Wat's square, so the view lists no wall beside it.
            (((11, 1), (12, 2)), "blocked", 3),
            # A straight step across an exit the move doesn't name, which the view lists as an exit and not a wall.
            (((19, 0), (20, 0)), "out_of_bounds", 2),
        ],
    )
    def test_a_bump_on_the_first_step_costs_the_step(self, battles, path, problem, cost):
        session = arranged(battles["issue"], wat=path[0], hild=(1, 0), goblin=(11, 0))
        result, spent = walk(session, path)
        (blocked,) = moves_and_blocks(result)
        assert (blocked.square, blocked.problem, blocked.cost, spent) == (path[1], problem, cost, cost)
        assert tactical_view(session).movement_left[WAT] == BUDGET - cost
        assert session.battle.grid.positions[WAT].square == path[0]

    def test_a_repeated_bump_keeps_costing_until_the_step_is_over_budget(self, battles):
        session = arranged(battles["issue"], wat=(11, 1), hild=(1, 0), goblin=(11, 0))
        for left in range(BUDGET, 3, -3):
            result, spent = walk(session, ((11, 1), (12, 2)))
            assert (moves_and_blocks(result)[0].cost, spent) == (3, 3)
            assert tactical_view(session).movement_left[WAT] == left - 3
        assert tactical_view(session).movement_left[WAT] == 1
        for path in (((11, 1), (12, 2)), ((11, 1), (12, 1))):
            again = MoveCombatant(character_id=WAT, path=path)
            assert answer(session.execute(again).rejections) == [
                ("tactical.move.over_budget", {"character": WAT, "step": 1, "left": 1})
            ]

    def test_a_creature_the_party_cannot_see_costs_nothing_past_the_squares_walked(self, battles):
        session = arranged(battles["rock"], wat=(6, 1), hild=(1, 0), goblin=(9, 0))
        assert not _seen_monsters(session, session.battle.grid)
        result, spent = walk(session, ((6, 1), (7, 1), (8, 0), (9, 0), (10, 0)))
        moved, blocked = moves_and_blocks(result)
        assert (blocked.square, blocked.problem, blocked.cost) == ((9, 0), "occupied", 0)
        assert moved.cost == spent == 5

    @pytest.mark.slow
    @pytest.mark.parametrize("level", list(LEVELS))
    def test_every_path_the_check_accepts_executes(self, battles, level):
        for start in ((7, 0), (7, 3)):
            placed = arranged(battles[level], wat=start, hild=(2, 3), goblin=(9, 0))
            for path in sweep_paths(start)[::11]:
                command = MoveCombatant(character_id=WAT, path=path)
                if checked(placed, command):
                    continue
                result = copy.deepcopy(placed).execute(command)
                assert result.accepted, (path, result.rejections)


def refused_alike(sessions: dict[str, GameSession], path, step: int, problem: str) -> None:
    """Check that Wat's move is refused for `problem` at `step` on every session, and that it changes nothing there."""
    command = MoveCombatant(character_id=WAT, path=path)
    refusal = [("tactical.move.illegal_step", {"character": WAT, "step": step, "problem": problem})]
    for name, base in sessions.items():
        session = copy.deepcopy(base)
        left = tactical_view(session).movement_left[WAT]
        assert answer(session.preview(command)) == refusal, name
        rejection = refused_without_change(session, command, "tactical.move.illegal_step")
        assert answer([rejection]) == refusal, name
        assert tactical_view(session).movement_left[WAT] == left, name
        assert session.battle.grid.positions[WAT].square == path[0], name


@pytest.fixture(scope="module")
def pair(battles) -> dict[str, GameSession]:
    """The battles on "rock" and "thin", which look alike: Wat on (6, 3), with a wall listed east of (7, 3)."""
    sessions = variants_of({name: battles[name] for name in ("rock", "thin")}, wat=(6, 3), hild=(2, 1), goblin=(9, 0))
    rock, thin = (sessions[name].battle.grid.battlefield for name in ("rock", "thin"))
    assert set(EAST_FACES) <= set(tactical_view(sessions["rock"]).walls)
    assert {(8, 2), (8, 3)} <= set(rock.blocked) and not set(EAST_FACES) & set(rock.walls)
    assert not {(8, 2), (8, 3)} & set(thin.blocked) and set(EAST_FACES) <= set(thin.walls)
    assert not {(8, 2), (8, 3)} & seen_of(sessions["rock"])
    return sessions


class TestAWallTheViewLists:
    """A step across a side the view lists as a wall is refused, whatever lies past the wall (#784)."""

    @pytest.mark.parametrize(
        ("path", "step", "problem"),
        [
            (((6, 3), (7, 3), (8, 3)), 2, "wall"),
            (((6, 3), (7, 3), (8, 3), (9, 3)), 2, "wall"),
            (((6, 3), (7, 2), (8, 2)), 2, "wall"),
            # A diagonal step past the end of a listed wall cuts the corner the view shows.
            (((6, 3), (7, 3), (8, 2)), 2, "cut_corner"),
            (((6, 3), (7, 2), (8, 3)), 2, "cut_corner"),
            # The check gets to the wall before a later step the path couldn't take anyway.
            (((6, 3), (7, 3), (8, 3), (10, 3)), 2, "wall"),
        ],
    )
    def test_a_step_across_it_is_refused_alike_over_rock_and_over_floor(self, pair, path, step, problem):
        refused_alike(pair, path, step, problem)

    def test_the_first_step_of_a_move_is_refused_too(self, pair):
        beside = {name: arranged(session, wat=(7, 3)) for name, session in pair.items()}
        refused_alike(beside, ((7, 3), (8, 3)), 1, "wall")
        refused_alike(beside, ((7, 3), (8, 2)), 1, "cut_corner")

    def test_the_planned_moves_are_the_same_over_rock_and_over_floor(self, pair):
        plans = {name: preview_tactical_turn(session, WAT) for name, session in pair.items()}
        assert plans["rock"] == plans["thin"]
        assert plans["rock"].moves and max(move.square[0] for move in plans["rock"].moves) == 7

    def test_every_planned_move_beside_it_is_accepted_and_none_crosses_it(self, pair):
        for name, base in pair.items():
            placed = arranged(base, wat=(7, 3))
            plan = preview_tactical_turn(placed, WAT)
            assert plan.moves, name
            for move in plan.moves:
                path = plan.path(move.square)
                assert max(x for x, _ in path) == 7, (name, path)
                assert checked(placed, MoveCombatant(character_id=WAT, path=path)) == [], (name, path)

    @pytest.mark.slow
    def test_no_refusal_says_blocked_or_out_of_bounds_of_a_square_the_party_has_not_seen(self, battles):
        for name, battle in battles.items():
            for start in ((6, 1), (7, 0), (7, 3)):
                placed = arranged(battle, wat=start, hild=(2, 3), goblin=(9, 0))
                seen = seen_of(placed)
                for path in sweep_paths(start):
                    for code, params in checked(placed, MoveCombatant(character_id=WAT, path=path)):
                        if code == "tactical.move.illegal_step" and params["problem"] in ("blocked", "out_of_bounds"):
                            assert path[params["step"]] in seen, (name, path)

    def test_a_step_from_the_dark_onto_the_wall_s_seen_side_is_refused(self, pair):
        # East past the light, south, and then west across the listed wall from its far side.
        above = {name: arranged(session, wat=(6, 1)) for name, session in pair.items()}
        refused_alike(above, ((6, 1), (7, 1), (8, 1), (8, 2), (7, 2)), 4, "wall")

    def test_the_end_of_the_battlefield_is_a_listed_wall(self):
        # The level is four cells wide, so the battlefield ends at x = 8, where the light does.
        session = arranged(dark_battle(solid=(), closed=(SHOWN_WALL,), width=4, distance_feet=20), wat=(6, 1))
        field = session.battle.grid.battlefield
        assert (field.width, field.exits) == (8, ())
        assert {"8,0:west", "8,1:west", "8,2:west", "8,3:west"} <= set(tactical_view(session).walls)
        ends = {"end": session}
        refused_alike(ends, ((6, 1), (7, 1), (8, 1)), 2, "wall")
        refused_alike(ends, ((6, 1), (7, 1), (8, 1), (9, 1)), 2, "wall")
        refused_alike(ends, ((6, 1), (7, 1), (8, 0)), 2, "cut_corner")
        refused_alike(ends, ((6, 1), (7, 0), (7, -1)), 2, "wall")
        refused_alike({"end": arranged(session, wat=(0, 3))}, ((0, 3), (0, 4)), 1, "wall")
        refused_alike({"end": arranged(session, wat=(0, 3))}, ((0, 3), (-1, 3), (-2, 3)), 1, "wall")
        refused_alike({"end": arranged(session, wat=(0, 3))}, ((0, 3), (-1, 4)), 1, "cut_corner")

    def test_a_step_into_the_dark_across_no_listed_wall_is_still_accepted_and_stopped(self, pair):
        # East past the light and south onto (8, 2), from a square the party hasn't seen. The view lists no wall
        # between (8, 1) and (8, 2), so the check accepts the path on both levels. The rock stops Wat on one, and he
        # walks the floor on the other.
        path = ((6, 1), (7, 1), (8, 1), (8, 2))
        above = {name: arranged(session, wat=(6, 1)) for name, session in pair.items()}
        for name, session in above.items():
            assert "8,2:north" not in tactical_view(session).walls
            assert answer(session.preview(MoveCombatant(character_id=WAT, path=path))) == [], name
        result, spent = walk(above["rock"], path)
        moved, blocked = moves_and_blocks(result)
        assert (moved.path, blocked.square, blocked.problem, spent) == (path[:-1], (8, 2), "blocked", 6)
        result, spent = walk(above["thin"], path)
        (moved,) = moves_and_blocks(result)
        assert (moved.path, spent) == (path, 6)
        assert above["thin"].battle.grid.positions[WAT].square == (8, 2)

    def test_a_side_the_view_lists_as_an_exit_is_judged_as_an_exit(self, battles):
        # The battlefield's flood stopped short of the cell under (18, 2), and left an exit on its north side. The
        # battlefield holds that side as a wall and as an exit, and the view lists it in both `walls` and `exits`.
        session = arranged(battles["open"], wat=(18, 1), hild=(1, 0), goblin=(11, 0))
        view = tactical_view(session)
        assert "18,2:north" in view.walls and "18,2:north" in view.exits
        assert (18, 2) in session.battle.grid.battlefield.blocked and (18, 2) not in seen_of(session)
        assert answer(session.preview(MoveCombatant(character_id=WAT, path=((18, 1), (18, 2))))) == []
        result, spent = walk(session, ((18, 1), (18, 2)))
        (blocked,) = moves_and_blocks(result)
        assert (blocked.square, blocked.problem, spent) == ((18, 2), "blocked", 2)
        assert session.battle.grid.positions[WAT].square == (18, 1)


def test_the_event_without_a_problem_is_a_creature_the_mover_could_not_see():
    event = CombatantBlockedEvent(combatant_id=WAT, square=(3, 1))
    assert event.problem == "occupied"
    assert format_message(event) == f"{WAT} is stopped by something unseen at (3, 1)."

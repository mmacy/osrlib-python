"""A group's `distance_feet` in the player view: measured on the grid in a tactical battle, from what the party sees.

In a tactical battle the encounter state's distance stays where the encounter opened, so the view measures the grid
instead, from the nearest member on the field to the nearest monster of the group that the party sees, which is every
monster on the field that isn't invisible, in the light or not. It's `None` while the party sees no monster of the group
on the field. An abstract battle and an encounter before a battle show the state's distance, which moves as the battle
runs.
"""

import pytest

from crawl_fixtures import build_party
from osrlib.core import tactical as kernel
from osrlib.core.effects import Condition
from osrlib.core.events import Visibility
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    BattleDeclaration,
    DeclareTacticalRound,
    EndTacticalTurn,
    EngageBattle,
    EnterDungeon,
    ResolveBattleRound,
    SessionMode,
    TurnParty,
)
from osrlib.crawl.dungeon import Direction, DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.session import GameSession
from test_tactical_battle import PHASES, afflict, lit, monster_ids, put, tactical_session


def dark_corridor_session(*, torch: bool, seed: int = 3, engage: bool = True) -> GameSession:
    """A tactical battle in a dark corridor with three goblins 40 feet from the party, which carries a torch or not.

    With `engage` cleared, the encounter stays open without a battle.
    """
    edges = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 20)}
    level = LevelSpec(number=1, width=20, height=1, entrance=(2, 0), edges=edges)
    adventure = Adventure(
        name="Corridor",
        town=TownSpec(name="Town", travel_turns={"crypt": 1}),
        dungeons=(DungeonSpec(id="crypt", name="Crypt", levels=(level,)),),
    )
    session = GameSession.new(build_party(), adventure, seed=seed, ruleset=PHASES)
    session.execute(EnterDungeon(dungeon_id="crypt"))
    session.execute(TurnParty(facing=Direction.EAST))
    if torch:
        lit(session)
    encounter_module.start_encounter(
        session,
        groups=[("goblin", session.spawn("goblin", 3))],
        kind="spawned",
        distance_feet=40,
        monsters_roll_surprise=False,
        party_aware=True,
        pinned_stance=ReactionResult.HOSTILE,
    )
    if engage:
        assert session.execute(EngageBattle()).accepted
        assert session.mode is SessionMode.TACTICAL
    return session


def advance(session: GameSession) -> None:
    """Declare the next round with every member holding still, or end the open round's turn."""
    tactical = session.view(Visibility.PLAYER).encounter.tactical
    result = session.execute(EndTacticalTurn() if tactical.round_open else DeclareTacticalRound())
    assert result.accepted, result.rejections


def group_distance(session: GameSession) -> int | None:
    (group,) = session.view(Visibility.PLAYER).encounter.groups
    return group.distance_feet


def distance_from_combatants(session: GameSession) -> int | None:
    """The distance from the nearest member to the nearest goblin, worked out from `TacticalView.combatants` alone."""
    combatants = session.view(Visibility.PLAYER).encounter.tactical.combatants
    members = [combatant.square for combatant in combatants if combatant.side == "party"]
    monsters = [combatant.square for combatant in combatants if combatant.side == "monsters"]
    if not members or not monsters:
        return None
    return min(kernel.distance_feet(member, monster) for member in members for monster in monsters)


class TestTheReproduction:
    def test_in_the_dark_the_distance_is_the_grid_distance_while_the_goblins_close(self):
        session = dark_corridor_session(torch=False)
        distances = []
        for _ in range(6):
            distances.append(group_distance(session))
            assert distances[-1] == distance_from_combatants(session)
            advance(session)
        # The party sees every goblin on the field, light or none (#778), so the view measures them from the start.
        assert None not in distances
        assert distances[0] > 5
        assert group_distance(session) == distance_from_combatants(session) == 5
        assert session.encounter.groups[0].distance_feet == 40

    def test_with_a_torch_the_distance_is_the_grid_distance_from_the_start_and_it_changes(self):
        session = dark_corridor_session(torch=True)
        seen = []
        for _ in range(4):
            seen.append(group_distance(session))
            assert seen[-1] == distance_from_combatants(session)
            advance(session)
        assert None not in seen
        assert seen[0] > seen[-1]
        assert session.encounter.groups[0].distance_feet == 40

    def test_the_distance_follows_a_goblin_that_moves(self):
        session = dark_corridor_session(torch=True)
        goblin = monster_ids(session)[0]
        distances = []
        for square in ((9, 0), (8, 0), (7, 0)):
            put(session, **{goblin.replace("-", "_"): square})
            distances.append(group_distance(session))
        assert distances == [20, 15, 10]


class TestALitBattle:
    def test_the_distance_agrees_with_the_combatants_the_view_lists(self):
        session = tactical_session(count=3)
        put(session, fighter=(2, 0), thief=(2, 1), cleric=(1, 3), magic_user=(0, 3))
        put(session, monster_0001=(9, 1), monster_0002=(6, 2), monster_0003=(8, 3))
        # The nearest pair is the cleric's square (1, 3) and the second goblin's (6, 2), or the fighter's and its own.
        expected = distance_from_combatants(session)
        assert expected == min(
            kernel.distance_feet(member, goblin)
            for member in ((2, 0), (2, 1), (1, 3), (0, 3))
            for goblin in ((9, 1), (6, 2), (8, 3))
        )
        assert group_distance(session) == expected
        assert group_distance(session) != session.encounter.groups[0].distance_feet

    def test_the_nearest_member_counts_not_the_first(self):
        # The fighter carries the torch, which lights 30 feet around them.
        session = tactical_session(count=1)
        put(session, fighter=(3, 1), thief=(0, 1), cleric=(0, 2), magic_user=(6, 3))
        put(session, monster_0001=(8, 3))
        assert kernel.distance_feet((3, 1), (8, 3)) > kernel.distance_feet((6, 3), (8, 3)) == 10
        assert group_distance(session) == 10

    def test_a_dead_member_is_not_measured_from(self):
        session = tactical_session(count=1)
        put(session, fighter=(4, 3), thief=(0, 1), cleric=(0, 2), magic_user=(8, 3))
        put(session, monster_0001=(9, 3))
        assert group_distance(session) == 5
        afflict(session.party.members[3], Condition.DEAD)
        assert group_distance(session) == kernel.distance_feet((4, 3), (9, 3)) == 25

    def test_a_group_with_every_monster_dead_has_no_distance(self):
        session = tactical_session(count=2)
        assert group_distance(session) is not None
        for monster_id in monster_ids(session):
            afflict(session.combatant(monster_id), Condition.DEAD)
        assert group_distance(session) is None

    def test_a_group_with_every_monster_invisible_has_no_distance(self):
        session = tactical_session(count=2)
        for monster_id in monster_ids(session):
            afflict(session.combatant(monster_id), Condition.INVISIBLE)
        assert group_distance(session) is None

    def test_a_group_with_every_monster_off_the_field_has_no_distance(self):
        session = tactical_session(count=2)
        grid = session.battle.grid
        grid.positions = {key: where for key, where in grid.positions.items() if not key.startswith("monster")}
        assert group_distance(session) is None

    def test_the_distance_to_the_monsters_still_standing_is_kept_when_one_dies(self):
        session = tactical_session(count=2)
        put(session, fighter=(3, 1), thief=(0, 1), cleric=(0, 2), magic_user=(0, 3))
        put(session, monster_0001=(5, 1), monster_0002=(8, 1))
        assert group_distance(session) == 10
        afflict(session.combatant("monster-0001"), Condition.DEAD)
        assert group_distance(session) == kernel.distance_feet((3, 1), (8, 1)) == 25

    def test_a_battle_with_no_member_on_the_field_has_no_distance(self):
        session = tactical_session(count=2)
        grid = session.battle.grid
        grid.positions = {key: where for key, where in grid.positions.items() if key.startswith("monster")}
        assert group_distance(session) is None


class TestOutsideATacticalBattle:
    def test_an_encounter_before_a_battle_shows_the_distance_it_opened_at(self):
        session = dark_corridor_session(torch=True, engage=False)
        assert session.mode is SessionMode.ENCOUNTER
        assert group_distance(session) == 40 == session.encounter.groups[0].distance_feet

    @pytest.mark.parametrize("ruleset", [Ruleset(), Ruleset(combat_mode="abstract")], ids=["default", "abstract"])
    def test_an_abstract_battle_shows_the_state_distance_as_the_goblins_close(self, ruleset):
        session = tactical_session(ruleset, field=None)
        assert session.mode is SessionMode.BATTLE
        assert session.view(Visibility.PLAYER).encounter.tactical is None
        seen = [group_distance(session)]
        for _ in range(3):
            holds = tuple(
                BattleDeclaration(character_id=member.id, action="hold") for member in session.party.living_members()
            )
            assert session.execute(ResolveBattleRound(declarations=holds)).accepted
            if session.mode is not SessionMode.BATTLE:
                break
            seen.append(group_distance(session))
            assert seen[-1] == session.encounter.groups[0].distance_feet
        assert all(isinstance(distance, int) for distance in seen)
        assert seen[0] > seen[-1] >= 5

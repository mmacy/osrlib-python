"""What the party sees in a tactical battle: every monster on the field that isn't invisible (#778, #772).

Light, infravision, and darkness hide no monster from the party on the grid. The OSE SRD's one rule of sight in combat
is that "A blind character is unable to attack", and the abstract battle accepts an attack at a group in the dark, so
every monster of a group the party meets is on the field for the players from the moment the battle opens. A monster
that walks out of the light stays there. Only invisibility takes a monster out of the players' view, until an attack
or a spell ends it.
"""

import pytest

from crawl_fixtures import build_adventure, build_party
from osrlib.core import tactical as kernel
from osrlib.core.effects import Condition, EffectDefinition, has_condition
from osrlib.core.events import AttackRolledEvent, Visibility
from osrlib.core.tables import ReactionResult
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.commands import (
    DeclareTacticalRound,
    EndTacticalTurn,
    EngageBattle,
    EnterDungeon,
    EquipItem,
    GrantItem,
    SetBattlefield,
    TacticalAction,
    TakeTacticalAction,
)
from osrlib.crawl.events import FallenStruckEvent, player_copy
from osrlib.crawl.session import GameSession
from osrlib.crawl.tactical import preview_tactical_turn
from test_tactical_attacks import armed_session, open_round, stand, until_acting
from test_tactical_battle import (
    FIGHTER,
    MAGIC_USER,
    PHASES,
    ROOM,
    afflict,
    finish_round,
    monster_ids,
    park,
    put,
    tactical_session,
)
from test_tactical_magic import HALL, magic_session
from test_tactical_unseen_ground import dark_battle


def listed(session) -> list[str]:
    """The monsters `TacticalView.combatants` lists."""
    view = session.view(Visibility.PLAYER).encounter.tactical
    return [combatant.id for combatant in view.combatants if combatant.side == "monsters"]


def group_view(session):
    (group,) = session.view(Visibility.PLAYER).encounter.groups
    return group


def invisible(session, monster_id: str) -> None:
    """Make the monster invisible with an effect, as the *invisibility* spell would."""
    session.ledger.attach(
        EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE),
        monster_id,
        clock=session.clock,
        allocator=session.allocator,
        registry=session.registry(),
    )


class TestTheBattleOpens:
    @pytest.mark.parametrize("distance_feet", [20, 30, 40, 60, 90, 120])
    def test_every_wolf_beyond_the_torch_is_on_the_field(self, distance_feet):
        # The issue's reproduction: four wolves in place of the goblin, on the dark corridor with one torch lit.
        session = dark_battle(
            unseen=False, template_id="normal_wolf", count=4, distance_feet=distance_feet, declare=False
        )
        assert listed(session) == monster_ids(session)
        assert group_view(session).distance_feet is not None

    def test_on_a_supplied_field_every_wolf_is_on_the_field(self):
        session = tactical_session(PHASES, template="normal_wolf", count=4, party_anchor=(0, 1), monster_anchor=(9, 1))
        assert len(listed(session)) == 4
        assert group_view(session).distance_feet is not None
        assert group_view(session).lit is False

    def test_the_placed_events_are_the_players(self):
        session = tactical_session(PHASES, template="normal_wolf", count=4, engage=False)
        result = session.execute(EngageBattle())
        placed = [event for event in result.events if event.code == "tactical.combatant.placed"]
        assert {event.combatant_id for event in placed} >= set(monster_ids(session))
        assert all(event.visibility is Visibility.PLAYER for event in placed)

    def test_a_monster_invisible_when_the_battle_opens_is_not_listed_until_its_attack_ends_it(self):
        session = tactical_session(PHASES, count=1, engage=False)
        goblin = monster_ids(session)[0]
        invisible(session, goblin)
        assert session.execute(EngageBattle()).accepted
        assert listed(session) == []
        assert group_view(session).distance_feet is None
        put(session, **{goblin.replace("-", "_"): (3, 1)})
        events = [*session.execute(DeclareTacticalRound()).events, *finish_round(session)]
        assert any(isinstance(event, AttackRolledEvent) and event.attacker_id == goblin for event in events)
        assert not has_condition(session.combatant(goblin), Condition.INVISIBLE)
        assert listed(session) == [goblin]


class TestDuringTheBattle:
    def test_a_monster_that_walks_out_of_the_light_stays_listed(self):
        session = armed_session(PHASES, field=ROOM.model_copy(update={"width": 30}))
        goblin = monster_ids(session)[0]
        stand(session, goblin, (5, 1))
        group = group_view(session)
        assert group.lit is True and goblin in listed(session)
        stand(session, goblin, (25, 1))
        group = group_view(session)
        assert group.lit is False
        assert listed(session) == [goblin]
        assert group.distance_feet is not None
        # Every member has the goblin in line of sight across the open room.
        assert len(group.seen_by) == len(session.party.living_members())

    def test_a_group_behind_a_wall_shows_its_conditions_with_no_member_seeing_it(self):
        session = tactical_session(PHASES, hold=True)
        park(session)
        session.battle.grid.battlefield = ROOM.model_copy(update={"walls": tuple(f"10,{y}:west" for y in range(4))})
        afflict(session.combatant(monster_ids(session)[0]), Condition.ASLEEP)
        group = group_view(session)
        assert group.seen_by == ()
        assert group.visible_conditions == ("asleep",)

    def test_a_monster_that_turns_invisible_leaves_the_list(self):
        session = armed_session(PHASES, count=2)
        hidden, shown = monster_ids(session)
        invisible(session, hidden)
        assert listed(session) == [shown]


class TestBodies:
    """The party sees every body on the field, in the light or not, and a member with reach can strike it."""

    def test_a_troll_fallen_beyond_the_light_is_listed_and_burned_by_a_thrown_flask(self):
        session = magic_session(PHASES, template="troll", count=2, field=HALL, hold=True)
        near, far = monster_ids(session)
        stand(session, near, (3, 0))
        stand(session, far, (30, 3))
        afflict(session.combatant(far), Condition.DEAD)
        torch = session.battle.grid.positions[FIGHTER].square
        assert kernel.distance_feet(torch, (30, 3)) > 30
        bodies = session.view(Visibility.PLAYER).encounter.tactical.bodies
        assert [(body.id, body.square) for body in bodies] == [(far, (30, 3))]
        assert session.execute(GrantItem(character_id=MAGIC_USER, item_id="oil_flask")).accepted
        stand(session, MAGIC_USER, (26, 3))
        open_round(session)
        until_acting(session, MAGIC_USER)
        action = TacticalAction(character_id=MAGIC_USER, action="use_item", item_id="oil_flask", targets=(far,))
        result = session.execute(TakeTacticalAction(action=action))
        assert result.accepted, result.rejections
        (blow,) = [event for event in result.events if isinstance(event, FallenStruckEvent)]
        assert blow.target_id == far and blow.visibility is Visibility.PLAYER


class TestAttackersInTheDark:
    """A party with no light that monsters attack in melee can strike back at them (#772)."""

    def dark_room(self) -> GameSession:
        session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=5, ruleset=PHASES)
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        for item_id in ("sword",):
            assert session.execute(GrantItem(character_id=FIGHTER, item_id=item_id)).accepted
            assert session.execute(EquipItem(character_id=FIGHTER, item_id=item_id)).accepted
        encounter_module.start_encounter(
            session,
            groups=[("orc", session.spawn("orc", 2))],
            kind="spawned",
            distance_feet=20,
            monsters_roll_surprise=False,
            party_aware=True,
            pinned_stance=ReactionResult.HOSTILE,
        )
        result = session.execute(SetBattlefield(battlefield=ROOM, party_anchor=(2, 1), monster_anchor=(4, 1)))
        assert result.accepted, result.rejections
        assert session.execute(EngageBattle()).accepted
        assert session.party_light()[0] is False
        return session

    def test_the_orcs_are_on_the_field_and_their_attacks_are_the_players(self):
        session = self.dark_room()
        orcs = monster_ids(session)
        assert listed(session) == orcs
        events = [*session.execute(DeclareTacticalRound()).events, *finish_round(session)]
        swings = [event for event in events if isinstance(event, AttackRolledEvent) and event.attacker_id in orcs]
        assert swings
        assert all(event.visibility is Visibility.PLAYER and player_copy(event) is not None for event in swings)

    def test_a_member_beside_an_orc_can_strike_it(self):
        session = self.dark_room()
        orc = monster_ids(session)[0]
        stand(session, FIGHTER, (5, 1))
        stand(session, orc, (6, 1))
        session.battle.monsters_hold_rounds = 1
        open_round(session)
        while FIGHTER not in session.view(Visibility.PLAYER).encounter.tactical.acting:
            assert session.execute(EndTacticalTurn()).accepted
        offered = {option.target_id for option in preview_tactical_turn(session, FIGHTER).attacks}
        assert orc in offered
        action = TacticalAction(character_id=FIGHTER, action="attack", targets=(orc,), weapon_id="sword")
        result = session.execute(TakeTacticalAction(action=action))
        assert result.accepted, result.rejections
        assert any(isinstance(event, AttackRolledEvent) and event.defender_id == orc for event in result.events)

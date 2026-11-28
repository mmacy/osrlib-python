"""Acceptance tests for the attack on a retreating defender.

The OSE SRD's Combat page says of a retreat: "This round: the retreating combatant may not attack; the opponent gains a
+2 bonus to all attacks against the retreating combatant and ignores any AC bonus due to the combatant's shield (if
applicable)." osrlib reads a monster group that runs as a retreating combatant, whether it failed morale or its living
monsters are all turned or afraid. A member who stood within 5' of the group when the round was accepted still strikes
it after it runs, with the +2.

Every member here has ability scores of 10, so an ordinary melee attack's `modifier` is 0 and an attack on a retreating
defender's is 2.
"""

import pytest

from osrlib.core.effects import ActiveCondition, Condition
from osrlib.core.events import AttackRolledEvent
from osrlib.crawl.events import GroupMovedEvent
from positions_fixtures import HILD, attacks_by, battle, named, play, strike

RETREAT_BONUS = 2


class TestAGroupThatRunsIsARetreatingDefender:
    """A group whose living monsters are all turned or afraid runs, and an attack on it gets the retreat's +2."""

    @pytest.mark.parametrize("condition", [Condition.AFRAID, Condition.TURNED], ids=["afraid", "turned"])
    def test_a_member_within_5_feet_strikes_the_running_group_with_the_bonus(self, condition):
        game = battle(distance=5)
        group = game.encounter.groups[0]
        for index, monster_id in enumerate(group.monster_ids):
            game.combatant(monster_id).conditions = (
                ActiveCondition(condition=condition, effect_id=f"effect-990{index}"),
            )
        hild = named(game, HILD[0])

        events = play(game, strike(game, hild))

        assert any(isinstance(event, GroupMovedEvent) for event in events), "precondition: the group ran"
        (attack,) = attacks_by(events, hild)
        assert isinstance(attack, AttackRolledEvent)
        assert attack.modifier == RETREAT_BONUS

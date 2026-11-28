"""A blind or weakened monster or NPC adventurer makes no melee attack and no shot.

The OSE SRD's *light* spell says "A blind creature cannot attack", and osrlib's register says a weakened creature
can't attack or cast. [`validate_attack`][osrlib.core.combat.validate_attack] refuses a party member's attack in either
state, and the session now skips a `melee` or an `npc_shoot` by such a monster or NPC adventurer too.
"""

import pytest

from osrlib.core.effects import Condition, EffectDefinition
from positions_fixtures import HILD, attach, battle, monster_attacks, play


@pytest.mark.parametrize("condition", [Condition.BLIND, Condition.WEAKENED], ids=["blind", "weakened"])
@pytest.mark.parametrize("npc_party", [False, True], ids=["goblins", "npcs"])
def test_the_other_side_makes_no_attack(condition, npc_party):
    game = battle(roster=(HILD,), distance=5, npc_party=npc_party)
    for monster_id in game.encounter.groups[0].monster_ids:
        attach(game, EffectDefinition(kind="test_state", condition=condition, permanent=True), monster_id)

    assert monster_attacks(game, play(game)) == []


def test_a_goblin_that_can_see_still_attacks():
    """The control: the same battle with no condition attached has the goblins attack."""
    game = battle(roster=(HILD,), distance=5)

    assert monster_attacks(game, play(game))

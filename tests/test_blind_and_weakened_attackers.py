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


def _breathers(events):
    """The monsters whose breath weapon resolved: a breath makes every member it catches save versus breath."""
    from osrlib.core.events import SavingThrowRolledEvent

    return [event for event in events if isinstance(event, SavingThrowRolledEvent) and event.category == "breath"]


@pytest.mark.parametrize("condition", [Condition.BLIND, Condition.WEAKENED, None], ids=["blind", "weakened", "control"])
def test_a_blind_or_weakened_dragon_doesnt_breathe(condition):
    """The *light* page says "A blind creature cannot attack", and the SRD calls breath an attack."""
    game = battle(roster=(HILD,), template_id="red_dragon", count=1, distance=30)
    dragon = game.combatant(game.encounter.groups[0].monster_ids[0])
    if condition is not None:
        attach(game, EffectDefinition(kind="test_state", condition=condition, permanent=True), dragon.id)

    events = play(game)

    if condition is None:
        assert _breathers(events) and dragon.breath_uses_today == 1
    else:
        assert _breathers(events) == [] and dragon.breath_uses_today == 0

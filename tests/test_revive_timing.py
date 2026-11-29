"""When a regenerating monster that died gets back up in a battle (#508).

The OSE SRD's troll: "Return from death: If killed (0hp), will regenerate and fight again in 2d6 rounds." osrlib
reads a `revive` roll of N as the number of the round, counted from the round the monster died, in which it fights
again. It gets up with 1 hit point at the end of the round before, when the round's effects tick. So a roll of 1 has
it up at the end of the round it died in, and it fights in the next round, and a roll of 2 has it lie dead through the
next round. The regeneration docstring said `revive` was "how many rounds the monster lies dead before it gets back
up", which a roll of 1 doesn't fit.
"""

import pytest

from osrlib.core.monsters import MonsterTemplate
from osrlib.crawl.adventure import Adventure
from osrlib.crawl.commands import SpawnMonsters
from osrlib.data import load_monsters
from positions_fixtures import HILD, OSRIC, battle, corridor, group_id, hold_monsters, named, play, strike


def hulk(revive: str) -> MonsterTemplate:
    """The built-in goblin with a fixed 1 hit point and a regeneration that revives it after `revive` rounds."""
    goblin = load_monsters().get("goblin").model_dump()
    return MonsterTemplate.model_validate(
        {
            **goblin,
            "id": "bog_hulk",
            "name": "Bog Hulk",
            "morale": 12,
            "hit_dice": {"count": 0, "fixed_hp": 1},
            "abilities": (
                {
                    "tag": "regeneration",
                    "name": "Regeneration",
                    "prose": "Gets back up.",
                    "params": {"revive": revive, "blocked_by": ("fire",)},
                },
            ),
        }
    )


ADVENTURE = Adventure.model_validate({**corridor().model_dump(), "monsters": [hulk("1d3")]})


def revive_round(game, hulk_id: str) -> int:
    """The `revive` roll, read from the effect's countdown once the effects have ticked over the hulk's body."""
    (regeneration,) = game.ledger.active_on(hulk_id, "regeneration")
    return regeneration.state["revive_at"] - game.combatant(hulk_id).last_damaged_round


def test_a_monster_fights_again_in_the_round_its_roll_names():
    seen = set()
    for first_seed in range(0, 40):
        game = battle(
            roster=(HILD, OSRIC),
            template_id="bog_hulk",
            count=1,
            distance=5,
            adventure=ADVENTURE,
            first_seed=first_seed,
        )
        # A far group keeps the battle running while the hulk is down. A skeleton never checks morale, so the hulk's
        # death, which the whole monster side checks for, can't send it away.
        assert game.execute(SpawnMonsters(template_id="skeleton", count_fixed=1, distance_feet=120)).accepted
        hold_monsters(game)
        hulk_id = game.encounter.groups[0].monster_ids[0]
        events = play(game, strike(game, named(game, HILD[0]), group=group_id(game)))
        if "combat.death.died" not in [event.code for event in events]:
            continue
        risen = any(event.code == "effects.regeneration.revived" for event in events)
        roll = 1 if risen else revive_round(game, hulk_id)
        round_number = 1
        while not risen:
            round_number += 1
            risen = any(event.code == "effects.regeneration.revived" for event in play(game))
        # Up at the end of round N - 1 after the round it died in, so it fights again in round N.
        assert round_number == roll
        assert game.combatant(hulk_id).current_hp == 1
        seen.add(roll)
        if seen == {1, 2, 3}:
            return
    pytest.fail(f"precondition: the seeds rolled only {sorted(seen)}")

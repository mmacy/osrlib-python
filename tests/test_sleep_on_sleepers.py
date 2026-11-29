"""A *sleep* leaves out creatures that are already asleep (#498).

The OSE SRD's Sleep page: "Causes creatures (except undead) to fall into a magical slumber." A creature already in
that slumber can't fall into it, so it isn't eligible, and the spell's Hit Dice go to the creatures that are awake. In
2.16.0 a second *sleep* at a group selected the sleepers again and spent its Hit Dice on them.
"""

from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import TargetsSelectedEvent
from osrlib.core.monsters import MonsterTemplate
from osrlib.crawl.adventure import Adventure
from osrlib.data import load_monsters
from positions_fixtures import HILD, WREN, battle, corridor, declare, group_id, hold_monsters, named, play


def _brute() -> dict:
    """The built-in goblin with 2 Hit Dice and morale 12, so a *sleep* takes a few and the rest stand fast."""
    goblin = load_monsters().get("goblin").model_dump()
    return MonsterTemplate.model_validate(
        {**goblin, "id": "brute", "name": "Brute", "morale": 12, "hit_dice": {**goblin["hit_dice"], "count": 2}}
    ).model_dump()


ADVENTURE = Adventure.model_validate({**corridor().model_dump(), "monsters": [_brute()]})


def brutes():
    game = battle(
        roster=(HILD, WREN),
        template_id="brute",
        count=12,
        distance=40,
        spells={WREN[0]: ("sleep", "sleep")},
        adventure=ADVENTURE,
    )
    hold_monsters(game)
    return game


def sleeping(game) -> set[str]:
    return {
        monster_id
        for monster_id in game.encounter.groups[0].monster_ids
        if has_condition(game.combatant(monster_id), Condition.ASLEEP)
    }


def test_a_second_sleep_selects_only_the_creatures_awake():
    game = brutes()
    wren = named(game, WREN[0])
    cast = declare(wren, "cast", spell_id="sleep", spell_mode="hd_budget", target_group_id=group_id(game))

    play(game, cast)
    first = sleeping(game)
    assert first and len(first) < 12, "precondition: the first sleep took some of the brutes and not all"
    events = play(game, cast)

    (selected,) = [event for event in events if isinstance(event, TargetsSelectedEvent)]
    assert selected.target_ids
    assert not set(selected.target_ids) & first
    assert sleeping(game) == first | set(selected.target_ids)


def test_the_single_target_usage_does_nothing_to_a_sleeper():
    game = brutes()
    wren = named(game, WREN[0])
    play(game, declare(wren, "cast", spell_id="sleep", spell_mode="hd_budget", target_group_id=group_id(game)))
    sleeper = sorted(sleeping(game))[0]

    events = play(game, declare(wren, "cast", spell_id="sleep", spell_mode="hd_budget", targets=(sleeper,)))

    (selected,) = [event for event in events if isinstance(event, TargetsSelectedEvent)]
    assert selected.target_ids == ()

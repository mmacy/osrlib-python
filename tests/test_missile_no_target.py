"""A party member's declared shot or throw at a group with nobody left to hit fizzles (issue 522).

A declared melee attack whose group has no living, visible monster left to strike fizzles with a
`DeclarationFizzledEvent` at `battle.melee.fizzled`. A shot, a thrown weapon, and a thrown flask in the same position
produced no event at all. They now fizzle with `battle.missile.fizzled`, with the group's id as `group_id` and
`battle.declaration.no_target` as `reason`. A thrown flask has its id as `item_id`. The member spends no ammunition and
no flask, and the round draws nothing for the fizzle. A slow missile weapon, such as a crossbow, gets the same check
when its shot comes up at the end of the round.

Each battle has Aelin's arrow kill the near group's only goblin, which has 1 hit point, before the second member's
attack comes up. A second goblin group keeps the battle going.
"""

import pytest

from osrlib.core.events import DeclarationFizzledEvent, Visibility
from osrlib.messages import format_message
from positions_fixtures import AELIN, HILD, NIM, attacks_by, declare, monsters_first, named, play, state_without_logs
from test_melee_no_target import battles, dead, near_group, weak_goblin

MISSILE_FIZZLED = "battle.missile.fizzled"
NO_TARGET = "battle.declaration.no_target"

GEAR = {"Hild": ("crossbow",)}


def _second(game, kind: str):
    """The second member's declaration at the near group: a thrown dagger, a thrown flask, or a crossbow bolt."""
    if kind == "dagger":
        return declare(named(game, "Nim"), "attack", target_group_id=near_group(game), weapon_id="dagger")
    if kind == "flask":
        return declare(named(game, "Hild"), "use_item", target_group_id=near_group(game), item_id="oil_flask")
    return declare(named(game, "Hild"), "attack", target_group_id=near_group(game), weapon_id="crossbow")


def _arrow_kills_first(kind: str, *, second: bool = True):
    """The first battle where Aelin acts before the monsters and her arrow kills the near goblin, with its events.

    With `second` off, the second member holds instead, which is the control for the draws.
    """
    from osrlib.crawl.commands import GrantItem

    for game in battles(near=30, roster=(AELIN, NIM, HILD), gear=GEAR):
        hild = named(game, "Hild")
        assert game.execute(GrantItem(character_id=hild, item_id="oil_flask", quantity=2)).accepted
        assert game.execute(GrantItem(character_id=hild, item_id="crossbow_bolts", quantity=20)).accepted
        aelin = named(game, "Aelin")
        goblin = weak_goblin(game)
        arrow = declare(aelin, "attack", target_group_id=near_group(game), weapon_id="short_bow")
        events = play(game, arrow, *((_second(game, kind),) if second else ()))
        if monsters_first(game, events) or not dead(game, goblin):
            continue
        if not any(event.defender_id == goblin for event in attacks_by(events, aelin)):
            continue
        return game, events
    raise AssertionError("precondition: no seed had Aelin's arrow kill the goblin first")


def _quantity(game, member_name: str, item_id: str) -> int:
    member = game.member(named(game, member_name))
    return sum(
        item.quantity
        for item in member.inventory.items
        if getattr(item, "template", None) and item.template.id == item_id
    )


@pytest.mark.parametrize("kind", ["dagger", "flask", "crossbow"])
def test_a_shot_or_throw_at_a_group_that_died_earlier_fizzles(kind):
    game, events = _arrow_kills_first(kind)
    actor = named(game, "Nim" if kind == "dagger" else "Hild")

    fizzles = [event for event in events if isinstance(event, DeclarationFizzledEvent) and event.actor_id == actor]
    assert [(event.code, event.reason, event.group_id) for event in fizzles] == [
        (MISSILE_FIZZLED, NO_TARGET, near_group(game))
    ]
    fizzle = fizzles[0]
    assert fizzle.visibility is Visibility.PLAYER
    assert fizzle.item_id == ("oil_flask" if kind == "flask" else None)
    assert attacks_by(events, actor) == []
    assert format_message(fizzle)


def test_a_fizzled_throw_or_shot_spends_nothing_and_draws_nothing():
    """The flask and the crossbow bolts stay, and the round draws what it draws when the members hold."""
    for kind in ("flask", "crossbow"):
        game, _ = _arrow_kills_first(kind)
        control, _ = _arrow_kills_first(kind, second=False)
        assert game.master_seed == control.master_seed

        assert _quantity(game, "Hild", "oil_flask") == _quantity(control, "Hild", "oil_flask") == 2
        assert _quantity(game, "Hild", "crossbow_bolts") == _quantity(control, "Hild", "crossbow_bolts")
        assert state_without_logs(game)["run"]["rng_streams"] == state_without_logs(control)["run"]["rng_streams"]


def test_a_throw_at_a_group_that_ran_past_the_weapons_long_range_fizzles():
    """Nim's dagger reaches 30'. The goblins run to 85' before the missile step, so the throw fizzles."""
    from positions_fixtures import battle, group_id, round_, seeds

    for seed in seeds(roster=(NIM, HILD), count=2, distance=25):
        game = battle(roster=(NIM, HILD), count=2, distance=25, first_seed=seed)
        game.encounter.groups[0].fleeing = True
        nim = named(game, "Nim")
        result = round_(game, declare(nim, "attack", target_group_id=group_id(game), weapon_id="dagger"))
        events = list(result.events)
        if not monsters_first(game, events) or game.encounter is None:
            continue
        assert game.encounter.groups[0].distance_feet > 30
        fizzles = [event for event in events if isinstance(event, DeclarationFizzledEvent) and event.actor_id == nim]
        assert [(event.code, event.reason) for event in fizzles] == [(MISSILE_FIZZLED, "combat.attack.out_of_range")]
        assert attacks_by(events, nim) == []
        return
    raise AssertionError("precondition: no seed had the goblins act first")


def _nims_shot_after_the_arrow(prepare):
    """The first battle where Aelin's arrow kills the near goblin before Nim's shot, after `prepare(game, nim)`.

    `prepare` returns the weapon id Nim shoots with, or None for the dagger. Returns the session, Nim's id, and the
    round's events.
    """
    for game in battles(near=30, roster=(AELIN, NIM, HILD)):
        nim = named(game, "Nim")
        weapon = prepare(game, nim) or "dagger"
        aelin = named(game, "Aelin")
        goblin = weak_goblin(game)
        arrow = declare(aelin, "attack", target_group_id=near_group(game), weapon_id="short_bow")
        shot = declare(nim, "attack", target_group_id=near_group(game), weapon_id=weapon)
        events = play(game, arrow, shot)
        if monsters_first(game, events) or not dead(game, goblin):
            continue
        if not any(event.defender_id == goblin for event in attacks_by(events, aelin)):
            continue
        return game, nim, events
    raise AssertionError("precondition: no seed had Aelin's arrow kill the goblin first")


def _fizzles_of(events, actor: str) -> list[tuple[str, str]]:
    return [
        (event.code, event.reason)
        for event in events
        if isinstance(event, DeclarationFizzledEvent) and event.actor_id == actor
    ]


def test_a_magic_sling_whose_shot_fizzles_stays_unidentified(monkeypatch):
    """The fizzled shot makes no attack roll, and only an attack roll identifies an enchanted weapon."""
    import positions_fixtures
    from osrlib.crawl.commands import GrantItem

    monkeypatch.setitem(positions_fixtures.WEAPONS, "Nim", ("sling_plus_1",))

    def stones(game, nim):
        assert game.execute(GrantItem(character_id=nim, item_id="sling_stones", quantity=20)).accepted
        sling = next(item for item in game.member(nim).inventory.wielded if getattr(item, "template_id", None))
        assert sling.template_id == "sling_plus_1" and not sling.identified
        return sling.instance_id

    game, nim, events = _nims_shot_after_the_arrow(stones)

    assert _fizzles_of(events, nim) == [(MISSILE_FIZZLED, NO_TARGET)]
    assert not next(
        item for item in game.member(nim).inventory.wielded if getattr(item, "template_id", None)
    ).identified


def test_a_fizzled_shot_ends_hiding_and_keeps_invisibility():
    """As a melee fizzle does, the shot ends the thief's attempt to hide. It isn't an attack, so invisibility stays."""
    from osrlib.core.effects import Condition, EffectDefinition, has_condition
    from positions_fixtures import attach

    invisible = EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE, permanent=True)

    def hidden_and_invisible(game, nim):
        game.battle.hiding[nim] = True
        attach(game, invisible, nim)

    game, nim, events = _nims_shot_after_the_arrow(hidden_and_invisible)

    assert _fizzles_of(events, nim) == [(MISSILE_FIZZLED, NO_TARGET)]
    assert nim not in game.battle.hiding
    assert has_condition(game.member(nim), Condition.INVISIBLE)


def test_a_shot_at_a_group_that_ran_out_of_the_battle_fizzles_with_unknown_group():
    """The near goblins run from 110' past 120', where a group leaves the battle, before Aelin's arrow comes up."""
    for game in battles(near=110, roster=(AELIN, HILD)):
        game.encounter.groups[0].fleeing = True
        aelin = named(game, "Aelin")
        arrow = declare(aelin, "attack", target_group_id=near_group(game), weapon_id="short_bow")
        events = play(game, arrow)
        if not monsters_first(game, events) or not game.encounter.groups[0].fled:
            continue
        fizzles = [event for event in events if isinstance(event, DeclarationFizzledEvent) and event.actor_id == aelin]
        assert [(event.code, event.reason, event.group_id) for event in fizzles] == [
            (MISSILE_FIZZLED, "battle.declaration.unknown_group", near_group(game))
        ]
        assert attacks_by(events, aelin) == []
        return
    raise AssertionError("precondition: no seed had the goblins run out of the battle first")


# A slow shot can't fizzle for range in play. The crossbow is the only slow missile weapon, and its long range of 240'
# is past the 120' at which a running group leaves the battle, so a group that runs out of the crossbow's range has
# already left, and the shot fizzles with `battle.declaration.unknown_group` instead.

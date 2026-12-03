"""A staff's charged strike lands on the monster its declaration names (#595).

Since #498 an `attack` can name the monster its blow lands on. A staff of striking is "Used as a magical melee weapon",
so its charged strike honours a named monster by the melee rules: the monster must be living, visible, and in its
group's front rank, and when it's gone by the time the strike comes up, the strike goes to the first living, visible
monster of the front rank. In 2.17.0 the strike ignored `targets` and hit the group's first monster.
"""

import positions_fixtures
from osrlib.core.effects import Condition, EffectDefinition, kill
from positions_fixtures import (
    HILD,
    TAM,
    attach,
    attacks_by,
    battle,
    declare,
    group_id,
    hold_monsters,
    named,
    play,
    refused,
)


def staff_battle(monkeypatch):
    monkeypatch.setitem(positions_fixtures.WEAPONS, TAM[0], ("staff_of_striking",))
    game = battle(roster=(TAM, HILD), count=4, distance=5, light=True)
    hold_monsters(game)
    tam = named(game, TAM[0])
    (staff,) = game.member(tam).inventory.wielded
    # The refusals below are an identified staff's. An unidentified one does nothing instead (#635).
    staff.identified = True
    return game, tam, staff, list(game.encounter.groups[0].monster_ids)


def strike(game, tam, staff, monster_id):
    return declare(tam, "use_item", item_id=staff.instance_id, target_group_id=group_id(game), targets=(monster_id,))


def test_the_strike_lands_on_the_named_monster(monkeypatch):
    game, tam, staff, (_, second, *_) = staff_battle(monkeypatch)

    (blow,) = attacks_by(play(game, strike(game, tam, staff, second)), tam)

    assert blow.defender_id == second


def test_a_monster_behind_the_front_rank_is_refused(monkeypatch):
    game, tam, staff, (_, _, third, _) = staff_battle(monkeypatch)

    assert refused(game, strike(game, tam, staff, third)) == [
        ("battle.declaration.unknown_target", {"character": tam, "target": third, "reason": "out_of_reach"})
    ]


def test_an_invisible_monster_is_refused(monkeypatch):
    game, tam, staff, (_, second, *_) = staff_battle(monkeypatch)
    attach(game, EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE, permanent=True), second)

    assert refused(game, strike(game, tam, staff, second)) == [
        ("battle.declaration.invisible_target", {"target": second, "character": tam})
    ]


def test_a_fallen_monster_is_refused(monkeypatch):
    """A charged strike is a blow at a living foe, so it can't be spent on a body."""
    game, tam, staff, (first, *_) = staff_battle(monkeypatch)
    kill(game.combatant(first))

    assert refused(game, strike(game, tam, staff, first)) == [
        ("battle.declaration.unknown_target", {"character": tam, "target": first, "reason": "fallen"})
    ]

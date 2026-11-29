"""A battle's player view shows a group's conditions only while a member can see the group (#594).

`EncounterGroupView.visible_conditions` and `condition_counts` state what the players can see of a group. In a battle a
member sees a group when it's lit or within the member's infravision, as `seen_by` reports. A group nobody can see
shows no conditions, as `EncounterMemberView.helpless` is False there. Outside a battle there's no sight model, and the
fields are as they were. In 2.17.0 a group in the dark 40' away showed that a goblin was asleep.
"""

from osrlib.core.effects import Condition, EffectDefinition
from osrlib.core.events import Visibility
from positions_fixtures import AELIN, HILD, OSRIC, attach, battle, hold_monsters

ASLEEP = EffectDefinition(kind="sleep", condition=Condition.ASLEEP, permanent=True)
INVISIBLE = EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE, permanent=True)


def world(*, asleep: bool, roster=(HILD, OSRIC), distance: int = 40, light: bool = False, engage: bool = True):
    game = battle(roster=roster, count=3, distance=distance, light=light, engage=engage)
    hold_monsters(game)
    if asleep:
        attach(game, ASLEEP, game.encounter.groups[0].monster_ids[0])
    return game


def group_view(game):
    return game.view(Visibility.PLAYER).encounter.groups[0]


def test_an_unseen_group_shows_the_same_whether_or_not_a_goblin_sleeps():
    asleep, awake = world(asleep=True), world(asleep=False)
    assert group_view(asleep).seen_by == (), "precondition: nobody sees the goblins in the dark"

    assert asleep.view(Visibility.PLAYER) == awake.view(Visibility.PLAYER)
    assert (group_view(asleep).visible_conditions, dict(group_view(asleep).condition_counts)) == ((), {})


def test_a_lit_group_shows_its_conditions():
    game = world(asleep=True, distance=20, light=True)
    assert group_view(game).seen_by, "precondition: the torch lights the goblins"

    assert group_view(game).visible_conditions == ("asleep",)
    assert dict(group_view(game).condition_counts) == {"asleep": 1}


def test_a_group_within_infravision_shows_its_conditions():
    """Aelin, an elf, sees 60' in the dark, so the goblins 40' away are seen without a light."""
    game = world(asleep=True, roster=(AELIN, HILD))
    assert group_view(game).seen_by, "precondition: the elf's infravision reaches the goblins"

    assert group_view(game).visible_conditions == ("asleep",)


def test_a_seen_group_shows_an_invisible_member():
    """The players can tell that a seen group has an invisible member, as before."""
    game = world(asleep=False, distance=20, light=True)
    attach(game, INVISIBLE, game.encounter.groups[0].monster_ids[1])

    assert group_view(game).visible_conditions == ("invisible",)


def test_outside_a_battle_the_conditions_are_shown_as_before():
    game = world(asleep=True, engage=False)

    assert group_view(game).visible_conditions == ("asleep",)

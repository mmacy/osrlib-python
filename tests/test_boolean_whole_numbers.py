"""A boolean isn't a whole number, so a param that play reads as one refuses `true` when it loads."""

import pytest
from pydantic import ValidationError

from osrlib.core.classes import ClassAbility
from osrlib.core.effects import EffectDefinition
from osrlib.core.monsters import MonsterAbility


@pytest.mark.parametrize(
    "build",
    [
        lambda: MonsterAbility(tag="initiative", name="Initiative", prose="", params={"second_attack_modifier": True}),
        lambda: MonsterAbility(tag="energy_drain", name="Energy drain", prose="", params={"levels": False}),
        lambda: EffectDefinition(kind="infravision", params={"range_feet": True}),
        lambda: EffectDefinition(kind="haste", params={"attacks_multiplier": True}),
        lambda: ClassAbility(tag="infravision", name="Infravision", prose="", params={"range_feet": True}),
        lambda: ClassAbility(tag="back_stab", name="Back-stab", prose="", params={"damage_multiplier": False}),
    ],
    ids=[
        "monster-initiative",
        "monster-energy-drain",
        "effect-infravision",
        "effect-haste",
        "class-infravision",
        "class-back-stab",
    ],
)
def test_a_boolean_whole_number_is_refused(build):
    with pytest.raises(ValidationError, match="has to be a whole number"):
        build()


def test_a_whole_number_as_a_string_still_loads():
    assert ClassAbility(tag="infravision", name="Infravision", prose="", params={"range_feet": "60"})
    assert EffectDefinition(kind="infravision", params={"range_feet": "60"})
    assert MonsterAbility(tag="initiative", name="Initiative", prose="", params={"modifier": "-1"})

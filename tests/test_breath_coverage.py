"""A breath weapon whose area covers nobody doesn't stall the monster (issue 429).

A battle sizes an area breath from its shape: a sphere by its `radius_feet`, a cube by its `side_feet`, a cone by its
`length_feet`, and any other shape, such as a line or a cloud, by its `length_feet`, then its `side_feet`, then its
`diameter_feet`. A breath whose shape gives an extent below 1 foot covered nobody, and a monster with one chose to
breathe every round, counted no use, hit nobody, and never attacked. Such a breath is now refused when the template
is built, so an adventure or a save that bundles the monster is refused when it loads. A breath that hits one target
needs no size.

The policy also passes over a breath that would reach nobody when the monster acts. That's a breath that hits one
target when every member of the first row toward the group is invisible: the monster takes its next action instead.
"""

import pytest
from pydantic import ValidationError

import positions_fixtures as pf
from osrlib.core.effects import Condition, EffectDefinition
from osrlib.core.monsters import MonsterTemplate, _area_extent_feet
from osrlib.crawl.adventure import Adventure
from osrlib.crawl.battle import MonsterAction, ScriptedPolicy
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.data import load_monsters
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game
from test_ability_params import _adventure_document, _document, _hero

SIZELESS = [
    {"shape": "cloud", "length_feet": None, "width_feet": 40},
    {"shape": "line", "length_feet": 0},
    {"shape": "cone", "length_feet": None},
    {"shape": "sphere", "radius_feet": 0},
    {"shape": "cube", "side_feet": -10},
]


@pytest.mark.parametrize(
    "patch", SIZELESS, ids=["cloud_width_only", "line_0", "cone_no_length", "sphere_0", "cube_-10"]
)
def test_an_area_breath_with_no_size_is_refused_when_the_template_is_built(patch):
    document = _document(load_monsters().get("red_dragon"), "breath_weapon", patch)

    with pytest.raises(ValidationError, match="the breath_weapon params can't be played") as refused:
        MonsterTemplate.model_validate(document)
    assert "covers nobody" in str(refused.value)


def test_a_single_target_breath_needs_no_size():
    template = MonsterTemplate.model_validate(_document(load_monsters().get("hellhound_3"), "breath_weapon", {}))
    assert template.ability("breath_weapon") is not None


def test_every_built_in_area_breath_has_a_size():
    for template in load_monsters().monsters:
        ability = template.ability("breath_weapon")
        if ability is None or ability.params.get("targeting") == "single":
            continue
        assert _area_extent_feet(str(ability.params.get("shape", "cone")), ability.params) >= 1, template.id


def test_a_save_that_bundles_a_monster_with_a_sizeless_breath_is_refused_by_load_game():
    good = _document(load_monsters().get("red_dragon"), "breath_weapon", {"shape": "cloud", "length_feet": 40})
    adventure = Adventure.model_validate(_adventure_document(good))
    document = save_game(GameSession.new(Party(members=[_hero(3)]), adventure, seed=1))
    swapped = 0

    def swap(node):
        nonlocal swapped
        if isinstance(node, dict):
            if node.get("tag") == "breath_weapon" and node.get("params", {}).get("shape") == "cloud":
                node["params"].pop("length_feet")
                node["params"]["width_feet"] = 40
                swapped += 1
            for value in node.values():
                swap(value)
        elif isinstance(node, list):
            for value in node:
                swap(value)

    swap(document)
    assert swapped
    with pytest.raises(ContentValidationError):
        load_game(document)


class Logged:
    def __init__(self) -> None:
        self.default = ScriptedPolicy()
        self.chosen: list[MonsterAction] = []

    def choose(self, session, group, stream):
        actions = self.default.choose(session, group, stream)
        self.chosen.extend(actions)
        return actions


def test_a_hellhound_doesnt_choose_its_breath_when_the_first_row_is_invisible():
    """Hild and Osric, the first rank, are invisible, and the hellhounds close on Wren behind them instead."""
    invisible = EffectDefinition(kind="invisibility", condition=Condition.INVISIBLE, permanent=True)
    rounds = 0
    for seed in pf.seeds(roster=(pf.HILD, pf.OSRIC, pf.WREN), template_id="hellhound_3", count=2, distance=40):
        game = pf.battle(
            roster=(pf.HILD, pf.OSRIC, pf.WREN), template_id="hellhound_3", count=2, distance=40, first_seed=seed
        )
        for name in ("Hild", "Osric"):
            pf.attach(game, invisible, pf.named(game, name))
        policy = Logged()
        game.action_policies[pf.group_id(game)] = policy

        pf.play(game)

        assert policy.chosen and not any(action.kind == "breath" for action in policy.chosen), seed
        rounds += 1
        if rounds == 4:
            return

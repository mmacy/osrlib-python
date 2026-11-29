"""Monsters' missile attacks: their range, their supply, the default policy's shot, and its resolution (issue #492).

The OSE SRD gives a missile attack in the stat block of a few built-in monsters: the giants' boulders, the cyclops's
rock, the manticore's tail spikes, the spitting cobra's spit, and the cave locust's spit. Each entry states one limit,
such as "Boulder throwing: Up to 200’", and no short, medium, and long bands. osrlib reads that as an attack possible
up to the limit, with no range bonus or penalty.
"""

import json
import re
from pathlib import Path

import pytest

from osrlib.core.monsters import MissileSupply, MonsterAttack, spawn_monster
from osrlib.core.rng import RngStreams
from osrlib.data import load_monsters
from osrlib.persistence import load_game

SRD = Path(__file__).resolve().parents[1] / "srd"
SAVE_2_16_0 = Path(__file__).parent / "saves" / "manticore_battle_2.16.0.json"
"""A battle against two manticores at 60', saved by osrlib 2.16.0 before the first round."""

# Template id, routine index, the SRD page, and the line of that page that gives the attack's range.
RANGED = [
    ("cloud_giant", 1, "Giant.md", "## Cloud Giant", r"Boulder throwing:\*\* Up to (\d+)’"),
    ("fire_giant", 1, "Giant.md", "## Fire Giant", r"Boulder throwing:\*\* Up to (\d+)’"),
    ("frost_giant", 1, "Giant.md", "## Frost Giant", r"Boulder throwing:\*\* Up to (\d+)’"),
    ("stone_giant", 1, "Giant.md", "## Stone Giant", r"Boulder throwing:\*\* Up to (\d+)’"),
    ("cyclops", 1, "Cyclops.md", None, r"Rock throwing:\*\* Up to (\d+)’"),
    ("manticore", 1, "Manticore.md", None, r"Tail spikes:\*\* (\d+)’ range"),
    ("spitting_cobra", 0, "Snake.md", "## Spitting Cobra", r"Blinding spit:\*\* Range: (\d+)’"),
    ("cave_locust", 2, "Cave_Locust.md", None, r"Spit:\*\* Used defensively\. (\d+)’ range"),
]


def _srd_range(page: str, heading: str | None, pattern: str) -> int:
    text = (SRD / page).read_text(encoding="utf-8")
    if heading is not None:
        text = text[text.index(heading) :]
        following = re.search(r"(?m)^## ", text[len(heading) :])
        if following is not None:
            text = text[: len(heading) + following.start()]
    match = re.search(pattern, text)
    assert match is not None, f"precondition: {page} gives the range"
    return int(match[1])


class TestTheData:
    @pytest.mark.parametrize(("template_id", "index", "page", "heading", "pattern"), RANGED)
    def test_each_ranged_attack_reaches_as_far_as_its_srd_entry_says(self, template_id, index, page, heading, pattern):
        routine = load_monsters().get(template_id).attacks[index]
        assert [attack.range_feet for attack in routine.attacks] == [_srd_range(page, heading, pattern)]

    def test_no_other_attack_has_a_range(self):
        ranged = {(template_id, index) for template_id, index, *_ in RANGED}
        others = [
            (template.id, index)
            for template in load_monsters().monsters
            for index, routine in enumerate(template.attacks)
            if any(attack.range_feet is not None for attack in routine.attacks) and (template.id, index) not in ranged
        ]
        assert others == []

    def test_the_white_apes_thrown_rock_has_no_range_because_its_entry_gives_none(self):
        ape = load_monsters().get("ape_white")
        assert ape.attacks[1].attacks[0].name == "thrown rock"
        assert ape.attacks[1].attacks[0].range_feet is None
        assert "range" not in (SRD / "Ape%2C_White.md").read_text(encoding="utf-8").lower()

    def test_only_the_manticores_spikes_are_small_missiles(self):
        small = [
            (template.id, attack.name)
            for template in load_monsters().monsters
            for routine in template.attacks
            for attack in routine.attacks
            if attack.small_missile
        ]
        assert small == [("manticore", "tail spike")]

    def test_a_range_is_bounded(self):
        with pytest.raises(ValueError):
            MonsterAttack(name="rock", damage="1d6", range_feet=0)
        with pytest.raises(ValueError):
            MonsterAttack(name="rock", damage="1d6", range_feet=1001)

    def test_a_small_missile_needs_a_range(self):
        with pytest.raises(ValueError):
            MonsterAttack(name="spike", damage="1d6", small_missile=True)


class TestTheSupply:
    def test_the_manticores_spikes_have_the_supply_its_entry_gives(self):
        text = (SRD / "Manticore.md").read_text(encoding="utf-8")
        match = re.search(r"(\d+) in total; (\d+) regrow each day", text)
        assert match is not None
        supply = load_monsters().get("manticore").attacks[1].attacks[0].supply
        assert supply == MissileSupply(total=int(match[1]), regrows_per_day=int(match[2]))

    def test_no_other_attack_has_a_supply(self):
        supplied = [
            template.id
            for template in load_monsters().monsters
            for routine in template.attacks
            for attack in routine.attacks
            if attack.supply is not None
        ]
        assert supplied == ["manticore"]

    def test_a_supply_needs_a_range(self):
        with pytest.raises(ValueError):
            MonsterAttack(name="spike", damage="1d6", supply=MissileSupply(total=4))

    def test_a_template_gives_a_supply_to_one_attack_at_most(self):
        manticore = load_monsters().get("manticore")
        spikes = manticore.attacks[1]
        with pytest.raises(ValueError):
            manticore.model_validate({**manticore.model_dump(), "attacks": [spikes.model_dump(), spikes.model_dump()]})

    def test_a_spawned_manticore_has_spent_nothing(self):
        manticore = spawn_monster(load_monsters().get("manticore"), id="m-1", stream=RngStreams(1).get("spawn"))
        assert (manticore.missiles_spent, manticore.missiles_day) == (0, 0)

    def test_spending_more_than_the_supply_is_refused(self):
        manticore = spawn_monster(load_monsters().get("manticore"), id="m-1", stream=RngStreams(1).get("spawn"))
        with pytest.raises(ValueError):
            manticore.missiles_spent = 25
        goblin = spawn_monster(load_monsters().get("goblin"), id="g-1", stream=RngStreams(1).get("spawn"))
        with pytest.raises(ValueError):
            goblin.missiles_spent = 1

    def test_a_save_from_2_16_0_loads_with_nothing_spent(self):
        game = load_game(json.loads(SAVE_2_16_0.read_text(encoding="utf-8")))
        manticores = [monster for monster in game.monsters.values() if monster.template.id == "manticore"]
        assert manticores
        for manticore in manticores:
            assert (manticore.missiles_spent, manticore.missiles_day) == (0, 0)
            # The save carries the template it was spawned from, so the 2.16.0 manticore keeps its spikes unranged.
            assert manticore.template.attacks[1].attacks[0].range_feet is None

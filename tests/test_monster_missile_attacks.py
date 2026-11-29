"""Monsters' missile attacks: their range, their supply, the default policy's shot, and its resolution (issue #492).

The OSE SRD gives a missile attack in the stat block of a few built-in monsters: the giants' boulders, the cyclops's
rock, the manticore's tail spikes, the spitting cobra's spit, and the cave locust's spit. Each entry states one limit,
such as "Boulder throwing: Up to 200’", and no short, medium, and long bands. osrlib reads that as an attack possible
up to the limit, with no range bonus or penalty.
"""

import re
from pathlib import Path

import pytest

from osrlib.core.monsters import MonsterAttack
from osrlib.data import load_monsters

SRD = Path(__file__).resolve().parents[1] / "srd"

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

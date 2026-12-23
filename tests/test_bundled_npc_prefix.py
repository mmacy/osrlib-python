"""A bundled monster's id can't start with `npc:`, which names an NPC adventurer in defeat records (#812)."""

import pytest

from osrlib.core.monsters import MonsterTemplate
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError


def adventure(monster_id: str) -> Adventure:
    impostor = MonsterTemplate.model_validate({**load_monsters().get("goblin").model_dump(), "id": monster_id})
    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
    return Adventure(
        name="A", town=TownSpec(name="T"), dungeons=(DungeonSpec(id="d", levels=(level,)),), monsters=(impostor,)
    )


@pytest.mark.parametrize("monster_id", ["npc:fighter", "npc:bard", "npc:"])
def test_a_bundled_monster_with_the_npc_prefix_is_refused(monster_id):
    with pytest.raises(ContentValidationError, match="an id that starts with 'npc:' names an NPC adventurer"):
        validate_adventure(adventure(monster_id), load_monsters(), load_equipment())


def test_a_bundled_monster_with_npc_elsewhere_in_its_id_is_accepted():
    validate_adventure(adventure("the_npc:fighter"), load_monsters(), load_equipment())

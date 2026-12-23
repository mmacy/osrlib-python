"""A `MonsterDefeatedPattern` can name an NPC adventurer as `npc:<class_id>` (#807)."""

import pytest

from crawl_fixtures import build_party
from osrlib.core.effects import ActiveCondition, Condition
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import EndEncounter, EnterDungeon, SetFlag, SpawnNpcParty
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.crawl.events import MonsterDefeatedEvent
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import MonsterDefeatedPattern, TriggerSpec
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError


def adventure(template_id: str) -> Adventure:
    level = LevelSpec(number=1, width=8, height=1, entrance=(0, 0))
    trigger = TriggerSpec(
        id="rivals-beaten",
        when=MonsterDefeatedPattern(template_id=template_id),
        consequences=(SetFlag(key="rivals", value=True),),
    )
    return Adventure(
        name="A", town=TownSpec(name="T"), dungeons=(DungeonSpec(id="d", levels=(level,)),), triggers=(trigger,)
    )


def test_validation_accepts_each_npc_class():
    for class_id in ("cleric", "dwarf", "elf", "fighter", "halfling", "magic_user", "thief"):
        validate_adventure(adventure(f"npc:{class_id}"), load_monsters(), load_equipment())


def defeat_a_band(watched: str) -> tuple[GameSession, set[str]]:
    """Spawn a band of NPC adventurers, kill them all, and end the encounter, watching for `watched`."""
    session = GameSession.new(build_party(), adventure(watched), seed=3)
    session.register_listener(Interpreter(session))
    session.execute(EnterDungeon(dungeon_id="d"))
    session.execute(SpawnNpcParty(party_kind="basic", count_fixed=6, distance_feet=30))
    for member in session.npcs.values():
        member.current_hp = 0
        member.conditions = (ActiveCondition(condition=Condition.DEAD, effect_id=None),)
    result = session.execute(EndEncounter(outcome="departed"))
    assert result.accepted
    return session, {event.template_id for event in result.events if isinstance(event, MonsterDefeatedEvent)}


def test_a_defeated_npc_adventurer_fires_the_trigger():
    # The same seed rolls the same band, so the first run names the classes and the second watches for one of them.
    _, defeated = defeat_a_band("npc:fighter")
    watched = sorted(defeated)[0]
    assert watched.startswith("npc:")
    session, _ = defeat_a_band(watched)
    assert session.flags.get("rivals") is True


def test_an_npc_class_that_doesnt_exist_is_still_refused():
    with pytest.raises(ContentValidationError, match="unknown monster 'npc:bard'"):
        validate_adventure(adventure("npc:bard"), load_monsters(), load_equipment())

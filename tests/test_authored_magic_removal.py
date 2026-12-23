"""An authored `RemoveItem` with `@carrier` takes a magic item named by its catalog id (#896)."""

from crawl_fixtures import build_party
from osrlib.core.items import MagicItemInstance
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import EnterDungeon, GrantItem, RemoveItem
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.crawl.events import NoteRecordedEvent
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import CARRIER_SELECTOR, DungeonEnteredPattern, TriggerSpec
from osrlib.data import load_equipment, load_monsters

RING = "ring_of_protection"


def play(*consequences, setup=()) -> GameSession:
    """Run a trigger's consequences as the party enters the dungeon, after the `setup` commands."""
    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
    trigger = TriggerSpec(id="ring", when=DungeonEnteredPattern(dungeon_id="d"), consequences=consequences)
    adventure = Adventure(
        name="A",
        town=TownSpec(name="T"),
        dungeons=(DungeonSpec(id="d", levels=(level,)),),
        triggers=(trigger,),
    )
    validate_adventure(adventure, load_monsters(), load_equipment())
    session = GameSession.new(build_party(), adventure, seed=5)
    session.register_listener(Interpreter(session))
    for command in setup:
        assert session.execute(command).accepted
    assert session.execute(EnterDungeon(dungeon_id="d")).accepted
    return session


def rings(session: GameSession, position: int) -> list[MagicItemInstance]:
    return [
        instance
        for instance in session.party.members[position].inventory.all_instances()
        if isinstance(instance, MagicItemInstance) and instance.template_id == RING
    ]


def notes(session: GameSession) -> list[str]:
    return [event.text for event in session.event_log if isinstance(event, NoteRecordedEvent)]


def test_a_granted_ring_can_be_taken_back():
    session = play(
        GrantItem(character_id="@first", item_id=RING), RemoveItem(character_id=CARRIER_SELECTOR, item_id=RING)
    )
    assert rings(session, 0) == []
    assert notes(session) == []


def test_the_first_carrier_in_marching_order_loses_the_pack_copy_first():
    from osrlib.crawl.commands import EquipItem

    session = play(
        RemoveItem(character_id=CARRIER_SELECTOR, item_id=RING),
        setup=(
            GrantItem(character_id="character-0003", item_id=RING),
            GrantItem(character_id="character-0002", item_id=RING, quantity=2),
            EquipItem(character_id="character-0002", item_id="magic-item-0002"),
        ),
    )
    # character-0002 carries magic-item-0002, equipped, and magic-item-0003, in the pack.
    assert [instance.instance_id for instance in rings(session, 1)] == ["magic-item-0002"]
    assert [instance.instance_id for instance in rings(session, 2)] == ["magic-item-0001"]
    removals = [command for command in session.command_log if isinstance(command, RemoveItem)]
    assert [(command.character_id, command.item_id) for command in removals] == [("character-0002", "magic-item-0003")]


def test_an_equipped_ring_comes_off_when_it_is_the_only_one():
    from osrlib.crawl.commands import EquipItem

    session = play(
        RemoveItem(character_id=CARRIER_SELECTOR, item_id=RING),
        setup=(
            GrantItem(character_id="character-0001", item_id=RING),
            EquipItem(character_id="character-0001", item_id="magic-item-0001"),
        ),
    )
    assert rings(session, 0) == []


def test_a_removal_nobody_can_satisfy_is_dropped_with_a_note():
    session = play(RemoveItem(character_id=CARRIER_SELECTOR, item_id=RING))
    assert notes(session) == [
        "trigger ring: consequence 0 (remove_item) dropped (no living member carries it for @carrier)"
    ]


def test_a_quantity_above_1_takes_nothing():
    session = play(
        GrantItem(character_id="@first", item_id=RING, quantity=2),
        RemoveItem(character_id=CARRIER_SELECTOR, item_id=RING, quantity=2),
    )
    assert len(rings(session, 0)) == 2

"""The default lines name items as the players know them, and a destroyed item has its id (#395).

Each player item event names its items in `item_names`, so `format_message` words them from the names, not from
catalog and instance ids. Items under one name make one part with its count. A valuable with a name of its own takes
its phrase. An event recorded before the events named items keeps the line of ids it had.
"""

from osrlib.core.combat import COMBAT_STREAM, DamageSource, destroy_equipment
from osrlib.core.items import Coins, MagicItemInstance
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.commands import GrantItem, PurchaseEquipment
from osrlib.crawl.events import (
    CurseRevealedEvent,
    ItemAcquiredEvent,
    ItemConsumedEvent,
    ItemsDroppedEvent,
    ItemsLeftBehindEvent,
    ItemUsedEvent,
    LootDroppedEvent,
    TreasureSoldEvent,
    parse_any_event,
)
from osrlib.messages import format_message
from test_event_codes_and_quantities import LEAD, acquired, session


def test_one_item_and_several():
    one = ItemAcquiredEvent(
        character_id=LEAD,
        item_ids=("torch",),
        item_quantities={"torch": 1},
        item_names={"torch": "torch"},
        item_names_plural={"torch": "torches"},
    )
    assert format_message(one) == f"{LEAD} acquires a torch."
    several = ItemAcquiredEvent(
        character_id=LEAD,
        item_ids=("torch", "magic-item-0003", "valuable-0001", "valuable-0002", "valuable-0007"),
        item_quantities={"torch": 6, "magic-item-0003": 1, "valuable-0001": 1, "valuable-0002": 1, "valuable-0007": 1},
        item_names={
            "torch": "torch",
            "magic-item-0003": "potion",
            "valuable-0001": "gem",
            "valuable-0002": "gem",
            "valuable-0007": "piece of jewellery",
        },
        item_names_plural={
            "torch": "torches",
            "magic-item-0003": "potions",
            "valuable-0001": "gems",
            "valuable-0002": "gems",
            "valuable-0007": "pieces of jewellery",
        },
        valuable_names={"valuable-0007": "Prior's chain of office"},
        valuable_phrases={"valuable-0007": "the Prior's chain of office"},
        coins=Coins(gp=3),
    )
    assert format_message(several) == (
        f"{LEAD} acquires 6 torches, a potion, 2 gems, the Prior's chain of office, and 3 gp in coin."
    )


def test_a_count_of_one_takes_an_article_unless_its_name_is_capitalised():
    gear = ItemAcquiredEvent(
        character_id=LEAD,
        item_ids=("iron_spikes", "torch", "valuable-0001", "valuable-0002"),
        item_quantities={"iron_spikes": 1, "torch": 1, "valuable-0001": 1, "valuable-0002": 1},
        item_names={
            "iron_spikes": "iron spike",
            "torch": "torch",
            "valuable-0001": "piece of jewellery",
            "valuable-0002": "piece of jewellery",
        },
        item_names_plural={
            "iron_spikes": "iron spikes",
            "torch": "torches",
            "valuable-0001": "pieces of jewellery",
            "valuable-0002": "pieces of jewellery",
        },
        valuable_names={"valuable-0002": "Prior's chain of office"},
        valuable_phrases={"valuable-0002": "the Prior's chain of office"},
    )
    assert format_message(gear) == (
        f"{LEAD} acquires an iron spike, a torch, a piece of jewellery, and the Prior's chain of office."
    )


def test_the_left_behind_line_agrees_with_several_items():
    left = ItemsLeftBehindEvent(
        character_id=LEAD,
        item_ids=("torch", "torch", "iron_spikes"),
        item_names={"torch": "torch", "iron_spikes": "iron spike"},
        item_names_plural={"torch": "torches", "iron_spikes": "iron spikes"},
    )
    assert format_message(left) == "The party cannot carry it all and leaves 2 torches and an iron spike behind."


def test_a_capitalised_name_stands_alone():
    keys = ItemAcquiredEvent(
        character_id=LEAD,
        item_ids=("brass_key", "toll_token"),
        item_names={"brass_key": "Brass key", "toll_token": "Ferryman's token"},
        item_names_plural={"brass_key": "Brass keys", "toll_token": "Ferryman's tokens"},
    )
    assert format_message(keys) == f"{LEAD} acquires Brass key and Ferryman's token."


OLD_PURCHASE = {
    "code": "exploration.item.acquired",
    "visibility": "player",
    "event_type": "item_acquired",
    "character_id": LEAD,
    "item_ids": ["torch", "torch", "sword"],
    "coins_gp_value": 0,
    "coins": {"pp": 0, "gp": 0, "ep": 0, "sp": 0, "cp": 0},
    "origin": "purchase",
    "item_names": {"torch": "torch", "sword": "sword"},
    "item_names_plural": {"torch": "torches", "sword": "swords"},
    "valuable_names": {},
    "valuable_phrases": {},
}
"""A purchase of two lots of torches and a sword, as osrlib 2.18.0 wrote it: one id for each lot, no unit counts."""


def test_an_old_purchase_names_its_lots_without_a_number():
    """A 2.18.0 purchase lists `torch` once per lot of six, so its line can't count the torches."""
    event = parse_any_event(OLD_PURCHASE)
    assert format_message(event) == f"{LEAD} acquires torches and sword."
    one_lot = parse_any_event({**OLD_PURCHASE, "item_ids": ["torch"]})
    assert format_message(one_lot) == f"{LEAD} acquires torch."


def test_a_new_purchase_counts_its_units():
    game = session()
    event = acquired(game.execute(PurchaseEquipment(character_id=LEAD, item_ids=("torch", "torch", "sword"))))
    assert format_message(event) == f"{LEAD} acquires 12 torches and a sword."


def test_a_single_item_whose_name_starts_with_a_number_keeps_its_name_alone():
    rope = {"item_names": {"rope": "50' coil of rope"}, "item_names_plural": {"rope": "50' coils of rope"}}
    assert format_message(ItemsDroppedEvent(character_id=LEAD, item_ids=("rope",), **rope)) == (
        f"{LEAD} drops 50' coil of rope."
    )
    assert format_message(ItemsDroppedEvent(character_id=LEAD, item_ids=("rope", "rope"), **rope)) == (
        f"{LEAD} drops 2 50' coils of rope."
    )


def test_a_purchase_of_one_lot_of_torches_reads_as_six():
    from osrlib.crawl.commands import PurchaseEquipment

    game = session()
    event = acquired(game.execute(PurchaseEquipment(character_id=LEAD, item_ids=("torch",))))
    assert format_message(event) == f"{LEAD} acquires 6 torches."


def test_an_unidentified_item_keeps_its_masked_name():
    game = session()
    event = acquired(game.execute(GrantItem(character_id=LEAD, item_id="potion_of_healing")))
    assert format_message(event) == f"{LEAD} acquires a potion."
    assert "healing" not in format_message(event)


def test_an_event_from_an_older_log_keeps_its_line_of_ids():
    record = {
        "event_type": "item_acquired",
        "code": "exploration.item.acquired",
        "visibility": "player",
        "character_id": LEAD,
        "item_ids": ["brass_key", "toll_token"],
    }
    assert format_message(parse_any_event(record)) == f"{LEAD} acquires brass_key and toll_token."


def test_the_other_item_lines_name_their_items():
    names = {"item_names": {"iron_spikes": "iron spike"}, "item_names_plural": {"iron_spikes": "iron spikes"}}
    consumed = ItemConsumedEvent(character_id=LEAD, item_id="iron_spikes", **names)
    assert format_message(consumed) == f"{LEAD} uses up the iron spike."
    dropped = ItemsDroppedEvent(character_id=LEAD, item_ids=("iron_spikes",) * 3, **names)
    assert format_message(dropped) == f"{LEAD} drops 3 iron spikes."
    loot = LootDroppedEvent(item_ids=("iron_spikes",), **names)
    assert format_message(loot) == "The fallen leave behind an iron spike."
    sold = TreasureSoldEvent(
        character_id=LEAD,
        instance_ids=("valuable-0001", "valuable-0002"),
        gp_value=100,
        item_names={"valuable-0001": "gem", "valuable-0002": "gem"},
        item_names_plural={"valuable-0001": "gems", "valuable-0002": "gems"},
    )
    assert format_message(sold) == f"{LEAD} sells 2 gems for 100 gp."
    drunk = ItemUsedEvent(
        code="items.potion.drunk",
        character_id=LEAD,
        instance_id="magic-item-0003",
        item_names={"magic-item-0003": "potion of healing"},
    )
    assert format_message(drunk) == f"{LEAD} drinks the potion of healing."


def test_the_curse_line_names_the_item():
    event = CurseRevealedEvent(
        character_id=LEAD,
        instance_id="magic-item-0001",
        template_id="ring_of_weakness",
        item_names={"magic-item-0001": "ring of weakness"},
    )
    assert format_message(event) == f"The ring of weakness reveals its curse, and {LEAD} cannot be rid of it."
    older = CurseRevealedEvent(character_id=LEAD, instance_id="magic-item-0001", template_id="ring_of_weakness")
    assert format_message(older) == (
        f"magic-item-0001 reveals its curse (ring_of_weakness), and {LEAD} cannot be rid of it."
    )


def test_destroyed_equipment_has_ids_and_the_names_the_other_events_use():
    game = session()
    game.execute(GrantItem(character_id=LEAD, item_id="torch", quantity=6))
    hild = game.member(LEAD)
    hild.inventory.items.append(MagicItemInstance(instance_id="magic-item-0099", template_id="sword_plus_1"))
    breath = DamageSource(element="fire", kind="breath", destructive=True)
    rules = Ruleset(magic_item_death_save=False)
    (event,) = destroy_equipment(hild, source=breath, ruleset=rules, stream=RngStreams(3).get(COMBAT_STREAM))
    torches = event.destroyed_item_ids.count("torch")
    assert torches >= 6
    assert "magic-item-0099" in event.destroyed_item_ids
    assert event.destroyed_item_names["magic-item-0099"] == "sword with a faint aura"
    assert event.destroyed_item_names_plural["torch"] == "torches"
    assert "a sword with a faint aura" in event.item_names, "the older field keeps its values"
    line = format_message(event)
    assert f"{torches} torches" in line and "and a sword with a faint aura" in line


def test_a_destroyed_event_from_an_older_log_keeps_its_line():
    record = {
        "event_type": "equipment_destroyed",
        "code": "combat.equipment.destroyed",
        "visibility": "player",
        "target_id": LEAD,
        "item_names": ["Torches (6)", "a sword with a faint aura"],
    }
    event = parse_any_event(record)
    assert event.destroyed_item_ids == ()
    assert format_message(event) == f"{LEAD}'s equipment is destroyed: Torches (6) and a sword with a faint aura."

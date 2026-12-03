"""A purchase of a mundane item the member already carries adds to that stack (issue #413).

A give, a take, and a referee's grant already fold a mundane item into a like stack in the pack. A purchase does the
same, whether the item comes from an earlier purchase, a grant, or the same command. The event and the purse are
unchanged by the merge.
"""

from crawl_fixtures import build_adventure, build_party
from osrlib.core.items import Coins, ItemInstance
from osrlib.crawl.commands import EquipItem, GrantCoins, GrantItem, PurchaseEquipment
from osrlib.crawl.events import ItemAcquiredEvent
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game, save_game

LEAD = "character-0001"


def _session() -> GameSession:
    game = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=7)
    assert game.execute(GrantCoins(character_id=LEAD, coins=Coins(gp=100))).accepted
    return game


def _stacks(game: GameSession, item_id: str) -> list[int]:
    return [
        item.quantity
        for item in game.member(LEAD).inventory.items
        if isinstance(item, ItemInstance) and item.template.id == item_id
    ]


def test_a_second_purchase_adds_to_the_first_stack():
    game = _session()
    before = sum(_stacks(game, "torch"))
    for _ in range(3):
        assert game.execute(PurchaseEquipment(character_id=LEAD, item_ids=("torch",))).accepted
    assert _stacks(game, "torch") == [before + 18]


def test_one_purchase_that_names_an_item_twice_leaves_one_stack():
    game = _session()
    torches = sum(_stacks(game, "torch"))
    gp = game.member(LEAD).inventory.purse.gp
    result = game.execute(PurchaseEquipment(character_id=LEAD, item_ids=("torch", "torch", "sword", "sword")))
    assert result.accepted
    (event,) = [event for event in result.events if isinstance(event, ItemAcquiredEvent)]
    assert event.item_ids == ("torch", "torch", "sword", "sword")
    assert dict(event.item_quantities) == {"torch": 12, "sword": 2}
    assert len(_stacks(game, "torch")) == 1 and sum(_stacks(game, "torch")) == torches + 12
    assert _stacks(game, "sword") == [2]
    assert game.member(LEAD).inventory.purse.gp == gp - 2 - 2 * 10


def test_a_purchase_adds_to_a_granted_stack():
    game = _session()
    assert game.execute(GrantItem(character_id=LEAD, item_id="iron_spikes", quantity=4)).accepted
    granted = _stacks(game, "iron_spikes")
    assert len(granted) == 1
    assert game.execute(PurchaseEquipment(character_id=LEAD, item_ids=("iron_spikes",))).accepted
    assert len(_stacks(game, "iron_spikes")) == 1 and _stacks(game, "iron_spikes")[0] > granted[0]


def test_a_wielded_item_stays_apart_from_a_bought_one():
    """The merge reads the pack, as a give's does, so a bought sword joins no sword in the member's hand."""
    game = _session()
    assert game.execute(PurchaseEquipment(character_id=LEAD, item_ids=("dagger",))).accepted
    assert game.execute(EquipItem(character_id=LEAD, item_id="dagger")).accepted
    wielded = [item for item in game.member(LEAD).inventory.wielded if item.template.id == "dagger"]
    assert game.execute(PurchaseEquipment(character_id=LEAD, item_ids=("dagger", "dagger"))).accepted
    assert [item for item in game.member(LEAD).inventory.wielded if item.template.id == "dagger"] == wielded
    assert _stacks(game, "dagger") == [2]


def test_the_merged_stack_saves_and_loads():
    game = _session()
    for _ in range(2):
        assert game.execute(PurchaseEquipment(character_id=LEAD, item_ids=("torch",))).accepted
    loaded = load_game(save_game(game))
    assert _stacks(loaded, "torch") == _stacks(game, "torch")
    assert len(_stacks(loaded, "torch")) == 1

"""An identified item's inventory entry says whether it's cursed and, apart from that, whether the curse holds (#296).

`cursed` is the item's own fact, so a cursed shield -2 stays `cursed` after *remove curse* frees its bearer. `stuck`
says whether the curse holds the bearer now, which is when the session refuses to let the item go with
`items.curse.stuck`. An unidentified item's entry has neither key.
"""

from crawl_fixtures import build_party
from osrlib.core.events import Visibility
from osrlib.core.items import Coins
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    EquipItem,
    GrantCoins,
    GrantItem,
    IdentifyItem,
    PurchaseHealing,
    UnequipItem,
)
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.crawl.events import ItemAcquiredEvent
from osrlib.crawl.session import GameSession

FIGHTER = "character-0001"


def town() -> GameSession:
    """The stock party in a town with a temple, with gold for *remove curse* in the fighter's purse."""
    level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    temple = TownSpec(name="Startingdale", services=("temple",), travel_turns={"crypt": 1})
    game = GameSession.new(build_party(), Adventure(name="A", town=temple, dungeons=(crypt,)), seed=5)
    assert game.execute(GrantCoins(character_id=FIGHTER, coins=Coins(gp=1000))).accepted
    return game


def worn(game: GameSession, item_id: str) -> str:
    """Grant the item to the fighter, equip it, and return its instance id."""
    granted = game.execute(GrantItem(character_id=FIGHTER, item_id=item_id))
    (instance_id,) = next(event.item_ids for event in granted.events if isinstance(event, ItemAcquiredEvent))
    assert game.execute(EquipItem(character_id=FIGHTER, item_id=instance_id)).accepted
    return instance_id


def entry(game: GameSession, instance_id: str) -> dict:
    """The item's entry in the fighter's inventory in the player view."""
    (sheet,) = [member for member in game.view(Visibility.PLAYER).party if member.id == FIGHTER]
    inventory = sheet.inventory
    entries = [*inventory["items"], inventory["shield"], inventory["worn_armour"], *inventory["rings"]]
    (found,) = [item for item in entries if isinstance(item, dict) and item.get("instance_id") == instance_id]
    return found


def curse_keys(game: GameSession, instance_id: str) -> dict:
    found = entry(game, instance_id)
    return {key: found[key] for key in ("cursed", "stuck") if key in found}


def test_an_unidentified_cursed_item_has_neither_key():
    game = town()
    shield = worn(game, "cursed_shield_minus_2")
    assert entry(game, shield)["identified"] is False
    assert curse_keys(game, shield) == {}


def test_an_identified_cursed_item_is_cursed_and_stuck_until_remove_curse_frees_its_bearer():
    game = town()
    shield = worn(game, "cursed_shield_minus_2")
    assert game.execute(IdentifyItem(character_id=FIGHTER, item_id=shield)).accepted
    assert curse_keys(game, shield) == {"cursed": True, "stuck": True}
    refused = game.execute(UnequipItem(character_id=FIGHTER, item_id=shield))
    assert [rejection.code for rejection in refused.rejections] == ["items.curse.stuck"]

    lifted = game.execute(PurchaseHealing(character_id=FIGHTER, service="remove_curse"))
    assert lifted.accepted, [rejection.code for rejection in lifted.rejections]

    assert entry(game, shield)["name"] == "Cursed Shield -2"
    assert curse_keys(game, shield) == {"cursed": True, "stuck": False}
    assert game.execute(UnequipItem(character_id=FIGHTER, item_id=shield)).accepted
    assert curse_keys(game, shield) == {"cursed": True, "stuck": False}


def test_an_identified_item_without_a_curse_is_neither():
    game = town()
    shield = worn(game, "shield_plus_1")
    assert game.execute(IdentifyItem(character_id=FIGHTER, item_id=shield)).accepted
    assert curse_keys(game, shield) == {"cursed": False, "stuck": False}

"""A referee's `GrantCoins` or `RemoveCoins` that names no coins is refused when it runs (#606).

In 2.17.0 each was accepted with an event that named nothing. The refusal is made when the command runs, not in the
model, so an adventure document that holds a zero-coin grant still loads, and the interpreter drops the refused
consequence with a note, as it drops any refused consequence.
"""

import json

import pytest

from crawl_fixtures import build_adventure, build_party
from osrlib.core.items import Coins
from osrlib.crawl.commands import EnterDungeon, GrantCoins, RemoveCoins
from osrlib.crawl.session import GameSession
from osrlib.persistence import save_game

LEAD = "character-0001"


def game() -> GameSession:
    session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=5)
    session.member(LEAD).inventory.purse.gp = 10
    return session


@pytest.mark.parametrize(
    "command", [GrantCoins(character_id=LEAD, coins=Coins()), RemoveCoins(character_id=LEAD, coins=Coins())]
)
def test_a_coin_command_with_no_coins_is_refused_and_changes_nothing(command):
    session = game()
    before = json.dumps(save_game(session), sort_keys=True)
    result = session.execute(command)
    assert [(rejection.code, dict(rejection.params)) for rejection in result.rejections] == [
        ("items.coins.nothing_named", {"character": LEAD})
    ]
    assert json.dumps(save_game(session), sort_keys=True) == before


def test_an_empty_grant_to_the_ground_names_no_character_in_the_refusal():
    session = game()
    assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
    (refusal,) = session.execute(GrantCoins(coins=Coins())).rejections
    assert refusal.code == "items.coins.nothing_named" and refusal.params == {}


def test_the_member_check_comes_first():
    result = game().execute(GrantCoins(character_id="character-0099", coins=Coins()))
    assert [rejection.code for rejection in result.rejections] == ["session.command.unknown_member"]


def test_a_payment_by_value_and_real_coins_are_unaffected():
    session = game()
    assert session.execute(RemoveCoins(character_id=LEAD, value_cp=100)).accepted
    assert session.execute(GrantCoins(character_id=LEAD, coins=Coins(cp=1))).accepted
    assert session.execute(RemoveCoins(character_id=LEAD, coins=Coins(cp=1))).accepted

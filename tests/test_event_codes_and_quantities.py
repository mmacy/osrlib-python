"""A game's end has a cause a program can match on, and an acquisition says how many units arrived (#252).

`GameOverEvent.reason` is an English phrase, and `ItemAcquiredEvent.item_ids` lists a granted or looted item once per
unit but a purchased one once per lot. Neither field can change within the schema version, so each event gains a field
beside it: `cause`, which an event from an older log gets from its `reason` when it's read, and `item_quantities`,
which counts units the same way for every command.
"""

from crawl_fixtures import build_adventure, build_party
from osrlib.core.items import Coins
from osrlib.crawl.commands import GrantCoins, GrantItem, PurchaseEquipment
from osrlib.crawl.events import GameOverEvent, ItemAcquiredEvent, parse_any_event
from osrlib.crawl.session import GameSession
from osrlib.messages import format_message
from test_add_member import new_session, wipe

LEAD = "character-0001"


def acquired(result) -> ItemAcquiredEvent:
    (event,) = [event for event in result.events if isinstance(event, ItemAcquiredEvent)]
    return event


def test_a_wiped_party_s_game_over_has_its_cause():
    session = new_session()
    wipe(session)
    (event,) = [entry for entry in session.event_log if isinstance(entry, GameOverEvent)]
    assert (event.cause, event.reason) == ("party_fallen", "the party has fallen")
    assert format_message(event) == "The game is over: the party has fallen."


def test_a_game_over_from_an_older_log_gets_its_cause_from_the_reason():
    record = {"event_type": "game_over", "code": "session.game_over", "visibility": "player"}
    event = parse_any_event({**record, "reason": "the party has fallen"})
    assert event.cause == "party_fallen"
    assert parse_any_event(event.model_dump(mode="json")) == event
    stranger = parse_any_event({**record, "reason": "a referee's ruling"})
    assert stranger.cause is None
    assert format_message(stranger) == "The game is over: a referee's ruling."


def session() -> GameSession:
    game = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=7)
    assert game.execute(GrantCoins(character_id=LEAD, coins=Coins(gp=50))).accepted
    return game


def test_a_purchase_and_a_grant_of_six_torches_count_six_units():
    game = session()
    bought = acquired(game.execute(PurchaseEquipment(character_id=LEAD, item_ids=("torch", "torch", "sword"))))
    granted = acquired(game.execute(GrantItem(character_id=LEAD, item_id="torch", quantity=6)))
    assert bought.item_ids == ("torch", "torch", "sword"), "a purchase lists each lot, as 2.18.0 did"
    assert dict(bought.item_quantities) == {"torch": 12, "sword": 1}
    assert granted.item_ids == ("torch",) * 6, "a grant lists each unit, as 2.18.0 did"
    assert dict(granted.item_quantities) == {"torch": 6}


def test_a_granted_magic_item_is_one_unit_of_its_own_id():
    game = session()
    event = acquired(game.execute(GrantItem(character_id=LEAD, item_id="potion_of_healing", quantity=2)))
    assert dict(event.item_quantities) == dict.fromkeys(event.item_ids, 1)
    assert len(event.item_ids) == 2


def test_coins_alone_have_no_quantities():
    game = session()
    event = acquired(game.execute(GrantCoins(character_id=LEAD, coins=Coins(sp=3))))
    assert dict(event.item_quantities) == {}


def test_an_acquisition_from_an_older_log_parses_with_no_quantities():
    record = {
        "event_type": "item_acquired",
        "code": "exploration.item.acquired",
        "visibility": "player",
        "character_id": LEAD,
        "item_ids": ["torch"],
    }
    assert dict(parse_any_event(record).item_quantities) == {}

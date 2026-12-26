"""The referee's `RemoveCoins` by value: a price in copper paid from any coins, with change (#493)."""

import json

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_adventure, build_party
from osrlib.core.character import party_to_document
from osrlib.core.items import Coins, MagicItemInstance
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.commands import EnterDungeon, GrantCoins, GrantItem, RemoveCoins, SetFlag
from osrlib.crawl.events import ItemIdentifiedEvent, ItemsRemovedEvent
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import DungeonEnteredPattern, TriggerSpec
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game, session_state

FIGHTER = "character-0001"


def _session(*, adventure=None, **purse: int) -> GameSession:
    session = GameSession.new(build_party(), adventure or build_adventure(wandering_chance=0), seed=5)
    if purse:
        assert session.execute(GrantCoins(character_id=FIGHTER, coins=Coins(**purse))).accepted
    return session


def _purse(session) -> dict[str, int]:
    return session.member(FIGHTER).inventory.purse.model_dump()


def _removed(result) -> ItemsRemovedEvent:
    (event,) = [event for event in result.events if isinstance(event, ItemsRemovedEvent)]
    return event


class TestPaysByValue:
    def test_a_member_with_gold_pays_a_toll_in_silver_and_gets_change(self):
        session = _session(gp=10)
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        result = session.execute(RemoveCoins(character_id=FIGHTER, value_cp=50))
        assert result.accepted
        event = _removed(result)
        assert (event.coins, event.change, event.coins_gp_value) == (Coins(gp=1), Coins(ep=1), 1)
        assert _purse(session) == {"pp": 0, "gp": 9, "ep": 1, "sp": 0, "cp": 0}
        assert format_message(event) == "character-0001 gives up 1 gp in coin and gets 1 ep back in change."

    def test_the_smallest_coins_go_first(self):
        session = _session(gp=1, sp=10, cp=3)
        event = _removed(session.execute(RemoveCoins(character_id=FIGHTER, value_cp=43)))
        assert (event.coins, event.change) == (Coins(sp=4, cp=3), Coins())
        assert _purse(session) == {"pp": 0, "gp": 1, "ep": 0, "sp": 6, "cp": 0}
        assert format_message(event) == "character-0001 gives up 4 sp and 3 cp in coin."

    def test_the_value_paid_is_exactly_the_price(self):
        for purse in ({"pp": 3}, {"gp": 2, "sp": 5}, {"ep": 7, "cp": 9}, {"pp": 1, "gp": 1, "ep": 1, "sp": 1, "cp": 1}):
            for price in (1, 9, 50, 99, 101, 155):
                session = _session(**purse)
                before = session.member(FIGHTER).inventory.purse.value_cp
                if before < price:
                    continue
                event = _removed(session.execute(RemoveCoins(character_id=FIGHTER, value_cp=price)))
                assert event.coins.value_cp - event.change.value_cp == price
                assert session.member(FIGHTER).inventory.purse.value_cp == before - price

    def test_the_whole_purse_pays_its_whole_value(self):
        session = _session(pp=1, ep=1, cp=2)
        assert session.execute(RemoveCoins(character_id=FIGHTER, value_cp=552)).accepted
        assert session.member(FIGHTER).inventory.purse.value_cp == 0

    def test_named_coins_still_pay_exactly_and_make_no_change(self):
        session = _session(gp=10)
        refused = session.execute(RemoveCoins(character_id=FIGHTER, coins=Coins(sp=5)))
        assert [(rejection.code, dict(rejection.params)) for rejection in refused.rejections] == [
            ("items.coins.insufficient", {"character": FIGHTER, "coin": "sp"})
        ]
        event = _removed(session.execute(RemoveCoins(character_id=FIGHTER, coins=Coins(gp=2))))
        assert (event.coins, event.change) == (Coins(gp=2), Coins())


class TestRefusals:
    def test_a_purse_worth_less_than_the_price_is_refused_and_nothing_changes(self):
        session = _session(sp=4, cp=9)
        before = save_game(session)
        result = session.execute(RemoveCoins(character_id=FIGHTER, value_cp=50))
        assert [(rejection.code, dict(rejection.params)) for rejection in result.rejections] == [
            ("items.coins.insufficient_value", {"character": FIGHTER, "value_cp": 50})
        ]
        assert save_game(session) == before

    def test_an_unknown_member_is_refused(self):
        session = _session(gp=1)
        result = session.execute(RemoveCoins(character_id="character-0099", value_cp=1))
        assert result.rejections[0].code == "session.command.unknown_member"

    @pytest.mark.parametrize(
        "fields",
        [
            {},
            {"coins": Coins(gp=1), "value_cp": 100},
            {"value_cp": 0},
            {"value_cp": -5},
            {"value_cp": 100_000_001},
        ],
    )
    def test_the_command_takes_exactly_one_bounded_price(self, fields):
        with pytest.raises(ValidationError):
            RemoveCoins(character_id=FIGHTER, **fields)

    def test_the_largest_price_is_accepted_by_the_model(self):
        assert RemoveCoins(character_id=FIGHTER, value_cp=100_000_000).value_cp == 100_000_000


class TestAuthoredToll:
    def test_a_trigger_takes_a_toll_by_value_from_the_first_member(self):
        toll = TriggerSpec(
            id="toll",
            when=DungeonEnteredPattern(dungeon_id="delve"),
            consequences=(RemoveCoins(character_id="@first", value_cp=50), SetFlag(key="paid", value=True)),
        )
        adventure = build_adventure(wandering_chance=0).model_copy(update={"triggers": (toll,)})
        session = _session(adventure=adventure, gp=10)
        session.register_listener(Interpreter(session))
        result = session.execute(EnterDungeon(dungeon_id="delve"))
        assert _removed(result).change == Coins(ep=1)
        assert session.flags["paid"] is True
        logged = [command for command in session.command_log if isinstance(command, RemoveCoins)]
        assert [(command.character_id, command.value_cp, command.source) for command in logged] == [
            (FIGHTER, 50, "trigger:toll")
        ]


class TestChangeAndTheBagOfHolding:
    def test_change_that_takes_the_treasure_past_600_coins_identifies_the_bag(self):
        session = _session(pp=600)
        assert session.execute(GrantItem(character_id=FIGHTER, item_id="bag_of_holding")).accepted
        bag = session.member(FIGHTER).inventory.items[-1]
        assert isinstance(bag, MagicItemInstance)
        assert not bag.identified
        result = session.execute(RemoveCoins(character_id=FIGHTER, value_cp=1))
        event = _removed(result)
        assert (event.coins, event.change) == (Coins(pp=1), Coins(gp=4, ep=1, sp=4, cp=9))
        assert session.member(FIGHTER).inventory.purse.total_coins == 617
        identified = [event.instance_id for event in result.events if isinstance(event, ItemIdentifiedEvent)]
        assert identified == [bag.instance_id]
        assert isinstance(result.events[-1], ItemIdentifiedEvent)


class TestPersistence:
    def test_a_payment_by_value_saves_loads_and_replays(self):
        session = _session(gp=10)
        session.execute(RemoveCoins(character_id=FIGHTER, value_cp=50))
        saved = save_game(session)
        loaded = load_game(saved)
        assert loaded.member(FIGHTER).inventory.purse == session.member(FIGHTER).inventory.purse
        last = loaded.event_log[-1]
        assert isinstance(last, ItemsRemovedEvent)
        assert last.change == Coins(ep=1)
        replayed = replay_game(
            5,
            party_to_document(build_party().members),
            build_adventure(wandering_chance=0),
            Ruleset(),
            list(session.command_log),
        )
        assert session_state(replayed) == session_state(session)

    def test_a_save_from_2_16_0_with_a_removal_of_named_coins_loads(self):
        """A 2.16.0 save has no `value_cp` on the command and no `change` on the event."""
        session = _session(gp=10)
        session.execute(RemoveCoins(character_id=FIGHTER, coins=Coins(gp=3)))
        document = json.loads(json.dumps(save_game(session)))
        removals = [
            entry for entry in document["payload"]["run"]["command_log"] if entry["command_type"] == "remove_coins"
        ]
        events = [entry for entry in document["payload"]["run"]["event_log"] if entry["event_type"] == "items_removed"]
        assert len(removals) == len(events) == 1
        del removals[0]["value_cp"]
        del events[0]["change"]
        loaded = load_game(document)
        assert loaded.command_log[-1] == RemoveCoins(character_id=FIGHTER, coins=Coins(gp=3))
        last = loaded.event_log[-1]
        assert isinstance(last, ItemsRemovedEvent)
        assert last.change == Coins()
        assert loaded.member(FIGHTER).inventory.purse.gp == 7

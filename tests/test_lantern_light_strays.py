"""Lantern lights that a lantern no longer holds, and every way a lantern leaves a member (#564).

A save from osrlib 2.17.0 can hold a lantern light on a member who no longer carries the lantern, because 2.17.0 left
the light on the member a lantern left. Such a light burns on its holder until it runs out, never moves or goes out
with another item, and never stops the member lighting a lantern they really carry. A lantern that leaves a member by
any other way than a hand-over or a drop takes its light out with it, with an `exploration.light.extinguished` event.
"""

import json
from pathlib import Path

import positions_fixtures as pf
from osrlib.core.effects import kill
from osrlib.core.events import Visibility
from osrlib.crawl.commands import (
    DropItems,
    GiveItems,
    GrantItem,
    LightSource,
    RemoveItem,
    RemoveMember,
    TakeItems,
)
from osrlib.crawl.events import ItemsGivenEvent, ItemsTakenEvent, LightEvent
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game, save_game

SAVE = Path(__file__).parent / "saves" / "lantern_lights_without_lanterns_2.17.0.json"
"""Wren lit one lantern twice and handed it to Hild, who lit it again: two lights on Wren with no lantern, written by
2.17.0."""


def lantern_lights(game: GameSession, member_id: str) -> list:
    return [
        effect
        for effect in game.ledger.active_on(member_id, "light")
        if effect.definition.params.get("source") == "lantern"
    ]


def light_codes(result) -> list[str]:
    return [event.code for event in result.events if isinstance(event, LightEvent)]


def grant(game: GameSession, member_id: str, *items: str) -> None:
    for item in items:
        assert game.execute(GrantItem(character_id=member_id, item_id=item)).accepted


def lit(game: GameSession, member_id: str) -> None:
    result = game.execute(LightSource(character_id=member_id, item_id="lantern", until_lit=True))
    assert result.accepted, result.rejections
    assert "exploration.light.lit" in light_codes(result), "precondition: the lantern lit"


class TestAnOldSave:
    def game(self) -> GameSession:
        return load_game(json.loads(SAVE.read_text()))

    def test_the_lights_without_a_lantern_stay_and_light_the_party(self):
        game = self.game()
        names = {member.name: member.id for member in game.party.members}
        assert len(lantern_lights(game, names["Wren"])) == 2
        assert game.party_light()[0]

    def test_a_give_or_a_drop_of_something_else_leaves_them_alone(self):
        game = self.game()
        names = {member.name: member.id for member in game.party.members}
        wren, nim = names["Wren"], names["Nim"]
        before = [effect.effect_id for effect in lantern_lights(game, wren)]
        given = game.execute(GiveItems(character_id=wren, recipient_id=nim, item_ids=("dagger",)))
        assert given.accepted and light_codes(given) == []
        given_event = next(event for event in given.events if isinstance(event, ItemsGivenEvent))
        assert given_event.lit_item_ids == ()
        dropped = game.execute(DropItems(character_id=nim, item_ids=("dagger",)))
        assert dropped.accepted and light_codes(dropped) == []
        assert [effect.effect_id for effect in lantern_lights(game, wren)] == before
        assert lantern_lights(game, nim) == []

    def test_a_lantern_the_member_really_carries_can_still_be_lit(self):
        game = self.game()
        wren = next(member.id for member in game.party.members if member.name == "Wren")
        grant(game, wren, "lantern", "oil_flask")
        lit(game, wren)
        assert len(lantern_lights(game, wren)) == 3

    def test_the_marks_survive_a_save(self):
        game = self.game()
        assert load_game(save_game(game)).ledger.effects == game.ledger.effects


class TestOtherWaysOut:
    def test_a_referees_removal_of_a_burning_lantern_puts_its_light_out(self):
        game = pf.session(1)
        wren, hild = pf.named(game, "Wren"), pf.named(game, "Hild")
        grant(game, wren, "lantern", "oil_flask", "tinder_box", "dagger")
        lit(game, wren)
        result = game.execute(RemoveItem(character_id=wren, item_id="lantern"))
        assert light_codes(result) == ["exploration.light.extinguished"]
        assert lantern_lights(game, wren) == []
        assert game.execute(GiveItems(character_id=wren, recipient_id=hild, item_ids=("dagger",))).accepted
        grant(game, hild, "lantern", "oil_flask", "tinder_box")
        lit(game, hild)

    def test_a_removal_of_the_unlit_spare_keeps_the_light(self):
        game = pf.session(1)
        wren = pf.named(game, "Wren")
        grant(game, wren, "lantern", "oil_flask", "tinder_box", "lantern")
        lit(game, wren)
        result = game.execute(RemoveItem(character_id=wren, item_id="lantern"))
        assert light_codes(result) == []
        assert len(lantern_lights(game, wren)) == 1


class TestWhichLanternGoes:
    def two_lanterns_one_burning(self) -> tuple[GameSession, str, str]:
        game = pf.session(2)
        wren, hild = pf.named(game, "Wren"), pf.named(game, "Hild")
        grant(game, wren, "lantern", "oil_flask", "tinder_box", "lantern")
        lit(game, wren)
        return game, wren, hild

    def test_a_giver_hands_over_the_unlit_spare_first(self):
        game, wren, hild = self.two_lanterns_one_burning()
        result = game.execute(GiveItems(character_id=wren, recipient_id=hild, item_ids=("lantern",)))
        assert next(event for event in result.events if isinstance(event, ItemsGivenEvent)).lit_item_ids == ()
        assert (len(lantern_lights(game, wren)), len(lantern_lights(game, hild))) == (1, 0)

    def test_a_dropper_drops_the_unlit_spare_first(self):
        game, wren, _ = self.two_lanterns_one_burning()
        result = game.execute(DropItems(character_id=wren, item_ids=("lantern",)))
        assert light_codes(result) == []
        assert len(lantern_lights(game, wren)) == 1

    def test_a_taker_reaches_for_the_burning_lantern(self):
        game, wren, hild = self.two_lanterns_one_burning()
        kill(game.member(wren))
        result = game.execute(TakeItems(character_id=hild, from_id=wren, item_ids=("lantern",)))
        assert next(event for event in result.events if isinstance(event, ItemsTakenEvent)).lit_item_ids == ("lantern",)
        assert (len(lantern_lights(game, wren)), len(lantern_lights(game, hild))) == (0, 1)
        assert game.party_light()[0]

    def test_a_dead_members_burning_lantern_handed_over_on_removal_is_listed_lit(self):
        game = pf.session(3)
        wren, hild = pf.named(game, "Wren"), pf.named(game, "Hild")
        grant(game, wren, "lantern", "oil_flask", "tinder_box")
        lit(game, wren)
        kill(game.member(wren))
        assert not game.party_light()[0]
        result = game.execute(RemoveMember(character_id=wren, give_to=hild))
        given = next(event for event in result.events if isinstance(event, ItemsGivenEvent))
        assert given.lit_item_ids == ("lantern",)
        assert game.party_light()[0]


class TestGivingATorch:
    def bearer(self) -> tuple[GameSession, str, str]:
        game = pf.session(4)
        wren, hild = pf.named(game, "Wren"), pf.named(game, "Hild")
        grant(game, wren, "torch", "torch", "tinder_box")
        result = game.execute(LightSource(character_id=wren, item_id="torch", until_lit=True))
        assert "exploration.light.lit" in light_codes(result)
        return game, wren, hild

    def torches(self, game: GameSession, member_id: str) -> int:
        return len(
            [e for e in game.ledger.active_on(member_id, "light") if e.definition.params.get("source") == "torch"]
        )

    def test_a_giver_hands_over_the_unlit_torch_first_and_then_the_burning_one(self):
        game, wren, hild = self.bearer()
        first = game.execute(GiveItems(character_id=wren, recipient_id=hild, item_ids=("torch",)))
        assert next(event for event in first.events if isinstance(event, ItemsGivenEvent)).lit_item_ids == ()
        assert (self.torches(game, wren), self.torches(game, hild)) == (1, 0)
        second = game.execute(GiveItems(character_id=wren, recipient_id=hild, item_ids=("torch",)))
        assert second.accepted, second.rejections
        assert next(event for event in second.events if isinstance(event, ItemsGivenEvent)).lit_item_ids == ("torch",)
        assert (self.torches(game, wren), self.torches(game, hild)) == (0, 1)
        assert game.view(Visibility.PLAYER).supplies.light_burning_rounds > 0


def test_a_battle_hand_over_gives_the_burning_torch_when_no_unlit_one_is_left():
    game = pf.battle(distance=60, light=True)
    pf.hold_monsters(game)
    hild, osric = pf.named(game, "Hild"), pf.named(game, "Osric")
    unlit = game.member(hild).inventory.carried_item("torch")
    if unlit is not None:
        assert game.execute(RemoveItem(character_id=hild, item_id="torch", quantity=unlit.quantity)).accepted
    assert game.member(hild).inventory.carried_item("torch") is None, "precondition: only the burning torch is left"
    declaration = pf.declare(hild, "give_item", item_id="torch", targets=(osric,))
    events = pf.play(game, declaration)
    (given,) = [event for event in events if isinstance(event, ItemsGivenEvent)]
    assert (given.item_ids, given.lit_item_ids) == (("torch",), ("torch",))
    torches = [e for e in game.ledger.effects if e.definition.params.get("source") == "torch"]
    assert [effect.target_ref for effect in torches] == [osric]
    assert game.party_light()[0]


def test_no_more_lights_leave_than_lanterns_did():
    """With more held lights than lanterns in the middle of a command, a give moves at most one light per lantern.

    No command reaches this state today: the reviewer's probe takes a lantern out by hand before the give. The
    check keeps the count true if a path to it appears.
    """
    from osrlib.core.items import Coins
    from osrlib.crawl import _items, _party_members

    game = pf.session(1)
    wren, hild = pf.named(game, "Wren"), pf.named(game, "Hild")
    assert game.execute(GrantItem(character_id=wren, item_id="lantern", quantity=2)).accepted
    grant(game, wren, "oil_flask", "oil_flask", "tinder_box")
    lit(game, wren)
    lit(game, wren)
    _party_members._consume_item(game.member(wren), "lantern")
    _items._apply_give(game, game.member(wren), game.member(hild), ("lantern",), Coins())
    assert (len(lantern_lights(game, wren)), len(lantern_lights(game, hild))) == (1, 1)

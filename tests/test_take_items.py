"""A living member takes the goods of a member who is dead, paralysed, or asleep (#481).

`GiveItems` names the member who acts in `character_id`, so a dead member can't give anything. `TakeItems` names the
taker as the one who acts and the helpless member in `from_id`. A petrified member's goods are refused, because the
OSE SRD's *flesh to stone* "Transforms a living creature (including equipment) into stone". A revealed curse binds the
member who carries the item, so a revealed cursed item stays with them, as the SRD's cursed weapons are such that "the
character comes under the curse and is not able to discard the item".
"""

import json

import pytest

import positions_fixtures as pf
from osrlib.core.effects import Condition, grant_condition, kill
from osrlib.core.events import Visibility
from osrlib.core.items import Coins, MagicItemInstance
from osrlib.core.tables import ReactionResult
from osrlib.core.validation import Rejection
from osrlib.crawl.commands import (
    EquipItem,
    GiveItems,
    GrantCoins,
    GrantItem,
    LightSource,
    SessionMode,
    TakeItems,
    parse_command,
)
from osrlib.crawl.encounter import start_encounter
from osrlib.crawl.events import ItemIdentifiedEvent, ItemsTakenEvent
from osrlib.crawl.session import GameSession
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game


def exploring() -> GameSession:
    return pf.session(1)


def ids(game: GameSession, *names: str) -> tuple[str, ...]:
    return tuple(pf.named(game, name) for name in names)


def grant(game: GameSession, name: str, item_id: str, quantity: int = 1) -> str:
    """Give `name` an item and return the id a command names it by."""
    member = game.member(pf.named(game, name))
    assert game.execute(GrantItem(character_id=member.id, item_id=item_id, quantity=quantity)).accepted
    for entry in reversed(member.inventory.items):
        if isinstance(entry, MagicItemInstance) and entry.template_id == item_id:
            return entry.instance_id
    return item_id


def carries(game: GameSession, name: str, item_id: str) -> int:
    inventory = game.member(pf.named(game, name)).inventory
    return sum(
        entry.quantity
        for entry in inventory.all_instances()
        if (entry.instance_id if isinstance(entry, MagicItemInstance) else entry.template.id) == item_id
    )


def codes(result) -> list[str]:
    return [rejection.code for rejection in result.rejections]


def unchanged_by(game: GameSession, command) -> list[str]:
    """Execute a command that must be refused, check it changed nothing, and return its codes."""
    before = json.dumps(save_game(game), sort_keys=True)
    result = game.execute(command)
    assert not result.accepted
    assert json.dumps(save_game(game), sort_keys=True) == before
    return codes(result)


def kill_member(game: GameSession, name: str) -> None:
    kill(game.member(pf.named(game, name)))  # a stand-in for a death in a battle


class TestTakingFromTheHelpless:
    def test_a_living_member_takes_the_dead_torch_bearers_tinder_box_and_lights_a_torch(self):
        game = exploring()
        wren, hild = ids(game, "Wren", "Hild")
        grant(game, "Wren", "tinder_box")
        grant(game, "Wren", "torch", 2)
        kill_member(game, "Wren")
        assert codes(game.execute(GiveItems(character_id=wren, recipient_id=hild, item_ids=("tinder_box",)))) == [
            "session.command.member_incapacitated"
        ]
        clock = game.clock.rounds
        result = game.execute(TakeItems(character_id=hild, from_id=wren, item_ids=("tinder_box", "torch")))
        assert result.accepted, codes(result)
        assert game.clock.rounds == clock, "exploring, a hand-over takes no time"
        (taken,) = [event for event in result.events if isinstance(event, ItemsTakenEvent)]
        assert (taken.event_type, taken.code) == ("items_taken", "exploration.item.taken")
        assert (taken.character_id, taken.from_id) == (hild, wren)
        assert taken.item_ids == ("tinder_box", "torch")
        assert taken.visibility is Visibility.PLAYER
        assert taken.item_names == {"tinder_box": "tinder box", "torch": "torch"}
        assert format_message(taken) == f"{hild} takes 1 tinder box and 1 torch from {wren}."
        assert (carries(game, "Wren", "torch"), carries(game, "Hild", "torch")) == (1, 1)
        assert game.view(Visibility.PLAYER).supplies.light_reserve_usable
        for _ in range(30):
            if any(
                e.code == "exploration.light.lit"
                for e in game.execute(LightSource(character_id=hild, item_id="torch")).events
            ):
                break
        assert game.party_light()[0]

    @pytest.mark.parametrize("condition", [Condition.ASLEEP, Condition.PARALYSED])
    def test_a_sleeping_or_paralysed_members_goods_can_be_taken(self, condition):
        game = exploring()
        wren, hild = ids(game, "Wren", "Hild")
        grant(game, "Wren", "rations_iron", 3)
        grant_condition(game.member(wren), condition, None)
        result = game.execute(TakeItems(character_id=hild, from_id=wren, item_ids=("rations_iron",)))
        assert result.accepted, codes(result)
        assert (carries(game, "Wren", "rations_iron"), carries(game, "Hild", "rations_iron")) == (2, 1)

    def test_coins_and_worn_armour_come_off_a_dead_member(self):
        game = exploring()
        aelin, hild = ids(game, "Aelin", "Hild")
        assert game.execute(GrantCoins(character_id=aelin, coins=Coins(gp=30, sp=4))).accepted
        kill_member(game, "Aelin")
        result = game.execute(
            TakeItems(character_id=hild, from_id=aelin, item_ids=("chainmail", "short_bow"), coins=Coins(gp=30))
        )
        assert result.accepted, codes(result)
        dead = game.member(aelin).inventory
        assert dead.worn_armour is None and not dead.wielded
        assert (dead.purse.gp, dead.purse.sp) == (0, 4)
        taker = game.member(hild).inventory
        assert taker.purse.gp == 30
        assert {entry.template.id for entry in taker.items if not isinstance(entry, MagicItemInstance)} >= {
            "chainmail",
            "short_bow",
        }
        assert taker.worn_armour.template.id == "plate_mail", "the taken armour arrives in the pack, not worn"

    def test_an_equipped_magic_item_releases_its_effects_and_arrives_unequipped(self):
        game = exploring()
        wren, hild = ids(game, "Wren", "Hild")
        ring = grant(game, "Wren", "ring_of_regeneration")
        assert game.execute(EquipItem(character_id=wren, item_id=ring)).accepted
        assert any(effect.target_ref == wren for effect in game.ledger.effects)
        kill_member(game, "Wren")
        result = game.execute(TakeItems(character_id=hild, from_id=wren, item_ids=(ring,)))
        assert result.accepted, codes(result)
        assert [event.code for event in result.events][-1] == "exploration.item.taken"
        assert any(event.event_type == "effect_released" for event in result.events)
        assert not any(effect.target_ref == wren for effect in game.ledger.effects)
        assert not game.member(hild).inventory.rings
        assert any(getattr(entry, "instance_id", None) == ring for entry in game.member(hild).inventory.items)

    def test_a_revealed_cursed_item_stays_with_the_dead_member(self):
        game = exploring()
        wren, hild = ids(game, "Wren", "Hild")
        ring = grant(game, "Wren", "ring_of_weakness")
        assert game.execute(EquipItem(character_id=wren, item_id=ring)).accepted
        assert game.member(wren).inventory.magic_item(ring).cursed_revealed
        kill_member(game, "Wren")
        assert unchanged_by(game, TakeItems(character_id=hild, from_id=wren, item_ids=(ring,))) == ["items.curse.stuck"]

    def test_an_unrevealed_cursed_item_is_taken_still_unrevealed(self):
        game = exploring()
        wren, hild = ids(game, "Wren", "Hild")
        ring = grant(game, "Wren", "ring_of_weakness")
        kill_member(game, "Wren")
        assert game.execute(TakeItems(character_id=hild, from_id=wren, item_ids=(ring,))).accepted
        taken = game.member(hild).inventory.magic_item(ring)
        assert taken is not None and not taken.cursed_revealed and not taken.identified

    def test_taking_coins_into_an_unidentified_bag_of_holding_identifies_it(self):
        game = exploring()
        wren, hild = ids(game, "Wren", "Hild")
        bag = grant(game, "Hild", "bag_of_holding")
        assert game.execute(GrantCoins(character_id=wren, coins=Coins(gp=900))).accepted
        kill_member(game, "Wren")
        result = game.execute(TakeItems(character_id=hild, from_id=wren, coins=Coins(gp=900)))
        assert result.accepted, codes(result)
        assert [event.instance_id for event in result.events if isinstance(event, ItemIdentifiedEvent)] == [bag]

    def test_the_command_round_trips_and_replays(self):
        game = exploring()
        wren, hild = ids(game, "Wren", "Hild")
        grant(game, "Wren", "tinder_box")
        command = TakeItems(character_id=hild, from_id=wren, item_ids=("tinder_box",))
        assert parse_command(json.loads(command.model_dump_json())) == command
        kill_member(game, "Wren")
        assert game.execute(command).accepted
        restored = load_game(save_game(game))
        assert carries(restored, "Hild", "tinder_box") == 1
        assert restored.command_log[-1] == command


class TestRefusals:
    def test_a_petrified_members_goods_are_stone(self):
        game = exploring()
        wren, hild = ids(game, "Wren", "Hild")
        grant(game, "Wren", "tinder_box")
        grant_condition(game.member(wren), Condition.PETRIFIED, None)
        assert unchanged_by(game, TakeItems(character_id=hild, from_id=wren, item_ids=("tinder_box",))) == [
            "exploration.take.source_petrified"
        ]

    def test_a_member_who_can_act_gives_instead(self):
        game = exploring()
        wren, hild = ids(game, "Wren", "Hild")
        grant(game, "Wren", "tinder_box")
        assert unchanged_by(game, TakeItems(character_id=hild, from_id=wren, item_ids=("tinder_box",))) == [
            "exploration.take.source_able"
        ]
        assert unchanged_by(game, TakeItems(character_id=wren, from_id=wren, item_ids=("tinder_box",))) == [
            "exploration.take.source_able"
        ]

    def test_the_taker_must_be_able_to_act(self):
        game = exploring()
        wren, hild = ids(game, "Wren", "Hild")
        grant(game, "Wren", "tinder_box")
        kill_member(game, "Wren")
        grant_condition(game.member(hild), Condition.ASLEEP, None)
        assert unchanged_by(game, TakeItems(character_id=hild, from_id=wren, item_ids=("tinder_box",))) == [
            "session.command.member_incapacitated"
        ]

    def test_unknown_members_and_missing_goods(self):
        game = exploring()
        wren, hild = ids(game, "Wren", "Hild")
        kill_member(game, "Wren")
        assert unchanged_by(game, TakeItems(character_id="nobody", from_id=wren)) == ["session.command.unknown_member"]
        assert unchanged_by(game, TakeItems(character_id=hild, from_id="nobody")) == ["session.command.unknown_member"]
        assert unchanged_by(game, TakeItems(character_id=hild, from_id=wren, item_ids=("tinder_box",))) == [
            "exploration.item.not_carried"
        ]
        assert unchanged_by(game, TakeItems(character_id=hild, from_id=wren, coins=Coins(gp=1))) == [
            "exploration.item.not_carried"
        ]

    def test_the_command_is_refused_in_a_battle(self):
        game = pf.battle(distance=60)
        wren, hild = ids(game, "Wren", "Hild")
        kill_member(game, "Wren")
        assert unchanged_by(game, TakeItems(character_id=hild, from_id=wren)) == ["session.command.wrong_mode"]


def test_taking_in_an_encounter_uses_up_the_round():
    game = exploring()
    wren, hild = ids(game, "Wren", "Hild")
    grant(game, "Wren", "tinder_box")
    kill_member(game, "Wren")
    start_encounter(
        game,
        groups=[("goblin", game.spawn("goblin", 2))],
        kind="spawned",
        distance_feet=120,
        pinned_stance=ReactionResult.FRIENDLY,
    )
    assert game.mode is SessionMode.ENCOUNTER
    clock = game.clock.rounds
    result = game.execute(TakeItems(character_id=hild, from_id=wren, item_ids=("tinder_box",)))
    assert result.accepted, codes(result)
    assert game.clock.rounds == clock + 1
    assert carries(game, "Hild", "tinder_box") == 1


class TestTheViewsRejectionMap:
    def test_the_map_answers_for_every_pair_as_the_command_does(self):
        game = exploring()
        wren, hild, tam, nim = ids(game, "Wren", "Hild", "Tam", "Nim")
        for member in game.party.members:
            assert game.execute(GrantItem(character_id=member.id, item_id="torch")).accepted
        kill_member(game, "Wren")
        grant_condition(game.member(tam), Condition.ASLEEP, None)
        grant_condition(game.member(nim), Condition.PETRIFIED, None)
        rejections = game.view(Visibility.PLAYER).take_items_rejections
        members = [member.id for member in game.party.members]
        assert list(rejections) == members
        for source in members:
            assert list(rejections[source]) == [taker for taker in members if taker != source]
        assert rejections[wren][hild] == ()
        assert rejections[tam][hild] == ()
        assert rejections[nim][hild] == (
            Rejection(code="exploration.take.source_petrified", params={"character": nim}),
        )
        assert rejections[hild][wren] == (
            Rejection(code="session.command.member_incapacitated", params={"character": wren}),
        )
        assert rejections[hild][tam] == (
            Rejection(code="session.command.member_incapacitated", params={"character": tam}),
        )
        assert rejections[hild][nim] == (
            Rejection(code="session.command.member_incapacitated", params={"character": nim}),
        )
        osric = pf.named(game, "Osric")
        assert rejections[osric][hild] == (Rejection(code="exploration.take.source_able", params={"character": osric}),)
        document = save_game(game)
        for source, row in rejections.items():
            for taker, expected in row.items():
                copy = load_game(document)
                result = copy.execute(TakeItems(character_id=taker, from_id=source, item_ids=("torch",)))
                assert result.rejections == expected, (source, taker)

    def test_the_map_is_empty_in_a_battle_and_old_views_validate_without_it(self):
        game = pf.battle(distance=60)
        view = game.view(Visibility.PLAYER)
        assert view.take_items_rejections == {}
        payload = view.model_dump(mode="json")
        del payload["take_items_rejections"]
        assert type(view).model_validate(payload).take_items_rejections == {}

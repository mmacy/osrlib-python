"""Dice in authored consequences, and granting a gem or a piece of jewellery (#549).

`GrantCoins.coins_dice`, `DamageMember.amount_dice`, and `HealMember.amount_dice` roll on the adjudication stream when
the command runs, after every check, so a refused command draws nothing and a replay rolls the same. `DamageMember`,
`HealMember`, and the new `GrantValuable` are authored consequences with the party selectors.
"""

import copy

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_adventure, build_party
from osrlib.core.character import party_to_document
from osrlib.core.events import DamageDealtEvent, HealingAppliedEvent, Visibility
from osrlib.core.items import Coins
from osrlib.core.treasure import TREASURE_STREAM
from osrlib.crawl.adventure import validate_adventure
from osrlib.crawl.commands import (
    DamageMember,
    EnterDungeon,
    GrantCoins,
    GrantItem,
    GrantValuable,
    HealMember,
    SetFlag,
    SetMemberCondition,
)
from osrlib.crawl.events import DiceRolledEvent, ItemAcquiredEvent
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import ADJUDICATION_STREAM, GameSession
from osrlib.crawl.triggers import FlagSetPattern, TriggerSpec
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game


def _game(seed: int = 5, adventure=None, *, interpreter: bool = False) -> GameSession:
    game = GameSession.new(build_party(), adventure or build_adventure(), seed=seed)
    if interpreter:
        game.register_listener(Interpreter(game))
    return game


def _streams(game: GameSession) -> dict:
    return {key: state.model_dump() for key, state in game.streams.export_states().items()}


def _first(game: GameSession) -> str:
    return game.party.members[0].id


class TestTheDiceForms:
    def test_a_rolled_grant_of_coins(self):
        game = _game()
        before = _streams(game)
        result = game.execute(GrantCoins(character_id=_first(game), coins_dice="1d6x100", denomination="gp"))
        assert result.accepted
        rolled, acquired = result.events
        assert isinstance(rolled, DiceRolledEvent) and rolled.visibility is Visibility.REFEREE
        assert rolled.expression == "1d6x100"
        assert isinstance(acquired, ItemAcquiredEvent) and acquired.visibility is Visibility.PLAYER
        assert acquired.coins == Coins(gp=rolled.total)
        assert game.party.members[0].inventory.purse.gp == rolled.total
        after = _streams(game)
        assert {key for key in after if after[key] != before.get(key)} == {ADJUDICATION_STREAM}

    def test_the_denomination_names_the_coins(self):
        game = _game()
        result = game.execute(GrantCoins(character_id=_first(game), coins_dice="3d6", denomination="pp"))
        assert result.events[-1].coins == Coins(pp=result.events[0].total)

    def test_a_roll_below_1_counts_as_1(self):
        for seed in range(40):
            game = _game(seed)
            result = game.execute(GrantCoins(character_id=_first(game), coins_dice="1d4-3", denomination="sp"))
            rolled, acquired = result.events
            assert acquired.coins == Coins(sp=max(1, rolled.total))
            damage = game.execute(DamageMember(character_id=_first(game), amount_dice="1d4-3"))
            dealt = next(event for event in damage.events if isinstance(event, DamageDealtEvent))
            assert dealt.amount == max(1, damage.events[0].total)

    def test_rolled_damage(self):
        game = _game()
        result = game.execute(DamageMember(character_id=_first(game), amount_dice="1d6"))
        rolled = result.events[0]
        assert isinstance(rolled, DiceRolledEvent)
        dealt = next(event for event in result.events if isinstance(event, DamageDealtEvent))
        assert dealt.amount == rolled.total

    def test_rolled_healing(self):
        game = _game()
        member = _first(game)
        game.execute(DamageMember(character_id=member, amount=3))
        result = game.execute(HealMember(character_id=member, amount_dice="1d2"))
        rolled = result.events[0]
        assert isinstance(rolled, DiceRolledEvent)
        healed = next(event for event in result.events if isinstance(event, HealingAppliedEvent))
        assert healed.amount == rolled.total

    @pytest.mark.parametrize(
        "command",
        [
            GrantCoins(character_id="character-0099", coins_dice="1d6x100"),
            DamageMember(character_id="character-0099", amount_dice="1d6"),
            HealMember(character_id="character-0099", amount_dice="1d6"),
        ],
    )
    def test_a_refused_command_draws_nothing_and_changes_nothing(self, command):
        game = _game()
        before = save_game(game)
        assert not game.execute(command).accepted
        assert save_game(game) == before

    def test_a_blocked_healing_draws_nothing(self):
        game = _game()
        member = _first(game)
        assert game.execute(SetMemberCondition(character_id=member, condition="weakened")).accepted
        before = save_game(game)
        result = game.execute(HealMember(character_id=member, amount_dice="1d6"))
        assert [rejection.code for rejection in result.rejections] == ["party.heal.blocked"]
        assert save_game(game) == before

    @pytest.mark.parametrize(
        ("model", "fields"),
        [
            (GrantCoins, {"coins_dice": "10d6x100000"}),
            (GrantCoins, {"coins_dice": "1d7"}),
            (GrantCoins, {}),
            (GrantCoins, {"coins": Coins(gp=1), "coins_dice": "1d6"}),
            (DamageMember, {"amount_dice": "100d20"}),
            (DamageMember, {}),
            (DamageMember, {"amount": 2, "amount_dice": "1d6"}),
            (HealMember, {"amount_dice": "2d6x100"}),
            (HealMember, {}),
            (GrantCoins, {"coins_dice": "1d4-4"}),
            (DamageMember, {"amount_dice": "1d4-1000"}),
            (HealMember, {"amount_dice": "2d6-12"}),
        ],
    )
    def test_a_form_that_cant_play_fails_validation(self, model, fields):
        with pytest.raises(ValidationError):
            model(character_id="character-0001", **fields)

    def test_dice_that_can_never_roll_above_0_are_refused_when_the_document_loads(self):
        """A roll below 1 counts as 1, so `1d4-4` always gives 1, and the document is refused instead."""
        trigger = {"id": "roof", "when": {"pattern_type": "flag_set", "key": "roof"}}
        document = _trigger_adventure().model_dump(mode="json")
        for consequence in (
            {"command_type": "grant_coins", "character_id": "@first", "coins_dice": "1d4-4"},
            {"command_type": "damage_member", "character_id": "@first", "amount_dice": "1d4-4"},
            {"command_type": "heal_member", "character_id": "@first", "amount_dice": "1d4-4"},
        ):
            document["triggers"] = [{**trigger, "consequences": [consequence]}]
            with pytest.raises(ValidationError, match="can roll at most 0"):
                type(build_adventure()).model_validate(document)
        document["triggers"] = [
            {
                **trigger,
                "consequences": [{"command_type": "grant_coins", "character_id": "@first", "coins_dice": "1d4-3"}],
            }
        ]
        type(build_adventure()).model_validate(document)

    def test_the_largest_rolls_that_fit_are_accepted(self):
        GrantCoins(character_id="c", coins_dice="1d10x100000")
        DamageMember(character_id="c", amount_dice="50d20")
        HealMember(character_id="c", amount_dice="1d10x100")

    def test_a_replay_rolls_the_same(self):
        party = build_party()
        starting = copy.deepcopy(party_to_document(party.members))
        adventure = build_adventure()
        game = GameSession.new(party, adventure, seed=9)
        member = _first(game)
        game.execute(GrantCoins(character_id=member, coins_dice="2d6x10"))
        game.execute(DamageMember(character_id=member, amount_dice="1d4"))
        game.execute(HealMember(character_id=member, amount_dice="1d4"))
        replayed = replay_game(9, starting, adventure, game.ruleset, list(game.command_log))
        assert save_game(replayed, include_event_log=False) == save_game(game, include_event_log=False)


def _trigger_adventure(*consequences):
    trigger = TriggerSpec(id="roof", when=FlagSetPattern(key="roof"), consequences=consequences)
    return build_adventure().model_copy(update={"triggers": (trigger,)})


class TestAsConsequences:
    def test_damage_to_the_party_rolls_once_for_each_living_member_in_marching_order(self):
        game = _game(
            adventure=_trigger_adventure(DamageMember(character_id="@party", amount_dice="1d6")), interpreter=True
        )
        game.execute(SetFlag(key="roof", value=True))
        issued = [entry for entry in game.command_log if isinstance(entry, DamageMember)]
        assert [command.character_id for command in issued] == [member.id for member in game.party.members]
        assert all(command.amount_dice == "1d6" and command.source == "trigger:roof" for command in issued)

    def test_a_valuable_for_the_first_member(self):
        adventure = _trigger_adventure(
            GrantValuable(character_id="@first", kind="gem", name="Black pearl", value_gp=100),
        )
        game = _game(adventure=adventure, interpreter=True)
        game.execute(SetFlag(key="roof", value=True))
        first = game.party.members[0]
        assert [piece.name for piece in first.inventory.valuables] == ["Black pearl"]

    @pytest.mark.parametrize(
        "consequence",
        [
            DamageMember(character_id="character-0001", amount_dice="1d6"),
            DamageMember(character_id="@carrier", amount=2),
            HealMember(character_id="character-0001", amount=2),
            GrantValuable(character_id="character-0001", kind="gem"),
        ],
    )
    def test_a_member_id_is_refused_when_the_document_loads(self, consequence):
        with pytest.raises(ContentValidationError, match="addresses"):
            validate_adventure(_trigger_adventure(consequence), load_monsters(), load_equipment())


class TestGrantValuable:
    def test_a_stated_piece_arrives_named_and_draws_nothing(self):
        game = _game()
        before = _streams(game)
        result = game.execute(
            GrantValuable(
                character_id=_first(game), kind="gem", name="Black pearl", phrase="the hermit's pearl", value_gp=100
            )
        )
        (event,) = result.events
        piece = game.party.members[0].inventory.valuables[-1]
        assert (piece.kind, piece.name, piece.phrase, piece.value_gp, piece.weight_coins) == (
            "gem",
            "Black pearl",
            "the hermit's pearl",
            100,
            1,
        )
        assert event.origin == "grant" and event.item_ids == (piece.instance_id,)
        assert dict(event.item_quantities) == {piece.instance_id: 1}
        assert format_message(event) == f"{_first(game)} acquires the hermit's pearl."
        assert dict(event.valuable_names) == {piece.instance_id: "Black pearl"}
        assert dict(event.valuable_phrases) == {piece.instance_id: "the hermit's pearl"}
        assert dict(event.item_names) == {piece.instance_id: "gem"}
        assert "value_gp" not in event.model_dump()
        view = game.view(Visibility.PLAYER)
        assert view.valuable_names[piece.instance_id] == "Black pearl"
        # Once carried, the piece's value shows in the inventory, as a piece taken from a cache does.
        shown = view.party[0].inventory["valuables"]
        assert [entry["value_gp"] for entry in shown if entry["instance_id"] == piece.instance_id] == [100]
        assert _streams(game) == before

    def test_a_rolled_piece_takes_its_value_from_the_tables_on_the_treasure_stream(self):
        gem_values = {10, 50, 100, 500, 1000}
        for seed in range(20):
            game = _game(seed)
            before = _streams(game)
            game.execute(GrantValuable(character_id=_first(game), kind="gem"))
            game.execute(GrantValuable(character_id=_first(game), kind="jewellery"))
            gem, jewel = game.party.members[0].inventory.valuables[-2:]
            assert gem.value_gp in gem_values and gem.weight_coins == 1
            assert jewel.value_gp % 100 == 0 and 300 <= jewel.value_gp <= 1800 and jewel.weight_coins == 10
            after = _streams(game)
            assert {key for key in after if after[key] != before.get(key)} == {TREASURE_STREAM}

    def test_a_rolled_piece_with_no_name_is_named_by_its_kind(self):
        game = _game()
        result = game.execute(GrantValuable(character_id=_first(game), kind="jewellery"))
        assert not result.events[0].valuable_names
        assert dict(result.events[0].item_quantities) == {result.events[0].item_ids[0]: 1}
        assert format_message(result.events[0]) == f"{_first(game)} acquires a piece of jewellery."
        assert list(result.events[0].item_names.values()) == ["piece of jewellery"]

    def test_its_weight_counts_and_a_bag_of_holding_takes_it(self):
        game = _game()
        member = game.party.members[0]
        assert game.execute(GrantItem(character_id=member.id, item_id="bag_of_holding")).accepted
        bag = next(item for item in member.inventory.items if getattr(item, "template_id", None) == "bag_of_holding")
        assert not bag.identified
        result = game.execute(GrantValuable(character_id=member.id, kind="jewellery", value_gp=500, weight_coins=900))
        assert bag.identified, "the bag takes treasure heavier than its own weight, as it would a rolled piece"
        assert result.accepted

    @pytest.mark.parametrize(
        "fields",
        [
            {"value_gp": -1},
            {"value_gp": 1_000_001},
            {"weight_coins": 10_001},
            {"name": "x" * 201},
            {"kind": "pearl"},
            {"value_gp": True},
            {"value_gp": "100"},
            {"value_gp": 100.0},
            {"weight_coins": False},
            {"weight_coins": "10"},
        ],
    )
    def test_a_value_out_of_bounds_fails_validation(self, fields):
        fields = {"kind": "gem", **fields}
        with pytest.raises(ValidationError):
            GrantValuable(character_id="c", **fields)

    def test_an_unknown_member_is_refused(self):
        game = _game()
        before = save_game(game)
        result = game.execute(GrantValuable(character_id="character-0099", kind="gem"))
        assert [rejection.code for rejection in result.rejections] == ["session.command.unknown_member"]
        assert save_game(game) == before

    def test_it_works_in_the_dungeon_too(self):
        game = _game()
        assert game.execute(EnterDungeon(dungeon_id="delve")).accepted
        assert game.execute(GrantValuable(character_id=_first(game), kind="gem", value_gp=5)).accepted


class TestHealMemberRecordsItsIssuer:
    """In 2.18.0 `HealMember.source` held the kind of healing, in place of the issuer stamp every command has."""

    def test_a_2_18_0_body_heals_as_it_did_and_logs_no_stamp(self):
        game = _game()
        member = _first(game)
        game.execute(DamageMember(character_id=member, amount=3))
        body = {"command_type": "heal_member", "character_id": member, "amount": 2, "source": "natural"}
        command = HealMember.model_validate(body)
        assert (command.healing_source, command.source) == ("natural", None)
        result = game.execute(command)
        healed = next(event for event in result.events if isinstance(event, HealingAppliedEvent))
        assert healed.source == "natural"
        logged = game.command_log[-1]
        assert (logged.healing_source, logged.source) == ("natural", None)

    def test_the_new_field_wins_over_the_old_form(self):
        command = HealMember(character_id="c", amount=1, source="natural", healing_source="magical")
        assert (command.healing_source, command.source) == ("magical", None)

    def test_an_issuer_stamp_is_kept(self):
        command = HealMember(character_id="c", amount=1, source="my-game:shrine", healing_source="natural")
        assert (command.healing_source, command.source) == ("natural", "my-game:shrine")

    def test_a_2_18_0_save_with_a_heal_in_its_log_loads_and_replays(self):
        party = build_party()
        starting = copy.deepcopy(party_to_document(party.members))
        adventure = build_adventure()
        game = GameSession.new(party, adventure, seed=4)
        member = _first(game)
        game.execute(DamageMember(character_id=member, amount=3))
        game.execute(HealMember(character_id=member, amount=2, healing_source="natural"))
        document = save_game(game)
        old = copy.deepcopy(document)
        (heal,) = [entry for entry in old["payload"]["run"]["command_log"] if entry["command_type"] == "heal_member"]
        del heal["healing_source"]
        heal["source"] = "natural"
        loaded = load_game(old)
        assert loaded.command_log[-1].healing_source == "natural"
        replayed = replay_game(4, starting, adventure, game.ruleset, old["payload"]["run"]["command_log"])
        assert save_game(replayed, include_event_log=False) == save_game(game, include_event_log=False)

    def test_the_interpreter_stamps_a_triggers_heal_and_keeps_its_kind(self):
        adventure = _trigger_adventure(HealMember(character_id="@party", amount_dice="1d4", healing_source="natural"))
        game = _game(adventure=adventure, interpreter=True)
        game.execute(SetFlag(key="roof", value=True))
        issued = [entry for entry in game.command_log if isinstance(entry, HealMember)]
        assert [command.character_id for command in issued] == [member.id for member in game.party.members]
        assert {(command.source, command.healing_source) for command in issued} == {("trigger:roof", "natural")}

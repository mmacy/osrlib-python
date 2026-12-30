"""Several uses on a feature, `shown_when`, prices, condition lists, the two party conditions, and `RollFlag`.

A feature can offer several acts, each under its own handle. An act or a feature whose `shown_when` doesn't hold is
missing from the player view and unknown to `UseFeature`. A price is paid whole or the act is refused with nothing
changed (issues #818, #902, #903).
"""

import copy
import json

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_party
from osrlib.core.alignment import Alignment
from osrlib.core.character import party_to_document
from osrlib.core.clock import ROUNDS_PER_TURN
from osrlib.core.effects import EffectsLedger
from osrlib.core.events import Visibility
from osrlib.core.items import CoinPurse, Coins
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, CharacterSpec, TownSpec, validate_adventure
from osrlib.crawl.commands import (
    AwardXP,
    DamageMember,
    EnterDungeon,
    EquipItem,
    GrantCoins,
    GrantItem,
    GrantValuable,
    JoinParty,
    LeaveParty,
    MoveParty,
    OpenDoor,
    RemoveCoins,
    RemoveMember,
    RollDice,
    RollFlag,
    SessionMode,
    SetFlag,
    SetMemberCondition,
    TakeTreasure,
    UnequipItem,
    UseFeature,
)
from osrlib.crawl.dungeon import (
    AreaSpec,
    DescriptionVariant,
    Direction,
    DoorSpec,
    DungeonSpec,
    Edge,
    EdgeKind,
    FeatureSpec,
    FeatureUseSpec,
    LevelSpec,
    PriceItemSpec,
    PriceSpec,
    ValuableSpec,
    WanderingSpec,
)
from osrlib.crawl.events import FeatureUsedEvent, ItemConsumedEvent, ItemsRemovedEvent, player_copy
from osrlib.crawl.gates import (
    AnyOfCondition,
    FlagAtLeastCondition,
    FlagEqualsCondition,
    GateSpec,
    HasItemCondition,
    MemberCondition,
    PartyCoinCondition,
    TimeOfDayCondition,
    condition_holds,
)
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.quests import TriggerClause
from osrlib.crawl.session import ADJUDICATION_STREAM, GameSession
from osrlib.crawl.triggers import FeatureUsedPattern, FlagSetPattern, TownEnteredPattern, TriggerSpec
from osrlib.crawl.views import build_player_view
from osrlib.data import load_equipment, load_magic_items, load_monsters
from osrlib.errors import ContentValidationError, SaveVersionError
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game

SEED = 5

WELL = FeatureUseSpec(id="ask_well", label="Ask about the well", narrative=NarrativeBlock(success="It's dry."))
SECRET = FeatureUseSpec(
    id="ask_grave",
    label="Ask about the grave",
    shown_when=(FlagEqualsCondition(key="grave", value="found"),),
)
RING = PriceItemSpec(item_id="abbots_ring")
POTION = FeatureUseSpec(
    id="buy_charm",
    label="Buy the charm",
    price=PriceSpec(value_cp=1_250, items=(PriceItemSpec(item_id="torch", quantity=3),)),
    narrative=NarrativeBlock(success="The charm is yours.", refusal="Come back with the money."),
)
HERMIT = FeatureSpec(id="hermit", kind="custom", description="A hermit.", uses=(WELL, SECRET, POTION))


def build(*features: FeatureSpec, triggers=(), door: DoorSpec | None = None, **fields) -> Adventure:
    """A two-cell room that is one area, with the features in it, and a third cell behind a door or an opening."""
    way = Edge(kind=EdgeKind.OPEN) if door is None else Edge(kind=EdgeKind.DOOR, door=door)
    level = LevelSpec(
        number=1,
        width=3,
        height=1,
        entrance=(0, 0),
        edges={"1,0:west": Edge(kind=EdgeKind.OPEN), "2,0:west": way},
        areas=(AreaSpec(id="hut", name="Hut", cells=((0, 0), (1, 0)), features=features),),
        wandering=WanderingSpec(chance_in_six=0),
    )
    return Adventure(
        name="Hut",
        town=TownSpec(name="Town"),
        dungeons=(DungeonSpec(id="hut", name="Hut", levels=(level,)),),
        triggers=tuple(triggers),
        **fields,
    )


def start(adventure: Adventure, *, party=None) -> GameSession:
    session = GameSession.new(party or build_party(), adventure, seed=SEED)
    for member in session.party.members:
        member.inventory.purse = CoinPurse()
        for instance in [item for item in member.inventory.items if _template(item) == "torch"]:
            member.inventory.items.remove(instance)
    session.register_listener(Interpreter(session))
    assert session.execute(EnterDungeon(dungeon_id="hut")).accepted
    return session


def _template(instance) -> str:
    return getattr(instance, "template_id", None) or instance.template.id


def give(session: GameSession, index: int, *, coins: Coins | None = None, item: str = "", quantity: int = 1) -> None:
    member = session.party.members[index].id
    if coins is not None:
        assert session.execute(GrantCoins(character_id=member, coins=coins)).accepted
    if item:
        assert session.execute(GrantItem(character_id=member, item_id=item, quantity=quantity)).accepted


def held(session: GameSession, index: int, item_id: str) -> int:
    inventory = session.party.members[index].inventory
    carried = (*inventory.items, *inventory.equipped_instances())
    return sum(instance.quantity for instance in carried if _template(instance) == item_id)


def features(session: GameSession):
    return [feature for level in build_player_view(session).explored for feature in level.features]


def labels(session: GameSession, index: int = 0) -> list[str]:
    return [use.label for use in features(session)[index].uses]


def codes(result) -> list[str]:
    return [rejection.code for rejection in result.rejections]


def frozen(session: GameSession) -> str:
    return json.dumps(save_game(session), sort_keys=True, default=str)


def use(session: GameSession, use_id: str | None = None, feature_id: str = "hermit"):
    return session.execute(UseFeature(feature_id=feature_id, use_id=use_id))


def refused_untouched(session: GameSession, code: str, use_id: str | None = None, feature_id: str = "hermit"):
    """Check that a use is refused with one code and leaves the game as it was, and return the rejection."""
    before = frozen(session)
    result = use(session, use_id, feature_id)
    assert codes(result) == [code] and result.events == ()
    assert frozen(session) == before, "no item, coin, draw, time, or trigger"
    return result.rejections[0]


class TestTheModels:
    def test_use_and_uses_together_are_refused(self):
        with pytest.raises(ValidationError, match="use"):
            FeatureSpec(id="x", kind="custom", use=WELL, uses=(POTION,))

    def test_a_use_id_that_reads_as_a_handle_never_loads(self):
        with pytest.raises(ValidationError, match="use:ask"):
            FeatureUseSpec(id="use:ask", label="Ask")
        document = json.loads(build(HERMIT).model_dump_json().replace('"ask_well"', '"use:ask"'))
        with pytest.raises(ValidationError, match="use:ask"):
            Adventure.model_validate(document)
        assert FeatureUseSpec(id="use_ask", label="Ask").id == "use_ask"

    def test_uses_need_distinct_ids(self):
        with pytest.raises(ValidationError):
            FeatureSpec(id="x", kind="custom", uses=(WELL, WELL))
        with pytest.raises(ValidationError):
            FeatureSpec(id="x", kind="custom", uses=(WELL, FeatureUseSpec(label="Go")))

    @pytest.mark.parametrize("fields", [{"uses": (WELL,)}, {"shown_when": SECRET.shown_when}])
    def test_only_a_custom_feature_takes_them(self, fields):
        with pytest.raises(ValidationError, match="custom"):
            FeatureSpec(id="x", kind="treasure_cache", **fields)

    def test_all_uses_reads_either_spelling(self):
        assert FeatureSpec(id="x", kind="custom", use=WELL).all_uses == (WELL,)
        assert HERMIT.all_uses == HERMIT.uses
        assert FeatureSpec(id="x", kind="custom").all_uses == ()

    def test_a_price_asks_for_something_and_names_each_item_once(self):
        with pytest.raises(ValidationError):
            PriceSpec()
        with pytest.raises(ValidationError):
            PriceSpec(items=(RING, RING))
        with pytest.raises(ValidationError):
            PriceSpec(value_cp=-1)

    def test_a_shown_when_takes_no_toll(self):
        toll = HasItemCondition(item_id="torch", consumes=True)
        with pytest.raises(ValidationError):
            FeatureUseSpec(label="x", shown_when=(toll,))
        with pytest.raises(ValidationError):
            FeatureSpec(id="x", kind="custom", shown_when=(toll,))
        with pytest.raises(ValidationError):
            AnyOfCondition(conditions=(toll,))
        with pytest.raises(ValidationError):
            TriggerClause(
                pattern=FlagSetPattern(key="x"),
                conditions=({"condition_type": "any_of", "conditions": [toll.model_dump()]},),
            )

    def test_a_gate_and_a_price_cannot_take_the_same_item(self):
        gate = GateSpec(condition=HasItemCondition(item_id="torch", consumes=True))
        with pytest.raises(ValidationError, match="torch"):
            FeatureUseSpec(label="x", requires=gate, price=PriceSpec(items=(PriceItemSpec(item_id="torch"),)))

    def test_a_gate_has_one_spelling(self):
        flag = FlagEqualsCondition(key="a", value=True)
        with pytest.raises(ValidationError):
            GateSpec()
        with pytest.raises(ValidationError):
            GateSpec(condition=flag, conditions=(flag,))
        assert GateSpec(condition=flag).all_conditions == GateSpec(conditions=(flag,)).all_conditions == (flag,)

    def test_a_member_condition_sets_a_field(self):
        with pytest.raises(ValidationError):
            MemberCondition()

    def test_the_document_round_trips(self):
        adventure = build(HERMIT)
        assert Adventure.model_validate_json(adventure.model_dump_json()) == adventure


class TestSeveralUses:
    def test_the_view_lists_the_shown_uses_and_no_authored_id(self):
        session = start(build(HERMIT))
        (hermit,) = features(session)
        assert [act.label for act in hermit.uses] == ["Ask about the well", "Buy the charm"]
        assert hermit.use_label == "" and hermit.use_rejections == ()
        assert all(act.id.startswith("use:") for act in hermit.uses)
        text = build_player_view(session).model_dump_json()
        assert not any(secret in text for secret in ("ask_well", "ask_grave", "Ask about the grave", "buy_charm"))

    def test_a_handle_and_an_authored_id_both_name_the_use(self):
        session = start(build(HERMIT))
        for use_id in ("ask_well", features(session)[0].uses[0].id):
            (event,) = use(session, use_id).events
            assert isinstance(event, FeatureUsedEvent)
            assert (event.use_id, event.use_handle) == ("ask_well", features(session)[0].uses[0].id)

    def test_the_players_copy_blanks_the_use_id(self):
        session = start(build(HERMIT))
        (event,) = use(session, "ask_well").events
        copied = player_copy(event)
        assert copied.use_id == copied.feature_id == ""
        assert copied.use_handle == event.use_handle

    def test_the_use_id_is_needed_only_with_more_than_one_on_offer(self):
        session = start(build(HERMIT))
        refused_untouched(session, "exploration.feature.use_required")
        lone = start(build(FeatureSpec(id="hermit", kind="custom", uses=(WELL, SECRET))))
        assert use(lone).accepted, "one on offer"
        lone.execute(SetFlag(key="grave", value="found"))
        refused_untouched(lone, "exploration.feature.use_required")

    def test_a_use_handle_belongs_to_one_feature(self):
        other = HERMIT.model_copy(update={"id": "other"})
        session = start(build(HERMIT, other))
        first, second = features(session)
        assert first.uses[0].id != second.uses[0].id
        refused_untouched(session, "exploration.feature.use_unknown", second.uses[0].id)

    def test_a_pattern_matches_its_use_or_any(self):
        def trigger(key, use_id):
            when = FeatureUsedPattern(dungeon_id="hut", level_number=1, feature_id="hermit", use_id=use_id)
            return TriggerSpec(id=key, when=when, consequences=(SetFlag(key=key, value=True),))

        session = start(
            build(HERMIT, triggers=(trigger("well", "ask_well"), trigger("any", None), trigger("buy", "buy_charm")))
        )
        use(session, "ask_well")
        assert session.flags == {"well": True, "any": True}

    def test_a_use_with_no_gate_shows_its_text(self):
        session = start(build(HERMIT))
        (event,) = use(session, "ask_well").events
        assert event.narrative == "It's dry."
        assert format_message(player_copy(event)).endswith("It's dry.")

    def test_the_gates_text_comes_before_the_uses(self):
        gate = GateSpec(condition=FlagEqualsCondition(key="a", value=1), narrative=NarrativeBlock(success="He nods."))
        both = WELL.model_copy(update={"requires": gate})
        session = start(build(FeatureSpec(id="hermit", kind="custom", use=both)))
        session.execute(SetFlag(key="a", value=1))
        assert use(session).events[0].narrative == "He nods. It's dry."


class TestShownWhen:
    def test_a_use_not_shown_is_as_unknown_as_no_use(self):
        session = start(build(HERMIT))
        hidden = refused_untouched(session, "exploration.feature.use_unknown", "ask_grave")
        missing = refused_untouched(session, "exploration.feature.use_unknown", "nothing")
        assert hidden.params == {"feature": "hermit", "use": "ask_grave"}
        assert missing.params == {"feature": "hermit", "use": "nothing"}

    def test_the_view_and_the_command_agree_as_the_flag_changes(self):
        session = start(build(HERMIT))
        session.execute(SetFlag(key="grave", value="found"))
        grave = features(session)[0].uses[1]
        assert grave.label == "Ask about the grave" and grave.rejections == ()
        assert use(session, grave.id).accepted
        session.execute(SetFlag(key="grave", value="lost"))
        assert "Ask about the grave" not in labels(session)
        refused_untouched(session, "exploration.feature.use_unknown", grave.id)

    def test_a_feature_not_shown_is_unknown_and_unlisted(self):
        ghost = FeatureSpec(id="hermit", kind="custom", use=WELL, shown_when=SECRET.shown_when)
        session = start(build(ghost))
        assert features(session) == []
        refused_untouched(session, "exploration.feature.unknown")
        session.execute(SetFlag(key="grave", value="found"))
        assert labels(session) == ["Ask about the well"]
        assert use(session).accepted

    def test_no_use_on_offer_is_not_usable(self):
        session = start(build(FeatureSpec(id="hermit", kind="custom", uses=(SECRET,))))
        assert features(session)[0].uses == ()
        refused_untouched(session, "exploration.feature.not_usable")

    def test_an_act_goes_away_once_done(self):
        once = WELL.model_copy(update={"shown_when": (FlagEqualsCondition(key="asked", value=True, negate=True),)})
        when = FeatureUsedPattern(dungeon_id="hut", level_number=1, feature_id="hermit", use_id="ask_well")
        asked = TriggerSpec(id="asked", when=when, consequences=(SetFlag(key="asked", value=True),))
        session = start(build(FeatureSpec(id="hermit", kind="custom", uses=(once,)), triggers=(asked,)))
        assert labels(session) == ["Ask about the well"]
        assert use(session).accepted
        assert labels(session) == []

    def test_every_condition_of_the_list_has_to_hold(self):
        both = (FlagEqualsCondition(key="a", value=1), FlagEqualsCondition(key="b", value=1))
        listed = FeatureSpec(id="hermit", kind="custom", uses=(WELL.model_copy(update={"shown_when": both}),))
        session = start(build(listed))
        session.execute(SetFlag(key="a", value=1))
        assert labels(session) == []
        session.execute(SetFlag(key="b", value=1))
        assert labels(session) == ["Ask about the well"]


class TestThePrice:
    def test_the_view_shows_it(self):
        session = start(build(HERMIT))
        price = features(session)[0].uses[1].price
        assert price.value_cp == 1_250
        (torches,) = price.items
        assert (torches.item_id, torches.name, torches.name_plural, torches.quantity) == (
            "torch",
            "torch",
            "torches",
            3,
        )
        assert features(session)[0].uses[0].price is None

    def test_several_purses_pay_in_marching_order_with_change(self):
        session = start(build(HERMIT))
        give(session, 0, coins=Coins(gp=5), item="torch", quantity=1)
        give(session, 1, coins=Coins(sp=30))
        give(session, 2, coins=Coins(pp=2), item="torch", quantity=6)
        before = frozen(session)
        preview = session.preview_payment(UseFeature(feature_id="hermit", use_id="buy_charm"))
        assert frozen(session) == before
        assert preview.rejections == ()
        assert preview.payers == tuple(member.id for member in session.party.members[:3])
        assert preview.payments_cp == (500, 300, 450)
        assert preview.item_ids == (("torch",), (), ("torch", "torch"))
        *payments, used = use(session, "buy_charm").events
        assert [event.character_id for event in payments] == [member.id for member in session.party.members[:3]]
        assert all(isinstance(event, ItemsRemovedEvent) and event.visibility is Visibility.PLAYER for event in payments)
        purses = [member.inventory.purse for member in session.party.members[:3]]
        assert [purse.value_cp for purse in purses] == [0, 0, 550]
        assert [event.coins.value_cp - event.change.value_cp for event in payments] == [500, 300, 450]
        assert [event.item_ids for event in payments] == [("torch",), (), ("torch", "torch")]
        assert held(session, 0, "torch") == 0 and held(session, 2, "torch") == 4
        assert used.narrative == "The charm is yours."

    def test_a_price_the_party_cant_pay_in_full_takes_nothing(self):
        when = FeatureUsedPattern(dungeon_id="hut", level_number=1, feature_id="hermit")
        bought = TriggerSpec(id="bought", when=when, consequences=(SetFlag(key="bought", value=True),))
        slow = HERMIT.model_copy(update={"uses": (POTION.model_copy(update={"turns": 2}), WELL)})
        session = start(build(slow, triggers=(bought,)))
        give(session, 0, coins=Coins(gp=100), item="torch", quantity=2)
        rejection = refused_untouched(session, "exploration.feature.cannot_pay", "buy_charm")
        assert rejection.params["refusal"] == "Come back with the money."
        assert features(session)[0].uses[0].rejections[0].params["refusal"] == "Come back with the money."
        give(session, 1, item="torch")
        session.party.members[0].inventory.purse = CoinPurse(cp=1_249)
        refused_untouched(session, "exploration.feature.cannot_pay", "buy_charm")
        give(session, 3, coins=Coins(cp=1))
        rounds = session.clock.rounds
        assert use(session, "buy_charm").accepted
        assert session.clock.rounds - rounds == 2 * ROUNDS_PER_TURN
        assert session.flags == {"bought": True}

    def test_the_gate_is_checked_before_the_price(self):
        gate = GateSpec(condition=HasItemCondition(item_id="crowbar", consumes=True))
        gated = POTION.model_copy(update={"requires": gate})
        session = start(build(FeatureSpec(id="hermit", kind="custom", use=gated)))
        refused_untouched(session, "exploration.feature.gate_refused")
        give(session, 0, item="crowbar")
        give(session, 1, coins=Coins(gp=13), item="torch", quantity=3)
        preview = session.preview_payment(UseFeature(feature_id="hermit"))
        assert preview.payers == (session.party.members[1].id,), "the crowbar is a gate toll, separate from the price"
        assert use(session).accepted and not held(session, 0, "crowbar")

    def test_a_referees_companion_doesnt_pay_and_a_dead_member_does(self):
        coins = FeatureUseSpec(label="Pay", price=PriceSpec(value_cp=100, items=(PriceItemSpec(item_id="torch"),)))
        session = start(build(FeatureSpec(id="hermit", kind="custom", use=coins), characters=(GUIDE,)))
        assert session.execute(JoinParty(character_ref="guide")).accepted
        give(session, 4, coins=Coins(gp=50), item="torch")
        assert session.spendable_coin_cp == 0
        refused_untouched(session, "exploration.feature.cannot_pay")
        give(session, 1, coins=Coins(gp=1), item="torch")
        assert session.execute(DamageMember(character_id=session.party.members[1].id, amount=500)).accepted
        assert use(session).accepted
        assert session.party.members[1].inventory.purse == CoinPurse()
        assert session.party.members[4].inventory.purse == CoinPurse(gp=50)

    def test_an_authored_valuable_pays_and_the_view_names_it(self):
        ring = ValuableSpec(id="abbots_ring", kind="jewellery", name="Abbot's ring", value_gp=90)
        chest = FeatureSpec(id="chest", kind="treasure_cache", valuables=(ring,))
        hermit = FeatureSpec(
            id="hermit", kind="custom", use=FeatureUseSpec(label="Give", price=PriceSpec(items=(RING,)))
        )
        session = start(build(chest, hermit))
        (item,) = features(session)[1].uses[0].price.items
        assert (item.item_id, item.name) == ("", "Abbot's ring")
        assert "abbots_ring" not in build_player_view(session).model_dump_json()
        refused_untouched(session, "exploration.feature.cannot_pay")
        assert session.execute(TakeTreasure(feature_id="chest")).accepted
        payment, _ = use(session).events
        assert payment.valuable_names and all(not member.inventory.valuables for member in session.party.members)

    @pytest.mark.parametrize(("name", "shown"), [("Abbot's ring", "Abbot's ring"), ("", "jewellery")])
    def test_the_view_names_a_valuable_that_only_a_grant_gives(self, name, shown):
        """The player view raised `StopIteration`, because it looked for the piece among the ones in caches."""
        grant = GrantValuable(character_id="@first", id="abbots_ring", kind="jewellery", name=name)
        trigger = TriggerSpec(id="gift", when=TownEnteredPattern(), consequences=(grant,))
        hermit = FeatureSpec(
            id="hermit", kind="custom", use=FeatureUseSpec(label="Give", price=PriceSpec(items=(RING,)))
        )
        session = start(build(hermit, triggers=(trigger,)))
        (item,) = features(session)[0].uses[0].price.items
        assert (item.item_id, item.name) == ("", shown)

    def test_the_pack_pays_before_the_hand_and_a_worn_magic_item_loses_its_effect(self):
        ring = PriceSpec(items=(PriceItemSpec(item_id="ring_of_regeneration"),))
        hermit = FeatureSpec(id="hermit", kind="custom", use=FeatureUseSpec(label="Give", price=ring))
        session = start(build(hermit))
        give(session, 0, item="ring_of_regeneration", quantity=1)
        member = session.party.members[0]
        instance = next(item for item in member.inventory.items if _template(item) == "ring_of_regeneration")
        assert session.execute(EquipItem(character_id=member.id, item_id=instance.instance_id)).accepted
        assert held(session, 0, "ring_of_regeneration") == 1
        assert session.ledger.effects, "the ring's effect"
        assert use(session).accepted
        assert held(session, 0, "ring_of_regeneration") == 0
        assert session.ledger.effects == []

    def test_a_payment_of_brought_coin_lowers_the_award_and_the_payers_baseline(self):
        party = build_party()
        party.members[0].inventory.purse = CoinPurse(gp=10)
        fee = FeatureSpec(id="hermit", kind="custom", use=FeatureUseSpec(label="Pay", price=PriceSpec(value_cp=400)))
        session = GameSession.new(party, build(fee), seed=SEED)
        session.execute(EnterDungeon(dungeon_id="hut"))
        snapshot, baseline = session.treasure_snapshot_cp, dict(session.treasure_baselines_cp)
        first = session.party.members[0].id
        assert use(session).accepted
        assert session.treasure_snapshot_cp == snapshot
        assert session.treasure_baselines_cp == {**baseline, first: baseline[first] - 400}

    def test_a_spare_item_pays_before_one_in_use(self):
        act = FeatureUseSpec(label="Give", price=PriceSpec(items=(PriceItemSpec(item_id="sword"),)))
        session = start(build(FeatureSpec(id="hermit", kind="custom", use=act)))
        member = session.party.members[0]
        give(session, 0, item="sword")
        assert session.execute(EquipItem(character_id=member.id, item_id="sword")).accepted
        give(session, 0, item="sword")
        assert held(session, 0, "sword") == 2
        assert use(session).accepted
        assert [_template(item) for item in member.inventory.wielded] == ["sword"]
        assert "sword" not in [_template(item) for item in member.inventory.items]
        assert use(session).accepted, "the sword in hand pays when it's the last one"
        assert held(session, 0, "sword") == 0

    def test_a_cursed_item_in_use_can_be_given(self):
        act = FeatureUseSpec(label="Give", price=PriceSpec(items=(PriceItemSpec(item_id="ring_of_weakness"),)))
        session = start(build(FeatureSpec(id="hermit", kind="custom", use=act)))
        member = session.party.members[0]
        give(session, 0, item="ring_of_weakness")
        ring = next(item for item in member.inventory.items if _template(item) == "ring_of_weakness")
        assert session.execute(EquipItem(character_id=member.id, item_id=ring.instance_id)).accepted
        assert not session.execute(UnequipItem(character_id=member.id, item_id=ring.instance_id)).accepted
        assert use(session).accepted
        assert member.inventory.rings == []

    def test_an_unidentified_item_shows_its_true_name_in_the_price(self):
        act = FeatureUseSpec(label="Give", price=PriceSpec(items=(PriceItemSpec(item_id="ring_of_weakness"),)))
        session = start(build(FeatureSpec(id="hermit", kind="custom", use=act)))
        assert codes(features(session)[0].uses[0]) == ["exploration.feature.cannot_pay"]
        give(session, 0, item="ring_of_weakness")
        ring = next(item for item in session.party.members[0].inventory.items if _template(item) == "ring_of_weakness")
        assert not ring.identified
        offer = features(session)[0].uses[0]
        assert offer.price.items[0].name == load_magic_items().get("ring_of_weakness").display_name
        assert offer.rejections == ()

    def test_a_valuable_given_lowers_its_payers_baseline_by_its_value(self):
        ring = ValuableSpec(id="abbots_ring", kind="jewellery", name="Ring", value_gp=90)
        chest = FeatureSpec(id="chest", kind="treasure_cache", valuables=(ring,))
        act = FeatureUseSpec(label="Give", price=PriceSpec(value_cp=300, items=(RING,)))
        party = build_party()
        party.members[1].inventory.purse = CoinPurse(gp=200)
        session = GameSession.new(party, build(chest, FeatureSpec(id="hermit", kind="custom", use=act)), seed=SEED)
        session.execute(EnterDungeon(dungeon_id="hut"))
        payer = session.party.members[1].id
        assert session.execute(TakeTreasure(feature_id="chest", recipient_id=payer)).accepted
        assert session.treasure_baselines_cp[payer] == 20_000
        assert use(session).accepted
        assert session.treasure_baselines_cp[payer] == 20_000 - 300 - 9_000

    @pytest.mark.parametrize(("by_price", "treasure_xp"), [(True, 400), (False, 500)])
    def test_a_payer_who_leaves_takes_only_unspent_brought_coin_off_the_award(self, by_price, treasure_xp):
        fee = FeatureSpec(id="hermit", kind="custom", use=FeatureUseSpec(label="Pay", price=PriceSpec(value_cp=10_000)))
        party = build_party()
        party.members[0].inventory.purse = CoinPurse(gp=100)
        session = GameSession.new(party, build(fee), seed=SEED)
        session.execute(EnterDungeon(dungeon_id="hut"))
        payer = session.party.members[0].id
        give(session, 0, coins=Coins(gp=100))
        give(session, 1, coins=Coins(gp=500))
        paid = use(session) if by_price else session.execute(RemoveCoins(character_id=payer, value_cp=10_000))
        assert paid.accepted
        assert session.execute(RemoveMember(character_id=payer)).accepted
        assert session.award_adventure_xp()[0].treasure_xp == treasure_xp

    def test_a_price_survives_save_load_and_replay(self):
        party = build_party()
        starting = copy.deepcopy(party_to_document(party.members))
        adventure = build(HERMIT)
        session = GameSession.new(party, adventure, seed=SEED)
        session.execute(EnterDungeon(dungeon_id="hut"))
        give(session, 0, coins=Coins(gp=20), item="torch", quantity=6)
        listed = features(session)[0].uses
        restored = load_game(json.loads(frozen(session)))
        assert features(restored)[0].uses == listed, "a handle outlives a save"
        for game in (session, restored):
            assert use(game, listed[1].id).accepted
        assert frozen(restored) == frozen(session)
        replayed = replay_game(SEED, starting, adventure, Ruleset(), list(session.command_log))
        assert (
            save_game(replayed)["payload"]["party_state"]["party"]
            == save_game(session)["payload"]["party_state"]["party"]
        )


GUIDE = CharacterSpec(id="guide", name="Brenna", class_id="dwarf", level=3, appears_as="fighter", item_ids=())


class TestConditions:
    def ask(self, session, condition) -> bool:
        return session._condition_holds(condition)

    def test_any_of(self):
        session = start(build(HERMIT))
        either = AnyOfCondition(
            conditions=(FlagEqualsCondition(key="a", value=1), FlagAtLeastCondition(key="b", value=2))
        )
        assert not self.ask(session, either)
        assert self.ask(session, either.model_copy(update={"negate": True}))
        session.execute(SetFlag(key="b", value=2))
        assert self.ask(session, either)
        assert not self.ask(session, either.model_copy(update={"negate": True}))

    def test_party_coin_counts_every_purse(self):
        session = start(build(HERMIT))
        assert not self.ask(session, PartyCoinCondition(value_cp=250))
        give(session, 0, coins=Coins(gp=2))
        give(session, 3, coins=Coins(sp=5))
        assert session.spendable_coin_cp == 250
        assert self.ask(session, PartyCoinCondition(value_cp=250))
        assert not self.ask(session, PartyCoinCondition(value_cp=251))
        assert self.ask(session, PartyCoinCondition(value_cp=251, negate=True))
        gem = GrantValuable(character_id=session.party.members[0].id, kind="gem", value_gp=500)
        assert session.execute(gem).accepted
        assert session.execute(DamageMember(character_id=session.party.members[3].id, amount=500)).accepted
        assert session.spendable_coin_cp == 250, "a gem doesn't count, and a dead member's purse does"

    def test_member_matches_one_living_member_on_every_field(self):
        session = start(build(HERMIT, characters=(GUIDE,)))
        first = session.party.members[0]
        here = MemberCondition(class_id=first.class_id, alignment=first.alignment, min_level=1)
        assert self.ask(session, here)
        assert not self.ask(session, MemberCondition(class_id=first.class_id, min_level=9))
        other = next(kind for kind in Alignment if all(kind is not m.alignment for m in session.party.members))
        assert not self.ask(session, MemberCondition(alignment=other))
        assert not self.ask(session, MemberCondition(character_ref="guide"))
        session.execute(JoinParty(character_ref="guide"))
        assert self.ask(session, MemberCondition(character_ref="guide", class_id="dwarf", min_level=3))
        session.execute(LeaveParty(character_ref="guide"))
        assert not self.ask(session, MemberCondition(character_ref="guide"))
        for member in session.party.members:
            session.execute(DamageMember(character_id=member.id, amount=500))
        assert not self.ask(session, here)

    @pytest.mark.parametrize("state", ["asleep", "paralysed", "petrified"])
    def test_a_helpless_member_counts_as_living(self, state):
        session = start(build(HERMIT))
        cleric = next(member for member in session.party.members if member.class_id == "cleric")
        assert session.execute(SetMemberCondition(character_id=cleric.id, condition=state)).accepted
        assert self.ask(session, MemberCondition(class_id="cleric"))

    def test_a_missing_argument_raises(self):
        for condition in (PartyCoinCondition(value_cp=1), MemberCondition(character_ref="x")):
            for asked in (condition, AnyOfCondition(conditions=(condition,))):
                with pytest.raises(ValueError):
                    condition_holds(asked, members=[], flags={}, ledger=EffectsLedger())

    def test_a_door_gate_needs_every_condition_and_takes_every_toll(self):
        tolls = tuple(HasItemCondition(item_id=item, consumes=True) for item in ("torch", "holy_water"))
        door = DoorSpec(requires=GateSpec(conditions=(*tolls, FlagEqualsCondition(key="paid", value=True))))
        session = start(build(HERMIT, door=door))
        session.execute(MoveParty(direction=Direction.EAST))
        give(session, 0, item="torch")
        give(session, 1, item="holy_water")
        assert codes(session.execute(OpenDoor(direction=Direction.EAST))) == ["exploration.door.gate_refused"]
        assert held(session, 0, "torch") == 1
        session.execute(SetFlag(key="paid", value=True))
        result = session.execute(OpenDoor(direction=Direction.EAST))
        assert [event.item_id for event in result.events if isinstance(event, ItemConsumedEvent)] == [
            "torch",
            "holy_water",
        ]
        assert held(session, 0, "torch") == held(session, 1, "holy_water") == 0

    def test_a_trigger_clause_takes_the_new_conditions(self):
        condition = AnyOfCondition(conditions=(PartyCoinCondition(value_cp=100), TimeOfDayCondition(period="night")))
        rich = TriggerSpec(
            id="rich",
            when=FlagSetPattern(key="go"),
            conditions=(condition,),
            repeatable=True,
            consequences=(AwardXP(character_id="@first", amount=1),),
        )
        session = start(build(HERMIT, triggers=(rich,)))
        session.execute(SetFlag(key="go", value=1))
        assert session.fired_triggers == []
        give(session, 0, coins=Coins(gp=1))
        session.execute(SetFlag(key="go", value=2))
        assert session.fired_triggers == ["rich"]


class TestRollFlag:
    def test_it_rolls_on_the_adjudication_stream_and_stores_the_total(self):
        one, two = start(build(HERMIT)), start(build(HERMIT))
        rolled, stored = one.execute(RollFlag(key="rumour", expression="1d3")).events
        (alone,) = two.execute(RollDice(expression="1d3")).events
        assert rolled.rolls == alone.rolls and one.flags["rumour"] == stored.value == rolled.total == alone.total
        assert rolled.visibility is stored.visibility is Visibility.REFEREE
        assert one.flag_rounds["rumour"] == one.clock.rounds
        streams = [save_game(game)["payload"]["run"]["rng_streams"] for game in (one, two)]
        assert streams[0] == streams[1], "only the referee's stream moved"
        assert ADJUDICATION_STREAM in json.dumps(streams[0])

    def test_the_total_is_stored_as_rolled(self):
        session = start(build(HERMIT))
        session.execute(RollFlag(key="low", expression="1d4-10"))
        assert session.flags["low"] < 0
        with pytest.raises(ValidationError):
            RollFlag(key="x", expression="nope")
        with pytest.raises(ValidationError):
            RollFlag(key="", expression="1d6")

    def test_a_rumour_is_a_consequence_that_other_triggers_read(self):
        asked = TriggerSpec(
            id="ask",
            when=FeatureUsedPattern(dungeon_id="hut", level_number=1, feature_id="hermit", use_id="ask_well"),
            consequences=(RollFlag(key="rumour", expression="1d3"),),
        )
        rumours = [
            TriggerSpec(
                id=f"rumour-{face}",
                when=FlagSetPattern(key="rumour", value=face),
                narrative=NarrativeBlock(journal=f"Rumour {face}."),
            )
            for face in (1, 2, 3)
        ]
        session = start(build(HERMIT, triggers=(asked, *rumours)))
        use(session, "ask_well")
        assert session.fired_triggers == ["ask", f"rumour-{session.flags['rumour']}"]

    def test_it_is_legal_in_every_mode_but_returning(self):
        assert RollFlag.allowed_modes == frozenset(SessionMode) - {SessionMode.RETURNING}


class TestValidation:
    def errors(self, adventure: Adventure) -> str:
        with pytest.raises(ContentValidationError) as caught:
            validate_adventure(adventure, load_monsters(), load_equipment())
        return str(caught.value)

    def test_the_hermit_is_valid(self):
        validate_adventure(build(HERMIT), load_monsters(), load_equipment())

    def test_a_pattern_on_an_unknown_use(self):
        when = FeatureUsedPattern(dungeon_id="hut", level_number=1, feature_id="hermit", use_id="sing")
        trigger = TriggerSpec(id="t", when=when, consequences=(SetFlag(key="a", value=1),))
        assert "unknown use 'sing'" in self.errors(build(HERMIT, triggers=(trigger,)))

    def test_a_price_on_an_unknown_item_never_loads(self):
        priced = FeatureUseSpec(label="Pay", price=PriceSpec(items=(PriceItemSpec(item_id="grue"),)))
        adventure = build(FeatureSpec(id="hermit", kind="custom", use=priced))
        assert "price references unknown item 'grue'" in self.errors(adventure)
        document = save_game(start(build(HERMIT)))
        saved = json.dumps(document).replace('"item_id": "torch", "quantity": 3', '"item_id": "grue", "quantity": 3')
        assert saved != json.dumps(document)
        with pytest.raises((ContentValidationError, SaveVersionError)):
            load_game(json.loads(saved))

    def test_a_price_for_two_of_a_valuable(self):
        ring = ValuableSpec(id="abbots_ring", kind="jewellery", name="Ring", value_gp=90)
        chest = FeatureSpec(id="chest", kind="treasure_cache", valuables=(ring,))
        two = PriceSpec(items=(PriceItemSpec(item_id="abbots_ring", quantity=2),))
        hermit = FeatureSpec(id="hermit", kind="custom", use=FeatureUseSpec(label="Give", price=two))
        assert "one object" in self.errors(build(chest, hermit))

    @pytest.mark.parametrize(
        ("condition", "message"),
        [
            (MemberCondition(class_id="bard"), "unknown class 'bard'"),
            (MemberCondition(character_ref="nobody"), "unknown character 'nobody'"),
            (MemberCondition(class_id="halfling", min_level=9), "highest level is 8"),
            (HasItemCondition(item_id="grue"), "unknown item 'grue'"),
        ],
    )
    def test_every_place_for_a_condition_is_checked(self, condition, message):
        either = AnyOfCondition(conditions=(FlagEqualsCondition(key="a", value=1), condition))
        gate = GateSpec(conditions=(condition,))
        places = [
            build(HERMIT, door=DoorSpec(requires=gate)),
            build(HERMIT, door=DoorSpec(requires=GateSpec(condition=either))),
            build(FeatureSpec(id="h", kind="custom", shown_when=(condition,))),
            build(FeatureSpec(id="h", kind="custom", use=FeatureUseSpec(label="x", shown_when=(either,)))),
            build(FeatureSpec(id="h", kind="custom", use=FeatureUseSpec(label="x", requires=gate))),
            build(
                FeatureSpec(id="h", kind="custom", description_when=(DescriptionVariant(condition=either, text="x"),))
            ),
            build(HERMIT, triggers=(TriggerSpec(id="t", when=FlagSetPattern(key="a"), conditions=(either,)),)),
        ]
        for adventure in places:
            assert message in self.errors(adventure)


def test_a_toll_on_a_door_is_a_use_that_sets_the_flag_the_gate_reads():
    toll = FeatureSpec(
        id="keeper", kind="custom", use=FeatureUseSpec(label="Pay the toll", price=PriceSpec(value_cp=50))
    )
    paid = TriggerSpec(
        id="paid",
        when=FeatureUsedPattern(dungeon_id="hut", level_number=1, feature_id="keeper"),
        consequences=(SetFlag(key="toll", value="paid"),),
    )
    door = DoorSpec(requires=GateSpec(condition=FlagEqualsCondition(key="toll", value="paid")))
    session = start(build(toll, triggers=(paid,), door=door))
    session.execute(MoveParty(direction=Direction.EAST))
    give(session, 2, coins=Coins(gp=1))
    assert use(session, feature_id="keeper").accepted
    assert session.party.members[2].inventory.purse == CoinPurse(ep=1)
    assert session.execute(OpenDoor(direction=Direction.EAST)).accepted


def leaving(session: GameSession, index: int) -> list[tuple[str, str | None]]:
    """What stops a member who takes everything along from leaving: each refusal's code and item."""
    result = session.execute(RemoveMember(character_id=session.party.members[index].id))
    return [(rejection.code, rejection.params.get("item")) for rejection in result.rejections]


class TestLeavingWithWhatAUseNeeds:
    @pytest.mark.parametrize("item_id", ["crowbar", "potion_of_healing"])
    @pytest.mark.parametrize("place", ["gate", "use_shown_when", "feature_shown_when"])
    def test_an_item_in_a_gate_or_a_shown_when_stays(self, place, item_id):
        condition = HasItemCondition(item_id=item_id)
        use_fields = {
            "gate": {"requires": GateSpec(condition=condition)},
            "use_shown_when": {"shown_when": (condition,)},
        }.get(place, {})
        shown_when = (condition,) if place == "feature_shown_when" else ()
        act = FeatureUseSpec(label="Trade", **use_fields)
        session = start(build(FeatureSpec(id="hermit", kind="custom", use=act, shown_when=shown_when)))
        give(session, 1, item=item_id)
        assert leaving(session, 1) == [("party.remove.carries_quest_item", item_id)]
        assert leaving(session, 2) == [], "a member without the item goes"

    def test_an_item_a_negated_shown_when_names_doesnt_stay(self):
        condition = HasItemCondition(item_id="crowbar", negate=True)
        session = start(build(FeatureSpec(id="hermit", kind="custom", use=WELL, shown_when=(condition,))))
        give(session, 1, item="crowbar")
        assert leaving(session, 1) == []

    def test_every_copy_of_a_priced_magic_item_stays(self):
        act = FeatureUseSpec(label="Trade", price=PriceSpec(items=(PriceItemSpec(item_id="potion_of_healing"),)))
        session = start(build(FeatureSpec(id="hermit", kind="custom", use=act)))
        for index in (0, 1):
            give(session, index, item="potion_of_healing")
        for index in (0, 1):
            assert leaving(session, index) == [("party.remove.carries_quest_item", "potion_of_healing")]

    def test_a_priced_valuable_stays(self):
        ring = ValuableSpec(id="abbots_ring", kind="jewellery", name="Ring", value_gp=90)
        chest = FeatureSpec(id="chest", kind="treasure_cache", valuables=(ring,))
        act = FeatureUseSpec(label="Trade", price=PriceSpec(items=(RING,)))
        session = start(build(chest, FeatureSpec(id="hermit", kind="custom", use=act)))
        taker = session.party.members[1].id
        assert session.execute(TakeTreasure(feature_id="chest", recipient_id=taker)).accepted
        assert leaving(session, 1) == [("party.remove.carries_quest_item", "abbots_ring")]

    def test_priced_gear_that_town_sells_doesnt_stay(self):
        session = start(build(HERMIT))
        give(session, 1, item="torch")
        assert leaving(session, 1) == []


def test_an_unable_party_is_refused_after_the_use_is_named():
    session = start(build(HERMIT))
    for member in session.party.members:
        session.execute(SetMemberCondition(character_id=member.id, condition="paralysed", rounds=60))
    refused_untouched(session, "exploration.feature.use_unknown", "ask_grave")
    refused_untouched(session, "exploration.feature.nobody_able_to_act", "ask_well")

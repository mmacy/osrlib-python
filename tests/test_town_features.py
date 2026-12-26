"""The town's features and services, a sale that triggers hear, the valuables a party can't sell, and an item's text.

An act in town works as one in a dungeon does. A town that lists its places offers only their kinds. The session
refuses to sell a valuable the adventure still depends on, unless something hears the sale (issues #905, #802, #900).
"""

import json
from typing import get_args

import pytest
from pydantic import ValidationError

from crawl_fixtures import DEN_REF, build_den_adventure, build_party
from osrlib.core.character import party_to_document
from osrlib.core.events import Visibility
from osrlib.core.items import CoinPurse, Coins, GearTemplate, WeaponTemplate
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.crawl import commands as commands_module
from osrlib.crawl.adventure import (
    Adventure,
    CharacterSpec,
    TownRetainers,
    TownServiceSpec,
    TownSpec,
    validate_adventure,
)
from osrlib.crawl.commands import (
    Command,
    CompleteObjective,
    DismissRetainer,
    EndExpedition,
    EnrolRecruit,
    EnterDungeon,
    ExchangeCoins,
    GiveItems,
    GrantCoins,
    GrantItem,
    GrantValuable,
    JoinParty,
    LeaveAdventure,
    LeaveBehind,
    MarkTriggerFired,
    MoveParty,
    OfferRetainer,
    PartWays,
    PurchaseEquipment,
    PurchaseHealing,
    Rejoin,
    RemoveMember,
    ResolveArea,
    Rest,
    RollRecruit,
    SeekRetainers,
    SellTreasure,
    SessionMode,
    SetFlag,
    SettleRetainers,
    TakeTreasure,
    TownServiceKind,
    TravelToTown,
    UseFeature,
)
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DungeonSpec,
    Edge,
    EdgeKind,
    FeatureSpec,
    FeatureUseSpec,
    KeyedEncounter,
    KeyedMonster,
    LevelSpec,
    PriceItemSpec,
    PriceSpec,
    TrapSpec,
    ValuableSpec,
    WanderingSpec,
)
from osrlib.crawl.events import FeatureUsedEvent, RestEndedEvent, TreasureSoldEvent, player_copy
from osrlib.crawl.gates import (
    AnyOfCondition,
    ConditionSpec,
    FlagEqualsCondition,
    GateSpec,
    HasItemCondition,
    KeyedGroupCondition,
    PartyCoinCondition,
)
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.party import Party
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import WANDERING_STREAM, GameSession
from osrlib.crawl.triggers import (
    AreaEnteredPattern,
    FeatureUsedPattern,
    FlagSetPattern,
    ItemAcquiredPattern,
    TreasureSoldPattern,
    TriggerSpec,
)
from osrlib.crawl.views import PlayerView, build_player_view, build_referee_view
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game

SEED = 5
RULESETS = {"present": Ruleset(), "absent": Ruleset(referee="absent")}
RULESET = RULESETS["present"]


@pytest.fixture(autouse=True, params=RULESETS)
def referee(request, monkeypatch) -> str:
    """Run every test with and without a referee, because nothing in town depends on whether the game has one."""
    monkeypatch.setitem(globals(), "RULESET", RULESETS[request.param])
    return request.param


JOB = FeatureUseSpec(id="ask_job", label="Ask about the job", narrative=NarrativeBlock(success="Bring me the idol."))
REWARD = FeatureUseSpec(
    id="ask_reward",
    label="Ask for the reward",
    shown_when=(FlagEqualsCondition(key="job", value="done"),),
)
RUMOUR = FeatureUseSpec(
    id="buy_rumour",
    label="Buy a rumour",
    turns=2,
    price=PriceSpec(value_cp=500),
    narrative=NarrativeBlock(success="The bridge is out.", refusal="No coin, no talk."),
)
PATRON = FeatureSpec(id="patron", kind="custom", description="The patron waits.", uses=(JOB, REWARD, RUMOUR))
IDOL = ValuableSpec(id="idol", kind="gem", name="Idol", value_gp=500)
PEARL = ValuableSpec(id="pearl", kind="gem", name="Pearl", value_gp=50)
LETTER = GearTemplate(
    id="letter", name="Sealed letter", weight_coins=0, cost_gp=0, description="Meet me at the mill. Burn this."
)
SHOP = TownServiceSpec(kind="outfitter", name="Odd's Chandlery", description="Rope and oil.")

RETURN_THE_IDOL = QuestSpec(
    id="return",
    name="Return the idol",
    activation=TriggerClause(pattern=ItemAcquiredPattern(item_id="idol")),
    objectives=(
        ObjectiveSpec(
            id="placed",
            when=TriggerClause(
                pattern=AreaEnteredPattern(dungeon_id="d", level_number=1, area_id="shrine"),
                conditions=(HasItemCondition(item_id="idol"),),
            ),
        ),
    ),
    concludes_adventure=True,
)
SOLD = TriggerClause(pattern=TreasureSoldPattern(item_id="idol"))


def build(*, town: dict | None = None, **fields) -> Adventure:
    """A town one turn from a corridor with an idol and a pearl in the second cell and a shrine in the fourth."""
    niche = FeatureSpec(id="niche", kind="treasure_cache", cell=(1, 0), valuables=(IDOL, PEARL))
    level = LevelSpec(
        number=1,
        width=4,
        height=1,
        entrance=(0, 0),
        edges={f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in (1, 2, 3)},
        areas=(
            AreaSpec(id="vault", cells=((1, 0),), features=(niche,)),
            AreaSpec(id="shrine", cells=((3, 0),)),
        ),
        wandering=WanderingSpec(chance_in_six=0),
    )
    return Adventure(
        name="A",
        town=TownSpec(name="T", travel_turns={"d": 1}, **(town or {})),
        dungeons=(DungeonSpec(id="d", levels=(level,)),),
        **fields,
    )


def start(adventure: Adventure | None = None, *, party: Party | None = None) -> GameSession:
    session = GameSession.new(party or build_party(), adventure or build(), seed=SEED, ruleset=RULESET)
    for member in session.party.members:
        member.inventory.purse = CoinPurse()
    session.register_listener(Interpreter(session))
    return session


def fetch(session: GameSession) -> dict[str, str]:
    """Bring the idol and the pearl back to town, and return each one's instance id by its authored id."""
    for command in (
        EnterDungeon(dungeon_id="d"),
        MoveParty(direction=Direction.EAST),
        TakeTreasure(feature_id="niche"),
        MoveParty(direction=Direction.WEST),
        TravelToTown(),
    ):
        assert session.execute(command).accepted
    return {
        piece.authored_id: piece.instance_id for member in session.party.members for piece in member.inventory.valuables
    }


def codes(result) -> list[str]:
    return [rejection.code for rejection in result.rejections]


def frozen(session: GameSession) -> str:
    return json.dumps([save_game(session), session.streams.export_states()], sort_keys=True, default=str)


def refused_untouched(session: GameSession, command: Command, code: str):
    """Check that a command is refused with one code and leaves the game as it was, and return the rejection."""
    before = frozen(session)
    result = session.execute(command)
    assert codes(result) == [code] and result.events == ()
    assert frozen(session) == before, "no coin, draw, time, or trigger"
    return result.rejections[0]


def pay(session: GameSession, gp: int) -> None:
    member = session.party.members[0].id
    assert session.execute(GrantCoins(character_id=member, coins=Coins(gp=gp))).accepted


def problems(adventure: Adventure) -> str:
    with pytest.raises(ContentValidationError) as caught:
        validate_adventure(adventure, load_monsters(), load_equipment())
    return str(caught.value)


def valid(adventure: Adventure) -> None:
    validate_adventure(adventure, load_monsters(), load_equipment())


def on(pattern, *consequences, **fields) -> TriggerSpec:
    return TriggerSpec(id="t", when=pattern, consequences=consequences, **fields)


ASKED = FeatureUsedPattern(feature_id="patron", use_id="ask_job")


class TestTownFeatures:
    def test_the_view_lists_the_acts_and_no_authored_id(self):
        session = start(build(town={"features": (PATRON,)}))
        view = build_player_view(session)
        (patron,) = view.town_features
        assert (patron.kind, patron.description, patron.cell, patron.area_id) == (
            "custom",
            "The patron waits.",
            None,
            None,
        )
        assert [act.label for act in patron.uses] == ["Ask about the job", "Buy a rumour"]
        assert [[r.code for r in act.rejections] for act in patron.uses] == [[], ["exploration.feature.cannot_pay"]]
        assert patron.id.startswith("feature:") and all(act.id.startswith("use:") for act in patron.uses)
        dumped = view.model_dump_json()
        assert not any(authored in dumped for authored in ('patron"', "ask_job", "ask_reward", "buy_rumour"))

    def test_an_act_by_handle_reports_itself_and_fires_its_trigger(self):
        trigger = on(ASKED, SetFlag(key="job", value="done"))
        session = start(build(town={"features": (PATRON,)}, triggers=(trigger,)))
        (patron,) = build_player_view(session).town_features
        result = session.execute(UseFeature(feature_id=patron.id, use_id=patron.uses[0].id))
        (event,) = [event for event in result.events if isinstance(event, FeatureUsedEvent)]
        assert (event.dungeon_id, event.level_number, event.area_id) == (None, None, None)
        assert (event.feature_id, event.use_id, event.narrative) == ("patron", "ask_job", "Bring me the idol.")
        copy = player_copy(event)
        assert (copy.feature_id, copy.use_id) == ("", "")
        assert (copy.feature_handle, copy.use_handle) == (patron.id, patron.uses[0].id)
        assert session.flags["job"] == "done"
        labels = [act.label for act in build_player_view(session).town_features[0].uses]
        assert "Ask for the reward" in labels
        assert format_message(copy)

    def test_a_price_and_the_turns_are_spent_with_no_wandering_check(self):
        session = start(build(town={"features": (PATRON,)}))
        pay(session, 6)
        rounds = session.clock.rounds
        result = session.execute(UseFeature(feature_id="patron", use_id="buy_rumour"))
        assert result.accepted
        assert session.party.members[0].inventory.purse.value_cp == 100
        assert session.clock.rounds - rounds == 120
        assert WANDERING_STREAM not in session.streams.export_states() and session.mode is SessionMode.TOWN

    @pytest.mark.parametrize(
        ("feature_id", "use_id", "code"),
        [
            ("patron", "buy_rumour", "exploration.feature.cannot_pay"),
            ("patron", "ask_reward", "exploration.feature.use_unknown"),
            ("patron", None, "exploration.feature.use_required"),
            ("niche", None, "exploration.feature.unknown"),
            ("pile", None, "exploration.feature.unknown"),
            ("nobody", None, "exploration.feature.unknown"),
        ],
    )
    def test_a_refused_act_changes_nothing(self, feature_id, use_id, code):
        session = start(build(town={"features": (PATRON,)}))
        refused_untouched(session, UseFeature(feature_id=feature_id, use_id=use_id), code)

    def test_a_town_act_is_out_of_reach_in_the_dungeon(self):
        session = start(build(town={"features": (PATRON,)}))
        (patron,) = build_player_view(session).town_features
        assert session.execute(EnterDungeon(dungeon_id="d")).accepted
        refused_untouched(session, UseFeature(feature_id=patron.id), "exploration.feature.unknown")
        (away,) = build_player_view(session).town_features
        assert away.id == patron.id and all(act.rejections == () for act in away.uses)

    def test_a_dungeon_and_the_town_can_share_an_id(self):
        level = build().dungeons[0].levels[0]
        twin = PATRON.model_copy(update={"id": "patron", "cell": (0, 0)})
        level = level.model_copy(update={"features": (twin,)})
        adventure = build(town={"features": (PATRON,)}, triggers=(on(ASKED, SetFlag(key="heard", value=True)),))
        adventure = adventure.model_copy(update={"dungeons": (DungeonSpec(id="d", levels=(level,)),)})
        valid(adventure)
        session = start(adventure)
        handles = build_referee_view(session).feature_handles
        assert handles["town:patron"] != handles["d:1:patron"]
        assert session.execute(EnterDungeon(dungeon_id="d")).accepted
        assert session.execute(UseFeature(feature_id="patron", use_id="ask_job")).accepted
        assert "heard" not in session.flags, "the pattern names the town's patron"

    def test_a_feature_not_shown_is_unknown(self):
        hidden = PATRON.model_copy(update={"shown_when": (FlagEqualsCondition(key="met", value=True),)})
        session = start(build(town={"features": (hidden,)}))
        assert build_player_view(session).town_features == ()
        refused_untouched(session, UseFeature(feature_id="patron", use_id="ask_job"), "exploration.feature.unknown")
        assert session.execute(SetFlag(key="met", value=True)).accepted
        assert session.execute(UseFeature(feature_id="patron", use_id="ask_job")).accepted

    def test_a_save_and_a_replay_agree(self):
        adventure = build(town={"features": (PATRON,)})
        party = build_party()
        starting = party_to_document(party.members)
        session = start(adventure, party=party)
        handle = build_player_view(session).town_features[0].id
        assert session.execute(UseFeature(feature_id=handle, use_id="ask_job")).accepted
        loaded = load_game(json.loads(json.dumps(save_game(session))))
        assert build_player_view(loaded).town_features[0].id == handle
        replayed = replay_game(SEED, starting, adventure, RULESET, list(session.command_log))
        assert (
            save_game(replayed)["payload"]["party_state"]["party"]
            == save_game(session)["payload"]["party_state"]["party"]
        )
        assert replayed.clock.rounds == session.clock.rounds

    def test_nobody_leaves_with_what_an_act_in_town_needs(self):
        gate = GateSpec(condition=HasItemCondition(item_id="letter"))
        deliver = FeatureUseSpec(id="deliver", label="Deliver the letter", requires=gate)
        patron = FeatureSpec(id="patron", kind="custom", use=deliver)
        session = start(build(town={"features": (patron,)}, items=(LETTER,)))
        member = session.party.members[0].id
        assert session.execute(GrantItem(character_id=member, item_id="letter")).accepted
        result = session.execute(RemoveMember(character_id=member, reason="departed"))
        assert codes(result) == ["party.remove.carries_quest_item"]

    @pytest.mark.parametrize(
        ("fields", "word"),
        [
            ({"kind": "construction_trick"}, "custom"),
            ({"kind": "treasure_cache"}, "custom"),
            ({"kind": "custom", "cell": (0, 0)}, "cell"),
            ({"kind": "custom", "trap": TrapSpec(kind="treasure", trigger="open", effect={"damage": "1d6"})}, "trap"),
            ({"kind": "custom", "valuables": (IDOL,)}, "treasure"),
            ({"kind": "custom", "coins": Coins(gp=1)}, "treasure"),
            ({"kind": "custom", "item_ids": ("torch",)}, "treasure"),
            ({"id": "pile", "kind": "custom"}, "pile"),
        ],
    )
    def test_a_town_refuses_what_only_a_map_has(self, fields, word):
        with pytest.raises(ValidationError, match=word):
            TownSpec(name="T", features=(FeatureSpec(**{"id": "x", **fields}),))

    def test_ids_are_unique_in_the_town(self):
        with pytest.raises(ValidationError, match="unique"):
            TownSpec(name="T", features=(PATRON, PATRON))

    def test_a_pattern_names_a_whole_place(self):
        with pytest.raises(ValidationError, match="neither"):
            FeatureUsedPattern(dungeon_id="d", feature_id="patron")
        with pytest.raises(ValidationError, match="neither"):
            FeatureUsedPattern(level_number=1, feature_id="patron")

    def test_validation_reports_what_nothing_resolves(self):
        gate = GateSpec(condition=HasItemCondition(item_id="no_such_key"))
        price = PriceSpec(items=(PriceItemSpec(item_id="no_such_coin"),))
        bad = FeatureSpec(id="patron", kind="custom", use=FeatureUseSpec(id="a", label="A", requires=gate, price=price))
        report = problems(build(town={"features": (bad,)}))
        assert "no_such_key" in report and "no_such_coin" in report
        assert report.count("no_such_coin") == 1
        for pattern, word in (
            (FeatureUsedPattern(feature_id="nobody"), "'nobody' in the town"),
            (FeatureUsedPattern(feature_id="patron", use_id="sing"), "'sing'"),
            (FeatureUsedPattern(feature_id="mute"), "no use"),
        ):
            mute = FeatureSpec(id="mute", kind="custom", description="A statue.")
            adventure = build(town={"features": (PATRON, mute)}, triggers=(on(pattern),))
            assert word in problems(adventure)

    def test_a_session_never_starts_with_a_price_nothing_resolves(self):
        price = PriceSpec(items=(PriceItemSpec(item_id="no_such_coin"),))
        bad = FeatureSpec(id="patron", kind="custom", use=FeatureUseSpec(label="A", price=price))
        with pytest.raises(ContentValidationError, match="no_such_coin"):
            GameSession.new(build_party(), build(town={"features": (bad,)}), seed=SEED)

    def test_a_reference_the_town_and_a_dungeon_would_share_is_reported(self):
        town = {"features": (PATRON.model_copy(update={"id": "1:patron"}),)}
        level = build().dungeons[0].levels[0]
        twin = PATRON.model_copy(update={"cell": (0, 0)})
        dungeon = DungeonSpec(id="town", levels=(level.model_copy(update={"features": (twin,)}),))
        adventure = build(town=town).model_copy(update={"dungeons": (dungeon,)})
        adventure = adventure.model_copy(update={"town": adventure.town.model_copy(update={"travel_turns": {}})})
        assert "town:1:patron" in problems(adventure)


GATED = {
    TownServiceKind.OUTFITTER: (PurchaseEquipment,),
    TownServiceKind.TREASURE_BUYER: (SellTreasure,),
    TownServiceKind.MONEY_CHANGER: (ExchangeCoins,),
    TownServiceKind.TEMPLE: (PurchaseHealing,),
    TownServiceKind.HIRING_HALL: (SeekRetainers, OfferRetainer),
}


GATED_ACT = GateSpec(
    condition=FlagEqualsCondition(key="password", value=True), narrative=NarrativeBlock(refusal="Who sent you?")
)
ACTS = (
    FeatureUseSpec(id="open", label="Open"),
    FeatureUseSpec(id="gated", label="Gated", requires=GATED_ACT),
    FeatureUseSpec(
        id="priced",
        label="Priced",
        price=PriceSpec(value_cp=500),
        narrative=NarrativeBlock(refusal="No coin, no talk."),
    ),
    FeatureUseSpec(id="hidden", label="Hidden", shown_when=(FlagEqualsCondition(key="told", value=True),)),
    FeatureUseSpec(id="both", label="Both", requires=GATED_ACT, price=PriceSpec(value_cp=500)),
)
MODES = ["town", "exploring", "encounter"]


class TestAnActInEveryMode:
    """The same feature stands in the town and in the den, and one table of acts is tried in each mode."""

    def session_in(self, mode: str, turns: int = 0) -> GameSession:
        acts = tuple(act.model_copy(update={"turns": turns}) for act in ACTS)
        elder = FeatureSpec(id="elder", kind="custom", uses=acts)
        goblins = KeyedEncounter(
            monsters=(KeyedMonster(template_id="goblin", count_fixed=3),),
            stance=ReactionResult.INDIFFERENT,
            aware=True,
            party_aware=True,
        )
        adventure = build_den_adventure(goblins)
        (dungeon,) = adventure.dungeons
        level, below = dungeon.levels
        (den,) = level.areas
        level = level.model_copy(update={"areas": (den.model_copy(update={"features": (*den.features, elder)}),)})
        dungeon = dungeon.model_copy(update={"levels": (level, below)})
        town = TownSpec(name="T", features=(elder,))
        session = start(adventure.model_copy(update={"dungeons": (dungeon,), "town": town}))
        if mode != "town":
            assert session.execute(EnterDungeon(dungeon_id="den")).accepted
            for _ in range(6):
                assert session.execute(MoveParty(direction=Direction.EAST)).accepted
        if mode == "exploring":
            assert session.execute(PartWays()).accepted
        assert session.mode.value == mode
        return session

    def offers(self, session: GameSession, mode: str) -> dict:
        view = build_player_view(session)
        features = view.town_features if mode == "town" else [f for level in view.explored for f in level.features]
        (elder,) = [feature for feature in features if feature.kind == "custom"]
        return {act.label: (elder.id, act) for act in elder.uses}

    @pytest.mark.parametrize("mode", MODES)
    @pytest.mark.parametrize(
        ("label", "code", "refusal"),
        [
            ("Open", None, None),
            ("Gated", "gate_refused", "Who sent you?"),
            ("Priced", "cannot_pay", "No coin, no talk."),
            ("Both", "gate_refused", "Who sent you?"),
        ],
    )
    def test_the_view_and_the_command_agree(self, mode, label, code, refusal):
        session = self.session_in(mode)
        feature_id, act = self.offers(session, mode)[label]
        command = UseFeature(feature_id=feature_id, use_id=act.id)
        permission = session.command_permission(command)
        assert permission.allowed and permission.members == ()
        if code is not None:
            rejection = refused_untouched(session, command, f"exploration.feature.{code}")
            assert act.rejections == (rejection,) and rejection.params["refusal"] == refusal
            assert session.execute(SetFlag(key="password", value=True)).accepted
            if label == "Both":
                refused_untouched(session, command, "exploration.feature.cannot_pay")
            pay(session, 5)
            _, act = self.offers(session, mode)[label]
        assert act.rejections == ()
        purse = session.spendable_coin_cp
        result = session.execute(command)
        (event,) = [event for event in result.events if isinstance(event, FeatureUsedEvent)]
        assert (event.dungeon_id, event.level_number) == ((None, None) if mode == "town" else ("den", 1))
        assert purse - session.spendable_coin_cp == (500 if label in ("Priced", "Both") else 0)
        assert session.mode.value == mode

    @pytest.mark.parametrize("mode", MODES)
    def test_a_hidden_act_answers_as_a_missing_one(self, mode):
        session = self.session_in(mode)
        assert "Hidden" not in self.offers(session, mode)
        for use_id in ("hidden", "nothing"):
            command = UseFeature(feature_id="elder", use_id=use_id)
            rejection = refused_untouched(session, command, "exploration.feature.use_unknown")
            assert rejection.params == {"feature": "elder", "use": use_id}
        assert session.execute(SetFlag(key="told", value=True)).accepted
        feature_id, act = self.offers(session, mode)["Hidden"]
        assert act.rejections == ()
        assert session.execute(UseFeature(feature_id=feature_id, use_id=act.id)).accepted

    @pytest.mark.parametrize(
        ("mode", "turns", "rounds"),
        [
            ("town", 0, 0),
            ("exploring", 0, 0),
            ("encounter", 0, 1),
            ("town", 2, 120),
            ("exploring", 2, 120),
            ("encounter", 2, 120),
        ],
    )
    def test_the_time_it_takes(self, mode, turns, rounds):
        session = self.session_in(mode, turns)
        before = session.clock.rounds
        assert session.execute(UseFeature(feature_id="elder", use_id="open")).accepted
        assert session.clock.rounds - before == rounds
        assert session.mode.value == mode

    @pytest.mark.parametrize("use_id", ["open", "gated", "priced"])
    def test_only_the_monsters_in_front_of_the_party_have_to_be_calm(self, use_id):
        session = self.session_in("encounter")
        session.encounter.stance = "hostile"
        refused_untouched(session, UseFeature(feature_id="elder", use_id=use_id), "exploration.feature.not_calm")
        refused_untouched(session, UseFeature(feature_id="elder", use_id="hidden"), "exploration.feature.use_unknown")
        town = self.session_in("town")
        assert town.keyed_group_state(DEN_REF) == "present"
        assert town.execute(UseFeature(feature_id="elder", use_id="open")).accepted


class TestServices:
    def commands(self, session: GameSession) -> dict[type[Command], Command]:
        member = session.party.members[0].id
        return {
            PurchaseEquipment: PurchaseEquipment(character_id=member, item_ids=("torch",)),
            SellTreasure: SellTreasure(item_ids=("valuable-0001",)),
            ExchangeCoins: ExchangeCoins(character_id=member, coins=Coins(gp=1), into="sp"),
            PurchaseHealing: PurchaseHealing(character_id=member, service="cure_light_wounds"),
            SeekRetainers: SeekRetainers(),
            OfferRetainer: OfferRetainer(
                character_id=member, applicant_id="applicant-0001", wage_cp_per_day=100, treasure_share_pct=50
            ),
        }

    def test_every_town_command_has_a_kind_or_a_reason_not_to(self):
        """A new town-only command has to be given a kind here or an exemption."""
        exempt = {
            EnterDungeon,
            EndExpedition,
            LeaveAdventure,
            SettleRetainers,
            DismissRetainer,
            LeaveBehind,
            RollRecruit,
            EnrolRecruit,
            Rejoin,
        }
        town_only = {
            cls
            for cls in vars(commands_module).values()
            if isinstance(cls, type)
            and issubclass(cls, Command)
            and getattr(cls, "allowed_modes", None) == frozenset({SessionMode.TOWN})
        }
        gated = {cls: kind for kind, classes in GATED.items() for cls in classes}
        assert town_only == set(gated) | exempt
        assert {cls: cls.town_service for cls in gated} == gated
        assert all(cls.town_service is None for cls in exempt | {UseFeature, Rest, Command})
        assert [kind.value for kind in TownServiceKind] == [
            "outfitter",
            "treasure_buyer",
            "money_changer",
            "temple",
            "hiring_hall",
        ]

    @pytest.mark.parametrize("kind", list(TownServiceKind))
    def test_a_town_offers_only_the_kinds_it_lists(self, kind):
        place = TownServiceSpec(kind=kind, name="The place")
        session = start(build(town={"offered_services": (place, place)}))
        assert session.adventure.town.service_kinds == (kind,)
        for cls, command in self.commands(session).items():
            if cls.town_service is kind:
                assert "town.service.not_offered" not in codes(session.execute(command))
            else:
                rejection = refused_untouched(session, command, "town.service.not_offered")
                assert rejection.params == {"kind": cls.town_service.value}

    def test_a_town_that_lists_none_offers_everything(self):
        session = start()
        assert session.adventure.town.service_kinds == tuple(TownServiceKind)
        for command in self.commands(session).values():
            assert "town.service.not_offered" not in codes(session.execute(command))
        view = build_player_view(session)
        assert view.town_offered_services == () and view.town_service_kinds == tuple(TownServiceKind)

    def test_the_mode_is_checked_first(self):
        session = start(build(town={"offered_services": (SHOP,)}))
        assert session.execute(EnterDungeon(dungeon_id="d")).accepted
        refused_untouched(session, SeekRetainers(), "session.command.wrong_mode")

    def test_the_view_has_the_places_and_answers_as_the_commands_do(self):
        session = start(build(town={"offered_services": (SHOP,), "services": ("a mill",)}))
        view = build_player_view(session)
        (place,) = view.town_offered_services
        assert (place.kind, place.name, place.description) == ("outfitter", "Odd's Chandlery", "Rope and oil.")
        assert view.town_service_kinds == ("outfitter",) and view.town_services == ("a mill",)
        assert [r.code for r in view.town_seek_retainers_rejections] == ["town.service.not_offered"]
        for member in session.party.members:
            for service, answer in view.town_healing_rejections[member.id].items():
                command = PurchaseHealing(character_id=member.id, service=service)
                assert answer == session.execute(command).rejections
            for service, modes in view.town_healing_mode_rejections[member.id].items():
                for mode, answer in modes.items():
                    command = PurchaseHealing(character_id=member.id, service=service, spell_mode=mode)
                    assert answer == session.execute(command).rejections

    def test_the_party_rests_and_leaves_with_no_place_for_it(self):
        session = start(build(town={"offered_services": (SHOP,)}))
        assert session.execute(Rest(kind="turn")).accepted
        assert session.execute(EnterDungeon(dungeon_id="d")).accepted

    def test_a_long_rest_needs_no_place(self):
        """A rest of several days is no service of the town, so one that lists a shop and no temple allows it."""
        session = start(build(town={"offered_services": (SHOP,)}))
        assert [rest.kind for rest in build_player_view(session).rests] == ["turn", "night", "day"]
        rounds = session.clock.rounds
        result = session.execute(Rest(kind="day", days=3))
        ended = result.events[-1]
        assert isinstance(ended, RestEndedEvent) and (ended.reason, ended.days) == ("completed", 3)
        assert session.clock.rounds - rounds == 3 * 8640
        logged = [command.command_type for command in session.command_log]
        assert logged[-4:] == ["rest", "rest", "rest", "conclude_rest"]

    @pytest.mark.parametrize("gp", [0, 30], ids=["nobody can pay", "another member can pay"])
    def test_a_missing_shop_is_refused_before_anyone_pays(self, gp):
        session = start(build(town={"offered_services": (TownServiceSpec(kind="temple", name="Chapel"),)}))
        if gp:
            pay(session, gp)
        buy = PurchaseEquipment(character_id=session.party.members[1].id, item_ids=("sword",))
        rejection = refused_untouched(session, buy, "town.service.not_offered")
        assert rejection.params == {"kind": "outfitter"}

    def test_the_party_shares_the_cost_in_a_town_with_a_shop_and_no_temple(self):
        session = start(build(town={"offered_services": (SHOP,)}))
        pay(session, 30)
        payer, buyer = session.party.members[0].id, session.party.members[1].id
        assert build_player_view(session).town_healing_funds_gp == 30, "a client reads the limit of a purchase from it"
        (event,) = session.execute(PurchaseEquipment(character_id=buyer, item_ids=("sword",))).events
        assert (event.payers, event.payments_gp) == ((payer,), (10,))

    def test_validation_reports_what_the_list_puts_out_of_reach(self):
        town = {"offered_services": (SHOP,), "healing_prices": {"cure_disease": 5}, "retainers": TownRetainers()}
        report = problems(build(town=town))
        assert "no temple" in report and "no hiring_hall" in report
        valid(build(town={**town, "offered_services": ()}))

    def test_the_view_refuses_each_offer_and_sale_the_town_has_no_place_for(self):
        """The maps are in party order, so the view serializes the same in every process."""
        party = build_party()
        session = start(build(town={"retainers": TownRetainers(applicants_dice="1d4+2")}), party=party)
        pieces = fetch(session)
        assert session.execute(SeekRetainers()).accepted
        applicants = [applicant.id for applicant in session.hiring.applicants]
        assert applicants
        town = session.adventure.town.model_copy(update={"offered_services": (SHOP,)})
        session.adventure = session.adventure.model_copy(update={"town": town})
        view = build_player_view(session)
        assert list(view.town_offer_rejections) == [member.id for member in session.party.members]
        for member_id, answers in view.town_offer_rejections.items():
            assert list(answers) == applicants
            for applicant_id, answer in answers.items():
                offer = OfferRetainer(
                    character_id=member_id, applicant_id=applicant_id, wage_cp_per_day=100, treasure_share_pct=50
                )
                assert answer == session.execute(offer).rejections
                assert [(r.code, r.params) for r in answer] == [("town.service.not_offered", {"kind": "hiring_hall"})]
        assert set(view.town_sell_rejections) == set(pieces.values())
        for piece, answer in view.town_sell_rejections.items():
            assert answer == session.execute(SellTreasure(item_ids=(piece,))).rejections
            assert [(r.code, r.params) for r in answer] == [("town.service.not_offered", {"kind": "treasure_buyer"})]

    @pytest.mark.parametrize("site", ["trigger", "activation", "failure", "objective", "reveal"])
    def test_validation_reports_a_sale_that_waits_for_a_buyer_the_town_lacks(self, site):
        """With no buyer the pattern never matches, and a quest that waits for it never ends."""
        adventure = naming_the_sale(site)
        valid(adventure)
        offers = {"offered_services": (SHOP,)}
        lacking = adventure.model_copy(update={"town": adventure.town.model_copy(update=offers)})
        assert "'idol', and the town's offered_services list no treasure_buyer" in problems(lacking)
        buyer = {"offered_services": (SHOP, TownServiceSpec(kind="treasure_buyer", name="The Scales"))}
        valid(adventure.model_copy(update={"town": adventure.town.model_copy(update=buyer)}))

    def test_a_priced_torch_keeps_its_carrier_in_a_party_with_no_shop(self):
        price = PriceSpec(items=(PriceItemSpec(item_id="torch"),))
        patron = FeatureSpec(id="patron", kind="custom", use=FeatureUseSpec(label="Light it", price=price))
        for services, expected in (((), []), ((SHOP,), []), ((TownServiceSpec(kind="temple", name="S"),), ["x"])):
            session = start(build(town={"features": (patron,), "offered_services": services}))
            member = session.party.members[0].id
            assert session.execute(GrantItem(character_id=member, item_id="torch")).accepted
            result = session.execute(RemoveMember(character_id=member, reason="departed"))
            assert codes(result) == ["party.remove.carries_quest_item" for _ in expected]


class TestSales:
    def test_the_event_names_and_prices_each_piece(self):
        session = start()
        pieces = fetch(session)
        result = session.execute(SellTreasure(item_ids=tuple(pieces.values())))
        sales = [event for event in result.events if isinstance(event, TreasureSoldEvent)]
        ids = {key: value for sale in sales for key, value in sale.valuable_authored_ids.items()}
        assert ids == {pieces["idol"]: "idol", pieces["pearl"]: "pearl"}
        values = {key: value for sale in sales for key, value in sale.valuable_values_gp.items()}
        assert values == {pieces["idol"]: 500, pieces["pearl"]: 50}
        for sale in sales:
            assert set(sale.valuable_values_gp) == set(sale.instance_ids)
            assert sum(sale.valuable_values_gp.values()) == sale.gp_value
            assert player_copy(sale) == sale, "the inventory showed the players the same ids"
        assert "an idol" in "".join(format_message(sale) for sale in sales)

    def test_a_granted_valuable_has_no_authored_id(self):
        session = start()
        member = session.party.members[0].id
        assert session.execute(GrantValuable(character_id=member, kind="gem", value_gp=30)).accepted
        (piece,) = session.party.members[0].inventory.valuables
        (sale,) = session.execute(SellTreasure(item_ids=(piece.instance_id,))).events
        assert sale.valuable_authored_ids == {} and sale.valuable_values_gp == {piece.instance_id: 30}

    def test_a_trigger_hears_the_sale_it_names(self):
        trigger = on(TreasureSoldPattern(item_id="idol"), SetFlag(key="sold", value=True))
        session = start(build(triggers=(trigger,)))
        pieces = fetch(session)
        assert session.execute(SellTreasure(item_ids=(pieces["pearl"],))).accepted
        assert "sold" not in session.flags
        assert session.execute(SellTreasure(item_ids=(pieces["idol"],))).accepted
        assert session.flags["sold"] is True

    @pytest.mark.parametrize("item_id", ["torch", "letter", "no_such_thing"])
    def test_validation_reports_a_sale_that_never_happens(self, item_id):
        adventure = build(items=(LETTER,), triggers=(on(TreasureSoldPattern(item_id=item_id)),))
        assert "a town buys only valuables" in problems(adventure)
        valid(build(triggers=(on(TreasureSoldPattern(item_id="idol")),)))


class TestAGrantedValuable:
    """A `GrantValuable` with an id is one the adventure names as it names a placed one."""

    def with_the_ring(self, *triggers, granted: int = 1, **fields) -> tuple[GameSession, list[str]]:
        grant = GrantValuable(character_id="@first", kind="jewellery", value_gp=100, id="ring")
        gift = TriggerSpec(
            id="gift",
            when=FlagSetPattern(key="owed", value=True),
            consequences=(grant, SetFlag(key="owed", value=False)),
            repeatable=True,
        )
        adventure = build(triggers=(gift, *triggers), **fields)
        valid(adventure)
        session = start(adventure)
        for _ in range(granted):
            assert session.execute(SetFlag(key="owed", value=True)).accepted
        rings = [piece for member in session.party.members for piece in member.inventory.valuables]
        assert [ring.authored_id for ring in rings] == ["ring"] * granted
        return session, [ring.instance_id for ring in rings]

    def test_one_that_a_quest_needs_stays(self):
        worn = TriggerClause(pattern=FlagSetPattern(key="wed"), conditions=(HasItemCondition(item_id="ring"),))
        quest = QuestSpec(id="q", name="Q", objectives=(ObjectiveSpec(id="wed", when=worn),))
        session, (ring,) = self.with_the_ring(quests=(quest,))
        rejection = refused_untouched(session, SellTreasure(item_ids=(ring,)), "town.sell.still_needed")
        assert build_player_view(session).town_sell_rejections == {ring: (rejection,)}
        leave = RemoveMember(character_id=session.party.members[0].id, reason="departed")
        assert codes(session.execute(leave)) == ["party.remove.carries_quest_item"]

    def test_a_pattern_hears_its_sale(self):
        sold = on(TreasureSoldPattern(item_id="ring"), SetFlag(key="sold", value=True))
        session, (ring,) = self.with_the_ring(sold)
        assert build_player_view(session).town_sell_rejections == {ring: ()}
        assert session.execute(SellTreasure(item_ids=(ring,))).accepted
        assert session.flags["sold"] is True

    def test_validation_knows_only_a_grant_that_has_an_id(self):
        nameless = on(TreasureSoldPattern(item_id="ring"), GrantValuable(character_id="@first", kind="gem"))
        assert "no placed or granted valuable's id" in problems(build(triggers=(nameless,)))

    def test_a_second_one_is_still_carried_after_the_first_is_sold(self):
        """A repeatable trigger can give the party two valuables with one id."""
        carried = (HasItemCondition(item_id="ring"),)
        sold = on(TreasureSoldPattern(item_id="ring"), SetFlag(key="sold", value=True), conditions=carried)
        session, rings = self.with_the_ring(sold, granted=2)
        refused_untouched(session, SellTreasure(item_ids=tuple(rings)), "town.sell.still_needed")
        assert session.execute(SellTreasure(item_ids=(rings[0],))).accepted
        assert session.flags["sold"] is True


class TestWhoMaySell:
    """The view answers what the session does, and `command_permission` answers whose order the sale is."""

    def test_a_needed_piece_is_the_carrier_s_to_sell_and_the_session_still_refuses_it(self):
        session = start(build(quests=(RETURN_THE_IDOL,)))
        pieces = fetch(session)
        sale = SellTreasure(item_ids=(pieces["idol"],))
        permission = session.command_permission(sale)
        (member,) = permission.members
        carriers = [m for m in session.party.members if any(v.authored_id == "idol" for v in m.inventory.valuables)]
        assert permission.allowed and [member.member_id] == [carrier.id for carrier in carriers]
        rejection = refused_untouched(session, sale, "town.sell.still_needed")
        assert build_player_view(session).town_sell_rejections[pieces["idol"]] == (rejection,)

    def test_the_view_offers_no_sale_that_no_player_may_send(self, referee):
        guide = CharacterSpec(id="guide", name="Brenna", class_id="fighter", level=1, item_ids=())
        session = start(build(characters=(guide,)))
        pieces = fetch(session)
        assert session.execute(JoinParty(character_ref="guide")).accepted
        for member in session.party.members[:-1]:
            held = tuple(piece.instance_id for piece in member.inventory.valuables)
            if held:
                gift = GiveItems(character_id=member.id, recipient_id=session.party.members[-1].id, item_ids=held)
                assert session.execute(gift).accepted
        view = build_player_view(session)
        for piece in pieces.values():
            allowed = session.command_permission(SellTreasure(item_ids=(piece,))).allowed
            assert allowed is (referee == "absent")
            assert (piece in view.town_sell_rejections) is allowed


class TestAValuableStillNeeded:
    def test_the_sale_is_refused_and_the_quest_can_still_end(self):
        """The reproduction from #900: the sale went through, and no way was left to finish the adventure."""
        session = start(build(quests=(RETURN_THE_IDOL,)))
        pieces = fetch(session)
        view = build_player_view(session)
        rejection = refused_untouched(session, SellTreasure(item_ids=tuple(pieces.values())), "town.sell.still_needed")
        assert rejection.params == {"item": pieces["idol"]}
        assert view.town_sell_rejections == {pieces["idol"]: (rejection,), pieces["pearl"]: ()}
        assert session.execute(SellTreasure(item_ids=(pieces["pearl"],))).accepted
        assert session.execute(EnterDungeon(dungeon_id="d")).accepted
        assert build_player_view(session).town_sell_rejections == {}
        for _ in range(3):
            session.execute(MoveParty(direction=Direction.EAST))
        assert session.quests["return"].status == "completed"

    def test_a_quest_that_fails_on_the_sale_lets_it_through(self):
        quest = RETURN_THE_IDOL.model_copy(update={"failure": SOLD, "concludes_adventure": False})
        session = start(build(quests=(quest,)))
        pieces = fetch(session)
        assert build_player_view(session).town_sell_rejections[pieces["idol"]] == ()
        assert session.execute(SellTreasure(item_ids=(pieces["idol"],))).accepted
        assert session.quests["return"].status == "failed"

    def test_a_quest_to_sell_it_ends_with_the_sale(self):
        objective = ObjectiveSpec(id="sell", when=SOLD)
        quest = RETURN_THE_IDOL.model_copy(update={"objectives": (objective,), "concludes_adventure": False})
        session = start(build(quests=(quest,)))
        pieces = fetch(session)
        assert session.execute(SellTreasure(item_ids=(pieces["idol"],))).accepted
        assert session.quests["return"].status == "completed"

    def test_a_clause_that_cannot_hear_yet_does_not_lift_the_refusal(self):
        waiting = QuestSpec(
            id="sell",
            name="Sell it",
            activation=TriggerClause(pattern=FlagSetPattern(key="go")),
            objectives=(ObjectiveSpec(id="sell", when=SOLD),),
        )
        session = start(build(quests=(waiting,)))
        pieces = fetch(session)
        refused_untouched(session, SellTreasure(item_ids=(pieces["idol"],)), "town.sell.still_needed")
        assert session.execute(SetFlag(key="go", value=True)).accepted
        assert session.quests["sell"].status == "active"
        assert session.execute(SellTreasure(item_ids=(pieces["idol"],))).accepted
        assert session.quests["sell"].status == "completed"

    def test_a_spent_trigger_does_not_lift_the_refusal(self):
        quest = RETURN_THE_IDOL
        trigger = on(TreasureSoldPattern(item_id="idol"), SetFlag(key="sold", value=True))
        session = start(build(quests=(quest,), triggers=(trigger,)))
        pieces = fetch(session)
        assert build_player_view(session).town_sell_rejections[pieces["idol"]] == ()
        session.fired_triggers.append("t")
        refused_untouched(session, SellTreasure(item_ids=(pieces["idol"],)), "town.sell.still_needed")

    def test_a_save_that_lacks_a_quest_s_state_never_raises(self):
        """The state is by quest id, so an edited adventure can name a quest the save has no state for."""
        session = start(build(quests=(RETURN_THE_IDOL,)))
        pieces = fetch(session)
        document = json.loads(json.dumps(save_game(session)))
        document["payload"]["adventure"]["quests"][0]["id"] = "renamed"
        loaded = load_game(document)
        assert build_player_view(loaded).town_sell_rejections[pieces["idol"]] == ()
        assert loaded.execute(RemoveMember(character_id=loaded.party.members[0].id, reason="departed")).accepted
        loaded = load_game(document)
        assert loaded.execute(SellTreasure(item_ids=(pieces["idol"],))).accepted

    def test_a_valuable_an_act_in_town_asks_for_is_needed(self):
        show = FeatureUseSpec(label="Show it", requires=GateSpec(condition=HasItemCondition(item_id="pearl")))
        session = start(build(town={"features": (FeatureSpec(id="sage", kind="custom", use=show),)}))
        pieces = fetch(session)
        refused_untouched(session, SellTreasure(item_ids=(pieces["pearl"],)), "town.sell.still_needed")
        assert session.execute(SellTreasure(item_ids=(pieces["idol"],))).accepted

    def test_a_part_of_a_quest_that_is_over_needs_nothing(self):
        """The idol was found, and the quest waits for the report alone."""
        find = ObjectiveSpec(id="find", when=TriggerClause(pattern=ItemAcquiredPattern(item_id="idol")))
        report = ObjectiveSpec(id="report", when=TriggerClause(pattern=FlagSetPattern(key="reported")))
        for fields in (
            {"objectives": (find, report)},
            {"activation": TriggerClause(pattern=ItemAcquiredPattern(item_id="idol")), "objectives": (report,)},
            {"objectives": (report.model_copy(update={"hidden": True, "reveal_when": find.when}),)},
        ):
            session = start(build(quests=(QuestSpec(id="q", name="Q", **fields),)))
            pieces = fetch(session)
            assert session.quests["q"].status == "active"
            assert build_player_view(session).town_sell_rejections[pieces["idol"]] == ()
            assert session.execute(SellTreasure(item_ids=(pieces["idol"],))).accepted


ASKED_FOR = FlagEqualsCondition(key="buyer.asked", value=True)
UNRELATED = FlagEqualsCondition(key="buyer.left", value=True)
CARRIED = HasItemCondition(item_id="idol")
LETTER_HELD = HasItemCondition(item_id="letter")


def negated(condition):
    return condition.model_copy(update={"negate": True})


def naming_the_sale(site: str, *conditions, waits: bool = False) -> Adventure:
    """An adventure that needs the idol, with the sale of it named at one site beside the conditions.

    Every other clause waits for a flag. With `waits`, the quest is inactive until the `go` flag is set.
    """
    sale = TriggerClause(pattern=TreasureSoldPattern(item_id="idol"), conditions=conditions)
    later = TriggerClause(pattern=FlagSetPattern(key="later"))
    go = TriggerClause(pattern=FlagSetPattern(key="go")) if waits else None
    if site == "trigger":
        trigger = TriggerSpec(id="t", when=sale.pattern, conditions=conditions, consequences=(HEARD,))
        return build(quests=(RETURN_THE_IDOL,), triggers=(trigger,), items=(LETTER,))
    objective = ObjectiveSpec(id="o", when=sale if site == "objective" else later)
    if site == "reveal":
        objective = ObjectiveSpec(id="o", when=later, hidden=True, reveal_when=sale)
    fields = {"activation": sale if site == "activation" else go, "failure": sale if site == "failure" else None}
    return build(quests=(RETURN_THE_IDOL, QuestSpec(id="q", name="Q", objectives=(objective,), **fields)))


HEARD = SetFlag(key="heard", value=True)


def sell_idol(session: GameSession, pieces: dict[str, str]):
    command = SellTreasure(item_ids=(pieces["idol"],))
    answer = build_player_view(session).town_sell_rejections[pieces["idol"]]
    result = session.execute(command)
    assert result.rejections == answer, "the view and the command agree"
    return result


def was_heard(session: GameSession, site: str) -> bool:
    """Whether the sale did what the clause at the site is for."""
    if site == "trigger":
        return session.flags.get("heard") is True
    quest = session.quests["q"]
    return {
        "activation": quest.status == "active",
        "failure": quest.status == "failed",
        "objective": quest.status == "completed",
        "reveal": quest.objectives["o"].revealed,
    }[site]


SITES = ["trigger", "activation", "failure", "objective", "reveal"]


class TestASaleThatIsHeard:
    """The refusal gives way only to a sale that a trigger or a quest clause acts on."""

    @pytest.mark.parametrize("site", SITES)
    def test_each_clause_that_can_act_lifts_the_refusal(self, site):
        session = start(naming_the_sale(site))
        pieces = fetch(session)
        assert not was_heard(session, site)
        assert sell_idol(session, pieces).accepted
        assert was_heard(session, site)

    @pytest.mark.parametrize("site", SITES)
    def test_a_condition_that_does_not_hold_keeps_the_piece(self, site):
        session = start(naming_the_sale(site, ASKED_FOR))
        pieces = fetch(session)
        assert codes(sell_idol(session, pieces)) == ["town.sell.still_needed"]
        refused_untouched(session, SellTreasure(item_ids=(pieces["idol"],)), "town.sell.still_needed")
        assert session.execute(SetFlag(key="buyer.asked", value=True)).accepted
        assert sell_idol(session, pieces).accepted
        assert was_heard(session, site)

    def test_the_quest_can_still_end_after_the_refusal(self):
        """The hole in #900's own quest: a trigger on the sale that wouldn't fire let the piece go."""
        session = start(naming_the_sale("trigger", ASKED_FOR))
        pieces = fetch(session)
        assert codes(sell_idol(session, pieces)) == ["town.sell.still_needed"]
        assert session.execute(EnterDungeon(dungeon_id="d")).accepted
        for _ in range(3):
            session.execute(MoveParty(direction=Direction.EAST))
        assert session.quests["return"].status == "completed"

    @pytest.mark.parametrize("site", ["objective", "failure", "reveal"])
    def test_a_clause_of_an_inactive_quest_hears_nothing(self, site):
        session = start(naming_the_sale(site, waits=True))
        pieces = fetch(session)
        assert codes(sell_idol(session, pieces)) == ["town.sell.still_needed"]

    @pytest.mark.parametrize(
        ("condition", "accepted"),
        [
            (CARRIED, False),
            (negated(CARRIED), True),
            (HasItemCondition(item_id="pearl"), True),
            (negated(HasItemCondition(item_id="pearl")), False),
            (LETTER_HELD, False),
            (negated(LETTER_HELD), True),
            (PartyCoinCondition(value_cp=50_000), True),
            (PartyCoinCondition(value_cp=50_001), False),
            (negated(PartyCoinCondition(value_cp=50_000)), False),
            (negated(PartyCoinCondition(value_cp=50_001)), True),
            (negated(ASKED_FOR), True),
            (AnyOfCondition(conditions=(ASKED_FOR, UNRELATED)), False),
            (AnyOfCondition(conditions=(ASKED_FOR, CARRIED)), False),
            (AnyOfCondition(conditions=(ASKED_FOR, negated(CARRIED))), True),
            (AnyOfCondition(conditions=(ASKED_FOR, PartyCoinCondition(value_cp=50_000))), True),
            (AnyOfCondition(conditions=(ASKED_FOR, CARRIED), negate=True), True),
            (AnyOfCondition(conditions=(ASKED_FOR, negated(CARRIED)), negate=True), False),
            (AnyOfCondition(conditions=(negated(ASKED_FOR), CARRIED), negate=True), False),
        ],
    )
    def test_a_condition_is_judged_as_it_will_be_after_the_sale(self, condition, accepted):
        """The party has no coin and no letter, and sells the idol for 500 gp. It keeps the pearl."""
        session = start(naming_the_sale("trigger", condition))
        pieces = fetch(session)
        assert session.spendable_coin_cp == 0
        assert sell_idol(session, pieces).accepted is accepted
        assert was_heard(session, "trigger") is accepted

    def test_one_false_condition_among_several_refuses(self):
        session = start(naming_the_sale("trigger", negated(CARRIED), ASKED_FOR))
        pieces = fetch(session)
        assert codes(sell_idol(session, pieces)) == ["town.sell.still_needed"]

    def test_a_buyer_who_wants_a_letter_buys_from_a_party_that_has_it(self):
        """A sale can't give the party a letter it lacks, so nothing would hear a sale without one."""
        session = start(naming_the_sale("trigger", LETTER_HELD))
        pieces = fetch(session)
        refused_untouched(session, SellTreasure(item_ids=(pieces["idol"],)), "town.sell.still_needed")
        loaded = load_game(json.loads(json.dumps(save_game(session))))
        loaded.register_listener(Interpreter(loaded))
        assert loaded.execute(EnterDungeon(dungeon_id="d")).accepted
        for _ in range(3):
            loaded.execute(MoveParty(direction=Direction.EAST))
        assert loaded.quests["return"].status == "completed"
        member = session.party.members[0].id
        assert session.execute(GrantItem(character_id=member, item_id="letter")).accepted
        assert sell_idol(session, pieces).accepted
        assert was_heard(session, "trigger")

    @pytest.mark.parametrize("negate", [False, True])
    def test_the_price_a_companion_gets_counts_when_the_party_can_spend_it(self, negate, referee):
        """With no referee, the companion's purse is the party's to spend from."""
        condition = PartyCoinCondition(value_cp=50_000, negate=negate)
        guide = CharacterSpec(id="guide", name="Brenna", class_id="fighter", level=1, item_ids=())
        adventure = naming_the_sale("trigger", condition).model_copy(update={"characters": (guide,)})
        session = start(adventure)
        pieces = fetch(session)
        assert session.execute(JoinParty(character_ref="guide")).accepted
        companion = session.party.members[-1].id
        carrier = next(
            member
            for member in session.party.members
            if any(piece.authored_id == "idol" for piece in member.inventory.valuables)
        )
        gift = GiveItems(character_id=carrier.id, recipient_id=companion, item_ids=(pieces["idol"],))
        assert session.execute(gift).accepted
        accepted = negate if referee == "present" else not negate
        assert session.execute(SellTreasure(item_ids=(pieces["idol"],))).accepted is accepted
        assert was_heard(session, "trigger") is accepted
        assert session.spendable_coin_cp == (50_000 if accepted and referee == "absent" else 0)

    @pytest.mark.parametrize(
        ("state", "negate", "accepted"),
        [("present", False, True), ("calm", False, False), ("calm", True, True), ("gone", False, False)],
    )
    def test_a_keyed_group_is_read_as_it_stands(self, state, negate, accepted):
        """The goblins of the shrine are unmet, so they're present and not calm, until the area is resolved."""
        condition = KeyedGroupCondition(dungeon_id="d", level_number=1, area_id="shrine", state=state, negate=negate)
        adventure = naming_the_sale("trigger", condition)
        level = adventure.dungeons[0].levels[0]
        vault, shrine = level.areas
        guard = KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=1),))
        level = level.model_copy(update={"areas": (vault, shrine.model_copy(update={"encounter": guard}))})
        dungeon = adventure.dungeons[0].model_copy(update={"levels": (level,)})
        session = start(adventure.model_copy(update={"dungeons": (dungeon,)}))
        pieces = fetch(session)
        assert sell_idol(session, pieces).accepted is accepted
        assert was_heard(session, "trigger") is accepted
        if state == "gone":
            assert session.execute(ResolveArea(dungeon_id="d", level_number=1, area_id="shrine")).accepted
            assert sell_idol(session, pieces).accepted and was_heard(session, "trigger")

    @pytest.mark.parametrize(
        ("condition", "alone", "together"),
        [
            (HasItemCondition(item_id="pearl"), True, False),
            (negated(HasItemCondition(item_id="pearl")), False, True),
            (PartyCoinCondition(value_cp=55_000), False, True),
            (negated(PartyCoinCondition(value_cp=55_000)), True, False),
        ],
    )
    def test_a_batch_is_judged_on_all_its_pieces(self, condition, alone, together):
        """The view answers for the idol alone, and the command for the idol with the pearl."""
        session = start(naming_the_sale("trigger", condition))
        pieces = fetch(session)
        rejections = build_player_view(session).town_sell_rejections
        assert (rejections[pieces["idol"]] == ()) is alone
        both = SellTreasure(item_ids=(pieces["pearl"], pieces["idol"]))
        if together:
            assert session.execute(both).accepted
        else:
            rejection = refused_untouched(session, both, "town.sell.still_needed")
            assert rejection.params["item"] in pieces.values()
        assert was_heard(session, "trigger") is together

    def test_every_condition_type_states_what_a_sale_does_to_it(self):
        """A new type is read as it stands. If a sale changes what it reads, give it a branch in `_holds_after_sale`."""
        after_a_sale = {
            "has_item": "false for a piece being sold, and as it stands for anything else",
            "party_coin": "counts the price that goes to a purse the party can spend from",
            "any_of": "reads each alternative as it will be after the sale",
            "flag_equals": "as it stands",
            "flag_at_least": "as it stands",
            "effect_active": "as it stands",
            "time_of_day": "as it stands, because a sale takes no time",
            "member": "as it stands, because a sale gives no experience",
            "keyed_group": "as it stands, because a sale moves no monster",
            "trap_state": "as it stands, because a sale finds, springs, and removes no trap",
        }
        union, *_ = get_args(ConditionSpec)
        assert {cls.model_fields["condition_type"].default for cls in get_args(union)} == set(after_a_sale)

    def test_a_completed_objective_no_longer_hears(self):
        session = start(naming_the_sale("objective"))
        extra = session.adventure.quests[1]
        later = ObjectiveSpec(id="later", when=TriggerClause(pattern=FlagSetPattern(key="later")))
        quests = (RETURN_THE_IDOL, extra.model_copy(update={"objectives": (*extra.objectives, later)}))
        session = start(build(quests=quests))
        pieces = fetch(session)
        assert build_player_view(session).town_sell_rejections[pieces["idol"]] == ()
        assert session.execute(CompleteObjective(quest_id="q", objective_id="o")).accepted
        assert session.quests["q"].status == "active"
        assert codes(sell_idol(session, pieces)) == ["town.sell.still_needed"]

    @pytest.mark.parametrize("repeatable", [True, False])
    def test_a_trigger_that_has_fired_hears_only_if_it_repeats(self, repeatable):
        trigger = on(TreasureSoldPattern(item_id="idol"), HEARD, repeatable=repeatable)
        session = start(build(quests=(RETURN_THE_IDOL,), triggers=(trigger,)))
        pieces = fetch(session)
        assert session.execute(MarkTriggerFired(trigger_id="t")).accepted
        assert sell_idol(session, pieces).accepted is repeatable
        assert was_heard(session, "trigger") is repeatable


class TestItemText:
    def test_the_carrier_reads_it(self):
        session = start(build(items=(LETTER,)))
        member = session.party.members[0]
        assert session.execute(GrantItem(character_id=member.id, item_id="letter")).accepted
        sheet = next(sheet for sheet in build_player_view(session).party if sheet.id == member.id)
        items = {item["template"]["id"]: item["template"] for item in sheet.inventory["items"] if "template" in item}
        assert items["letter"]["description"] == LETTER.description
        assert all("description" not in template for id, template in items.items() if id != "letter")
        loaded = load_game(json.loads(json.dumps(save_game(session))))
        assert build_player_view(loaded) == build_player_view(session)

    def test_a_companion_s_weapon_shows_its_text_only_to_the_players_who_order_them(self, referee):
        plain = load_equipment().get("sword")
        blade = WeaponTemplate(**{**plain.model_dump(), "id": "blade", "name": "Blade", "description": "It reads VOW."})
        guide = CharacterSpec(id="guide", name="Brenna", class_id="fighter", level=1, item_ids=("blade",))
        session = start(build(items=(blade,), characters=(guide,)))
        assert session.execute(JoinParty(character_ref="guide")).accepted
        companion = session.party.members[-1]
        assert blade in [item.template for item in companion.inventory.equipped_instances()]
        if referee == "absent":
            assert "VOW" in build_player_view(session).model_dump_json()
            return
        (shown,) = build_player_view(session).companions
        assert shown.wielded[0]["template"]["id"] == "blade"
        assert "VOW" not in build_player_view(session).model_dump_json()

    @pytest.mark.parametrize("item_id", ["sword", "plate_mail", "torch", "arrows"])
    def test_an_item_without_one_serializes_as_before(self, item_id):
        catalog = load_equipment()
        template = next(
            item
            for item in (*catalog.weapons, *catalog.armour, *catalog.gear, *catalog.ammunition)
            if item.id.startswith(item_id)
        )
        assert "description" not in template.model_dump() and template.description == ""
        assert "description" in type(template).model_json_schema()["properties"]
        told = template.model_copy(update={"description": "Old."})
        assert type(template).model_validate_json(told.model_dump_json()) == told


class TestAnOlderAdventure:
    def test_a_document_with_no_new_field_serializes_and_plays_the_same(self):
        document = json.loads(build().model_dump_json())
        assert "features" not in document["town"] and "offered_services" not in document["town"]
        assert json.loads(Adventure.model_validate(document).model_dump_json()) == document
        session = start(Adventure.model_validate(document))
        pieces = fetch(session)
        assert session.execute(SellTreasure(item_ids=tuple(pieces.values()))).accepted
        refused_untouched(session, UseFeature(feature_id="anything"), "exploration.feature.unknown")

    def test_a_stored_view_with_no_new_field_validates(self):
        view = json.loads(build_player_view(start()).model_dump_json())
        for name in ("town_offered_services", "town_service_kinds", "town_features", "town_sell_rejections"):
            del view[name]
        loaded = PlayerView.model_validate(view)
        assert loaded.town_service_kinds == tuple(TownServiceKind) and loaded.town_features == ()

    def test_a_stored_sale_with_no_new_field_validates(self):
        sale = TreasureSoldEvent(
            code="town.treasure.sold", visibility=Visibility.PLAYER, character_id="c", instance_ids=("v",), gp_value=5
        )
        assert sale.valuable_authored_ids == {} and sale.valuable_values_gp == {}

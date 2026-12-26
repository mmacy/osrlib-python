"""Hazards that strike a member: a trap on a custom feature, `ApplyHazard`, lasting modifiers, and trap texts.

`UseFeature` can name the member who acts, and `@actor` stands for them in the triggers the act fires. A `custom`
feature's trap springs when the party works the feature (#895). `ApplyHazard` applies a trap's effect with no trap, and
a `LastingModifier` stays on a member until it runs out or `LiftModifier` takes it off (#904). A trap has text for when
it springs and for when it's found, and a condition reads what the party knows of it (#917).
"""

import copy
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

import positions_fixtures as pf
from crawl_fixtures import build_party
from osrlib.core.character import party_to_document
from osrlib.core.clock import ROUNDS_PER_TURN, TimeUnit
from osrlib.core.combat import SaveCategory
from osrlib.core.dice import roll
from osrlib.core.effects import Condition, EffectsLedger, ModifierSpec, has_condition, modifier_total
from osrlib.core.events import DeathEvent, SpellCastEvent, Visibility
from osrlib.core.items import Coins, MagicItemInstance
from osrlib.core.monsters import Element
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import SaveSpec
from osrlib.core.tables import ReactionResult
from osrlib.crawl.adventure import Adventure, CharacterSpec, TownServiceSpec, TownSpec, validate_adventure
from osrlib.crawl.commands import (
    AdvanceTime,
    ApplyHazard,
    Approach,
    AwardXP,
    CastSpell,
    DamageMember,
    EndEncounter,
    EngageBattle,
    EnterDungeon,
    GrantCoins,
    GrantItem,
    HealMember,
    InspectTreasure,
    JoinParty,
    LiftModifier,
    MoveParty,
    Parley,
    PlaceParty,
    PurchaseHealing,
    RemoveTreasureTrap,
    Rest,
    Search,
    SellTreasure,
    SessionMode,
    SetFlag,
    SetMemberCondition,
    SetTrapState,
    SpawnMonsters,
    TakeTreasure,
    TravelToTown,
    UseFeature,
    UseItem,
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
    KeyedEncounter,
    KeyedMonster,
    LastingModifier,
    LevelSpec,
    PartyLocation,
    PriceSpec,
    TransitionSpec,
    TrapEffect,
    TrapSpec,
    ValuableSpec,
    WanderingSpec,
)
from osrlib.crawl.events import (
    EncounterEndedEvent,
    FeatureUsedEvent,
    HazardAppliedEvent,
    LastingModifierEvent,
    NoteRecordedEvent,
    RestEndedEvent,
    TrapEvent,
    player_copy,
)
from osrlib.crawl.gates import (
    EffectActiveCondition,
    FlagEqualsCondition,
    GateSpec,
    TrapStateCondition,
    condition_holds,
)
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import (
    ACTOR_SELECTOR,
    DawnDuskPattern,
    EncounterEndedPattern,
    EncounterStartedPattern,
    FeatureUsedPattern,
    FlagSetPattern,
    ItemAcquiredPattern,
    MemberDiedPattern,
    MemberJoinedPattern,
    MemberLeftPattern,
    ParleyAnsweredPattern,
    StanceChangedPattern,
    TimeElapsedPattern,
    TownEnteredPattern,
    TreasureSoldPattern,
    TriggerSpec,
)
from osrlib.crawl.views import build_player_view
from osrlib.data import load_equipment, load_monsters, load_spells
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game, session_state
from test_cast_outcomes import memorize, stuck_sword
from test_companion_secrets_and_removals import scroll_for
from test_confused_party import confuse

SEED = 5
SAVE_2_36_0 = Path(__file__).parent / "saves" / "trapped_statue_2.36.0.json"
"""A save written by the released osrlib 2.36.0: `build_party()` in a two-area dungeon, seed 5, just inside. The first
area has a lever with a use and a trigger, and a statue with a trap and no use, which 2.36.0 accepted. The second has a
pit."""

CURSE = LastingModifier(
    id="idol_curse", label="The idol's curse", modifiers=(ModifierSpec(kind="attack_bonus", value=-2),)
)
TOUCH = FeatureUseSpec(label="Touch the idol", narrative=NarrativeBlock(success="The stone is cold."))
STING = TrapEffect(damage_dice="1d2")


def trap(effect: TrapEffect = STING, **fields) -> TrapSpec:
    return TrapSpec(**{"kind": "treasure", "trigger": "open", "chance_in_six": 6, "effect": effect, **fields})


def idol(*, use: FeatureUseSpec | None = TOUCH, **fields) -> FeatureSpec:
    return FeatureSpec(id="idol", kind="custom", description="An idol.", use=use, **fields)


def on_touch(*consequences, id: str = "touch", repeatable: bool = True) -> TriggerSpec:
    return TriggerSpec(
        id=id,
        when=FeatureUsedPattern(dungeon_id="hut", level_number=1, feature_id="idol"),
        consequences=consequences,
        repeatable=repeatable,
    )


def hazard(effect: TrapEffect = STING, *who: str, text: str = "") -> ApplyHazard:
    return ApplyHazard(character_ids=who or (ACTOR_SELECTOR,), effect=effect, text=text)


def build(*features: FeatureSpec, triggers=(), hut_fields=None, cellar_fields=None, **fields) -> Adventure:
    """A hut of one cell with the features in it, and a cellar beside it through an opening."""
    level = LevelSpec(
        number=1,
        width=2,
        height=1,
        entrance=(0, 0),
        light="daylight",
        edges={"1,0:west": Edge(kind=EdgeKind.OPEN)},
        areas=(
            AreaSpec(id="hut", name="Hut", cells=((0, 0),), features=features, **(hut_fields or {})),
            AreaSpec(id="cellar", name="Cellar", cells=((1, 0),), **(cellar_fields or {})),
        ),
        wandering=WanderingSpec(chance_in_six=0),
    )
    return Adventure(
        name="Hut",
        dungeons=(DungeonSpec(id="hut", name="Hut", levels=(level,)),),
        triggers=tuple(triggers),
        **{"town": TownSpec(name="Town"), **fields},
    )


def start(adventure: Adventure, *, party=None) -> GameSession:
    session = GameSession.new(party or build_party(), adventure, seed=SEED)
    session.register_listener(Interpreter(session))
    assert session.execute(EnterDungeon(dungeon_id="hut")).accepted
    return session


def ids(session: GameSession) -> list[str]:
    return [member.id for member in session.party.members]


def touch(session: GameSession, index: int | None = None):
    return session.execute(UseFeature(feature_id="idol", character_id=None if index is None else ids(session)[index]))


def codes(result) -> list[str]:
    return [event.code for event in result.events]


def of(result, cls) -> list:
    return [event for event in result.events if isinstance(event, cls)]


def notes(result) -> list[str]:
    return [event.text for event in of(result, NoteRecordedEvent)]


def frozen(session: GameSession) -> str:
    return json.dumps(save_game(session), sort_keys=True, default=str)


def refused_untouched(session: GameSession, command, code: str):
    """Check that a command is refused with one code, and draws, changes, and spends nothing."""
    before, streams = frozen(session), session.streams.export_states()
    result = session.execute(command)
    assert [rejection.code for rejection in result.rejections] == [code]
    assert result.events == ()
    assert frozen(session) == before
    assert session.streams.export_states() == streams
    return result.rejections[0]


def set_condition(session: GameSession, index: int, condition: Condition) -> None:
    if condition is Condition.CONFUSED:  # a referee can't set it, so attach it as the spell does
        confuse(session, ids(session)[index])
    else:
        assert session.execute(SetMemberCondition(character_id=ids(session)[index], condition=condition)).accepted


def kill(session: GameSession, index: int) -> None:
    assert session.execute(DamageMember(character_id=ids(session)[index], amount=500)).accepted


def errors(adventure: Adventure) -> str:
    with pytest.raises(ContentValidationError) as caught:
        validate_adventure(adventure, load_monsters(), load_equipment())
    return str(caught.value)


def valid(adventure: Adventure) -> None:
    validate_adventure(adventure, load_monsters(), load_equipment())


def effects(session: GameSession) -> list:
    return [effect for effect in build_player_view(session).effects if effect.modifier_handle]


GUIDE = CharacterSpec(id="guide", name="Brenna", class_id="dwarf", level=3, item_ids=())


class TestTheMemberWhoActs:
    def test_the_event_names_the_member_the_command_named(self):
        session = start(build(idol()))
        result = touch(session, 2)
        (event,) = of(result, FeatureUsedEvent)
        assert event.character_id == ids(session)[2]
        copied = player_copy(event)
        assert copied is not None and copied.character_id == ids(session)[2]

    def test_with_nobody_named_its_the_first_living_member_who_can_act(self):
        session = start(build(idol()))
        assert of(touch(session), FeatureUsedEvent)[0].character_id == ids(session)[0]
        kill(session, 0)
        set_condition(session, 1, Condition.CONFUSED)
        assert of(touch(session), FeatureUsedEvent)[0].character_id == ids(session)[2]

    @pytest.mark.parametrize(
        ("condition", "code"),
        [
            (Condition.PARALYSED, "session.command.member_incapacitated"),
            (Condition.PETRIFIED, "session.command.member_incapacitated"),
            (Condition.ASLEEP, "session.command.member_incapacitated"),
            (Condition.CONFUSED, "session.command.member_confused"),
        ],
    )
    def test_a_named_member_who_cant_act_is_refused_and_the_party_still_can(self, condition, code):
        session = start(build(idol()))
        set_condition(session, 1, condition)
        rejection = refused_untouched(session, UseFeature(feature_id="idol", character_id=ids(session)[1]), code)
        assert rejection.params == {"character": ids(session)[1]}
        assert touch(session).accepted

    def test_an_unknown_and_a_dead_member_are_refused(self):
        session = start(build(idol()))
        refused_untouched(
            session, UseFeature(feature_id="idol", character_id="nobody"), "session.command.unknown_member"
        )
        kill(session, 1)
        named = UseFeature(feature_id="idol", character_id=ids(session)[1])
        refused_untouched(session, named, "session.command.member_incapacitated")

    def test_the_feature_and_the_use_are_checked_before_the_member_and_the_gate_after(self):
        gate = GateSpec(condition=FlagEqualsCondition(key="open", value=True))
        session = start(build(idol(use=FeatureUseSpec(label="Touch", requires=gate))))
        refused_untouched(session, UseFeature(feature_id="x", character_id="nobody"), "exploration.feature.unknown")
        refused_untouched(
            session, UseFeature(feature_id="idol", character_id="nobody"), "session.command.unknown_member"
        )
        refused_untouched(session, UseFeature(feature_id="idol"), "exploration.feature.gate_refused")

    def test_the_view_says_who_can_and_agrees_with_the_command(self):
        session = start(build(idol()))
        kill(session, 1)
        set_condition(session, 2, Condition.CONFUSED)
        (feature,) = build_player_view(session).explored[0].features
        answers = feature.uses[0].member_rejections
        assert list(answers) == ids(session)
        for member_id, rejections in answers.items():
            command = UseFeature(feature_id=feature.id, use_id=feature.uses[0].id, character_id=member_id)
            assert copy.deepcopy(session).execute(command).rejections == rejections
        assert feature.uses[0].rejections == ()

    def test_the_map_is_empty_where_the_party_cant_reach(self):
        session = start(build(idol()))
        session.execute(MoveParty(direction=Direction.EAST))
        (feature,) = build_player_view(session).explored[0].features
        assert feature.uses[0].rejections[0].code == "exploration.feature.unknown"
        assert feature.uses[0].member_rejections == {}

    def test_the_command_orders_the_member_it_names_and_otherwise_nobody(self):
        session = start(build(idol()))
        member = ids(session)[1]
        assert session.ordered_members(UseFeature(feature_id="idol")) == ()
        assert session.ordered_members(UseFeature(feature_id="idol", character_id=member)) == (member,)


class TestTheActorSelector:
    def test_it_strikes_the_member_who_acted(self):
        session = start(build(idol(), triggers=(on_touch(DamageMember(character_id=ACTOR_SELECTOR, amount=1)),)))
        before = [member.current_hp for member in session.party.members]
        touch(session, 2)
        assert [member.current_hp for member in session.party.members] == [
            hp - (index == 2) for index, hp in enumerate(before)
        ]

    def test_the_log_holds_the_member_and_never_the_selector(self):
        session = start(build(idol(), triggers=(on_touch(hazard()),)))
        touch(session, 1)
        assert [c.character_ids for c in session.command_log if isinstance(c, ApplyHazard)] == [(ids(session)[1],)]

    def test_the_member_who_got_the_item_is_the_actor(self):
        chest = FeatureSpec(id="chest", kind="treasure_cache", item_ids=("torch",))
        cursed = TriggerSpec(
            id="greed", when=ItemAcquiredPattern(item_id="torch"), consequences=(hazard(TrapEffect(modifier=CURSE)),)
        )
        session = start(build(chest, triggers=(cursed,)))
        member = ids(session)[3]
        assert session.execute(TakeTreasure(feature_id="chest", recipient_id=member)).accepted
        assert [effect.character_id for effect in effects(session)] == [member]

    def test_the_member_who_joined_is_the_actor(self):
        joined = TriggerSpec(
            id="hex",
            when=MemberJoinedPattern(character_ref="guide"),
            consequences=(hazard(TrapEffect(modifier=CURSE)),),
        )
        session = start(build(triggers=(joined,), characters=(GUIDE,)))
        session.execute(JoinParty(character_ref="guide"))
        assert session.ledger.active_on(ids(session)[4], "lasting_modifier:idol_curse")

    @pytest.mark.parametrize(
        "pattern",
        [
            FlagSetPattern(key="x"),
            TownEnteredPattern(),
            MemberDiedPattern(),
            MemberLeftPattern(),
        ],
    )
    @pytest.mark.parametrize(
        "consequence",
        [
            DamageMember(character_id=ACTOR_SELECTOR, amount=1),
            hazard(),
            LiftModifier(character_ids=(ACTOR_SELECTOR,), modifier_id="idol_curse"),
        ],
    )
    def test_a_pattern_that_names_no_member_who_acted_refuses_it(self, pattern, consequence):
        lays = on_touch(hazard(TrapEffect(modifier=CURSE)), id="lays")
        adventure = build(idol(), triggers=(lays, TriggerSpec(id="t", when=pattern, consequences=(consequence,))))
        assert "trigger 't': consequence 0 addresses '@actor'" in errors(adventure)

    @pytest.mark.parametrize(
        "pattern",
        [ItemAcquiredPattern(item_id="torch"), MemberJoinedPattern(), ParleyAnsweredPattern(stance="friendly")],
    )
    def test_a_pattern_that_names_one_takes_it(self, pattern):
        valid(build(triggers=(TriggerSpec(id="t", when=pattern, consequences=(hazard(),)),)))

    def test_a_quests_rewards_refuse_it(self):
        when = TriggerClause(pattern=FeatureUsedPattern(dungeon_id="hut", level_number=1, feature_id="idol"))
        quest = QuestSpec(
            id="q", name="Q", objectives=(ObjectiveSpec(id="o", when=when),), activation=None, rewards=(hazard(),)
        )
        assert "quest 'q': reward 0 addresses '@actor'" in errors(build(idol(), quests=(quest,)))

    def test_a_grant_to_an_actor_the_trap_killed_goes_to_the_next_pack_the_players_see(self):
        deadly = trap(TrapEffect(kills=True))
        session = start(
            build(idol(trap=deadly), triggers=(on_touch(GrantCoins(character_id=ACTOR_SELECTOR, coins=Coins(gp=7))),))
        )
        before = [member.inventory.purse.gp for member in session.party.members]
        touch(session, 0)
        after = [member.inventory.purse.gp for member in session.party.members]
        assert [b - a for a, b in zip(before, after, strict=True)] == [0, 7, 0, 0]

    def test_a_grant_to_a_companion_the_referee_controls_goes_to_a_pack_the_players_see(self):
        session = start(
            build(
                idol(),
                triggers=(on_touch(GrantItem(character_id=ACTOR_SELECTOR, item_id="crowbar")),),
                characters=(GUIDE,),
            )
        )
        session.execute(JoinParty(character_ref="guide"))
        result = touch(session, 4)
        (gained,) = [event for event in result.events if event.code == "exploration.item.acquired"]
        assert gained.character_id == ids(session)[0]

    def test_a_gift_to_a_companion_who_joins_goes_to_the_leader(self):
        gift = GrantItem(character_id=ACTOR_SELECTOR, item_id="rope")
        joined = TriggerSpec(id="gift", when=MemberJoinedPattern(character_ref="guide"), consequences=(gift,))
        session = start(build(triggers=(joined,), characters=(GUIDE,)))
        result = session.execute(JoinParty(character_ref="guide"))
        given = [event.character_id for event in result.events if event.code == "exploration.item.acquired"]
        assert given == [ids(session)[0]]

    def test_an_award_still_pays_an_actor_the_trap_killed(self):
        award = on_touch(AwardXP(character_id=ACTOR_SELECTOR, amount=100))
        session = start(build(idol(trap=trap(TrapEffect(kills=True))), triggers=(award,)))
        touch(session, 1)
        assert has_condition(session.party.members[1], Condition.DEAD)
        assert [member.xp > 0 for member in session.party.members] == [False, True, False, False]


class TestATrapOnACustomFeature:
    def test_it_springs_on_the_use_and_strikes_the_member_who_acted(self):
        session = start(build(idol(trap=trap())))
        before = [member.current_hp for member in session.party.members]
        result = touch(session, 2)
        (sprung,) = of(result, TrapEvent)
        assert (sprung.code, sprung.character_id) == ("exploration.trap.sprung", ids(session)[2])
        assert [i for i, member in enumerate(session.party.members) if member.current_hp < before[i]] == [2]
        assert sprung.feature_id == build_player_view(session).explored[0].features[0].id
        assert build_player_view(session).explored[0].features[0].trap_state == "sprung"

    def test_with_nobody_named_it_strikes_the_first_member(self):
        session = start(build(idol(trap=trap())))
        assert of(touch(session), TrapEvent)[0].character_id == ids(session)[0]

    def test_it_springs_once(self):
        session = start(build(idol(trap=trap())))
        touch(session)
        states = session.streams.export_states()
        assert of(touch(session), TrapEvent) == []
        assert session.streams.export_states() == states

    def test_it_has_its_chance_in_six_and_a_miss_shows_the_players_nothing(self):
        session = start(build(idol(trap=trap(chance_in_six=1))))
        result = touch(session)
        assert codes(result)[0] == "exploration.detection.rolled", "seed 5 rolls above 1"
        assert of(result, TrapEvent) == []
        assert [event.code for event in result.events if event.visibility is Visibility.PLAYER] == [
            "exploration.feature.used"
        ]

    @pytest.mark.parametrize("state", ["disarmed", "sprung"])
    def test_a_trap_the_referee_dealt_with_rolls_nothing(self, state):
        session = start(build(idol(trap=trap())))
        session.execute(SetTrapState(dungeon_id="hut", level_number=1, feature_id="idol", state=state))
        states = session.streams.export_states()
        assert codes(touch(session)) == ["exploration.feature.used"]
        assert session.streams.export_states() == states

    def test_any_of_several_uses_springs_it(self):
        ask = FeatureUseSpec(id="ask", label="Ask")
        push = FeatureUseSpec(id="push", label="Push")
        for use_id in ("ask", "push"):
            session = start(
                build(FeatureSpec(id="idol", kind="custom", uses=(ask, push), trap=trap(TrapEffect(manual="x"))))
            )
            assert of(session.execute(UseFeature(feature_id="idol", use_id=use_id)), TrapEvent)

    def test_the_price_the_trap_the_act_and_its_triggers_come_in_that_order(self):
        paid = FeatureUseSpec(label="Pay", price=PriceSpec(value_cp=100), narrative=NarrativeBlock(success="Done."))
        session = start(build(idol(use=paid, trap=trap()), triggers=(on_touch(SetFlag(key="x", value=1)),)))
        session.execute(GrantCoins(character_id=ids(session)[0], coins=Coins(gp=5)))
        order = [
            code
            for code in codes(touch(session))
            if code
            in ("exploration.trap.sprung", "exploration.feature.used", "session.flag.set", "party.items.removed")
            or "removed" in code
        ]
        assert order[1:] == ["exploration.trap.sprung", "exploration.feature.used", "session.flag.set"]
        assert "removed" in order[0]

    @pytest.mark.parametrize("why", ["gate", "price"])
    def test_a_refused_use_springs_nothing(self, why):
        use = (
            FeatureUseSpec(label="Go", requires=GateSpec(condition=FlagEqualsCondition(key="open", value=True)))
            if why == "gate"
            else FeatureUseSpec(label="Go", price=PriceSpec(value_cp=10_000_000))
        )
        session = start(build(idol(use=use, trap=trap())))
        code = "exploration.feature.gate_refused" if why == "gate" else "exploration.feature.cannot_pay"
        refused_untouched(session, UseFeature(feature_id="idol"), code)

    def test_a_member_the_trap_kills_still_used_the_feature(self):
        deadly = trap(TrapEffect(kills=True, poison=True))
        session = start(build(idol(trap=deadly), triggers=(on_touch(SetFlag(key="turned", value=True)),)))
        result = touch(session, 1)
        (death,) = of(result, DeathEvent)
        assert death.poison
        assert of(result, FeatureUsedEvent)[0].character_id == ids(session)[1]
        assert session.flags["turned"] is True

    def test_a_trap_that_hits_the_party_spares_the_petrified_and_the_dead(self):
        session = start(build(idol(trap=trap(TrapEffect(modifier=CURSE), affects="party"))))
        set_condition(session, 1, Condition.PETRIFIED)
        kill(session, 2)
        struck = [event.character_id for event in of(touch(session), LastingModifierEvent)]
        assert struck == [ids(session)[0], ids(session)[3]]

    def test_a_trap_nobody_can_find_has_no_found_text_and_no_found_state(self):
        assert "has a found_text, and nobody can find" in errors(build(idol(trap=trap(found_text="A wire."))))
        found = TrapStateCondition(dungeon_id="hut", level_number=1, feature_id="idol", state="found")
        variants = (DescriptionVariant(condition=found, text="x"),)
        problem = "feature 'idol', a custom feature, whose trap nobody can find"
        assert problem in errors(build(idol(trap=trap()), hut_fields={"description_when": variants}))
        cache = FeatureSpec(id="idol", kind="treasure_cache", coins=Coins(gp=1), trap=trap(found_text="A wire."))
        valid(build(cache, hut_fields={"description_when": variants}))

    def test_a_trap_on_a_construction_trick_is_refused_and_an_old_save_with_one_loads(self):
        slope = FeatureSpec(id="slope", kind="construction_trick", trap=trap())
        assert "nothing springs a trap on a construction trick" in errors(build(slope))
        document = json.loads(SAVE_2_36_0.read_text(encoding="utf-8"))
        (level,) = document["payload"]["adventure"]["dungeons"][0]["levels"]
        statue = next(feature for feature in level["areas"][0]["features"] if feature["trap"] is not None)
        statue["kind"] = "construction_trick"
        session = load_game(document)
        assert session.execute(UseFeature(feature_id="lever")).accepted
        build_player_view(session)

    def test_a_trap_that_kills_the_whole_party_ends_the_game_and_never_raises(self):
        use = FeatureUseSpec(label="Go", turns=6)
        session = start(build(idol(use=use, trap=trap(TrapEffect(kills=True), affects="party"))))
        result = touch(session)
        assert result.accepted and of(result, FeatureUsedEvent)
        assert session.mode is SessionMode.GAME_OVER

    def test_a_chute_moves_the_party_and_the_event_still_names_where_the_act_was(self):
        slide = TransitionSpec(
            kind="chute",
            position=(0, 0),
            to_dungeon_id="hut",
            to_level_number=1,
            to_position=(1, 0),
            to_facing=Direction.EAST,
        )
        monsters = KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=1),), aware=True)
        use = FeatureUseSpec(label="Go", turns=6)
        session = start(
            build(idol(use=use, trap=trap(TrapEffect(transition=slide))), cellar_fields={"encounter": monsters})
        )
        rounds = session.clock.rounds
        result = touch(session)
        (used,) = of(result, FeatureUsedEvent)
        assert (used.area_id, session.dungeon_state.location.position) == ("hut", (1, 0))
        assert session.mode is SessionMode.ENCOUNTER
        assert session.clock.rounds == rounds, "the act's turns don't pass in front of the monsters"

    def test_a_trap_with_no_use_to_spring_it_is_refused(self):
        problem = "feature 'idol' has a trap and no use to spring it"
        assert problem in errors(build(idol(use=None, trap=trap())))
        with pytest.raises(ContentValidationError, match="no use to spring it"):
            GameSession.new(build_party(), build(idol(use=None, trap=trap())), seed=SEED)

    def test_a_2_36_0_save_with_one_still_loads_and_plays_as_it_did(self):
        document = json.loads(SAVE_2_36_0.read_text(encoding="utf-8"))
        assert document["engine_version"] == "2.36.0"
        session = load_game(document)
        session.register_listener(Interpreter(session))
        build_player_view(session)
        # The codes and the hit points that 2.36.0 itself gave for the same two commands.
        assert codes(session.execute(UseFeature(feature_id="lever"))) == [
            "exploration.feature.used",
            "session.trigger.fired",
            "session.flag.set",
        ]
        assert codes(session.execute(MoveParty(direction=Direction.EAST))) == [
            "exploration.party.moved",
            "exploration.location.entered",
            "exploration.detection.rolled",
            "exploration.trap.sprung",
            "combat.damage.dealt",
            "combat.state.hit_points",
        ]
        assert [member.current_hp for member in session.party.members] == [4, 6, 6, 6]


class TestApplyHazard:
    def test_it_resolves_as_a_sprung_trap_does_on_the_traps_streams(self):
        """The same effect from the same stream states gives the same events, whether a trap or a hazard deals it."""
        effect = TrapEffect(
            damage_dice="1d3",
            save=SaveSpec(category=SaveCategory.SPELLS, on_save="half"),
            condition=Condition.BLIND,
            condition_duration_dice="1d6",
            condition_duration_unit=TimeUnit.TURN,
            modifier=CURSE,
        )
        by_trap = start(build(idol(trap=trap(effect, affects="party"))))
        by_hazard = start(build(idol()))
        sprung = touch(by_trap)
        # The trap's spring die is the one draw a hazard doesn't make.
        _throw_a_d6(by_hazard)
        struck = by_hazard.execute(ApplyHazard(character_ids=tuple(ids(by_hazard)), effect=effect))
        trap_events = [event for event in sprung.events[2:] if not isinstance(event, FeatureUsedEvent)]
        assert list(struck.events[1:]) == trap_events
        assert by_hazard.streams.export_states() == by_trap.streams.export_states()

    def test_the_save_the_text_and_one_event_for_everyone_it_strikes(self):
        gas = TrapEffect(kills=True, poison=True, save=SaveSpec(category=SaveCategory.DEATH))
        session = start(build(idol(), triggers=(on_touch(hazard(gas, "@party", text="A green mist rises.")),)))
        result = touch(session)
        (applied,) = of(result, HazardAppliedEvent)
        assert applied.character_ids == tuple(ids(session))
        assert applied.narrative == "A green mist rises."
        assert format_message(applied).endswith("A green mist rises.")
        assert sum(code.startswith("combat.save.") for code in codes(result)) == 4
        assert applied.visibility is Visibility.PLAYER and player_copy(applied) == applied

    def test_the_selectors_name_each_member_once_and_pass_over_a_statue(self):
        session = start(build(idol(), triggers=(on_touch(hazard(STING, "@actor", "@first", "@party")),)))
        set_condition(session, 0, Condition.PETRIFIED)
        (applied,) = of(touch(session, 2), HazardAppliedEvent)
        _, second, third, fourth = ids(session)
        assert applied.character_ids == (third, second, fourth)

    def test_an_actor_the_trap_killed_is_dropped_with_a_note(self):
        session = start(build(idol(trap=trap(TrapEffect(kills=True))), triggers=(on_touch(hazard()),)))
        result = touch(session)
        assert of(result, HazardAppliedEvent) == []
        assert notes(result) == ["trigger touch: consequence 0 (apply_hazard) dropped (nobody to strike)"]

    def test_the_refusals_draw_and_change_nothing(self):
        session = start(build(idol()))
        first, second, third, _ = ids(session)
        effect = TrapEffect(damage_dice="1d6", save=SaveSpec(category=SaveCategory.SPELLS), modifier=CURSE)
        kill(session, 1)
        set_condition(session, 2, Condition.PETRIFIED)

        def refused(code, *who, effect=effect):
            refused_untouched(session, ApplyHazard(character_ids=who, effect=effect), code)

        refused("session.command.unknown_member", first, "nobody")
        refused("party.member.dead", first, second)
        refused("party.member.petrified", first, third)
        lost = dict(kind="chute", position=(0, 0), to_level_number=1)
        nowhere = TransitionSpec(**lost, to_dungeon_id="x", to_position=(0, 0), to_facing=Direction.EAST)
        refused("session.command.unknown_location", first, effect=TrapEffect(transition=nowhere))
        off = TransitionSpec(**lost, to_dungeon_id="hut", to_position=(9, 9), to_facing=Direction.EAST)
        refused("session.command.out_of_bounds", first, effect=TrapEffect(transition=off))

    def test_a_hazard_that_moves_the_party_works_only_while_exploring(self):
        slide = TransitionSpec(
            kind="chute",
            position=(0, 0),
            to_dungeon_id="hut",
            to_level_number=1,
            to_position=(1, 0),
            to_facing=Direction.EAST,
        )
        session = start(build(idol(), triggers=(on_touch(hazard(TrapEffect(transition=slide), "@party")),)))
        touch(session)
        assert session.dungeon_state.location.position == (1, 0)
        session.execute(MoveParty(direction=Direction.WEST))
        assert session.execute(TravelToTown()).accepted
        slid = ApplyHazard(character_ids=(ids(session)[0],), effect=TrapEffect(transition=slide))
        rejection = refused_untouched(session, slid, "session.command.wrong_mode")
        assert rejection.params == {"command": "apply_hazard", "mode": "town"}
        assert session.execute(ApplyHazard(character_ids=(ids(session)[0],), effect=STING)).accepted

    def test_a_hazard_in_town_never_raises(self):
        poison = hazard(TrapEffect(damage_dice="1d2", condition=Condition.BLIND, modifier=CURSE), "@party")
        home = TriggerSpec(id="home", when=TownEnteredPattern(), consequences=(poison,))
        session = start(build(triggers=(home,)))
        result = session.execute(TravelToTown())
        assert of(result, HazardAppliedEvent) and session.mode is SessionMode.TOWN
        build_player_view(session)

    @pytest.mark.parametrize("mode", ["encounter", "battle"])
    def test_it_strikes_in_a_fight(self, mode):
        session = start(build(idol()))
        session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30))
        if mode == "battle":
            assert session.execute(EngageBattle()).accepted
        assert session.mode.value == mode
        effect = TrapEffect(kills=True, save=SaveSpec(category=SaveCategory.DEATH), modifier=CURSE)
        assert session.execute(ApplyHazard(character_ids=tuple(ids(session)), effect=effect)).accepted
        build_player_view(session)

    def test_a_document_addresses_selectors_and_resolves_its_transition(self):
        def problem(command):
            return errors(build(idol(), triggers=(on_touch(command),)))

        assert "names character 'character-0001'" in problem(hazard(STING, "character-0001"))
        away = TransitionSpec(
            kind="chute",
            position=(0, 0),
            to_dungeon_id="x",
            to_level_number=1,
            to_position=(0, 0),
            to_facing=Direction.EAST,
        )
        assert "transition targets unknown 'x' level 1" in problem(hazard(TrapEffect(transition=away)))
        slide = away.model_copy(update={"to_dungeon_id": "hut"})
        home = TriggerSpec(
            id="home", when=TownEnteredPattern(), consequences=(hazard(TrapEffect(transition=slide), "@party"),)
        )
        assert "in town, where no hazard moves it" in errors(build(triggers=(home,)))

    MOVING = hazard(
        TrapEffect(
            transition=TransitionSpec(
                kind="chute",
                position=(0, 0),
                to_dungeon_id="hut",
                to_level_number=1,
                to_position=(1, 0),
                to_facing=Direction.EAST,
            )
        ),
        "@party",
    )

    @pytest.mark.parametrize(
        ("pattern", "drive"),
        [
            (EncounterStartedPattern(), None),
            (StanceChangedPattern(), None),
            (StanceChangedPattern(cause="parley"), "parley"),
            (ParleyAnsweredPattern(), "parley"),
        ],
    )
    def test_a_moving_hazard_needs_the_encounter_ended_first(self, pattern, drive):
        """It would run only when the monsters happen to be calm, and always runs after an `EndEncounter`."""

        def fire(*consequences) -> tuple[Adventure, list[str], bool]:
            when = TriggerSpec(id="t", when=pattern, consequences=consequences)
            adventure = build(triggers=(when,))
            session = GameSession.new(build_party(), build(), seed=SEED)
            session.adventure = adventure
            session.register_listener(Interpreter(session))
            session.execute(EnterDungeon(dungeon_id="hut"))
            session.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=60))
            for _ in range(20):
                if drive is None or session.fired_triggers or session.mode is not SessionMode.ENCOUNTER:
                    break
                session.execute(Parley(character_id=ids(session)[0]))
            assert session.fired_triggers
            dropped = [event.text for event in session.event_log if isinstance(event, NoteRecordedEvent)]
            return adventure, dropped, any(isinstance(event, HazardAppliedEvent) for event in session.event_log)

        adventure, dropped, ran = fire(self.MOVING)
        note = "trigger t: consequence 0 (apply_hazard) dropped (session.command.wrong_mode)"
        assert dropped == ([] if ran else [note]), "it runs when the monsters turned out calm, and is dropped otherwise"
        assert "put an end_encounter before it" in errors(adventure)
        adventure, dropped, ran = fire(EndEncounter(outcome="parley"), self.MOVING)
        assert (dropped, ran) == ([], True)
        valid(adventure)

    def test_a_moving_hazard_runs_when_an_encounter_has_ended(self):
        ended = TriggerSpec(id="t", when=EncounterEndedPattern(), consequences=(self.MOVING,))
        session = start(build(triggers=(ended,)))
        session.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=60))
        assert of(session.execute(EndEncounter(outcome="departed")), HazardAppliedEvent)

    def test_a_moving_hazard_on_the_way_into_town_needs_a_placement_first(self):
        back = PlaceParty(
            location=PartyLocation(kind="dungeon", dungeon_id="hut", level_number=1, position=(0, 0), facing="east")
        )
        home = TriggerSpec(id="home", when=TownEnteredPattern(), consequences=(back, self.MOVING))
        session = start(build(triggers=(home,)))
        assert of(session.execute(TravelToTown()), HazardAppliedEvent)

    def test_a_save_whose_hazard_leads_nowhere_is_refused_when_it_loads(self):
        slide = TransitionSpec(
            kind="chute",
            position=(0, 0),
            to_dungeon_id="hut",
            to_level_number=1,
            to_position=(1, 0),
            to_facing=Direction.EAST,
        )
        session = start(build(idol(), triggers=(on_touch(hazard(TrapEffect(transition=slide))),)))
        document = json.loads(frozen(session))
        consequence = document["payload"]["adventure"]["triggers"][0]["consequences"][0]
        consequence["effect"]["transition"]["to_level_number"] = 9
        with pytest.raises(ContentValidationError, match="unknown 'hut' level 9"):
            load_game(document)

    def test_a_member_named_twice_and_nobody_named_never_construct(self):
        with pytest.raises(ValidationError):
            ApplyHazard(character_ids=("a", "a"), effect=STING)
        with pytest.raises(ValidationError):
            LiftModifier(character_ids=(), modifier_id="x")


def _throw_a_d6(session: GameSession) -> None:
    roll("1d6", session.streams.get("exploration"))


class TestLastingModifiers:
    LAY = on_touch(hazard(TrapEffect(modifier=CURSE)))

    def test_it_changes_the_members_rolls_until_it_is_lifted(self):
        session = start(build(idol(), triggers=(self.LAY,)))
        touch(session, 1)
        cursed = session.party.members[1]
        assert modifier_total(cursed, "attack_bonus") == -2
        session.execute(AdvanceTime(n=400, unit=TimeUnit.TURN))
        assert modifier_total(cursed, "attack_bonus") == -2
        assert session.execute(LiftModifier(character_ids=(ids(session)[1],), modifier_id="idol_curse")).accepted
        assert modifier_total(cursed, "attack_bonus") == 0
        assert effects(session) == []

    def test_the_players_see_who_carries_it_and_what_it_does_and_never_its_id(self):
        session = start(build(idol(), triggers=(self.LAY,)))
        result = touch(session, 1)
        (shown,) = effects(session)
        assert (shown.character_id, shown.kind) == (ids(session)[1], "lasting_modifier")
        assert (shown.label, shown.modifiers) == ("The idol's curse", CURSE.modifiers)
        assert shown.remaining_rounds is None
        (laid,) = of(result, LastingModifierEvent)
        assert (laid.code, laid.modifier_id) == ("party.modifier.laid", "idol_curse")
        copied = player_copy(laid)
        assert isinstance(copied, LastingModifierEvent)
        assert (copied.modifier_id, copied.modifier_handle) == ("", shown.modifier_handle)
        players = [sent.model_dump_json() for event in result.events if (sent := player_copy(event)) is not None]
        assert not any("idol_curse" in line for line in players)
        assert "idol_curse" not in build_player_view(session).model_dump_json()

    def test_the_handle_outlives_a_save_and_a_replay(self):
        party = build_party()
        starting = copy.deepcopy(party_to_document(party.members))
        adventure = build(idol(trap=trap()), triggers=(self.LAY,))
        session = start(adventure, party=party)
        touch(session, 1)
        restored = load_game(json.loads(frozen(session)))
        assert effects(restored) == effects(session)
        replayed = replay_game(SEED, starting, adventure, Ruleset(), list(session.command_log))
        assert effects(replayed) == effects(session)
        assert replayed.streams.export_states() == session.streams.export_states()

    def test_a_companion_the_referee_controls_keeps_theirs_from_the_players(self):
        timed = CURSE.model_copy(update={"duration_unit": TimeUnit.TURN, "duration_amount": 1})
        session = start(build(idol(), triggers=(on_touch(hazard(TrapEffect(modifier=timed))),), characters=(GUIDE,)))
        session.execute(JoinParty(character_ref="guide"))
        (laid,) = of(touch(session, 4), LastingModifierEvent)
        assert laid.visibility is Visibility.REFEREE and player_copy(laid) is None
        assert effects(session) == []
        (expired,) = of(session.execute(AdvanceTime(n=1, unit=TimeUnit.TURN)), LastingModifierEvent)
        assert expired.visibility is Visibility.REFEREE

    def test_one_with_a_duration_ends_by_itself_and_the_players_hear_of_it(self):
        timed = CURSE.model_copy(update={"duration_unit": TimeUnit.TURN, "duration_amount": 2})
        session = start(build(idol(), triggers=(on_touch(hazard(TrapEffect(modifier=timed))),)))
        touch(session, 1)
        assert effects(session)[0].remaining_rounds == 2 * ROUNDS_PER_TURN
        assert of(session.execute(AdvanceTime(n=1, unit=TimeUnit.TURN)), LastingModifierEvent) == []
        (expired,) = of(session.execute(AdvanceTime(n=1, unit=TimeUnit.TURN)), LastingModifierEvent)
        assert (expired.code, expired.character_id) == ("party.modifier.expired", ids(session)[1])
        assert modifier_total(session.party.members[1], "attack_bonus") == 0

    def test_laying_it_again_replaces_it_and_starts_its_time_over(self):
        timed = CURSE.model_copy(update={"duration_unit": TimeUnit.TURN, "duration_amount": 2})
        session = start(build(idol(), triggers=(on_touch(hazard(TrapEffect(modifier=timed))),)))
        touch(session, 1)
        session.execute(AdvanceTime(n=1, unit=TimeUnit.TURN))
        assert [event.code for event in of(touch(session, 1), LastingModifierEvent)] == ["party.modifier.laid"]
        assert [effect.remaining_rounds for effect in effects(session)] == [2 * ROUNDS_PER_TURN]

    def test_a_passed_save_spares_the_member_whatever_the_save_halves(self):
        """The SRD's save bonuses can't fail a member with +20, and -20 can't pass one."""
        for value, laid in ((20, 0), (-20, 1)):
            ward = LastingModifier(id="ward", label="Ward", modifiers=(ModifierSpec(kind="save_bonus", value=value),))
            save = SaveSpec(category=SaveCategory.SPELLS, on_save="half")
            session = start(build(idol()))
            member = ids(session)[0]
            session.execute(ApplyHazard(character_ids=(member,), effect=TrapEffect(modifier=ward)))
            session.execute(ApplyHazard(character_ids=(member,), effect=TrapEffect(save=save, modifier=CURSE)))
            assert len(session.ledger.active_on(member, "lasting_modifier:idol_curse")) == laid

    def test_it_counts_as_a_spells_modifier_does_and_isnt_dispellable(self):
        """Only the largest penalty and the largest bonus on one kind of roll count."""

        def lay(id: str, value: int) -> TrapEffect:
            return TrapEffect(
                modifier=LastingModifier(id=id, label=id, modifiers=(ModifierSpec(kind="attack_bonus", value=value),))
            )

        session = start(build(idol()))
        member = ids(session)[0]
        for id, value in (("a", -2), ("b", -3), ("c", 1)):
            session.execute(ApplyHazard(character_ids=(member,), effect=lay(id, value)))
        assert modifier_total(session.party.members[0], "attack_bonus") == -3 + 1
        (effect,) = session.ledger.active_on(member, "lasting_modifier:a")
        assert not effect.definition.dispellable

    def test_a_member_the_damage_kills_gets_none(self):
        session = start(build(idol()))
        effect = TrapEffect(damage_dice="100d6", modifier=CURSE)
        result = session.execute(ApplyHazard(character_ids=(ids(session)[0],), effect=effect))
        assert of(result, LastingModifierEvent) == []

    def test_the_shrine_lifts_what_the_idol_laid_and_offers_only_while_its_needed(self):
        carried = EffectActiveCondition(kind="idol_curse")
        shrine = FeatureSpec(id="shrine", kind="custom", use=FeatureUseSpec(label="Pray", shown_when=(carried,)))
        prayer = TriggerSpec(
            id="pray",
            when=FeatureUsedPattern(dungeon_id="hut", level_number=1, feature_id="shrine"),
            consequences=(LiftModifier(character_ids=("@party",), modifier_id="idol_curse"),),
            repeatable=True,
        )
        session = start(build(idol(), shrine, triggers=(self.LAY, prayer)))
        assert not session.execute(UseFeature(feature_id="shrine")).accepted
        touch(session, 1)
        touch(session, 2)
        result = session.execute(UseFeature(feature_id="shrine"))
        lifted = of(result, LastingModifierEvent)
        assert [(event.code, event.character_id) for event in lifted] == [
            ("party.modifier.lifted", ids(session)[1]),
            ("party.modifier.lifted", ids(session)[2]),
        ]
        assert notes(result) == []
        assert not session.execute(UseFeature(feature_id="shrine")).accepted

    def test_an_id_that_is_an_engines_effect_kind_collides_with_nothing(self):
        light = CURSE.model_copy(update={"id": "light"})
        session = start(build(idol()))
        session.execute(ApplyHazard(character_ids=(ids(session)[0],), effect=TrapEffect(modifier=light)))
        lit = EffectActiveCondition(kind="light")
        assert condition_holds(lit, members=session.party.members, flags={}, ledger=session.ledger)
        view = build_player_view(session)
        assert [effect.kind for effect in view.effects] == ["lasting_modifier"]

    def test_the_lift_refusals_change_nothing_and_a_trigger_with_nobody_to_lift_notes_it(self):
        lift = LiftModifier(character_ids=("@party",), modifier_id="idol_curse")
        never = on_touch(lift, id="lift")
        elsewhere = TriggerSpec(
            id="f", when=FlagSetPattern(key="f"), consequences=(hazard(TrapEffect(modifier=CURSE), "@first"),)
        )
        session = start(build(idol(), triggers=(never, elsewhere)))
        first = ids(session)[0]
        direct = LiftModifier(character_ids=(first,), modifier_id="idol_curse")
        rejection = refused_untouched(session, direct, "party.modifier.not_carried")
        assert rejection.params == {"character": first, "modifier": "idol_curse"}
        unknown = LiftModifier(character_ids=("nobody",), modifier_id="idol_curse")
        refused_untouched(session, unknown, "session.command.unknown_member")
        assert notes(touch(session)) == [
            "trigger lift: consequence 0 (lift_modifier) dropped (nobody it names carries the modifier)"
        ]

    def test_lifting_what_nothing_lays_is_refused_when_the_document_loads(self):
        lift = on_touch(LiftModifier(character_ids=("@party",), modifier_id="idol_curse"))
        assert "lifts modifier 'idol_curse', which nothing in the adventure lays" in errors(
            build(idol(), triggers=(lift,))
        )
        valid(build(idol(trap=trap(TrapEffect(modifier=CURSE))), triggers=(lift,)))

    @pytest.mark.parametrize(
        "spec",
        [
            ModifierSpec(kind="damage_multiplier", value=2),
            ModifierSpec(kind="attack_bonus", value=0),
            ModifierSpec(kind="attack_bonus", value=21),
            ModifierSpec(kind="damage_bonus", dice="1d6", value=1),
            ModifierSpec(kind="attack_bonus", value=1, melee_only=True),
            ModifierSpec(kind="attack_bonus", value=1, element="fire"),
            ModifierSpec(kind="save_bonus", value=1, save_categories=("luck",)),
            ModifierSpec(kind="save_bonus", value=1, element="luck"),
        ],
    )
    def test_a_modifier_the_rules_would_ignore_never_constructs(self, spec):
        with pytest.raises(ValidationError):
            LastingModifier(id="x", label="X", modifiers=(spec,))

    @pytest.mark.parametrize(
        "duration",
        [
            dict(duration_amount=3),
            dict(duration_unit=TimeUnit.TURN),
            dict(duration_unit=TimeUnit.TURN, duration_amount=1, duration_dice="1d6"),
            dict(duration_unit=TimeUnit.TURN, duration_dice="1d6-1"),
            dict(duration_unit=TimeUnit.TURN, duration_amount=0),
        ],
    )
    def test_a_duration_is_whole(self, duration):
        with pytest.raises(ValidationError):
            LastingModifier(id="x", label="X", modifiers=CURSE.modifiers, **duration)

    def test_an_element_the_rules_know_constructs(self):
        warm = LastingModifier(
            id="x", label="X", modifiers=(ModifierSpec(kind="save_bonus", value=2, element=Element.COLD),)
        )
        assert warm.modifiers[0].element == "cold"

    def test_the_strength_laid_earliest_applies_and_the_view_shows_which(self):
        def lay(id: str, value: int) -> ApplyHazard:
            spec = ModifierSpec(kind="strength_set", value=value)
            effect = TrapEffect(modifier=LastingModifier(id=id, label=id, modifiers=(spec,)))
            return ApplyHazard(character_ids=(ids(session)[0],), effect=effect)

        def in_force() -> list[str]:
            view = build_player_view(session)
            score = view.party[0].effective_strength
            assert score == session.party.members[0].effective_strength
            return [effect.label for effect in view.effects if effect.modifiers[0].value == score]

        session = start(build(idol()))
        session.execute(lay("weak", 3))
        session.execute(lay("strong", 18))
        assert in_force() == ["weak"]
        session.execute(lay("weak", 3))
        assert in_force() == ["strong"], "laying an id again counts as laying it then"

    CURED_BY = staticmethod(
        lambda *who: TriggerSpec(
            id="pray",
            when=FeatureUsedPattern(dungeon_id="hut", level_number=1, feature_id="shrine"),
            consequences=(LiftModifier(character_ids=who, modifier_id="idol_curse"),),
            repeatable=True,
        )
    )
    SHRINE = FeatureSpec(
        id="shrine",
        kind="custom",
        use=FeatureUseSpec(
            label="Pray", shown_when=(EffectActiveCondition(kind="idol_curse"),), price=PriceSpec(value_cp=500)
        ),
    )

    def test_a_paid_cure_reaches_a_dead_carrier_and_the_offer_goes(self):
        session = start(build(idol(), self.SHRINE, triggers=(self.LAY, self.CURED_BY("@party"))))
        session.execute(GrantCoins(character_id=ids(session)[0], coins=Coins(gp=50)))
        touch(session, 1)
        kill(session, 1)
        result = session.execute(UseFeature(feature_id="shrine"))
        assert [event.character_id for event in of(result, LastingModifierEvent)] == [ids(session)[1]]
        assert notes(result) == [] and effects(session) == []
        refused_untouched(session, UseFeature(feature_id="shrine"), "exploration.feature.not_usable")

    def test_first_is_still_the_first_living_member(self):
        session = start(build(idol(), self.SHRINE, triggers=(self.LAY, self.CURED_BY("@first"))))
        session.execute(GrantCoins(character_id=ids(session)[1], coins=Coins(gp=50)))
        touch(session, 0)
        kill(session, 0)
        result = session.execute(UseFeature(feature_id="shrine"))
        assert of(result, LastingModifierEvent) == []
        assert notes(result) == [
            "trigger pray: consequence 0 (lift_modifier) dropped (nobody it names carries the modifier)"
        ]

    def test_an_actor_the_trap_killed_is_still_freed(self):
        lift = on_touch(LiftModifier(character_ids=(ACTOR_SELECTOR,), modifier_id="idol_curse"))
        deadly = trap(TrapEffect(kills=True))
        carries = TriggerSpec(
            id="f", when=FlagSetPattern(key="f"), consequences=(hazard(TrapEffect(modifier=CURSE), "@first"),)
        )
        session = start(build(idol(trap=deadly), triggers=(lift, carries)))
        session.execute(SetFlag(key="f", value=1))
        assert len(effects(session)) == 1
        result = touch(session, 0)
        assert of(result, DeathEvent)
        assert [event.code for event in of(result, LastingModifierEvent)] == ["party.modifier.lifted"]
        assert effects(session) == []

    def test_a_raised_member_still_carries_it(self):
        session = start(build(idol(), triggers=(self.LAY,)))
        session.execute(GrantCoins(character_id=ids(session)[0], coins=Coins(pp=300)))
        touch(session, 1)
        kill(session, 1)
        assert session.execute(TravelToTown()).accepted
        assert session.execute(PurchaseHealing(character_id=ids(session)[1], service="raise_dead")).accepted
        assert not has_condition(session.party.members[1], Condition.DEAD)
        assert modifier_total(session.party.members[1], "attack_bonus") == -2
        assert [effect.character_id for effect in effects(session)] == [ids(session)[1]]

    def test_strength_and_a_category_of_save(self):
        withered = LastingModifier(
            id="arm",
            label="Withered arm",
            modifiers=(
                ModifierSpec(kind="strength_set", value=3),
                ModifierSpec(kind="save_bonus", value=-4, save_categories=("spells",)),
            ),
        )
        session = start(build(idol()))
        session.execute(ApplyHazard(character_ids=(ids(session)[0],), effect=TrapEffect(modifier=withered)))
        member = session.party.members[0]
        assert member.effective_strength == 3
        assert modifier_total(member, "save_bonus", save_category="spells") == -4
        assert modifier_total(member, "save_bonus", save_category="death") == 0


PIT = TrapSpec(
    kind="room",
    trigger="enter",
    chance_in_six=6,
    effect=STING,
    sprung_text="The floor tips away.",
    found_text="One flagstone sits proud of the rest.",
)


class TestTrapTexts:
    def test_a_room_traps_two_texts_reach_the_players(self):
        result = start(build(cellar_fields={"trap": PIT})).execute(MoveParty(direction=Direction.EAST))
        (sprung,) = of(result, TrapEvent)
        copied = player_copy(sprung)
        assert copied is not None and copied.narrative == "The floor tips away."
        assert format_message(copied).endswith("The floor tips away.")

        session = start(build(cellar_fields={"trap": PIT}))
        found = self._find(session)
        assert found.narrative == "One flagstone sits proud of the rest."

    @staticmethod
    def _find(session: GameSession) -> TrapEvent:
        """Have every member search until one finds the trap, getting the attempts back between rounds of tries."""
        for _ in range(20):
            for member in ids(session):
                events = of(session.execute(Search(character_id=member, kind="room_traps")), TrapEvent)
                if events:
                    return events[0]
            session.dungeon_state.search_attempts.clear()
        raise AssertionError("nobody found the trap")

    def test_a_cache_traps_two_texts_on_an_inspection_and_a_failed_removal(self):
        needle = trap(sprung_text="A needle darts out.", found_text="A pinhole by the lock.")
        chest = FeatureSpec(id="chest", kind="treasure_cache", coins=Coins(gp=1), trap=needle)
        session = start(build(chest), party=build_party((("Nim", "thief"), ("Hild", "fighter"))))
        thief = ids(session)[0]
        found: list[TrapEvent] = []
        while not found:
            session.dungeon_state.inspect_attempts.clear()
            found = of(session.execute(InspectTreasure(character_id=thief, feature_id="chest")), TrapEvent)
        assert (found[0].code, found[0].narrative) == ("exploration.trap.found", "A pinhole by the lock.")
        (outcome,) = of(session.execute(RemoveTreasureTrap(character_id=thief, feature_id="chest")), TrapEvent)
        assert (outcome.code, outcome.narrative) == ("exploration.trap.sprung", "A needle darts out.")

    def test_a_trap_with_no_text_has_none(self):
        assert of(touch(start(build(idol(trap=trap())))), TrapEvent)[0].narrative is None


class TestTrapStateCondition:
    SPRUNG = TrapStateCondition(dungeon_id="hut", level_number=1, area_id="cellar", state="sprung")

    def test_a_description_changes_once_the_trap_has_sprung_with_no_trigger(self):
        open_pit = DescriptionVariant(condition=self.SPRUNG, text="An open pit.")
        fields = {"trap": PIT, "description": "A bare cellar.", "description_when": (open_pit,)}
        safe = PIT.model_copy(update={"chance_in_six": 1})
        for spec, text in ((PIT, "An open pit."), (safe, "A bare cellar.")):
            session = start(build(cellar_fields={**fields, "trap": spec}))
            session.execute(MoveParty(direction=Direction.EAST))
            cellar = next(area for area in build_player_view(session).explored[0].areas if area.id == "cellar")
            assert cellar.description == text

    @pytest.mark.parametrize("state", ["found", "sprung", "removed"])
    def test_it_reads_one_state_at_a_time(self, state):
        session = start(build(idol(trap=trap())))
        session.dungeon_state.found_traps.append("hut:1:idol")
        if state != "found":
            told = "sprung" if state == "sprung" else "disarmed"
            session.execute(SetTrapState(dungeon_id="hut", level_number=1, feature_id="idol", state=told))
        assert session.known_trap_states == {"hut:1:idol": state}
        for asked in ("found", "sprung", "removed"):
            for negate in (False, True):
                condition = TrapStateCondition(
                    dungeon_id="hut", level_number=1, feature_id="idol", state=asked, negate=negate
                )
                assert session._condition_holds(condition) is ((asked == state) != negate)

    def test_it_reads_what_the_party_knows_and_never_what_changed_out_of_its_sight(self):
        session = start(build(cellar_fields={"trap": PIT}))
        sprung = SetTrapState(dungeon_id="hut", level_number=1, area_id="cellar", state="sprung")
        session.execute(sprung)
        assert not session._condition_holds(self.SPRUNG), "the party never knew of the trap"

    def test_it_needs_the_trap_states(self):
        with pytest.raises(ValueError, match="known_trap_states"):
            condition_holds(self.SPRUNG, members=[], flags={}, ledger=EffectsLedger())

    def test_it_names_one_trap(self):
        for named in ({}, {"area_id": "a", "feature_id": "f"}):
            with pytest.raises(ValidationError):
                TrapStateCondition(dungeon_id="hut", level_number=1, state="found", **named)

    @pytest.mark.parametrize(
        ("named", "problem"),
        [
            (dict(level_number=9, area_id="cellar"), "unknown 'hut' level 9"),
            (dict(level_number=1, area_id="attic"), "unknown area 'attic'"),
            (dict(level_number=1, area_id="cellar"), "area 'cellar', which has no trap"),
            (dict(level_number=1, feature_id="idol"), "feature 'idol', which has no trap"),
        ],
    )
    def test_a_document_resolves_it(self, named, problem):
        condition = TrapStateCondition(dungeon_id="hut", state="sprung", **named)
        variants = (DescriptionVariant(condition=condition, text="x"),)
        assert f"condition references {problem}" in errors(build(idol(), hut_fields={"description_when": variants}))


def test_healing_and_every_other_member_command_take_the_actor():
    healed = on_touch(HealMember(character_id=ACTOR_SELECTOR, amount=1, healing_source="natural"))
    adventure = build(idol(), triggers=(healed,))
    session = start(adventure)
    member = ids(session)[1]
    session.execute(DamageMember(character_id=member, amount=1))
    hurt = session.party.members[1].current_hp
    touch(session, 1)
    assert session.party.members[1].current_hp == hurt + 1
    assert not has_condition(session.party.members[1], Condition.DEAD)


CHUTE = TrapEffect(
    transition=TransitionSpec(
        kind="chute",
        position=(0, 0),
        to_dungeon_id="hut",
        to_level_number=1,
        to_position=(1, 0),
        to_facing=Direction.EAST,
    )
)
TURN = ROUNDS_PER_TURN


def goblins(stance: ReactionResult = ReactionResult.INDIFFERENT) -> KeyedEncounter:
    return KeyedEncounter(
        monsters=(KeyedMonster(template_id="goblin", count_fixed=2),), stance=stance, aware=True, party_aware=True
    )


def meet(session: GameSession, stance: ReactionResult = ReactionResult.INDIFFERENT) -> None:
    """Put a wandering pair of orcs at the stance in front of the party."""
    spawn = SpawnMonsters(
        template_id="orc", count_fixed=2, distance_feet=30, stance=stance, aware=True, party_aware=True
    )
    assert session.execute(spawn).accepted
    assert session.mode is SessionMode.ENCOUNTER


class TestATrapInFrontOfCalmCreatures:
    @pytest.mark.parametrize("calm", [False, True], ids=["exploring", "calm"])
    @pytest.mark.parametrize("landing", ["no_chute", "empty", "encounter"])
    @pytest.mark.parametrize("turns", [0, 3])
    def test_the_time_an_act_takes(self, calm, landing, turns):
        """The act's turns pass unless a chute lands the party among monsters, whatever the party stood in front of."""
        effect = STING if landing == "no_chute" else CHUTE
        cellar = {"encounter": goblins(ReactionResult.HOSTILE)} if landing == "encounter" else {}
        use = FeatureUseSpec(label="Touch the idol", turns=turns)
        session = start(build(idol(use=use, trap=trap(effect)), cellar_fields=cellar))
        if calm:
            meet(session)
        met, rounds = session.encounter, session.clock.rounds
        result = touch(session)
        assert result.accepted
        passed = session.clock.rounds - rounds
        if landing == "no_chute":
            assert session.encounter is met
            # An act with no turns takes one encounter round, and no time at all while exploring.
            assert passed == (turns * TURN if turns or not calm else 1)
            return
        assert session.dungeon_state.location.position == (1, 0)
        ended = [event.outcome for event in of(result, EncounterEndedEvent)]
        assert ended == (["departed"] if calm else [])
        # Every encounter costs at least a turn as it ends, this one included.
        closing = TURN if calm else 0
        if landing == "empty":
            assert session.mode is SessionMode.EXPLORING and session.encounter is None
            assert passed == closing + turns * TURN
        else:
            assert session.mode is SessionMode.ENCOUNTER and session.encounter.area_ref == "hut:1:cellar"
            assert (passed, session.encounter.round) == (closing, 0)

    def test_the_encounter_ends_before_the_party_moves(self):
        session = start(build(idol(trap=trap(CHUTE)), cellar_fields={"encounter": goblins(ReactionResult.HOSTILE)}))
        meet(session)
        order = [
            code
            for code in codes(touch(session))
            if code
            in {
                "exploration.trap.sprung",
                "encounter.ended",
                "exploration.location.entered",
                "encounter.started",
                "exploration.feature.used",
            }
        ]
        assert order == [
            "exploration.trap.sprung",
            "encounter.ended",
            "exploration.location.entered",
            "encounter.started",
            "exploration.feature.used",
        ]

    @pytest.mark.parametrize("stance", [ReactionResult.INDIFFERENT, ReactionResult.FRIENDLY])
    def test_a_keyed_group_stays_and_is_remembered_at_its_stance(self, stance):
        session = start(build(idol(trap=trap(CHUTE)), hut_fields={"encounter": goblins(stance)}))
        assert session.mode is SessionMode.ENCOUNTER
        touch(session)
        assert session.encounter is None
        assert session.keyed_group_state("hut:1:hut") == "calm"
        assert [group.stance for group in session.dungeon_state.keyed_groups["hut:1:hut"]] == [stance]
        # The group lets the party be when it walks back in, and goes up to it as before.
        back = session.execute(MoveParty(direction=Direction.WEST))
        assert back.accepted and session.encounter is None
        assert session.execute(Approach()).accepted
        assert session.encounter.stance == stance.value

    def test_a_wandering_group_is_gone(self):
        session = start(build(idol(trap=trap(CHUTE))))
        meet(session)
        touch(session)
        session.execute(MoveParty(direction=Direction.WEST))
        assert session.encounter is None and session.dungeon_state.keyed_groups == {}

    @pytest.mark.parametrize("stance", [ReactionResult.INDIFFERENT, ReactionResult.FRIENDLY])
    @pytest.mark.parametrize("by", ["trap", "hazard"])
    def test_harm_with_no_move_leaves_the_encounter_open_and_the_creatures_calm(self, by, stance):
        harm = TrapEffect(
            damage_dice="1d2", save=SaveSpec(category=SaveCategory.SPELLS, on_save="half"), modifier=CURSE
        )
        features, triggers = ((idol(trap=trap(harm)),), ()) if by == "trap" else ((idol(),), (on_touch(hazard(harm)),))
        session = start(build(*features, triggers=triggers))
        meet(session, stance)
        met = session.encounter
        result = touch(session)
        assert [code for code in codes(result) if code.startswith("combat.save.")]
        assert session.encounter is met and not met.fought
        assert met.stance == stance.value
        assert not any("stance" in code for code in codes(result))

    def test_a_trap_that_kills_everyone_ends_the_game_with_or_without_a_chute(self):
        for effect in (TrapEffect(kills=True), CHUTE.model_copy(update={"kills": True})):
            session = start(
                build(
                    idol(trap=trap(effect, affects="party")),
                    hut_fields={"encounter": goblins()},
                    cellar_fields={"encounter": goblins(ReactionResult.HOSTILE)},
                )
            )
            rounds = session.clock.rounds
            result = touch(session)
            assert result.accepted and session.mode is SessionMode.GAME_OVER
            assert session.encounter is None and session.clock.rounds == rounds
            assert session.keyed_group_state("hut:1:hut") == "calm"
            build_player_view(load_game(save_game(session)))

    def test_a_door_trap_that_a_knock_scroll_springs_ends_the_encounter_too(self):
        chute = CHUTE.model_copy(update={"transition": CHUTE.transition.model_copy(update={"to_position": (2, 0)})})
        level = LevelSpec(
            number=1,
            width=3,
            height=1,
            entrance=(0, 0),
            light="daylight",
            edges={"1,0:west": Edge(kind=EdgeKind.DOOR, door=DoorSpec())},
            areas=(AreaSpec(id="pit", name="Pit", cells=((1, 0),), trap=trap(chute, kind="room")),),
            wandering=WanderingSpec(chance_in_six=0),
        )
        dungeon = DungeonSpec(id="hut", name="Hut", levels=(level,))
        session = start(build().model_copy(update={"dungeons": (dungeon,)}))
        meet(session)
        reader = session.party.members[3]
        scroll = MagicItemInstance(
            instance_id="magic-item-9002",
            template_id="spell_scroll_1",
            identified=True,
            state={"spell_list": "magic_user", "spells": ("knock",)},
        )
        reader.inventory.items.append(scroll)
        mode = load_spells().get("knock").modes[0].key
        read = UseItem(
            character_id=reader.id,
            item_id=scroll.instance_id,
            spell_id="knock",
            mode=mode,
            targets=("door:hut:1:0,0:east",),
        )
        result = session.execute(read)
        assert [event.outcome for event in of(result, EncounterEndedEvent)] == ["departed"]
        assert session.encounter is None and session.dungeon_state.location.position == (2, 0)

    def test_a_save_in_front_of_them_plays_on_the_same(self):
        session = start(build(idol(trap=trap(CHUTE)), hut_fields={"encounter": goblins()}))
        loaded = load_game(json.loads(frozen(session)))
        loaded.register_listener(Interpreter(loaded))
        touch(session, 1)
        touch(loaded, 1)
        assert frozen(loaded) == frozen(session)

    def test_the_refusals_come_in_the_documented_order(self):
        """Every reason holds at once, and each step takes the first one away."""
        gate = GateSpec(condition=FlagEqualsCondition(key="open", value=True))
        use = FeatureUseSpec(id="touch", label="Touch", requires=gate, price=PriceSpec(value_cp=10_000_000))
        session = start(build(idol(use=use, trap=trap())))
        meet(session, ReactionResult.UNCERTAIN)
        kill(session, 1)
        dead, able = ids(session)[1], ids(session)[0]

        def refused(code, feature_id="idol", use_id="touch", character_id=dead):
            refused_untouched(
                session, UseFeature(feature_id=feature_id, use_id=use_id, character_id=character_id), code
            )

        refused("exploration.feature.unknown", feature_id="nothing", use_id="nothing")
        refused("exploration.feature.use_unknown", use_id="nothing")
        refused("exploration.feature.not_calm")
        refused("exploration.feature.not_calm", character_id=None)
        session.encounter.stance = ReactionResult.INDIFFERENT.value
        refused("session.command.member_incapacitated")
        refused("session.command.unknown_member", character_id="nobody")
        confuse(session, able)
        refused("session.command.member_confused", character_id=able)
        for index in (2, 3):
            set_condition(session, index, Condition.ASLEEP)
        refused("exploration.feature.nobody_able_to_act", character_id=None)
        (act,) = build_player_view(session).explored[0].features[0].uses
        assert [rejection.code for rejection in act.rejections] == ["exploration.feature.nobody_able_to_act"]
        assert {member: [r.code for r in found] for member, found in act.member_rejections.items()} == {
            able: ["session.command.member_confused"],
            **{member: ["session.command.member_incapacitated"] for member in ids(session)[1:]},
        }
        session = start(build(idol(use=use, trap=trap())))
        meet(session)
        refused("exploration.feature.gate_refused", character_id=able)
        assert session.execute(SetFlag(key="open", value=True)).accepted
        refused("exploration.feature.cannot_pay", character_id=able)


class TestAMovingHazardInFrontOfCalmCreatures:
    """It ends the encounter as `departed` and then moves the party, as a trap's chute does, whatever triggers it."""

    FALL = hazard(CHUTE, "@party")

    def session(self, by: str, group: str, landing: str, *consequences) -> GameSession:
        """The party in front of calm creatures, with a trigger on a three-turn act or on the third turn."""
        consequences = consequences or (self.FALL,)
        pattern = (
            FeatureUsedPattern(dungeon_id="hut", level_number=1, feature_id="idol")
            if by == "use"
            else TimeElapsedPattern(turns=3, since_flag="met")
        )
        encounter = {"encounter": goblins()} if group == "keyed" else {}
        session = start(
            build(
                idol(use=FeatureUseSpec(label="Touch the idol", turns=3)),
                triggers=(TriggerSpec(id="t", when=pattern, consequences=consequences),),
                hut_fields=encounter,
                cellar_fields={"encounter": goblins(ReactionResult.HOSTILE)} if landing == "encounter" else {},
            )
        )
        if group == "wandering":
            meet(session)
        assert session.execute(SetFlag(key="met", value=True)).accepted
        return session

    def fire(self, session: GameSession, by: str):
        result = touch(session) if by == "use" else session.execute(AdvanceTime(n=3, unit=TimeUnit.TURN))
        assert result.accepted
        return result

    def assert_replays(self, session: GameSession) -> None:
        """The log alone rebuilds the state, all but the note of which listeners the session had."""
        starting = party_to_document(build_party().members)
        replayed = replay_game(SEED, starting, session.adventure, Ruleset(), list(session.command_log))
        states = [session_state(each) for each in (replayed, session)]
        for state in states:
            state["adventure_state"].pop("listener_state")
        assert states[0] == states[1]

    @pytest.mark.parametrize("landing", ["empty", "encounter"])
    @pytest.mark.parametrize("group", ["keyed", "wandering"])
    @pytest.mark.parametrize("by", ["use", "clock"])
    def test_the_encounter_ends_and_the_party_moves(self, by, group, landing):
        session = self.session(by, group, landing)
        rounds, saved = session.clock.rounds, json.loads(frozen(session))
        result = self.fire(session, by)
        assert notes(result) == []
        assert [event.outcome for event in of(result, EncounterEndedEvent)] == ["departed"]
        order = codes(result)
        assert order.index("encounter.ended") < order.index("exploration.location.entered")
        assert session.dungeon_state.location.position == (1, 0)
        # The turns had passed before the hazard, so they cover the encounter's minimum.
        assert session.clock.rounds == rounds + 3 * TURN
        if landing == "encounter":
            assert session.encounter.area_ref == "hut:1:cellar"
        else:
            assert session.mode is SessionMode.EXPLORING and session.encounter is None
        stances = [group.stance for group in session.dungeon_state.keyed_groups.get("hut:1:hut", ())]
        assert stances == ([ReactionResult.INDIFFERENT] if group == "keyed" else [])

        loaded = load_game(saved)
        loaded.register_listener(Interpreter(loaded))
        self.fire(loaded, by)
        assert frozen(loaded) == frozen(session)
        self.assert_replays(session)

    def test_the_trap_costs_the_encounters_turn_too(self):
        costs = {}
        for name, features, triggers in (
            ("trap", {"trap": trap(CHUTE)}, ()),
            ("hazard", {}, (on_touch(self.FALL),)),
        ):
            use = FeatureUseSpec(label="Touch the idol", turns=3)
            session = start(build(idol(use=use, **features), triggers=triggers))
            meet(session)
            rounds = session.clock.rounds
            touch(session)
            costs[name] = session.clock.rounds - rounds
        assert costs == {"trap": 240, "hazard": 180}

    @pytest.mark.parametrize("stance", [ReactionResult.HOSTILE, ReactionResult.UNCERTAIN])
    def test_creatures_that_arent_calm_keep_the_party(self, stance):
        fall = TriggerSpec(id="t", when=FlagSetPattern(key="x"), consequences=(self.FALL,))
        session = start(build(triggers=(fall,)))
        meet(session, stance)
        met, saved = session.encounter, json.loads(frozen(session))
        result = session.execute(SetFlag(key="x", value=1))
        assert notes(result) == ["trigger t: consequence 0 (apply_hazard) dropped (session.command.wrong_mode)"]
        assert session.encounter is met and session.dungeon_state.location.position == (0, 0)
        refused_untouched(
            session, ApplyHazard(character_ids=(ids(session)[0],), effect=CHUTE), "session.command.wrong_mode"
        )
        loaded = load_game(saved)
        loaded.register_listener(Interpreter(loaded))
        loaded.execute(SetFlag(key="x", value=1))
        assert frozen(loaded) == frozen(session)
        self.assert_replays(session)

    def test_a_referee_can_send_one_and_a_passed_save_leaves_the_encounter_open(self):
        session = start(build())
        meet(session)
        met = session.encounter
        first = ids(session)[0]
        spared = CHUTE.model_copy(update={"save": SaveSpec(category=SaveCategory.SPELLS, modifier=20)})
        assert session.execute(ApplyHazard(character_ids=(first,), effect=spared)).accepted
        assert session.encounter is met
        assert session.execute(ApplyHazard(character_ids=(first,), effect=CHUTE)).accepted
        assert session.encounter is None and session.dungeon_state.location.position == (1, 0)

    def test_one_that_kills_everyone_ends_the_game(self):
        session = start(build())
        meet(session)
        deadly = CHUTE.model_copy(update={"kills": True})
        assert session.execute(ApplyHazard(character_ids=tuple(ids(session)), effect=deadly)).accepted
        assert session.mode is SessionMode.GAME_OVER and session.encounter is None
        load_game(json.loads(frozen(session)))

    def test_an_end_encounter_after_it_has_only_the_landings_encounter_to_end(self):
        ends = EndEncounter(outcome="departed")
        result = self.fire(self.session("use", "keyed", "empty", self.FALL, ends), "use")
        assert len(notes(result)) == 1 and "consequence 1 (end_encounter) dropped" in notes(result)[0]
        session = self.session("use", "keyed", "encounter", self.FALL, ends)
        result = self.fire(session, "use")
        assert notes(result) == [] and len(of(result, EncounterEndedEvent)) == 2 and session.encounter is None

    TOWN = PlaceParty(location=PartyLocation(kind="town"))
    HERE = PlaceParty(
        location=PartyLocation(kind="dungeon", dungeon_id="hut", level_number=1, position=(0, 0), facing="east")
    )
    SPAWN = SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=60, stance=ReactionResult.HOSTILE)
    END = EndEncounter(outcome="departed")

    @pytest.mark.parametrize(
        ("pattern", "before", "runs"),
        [
            (TownEnteredPattern(), (TOWN,), False),
            (TownEnteredPattern(), (HERE, TOWN), False),
            (TownEnteredPattern(), (HERE, SPAWN), False),
            (EncounterStartedPattern(), (END, SPAWN), False),
            (EncounterStartedPattern(), (END, TOWN), False),
            (FlagSetPattern(key="x"), (SPAWN,), False),
            (FlagSetPattern(key="x"), (TOWN,), False),
            (TownEnteredPattern(), (END,), False),
            (EncounterStartedPattern(), (HERE,), False),
            (TownEnteredPattern(), (HERE,), True),
            (EncounterStartedPattern(), (END,), True),
            (EncounterStartedPattern(), (TOWN.model_copy(update={"ends_expedition": True}), END), False),
            (TownEnteredPattern(), (SPAWN, HERE), True),
            (FlagSetPattern(key="x"), (SPAWN, END), True),
            (FlagSetPattern(key="x"), (), True),
        ],
    )
    def test_validation_follows_where_the_consequences_put_the_party(self, pattern, before, runs):
        """Validation refuses each trigger whose hazard the session drops, and accepts each whose hazard it runs."""
        adventure = build(triggers=(TriggerSpec(id="t", when=pattern, consequences=(*before, self.FALL)),))
        session = GameSession.new(build_party(), build(), seed=SEED)
        session.adventure = adventure
        session.register_listener(Interpreter(session))
        session.execute(EnterDungeon(dungeon_id="hut"))
        if isinstance(pattern, TownEnteredPattern):
            result = session.execute(TravelToTown())
        elif isinstance(pattern, EncounterStartedPattern):
            result = session.execute(self.SPAWN)
        else:
            result = session.execute(SetFlag(key="x", value=1))
        assert session.fired_triggers
        assert bool(of(result, HazardAppliedEvent)) is runs
        if runs:
            valid(adventure)
        else:
            assert f"consequence {len(before)} moves the party with a hazard" in errors(adventure)

    @pytest.mark.parametrize("where", ["town act", "sale", "dungeon act"])
    @pytest.mark.parametrize(
        ("before", "runs"),
        [
            ((), False),
            ((SPAWN,), False),
            ((END,), False),
            ((HERE,), True),
            ((HERE, SPAWN), False),
            ((HERE, TOWN), False),
        ],
    )
    def test_a_sale_and_an_act_in_town_start_in_town(self, where, before, runs):
        """Their triggers fire in town, so validation refuses the hazards the session drops there and no others."""
        ring = ValuableSpec(id="ring", kind="gem", value_gp=50)
        pattern = {
            "town act": FeatureUsedPattern(feature_id="idol"),
            "sale": TreasureSoldPattern(item_id="ring"),
            "dungeon act": FeatureUsedPattern(dungeon_id="hut", level_number=1, feature_id="idol"),
        }[where]
        chest = FeatureSpec(id="chest", kind="treasure_cache", valuables=(ring,))
        trigger = TriggerSpec(id="t", when=pattern, consequences=(*before, self.FALL))
        adventure = build(idol(), chest, town=TownSpec(name="Town", features=(idol(),)), triggers=(trigger,))
        if where == "dungeon act":
            if self.SPAWN in before or self.TOWN in before:
                assert f"consequence {len(before)} moves the party" in errors(adventure)
            else:
                valid(adventure)
            return
        session = GameSession.new(build_party(), build(idol(), chest, town=adventure.town), seed=SEED)
        session.adventure = adventure
        session.register_listener(Interpreter(session))
        session.execute(EnterDungeon(dungeon_id="hut"))
        assert session.execute(TakeTreasure(feature_id="chest", character_id=ids(session)[0])).accepted
        assert session.execute(TravelToTown()).accepted
        (sold,) = session.party.members[0].inventory.valuables
        command = UseFeature(feature_id="idol") if where == "town act" else SellTreasure(item_ids=(sold.instance_id,))
        result = session.execute(command)
        assert "t" in session.fired_triggers
        assert bool(of(result, HazardAppliedEvent)) is runs
        if runs:
            valid(adventure)
        else:
            assert f"trigger 't': consequence {len(before)} moves the party with a hazard" in errors(adventure)

    @pytest.mark.parametrize(
        ("before", "accepted"),
        [
            ((), True),
            ((END,), True),
            ((HERE,), True),
            ((SPAWN,), False),
            ((TOWN,), False),
            ((HERE, SPAWN), False),
            ((SPAWN, END), True),
            ((TOWN, HERE), True),
        ],
    )
    def test_a_quests_rewards_are_followed_as_consequences_are(self, before, accepted):
        """A quest can complete anywhere, so nothing is settled until a reward settles it."""
        done = ObjectiveSpec(id="done", when=TriggerClause(pattern=FlagSetPattern(key="x")))
        fall = self.FALL.model_copy(update={"character_ids": ("@party",)})
        adventure = build(quests=(QuestSpec(id="q", name="Q", objectives=(done,), rewards=(*before, fall)),))
        if accepted:
            valid(adventure)
        else:
            assert f"quest 'q': reward {len(before)} moves the party with a hazard" in errors(adventure)


class TestAnActInTown:
    """`UseFeature.character_id` on a feature of the town, which stands in no dungeon and has no trap."""

    def in_town(self, *consequences, use: FeatureUseSpec = TOUCH) -> GameSession:
        trigger = TriggerSpec(id="act", when=FeatureUsedPattern(feature_id="idol"), consequences=consequences)
        adventure = build(town=TownSpec(name="Town", features=(idol(use=use),)), triggers=(trigger,))
        valid(adventure)
        session = GameSession.new(build_party(), adventure, seed=SEED)
        session.register_listener(Interpreter(session))
        assert session.mode is SessionMode.TOWN
        return session

    @pytest.mark.parametrize(("index", "actor"), [(2, 2), (None, 0)])
    def test_the_member_named_acts_and_the_trigger_strikes_them(self, index, actor):
        session = self.in_town(hazard(TrapEffect(modifier=CURSE)))
        result = touch(session, index)
        assert result.accepted
        (event,) = of(result, FeatureUsedEvent)
        assert (event.character_id, event.dungeon_id, event.level_number, event.area_id) == (
            ids(session)[actor],
            None,
            None,
            None,
        )
        assert [modifier_total(member, "attack_bonus") for member in session.party.members] == [
            -2 if place == actor else 0 for place in range(len(ids(session)))
        ]

    @pytest.mark.parametrize(
        ("condition", "code"),
        [
            (None, None),
            (Condition.DEAD, "session.command.member_incapacitated"),
            (Condition.PARALYSED, "session.command.member_incapacitated"),
            (Condition.CONFUSED, "session.command.member_confused"),
        ],
    )
    def test_the_view_and_the_command_agree_on_each_member(self, condition, code):
        session = self.in_town()
        if condition is Condition.DEAD:
            kill(session, 1)
        elif condition is not None:
            set_condition(session, 1, condition)
        (feature,) = build_player_view(session).town_features
        (act,) = feature.uses
        assert list(act.member_rejections) == ids(session)
        for member_id, answer in act.member_rejections.items():
            command = UseFeature(feature_id=feature.id, use_id=act.id, character_id=member_id)
            if member_id == ids(session)[1] and code is not None:
                assert answer == (refused_untouched(session, command, code),)
            else:
                assert answer == ()
        assert session.execute(UseFeature(feature_id=feature.id, use_id=act.id, character_id=ids(session)[2])).accepted

    def test_nobody_outside_the_party_can_be_named(self):
        session = self.in_town()
        refused_untouched(
            session, UseFeature(feature_id="idol", character_id="nobody"), "session.command.unknown_member"
        )

    def test_the_view_gives_no_answers_from_the_dungeon(self):
        session = self.in_town()
        assert session.execute(EnterDungeon(dungeon_id="hut")).accepted
        (feature,) = build_player_view(session).town_features
        assert [act.member_rejections for act in feature.uses] == [{}]


class TestATriggerDuringALongRest:
    """What a triggered hazard does to `Rest.days`, by the clock and at a dawn."""

    PATTERNS = {"clock": TimeElapsedPattern(turns=150), "dawn": DawnDuskPattern(moment="dawn")}
    DAYS = {"clock": 2, "dawn": 1}

    def rest(self, when: str, effect: TrapEffect, *, days: int = 5, cellar=None, who: str = "@first", town=False):
        trigger = TriggerSpec(id="t", when=self.PATTERNS[when], consequences=(hazard(effect, who),))
        adventure = build(triggers=(trigger,), cellar_fields=cellar)
        valid(adventure)
        session = start(adventure)
        first = ids(session)[0]
        assert session.execute(GrantItem(character_id=first, item_id="rations_iron", quantity=60)).accepted
        assert session.execute(GrantItem(character_id=ids(session)[1], item_id="waterskin")).accepted
        if town:
            assert session.execute(TravelToTown()).accepted
        result = session.execute(Rest(kind="day", days=days))
        assert result.accepted and "t" in session.fired_triggers
        party = party_to_document(build_party().members)
        replayed = replay_game(SEED, party, session.adventure, session.ruleset, session.command_log)
        assert [e.model_dump() for e in replayed.event_log] == [e.model_dump() for e in session.event_log]
        ended = of(result, RestEndedEvent)
        return session, result, (ended[0].reason, ended[0].days) if ended else None

    @pytest.mark.parametrize("when", PATTERNS)
    @pytest.mark.parametrize("moves", [False, True])
    def test_one_that_kills_a_member_ends_it_as_a_death(self, when, moves):
        """The death is the reason even when the same hazard moves the party."""
        effect = TrapEffect(kills=True, transition=CHUTE.transition if moves else None)
        session, result, ended = self.rest(when, effect)
        assert ended == ("death", self.DAYS[when])
        assert has_condition(session.party.members[0], Condition.DEAD)
        assert session.dungeon_state.location.position == ((1, 0) if moves else (0, 0))

    @pytest.mark.parametrize("when", PATTERNS)
    @pytest.mark.parametrize("occupied", [False, True])
    def test_one_that_moves_the_party_ends_it_as_a_change(self, when, occupied):
        """The day it struck on counts, and the party stands where it landed, in front of whoever is there."""
        den = {"encounter": KeyedEncounter(monsters=(KeyedMonster(template_id="goblin", count_fixed=2),))}
        session, result, ended = self.rest(when, CHUTE.model_copy(), cellar=den if occupied else None)
        assert ended == ("changed", self.DAYS[when])
        assert session.dungeon_state.location.position == (1, 0)
        assert (session.encounter is not None) is occupied
        assert isinstance(result.events[-1], RestEndedEvent)

    @pytest.mark.parametrize("when", PATTERNS)
    def test_one_that_only_harms_lets_it_go_on(self, when):
        _, result, ended = self.rest(when, TrapEffect(modifier=CURSE), days=4)
        assert ended == ("completed", 4) and of(result, LastingModifierEvent)

    @pytest.mark.parametrize("when", PATTERNS)
    def test_one_that_would_move_the_party_in_town_is_dropped_and_it_goes_on(self, when):
        session, result, ended = self.rest(when, CHUTE, days=4, town=True)
        assert ended == ("completed", 4) and len(notes(result)) == 1
        assert session.mode is SessionMode.TOWN

    @pytest.mark.parametrize("when", PATTERNS)
    def test_one_that_kills_everyone_ends_the_game_with_it(self, when):
        session, result, ended = self.rest(when, TrapEffect(kills=True), who="@party")
        assert ended is None and session.mode is SessionMode.GAME_OVER


BANE = CURSE.model_copy(update={"curse": True})
"""`CURSE`, marked as one that *remove curse* lifts."""


class TestACurseAClericCanLift:
    """*Remove curse* ends a lasting modifier marked as a curse, as it frees a member from a cursed item."""

    HEXED = EffectActiveCondition(kind="idol_curse")
    PATHS = ("cast", "scroll", "battle cast", "battle scroll", "temple")

    def lifted(self, path: str, *modifiers: LastingModifier, reversed: bool = False, sword: bool = False):
        """A cleric or a scroll frees the fighter by one path. Returns the session, the fighter, and the events."""
        roster = (pf.HILD, pf.TAM, pf.WREN)
        levels = {"Tam": 6, "Wren": 7}
        if path.startswith("battle"):
            session = pf.battle(roster, levels=levels, light=True)
            pf.hold_monsters(session)
        else:
            session = pf.session(0, roster, levels=levels, light=True)
        hild = session.member(pf.named(session, "Hild"))
        for modifier in modifiers:
            assert session.execute(ApplyHazard(character_ids=(hild.id,), effect=TrapEffect(modifier=modifier))).accepted
        if sword:
            stuck_sword(session, "Hild")
        if path.endswith("cast"):
            who = memorize(session, "Tam", "remove_curse_c")
            fields = {"spell_id": "remove_curse_c", "reversed": reversed, "targets": (hild.id,)}
            if path == "cast":
                result = session.execute(CastSpell(character_id=who, mode="cast", **fields))
            else:
                return session, hild, pf.play(session, pf.declare(who, "cast", spell_mode="cast", **fields))
        elif path.endswith("scroll"):
            who, scroll = scroll_for(session)
            fields = {"item_id": scroll.instance_id, "spell_id": "remove_curse_mu", "targets": (hild.id,)}
            if path == "scroll":
                result = session.execute(UseItem(character_id=who, mode="cast", **fields))
            else:
                return session, hild, pf.play(session, pf.declare(who, "use_item", spell_mode="cast", **fields))
        else:
            session.mode = SessionMode.TOWN
            session.dungeon_state.location = PartyLocation(kind="town")
            assert session.execute(GrantCoins(character_id=hild.id, coins=Coins(pp=100))).accepted
            result = session.execute(PurchaseHealing(character_id=hild.id, service="remove_curse"))
        assert result.accepted, result.rejections
        return session, hild, list(result.events)

    @pytest.mark.parametrize("path", PATHS)
    def test_every_way_to_cast_it_lifts_it_and_tells_the_players(self, path):
        session, hild, events = self.lifted(path, BANE)
        (told,) = [event for event in events if isinstance(event, LastingModifierEvent)]
        assert (told.code, told.character_id, told.label) == ("party.modifier.lifted", hild.id, "The idol's curse")
        assert player_copy(told).modifier_id == ""
        assert [event.manual for event in events if isinstance(event, SpellCastEvent)] == [False]
        assert effects(session) == [] and modifier_total(hild, "attack_bonus") == 0
        assert not session._condition_holds(self.HEXED)

    @pytest.mark.parametrize("path", ["cast", "scroll", "battle cast", "battle scroll"])
    def test_one_without_the_mark_stays_and_the_cast_is_still_manual(self, path):
        session, hild, events = self.lifted(path, CURSE)
        assert not any(isinstance(event, LastingModifierEvent) for event in events)
        assert [event.manual for event in events if isinstance(event, SpellCastEvent)] == [True]
        assert modifier_total(hild, "attack_bonus") == -2
        assert session._condition_holds(self.HEXED)

    @pytest.mark.parametrize("path", PATHS)
    def test_one_cast_lifts_every_curse_and_leaves_the_rest(self, path):
        """The spell frees a member from all their cursed items at once, so it lifts all their curses."""
        second = LastingModifier(
            id="well", label="Well-water", modifiers=(ModifierSpec(kind="save_bonus", value=-1),), curse=True
        )
        chill = LastingModifier(id="chill", label="Chill", modifiers=(ModifierSpec(kind="ac_bonus", value=-1),))
        session, hild, events = self.lifted(path, BANE, second, chill, sword=True)
        told = [event.label for event in events if isinstance(event, LastingModifierEvent)]
        assert told == ["The idol's curse", "Well-water"]
        assert [effect.label for effect in effects(session)] == ["Chill"]
        sword = next(item for item in hild.inventory.items if getattr(item, "instance_id", "") == "magic-item-9001")
        assert not sword.cursed_revealed

    def test_the_reversed_spell_lifts_nothing(self):
        session, hild, events = self.lifted("cast", BANE, reversed=True)
        assert modifier_total(hild, "attack_bonus") == -2
        assert not any(isinstance(event, LastingModifierEvent) for event in events)

    @pytest.mark.parametrize("modifier", [BANE, CURSE], ids=["curse", "unmarked"])
    def test_the_temple_and_its_view_agree(self, modifier):
        session = start(build(idol(), triggers=(on_touch(hazard(TrapEffect(modifier=modifier))),)))
        session.execute(GrantCoins(character_id=ids(session)[0], coins=Coins(gp=500)))
        touch(session, 1)
        assert session.execute(TravelToTown()).accepted
        cursed, clean = ids(session)[1], ids(session)[2]
        offered = build_player_view(session).town_healing_rejections
        assert [rejection.params["reason"] for rejection in offered[clean]["remove_curse"]] == ["not_cursed"]
        buy = PurchaseHealing(character_id=cursed, service="remove_curse")
        if modifier.curse:
            assert offered[cursed]["remove_curse"] == ()
            assert session.execute(buy).accepted
        rejection = refused_untouched(session, buy, "town.healing.no_effect")
        assert rejection.params["reason"] == "not_cursed"
        assert build_player_view(session).town_healing_rejections[cursed]["remove_curse"] == (rejection,)

    def test_a_town_with_no_temple_refuses_first_and_its_view_agrees(self):
        """The missing temple is the answer before the member, the price, and the curse."""
        inn = TownSpec(name="Town", offered_services=(TownServiceSpec(kind="outfitter", name="Shop"),))
        session = start(build(idol(), triggers=(on_touch(hazard(TrapEffect(modifier=BANE))),), town=inn))
        touch(session, 1)
        assert session.execute(TravelToTown()).accepted
        offered = build_player_view(session).town_healing_rejections
        for member_id in (*ids(session), "nobody"):
            buy = PurchaseHealing(character_id=member_id, service="remove_curse")
            rejection = refused_untouched(session, buy, "town.service.not_offered")
            assert rejection.params == {"kind": "temple"}
            if member_id != "nobody":
                assert offered[member_id]["remove_curse"] == (rejection,)

    @pytest.mark.parametrize("modifier", [BANE, CURSE], ids=["curse", "unmarked"])
    def test_dispel_magic_ends_neither(self, modifier):
        session = pf.session(0, (pf.HILD, pf.WREN), levels={"Wren": 7})
        hild, wren = pf.named(session, "Hild"), memorize(session, "Wren", "dispel_magic")
        session.execute(ApplyHazard(character_ids=(hild,), effect=TrapEffect(modifier=modifier)))
        for seed in range(10):  # the spell's survival rolls never come into it
            memorize(session, "Wren", "dispel_magic")
            cast = CastSpell(character_id=wren, spell_id="dispel_magic", mode="dispel", targets=(hild,))
            assert session.execute(cast).accepted, seed
        assert modifier_total(session.member(hild), "attack_bonus") == -2

    def test_the_mark_survives_a_save_and_the_players_never_see_it(self):
        session = start(build(idol(), triggers=(on_touch(hazard(TrapEffect(modifier=BANE))),)))
        touch(session, 1)
        (shown,) = effects(session)
        plain = start(build(idol(), triggers=(on_touch(hazard(TrapEffect(modifier=CURSE))),)))
        touch(plain, 1)
        assert effects(plain) == [shown]
        loaded = load_game(json.loads(frozen(session)))
        loaded.execute(GrantCoins(character_id=ids(loaded)[0], coins=Coins(gp=500)))
        assert loaded.execute(TravelToTown()).accepted
        assert loaded.execute(PurchaseHealing(character_id=ids(loaded)[1], service="remove_curse")).accepted
        assert effects(loaded) == []


class TestACompanionNamedByTheirId:
    def play(self, *consequences, joined: bool = True, ruleset: Ruleset | None = None) -> GameSession:
        triggers = (on_touch(*consequences),)
        adventure = build(idol(), triggers=triggers, characters=(GUIDE,))
        session = GameSession.new(build_party(), adventure, seed=SEED, ruleset=ruleset or Ruleset())
        session.register_listener(Interpreter(session))
        assert session.execute(EnterDungeon(dungeon_id="hut")).accepted
        if joined:
            assert session.execute(JoinParty(character_ref="guide")).accepted
        return session

    def test_a_hazard_and_a_lift_take_the_id_whoever_controls_them(self):
        lay = hazard(TrapEffect(modifier=CURSE), "guide", "@first")
        lift = LiftModifier(character_ids=("guide",), modifier_id="idol_curse")
        for ruleset in (Ruleset(), Ruleset(companion_control="player")):
            session = self.play(lay, lift, ruleset=ruleset)
            valid(session.adventure)
            touch(session)
            sent = [c.character_ids for c in session.command_log if isinstance(c, ApplyHazard | LiftModifier)]
            assert sent == [(ids(session)[4], ids(session)[0]), (ids(session)[4],)]
            assert [effect.character_id for effect in effects(session)] == [ids(session)[0]]

    def test_a_companion_the_party_selector_names_too_is_struck_once(self):
        session = self.play(hazard(STING, "@party", "guide"))
        assert of(touch(session), HazardAppliedEvent)[0].character_ids == tuple(ids(session))

    def test_one_who_never_joined_is_left_out_and_noted_when_nobody_else_is_named(self):
        result = touch(self.play(hazard(STING, "guide"), joined=False))
        assert notes(result) == ["trigger touch: consequence 0 (apply_hazard) dropped (guide is not in the party)"]
        session = self.play(hazard(STING, "guide", "@first"), joined=False)
        result = touch(session)
        assert of(result, HazardAppliedEvent)[0].character_ids == (ids(session)[0],) and notes(result) == []

    def test_a_dead_one_is_passed_over_by_a_hazard_and_reached_by_a_lift(self):
        lay = hazard(TrapEffect(modifier=CURSE), "guide")
        lift = LiftModifier(character_ids=("guide",), modifier_id="idol_curse")
        session = self.play(lay, SetFlag(key="x", value=1))
        touch(session)
        kill(session, 4)
        assert notes(touch(session)) == ["trigger touch: consequence 0 (apply_hazard) dropped (nobody to strike)"]
        session = self.play(lay, DamageMember(character_id="guide", amount=500), lift)
        result = touch(session)
        assert of(result, DeathEvent)
        assert [event.code for event in of(result, LastingModifierEvent)] == [
            "party.modifier.laid",
            "party.modifier.lifted",
        ]

    def test_an_id_the_adventure_doesnt_define_is_refused(self):
        assert "names character 'nobody'" in errors(build(idol(), triggers=(on_touch(hazard(STING, "nobody")),)))


class TestATableWithNoReferee:
    """With `Ruleset.referee` at `"absent"`, the players run every companion, so nothing about one is hidden."""

    def play(self, ruleset: Ruleset) -> tuple[GameSession, list]:
        gift = GrantItem(character_id=ACTOR_SELECTOR, item_id="crowbar")
        lay = hazard(TrapEffect(modifier=CURSE, save=SaveSpec(category=SaveCategory.DEATH, modifier=-20)))
        adventure = build(idol(trap=trap()), triggers=(on_touch(lay, gift),), characters=(GUIDE,))
        session = GameSession.new(build_party(), adventure, seed=SEED, ruleset=ruleset)
        session.register_listener(Interpreter(session))
        assert session.execute(EnterDungeon(dungeon_id="hut")).accepted
        assert session.execute(JoinParty(character_ref="guide")).accepted
        return session, [copy for event in touch(session, 4).events if (copy := player_copy(event)) is not None]

    def test_the_players_see_a_companions_modifier_and_the_companion_keeps_the_gift(self):
        session, seen = self.play(Ruleset(referee="absent"))
        guide = ids(session)[4]
        assert session.party.controller_of(guide) == ids(session)[0]
        assert [event.character_id for event in seen if event.code == "exploration.item.acquired"] == [guide]
        assert [event.character_id for event in seen if isinstance(event, LastingModifierEvent)] == [guide]
        assert [effect.character_id for effect in effects(session)] == [guide]
        (save,) = [event for event in seen if event.code.startswith("combat.save.")]
        assert save.required is not None and save.modifier is not None
        assert [event.character_id for event in seen if isinstance(event, FeatureUsedEvent | TrapEvent)] == [guide] * 2

    def test_with_a_referee_the_same_play_hides_the_sheet(self):
        session, seen = self.play(Ruleset())
        assert [event.character_id for event in seen if event.code == "exploration.item.acquired"] == [ids(session)[0]]
        assert not any(isinstance(event, LastingModifierEvent) for event in seen) and effects(session) == []
        (save,) = [event for event in seen if event.code.startswith("combat.save.")]
        assert save.required is None and save.modifier is None

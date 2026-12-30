"""Characters who stay behind in a town, how they come back, and going on with them after everybody else falls."""

import json

import pytest

from companion_fixtures import FIRST_JOINED, GUIDE, WARD, people_session
from crawl_fixtures import build_party
from osrlib.core.clock import ROUNDS_PER_DAY, TimeUnit
from osrlib.core.effects import EFFECTS_STREAM, Condition, EffectDefinition, has_condition
from osrlib.core.events import DamageDealtEvent, DeathEvent, EffectExpiredEvent, HealingAppliedEvent, Visibility
from osrlib.core.items import MagicItemInstance, ValuableInstance
from osrlib.core.treasure import TREASURE_STREAM, instantiate_magic_item
from osrlib.crawl.adventure import PartySpec, RetainerCandidate, TownRetainers, TownSpec
from osrlib.crawl.commands import (
    AddMember,
    AdvanceTime,
    AwardXP,
    CarryOn,
    CompleteQuest,
    DamageMember,
    EndExpedition,
    EquipItem,
    GrantCoins,
    GrantItem,
    JoinParty,
    LeaveAdventure,
    LeaveBehind,
    PlaceParty,
    Rejoin,
    RemoveMember,
    SeekRetainers,
    SessionMode,
    SetMemberCondition,
    SetReputation,
    SetRetainer,
    TakeItems,
)
from osrlib.crawl.dungeon import PartyLocation
from osrlib.crawl.events import ItemsDroppedEvent, ItemsGivenEvent, MemberAddedEvent, MemberRemovedEvent
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.party import MemberKind
from osrlib.crawl.session import GameSession
from osrlib.crawl.states import DeathRecord, DeprivationState
from osrlib.crawl.triggers import ACTOR_SELECTOR, MemberJoinedPattern, TriggerSpec
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import (
    load_game,
    load_party_state,
    replay_session,
    save_game,
    save_party_state,
    session_state,
)
from test_hand_off import IN_THE_VAULT, LEAD, MAGE, SECOND, THIRD, adventure, codes, play
from test_member_control import assert_refused

NEWCOMER = "character-0005"
POISON = EffectDefinition(
    kind="poison_onset",
    duration_unit=TimeUnit.ROUND,
    duration_amount=ROUNDS_PER_DAY + 7,
    expiry="death",
    condition=Condition.POISONED,
)
"""A slow poison that kills a day and seven rounds after it's taken."""


def town(**updates) -> GameSession:
    return GameSession.new(build_party(), adventure().model_copy(update=updates), seed=3)


def ids(game: GameSession) -> list[str | None]:
    return [member.id for member in game.party.members]


def away(game: GameSession) -> list[str | None]:
    return [record.character.id for record in game.party_state.away]


def attach(game: GameSession, member_id: str, definition: EffectDefinition) -> None:
    game.ledger.attach(definition, member_id, clock=game.clock, allocator=game.allocator, registry=game.registry())


def oil(*, rounds: int, dice: str) -> EffectDefinition:
    """Burning oil that hurts whoever it's on when it ends."""
    return EffectDefinition(
        kind="oil",
        expiry="splash_damage",
        duration_unit=TimeUnit.ROUND,
        duration_amount=rounds,
        params={"dice": dice},
    )


def magic_ring(game: GameSession) -> MagicItemInstance:
    stream = game.streams.get(TREASURE_STREAM)
    return instantiate_magic_item("ring_of_regeneration", tier="basic", stream=stream, allocator=game.allocator)


def fell(*member_ids: str) -> list[DamageMember]:
    return [DamageMember(character_id=member_id, amount=999) for member_id in member_ids]


def days(count: int) -> AdvanceTime:
    return AdvanceTime(n=count, unit=TimeUnit.DAY)


class TestTheRecord:
    def test_a_member_leaves_whole_and_comes_back_whole(self):
        candidate = RetainerCandidate(id="arlo", name="Arlo", class_id="fighter")
        for_hire = TownRetainers(applicants_dice="1d4-4", candidates=(candidate,))
        game = town(town=TownSpec(name="Home", travel_turns={"vault": 0}, retainers=for_hire))
        play(
            game,
            SeekRetainers(),
            SetReputation(character_id=MAGE, reputation=-1),
            SetMemberCondition(character_id=MAGE, condition="blind"),
            *fell(MAGE),
        )
        state = game.party_state
        state.deprivation[MAGE] = DeprivationState(food_days=2)
        state.last_prepared_sleep[MAGE] = 0
        (asked,) = game._town_state.applicants
        game._town_state.applicants = [asked.model_copy(update={"refused": (LEAD, MAGE)})]
        before = session_state(game)
        assert json.dumps(before["party_state"]).count(MAGE) > 5

        play(game, LeaveBehind(character_id=MAGE))
        assert away(game) == [MAGE]
        assert MAGE not in state.model_dump_json(exclude={"away"}), "nothing about them stays with the party"
        assert MAGE not in game.setting_state.model_dump_json()
        assert (state.away[0].left_round, state.away[0].town) == (game.clock.rounds, "the-mines")
        assert session_state(load_game(json.loads(json.dumps(save_game(game))))) == session_state(game)

        play(game, Rejoin(character_id=MAGE))
        after = session_state(game)
        assert (after["party_state"], after["setting_state"]) == (before["party_state"], before["setting_state"])

    def test_only_a_member_who_stays_in_town_can_come_back(self):
        game = town()
        play(game, RemoveMember(character_id=MAGE))
        assert game.party_state.away == []
        assert_refused(game, Rejoin(character_id=MAGE), "party.rejoin.not_away", character=MAGE)
        assert "away" not in save_game(game)["payload"]["party_state"], (
            "a save has the field only once somebody is away"
        )

    def test_they_travel_with_the_party_and_what_they_carry_keeps_its_names(self):
        game = town()
        play(game, GrantItem(character_id=MAGE, item_id="yew-bow"), LeaveBehind(character_id=MAGE), LeaveAdventure())
        handed = game.hand_off(key="old-mines")
        (record,) = handed.party_state.away
        assert record.town == "old-mines"
        assert record.character.inventory.items[-1].template.id == "@old-mines/yew-bow"
        assert [item.id for item in handed.party_state.items] == ["@old-mines/yew-arrows", "@old-mines/yew-bow"]

        document = json.loads(json.dumps(save_party_state(handed.party_state)))
        later = GameSession.new(load_party_state(document), adventure("The tomb"), seed=4)
        play(later, days(2))
        added, *_ = play(later, Rejoin(character_id=MAGE))
        assert (added.character_id, added.kind) == (MAGE, MemberKind.PLAYER_CHARACTER)
        assert later._all_equipment.get("@old-mines/yew-bow") in handed.party_state.items
        assert ids(replay_session(save_game(later))) == [LEAD, SECOND, THIRD, MAGE]

    def test_no_newcomer_gets_the_id_or_the_things_of_somebody_away(self):
        game = town()
        ring = magic_ring(game)
        game.member(MAGE).inventory.items.append(ring)
        play(game, LeaveBehind(character_id=MAGE), LeaveAdventure())
        state = game.hand_off().party_state
        state.allocator.counters = {}
        later = GameSession.new(state, adventure("The tomb"), seed=4)
        assert later.allocator.counters["character"] >= 4
        assert later.allocator.allocate("item") != ring.instance_id

    @pytest.mark.parametrize(
        ("damage", "problem"),
        [
            (lambda record: record["character"].update(id=LEAD), "more than one character has the id"),
            (lambda record: record["character"].update(id=None), "needs an id"),
            (lambda record: record["effects"][0].update(target_ref=LEAD), "an effect is on someone else"),
            (lambda record: record.update(left_round=99), "after the clock's 0"),
            (lambda record: record["retainer"].update(member_id=LEAD), "a record of someone else"),
            (lambda record: record["retainer"].update(controller_id=SECOND), "somebody else controls them"),
        ],
    )
    def test_a_save_with_a_damaged_record_is_refused(self, damage, problem):
        game = town()
        play(
            game,
            SetRetainer(member_id=MAGE, employer_id=LEAD, loyalty=9),
            SetMemberCondition(character_id=MAGE, condition="blind"),
            *fell(MAGE),
            LeaveBehind(character_id=MAGE),
        )
        saved = json.loads(json.dumps(save_game(game)))
        assert load_game(saved).party_state == game.party_state
        damage(saved["payload"]["party_state"]["away"][0])
        with pytest.raises(ContentValidationError, match=problem):
            load_game(saved)


class TestTheTimeAway:
    def test_they_heal_for_each_full_day_and_no_more(self):
        game = town()
        member = game.member(MAGE)
        member.max_hp = 12
        member.current_hp = 1
        play(game, LeaveBehind(character_id=MAGE), days(2), AdvanceTime(n=143, unit=TimeUnit.TURN))
        assert game.party_state.away[0].character.current_hp == 1, "nothing changes until they come back"
        drawn = game.streams.get(EFFECTS_STREAM).export_state()
        added, *healed = play(game, Rejoin(character_id=MAGE))
        rolls = [event for event in healed if isinstance(event, HealingAppliedEvent)]
        assert isinstance(added, MemberAddedEvent) and len(rolls) == 2
        assert game.member(MAGE).current_hp == 1 + sum(event.amount for event in rolls)
        assert game.streams.get(EFFECTS_STREAM).export_state() != drawn

    def test_mummy_rot_makes_them_heal_ten_times_more_slowly(self):
        game = town()
        game.member(MAGE).max_hp = 12
        game.member(MAGE).current_hp = 1
        attach(game, MAGE, EffectDefinition(kind="mummy_rot", condition=Condition.DISEASED))
        play(game, LeaveBehind(character_id=MAGE), days(20))
        healed = [event for event in play(game, Rejoin(character_id=MAGE)) if isinstance(event, HealingAppliedEvent)]
        assert len(healed) == 2
        assert has_condition(game.member(MAGE), Condition.DISEASED)

    def test_an_effect_ends_on_its_round_and_a_poison_kills_on_it(self):
        game = town()
        attach(game, MAGE, POISON)
        play(game, LeaveBehind(character_id=MAGE), days(5))
        events = play(game, Rejoin(character_id=MAGE))
        (expired,) = [event for event in events if isinstance(event, EffectExpiredEvent)]
        assert expired.round == ROUNDS_PER_DAY + 7
        assert any(isinstance(event, DeathEvent) for event in events)
        assert game.death_records[MAGE] == DeathRecord(round=ROUNDS_PER_DAY + 7, cause="poison")
        assert game.mode is SessionMode.TOWN

    def test_a_save_whose_clock_is_far_ahead_costs_no_more_than_ten_years(self):
        """Each turn and each day of the time away once cost something, so a clock like this one never got there."""
        game = town()
        game.member(MAGE).max_hp = 10**6
        play(game, SetMemberCondition(character_id=MAGE, condition="blind"), LeaveBehind(character_id=MAGE))
        saved = json.loads(json.dumps(save_game(game)))
        ahead = saved["payload"]["party_state"]
        ahead["clock"]["rounds"], ahead["provisions_day"] = 10**15, 10**15 // ROUNDS_PER_DAY
        game = load_game(saved)
        events = play(game, Rejoin(character_id=MAGE))
        assert len([event for event in events if isinstance(event, HealingAppliedEvent)]) == 3_650
        assert game.clock.rounds == 10**15 and has_condition(game.member(MAGE), Condition.BLIND)

    def test_a_regeneration_of_nothing_costs_nothing(self):
        game = town()
        game.member(MAGE).max_hp, game.member(MAGE).current_hp = 9, 1
        nothing = EffectDefinition(kind="regeneration", tick="regeneration", params={"per_round": 0})
        attach(game, MAGE, nothing)
        play(game, SetMemberCondition(character_id=MAGE, condition="weakened"), LeaveBehind(character_id=MAGE))
        saved = json.loads(json.dumps(save_game(game)))
        ahead = saved["payload"]["party_state"]
        ahead["clock"]["rounds"], ahead["provisions_day"] = 10**15, 10**15 // ROUNDS_PER_DAY
        game = load_game(saved)
        play(game, Rejoin(character_id=MAGE))
        assert game.member(MAGE).current_hp == 1

    def test_nobody_rolls_for_rest_once_a_ring_has_healed_them(self):
        game = town()
        game.member(MAGE).max_hp, game.member(MAGE).current_hp = 9, 1
        ring = magic_ring(game)
        game.member(MAGE).inventory.items.append(ring)
        play(game, EquipItem(character_id=MAGE, item_id=ring.instance_id), LeaveBehind(character_id=MAGE), days(3))
        events = play(game, Rejoin(character_id=MAGE))
        healed = [(event.source, event.amount) for event in events if isinstance(event, HealingAppliedEvent)]
        assert healed == [("regeneration", 8)]

    def test_the_days_of_rest_count_from_the_round_an_effect_hurt_them(self):
        game = town()
        game.member(MAGE).max_hp = game.member(MAGE).current_hp = 40
        attach(game, MAGE, oil(rounds=ROUNDS_PER_DAY + 5, dice="6d4"))
        play(game, LeaveBehind(character_id=MAGE), days(3))
        events = play(game, Rejoin(character_id=MAGE))
        (burned,) = [event.amount for event in events if isinstance(event, DamageDealtEvent)]
        healed = [event.amount for event in events if isinstance(event, HealingAppliedEvent)]
        assert len(healed) == 1, "the oil burned five rounds into the second day, so one full day of rest was left"
        assert game.member(MAGE).current_hp == 40 - burned + sum(healed)

    def test_oil_that_burns_for_nothing_costs_no_rest(self):
        game = town()
        game.member(MAGE).max_hp, game.member(MAGE).current_hp = 12, 1
        attach(game, MAGE, oil(rounds=30, dice="1d2-1"))
        play(game, LeaveBehind(character_id=MAGE), days(1))
        events = play(game, Rejoin(character_id=MAGE))
        assert [event.amount for event in events if isinstance(event, DamageDealtEvent)] == [0], "the seed rolls 0"
        assert game.member(MAGE).current_hp > 1

    def test_effects_that_end_together_end_in_the_order_they_began(self):
        fates = []
        for leaves in (False, True):
            game = town()
            for member_id in (MAGE, LEAD):
                game.member(member_id).max_hp = game.member(member_id).current_hp = 40
                attach(game, member_id, oil(rounds=1, dice="1d6"))
            if leaves:
                play(game, LeaveBehind(character_id=MAGE), Rejoin(character_id=MAGE))
            play(game, AdvanceTime(n=1, unit=TimeUnit.ROUND))
            fates.append([game.member(member_id).current_hp for member_id in (MAGE, LEAD)])
        assert fates[0] == fates[1] and fates[0][0] != fates[0][1]

    def test_the_town_feeds_them_and_a_statue_waits(self):
        game = town()
        game.party_state.deprivation[MAGE] = DeprivationState(food_days=2)
        play(game, SetMemberCondition(character_id=THIRD, condition="petrified"))
        game.member(THIRD).current_hp = 1
        rations = game.member(MAGE).inventory.model_copy(deep=True)
        play(game, LeaveBehind(character_id=MAGE), LeaveBehind(character_id=THIRD), days(3))
        play(game, Rejoin(character_id=THIRD), Rejoin(character_id=MAGE))
        assert MAGE not in game.deprivation and game.member(MAGE).inventory == rations
        assert has_condition(game.member(THIRD), Condition.PETRIFIED) and game.member(THIRD).current_hp == 1


class TestWhoTheyComeBackAs:
    def test_a_retainer_comes_back_to_their_employer_and_what_they_are_owed(self):
        game = town()
        play(game, SetRetainer(member_id=MAGE, employer_id=SECOND, loyalty=9, owed_cp=700), *fell(MAGE))
        terms = game.party.retainer_record(MAGE)
        play(game, LeaveBehind(character_id=MAGE), LeaveBehind(character_id=SECOND))
        reasons = game.view(Visibility.PLAYER).town_rejoin_rejections
        assert reasons[SECOND] == ()
        assert reasons[MAGE] == game.preview(Rejoin(character_id=MAGE))
        assert_refused(game, Rejoin(character_id=MAGE), "party.rejoin.employer_away", character=MAGE, employer=SECOND)
        play(game, Rejoin(character_id=SECOND), Rejoin(character_id=MAGE))
        assert game.party.retainer_record(MAGE) == terms

    def test_a_retainer_whose_employer_is_gone_for_good_is_owed_nothing(self):
        game = town()
        play(game, SetRetainer(member_id=MAGE, employer_id=SECOND, loyalty=9, owed_cp=700), *fell(MAGE))
        events = play(
            game, LeaveBehind(character_id=MAGE), RemoveMember(character_id=SECOND), Rejoin(character_id=MAGE)
        )
        assert [event.waits_in_town for event in events if isinstance(event, MemberRemovedEvent)] == [True, False]
        (returned,) = [event for event in events if isinstance(event, MemberAddedEvent)]
        assert (returned.previous_kind, returned.kind) == (MemberKind.RETAINER, MemberKind.PLAYER_CHARACTER)
        assert game.party.kind_of(MAGE) is MemberKind.PLAYER_CHARACTER and game.party.retainers == []

    def test_a_living_player_character_needs_a_place_in_the_party(self):
        game = town(party=PartySpec(min_level=1, max_level=3, max_size=4))
        play(game, LeaveBehind(character_id=MAGE), *fell(THIRD), LeaveBehind(character_id=THIRD))
        recruit = build_party().members[0].model_copy(update={"id": None})
        play(game, AddMember(character=recruit), AddMember(character=recruit.model_copy(update={"name": "Ysolde"})))
        assert_refused(game, Rejoin(character_id=MAGE), "town.recruit.party_full", player_characters=4, limit=4)
        play(game, Rejoin(character_id=THIRD))

    def test_what_they_carry_is_not_treasure_the_party_found(self):
        game = town()
        play(
            game,
            GrantCoins(character_id=MAGE, coins={"gp": 40}),
            LeaveBehind(character_id=MAGE),
            IN_THE_VAULT,
            PlaceParty(location=PartyLocation(kind="town")),
        )
        found = game.treasure_snapshot_cp
        play(game, Rejoin(character_id=MAGE))
        assert game.treasure_snapshot_cp == found + game.treasure_baselines_cp[MAGE]
        assert game.treasure_baselines_cp[MAGE] >= 4_000

    def test_treasure_from_the_trip_they_left_on_still_counts_as_found(self):
        awards = []
        for leaves in (False, True):
            game = town()
            play(game, GrantCoins(character_id=MAGE, coins={"gp": 40}))
            play(game, SetRetainer(member_id=SECOND, employer_id=LEAD, loyalty=12, treasure_share_pct=100))
            play(game, IN_THE_VAULT, GrantCoins(character_id=MAGE, coins={"gp": 400}))
            play(game, PlaceParty(location=PartyLocation(kind="town")))
            trip = game.party_state.expedition.model_copy(deep=True)
            if leaves:
                play(game, LeaveBehind(character_id=MAGE))
                view = game.view(Visibility.PLAYER)
                assert MAGE in view.expedition_members and MAGE not in view.award_survivors
                play(game, Rejoin(character_id=MAGE))
                assert MAGE in game.view(Visibility.PLAYER).award_survivors
                assert game.party_state.expedition == trip
            play(game, EndExpedition())
            awards.append(([member.xp for member in game.party.members], game.party.retainer_record(SECOND).owed_cp))
        assert awards[0] == awards[1] and awards[0][1] > 0

    def test_treasure_from_an_earlier_trip_counts_as_brought(self):
        game = town()
        play(game, IN_THE_VAULT, GrantCoins(character_id=MAGE, coins={"gp": 400}))
        play(game, PlaceParty(location=PartyLocation(kind="town")), LeaveBehind(character_id=MAGE), EndExpedition())
        play(game, IN_THE_VAULT, PlaceParty(location=PartyLocation(kind="town")))
        found_cp = game.party_valuation_cp() - game.treasure_snapshot_cp
        play(game, Rejoin(character_id=MAGE))
        assert game.party_valuation_cp() - game.treasure_snapshot_cp == found_cp == 0

    def test_nobody_is_rewarded_twice_for_joining(self):
        reward = AwardXP(character_id=ACTOR_SELECTOR, amount=100)
        joined = TriggerSpec(id="welcome", when=MemberJoinedPattern(), consequences=(reward,), repeatable=True)
        game = town(triggers=(joined,))
        game.register_listener(Interpreter(game))
        play(game, AddMember(character=build_party().members[0].model_copy(update={"id": None})))
        assert game.member(NEWCOMER).xp == 100
        play(game, LeaveBehind(character_id=NEWCOMER))
        added, *_ = play(game, Rejoin(character_id=NEWCOMER))
        play(game, LeaveBehind(character_id=NEWCOMER), *fell(LEAD, SECOND, THIRD, MAGE))
        play(game, CarryOn(character_ids=(NEWCOMER,)))
        assert game.member(NEWCOMER).xp == 100
        assert added.returned and format_message(added).endswith("rejoins the party as character-0005.")


class TestTheView:
    def test_the_players_see_who_is_away_and_not_who_they_really_are(self):
        game = people_session(GUIDE, WARD)
        play(game, JoinParty(character_ref="guide"), *fell(FIRST_JOINED))
        play(game, LeaveBehind(character_id=FIRST_JOINED), LeaveBehind(character_id=MAGE))
        guide, mage = game.view(Visibility.PLAYER).away
        assert (guide.id, guide.class_id, guide.kind, guide.dead) == (
            FIRST_JOINED,
            "fighter",
            MemberKind.COMPANION,
            True,
        ), "the disguise holds: she is a thief"
        assert (mage.id, mage.class_id, mage.dead) == (MAGE, "magic_user", False)
        assert guide.level is None and mage.level == game.party_state.away[1].character.level
        assert mage.town_id is None and mage.town_name == game.adventure.town.name
        assert game.party_state.view().away[1].town_name == ""
        referee = game.view(Visibility.REFEREE)
        assert list(referee.away) == game.party_state.away
        assert referee.away[0].character is not game.party_state.away[0].character


class TestCarryOn:
    def test_a_party_that_fell_in_a_dungeon_leaves_what_the_adventure_needs(self):
        game = town()
        play(
            game,
            GrantItem(character_id=SECOND, item_id="silver-key"),
            GrantItem(character_id=SECOND, item_id="rope"),
            LeaveBehind(character_id=MAGE),
            LeaveBehind(character_id=THIRD),
            IN_THE_VAULT,
            GrantCoins(character_id=LEAD, coins={"gp": 900}),
            *fell(LEAD, SECOND),
        )
        game.member(LEAD).inventory.valuables.append(
            ValuableInstance(
                instance_id="valuable-0099", kind="jewellery", name="Jade idol", value_gp=500, authored_id="idol"
            )
        )
        play(game, days(1))
        rounds = game.clock.rounds
        events = play(game, CarryOn(character_ids=(MAGE,)))

        dropped = [(event.character_id, event.item_ids) for event in events if isinstance(event, ItemsDroppedEvent)]
        assert dropped == [(LEAD, ("valuable-0099",)), (SECOND, ("silver-key",))]
        left = [(event.character_id, event.reason) for event in events if isinstance(event, MemberRemovedEvent)]
        assert left == [(LEAD, "left_behind"), (SECOND, "left_behind")]
        assert ids(game) == [MAGE] and away(game) == [THIRD], "the dead aren't away: they're gone"
        assert game.mode is SessionMode.GAME_OVER and game.clock.rounds == rounds
        assert game.party_state.fallen == [] and game.party_state.expedition is None
        assert game.dungeon_state.location.kind == "town"
        (pile,) = game.dungeon_state.piles.values()
        assert ([item.item_id for item in pile.items], pile.coins.gp) == (["silver-key"], 0)
        assert [valuable.authored_id for valuable in pile.valuables] == ["idol"]
        assert_refused(game, CarryOn(character_ids=(THIRD,)), "party.carry_on.not_fallen")

        handed = game.hand_off()
        later = GameSession.new(handed.party_state, adventure("The tomb"), seed=4)
        play(later, Rejoin(character_id=THIRD), IN_THE_VAULT)

    def test_a_rescue_that_failed_in_town_passes_it_on_and_its_newcomer_goes(self):
        """The newcomer can't take the dead party's gold away and carry on with it."""
        game = town()
        play(game, LeaveBehind(character_id=MAGE), IN_THE_VAULT)
        play(game, GrantItem(character_id=LEAD, item_id="silver-key"), GrantCoins(character_id=LEAD, coins={"gp": 900}))
        play(game, *fell(LEAD, SECOND, THIRD))
        play(game, PlaceParty(location=PartyLocation(kind="town")))
        recruit = build_party().members[0].model_copy(update={"id": None, "name": "Ysolde"})
        play(game, AddMember(character=recruit), AddMember(character=recruit.model_copy(update={"name": "Maud"})))
        play(game, TakeItems(character_id=NEWCOMER, from_id=LEAD, coins={"gp": 900}))
        assert_refused(game, Rejoin(character_id=MAGE), "party.fallen")
        assert codes(game.view(Visibility.PLAYER).town_rejoin_rejections[MAGE]) == ["party.fallen"]
        retired = play(game, LeaveBehind(character_id=NEWCOMER))
        assert [event.waits_in_town for event in retired if isinstance(event, MemberRemovedEvent)] == [False]
        assert away(game) == [MAGE], "nobody who leaves a fallen party can come back"
        play(game, LeaveAdventure())
        assert game.mode is SessionMode.GAME_OVER
        assert_refused(game, CarryOn(character_ids=(NEWCOMER,)), "party.rejoin.not_away", character=NEWCOMER)

        purse = game.party_state.away[0].character.inventory.purse.model_copy()
        events = play(game, CarryOn(character_ids=(MAGE,)))
        assert all(event.waits_in_town is False for event in events if isinstance(event, MemberRemovedEvent))
        assert [event.previous_kind for event in events if isinstance(event, MemberAddedEvent)] == [
            MemberKind.PLAYER_CHARACTER
        ]
        assert ids(game) == [MAGE] and game.member(MAGE).inventory.purse == purse
        given = events[-1]
        assert isinstance(given, ItemsGivenEvent)
        assert (given.character_id, given.recipient_id, given.item_ids) == (LEAD, MAGE, ("silver-key",))
        assert game.dungeon_state.piles == {}
        assert session_state(replay_session(save_game(game))) == session_state(game)

    def test_somebody_named_has_to_stand(self):
        game = town()
        attach(game, MAGE, POISON)
        play(game, *fell(THIRD), LeaveBehind(character_id=THIRD), LeaveBehind(character_id=MAGE))
        play(game, *fell(LEAD, SECOND), days(5))
        named = (THIRD, MAGE)
        assert_refused(game, CarryOn(character_ids=named), "party.carry_on.nobody_stands", characters=named)

    def test_a_retainer_and_their_employer_come_back_together(self):
        game = town()
        play(game, SetRetainer(member_id=MAGE, employer_id=THIRD, loyalty=9, owed_cp=700), *fell(MAGE))
        play(game, LeaveBehind(character_id=MAGE), LeaveBehind(character_id=THIRD), *fell(LEAD, SECOND))
        assert_refused(
            game,
            CarryOn(character_ids=(MAGE,)),
            "party.rejoin.employer_away",
            character=MAGE,
            employer=THIRD,
        )
        play(game, CarryOn(character_ids=(MAGE, THIRD)))
        assert ids(game) == [MAGE, THIRD]
        record = game.party.retainer_record(MAGE)
        assert (record.employer_id, record.owed_cp) == (THIRD, 700)

    def test_a_worn_ring_that_the_adventure_needs_stops_working_for_the_dead(self):
        game = town()
        ring = magic_ring(game)
        game.member(LEAD).inventory.items.append(ring)
        play(game, EquipItem(character_id=LEAD, item_id=ring.instance_id))
        assert [effect.definition.kind for effect in game.ledger.effects] == ["regeneration"]
        game.party_state.needed = {"tomb": [ring.template_id]}
        play(game, LeaveBehind(character_id=MAGE), IN_THE_VAULT, *fell(LEAD, SECOND, THIRD))
        play(game, CarryOn(character_ids=(MAGE,)))
        (pile,) = game.dungeon_state.piles.values()
        assert [magic.instance_id for magic in pile.magic_items] == [ring.instance_id]
        assert game.ledger.effects == []
        load_game(json.loads(json.dumps(save_game(game))))

    def test_only_a_player_character_can_lead_the_party(self):
        """A statue whose spell wears off stands again, so a companion who's away can stand."""
        game = people_session(GUIDE)
        play(game, JoinParty(character_ref="guide"))
        play(game, SetMemberCondition(character_id=FIRST_JOINED, condition="petrified", rounds=1))
        play(game, LeaveBehind(character_id=FIRST_JOINED), LeaveBehind(character_id=MAGE))
        play(game, *fell(LEAD, SECOND, THIRD), AdvanceTime(n=1, unit=TimeUnit.ROUND))
        alone = (FIRST_JOINED,)
        assert_refused(game, CarryOn(character_ids=alone), "party.carry_on.nobody_stands", characters=alone)
        play(game, CarryOn(character_ids=(FIRST_JOINED, MAGE)))
        assert not has_condition(game.member(FIRST_JOINED), Condition.PETRIFIED)
        assert game.party.kind_of(FIRST_JOINED) is MemberKind.COMPANION

    def test_a_party_that_dies_after_it_won_keeps_the_win(self):
        """A death in `victory` records the fall and stays there, so the command has to work there too."""
        game = town()
        play(game, LeaveBehind(character_id=MAGE), IN_THE_VAULT, GrantItem(character_id=LEAD, item_id="silver-key"))
        play(game, CompleteQuest(quest_id="last"))
        assert game.mode is SessionMode.VICTORY
        play(game, *fell(LEAD, SECOND, THIRD))
        assert game.party_state.fallen == [LEAD, SECOND, THIRD]
        play(game, CarryOn(character_ids=(MAGE,)))
        assert game.mode is SessionMode.VICTORY and ids(game) == [MAGE]
        assert game.dungeon_state.piles == {}, "nothing needs the key of an adventure that's won"
        assert codes(game.check_hand_off()) == []

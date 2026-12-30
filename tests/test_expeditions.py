"""The party's trips: what settles one, who shares in it, when an adventure is won, and what a fallen party can't do."""

import json

import pytest

from crawl_fixtures import build_adventure, build_party
from osrlib.core.character import Character
from osrlib.core.effects import ActiveCondition, Condition
from osrlib.core.events import Visibility
from osrlib.core.items import Coins
from osrlib.core.ruleset import Ruleset, XpAwardTiming
from osrlib.crawl.adventure import CharacterSpec
from osrlib.crawl.commands import (
    AddMember,
    AdvanceTime,
    AwardXP,
    ClearMemberCondition,
    CompleteQuest,
    DamageMember,
    EndEncounter,
    EndExpedition,
    EnterDungeon,
    GrantCoins,
    HoldUntilEncounterEnds,
    JoinParty,
    LeaveAdventure,
    LeaveBehind,
    PlaceParty,
    PurchaseHealing,
    SessionMode,
    SetFlag,
    SetMemberCondition,
    SetRetainer,
    SpawnMonsters,
    TravelToTown,
)
from osrlib.crawl.dungeon import Direction, PartyLocation
from osrlib.crawl.events import (
    AdventureCompletedEvent,
    AdventureLeftEvent,
    AdventureXpAwardEvent,
    CommandHeldEvent,
    EncounterEndedEvent,
    GameOverEvent,
    NoteRecordedEvent,
    TreasureShareDueEvent,
    XpAwardedEvent,
)
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import GameSession
from osrlib.crawl.states import DeprivationState
from osrlib.crawl.triggers import PARTY_SELECTOR, FlagSetPattern, TriggerSpec
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game, session_state

LEAD, SECOND, THIRD, FOURTH = (f"character-000{number}" for number in range(1, 5))
NEWCOMER = "character-0005"
ENTER = EnterDungeon(dungeon_id="delve")
TOWN = PlaceParty(location=PartyLocation(kind="town"))
HOME = PlaceParty(location=PartyLocation(kind="town"), ends_expedition=True)
DELVE = PlaceParty(
    location=PartyLocation(kind="dungeon", dungeon_id="delve", level_number=1, position=(0, 0), facing=Direction.EAST)
)
GOBLINS = SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30)
DEPART = EndEncounter(outcome="departed")
GUIDE = CharacterSpec(id="guide", name="Wenna", class_id="fighter")


def play(*quests: QuestSpec, triggers: tuple[TriggerSpec, ...] = (), **fields) -> GameSession:
    """A game in town with these quests active, whose party can take a blow."""
    adventure = build_adventure(wandering_chance=0).model_copy(
        update={"quests": quests, "triggers": triggers, "characters": (GUIDE,)}
    )
    session = GameSession.new(build_party(), adventure, seed=7, **fields)
    session.register_listener(Interpreter(session))
    for member in session.party.members:
        member.max_hp = member.current_hp = 60
    return session


def ending(quest_id: str = "last", **fields) -> QuestSpec:
    """A quest that concludes the adventure when the flag named after it is set."""
    done = ObjectiveSpec(id="done", when=TriggerClause(pattern=FlagSetPattern(key=quest_id)))
    return QuestSpec(
        id=quest_id, name=f"The {quest_id} quest", objectives=(done,), **{"concludes_adventure": True, **fields}
    )


def run(session: GameSession, *commands) -> list:
    """Execute the commands and return the events of all of them."""
    events = []
    for command in commands:
        result = session.execute(command)
        assert result.accepted, (command, result.rejections)
        events.extend(result.events)
    return events


def refusal(session: GameSession, command) -> str:
    rejections = session.execute(command).rejections
    assert len(rejections) == 1
    return rejections[0].code


def of(events: list, kind: type) -> list:
    return [event for event in events if isinstance(event, kind)]


def slay(session: GameSession, *monster_ids: str) -> None:
    """Kill these monsters of the open encounter, or all of them."""
    for monster_id in monster_ids or tuple(session.monsters):
        monster = session.monsters[monster_id]
        monster.current_hp = 0
        monster.conditions = (ActiveCondition(condition=Condition.DEAD),)


def fall(session: GameSession, *member_ids: str) -> None:
    """Kill these members, or everyone, through the referee."""
    for member in tuple(session.party.members):
        if not member_ids or member.id in member_ids:
            run(session, DamageMember(character_id=member.id, amount=member.max_hp))


def reloaded(session: GameSession) -> GameSession:
    """The session from its save, with the interpreter back."""
    loaded = load_game(json.loads(json.dumps(save_game(session))))
    loaded.register_listener(Interpreter(loaded))
    return loaded


def starve_when_the_fight_closes(session: GameSession) -> None:
    """Bring a hungry party to the end of a day, so that the turn that closing a fight takes fells it."""
    run(session, AdvanceTime(n=8640 - session.clock.rounds - 30, unit="round"))
    for member in session.party.members:
        member.current_hp = 1
        member.inventory.items = []
        session.deprivation[member.id] = DeprivationState(food_days=3, water_days=3)


def newcomer(name: str = "Ysolde") -> Character:
    return build_party().members[1].model_copy(update={"id": None, "name": name}, deep=True)


def raise_dead(session: GameSession, member_id: str) -> None:
    run(
        session,
        GrantCoins(character_id=member_id, coins=Coins(gp=1500)),
        PurchaseHealing(character_id=member_id, service="raise_dead"),
    )


class TestSettlingATrip:
    @pytest.mark.parametrize("home", [(TravelToTown(),), (TOWN, EndExpedition()), (HOME,)])
    def test_each_way_home_pays_the_same(self, home):
        session = play()
        run(session, SetRetainer(member_id=FOURTH, employer_id=LEAD), ENTER, GOBLINS)
        slay(session)
        run(session, DEPART, GrantCoins(character_id=LEAD, coins=Coins(gp=70)))
        events = run(session, *home)
        (award,) = of(events, AdventureXpAwardEvent)
        assert (award.monster_xp, award.treasure_xp) == (10, 70)
        (share,) = of(events, TreasureShareDueEvent)
        assert (share.gain_cp, share.total_shares, share.share_cp) == (7000, 350, 1000)
        assert session.party_state.expedition is None
        assert refusal(session, ENTER) == "town.retainers.unsettled"

    def test_a_placement_in_town_leaves_the_trip_open(self):
        session = play()
        run(session, ENTER, GrantCoins(character_id=LEAD, coins=Coins(gp=40)))
        trip = session.party_state.expedition
        assert not of(run(session, TOWN), AdventureXpAwardEvent)
        view = session.view(Visibility.PLAYER)
        assert view.expedition_open
        assert [rejection.code for rejection in view.town_enter_dungeon_rejections] == ["town.expedition.open"]
        assert refusal(session, ENTER) == "town.expedition.open"
        # The referee can put the party back, and it's the same trip.
        run(session, DELVE)
        assert session.party_state.expedition is trip
        (award,) = of(run(session, TravelToTown()), AdventureXpAwardEvent)
        assert award.treasure_xp == 40
        assert not session.view(Visibility.PLAYER).expedition_open
        assert refusal(session, EndExpedition()) == "town.expedition.none_open"
        run(session, HOME, ENTER)

    def test_a_placement_in_a_dungeon_opens_a_trip(self):
        session = play()
        run(session, DELVE, GrantCoins(character_id=LEAD, coins=Coins(gp=40)))
        (award,) = of(run(session, TravelToTown()), AdventureXpAwardEvent)
        assert award.treasure_xp == 40

    def test_only_a_placement_in_town_can_end_the_expedition(self):
        with pytest.raises(ValueError, match="only a placement in town"):
            PlaceParty(location=DELVE.location, ends_expedition=True)

    def test_an_immediate_award_leaves_only_the_shares_to_settle(self):
        session = play(ruleset=Ruleset(xp_award_timing=XpAwardTiming.IMMEDIATE))
        run(session, SetRetainer(member_id=FOURTH, employer_id=LEAD), ENTER)
        run(session, GrantCoins(character_id=LEAD, coins=Coins(gp=70)))
        assert session.view(Visibility.PLAYER).award_survivors == ()
        events = run(session, HOME)
        assert not of(events, AdventureXpAwardEvent)
        assert [event.share_cp for event in of(events, TreasureShareDueEvent)] == [1000]
        assert session.party_state.expedition is None


class TestWhoSharesInATrip:
    def test_someone_who_joins_in_town_isnt_on_the_open_trip(self):
        session = play()
        run(session, ENTER, GrantCoins(character_id=LEAD, coins=Coins(gp=400)), TOWN, AddMember(character=newcomer()))
        run(session, SetRetainer(member_id=NEWCOMER, employer_id=LEAD))
        view = session.view(Visibility.PLAYER)
        assert NEWCOMER not in view.expedition_members
        events = run(session, EndExpedition())
        (award,) = of(events, AdventureXpAwardEvent)
        assert (award.treasure_xp, award.share, award.survivors) == (400, 100, (LEAD, SECOND, THIRD, FOURTH))
        assert view.award_survivors == award.survivors
        assert session.view(Visibility.PLAYER).expedition_members == ()
        assert [event.character_id for event in of(events, XpAwardedEvent)] == [LEAD, SECOND, THIRD, FOURTH]
        assert not of(events, TreasureShareDueEvent)
        # They have nothing to settle, so the party can set out again.
        run(session, ENTER)
        assert session.party_state.expedition.members == [LEAD, SECOND, THIRD, FOURTH, NEWCOMER]

    @pytest.mark.parametrize(
        "join", [(AddMember(character=newcomer()),), (TOWN, AddMember(character=newcomer()), DELVE)]
    )
    def test_someone_who_joins_in_the_dungeon_or_goes_back_in_is(self, join):
        session = play()
        run(session, ENTER, GrantCoins(character_id=LEAD, coins=Coins(gp=500)), *join)
        (award,) = of(run(session, HOME), AdventureXpAwardEvent)
        assert (award.share, award.survivors) == (100, (LEAD, SECOND, THIRD, FOURTH, NEWCOMER))

    def test_a_member_brought_back_before_it_settles_shares(self):
        session = play()
        run(session, ENTER, GrantCoins(character_id=LEAD, coins=Coins(gp=400)))
        fall(session, SECOND)
        run(session, TOWN)
        raise_dead(session, SECOND)
        (award,) = of(run(session, EndExpedition()), AdventureXpAwardEvent)
        assert SECOND in award.survivors


class TestWinningOnTheReturn:
    def test_the_referee_sees_which_completions_can_win_and_players_see_the_pending_return(self):
        session = play(ending("last"), ending("now", wins_on="completion"), ending("side", concludes_adventure=False))
        assert session.view(Visibility.REFEREE).winning_quests == ("last", "now")
        assert session.view(Visibility.REFEREE).model_dump(mode="json")["winning_quests"] == ["last", "now"]
        assert "winning_quests" not in session.view(Visibility.PLAYER).model_dump()
        run(session, ENTER, TOWN)
        assert session.view(Visibility.REFEREE).winning_quests == ("now",)
        assert not session.view(Visibility.PLAYER).victory_pending
        run(session, SetFlag(key="last", value=1))
        assert reloaded(session).view(Visibility.PLAYER).victory_pending
        run(session, EndExpedition())
        assert not session.view(Visibility.PLAYER).victory_pending
        assert session.view(Visibility.REFEREE).winning_quests == ()

    def test_play_goes_on_until_the_party_is_home_and_paid(self):
        session = play(ending())
        events = run(
            session, ENTER, GrantCoins(character_id=LEAD, coins=Coins(gp=40)), GOBLINS, SetFlag(key="last", value=1)
        )
        assert session.quests["last"].status == "completed"
        assert session.mode is SessionMode.ENCOUNTER
        assert not of(events, AdventureCompletedEvent)
        state = session.adventure_state
        assert (state.concluded_by, state.concluded_round, state.won_round) == ("last", session.clock.rounds, None)
        run(session, DEPART)
        codes = [event.code for event in run(session, TravelToTown())]
        assert codes[-1] == "session.adventure.completed"
        assert "session.xp.adventure_award" in codes
        assert session.mode is SessionMode.VICTORY
        assert (state.won_round, state.won_round > state.concluded_round) == (session.clock.rounds, True)

    def test_ending_the_trip_wins_and_a_placement_alone_doesnt(self):
        session = play(ending())
        run(session, ENTER, SetFlag(key="last", value=1), TOWN)
        assert session.mode is SessionMode.TOWN
        assert of(run(session, EndExpedition()), AdventureCompletedEvent)
        assert session.mode is SessionMode.VICTORY

    def test_a_quest_that_completes_in_town_wins_there(self):
        session = play(ending())
        run(session, ENTER, TravelToTown())
        run(session, SetFlag(key="last", value=1))
        assert session.mode is SessionMode.VICTORY

    def test_a_party_that_falls_on_the_way_home_has_lost(self):
        session = play(ending())
        run(session, ENTER, SetFlag(key="last", value=1))
        fall(session)
        assert session.mode is SessionMode.GAME_OVER
        assert session.quests["last"].status == "completed"
        assert session.adventure_state.won_round is None

    def test_a_reward_brings_the_party_home_once_the_fight_is_over(self):
        session = play(ending(rewards=(HOME, AwardXP(character_id=PARTY_SELECTOR, amount=100))))
        events = run(
            session, ENTER, GrantCoins(character_id=LEAD, coins=Coins(gp=40)), GOBLINS, SetFlag(key="last", value=1)
        )
        (held,) = of(events, CommandHeldEvent)
        assert (held.command_type, held.character_ref) == ("place_party", None)
        assert format_message(held) == "The place_party command waits until no encounter is open."
        assert session.view(Visibility.REFEREE).held_commands == (HOME.model_copy(update={"source": "quest:last"}),)
        slay(session)
        events = run(session, DEPART)
        (award,) = of(events, AdventureXpAwardEvent)
        assert (award.monster_xp, award.treasure_xp) == (10, 40)
        assert [event.quest_id for event in of(events, AdventureCompletedEvent)] == ["last"]
        assert session.mode is SessionMode.VICTORY

    def test_a_held_placement_falls_with_the_party(self):
        session = play(triggers=(TriggerSpec(id="out", when=FlagSetPattern(key="out"), consequences=(HOME,)),))
        run(session, ENTER, GOBLINS, SetFlag(key="out", value=1))
        fall(session, LEAD, SECOND, THIRD)
        events = run(session, DamageMember(character_id=FOURTH, amount=60))
        assert session.mode is SessionMode.GAME_OVER
        assert "place_party" in of(events, NoteRecordedEvent)[0].text
        assert not session.held_commands

    def test_a_placement_that_leaves_the_trip_open_is_still_dropped_in_a_fight(self):
        session = play(triggers=(TriggerSpec(id="out", when=FlagSetPattern(key="out"), consequences=(TOWN,)),))
        events = run(session, ENTER, GOBLINS, SetFlag(key="out", value=1))
        assert [event.text for event in of(events, NoteRecordedEvent)] == [
            "trigger out: consequence 0 (place_party) dropped (session.command.wrong_mode)"
        ]
        with pytest.raises(ValueError, match="has to set ends_expedition"):
            HoldUntilEncounterEnds(command=TOWN)


class TestWinningOnCompletion:
    def test_the_fight_ends_and_the_trip_is_paid_where_the_party_stands(self):
        session = play(ending(wins_on="completion", rewards=(GrantCoins(character_id="@first", coins=Coins(gp=500)),)))
        run(session, ENTER, GrantCoins(character_id=LEAD, coins=Coins(gp=40)), GOBLINS)
        slay(session, next(iter(session.monsters)))
        before = session.clock.rounds
        events = run(session, SetFlag(key="last", value=1))
        (ended,) = of(events, EncounterEndedEvent)
        assert ended.outcome == "departed"
        assert session.clock.rounds > before
        (award,) = of(events, AdventureXpAwardEvent)
        # The slain goblin counts, and the reward that follows the win doesn't.
        assert (award.monster_xp, award.treasure_xp) == (5, 40)
        order = [type(event) for event in events]
        assert (
            order.index(EncounterEndedEvent) < order.index(AdventureXpAwardEvent) < order.index(AdventureCompletedEvent)
        )
        assert session.dungeon_state.location.kind == "dungeon"
        assert (session.mode, session.party_state.expedition) == (SessionMode.VICTORY, None)
        assert session.adventure_state.concluded_round == before
        assert session.adventure_state.won_round == session.clock.rounds

    def test_a_party_that_falls_in_the_turn_the_fight_costs_wins_nothing(self):
        session = play(ending(wins_on="completion"), ruleset=Ruleset(deprivation_penalties=True))
        run(session, ENTER, GOBLINS)
        starve_when_the_fight_closes(session)
        events = run(session, SetFlag(key="last", value=1))
        assert session.mode is SessionMode.GAME_OVER
        assert not of(events, AdventureCompletedEvent)
        assert session.quests["last"].status == "completed"
        assert session.adventure_state.won_round is None
        assert session.party_state.fallen == [LEAD, SECOND, THIRD, FOURTH]
        assert session.party_state.expedition is not None

    def test_a_deserter_leaves_the_fight_before_the_trip_is_paid(self):
        session = play(ending(wins_on="completion"))
        run(session, SetRetainer(member_id=FOURTH, employer_id=LEAD), ENTER)
        run(session, GrantCoins(character_id=FOURTH, coins=Coins(gp=100)))
        run(session, GrantCoins(character_id=LEAD, coins=Coins(gp=60)), GOBLINS)
        record = session.party.retainer_record(FOURTH)
        session.party.retainers = [record.model_copy(update={"deserting": True})]
        (award,) = of(run(session, SetFlag(key="last", value=1)), AdventureXpAwardEvent)
        assert (award.treasure_xp, award.survivors) == (60, (LEAD, SECOND, THIRD))
        assert session.mode is SessionMode.VICTORY

    def test_a_second_ending_that_wins_first_is_the_one_recorded(self):
        session = play(ending("first"), ending("second"), ending("third", wins_on="completion"))
        run(session, ENTER, SetFlag(key="first", value=1), SetFlag(key="second", value=1))
        assert session.adventure_state.concluded_by == "first"
        events = run(session, SetFlag(key="third", value=1))
        assert [event.quest_id for event in of(events, AdventureCompletedEvent)] == ["third"]
        assert session.adventure_state.concluded_by == "third"

    def test_what_waits_for_the_fight_to_end_has_no_part_in_the_win(self):
        first = ending("first", rewards=(HOME, JoinParty(character_ref="guide")))
        session = play(first, ending("second", wins_on="completion"))
        run(session, ENTER, GrantCoins(character_id=LEAD, coins=Coins(gp=80)), GOBLINS, SetFlag(key="first", value=1))
        assert len(session.held_commands) == 2
        events = run(session, SetFlag(key="second", value=1))
        assert [event.quest_id for event in of(events, AdventureCompletedEvent)] == ["second"]
        (award,) = of(events, AdventureXpAwardEvent)
        assert (award.share, award.survivors) == (20, (LEAD, SECOND, THIRD, FOURTH))
        assert session.dungeon_state.location.kind == "dungeon"
        assert len(session.party.members) == 4 and not session.held_commands

    def test_an_adventure_is_won_once(self):
        session = play(ending("first", wins_on="completion"), ending("second", wins_on="completion"))
        run(session, SetFlag(key="first", value=1))
        won = session.adventure_state.won_round
        run(session, AdvanceTime(n=1, unit="turn"))
        assert not of(run(session, SetFlag(key="second", value=1)), AdventureCompletedEvent)
        assert (session.adventure_state.concluded_by, session.adventure_state.won_round) == ("first", won)


class TestSaving:
    def test_an_open_trip_with_a_held_way_home_and_a_waiting_win_go_on_from_a_save(self):
        session = play(ending(rewards=(HOME,)))
        run(session, ENTER, GrantCoins(character_id=LEAD, coins=Coins(gp=40)), GOBLINS, SetFlag(key="last", value=1))
        loaded = reloaded(session)
        assert session_state(loaded) == session_state(session)
        assert loaded.adventure_state.concluded_by == "last"
        (award,) = of(run(loaded, DEPART), AdventureXpAwardEvent)
        assert (award.treasure_xp, loaded.mode) == (40, SessionMode.VICTORY)
        assert reloaded(loaded).adventure_state.won_round == loaded.clock.rounds

    def test_a_fallen_party_is_still_fallen_after_a_load(self):
        session = TestAFallenParty.fallen()
        run(session, AddMember(character=newcomer()))
        loaded = reloaded(session)
        assert session_state(loaded) == session_state(session)
        assert [rejection.code for rejection in loaded.preview(EndExpedition())] == ["party.fallen"]

    @pytest.mark.parametrize(
        ("block", "damage", "message"),
        [
            ("adventure_state", {"concluded_by": "errand"}, "'errand', which is no quest that concludes"),
            ("adventure_state", {"concluded_by": "last"}, "'last', a quest that isn't completed"),
            ("adventure_state", {"concluded_round": 10**6}, "concluded_round is 1000000, after the clock"),
            ("adventure_state", {"won_round": 10**6}, "won_round is 1000000, after the clock"),
            ("run", {"held_commands": [TOWN.model_dump(mode="json")]}, "doesn't set ends_expedition"),
        ],
    )
    def test_a_save_with_an_ending_or_a_way_home_that_play_cant_reach_doesnt_load(self, block, damage, message):
        session = play(ending(), ending("errand", concludes_adventure=False))
        run(session, ENTER, GOBLINS)
        document = json.loads(json.dumps(save_game(session)))
        load_game(document)
        document["payload"][block].update(damage)
        with pytest.raises(ContentValidationError, match=message):
            load_game(document)


class TestRewardsTheRefereePays:
    """A `CompleteQuest` that pays the rewards itself leaves the game as the interpreter's rewards leave it."""

    @staticmethod
    def both_ways(quest: QuestSpec, *before, hungry: bool = False) -> list[tuple[GameSession, list]]:
        """The game and its events from the completion on, completed by the interpreter and then by the referee."""
        played = []
        for complete in (SetFlag(key="last", value=1), CompleteQuest(quest_id="last", grant_rewards=True)):
            session = play(quest, ruleset=Ruleset(deprivation_penalties=hungry))
            run(session, ENTER, GrantCoins(character_id=LEAD, coins=Coins(gp=80)), *before)
            if hungry:
                starve_when_the_fight_closes(session)
            events = run(session, complete)
            first = next(i for i, event in enumerate(events) if event.code == "session.quest.completed")
            played.append((session, events[first:]))
        (one, by_interpreter), (other, by_referee) = played
        assert [event.code for event in by_referee] == [event.code for event in by_interpreter]
        assert [member.xp for member in other.party.members] == [member.xp for member in one.party.members]
        for state in ("mode", "clock", "held_commands"):
            assert getattr(other, state) == getattr(one, state)
        assert other.party_state.fallen == one.party_state.fallen
        assert other.adventure_state.won_round == one.adventure_state.won_round
        return played

    @pytest.mark.parametrize("concludes", [True, False])
    def test_a_reward_that_fells_the_party_lets_nobody_take_over(self, concludes):
        rewards = (DamageMember(character_id=PARTY_SELECTOR, amount=150), JoinParty(character_ref="guide"), HOME)
        for session, events in self.both_ways(ending(rewards=rewards, concludes_adventure=concludes)):
            assert session.party_state.fallen == [LEAD, SECOND, THIRD, FOURTH]
            assert len(session.party.members) == 4
            assert len(of(events, GameOverEvent)) == 1
            assert not of(events, AdventureXpAwardEvent) and not of(events, AdventureCompletedEvent)

    def test_a_party_the_closing_turn_fells_falls_once_and_is_carried_to_town(self):
        quest = ending(wins_on="completion", rewards=(TOWN,))
        for session, events in self.both_ways(quest, GOBLINS, hungry=True):
            assert len(of(events, GameOverEvent)) == 1
            assert (session.mode, len(session.party_state.fallen)) == (SessionMode.TOWN, 4)

    @pytest.mark.parametrize("last", [GrantCoins(character_id="@first", coins=Coins(gp=100)), GOBLINS])
    def test_a_reward_that_ends_the_fight_takes_the_party_home_before_the_next(self, last):
        for session, events in self.both_ways(ending(rewards=(HOME, DEPART, last)), GOBLINS):
            (award,) = of(events, AdventureXpAwardEvent)
            assert award.treasure_xp == 80
            assert session.mode is SessionMode.VICTORY


class TestAFallenParty:
    @staticmethod
    def fallen(*quests: QuestSpec) -> GameSession:
        """A party that found 40 gp, fell in the dungeon, and was carried to town."""
        session = play(*quests)
        run(session, ENTER, GrantCoins(character_id=LEAD, coins=Coins(gp=40)))
        fall(session)
        run(session, HOME)
        return session

    def test_nothing_carries_on_until_somebody_who_fell_stands(self):
        session = self.fallen()
        assert session.party_state.fallen == [LEAD, SECOND, THIRD, FOURTH]
        assert session.party_state.expedition is not None
        run(session, AddMember(character=newcomer()))
        run(session, LeaveBehind(character_id=THIRD))
        view = session.view(Visibility.PLAYER)
        assert view.party_fallen and view.fallen_members == (LEAD, SECOND, FOURTH)
        for command in (ENTER, EndExpedition(), DELVE):
            assert refusal(session, command) == "party.fallen"
        (rejection,) = session.view(Visibility.PLAYER).town_enter_dungeon_rejections
        assert rejection.code == "party.fallen"
        raise_dead(session, SECOND)
        assert not session.view(Visibility.PLAYER).party_fallen
        # The newcomer wasn't on the trip, and the coin for the temple came after it.
        (award,) = of(run(session, EndExpedition()), AdventureXpAwardEvent)
        assert award.survivors == (SECOND,)

    def test_a_newcomer_who_falls_too_changes_nothing(self):
        session = self.fallen()
        run(session, AddMember(character=newcomer()))
        fall(session, NEWCOMER)
        assert session.mode is SessionMode.GAME_OVER
        assert session.party_state.fallen == [LEAD, SECOND, THIRD, FOURTH]
        assert session.view(Visibility.PLAYER).fallen_members == (LEAD, SECOND, THIRD, FOURTH)
        run(session, TOWN)
        raise_dead(session, NEWCOMER)
        assert refusal(session, ENTER) == "party.fallen"

    def test_the_win_waits_for_the_rescue_and_the_settlement(self):
        session = self.fallen(ending(wins_on="completion"))
        run(session, SetFlag(key="last", value=1))
        assert (session.quests["last"].status, session.mode) == ("completed", SessionMode.TOWN)
        raise_dead(session, LEAD)
        assert session.mode is SessionMode.TOWN
        assert of(run(session, EndExpedition()), AdventureCompletedEvent)
        assert session.mode is SessionMode.VICTORY

    def test_a_statue_restored_where_the_party_fell_goes_on_from_there(self):
        session = play()
        run(session, ENTER)
        fall(session, LEAD, SECOND, THIRD)
        run(session, SetMemberCondition(character_id=FOURTH, condition="petrified"))
        assert session.mode is SessionMode.GAME_OVER
        assert refusal(session, DELVE) == "party.fallen"
        run(session, ClearMemberCondition(character_id=FOURTH, condition="petrified"))
        assert (session.mode, session.party_state.fallen) == (SessionMode.GAME_OVER, [])
        run(session, DELVE)
        assert session.mode is SessionMode.EXPLORING

    def test_a_member_restored_in_game_over_who_falls_again_is_recorded_again(self):
        session = play()
        run(session, ENTER)
        fall(session, LEAD, SECOND, THIRD)
        run(session, SetMemberCondition(character_id=FOURTH, condition="petrified"))
        run(session, ClearMemberCondition(character_id=FOURTH, condition="petrified"))
        fall(session, FOURTH)
        assert session.party_state.fallen == [LEAD, SECOND, THIRD, FOURTH]

    def test_leaving_gives_up_on_the_rescue_and_the_trip(self):
        session = self.fallen()
        run(session, AddMember(character=newcomer()))
        (event,) = run(session, LeaveAdventure())
        assert isinstance(event, GameOverEvent) and event.cause == "party_fallen"
        assert session.mode is SessionMode.GAME_OVER
        assert (session.party_state.expedition, session.party_state.fallen) == (None, [LEAD, SECOND, THIRD, FOURTH])


class TestLeaving:
    def test_the_party_leaves_from_town_once_its_trip_is_over(self):
        session = play()
        run(session, SetRetainer(member_id=FOURTH, employer_id=LEAD), ENTER)
        run(session, GrantCoins(character_id=LEAD, coins=Coins(gp=70)), TOWN)
        assert refusal(session, LeaveAdventure()) == "town.expedition.open"
        run(session, EndExpedition())
        # The share the retainer is owed keeps the party from setting out, and not from leaving.
        assert refusal(session, ENTER) == "town.retainers.unsettled"
        (event,) = run(session, LeaveAdventure())
        assert event == AdventureLeftEvent()
        assert format_message(event) == "The party leaves the adventure behind."
        session = reloaded(session)
        assert session.mode is SessionMode.LEFT
        assert session.command_log[-1] == LeaveAdventure()
        assert refusal(session, ENTER) == "session.command.wrong_mode"

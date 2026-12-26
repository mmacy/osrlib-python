"""Tests for paying retainers: the daily wage, the share of treasure, the settlement, dismissal, and promotion.

The contract these tests state:

- A retainer in service is neither dead, turned to stone, nor deserting. Only a retainer in service earns a wage,
  holds a share, or is settled with pay and a check.
- At each day boundary, where the session uses up food and water, each retainer in service is paid their wage from
  the employer's purse, then from the other purses in marching order, in copper pieces, never from the purse of a
  companion the referee controls. What the purses can't pay is added to `owed_cp`. The session counts the wages
  paid during an adventure in `adventure_wages_cp` and adds them back to the treasure gain, so they don't change the
  experience award, and a wage from a retainer's purse lowers their treasure baseline.
- `TravelToTown` marks each retainer in service unsettled after the experience award, and adds their share of the
  treasure gain to `owed_cp`: `gain * share // total shares`, where a living player character holds 100 shares, a
  retainer in service their `treasure_share_pct`, and a companion none. The share is the same under both award
  timings.
- `SettleRetainers` (play, town) pays what is owed and any bonuses, adjusts loyalty by 1 for pay still owed or a
  bonus of at least the larger of the share and a day's wage, and rolls each unsettled retainer's loyalty check on
  the `loyalty` stream unless `Ruleset.retainer_adventure_checks` is off. A retainer who fails quits with their
  mundane gear, and their coins, valuables, and magic items pass to the employer. A retainer out of service is
  settled with no pay and no check. `EnterDungeon` is refused while a retainer in service is unsettled.
- `DismissRetainer` (play, town) pays what is owed and lets the retainer go. Leaving pay unpaid costs the employer 1
  reputation, as does a quit while still owed pay. A statue is let go with nothing paid and keeps its pack, and a
  deserter can't be dismissed.
- `PromoteRetainer` (play, town and exploring) makes the retainer of a dead employer a player character.
- Each refusal costs nothing: no draw, no time, no change, and no `loyalty` stream where there was none. The players
  never see a loyalty score, a loyalty roll, or a change to the score.
"""

import json

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_adventure, build_party, says_loyalty
from osrlib.core.character import party_to_document
from osrlib.core.clock import TimeUnit
from osrlib.core.events import LoyaltyCheckedEvent, Visibility
from osrlib.core.items import CoinPurse, Coins, MagicItemInstance
from osrlib.core.retainers import LOYALTY_STREAM, check_loyalty
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset, XpAwardTiming
from osrlib.crawl.commands import (
    AdvanceTime,
    DismissRetainer,
    EnterDungeon,
    GrantCoins,
    GrantControl,
    GrantItem,
    GrantValuable,
    MakePlayerCharacter,
    OfferRetainer,
    PlaceParty,
    PromoteRetainer,
    RemoveMember,
    Rest,
    RetainerBonus,
    SeekRetainers,
    SessionMode,
    SetRetainer,
    SettleRetainers,
    TravelToTown,
    parse_command,
)
from osrlib.crawl.events import (
    AdventureXpAwardEvent,
    ItemsGivenEvent,
    LoyaltyChangedEvent,
    MemberRemovedEvent,
    ReputationChangedEvent,
    RetainerPaidEvent,
    RetainersSettledEvent,
    TreasureShareDueEvent,
    WagePaidEvent,
    parse_any_event,
    player_copy,
)
from osrlib.crawl.party import CompanionRecord, LoyaltyCheckCause, MemberKind, MemberLeaveReason, Party, _put_retainer
from osrlib.crawl.session import GameSession
from osrlib.crawl.views import build_player_view
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game, session_state
from test_add_member import SEED, frozen_state, stream_states
from test_party_records import CLERIC, LEAD, MAGE, THIEF
from test_remove_member import die, petrify, put_to_sleep
from test_remove_member_quest_items import grant, session_naming

DAY_ROUNDS = 8640
"""A day on the clock: 144 turns of 60 rounds."""

GP = 100
"""A gold piece, in copper pieces."""


# ---------------------------------------------------------------------- fixtures


def session_of(*, party: Party | None = None, ruleset: Ruleset | None = None, seed: int = SEED) -> GameSession:
    """A session in town with the stock party, whose purses are empty, and no wandering monsters."""
    return GameSession.new(
        party if party is not None else build_party(), build_adventure(wandering_chance=0), seed=seed, ruleset=ruleset
    )


def hire(session: GameSession, member_id: str = MAGE, employer_id: str = LEAD, **fields) -> None:
    """Make `member_id` a retainer of `employer_id` with the referee's `SetRetainer`, on these terms."""
    terms = {"wage_cp_per_day": 100, "treasure_share_pct": 50, **fields}
    assert session.execute(SetRetainer(member_id=member_id, employer_id=employer_id, **terms)).accepted


def give(session: GameSession, member_id: str, **coins) -> None:
    assert session.execute(GrantCoins(character_id=member_id, coins=Coins(**coins))).accepted


def purse_cp(session: GameSession, member_id: str) -> int:
    return session.party.member(member_id).inventory.purse.value_cp


def record(session: GameSession, member_id: str = MAGE):
    found = session.party.retainer_record(member_id)
    assert found is not None
    return found


def run(session: GameSession, command) -> list:
    result = session.execute(command)
    assert result.accepted, result.rejections
    return list(result.events)


def of_type(events, event_type) -> list:
    return [event for event in events if isinstance(event, event_type)]


def delve_and_return(session: GameSession, *, found_gp: int = 0, finder: str = LEAD) -> list:
    """Enter the delve, find `found_gp` gold pieces there, and travel back. Returns the return's events."""
    run(session, EnterDungeon(dungeon_id="delve"))
    if found_gp:
        give(session, finder, gp=found_gp)
    return run(session, TravelToTown())


def loyalty_roll(seed: int) -> int:
    """The first 2d6 a session with this seed rolls on its `loyalty` stream."""
    return check_loyalty("probe", 7, stream=RngStreams(master_seed=seed).get(LOYALTY_STREAM)).roll


def seed_with_loyalty_roll(predicate) -> int:
    return next(seed for seed in range(10_000) if predicate(loyalty_roll(seed)))


def assert_refused(session: GameSession, command, code: str, /, **params) -> None:
    """The command is refused with `code` alone and these params, at no cost, and makes no stream."""
    state = frozen_state(session)
    streams = stream_states(session)
    rounds = session.clock.rounds
    logged, recorded = len(session.command_log), len(session.event_log)
    result = session.execute(command)
    assert not result.accepted
    assert [rejection.code for rejection in result.rejections] == [code]
    assert result.rejections[0].params == params
    assert list(result.events) == []
    assert stream_states(session) == streams, "a refusal draws nothing and makes no stream"
    assert session.clock.rounds == rounds, "a refusal spends no time"
    assert (len(session.command_log), len(session.event_log)) == (logged, recorded), "a refusal isn't recorded"
    assert frozen_state(session) == state, "a refusal changes nothing"


def unsettled_session(*, ruleset: Ruleset | None = None, seed: int = SEED, found_gp: int = 0, **terms) -> GameSession:
    """The stock party, with the magic-user the fighter's retainer on no wage, back from a delve and unsettled."""
    session = session_of(ruleset=ruleset, seed=seed)
    hire(session, **{"wage_cp_per_day": 0, **terms})
    delve_and_return(session, found_gp=found_gp)
    assert record(session).unsettled
    return session


# ---------------------------------------------------------------------- the contract


class TestTheContract:
    def test_the_settlement_and_the_dismissal_are_play_commands_for_a_party_in_no_dungeon(self):
        assert SettleRetainers.allowed_modes == frozenset({SessionMode.TOWN, SessionMode.TRAVELING})
        assert DismissRetainer.allowed_modes == frozenset({SessionMode.TOWN})
        for command_class in (SettleRetainers, DismissRetainer):
            assert not (command_class.__doc__ or "").startswith("Referee:")

    def test_a_promotion_is_a_play_command_legal_between_encounters(self):
        assert PromoteRetainer.allowed_modes == frozenset(
            {SessionMode.TOWN, SessionMode.TRAVELING, SessionMode.EXPLORING}
        )
        assert not (PromoteRetainer.__doc__ or "").startswith("Referee:")

    def test_the_commands_round_trip_through_the_union(self):
        for command in (
            SettleRetainers(bonuses=(RetainerBonus(member_id=MAGE, bonus_cp=250),)),
            DismissRetainer(member_id=MAGE),
            PromoteRetainer(member_id=MAGE),
        ):
            assert parse_command(json.loads(command.model_dump_json())) == command

    @pytest.mark.parametrize("bonus_cp", [0, -1, 100_000_001])
    def test_a_bonus_out_of_range_never_makes_a_command(self, bonus_cp):
        with pytest.raises(ValueError):
            RetainerBonus(member_id=MAGE, bonus_cp=bonus_cp)

    def test_the_flag_is_on_by_default(self):
        assert Ruleset().retainer_adventure_checks is True

    def test_a_game_with_no_retainers_saves_no_new_key_and_rolls_no_loyalty(self):
        session = session_of()
        events = delve_and_return(session, found_gp=40)
        run(session, AdvanceTime(n=2, unit=TimeUnit.DAY))
        assert not of_type(events, TreasureShareDueEvent)
        assert LOYALTY_STREAM not in session.streams.export_states()
        assert "retainers" not in session_state(session)["party_state"]["party"]

    def test_each_new_event_is_the_players_and_has_a_message(self):
        session = unsettled_session(found_gp=30)
        hire(session, MAGE, wage_cp_per_day=100)
        give(session, LEAD, gp=50)
        run(session, AdvanceTime(n=1, unit=TimeUnit.DAY))
        events = [*session.event_log]
        for event_type in (WagePaidEvent, TreasureShareDueEvent):
            (first, *_) = of_type(events, event_type)
            assert first.visibility is Visibility.PLAYER
            assert format_message(first) != first.code
        settled = run(session, SettleRetainers())
        for event_type in (RetainerPaidEvent, RetainersSettledEvent):
            (event,) = of_type(settled, event_type)
            assert event.visibility is Visibility.PLAYER
            assert format_message(event) != event.code
            assert parse_any_event(json.loads(event.model_dump_json())) == event


# ---------------------------------------------------------------------- wages


class TestWages:
    def test_a_day_boundary_takes_the_wage_from_the_employer_first_then_in_marching_order(self):
        session = session_of()
        hire(session, MAGE, LEAD, wage_cp_per_day=250)
        give(session, LEAD, gp=1)
        give(session, CLERIC, sp=5)
        give(session, THIEF, gp=1)

        events = run(session, AdvanceTime(n=1, unit=TimeUnit.DAY))

        (wage,) = of_type(events, WagePaidEvent)
        assert wage.code == "session.retainer.wage_paid"
        assert (wage.character_id, wage.employer_id, wage.wage_cp, wage.paid_cp, wage.owed_cp) == (
            MAGE,
            LEAD,
            250,
            250,
            0,
        )
        assert wage.payers == (LEAD, THIEF, CLERIC)
        assert wage.payments_cp == (100, 100, 50)
        assert [purse_cp(session, member) for member in (LEAD, THIEF, CLERIC)] == [0, 0, 0]

    def test_the_wage_comes_after_the_day_s_food_and_water(self):
        session = session_of()
        hire(session)
        give(session, LEAD, gp=5)
        events = run(session, AdvanceTime(n=1, unit=TimeUnit.DAY))
        codes = [event.code for event in events]
        assert codes.index("session.retainer.wage_paid") > max(
            index for index, code in enumerate(codes) if code.startswith("exploration.provisions")
        )

    def test_a_purse_pays_in_copper_and_takes_its_change_as_the_fewest_coins(self):
        session = session_of()
        hire(session, wage_cp_per_day=150)
        give(session, LEAD, gp=2)
        run(session, AdvanceTime(n=1, unit=TimeUnit.DAY))
        purse = session.party.member(LEAD).inventory.purse
        assert (purse.pp, purse.gp, purse.ep, purse.sp, purse.cp) == (0, 0, 1, 0, 0)

    def test_wages_across_several_days_with_a_short_purse_fall_due(self):
        session = session_of()
        hire(session, wage_cp_per_day=100)
        give(session, LEAD, sp=15)

        events = run(session, AdvanceTime(n=3, unit=TimeUnit.DAY))

        wages = of_type(events, WagePaidEvent)
        assert [(wage.code, wage.paid_cp, wage.owed_cp) for wage in wages] == [
            ("session.retainer.wage_paid", 100, 0),
            ("session.retainer.wage_owed", 50, 50),
            ("session.retainer.wage_owed", 0, 150),
        ]
        assert wages[2].payers == ()
        assert record(session).owed_cp == 150
        assert session.view(Visibility.PLAYER).party[3].retainer.owed_cp == 150

    @pytest.mark.parametrize(
        ("command", "days"),
        [
            (AdvanceTime(n=2, unit=TimeUnit.DAY), 2),
            (AdvanceTime(n=143, unit=TimeUnit.TURN), 0),
            (AdvanceTime(n=144, unit=TimeUnit.TURN), 1),
            (Rest(kind="day"), 1),
            (Rest(kind="turn"), 0),
            (SeekRetainers(), 1),
        ],
        ids=["two-days", "a-turn-short", "a-day-of-turns", "a-day-of-rest", "a-turn-of-rest", "a-search"],
    )
    def test_each_way_time_passes_pays_once_for_each_day_it_crosses(self, command, days):
        session = session_of()
        hire(session)
        give(session, LEAD, gp=50)
        events = run(session, command)
        assert len(of_type(events, WagePaidEvent)) == days
        assert purse_cp(session, LEAD) == 50 * GP - days * 100

    def test_travel_across_midnight_pays_the_day_s_wage(self):
        session = session_of()
        hire(session)
        give(session, LEAD, gp=5)
        # Six turns of travel from five turns before midnight cross the day boundary on the way out.
        run(session, AdvanceTime(n=139, unit=TimeUnit.TURN))
        events = run(session, EnterDungeon(dungeon_id="delve"))
        assert len(of_type(events, WagePaidEvent)) == 1

    def test_a_dead_or_deserting_retainer_and_one_on_no_wage_earn_nothing(self):
        session = session_of()
        hire(session, MAGE, LEAD)
        # A deserter turned to stone can't walk away, so the cleric stays in the party, deserting.
        petrify(session, CLERIC)
        hire(session, CLERIC, LEAD, deserting=True)
        hire(session, THIEF, LEAD, wage_cp_per_day=0)
        die(session, MAGE)
        give(session, LEAD, gp=5)
        events = run(session, AdvanceTime(n=1, unit=TimeUnit.DAY))
        assert of_type(events, WagePaidEvent) == []
        assert purse_cp(session, LEAD) == 5 * GP

    def test_a_retainer_whose_employer_is_dead_is_still_paid_from_the_dead_employer_s_purse_first(self):
        session = session_of()
        hire(session, MAGE, LEAD)
        give(session, LEAD, gp=1)
        give(session, THIEF, gp=1)
        die(session, LEAD)
        (wage,) = of_type(run(session, AdvanceTime(n=1, unit=TimeUnit.DAY)), WagePaidEvent)
        assert wage.payers == (LEAD,)

    def test_a_retainer_s_own_purse_pays_too(self):
        session = session_of()
        hire(session, MAGE, LEAD)
        give(session, MAGE, gp=1)
        (wage,) = of_type(run(session, AdvanceTime(n=1, unit=TimeUnit.DAY)), WagePaidEvent)
        assert (wage.payers, wage.paid_cp) == ((MAGE,), 100)

    def test_a_companion_the_referee_controls_pays_no_wage_and_no_settlement(self):
        # The thief, second in marching order, is a companion the referee runs, with 10 gp the players can't see.
        session = session_of()
        hire(session, MAGE, LEAD, wage_cp_per_day=100)
        from osrlib.crawl.party import _put_companion

        _put_companion(session.party, CompanionRecord(member_id=THIEF))
        give(session, THIEF, gp=10)
        give(session, CLERIC, sp=5)
        (wage,) = of_type(run(session, AdvanceTime(n=1, unit=TimeUnit.DAY)), WagePaidEvent)
        assert (wage.payers, wage.payments_cp, wage.owed_cp) == ((CLERIC,), (50,), 50)
        assert purse_cp(session, THIEF) == 10 * GP
        assert session.view(Visibility.PLAYER).town_settle_funds_cp == 0
        (paid,) = of_type(run(session, SettleRetainers()), RetainerPaidEvent)
        assert (paid.paid_cp, paid.owed_cp) == (0, 50)
        # Once a player controls the companion, their purse pays as any member's does.
        run(session, GrantControl(member_id=THIEF, character_id=LEAD))
        assert session.view(Visibility.PLAYER).town_settle_funds_cp == 10 * GP
        (paid,) = of_type(run(session, SettleRetainers()), RetainerPaidEvent)
        assert (paid.payers, paid.paid_cp, paid.owed_cp) == ((THIEF,), 50, 0)

    def test_a_wage_paid_in_the_dungeon_does_not_lower_the_treasure_experience(self):
        def award(wage: int) -> AdventureXpAwardEvent:
            session = session_of()
            hire(session, wage_cp_per_day=wage)
            give(session, LEAD, gp=20)
            run(session, EnterDungeon(dungeon_id="delve"))
            give(session, THIEF, gp=40)
            run(session, AdvanceTime(n=1, unit=TimeUnit.DAY))
            (event,) = of_type(run(session, TravelToTown()), AdventureXpAwardEvent)
            return event

        assert award(500).treasure_xp == award(0).treasure_xp == 40

    def test_a_wage_from_a_retainer_s_purse_lowers_their_treasure_baseline(self):
        session = session_of()
        hire(session, wage_cp_per_day=150)
        give(session, MAGE, gp=5)
        run(session, EnterDungeon(dungeon_id="delve"))
        assert record(session).treasure_baseline_cp == 5 * GP
        run(session, AdvanceTime(n=1, unit=TimeUnit.DAY))
        assert record(session).treasure_baseline_cp == 5 * GP - 150

    def test_wages_paid_out_of_found_treasure_survive_a_desertion(self):
        def award(wage: int) -> int:
            # The party sets out with no coin, so the wage comes out of the treasure found, and the deserter takes
            # nothing off the snapshot because they brought nothing.
            session = session_of()
            hire(session, MAGE, LEAD, wage_cp_per_day=wage)
            hire(session, THIEF, LEAD, wage_cp_per_day=0)
            run(session, EnterDungeon(dungeon_id="delve"))
            give(session, LEAD, gp=40)
            run(session, AdvanceTime(n=1, unit=TimeUnit.DAY))
            run(session, SetRetainer(member_id=THIEF, deserting=True))
            assert THIEF not in [member.id for member in session.party.members]
            (event,) = of_type(run(session, TravelToTown()), AdventureXpAwardEvent)
            return event.treasure_xp

        assert award(500) == award(0) == 40


# ---------------------------------------------------------------------- wages and the treasure award


def deserter_award(*, wage: int, days: int, timing: XpAwardTiming | None = None) -> tuple[int, int]:
    """The magic-user, a retainer, deserts with what they carry after `days` of the thief's wage.

    The magic-user brings 2 gp, and the fighter finds 5 gp, out of which the thief's wages are paid. Returns the
    treasure XP of the return award and the gain the thief's share divides.
    """
    ruleset = None if timing is None else Ruleset(xp_award_timing=timing)
    session = session_of(ruleset=ruleset)
    hire(session, MAGE, LEAD, wage_cp_per_day=0)
    hire(session, THIEF, LEAD, wage_cp_per_day=wage)
    give(session, MAGE, gp=2)
    run(session, EnterDungeon(dungeon_id="delve"))
    give(session, LEAD, gp=5)
    for _ in range(days):
        run(session, AdvanceTime(n=1, unit=TimeUnit.DAY))
    run(session, SetRetainer(member_id=MAGE, deserting=True))
    assert MAGE not in [member.id for member in session.party.members]
    events = run(session, TravelToTown())
    awards = of_type(events, AdventureXpAwardEvent)
    shares = of_type(events, TreasureShareDueEvent)
    return (awards[0].treasure_xp if awards else 0), (shares[0].gain_cp if shares else 0)


class TestWagesAndTheAward:
    def test_a_wage_leaves_the_snapshot_alone_and_is_counted_apart(self):
        session = session_of()
        hire(session, wage_cp_per_day=150)
        give(session, LEAD, gp=5)
        run(session, EnterDungeon(dungeon_id="delve"))
        snapshot = session.treasure_snapshot_cp
        run(session, AdvanceTime(n=2, unit=TimeUnit.DAY))
        assert session.treasure_snapshot_cp == snapshot
        assert session.adventure_wages_cp == 300
        assert session_state(session)["party_state"]["expedition"]["wages_cp"] == 300
        assert load_game(json.loads(json.dumps(save_game(session)))).adventure_wages_cp == 300
        assert session.view(Visibility.REFEREE).adventure_wages_cp == 300
        run(session, TravelToTown())
        assert session.adventure_wages_cp == 0
        assert session_state(session)["party_state"]["expedition"] is None

    def test_a_save_with_wages_and_no_snapshot_does_not_load(self):
        # The session counts wages only during an adventure, so the pair can't come from a game, and the award and
        # the shares would disagree on it.
        session = session_of()
        hire(session)
        give(session, LEAD, gp=5)
        run(session, EnterDungeon(dungeon_id="delve"))
        run(session, AdvanceTime(n=1, unit=TimeUnit.DAY))
        document = json.loads(json.dumps(save_game(session)))
        document["payload"]["party_state"]["expedition"]["treasure_snapshot_cp"] = None
        with pytest.raises(ContentValidationError, match="treasure_snapshot_cp"):
            load_game(document)

    def test_wages_cannot_be_counted_with_no_trip_open(self):
        session = session_of()
        with pytest.raises(ValueError, match="no trip is open"):
            session.adventure_wages_cp = 50_000
        assert session.adventure_wages_cp == 0

    def test_wages_in_town_count_toward_no_adventure(self):
        session = session_of()
        hire(session)
        give(session, LEAD, gp=5)
        run(session, AdvanceTime(n=1, unit=TimeUnit.DAY))
        assert session.adventure_wages_cp == 0
        assert session_state(session)["party_state"]["expedition"] is None

    def test_entering_a_dungeon_starts_the_count_again(self):
        session = session_of()
        hire(session)
        give(session, LEAD, gp=5)
        run(session, EnterDungeon(dungeon_id="delve"))
        session.adventure_wages_cp = 999
        for command in (TravelToTown(), SettleRetainers(), EnterDungeon(dungeon_id="delve")):
            run(session, command)
        assert session.adventure_wages_cp == 0

    @pytest.mark.parametrize("days", [1, 3])
    def test_a_deserter_who_brought_coin_leaves_the_award_whole_after_wages_from_another_purse(self, days):
        # The reviewer's case: the magic-user brings 2 gp and deserts with it, and the thief's wage comes out of
        # the fighter's 5 gp of treasure. The award is the 5 gp found, whatever the wages.
        assert deserter_award(wage=100, days=days) == deserter_award(wage=0, days=days) == (5, 500)

    def test_a_deserter_whose_own_purse_paid_wages_takes_off_only_what_remains_of_their_coin(self):
        # The magic-user's 2 gp pays the thief 150 cp; the 50 cp left goes with them. The 5 gp found is the gain.
        session = session_of()
        hire(session, MAGE, LEAD, wage_cp_per_day=0)
        # Nobody else has a coin, so the magic-user's purse pays the thief.
        hire(session, THIEF, LEAD, wage_cp_per_day=150)
        give(session, MAGE, gp=2)
        run(session, EnterDungeon(dungeon_id="delve"))
        run(session, AdvanceTime(n=1, unit=TimeUnit.DAY))
        assert record(session).treasure_baseline_cp == 50
        give(session, LEAD, gp=5)
        run(session, SetRetainer(member_id=MAGE, deserting=True))
        (award,) = of_type(run(session, TravelToTown()), AdventureXpAwardEvent)
        assert award.treasure_xp == 5

    def test_a_deserter_who_brought_nothing_takes_treasure_the_party_loses(self):
        # The magic-user brings nothing, picks up 3 gp, and deserts with it; only the fighter's 5 gp counts.
        session = session_of()
        hire(session, MAGE, LEAD, wage_cp_per_day=0)
        hire(session, THIEF, LEAD, wage_cp_per_day=100)
        run(session, EnterDungeon(dungeon_id="delve"))
        give(session, LEAD, gp=5)
        give(session, MAGE, gp=3)
        run(session, AdvanceTime(n=1, unit=TimeUnit.DAY))
        run(session, SetRetainer(member_id=MAGE, deserting=True))
        (award,) = of_type(run(session, TravelToTown()), AdventureXpAwardEvent)
        assert award.treasure_xp == 5

    @pytest.mark.parametrize("timing", list(XpAwardTiming))
    def test_the_shares_count_the_wages_under_both_timings(self, timing):
        treasure_xp, gain_cp = deserter_award(wage=100, days=3, timing=timing)
        assert gain_cp == 500
        assert treasure_xp == (5 if timing is XpAwardTiming.ON_RETURN else 0)


# ---------------------------------------------------------------------- the share of treasure


SIX = (("Brakk", "fighter"), ("Sable", "thief"), ("Wynn", "cleric"), ("Elara", "magic_user"), ("Ilsa", "fighter"))
HALF_SHARE = "character-0006"


class TestShares:
    def test_the_srd_s_worked_example_five_player_characters_and_a_half_share_split_2750_gp(self):
        # srd/Retainers.md: "a party of 5 PCs and a retainer (who receives a half share) ... 2,750gp of treasure
        # ... is divided into 11 half shares of 250gp each. Each PC receives 500gp and the retainer receives 250gp."
        session = session_of(party=build_party((*SIX, ("Odo", "fighter"))))
        hire(session, HALF_SHARE, LEAD, wage_cp_per_day=0, treasure_share_pct=50)

        # The treasure comes home as 550 pp, which the finder can carry.
        run(session, EnterDungeon(dungeon_id="delve"))
        give(session, LEAD, pp=550)
        events = run(session, TravelToTown())

        (share,) = of_type(events, TreasureShareDueEvent)
        assert (share.character_id, share.gain_cp, share.total_shares, share.share_cp) == (
            HALF_SHARE,
            2750 * GP,
            550,
            250 * GP,
        )
        assert share.gain_cp * 100 // share.total_shares == 500 * GP, "a player character's share"
        assert record(session, HALF_SHARE).owed_cp == 250 * GP
        assert record(session, HALF_SHARE).adventure_share_cp == 250 * GP

    @pytest.mark.parametrize("timing", list(XpAwardTiming))
    def test_the_share_is_the_same_under_both_award_timings(self, timing):
        session = session_of(ruleset=Ruleset(xp_award_timing=timing))
        hire(session, wage_cp_per_day=0)
        events = delve_and_return(session, found_gp=350)
        (share,) = of_type(events, TreasureShareDueEvent)
        assert (share.gain_cp, share.total_shares, share.share_cp) == (350 * GP, 350, 50 * GP)
        assert record(session).owed_cp == 50 * GP

    def test_the_share_follows_the_award_and_comes_once(self):
        session = session_of()
        hire(session, wage_cp_per_day=0)
        events = delve_and_return(session, found_gp=70)
        codes = [event.code for event in events]
        assert codes.index("town.retainers.share_due") > codes.index("session.xp.adventure_award")
        assert codes.count("town.retainers.share_due") == 1

    def test_the_share_rounds_down_to_the_copper_piece(self):
        session = session_of()
        hire(session, wage_cp_per_day=0, treasure_share_pct=33)
        (share,) = of_type(delve_and_return(session, found_gp=1), TreasureShareDueEvent)
        assert share.total_shares == 333
        assert share.share_cp == 100 * 33 // 333 == 9

    def test_a_companion_holds_no_share_and_counts_for_none(self):
        party = build_party()
        session = session_of(party=party)
        hire(session, MAGE, LEAD, wage_cp_per_day=0)
        from osrlib.crawl.party import _put_companion

        _put_companion(session.party, CompanionRecord(member_id=CLERIC))
        (share,) = of_type(delve_and_return(session, found_gp=250), TreasureShareDueEvent)
        assert share.total_shares == 250
        assert share.share_cp == 50 * GP

    def test_the_dead_hold_no_share(self):
        session = session_of()
        hire(session, MAGE, LEAD, wage_cp_per_day=0)
        hire(session, CLERIC, LEAD, wage_cp_per_day=0)
        run(session, EnterDungeon(dungeon_id="delve"))
        give(session, LEAD, gp=150)
        die(session, CLERIC)
        die(session, THIEF)
        (share,) = of_type(run(session, TravelToTown()), TreasureShareDueEvent)
        assert (share.character_id, share.total_shares, share.share_cp) == (MAGE, 150, 50 * GP)
        assert not record(session, CLERIC).unsettled

    @pytest.mark.parametrize("lost_gp", [0, 30])
    def test_no_gain_owes_no_share_and_still_leaves_the_retainer_unsettled(self, lost_gp):
        session = session_of()
        hire(session, wage_cp_per_day=0)
        give(session, LEAD, gp=50)
        run(session, EnterDungeon(dungeon_id="delve"))
        if lost_gp:
            assert session.execute(
                parse_command({"command_type": "remove_coins", "character_id": LEAD, "coins": {"gp": lost_gp}})
            ).accepted
        events = run(session, TravelToTown())
        assert of_type(events, TreasureShareDueEvent) == []
        assert (record(session).owed_cp, record(session).adventure_share_cp, record(session).unsettled) == (0, 0, True)

    def test_a_referee_s_placing_the_party_in_town_is_no_return(self):
        session = session_of()
        hire(session, wage_cp_per_day=0)
        run(session, EnterDungeon(dungeon_id="delve"))
        give(session, LEAD, gp=100)
        events = run(session, PlaceParty(location={"kind": "town"}))
        assert of_type(events, TreasureShareDueEvent) == []
        assert not record(session).unsettled

    def test_a_deserting_retainer_holds_no_share_and_is_not_unsettled(self):
        # Turned to stone, the deserter can't walk away, and the party can travel home with them.
        session = session_of()
        petrify(session, MAGE)
        hire(session, MAGE, LEAD, wage_cp_per_day=0, deserting=True)
        events = delve_and_return(session, found_gp=100)
        assert record(session).deserting
        assert of_type(events, TreasureShareDueEvent) == []
        assert not record(session).unsettled

    def test_a_statue_holds_no_share_counts_for_none_and_is_not_unsettled(self):
        # The fighter and the thief hold 100 shares each and the cleric 50; the stone magic-user holds none.
        session = session_of()
        hire(session, MAGE, LEAD, wage_cp_per_day=0)
        hire(session, CLERIC, LEAD, wage_cp_per_day=0)
        run(session, EnterDungeon(dungeon_id="delve"))
        give(session, LEAD, gp=250)
        petrify(session, MAGE)
        (share,) = of_type(run(session, TravelToTown()), TreasureShareDueEvent)
        assert (share.character_id, share.total_shares, share.share_cp) == (CLERIC, 250, 50 * GP)
        assert not record(session, MAGE).unsettled
        assert record(session, MAGE).owed_cp == 0


# ---------------------------------------------------------------------- settling


class TestTheDungeonWaitsForTheSettlement:
    def test_enter_dungeon_is_refused_while_a_living_retainer_is_unsettled(self):
        session = unsettled_session()
        assert_refused(session, EnterDungeon(dungeon_id="delve"), "town.retainers.unsettled", retainers=(MAGE,))

    def test_the_player_view_carries_the_refusal(self):
        session = unsettled_session()
        view = session.view(Visibility.PLAYER)
        assert [(r.code, r.params) for r in view.town_enter_dungeon_rejections] == [
            ("town.retainers.unsettled", {"retainers": (MAGE,)})
        ]
        assert view.party[3].retainer.unsettled
        run(session, SettleRetainers())
        assert session.view(Visibility.PLAYER).town_enter_dungeon_rejections == ()
        run(session, EnterDungeon(dungeon_id="delve"))

    def test_a_dead_retainer_does_not_hold_the_party_back(self):
        session = unsettled_session()
        die(session, MAGE)
        run(session, EnterDungeon(dungeon_id="delve"))


class TestSettling:
    def test_the_settlement_pays_what_is_owed_and_settles(self):
        seed = seed_with_loyalty_roll(lambda roll: roll <= 7)
        session = unsettled_session(seed=seed, found_gp=350)
        give(session, LEAD, gp=10)
        give(session, THIEF, gp=100)

        events = run(session, SettleRetainers())

        (paid,) = of_type(events, RetainerPaidEvent)
        assert (paid.character_id, paid.paid_cp, paid.bonus_cp, paid.owed_cp) == (MAGE, 50 * GP, 0, 0)
        assert (paid.payers, paid.payments_cp) == ((LEAD,), (50 * GP,))
        (check,) = of_type(events, LoyaltyCheckedEvent)
        assert (check.retainer_id, check.loyalty, check.visibility) == (MAGE, 7, Visibility.REFEREE)
        assert check.cause == LoyaltyCheckCause.AFTER_ADVENTURE
        assert of_type(events, LoyaltyChangedEvent) == []
        assert events[-1] == RetainersSettledEvent(character_ids=(MAGE,))
        assert (record(session).owed_cp, record(session).unsettled) == (0, False)

    def test_payments_come_first_then_the_checks_in_marching_order(self):
        session = session_of()
        hire(session, MAGE, LEAD, wage_cp_per_day=0, loyalty=12)
        hire(session, THIEF, LEAD, wage_cp_per_day=0, loyalty=12)
        delve_and_return(session, found_gp=300)
        events = run(session, SettleRetainers())
        kinds = [type(event).__name__ for event in events]
        assert kinds == [
            "RetainerPaidEvent",
            "RetainerPaidEvent",
            "LoyaltyCheckedEvent",
            "LoyaltyCheckedEvent",
            "RetainersSettledEvent",
        ]
        assert [event.character_id for event in of_type(events, RetainerPaidEvent)] == [THIEF, MAGE]

    def test_a_bonus_of_at_least_the_share_raises_loyalty_by_one_before_the_check(self):
        session = unsettled_session(found_gp=350)
        give(session, LEAD, gp=200)
        events = run(session, SettleRetainers(bonuses=(RetainerBonus(member_id=MAGE, bonus_cp=50 * GP),)))
        (paid,) = of_type(events, RetainerPaidEvent)
        assert (paid.paid_cp, paid.bonus_cp, paid.payments_cp) == (50 * GP, 50 * GP, (100 * GP,))
        (changed,) = of_type(events, LoyaltyChangedEvent)
        assert (changed.loyalty, changed.previous_loyalty, changed.visibility) == (8, 7, Visibility.REFEREE)
        (check,) = of_type(events, LoyaltyCheckedEvent)
        assert check.loyalty == 8
        assert events.index(changed) < events.index(check)

    def test_a_bonus_below_the_share_raises_nothing(self):
        session = unsettled_session(found_gp=350)
        give(session, LEAD, gp=200)
        events = run(session, SettleRetainers(bonuses=(RetainerBonus(member_id=MAGE, bonus_cp=50 * GP - 1),)))
        assert of_type(events, LoyaltyChangedEvent) == []

    def test_loyalty_rises_to_twelve_at_most(self):
        session = unsettled_session(found_gp=350, loyalty=12)
        give(session, LEAD, gp=200)
        events = run(session, SettleRetainers(bonuses=(RetainerBonus(member_id=MAGE, bonus_cp=50 * GP),)))
        assert of_type(events, LoyaltyChangedEvent) == []
        assert record(session).loyalty == 12

    def test_too_little_coin_is_accepted_and_costs_a_point_of_loyalty(self):
        seed = seed_with_loyalty_roll(lambda roll: roll <= 6)
        session = unsettled_session(seed=seed, found_gp=350)
        # The share came home in gold the party has since spent.
        for member in session.party.members:
            member.inventory.purse = CoinPurse()
        give(session, THIEF, gp=20)

        events = run(session, SettleRetainers())

        (paid,) = of_type(events, RetainerPaidEvent)
        assert (paid.paid_cp, paid.owed_cp, paid.payers) == (20 * GP, 30 * GP, (THIEF,))
        (changed,) = of_type(events, LoyaltyChangedEvent)
        assert (changed.loyalty, changed.previous_loyalty) == (6, 7)
        (check,) = of_type(events, LoyaltyCheckedEvent)
        assert check.loyalty == 6
        assert record(session).owed_cp == 30 * GP

    def test_with_the_checks_off_nothing_is_rolled_and_the_loyalty_changes_still_apply(self):
        session = unsettled_session(ruleset=Ruleset(retainer_adventure_checks=False), found_gp=350)
        give(session, LEAD, gp=200)
        events = run(session, SettleRetainers(bonuses=(RetainerBonus(member_id=MAGE, bonus_cp=60 * GP),)))
        assert of_type(events, LoyaltyCheckedEvent) == []
        assert [event.loyalty for event in of_type(events, LoyaltyChangedEvent)] == [8]
        assert LOYALTY_STREAM not in session.streams.export_states()
        assert events[-1] == RetainersSettledEvent(character_ids=(MAGE,))

    def test_paying_wages_owed_in_town_needs_no_adventure_and_rolls_nothing(self):
        session = session_of()
        hire(session)
        run(session, AdvanceTime(n=1, unit=TimeUnit.DAY))
        give(session, LEAD, gp=1)
        events = run(session, SettleRetainers())
        assert [type(event).__name__ for event in events] == ["RetainerPaidEvent", "RetainersSettledEvent"]
        assert LOYALTY_STREAM not in session.streams.export_states()

    def test_a_retainer_dead_since_the_return_is_settled_without_a_check(self):
        session = unsettled_session()
        die(session, MAGE)
        events = run(session, SettleRetainers())
        assert events == [RetainersSettledEvent(character_ids=())]
        assert not record(session).unsettled
        assert LOYALTY_STREAM not in session.streams.export_states()


class TestSettlementRefusals:
    def test_with_nothing_to_settle_it_is_refused_and_makes_no_stream(self):
        session = session_of()
        hire(session)
        assert_refused(session, SettleRetainers(), "town.retainers.nothing_to_settle")
        assert session.view(Visibility.PLAYER).town_settle_rejections[0].code == "town.retainers.nothing_to_settle"

    def test_outside_town_it_is_refused(self):
        session = session_of()
        hire(session)
        run(session, EnterDungeon(dungeon_id="delve"))
        assert_refused(
            session, SettleRetainers(), "session.command.wrong_mode", command="settle_retainers", mode="exploring"
        )
        assert session.view(Visibility.PLAYER).town_settle_rejections == ()

    @pytest.mark.parametrize(
        ("bonuses", "code", "params"),
        [
            ((("character-0099", 100),), "session.command.unknown_member", {"character": "character-0099"}),
            (((THIEF, 100),), "town.retainers.not_retainer", {"character": THIEF, "kind": "player_character"}),
            (((MAGE, 100), (MAGE, 100)), "town.retainers.duplicate_bonus", {"character": MAGE}),
            (((MAGE, 100 * GP),), "town.retainers.bonus_unaffordable", {"cost_cp": 100 * GP, "funds_cp": 10 * GP}),
        ],
        ids=["unknown", "not-a-retainer", "twice", "unaffordable"],
    )
    def test_a_bonus_that_cannot_be_paid_is_refused_at_no_cost(self, bonuses, code, params):
        session = unsettled_session()
        give(session, CLERIC, gp=10)
        command = SettleRetainers(bonuses=tuple(RetainerBonus(member_id=m, bonus_cp=cp) for m, cp in bonuses))
        assert_refused(session, command, code, **params)

    def test_a_bonus_for_a_dead_retainer_is_refused(self):
        session = unsettled_session()
        die(session, MAGE)
        give(session, LEAD, gp=10)
        assert_refused(
            session,
            SettleRetainers(bonuses=(RetainerBonus(member_id=MAGE, bonus_cp=100),)),
            "town.retainers.retainer_dead",
            character=MAGE,
        )

    def test_a_bonus_must_be_affordable_on_top_of_what_is_owed(self):
        session = unsettled_session(found_gp=350)
        assert record(session).owed_cp == 50 * GP
        funds = session.view(Visibility.PLAYER).town_settle_funds_cp
        assert funds == 350 * GP
        assert_refused(
            session,
            SettleRetainers(bonuses=(RetainerBonus(member_id=MAGE, bonus_cp=funds - 50 * GP + 1),)),
            "town.retainers.bonus_unaffordable",
            cost_cp=funds + 1,
            funds_cp=funds,
        )
        run(session, SettleRetainers(bonuses=(RetainerBonus(member_id=MAGE, bonus_cp=funds - 50 * GP),)))
        assert session.view(Visibility.PLAYER).town_settle_funds_cp == 0


class TestTheLoyaltyBonus:
    """`RetainerView.loyalty_bonus_cp` is the smallest bonus that raises loyalty, and the settlement agrees."""

    @staticmethod
    def shown(session: GameSession, member_id: str = MAGE) -> int | None:
        (sheet,) = [member for member in session.view(Visibility.PLAYER).party if member.id == member_id]
        assert sheet.retainer is not None
        return sheet.retainer.loyalty_bonus_cp

    @pytest.mark.parametrize(
        ("found_gp", "wage", "amount"),
        [
            pytest.param(350, 100, 50 * GP, id="the share is more than the wage"),
            pytest.param(350, 60 * GP, 60 * GP, id="the wage is more than the share"),
            pytest.param(0, 100, 100, id="no treasure came home"),
            pytest.param(0, 0, 1, id="no treasure and no wage"),
        ],
    )
    @pytest.mark.parametrize("short_cp", [0, 1])
    def test_the_amount_raises_loyalty_and_a_copper_less_does_not(self, found_gp, wage, amount, short_cp):
        session = unsettled_session(found_gp=found_gp, wage_cp_per_day=wage)
        give(session, LEAD, gp=500)
        assert self.shown(session) == amount
        bonus_cp = amount - short_cp
        # A bonus of nothing is no bonus: the command takes 1 or more.
        bonuses = (RetainerBonus(member_id=MAGE, bonus_cp=bonus_cp),) if bonus_cp else ()

        events = run(session, SettleRetainers(bonuses=bonuses))

        changes = [(event.previous_loyalty, event.loyalty) for event in of_type(events, LoyaltyChangedEvent)]
        assert changes == ([] if short_cp else [(7, 8)])

    def test_the_amount_buys_no_loyalty_while_pay_is_still_owed(self):
        session = unsettled_session(found_gp=350)
        give(session, LEAD, gp=500)
        amount = self.shown(session)
        assert amount == 50 * GP
        # The session refuses a bonus on top of pay it can't make, so the retainer who isn't paid in full gets none.
        for member in session.party.members:
            member.inventory.purse = CoinPurse()
        give(session, LEAD, gp=99)
        assert_refused(
            session,
            SettleRetainers(bonuses=(RetainerBonus(member_id=MAGE, bonus_cp=amount),)),
            "town.retainers.bonus_unaffordable",
            cost_cp=100 * GP,
            funds_cp=99 * GP,
        )
        assert self.shown(session) == amount

    def test_there_is_no_amount_before_an_adventure_or_after_the_settlement(self):
        seed = seed_with_loyalty_roll(lambda roll: roll <= 7)
        session = session_of(seed=seed)
        hire(session, wage_cp_per_day=0)
        assert self.shown(session) is None
        delve_and_return(session, found_gp=350)
        assert self.shown(session) == 50 * GP
        run(session, SettleRetainers())
        assert (record(session).adventure_share_cp, self.shown(session)) == (50 * GP, None)

    def test_a_bonus_with_nothing_to_settle_raises_nothing(self):
        session = session_of()
        hire(session)
        give(session, LEAD, gp=500)
        assert self.shown(session) is None
        events = run(session, SettleRetainers(bonuses=(RetainerBonus(member_id=MAGE, bonus_cp=200 * GP),)))
        assert of_type(events, LoyaltyChangedEvent) == []

    @pytest.mark.parametrize("fate", ["dead", "petrified", "deserting"])
    def test_there_is_no_amount_for_a_retainer_out_of_service(self, fate):
        session = unsettled_session(found_gp=350)
        if fate == "dead":
            die(session, MAGE)
        elif fate == "petrified":
            petrify(session, MAGE)
        else:
            put_to_sleep(session, MAGE)
            run(session, SetRetainer(member_id=MAGE, deserting=True))
        assert record(session).unsettled
        assert self.shown(session) is None

    @pytest.mark.parametrize(("share_cp", "amount"), [(100_000_000, 100_000_000), (100_000_001, None)])
    def test_an_amount_no_bonus_can_reach_is_not_offered(self, share_cp, amount):
        session = unsettled_session()
        _put_retainer(session.party, record(session).model_copy(update={"adventure_share_cp": share_cp}))
        assert self.shown(session) == amount
        if amount is None:
            with pytest.raises(ValidationError):
                RetainerBonus(member_id=MAGE, bonus_cp=share_cp)
        else:
            assert RetainerBonus(member_id=MAGE, bonus_cp=amount).bonus_cp == amount

    def test_the_amount_does_not_show_a_retainer_whose_loyalty_is_at_its_most(self):
        # The score stops at 12, and a missing amount would tell the players that it's there.
        assert self.shown(unsettled_session(loyalty=12)) == self.shown(unsettled_session(loyalty=7)) == 1


class TestOutOfService:
    """A deserter still in the party and a retainer turned to stone take no pay, make no check, and can't quit."""

    def deserter(self) -> GameSession:
        session = unsettled_session(found_gp=350)
        put_to_sleep(session, MAGE)
        run(session, SetRetainer(member_id=MAGE, deserting=True))
        assert MAGE in [member.id for member in session.party.members], "asleep, they can't walk away"
        give(session, LEAD, gp=200)
        return session

    def test_a_bonus_to_a_deserter_is_refused(self):
        session = self.deserter()
        assert_refused(
            session,
            SettleRetainers(bonuses=(RetainerBonus(member_id=MAGE, bonus_cp=100),)),
            "town.retainers.retainer_deserting",
            character=MAGE,
        )

    def test_a_deserter_is_settled_like_the_dead(self):
        session = self.deserter()
        owed = record(session).owed_cp
        events = run(session, SettleRetainers())
        assert events == [RetainersSettledEvent(character_ids=())]
        assert (record(session).unsettled, record(session).owed_cp, record(session).loyalty) == (False, owed, 7)
        assert LOYALTY_STREAM not in session.streams.export_states()

    def test_a_deserter_holds_nobody_back_and_cannot_be_dismissed(self):
        session = self.deserter()
        # The sleeper stops the party walking, but not for want of a settlement.
        codes = [rejection.code for rejection in session.view(Visibility.PLAYER).town_enter_dungeon_rejections]
        assert "town.retainers.unsettled" not in codes
        assert_refused(session, DismissRetainer(member_id=MAGE), "town.retainers.retainer_deserting", character=MAGE)

    def statue(self) -> GameSession:
        session = quitting_session(owed_cp=1_000)
        give(session, LEAD, gp=100)
        petrify(session, MAGE)
        return session

    def test_a_statue_earns_no_wage(self):
        session = session_of()
        hire(session)
        petrify(session, MAGE)
        give(session, LEAD, gp=5)
        assert of_type(run(session, AdvanceTime(n=1, unit=TimeUnit.DAY)), WagePaidEvent) == []

    def test_a_statue_is_settled_with_no_pay_and_no_check_and_cannot_quit(self):
        session = self.statue()
        owed = record(session).owed_cp
        assert session.view(Visibility.PLAYER).town_enter_dungeon_rejections == ()
        events = run(session, SettleRetainers())
        assert events == [RetainersSettledEvent(character_ids=())]
        assert MAGE in [member.id for member in session.party.members]
        assert (record(session).unsettled, record(session).owed_cp) == (False, owed)
        assert LOYALTY_STREAM not in session.streams.export_states()

    def test_a_bonus_to_a_statue_is_refused(self):
        session = self.statue()
        assert_refused(
            session,
            SettleRetainers(bonuses=(RetainerBonus(member_id=MAGE, bonus_cp=100),)),
            "town.retainers.retainer_petrified",
            character=MAGE,
        )

    def test_a_dismissed_statue_keeps_its_pack_is_paid_nothing_and_costs_no_reputation(self):
        session = self.statue()
        lead_before = purse_cp(session, LEAD)
        events = run(session, DismissRetainer(member_id=MAGE))
        assert [type(event).__name__ for event in events] == ["MemberRemovedEvent"]
        (removed,) = events
        assert (removed.reason, removed.given_to) == (MemberLeaveReason.DISMISSED, None)
        assert purse_cp(session, LEAD) == lead_before
        assert session.hiring.reputation_of(LEAD) == 0
        assert session.party.member(LEAD).inventory.valuables == []

    def test_a_statue_that_carries_what_the_adventure_needs_cannot_be_dismissed(self):
        session = session_naming(("door_gate", "brass_key"))
        hire(session, MAGE, LEAD)
        grant(session, MAGE, "brass_key")
        petrify(session, MAGE)
        assert session.mode is SessionMode.TOWN
        assert_refused(
            session,
            DismissRetainer(member_id=MAGE),
            "party.remove.carries_quest_item",
            character=MAGE,
            item="brass_key",
        )

    def test_an_asleep_retainer_still_earns_and_checks(self):
        session = unsettled_session(wage_cp_per_day=100)
        give(session, LEAD, gp=5)
        # A turn before midnight, the magic-user falls asleep for 4 turns, and the day boundary comes while they sleep.
        to_midnight = DAY_ROUNDS - session.clock.rounds % DAY_ROUNDS
        run(session, AdvanceTime(n=to_midnight - 60, unit=TimeUnit.ROUND))
        put_to_sleep(session, MAGE)
        assert len(of_type(run(session, AdvanceTime(n=2, unit=TimeUnit.TURN)), WagePaidEvent)) == 1
        events = run(session, SettleRetainers())
        assert len(of_type(events, LoyaltyCheckedEvent)) == 1


# ---------------------------------------------------------------------- quitting


def quitting_session(**terms) -> GameSession:
    """The magic-user back from a delve, unsettled, carrying coin, a gem, a potion, and a sword, sure to fail."""
    seed = seed_with_loyalty_roll(lambda roll: roll > 2)
    session = session_of(seed=seed)
    hire(session, MAGE, LEAD, wage_cp_per_day=0, loyalty=2, **terms)
    run(session, EnterDungeon(dungeon_id="delve"))
    give(session, MAGE, gp=7, sp=3)
    run(session, GrantValuable(character_id=MAGE, kind="gem", name="Garnet", value_gp=50))
    run(session, GrantItem(character_id=MAGE, item_id="potion_of_healing"))
    run(session, GrantItem(character_id=MAGE, item_id="sword"))
    run(session, TravelToTown())
    return session


class TestQuitting:
    def test_a_retainer_who_fails_quits_with_their_gear_and_hands_their_treasure_to_the_employer(self):
        session = quitting_session()
        lead = session.party.member(LEAD)

        events = run(session, SettleRetainers())

        (check,) = of_type(events, LoyaltyCheckedEvent)
        assert not check.passed
        (given,) = of_type(events, ItemsGivenEvent)
        assert (given.character_id, given.recipient_id) == (MAGE, LEAD)
        (removed,) = of_type(events, MemberRemovedEvent)
        assert (removed.character_id, removed.reason, removed.given_to) == (MAGE, MemberLeaveReason.QUIT, LEAD)
        assert events[-1] == RetainersSettledEvent(character_ids=())
        assert MAGE not in [member.id for member in session.party.members]
        assert session.party.retainers == []
        assert [valuable.name for valuable in lead.inventory.valuables] == ["Garnet"]
        assert any(
            isinstance(item, MagicItemInstance) and item.template_id == "potion_of_healing"
            for item in lead.inventory.items
        )
        assert lead.inventory.carried_item("sword") is None, "the mundane sword leaves with the retainer"

    def test_a_retainer_who_quits_paid_up_costs_no_reputation(self):
        session = quitting_session()
        give(session, LEAD, gp=100)
        events = run(session, SettleRetainers())
        assert of_type(events, ReputationChangedEvent) == []

    def test_a_retainer_who_quits_still_owed_pay_costs_the_employer_a_point_of_reputation(self):
        session = quitting_session(owed_cp=10_000)
        for member in session.party.members:
            if member.id != MAGE:
                member.inventory.purse = CoinPurse()
        events = run(session, SettleRetainers())
        (reputation,) = of_type(events, ReputationChangedEvent)
        assert (reputation.character_id, reputation.reputation, reputation.previous_reputation) == (LEAD, -1, 0)
        assert events.index(reputation) > events.index(of_type(events, MemberRemovedEvent)[0]), "as a deserter's"

    def test_a_quitter_with_nothing_to_hand_over_still_names_who_would_have_taken_it(self):
        # As for a companion who leaves: `given_to` is the recipient, and no `ItemsGivenEvent` comes before it.
        seed = seed_with_loyalty_roll(lambda roll: roll > 2)
        session = session_of(seed=seed)
        hire(session, MAGE, LEAD, wage_cp_per_day=0, loyalty=2)
        delve_and_return(session)
        events = run(session, SettleRetainers())
        (removed,) = of_type(events, MemberRemovedEvent)
        assert (removed.reason, removed.given_to) == (MemberLeaveReason.QUIT, LEAD)
        assert of_type(events, ItemsGivenEvent) == []

    def test_the_players_learn_that_the_retainer_quit_and_nothing_of_the_roll(self):
        session = quitting_session()
        events = run(session, SettleRetainers())
        shown = [player_copy(event) for event in events if event.visibility is Visibility.PLAYER]
        assert "session.member.removed" in [event.code for event in shown]
        for event in shown:
            dumped = event.model_dump()
            assert "loyalty" not in dumped and "roll" not in dumped


# ---------------------------------------------------------------------- dismissal


class TestDismissal:
    def test_a_paid_dismissal_pays_and_lets_the_retainer_go_with_no_reputation_cost(self):
        session = session_of()
        hire(session, MAGE, LEAD, owed_cp=250)
        give(session, LEAD, gp=5)
        give(session, MAGE, gp=1)

        events = run(session, DismissRetainer(member_id=MAGE))

        (paid,) = of_type(events, RetainerPaidEvent)
        assert (paid.paid_cp, paid.owed_cp, paid.payers) == (250, 0, (LEAD,))
        assert of_type(events, ReputationChangedEvent) == []
        (removed,) = of_type(events, MemberRemovedEvent)
        assert (removed.reason, removed.given_to) == (MemberLeaveReason.DISMISSED, LEAD)
        assert purse_cp(session, LEAD) == 5 * GP - 250 + 1 * GP
        assert LOYALTY_STREAM not in session.streams.export_states()

    def test_an_unpaid_dismissal_lowers_the_employer_s_reputation(self):
        session = session_of()
        hire(session, MAGE, LEAD, owed_cp=250)
        give(session, THIEF, gp=1)

        events = run(session, DismissRetainer(member_id=MAGE))

        (paid,) = of_type(events, RetainerPaidEvent)
        assert (paid.paid_cp, paid.owed_cp) == (100, 150)
        (reputation,) = of_type(events, ReputationChangedEvent)
        assert (reputation.character_id, reputation.reputation) == (LEAD, -1)
        assert session.hiring.reputation_of(LEAD) == -1
        assert session.view(Visibility.PLAYER).party[0].reputation == -1

    def test_a_reputation_bottoms_out_at_minus_two(self):
        session = session_of()
        for member in (THIEF, CLERIC, MAGE):
            hire(session, member, LEAD, owed_cp=100)
        for member in (THIEF, CLERIC, MAGE):
            run(session, DismissRetainer(member_id=member))
        assert session.hiring.reputation_of(LEAD) == -2

    def test_an_unsettled_retainer_can_be_dismissed_without_a_check(self):
        session = unsettled_session()
        events = run(session, DismissRetainer(member_id=MAGE))
        assert of_type(events, LoyaltyCheckedEvent) == []
        run(session, EnterDungeon(dungeon_id="delve"))

    def test_the_refusals_cost_nothing_and_the_view_has_them(self):
        session = session_of()
        hire(session, MAGE, LEAD)
        hire(session, CLERIC, LEAD)
        die(session, CLERIC)
        assert_refused(
            session,
            DismissRetainer(member_id="character-0099"),
            "session.command.unknown_member",
            character="character-0099",
        )
        assert_refused(
            session,
            DismissRetainer(member_id=THIEF),
            "town.retainers.not_retainer",
            character=THIEF,
            kind="player_character",
        )
        assert_refused(session, DismissRetainer(member_id=CLERIC), "town.retainers.retainer_dead", character=CLERIC)
        view = session.view(Visibility.PLAYER).town_dismiss_rejections
        assert view[MAGE] == ()
        assert [r.code for r in view[THIEF]] == ["town.retainers.not_retainer"]
        assert [r.code for r in view[CLERIC]] == ["town.retainers.retainer_dead"]

    def test_the_last_member_standing_cannot_be_dismissed(self):
        session = session_of()
        hire(session, MAGE, LEAD)
        for member in (LEAD, THIEF, CLERIC):
            die(session, member)
        assert_refused(session, DismissRetainer(member_id=MAGE), "party.remove.last_standing", character=MAGE)


# ---------------------------------------------------------------------- promotion


class TestPromotion:
    def test_the_retainer_of_a_dead_employer_becomes_a_player_character(self):
        session = unsettled_session(found_gp=100)
        die(session, LEAD)
        assert session.view(Visibility.PLAYER).promote_rejections[MAGE] == ()

        events = run(session, PromoteRetainer(member_id=MAGE))

        assert [event.code for event in events] == ["session.member.kind_changed", "session.member.control_changed"]
        assert session.party.kind_of(MAGE) is MemberKind.PLAYER_CHARACTER
        assert session.party.controller_of(MAGE) == MAGE
        assert session.party.xp_share_pct(MAGE) == 100
        # What was owed goes with the record, and the party can set out again at once.
        assert session.view(Visibility.PLAYER).town_enter_dungeon_rejections == ()

    def test_a_promoted_retainer_takes_full_shares_from_then_on(self):
        session = session_of()
        hire(session, MAGE, LEAD, wage_cp_per_day=0)
        hire(session, CLERIC, LEAD, wage_cp_per_day=0)
        die(session, LEAD)
        run(session, PromoteRetainer(member_id=MAGE))
        (share,) = of_type(delve_and_return(session, found_gp=250, finder=THIEF), TreasureShareDueEvent)
        assert (share.character_id, share.total_shares) == (CLERIC, 250)

    def test_a_promotion_is_legal_while_exploring(self):
        session = session_of()
        hire(session)
        run(session, EnterDungeon(dungeon_id="delve"))
        die(session, LEAD)
        run(session, PromoteRetainer(member_id=MAGE))

    def test_the_refusals_cost_nothing(self):
        session = session_of()
        hire(session, MAGE, LEAD)
        petrify(session, CLERIC)
        hire(session, CLERIC, THIEF, deserting=True)
        assert_refused(
            session,
            PromoteRetainer(member_id=LEAD),
            "party.promote.not_retainer",
            character=LEAD,
            kind="player_character",
        )
        assert_refused(
            session, PromoteRetainer(member_id=MAGE), "party.promote.employer_living", character=MAGE, employer=LEAD
        )
        die(session, THIEF)
        assert_refused(session, PromoteRetainer(member_id=CLERIC), "party.promote.deserting", character=CLERIC)
        assert_refused(
            session,
            PromoteRetainer(member_id="character-0099"),
            "session.command.unknown_member",
            character="character-0099",
        )

    def test_a_dead_retainer_becomes_a_dead_player_character(self):
        session = session_of()
        hire(session)
        die(session, LEAD)
        die(session, MAGE)
        assert session.view(Visibility.PLAYER).promote_rejections[MAGE] == ()
        run(session, PromoteRetainer(member_id=MAGE))
        assert session.party.kind_of(MAGE) is MemberKind.PLAYER_CHARACTER
        assert MAGE in session.death_records

    def test_a_referee_makes_any_retainer_a_player_character(self):
        session = session_of()
        hire(session, MAGE, LEAD)
        run(session, MakePlayerCharacter(member_id=MAGE))
        assert session.party.kind_of(MAGE) is MemberKind.PLAYER_CHARACTER


# ---------------------------------------------------------------------- leaving with the employer


def test_retainers_removed_with_their_employer_cost_no_reputation():
    session = session_of()
    hire(session, MAGE, LEAD, owed_cp=500)
    events = run(session, RemoveMember(character_id=LEAD))
    assert of_type(events, ReputationChangedEvent) == []
    assert [event.reason for event in of_type(events, MemberRemovedEvent)] == [MemberLeaveReason.REMOVED] * 2


# ---------------------------------------------------------------------- a whole scenario


def _hire_by_offer() -> tuple[GameSession, str]:
    """A session whose first search finds someone who accepts a generous offer from the fighter."""
    for seed in range(500):
        session = session_of(seed=seed)
        give(session, LEAD, gp=40)
        run(session, SeekRetainers())
        applicants = session.hiring.applicants
        if not applicants:
            continue
        result = session.execute(
            OfferRetainer(character_id=LEAD, applicant_id=applicants[0].id, wage_cp_per_day=200, treasure_share_pct=100)
        )
        if result.accepted and session.party.retainers:
            return session, session.party.retainers[0].member_id
    raise AssertionError("no seed under 500 hires")


def scenario() -> tuple[GameSession, list]:
    """Hire by offer, delve and find treasure, spend a day, return, settle with a bonus. Returns the commands."""
    session, hired = _hire_by_offer()
    commands = [
        EnterDungeon(dungeon_id="delve"),
        GrantCoins(character_id=THIEF, coins=Coins(gp=300)),
        AdvanceTime(n=1, unit=TimeUnit.DAY),
        TravelToTown(),
        SettleRetainers(bonuses=(RetainerBonus(member_id=hired, bonus_cp=1_000),)),
        AdvanceTime(n=2, unit=TimeUnit.DAY),
    ]
    return session, commands


class TestAWholeScenario:
    def test_save_and_load_at_every_command_boundary_carries_on_identically(self):
        session, commands = scenario()
        for command in commands:
            copy = load_game(json.loads(json.dumps(save_game(session))))
            assert session_state(copy) == session_state(session)
            ours, theirs = session.execute(command), copy.execute(command)
            assert ours.accepted, ours.rejections
            assert [event.model_dump() for event in theirs.events] == [event.model_dump() for event in ours.events]
            assert session_state(copy) == session_state(session)

    def test_the_command_log_replays_the_game(self):
        session, commands = scenario()
        for command in commands:
            run(session, command)
        replayed = replay_game(
            session.master_seed,
            party_to_document(build_party().members),
            build_adventure(wandering_chance=0),
            Ruleset(),
            [json.loads(command.model_dump_json()) for command in session.command_log],
        )
        assert session_state(replayed, include_event_log=False) == session_state(session, include_event_log=False)

    def test_no_player_view_or_player_copy_carries_a_loyalty_score_or_roll(self):
        session, commands = scenario()
        for command in commands:
            run(session, command)
            view = build_player_view(session).model_dump(mode="json")
            assert not says_loyalty(json.dumps(view))
        for event in session.event_log:
            if event.visibility is not Visibility.PLAYER:
                assert isinstance(event, LoyaltyCheckedEvent | LoyaltyChangedEvent) or "loyalty" not in event.code
                continue
            dumped = player_copy(event).model_dump()
            assert "loyalty" not in dumped and "roll" not in dumped
        assert any(isinstance(event, LoyaltyCheckedEvent) for event in session.event_log)

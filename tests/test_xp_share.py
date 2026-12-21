"""Tests for the share of experience a retainer and a companion keep.

The contract these tests state:

- Both award functions divide a pool evenly over the living members, whatever their kind. A player character keeps
  the whole share. A retainer or a companion keeps `xp_share_pct` percent of it, rounded down, and the rest is lost.
- The class's experience adjustment applies after the share.
- A referee's `AwardXP` is reduced the same way.
- `AdventureXpAwardEvent.share` is the even share, as before. Each `XpAwardedEvent` states the award before the
  share in `award` and the percentage in `xp_share_pct`, which the serialized event leaves out at 100.
- An award to a party with no records is what it always was, draw for draw and byte for byte.
"""

import pytest

from crawl_fixtures import STOCK_ROSTER, build_adventure, build_party
from osrlib.core.abilities import AbilityScore
from osrlib.core.effects import ActiveCondition, Condition
from osrlib.core.items import Coins
from osrlib.core.ruleset import Ruleset, XpAwardTiming
from osrlib.crawl.commands import AwardXP, EnterDungeon, GrantCoins, SetRetainer, TravelToTown
from osrlib.crawl.events import (
    AdventureXpAwardEvent,
    CharacterLeveledUpEvent,
    XpAwardedEvent,
    parse_any_event,
    player_copy,
)
from osrlib.crawl.party import CompanionRecord
from osrlib.crawl.session import DefeatedMonsterRecord, GameSession
from osrlib.messages import format_message
from test_add_member import SEED, enter, frozen_state, new_session, stream_states
from test_member_control import records_session
from test_party_records import CLERIC, LEAD, MAGE, THIEF, party_with, retainer


def defeat(session: GameSession, xp: int) -> None:
    """Record one defeated monster worth `xp`, which the return to town pays out."""
    session.defeated_monsters.append(
        DefeatedMonsterRecord(monster_id="monster-0001", template_id="goblin", outcome="slain", xp=xp)
    )


def awards(events) -> dict[str, XpAwardedEvent]:
    return {event.character_id: event for event in events if isinstance(event, XpAwardedEvent)}


def xp_of(session: GameSession) -> dict[str, int]:
    return {member.id: member.xp for member in session.party.members}


# ---------------------------------------------------------------------- the award for an adventure


class TestTheAdventureAward:
    def test_a_retainer_keeps_half_a_share_and_the_rest_is_lost(self):
        # The SRD's Retainers page: "XP they receive is penalised by –50%".
        session = new_session()
        session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD))
        enter(session)
        defeat(session, 400)

        result = session.execute(TravelToTown())

        (pool,) = [event for event in result.events if isinstance(event, AdventureXpAwardEvent)]
        assert (pool.monster_xp, pool.share, pool.survivors) == (400, 100, (LEAD, THIEF, CLERIC, MAGE))
        shares = awards(result.events)
        assert {member_id: event.award for member_id, event in shares.items()} == dict.fromkeys(
            (LEAD, THIEF, CLERIC, MAGE), 100
        )
        assert {member_id: event.xp_share_pct for member_id, event in shares.items()} == {
            LEAD: 100,
            THIEF: 100,
            CLERIC: 100,
            MAGE: 50,
        }
        # The cleric's WIS 13 earns +5%. The retainer's lost 50 goes to nobody.
        assert xp_of(session) == {LEAD: 100, THIEF: 100, CLERIC: 105, MAGE: 50}

    def test_a_retainer_counts_as_a_survivor_so_every_share_is_smaller(self):
        with_retainer = new_session()
        with_retainer.execute(SetRetainer(member_id=MAGE, employer_id=LEAD))
        without = GameSession.new(build_party(STOCK_ROSTER[:3]), build_adventure(wandering_chance=0), seed=SEED)
        for session in (with_retainer, without):
            enter(session)
            defeat(session, 1200)
            session.execute(TravelToTown())
        assert with_retainer.member(LEAD).xp == 300
        assert without.member(LEAD).xp == 400

    def test_the_share_applies_before_the_class_s_adjustment(self):
        # The cleric's WIS 13 earns +5%. Half of 101 is 50, and 50 with +5% is 52. The other order would give
        # 101 with +5%, 106, and half of that, 53.
        session = new_session()
        session.execute(SetRetainer(member_id=CLERIC, employer_id=LEAD))
        enter(session)
        defeat(session, 404)

        result = session.execute(TravelToTown())

        cleric = awards(result.events)[CLERIC]
        assert (cleric.award, cleric.xp_share_pct, cleric.modified_award, cleric.gained) == (101, 50, 52, 52)
        assert session.member(CLERIC).xp == 52

    def test_the_share_rounds_down(self):
        session = new_session()
        session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD, xp_share_pct=33))
        enter(session)
        defeat(session, 40)

        session.execute(TravelToTown())

        assert session.member(MAGE).xp == 3  # 33% of 10 is 3.3

    @pytest.mark.parametrize("pct, kept", [(0, 0), (25, 25), (100, 100)])
    def test_a_retainer_s_own_percentage_decides_what_they_keep(self, pct, kept):
        session = new_session()
        session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD, xp_share_pct=pct))
        enter(session)
        defeat(session, 400)

        result = session.execute(TravelToTown())

        mage = awards(result.events)[MAGE]
        assert (mage.award, mage.xp_share_pct, mage.modified_award) == (100, pct, kept)
        assert session.member(MAGE).xp == kept

    def test_treasure_experience_is_shared_the_same_way(self):
        session = new_session()
        session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD))
        enter(session)
        session.execute(GrantCoins(character_id=MAGE, coins=Coins(gp=800)))

        result = session.execute(TravelToTown())

        (pool,) = [event for event in result.events if isinstance(event, AdventureXpAwardEvent)]
        assert (pool.treasure_xp, pool.share) == (800, 200)
        assert xp_of(session) == {LEAD: 200, THIEF: 200, CLERIC: 210, MAGE: 100}

    def test_a_dead_retainer_takes_no_share_and_makes_no_share_smaller(self):
        session = new_session()
        session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD))
        enter(session)
        mage = session.member(MAGE)
        mage.current_hp = 0
        mage.conditions = (ActiveCondition(condition=Condition.DEAD, effect_id=None),)
        defeat(session, 300)

        result = session.execute(TravelToTown())

        (pool,) = [event for event in result.events if isinstance(event, AdventureXpAwardEvent)]
        assert (pool.share, pool.survivors) == (100, (LEAD, THIEF, CLERIC))
        assert MAGE not in awards(result.events)
        assert mage.xp == 0

    def test_a_reduced_share_can_still_raise_a_level(self):
        # A thief reaches level 2 at 1,200 XP.
        session = new_session()
        session.execute(SetRetainer(member_id=THIEF, employer_id=LEAD))
        enter(session)
        defeat(session, 9600)

        result = session.execute(TravelToTown())

        events = list(result.events)
        award = awards(events)[THIEF]
        assert (award.award, award.xp_share_pct, award.modified_award, award.level_after) == (2400, 50, 1200, 2)
        following = events[events.index(award) + 1]
        assert isinstance(following, CharacterLeveledUpEvent) and following.character_id == THIEF

    def test_an_award_event_is_reported_even_when_the_member_keeps_nothing(self):
        session = new_session()
        session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD, xp_share_pct=0))
        enter(session)
        defeat(session, 4)

        result = session.execute(TravelToTown())

        mage = awards(result.events)[MAGE]
        assert (mage.award, mage.xp_share_pct, mage.modified_award, mage.gained) == (1, 0, 0, 0)


# ---------------------------------------------------------------------- a companion


class TestACompanion:
    def session(self, **record) -> GameSession:
        return records_session(companions=[CompanionRecord(member_id=MAGE, **record)])

    def test_a_companion_keeps_half_a_share_by_default(self):
        session = self.session()
        enter(session)
        defeat(session, 400)

        result = session.execute(TravelToTown())

        mage = awards(result.events)[MAGE]
        assert (mage.award, mage.xp_share_pct, mage.modified_award) == (100, 50, 50)
        assert xp_of(session) == {LEAD: 100, THIEF: 100, CLERIC: 105, MAGE: 50}

    def test_a_companion_s_record_can_set_another_share(self):
        session = self.session(xp_share_pct=75, controller_id=LEAD)
        enter(session)
        defeat(session, 400)
        session.execute(TravelToTown())
        assert session.member(MAGE).xp == 75

    def test_the_ruleset_s_retainer_share_doesn_t_change_a_companion_s(self):
        party = party_with(companions=[CompanionRecord(member_id=MAGE)])
        session = GameSession.new(
            party, build_adventure(wandering_chance=0), seed=SEED, ruleset=Ruleset(retainer_xp_pct=100)
        )
        session.execute(AwardXP(character_id=MAGE, amount=100))
        assert session.member(MAGE).xp == 50


# ---------------------------------------------------------------------- every other award


class TestEveryOtherAward:
    def test_an_immediate_award_is_shared_the_same_way(self):
        session = GameSession.new(
            build_party(),
            build_adventure(wandering_chance=0),
            seed=SEED,
            ruleset=Ruleset(xp_award_timing=XpAwardTiming.IMMEDIATE),
        )
        session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD))
        session.execute(EnterDungeon(dungeon_id="delve"))

        events = session.award_immediate_xp(400)

        shares = awards(events)
        assert {member_id: event.award for member_id, event in shares.items()} == dict.fromkeys(
            (LEAD, THIEF, CLERIC, MAGE), 100
        )
        assert shares[MAGE].xp_share_pct == 50
        assert xp_of(session) == {LEAD: 100, THIEF: 100, CLERIC: 105, MAGE: 50}

    def test_a_referee_s_award_to_a_retainer_is_reduced(self):
        session = new_session()
        session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD))

        result = session.execute(AwardXP(character_id=MAGE, amount=101))

        (award,) = result.events
        assert (award.award, award.xp_share_pct, award.modified_award, award.gained) == (101, 50, 50, 50)
        assert session.member(MAGE).xp == 50

    def test_a_referee_s_award_to_a_player_character_is_whole(self):
        session = new_session()
        session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD))

        result = session.execute(AwardXP(character_id=LEAD, amount=101))

        (award,) = result.events
        assert (award.award, award.xp_share_pct, award.modified_award) == (101, 100, 101)

    def test_a_retainer_given_a_full_share_keeps_it_all(self):
        session = GameSession.new(
            build_party(), build_adventure(wandering_chance=0), seed=SEED, ruleset=Ruleset(retainer_xp_pct=100)
        )
        session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD))
        session.execute(AwardXP(character_id=MAGE, amount=101))
        assert session.member(MAGE).xp == 101

    def test_the_ruleset_doesn_t_change_a_retainer_already_in_the_party(self):
        session = records_session(retainers=[retainer(MAGE, LEAD, xp_share_pct=20)])
        session.execute(AwardXP(character_id=MAGE, amount=100))
        assert session.member(MAGE).xp == 20


# ---------------------------------------------------------------------- the event, and games with no records


class TestTheEvent:
    def test_a_full_share_serializes_without_the_percentage(self):
        event = XpAwardedEvent(character_id=LEAD, award=100, modified_award=100, level_after=1)
        dumped = event.model_dump(mode="json")
        assert "xp_share_pct" not in dumped
        assert list(dumped) == [
            "code",
            "visibility",
            "event_type",
            "character_id",
            "award",
            "modified_award",
            "level_after",
            "gained",
            "clamped",
        ]
        assert parse_any_event(dumped) == event

    def test_a_reduced_share_serializes_with_the_percentage(self):
        event = XpAwardedEvent(character_id=MAGE, award=100, modified_award=50, level_after=1, xp_share_pct=50)
        dumped = event.model_dump(mode="json")
        assert dumped["xp_share_pct"] == 50
        assert parse_any_event(dumped) == event
        assert player_copy(event) == event

    def test_an_event_recorded_before_the_field_existed_reads_as_a_full_share(self):
        recorded = {
            "event_type": "xp_awarded",
            "code": "session.xp.awarded",
            "visibility": "player",
            "character_id": LEAD,
            "award": 100,
            "modified_award": 110,
            "level_after": 1,
            "gained": 110,
            "clamped": False,
        }
        event = parse_any_event(recorded)
        assert isinstance(event, XpAwardedEvent)
        assert event.xp_share_pct == 100
        assert event.model_dump(mode="json") == recorded

    def test_the_schema_still_describes_the_field(self):
        for mode in ("validation", "serialization"):
            schema = XpAwardedEvent.model_json_schema(mode=mode)
            assert schema["properties"]["xp_share_pct"]["default"] == 100
            assert "xp_share_pct" not in schema["required"]

    def test_the_message_names_the_share_only_when_it_is_reduced(self):
        whole = XpAwardedEvent(character_id=LEAD, award=100, modified_award=100, level_after=1, gained=100)
        half = XpAwardedEvent(
            character_id=MAGE, award=100, modified_award=50, level_after=1, gained=50, xp_share_pct=50
        )
        assert format_message(whole) == f"{LEAD} gains 100 XP (base 100), now level 1."
        assert format_message(half) == f"{MAGE} gains 50 XP (base 100, 50% share), now level 1."


class TestAGameWithNoRecords:
    def test_an_award_with_no_records_draws_and_reports_what_a_full_share_retainer_s_game_does(self):
        # A record that keeps 100% changes nothing about an award, so the two games match draw for draw.
        plain = new_session()
        with_record = new_session()
        with_record.execute(SetRetainer(member_id=THIEF, employer_id=LEAD, xp_share_pct=100))
        results = []
        for session in (plain, with_record):
            enter(session)
            defeat(session, 9600)
            results.append(session.execute(TravelToTown()))

        assert [event.model_dump(mode="json") for event in results[0].events] == [
            event.model_dump(mode="json") for event in results[1].events
        ]
        assert stream_states(plain) == stream_states(with_record)
        assert plain.member(THIEF).level == 2

    def test_reading_a_share_changes_nothing(self):
        session = records_session(retainers=[retainer(MAGE, LEAD)])
        state = frozen_state(session)
        assert session.party.xp_share_pct(MAGE) == 50
        assert frozen_state(session) == state

    def test_a_member_s_share_of_an_unknown_id_is_refused(self):
        with pytest.raises(ValueError):
            new_session().party.xp_share_pct("character-0099")


def test_the_stock_cleric_earns_five_percent_more():
    # The arithmetic above relies on it: WIS 13 is the cleric's prime requisite at +5%.
    cleric = build_party().members[2]
    assert cleric.class_id == "cleric" and cleric.scores[AbilityScore.WIS] == 13

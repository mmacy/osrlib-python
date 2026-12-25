"""What each member brought on a delve, and what their departure takes off the treasure snapshot.

The SRD's Awarding XP page (`srd/Awarding_XP.md`) awards experience for "Treasure that PCs bring back from an
adventure". The session keeps what each member brought in `GameSession.treasure_baselines_cp`: everyone's
valuation when the party enters the dungeon, and a joiner's valuation as they join. A member who leaves, for any
reason, takes off the snapshot the smaller of what they carry then and what they brought. So coin a member brought
changes nobody's award, and treasure found during the delve that leaves with a member earns nothing. These tests
hold that rule to issues #857 and #862 and the comments on #857, to every way a member leaves, to saves, and to a
save that osrlib 2.34.0 wrote during a delve, before the session recorded baselines.
"""

import json
from pathlib import Path

import pytest

from companion_fixtures import FIRST_JOINED, with_people
from crawl_fixtures import build_adventure, build_party
from osrlib.core.events import Visibility
from osrlib.core.items import Coins, ValuableInstance
from osrlib.crawl import _peril
from osrlib.crawl.adventure import CharacterSpec
from osrlib.crawl.commands import (
    AddMember,
    CheckLoyalty,
    EnterDungeon,
    GiveItems,
    GrantControl,
    JoinParty,
    LeaveParty,
    MakePlayerCharacter,
    RemoveMember,
    SetRetainer,
    TravelToTown,
)
from osrlib.crawl.events import AdventureXpAwardEvent
from osrlib.crawl.party import MemberLeaveReason, _drop_record
from osrlib.crawl.session import GameSession, _join_party, _remove_one_member
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, save_game, session_state
from test_add_member import NEW, enter, new_session, recruit
from test_companion_sheet_leaks import STRONG, companion_session
from test_desertion import come_home, delving, desert, gold, hire
from test_party_records import CLERIC, LEAD, MAGE, THIEF

OVER_SNAPSHOT_SAVE = Path(__file__).parent / "saves" / "retainer_over_snapshot_2.34.0.json"
"""The save osrlib 2.34.0 wrote of the second comment's session on #857, after the removal.

The magic-user, a retainer, brought 5 gp, so their record holds 500 cp. The third member found 3 gp and was removed
with it, and 2.34.0 took the 3 gp off the snapshot, which is 200 cp: less than the record."""

OLD_DELVE_SAVE = Path(__file__).parent / "saves" / "delve_with_found_treasure_2.34.0.json"
"""A save osrlib 2.34.0 wrote during a delve, with no baselines but the retainer's record.

The magic-user is a retainer of the fighter. The thief brought 50 gp and the magic-user 20 gp, so the snapshot is
7,000 cp. In the dungeon the thief found 300 gp, the magic-user 100 gp, and the fighter 40 gp, so the party carries
51,000 cp. The magic-user's record holds the baseline 2,000 cp."""


def reloaded(session: GameSession) -> GameSession:
    return load_game(json.loads(json.dumps(save_game(session))))


def baselines_hold(session: GameSession) -> None:
    """The invariants the baselines keep in a game with no companion the referee controls.

    With no delve under way there are none. During one, every member has one, and together they come to no more
    than the snapshot, which therefore never goes below zero.
    """
    snapshot = session.treasure_snapshot_cp
    if snapshot is None:
        assert session.treasure_baselines_cp == {}
        return
    assert set(session.treasure_baselines_cp) == {member.id for member in session.party.members}
    assert 0 <= sum(session.treasure_baselines_cp.values()) <= snapshot
    for record in session.party.retainers:
        assert record.treasure_baseline_cp == session.treasure_baselines_cp[record.member_id]


# ---------------------------------------------------------------------- the issues


class TestTheIssues:
    def test_857_treasure_a_removed_member_takes_with_them_earns_nothing(self):
        session = new_session()
        enter(session)
        assert session.treasure_snapshot_cp == 0
        gold(session, MAGE, 500)

        assert session.execute(RemoveMember(character_id=MAGE)).accepted

        assert session.treasure_snapshot_cp == 0 == session.party_valuation_cp()
        assert session.view(Visibility.REFEREE).treasure_snapshot_cp == 0
        home = session.execute(TravelToTown())
        assert [event.treasure_xp for event in home.events if isinstance(event, AdventureXpAwardEvent)] == []

    @pytest.mark.parametrize("deserts", [False, True])
    def test_857_a_removal_never_lets_a_desertion_change_the_award(self, deserts):
        # The first comment on #857: the removal used to take the thief's found 100 gp off a snapshot of 0, and
        # the deserter's clamp then raised it again, so the desertion changed the award.
        session = delving()
        gold(session, THIEF, 100)
        assert session.execute(RemoveMember(character_id=THIEF)).accepted
        assert session.treasure_snapshot_cp == 0
        gold(session, LEAD, 50)
        if deserts:
            desert(session)

        assert session.treasure_snapshot_cp == 0
        assert come_home(session) == 50

    @pytest.mark.parametrize("deserts", [False, True])
    def test_857_a_deserter_who_leaves_with_their_own_coin_changes_no_award(self, deserts):
        # The second comment on #857, on the session it states: the retainer brings 5 gp, the third member finds
        # 3 gp and is removed with it, and the retainer may then desert with only the 5 gp they brought.
        session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=1)
        assert session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD, wage_cp_per_day=0)).accepted
        gold(session, MAGE, 5)
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        assert session.treasure_snapshot_cp == 500
        gold(session, CLERIC, 3)
        assert session.execute(RemoveMember(character_id=CLERIC)).accepted
        assert session.treasure_snapshot_cp == 500, "the 3 gp were found, and left with the member"
        if deserts:
            assert session.execute(SetRetainer(member_id=MAGE, deserting=True)).accepted

        assert session.treasure_snapshot_cp == (0 if deserts else 500)
        assert come_home(session) == 0

    def test_862_a_member_made_a_retainer_mid_delve_takes_off_only_what_they_brought(self):
        session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=1)
        gold(session, CLERIC, 5)
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        gold(session, MAGE, 10)
        assert session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD, wage_cp_per_day=0)).accepted
        assert session.party.retainer_record(MAGE).treasure_baseline_cp == 0
        assert session.treasure_snapshot_cp == 500

        assert session.execute(SetRetainer(member_id=MAGE, deserting=True)).accepted

        assert session.treasure_snapshot_cp == 500, "the deserter found the 10 gp they took"
        assert come_home(session) == 0

    def test_862_a_joiner_who_brought_gems_takes_them_off_the_snapshot_they_raised(self):
        session = delving()
        joiner = recruit(gp=40)
        joiner.inventory.valuables.append(ValuableInstance(instance_id="valuable-9001", kind="gem", value_gp=60))

        _join_party(session, joiner)

        assert session.treasure_snapshot_cp == 10_000, "the snapshot holds the gem as well as the coin"
        assert session.treasure_baselines_cp[NEW] == 10_000
        gold(session, LEAD, 100)
        hire(session, NEW)
        assert session.party.retainer_record(NEW).treasure_baseline_cp == 10_000

        desert(session, NEW)

        assert session.treasure_snapshot_cp == 0
        assert come_home(session) == 100


# ---------------------------------------------------------------------- the rule


class TestTheBaselines:
    def test_entering_the_dungeon_records_every_member(self):
        session = new_session()
        gold(session, THIEF, 25)
        session.member(CLERIC).inventory.valuables.append(
            ValuableInstance(instance_id="valuable-9001", kind="gem", value_gp=50)
        )
        assert session.treasure_baselines_cp == {}

        enter(session)

        assert session.treasure_baselines_cp == {LEAD: 0, THIEF: 2_500, CLERIC: 5_000, MAGE: 0}
        assert session.view(Visibility.REFEREE).treasure_baselines_cp == session.treasure_baselines_cp
        baselines_hold(session)

    def test_found_treasure_doesn_t_change_a_baseline_and_the_return_clears_them(self):
        session = new_session()
        gold(session, THIEF, 25)
        enter(session)
        gold(session, THIEF, 300)
        assert session.treasure_baselines_cp[THIEF] == 2_500

        come_home(session)

        assert session.treasure_baselines_cp == {}
        assert "treasure_baselines_cp" not in session.view(Visibility.REFEREE).model_dump(mode="json")

    def test_a_member_who_joins_mid_delve_brings_what_they_carry(self):
        session = new_session()
        enter(session)

        assert session.execute(AddMember(character=recruit(gp=40))).accepted

        assert session.treasure_snapshot_cp == 4_000
        assert session.treasure_baselines_cp[NEW] == 4_000
        baselines_hold(session)

    def test_a_retainer_made_a_player_character_keeps_their_baseline(self):
        session = delving(brought_gp=25)
        gold(session, MAGE, 300)
        assert session.execute(MakePlayerCharacter(member_id=MAGE)).accepted
        assert session.treasure_baselines_cp[MAGE] == 2_500

        assert session.execute(RemoveMember(character_id=MAGE)).accepted

        assert session.treasure_snapshot_cp == 0
        assert come_home(session) == 0

    def test_a_wage_from_any_member_s_purse_lowers_their_baseline(self):
        session = new_session()
        gold(session, THIEF, 25)
        enter(session)
        _peril._lower_treasure_baseline(session, THIEF, 1_000)
        assert session.treasure_baselines_cp[THIEF] == 1_500
        _peril._lower_treasure_baseline(session, THIEF, 9_999)
        assert session.treasure_baselines_cp[THIEF] == 0

    def test_coin_a_member_brought_and_handed_to_one_who_leaves_with_it_changes_no_award(self):
        session = new_session()
        gold(session, LEAD, 100)
        enter(session)
        assert session.execute(GiveItems(character_id=LEAD, recipient_id=THIEF, coins=Coins(gp=100))).accepted
        assert session.treasure_baselines_cp == {LEAD: 0, THIEF: 10_000, CLERIC: 0, MAGE: 0}

        assert session.execute(RemoveMember(character_id=THIEF)).accepted

        assert session.treasure_snapshot_cp == 0
        gold(session, CLERIC, 150)
        assert come_home(session) == 150

    def test_brought_value_moves_first_and_found_treasure_moves_after_it(self):
        # The fighter brought 100 gp, then found 60 gp and a 30 gp gem. Of the 100 gp and the gem they hand over, the
        # first 100 gp of value is what they brought. They then leave with the 60 gp they found, which earns nothing,
        # and the gem is the only treasure the party brings back.
        session = new_session()
        gold(session, LEAD, 100)
        enter(session)
        gold(session, LEAD, 60)
        gem = ValuableInstance(instance_id="valuable-9001", kind="gem", value_gp=30)
        session.member(LEAD).inventory.valuables.append(gem)
        give = GiveItems(character_id=LEAD, recipient_id=THIEF, item_ids=(gem.instance_id,), coins=Coins(gp=100))
        assert session.execute(give).accepted
        assert (session.treasure_baselines_cp[LEAD], session.treasure_baselines_cp[THIEF]) == (0, 10_000)
        baselines_hold(session)

        assert session.execute(RemoveMember(character_id=LEAD)).accepted

        assert session.treasure_snapshot_cp == 10_000
        assert come_home(session) == 30

    def test_a_hand_over_on_removal_moves_what_the_member_brought(self):
        session = delving(brought_gp=20)
        gold(session, MAGE, 300)
        assert session.execute(RemoveMember(character_id=MAGE, give_to=THIEF)).accepted
        assert session.treasure_baselines_cp[THIEF] == 2_000

        assert session.execute(RemoveMember(character_id=THIEF)).accepted

        assert session.treasure_snapshot_cp == 0
        assert come_home(session) == 0, "the 300 gp the retainer found left the game with the thief"

    def test_a_save_after_transfers_restores_every_entry(self):
        session = new_session()
        gold(session, LEAD, 100)
        gold(session, THIEF, 40)
        enter(session)
        assert session.execute(GiveItems(character_id=LEAD, recipient_id=CLERIC, coins=Coins(gp=70))).accepted
        assert (
            save_game(session)["payload"]["party_state"]["expedition"]["treasure_baselines_cp"]
            == session.treasure_baselines_cp
        )
        gold(session, MAGE, 25)
        assert session.execute(GiveItems(character_id=MAGE, recipient_id=LEAD, coins=Coins(gp=25))).accepted
        assert session.execute(GiveItems(character_id=THIEF, recipient_id=MAGE, coins=Coins(gp=40))).accepted

        loaded = reloaded(session)

        assert loaded.treasure_baselines_cp == session.treasure_baselines_cp
        assert session_state(loaded) == session_state(session)


class TestEveryWayOfLeaving:
    """Every departure takes the smaller of what's carried and what was brought off the snapshot."""

    def found_and_brought(self) -> GameSession:
        """A delve in which the magic-user, a retainer, brought 20 gp and found 300 gp, and the fighter found 40 gp."""
        session = delving(brought_gp=20)
        gold(session, MAGE, 300)
        gold(session, LEAD, 40)
        return session

    def test_removed_without_give_to(self):
        session = self.found_and_brought()
        assert session.execute(RemoveMember(character_id=MAGE)).accepted
        assert session.treasure_snapshot_cp == 0
        assert come_home(session) == 40

    def test_removed_with_give_to(self):
        session = self.found_and_brought()
        assert session.execute(RemoveMember(character_id=MAGE, give_to=THIEF)).accepted
        assert session.treasure_snapshot_cp == 2_000, "nothing left the party"
        assert come_home(session) == 340

    def test_removed_with_the_employer(self):
        session = self.found_and_brought()
        gold(session, THIEF, 10)
        assert session.execute(RemoveMember(character_id=LEAD)).accepted
        assert MAGE not in [member.id for member in session.party.members]
        assert session.treasure_snapshot_cp == 0
        assert come_home(session) == 10

    def test_deserted(self):
        session = self.found_and_brought()
        desert(session)
        assert session.treasure_snapshot_cp == 0
        assert come_home(session) == 40

    @pytest.mark.parametrize(
        "reason", [MemberLeaveReason.QUIT, MemberLeaveReason.DISMISSED, MemberLeaveReason.LEFT], ids=str
    )
    @pytest.mark.parametrize("hands_over", [True, False], ids=["handing over", "a statue"])
    def test_the_reasons_town_and_the_adventure_give(self, reason, hands_over):
        # A retainer quits or is dismissed only in town and a companion leaves with `LeaveParty`, so the departure
        # runs here mid-delve to hold the same rule for each reason: a hand-over moves no value out of the party,
        # and a member who keeps their pack takes off only what they brought.
        session = self.found_and_brought()
        member = session.member(MAGE)
        _drop_record(session.party, MAGE)

        _remove_one_member(
            session, member, session.member(THIEF) if hands_over else None, removed_with=None, reason=reason
        )

        assert session.treasure_snapshot_cp == (2_000 if hands_over else 0)
        assert MAGE not in session.treasure_baselines_cp
        assert come_home(session) == (340 if hands_over else 40)

    def test_a_companion_who_joins_and_leaves_mid_delve(self):
        guide = CharacterSpec(id="guide", name="Brenna", class_id="fighter")
        session = GameSession.new(build_party(), with_people(build_adventure(wandering_chance=0), guide), seed=1)
        enter(session)
        assert session.execute(JoinParty(character_ref="guide")).accepted
        guide_id = session.joined_characters["guide"]
        # A player controls the guide, so the 70 gp are treasure the party saw found.
        assert session.execute(GrantControl(member_id=guide_id, character_id=LEAD)).accepted
        gold(session, guide_id, 70)

        assert session.execute(LeaveParty(character_ref="guide")).accepted

        assert session.treasure_snapshot_cp == 0
        assert come_home(session) == 70, "the companion handed the 70 gp they found to the party"

    def test_a_referee_s_grant_to_a_hidden_companion_leaves_with_them_and_changes_no_award(self):
        session = companion_session(STRONG)
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        gold(session, THIEF, 100)
        before = session.treasure_baselines_cp[FIRST_JOINED]
        gold(session, FIRST_JOINED, 400)
        assert session.treasure_baselines_cp[FIRST_JOINED] == before + 40_000

        assert session.execute(RemoveMember(character_id=FIRST_JOINED)).accepted

        assert come_home(session) == 100


# ---------------------------------------------------------------------- saves


class TestSaves:
    def test_a_save_in_town_has_no_baselines(self):
        session = new_session()
        assert save_game(session)["payload"]["party_state"]["expedition"] is None

    def test_a_save_mid_delve_records_every_baseline_even_before_any_find(self):
        session = new_session()
        gold(session, THIEF, 25)
        enter(session)
        assert (
            save_game(session)["payload"]["party_state"]["expedition"]["treasure_baselines_cp"]
            == session.treasure_baselines_cp
        )
        assert reloaded(session).treasure_baselines_cp == session.treasure_baselines_cp

    def test_a_save_mid_delve_keeps_the_baselines_a_load_can_t_work_out(self):
        session = delving(brought_gp=20)
        gold(session, THIEF, 25)
        assert session.execute(AddMember(character=recruit(gp=40))).accepted
        gold(session, NEW, 300)

        saved = json.loads(json.dumps(save_game(session)))["payload"]
        loaded = reloaded(session)

        baselines = saved["party_state"]["expedition"]["treasure_baselines_cp"]
        assert baselines == session.treasure_baselines_cp
        assert baselines[THIEF] == 0 and baselines[NEW] == 4_000
        assert loaded.treasure_baselines_cp == session.treasure_baselines_cp
        assert session_state(loaded) == session_state(session)
        for copy in (session, loaded):
            assert copy.execute(RemoveMember(character_id=NEW)).accepted
            assert copy.execute(RemoveMember(character_id=THIEF)).accepted
        assert come_home(loaded) == come_home(session) == 0

    def test_a_save_with_baselines_and_no_snapshot_doesn_t_load(self):
        session = new_session()
        enter(session)
        document = json.loads(json.dumps(save_game(session)))
        trip = document["payload"]["party_state"]["expedition"]
        trip["treasure_snapshot_cp"] = None
        trip["treasure_baselines_cp"][LEAD] = 100
        with pytest.raises(ContentValidationError, match="treasure_baselines_cp is set with no treasure_snapshot_cp"):
            load_game(document)

    def test_a_save_with_a_baseline_for_nobody_doesn_t_load(self):
        session = new_session()
        enter(session)
        document = json.loads(json.dumps(save_game(session)))
        document["payload"]["party_state"]["expedition"]["treasure_baselines_cp"]["character-0099"] = 100
        with pytest.raises(ContentValidationError, match="character-0099"):
            load_game(document)


class TestASaveFrom2_34_0:
    def document(self) -> dict:
        return json.loads(OLD_DELVE_SAVE.read_text(encoding="utf-8"))

    def test_the_fixture_is_a_2_34_0_save_mid_delve_with_no_baselines(self):
        document = self.document()
        assert document["engine_version"] == "2.34.0"
        assert document["schema_version"] == 5
        payload = document["payload"]
        assert payload["treasure_snapshot_cp"] == 7_000
        assert "treasure_baselines_cp" not in payload
        assert [record["treasure_baseline_cp"] for record in payload["party"]["retainers"]] == [2_000]

    def test_each_member_brought_what_they_carry_as_far_as_the_snapshot_covers_it(self):
        session = load_game(self.document())
        # The record gives the retainer 2,000 cp. The others carry 4,000, 35,000, and 0 cp, more than the 5,000 cp
        # the record leaves of the snapshot, so each gets that part's share of what they carry.
        assert session.treasure_baselines_cp == {
            LEAD: 4_000 * 5_000 // 39_000,
            THIEF: 35_000 * 5_000 // 39_000,
            CLERIC: 0,
            MAGE: 2_000,
        }
        baselines_hold(session)

    def test_it_saves_again_with_all_baselines_and_the_same_party(self):
        document = self.document()
        again = json.loads(json.dumps(save_game(load_game(document))))
        assert (
            again["payload"]["party_state"]["expedition"]["treasure_baselines_cp"]
            == load_game(document).treasure_baselines_cp
        )
        assert again["payload"]["party_state"]["party"] == document["payload"]["party"]

    def test_the_award_with_nobody_leaving_is_unchanged(self):
        assert come_home(load_game(self.document())) == 440

    def test_a_member_who_leaves_after_the_load_never_takes_the_snapshot_below_zero(self):
        session = load_game(self.document())

        assert session.execute(RemoveMember(character_id=THIEF)).accepted
        desert(session)

        assert session.treasure_snapshot_cp == 7_000 - 4_487 - 2_000
        assert come_home(session) == (4_000 - (7_000 - 4_487 - 2_000)) // 100


class TestARetainerRecordAboveTheSnapshot:
    def document(self) -> dict:
        return json.loads(OVER_SNAPSHOT_SAVE.read_text(encoding="utf-8"))

    def test_the_fixture_is_a_2_34_0_save_whose_record_exceeds_the_snapshot(self):
        document = self.document()
        assert document["engine_version"] == "2.34.0"
        payload = document["payload"]
        assert payload["treasure_snapshot_cp"] == 200
        assert "treasure_baselines_cp" not in payload
        assert [record["treasure_baseline_cp"] for record in payload["party"]["retainers"]] == [500]

    def test_the_record_is_capped_at_the_snapshot(self):
        session = load_game(self.document())
        assert session.treasure_baselines_cp == {LEAD: 0, THIEF: 0, MAGE: 200}
        assert session.party.retainer_record(MAGE).treasure_baseline_cp == 200
        baselines_hold(session)

    def test_a_desertion_after_the_load_pays_what_2_34_0_and_a_straight_run_pay(self):
        session = load_game(self.document())
        assert session.execute(SetRetainer(member_id=MAGE, deserting=True)).accepted
        assert session.treasure_snapshot_cp == 0
        assert come_home(session) == 0

    def test_with_nobody_leaving_the_award_is_what_2_34_0_pays(self):
        # The 2.34.0 removal already took the 3 gp found off the snapshot, and the load can't tell, so the 3 XP
        # that 2.34.0 pays for it stand.
        assert come_home(load_game(self.document())) == 3

    def test_a_snapshot_below_zero_gives_every_member_nothing(self):
        document = self.document()
        document["payload"]["treasure_snapshot_cp"] = -10_000
        session = load_game(document)
        assert session.treasure_baselines_cp == {LEAD: 0, THIEF: 0, MAGE: 0}


class TestADeserterWhoHandsOverWhatTheAdventureDependsOn:
    """A deserter hands over only an item the adventure depends on and leaves with the rest (issue #876).

    What the deserter keeps counts as what they brought first, and only the part of their baseline that it can't
    cover moves to the recipient with the item.
    """

    @pytest.fixture(autouse=True)
    def idol_is_needed(self, monkeypatch):
        from osrlib.crawl import session as session_module

        monkeypatch.setattr(session_module, "_quest_item_ids", lambda session: {"idol"})

    def idol(self, value_gp: int = 100) -> ValuableInstance:
        return ValuableInstance(instance_id="valuable-9001", kind="jewellery", value_gp=value_gp, authored_id="idol")

    def deserts(self, session: GameSession) -> GameSession:
        """Desert the magic-user through a failed check, and return a copy saved and loaded across the hand-over."""
        before = reloaded(session)
        for copy in (session, before):
            assert copy.execute(CheckLoyalty(member_id=MAGE, modifier=-12)).accepted
            assert MAGE not in [member.id for member in copy.party.members]
            assert [piece.authored_id for piece in copy.member(LEAD).inventory.valuables] == ["idol"]
        after = reloaded(session)
        for copy in (before, after):
            assert copy.treasure_baselines_cp == session.treasure_baselines_cp
            assert session_state(copy) == session_state(session)
        baselines_hold(session)
        return before

    def test_the_coin_a_deserter_brought_changes_no_award(self):
        session = delving(brought_gp=5)
        session.member(MAGE).inventory.valuables.append(self.idol())

        loaded = self.deserts(session)

        assert session.treasure_baselines_cp[LEAD] == 0, "the deserter's 5 gp cover all they brought"
        assert session.treasure_snapshot_cp == 0
        assert come_home(session) == come_home(loaded) == 100

    def test_an_idol_the_deserter_brought_moves_what_they_brought_with_it(self):
        session = new_session()
        hire(session)
        gold(session, MAGE, 5)
        session.member(MAGE).inventory.valuables.append(self.idol())
        enter(session)
        assert session.treasure_baselines_cp[MAGE] == 10_500

        loaded = self.deserts(session)

        assert session.treasure_baselines_cp[LEAD] == 10_000
        assert session.treasure_snapshot_cp == 10_000
        assert come_home(session) == come_home(loaded) == 0

    def test_found_coin_the_deserter_keeps_counts_as_brought_before_the_idol(self):
        # The deserter brought the idol and 5 gp and found 20 gp. They keep 25 gp, which counts against what they
        # brought first, so 80 gp of the idol's 100 gp moves as brought and 20 gp of it counts as found.
        session = new_session()
        hire(session)
        gold(session, MAGE, 5)
        session.member(MAGE).inventory.valuables.append(self.idol())
        enter(session)
        gold(session, MAGE, 20)

        loaded = self.deserts(session)

        assert session.treasure_baselines_cp[LEAD] == 8_000
        assert come_home(session) == come_home(loaded) == 20

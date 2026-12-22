"""Tests for what the views show of retainers, companions, and control, and for what the players never see.

The contract these tests state:

- Each `MemberView` says what kind of member it is, who gives the member's orders, and, for a retainer, the terms
  they work on: the employer, the pay, the shares, what is owed, and whether they mean to leave.
- `PlayerView.marching_order` gives every member's id in order.
- The referee's view holds the party's records whole, loyalty included.
- A retainer's loyalty score is the referee's alone. No player view, no player's copy of an event, and no event with
  player visibility carries it.
"""

import json

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from crawl_fixtures import says_loyalty
from osrlib.core.events import Visibility
from osrlib.crawl.commands import (
    AwardXP,
    GrantControl,
    MakePlayerCharacter,
    RemoveMember,
    ReorderParty,
    RevokeControl,
    SetRetainer,
)
from osrlib.crawl.events import CRAWL_EVENT_CLASSES, LoyaltyChangedEvent, player_copy
from osrlib.crawl.party import CompanionRecord, MemberKind, RetainerRecord
from osrlib.crawl.views import MemberView, PlayerView, RefereeView, RetainerView
from osrlib.persistence import load_game, save_game
from test_add_member import new_session
from test_crawl_properties import command_strategy
from test_member_control import records_session
from test_party_records import CLERIC, LEAD, MAGE, THIEF, retainer

SECRET_LOYALTY = 11
"""A loyalty score no other number in these sessions equals, so a search of a view for it means what it says."""


def sheet(session, member_id: str) -> MemberView:
    (found,) = [member for member in session.view(Visibility.PLAYER).party if member.id == member_id]
    return found


def schema_property_names(schema: dict) -> set[str]:
    """Every property name anywhere in a JSON schema, its definitions included."""
    names: set[str] = set()

    def walk(node) -> None:
        if isinstance(node, dict):
            names.update(node.get("properties", {}))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(schema)
    return names


# ---------------------------------------------------------------------- the member's sheet


class TestTheMemberSheet:
    def test_a_player_character_s_sheet(self):
        member = sheet(new_session(), LEAD)
        assert member.kind is MemberKind.PLAYER_CHARACTER
        assert member.controller_id == LEAD
        assert member.retainer is None

    def test_a_retainer_s_sheet_has_the_terms_and_no_loyalty(self):
        record = retainer(MAGE, LEAD, loyalty=SECRET_LOYALTY, wage_cp_per_day=200, owed_cp=600, deserting=True)
        session = records_session(retainers=[record])

        member = sheet(session, MAGE)

        assert member.kind is MemberKind.RETAINER
        assert member.controller_id == LEAD
        assert member.retainer == RetainerView(
            employer_id=LEAD,
            wage_cp_per_day=200,
            treasure_share_pct=50,
            xp_share_pct=50,
            owed_cp=600,
            deserting=True,
        )

    def test_the_retainer_view_is_the_record_without_the_loyalty_and_the_controller(self):
        assert set(RetainerRecord.model_fields) - set(RetainerView.model_fields) == {
            "member_id",
            "controller_id",
            "loyalty",
            # The session's bookkeeping for a deserter's treasure, which a player has no use for.
            "treasure_baseline_cp",
        }
        # The amount is worked out for the view, from the record and the member's state.
        assert set(RetainerView.model_fields) - set(RetainerRecord.model_fields) == {"loyalty_bonus_cp"}

    def test_a_retainer_view_from_osrlib_2_35_0_validates_with_no_loyalty_bonus(self):
        """A stored view says nothing of the bonus, and a number in its place would read as a real amount."""
        document = {
            "employer_id": LEAD,
            "wage_cp_per_day": 100,
            "treasure_share_pct": 50,
            "xp_share_pct": 50,
            "owed_cp": 5_000,
            "deserting": False,
            "unsettled": True,
            "adventure_share_cp": 5_000,
        }
        view = RetainerView.model_validate(document)
        assert view.loyalty_bonus_cp is None
        assert view.model_dump(mode="json", exclude={"loyalty_bonus_cp"}) == document

    def test_a_retainer_the_referee_runs_has_no_controller(self):
        session = records_session(retainers=[retainer(MAGE, LEAD, controller_id=None)])
        member = sheet(session, MAGE)
        assert member.controller_id is None
        assert member.retainer.employer_id == LEAD

    def test_a_companion_s_sheet(self):
        session = records_session(
            companions=[CompanionRecord(member_id=MAGE), CompanionRecord(member_id=CLERIC, controller_id=THIEF)]
        )
        player_run = sheet(session, CLERIC)
        assert player_run.kind is MemberKind.COMPANION
        assert player_run.controller_id == THIEF
        assert player_run.retainer is None
        # A companion the referee runs has no sheet. The players get the reduced form, which
        # tests/test_companion_views.py covers.
        view = session.view(Visibility.PLAYER)
        assert [member.id for member in view.party] == [LEAD, THIEF, CLERIC]
        assert [companion.id for companion in view.companions] == [MAGE]

    def test_the_sheet_follows_each_command(self):
        session = new_session()
        session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD))
        assert sheet(session, MAGE).kind is MemberKind.RETAINER
        session.execute(RevokeControl(member_id=MAGE))
        assert sheet(session, MAGE).controller_id is None
        session.execute(GrantControl(member_id=MAGE, character_id=LEAD))
        assert sheet(session, MAGE).controller_id == LEAD
        session.execute(SetRetainer(member_id=MAGE, owed_cp=30))
        assert sheet(session, MAGE).retainer.owed_cp == 30
        session.execute(MakePlayerCharacter(member_id=MAGE))
        assert (sheet(session, MAGE).kind, sheet(session, MAGE).retainer) == (MemberKind.PLAYER_CHARACTER, None)

    def test_a_sheet_built_before_the_fields_existed_reads_as_a_player_character(self):
        old = sheet(new_session(), THIEF).model_dump(mode="json")
        for added in ("kind", "controller_id", "retainer"):
            del old[added]

        member = MemberView.model_validate(old)

        assert member.kind is MemberKind.PLAYER_CHARACTER
        assert member.controller_id == THIEF
        assert member.retainer is None

    @pytest.mark.parametrize(
        ("kind", "controller"),
        [
            (None, THIEF),
            (MemberKind.PLAYER_CHARACTER, THIEF),
            ("player_character", THIEF),
            (MemberKind.RETAINER, None),
            ("retainer", None),
            (MemberKind.COMPANION, None),
            ("companion", None),
        ],
        ids=[
            "no kind",
            "player character",
            "player_character",
            "retainer",
            "retainer str",
            "companion",
            "companion str",
        ],
    )
    def test_a_sheet_with_no_controller_gives_the_member_their_own_orders_only_as_a_player_character(
        self, kind, controller
    ):
        # A retainer or a companion never gives their own orders, and `None` is the referee, so a missing key
        # isn't filled with the member's id for either.
        fields = sheet(new_session(), THIEF).model_dump(mode="json")
        del fields["controller_id"]
        del fields["kind"]
        if kind is not None:
            fields["kind"] = kind

        assert MemberView.model_validate(fields).controller_id == controller
        assert MemberView(**fields).controller_id == controller

    @pytest.mark.parametrize("kind", list(MemberKind))
    def test_a_sheet_that_states_the_controller_keeps_it_for_every_kind(self, kind):
        fields = {**sheet(new_session(), THIEF).model_dump(mode="json"), "kind": kind}
        for controller in (None, LEAD):
            assert MemberView.model_validate({**fields, "controller_id": controller}).controller_id == controller

    def test_a_sheet_that_says_the_referee_runs_the_member_keeps_saying_so(self):
        # A retainer, because the players see no sheet for a companion the referee runs.
        session = records_session(retainers=[retainer(MAGE, LEAD, controller_id=None)])
        dumped = sheet(session, MAGE).model_dump(mode="json")
        assert dumped["controller_id"] is None
        assert MemberView.model_validate(dumped).controller_id is None


# ---------------------------------------------------------------------- the marching order


class TestTheMarchingOrder:
    def test_it_lists_every_member_in_order_the_dead_included(self):
        session = new_session()
        assert session.view(Visibility.PLAYER).marching_order == (LEAD, THIEF, CLERIC, MAGE)

        assert session.execute(ReorderParty(order=(MAGE, LEAD, CLERIC, THIEF))).accepted
        assert session.view(Visibility.PLAYER).marching_order == (MAGE, LEAD, CLERIC, THIEF)

        assert session.execute(RemoveMember(character_id=CLERIC)).accepted
        view = session.view(Visibility.PLAYER)
        assert view.marching_order == (MAGE, LEAD, THIEF)
        assert view.marching_order == tuple(member.id for member in view.party)

    def test_a_view_built_before_the_field_existed_states_no_order(self):
        old = new_session().view(Visibility.PLAYER).model_dump(mode="json")
        del old["marching_order"]
        assert PlayerView.model_validate(old).marching_order == ()


# ---------------------------------------------------------------------- the referee's view


class TestTheRefereeView:
    def test_it_holds_the_records_whole(self):
        record = retainer(MAGE, LEAD, loyalty=SECRET_LOYALTY)
        companion = CompanionRecord(member_id=CLERIC, controller_id=THIEF)
        session = records_session(retainers=[record], companions=[companion])

        view = session.view(Visibility.REFEREE)

        assert isinstance(view, RefereeView)
        assert view.party.retainers == [record]
        assert view.party.companions == [companion]
        assert view.party.retainer_record(MAGE).loyalty == SECRET_LOYALTY
        assert json.loads(view.model_dump_json())["party"]["retainers"][0]["loyalty"] == SECRET_LOYALTY

    def test_a_party_with_no_records_adds_nothing_to_it(self):
        view = new_session().view(Visibility.REFEREE)
        assert list(json.loads(view.model_dump_json())["party"]) == ["members", "columns"]


# ---------------------------------------------------------------------- what the players never see


def retainer_story():
    """A session whose referee has made, changed, and unmade retainers, with every loyalty score at 11 or 12."""
    session = new_session()
    commands = [
        SetRetainer(member_id=MAGE, employer_id=LEAD, loyalty=SECRET_LOYALTY),
        SetRetainer(member_id=CLERIC, employer_id=THIEF, loyalty=SECRET_LOYALTY),
        SetRetainer(member_id=MAGE, loyalty=12, wage_cp_per_day=300),
        RevokeControl(member_id=MAGE),
        # A retainer set deserting outside an encounter leaves with the command, so the story changes what the
        # retainer is owed instead, and test_desertion.py covers what the players see of a desertion.
        SetRetainer(member_id=MAGE, owed_cp=40),
        SetRetainer(member_id=MAGE, owed_cp=0, loyalty=SECRET_LOYALTY),
        GrantControl(member_id=MAGE, character_id=LEAD),
        AwardXP(character_id=MAGE, amount=40),
        MakePlayerCharacter(member_id=CLERIC),
        RemoveMember(character_id=LEAD),
    ]
    results = [session.execute(command) for command in commands]
    assert all(result.accepted for result in results)
    return session, results


class TestTheLoyaltyScoreIsTheReferees:
    def test_no_player_view_has_a_loyalty_field(self):
        named = [name for name in schema_property_names(PlayerView.model_json_schema()) if "loyal" in name]
        assert named == ["loyalty_bonus_cp"], "the bonus that raises the score, and never the score"
        assert "loyalty" in schema_property_names(RefereeView.model_json_schema())

    def test_no_event_the_players_can_see_has_a_loyalty_field(self):
        for event_class in CRAWL_EVENT_CLASSES:
            loyal = [name for name in event_class.model_fields if "loyal" in name]
            if loyal:
                assert event_class.model_fields["visibility"].default is Visibility.REFEREE, event_class.__name__
        assert LoyaltyChangedEvent.model_fields["visibility"].default is Visibility.REFEREE

    def test_a_played_session_s_player_view_never_states_a_score(self):
        session = records_session(retainers=[retainer(MAGE, LEAD, loyalty=SECRET_LOYALTY)])
        blob = session.view(Visibility.PLAYER).model_dump_json()
        assert not says_loyalty(blob)
        assert str(SECRET_LOYALTY) not in json.dumps(json.loads(blob)["party"][3]["retainer"])

    def test_no_player_s_copy_of_an_event_states_a_score(self):
        session, results = retainer_story()
        events = [event for result in results for event in result.events]
        loyalty = [event for event in events if isinstance(event, LoyaltyChangedEvent)]
        assert [event.loyalty for event in loyalty] == [SECRET_LOYALTY, SECRET_LOYALTY, 12, SECRET_LOYALTY]
        assert all(player_copy(event) is None for event in loyalty)

        copies = [copy for event in session.event_log if (copy := player_copy(event)) is not None]

        assert copies, "the players saw the rest of the story"
        for copy in copies:
            assert copy.visibility is Visibility.PLAYER
            assert "loyal" not in copy.model_dump_json()

    def test_a_loaded_game_keeps_the_secret(self):
        session, _ = retainer_story()
        loaded = load_game(json.loads(json.dumps(save_game(session))))
        assert not says_loyalty(loaded.view(Visibility.PLAYER).model_dump_json())
        for entry in loaded.event_log:
            copy = player_copy(entry)
            if copy is not None:
                assert "loyal" not in copy.model_dump_json()


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(commands=st.lists(command_strategy(), min_size=1, max_size=15))
def test_fuzzed_sessions_never_show_the_players_a_loyalty_score(commands):
    session = new_session()
    session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD, loyalty=SECRET_LOYALTY))
    for command in commands:
        result = session.execute(command)
        for event in result.events:
            copy = player_copy(event)
            if copy is not None:
                assert "loyal" not in copy.model_dump_json()
    assert not says_loyalty(session.view(Visibility.PLAYER).model_dump_json())

"""Tests for the party's retainer and companion records.

A retainer and a companion are ordinary members of the party with one record each on `Party`. These tests state
what the records hold, the rules that tie them to the members, the questions `Party` answers from them, and how a
party with records saves and loads. The commands that write the records have their own tests in
`test_member_kinds.py` and `test_member_control.py`.

No command makes a companion yet, so the companion tests build the party by hand: the members get ids first, and
`GameSession.new` keeps an id a member already has.
"""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from crawl_fixtures import _member, build_adventure, build_party
from osrlib.core.abilities import AbilityScore
from osrlib.core.effects import ActiveCondition, Condition
from osrlib.core.events import Visibility
from osrlib.crawl.commands import AwardXP, SetRetainer, TravelToTown
from osrlib.crawl.events import AdventureXpAwardEvent, XpAwardedEvent
from osrlib.crawl.party import CompanionRecord, MemberKind, Party, RetainerRecord
from osrlib.crawl.session import GameSession
from osrlib.errors import ContentValidationError
from osrlib.persistence import SCHEMA_VERSION, load_game, save_game, session_state

LEAD, THIEF, CLERIC, MAGE = ("character-0001", "character-0002", "character-0003", "character-0004")
"""The stock party's ids in marching order: Brakk the fighter, Sable the thief, Wynn the cleric, and Elara the
magic-user."""

HIRED_HAND_SAVE = Path(__file__).parent / "saves" / "hired_hand_2.33.0.json"
"""A game saved by osrlib 2.33.0, the last version with no retainer records: the stock party plus Hob, a fighter a
referee added with `AddMember` as a hired hand, at the entrance of the delve after a battle of two rounds, with one
goblin defeated and 500 gp of treasure in the lead's purse."""


def members_with_ids(count: int = 4):
    """The stock party's first `count` members, with the ids a session would give them."""
    members = build_party().members[:count]
    for number, member in enumerate(members, start=1):
        member.id = f"character-{number:04d}"
    return members


def retainer(member_id: str = MAGE, employer_id: str = LEAD, **fields) -> RetainerRecord:
    """A retainer's record on the SRD's standard rate, with the employer as the controller."""
    values = {
        "member_id": member_id,
        "employer_id": employer_id,
        "controller_id": employer_id,
        "loyalty": 7,
        "wage_cp_per_day": 100,
        "treasure_share_pct": 50,
        "xp_share_pct": 50,
        **fields,
    }
    return RetainerRecord(**values)


def party_with(retainers=(), companions=()) -> Party:
    return Party(members=members_with_ids(), retainers=list(retainers), companions=list(companions))


# ---------------------------------------------------------------------- the records


class TestTheRecords:
    def test_a_retainer_record_has_exactly_the_plan_s_fields(self):
        # The plan's fields, then the two the pay PR adds for the settlement after an adventure.
        assert list(RetainerRecord.model_fields) == [
            "member_id",
            "employer_id",
            "controller_id",
            "loyalty",
            "wage_cp_per_day",
            "treasure_share_pct",
            "xp_share_pct",
            "owed_cp",
            "deserting",
            # The session's own bookkeeping for a deserter's treasure, which no command sets.
            "treasure_baseline_cp",
            "unsettled",
            "adventure_share_cp",
        ]

    def test_a_companion_record_has_exactly_the_plan_s_fields(self):
        assert list(CompanionRecord.model_fields) == ["member_id", "controller_id", "xp_share_pct", "appears_as"]

    def test_a_new_retainer_is_owed_nothing_and_is_not_deserting(self):
        record = retainer()
        assert record.owed_cp == 0
        assert record.deserting is False

    def test_a_companion_belongs_to_the_referee_and_keeps_half_by_default(self):
        record = CompanionRecord(member_id=MAGE)
        assert record.controller_id is None
        assert record.xp_share_pct == 50

    @pytest.mark.parametrize("loyalty", [1, 13])
    def test_loyalty_runs_from_2_to_12(self, loyalty):
        with pytest.raises(ValidationError):
            retainer(loyalty=loyalty)
        assert retainer(loyalty=2).loyalty == 2
        assert retainer(loyalty=12).loyalty == 12

    @pytest.mark.parametrize(
        "field, value",
        [
            ("wage_cp_per_day", -1),
            ("treasure_share_pct", -1),
            ("treasure_share_pct", 101),
            ("xp_share_pct", -1),
            ("xp_share_pct", 101),
            ("owed_cp", -1),
        ],
    )
    def test_a_retainer_s_numbers_stay_in_range(self, field, value):
        with pytest.raises(ValidationError):
            retainer(**{field: value})

    @pytest.mark.parametrize("value", [-1, 101])
    def test_a_companion_s_share_is_a_percentage(self, value):
        with pytest.raises(ValidationError):
            CompanionRecord(member_id=MAGE, xp_share_pct=value)

    def test_the_records_are_frozen(self):
        with pytest.raises(ValidationError):
            retainer().loyalty = 9
        with pytest.raises(ValidationError):
            CompanionRecord(member_id=MAGE).controller_id = LEAD

    def test_the_member_kinds_are_the_three_the_rules_name(self):
        assert [kind.value for kind in MemberKind] == ["player_character", "retainer", "companion"]


# ---------------------------------------------------------------------- the rules between records and members


class TestTheRules:
    def test_a_party_with_consistent_records_validates(self):
        party = party_with([retainer(MAGE, LEAD)], [CompanionRecord(member_id=CLERIC, controller_id=THIEF)])
        assert party.kind_of(MAGE) is MemberKind.RETAINER
        assert party.kind_of(CLERIC) is MemberKind.COMPANION

    @pytest.mark.parametrize(
        "retainers, companions, problem",
        [
            ([retainer("character-0099")], [], "is no member of the party"),
            ([], [CompanionRecord(member_id="character-0099")], "is no member of the party"),
            ([retainer(MAGE), retainer(MAGE, THIEF)], [], "more than one record"),
            ([retainer(MAGE)], [CompanionRecord(member_id=MAGE)], "more than one record"),
            ([], [CompanionRecord(member_id=MAGE), CompanionRecord(member_id=MAGE)], "more than one record"),
            ([retainer(MAGE, "character-0099")], [], "employer"),
            ([retainer(MAGE, MAGE)], [], "employer"),
            ([retainer(MAGE, CLERIC), retainer(CLERIC, LEAD)], [], "employer"),
            ([retainer(MAGE, CLERIC)], [CompanionRecord(member_id=CLERIC)], "employer"),
            ([retainer(MAGE, LEAD, controller_id=THIEF)], [], "controller"),
            ([], [CompanionRecord(member_id=MAGE, controller_id="character-0099")], "controller"),
            ([], [CompanionRecord(member_id=MAGE, controller_id=MAGE)], "controller"),
            (
                [retainer(CLERIC, LEAD)],
                [CompanionRecord(member_id=MAGE, controller_id=CLERIC)],
                "controller",
            ),
            (
                [],
                [CompanionRecord(member_id=MAGE, controller_id=CLERIC), CompanionRecord(member_id=CLERIC)],
                "controller",
            ),
        ],
        ids=[
            "retainer-of-nobody",
            "companion-of-nobody",
            "two-retainer-records",
            "retainer-and-companion",
            "two-companion-records",
            "employer-not-a-member",
            "own-employer",
            "employer-is-a-retainer",
            "employer-is-a-companion",
            "retainer-run-by-another-member",
            "companion-run-by-a-stranger",
            "companion-runs-themselves",
            "companion-run-by-a-retainer",
            "companion-run-by-a-companion",
        ],
    )
    def test_an_inconsistent_party_is_refused(self, retainers, companions, problem):
        with pytest.raises(ValidationError, match="records are inconsistent") as refusal:
            party_with(retainers, companions)
        assert problem in str(refusal.value)

    def test_a_retainer_the_referee_runs_is_consistent(self):
        party = party_with([retainer(MAGE, LEAD, controller_id=None)])
        assert party.controller_of(MAGE) is None

    def test_a_refused_assignment_leaves_the_party_as_it_was(self):
        party = party_with([retainer(MAGE, LEAD)])
        members = list(party.members)
        records = list(party.retainers)

        with pytest.raises(ValidationError):
            party.members = members[:3]
        with pytest.raises(ValidationError):
            party.retainers = [*records, retainer(MAGE, THIEF)]
        with pytest.raises(ValidationError):
            party.companions = [CompanionRecord(member_id=MAGE)]

        assert party.members == members
        assert party.retainers == records
        assert party.companions == []

    def test_a_party_with_no_records_skips_the_check_and_assigns_as_before(self):
        party = Party(members=members_with_ids())
        party.members = party.members[:2]
        assert [member.id for member in party.members] == [LEAD, THIEF]


# ---------------------------------------------------------------------- what the party answers


class TestTheQuestions:
    def test_kind_of_reads_the_records(self):
        party = party_with([retainer(MAGE, LEAD)], [CompanionRecord(member_id=CLERIC)])
        assert party.kind_of(LEAD) is MemberKind.PLAYER_CHARACTER
        assert party.kind_of(MAGE) is MemberKind.RETAINER
        assert party.kind_of(CLERIC) is MemberKind.COMPANION

    def test_kind_of_refuses_an_id_that_is_no_member(self):
        with pytest.raises(ValueError, match="character-0099"):
            party_with().kind_of("character-0099")

    def test_a_player_character_is_their_own_controller(self):
        assert party_with().controller_of(LEAD) == LEAD

    def test_a_retainer_s_and_a_companion_s_controller_is_the_record_s(self):
        party = party_with(
            [retainer(MAGE, LEAD)],
            [CompanionRecord(member_id=CLERIC, controller_id=THIEF)],
        )
        assert party.controller_of(MAGE) == LEAD
        assert party.controller_of(CLERIC) == THIEF
        assert party_with([], [CompanionRecord(member_id=CLERIC)]).controller_of(CLERIC) is None

    def test_the_record_lookups_return_none_for_another_kind(self):
        party = party_with([retainer(MAGE, LEAD)], [CompanionRecord(member_id=CLERIC)])
        assert party.retainer_record(MAGE) == retainer(MAGE, LEAD)
        assert party.retainer_record(CLERIC) is None
        assert party.retainer_record(LEAD) is None
        assert party.companion_record(CLERIC) == CompanionRecord(member_id=CLERIC)
        assert party.companion_record(MAGE) is None

    def test_retainers_of_lists_an_employer_s_retainers_in_marching_order(self):
        party = party_with([retainer(MAGE, LEAD), retainer(THIEF, LEAD), retainer(CLERIC, LEAD)])
        assert [member.id for member in party.retainers_of(LEAD)] == [THIEF, CLERIC, MAGE]
        assert party.retainers_of(THIEF) == []

    def test_living_retainers_of_leaves_out_the_dead(self):
        party = party_with([retainer(MAGE, LEAD), retainer(THIEF, LEAD)])
        party.member(THIEF).conditions = (ActiveCondition(condition=Condition.DEAD, effect_id=None),)
        assert [member.id for member in party.living_retainers_of(LEAD)] == [MAGE]
        assert [member.id for member in party.retainers_of(LEAD)] == [THIEF, MAGE]

    @pytest.mark.parametrize(
        "charisma, limit",
        [(3, 1), (4, 2), (5, 2), (6, 3), (8, 3), (9, 4), (12, 4), (13, 5), (15, 5), (16, 6), (17, 6), (18, 7)],
    )
    def test_the_retainer_limit_is_the_srd_s_charisma_column(self, charisma, limit):
        # srd/Ability_Scores.md, Charisma Modifiers, "Max #" under Retainers: 3 is 1, 4-5 is 2, 6-8 is 3,
        # 9-12 is 4, 13-15 is 5, 16-17 is 6, and 18 is 7.
        party = party_with()
        party.member(LEAD).scores[AbilityScore.CHA] = charisma
        assert party.retainer_limit(LEAD) == limit

    def test_a_player_character_keeps_all_their_experience_and_the_others_their_record_s_share(self):
        party = party_with(
            [retainer(MAGE, LEAD, xp_share_pct=40)],
            [CompanionRecord(member_id=CLERIC, xp_share_pct=75)],
        )
        assert party.xp_share_pct(LEAD) == 100
        assert party.xp_share_pct(MAGE) == 40
        assert party.xp_share_pct(CLERIC) == 75


# ---------------------------------------------------------------------- saving and loading


class TestSavingAndLoading:
    def test_a_party_with_no_records_serializes_as_it_always_has(self):
        party = Party(members=members_with_ids())
        assert list(party.model_dump(mode="json")) == ["members", "columns"]
        assert list(json.loads(party.model_dump_json())) == ["members", "columns"]

    def test_a_party_with_records_writes_only_the_lists_it_has(self):
        assert list(party_with([retainer()]).model_dump(mode="json")) == ["members", "columns", "retainers"]
        assert list(party_with([], [CompanionRecord(member_id=MAGE)]).model_dump(mode="json")) == [
            "members",
            "columns",
            "companions",
        ]

    def test_the_serialized_party_reads_back_equal(self):
        party = party_with([retainer(MAGE, LEAD, owed_cp=250, deserting=True)], [CompanionRecord(member_id=CLERIC)])
        assert Party.model_validate(party.model_dump(mode="json")) == party
        assert Party.model_validate_json(party.model_dump_json()) == party

    def test_a_session_with_both_kinds_of_record_saves_and_loads(self):
        party = party_with([retainer(MAGE, LEAD, owed_cp=30)], [CompanionRecord(member_id=CLERIC, controller_id=THIEF)])
        session = GameSession.new(party, build_adventure(wandering_chance=0), seed=11)

        document = json.loads(json.dumps(save_game(session)))
        assert document["schema_version"] == SCHEMA_VERSION
        loaded = load_game(document)

        assert loaded.party == session.party
        assert loaded.party.retainers == [retainer(MAGE, LEAD, owed_cp=30)]
        assert loaded.party.companions == [CompanionRecord(member_id=CLERIC, controller_id=THIEF)]
        assert session_state(loaded) == session_state(session)
        assert save_game(loaded) == save_game(session)

    def test_a_save_whose_records_name_no_member_is_refused_on_load(self):
        session = GameSession.new(party_with([retainer(MAGE, LEAD)]), build_adventure(wandering_chance=0), seed=11)
        document = json.loads(json.dumps(save_game(session)))
        document["payload"]["party_state"]["party"]["retainers"][0]["member_id"] = "character-0099"

        with pytest.raises(ContentValidationError, match="records are inconsistent"):
            load_game(document)

    def test_a_save_with_a_loyalty_out_of_range_is_refused_on_load(self):
        session = GameSession.new(party_with([retainer(MAGE, LEAD)]), build_adventure(wandering_chance=0), seed=11)
        document = json.loads(json.dumps(save_game(session)))
        document["payload"]["party_state"]["party"]["retainers"][0]["loyalty"] = 13

        with pytest.raises(ContentValidationError):
            load_game(document)


# ---------------------------------------------------------------------- a save from before the records


class TestTheSchema:
    """The serializer that drops the empty lists mustn't cost the party its JSON schema."""

    @pytest.mark.parametrize("mode", ["validation", "serialization"])
    def test_the_schema_still_describes_both_lists(self, mode):
        schema = Party.model_json_schema(mode=mode)

        assert schema["type"] == "object"
        assert list(schema["properties"]) == ["members", "columns", "retainers", "companions"]
        assert schema["properties"]["retainers"]["type"] == "array"
        assert schema["properties"]["retainers"]["items"] == {"$ref": "#/$defs/RetainerRecord"}
        assert schema["properties"]["companions"]["type"] == "array"
        assert schema["properties"]["companions"]["items"] == {"$ref": "#/$defs/CompanionRecord"}
        assert schema["required"] == ["members"], "a party document with neither list still validates"
        assert set(schema["$defs"]["RetainerRecord"]["properties"]) == set(RetainerRecord.model_fields)
        assert set(schema["$defs"]["CompanionRecord"]["properties"]) == set(CompanionRecord.model_fields)

    def test_the_two_modes_describe_the_same_properties(self):
        validation = Party.model_json_schema(mode="validation")
        serialization = Party.model_json_schema(mode="serialization")
        assert validation["properties"].keys() == serialization["properties"].keys()
        assert validation["properties"]["retainers"] == serialization["properties"]["retainers"]
        assert validation["properties"]["companions"] == serialization["properties"]["companions"]


class TestASaveFromBeforeTheRecords:
    """`hired_hand_2.33.0.json` holds a party of five with no records, as every save before this version does."""

    def load(self) -> GameSession:
        return load_game(json.loads(HIRED_HAND_SAVE.read_text(encoding="utf-8")))

    def test_the_fixture_is_a_2_33_0_save_with_no_records(self):
        document = json.loads(HIRED_HAND_SAVE.read_text(encoding="utf-8"))
        assert document["engine_version"] == "2.33.0"
        assert document["schema_version"] == 5
        assert list(document["payload"]["party"]) == ["members", "columns"]

    def test_it_loads_as_a_party_of_player_characters(self):
        session = self.load()
        assert [member.name for member in session.party.members] == ["Brakk", "Sable", "Wynn", "Elara", "Hob"]
        assert session.party.retainers == []
        assert session.party.companions == []
        for member in session.party.members:
            assert session.party.kind_of(member.id) is MemberKind.PLAYER_CHARACTER
            assert session.party.controller_of(member.id) == member.id
        view = session.view(Visibility.PLAYER)
        assert view.marching_order == tuple(member.id for member in session.party.members)
        assert all(sheet.kind == "player_character" and sheet.retainer is None for sheet in view.party)
        assert [sheet.controller_id for sheet in view.party] == list(view.marching_order)

    def test_saving_it_again_adds_nothing_to_the_party(self):
        document = json.loads(HIRED_HAND_SAVE.read_text(encoding="utf-8"))
        again = json.loads(json.dumps(save_game(load_game(document))))
        assert again["payload"]["party_state"]["party"] == document["payload"]["party"]

    def test_it_plays_on_and_pays_the_award_in_five_even_shares(self):
        # The save holds one defeated goblin, worth 5 XP, and the 500 gp a referee granted in the dungeon, which
        # counts as treasure: 505 XP over five living members is 101 each, and nobody's share is reduced.
        session = self.load()

        result = session.execute(TravelToTown())

        assert result.accepted
        (award,) = [event for event in result.events if isinstance(event, AdventureXpAwardEvent)]
        assert (award.monster_xp, award.treasure_xp, award.share) == (5, 500, 101)
        shares = [event for event in result.events if isinstance(event, XpAwardedEvent)]
        assert [event.award for event in shares] == [101] * 5
        assert [event.xp_share_pct for event in shares] == [100] * 5
        assert all("xp_share_pct" not in event.model_dump(mode="json") for event in shares)

    def test_the_hired_hand_can_be_made_a_retainer_after_the_load(self):
        session = self.load()
        hob = session.party.members[4].id

        assert session.execute(SetRetainer(member_id=hob, employer_id=LEAD)).accepted
        result = session.execute(AwardXP(character_id=hob, amount=100))

        assert session.party.kind_of(hob) is MemberKind.RETAINER
        (award,) = [event for event in result.events if isinstance(event, XpAwardedEvent)]
        assert (award.award, award.xp_share_pct, award.modified_award) == (100, 50, 50)
        assert load_game(json.loads(json.dumps(save_game(session)))).party == session.party


def test_member_helper_builds_a_member_with_charisma_11():
    # The tests above set Charisma by hand, so this states the fixture value they start from.
    assert _member("Hob", "fighter").scores[AbilityScore.CHA] == 11

"""Tests for the commands that change what kind of member someone is, and for what a removal does to the records.

The contract these tests state:

- `SetRetainer(member_id, ...)` is a referee command, legal in every mode. It makes any member a retainer of the
  player character named in `employer_id`, or changes any field of a retainer's record. It isn't held to the
  employer's Charisma limit. A new record takes its loyalty from the employer's Charisma, its pay from the SRD's
  example of a standard rate, and its experience share from the ruleset.
- `MakePlayerCharacter(member_id)` is a referee command, legal in every mode. It deletes the record of a retainer
  or a companion, who is a player character from then on.
- Each refusal costs nothing. Each accepted command makes no draw and takes no time.
- The players see a member change kind, a retainer's terms, and who gives the orders. They never see the loyalty
  score, which goes in a `LoyaltyChangedEvent` with referee visibility.
- `RemoveMember` takes an employer's retainers out with the employer, returns a leaving member's companions to the
  referee, and deletes the record of everyone who leaves. A dead retainer or companion stays a member.
- `AddMember` adds a player character, and its event says so.
"""

import json

import pytest

from crawl_fixtures import build_adventure, build_party
from osrlib.core.abilities import AbilityScore
from osrlib.core.character import party_to_document
from osrlib.core.events import Visibility
from osrlib.core.items import Coins
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.commands import (
    CONSEQUENCE_COMMAND_CLASSES,
    AddMember,
    AwardXP,
    GrantCoins,
    GrantItem,
    MakePlayerCharacter,
    RemoveMember,
    SessionMode,
    SetRetainer,
    TravelToTown,
    parse_command,
)
from osrlib.crawl.events import (
    AdventureXpAwardEvent,
    ControlChangedEvent,
    ItemsGivenEvent,
    LoyaltyChangedEvent,
    MemberAddedEvent,
    MemberKindChangedEvent,
    MemberRemovedEvent,
    RetainerSetEvent,
    XpAwardedEvent,
    parse_any_event,
    player_copy,
)
from osrlib.crawl.party import CompanionRecord, MemberKind, RetainerRecord
from osrlib.crawl.session import GameSession
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game, session_state
from test_add_member import NEW, SEED, enter, new_session, quiet_adventure, recruit, session_in
from test_commands import REFEREE_COMMANDS
from test_member_control import ALL_MODES, STRANGER, assert_free, assert_refused, records_session
from test_party_records import CLERIC, LEAD, MAGE, THIEF, retainer
from test_remove_member import die
from test_remove_member_quest_items import grant, session_naming
from test_tactical_battle import tactical_session

STANDARD = dict(wage_cp_per_day=100, treasure_share_pct=50, xp_share_pct=50, owed_cp=0, deserting=False)
"""A new retainer's terms when the command names none: the SRD's example of a standard rate, "a fee of 1gp per day
plus a half share of treasure", and the half share of experience its Retainers page gives a retainer."""


def terms(member_id: str, employer_id: str, **changed) -> RetainerSetEvent:
    return RetainerSetEvent(character_id=member_id, employer_id=employer_id, **{**STANDARD, **changed})


def hire(session: GameSession, member_id: str = MAGE, employer_id: str = LEAD, **fields) -> list:
    return assert_free(session, SetRetainer(member_id=member_id, employer_id=employer_id, **fields))


# ---------------------------------------------------------------------- the contract


class TestTheContract:
    @pytest.mark.parametrize("command_class", [SetRetainer, MakePlayerCharacter])
    def test_the_commands_are_referee_commands_legal_in_every_mode_but_returning(self, command_class):
        assert (command_class.__doc__ or "").startswith("Referee:")
        assert command_class.allowed_modes == frozenset(SessionMode) - {SessionMode.RETURNING}
        assert command_class.model_fields["command_type"].default in REFEREE_COMMANDS

    def test_no_adventure_document_can_issue_them(self):
        # A member's id is assigned in play, so no document written before play can name one.
        assert not {SetRetainer, MakePlayerCharacter} & set(CONSEQUENCE_COMMAND_CLASSES)

    def test_the_commands_round_trip_through_the_union(self):
        commands = (
            SetRetainer(member_id=MAGE, employer_id=LEAD, loyalty=9, wage_cp_per_day=200, deserting=False),
            SetRetainer(member_id=MAGE),
            MakePlayerCharacter(member_id=MAGE),
        )
        for command in commands:
            assert parse_command(json.loads(command.model_dump_json())) == command

    @pytest.mark.parametrize(
        "field, value",
        [
            ("loyalty", 1),
            ("loyalty", 13),
            ("wage_cp_per_day", -1),
            ("wage_cp_per_day", 100_000_001),
            ("treasure_share_pct", -1),
            ("treasure_share_pct", 101),
            ("xp_share_pct", -1),
            ("xp_share_pct", 101),
            ("owed_cp", -1),
            ("owed_cp", 100_000_001),
        ],
    )
    def test_a_number_out_of_range_never_makes_a_command(self, field, value):
        with pytest.raises(ValueError):
            SetRetainer(member_id=MAGE, employer_id=LEAD, **{field: value})

    def test_the_kind_and_terms_events_are_the_players_and_the_loyalty_event_the_referee_s(self):
        kind = MemberKindChangedEvent(
            character_id=MAGE, kind=MemberKind.RETAINER, previous_kind=MemberKind.PLAYER_CHARACTER, employer_id=LEAD
        )
        loyalty = LoyaltyChangedEvent(character_id=MAGE, loyalty=7)
        assert kind.visibility is Visibility.PLAYER
        assert terms(MAGE, LEAD).visibility is Visibility.PLAYER
        assert loyalty.visibility is Visibility.REFEREE
        assert player_copy(kind) == kind
        assert player_copy(terms(MAGE, LEAD)) == terms(MAGE, LEAD)
        assert player_copy(loyalty) is None
        for event in (kind, terms(MAGE, LEAD), loyalty):
            assert parse_any_event(event.model_dump(mode="json")) == event

    def test_the_terms_event_has_no_loyalty_field(self):
        assert not [name for name in RetainerSetEvent.model_fields if "loyal" in name]

    def test_each_event_has_a_message(self):
        kind = MemberKindChangedEvent(
            character_id=MAGE, kind=MemberKind.RETAINER, previous_kind=MemberKind.COMPANION, employer_id=LEAD
        )
        freed = MemberKindChangedEvent(
            character_id=MAGE, kind=MemberKind.PLAYER_CHARACTER, previous_kind=MemberKind.RETAINER
        )
        assert format_message(kind) == f"{MAGE} is now a retainer in {LEAD}'s service."
        assert format_message(freed) == f"{MAGE} is now a player character."
        assert format_message(terms(MAGE, LEAD)) == (
            f"{MAGE} serves {LEAD} for 100 cp a day, 50% of a share of treasure, and 50% of their XP."
        )
        assert format_message(terms(MAGE, LEAD, owed_cp=300, deserting=True)).endswith(
            "They are owed 300 cp. They mean to leave."
        )
        assert format_message(LoyaltyChangedEvent(character_id=MAGE, loyalty=7)) == f"Referee: {MAGE}'s loyalty is 7."
        assert format_message(LoyaltyChangedEvent(character_id=MAGE, loyalty=8, previous_loyalty=7)) == (
            f"Referee: {MAGE}'s loyalty is 8, changed from 7."
        )


# ---------------------------------------------------------------------- making a retainer


class TestMakingARetainer:
    def test_a_player_character_becomes_a_retainer_on_the_standard_rate(self):
        session = new_session()

        events = hire(session)

        assert session.party.kind_of(MAGE) is MemberKind.RETAINER
        assert session.party.retainers == [retainer(MAGE, LEAD)]
        assert events == [
            MemberKindChangedEvent(
                character_id=MAGE,
                kind=MemberKind.RETAINER,
                previous_kind=MemberKind.PLAYER_CHARACTER,
                employer_id=LEAD,
            ),
            terms(MAGE, LEAD),
            ControlChangedEvent(character_id=MAGE, controller_id=LEAD, previous_controller_id=MAGE),
            LoyaltyChangedEvent(character_id=MAGE, loyalty=7, previous_loyalty=None),
        ]

    @pytest.mark.parametrize(
        "charisma, loyalty",
        [(3, 4), (4, 5), (5, 5), (6, 6), (8, 6), (9, 7), (12, 7), (13, 8), (15, 8), (16, 9), (17, 9), (18, 10)],
    )
    def test_a_new_retainer_s_loyalty_is_the_srd_s_column_for_the_employer_s_charisma(self, charisma, loyalty):
        # srd/Ability_Scores.md, Charisma Modifiers, "Loyalty" under Retainers: 3 is 4, 4-5 is 5, 6-8 is 6,
        # 9-12 is 7, 13-15 is 8, 16-17 is 9, and 18 is 10.
        session = new_session()
        session.member(LEAD).scores[AbilityScore.CHA] = charisma

        hire(session)

        assert session.party.retainer_record(MAGE).loyalty == loyalty

    def test_the_command_s_fields_override_the_starting_values(self):
        session = new_session()

        hire(session, loyalty=11, wage_cp_per_day=250, treasure_share_pct=25, xp_share_pct=80, owed_cp=40)

        assert session.party.retainer_record(MAGE) == RetainerRecord(
            member_id=MAGE,
            employer_id=LEAD,
            controller_id=LEAD,
            loyalty=11,
            wage_cp_per_day=250,
            treasure_share_pct=25,
            xp_share_pct=80,
            owed_cp=40,
        )

    @pytest.mark.parametrize("pct", [0, 50, 100])
    def test_a_new_retainer_s_experience_share_is_the_ruleset_s(self, pct):
        session = GameSession.new(build_party(), quiet_adventure(), seed=SEED, ruleset=Ruleset(retainer_xp_pct=pct))
        hire(session)
        assert session.party.retainer_record(MAGE).xp_share_pct == pct

    def test_the_ruleset_s_share_is_50_by_default_and_a_percentage(self):
        assert Ruleset().retainer_xp_pct == 50
        for value in (-1, 101):
            with pytest.raises(ValueError):
                Ruleset(retainer_xp_pct=value)

    def test_the_referee_isn_t_held_to_the_employer_s_charisma_limit(self):
        session = new_session()
        session.member(LEAD).scores[AbilityScore.CHA] = 3
        assert session.party.retainer_limit(LEAD) == 1

        for member_id in (THIEF, CLERIC, MAGE):
            hire(session, member_id)

        assert [member.id for member in session.party.retainers_of(LEAD)] == [THIEF, CLERIC, MAGE]

    def test_a_dead_member_can_be_made_a_retainer_of_a_dead_employer(self):
        session = new_session()
        die(session, LEAD)
        die(session, MAGE)
        assert session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD)).accepted
        assert session.party.retainer_record(MAGE).employer_id == LEAD

    def test_a_companion_enters_a_character_s_service(self):
        session = records_session(companions=[CompanionRecord(member_id=MAGE, controller_id=THIEF, xp_share_pct=75)])

        events = hire(session)

        assert session.party.companions == []
        assert session.party.retainers == [retainer(MAGE, LEAD)], "the retainer's terms start afresh"
        assert events == [
            MemberKindChangedEvent(
                character_id=MAGE, kind=MemberKind.RETAINER, previous_kind=MemberKind.COMPANION, employer_id=LEAD
            ),
            terms(MAGE, LEAD),
            ControlChangedEvent(character_id=MAGE, controller_id=LEAD, previous_controller_id=THIEF),
            LoyaltyChangedEvent(character_id=MAGE, loyalty=7, previous_loyalty=None),
        ]

    def test_a_companion_hired_by_their_controller_reports_no_change_of_control(self):
        session = records_session(companions=[CompanionRecord(member_id=MAGE, controller_id=LEAD)])
        events = hire(session)
        assert not [event for event in events if isinstance(event, ControlChangedEvent)]

    def test_a_new_retainer_s_companions_go_back_to_the_referee(self):
        session = records_session(
            companions=[
                CompanionRecord(member_id=CLERIC, controller_id=THIEF),
                CompanionRecord(member_id=MAGE, controller_id=THIEF),
            ]
        )

        events = hire(session, THIEF, LEAD)

        assert session.party.companions == [CompanionRecord(member_id=CLERIC), CompanionRecord(member_id=MAGE)]
        assert events[-2:] == [
            ControlChangedEvent(character_id=CLERIC, controller_id=None, previous_controller_id=THIEF),
            ControlChangedEvent(character_id=MAGE, controller_id=None, previous_controller_id=THIEF),
        ]
        assert isinstance(events[-3], LoyaltyChangedEvent)


# ---------------------------------------------------------------------- changing a retainer's record


class TestChangingARecord:
    def test_a_change_of_terms_tells_the_players_the_new_terms(self):
        session = new_session()
        hire(session)

        events = assert_free(session, SetRetainer(member_id=MAGE, wage_cp_per_day=300, owed_cp=600))

        assert events == [terms(MAGE, LEAD, wage_cp_per_day=300, owed_cp=600)]
        record = session.party.retainer_record(MAGE)
        assert (record.wage_cp_per_day, record.owed_cp, record.loyalty) == (300, 600, 7)

    def test_a_change_of_loyalty_tells_only_the_referee(self):
        session = new_session()
        hire(session)

        events = assert_free(session, SetRetainer(member_id=MAGE, loyalty=9))

        assert events == [LoyaltyChangedEvent(character_id=MAGE, loyalty=9, previous_loyalty=7)]
        assert [player_copy(event) for event in events] == [None]
        assert session.party.retainer_record(MAGE).loyalty == 9

    @pytest.mark.parametrize(
        "fields",
        [
            {},
            {"employer_id": LEAD},
            {"loyalty": 7},
            {"employer_id": LEAD, "loyalty": 7, "deserting": False},
            {"employer_id": LEAD, "loyalty": 7, **STANDARD},
        ],
        ids=["no field", "the employer", "the loyalty", "three fields", "every field"],
    )
    def test_a_command_that_changes_nothing_is_refused_at_no_cost(self, fields):
        # GrantControl, RevokeControl, and MakePlayerCharacter refuse a command that changes nothing, and so does
        # this one, so a referee's client learns that its ruling was already in force.
        session = new_session()
        hire(session)
        before = session.party.retainer_record(MAGE)
        assert (before.employer_id, before.loyalty) == (LEAD, 7), "precondition: the fields name the record's values"

        assert_refused(session, SetRetainer(member_id=MAGE, **fields), "party.retainer.unchanged", character=MAGE)

        assert session.party.retainer_record(MAGE) == before

    @pytest.mark.parametrize("mode", ALL_MODES)
    def test_a_command_that_changes_nothing_is_refused_in_every_mode(self, mode):
        session = session_in(mode)
        hire(session)
        assert_refused(session, SetRetainer(member_id=MAGE), "party.retainer.unchanged", character=MAGE)

    def test_a_command_with_one_field_that_changes_is_accepted(self):
        session = new_session()
        hire(session)

        events = assert_free(session, SetRetainer(member_id=MAGE, employer_id=LEAD, loyalty=7, owed_cp=1))

        assert events == [RetainerSetEvent(character_id=MAGE, employer_id=LEAD, **{**STANDARD, "owed_cp": 1})]

    def test_a_retainer_who_names_a_bad_employer_is_told_that_before_being_told_nothing_changes(self):
        session = new_session()
        hire(session)
        assert_refused(
            session, SetRetainer(member_id=MAGE, employer_id=MAGE), "party.retainer.own_employer", character=MAGE
        )
        assert_refused(
            session,
            SetRetainer(member_id=MAGE, employer_id=STRANGER),
            "session.command.unknown_member",
            character=STRANGER,
        )

    def test_the_referee_clears_deserting_and_then_gives_control_back(self):
        deserter = retainer(MAGE, LEAD, controller_id=None, deserting=True)
        session = records_session(retainers=[deserter])

        events = assert_free(session, SetRetainer(member_id=MAGE, deserting=False))

        assert events == [terms(MAGE, LEAD, deserting=False)]
        record = session.party.retainer_record(MAGE)
        assert record.deserting is False
        assert record.controller_id is None, "clearing the flag leaves the orders with the referee"

    def test_the_referee_can_set_deserting(self):
        # In an encounter, where a deserter stays until it ends. Outside one the retainer leaves with the command,
        # which test_desertion.py covers.
        session = session_in("encounter")
        hire(session)
        events = assert_free(session, SetRetainer(member_id=MAGE, deserting=True))
        assert events == [terms(MAGE, LEAD, deserting=True)]
        assert session.party.retainer_record(MAGE).deserting is True

    def test_a_new_employer_gets_the_retainer_s_orders(self):
        session = new_session()
        hire(session)

        events = assert_free(session, SetRetainer(member_id=MAGE, employer_id=THIEF))

        assert events == [
            terms(MAGE, THIEF),
            ControlChangedEvent(character_id=MAGE, controller_id=THIEF, previous_controller_id=LEAD),
        ]
        record = session.party.retainer_record(MAGE)
        assert (record.employer_id, record.controller_id, record.loyalty) == (THIEF, THIEF, 7)

    def test_a_retainer_the_referee_runs_stays_with_the_referee_under_a_new_employer(self):
        session = records_session(retainers=[retainer(MAGE, LEAD, controller_id=None)])

        events = assert_free(session, SetRetainer(member_id=MAGE, employer_id=THIEF))

        assert events == [terms(MAGE, THIEF)]
        assert session.party.controller_of(MAGE) is None


# ---------------------------------------------------------------------- the refusals


class TestSetRetainerRefusals:
    def test_an_id_that_is_no_member_is_refused(self):
        session = new_session()
        unknown = "session.command.unknown_member"
        assert_refused(session, SetRetainer(member_id=STRANGER, employer_id=LEAD), unknown, character=STRANGER)
        assert_refused(session, SetRetainer(member_id=MAGE, employer_id=STRANGER), unknown, character=STRANGER)

    def test_nobody_employs_themselves(self):
        session = new_session()
        assert_refused(
            session, SetRetainer(member_id=MAGE, employer_id=MAGE), "party.retainer.own_employer", character=MAGE
        )

    def test_only_a_player_character_employs(self):
        session = records_session(retainers=[retainer(CLERIC, LEAD)], companions=[CompanionRecord(member_id=MAGE)])
        code = "party.retainer.employer_not_player_character"
        assert_refused(
            session, SetRetainer(member_id=THIEF, employer_id=CLERIC), code, character=CLERIC, kind="retainer"
        )
        assert_refused(session, SetRetainer(member_id=THIEF, employer_id=MAGE), code, character=MAGE, kind="companion")
        # The same holds for a retainer's change of employer.
        assert_refused(session, SetRetainer(member_id=CLERIC, employer_id=MAGE), code, character=MAGE, kind="companion")

    def test_a_member_who_is_no_retainer_needs_an_employer(self):
        session = records_session(companions=[CompanionRecord(member_id=MAGE)])
        code = "party.retainer.no_employer"
        assert_refused(session, SetRetainer(member_id=THIEF, loyalty=9), code, character=THIEF)
        assert_refused(session, SetRetainer(member_id=MAGE, wage_cp_per_day=5), code, character=MAGE)

    def test_an_employer_can_t_become_a_retainer(self):
        session = new_session()
        hire(session, MAGE, LEAD)
        assert_refused(
            session, SetRetainer(member_id=LEAD, employer_id=THIEF), "party.retainer.employs_retainers", character=LEAD
        )

    def test_the_checks_run_in_the_documented_order(self):
        doc = SetRetainer.__doc__ or ""
        rejections = doc[doc.index("Rejections:") : doc.index("Events:")]
        listed = [line.strip().split("`")[1] for line in rejections.splitlines() if line.strip().startswith("- `")]
        assert listed == [
            "session.command.unknown_member",
            "party.retainer.own_employer",
            "party.retainer.employer_not_player_character",
            "party.retainer.unchanged",
            "party.retainer.no_employer",
            "party.retainer.employs_retainers",
        ]
        session = new_session()
        hire(session, MAGE, LEAD)
        # An employer who names themselves is told that before being told that they employ retainers.
        assert_refused(
            session, SetRetainer(member_id=LEAD, employer_id=LEAD), "party.retainer.own_employer", character=LEAD
        )


# ---------------------------------------------------------------------- making a player character


class TestMakingAPlayerCharacter:
    def test_a_retainer_becomes_a_player_character(self):
        session = new_session()
        hire(session)

        events = assert_free(session, MakePlayerCharacter(member_id=MAGE))

        assert session.party.retainers == []
        assert session.party.kind_of(MAGE) is MemberKind.PLAYER_CHARACTER
        assert events == [
            MemberKindChangedEvent(
                character_id=MAGE, kind=MemberKind.PLAYER_CHARACTER, previous_kind=MemberKind.RETAINER
            ),
            ControlChangedEvent(character_id=MAGE, controller_id=MAGE, previous_controller_id=LEAD),
        ]
        assert all(player_copy(event) == event for event in events)

    def test_a_companion_becomes_a_player_character(self):
        session = records_session(companions=[CompanionRecord(member_id=MAGE)])

        events = assert_free(session, MakePlayerCharacter(member_id=MAGE))

        assert session.party.companions == []
        assert events == [
            MemberKindChangedEvent(
                character_id=MAGE, kind=MemberKind.PLAYER_CHARACTER, previous_kind=MemberKind.COMPANION
            ),
            ControlChangedEvent(character_id=MAGE, controller_id=MAGE, previous_controller_id=None),
        ]

    def test_the_new_player_character_takes_full_experience(self):
        session = new_session()
        hire(session)
        session.execute(MakePlayerCharacter(member_id=MAGE))

        result = session.execute(AwardXP(character_id=MAGE, amount=100))

        (award,) = [event for event in result.events if isinstance(event, XpAwardedEvent)]
        assert (award.xp_share_pct, award.modified_award) == (100, 100)

    def test_the_new_player_character_can_employ_and_control(self):
        session = records_session(retainers=[retainer(MAGE, LEAD)], companions=[CompanionRecord(member_id=CLERIC)])
        session.execute(MakePlayerCharacter(member_id=MAGE))
        assert session.execute(SetRetainer(member_id=CLERIC, employer_id=MAGE)).accepted
        assert session.party.controller_of(CLERIC) == MAGE

    def test_the_refusals(self):
        session = new_session()
        assert_refused(
            session, MakePlayerCharacter(member_id=STRANGER), "session.command.unknown_member", character=STRANGER
        )
        assert_refused(session, MakePlayerCharacter(member_id=THIEF), "party.kind.unchanged", character=THIEF)


# ---------------------------------------------------------------------- every mode, saves, and replays


class TestEveryMode:
    @pytest.mark.parametrize("mode", ALL_MODES)
    def test_kinds_change_in_every_mode(self, mode):
        session = session_in(mode)

        assert hire(session)
        assert assert_free(session, SetRetainer(member_id=MAGE, loyalty=3))
        assert assert_free(session, MakePlayerCharacter(member_id=MAGE))
        assert session.mode.value == mode

    def test_kinds_change_in_a_tactical_battle(self):
        session = tactical_session()
        assert session.mode is SessionMode.TACTICAL
        assert hire(session)
        assert assert_free(session, MakePlayerCharacter(member_id=MAGE))


class TestSavesAndReplays:
    def played(self) -> GameSession:
        session = new_session()
        hire(session, MAGE, LEAD, loyalty=9, owed_cp=120)
        hire(session, CLERIC, THIEF)
        assert session.execute(SetRetainer(member_id=CLERIC, employer_id=LEAD, owed_cp=30)).accepted
        assert session.execute(MakePlayerCharacter(member_id=MAGE)).accepted
        assert session.execute(AwardXP(character_id=CLERIC, amount=90)).accepted
        return session

    def test_a_save_keeps_the_records(self):
        session = self.played()
        loaded = load_game(json.loads(json.dumps(save_game(session))))
        assert loaded.party.retainers == session.party.retainers
        assert loaded.party.retainers == [retainer(CLERIC, LEAD, owed_cp=30)]
        assert session_state(loaded) == session_state(session)

    def test_a_save_at_every_command_boundary_loads_to_the_same_game(self):
        session = new_session()
        commands = [
            SetRetainer(member_id=MAGE, employer_id=LEAD, loyalty=9),
            SetRetainer(member_id=CLERIC, employer_id=THIEF),
            SetRetainer(member_id=MAGE, owed_cp=75),
            MakePlayerCharacter(member_id=CLERIC),
            RemoveMember(character_id=LEAD),
        ]
        for command in commands:
            assert session.execute(command).accepted
            loaded = load_game(json.loads(json.dumps(save_game(session))))
            assert session_state(loaded) == session_state(session)
            session = loaded
        assert [member.id for member in session.party.members] == [THIEF, CLERIC]

    def test_a_replay_reaches_the_same_state_and_the_same_events(self):
        session = self.played()
        again = replay_game(
            SEED,
            party_to_document(build_party().members),
            quiet_adventure(),
            Ruleset(),
            [json.loads(command.model_dump_json()) for command in session.command_log],
        )
        assert session_state(again) == session_state(session)


# ---------------------------------------------------------------------- removing members


class TestRemovingAnEmployer:
    def test_an_employer_s_retainers_leave_with_them_in_marching_order(self):
        session = new_session()
        hire(session, MAGE, LEAD)
        hire(session, THIEF, LEAD)

        events = assert_free(session, RemoveMember(character_id=LEAD))

        assert [member.id for member in session.party.members] == [CLERIC]
        assert session.party.retainers == []
        assert events == [
            MemberRemovedEvent(character_id=LEAD, name="Brakk", waits_in_town=False),
            MemberRemovedEvent(character_id=THIEF, name="Sable", removed_with=LEAD, waits_in_town=False),
            MemberRemovedEvent(character_id=MAGE, name="Elara", removed_with=LEAD, waits_in_town=False),
        ]
        assert all(player_copy(event) == event for event in events)

    def test_the_ids_of_everyone_who_left_are_retired(self):
        session = new_session()
        hire(session, MAGE, LEAD)
        session.execute(RemoveMember(character_id=LEAD))

        for gone in (LEAD, MAGE):
            assert_refused(
                session, AwardXP(character_id=gone, amount=1), "session.command.unknown_member", character=gone
            )
        added = session.execute(AddMember(character=recruit()))
        assert [event.character_id for event in added.events if isinstance(event, MemberAddedEvent)] == [NEW]

    def test_the_recipient_takes_what_the_retainers_carry_too(self):
        session = new_session()
        hire(session, MAGE, LEAD)
        session.execute(GrantCoins(character_id=LEAD, coins=Coins(gp=10)))
        session.execute(GrantCoins(character_id=MAGE, coins=Coins(gp=7)))
        session.execute(GrantItem(character_id=MAGE, item_id="torch", quantity=2))

        events = assert_free(session, RemoveMember(character_id=LEAD, give_to=THIEF))

        given = [event for event in events if isinstance(event, ItemsGivenEvent)]
        assert [(event.character_id, event.recipient_id) for event in given] == [(LEAD, THIEF), (MAGE, THIEF)]
        thief = session.member(THIEF)
        assert thief.inventory.purse.gp == 17
        assert thief.inventory.carried_item("torch").quantity == 2
        removed = [event for event in events if isinstance(event, MemberRemovedEvent)]
        assert [(event.character_id, event.given_to, event.removed_with) for event in removed] == [
            (LEAD, THIEF, None),
            (MAGE, THIEF, LEAD),
        ]

    def test_treasure_that_leaves_with_a_retainer_doesn_t_change_the_award(self):
        session = new_session()
        hire(session, MAGE, LEAD)
        session.execute(GrantCoins(character_id=MAGE, coins=Coins(gp=40)))
        enter(session)
        session.execute(GrantCoins(character_id=THIEF, coins=Coins(gp=100)))

        assert session.execute(RemoveMember(character_id=LEAD)).accepted
        result = session.execute(TravelToTown())

        (award,) = [event for event in result.events if isinstance(event, AdventureXpAwardEvent)]
        assert award.treasure_xp == 100
        assert award.survivors == (THIEF, CLERIC)

    def test_a_retainer_can_t_take_the_belongings_of_the_employer_they_leave_with(self):
        session = new_session()
        hire(session, MAGE, LEAD)
        assert_refused(
            session,
            RemoveMember(character_id=LEAD, give_to=MAGE),
            "party.remove.recipient_leaves",
            character=MAGE,
            employer=LEAD,
        )

    def test_someone_must_be_left_standing_once_the_retainers_have_gone(self):
        session = new_session()
        for member_id in (THIEF, CLERIC, MAGE):
            hire(session, member_id, LEAD)
        assert_refused(session, RemoveMember(character_id=LEAD), "party.remove.last_standing", character=LEAD)

        session.execute(MakePlayerCharacter(member_id=MAGE))
        die(session, MAGE)
        assert_refused(session, RemoveMember(character_id=LEAD), "party.remove.last_standing", character=LEAD)

    def test_a_quest_item_a_retainer_carries_keeps_the_employer_in_the_party(self):
        session = session_naming(("door_gate", "brass_key"))
        hire(session, MAGE, LEAD)
        grant(session, MAGE, "brass_key")

        assert_refused(
            session,
            RemoveMember(character_id=LEAD),
            "party.remove.carries_quest_item",
            character=MAGE,
            item="brass_key",
        )
        assert session.execute(RemoveMember(character_id=LEAD, give_to=THIEF)).accepted
        assert session.member(THIEF).inventory.carried_item("brass_key") is not None

    def test_promoting_a_retainer_first_keeps_them_in_the_party(self):
        session = new_session()
        hire(session, MAGE, LEAD)
        session.execute(MakePlayerCharacter(member_id=MAGE))

        events = assert_free(session, RemoveMember(character_id=LEAD))

        assert [event.character_id for event in events] == [LEAD]
        assert MAGE in [member.id for member in session.party.members]

    def test_a_removal_with_no_records_reports_what_it_always_has(self):
        session = new_session()
        events = assert_free(session, RemoveMember(character_id=MAGE))
        assert events == [MemberRemovedEvent(character_id=MAGE, name="Elara", waits_in_town=False)]
        assert format_message(events[0]) == "Elara leaves the party."

    def test_the_message_says_whom_a_retainer_left_with(self):
        event = MemberRemovedEvent(character_id=MAGE, name="Elara", removed_with=LEAD)
        assert format_message(event) == f"Elara leaves the party with {LEAD}."
        both = MemberRemovedEvent(character_id=MAGE, name="Elara", removed_with=LEAD, given_to=THIEF)
        assert format_message(both) == f"Elara leaves the party with {LEAD}, and {THIEF} takes their belongings."


class TestRemovingARetainerOrACompanion:
    def test_removing_a_retainer_deletes_their_record_and_leaves_the_employer(self):
        session = new_session()
        hire(session, MAGE, LEAD)

        events = assert_free(session, RemoveMember(character_id=MAGE))

        assert events == [MemberRemovedEvent(character_id=MAGE, name="Elara", waits_in_town=False)]
        assert session.party.retainers == []
        assert LEAD in [member.id for member in session.party.members]

    def test_removing_a_companion_deletes_their_record(self):
        session = records_session(companions=[CompanionRecord(member_id=MAGE, controller_id=LEAD)])
        assert session.execute(RemoveMember(character_id=MAGE)).accepted
        assert session.party.companions == []

    def test_a_leaving_member_s_companions_go_back_to_the_referee(self):
        session = records_session(
            companions=[
                CompanionRecord(member_id=CLERIC, controller_id=LEAD),
                CompanionRecord(member_id=MAGE, controller_id=THIEF),
            ]
        )

        events = assert_free(session, RemoveMember(character_id=LEAD))

        assert events == [
            MemberRemovedEvent(character_id=LEAD, name="Brakk", waits_in_town=False),
            ControlChangedEvent(character_id=CLERIC, controller_id=None, previous_controller_id=LEAD),
        ]
        assert session.party.companions == [
            CompanionRecord(member_id=CLERIC),
            CompanionRecord(member_id=MAGE, controller_id=THIEF),
        ]
        assert [member.id for member in session.party.members] == [THIEF, CLERIC, MAGE]

    def test_a_refused_removal_leaves_every_record_as_it_was(self):
        session = records_session(
            retainers=[retainer(THIEF, LEAD)],
            companions=[CompanionRecord(member_id=CLERIC, controller_id=LEAD), CompanionRecord(member_id=MAGE)],
        )
        assert_refused(
            session,
            RemoveMember(character_id=LEAD, give_to=THIEF),
            "party.remove.recipient_leaves",
            character=THIEF,
            employer=LEAD,
        )
        assert session.party.controller_of(CLERIC) == LEAD

    def test_a_dead_retainer_and_a_dead_companion_stay_members_with_their_records(self):
        session = records_session(retainers=[retainer(MAGE, LEAD)], companions=[CompanionRecord(member_id=CLERIC)])

        die(session, MAGE)
        die(session, CLERIC)

        assert [member.id for member in session.party.members] == [LEAD, THIEF, CLERIC, MAGE]
        assert session.party.kind_of(MAGE) is MemberKind.RETAINER
        assert session.party.kind_of(CLERIC) is MemberKind.COMPANION
        assert [member.id for member in session.party.retainers_of(LEAD)] == [MAGE]
        assert session.party.living_retainers_of(LEAD) == []
        loaded = load_game(json.loads(json.dumps(save_game(session))))
        assert loaded.party == session.party

    def test_a_save_and_a_replay_agree_after_an_employer_leaves(self):
        session = new_session()
        hire(session, MAGE, LEAD)
        session.execute(GrantCoins(character_id=MAGE, coins=Coins(gp=7)))
        assert session.execute(RemoveMember(character_id=LEAD, give_to=THIEF)).accepted

        loaded = load_game(json.loads(json.dumps(save_game(session))))
        again = replay_game(
            SEED,
            party_to_document(build_party().members),
            quiet_adventure(),
            Ruleset(),
            [json.loads(command.model_dump_json()) for command in session.command_log],
        )

        assert session_state(loaded) == session_state(session)
        assert session_state(again) == session_state(session)


# ---------------------------------------------------------------------- adding a member


class TestAddingAMember:
    def test_an_added_member_is_a_player_character_who_gives_their_own_orders(self):
        session = new_session()

        result = session.execute(AddMember(character=recruit()))

        (event,) = result.events
        assert isinstance(event, MemberAddedEvent)
        assert (event.kind, event.controller_id) == (MemberKind.PLAYER_CHARACTER, NEW)
        assert session.party.kind_of(NEW) is MemberKind.PLAYER_CHARACTER
        assert format_message(event) == f"Ylva, a level 1 fighter, joins the party as {NEW}."

    def test_an_event_recorded_before_the_fields_existed_reads_as_a_player_character(self):
        recorded = {
            "event_type": "member_added",
            "code": "session.member.added",
            "visibility": "player",
            "character_id": NEW,
            "name": "Ylva",
            "class_id": "fighter",
            "level": 1,
        }
        event = parse_any_event(recorded)
        assert isinstance(event, MemberAddedEvent)
        assert (event.kind, event.controller_id) == (MemberKind.PLAYER_CHARACTER, NEW)

    @pytest.mark.parametrize(
        ("kind", "controller"),
        [
            (None, NEW),
            (MemberKind.PLAYER_CHARACTER, NEW),
            ("player_character", NEW),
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
    def test_an_event_with_no_controller_gives_the_member_their_own_orders_only_as_a_player_character(
        self, kind, controller
    ):
        # A retainer or a companion never gives their own orders, and `None` is the referee, so a missing key
        # can't be filled with the member's id for either: the party's rules forbid that controller.
        fields = {"character_id": NEW, "name": "Ylva", "class_id": "fighter", "level": 1}
        if kind is not None:
            fields["kind"] = kind

        built = MemberAddedEvent(**fields)
        parsed = parse_any_event({"event_type": "member_added", **json.loads(json.dumps(fields))})

        assert built.controller_id == controller
        assert isinstance(parsed, MemberAddedEvent)
        assert parsed.controller_id == controller

    @pytest.mark.parametrize("kind", list(MemberKind))
    def test_an_event_that_states_the_controller_keeps_it_for_every_kind(self, kind):
        fields = dict(character_id=NEW, name="Ylva", class_id="fighter", level=1, kind=kind)
        for controller in (None, LEAD):
            event = MemberAddedEvent(**fields, controller_id=controller)
            assert event.controller_id == controller
            assert parse_any_event(event.model_dump(mode="json")) == event

    def test_the_event_can_say_a_companion_joined_under_the_referee(self):
        # The command that adds a companion comes later. Its event is this one, with these fields.
        event = MemberAddedEvent(
            character_id=NEW, name="Ylva", class_id="fighter", level=1, kind=MemberKind.COMPANION, controller_id=None
        )
        assert event.controller_id is None
        assert parse_any_event(event.model_dump(mode="json")) == event
        assert format_message(event) == f"Ylva, a level 1 fighter, joins the party as {NEW}, a companion."


def test_only_a_member_can_be_given_a_companion_record():
    # The internal step that `JoinParty` takes once it has appended the member.
    from osrlib.crawl.party import _put_companion

    session = new_session(build_adventure(wandering_chance=0))
    assert session.execute(AddMember(character=recruit())).accepted

    _put_companion(session.party, CompanionRecord(member_id=NEW))

    assert session.party.companions == [CompanionRecord(member_id=NEW)]
    assert session.party.kind_of(NEW) is MemberKind.COMPANION
    with pytest.raises(ValueError, match="records are inconsistent"):
        _put_companion(session.party, CompanionRecord(member_id=STRANGER))
    assert session.party.companions == [CompanionRecord(member_id=NEW)]

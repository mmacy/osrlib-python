"""`CheckLoyalty`: a loyalty check a referee or an adventure's trigger calls for.

`Retainers.md`: "To make a loyalty check, the referee should roll 2d6 against the retainer’s loyalty. If the roll is
lower than or equal to the retainer’s loyalty, the check succeeds." The SRD has the check made "In situations of
unexpectedly great danger", and leaves the situations to the referee, so the command rolls one wherever the referee
sends it. A retainer who fails deserts, exactly as one who fails a check the session rolls itself, which
`test_desertion.py` covers.
"""

import json

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from crawl_fixtures import build_adventure, build_party, says_loyalty
from osrlib.core.character import party_to_document
from osrlib.core.combat import incapacitated
from osrlib.core.events import LoyaltyCheckedEvent, Visibility
from osrlib.core.retainers import LOYALTY_STREAM, check_loyalty
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import validate_adventure
from osrlib.crawl.commands import (
    CONSEQUENCE_COMMAND_CLASSES,
    CheckLoyalty,
    CompleteQuest,
    DamageMember,
    EngageBattle,
    SessionMode,
    SetFlag,
    SetMemberCondition,
    SetRetainer,
    parse_command,
)
from osrlib.crawl.events import MemberRemovedEvent, NoteRecordedEvent, player_copy
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.party import CompanionRecord, MemberKind, _stands
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import RETAINERS_SELECTOR, FlagSetPattern, TownEnteredPattern, TriggerSpec
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.persistence import load_game, replay_game, save_game, session_state
from test_add_member import SEED, new_session, session_in, stream_states
from test_crawl_properties import command_strategy
from test_member_control import STRANGER, assert_refused, records_session
from test_party_records import CLERIC, LEAD, MAGE, THIEF, party_with, retainer
from test_tactical_battle import ALL_RULESETS, RULESET_IDS, tactical_session
from test_treasure_baselines import baselines_hold

PLAYED_MODES = ("town", "exploring", "encounter", "battle")
"""The modes of the abstract game that accept the command. A tactical battle has its own test."""


def hire(session: GameSession, member_id: str = MAGE, employer_id: str = LEAD, loyalty: int = 7) -> None:
    result = session.execute(SetRetainer(member_id=member_id, employer_id=employer_id, loyalty=loyalty))
    assert result.accepted, result.rejections


def loyalty_state(session: GameSession):
    return stream_states(session).get(LOYALTY_STREAM.value)


def checks(result) -> list[LoyaltyCheckedEvent]:
    return [event for event in result.events if isinstance(event, LoyaltyCheckedEvent)]


# ---------------------------------------------------------------------- the command


class TestTheCommand:
    def test_it_is_a_referee_command_with_a_modifier_of_nothing_by_default(self):
        command = CheckLoyalty(member_id=MAGE)
        assert (command.command_type, command.modifier) == ("check_loyalty", 0)
        assert (CheckLoyalty.__doc__ or "").startswith("Referee:")
        assert parse_command(json.loads(command.model_dump_json())) == command

    @pytest.mark.parametrize("modifier", [-13, 13, 1.5, "2", True])
    def test_a_modifier_is_a_whole_number_from_minus_12_to_12(self, modifier):
        with pytest.raises(ValidationError):
            CheckLoyalty(member_id=MAGE, modifier=modifier)

    def test_an_empty_member_id_fails_validation(self):
        with pytest.raises(ValidationError):
            CheckLoyalty(member_id="")

    def test_it_is_legal_wherever_the_game_is_being_played(self):
        assert CheckLoyalty.allowed_modes == frozenset(
            mode for mode in SessionMode if not mode.terminal and mode is not SessionMode.RETURNING
        )

    def test_it_orders_nobody(self):
        session = records_session(retainers=[retainer(MAGE, LEAD)])
        assert session.ordered_members(CheckLoyalty(member_id=MAGE)) == ()


# ---------------------------------------------------------------------- the roll


class TestTheRoll:
    @pytest.mark.parametrize("mode", PLAYED_MODES)
    def test_it_rolls_the_kernel_s_check_on_the_loyalty_stream(self, mode):
        session = session_in(mode)
        hire(session, loyalty=12)
        before = stream_states(session)
        rounds = session.clock.rounds

        result = session.execute(CheckLoyalty(member_id=MAGE))

        stream = RngStreams(master_seed=session.master_seed).get(LOYALTY_STREAM)
        assert result.events == check_loyalty(MAGE, 12, cause="ruling", stream=stream).events
        after = stream_states(session)
        assert {name for name in after if after[name] != before.get(name)} == {LOYALTY_STREAM.value}
        assert after[LOYALTY_STREAM.value] == stream.export_state().model_dump(mode="json")
        assert session.clock.rounds == rounds, "the check takes no time"
        assert session.mode.value == mode

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_it_rolls_in_a_tactical_battle(self, ruleset):
        session = tactical_session(ruleset)
        hire(session, loyalty=12)
        result = session.execute(CheckLoyalty(member_id=MAGE))
        assert result.accepted
        assert [(event.cause, event.passed) for event in checks(result)] == [("ruling", True)]

    def test_the_modifier_is_added_to_the_score_the_roll_is_compared_with(self):
        for modifier, passed in ((12, True), (-12, False)):
            session = session_in("encounter")
            hire(session, loyalty=7)
            result = session.execute(CheckLoyalty(member_id=MAGE, modifier=modifier))
            (check,) = checks(result)
            assert (check.loyalty, check.modifier, check.passed) == (7, modifier, passed)
            assert session.party.retainer_record(MAGE).loyalty == 7, "the score itself doesn't change"
            assert session.party.retainer_record(MAGE).deserting is not passed

    def test_a_retainer_who_passes_carries_on_and_the_players_see_nothing(self):
        session = session_in("exploring")
        hire(session)
        before = session.party.retainer_record(MAGE)

        result = session.execute(CheckLoyalty(member_id=MAGE, modifier=12))

        (check,) = result.events
        assert check.visibility is Visibility.REFEREE and player_copy(check) is None
        assert session.party.retainer_record(MAGE) == before

    def test_it_rolls_every_time_it_is_sent_and_is_no_part_of_a_battle_s_own_checks(self):
        session = session_in("encounter")
        hire(session, loyalty=12)
        assert session.execute(SetRetainer(member_id=CLERIC, employer_id=LEAD, loyalty=12)).accepted
        assert session.execute(EngageBattle()).accepted
        for _ in range(3):
            assert len(checks(session.execute(CheckLoyalty(member_id=MAGE)))) == 1
        assert session.battle.peril.checked == {}

        fallen = session.execute(DamageMember(character_id=LEAD, amount=999))

        assert [(event.retainer_id, event.cause) for event in checks(fallen)] == [
            (CLERIC, "employer_fell"),
            (MAGE, "employer_fell"),
        ]

    def test_it_rolls_with_the_session_s_own_checks_turned_off(self):
        session = GameSession.new(
            build_party(), build_adventure(wandering_chance=0), seed=SEED, ruleset=Ruleset(retainer_peril_checks=False)
        )
        hire(session)
        result = session.execute(CheckLoyalty(member_id=MAGE, modifier=-12))
        assert [type(event) for event in result.events][-1] is MemberRemovedEvent

    @pytest.mark.parametrize("condition", ["asleep", "paralysed", "petrified"])
    def test_a_retainer_who_can_t_act_can_still_be_made_to_check(self, condition):
        session = session_in("exploring")
        hire(session)
        assert session.execute(SetMemberCondition(character_id=MAGE, condition=condition)).accepted

        result = session.execute(CheckLoyalty(member_id=MAGE, modifier=-12))

        assert result.accepted
        assert session.party.retainer_record(MAGE).deserting is True
        assert not [event for event in result.events if isinstance(event, MemberRemovedEvent)], "they can't walk yet"


# ---------------------------------------------------------------------- refusals


class TestRefusals:
    def refuse(self, session: GameSession, command: CheckLoyalty, code: str, **params) -> None:
        assert_refused(session, command, code, **params)
        assert loyalty_state(session) is None, "a refusal doesn't even create the stream"
        assert LOYALTY_STREAM.value not in save_game(session)["payload"]["run"]["rng_streams"]

    @pytest.mark.parametrize("mode", PLAYED_MODES)
    def test_an_unknown_member(self, mode):
        session = session_in(mode)
        hire(session)
        self.refuse(session, CheckLoyalty(member_id=STRANGER), "session.command.unknown_member", character=STRANGER)

    @pytest.mark.parametrize("mode", PLAYED_MODES)
    def test_a_player_character(self, mode):
        session = session_in(mode)
        hire(session)
        self.refuse(
            session,
            CheckLoyalty(member_id=LEAD),
            "party.loyalty.not_a_retainer",
            character=LEAD,
            kind=MemberKind.PLAYER_CHARACTER.value,
        )

    def test_a_companion(self):
        session = GameSession.new(
            party_with(companions=[CompanionRecord(member_id=THIEF, controller_id=None)]),
            build_adventure(wandering_chance=0),
            seed=SEED,
        )
        self.refuse(
            session,
            CheckLoyalty(member_id=THIEF),
            "party.loyalty.not_a_retainer",
            character=THIEF,
            kind=MemberKind.COMPANION.value,
        )

    def test_a_dead_retainer(self):
        session = records_session(retainers=[retainer(MAGE, LEAD)])
        session.ruleset = Ruleset(retainer_peril_checks=False)
        assert session.execute(DamageMember(character_id=MAGE, amount=999)).accepted
        self.refuse(session, CheckLoyalty(member_id=MAGE), "party.member.dead", character=MAGE)

    def test_a_retainer_who_is_deserting_already(self):
        session = session_in("encounter")
        hire(session)
        assert session.execute(SetRetainer(member_id=MAGE, deserting=True)).accepted
        self.refuse(session, CheckLoyalty(member_id=MAGE), "party.loyalty.already_deserting", character=MAGE)

    @pytest.mark.parametrize("mode", ["game_over", "victory"])
    def test_a_session_that_has_ended(self, mode):
        session = session_in(mode)
        result = session.execute(CheckLoyalty(member_id=MAGE))
        assert [rejection.code for rejection in result.rejections] == ["session.command.wrong_mode"]
        assert loyalty_state(session) is None

    def test_the_checks_come_in_the_documented_order(self):
        doc = CheckLoyalty.__doc__ or ""
        listed = [
            line.strip().split("`")[1]
            for line in doc[doc.index("Rejections:") : doc.index("Events:")].splitlines()
            if line.strip().startswith("- `")
        ]
        assert listed == [
            "session.command.wrong_mode",
            "session.command.unknown_member",
            "party.loyalty.not_a_retainer",
            "party.member.dead",
            "party.loyalty.already_deserting",
        ]


# ---------------------------------------------------------------------- an adventure's trigger


def danger(*consequences, repeatable: bool = True):
    """The stock delve with a trigger that fires the consequences when the `danger` flag is set."""
    trigger = TriggerSpec(
        id="danger", when=FlagSetPattern(key="danger"), consequences=consequences, repeatable=repeatable
    )
    return build_adventure(wandering_chance=0).model_copy(update={"triggers": (trigger,)})


def game(adventure, *retainers) -> GameSession:
    session = GameSession.new(party_with(retainers), adventure, seed=SEED)
    session.register_listener(Interpreter(session))
    return session


class TestAsAnAuthoredConsequence:
    def test_it_is_on_the_consequence_surface(self):
        assert CheckLoyalty in CONSEQUENCE_COMMAND_CLASSES
        assert RETAINERS_SELECTOR == "@retainers"

    def test_the_selector_passes_validation_and_a_member_id_does_not(self):
        adventure = danger(CheckLoyalty(member_id=RETAINERS_SELECTOR, modifier=-1))
        validate_adventure(adventure, load_monsters(), load_equipment())
        for member_id in (MAGE, "@party", "@first", "@carrier"):
            with pytest.raises(ContentValidationError, match="addresses '@retainers'"):
                validate_adventure(danger(CheckLoyalty(member_id=member_id)), load_monsters(), load_equipment())

    def test_a_quest_s_reward_is_validated_the_same(self):
        quest = QuestSpec(
            id="oath",
            name="The oath",
            objectives=(ObjectiveSpec(id="home", name="Home", when=TriggerClause(pattern=TownEnteredPattern())),),
            rewards=(CheckLoyalty(member_id=MAGE),),
        )
        adventure = build_adventure(wandering_chance=0).model_copy(update={"quests": (quest,)})
        with pytest.raises(ContentValidationError, match="reward 0 names member"):
            validate_adventure(adventure, load_monsters(), load_equipment())

    def test_every_retainer_who_can_check_does_in_marching_order(self):
        adventure = danger(CheckLoyalty(member_id=RETAINERS_SELECTOR, modifier=12))
        session = game(adventure, retainer(MAGE, LEAD), retainer(THIEF, LEAD), retainer(CLERIC, LEAD))
        # A dead retainer and one who is deserting already are left out, as the command would refuse them.
        session.ruleset = Ruleset(retainer_peril_checks=False)
        assert session.execute(DamageMember(character_id=CLERIC, amount=999)).accepted

        result = session.execute(SetFlag(key="danger", value=True))

        assert [(event.retainer_id, event.modifier, event.cause) for event in checks(result)] == [
            (THIEF, 12, "ruling"),
            (MAGE, 12, "ruling"),
        ]
        logged = [command for command in session.command_log if isinstance(command, CheckLoyalty)]
        assert [command.member_id for command in logged] == [THIEF, MAGE], "the log holds the expanded copies"
        assert not [event for event in result.events if isinstance(event, NoteRecordedEvent)]

    def test_a_retainer_who_fails_deserts_and_leaves(self):
        adventure = danger(CheckLoyalty(member_id=RETAINERS_SELECTOR, modifier=-12))
        session = game(adventure, retainer(MAGE, LEAD), retainer(CLERIC, LEAD))

        result = session.execute(SetFlag(key="danger", value=True))

        assert [event.character_id for event in result.events if isinstance(event, MemberRemovedEvent)] == [
            CLERIC,
            MAGE,
        ]
        assert [member.id for member in session.party.members] == [LEAD, THIEF]

    def test_a_party_with_no_retainers_checks_nothing_and_rolls_nothing(self):
        adventure = danger(CheckLoyalty(member_id=RETAINERS_SELECTOR, modifier=-12))
        session = game(adventure)
        before = stream_states(session)

        result = session.execute(SetFlag(key="danger", value=True))

        assert result.accepted
        assert not checks(result)
        assert not [event for event in result.events if isinstance(event, NoteRecordedEvent)]
        assert not [command for command in session.command_log if isinstance(command, CheckLoyalty)]
        assert stream_states(session) == before
        assert loyalty_state(session) is None

    def test_a_replay_of_the_log_reaches_the_same_state(self):
        adventure = danger(CheckLoyalty(member_id=RETAINERS_SELECTOR, modifier=-12))
        session = new_session(adventure)
        session.register_listener(Interpreter(session))
        hire(session)
        hire(session, CLERIC, THIEF, loyalty=9)
        assert session.execute(SetFlag(key="danger", value=True)).accepted
        assert [member.id for member in session.party.members] == [LEAD, THIEF]

        again = replay_game(
            SEED,
            party_to_document(build_party().members),
            adventure,
            Ruleset(),
            [json.loads(command.model_dump_json()) for command in session.command_log],
        )

        # The replay runs no listener, so it keeps no listener's state, and everything else is the same game.
        replayed, played = session_state(again), session_state(session)
        assert (
            replayed["adventure_state"].pop("listener_state") == {} != played["adventure_state"].pop("listener_state")
        )
        assert replayed == played

    def test_a_check_paid_as_a_quest_s_reward_runs_inside_the_completion(self):
        quest = QuestSpec(
            id="oath",
            name="The oath",
            objectives=(ObjectiveSpec(id="home", name="Home", when=TriggerClause(pattern=TownEnteredPattern())),),
            rewards=(CheckLoyalty(member_id=RETAINERS_SELECTOR, modifier=-12),),
        )
        adventure = build_adventure(wandering_chance=0).model_copy(update={"quests": (quest,)})
        session = GameSession.new(party_with([retainer(MAGE, LEAD)]), adventure, seed=SEED)

        result = session.execute(CompleteQuest(quest_id="oath", grant_rewards=True))

        assert result.accepted, result.rejections
        assert [event.character_id for event in result.events if isinstance(event, MemberRemovedEvent)] == [MAGE]
        assert [member.id for member in session.party.members] == [LEAD, THIEF, CLERIC]


# ---------------------------------------------------------------------- what the players never see


class TestTheRollIsTheReferees:
    def test_no_player_s_copy_of_a_checked_session_s_events_states_a_roll_or_a_score(self):
        session = session_in("encounter")
        hire(session, loyalty=11)
        hire(session, CLERIC, LEAD, loyalty=11)
        assert session.execute(CheckLoyalty(member_id=MAGE, modifier=1)).accepted
        assert session.execute(CheckLoyalty(member_id=CLERIC, modifier=-12)).accepted
        assert session.execute(DamageMember(character_id=LEAD, amount=999)).accepted

        rolled = [event for event in session.event_log if isinstance(event, LoyaltyCheckedEvent)]
        assert len(rolled) == 3
        assert all(player_copy(event) is None for event in rolled)
        for event in session.event_log:
            copy = player_copy(event)
            if copy is not None:
                assert "loyal" not in copy.model_dump_json()
        assert not says_loyalty(session.view(Visibility.PLAYER).model_dump_json())

    def test_a_loaded_game_keeps_the_secret(self):
        session = session_in("encounter")
        hire(session, loyalty=11)
        assert session.execute(CheckLoyalty(member_id=MAGE, modifier=-12)).accepted
        loaded = load_game(json.loads(json.dumps(save_game(session))))
        assert not says_loyalty(loaded.view(Visibility.PLAYER).model_dump_json())
        for entry in loaded.event_log:
            copy = player_copy(entry)
            if copy is not None:
                text = copy.model_dump_json() if hasattr(copy, "model_dump_json") else json.dumps(copy)
                assert "loyal" not in text


# ---------------------------------------------------------------------- fuzzed sequences


def no_deserter_lingers(session: GameSession) -> None:
    """With no encounter open, the only deserters in the party are the ones who can't leave."""
    if session.mode not in (SessionMode.TOWN, SessionMode.EXPLORING):
        return
    for record in session.party.retainers:
        if not record.deserting:
            continue
        member = session.party.member(record.member_id)
        others = [other for other in session.party.members if other is not member]
        assert incapacitated(member) or not any(_stands(other) for other in others), record.member_id


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    seed=st.integers(min_value=0, max_value=2**32),
    mode=st.sampled_from(PLAYED_MODES),
    checks_on=st.booleans(),
    commands=st.lists(command_strategy(), min_size=1, max_size=20),
)
def test_fuzzed_sequences_with_retainers_never_raise_and_round_trip(seed, mode, checks_on, commands):
    session = session_in(mode)
    session.ruleset = Ruleset(retainer_peril_checks=checks_on)
    session.streams = RngStreams(master_seed=seed)
    session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD, loyalty=6))
    session.execute(SetRetainer(member_id=CLERIC, employer_id=LEAD, loyalty=8))
    for command in commands:
        had_retainers = bool(session.party.retainers)
        before = loyalty_state(session)
        result = session.execute(command)
        if not result.accepted:
            continue
        no_deserter_lingers(session)
        # Removals, desertions, joinings, and wages never take the treasure snapshot below zero.
        baselines_hold(session)
        if not had_retainers and before is None and not isinstance(command, SetRetainer):
            assert loyalty_state(session) is None, "a party with no retainers rolls no loyalty check"
        document = json.loads(json.dumps(save_game(session)))
        loaded = load_game(document)
        assert session_state(loaded) == session_state(session)
        for event in result.events:
            copy = player_copy(event)
            if copy is not None:
                assert "loyal" not in copy.model_dump_json()


@pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
@settings(
    max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture]
)
@given(commands=st.lists(command_strategy(), min_size=1, max_size=20))
def test_fuzzed_tactical_battles_with_retainers_never_raise_and_round_trip(ruleset, commands):
    session = tactical_session(ruleset)
    session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD, loyalty=6))
    session.execute(SetRetainer(member_id=CLERIC, employer_id=LEAD, loyalty=8))
    for command in commands:
        result = session.execute(command)
        if not result.accepted:
            continue
        no_deserter_lingers(session)
        baselines_hold(session)
        loaded = load_game(json.loads(json.dumps(save_game(session))))
        assert session_state(loaded) == session_state(session)

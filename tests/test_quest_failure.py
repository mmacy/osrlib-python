"""A quest can fail (#858).

An author writes a `failure` clause on a [`QuestSpec`][osrlib.crawl.quests.QuestSpec], and the interpreter issues a
`FailQuest` when an event matches it while the quest is active. The rules these tests state:

- `failed` is final. The objectives stop changing, the rewards aren't paid, and every quest command is refused.
- The failure clause is checked before the objectives, so one event that matches both fails the quest. When one command
  leads to a completion and a failure, whichever the interpreter reaches first stands.
- The clause is read only while the quest is active. An event that matches it earlier does nothing, and an event that
  matches the activation and the failure starts the quest and fails it.
- Triggers, and quests listed earlier, act on an event before the failure clause is checked, so what they do can fail
  the quest or complete it first.
- `FailQuest` is a referee command like the other quest commands: a refusal costs nothing, and a replay of the log
  rebuilds the state.
- The players see a failed quest in `PlayerView.quests`, and never the clause.
"""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from crawl_fixtures import QUEST_COMPLETION, QUEST_ID, QUEST_NAME, QUEST_OFFER, QUEST_RECOVER, QUEST_RETURN
from crawl_fixtures import build_fetch_quest as build_quest
from osrlib.core.events import Visibility
from osrlib.crawl.adventure import Adventure, validate_adventure
from osrlib.crawl.commands import (
    CONSEQUENCE_COMMAND_CLASSES,
    ActivateQuest,
    AdvanceTime,
    AwardXP,
    CompleteObjective,
    CompleteQuest,
    FailQuest,
    GrantItem,
    RevealObjective,
    SessionMode,
    SetFlag,
)
from osrlib.crawl.events import JournalEntryAddedEvent, QuestFailedEvent
from osrlib.crawl.gates import FlagEqualsCondition, HasItemCondition
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import GameSession, JournalEntry, ObjectiveState
from osrlib.crawl.triggers import (
    PARTY_SELECTOR,
    DawnDuskPattern,
    DungeonEnteredPattern,
    FlagSetPattern,
    TimeElapsedPattern,
    TriggerSpec,
)
from osrlib.crawl.views import QuestView
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game, session_state
from test_add_member import frozen_state, stream_states
from test_interpreter import errand, flag_clause, issued, notes, played, replayed, with_quests, with_triggers

FAILURE = "The idol is in pieces, and Sister Halda will hear of it."
SPEAKER = "Sister Halda"

SAVE_2_16_0 = Path(__file__).parent / "saves" / "authored_quest_2.16.0.json"
"""A save written by osrlib 2.16.0, before quests could fail, of the fetch quest, completed."""


def losing(**overrides) -> QuestSpec:
    """The errand with a reward, and a failure clause that a write of the flag `lost` matches."""
    fields = {
        "failure": flag_clause("lost"),
        "rewards": (AwardXP(character_id=PARTY_SELECTOR, amount=50),),
        "narrative": NarrativeBlock(offer="Go.", completion="Done.", failure=FAILURE, speaker=SPEAKER),
    }
    return errand(**(fields | overrides))


def writes(session: GameSession, *keys: str) -> None:
    """Write each flag in turn, each with its own command."""
    for key in keys:
        assert session.execute(SetFlag(key=key, value=True)).accepted


def by_hand(quest: QuestSpec | None = None) -> GameSession:
    """A session of the fetch quest with no interpreter, so only the test's commands move the quest."""
    from crawl_fixtures import build_party

    return GameSession.new(build_party(), with_quests(quest or build_quest()), seed=19)


class TestTheDocument:
    def test_a_quest_without_the_clause_has_none_and_a_document_from_before_it_parses(self):
        quest = build_quest()
        assert quest.failure is None
        payload = quest.model_dump(mode="json")
        del payload["failure"]
        del payload["narrative"]["failure"]
        assert QuestSpec.model_validate(payload) == quest

    def test_the_clause_round_trips(self):
        quest = losing()
        assert QuestSpec.model_validate(quest.model_dump(mode="json")) == quest

    def test_the_clause_can_t_consume(self):
        with pytest.raises(ValidationError, match="cannot consume"):
            TriggerClause(
                pattern=FlagSetPattern(key="x"), conditions=(HasItemCondition(item_id="torch", consumes=True),)
            )

    def test_an_adventure_can_t_fail_a_quest_as_a_consequence(self):
        assert FailQuest not in CONSEQUENCE_COMMAND_CLASSES
        trigger = {
            "id": "spite",
            "when": {"pattern_type": "town_entered"},
            "consequences": [FailQuest(quest_id="errand").model_dump(mode="json")],
        }
        with pytest.raises(ValidationError):
            TriggerSpec.model_validate(trigger)

    def test_validate_adventure_names_every_unresolved_reference_of_the_clause(self):
        clause = TriggerClause(
            pattern=DungeonEnteredPattern(dungeon_id="atlantis"), conditions=(HasItemCondition(item_id="jade_idol"),)
        )
        with pytest.raises(ContentValidationError) as raised:
            validate_adventure(with_quests(errand(failure=clause)), load_monsters(), load_equipment())
        assert "quest 'errand' failure: pattern references unknown dungeon 'atlantis'" in str(raised.value)
        assert "quest 'errand' failure: condition references unknown item 'jade_idol'" in str(raised.value)

    def test_a_resolved_clause_validates(self):
        validate_adventure(with_quests(losing()), load_monsters(), load_equipment())

    def test_a_dawn_clause_needs_a_day_with_a_dawn(self):
        document = with_quests(errand(failure=TriggerClause(pattern=DawnDuskPattern(moment="dawn")))).model_dump(
            mode="json"
        )
        assert Adventure.model_validate(document)
        with pytest.raises(ValidationError, match="quest 'errand' failure waits for dawn"):
            Adventure.model_validate(document | {"dawn_hour": 0, "dusk_hour": 24})


class TestTheWalk:
    def test_a_match_fails_the_quest_and_pays_nothing(self):
        session = played(with_quests(losing()))
        writes(session, "start", "done-1", "lost")
        assert session.quests["errand"].status == "failed"
        assert issued(session, "quest:errand") == ["activate_quest", "complete_objective", "fail_quest"]

    def test_nothing_advances_after_the_failure(self):
        session = played(with_quests(losing()))
        writes(session, "start", "lost")
        before = session.quests["errand"].model_copy(deep=True)
        writes(session, "hint", "done-1", "done-2", "start", "lost")
        assert session.quests["errand"] == before
        assert issued(session, "quest:errand") == ["activate_quest", "fail_quest"]
        assert notes(session) == []

    def test_a_quest_with_no_clause_never_fails(self):
        session = played(with_quests(errand()))
        writes(session, "start", "lost")
        assert session.quests["errand"].status == "active"

    def test_the_clause_reads_its_conditions(self):
        clause = TriggerClause(
            pattern=FlagSetPattern(key="lost"), conditions=(FlagEqualsCondition(key="grace", value=False),)
        )
        session = played(with_quests(losing(failure=clause)))
        writes(session, "start", "lost")
        assert session.quests["errand"].status == "active"
        assert session.execute(SetFlag(key="grace", value=False)).accepted
        writes(session, "lost")
        assert session.quests["errand"].status == "failed"

    @pytest.mark.parametrize("completion", ["all", "any"])
    def test_an_event_that_matches_the_last_objective_too_fails_the_quest(self, completion):
        quest = losing(objectives=(ObjectiveSpec(id="only", when=flag_clause("lost")),), completion=completion)
        session = played(with_quests(quest))
        writes(session, "start", "lost")
        assert session.quests["errand"].status == "failed"
        assert session.quests["errand"].objectives["only"] == ObjectiveState(revealed=True, complete=False)
        assert issued(session, "quest:errand") == ["activate_quest", "fail_quest"]

    @pytest.mark.parametrize(("first", "second", "status"), [("lost", "won", "failed"), ("won", "lost", "completed")])
    def test_between_two_events_the_earlier_decides(self, first, second, status):
        # One command, whose trigger writes both flags in this order.
        both = TriggerSpec(
            id="both",
            when=FlagSetPattern(key="go"),
            consequences=(SetFlag(key=first, value=True), SetFlag(key=second, value=True)),
        )
        quest = losing(objectives=(ObjectiveSpec(id="only", when=flag_clause("won")),))
        session = played(with_quests(quest, adventure=with_triggers(both)))
        writes(session, "start", "go")
        assert session.quests["errand"].status == status
        assert ("award_xp" in issued(session, "quest:errand")) == (status == "completed")

    def test_a_trigger_s_consequence_fails_the_quest_before_the_event_reaches_its_objective(self):
        # Triggers run first, so the flag the trigger writes fails the quest before `done` is checked against it.
        spoiler = TriggerSpec(
            id="spoiler", when=FlagSetPattern(key="done"), consequences=(SetFlag(key="lost", value=True),)
        )
        quest = losing(objectives=(ObjectiveSpec(id="only", when=flag_clause("done")),))
        session = played(with_quests(quest, adventure=with_triggers(spoiler)))
        writes(session, "start", "done")
        assert session.quests["errand"].status == "failed"

    def test_a_trigger_s_consequence_on_the_failure_s_event_can_complete_the_quest_first(self):
        rescue = TriggerSpec(
            id="rescue", when=FlagSetPattern(key="lost"), consequences=(SetFlag(key="won", value=True),)
        )
        quest = losing(objectives=(ObjectiveSpec(id="only", when=flag_clause("won")),))
        session = played(with_quests(quest, adventure=with_triggers(rescue)))
        writes(session, "start", "lost")
        assert session.quests["errand"].status == "completed"
        assert "award_xp" in issued(session, "quest:errand") and "fail_quest" not in issued(session, "quest:errand")

    def test_an_earlier_quest_s_reward_on_the_failure_s_event_can_complete_the_quest_first(self):
        first = errand(
            id="first",
            activation=None,
            objectives=(ObjectiveSpec(id="only", when=flag_clause("lost")),),
            rewards=(SetFlag(key="won", value=True),),
        )
        quest = losing(activation=None, objectives=(ObjectiveSpec(id="only", when=flag_clause("won")),))
        for quests, status in (((first, quest), "completed"), ((quest, first), "failed")):
            session = played(with_quests(*quests))
            writes(session, "lost")
            assert session.quests["errand"].status == status

    def test_a_match_while_inactive_does_nothing_then_or_later(self):
        session = played(with_quests(losing()))
        writes(session, "lost")
        assert session.quests["errand"].status == "inactive"
        writes(session, "start")
        assert session.quests["errand"].status == "active", "the interpreter doesn't look back at the earlier event"
        writes(session, "lost")
        assert session.quests["errand"].status == "failed"

    def test_a_flag_in_the_activation_s_conditions_keeps_a_lost_quest_from_starting(self):
        # The guide's advice for a failure that can come before the quest starts.
        record = TriggerSpec(
            id="record", when=FlagSetPattern(key="lost"), consequences=(SetFlag(key="too-late", value=True),)
        )
        start = TriggerClause(
            pattern=FlagSetPattern(key="start"),
            conditions=(FlagEqualsCondition(key="too-late", value=True, negate=True),),
        )
        quest = losing(activation=start)
        session = played(with_quests(quest, adventure=with_triggers(record)))
        writes(session, "lost", "start")
        assert session.quests["errand"].status == "inactive"
        session = played(with_quests(quest, adventure=with_triggers(record)))
        writes(session, "start")
        assert session.quests["errand"].status == "active"

    def test_an_event_that_matches_the_activation_and_the_failure_starts_and_fails_the_quest(self):
        session = played(with_quests(losing(failure=flag_clause("start"))))
        result = session.execute(SetFlag(key="start", value=True))
        assert [event.code for event in result.events] == [
            "session.flag.set",
            "session.quest.activated",
            "session.quest.failed",
        ]
        assert session.quests["errand"].status == "failed"

    def test_a_reward_that_matches_the_clause_can_t_fail_the_completed_quest(self):
        quest = losing(
            objectives=(ObjectiveSpec(id="only", when=flag_clause("won")),), rewards=(SetFlag(key="lost", value=True),)
        )
        session = played(with_quests(quest))
        writes(session, "start", "won")
        assert session.flags["lost"] is True
        assert session.quests["errand"].status == "completed"

    def test_time_running_out_fails_a_quest(self):
        clause = TriggerClause(pattern=TimeElapsedPattern(turns=3, since_flag="start"))
        session = played(with_quests(losing(failure=clause)))
        writes(session, "start")
        assert session.execute(AdvanceTime(n=2, unit="turn")).accepted
        assert session.quests["errand"].status == "active"
        assert session.execute(AdvanceTime(n=1, unit="turn")).accepted
        assert session.quests["errand"].status == "failed"

    def test_a_failure_past_the_depth_limit_is_a_note_and_the_quest_stays_active(self):
        links = tuple(
            TriggerSpec(
                id=f"chain-{step}",
                when=FlagSetPattern(key=f"step{step}"),
                consequences=(SetFlag(key=f"step{step + 1}", value=True),),
            )
            for step in range(1, 6)
        )
        quest = losing(
            activation=None,
            failure=flag_clause("step6"),
            objectives=(ObjectiveSpec(id="only", when=flag_clause("step6")),),
        )
        session = played(with_quests(quest, adventure=with_triggers(*links)))
        writes(session, "step1")
        assert session.quests["errand"].status == "active"
        assert notes(session) == ["quest errand: not failed, the cascade reached depth 5 past the limit of 4"]
        writes(session, "step6")
        assert session.quests["errand"].status == "failed"


class TestTheCommand:
    @pytest.mark.parametrize(
        ("commands", "quest_id", "code", "params"),
        [
            ((), "nobody", "session.command.unknown_quest", {"quest": "nobody"}),
            ((), QUEST_ID, "session.command.quest_state", {"quest": QUEST_ID, "state": "inactive"}),
            (
                (ActivateQuest(quest_id=QUEST_ID), CompleteQuest(quest_id=QUEST_ID)),
                QUEST_ID,
                "session.command.quest_state",
                {"quest": QUEST_ID, "state": "completed"},
            ),
            (
                (ActivateQuest(quest_id=QUEST_ID), FailQuest(quest_id=QUEST_ID)),
                QUEST_ID,
                "session.command.quest_state",
                {"quest": QUEST_ID, "state": "failed"},
            ),
        ],
        ids=["unknown", "inactive", "completed", "failed"],
    )
    def test_a_refusal_costs_nothing(self, commands, quest_id, code, params):
        session = by_hand()
        for command in commands:
            assert session.execute(command).accepted
        state, streams, logged = frozen_state(session), stream_states(session), len(session.command_log)
        result = session.execute(FailQuest(quest_id=quest_id))
        assert not result.accepted and list(result.events) == []
        assert [(rejection.code, rejection.params) for rejection in result.rejections] == [(code, params)]
        assert frozen_state(session) == state
        assert stream_states(session) == streams
        assert len(session.command_log) == logged

    @pytest.mark.parametrize(
        "command",
        [
            ActivateQuest(quest_id=QUEST_ID),
            RevealObjective(quest_id=QUEST_ID, objective_id=QUEST_RETURN),
            CompleteObjective(quest_id=QUEST_ID, objective_id=QUEST_RECOVER),
            CompleteQuest(quest_id=QUEST_ID),
            CompleteQuest(quest_id=QUEST_ID, grant_rewards=True),
        ],
        ids=["activate", "reveal", "complete-objective", "complete", "complete-and-pay"],
    )
    def test_no_quest_command_moves_a_failed_quest(self, command):
        session = by_hand()
        for step in (ActivateQuest(quest_id=QUEST_ID), FailQuest(quest_id=QUEST_ID)):
            assert session.execute(step).accepted
        state = frozen_state(session)
        result = session.execute(command)
        assert [(rejection.code, rejection.params) for rejection in result.rejections] == [
            ("session.command.quest_state", {"quest": QUEST_ID, "state": "failed"})
        ]
        assert frozen_state(session) == state

    def test_the_failure_draws_nothing_spends_no_time_and_leaves_the_objectives(self):
        session = by_hand()
        for step in (
            ActivateQuest(quest_id=QUEST_ID),
            CompleteObjective(quest_id=QUEST_ID, objective_id=QUEST_RECOVER),
        ):
            assert session.execute(step).accepted
        streams, rounds = stream_states(session), session.clock.rounds
        assert session.execute(FailQuest(quest_id=QUEST_ID)).accepted
        assert (stream_states(session), session.clock.rounds) == (streams, rounds)
        assert session.quests[QUEST_ID].objectives == {
            QUEST_RECOVER: ObjectiveState(revealed=True, complete=True),
            QUEST_RETURN: ObjectiveState(revealed=False, complete=False),
        }

    def test_the_event_is_the_players_and_has_the_author_s_line_which_the_journal_keeps(self):
        session = by_hand(
            build_quest(narrative=NarrativeBlock(offer=QUEST_OFFER, failure=FAILURE, speaker=SPEAKER), activation=None)
        )
        (event,) = session.execute(FailQuest(quest_id=QUEST_ID)).events
        assert isinstance(event, QuestFailedEvent) and not isinstance(event, JournalEntryAddedEvent)
        assert (event.code, event.visibility) == ("session.quest.failed", Visibility.PLAYER)
        assert (event.quest_id, event.name, event.narrative, event.speaker) == (QUEST_ID, QUEST_NAME, FAILURE, SPEAKER)
        assert format_message(event) == f"Quest failed: {QUEST_NAME}. {FAILURE}"
        assert session.journal == [JournalEntry(text=FAILURE, rounds=0, speaker=SPEAKER)]

    def test_an_unwritten_line_adds_no_journal_entry(self):
        session = by_hand(build_quest(narrative=None, activation=None))
        (event,) = session.execute(FailQuest(quest_id=QUEST_ID)).events
        assert isinstance(event, QuestFailedEvent) and event.narrative is None and event.speaker is None
        assert format_message(event) == f"Quest failed: {QUEST_NAME}."
        assert session.journal == []

    @pytest.mark.parametrize(
        "mode", [mode for mode in SessionMode if mode is not SessionMode.RETURNING], ids=lambda mode: mode.value
    )
    def test_it_is_legal_in_every_mode_of_play_and_never_changes_it(self, mode):
        session = by_hand(build_quest(activation=None, concludes_adventure=True))
        session.mode = mode
        result = session.execute(FailQuest(quest_id=QUEST_ID))
        assert result.accepted
        assert [event.code for event in result.events] == ["session.quest.failed"]
        assert session.mode is mode


class TestThePlayerView:
    def test_a_failed_quest_stays_in_its_place_with_its_status(self):
        first, second, third = (errand(id=name, activation=None) for name in ("first", "second", "third"))
        session = played(with_quests(first, second, third))
        assert [quest.status for quest in session.view(Visibility.PLAYER).quests] == ["active"] * 3
        assert session.execute(FailQuest(quest_id="second")).accepted
        assert session.execute(CompleteQuest(quest_id="third")).accepted
        shown = session.view(Visibility.PLAYER).quests
        assert [(quest.id, quest.status) for quest in shown] == [("first", "active"), ("second", "failed")]

    def test_only_the_revealed_objectives_show(self):
        session = by_hand()
        for step in (ActivateQuest(quest_id=QUEST_ID), FailQuest(quest_id=QUEST_ID)):
            assert session.execute(step).accepted
        (quest,) = session.view(Visibility.PLAYER).quests
        assert [(objective.id, objective.state) for objective in quest.objectives] == [(QUEST_RECOVER, "incomplete")]
        assert QUEST_RETURN not in session.view(Visibility.PLAYER).model_dump_json()

    def test_the_view_never_shows_the_clause_or_its_line_before_the_failure(self):
        session = played(with_quests(losing(activation=None)))
        blob = session.view(Visibility.PLAYER).model_dump_json()
        assert "pattern_type" not in blob and '"failure"' not in blob and FAILURE not in blob
        writes(session, "lost")
        view = session.view(Visibility.PLAYER)
        assert '"failure"' not in view.model_dump_json()
        assert [entry.text for entry in view.journal] == [FAILURE]

    def test_a_view_from_before_the_field_validates_as_active(self):
        (quest,) = by_hand(build_quest(activation=None)).view(Visibility.PLAYER).quests
        stored = quest.model_dump(mode="json")
        del stored["status"]
        assert QuestView.model_validate(stored) == quest


class TestPersistence:
    def test_a_replay_of_the_log_rebuilds_the_failure(self):
        session = played(with_quests(losing()))
        writes(session, "start", "done-1", "lost", "done-2")
        live, again = session_state(session), session_state(replayed(session))
        assert live["adventure_state"].pop("listener_state") == {"osrlib.interpreter": {}}
        assert again["adventure_state"].pop("listener_state") == {}
        assert live == again
        assert again["adventure_state"]["quests"]["errand"]["status"] == "failed"

    def test_a_save_of_a_failed_quest_loads(self):
        session = played(with_quests(losing()))
        writes(session, "start", "lost")
        restored = load_game(json.loads(json.dumps(save_game(session))))
        assert session_state(restored) == session_state(session)
        assert restored.view(Visibility.PLAYER) == session.view(Visibility.PLAYER)
        assert not restored.execute(CompleteQuest(quest_id="errand")).accepted

    def test_a_save_from_before_the_clause_loads_and_its_quests_can_fail(self):
        document = json.loads(SAVE_2_16_0.read_text())
        (quest,) = document["payload"]["adventure"]["quests"]
        assert "failure" not in quest and "failure" not in quest["narrative"]
        session = load_game(document)
        assert session.adventure.quest(QUEST_ID).failure is None
        assert session.quests[QUEST_ID].status == "completed"
        assert session.view(Visibility.PLAYER).quests == ()

        document["payload"]["quests"][QUEST_ID]["status"] = "active"
        session = load_game(document)
        (shown,) = session.view(Visibility.PLAYER).quests
        assert shown.status == "active"
        assert session.execute(FailQuest(quest_id=QUEST_ID)).accepted
        assert session.quests[QUEST_ID].status == "failed"

    def test_the_fetch_quest_still_plays_as_it_did(self):
        from osrlib.crawl.commands import EnterDungeon, TravelToTown

        session = played(with_quests(build_quest()))
        assert session.execute(EnterDungeon(dungeon_id="delve")).accepted
        assert session.execute(GrantItem(character_id="character-0001", item_id="holy_water")).accepted
        assert session.execute(TravelToTown()).accepted
        assert session.quests[QUEST_ID].status == "completed"
        assert session.journal[-1].text == QUEST_COMPLETION

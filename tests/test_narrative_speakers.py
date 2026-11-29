"""The speaker of an authored beat travels with the beat (#543).

The player view showed a quest's speaker beside its offer, as `QuestView.speaker`, but no event carried it, so a
client wording a feed line from `QuestActivatedEvent` couldn't say who made the offer, and a stored log lost it once
the view moved on. Every event that carries a quest's, an objective's, or a trigger's beat now has the speaker of the
block the beat came from, and so does the journal entry the beat adds. The quest's value is the one the view shows,
read through the same function, and it's `None` where the view shows the empty string.
"""

from pydantic import TypeAdapter

from crawl_fixtures import (
    QUEST_ID,
    QUEST_RECOVER,
    QUEST_RETURN,
    QUEST_SPEAKER,
    build_adventure,
    build_fetch_quest,
    build_party,
)
from osrlib.core.events import Visibility
from osrlib.crawl.commands import (
    ActivateQuest,
    AddJournalEntry,
    CompleteObjective,
    CompleteQuest,
    EnterDungeon,
    RevealObjective,
    SetFlag,
)
from osrlib.crawl.events import (
    AdventureCompletedEvent,
    AnyEvent,
    JournalEntryAddedEvent,
    ObjectiveCompletedEvent,
    ObjectiveRevealedEvent,
    QuestActivatedEvent,
    QuestCompletedEvent,
    TriggerFiredEvent,
    player_copy,
)
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.session import GameSession, JournalEntry
from osrlib.crawl.triggers import FlagSetPattern, TriggerSpec
from osrlib.persistence import load_game, save_game

OBJECTIVE_SPEAKER = "the ghost of the abbot"


def quest_session(quest=None, *, triggers=()) -> GameSession:
    adventure = build_adventure(wandering_chance=0).model_copy(
        update={"quests": (quest or build_fetch_quest(),), "triggers": triggers}
    )
    session = GameSession.new(build_party(), adventure, seed=9)
    session.register_listener(Interpreter(session))
    return session


def of_type(result, event_type):
    return [event for event in result.events if isinstance(event, event_type)]


class TestQuestEvents:
    def test_the_activation_carries_the_speaker_the_view_shows(self):
        session = quest_session()
        result = session.execute(EnterDungeon(dungeon_id="delve"))
        (activated,) = of_type(result, QuestActivatedEvent)
        assert activated.speaker == QUEST_SPEAKER
        (shown,) = session.view(Visibility.PLAYER).quests
        assert shown.speaker == activated.speaker
        assert player_copy(activated).speaker == QUEST_SPEAKER

    def test_each_objective_event_carries_the_objective_s_own_speaker(self):
        quest = build_fetch_quest()
        recover, back = quest.objectives
        voiced = NarrativeBlock(offer=back.narrative.offer, progress=back.narrative.progress, speaker=OBJECTIVE_SPEAKER)
        quest = quest.model_copy(update={"objectives": (recover, back.model_copy(update={"narrative": voiced}))})
        session = quest_session(quest)
        session.execute(ActivateQuest(quest_id=QUEST_ID))
        (revealed,) = of_type(
            session.execute(RevealObjective(quest_id=QUEST_ID, objective_id=QUEST_RETURN)), ObjectiveRevealedEvent
        )
        assert revealed.speaker == OBJECTIVE_SPEAKER
        (unvoiced,) = of_type(
            session.execute(CompleteObjective(quest_id=QUEST_ID, objective_id=QUEST_RECOVER)), ObjectiveCompletedEvent
        )
        assert unvoiced.speaker is None, "an objective with no speaker of its own names none"
        (voiced_done,) = of_type(
            session.execute(CompleteObjective(quest_id=QUEST_ID, objective_id=QUEST_RETURN)), ObjectiveCompletedEvent
        )
        assert voiced_done.speaker == OBJECTIVE_SPEAKER

    def test_the_completion_and_the_ending_carry_the_quest_s_speaker(self):
        session = quest_session(build_fetch_quest(concludes_adventure=True))
        session.execute(ActivateQuest(quest_id=QUEST_ID))
        result = session.execute(CompleteQuest(quest_id=QUEST_ID))
        assert [event.speaker for event in of_type(result, QuestCompletedEvent)] == [QUEST_SPEAKER]
        assert [event.speaker for event in of_type(result, AdventureCompletedEvent)] == [QUEST_SPEAKER]

    def test_a_quest_with_no_speaker_carries_none_where_the_view_shows_the_empty_string(self):
        quest = build_fetch_quest(narrative=NarrativeBlock(offer="Bring it back."))
        session = quest_session(quest)
        (activated,) = of_type(session.execute(EnterDungeon(dungeon_id="delve")), QuestActivatedEvent)
        assert activated.speaker is None
        assert session.view(Visibility.PLAYER).quests[0].speaker == ""

    def test_the_journal_records_who_spoke_each_quest_line(self):
        session = quest_session()
        session.execute(ActivateQuest(quest_id=QUEST_ID))
        assert session.view(Visibility.PLAYER).journal[-1].speaker == QUEST_SPEAKER


class TestTriggerEvents:
    def trigger(self, speaker: str = "the bronze sentinel") -> TriggerSpec:
        return TriggerSpec(
            id="sentinel-speaks",
            when=FlagSetPattern(key="lever"),
            narrative=NarrativeBlock(fired="The sentinel turns.", journal="Who goes there?", speaker=speaker),
        )

    def test_the_firing_and_its_journal_line_carry_the_trigger_s_speaker(self):
        session = quest_session(triggers=(self.trigger(),))
        result = session.execute(SetFlag(key="lever", value=True))
        assert [event.speaker for event in of_type(result, TriggerFiredEvent)] == ["the bronze sentinel"]
        (entry_event,) = of_type(result, JournalEntryAddedEvent)
        assert entry_event.speaker == "the bronze sentinel"
        assert session.journal[-1] == JournalEntry(
            text="Who goes there?", rounds=entry_event.rounds, speaker="the bronze sentinel"
        )
        assert player_copy(entry_event).speaker == "the bronze sentinel"

    def test_a_trigger_without_a_speaker_issues_none(self):
        session = quest_session(triggers=(self.trigger(speaker=""),))
        session.execute(SetFlag(key="lever", value=True))
        assert session.command_log[-2].speaker is None and session.command_log[-1].speaker is None

    def test_a_referee_journal_line_can_name_its_speaker(self):
        session = quest_session()
        result = session.execute(AddJournalEntry(text="The bell tolls.", speaker="the sexton"))
        assert of_type(result, JournalEntryAddedEvent)[0].speaker == "the sexton"


class TestOlderRecords:
    def test_an_event_and_a_journal_entry_without_the_field_read_as_no_speaker(self):
        event = TypeAdapter(AnyEvent).validate_python(
            {"event_type": "quest_activated", "code": "session.quest.activated", "quest_id": "q", "name": "Q"}
        )
        assert event.speaker is None
        assert JournalEntry.model_validate({"text": "A line.", "rounds": 3}).speaker is None

    def test_a_save_keeps_the_speakers(self):
        session = quest_session()
        session.execute(EnterDungeon(dungeon_id="delve"))
        restored = load_game(save_game(session))
        assert restored.journal == session.journal
        assert [event for event in restored.event_log if isinstance(event, QuestActivatedEvent)][0].speaker == (
            QUEST_SPEAKER
        )

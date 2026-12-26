"""A referee's `CompleteQuest` can pay the quest's rewards (#546).

In 2.16.0 the command completed the quest and paid nothing, and only the interpreter, after a completion it decided,
issued the rewards. A referee who ruled a quest done, because the party earned it in a way no objective watches, had
to copy the reward commands out of the document. With `grant_rewards=True` the session pays them as the interpreter
does: authored order, selectors expanded, each reward accepted or dropped with the same note. These tests pin that,
the default that pays nothing, the refusal of a quest already completed, which is what keeps rewards from paying
twice, and a replay that pays them exactly once.
"""

import json
from pathlib import Path

from crawl_fixtures import QUEST_ID, QUEST_RECOVER, QUEST_RETURN, build_adventure, build_fetch_quest, build_party
from osrlib.core.character import party_to_document
from osrlib.core.effects import ActiveCondition, Condition
from osrlib.core.items import Coins
from osrlib.crawl.commands import (
    ActivateQuest,
    AwardXP,
    CompleteObjective,
    CompleteQuest,
    EnterDungeon,
    GrantCoins,
    GrantItem,
    IncrementFlag,
    SetFlag,
    SpawnMonsters,
    parse_command,
)
from osrlib.crawl.events import ItemAcquiredEvent, NoteRecordedEvent, QuestCompletedEvent
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import GameSession, SessionMode
from osrlib.crawl.triggers import FIRST_LIVING_SELECTOR, PARTY_SELECTOR, ItemAcquiredPattern, TriggerSpec
from osrlib.persistence import load_game, replay_game, save_game

REWARDS = (
    GrantCoins(character_id=FIRST_LIVING_SELECTOR, coins=Coins(gp=25)),
    AwardXP(character_id=PARTY_SELECTOR, amount=200),
)


def quest_session(*, rewards=REWARDS, triggers=(), interpreter=True, **quest_fields) -> GameSession:
    quest = build_fetch_quest(rewards=rewards, **quest_fields)
    adventure = build_adventure(wandering_chance=0).model_copy(update={"quests": (quest,), "triggers": triggers})
    session = GameSession.new(build_party(), adventure, seed=13)
    if interpreter:
        session.register_listener(Interpreter(session))
    session.execute(ActivateQuest(quest_id=QUEST_ID))
    return session


def rewarded(session: GameSession) -> list[tuple[int, int]]:
    """Each member's gold and experience."""
    return [(member.inventory.purse.gp, member.xp) for member in session.party.members]


def authored_completion() -> GameSession:
    """The interpreter completes the quest: both objectives done by hand, the last through the interpreter's walk."""
    session = quest_session()
    session.execute(CompleteObjective(quest_id=QUEST_ID, objective_id=QUEST_RETURN))
    session.execute(GrantItem(character_id="character-0001", item_id="holy_water"))
    assert session.quests[QUEST_ID].status == "completed"
    return session


class TestGrantRewards:
    def test_the_referee_s_completion_pays_what_the_interpreter_s_pays(self):
        session = quest_session()
        before = rewarded(session)
        result = session.execute(CompleteQuest(quest_id=QUEST_ID, grant_rewards=True))
        assert result.accepted
        assert rewarded(session) == rewarded(authored_completion())
        assert rewarded(session) != before
        codes = [event.code for event in result.events]
        assert codes[0] == "session.quest.completed"
        assert codes[1:] == ["exploration.item.acquired"] + ["session.xp.awarded"] * len(session.party.members)

    def test_the_log_holds_the_completion_alone(self):
        session = quest_session()
        session.execute(CompleteQuest(quest_id=QUEST_ID, grant_rewards=True))
        assert session.command_log[-1] == CompleteQuest(quest_id=QUEST_ID, grant_rewards=True)

    def test_the_session_pays_with_no_interpreter_registered(self):
        session = quest_session(interpreter=False)
        session.execute(CompleteQuest(quest_id=QUEST_ID, grant_rewards=True))
        assert rewarded(session) == rewarded(authored_completion())

    def test_by_default_the_completion_pays_nothing(self):
        session = quest_session()
        before = rewarded(session)
        result = session.execute(CompleteQuest(quest_id=QUEST_ID))
        assert [event.code for event in result.events] == ["session.quest.completed"]
        assert rewarded(session) == before
        assert parse_command({"command_type": "complete_quest", "quest_id": QUEST_ID}).grant_rewards is False

    def test_a_replay_pays_the_rewards_once(self):
        session = quest_session()
        session.execute(CompleteQuest(quest_id=QUEST_ID, grant_rewards=True))
        fresh = GameSession.new(build_party(), session.adventure, seed=session.master_seed)
        for command in session.command_log:
            assert fresh.execute(command).accepted
        assert rewarded(fresh) == rewarded(session)
        assert (
            save_game(fresh)["payload"]["party_state"]["party"] == save_game(session)["payload"]["party_state"]["party"]
        )

    def test_a_reward_s_event_reaches_the_triggers(self):
        watcher = TriggerSpec(
            id="flask-noticed",
            when=ItemAcquiredPattern(item_id="holy_water"),
            consequences=(SetFlag(key="flask.noticed", value=True),),
        )
        session = quest_session(
            rewards=(GrantItem(character_id=FIRST_LIVING_SELECTOR, item_id="holy_water"),), triggers=(watcher,)
        )
        session.execute(CompleteQuest(quest_id=QUEST_ID, grant_rewards=True))
        assert session.flags == {"flask.noticed": True}


class TestDroppedRewards:
    def test_a_reward_illegal_after_the_ending_is_dropped_with_the_interpreter_s_note(self):
        rewards = (SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=30), *REWARDS)
        session = quest_session(rewards=rewards, concludes_adventure=True, wins_on="completion")
        session.execute(EnterDungeon(dungeon_id="delve"))
        result = session.execute(CompleteQuest(quest_id=QUEST_ID, grant_rewards=True))
        assert session.mode is SessionMode.VICTORY
        notes = [event.text for event in result.events if isinstance(event, NoteRecordedEvent)]
        assert notes == [f"quest {QUEST_ID}: reward 0 (spawn_monsters) dropped (session.command.wrong_mode)"]
        assert sum(1 for event in result.events if isinstance(event, ItemAcquiredEvent)) == 1

    def test_a_selector_that_selects_nobody_is_noted(self):
        session = quest_session(interpreter=False)
        for member in session.party.members:
            member.current_hp = 0
            member.conditions = (ActiveCondition(condition=Condition.DEAD, effect_id=None),)
        assert not session.party.living_members()
        result = session.execute(CompleteQuest(quest_id=QUEST_ID, grant_rewards=True))
        notes = [event.text for event in result.events if isinstance(event, NoteRecordedEvent)]
        assert notes == [f"quest {QUEST_ID}: reward 0 (grant_coins) dropped (no living member for @first)"]


class TestNeverTwice:
    def test_a_quest_the_interpreter_completed_refuses_a_second_completion_at_no_cost(self):
        session = authored_completion()
        before = save_game(session)
        refused = session.execute(CompleteQuest(quest_id=QUEST_ID, grant_rewards=True))
        assert [(rejection.code, rejection.params) for rejection in refused.rejections] == [
            ("session.command.quest_state", {"quest": QUEST_ID, "state": "completed"})
        ]
        assert save_game(session) == before

    def test_a_quest_the_referee_completed_without_rewards_refuses_them_later(self):
        session = quest_session()
        session.execute(CompleteQuest(quest_id=QUEST_ID))
        before = save_game(session)
        refused = session.execute(CompleteQuest(quest_id=QUEST_ID, grant_rewards=True))
        assert refused.rejections[0].code == "session.command.quest_state"
        assert save_game(session) == before

    def test_the_interpreter_never_walks_a_quest_the_referee_completed(self):
        session = quest_session()
        session.execute(CompleteQuest(quest_id=QUEST_ID, grant_rewards=True))
        paid = rewarded(session)
        result = session.execute(GrantItem(character_id="character-0001", item_id="holy_water"))
        assert not [event for event in result.events if isinstance(event, QuestCompletedEvent)]
        session.execute(CompleteObjective(quest_id=QUEST_ID, objective_id=QUEST_RECOVER))
        assert rewarded(session) == paid


SAVE_2_16_0 = Path(__file__).parent / "saves" / "authored_quest_2.16.0.json"
"""A save written by osrlib 2.16.0 of the fetch quest over the delve, with a trigger whose narrative names a speaker:
the party entered the delve, which activated the quest, pulled the lever, which fired the trigger, received a rolled
spell scroll, and had the quest completed by the referee. Nothing in it has a field this release added."""


class TestOlderSave:
    def test_a_2_16_0_save_loads_with_every_new_field_at_its_default_and_replays(self):
        document = json.loads(SAVE_2_16_0.read_text())
        assert document["engine_version"] == "2.16.0"
        session = load_game(document)
        assert [entry.speaker for entry in session.journal] == [None] * len(session.journal)
        assert session.journal
        completion = next(command for command in session.command_log if isinstance(command, CompleteQuest))
        assert completion.grant_rewards is False
        grant = next(command for command in session.command_log if isinstance(command, GrantItem))
        assert grant.spell_ids == ()
        assert [event.speaker for event in session.event_log if isinstance(event, QuestCompletedEvent)] == [None]
        assert all(not condition.negate for trigger in session.adventure.triggers for condition in trigger.conditions)
        replayed = replay_game(
            session.master_seed,
            party_to_document(build_party().members),
            session.adventure,
            session.ruleset,
            session.command_log,
        )
        assert (
            save_game(replayed)["payload"]["party_state"]["party"]
            == save_game(session)["payload"]["party_state"]["party"]
        )
        assert session.execute(IncrementFlag(key="lever")).accepted, "a flag 2.16.0 stored as 1 counts on"
        assert session.flags["lever"] == 2


class TestWhereThePathsDiffer:
    """The referee's paid completion against the interpreter's, event by event."""

    def interpreter_and_referee(self, rewards, triggers=()):
        by_interpreter = quest_session(rewards=rewards, triggers=triggers)
        by_interpreter.execute(CompleteObjective(quest_id=QUEST_ID, objective_id=QUEST_RETURN))
        authored = by_interpreter.execute(GrantItem(character_id="character-0004", item_id="holy_water"))
        by_referee = quest_session(rewards=rewards, triggers=triggers)
        by_referee.execute(GrantItem(character_id="character-0004", item_id="holy_water"))
        ruled = by_referee.execute(CompleteQuest(quest_id=QUEST_ID, grant_rewards=True))

        def after_completion(result):
            codes = [event.code for event in result.events]
            return codes[codes.index("session.quest.completed") :]

        return after_completion(authored), after_completion(ruled)

    def test_a_bag_of_holding_a_reward_fills_is_identified_right_after_that_reward_on_both_paths(self):
        rewards = (
            GrantCoins(character_id=FIRST_LIVING_SELECTOR, coins=Coins(gp=700)),
            AwardXP(character_id=PARTY_SELECTOR, amount=10),
        )
        by_interpreter = quest_session(rewards=rewards)
        by_referee = quest_session(rewards=rewards)
        for session in (by_interpreter, by_referee):
            session.execute(GrantItem(character_id="character-0001", item_id="bag_of_holding"))
        by_interpreter.execute(CompleteObjective(quest_id=QUEST_ID, objective_id=QUEST_RETURN))
        authored = by_interpreter.execute(GrantItem(character_id="character-0004", item_id="holy_water"))
        by_referee.execute(GrantItem(character_id="character-0004", item_id="holy_water"))
        ruled = by_referee.execute(CompleteQuest(quest_id=QUEST_ID, grant_rewards=True))
        tails = []
        for result in (authored, ruled):
            codes = [event.code for event in result.events]
            tails.append(codes[codes.index("session.quest.completed") :])
        expected = ["session.quest.completed", "exploration.item.acquired", "items.item.identified"]
        assert tails[0][:3] == tails[1][:3] == expected
        assert tails[0] == tails[1]

    def test_a_trigger_that_reacts_to_a_reward_fires_after_that_reward_for_the_interpreter_and_after_all_of_them_here(
        self,
    ):
        watcher = TriggerSpec(
            id="torch-noticed",
            when=ItemAcquiredPattern(item_id="torch"),
            consequences=(SetFlag(key="torch.noticed", value=True),),
        )
        rewards = (
            GrantItem(character_id=FIRST_LIVING_SELECTOR, item_id="torch"),
            GrantCoins(character_id=FIRST_LIVING_SELECTOR, coins=Coins(gp=25)),
        )
        authored, ruled = self.interpreter_and_referee(rewards, triggers=(watcher,))
        assert authored == [
            "session.quest.completed",
            "exploration.item.acquired",
            "session.trigger.fired",
            "session.flag.set",
            "exploration.item.acquired",
        ]
        assert ruled == [
            "session.quest.completed",
            "exploration.item.acquired",
            "exploration.item.acquired",
            "session.trigger.fired",
            "session.flag.set",
        ]

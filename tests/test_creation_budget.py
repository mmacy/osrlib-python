"""An adventure's own commands create at most 1,000 monsters and 10,000 items for one command (#974).

A trigger could issue 1,000 `SpawnMonsters` of 100 monsters each, so an adventure of 8 KB made a save of 297 MB.
"""

from crawl_fixtures import build_party
from osrlib.core.character import party_to_document
from osrlib.crawl import _creation_budget
from osrlib.crawl.adventure import Adventure, CharacterSpec, TownSpec
from osrlib.crawl.commands import (
    ApplyHazard,
    CompleteQuest,
    EnterDungeon,
    GrantItem,
    JoinParty,
    Rest,
    SetFlag,
    SpawnMonsters,
    SpawnNpcParty,
)
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec, TransitionSpec, TrapEffect, WanderingSpec
from osrlib.crawl.events import NoteRecordedEvent
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import (
    DungeonEnteredPattern,
    FlagSetPattern,
    TimeElapsedPattern,
    TownEnteredPattern,
    TriggerSpec,
)
from osrlib.persistence import replay_game, save_game

MONSTERS = 1_000
ITEMS = 10_000
SPAWN = SpawnMonsters(template_id="goblin", count_fixed=100, distance_feet=10, stance="friendly")
ENTER = EnterDungeon(dungeon_id="d")


def _on_enter(*consequences) -> TriggerSpec:
    return TriggerSpec(id="t", when=DungeonEnteredPattern(dungeon_id="d"), consequences=consequences)


def _adventure(*triggers: TriggerSpec, **fields) -> Adventure:
    level = LevelSpec(number=1, width=2, height=1, entrance=(0, 0), wandering=WanderingSpec(enabled=False))
    return Adventure(
        name="A",
        town=TownSpec(name="T"),
        dungeons=(DungeonSpec(id="d", levels=(level,)),),
        triggers=triggers,
        **fields,
    )


def _session(adventure: Adventure) -> GameSession:
    session = GameSession.new(build_party(), adventure, seed=1)
    session.register_listener(Interpreter(session))
    return session


def _notes(session: GameSession) -> list[str]:
    return [event.text for event in session.event_log if isinstance(event, NoteRecordedEvent)]


def _limit_note(label: str, command: str, what: str, limit: int) -> str:
    return (
        f"{label}: {command} not issued, it could take the {what} that the adventure creates for one command past "
        f"{limit}, the limit"
    )


def _cascade(*consequences) -> tuple[TriggerSpec, TriggerSpec]:
    """A flag set ten times on entering, and a trigger that answers each with the consequences."""
    return (
        _on_enter(*(SetFlag(key="f", value=1),) * 10),
        TriggerSpec(id="each", when=FlagSetPattern(key="f"), repeatable=True, consequences=consequences),
    )


def test_a_small_document_creates_at_most_the_limit_and_says_so_once():
    session = _session(_adventure(*_cascade(*(SPAWN,) * 96)))
    session.execute(ENTER)
    assert len(session.monsters) == MONSTERS
    assert _notes(session) == [_limit_note("trigger each", "spawn_monsters", "monsters", MONSTERS)]
    session.execute(SPAWN)
    assert len(session.monsters) == MONSTERS + 100, "a command that the referee sends doesn't count"


def test_a_command_is_held_back_whole_before_it_draws_and_so_is_every_later_one_of_its_kind():
    dice = SpawnMonsters(template_id="goblin", count_dice="1d100", distance_feet=10)
    small = SPAWN.model_copy(update={"count_fixed": 1})
    party = SpawnNpcParty(party_kind="basic", distance_feet=10)
    full = _session(_adventure(_on_enter(*(SPAWN,) * 9, dice)))
    full.execute(ENTER)
    assert 900 < len(full.monsters) < MONSTERS
    assert not _notes(full)
    more = _session(_adventure(_on_enter(*(SPAWN,) * 9, dice, dice, party, small, SetFlag(key="after", value=1))))
    more.execute(ENTER)
    assert len(more.monsters) == len(full.monsters)
    assert _notes(more) == [_limit_note("trigger t", "spawn_monsters", "monsters", MONSTERS)]
    assert more.streams.export_states() == full.streams.export_states()
    assert more.flags["after"] == 1, "a command that creates nothing still runs"
    states = [save_game(session, include_event_log=False)["payload"] for session in (full, more)]
    for state in states:
        del (
            state["adventure"],
            state["run"]["command_log"],
            state["run"]["opening"],
            state["adventure_state"]["flags"],
            state["adventure_state"]["flag_rounds"],
        )
    assert states[0] == states[1]


def test_the_days_of_one_rest_share_a_budget():
    nightly = TriggerSpec(
        id="n",
        when=TimeElapsedPattern(turns=144, repeats=True),
        repeatable=True,
        consequences=(GrantItem(character_id="@first", item_id="torch", quantity=1_000),) * 3,
    )
    adventure = _adventure(nightly)

    def granted(*rests: Rest) -> int:
        session = _session(adventure)
        for rest in rests:
            assert session.execute(rest).accepted
        assert len(_notes(session)) == (len(rests) == 1)
        return sum(command.command_type == "grant_item" for command in session.command_log)

    assert granted(Rest(kind="day", days=5)) == 10
    assert granted(*(Rest(kind="day"),) * 5) == 15


def test_what_else_creates_monsters_and_items_counts():
    spec = CharacterSpec(id="c", name="C", class_id="fighter", item_ids=("torch",) * 11)
    session = _session(_adventure(characters=(spec,)))
    chute = TransitionSpec(
        kind="chute", position=(0, 0), to_dungeon_id="d", to_level_number=1, to_position=(1, 0), to_facing="north"
    )
    fall = ApplyHazard(character_ids=("@party",), effect=TrapEffect(transition=chute))
    party = SpawnNpcParty(party_kind="basic", distance_feet=10)
    creates = _creation_budget._creates
    assert creates(session, party) == ("monsters", 8)
    assert creates(session, party.model_copy(update={"count_fixed": 100})) == ("monsters", 100)
    # The party can land in a room whose keyed encounter opens, so a chain of falls could open every room of a level.
    assert creates(session, fall) == ("monsters", 100)
    assert creates(session, JoinParty(character_ref="c")) == ("items", 11)


def test_a_refused_command_does_not_use_the_budget_up():
    # The spawn of an NPC party is refused while an encounter is open.
    party = SpawnNpcParty(party_kind="basic", count_fixed=100, distance_feet=10)
    session = _session(_adventure(_on_enter(SPAWN, *(party,) * 20, *(SPAWN,) * 9)))
    session.execute(ENTER)
    assert not session.npcs
    assert len(session.monsters) == MONSTERS


def test_a_character_who_joins_during_a_fight_counts_for_their_items():
    """The session holds the `JoinParty` until the encounter closes, when no interpreter counts it."""
    spec = CharacterSpec(id="c", name="C", class_id="fighter", item_ids=("torch",))
    torches = GrantItem(character_id="@first", item_id="torch", quantity=1_000)
    consequences = (SPAWN, *(torches,) * 10, JoinParty(character_ref="c"))
    session = _session(_adventure(_on_enter(*consequences), characters=(spec,)))
    session.execute(ENTER)
    assert not session.held_commands
    assert _notes(session) == [_limit_note("trigger t", "hold_until_encounter_ends", "items", ITEMS)]


def test_the_rewards_that_a_completion_pays_itself_have_the_same_limit_and_replay():
    torches = GrantItem(character_id="@first", item_id="torch", quantity=1_000)
    objective = ObjectiveSpec(id="o", when=TriggerClause(pattern=TownEnteredPattern()))
    quest = QuestSpec(id="q", name="Q", objectives=(objective,), rewards=(torches,) * 12)
    adventure = _adventure(quests=(quest,))
    session = GameSession.new(build_party(), adventure, seed=1)
    assert session.execute(CompleteQuest(quest_id="q", grant_rewards=True)).accepted
    carried = sum(item.quantity for item in session.party.members[0].inventory.items)
    brought = sum(item.quantity for item in build_party().members[0].inventory.items)
    assert carried - brought == ITEMS
    assert _notes(session) == [_limit_note("quest q", "grant_item", "items", ITEMS)]
    replayed = replay_game(
        seed=1,
        party_document=party_to_document(build_party().members),
        adventure=adventure,
        ruleset=session.ruleset,
        commands=session.command_log,
    )
    assert save_game(replayed) == save_game(session)

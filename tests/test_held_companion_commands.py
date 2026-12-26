"""Tests for a `JoinParty` or a `LeaveParty` an adventure issues while an encounter is open.

The contract these tests state:

- The interpreter sends the command wrapped in a `HoldUntilEncounterEnds`, which the session accepts in an
  encounter or a battle and keeps in `GameSession.held_commands`. Only the referee sees it held.
- The held commands run, in the order held, inside the command that closes the encounter, after its own events and
  before any trigger that the close sets off is evaluated.
- The list is saved, so a game saved while a command is held loads and plays the same, and a replay matches.
- When the party is wiped before the encounter ends, the session drops each held command with a referee note.
- A referee who sends a `JoinParty` or a `LeaveParty` directly during an encounter is still refused.
"""

import json

from companion_fixtures import FIRST_JOINED, GUIDE, PRISONER, SEED, hold_adventure
from crawl_fixtures import build_party
from osrlib.core.character import party_to_document
from osrlib.core.events import AttackRolledEvent, Visibility
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.battle import preview_battle_round
from osrlib.crawl.commands import (
    AdvanceTime,
    BattleDeclaration,
    DamageMember,
    EndEncounter,
    EngageBattle,
    EnterDungeon,
    HoldUntilEncounterEnds,
    JoinParty,
    LeaveParty,
    MoveParty,
    ReorderParty,
    ResolveBattleRound,
    SessionMode,
    SetFlag,
    SpawnMonsters,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.events import (
    CommandHeldEvent,
    MemberAddedEvent,
    MemberRemovedEvent,
    NoteRecordedEvent,
    player_copy,
)
from osrlib.crawl.interpreter import Interpreter
from osrlib.crawl.session import GameSession
from osrlib.crawl.triggers import (
    AreaEnteredPattern,
    DungeonEnteredPattern,
    EncounterEndedPattern,
    MemberLeftPattern,
    TimeElapsedPattern,
    TriggerSpec,
)
from osrlib.persistence import load_game, replay_game, save_game, session_state
from test_add_member import frozen_state, stream_states

GUIDE_JOINS = TriggerSpec(
    id="guide-joins",
    when=DungeonEnteredPattern(dungeon_id="hold"),
    consequences=(JoinParty(character_ref="guide"), SetFlag(key="guide.joined", value=True)),
)
"""The guide joins at the door, and a flag marks when, so a trigger can count the turns since."""

LEAVES_AT_THE_CELL = TriggerSpec(
    id="guide-turns-back",
    when=AreaEnteredPattern(dungeon_id="hold", level_number=1, area_id="cell"),
    consequences=(LeaveParty(character_ref="guide"),),
)
"""The guide turns back at the cell, which the adventure keys with an encounter that opens as the party steps in."""

LEAVES_AFTER_A_TURN = TriggerSpec(
    id="guide-tires",
    when=TimeElapsedPattern(turns=1, since_flag="guide.joined"),
    consequences=(LeaveParty(character_ref="guide"),),
)
"""The guide goes home a turn after joining, whatever the party is doing then."""

GONE = TriggerSpec(
    id="guide-gone",
    when=MemberLeftPattern(character_ref="guide", reason="left"),
    consequences=(SetFlag(key="guide.gone", value=True),),
)

CLOSED = TriggerSpec(
    id="after-the-cell",
    when=EncounterEndedPattern(),
    consequences=(SetFlag(key="encounter.over", value=True),),
)


def adventure_with(*triggers: TriggerSpec):
    """The hold, with its people and only `triggers`."""
    return hold_adventure().model_copy(update={"triggers": triggers, "quests": ()})


def sturdy_party():
    """The stock party, with 60 hit points each, so no encounter here kills anyone by chance."""
    party = build_party()
    for member in party.members:
        member.max_hp = member.current_hp = 60
    return party


def session_with(*triggers: TriggerSpec, seed: int = SEED) -> GameSession:
    """A session in town with the hold's people and only `triggers`, and the interpreter listening."""
    session = GameSession.new(sturdy_party(), adventure_with(*triggers), seed=seed, ruleset=Ruleset())
    session.register_listener(Interpreter(session))
    return session


def into_the_cell(session: GameSession) -> None:
    """Enter the hold, where the guide joins, and step into the cell, which opens its encounter."""
    assert session.execute(EnterDungeon(dungeon_id="hold")).accepted
    assert session.joined_characters == {"guide": FIRST_JOINED}
    assert session.execute(MoveParty(direction=Direction.EAST)).accepted
    assert session.mode is SessionMode.ENCOUNTER


def in_party(session: GameSession) -> bool:
    return any(member.id == FIRST_JOINED for member in session.party.members)


def flag(session: GameSession, key: str):
    return session.flags.get(key)


class TestALeaveOnEnteringAKeyedEncounter:
    def test_the_leave_waits_for_the_encounter_to_close(self):
        session = session_with(GUIDE_JOINS, LEAVES_AT_THE_CELL, GONE)
        into_the_cell(session)
        assert in_party(session), "the guide stays while the encounter is open"
        assert session.held_commands == [LeaveParty(character_ref="guide", source="trigger:guide-turns-back")]
        held = [event for event in session.event_log if isinstance(event, CommandHeldEvent)]
        assert [(event.command_type, event.character_ref, event.visibility) for event in held] == [
            ("leave_party", "guide", Visibility.REFEREE)
        ]
        assert flag(session, "guide.gone") is None

        result = session.execute(EndEncounter(outcome="departed"))
        assert result.accepted
        assert not in_party(session)
        assert session.held_commands == []
        (removed,) = [event for event in result.events if isinstance(event, MemberRemovedEvent)]
        assert (removed.character_id, removed.reason.value) == (FIRST_JOINED, "left")
        assert flag(session, "guide.gone") is True

    def test_the_held_command_runs_before_the_triggers_the_close_sets_off(self):
        session = session_with(GUIDE_JOINS, LEAVES_AT_THE_CELL, GONE, CLOSED)
        into_the_cell(session)
        start = len(session.event_log)
        session.execute(EndEncounter(outcome="departed"))
        after = session.event_log[start:]
        removed = next(index for index, event in enumerate(after) if isinstance(event, MemberRemovedEvent))
        flags = [index for index, event in enumerate(after) if getattr(event, "key", None) == "encounter.over"]
        assert flags and removed < flags[0]

    def test_the_referee_s_view_lists_what_is_held_and_the_players_see_nothing(self):
        session = session_with(GUIDE_JOINS, LEAVES_AT_THE_CELL)
        into_the_cell(session)
        referee = session.view(Visibility.REFEREE)
        assert referee.held_commands == (LeaveParty(character_ref="guide", source="trigger:guide-turns-back"),)
        assert "held_commands" not in session.view(Visibility.PLAYER).model_dump()

    def test_a_save_while_the_command_is_held_loads_and_plays_the_same(self):
        session = session_with(GUIDE_JOINS, LEAVES_AT_THE_CELL, GONE)
        into_the_cell(session)
        saved = json.loads(json.dumps(save_game(session)))
        assert saved["payload"]["run"]["held_commands"] == [
            {"command_type": "leave_party", "source": "trigger:guide-turns-back", "character_ref": "guide"}
        ]
        restored = load_game(saved)
        restored.register_listener(Interpreter(restored))
        assert session_state(restored) == session_state(session)
        for game in (session, restored):
            assert game.execute(EndEncounter(outcome="departed")).accepted
        assert session_state(restored) == session_state(session)
        assert not in_party(restored) and flag(restored, "guide.gone") is True

    def test_a_replay_runs_the_held_command_again(self):
        triggers = (GUIDE_JOINS, LEAVES_AT_THE_CELL, GONE)
        party = sturdy_party()
        document = party_to_document(party.members)
        session = GameSession.new(party, adventure_with(*triggers), seed=SEED)
        session.register_listener(Interpreter(session))
        into_the_cell(session)
        session.execute(EndEncounter(outcome="departed"))
        replayed = replay_game(SEED, document, adventure_with(*triggers), Ruleset(), session.command_log)
        # A replay runs no listener, so it has no listener state and none of the events a listener wrote.
        expected = session_state(session, include_event_log=False)
        expected["adventure_state"]["listener_state"] = {}
        assert session_state(replayed, include_event_log=False) == expected

    def test_a_save_holds_no_list_when_nothing_is_held(self):
        session = session_with(GUIDE_JOINS)
        assert session.execute(EnterDungeon(dungeon_id="hold")).accepted
        assert "held_commands" not in save_game(session)["payload"]["run"]


class TestALeaveWhenTimeRunsOutDuringAnEncounter:
    def test_the_leave_waits_and_then_runs(self):
        session = session_with(GUIDE_JOINS, LEAVES_AFTER_A_TURN, GONE)
        assert session.execute(EnterDungeon(dungeon_id="hold")).accepted
        assert session.execute(SpawnMonsters(template_id="goblin", count_fixed=3, distance_feet=120)).accepted
        assert session.mode is SessionMode.ENCOUNTER
        assert session.execute(AdvanceTime(n=2, unit="turn")).accepted
        assert "guide-tires" in session.fired_triggers
        assert in_party(session)
        assert [command.command_type for command in session.held_commands] == ["leave_party"]

        assert session.execute(EndEncounter(outcome="departed")).accepted
        assert not in_party(session)
        assert flag(session, "guide.gone") is True


class TestAJoinDuringAnEncounter:
    def test_the_join_waits_and_the_companion_arrives_after_the_close(self):
        prisoner_joins = TriggerSpec(
            id="prisoner-freed",
            when=AreaEnteredPattern(dungeon_id="hold", level_number=1, area_id="cell"),
            consequences=(JoinParty(character_ref="prisoner"),),
        )
        session = session_with(GUIDE_JOINS, prisoner_joins)
        into_the_cell(session)
        assert "prisoner" not in session.joined_characters
        result = session.execute(EndEncounter(outcome="parley"))
        (added,) = [event for event in result.events if isinstance(event, MemberAddedEvent)]
        assert added.name == PRISONER.name
        assert session.joined_characters["prisoner"] == added.character_id

    def test_several_held_commands_run_in_the_order_held(self):
        both = TriggerSpec(
            id="swap",
            when=AreaEnteredPattern(dungeon_id="hold", level_number=1, area_id="cell"),
            consequences=(LeaveParty(character_ref="guide"), JoinParty(character_ref="prisoner")),
        )
        session = session_with(GUIDE_JOINS, both)
        into_the_cell(session)
        assert [command.command_type for command in session.held_commands] == ["leave_party", "join_party"]
        result = session.execute(EndEncounter(outcome="parley"))
        kinds = [type(event) for event in result.events if isinstance(event, MemberAddedEvent | MemberRemovedEvent)]
        assert kinds == [MemberRemovedEvent, MemberAddedEvent]

    def test_a_held_command_the_session_refuses_is_dropped_with_a_note(self):
        twice = TriggerSpec(
            id="twice",
            when=AreaEnteredPattern(dungeon_id="hold", level_number=1, area_id="cell"),
            consequences=(JoinParty(character_ref="guide"),),
        )
        session = session_with(GUIDE_JOINS, twice)
        into_the_cell(session)
        result = session.execute(EndEncounter(outcome="departed"))
        notes = [event.text for event in result.events if isinstance(event, NoteRecordedEvent)]
        assert notes == ["trigger twice: held command 0 (join_party) dropped (party.join.already_joined)"]


class TestAWipe:
    def test_a_wiped_party_drops_each_held_command_with_a_note(self):
        session = session_with(GUIDE_JOINS, LEAVES_AT_THE_CELL)
        into_the_cell(session)
        for member in list(session.party.members):
            result = session.execute(DamageMember(character_id=member.id, amount=999))
            assert result.accepted
        assert session.mode is SessionMode.GAME_OVER
        assert session.held_commands == []
        notes = [event.text for event in session.event_log if isinstance(event, NoteRecordedEvent)]
        assert notes[-1] == (
            "trigger guide-turns-back: held command 0 (leave_party) dropped "
            "(the party was wiped before the encounter ended)"
        )
        assert in_party(session), "the guide's body stays with the party"


class TestTheRefereeSendingDirectly:
    def test_a_join_or_a_leave_during_an_encounter_is_still_refused(self):
        session = session_with(GUIDE_JOINS)
        assert session.execute(EnterDungeon(dungeon_id="hold")).accepted
        assert session.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=60)).accepted
        for command in (JoinParty(character_ref="prisoner"), LeaveParty(character_ref=GUIDE.id)):
            state, streams = frozen_state(session), stream_states(session)
            result = session.execute(command)
            assert [rejection.code for rejection in result.rejections] == ["session.command.wrong_mode"]
            assert (frozen_state(session), stream_states(session)) == (state, streams)

    def test_the_referee_can_hold_one_and_it_is_refused_outside_an_encounter(self):
        session = session_with(GUIDE_JOINS)
        assert session.execute(EnterDungeon(dungeon_id="hold")).accepted
        state, streams = frozen_state(session), stream_states(session)
        hold = HoldUntilEncounterEnds(command=LeaveParty(character_ref=GUIDE.id))
        result = session.execute(hold)
        assert [rejection.code for rejection in result.rejections] == ["session.command.wrong_mode"]
        assert (frozen_state(session), stream_states(session)) == (state, streams)
        assert session.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=60)).accepted
        assert session.execute(hold).accepted
        assert session.execute(EndEncounter(outcome="departed")).accepted
        assert not in_party(session)


class TestTheCommandThatClosesTheEncounter:
    def test_its_events_keep_the_departing_companion_s_sheet_from_the_players(self):
        # The guide fights in front until the fight ends, and leaves then. Her blows and the blows on her in the
        # round that ends the fight happened while the players couldn't see her sheet.
        session = session_with(GUIDE_JOINS, LEAVES_AT_THE_CELL)
        assert session.execute(EnterDungeon(dungeon_id="hold")).accepted
        order = (FIRST_JOINED, *(member.id for member in session.party.members if member.id != FIRST_JOINED))
        assert session.execute(ReorderParty(order=order)).accepted
        assert session.execute(MoveParty(direction=Direction.EAST)).accepted
        assert session.execute(EngageBattle()).accepted
        assert session.held_commands, "the guide's leaving waits for the fight to end"
        closing = None
        for _ in range(30):
            if session.mode is not SessionMode.BATTLE:
                break
            closing = session.execute(ResolveBattleRound(declarations=declare_attacks(session)))
            assert closing.accepted, closing.rejections
        assert closing is not None and not in_party(session), "the fight ended and the guide left"
        attacks = [
            event
            for event in closing.events
            if isinstance(event, AttackRolledEvent) and FIRST_JOINED in (event.attacker_id, event.defender_id)
        ]
        assert attacks, "the guide fought in the closing round"
        for event in attacks:
            copy = player_copy(event)
            if event.attacker_id == FIRST_JOINED:
                assert event.attacker_sheet_hidden and (copy.modifier, copy.total, copy.required) == (None, None, None)
            else:
                assert event.defender_sheet_hidden and (copy.defender_ac, copy.required) == (None, None)


def declare_attacks(session: GameSession) -> tuple[BattleDeclaration, ...]:
    """An attack on the first group by each declarer who can make one, and a hold for anyone else."""
    group = session.encounter.groups[0].id
    declarations: list[BattleDeclaration] = []
    for member_id in session.view(Visibility.PLAYER).encounter.declarers:
        attack = BattleDeclaration(character_id=member_id, action="attack", target_group_id=group)
        judged = preview_battle_round(session, [*declarations, attack], visibility=Visibility.REFEREE)
        declarations.append(
            attack if not judged.rejections[member_id] else BattleDeclaration(character_id=member_id, action="hold")
        )
    return tuple(declarations)

"""Fuzzed commands from each point of the phase 21 golden's game, weighted toward the phase's own commands.

`test_crawl_properties.py` fuzzes every command from a fresh session, where a hire, a companion, or a settlement
seldom comes about by chance. These tests start the fuzz from points of the game `generate_phase21_goldens.py`
plays instead: in town with applicants waiting and a retainer just hired, in the crypt with Corwin just joined, in
the middle of the battle, after it, back in town with Pell unsettled, and at the end. From there they draw the
seventeen commands phase 21 added, with ids that reach the game's members, applicants, and companion, mixed with
every other command.

The contract, after every command:

- `GameSession.execute` never raises.
- A refused command costs nothing: the whole session state, the random number streams and the clock among it, is
  what it was before the command.
- The player view and the players' copy of every event contain no loyalty score and no hiring or loyalty roll, and
  while the referee runs Corwin, no part of his sheet.

At the end of each sequence, a save loads back to the same state.
"""

import json

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from generate_phase21_goldens import CORWIN
from osrlib.core.events import Visibility
from osrlib.crawl.commands import (
    ALL_COMMAND_CLASSES,
    CheckLoyalty,
    ChooseClass,
    DamageMember,
    DismissRetainer,
    EnterDungeon,
    GrantControl,
    HoldUntilEncounterEnds,
    JoinParty,
    LeaveParty,
    MakePlayerCharacter,
    MoveParty,
    OfferRetainer,
    PromoteRetainer,
    Rest,
    RetainerBonus,
    RevokeControl,
    SeekRetainers,
    SetHiringIllWill,
    SetReputation,
    SetRetainer,
    SettleRetainers,
    TakeControl,
    TravelToTown,
)
from osrlib.crawl.dungeon import Direction
from osrlib.persistence import load_game, save_game, session_state
from test_companion_views import leaks
from test_crawl_properties import PENDING_COMMANDS, command_strategy
from test_phase21_goldens import golden, players_get, replay, roll_leaks

PHASE_21_COMMANDS = frozenset(
    {
        "SeekRetainers",
        "OfferRetainer",
        "SetReputation",
        "SetHiringIllWill",
        "CheckLoyalty",
        "GrantControl",
        "RevokeControl",
        "SetRetainer",
        "MakePlayerCharacter",
        "JoinParty",
        "LeaveParty",
        "TakeControl",
        "HoldUntilEncounterEnds",
        "SettleRetainers",
        "DismissRetainer",
        "PromoteRetainer",
        "ChooseClass",
    }
)
"""The commands phase 21 added."""

HILD, OSRIC, WREN, DAG, PELL, CORWIN_ID = (f"character-{number:04d}" for number in range(1, 7))
"""The game's members: the four of the roster, Pell, and Corwin."""

CHARACTERS = [OSRIC, OSRIC, WREN, HILD, DAG]
"""Player characters to hire, to employ, and to take control, weighted toward the two who live through the battle."""

MEMBERS = [PELL, PELL, PELL, CORWIN_ID, CORWIN_ID, CORWIN_ID, *CHARACTERS, "character-0007", "character-0099"]
"""Members for the commands that act on a retainer or a companion, weighted toward Pell and Corwin, with the id a
later hire or join gets, and an id that matches no member."""

APPLICANTS = [f"applicant-{number:04d}" for number in range(1, 7)] + ["applicant-0099"]
"""The applicants the game's searches find, and an id that matches no applicant."""

REFS = [CORWIN.id, CORWIN.id, "nobody"]
"""Corwin's author id, twice so a join or a leave is likely, and an id no character has."""

FUZZ_TEXT = (CORWIN.id, '"esp"')
"""The parts of Corwin's sheet that no fuzzed command can bring into the open while the referee runs him. The fuzz
can make a chaotic member, an elf, and garlic in other ways, so those needles are the golden's alone."""

POINTS = ("start", "hired", "joined", "mid_battle", "after_battle", "returned", "end")
"""Where in the golden's game a sequence starts: before the first command, at each checkpoint, and after the last."""


def phase_21_strategies() -> dict[str, st.SearchStrategy]:
    """A strategy for each phase 21 command, with field values that reach the game's members and applicants."""
    members = st.sampled_from(MEMBERS)
    characters = st.sampled_from(CHARACTERS)
    refs = st.sampled_from(REFS)
    return {
        "SeekRetainers": st.just(SeekRetainers()),
        "OfferRetainer": st.builds(
            OfferRetainer,
            character_id=characters,
            applicant_id=st.sampled_from(APPLICANTS),
            wage_cp_per_day=st.sampled_from([0, 50, 100, 200, 400]),
            treasure_share_pct=st.sampled_from([0, 25, 50, 100]),
        ),
        "SetReputation": st.builds(SetReputation, character_id=characters, reputation=st.sampled_from([-2, -1, 0])),
        "SetHiringIllWill": st.builds(SetHiringIllWill, ill_will=st.booleans()),
        "CheckLoyalty": st.builds(CheckLoyalty, member_id=members, modifier=st.sampled_from([-12, -1, 0, 12])),
        "GrantControl": st.builds(GrantControl, member_id=members, character_id=characters),
        "RevokeControl": st.builds(RevokeControl, member_id=members),
        "SetRetainer": st.builds(
            SetRetainer,
            member_id=members,
            employer_id=st.sampled_from([None, *CHARACTERS, PELL]),
            loyalty=st.sampled_from([None, 2, 7, 12]),
            wage_cp_per_day=st.sampled_from([None, 0, 100]),
            treasure_share_pct=st.sampled_from([None, 0, 50, 100]),
            xp_share_pct=st.sampled_from([None, 0, 50, 100]),
            owed_cp=st.sampled_from([None, 0, 250]),
            deserting=st.sampled_from([None, False, True]),
        ),
        "MakePlayerCharacter": st.builds(MakePlayerCharacter, member_id=members),
        "JoinParty": st.builds(JoinParty, character_ref=refs),
        "LeaveParty": st.builds(LeaveParty, character_ref=refs),
        "TakeControl": st.builds(TakeControl, character_id=characters, member_id=members),
        "HoldUntilEncounterEnds": st.builds(
            HoldUntilEncounterEnds,
            command=st.one_of(st.builds(JoinParty, character_ref=refs), st.builds(LeaveParty, character_ref=refs)),
        ),
        "SettleRetainers": st.builds(
            SettleRetainers,
            bonuses=st.lists(
                st.builds(RetainerBonus, member_id=members, bonus_cp=st.sampled_from([1, 100, 2_000, 10_000_000])),
                max_size=2,
            ).map(tuple),
        ),
        "DismissRetainer": st.builds(DismissRetainer, member_id=members),
        "PromoteRetainer": st.builds(PromoteRetainer, member_id=members),
        "ChooseClass": st.builds(
            ChooseClass,
            character_id=members,
            class_id=st.sampled_from(["fighter", "magic_user", "normal_human", "x"]),
            spell_ids=st.sampled_from([(), ("sleep",)]),
        ),
    }


def story_commands() -> st.SearchStrategy:
    """The phase 21 commands, and the commands that move the game between town, the crypt, and peril."""
    movers = st.one_of(
        st.just(TravelToTown()),
        st.just(EnterDungeon(dungeon_id="crypt")),
        st.sampled_from([MoveParty(direction=Direction.EAST), MoveParty(direction=Direction.WEST)]),
        st.sampled_from([Rest(kind="turn"), Rest(kind="day")]),
        st.builds(DamageMember, character_id=st.sampled_from(MEMBERS), amount=st.sampled_from([1, 999])),
    )
    return st.one_of(*phase_21_strategies().values(), movers)


def start(point: str):
    """The golden's game replayed to `point`."""
    log = golden()["command_log"]
    if point == "start":
        return replay([])
    if point == "end":
        return replay(log)
    return replay(log[: golden()["checkpoints"][point]])


def corwin_hidden(session) -> bool:
    return any(record.member_id == CORWIN_ID and record.controller_id is None for record in session.party.companions)


def test_the_fuzz_draws_every_phase_21_command():
    names = {command_class.__name__ for command_class in ALL_COMMAND_CLASSES}
    assert set(phase_21_strategies()) == PHASE_21_COMMANDS
    assert PHASE_21_COMMANDS <= names, "each is a command class the broad fuzz in test_crawl_properties.py draws"
    assert not PHASE_21_COMMANDS & PENDING_COMMANDS


@pytest.mark.slow
@pytest.mark.parametrize("point", POINTS)
@settings(
    max_examples=20, deadline=None, suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture]
)
@given(commands=st.lists(st.one_of(story_commands(), story_commands(), command_strategy()), min_size=1, max_size=20))
def test_fuzzed_commands_from_the_golden_s_game_never_raise_cost_nothing_when_refused_and_never_leak(point, commands):
    session = start(point)
    for command in commands:
        hidden_before = corwin_hidden(session)
        before = session_state(session)
        result = session.execute(command)  # must never raise
        if not result.accepted:
            assert session_state(session) == before, (command.command_type, result.rejections)
            continue
        documents = players_get(session, result.events)
        for document in documents:
            found = roll_leaks(document)
            assert not found, (found, command.command_type, document.get("event_type", "the player view"))
        if hidden_before and corwin_hidden(session):
            for document in documents:
                found = leaks(document, CORWIN_ID, text=FUZZ_TEXT)
                assert not found, (found, command.command_type, document.get("event_type", "the player view"))
        session.view(Visibility.REFEREE)
    restored = load_game(json.loads(json.dumps(save_game(session))))
    assert session_state(restored) == session_state(session)

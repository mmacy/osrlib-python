"""The tactical goldens: scripted battles on the grid, replayed from the command log under each ordering of turns.

Each scenario is played three times, under side initiative with `tactical_side_turns` set to `"phases"` and to
`"combatants"`, and under individual initiative, and each run has a golden file of its own that
`generate_tactical_goldens.py` wrote by playing the run through `GameSession.execute`. The test replays each run's
command log from its master seed with `replay_game` and asserts the referee's event stream, the players' copy of it, and
the transcript byte for byte, the final state of every random number stream, the clock, the mode, the party, and a hash
of the whole final state. A command the script expected the session to refuse gets the same rejections at the same point
of the replay and changes nothing. A moment that needs the battlefield, such as which creatures an area covered, is
measured again on a replay of the log up to the point the script measured it. The run saved and loaded at every command
boundary plays on identically to the straight run. The beats are checked on the golden as well, so a run that stopped
reaching its moments fails here even when the golden is regenerated.

Regenerate with `uv run python tests/generate_tactical_goldens.py` and explain why in the commit message.
"""

import hashlib
import json
from functools import cache

import pytest

from generate_tactical_goldens import FIRE_BALL_AREA, THEMES, final_party, golden_path, players_copies
from osrlib.core import tactical as kernel
from osrlib.core.character import party_from_document, party_to_document
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import Event
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.commands import parse_command
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, replay_session, save_game, session_state
from osrlib.versioning import engine_version
from phase20_fixtures import build_members, missing_beats, serialize_events

REGENERATE_HINT = (
    "golden mismatch; if the change is intentional, regenerate with "
    "`uv run python tests/generate_tactical_goldens.py` and explain why in the commit message"
)

RUNS = {(theme, scenario.name): scenario for theme, scenarios in THEMES.items() for scenario in scenarios}
CASES = sorted(RUNS)


def canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


@cache
def theme_golden(theme: str) -> dict:
    return json.loads(golden_path(theme).read_text(encoding="utf-8"))


def golden(case: tuple[str, str]) -> dict:
    theme, name = case
    return theme_golden(theme)["scenarios"][name]


def replay(case: tuple[str, str], commands: list[dict] | None = None) -> GameSession:
    """The run rebuilt from its seed and its command log, or from the first part of the log in `commands`."""
    recorded = golden(case)
    scenario = RUNS[case]
    return replay_game(
        recorded["master_seed"],
        recorded["party_document"],
        scenario.adventure(),
        scenario.ruleset,
        recorded["command_log"] if commands is None else commands,
    )


def recorded_state_hash(session: GameSession, recorded_ruleset: dict) -> str:
    """The SHA-256 of the session's state without its event log, with its ruleset written as the golden records it.

    The golden records the ruleset as it was written, so a flag added later reads back at its default. The hash leaves
    out each flag the golden doesn't record, once the flag is checked to be at its default, and keeps every other part
    of the state, so the comparison stays exact. `generate_tactical_goldens.state_hash` writes the whole state's hash
    into a new golden.
    """
    state = session_state(session, include_event_log=False)
    # The goldens predate openings, and the state they record is the state play left behind.
    del state["run"]["opening"]
    ruleset = state["run"]["ruleset"]
    defaults = Ruleset().model_dump(mode="json")
    added = [name for name in ruleset if name not in recorded_ruleset]
    assert all(ruleset[name] == defaults[name] for name in added), added
    state["run"]["ruleset"] = {name: value for name, value in ruleset.items() if name in recorded_ruleset}
    return hashlib.sha256(json.dumps(state, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


@cache
def replayed(case: tuple[str, str]) -> GameSession:
    return replay(case)


def test_every_theme_has_its_golden_file_and_every_run_its_entry():
    for theme, scenarios in THEMES.items():
        assert sorted(theme_golden(theme)["scenarios"]) == sorted(scenario.name for scenario in scenarios), theme


@pytest.mark.parametrize("case", CASES, ids=[case[1] for case in CASES])
class TestRun:
    def test_the_party_rebuilds_from_the_roster(self, case):
        # The engine version stamp tracks the package version, and the golden keeps the stamp of the engine
        # that wrote it, so the comparison leaves the stamp out.
        scenario = RUNS[case]
        document = party_to_document(build_members(scenario.roster, scenario.adventure().spells))
        assert document["engine_version"] == engine_version()
        stripped = {key: value for key, value in document.items() if key != "engine_version"}
        expected = {key: value for key, value in golden(case)["party_document"].items() if key != "engine_version"}
        assert canonical(stripped) == canonical(expected), REGENERATE_HINT

    def test_the_seed_ruleset_and_adventure_are_the_runs(self, case):
        recorded, scenario = golden(case), RUNS[case]
        assert recorded["master_seed"] == scenario.seed
        # The golden records the ruleset as it was written, and a flag it doesn't record reads back at its default.
        assert Ruleset.model_validate(recorded["ruleset"]) == scenario.ruleset
        assert recorded["adventure"] == scenario.adventure.__name__

    def test_the_golden_reaches_every_beat(self, case):
        recorded, scenario = golden(case), RUNS[case]
        assert recorded["beats"] == sorted(scenario.beats)
        assert missing_beats(scenario.beats, recorded) == []

    def test_the_command_log_round_trips(self, case):
        for entry in golden(case)["command_log"]:
            assert parse_command(entry).model_dump(mode="json") == entry

    def test_the_event_stream_matches_byte_for_byte(self, case):
        events = serialize_events(replayed(case).event_log)
        assert canonical(events) == canonical(golden(case)["event_log"]), REGENERATE_HINT

    def test_the_players_copy_matches_byte_for_byte(self, case):
        copies = players_copies(replayed(case).event_log)
        assert canonical(copies) == canonical(golden(case)["player_event_log"]), REGENERATE_HINT

    def test_the_transcript_matches(self, case):
        transcript = [format_message(entry) for entry in replayed(case).event_log if isinstance(entry, Event)]
        assert transcript == golden(case)["transcript"], REGENERATE_HINT

    def test_the_streams_clock_and_mode_match(self, case):
        session, recorded = replayed(case), golden(case)
        states = {key: state.model_dump(mode="json") for key, state in session.streams.export_states().items()}
        assert states == recorded["final_stream_states"], REGENERATE_HINT
        assert session.clock.rounds == recorded["final_clock_rounds"]
        assert session.mode.value == recorded["final_mode"]

    def test_the_party_and_the_whole_state_end_as_recorded(self, case):
        session, recorded = replayed(case), golden(case)
        assert canonical(final_party(session)) == canonical(recorded["final_party"]), REGENERATE_HINT
        # The golden records the ruleset as it was written, so a flag added later reads back at its default.
        assert recorded_state_hash(session, recorded["ruleset"]) == recorded["final_state_sha256"], REGENERATE_HINT

    @pytest.mark.slow
    def test_a_save_at_every_command_boundary_loads_back_and_plays_on_identically(self, case):
        # The run goes on from a loaded save after every command, and at each boundary its state is the straight
        # run's. So a save made at any boundary loads back to the straight run's state, and the commands after it
        # take the loaded session to the straight run's next state, and on to its end.
        recorded = golden(case)
        straight = replay(case, [])
        interrupted = replay(case, [])
        for index, entry in enumerate(recorded["command_log"]):
            interrupted = load_game(json.loads(json.dumps(save_game(interrupted))))
            assert session_state(interrupted) == session_state(straight), index
            command = parse_command(entry)
            assert straight.execute(command).accepted, (index, command.command_type)
            assert interrupted.execute(command).accepted, (index, command.command_type)
        assert session_state(interrupted) == session_state(straight) == session_state(replayed(case))

    def test_replay_of_the_final_saves_log_gives_the_same_run(self, case):
        recorded, scenario = golden(case), RUNS[case]
        final = load_game(json.loads(json.dumps(save_game(replayed(case)))))
        rebuilt = replay_game(
            recorded["master_seed"],
            recorded["party_document"],
            scenario.adventure(),
            scenario.ruleset,
            final.command_log,
        )
        assert session_state(rebuilt) == session_state(replayed(case))


REFUSAL_CASES = [(case, index) for case in CASES for index in range(len(golden(case)["refusals"]))]


@pytest.mark.parametrize(("case", "index"), REFUSAL_CASES, ids=[f"{case[1]}-{index}" for case, index in REFUSAL_CASES])
def test_a_refused_command_is_refused_again_and_changes_nothing(case, index):
    refusal = golden(case)["refusals"][index]
    session = replay(case, golden(case)["command_log"][: refusal["at"]])
    before = session_state(session)
    result = session.execute(parse_command(refusal["command"]))
    assert not result.accepted
    assert [rejection.model_dump(mode="json") for rejection in result.rejections] == refusal["rejections"]
    assert session_state(session) == before


def test_a_replay_from_a_save_keeps_the_formation_the_party_started_with():
    # The milestone forms two abreast before its battle. Here the party arrives that way instead, which a party
    # document doesn't record (#1008) and the run's opening does.
    case = ("phase20_tactical_milestone_phases", "milestone_phases")
    recorded, scenario = golden(case), RUNS[case]
    commands = [entry for entry in recorded["command_log"] if entry["command_type"] != "set_party_columns"]
    assert len(commands) == len(recorded["command_log"]) - 1
    party = Party(members=party_from_document(recorded["party_document"]), columns=2)
    session = GameSession.new(party, scenario.adventure(), seed=recorded["master_seed"], ruleset=scenario.ruleset)
    for entry in commands:
        assert session.execute(parse_command(entry)).accepted
    assert session.clock.rounds == recorded["final_clock_rounds"]

    replayed_from_save = replay_session(json.loads(json.dumps(save_game(session))))

    assert replayed_from_save.party.columns == 2
    assert session_state(replayed_from_save) == session_state(session)


def probe_cases(name: str) -> list[tuple[str, str]]:
    return [case for case in CASES if name in golden(case)["probes"]]


def living_on(session: GameSession, squares: set) -> set[str]:
    """The ids of the living creatures standing on `squares`."""
    grid = session.battle.grid
    return {
        key
        for key, place in grid.positions.items()
        if place.square in squares and not has_condition(session.combatant(key), Condition.DEAD)
    }


@pytest.mark.parametrize("case", probe_cases("fire_ball"), ids=[case[1] for case in probe_cases("fire_ball")])
def test_the_fire_ball_takes_the_creatures_its_sphere_covers_and_spares_the_rest(case):
    probe = golden(case)["probes"]["fire_ball"]
    session = replay(case, golden(case)["command_log"][: probe["replay_to"]])
    grid = session.battle.grid
    aim = tuple(probe["aim"])
    assert kernel.has_line_of_sight(grid.battlefield, grid.positions[probe["caster"]].square, aim)
    covered = set(kernel.area_squares(grid.battlefield, "sphere", FIRE_BALL_AREA, aim))
    assert living_on(session, covered) == set(probe["caught"])
    spared = set(probe["spared"])
    assert spared and not spared & living_on(session, covered)
    assert all(not has_condition(session.combatant(goblin), Condition.DEAD) for goblin in spared)
    # The next command is the cast. Every creature the sphere covers saves against it, and none it spared does.
    result = session.execute(parse_command(golden(case)["command_log"][probe["replay_to"]]))
    assert result.accepted
    saves = {event.target_id for event in result.events if event.event_type == "saving_throw_rolled"}
    assert saves == set(probe["caught"])


@pytest.mark.parametrize("case", probe_cases("breath"), ids=[case[1] for case in probe_cases("breath")])
def test_the_breath_takes_the_creatures_its_area_covers(case):
    probe = golden(case)["probes"]["breath"]
    # The breath comes in the probe's last command, and the creatures stand after it where they stood for it.
    session = replay(case, golden(case)["command_log"][: probe["replay_to"] - 1])
    result = session.execute(parse_command(golden(case)["command_log"][probe["replay_to"] - 1]))
    assert result.accepted
    saved = {
        event.target_id
        for event in result.events
        if event.event_type == "saving_throw_rolled" and event.category == "breath"
    }
    grid = session.battle.grid
    breather = session.combatant(probe["breather"])
    params = dict(breather.template.ability("breath_weapon").params)
    here = grid.positions[probe["breather"]].square
    assert here == tuple(probe["from"])
    covered = set(kernel.area_squares(grid.battlefield, params["shape"], params, here, tuple(probe["aim"]))) - {here}
    assert {key for key, place in grid.positions.items() if place.square in covered} == set(probe["caught"])
    assert probe["left_out"] and not {key for key in probe["left_out"] if grid.positions[key].square in covered}, (
        "a member stands outside the breath"
    )
    assert saved == set(probe["caught"])

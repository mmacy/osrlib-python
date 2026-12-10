"""The phase 20 goldens: the range-track battle, characterized rule by rule and replayed from the command log.

Each golden file holds the scenarios of one theme, and each scenario is a whole battle that
`generate_phase20_goldens.py` played through `GameSession.execute`. The test replays each scenario's command log
from its master seed with `replay_game` and asserts the full event stream and transcript byte for byte, the final
state of every random number stream, the clock, and the mode. A command the script expected the session to refuse
gets the same rejections at the same point of the replay, and a round preview the script took gives the same
result, and neither moves a stream. At each checkpoint, a save loads back to the state
of the straight run and continues identically to it. The beats are checked on the golden as well, so a scenario
that stopped reaching its rule fails here even when the golden is regenerated.

Regenerate with `uv run python tests/generate_phase20_goldens.py` and explain why in the commit message.
"""

import json
from functools import cache

import pytest

from generate_phase20_goldens import THEMES, final_party, golden_path
from osrlib.core.character import party_to_document
from osrlib.core.events import Event
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.battle import BattleCandidate, preview_battle_round
from osrlib.crawl.commands import BattleDeclaration, parse_command
from osrlib.crawl.session import GameSession
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game, session_state
from osrlib.versioning import engine_version
from phase20_fixtures import build_members, missing_beats, serialize_events

REGENERATE_HINT = (
    "golden mismatch; if the change is intentional, regenerate with "
    "`uv run python tests/generate_phase20_goldens.py` and explain why in the commit message"
)

SCENARIOS = {(theme, scenario.name): scenario for theme, scenarios in THEMES.items() for scenario in scenarios}
CASES = sorted(SCENARIOS)


def canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


@cache
def theme_golden(theme: str) -> dict:
    return json.loads(golden_path(theme).read_text(encoding="utf-8"))


def golden(case: tuple[str, str]) -> dict:
    theme, name = case
    return theme_golden(theme)["scenarios"][name]


def replay(case: tuple[str, str], commands: list[dict] | None = None) -> GameSession:
    """The scenario rebuilt from its seed and its command log, or the first part of the log in `commands`."""
    recorded = golden(case)
    scenario = SCENARIOS[case]
    return replay_game(
        recorded["master_seed"],
        recorded["party_document"],
        scenario.adventure(),
        scenario.ruleset,
        recorded["command_log"] if commands is None else commands,
    )


@cache
def replayed(case: tuple[str, str]) -> GameSession:
    return replay(case)


def test_every_theme_has_its_golden_file_and_every_scenario_its_entry():
    for theme, scenarios in THEMES.items():
        assert sorted(theme_golden(theme)["scenarios"]) == sorted(scenario.name for scenario in scenarios), theme


@pytest.mark.parametrize("case", CASES, ids=[case[1] for case in CASES])
class TestScenario:
    def test_the_party_rebuilds_from_the_roster(self, case):
        # The engine version stamp tracks the package version, and the golden keeps the stamp of the engine
        # that wrote it, so the comparison leaves the stamp out.
        scenario = SCENARIOS[case]
        document = party_to_document(build_members(scenario.roster, scenario.adventure().spells))
        assert document["engine_version"] == engine_version()
        stripped = {key: value for key, value in document.items() if key != "engine_version"}
        expected = {key: value for key, value in golden(case)["party_document"].items() if key != "engine_version"}
        assert canonical(stripped) == canonical(expected), REGENERATE_HINT

    def test_the_seed_ruleset_and_adventure_are_the_scenarios(self, case):
        recorded, scenario = golden(case), SCENARIOS[case]
        assert recorded["master_seed"] == scenario.seed
        # The golden records the ruleset as it was written, so a flag added later reads back at its default.
        assert Ruleset.model_validate(recorded["ruleset"]) == scenario.ruleset
        assert recorded["adventure"] == scenario.adventure.__name__

    def test_the_golden_reaches_every_beat(self, case):
        recorded, scenario = golden(case), SCENARIOS[case]
        assert recorded["beats"] == sorted(scenario.beats)
        assert missing_beats(scenario.beats, recorded) == []

    def test_the_command_log_round_trips(self, case):
        for entry in golden(case)["command_log"]:
            assert parse_command(entry).model_dump(mode="json") == entry

    def test_the_event_stream_matches_byte_for_byte(self, case):
        events = serialize_events(replayed(case).event_log)
        assert canonical(events) == canonical(golden(case)["event_log"]), REGENERATE_HINT

    def test_the_transcript_matches(self, case):
        transcript = [format_message(entry) for entry in replayed(case).event_log if isinstance(entry, Event)]
        assert transcript == golden(case)["transcript"], REGENERATE_HINT

    def test_the_streams_clock_and_mode_match(self, case):
        session, recorded = replayed(case), golden(case)
        states = {key: state.model_dump(mode="json") for key, state in session.streams.export_states().items()}
        assert states == recorded["final_stream_states"], REGENERATE_HINT
        assert session.clock.rounds == recorded["final_clock_rounds"]
        assert session.mode.value == recorded["final_mode"]

    def test_the_party_ends_as_recorded(self, case):
        assert canonical(final_party(replayed(case))) == canonical(golden(case)["final_party"]), REGENERATE_HINT


CHECKPOINT_CASES = [(case, name) for case in CASES for name in sorted(golden(case)["checkpoints"])]


@pytest.mark.parametrize(
    ("case", "checkpoint"), CHECKPOINT_CASES, ids=[f"{case[1]}-{name}" for case, name in CHECKPOINT_CASES]
)
def test_a_save_at_the_checkpoint_loads_back_and_continues_identically(case, checkpoint):
    recorded = golden(case)
    index = recorded["checkpoints"][checkpoint]
    prefix = replay(case, recorded["command_log"][:index])
    restored = load_game(json.loads(json.dumps(save_game(prefix))))
    assert session_state(restored) == session_state(prefix)
    for entry in recorded["command_log"][index:]:
        command = parse_command(entry)
        assert restored.execute(command).accepted, (checkpoint, command.command_type)
    assert session_state(restored) == session_state(replayed(case))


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


PREVIEW_CASES = [(case, index) for case in CASES for index in range(len(golden(case)["previews"]))]


@pytest.mark.parametrize(("case", "index"), PREVIEW_CASES, ids=[f"{case[1]}-{index}" for case, index in PREVIEW_CASES])
def test_a_preview_gives_the_recorded_result_and_draws_nothing(case, index):
    preview = golden(case)["previews"][index]
    session = replay(case, golden(case)["command_log"][: preview["at"]])
    before = session_state(session)
    result = preview_battle_round(
        session,
        [BattleDeclaration.model_validate(item) for item in preview["declarations"]],
        [BattleCandidate.model_validate(item) for item in preview["candidates"]],
    )
    assert canonical(result.model_dump(mode="json")) == canonical(preview["result"]), REGENERATE_HINT
    assert session_state(session) == before

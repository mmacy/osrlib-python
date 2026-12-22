"""The phase 21 golden: a hire, an adventure with a companion and a peril check, a return, and a settlement.

`generate_phase21_goldens.py` plays one game through `GameSession.execute` from master seed 8 and writes
`goldens/phase21_retainers.json`. Its module docstring tells the story step by step and says what the seed gives at
each step. These tests hold the golden to the plan's "Verification" list:

- The command log replays from the seed to the same events, transcript, clock, mode, party, records, and hiring
  state, and to the same final state of each random number stream, each stream asserted on its own, so that a change
  to one stream's draws fails only that stream's test.
- A save and a load at every command boundary give back the same state, and the loaded session continues to the
  same events and the same end as the straight replay.
- A command the script expected the session to refuse is refused again at the same point and costs no draw, no
  clock time, and no state.
- Nothing the players get at any point of the game, the player view after each command or the players' copy of any
  event, contains a loyalty score, a hiring or loyalty roll, or anything of Corwin's sheet while the referee runs him.

The party document contains the `engine_version` stamp of the engine that wrote it, which changes with every release,
so the comparison leaves the stamp out.

Regenerate with `uv run python tests/generate_phase21_goldens.py` and explain why in the commit message.
"""

import json
from functools import cache

import pytest

from crawl_fixtures import says_loyalty
from generate_phase21_goldens import (
    BEATS,
    CORWIN,
    GOLDEN_PATH,
    ROSTER,
    SCENARIO,
    SEED,
    crypt,
    final_party,
    final_party_records,
    run_scenario,
    stream_states,
)
from osrlib.core.character import party_to_document
from osrlib.core.events import Event, HiringReactionRolledEvent, LoyaltyCheckedEvent, Visibility
from osrlib.core.retainers import HIRING_STREAM, LOYALTY_STREAM
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.commands import Command, parse_command
from osrlib.crawl.events import LoyaltyChangedEvent, player_copy
from osrlib.crawl.session import GameSession
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game, session_state
from osrlib.versioning import engine_version
from phase20_fixtures import build_members, missing_beats, serialize_events
from test_companion_views import leaks

REGENERATE_HINT = (
    "golden mismatch; if the change is intentional, regenerate with "
    "`uv run python tests/generate_phase21_goldens.py` and explain why in the commit message"
)

EXPECTED_STREAMS = {
    "advancement": "the return award's level checks",
    "combat": "the battle",
    "effects": "the battle's effects",
    "encounter": "the goblins' surprise and reaction",
    "hiring": "the search's applicants and the offer's hiring roll",
    "loyalty": "Pell's check in peril and his check after the adventure",
    "monster_action": "the goblins' choices in the battle",
    "monster_spawn": "the goblins' hit points",
    "npc_party": "what Corwin's author left unstated: his spells",
    "wandering": "the day's rest, on a level with no wandering monsters",
}
"""Each stream the game draws from, and what draws from it."""

HIDDEN_TEXT = ("chaotic", CORWIN.id, '"elf"', "Elf", "garlic", '"esp"')
"""The strings on Corwin's sheet and nowhere else the players look: his alignment (the roster is lawful), his author's
id, his true class (quoted, because `"self"` targeting is all over the view), the garlic in his pack, and *ESP*, the
second-level spell the seed's `npc_party` draws put in his spell book, which the other casters in the party can't
cast."""

ROLL_KEYS = frozenset({"roll", "rolls", "total", "modifier", "loyalty", "previous_loyalty", "loyalty_modifier"})
"""The keys of a hiring roll or a loyalty check. A players' copy of a retainer's or a hiring event has none of them."""

RETAINER_CODES = ("town.hiring.", "retainer.", "session.retainer.", "town.retainers.", "session.member.")
"""The prefixes of the codes of the hiring, loyalty, pay, and membership events."""


def canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


@cache
def golden() -> dict:
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))


def without_stamp(document: dict) -> dict:
    return {key: value for key, value in document.items() if key != "engine_version"}


def replay(commands: list[dict] | None = None) -> GameSession:
    """The game rebuilt from the seed and the command log, or the first part of the log in `commands`."""
    recorded = golden()
    return replay_game(
        recorded["master_seed"],
        recorded["party_document"],
        crypt(),
        Ruleset.model_validate(recorded["ruleset"]),
        recorded["command_log"] if commands is None else commands,
    )


@cache
def replayed() -> GameSession:
    return replay()


def commands() -> list[Command]:
    return [parse_command(entry) for entry in golden()["command_log"]]


def results_of(session: GameSession, command: Command) -> list[dict]:
    """Execute a logged command, which the session must accept, and return its events as JSON dicts."""
    result = session.execute(command)
    assert result.accepted, (command.command_type, result.rejections)
    return serialize_events(result.events)


# ---------------------------------------------------------------------- the golden


class TestTheGolden:
    def test_the_script_still_writes_this_golden(self):
        _, written = run_scenario(SEED)
        written["party_document"] = without_stamp(written["party_document"])
        recorded = dict(golden(), party_document=without_stamp(golden()["party_document"]))
        assert canonical(written) == canonical(recorded), REGENERATE_HINT

    def test_the_party_rebuilds_from_the_roster(self):
        document = party_to_document(build_members(ROSTER, crypt().spells))
        assert document["engine_version"] == engine_version()
        assert canonical(without_stamp(document)) == canonical(without_stamp(golden()["party_document"]))

    def test_the_seed_and_the_ruleset_are_the_scenario_s(self):
        assert golden()["master_seed"] == SEED == SCENARIO.seed
        assert Ruleset.model_validate(golden()["ruleset"]) == SCENARIO.ruleset == Ruleset()

    def test_the_golden_reaches_every_beat(self):
        assert golden()["beats"] == sorted(BEATS)
        assert missing_beats(BEATS, golden()) == []

    def test_the_command_log_round_trips(self):
        for entry in golden()["command_log"]:
            assert parse_command(entry).model_dump(mode="json") == entry

    def test_no_listener_issued_a_command(self):
        assert all(entry["source"] is None for entry in golden()["command_log"])


class TestTheStory:
    """The steps of the scenario, read off the golden, so a regenerated golden that lost one fails here."""

    def events(self, code: str, **fields) -> list[dict]:
        return [
            event
            for event in golden()["event_log"]
            if event.get("code") == code and all(event.get(key) == value for key, value in fields.items())
        ]

    def test_pell_joins_as_hild_s_retainer_with_the_loyalty_her_charisma_and_the_roll_give(self):
        (rolled,) = self.events("retainer.hiring.rolled")
        assert rolled["visibility"] == "referee" and rolled["total"] >= 12
        (added,) = self.events("session.member.added", kind="retainer")
        assert added["controller_id"] == "character-0001"
        # srd/Ability_Scores.md, Charisma Modifiers: a CHA of 13 to 15 gives a loyalty of 8. srd/Retainers.md, Retainer
        # Hiring Reactions: "12 or more | Offer accepted, +1 loyalty".
        (record,) = golden()["final_party_records"]["retainers"]
        assert (record["member_id"], record["employer_id"], record["loyalty"]) == (
            "character-0005",
            "character-0001",
            9,
        )

    def test_corwin_joins_under_the_referee_and_leaves(self):
        (added,) = self.events("session.member.added", kind="companion")
        assert added["controller_id"] is None
        (left,) = self.events("session.member.removed", reason="left")
        assert left["character_id"] == added["character_id"] == "character-0006"
        assert golden()["final_party_records"]["companions"] == []

    def test_hild_falls_and_pell_checks_in_peril_and_stays(self):
        log = golden()["event_log"]
        died = next(index for index, event in enumerate(log) if event.get("target_id") == "character-0001")
        (peril,) = self.events("retainer.loyalty.passed", cause="employer_fell")
        assert log.index(peril) > died and peril["retainer_id"] == "character-0005"
        assert not self.events("retainer.loyalty.failed")
        assert not self.events("session.member.control_changed")

    def test_the_wage_comes_from_the_dead_employer_s_purse(self):
        (wage,) = self.events("session.retainer.wage_paid")
        assert (wage["character_id"], wage["paid_cp"], wage["payers"]) == ("character-0005", 100, ["character-0001"])

    def test_the_share_comes_due_and_the_settlement_pays_it_with_the_bonus(self):
        (due,) = self.events("town.retainers.share_due")
        (paid,) = self.events("town.retainers.paid")
        assert paid["paid_cp"] == due["share_cp"] and paid["owed_cp"] == 0
        (after,) = self.events("retainer.loyalty.passed", cause="after_adventure")
        assert after["retainer_id"] == "character-0005"
        (settled,) = self.events("town.retainers.settled")
        assert settled["character_ids"] == ["character-0005"]

    def test_the_refusals_are_the_level_and_the_unsettled_retainer(self):
        codes = [[rejection["code"] for rejection in refusal["rejections"]] for refusal in golden()["refusals"]]
        assert codes == [["town.hiring.applicant_level_too_high"], ["town.retainers.unsettled"]]


# ---------------------------------------------------------------------- the replay


class TestTheReplay:
    def test_the_event_stream_matches_byte_for_byte(self):
        assert canonical(serialize_events(replayed().event_log)) == canonical(golden()["event_log"]), REGENERATE_HINT

    def test_the_transcript_matches(self):
        transcript = [format_message(entry) for entry in replayed().event_log if isinstance(entry, Event)]
        assert transcript == golden()["transcript"], REGENERATE_HINT

    def test_the_clock_and_the_mode_match(self):
        assert replayed().clock.rounds == golden()["final_clock_rounds"]
        assert replayed().mode.value == golden()["final_mode"]

    def test_the_party_its_records_and_the_hiring_state_end_as_recorded(self):
        session = replayed()
        assert canonical(final_party(session)) == canonical(golden()["final_party"]), REGENERATE_HINT
        assert canonical(final_party_records(session)) == canonical(golden()["final_party_records"]), REGENERATE_HINT
        assert canonical(session.hiring.model_dump(mode="json")) == canonical(golden()["final_hiring"]), REGENERATE_HINT

    def test_the_game_draws_from_exactly_the_expected_streams(self):
        assert sorted(golden()["final_stream_states"]) == sorted(EXPECTED_STREAMS)
        assert {HIRING_STREAM.value, LOYALTY_STREAM.value} <= set(stream_states(replayed()))


@pytest.mark.parametrize("stream", sorted(EXPECTED_STREAMS))
def test_each_stream_ends_where_the_golden_says(stream):
    assert stream_states(replayed()).get(stream) == golden()["final_stream_states"][stream], REGENERATE_HINT


# ---------------------------------------------------------------------- saves at every boundary


def test_a_save_and_a_load_at_every_command_boundary_continue_identically():
    """At each boundary, a loaded copy equals the straight replay, and its next command gives the same events.

    The loaded copy is the session that goes on, so the game is saved and loaded at every boundary on its way to the
    end, and the end is the straight replay's.
    """
    straight = replay([])
    saved = replay([])
    for index, command in enumerate(commands()):
        saved = load_game(json.loads(json.dumps(save_game(saved))))
        assert session_state(saved) == session_state(straight), f"the load before command {index}"
        assert results_of(saved, command) == results_of(straight, command), f"command {index}"
    assert session_state(saved) == session_state(straight) == session_state(replayed())
    restored = load_game(json.loads(json.dumps(save_game(saved))))
    assert session_state(restored) == session_state(replayed())


@pytest.mark.parametrize("index", range(len(golden()["refusals"])))
def test_a_refused_command_is_refused_again_at_no_cost(index):
    refusal = golden()["refusals"][index]
    session = replay(golden()["command_log"][: refusal["at"]])
    before = session_state(session)
    rounds = session.clock.rounds
    streams = stream_states(session)
    result = session.execute(parse_command(refusal["command"]))
    assert not result.accepted
    assert [rejection.model_dump(mode="json") for rejection in result.rejections] == refusal["rejections"]
    assert stream_states(session) == streams and session.clock.rounds == rounds
    assert session_state(session) == before


# ---------------------------------------------------------------------- what the players get


def players_get(session: GameSession, events: list[Event]) -> list[dict]:
    """The player view, then the players' copy of each event they are shown, as JSON dicts."""
    documents = [session.view(Visibility.PLAYER).model_dump(mode="json")]
    for event in events:
        copy = player_copy(event)
        assert (copy is None) is (event.visibility is Visibility.REFEREE), event.code
        if copy is not None:
            documents.append(copy.model_dump(mode="json"))
    return documents


def roll_leaks(document: dict) -> list[str]:
    """A loyalty score, or a hiring or loyalty roll, in a document the players get."""
    found = []
    if says_loyalty(json.dumps(document)):
        found.append("the word loyalty")
    if any(document.get("code", "").startswith(prefix) for prefix in RETAINER_CODES):
        found.extend(f"key {key!r}" for key in sorted(ROLL_KEYS & set(document)))
    if document.get("event_type") in ("hiring_reaction_rolled", "loyalty_checked", "loyalty_changed"):
        found.append(f"a {document['event_type']} event")
    return found


def test_nothing_the_players_get_carries_a_roll_a_loyalty_or_the_hidden_sheet():
    """Sweep the player view after every command, and every players' copy of an event, across the whole game."""
    session = replay([])
    corwin_id: str | None = None
    swept_while_hidden = 0
    for command in commands():
        hidden_before = corwin_id is not None and any(
            record.member_id == corwin_id and record.controller_id is None for record in session.party.companions
        )
        result = session.execute(command)
        assert result.accepted
        joined = [event for event in result.events if getattr(event, "kind", None) == "companion"]
        if joined:
            corwin_id = joined[0].character_id
        hidden_now = corwin_id is not None and any(
            record.member_id == corwin_id and record.controller_id is None for record in session.party.companions
        )
        documents = players_get(session, result.events)
        for document in documents:
            found = roll_leaks(document)
            assert not found, (found, command.command_type, document.get("event_type", "the player view"))
        if not (hidden_before or hidden_now):
            continue
        swept_while_hidden += 1
        view = session.view(Visibility.PLAYER)
        if hidden_now:
            assert [companion.id for companion in view.companions] == [corwin_id]
            assert corwin_id not in [member.id for member in view.party]
            assert view.companions[0].class_id == "fighter", "the class he poses as"
        for document in documents:
            found = leaks(document, corwin_id, text=HIDDEN_TEXT)
            assert not found, (found, command.command_type, document.get("event_type", "the player view"))
    assert corwin_id == "character-0006"
    assert swept_while_hidden >= 10, "the sweep must cover the battle Corwin fought in"


def test_the_sweep_finds_what_the_referee_sees():
    """The needles are there to be found: the referee's side has the rolls, the loyalty, and Corwin's sheet."""
    log = replayed().event_log
    assert any(isinstance(event, HiringReactionRolledEvent) for event in log)
    assert any(isinstance(event, LoyaltyCheckedEvent) for event in log)
    assert any(isinstance(event, LoyaltyChangedEvent) for event in log)
    for event in log:
        if isinstance(event, HiringReactionRolledEvent | LoyaltyCheckedEvent | LoyaltyChangedEvent):
            assert roll_leaks(event.model_dump(mode="json")), event.code
    session = replay(golden()["command_log"][: golden()["checkpoints"]["joined"]])
    referee = session.view(Visibility.REFEREE).model_dump(mode="json")
    found = leaks(referee, "character-0006", text=HIDDEN_TEXT)
    # The class's display name is on a sheet the views name by id, so the referee's view has the id alone.
    for needle in set(HIDDEN_TEXT) - {"Elf"}:
        assert f"text {needle!r}" in found, needle
    assert "key 'scores' beside the member's id" in found
    assert "loyal" in json.dumps(referee)

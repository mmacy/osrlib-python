"""Tests for hiring retainers in town: the search, the offer, the town's memory, and what the players see of it.

The contract these tests state:

- `SeekRetainers` is a play command, legal in town. It spends a day, takes the town's search fee from the party's
  purses, and fills the session's pool of applicants: the adventure's named candidates, who stay until hired, and
  the applicants it rolls, who leave at the next search. Every die comes from the `hiring` stream.
- `OfferRetainer` is a play command, legal in town. It rolls an applicant's answer to one character's offer with
  the character's Charisma, the terms of the offer, the character's reputation, and the town's ill will. An
  applicant who accepts joins at the back of the marching order as that character's retainer.
- `SetReputation` and `SetHiringIllWill` are referee commands, legal in every mode.
- Each refusal costs nothing: no draw, no time, no change, and no `hiring` stream where there was none.
- The players see the applicants, each offer's answer, and each hire. They never see a hiring roll, its
  modifiers, or a loyalty score.
- A game with no hiring activity saves an empty town and has no hiring stream. Hiring survives loading and replay.
"""

import json
from functools import cache

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from crawl_fixtures import build_party, says_loyalty
from osrlib.core.abilities import AbilityScore
from osrlib.core.character import Character, party_to_document
from osrlib.core.clock import TimeUnit
from osrlib.core.dice import roll
from osrlib.core.events import HiringReactionRolledEvent, Visibility
from osrlib.core.items import Coins, MagicItemInstance
from osrlib.core.npc import generate_npc_adventurer, roll_npc_class_and_level
from osrlib.core.retainers import HIRING_STREAM, starting_loyalty
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl import _hiring
from osrlib.crawl.adventure import Adventure, RetainerCandidate, TownRetainers, TownSpec, validate_adventure
from osrlib.crawl.commands import (
    CONSEQUENCE_COMMAND_CLASSES,
    AdvanceTime,
    GrantCoins,
    GrantControl,
    MakePlayerCharacter,
    OfferRetainer,
    RemoveMember,
    ReorderParty,
    Rest,
    SeekRetainers,
    SessionMode,
    SetHiringIllWill,
    SetReputation,
    SetRetainer,
    parse_command,
)
from osrlib.crawl.events import (
    ApplicantFound,
    ApplicantsFoundEvent,
    IllWillChangedEvent,
    LoyaltyChangedEvent,
    MemberAddedEvent,
    OfferAnsweredEvent,
    ReputationChangedEvent,
    RetainerHiredEvent,
    parse_any_event,
    player_copy,
)
from osrlib.crawl.hiring import Applicant, HiringState, _lower_reputation
from osrlib.crawl.party import CompanionRecord, MemberKind, Party, _put_companion
from osrlib.crawl.session import GameSession
from osrlib.crawl.states import TownState
from osrlib.crawl.views import ApplicantView, build_player_view, build_referee_view
from osrlib.data import load_equipment, load_monsters
from osrlib.errors import ContentValidationError
from osrlib.messages import format_message
from osrlib.persistence import load_game, replay_game, save_game, session_state
from test_add_member import SEED, frozen_state, quiet_adventure, session_in, stream_states
from test_commands import REFEREE_COMMANDS
from test_crawl_properties import command_strategy
from test_member_control import ALL_MODES, STRANGER, assert_free
from test_party_records import CLERIC, LEAD, MAGE, THIEF, party_with, retainer
from test_remove_member import die

HIRED = "character-0005"
"""The id the first applicant the stock party hires gets as a member."""

DAY_ROUNDS = 8640
"""A day on the clock: 144 turns of 60 rounds."""

BRENNA = RetainerCandidate(
    id="marsh-guide",
    name="Brenna",
    class_id="thief",
    level=1,
    item_ids=("dagger", "leather", "torch", "arrows", "arrows", "chainmail", "sword"),
    wage_cp_per_day=300,
    treasure_share_pct=25,
)
"""A named candidate with her own gear and terms. A thief wears the leather and takes the dagger and the sword in
hand, and carries the chainmail, which her class can't wear."""

OLD_TAM = RetainerCandidate(id="old-tam", name="Old Tam", class_id="cleric", level=3)
"""A named candidate on the standard terms and the standard kit, above the stock party's level."""


# ---------------------------------------------------------------------- fixtures


def town_with(**fields) -> Adventure:
    """The quiet delve, with these `TownRetainers` fields on its town."""
    adventure = quiet_adventure()
    town = adventure.town.model_copy(update={"retainers": TownRetainers(**fields)})
    return adventure.model_copy(update={"town": town})


def session_of(adventure: Adventure | None = None, *, seed: int = SEED, party: Party | None = None, ruleset=None):
    """A session in town with the stock party, whose members are level 1 with a Charisma of 11."""
    return GameSession.new(
        party if party is not None else build_party(),
        adventure if adventure is not None else quiet_adventure(),
        seed=seed,
        ruleset=ruleset,
    )


def town_state(session: GameSession) -> TownState:
    """Return the town for test setup. The collections on `session.hiring` reject edits."""
    return session.setting_state.towns[session.adventure_state.key]


def saved_town(payload: dict) -> dict:
    return payload["setting_state"]["towns"][payload["adventure_state"]["key"]]


def assert_refused(session: GameSession, command, code: str, /, **params) -> None:
    """The command is refused with `code` alone and these params, at no cost: no draw, no time, no change.

    The comparison of the streams covers their names, so a refusal that made the `hiring` stream fails here.
    """
    state = frozen_state(session)
    streams = stream_states(session)
    rounds = session.clock.rounds
    logged, recorded = len(session.command_log), len(session.event_log)
    result = session.execute(command)
    assert not result.accepted
    assert [rejection.code for rejection in result.rejections] == [code]
    assert result.rejections[0].params == params
    assert list(result.events) == []
    assert stream_states(session) == streams, "a refusal draws nothing and makes no stream"
    assert session.clock.rounds == rounds, "a refusal spends no time"
    assert (len(session.command_log), len(session.event_log)) == (logged, recorded), "a refusal isn't recorded"
    assert frozen_state(session) == state, "a refusal changes nothing"


def sheet(name: str = "Wulf", class_id: str = "fighter", level: int = 1) -> Character:
    """A character with no id, as an applicant's sheet, built with no draw."""
    return Character(
        name=name,
        class_id=class_id,
        race="human",
        level=level,
        xp=0,
        scores={ability: 10 for ability in AbilityScore},
        alignment="neutral",
        max_hp=5 * level,
        current_hp=5 * level,
    )


def stand(session: GameSession, name: str = "Wulf", *, level: int = 1, **fields) -> Applicant:
    """Put an applicant in the pool with no search, so the offer under test makes the hiring stream's first draw."""
    values = {"wage_cp_per_day": 100 * level, "treasure_share_pct": 50, **fields}
    applicant = Applicant(id=session.allocator.allocate("applicant"), character=sheet(name, level=level), **values)
    town = town_state(session)
    town.applicants = [*town.applicants, applicant]
    return applicant


def first_roll(seed: int) -> int:
    """The first 2d6 a session with this seed rolls on the `hiring` stream."""
    stream = RngStreams(master_seed=seed).get(HIRING_STREAM)
    return stream.randbelow(6) + 1 + stream.randbelow(6) + 1


def seed_rolling(total: int) -> int:
    """The lowest seed whose first hiring roll is `total`."""
    return next(seed for seed in range(10_000) if first_roll(seed) == total)


def next_roll(session: GameSession) -> int:
    """The next 2d6 the session will roll on its `hiring` stream, read from a copy of the stream."""
    copy = RngStreams(master_seed=session.master_seed)
    copy.restore_states(session.streams.export_states())
    stream = copy.get(HIRING_STREAM)
    return stream.randbelow(6) + 1 + stream.randbelow(6) + 1


@cache
def _seed_rolling_after_a_search(total: int, town: str) -> int:
    adventure = quiet_adventure()
    retainers = TownRetainers.model_validate_json(town)
    adventure = adventure.model_copy(update={"town": adventure.town.model_copy(update={"retainers": retainers})})
    for seed in range(10_000):
        session = GameSession.new(build_party(), adventure, seed=seed)
        assert session.execute(SeekRetainers()).accepted
        if next_roll(session) == total:
            return seed
    raise AssertionError(total)


def seed_rolling_after_a_search(total: int, **town) -> int:
    """The lowest seed whose first hiring roll after one search, in a town with these fields, is `total`."""
    return _seed_rolling_after_a_search(total, TownRetainers(**town).model_dump_json())


# Seeds by the first 2d6 of the hiring stream. On the SRD's Retainer Hiring Reactions table, with no modifier, a 2
# is ill will, a 4 is a refusal, a 7 is "Roll again", a 10 is an acceptance, and a 12 is an acceptance with +1
# loyalty.
ROLLS_2, ROLLS_4, ROLLS_5, ROLLS_7, ROLLS_8, ROLLS_10, ROLLS_11, ROLLS_12 = (
    seed_rolling(total) for total in (2, 4, 5, 7, 8, 10, 11, 12)
)


def offer(session: GameSession, applicant_id: str, *, by: str = LEAD, wage: int = 100, share: int = 50):
    command = OfferRetainer(character_id=by, applicant_id=applicant_id, wage_cp_per_day=wage, treasure_share_pct=share)
    result = session.execute(command)
    assert result.accepted, result.rejections
    return list(result.events)


def the_roll(events) -> HiringReactionRolledEvent:
    (rolled,) = [event for event in events if isinstance(event, HiringReactionRolledEvent)]
    return rolled


def seek(session: GameSession) -> ApplicantsFoundEvent:
    result = session.execute(SeekRetainers())
    assert result.accepted, result.rejections
    found = result.events[-1]
    assert isinstance(found, ApplicantsFoundEvent)
    return found


def pool(session: GameSession) -> list[tuple[str, str, str, int]]:
    return [
        (applicant.id, applicant.character.name, applicant.character.class_id, applicant.character.level)
        for applicant in session.hiring.applicants
    ]


def expected_first_search(session: GameSession, **search) -> list[Character]:
    """The applicants a session's first search rolls, from `parallel_first_search`."""
    return parallel_first_search(session, **search)[0]


def parallel_first_search(
    session: GameSession, *, dice: str = "1d4-1", cap: int = 1, named=()
) -> tuple[list[Character], dict]:
    """The applicants a session's first search rolls, drawn here in the order the command draws them.

    The count comes first. Each applicant is then a class and a level on the SRD's table, a name, and the
    character. The session's seed gives the same `hiring` stream here as in the session. The second value is the
    state the draws leave that stream in, as `stream_states` gives a session's.
    """
    streams = RngStreams(master_seed=session.master_seed)
    stream = streams.get(HIRING_STREAM)
    for candidate in named:
        generate_npc_adventurer(candidate.class_id, candidate.level, stream=stream, kit=candidate.item_ids is None)
    count = max(0, roll(dice, stream).total)
    taken = {member.name for member in session.party.members} | {candidate.name for candidate in named}
    characters = []
    for _ in range(count):
        rolled = roll_npc_class_and_level("basic", stream=stream)
        free = [name for name in _hiring._NAMES if name not in taken]
        name = free[stream.randbelow(len(free))]
        taken.add(name)
        characters.append(generate_npc_adventurer(rolled.class_id, min(rolled.level, cap), stream=stream, name=name))
    return characters, streams.export_states()[HIRING_STREAM].model_dump(mode="json")


def seed_finding(count: int, **search) -> int:
    """The lowest seed whose first search, in a town with these fields, rolls `count` applicants."""
    adventure = town_with(**search) if search else quiet_adventure()
    dice = search.get("applicants_dice", "1d4-1")
    named = search.get("candidates", ())
    return next(
        seed
        for seed in range(10_000)
        if len(expected_first_search(session_of(adventure, seed=seed), dice=dice, named=named)) == count
    )


def veteran(level: int = 3, charisma: int = 11) -> Character:
    """A fighter of a level above the stock party's, to lead it."""
    scores = {ability: 11 for ability in AbilityScore}
    scores[AbilityScore.CHA] = charisma
    return Character(
        name="Hild",
        class_id="fighter",
        race="human",
        level=level,
        xp=0,
        scores=scores,
        alignment="lawful",
        max_hp=8 * level,
        current_hp=8 * level,
    )


def led_by(leader: Character) -> Party:
    """The stock party with `leader` in the lead's place."""
    return Party(members=[leader, *build_party().members[1:]])


# ---------------------------------------------------------------------- the contract


class TestTheContract:
    @pytest.mark.parametrize("command_class", [SeekRetainers, OfferRetainer])
    def test_the_play_commands_are_legal_in_town_alone(self, command_class):
        assert not (command_class.__doc__ or "").startswith("Referee:")
        assert command_class.allowed_modes == frozenset({SessionMode.TOWN})
        assert command_class.model_fields["command_type"].default not in REFEREE_COMMANDS

    @pytest.mark.parametrize("command_class", [SetReputation, SetHiringIllWill])
    def test_the_rulings_are_referee_commands_legal_in_every_mode_but_returning(self, command_class):
        assert (command_class.__doc__ or "").startswith("Referee:")
        assert command_class.allowed_modes == frozenset(SessionMode) - {SessionMode.RETURNING}
        assert command_class.model_fields["command_type"].default in REFEREE_COMMANDS

    def test_no_adventure_document_can_issue_them(self):
        hiring = {SeekRetainers, OfferRetainer, SetReputation, SetHiringIllWill}
        assert not hiring & set(CONSEQUENCE_COMMAND_CLASSES)

    def test_the_commands_round_trip_through_the_union(self):
        commands = (
            SeekRetainers(),
            OfferRetainer(character_id=LEAD, applicant_id="applicant-0001", wage_cp_per_day=150, treasure_share_pct=40),
            SetReputation(character_id=LEAD, reputation=-2),
            SetHiringIllWill(ill_will=False),
        )
        for command in commands:
            assert parse_command(json.loads(command.model_dump_json())) == command

    @pytest.mark.parametrize(
        "field, value",
        [
            ("wage_cp_per_day", -1),
            ("wage_cp_per_day", 100_000_001),
            ("treasure_share_pct", -1),
            ("treasure_share_pct", 101),
        ],
    )
    def test_terms_out_of_range_never_make_an_offer(self, field, value):
        fields = {"wage_cp_per_day": 100, "treasure_share_pct": 50, field: value}
        with pytest.raises(ValueError):
            OfferRetainer(character_id=LEAD, applicant_id="applicant-0001", **fields)

    @pytest.mark.parametrize("reputation", [-3, 1])
    def test_a_reputation_out_of_range_never_makes_a_command(self, reputation):
        # The SRD's Retainers page allows "A penalty of -1 or -2", so nothing is below -2, and a good name gives
        # no bonus.
        with pytest.raises(ValueError):
            SetReputation(character_id=LEAD, reputation=reputation)

    def test_the_players_events_say_nothing_of_a_roll_or_a_loyalty_score(self):
        for event_class in (
            ApplicantFound,
            ApplicantsFoundEvent,
            OfferAnsweredEvent,
            RetainerHiredEvent,
            ReputationChangedEvent,
            IllWillChangedEvent,
        ):
            hidden = [
                name
                for name in event_class.model_fields
                if any(word in name for word in ("roll", "loyal", "modifier", "total", "candidate"))
            ]
            assert not hidden, (event_class.__name__, hidden)

    def test_each_event_is_the_players_and_has_a_message(self):
        found = ApplicantFound(
            applicant_id="applicant-0001",
            name="Wulf",
            class_id="fighter",
            level=1,
            wage_cp_per_day=100,
            treasure_share_pct=50,
        )
        answer = dict(
            character_id=LEAD, applicant_id="applicant-0001", name="Wulf", wage_cp_per_day=200, treasure_share_pct=50
        )
        events = {
            ApplicantsFoundEvent(): "The party spends a day looking for retainers. Nobody is for hire.",
            ApplicantsFoundEvent(
                applicants=(found,),
                new_applicant_ids=("applicant-0001",),
                fee_gp=5,
                payers=(LEAD, THIEF),
                payments_gp=(3, 2),
            ): (
                "The party spends a day looking for retainers, for 5 gp paid by character-0001 3 gp and "
                "character-0002 2 gp. For hire: Wulf (applicant-0001), a level 1 fighter who asks 100 cp a day and "
                "50% of a share of treasure."
            ),
            OfferAnsweredEvent(code="town.hiring.offer_accepted", member_id=HIRED, **answer): (
                "Wulf accepts character-0001's offer of 200 cp a day and 50% of a share of treasure."
            ),
            OfferAnsweredEvent(code="town.hiring.offer_refused", **answer): (
                "Wulf refuses character-0001's offer of 200 cp a day and 50% of a share of treasure, and will hear "
                "no more from them."
            ),
            OfferAnsweredEvent(code="town.hiring.offer_ill_will", **answer): (
                "Wulf takes offence at character-0001's offer of 200 cp a day and 50% of a share of treasure, and "
                "leaves."
            ),
            RetainerHiredEvent(
                character_id=HIRED, employer_id=LEAD, wage_cp_per_day=200, treasure_share_pct=50, xp_share_pct=50
            ): (
                "character-0005 enters character-0001's service for 200 cp a day, 50% of a share of treasure, and "
                "50% of their XP."
            ),
            ReputationChangedEvent(character_id=LEAD, reputation=-1, previous_reputation=0): (
                "character-0001's reputation as an employer is -1, changed from 0."
            ),
            IllWillChangedEvent(ill_will=True): "Word of an insulted applicant makes hiring in town harder.",
            IllWillChangedEvent(ill_will=False): "The town no longer holds an applicant's ill will against the party.",
        }
        for event, message in events.items():
            assert event.visibility is Visibility.PLAYER
            assert player_copy(event) == event
            assert parse_any_event(event.model_dump(mode="json")) == event
            assert format_message(event) == message

    def test_an_answer_event_takes_only_an_answer_s_code(self):
        with pytest.raises(ValueError):
            OfferAnsweredEvent(
                code="town.hiring.hired",
                character_id=LEAD,
                applicant_id="applicant-0001",
                name="Wulf",
                wage_cp_per_day=100,
                treasure_share_pct=50,
            )


# ---------------------------------------------------------------------- the search


class TestSeekingRetainers:
    @pytest.mark.parametrize("mode", [mode for mode in ALL_MODES if mode != "town"])
    def test_a_search_outside_town_is_refused_and_leaves_no_hiring_stream(self, mode):
        session = session_in(mode)
        assert_refused(
            session, SeekRetainers(), "session.command.wrong_mode", **{"command": "seek_retainers", "mode": mode}
        )
        assert HIRING_STREAM not in stream_states(session)
        assert session.hiring.is_empty

    def test_a_search_spends_a_day_on_the_clock(self):
        session = session_of()
        before = session.clock.rounds
        result = session.execute(SeekRetainers())
        assert result.accepted
        assert session.clock.rounds - before == DAY_ROUNDS
        assert session.mode is SessionMode.TOWN
        codes = [event.code for event in result.events]
        # The day's dusk and dawn pass, and the new day is charged for, before the applicants are found.
        assert codes[:2] == ["session.time.dusk", "session.time.dawn"]
        assert codes[-1] == "town.hiring.applicants_found"

    def test_a_day_of_searching_is_not_a_day_of_rest(self):
        searched, rested = session_of(), session_of()
        for session in (searched, rested):
            session.member(LEAD).current_hp = 1
        searched.execute(SeekRetainers())
        rested.execute(Rest(kind="day"))
        assert rested.sleep_count == 1 and rested.member(LEAD).current_hp > 1
        assert searched.sleep_count == 0 and searched.member(LEAD).current_hp == 1
        assert searched.clock.rounds == rested.clock.rounds

    def test_a_search_from_partway_through_a_turn_ends_at_the_end_of_a_turn_as_a_rest_does(self):
        searched, rested = session_of(), session_of()
        for session in (searched, rested):
            assert session.execute(AdvanceTime(n=7, unit=TimeUnit.ROUND)).accepted
        searched.execute(SeekRetainers())
        rested.execute(Rest(kind="day"))
        # The turn in progress is the first of the 144, so the day is 7 rounds short of 8,640.
        assert searched.clock.rounds == rested.clock.rounds == DAY_ROUNDS

    def test_every_die_of_the_search_comes_from_the_hiring_stream(self):
        # A twin lets the same day pass with no search. Whatever the day itself draws, the two differ only in the
        # `hiring` stream, which the twin doesn't have.
        session, twin = session_of(), session_of()
        assert HIRING_STREAM not in stream_states(session)
        seek(session)
        assert twin.execute(AdvanceTime(n=144, unit=TimeUnit.TURN)).accepted
        searched, passed = stream_states(session), stream_states(twin)
        assert set(searched) - set(passed) == {HIRING_STREAM}
        assert {name: state for name, state in searched.items() if name != HIRING_STREAM} == passed
        assert session.clock.rounds == twin.clock.rounds

    @pytest.mark.parametrize("seed", range(40, 60))
    def test_the_first_search_rolls_the_applicants_in_a_fixed_order_of_draws(self, seed):
        session = session_of(seed=seed)
        expected, stream_after = parallel_first_search(session)
        found = seek(session)
        assert [applicant.character for applicant in session.hiring.applicants] == expected
        # The parallel draw left its stream where the session left the session's, so the search drew nothing more.
        assert stream_states(session)[HIRING_STREAM] == stream_after
        assert len(expected) <= 3, "1d4-1 finds at most three"
        assert [applicant.id for applicant in session.hiring.applicants] == [
            f"applicant-{number:04d}" for number in range(1, len(expected) + 1)
        ]
        assert found.new_applicant_ids == tuple(applicant.id for applicant in session.hiring.applicants)
        assert all(
            applicant.candidate_id is None and applicant.refused == () for applicant in session.hiring.applicants
        )

    def test_the_default_dice_find_from_none_to_three(self):
        counts = {len(expected_first_search(session_of(seed=seed))) for seed in range(200)}
        assert counts == {0, 1, 2, 3}

    def test_a_golden_search(self):
        # One literal search, so a change to the order of the draws, the name list, or the kernel's builder shows
        # here as well as in the parallel draw above. Scoped to the `hiring` stream: nothing else is drawn.
        session = session_of(seed=17, party=led_by(veteran(level=2)))
        seek(session)
        assert pool(session) == [
            ("applicant-0001", "Nils", "fighter", 2),
            ("applicant-0002", "Gisela", "cleric", 2),
        ]

    def test_a_search_that_finds_nobody_still_passes_the_day(self):
        session = session_of(seed=seed_finding(0))
        found = seek(session)
        assert found.applicants == () and found.new_applicant_ids == ()
        assert session.hiring.applicants == []
        assert session.clock.rounds == DAY_ROUNDS
        assert HIRING_STREAM in stream_states(session)

    def test_an_applicant_is_a_whole_character_with_a_kit_and_no_id(self):
        session = session_of(seed=seed_finding(3))
        seek(session)
        for applicant in session.hiring.applicants:
            character = applicant.character
            assert character.id is None
            assert character.current_hp == character.max_hp > 0
            assert set(character.scores) == set(AbilityScore)
            assert character.inventory.worn_armour is not None or character.class_id == "magic_user"
            assert any(instance.template.id == "rations_standard" for instance in character.inventory.items)

    def test_an_applicant_asks_a_gold_piece_a_day_for_each_level_and_a_half_share(self):
        # srd/Retainers.md, Standard Rate, under Wages and Upkeep: "a fee of 1gp per day plus a half share of
        # treasure".
        # The level's multiple is osrlib's, from "More experienced retainers will want a higher rate of pay".
        session = session_of(seed=seed_finding(3), party=led_by(veteran(level=3)))
        seek(session)
        assert {applicant.character.level for applicant in session.hiring.applicants} > {1}
        for applicant in session.hiring.applicants:
            assert applicant.wage_cp_per_day == 100 * applicant.character.level
            assert applicant.treasure_share_pct == 50

    def test_no_rolled_applicant_is_above_the_highest_living_player_character(self):
        for seed in range(30):
            session = session_of(seed=seed)
            seek(session)
            assert all(applicant.character.level == 1 for applicant in session.hiring.applicants)
        levels = set()
        for seed in range(30):
            session = session_of(seed=seed, party=led_by(veteran(level=2)))
            seek(session)
            levels |= {applicant.character.level for applicant in session.hiring.applicants}
        assert levels == {1, 2}, "the Basic column's 1d3 reaches 3, and the cap of 2 holds it"

    def test_the_cap_ignores_the_dead_and_everyone_who_is_not_a_player_character(self):
        dead_lead = session_of(party=led_by(veteran(level=3)))
        die(dead_lead, LEAD)
        hired_lead = session_of(party=led_by(veteran(level=3)))
        assert hired_lead.execute(SetRetainer(member_id=LEAD, employer_id=THIEF)).accepted
        living_lead = session_of(party=led_by(veteran(level=3)))
        assert (_hiring._level_cap(dead_lead), _hiring._level_cap(hired_lead), _hiring._level_cap(living_lead)) == (
            1,
            1,
            3,
        )

    def test_a_second_search_replaces_the_rolled_applicants_and_never_reuses_an_id(self):
        session = session_of(seed=seed_finding(3))
        seek(session)
        first = [applicant.id for applicant in session.hiring.applicants]
        found = seek(session)
        second = [applicant.id for applicant in session.hiring.applicants]
        assert not set(first) & set(second)
        assert found.new_applicant_ids == tuple(second)
        assert tuple(applicant.applicant_id for applicant in found.applicants) == tuple(second)
        seen = set(first) | set(second)
        for _ in range(5):
            seek(session)
            ids = {applicant.id for applicant in session.hiring.applicants}
            assert not ids & seen
            seen |= ids
        assert session.clock.rounds == 7 * DAY_ROUNDS

    def test_no_two_people_for_hire_share_a_name_with_each_other_or_the_party(self):
        for seed in range(40):
            session = session_of(town_with(applicants_dice="2d4"), seed=seed)
            seek(session)
            names = [applicant.character.name for applicant in session.hiring.applicants]
            assert len(set(names)) == len(names)
            assert not set(names) & {member.name for member in session.party.members}
            assert set(names) <= set(_hiring._NAMES)

    def test_the_name_list_has_no_repeat_and_a_fallback_when_it_runs_out(self):
        assert len(set(_hiring._NAMES)) == len(_hiring._NAMES)
        stream = RngStreams(master_seed=1).get(HIRING_STREAM)
        before = stream.export_state()
        assert _hiring._free_name(set(_hiring._NAMES), "Applicant 7", stream) == "Applicant 7"
        assert stream.export_state() == before, "no draw when no name is free"

    def test_the_event_lists_the_pool_as_the_player_view_does(self):
        session = session_of(seed=seed_finding(2))
        found = seek(session)
        view = build_player_view(session)
        assert [
            (
                entry.applicant_id,
                entry.name,
                entry.class_id,
                entry.level,
                entry.wage_cp_per_day,
                entry.treasure_share_pct,
            )
            for entry in found.applicants
        ] == [
            (entry.id, entry.name, entry.class_id, entry.level, entry.wage_cp_per_day, entry.treasure_share_pct)
            for entry in view.town_applicants
        ]
        assert found.fee_gp == 0 and found.payers == () and found.payments_gp == ()


class TestTheSearchFee:
    def test_the_party_pays_the_fee_in_marching_order_down_to_the_last_copper(self):
        session = session_of(town_with(search_fee_gp=5))
        session.execute(GrantCoins(character_id=LEAD, coins=Coins(gp=2, sp=9)))
        session.execute(GrantCoins(character_id=CLERIC, coins=Coins(gp=10)))
        die(session, CLERIC)
        preview = session.preview_payment(SeekRetainers())
        assert HIRING_STREAM not in stream_states(session)
        found = seek(session)
        assert (found.fee_gp, found.payers, found.payments_cp) == (5, (LEAD, CLERIC), (290, 210))
        assert (preview.payers, preview.payments_cp) == (found.payers, found.payments_cp)
        assert found.payments_gp == ()
        assert f"{LEAD} 290 cp" in format_message(found)
        assert session.member(LEAD).inventory.purse.value_cp == 0
        assert session.member(CLERIC).inventory.purse.value_cp == 790

    def test_a_fee_the_purses_cannot_pay_is_refused_at_no_cost(self):
        session = session_of(town_with(search_fee_gp=5))
        session.execute(GrantCoins(character_id=LEAD, coins=Coins(gp=2, sp=9)))
        session.execute(GrantCoins(character_id=THIEF, coins=Coins(gp=2, cp=9)))
        # The party is one copper piece short.
        assert_refused(session, SeekRetainers(), "items.purchase.insufficient_funds", cost_gp=5)
        assert HIRING_STREAM not in stream_states(session)
        view = build_player_view(session)
        assert [(refusal.code, refusal.params) for refusal in view.town_seek_retainers_rejections] == [
            ("items.purchase.insufficient_funds", {"cost_gp": 5})
        ]
        assert view.town_retainer_search_fee_gp == 5 and view.town_healing_funds_gp == 4

    def test_the_view_says_a_search_the_party_can_pay_for_is_accepted(self):
        session = session_of(town_with(search_fee_gp=5))
        session.execute(GrantCoins(character_id=MAGE, coins=Coins(pp=1)))
        assert build_player_view(session).town_seek_retainers_rejections == ()
        assert seek(session).payers == (MAGE,)
        assert session.member(MAGE).inventory.purse.value_cp == 0

    def test_a_companion_the_referee_controls_pays_no_part_of_the_fee(self):
        # Issue 865: the plan walked every member, so the players' event named a purse they can't see.
        session = session_of(town_with(search_fee_gp=5))
        _put_companion(session.party, CompanionRecord(member_id=THIEF))
        session.execute(GrantCoins(character_id=LEAD, coins=Coins(gp=50)))
        session.execute(GrantCoins(character_id=THIEF, coins=Coins(gp=10)))
        assert session.execute(ReorderParty(order=(THIEF, LEAD, CLERIC, MAGE))).accepted
        found = seek(session)
        assert (found.fee_gp, found.payers, found.payments_gp) == (5, (LEAD,), (5,))
        assert session.member(THIEF).inventory.purse.value_cp == 1_000
        assert session.member(LEAD).inventory.purse.value_cp == 4_500

    def test_the_check_and_the_view_count_only_the_purses_the_players_see(self):
        session = session_of(town_with(search_fee_gp=5))
        _put_companion(session.party, CompanionRecord(member_id=THIEF))
        session.execute(GrantCoins(character_id=THIEF, coins=Coins(gp=100)))
        view = build_player_view(session)
        assert view.town_healing_funds_gp == 0
        assert [refusal.code for refusal in view.town_seek_retainers_rejections] == [
            "items.purchase.insufficient_funds"
        ]
        assert_refused(session, SeekRetainers(), "items.purchase.insufficient_funds", cost_gp=5)
        assert session.member(THIEF).inventory.purse.value_cp == 10_000
        # Once a player controls the companion, their purse pays as any member's does.
        assert session.execute(GrantControl(member_id=THIEF, character_id=LEAD)).accepted
        assert build_player_view(session).town_seek_retainers_rejections == ()
        assert seek(session).payers == (THIEF,)

    def test_a_town_with_no_fee_charges_nothing(self):
        session = session_of()
        view = build_player_view(session)
        assert view.town_retainer_search_fee_gp == 0 and view.town_seek_retainers_rejections == ()
        assert seek(session).fee_gp == 0


class TestTheTownsDice:
    def test_dice_that_cannot_roll_above_nothing_find_only_the_named(self):
        for seed in range(20):
            session = session_of(town_with(applicants_dice="1d4-4", candidates=(BRENNA,)), seed=seed)
            seek(session)
            assert [applicant.candidate_id for applicant in session.hiring.applicants] == ["marsh-guide"]

    @pytest.mark.parametrize("seed", range(10))
    def test_the_town_s_dice_set_the_count(self, seed):
        session = session_of(town_with(applicants_dice="2d4"), seed=seed)
        expected = expected_first_search(session, dice="2d4")
        seek(session)
        assert 2 <= len(expected) <= 8
        assert [applicant.character for applicant in session.hiring.applicants] == expected

    @pytest.mark.parametrize("dice", ["", "lots", "1d7", "3d8", "21d4-60x2", "1d20+1"])
    def test_dice_that_do_not_parse_or_roll_more_than_twenty_never_make_a_town(self, dice):
        with pytest.raises(ValueError):
            TownRetainers(applicants_dice=dice)

    def test_dice_that_roll_exactly_twenty_do(self):
        assert TownRetainers(applicants_dice="1d20").applicants_dice == "1d20"

    @pytest.mark.parametrize("fee", [-1, 1_000_001])
    def test_a_fee_out_of_range_never_makes_a_town(self, fee):
        with pytest.raises(ValueError):
            TownRetainers(search_fee_gp=fee)


# ---------------------------------------------------------------------- named candidates


class TestNamedCandidates:
    def test_the_named_answer_the_first_search_in_the_adventure_s_order(self):
        session = session_of(
            town_with(candidates=(BRENNA, OLD_TAM)), seed=seed_finding(2, candidates=(BRENNA, OLD_TAM))
        )
        found = seek(session)
        assert [applicant.candidate_id for applicant in session.hiring.applicants] == [
            "marsh-guide",
            "old-tam",
            None,
            None,
        ]
        assert pool(session)[:2] == [
            ("applicant-0001", "Brenna", "thief", 1),
            ("applicant-0002", "Old Tam", "cleric", 3),
        ]
        assert len(found.new_applicant_ids) == 4

    def test_a_candidate_asks_the_terms_the_adventure_states_or_the_standard_ones(self):
        session = session_of(town_with(applicants_dice="1d4-4", candidates=(BRENNA, OLD_TAM)))
        seek(session)
        brenna, tam = session.hiring.applicants
        assert (brenna.wage_cp_per_day, brenna.treasure_share_pct) == (300, 25)
        # A 3rd-level candidate with no stated terms asks 1 gp a day for each level and a half share.
        assert (tam.wage_cp_per_day, tam.treasure_share_pct) == (300, 50)

    def test_a_candidate_comes_with_the_gear_the_adventure_lists(self):
        session = session_of(town_with(applicants_dice="1d4-4", candidates=(BRENNA,)))
        seek(session)
        inventory = session.hiring.applicants[0].character.inventory
        assert inventory.worn_armour is not None and inventory.worn_armour.template.id == "leather"
        assert [wielded.template.id for wielded in inventory.wielded] == ["dagger", "sword"]
        # The lots: one torch entry is 6 torches, and two quivers are 40 arrows in one stack. A thief can't wear
        # the chainmail, so she carries it.
        assert {instance.template.id: instance.quantity for instance in inventory.items} == {
            "torch": 6,
            "arrows": 40,
            "chainmail": 1,
        }

    def test_a_lot_of_sling_stones_is_one_stone(self):
        slinger = BRENNA.model_copy(
            update={"item_ids": ("sling", "sling_stones", "sling_stones", "sling_stones", "silver_tipped_arrow")}
        )
        session = session_of(town_with(applicants_dice="1d4-4", candidates=(slinger,)))
        seek(session)
        inventory = session.hiring.applicants[0].character.inventory
        assert {instance.template.id: instance.quantity for instance in inventory.items} == {
            "sling_stones": 3,
            "silver_tipped_arrow": 1,
        }
        assert [wielded.template.id for wielded in inventory.wielded] == ["sling"]

    def test_a_candidate_with_no_listed_gear_has_the_class_kit_and_one_with_an_empty_list_has_nothing(self):
        bare = OLD_TAM.model_copy(update={"id": "bare", "name": "Bare Bet", "item_ids": ()})
        session = session_of(town_with(applicants_dice="1d4-4", candidates=(OLD_TAM, bare)))
        seek(session)
        tam, bet = (applicant.character.inventory for applicant in session.hiring.applicants)
        assert tam.worn_armour is not None and tam.wielded and tam.items
        assert bet.worn_armour is None and not bet.wielded and not bet.items and bet.shield is None

    def test_a_candidate_s_sheet_is_the_kernel_s_builder_s(self):
        session = session_of(town_with(applicants_dice="1d4-4", candidates=(OLD_TAM,)))
        stream = RngStreams(master_seed=session.master_seed).get(HIRING_STREAM)
        expected = generate_npc_adventurer("cleric", 3, stream=stream, name="Old Tam")
        seek(session)
        assert session.hiring.applicants[0].character == expected

    def test_a_candidate_stays_through_later_searches_with_the_same_id_and_refusals(self):
        session = session_of(town_with(candidates=(BRENNA,)), seed=ROLLS_4)
        seek(session)
        brenna = session.hiring.applicants[0]
        stay = session.hiring.applicants[0].model_copy(update={"refused": (LEAD,)})
        town_state(session).applicants = [stay, *session.hiring.applicants[1:]]
        for _ in range(3):
            found = seek(session)
            assert session.hiring.applicants[0] == stay
            assert brenna.id not in found.new_applicant_ids
            assert [applicant.candidate_id for applicant in session.hiring.applicants].count("marsh-guide") == 1

    def test_a_hired_candidate_is_gone_for_good_and_brings_her_gear(self):
        town = dict(applicants_dice="1d4-4", candidates=(BRENNA,))
        session = session_of(town_with(**town), seed=seed_rolling_after_a_search(10, **town))
        seek(session)
        gear = session.hiring.applicants[0].character.inventory.model_dump()
        events = offer(session, "applicant-0001", wage=300, share=25)
        assert events[1].code == "town.hiring.offer_accepted"
        hired = session.member(HIRED)
        assert hired.name == "Brenna" and hired.inventory.model_dump() == gear
        assert session.party.retainer_record(HIRED).wage_cp_per_day == 300
        assert session.hiring.applicants == [] and session.hiring.departed_candidates == ["marsh-guide"]
        for _ in range(3):
            assert seek(session).applicants == ()

    def test_a_candidate_who_leaves_with_ill_will_is_gone_for_good(self):
        town = dict(applicants_dice="1d4-4", candidates=(BRENNA,))
        session = session_of(town_with(**town), seed=seed_rolling_after_a_search(2, **town))
        seek(session)
        events = offer(session, "applicant-0001", wage=300, share=25)
        assert events[1].code == "town.hiring.offer_ill_will"
        assert session.hiring.applicants == [] and session.hiring.departed_candidates == ["marsh-guide"]
        assert session.hiring.ill_will and len(session.party.members) == 4
        for _ in range(3):
            assert seek(session).applicants == ()

    def test_a_candidate_who_refuses_one_character_stays_for_the_others(self):
        town = dict(applicants_dice="1d4-4", candidates=(BRENNA,))
        session = session_of(town_with(**town), seed=seed_rolling_after_a_search(4, **town))
        seek(session)
        events = offer(session, "applicant-0001", wage=300, share=25)
        assert events[1].code == "town.hiring.offer_refused"
        seek(session)
        assert [(found.id, found.candidate_id, found.refused) for found in session.hiring.applicants] == [
            ("applicant-0001", "marsh-guide", (LEAD,))
        ]
        assert session.hiring.departed_candidates == []


class TestValidatingCandidates:
    def problems(self, candidate: RetainerCandidate) -> list[str]:
        try:
            validate_adventure(town_with(candidates=(candidate,)), load_monsters(), load_equipment())
        except ContentValidationError as error:
            return [line for line in str(error).splitlines() if "town retainer candidate" in line]
        return []

    def test_a_sound_candidate_validates(self):
        validate_adventure(town_with(candidates=(BRENNA, OLD_TAM)), load_monsters(), load_equipment())

    def test_an_unknown_class_is_reported(self):
        assert self.problems(BRENNA.model_copy(update={"class_id": "bard"})) == [
            "town retainer candidate 'marsh-guide' has unknown class 'bard'"
        ]

    def test_a_level_above_the_class_s_highest_is_reported(self):
        # srd/Halfling.md: "| Maximum level | 8 |".
        assert self.problems(OLD_TAM.model_copy(update={"class_id": "halfling", "level": 9})) == [
            "town retainer candidate 'old-tam' has level 9, and halfling levels are 1-8"
        ]
        assert self.problems(OLD_TAM.model_copy(update={"class_id": "halfling", "level": 8})) == []

    def test_an_item_no_catalog_has_is_reported_once(self):
        assert self.problems(BRENNA.model_copy(update={"item_ids": ("dagger", "vorpal_spoon", "vorpal_spoon")})) == [
            "town retainer candidate 'marsh-guide' carries unknown item 'vorpal_spoon'"
        ]

    def test_a_magic_item_is_reported(self):
        assert self.problems(BRENNA.model_copy(update={"item_ids": ("potion_of_healing",)})) == [
            "town retainer candidate 'marsh-guide' carries unknown item 'potion_of_healing'"
        ]

    @pytest.mark.parametrize(
        "change",
        [{"class_id": "bard"}, {"class_id": "halfling", "level": 9}, {"item_ids": ("vorpal_spoon",)}],
        ids=["class", "level", "item"],
    )
    def test_a_session_refuses_an_adventure_whose_candidate_it_could_not_build(self, change):
        adventure = town_with(candidates=(BRENNA.model_copy(update=change),))
        with pytest.raises(ContentValidationError, match="town retainer candidate 'marsh-guide'"):
            GameSession.new(build_party(), adventure, seed=SEED)
        # A save is refused the same way, so no loaded game can raise from a search.
        document = save_game(session_of(town_with(candidates=(BRENNA,))))
        candidate = document["payload"]["adventure"]["town"]["retainers"]["candidates"][0]
        candidate.update({key: list(value) if isinstance(value, tuple) else value for key, value in change.items()})
        with pytest.raises(ContentValidationError, match="town retainer candidate 'marsh-guide'"):
            load_game(document)

    def test_an_adventure_s_bundled_item_is_gear_a_candidate_can_carry(self):
        from osrlib.core.items import GearTemplate

        adventure = town_with(candidates=(BRENNA.model_copy(update={"item_ids": ("marsh_map",)}),))
        adventure = adventure.model_copy(
            update={"items": (GearTemplate(id="marsh_map", name="Map of the marsh", cost_gp=0),)}
        )
        validate_adventure(adventure, load_monsters(), load_equipment())
        session = session_of(adventure)
        seek(session)
        named = next(applicant for applicant in session.hiring.applicants if applicant.candidate_id == "marsh-guide")
        assert [instance.template.id for instance in named.character.inventory.items] == ["marsh_map"]

    def test_two_candidates_cannot_share_an_id(self):
        with pytest.raises(ValueError, match="marsh-guide"):
            TownRetainers(candidates=(BRENNA, BRENNA.model_copy(update={"name": "Other Brenna"})))

    @pytest.mark.parametrize(
        "change",
        [
            {"id": ""},
            {"name": "  "},
            {"level": -1},
            {"wage_cp_per_day": -1},
            {"wage_cp_per_day": 100_000_001},
            {"treasure_share_pct": -1},
            {"treasure_share_pct": 101},
        ],
    )
    def test_a_field_out_of_range_never_makes_a_candidate(self, change):
        with pytest.raises(ValueError):
            RetainerCandidate(**{**BRENNA.model_dump(), **change})

    def test_a_town_names_at_most_a_hundred_candidates(self):
        crowd = tuple(
            RetainerCandidate(id=f"hand-{number}", name=f"Hand {number}", class_id="fighter") for number in range(101)
        )
        assert len(TownRetainers(candidates=crowd[:100]).candidates) == 100
        with pytest.raises(ValidationError):
            TownRetainers(candidates=crowd)
        # A document with more fails to load, so no session and no save has such a town.
        document = json.loads(town_with(candidates=crowd[:100]).model_dump_json())
        assert len(Adventure.model_validate(document).town.retainers.candidates) == 100
        document["town"]["retainers"]["candidates"].append(crowd[100].model_dump(mode="json"))
        with pytest.raises(ValidationError):
            Adventure.model_validate(document)
        assert TownRetainers.model_json_schema()["properties"]["candidates"]["maxItems"] == 100

    def test_a_candidate_lists_at_most_a_hundred_items(self):
        assert len(BRENNA.model_copy(update={"item_ids": ("torch",) * 100}).item_ids) == 100
        with pytest.raises(ValidationError):
            RetainerCandidate(**{**BRENNA.model_dump(), "item_ids": ("torch",) * 101})
        item_ids = RetainerCandidate.model_json_schema()["properties"]["item_ids"]
        assert any(branch.get("maxItems") == 100 for branch in item_ids.get("anyOf", [item_ids]))

    def test_a_town_that_says_nothing_of_hiring_serializes_as_it_did_before_the_field(self):
        assert "retainers" not in TownSpec(name="Startingdale").model_dump()
        assert "retainers" not in quiet_adventure().model_dump(mode="json")["town"]
        assert TownSpec.model_validate({"name": "Startingdale"}).retainers is None

    def test_a_town_s_hiring_round_trips_through_the_adventure_document(self):
        adventure = town_with(applicants_dice="1d6", search_fee_gp=5, candidates=(BRENNA, OLD_TAM))
        document = json.loads(adventure.model_dump_json())
        assert document["town"]["retainers"]["candidates"][0]["id"] == "marsh-guide"
        assert Adventure.model_validate(document) == adventure


# ---------------------------------------------------------------------- the offer's refusals


class TestRefusingAnOffer:
    """Each refusal comes before the roll, so it leaves the hiring stream unmade."""

    def refused(self, session: GameSession, code: str, *, by: str = LEAD, to: str = "applicant-0001", **params):
        command = OfferRetainer(character_id=by, applicant_id=to, wage_cp_per_day=100, treasure_share_pct=50)
        assert_refused(session, command, code, **params)
        assert HIRING_STREAM not in stream_states(session)

    @pytest.mark.parametrize("mode", [mode for mode in ALL_MODES if mode != "town"])
    def test_an_offer_outside_town(self, mode):
        session = session_in(mode)
        stand(session)
        self.refused(session, "session.command.wrong_mode", **{"command": "offer_retainer", "mode": mode})

    def test_an_employer_nobody_knows(self):
        session = session_of()
        stand(session)
        self.refused(session, "session.command.unknown_member", by=STRANGER, character=STRANGER)

    def test_a_dead_employer(self):
        session = session_of()
        die(session, LEAD)
        stand(session)
        self.refused(session, "session.command.member_incapacitated", character=LEAD)

    def test_an_employer_who_is_a_retainer(self):
        session = session_of(party=party_with(retainers=[retainer(MAGE, LEAD)]))
        stand(session)
        self.refused(session, "town.hiring.employer_not_player_character", by=MAGE, character=MAGE, kind="retainer")

    def test_an_employer_who_is_a_companion(self):
        session = session_of(party=party_with(companions=[CompanionRecord(member_id=MAGE, controller_id=LEAD)]))
        stand(session)
        self.refused(session, "town.hiring.employer_not_player_character", by=MAGE, character=MAGE, kind="companion")

    def test_an_applicant_nobody_knows(self):
        session = session_of()
        stand(session)
        self.refused(session, "town.hiring.unknown_applicant", to="applicant-0099", applicant="applicant-0099")

    def test_an_applicant_who_already_refused_the_character(self):
        session = session_of()
        stand(session, refused=(LEAD,))
        self.refused(session, "town.hiring.offer_already_refused", character=LEAD, applicant="applicant-0001")

    def test_an_employer_at_the_limit_their_charisma_sets(self):
        # srd/Ability_Scores.md, Charisma Modifiers: a CHA of 3 keeps 1 retainer.
        leader = veteran(level=1, charisma=3)
        session = session_of(party=led_by(leader))
        assert session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD)).accepted
        stand(session)
        self.refused(session, "town.hiring.retainer_limit_reached", character=LEAD, limit=1)

    def test_a_dead_retainer_takes_up_none_of_the_limit(self):
        leader = veteran(level=1, charisma=3)
        session = session_of(party=led_by(leader), seed=ROLLS_10)
        assert session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD)).accepted
        die(session, MAGE)
        stand(session)
        assert build_player_view(session).town_offer_rejections[LEAD]["applicant-0001"] == ()
        offer(session, "applicant-0001")

    def test_an_applicant_above_the_employer_s_level(self):
        # srd/Retainers.md: retainers "must be of equal or lower level to the hiring PC".
        session = session_of()
        stand(session, level=2)
        self.refused(
            session,
            "town.hiring.applicant_level_too_high",
            character=LEAD,
            applicant="applicant-0001",
            level=1,
            applicant_level=2,
        )

    def test_an_applicant_of_the_employer_s_own_level_is_not_refused(self):
        session = session_of(party=led_by(veteran(level=2)), seed=ROLLS_10)
        stand(session, level=2)
        offer(session, "applicant-0001", wage=200)

    def test_the_checks_come_in_a_fixed_order(self):
        # A retainer at their limit, offering to an applicant above their level who has refused them: the kind is
        # reported, then the refusal, then the limit, then the level.
        leader = veteran(level=1, charisma=3)
        session = session_of(party=led_by(leader))
        assert session.execute(SetRetainer(member_id=MAGE, employer_id=LEAD)).accepted
        stand(session, level=2, refused=(LEAD, MAGE))
        self.refused(session, "town.hiring.employer_not_player_character", by=MAGE, character=MAGE, kind="retainer")
        self.refused(
            session,
            "town.hiring.employer_not_player_character",
            by=MAGE,
            to="applicant-0099",
            character=MAGE,
            kind="retainer",
        )
        self.refused(session, "town.hiring.unknown_applicant", to="applicant-0099", applicant="applicant-0099")
        self.refused(session, "town.hiring.offer_already_refused", character=LEAD, applicant="applicant-0001")
        stand(session, "Edda", level=2)
        self.refused(session, "town.hiring.retainer_limit_reached", to="applicant-0002", character=LEAD, limit=1)
        assert session.execute(MakePlayerCharacter(member_id=MAGE)).accepted
        self.refused(
            session,
            "town.hiring.applicant_level_too_high",
            to="applicant-0002",
            character=LEAD,
            applicant="applicant-0002",
            level=1,
            applicant_level=2,
        )


# ---------------------------------------------------------------------- the offer's roll


class TestTheHiringRoll:
    @pytest.mark.parametrize(
        "asked_wage, asked_share, wage, share, modifier",
        [
            (100, 50, 100, 50, 0),
            (100, 50, 99, 50, -1),
            (100, 50, 100, 49, -1),
            (100, 50, 0, 0, -2),
            (100, 50, 199, 99, 0),
            (100, 50, 200, 50, 1),
            (100, 50, 100, 100, 1),
            (100, 50, 200, 100, 2),
            (100, 50, 5_000, 100, 2),
            (100, 50, 200, 49, 0),
            (100, 50, 99, 100, 0),
            # A candidate's own asking terms move both marks.
            (300, 25, 300, 25, 0),
            (300, 25, 599, 24, -1),
            (300, 25, 600, 100, 2),
            # A term has to better what was asked to be generous: a full share to one who asked it is only fair.
            (300, 100, 300, 100, 0),
            (300, 100, 600, 100, 1),
            # Twice nothing is nothing, so the generous mark for an applicant who asks no wage is 1 gp a day, the
            # example rate of srd/Retainers.md, Standard Rate: "a fee of 1gp per day".
            (0, 0, 0, 0, 0),
            (0, 0, 1, 0, 0),
            (0, 0, 99, 0, 0),
            (0, 0, 100, 0, 1),
            (0, 0, 5_000, 0, 1),
            (0, 0, 1, 100, 1),
            (0, 0, 100, 100, 2),
            (0, 50, 100, 49, 0),
            (0, 50, 99, 50, 0),
        ],
    )
    def test_each_term_scores_against_what_the_applicant_asks(self, asked_wage, asked_share, wage, share, modifier):
        session = session_of()
        stand(session, wage_cp_per_day=asked_wage, treasure_share_pct=asked_share)
        rolled = the_roll(offer(session, "applicant-0001", wage=wage, share=share))
        assert rolled.offer_modifier == modifier
        assert (rolled.charisma_modifier, rolled.reputation_modifier, rolled.ill_will_modifier) == (0, 0, 0)

    @pytest.mark.parametrize(
        "charisma, modifier",
        # srd/Ability_Scores.md, Charisma Modifiers, NPC Reactions: 3 is -2, 4-8 is -1, 9-12 is none, 13-17 is +1,
        # and 18 is +2.
        [(3, -2), (4, -1), (8, -1), (9, 0), (12, 0), (13, 1), (17, 1), (18, 2)],
    )
    def test_the_employer_s_charisma_modifies_the_roll(self, charisma, modifier):
        session = session_of(party=led_by(veteran(level=1, charisma=charisma)))
        stand(session)
        rolled = the_roll(offer(session, "applicant-0001"))
        assert rolled.charisma_modifier == modifier
        assert rolled.total == rolled.rolls[-1] + modifier

    @pytest.mark.parametrize("reputation", [0, -1, -2])
    def test_the_employer_s_reputation_modifies_the_roll(self, reputation):
        session = session_of()
        if reputation:
            assert session.execute(SetReputation(character_id=LEAD, reputation=reputation)).accepted
        stand(session)
        rolled = the_roll(offer(session, "applicant-0001"))
        assert rolled.reputation_modifier == reputation

    def test_another_character_s_reputation_does_not(self):
        session = session_of()
        assert session.execute(SetReputation(character_id=THIEF, reputation=-2)).accepted
        stand(session)
        assert the_roll(offer(session, "applicant-0001")).reputation_modifier == 0

    def test_the_roll_names_the_employer_and_the_applicant_and_sums_the_four_modifiers(self):
        session = session_of(party=led_by(veteran(level=1, charisma=18)), seed=ROLLS_10)
        assert session.execute(SetReputation(character_id=LEAD, reputation=-1)).accepted
        assert session.execute(SetHiringIllWill(ill_will=True)).accepted
        stand(session)
        rolled = the_roll(offer(session, "applicant-0001", wage=200, share=100))
        assert (rolled.character_id, rolled.applicant_id) == (LEAD, "applicant-0001")
        assert (
            rolled.charisma_modifier,
            rolled.offer_modifier,
            rolled.reputation_modifier,
            rolled.ill_will_modifier,
        ) == (
            2,
            2,
            -1,
            -1,
        )
        assert (rolled.rolls, rolled.modifier, rolled.total, rolled.result) == ((10,), 2, 12, "accepted")

    def test_roll_again_is_rolled_at_once_in_the_same_command(self):
        session = session_of(seed=ROLLS_7)
        stand(session)
        events = offer(session, "applicant-0001")
        rolled = the_roll(events)
        assert rolled.rolls[0] == 7 and len(rolled.rolls) > 1
        assert events[1].code in OfferAnsweredEvent.allowed_codes

    def test_the_roll_is_the_only_draw_and_the_offer_takes_no_time(self):
        session = session_of(seed=ROLLS_10)
        stand(session)
        before = stream_states(session)
        rounds = session.clock.rounds
        offer(session, "applicant-0001")
        after = stream_states(session)
        assert {name for name in after if after[name] != before.get(name)} == {HIRING_STREAM}
        assert session.clock.rounds == rounds


# ---------------------------------------------------------------------- the three answers


class TestAnAcceptedOffer:
    def hire(self, seed: int = ROLLS_10, **session_fields):
        session = session_of(seed=seed, **session_fields)
        applicant = stand(session)
        session.hiring.applicants[0].character.inventory.purse.gp = 3
        return session, applicant, offer(session, applicant.id, wage=150, share=60)

    def test_the_applicant_joins_at_the_back_with_the_gear_they_came_with(self):
        session, applicant, _ = self.hire()
        assert [member.id for member in session.party.members] == [LEAD, THIEF, CLERIC, MAGE, HIRED]
        hired = session.member(HIRED)
        assert hired.name == "Wulf" and hired.inventory.purse.gp == 3
        assert hired.model_dump(exclude={"id"}) == applicant.character.model_dump(exclude={"id"})
        assert session.hiring.applicants == []

    def test_the_record_has_the_terms_offered_and_the_employer_gives_the_orders(self):
        session, _, _ = self.hire()
        record = session.party.retainer_record(HIRED)
        assert record is not None
        assert (record.employer_id, record.controller_id) == (LEAD, LEAD)
        assert (record.wage_cp_per_day, record.treasure_share_pct, record.xp_share_pct) == (150, 60, 50)
        assert (record.owed_cp, record.deserting) == (0, False)
        assert session.party.kind_of(HIRED) is MemberKind.RETAINER
        assert session.party.controller_of(HIRED) == LEAD
        assert [member.id for member in session.party.retainers_of(LEAD)] == [HIRED]

    def test_the_experience_share_is_the_ruleset_s(self):
        session, _, _ = self.hire(ruleset=Ruleset(retainer_xp_pct=25))
        assert session.party.retainer_record(HIRED).xp_share_pct == 25

    @pytest.mark.parametrize(
        "charisma, seed, loyalty",
        # srd/Ability_Scores.md, Charisma Modifiers, Loyalty: 3 is 4, 9-12 is 7, 18 is 10. srd/Retainers.md, Retainer
        # Hiring Reactions: "12 or more | Offer accepted, +1 loyalty".
        [
            (11, ROLLS_10, 7),
            (11, ROLLS_12, 8),
            (3, ROLLS_12, 4),
            (18, ROLLS_8, 10),
            (18, ROLLS_10, 11),
            (18, ROLLS_12, 11),
        ],
    )
    def test_loyalty_starts_at_the_employer_s_charisma_and_one_higher_on_twelve_or_more(self, charisma, seed, loyalty):
        session = session_of(party=led_by(veteran(level=1, charisma=charisma)), seed=seed)
        stand(session)
        events = offer(session, "applicant-0001")
        rolled = the_roll(events)
        assert rolled.result == "accepted"
        assert session.party.retainer_record(HIRED).loyalty == loyalty
        assert loyalty == starting_loyalty(charisma, 1 if rolled.total >= 12 else 0)

    def test_the_events_tell_the_players_the_answer_and_the_hire_and_the_referee_the_rest(self):
        _, _, events = self.hire()
        assert [type(event) for event in events] == [
            HiringReactionRolledEvent,
            OfferAnsweredEvent,
            MemberAddedEvent,
            RetainerHiredEvent,
            LoyaltyChangedEvent,
        ]
        assert [event.visibility.value for event in events] == ["referee", "player", "player", "player", "referee"]
        assert events[1] == OfferAnsweredEvent(
            code="town.hiring.offer_accepted",
            character_id=LEAD,
            applicant_id="applicant-0001",
            name="Wulf",
            wage_cp_per_day=150,
            treasure_share_pct=60,
            member_id=HIRED,
        )
        assert events[2] == MemberAddedEvent(
            character_id=HIRED, name="Wulf", class_id="fighter", level=1, kind=MemberKind.RETAINER, controller_id=LEAD
        )
        assert events[3] == RetainerHiredEvent(
            character_id=HIRED, employer_id=LEAD, wage_cp_per_day=150, treasure_share_pct=60, xp_share_pct=50
        )
        assert events[4] == LoyaltyChangedEvent(character_id=HIRED, loyalty=7)

    def test_an_acceptance_looks_the_same_to_the_players_whatever_the_roll(self):
        plain = self.hire(ROLLS_10)[2]
        high = self.hire(ROLLS_12)[2]
        assert the_roll(plain).total == 10 and the_roll(high).total == 12
        shown = [[copy for event in events if (copy := player_copy(event)) is not None] for events in (plain, high)]
        assert shown[0] == shown[1]
        assert len(shown[0]) == 3

    def test_a_character_hires_up_to_their_limit_and_no_further(self):
        # srd/Ability_Scores.md, Charisma Modifiers: a CHA of 4 keeps 2 retainers.
        session = session_of(party=led_by(veteran(level=1, charisma=4)))
        hired = 0
        for number in range(1, 40):
            applicant = stand(session, f"Hand {number}")
            if build_player_view(session).town_offer_rejections[LEAD][applicant.id]:
                break
            events = offer(session, applicant.id, wage=200, share=100)
            hired += events[1].code == "town.hiring.offer_accepted"
        assert hired == 2 == len(session.party.living_retainers_of(LEAD))
        assert_refused(
            session,
            OfferRetainer(character_id=LEAD, applicant_id=applicant.id, wage_cp_per_day=200, treasure_share_pct=100),
            "town.hiring.retainer_limit_reached",
            character=LEAD,
            limit=2,
        )

    def test_a_hired_retainer_takes_the_next_member_id_after_one_that_left(self):
        session = session_of(seed=ROLLS_10)
        assert session.execute(RemoveMember(character_id=MAGE)).accepted
        stand(session)
        offer(session, "applicant-0001")
        assert [member.id for member in session.party.members] == [LEAD, THIEF, CLERIC, HIRED]


class TestARefusedOffer:
    def test_the_applicant_stays_and_hears_no_more_from_that_character(self):
        session = session_of(seed=ROLLS_4)
        applicant = stand(session)
        events = offer(session, applicant.id)
        assert [type(event) for event in events] == [HiringReactionRolledEvent, OfferAnsweredEvent]
        assert events[1].code == "town.hiring.offer_refused" and events[1].member_id is None
        assert [(found.id, found.refused) for found in session.hiring.applicants] == [(applicant.id, (LEAD,))]
        assert len(session.party.members) == 4 and not session.hiring.ill_will
        assert_refused(
            session,
            OfferRetainer(character_id=LEAD, applicant_id=applicant.id, wage_cp_per_day=10_000, treasure_share_pct=100),
            "town.hiring.offer_already_refused",
            character=LEAD,
            applicant=applicant.id,
        )

    def test_another_character_can_still_make_the_applicant_an_offer(self):
        session = session_of(seed=ROLLS_4)
        applicant = stand(session)
        offer(session, applicant.id)
        view = build_player_view(session)
        assert [refusal.code for refusal in view.town_offer_rejections[LEAD][applicant.id]] == [
            "town.hiring.offer_already_refused"
        ]
        assert view.town_offer_rejections[THIEF][applicant.id] == ()
        events = offer(session, applicant.id, by=THIEF, wage=200, share=100)
        assert the_roll(events).character_id == THIEF

    def test_a_refusal_of_one_applicant_is_no_refusal_of_another(self):
        session = session_of(seed=ROLLS_4)
        first, second = stand(session), stand(session, "Edda")
        offer(session, first.id)
        assert build_player_view(session).town_offer_rejections[LEAD][second.id] == ()


class TestAnAnswerOfIllWill:
    def test_the_applicant_leaves_and_the_town_remembers(self):
        session = session_of(seed=ROLLS_2)
        applicant = stand(session)
        events = offer(session, applicant.id)
        assert [type(event) for event in events] == [HiringReactionRolledEvent, OfferAnsweredEvent, IllWillChangedEvent]
        assert events[1].code == "town.hiring.offer_ill_will"
        assert events[2] == IllWillChangedEvent(ill_will=True)
        assert session.hiring.applicants == [] and session.hiring.ill_will
        assert len(session.party.members) == 4
        assert build_player_view(session).town_hiring_ill_will is True

    def test_later_rolls_in_the_town_are_at_minus_one_for_everybody(self):
        # srd/Retainers.md: "a –1 penalty to further hiring reaction rolls made in the same settlement or area".
        session = session_of(seed=ROLLS_2)
        offer(session, stand(session).id)
        for by in (LEAD, THIEF):
            rolled = the_roll(offer(session, stand(session, f"Hand of {by}").id, by=by))
            assert rolled.ill_will_modifier == -1

    def test_a_second_applicant_s_ill_will_adds_nothing(self):
        session = session_of()
        assert session.execute(SetHiringIllWill(ill_will=True)).accepted
        assert session.execute(SetReputation(character_id=LEAD, reputation=-2)).accepted
        insulted = 0
        for number in range(60):
            applicant = stand(session, f"Hand {number}")
            events = offer(session, applicant.id, wage=0, share=0)
            assert the_roll(events).ill_will_modifier == -1
            assert not [event for event in events if isinstance(event, IllWillChangedEvent)]
            insulted += events[1].code == "town.hiring.offer_ill_will"
            town_state(session).applicants = []
        assert insulted > 1 and session.hiring.ill_will is True

    def test_a_referee_clears_it_and_sets_it(self):
        session = session_of()
        assert_refused(session, SetHiringIllWill(ill_will=False), "town.hiring.ill_will_unchanged")
        assert assert_free(session, SetHiringIllWill(ill_will=True)) == [IllWillChangedEvent(ill_will=True)]
        assert_refused(session, SetHiringIllWill(ill_will=True), "town.hiring.ill_will_unchanged")
        assert assert_free(session, SetHiringIllWill(ill_will=False)) == [IllWillChangedEvent(ill_will=False)]
        assert not session.hiring.ill_will and session.hiring.is_empty
        stand(session)
        assert the_roll(offer(session, "applicant-0001")).ill_will_modifier == 0

    @pytest.mark.parametrize("mode", ALL_MODES)
    def test_the_ruling_is_legal_in_every_mode(self, mode):
        session = session_in(mode)
        assert assert_free(session, SetHiringIllWill(ill_will=True)) == [IllWillChangedEvent(ill_will=True)]
        assert HIRING_STREAM not in stream_states(session)


# ---------------------------------------------------------------------- reputation


class TestReputation:
    def test_a_referee_sets_it_and_the_players_see_it(self):
        session = session_of()
        events = assert_free(session, SetReputation(character_id=THIEF, reputation=-2))
        assert events == [ReputationChangedEvent(character_id=THIEF, reputation=-2, previous_reputation=0)]
        assert session.hiring.reputation == {THIEF: -2}
        assert [member.reputation for member in build_player_view(session).party] == [0, -2, 0, 0]
        events = assert_free(session, SetReputation(character_id=THIEF, reputation=0))
        assert events == [ReputationChangedEvent(character_id=THIEF, reputation=0, previous_reputation=-2)]
        assert session.hiring.reputation == {} and session.hiring.is_empty

    def test_a_ruling_that_changes_nothing_or_names_nobody_is_refused(self):
        session = session_of()
        assert_refused(
            session, SetReputation(character_id=LEAD, reputation=0), "party.reputation.unchanged", character=LEAD
        )
        assert_refused(
            session,
            SetReputation(character_id=STRANGER, reputation=-1),
            "session.command.unknown_member",
            character=STRANGER,
        )
        session.execute(SetReputation(character_id=LEAD, reputation=-1))
        assert_refused(
            session, SetReputation(character_id=LEAD, reputation=-1), "party.reputation.unchanged", character=LEAD
        )

    @pytest.mark.parametrize("mode", ALL_MODES)
    def test_the_ruling_is_legal_in_every_mode_and_for_the_dead(self, mode):
        session = session_in(mode)
        member = session.party.members[0].id
        events = assert_free(session, SetReputation(character_id=member, reputation=-1))
        assert events == [ReputationChangedEvent(character_id=member, reputation=-1, previous_reputation=0)]

    def test_a_retainer_who_leaves_unpaid_costs_one_to_a_floor_of_minus_two(self):
        # The command that lets a retainer go unpaid calls this helper once for that retainer.
        session = session_of()
        assert _lower_reputation(session, LEAD) == [
            ReputationChangedEvent(character_id=LEAD, reputation=-1, previous_reputation=0)
        ]
        assert _lower_reputation(session, LEAD) == [
            ReputationChangedEvent(character_id=LEAD, reputation=-2, previous_reputation=-1)
        ]
        assert _lower_reputation(session, LEAD) == []
        assert session.hiring.reputation == {LEAD: -2}
        assert session.hiring.reputation_of(THIEF) == 0
        assert HIRING_STREAM not in stream_states(session)

    def test_a_member_who_leaves_takes_their_reputation_and_their_refusals_with_them(self):
        session = session_of()
        session.execute(SetReputation(character_id=MAGE, reputation=-1))
        stand(session, refused=(MAGE, LEAD))
        assert session.execute(RemoveMember(character_id=MAGE)).accepted
        assert session.hiring.reputation == {}
        assert session.hiring.applicants[0].refused == (LEAD,)

    def test_the_state_refuses_a_reputation_out_of_range(self):
        for reputation in (-3, 0, 1):
            with pytest.raises(ValueError):
                HiringState(reputation={LEAD: reputation})


# ---------------------------------------------------------------------- the views


class TestTheViews:
    def test_the_player_view_lists_each_applicant_s_name_class_level_and_terms(self):
        session = session_of(town_with(applicants_dice="1d4-4", candidates=(BRENNA,)))
        assert build_player_view(session).town_applicants == ()
        seek(session)
        assert build_player_view(session).town_applicants == (
            ApplicantView(
                id="applicant-0001",
                name="Brenna",
                class_id="thief",
                class_name="Thief",
                level=1,
                wage_cp_per_day=300,
                treasure_share_pct=25,
            ),
        )

    def test_the_player_view_has_nothing_else_of_an_applicant(self):
        assert set(ApplicantView.model_fields) == {
            "id",
            "name",
            "class_id",
            "class_name",
            "level",
            "wage_cp_per_day",
            "treasure_share_pct",
        }
        session = session_of(town_with(applicants_dice="1d4-4", candidates=(BRENNA,)))
        seek(session)
        session.hiring.applicants[0].character.inventory.purse.gp = 4321
        blob = build_player_view(session).model_dump_json()
        assert "marsh-guide" not in blob, "the authored id stays with the referee"
        assert "4321" not in blob, "an applicant's purse is not the players' to read"

    def test_the_offer_rejections_cover_every_member_and_applicant_in_town(self):
        session = session_of(party=party_with(retainers=[retainer(MAGE, LEAD)]))
        die(session, CLERIC)
        low, high = stand(session), stand(session, "Edda", level=2)
        refused = stand(session, "Tobin", refused=(THIEF,))
        rejections = build_player_view(session).town_offer_rejections
        assert list(rejections) == [LEAD, THIEF, CLERIC, MAGE]
        assert all(list(by_applicant) == [low.id, high.id, refused.id] for by_applicant in rejections.values())
        codes = {
            member: [[refusal.code for refusal in by_applicant[applicant]] for applicant in by_applicant]
            for member, by_applicant in rejections.items()
        }
        assert codes == {
            LEAD: [[], ["town.hiring.applicant_level_too_high"], []],
            THIEF: [[], ["town.hiring.applicant_level_too_high"], ["town.hiring.offer_already_refused"]],
            CLERIC: [["session.command.member_incapacitated"]] * 3,
            MAGE: [["town.hiring.employer_not_player_character"]] * 3,
        }

    def test_the_view_of_a_full_town_states_each_pair_s_refusal_from_the_command_s_check(self):
        # A hundred named candidates, the most a town has, and 19 or 20 rolled applicants, the most dice can roll.
        crowd = tuple(
            RetainerCandidate(id=f"hand-{number}", name=f"Hand {number}", class_id="fighter", level=1 + number % 3)
            for number in range(100)
        )
        party = party_with(retainers=[retainer(MAGE, LEAD)])
        session = session_of(town_with(applicants_dice="1d2+18", candidates=crowd), party=party)
        die(session, CLERIC)
        seek(session)
        pool_ids = [applicant.id for applicant in session.hiring.applicants]
        assert len(pool_ids) in (119, 120)
        town_state(session).applicants = [
            applicant.model_copy(update={"refused": (THIEF,)}) if place % 7 == 0 else applicant
            for place, applicant in enumerate(session.hiring.applicants)
        ]
        rejections = build_player_view(session).town_offer_rejections
        assert list(rejections) == [LEAD, THIEF, CLERIC, MAGE]
        for member, by_applicant in rejections.items():
            assert list(by_applicant) == pool_ids
            for applicant_id, refusal in by_applicant.items():
                assert refusal == tuple(_hiring._offer_check(session, member, applicant_id)[2])
        codes = {
            refusal[0].code for by_applicant in rejections.values() for refusal in by_applicant.values() if refusal
        }
        assert codes == {
            "session.command.member_incapacitated",
            "town.hiring.employer_not_player_character",
            "town.hiring.offer_already_refused",
            "town.hiring.applicant_level_too_high",
        }

    def test_the_view_and_the_command_never_disagree(self):
        session = session_of(party=party_with(retainers=[retainer(MAGE, LEAD)]))
        die(session, CLERIC)
        stand(session)
        stand(session, "Edda", level=2)
        stand(session, "Tobin", refused=(THIEF,))
        document = save_game(session)
        for member, by_applicant in build_player_view(session).town_offer_rejections.items():
            for applicant, rejections in by_applicant.items():
                fresh = load_game(document)
                command = OfferRetainer(
                    character_id=member, applicant_id=applicant, wage_cp_per_day=100, treasure_share_pct=50
                )
                result = fresh.execute(command)
                assert tuple(result.rejections) == rejections
                assert result.accepted == (rejections == ())

    @pytest.mark.parametrize("mode", [mode for mode in ALL_MODES if mode != "town"])
    def test_outside_town_the_maps_are_empty_and_the_applicants_still_listed(self, mode):
        session = session_in(mode)
        stand(session)
        view = build_player_view(session)
        assert view.town_offer_rejections == {} and view.town_seek_retainers_rejections == ()
        assert [applicant.id for applicant in view.town_applicants] == ["applicant-0001"]

    @pytest.mark.parametrize(
        "charisma, limit",
        # srd/Ability_Scores.md, Charisma Modifiers, Retainers "Max #".
        [(3, 1), (4, 2), (5, 2), (6, 3), (8, 3), (9, 4), (12, 4), (13, 5), (15, 5), (16, 6), (17, 6), (18, 7)],
    )
    def test_a_member_s_sheet_states_the_limit_their_charisma_sets(self, charisma, limit):
        session = session_of(party=led_by(veteran(level=1, charisma=charisma)))
        sheets = build_player_view(session).party
        assert sheets[0].retainer_limit == limit
        assert [member.retainer_limit for member in sheets[1:]] == [4, 4, 4]

    def test_an_older_view_validates_without_the_new_fields(self):
        from osrlib.crawl.views import MemberView, PlayerView

        dumped = build_player_view(session_of()).model_dump(mode="json")
        for key in (
            "town_applicants",
            "town_offer_rejections",
            "town_seek_retainers_rejections",
            "town_retainer_search_fee_gp",
            "town_hiring_ill_will",
        ):
            del dumped[key]
        for member in dumped["party"]:
            del member["retainer_limit"], member["reputation"]
        view = PlayerView.model_validate(dumped)
        assert view.town_applicants == () and view.town_offer_rejections == {} and not view.town_hiring_ill_will
        assert isinstance(view.party[0], MemberView)
        assert (view.party[0].retainer_limit, view.party[0].reputation) == (0, 0)

    def test_no_player_view_and_no_player_copy_has_a_hiring_roll_or_a_loyalty_score(self):
        session = session_of(town_with(candidates=(BRENNA,)), seed=3)
        shown: list = []
        seek(session)
        for number in range(12):
            applicant = stand(session, f"Hand {number}")
            result = session.execute(
                OfferRetainer(character_id=LEAD, applicant_id=applicant.id, wage_cp_per_day=100, treasure_share_pct=50)
            )
            shown.extend(copy for event in result.events if (copy := player_copy(event)) is not None)
            for event in result.events:
                if isinstance(event, HiringReactionRolledEvent | LoyaltyChangedEvent):
                    assert event.visibility is Visibility.REFEREE and player_copy(event) is None
        assert session.party.retainers_of(LEAD), "somebody was hired, so a loyalty score exists to hide"
        answers = {event.code for event in shown if isinstance(event, OfferAnsweredEvent)}
        assert "town.hiring.offer_accepted" in answers and len(answers) > 1
        feed = json.dumps([event.model_dump(mode="json") for event in shown])
        blob = session.view(Visibility.PLAYER).model_dump_json()
        for text in (feed, blob):
            assert not says_loyalty(text)
            assert "retainer.hiring.rolled" not in text and "hiring_reaction" not in text
            for field in HiringReactionRolledEvent.model_fields:
                if field not in ("event_type", "code", "visibility", "character_id", "applicant_id"):
                    assert f'"{field}"' not in text, field

    def test_the_referee_view_has_the_whole_state(self):
        session = session_of(town_with(applicants_dice="1d4-4", candidates=(BRENNA,)))
        assert "hiring" not in build_referee_view(session).model_dump(mode="json")
        seek(session)
        session.execute(SetReputation(character_id=LEAD, reputation=-1))
        view = build_referee_view(session)
        assert view.hiring == session.hiring and view.hiring is not session.hiring
        assert view.hiring.applicants[0].candidate_id == "marsh-guide"
        assert view.hiring.applicants[0].character.scores == session.hiring.applicants[0].character.scores
        dumped = view.model_dump(mode="json")
        assert dumped["hiring"] == session.hiring.model_dump(mode="json")
        # The view is a snapshot.
        session.execute(SetHiringIllWill(ill_will=True))
        assert not view.hiring.ill_will


# ---------------------------------------------------------------------- saves and replays


PELL = RetainerCandidate(id="pell", name="Pell", class_id="fighter", level=1)
"""A third named candidate, whom the stock party can hire."""

HIRING_TOWN = dict(applicants_dice="1d4", search_fee_gp=3, candidates=(BRENNA, OLD_TAM, PELL))


def play(session: GameSession) -> GameSession:
    """Search three times, with poor offers after the first search, rich ones after the second, and poor ones last."""
    session.execute(GrantCoins(character_id=LEAD, coins=Coins(gp=40)))
    session.execute(SetReputation(character_id=THIEF, reputation=-1))
    for wage, share in ((0, 0), (2_000, 100), (0, 0)):
        session.execute(SeekRetainers())
        for by in (THIEF, LEAD):
            for applicant in list(session.hiring.applicants):
                session.execute(
                    OfferRetainer(
                        character_id=by, applicant_id=applicant.id, wage_cp_per_day=wage, treasure_share_pct=share
                    )
                )
    return session


def fills_the_state(session: GameSession) -> bool:
    state = session.hiring
    return bool(
        state.applicants
        and state.reputation
        and state.ill_will
        and state.departed_candidates
        and any(applicant.refused for applicant in state.applicants)
        and session.party.retainers
    )


@cache
def played_seed() -> int:
    """The lowest seed whose game leaves something in every part of the hiring state, a hired retainer included."""
    adventure = town_with(**HIRING_TOWN)
    return next(seed for seed in range(500) if fills_the_state(play(session_of(adventure, seed=seed))))


def played() -> GameSession:
    """A session with something in every part of the hiring state, reached by commands alone."""
    return play(session_of(town_with(**HIRING_TOWN), seed=played_seed()))


class TestSavesAndReplays:
    def test_a_game_that_never_hires_has_an_empty_town_and_no_hiring_stream(self):
        session = session_of()
        session.execute(AdvanceTime(n=3, unit=TimeUnit.TURN))
        for refused in (
            OfferRetainer(character_id=LEAD, applicant_id="applicant-0001", wage_cp_per_day=100, treasure_share_pct=50),
            SetReputation(character_id=LEAD, reputation=0),
            SetHiringIllWill(ill_will=False),
        ):
            assert not session.execute(refused).accepted
        state = session_state(session)
        assert state["setting_state"]["towns"][session.adventure_state.key] == TownState().model_dump(mode="json")
        assert HIRING_STREAM not in state["run"]["rng_streams"]
        assert "applicant" not in state["party_state"]["allocator"]["counters"]
        assert "retainers" not in state["adventure"]["town"]
        assert load_game(save_game(session)).hiring == HiringState()

    def test_the_played_fixture_fills_every_part_of_the_state(self):
        session = played()
        assert fills_the_state(session)
        assert session.hiring.model_dump(mode="json").keys() == HiringState.model_fields.keys()

    def test_a_save_round_trips(self):
        session = played()
        document = json.loads(json.dumps(save_game(session)))
        assert document["payload"]["setting_state"] == session.setting_state.model_dump(mode="json")
        assert document["payload"]["party_state"]["reputation"] == session.hiring.reputation
        restored = load_game(document)
        assert restored.hiring == session.hiring
        assert save_game(restored) == document
        assert restored.view(Visibility.PLAYER) == session.view(Visibility.PLAYER)

    def test_play_goes_on_the_same_after_a_load(self):
        session = played()
        restored = load_game(save_game(session))
        for game in (session, restored):
            game.execute(SetHiringIllWill(ill_will=False))
        commands = [
            SeekRetainers(),
            *(
                OfferRetainer(character_id=by, applicant_id=applicant.id, wage_cp_per_day=400, treasure_share_pct=50)
                for by in (THIEF, CLERIC)
                for applicant in session.hiring.applicants
            ),
            SeekRetainers(),
        ]
        for command in commands:
            ours, theirs = session.execute(command), restored.execute(command)
            assert ours.model_dump(mode="json") == theirs.model_dump(mode="json")
        assert frozen_state(session) == frozen_state(restored)

    def test_a_replay_rebuilds_the_same_game(self):
        session = played()
        replayed = replay_game(
            played_seed(),
            party_to_document(build_party().members),
            session.adventure,
            session.ruleset,
            [command.model_dump(mode="json") for command in session.command_log],
        )
        assert frozen_state(replayed) == frozen_state(session)
        assert replayed.hiring == session.hiring

    def test_a_save_whose_applicant_could_not_join_the_party_is_refused(self):
        session = session_of()
        stand(session)
        for spoil in ("id", "condition", "magic"):
            document = json.loads(json.dumps(save_game(session)))
            character = saved_town(document["payload"])["applicants"][0]["character"]
            if spoil == "id":
                character["id"] = "character-0001"
            elif spoil == "condition":
                character["conditions"] = [{"condition": "asleep"}]
            else:
                magic = MagicItemInstance(instance_id="magic-item-0001", template_id="potion_of_healing")
                character["inventory"]["items"] = [magic.model_dump(mode="json")]
            with pytest.raises(ContentValidationError):
                load_game(document)

    @pytest.mark.parametrize(
        "spoil",
        [
            lambda payload: saved_town(payload)["applicants"].append(saved_town(payload)["applicants"][0]),
            lambda payload: payload["party_state"].update(reputation={LEAD: -3}),
            lambda payload: payload["party_state"].update(reputation={LEAD: 0}),
            lambda payload: saved_town(payload)["applicants"][0].update(treasure_share_pct=101),
            lambda payload: saved_town(payload).update(ill_will="perhaps"),
        ],
        ids=["two applicants with one id", "reputation below -2", "reputation of 0", "share over 100", "ill will"],
    )
    def test_a_save_whose_hiring_block_is_malformed_is_refused(self, spoil):
        session = session_of()
        stand(session)
        document = json.loads(json.dumps(save_game(session)))
        spoil(document["payload"])
        with pytest.raises(ContentValidationError):
            load_game(document)

    def test_a_save_whose_allocator_is_behind_its_applicants_still_searches(self):
        session = session_of(seed=seed_finding(3))
        seek(session)
        document = json.loads(json.dumps(save_game(session)))
        del document["payload"]["party_state"]["allocator"]["counters"]["applicant"]
        candidates = [dict(BRENNA.model_dump(mode="json"))]
        document["payload"]["adventure"]["town"]["retainers"] = {"candidates": candidates}
        saved_town(document["payload"])["applicants"][0]["candidate_id"] = "marsh-guide"
        restored = load_game(document)
        seek(restored)
        ids = [applicant.id for applicant in restored.hiring.applicants]
        assert len(set(ids)) == len(ids) and ids[0] == "applicant-0001"

    def test_a_preview_leaves_the_pool_as_it_was(self):
        session = session_of(seed=ROLLS_10)
        applicant = stand(session)
        before = frozen_state(session)
        command = OfferRetainer(
            character_id=LEAD, applicant_id=applicant.id, wage_cp_per_day=100, treasure_share_pct=50
        )
        assert session.preview(command) == ()
        assert frozen_state(session) == before and HIRING_STREAM not in stream_states(session)


# ---------------------------------------------------------------------- the fuzz


def hiring_commands():
    """Hiring commands that reach the applicants a few searches find, with terms from an insult to a fortune."""
    applicants = st.sampled_from([f"applicant-{number:04d}" for number in range(1, 13)] + ["applicant-0099"])
    members = st.sampled_from([LEAD, THIEF, CLERIC, MAGE, HIRED, "character-0006", STRANGER])
    return st.one_of(
        st.just(SeekRetainers()),
        st.just(SeekRetainers()),
        st.builds(
            OfferRetainer,
            character_id=members,
            applicant_id=applicants,
            wage_cp_per_day=st.sampled_from([0, 100, 300, 600]),
            treasure_share_pct=st.sampled_from([0, 25, 50, 100]),
        ),
        st.builds(
            OfferRetainer,
            character_id=members,
            applicant_id=applicants,
            wage_cp_per_day=st.just(600),
            treasure_share_pct=st.just(100),
        ),
        st.builds(SetReputation, character_id=members, reputation=st.sampled_from([-2, -1, 0])),
        st.builds(SetHiringIllWill, ill_will=st.booleans()),
        st.builds(RemoveMember, character_id=members),
        st.builds(MakePlayerCharacter, member_id=members),
        st.builds(GrantCoins, character_id=members, coins=st.builds(Coins, gp=st.integers(min_value=0, max_value=9))),
    )


@pytest.mark.slow
@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    seed=st.integers(min_value=0, max_value=2**32),
    commands=st.lists(st.one_of(hiring_commands(), hiring_commands(), command_strategy()), min_size=1, max_size=30),
)
def test_fuzzed_hiring_never_raises_keeps_its_invariants_and_round_trips(seed, commands):
    adventure = town_with(applicants_dice="1d4", search_fee_gp=2, candidates=(BRENNA, OLD_TAM))
    session = GameSession.new(build_party(), adventure, seed=seed)
    for command in commands:
        before = None if session.mode is SessionMode.TOWN else frozen_state(session)
        streams = stream_states(session)
        result = session.execute(command)
        if not result.accepted:
            assert stream_states(session) == streams, "a refusal draws nothing and makes no stream"
        if isinstance(command, SeekRetainers | OfferRetainer) and before is not None:
            assert not result.accepted and frozen_state(session) == before
        state = session.hiring
        ids = [applicant.id for applicant in state.applicants]
        assert len(set(ids)) == len(ids)
        named = [applicant.candidate_id for applicant in state.applicants if applicant.candidate_id is not None]
        assert len(set(named)) == len(named) and not set(named) & set(state.departed_candidates)
        members = {member.id for member in session.party.members}
        assert set(state.reputation) <= members
        assert all(set(applicant.refused) <= members for applicant in state.applicants)
        assert all(-2 <= value <= -1 for value in state.reputation.values())
        party = session.party
        for member in party.members:
            if party.kind_of(member.id) is MemberKind.RETAINER:
                assert party.retainer_record(member.id).employer_id in members
        view = session.view(Visibility.PLAYER)
        blob = view.model_dump_json()
        assert not says_loyalty(blob) and "marsh-guide" not in blob and "old-tam" not in blob
        assert [applicant.id for applicant in view.town_applicants] == ids
        if session.mode is SessionMode.TOWN:
            assert set(view.town_offer_rejections) == members
        session.view(Visibility.REFEREE)
    document = json.loads(json.dumps(save_game(session)))
    restored = load_game(document)
    assert save_game(restored) == document
    assert restored.hiring == session.hiring

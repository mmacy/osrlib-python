"""The retainer kernel: the compiled hiring table, the hiring roll, loyalty, and the two streams.

The expected table values below are the SRD's Retainers page and the CHA table of its Ability Scores
page, quoted, and each fidelity test also checks that the quoted line is still on the page, so the
frozen copy and these expectations can't drift apart.

The contract these tests lock:

- The Retainer Hiring Reactions table compiles to five contiguous bands with open ends, and the
  "12 or more" band's "+1 loyalty" compiles to a `loyalty_modifier` on an accepted answer.
- `roll_hiring_reaction` rolls 2d6 on the stream it's given, adds the four modifiers, and rolls
  again at once on "Roll again" with the same modifiers. It never returns `roll_again`.
- `check_loyalty` always rolls 2d6 and passes at the loyalty score, plus the modifier, or under.
- A loyalty score stays from 2 to 12.
- A call with a bad argument raises `ValueError` and takes no draw.
- Both events are for the referee only, and neither has a players' copy.
- The `hiring` and `loyalty` streams are new and lazy: a game that never draws from them has no
  entry for them in its saved stream states.
"""

import sys
from collections import Counter
from pathlib import Path

import pytest
from pydantic import ValidationError

from osrlib.core.events import HiringReactionRolledEvent, LoyaltyCheckedEvent, Visibility
from osrlib.core.retainers import (
    HIRING_STREAM,
    LOYALTY_STREAM,
    MAX_LOYALTY,
    MIN_LOYALTY,
    HiringReaction,
    HiringReactionBand,
    HiringReactionTable,
    RetainerTables,
    adjust_loyalty,
    check_loyalty,
    roll_hiring_reaction,
    starting_loyalty,
)
from osrlib.core.rng import RngStream, RngStreams, StreamName
from osrlib.crawl.events import parse_any_event, player_copy
from osrlib.data import load_ability_tables, load_retainer_tables
from osrlib.messages import format_message

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from tools.srd_compile.retainers import compile_retainers  # noqa: E402

RETAINERS_PAGE = REPO_ROOT / "srd" / "Retainers.md"
ABILITY_SCORES_PAGE = REPO_ROOT / "srd" / "Ability_Scores.md"

# Each band's printed line, as the SRD's markdown has it, and its compiled values:
# (line, label, text, min_total, max_total, result, loyalty_modifier).
HIRING_REACTIONS = (
    ("| 2 or less | Ill will |", "2 or less", "Ill will", None, 2, HiringReaction.ILL_WILL, 0),
    ("| 3–5 | Offer refused |", "3–5", "Offer refused", 3, 5, HiringReaction.REFUSED, 0),
    ("| 6–8 | Roll again |", "6–8", "Roll again", 6, 8, HiringReaction.ROLL_AGAIN, 0),
    ("| 9–11 | Offer accepted |", "9–11", "Offer accepted", 9, 11, HiringReaction.ACCEPTED, 0),
    (
        "| 12 or more | Offer accepted, +1 loyalty |",
        "12 or more",
        "Offer accepted, +1 loyalty",
        12,
        None,
        HiringReaction.ACCEPTED,
        1,
    ),
)

# The CHA table's printed lines, and the two retainer columns of each: (line, low, high, max retainers, loyalty).
CHARISMA_RETAINERS = (
    ("| 3 | -2 | 1 | 4 |", 3, 3, 1, 4),
    ("| 4–5 | -1 | 2 | 5 |", 4, 5, 2, 5),
    ("| 6–8 | -1 | 3 | 6 |", 6, 8, 3, 6),
    ("| 9–12 | None | 4 | 7 |", 9, 12, 4, 7),
    ("| 13–15 | +1 | 5 | 8 |", 13, 15, 5, 8),
    ("| 16–17 | +1 | 6 | 9 |", 16, 17, 6, 9),
    ("| 18 | +2 | 7 | 10 |", 18, 18, 7, 10),
)


class FixedStream:
    """A stream stub that yields scripted `randbelow` results (values, not raw draws) and counts the draws."""

    def __init__(self, values):
        self.values = list(values)
        self.draws = 0

    def randbelow(self, n):
        self.draws += 1
        return self.values.pop(0) % n


def dice(*totals: int) -> list[int]:
    """Scripted `randbelow(6)` values for 2d6 rolls with these totals, each as its lowest first die and the rest."""
    values: list[int] = []
    for total in totals:
        first = max(1, total - 6)
        values.extend((first - 1, total - first - 1))
    return values


def hiring_stream(seed: int = 0) -> RngStream:
    return RngStream.from_seed_material(seed, HIRING_STREAM)


def loyalty_stream(seed: int = 0) -> RngStream:
    return RngStream.from_seed_material(seed, LOYALTY_STREAM)


def band_document(**changes) -> dict:
    """The compiled table as a document, with `changes` applied to the roll-again band."""
    document = load_retainer_tables().hiring_reactions.model_dump()
    document["bands"][2].update(changes)
    return document


class TestHiringReactionTableFidelity:
    def test_the_bands_match_the_srd(self):
        page = RETAINERS_PAGE.read_text(encoding="utf-8")
        bands = load_retainer_tables().hiring_reactions.bands
        assert len(bands) == len(HIRING_REACTIONS)
        for band, (line, label, text, low, high, result, loyalty_modifier) in zip(bands, HIRING_REACTIONS, strict=True):
            assert line in page
            assert (band.label, band.text) == (label, text)
            assert (band.min_total, band.max_total) == (low, high)
            assert band.result is result
            assert band.loyalty_modifier == loyalty_modifier

    def test_the_table_is_the_one_under_applicant_reactions(self):
        page = RETAINERS_PAGE.read_text(encoding="utf-8")
        section = page.split("## Applicant Reactions", 1)[1].split("## Experience", 1)[0]
        assert "*Retainer Hiring Reactions*" in section
        assert all(line in section for line, *_ in HIRING_REACTIONS)

    @pytest.mark.parametrize(
        ("total", "result", "loyalty_modifier"),
        [
            (-5, HiringReaction.ILL_WILL, 0),
            (2, HiringReaction.ILL_WILL, 0),
            (3, HiringReaction.REFUSED, 0),
            (5, HiringReaction.REFUSED, 0),
            (6, HiringReaction.ROLL_AGAIN, 0),
            (7, HiringReaction.ROLL_AGAIN, 0),
            (8, HiringReaction.ROLL_AGAIN, 0),
            (9, HiringReaction.ACCEPTED, 0),
            (11, HiringReaction.ACCEPTED, 0),
            (12, HiringReaction.ACCEPTED, 1),
            (16, HiringReaction.ACCEPTED, 1),
        ],
    )
    def test_a_total_reads_its_band(self, total, result, loyalty_modifier):
        band = load_retainer_tables().hiring_reactions.band(total)
        assert band.result is result
        assert band.loyalty_modifier == loyalty_modifier

    def test_the_compiled_file_is_what_the_compiler_makes_from_the_srd(self):
        compiled = compile_retainers(REPO_ROOT / "srd")
        assert RetainerTables.model_validate(compiled) == load_retainer_tables()

    def test_the_tables_are_frozen(self):
        tables = load_retainer_tables()
        with pytest.raises(ValidationError):
            tables.hiring_reactions.bands[0].max_total = 3
        assert load_retainer_tables() is tables


class TestTheCompilerRefusesAPageItCannotRead:
    def _srd_with(self, tmp_path: Path, old: str, new: str) -> Path:
        srd = tmp_path / "srd"
        srd.mkdir()
        page = RETAINERS_PAGE.read_text(encoding="utf-8")
        assert old in page
        (srd / "Retainers.md").write_text(page.replace(old, new), encoding="utf-8")
        return srd

    def test_an_unknown_result(self, tmp_path: Path):
        srd = self._srd_with(tmp_path, "| 3–5 | Offer refused |", "| 3–5 | Offer laughed at |")
        with pytest.raises(ValueError, match="unknown hiring reaction result"):
            compile_retainers(srd)

    def test_a_clause_that_is_not_a_loyalty_modifier(self, tmp_path: Path):
        srd = self._srd_with(tmp_path, "Offer accepted, +1 loyalty", "Offer accepted, with a grin")
        with pytest.raises(ValueError, match="unparseable hiring reaction clause"):
            compile_retainers(srd)

    def test_a_different_header(self, tmp_path: Path):
        srd = self._srd_with(tmp_path, "| 2d6 | Result |", "| d20 | Result |")
        with pytest.raises(ValueError, match="unexpected hiring reaction table header"):
            compile_retainers(srd)

    def test_a_missing_band(self, tmp_path: Path):
        srd = self._srd_with(tmp_path, "| 6–8 | Roll again |\n", "")
        with pytest.raises(ValueError, match="expected 5 hiring reaction bands"):
            compile_retainers(srd)

    def test_a_loyalty_modifier_on_a_refusal_fails_the_model(self, tmp_path: Path):
        srd = self._srd_with(tmp_path, "| 3–5 | Offer refused |", "| 3–5 | Offer refused, +1 loyalty |")
        with pytest.raises(ValidationError, match="only an accepted offer"):
            RetainerTables.model_validate(compile_retainers(srd))


class TestHiringReactionTableModel:
    def test_the_bands_must_be_contiguous(self):
        with pytest.raises(ValidationError, match="contiguous"):
            HiringReactionTable.model_validate(band_document(min_total=7))

    def test_the_outer_bands_must_be_open(self):
        document = load_retainer_tables().hiring_reactions.model_dump()
        document["bands"][0]["min_total"] = 2
        with pytest.raises(ValidationError, match="must be open"):
            HiringReactionTable.model_validate(document)

    def test_an_open_roll_again_band_is_refused_so_rolling_again_always_ends(self):
        document = load_retainer_tables().hiring_reactions.model_dump()
        document["bands"][4]["result"] = "roll_again"
        document["bands"][4]["loyalty_modifier"] = 0
        with pytest.raises(ValidationError, match="roll-again band must have both bounds"):
            HiringReactionTable.model_validate(document)

    def test_roll_again_bands_as_wide_as_the_dice_are_refused(self):
        document = load_retainer_tables().hiring_reactions.model_dump()
        # 3-5, 6-8, and 9-11 rolling again, widened to 2-12, would leave some modifier with no way out.
        document["bands"][0]["max_total"] = 1
        document["bands"][1].update(min_total=2, result="roll_again")
        document["bands"][3].update(max_total=12, result="roll_again")
        document["bands"][4]["min_total"] = 13
        with pytest.raises(ValidationError, match="fewer totals than 2d6 can make"):
            HiringReactionTable.model_validate(document)

    def test_a_band_needs_a_bound_and_an_ordered_range(self):
        with pytest.raises(ValidationError, match="at least one bound"):
            HiringReactionBand(label="any", text="Ill will", result=HiringReaction.ILL_WILL)
        with pytest.raises(ValidationError, match="exceeds maximum"):
            HiringReactionBand(label="5–3", text="Offer refused", min_total=5, max_total=3, result="refused")


class TestCharismaRetainerColumns:
    def test_the_two_columns_match_the_srd(self):
        page = ABILITY_SCORES_PAGE.read_text(encoding="utf-8")
        section = page.split("*Charisma Modifiers*", 1)[1].split("## Prime Requisite", 1)[0]
        assert "| CHA | NPC Reactions | Max # | Loyalty |" in section
        tables = load_ability_tables()
        covered = []
        for line, low, high, max_retainers, loyalty in CHARISMA_RETAINERS:
            assert line in section
            for score in range(low, high + 1):
                covered.append(score)
                assert tables.max_retainers(score) == max_retainers
                assert tables.retainer_loyalty(score) == loyalty
        assert covered == list(range(3, 19))

    def test_the_section_has_no_row_these_tests_leave_out(self):
        page = ABILITY_SCORES_PAGE.read_text(encoding="utf-8")
        section = page.split("*Charisma Modifiers*", 1)[1].split("## Prime Requisite", 1)[0]
        rows = [line for line in section.splitlines() if line.startswith("| ") and line[2].isdigit()]
        assert rows == [line for line, *_ in CHARISMA_RETAINERS]


class TestRollHiringReaction:
    def test_it_rolls_2d6_on_the_stream_and_adds_the_modifiers(self):
        for seed in range(50):
            probe = hiring_stream(seed)
            expected = []
            while True:
                expected.append(probe.randbelow(6) + 1 + probe.randbelow(6) + 1)
                if not 6 <= expected[-1] + 1 <= 8:
                    break
            stream = hiring_stream(seed)
            result = roll_hiring_reaction("pc-1", "applicant-1", charisma_modifier=1, stream=stream)
            assert result.rolls == tuple(expected)
            assert result.modifier == 1
            assert result.total == expected[-1] + 1
            # The stream stands where the probe does: two draws for each roll, and no others.
            assert stream.export_state() == probe.export_state()

    def test_the_modifier_is_the_sum_of_the_four(self):
        result = roll_hiring_reaction(
            "pc-1",
            "applicant-1",
            charisma_modifier=2,
            offer_modifier=-1,
            reputation_modifier=-2,
            ill_will_modifier=-1,
            stream=FixedStream(dice(11)),
        )
        assert result.modifier == -2
        assert (result.rolls, result.total) == ((11,), 9)
        assert result.result is HiringReaction.ACCEPTED

    @pytest.mark.parametrize(
        ("total", "result", "loyalty_modifier"),
        [
            (2, HiringReaction.ILL_WILL, 0),
            (3, HiringReaction.REFUSED, 0),
            (5, HiringReaction.REFUSED, 0),
            (9, HiringReaction.ACCEPTED, 0),
            (11, HiringReaction.ACCEPTED, 0),
            (12, HiringReaction.ACCEPTED, 1),
        ],
    )
    def test_each_unmodified_roll_gives_the_srd_result(self, total, result, loyalty_modifier):
        stream = FixedStream(dice(total))
        rolled = roll_hiring_reaction("pc-1", "applicant-1", stream=stream)
        assert rolled.result is result
        assert rolled.loyalty_modifier == loyalty_modifier
        assert stream.draws == 2

    @pytest.mark.parametrize("again", [6, 7, 8])
    def test_roll_again_rolls_again_at_once(self, again):
        stream = FixedStream(dice(again, 7, 10))
        rolled = roll_hiring_reaction("pc-1", "applicant-1", stream=stream)
        assert rolled.rolls == (again, 7, 10)
        assert rolled.result is HiringReaction.ACCEPTED
        assert stream.draws == 6
        assert stream.values == []

    def test_a_roll_again_keeps_the_same_modifiers(self):
        # 9 - 2 = 7 rolls again, and the next 9 would be an acceptance without the same -2.
        stream = FixedStream(dice(9, 9, 6))
        rolled = roll_hiring_reaction("pc-1", "applicant-1", offer_modifier=-2, stream=stream)
        assert rolled.rolls == (9, 9, 6)
        assert rolled.total == 4
        assert rolled.result is HiringReaction.REFUSED

    def test_a_modifier_can_reach_twelve_or_more_and_two_or_less(self):
        best = roll_hiring_reaction(
            "pc-1", "applicant-1", charisma_modifier=2, offer_modifier=2, stream=FixedStream(dice(8))
        )
        assert (best.total, best.result, best.loyalty_modifier) == (12, HiringReaction.ACCEPTED, 1)
        worst = roll_hiring_reaction(
            "pc-1",
            "applicant-1",
            charisma_modifier=-2,
            offer_modifier=-2,
            reputation_modifier=-2,
            ill_will_modifier=-1,
            stream=FixedStream(dice(7)),
        )
        assert (worst.total, worst.result) == (0, HiringReaction.ILL_WILL)

    def test_it_never_returns_roll_again_and_the_event_agrees_with_the_result(self):
        modifiers = [(-2, -2, -2, -1), (-1, 0, -1, 0), (0, 0, 0, 0), (1, 1, 0, 0), (2, 2, 0, 0), (0, -2, 0, -1)]
        for seed in range(300):
            charisma, offer, reputation, ill_will = modifiers[seed % len(modifiers)]
            rolled = roll_hiring_reaction(
                "pc-1",
                "applicant-1",
                charisma_modifier=charisma,
                offer_modifier=offer,
                reputation_modifier=reputation,
                ill_will_modifier=ill_will,
                stream=hiring_stream(seed),
            )
            assert rolled.result is not HiringReaction.ROLL_AGAIN
            assert all(6 <= roll + rolled.modifier <= 8 for roll in rolled.rolls[:-1])
            assert not 6 <= rolled.total <= 8
            assert all(2 <= roll <= 12 for roll in rolled.rolls)
            assert rolled.loyalty_modifier == (1 if rolled.total >= 12 else 0)
            (event,) = rolled.events
            assert isinstance(event, HiringReactionRolledEvent)
            assert event.rolls == rolled.rolls
            assert (event.modifier, event.total) == (rolled.modifier, rolled.total)
            assert event.result == rolled.result.value
            assert event.loyalty_modifier == rolled.loyalty_modifier
            assert (
                event.charisma_modifier,
                event.offer_modifier,
                event.reputation_modifier,
                event.ill_will_modifier,
            ) == (charisma, offer, reputation, ill_will)

    def test_the_answers_come_in_the_tables_proportions(self):
        # With no modifier a roll that ends is 2 (1 way), 3-5 (9), 9-11 (9), or 12 (1), of 20 ways.
        trials = 4000
        counts = Counter()
        for seed in range(trials):
            rolled = roll_hiring_reaction("pc-1", "applicant-1", stream=hiring_stream(seed))
            counts[(rolled.result, rolled.loyalty_modifier)] += 1
        expected = {
            (HiringReaction.ILL_WILL, 0): trials / 20,
            (HiringReaction.REFUSED, 0): trials * 9 / 20,
            (HiringReaction.ACCEPTED, 0): trials * 9 / 20,
            (HiringReaction.ACCEPTED, 1): trials / 20,
        }
        assert set(counts) == set(expected)
        chi_square = sum((counts[key] - expected[key]) ** 2 / expected[key] for key in expected)
        assert chi_square < 16.27  # 3 degrees of freedom, p = 0.001

    def test_the_first_rolls_of_the_hiring_stream_are_locked(self):
        stream = RngStreams(master_seed=20).get(HIRING_STREAM)
        first = roll_hiring_reaction("pc-1", "applicant-1", charisma_modifier=1, stream=stream)
        second = roll_hiring_reaction("pc-1", "applicant-2", stream=stream)
        assert (first.rolls, first.result) == ((7, 6, 10), HiringReaction.ACCEPTED)
        assert (second.rolls, second.result) == ((8, 2), HiringReaction.ILL_WILL)

    @pytest.mark.parametrize(
        "arguments",
        [
            {"charisma_modifier": 3},
            {"charisma_modifier": -3},
            {"offer_modifier": 3},
            {"offer_modifier": -3},
            {"reputation_modifier": 1},
            {"reputation_modifier": -3},
            {"ill_will_modifier": 1},
            {"ill_will_modifier": -2},
            {"charisma_modifier": 1.0},
            {"offer_modifier": "1"},
            {"reputation_modifier": None},
            {"ill_will_modifier": True},
            {"character_id": None},
            {"character_id": 7},
            {"character_id": ""},
            {"character_id": ["pc-1"]},
            {"applicant_id": None},
            {"applicant_id": 7},
            {"applicant_id": ""},
            {"applicant_id": {"id": "applicant-1"}},
        ],
    )
    def test_a_bad_argument_raises_and_takes_no_draw(self, arguments):
        stream = hiring_stream(4)
        before = stream.export_state()
        ids = {"character_id": "pc-1", "applicant_id": "applicant-1"}
        with pytest.raises(ValueError, match=next(iter(arguments))):
            roll_hiring_reaction(stream=stream, **{**ids, **arguments})
        assert stream.export_state() == before

    def test_the_event_is_for_the_referee_and_has_no_players_copy(self):
        rolled = roll_hiring_reaction("pc-1", "applicant-1", stream=hiring_stream(2))
        (event,) = rolled.events
        assert event.code == "retainer.hiring.rolled"
        assert event.visibility is Visibility.REFEREE
        assert (event.character_id, event.applicant_id) == ("pc-1", "applicant-1")
        assert player_copy(event) is None
        assert player_copy(event.model_dump(mode="json")) is None
        assert HiringReactionRolledEvent.model_fields["visibility"].default is Visibility.REFEREE

    def test_the_event_survives_a_round_trip(self):
        rolled = roll_hiring_reaction("pc-1", "applicant-1", offer_modifier=1, stream=hiring_stream(20))
        (event,) = rolled.events
        assert parse_any_event(event.model_dump(mode="json")) == event


class TestStartingLoyalty:
    def test_it_is_the_cha_column(self):
        for _, low, high, _, loyalty in CHARISMA_RETAINERS:
            for score in range(low, high + 1):
                assert starting_loyalty(score) == loyalty

    def test_a_hiring_roll_of_twelve_or_more_adds_one(self):
        for _, low, high, _, loyalty in CHARISMA_RETAINERS:
            for score in range(low, high + 1):
                assert starting_loyalty(score, 1) == loyalty + 1
        accepted = roll_hiring_reaction("pc-1", "applicant-1", stream=FixedStream(dice(12)))
        assert starting_loyalty(18, accepted.loyalty_modifier) == 11

    def test_it_stays_from_two_to_twelve(self):
        assert starting_loyalty(3, -5) == MIN_LOYALTY == 2
        assert starting_loyalty(18, 5) == MAX_LOYALTY == 12

    @pytest.mark.parametrize("charisma", [2, 19, 0, -1, 10.5, 10.0, "10", None, True, [10]])
    def test_a_charisma_that_is_not_a_score_raises(self, charisma):
        with pytest.raises(ValueError, match="charisma"):
            starting_loyalty(charisma)
        with pytest.raises(ValueError, match="charisma"):
            starting_loyalty(charisma, 1)

    @pytest.mark.parametrize("modifier", [0.5, "1", None, True])
    def test_a_modifier_that_is_not_an_integer_raises(self, modifier):
        with pytest.raises(ValueError, match="loyalty_modifier"):
            starting_loyalty(10, modifier)


class TestAdjustLoyalty:
    def test_it_adds_the_change(self):
        assert adjust_loyalty(7, 1) == 8
        assert adjust_loyalty(7, -1) == 6
        assert adjust_loyalty(7, 0) == 7

    def test_it_stays_from_two_to_twelve(self):
        for loyalty in range(MIN_LOYALTY, MAX_LOYALTY + 1):
            for change in range(-12, 13):
                assert adjust_loyalty(loyalty, change) == max(2, min(12, loyalty + change))

    @pytest.mark.parametrize(("loyalty", "change"), [(1, 0), (13, 0), (7.0, 1), (True, 1), (7, 0.5), (7, None)])
    def test_bad_arguments_raise(self, loyalty, change):
        with pytest.raises(ValueError):
            adjust_loyalty(loyalty, change)


class TestCheckLoyalty:
    def test_a_roll_at_the_score_or_under_passes(self):
        for loyalty in range(MIN_LOYALTY, MAX_LOYALTY + 1):
            for total in range(2, 13):
                stream = FixedStream(dice(total))
                checked = check_loyalty("retainer-1", loyalty, stream=stream)
                assert checked.roll == total
                assert checked.passed is (total <= loyalty)
                assert stream.draws == 2

    def test_it_rolls_2d6_on_the_stream(self):
        for seed in range(50):
            probe = loyalty_stream(seed)
            expected = probe.randbelow(6) + 1 + probe.randbelow(6) + 1
            stream = loyalty_stream(seed)
            checked = check_loyalty("retainer-1", 7, stream=stream)
            assert checked.roll == expected
            assert stream.export_state() == probe.export_state()

    def test_the_check_always_rolls_whatever_the_score(self):
        # Morale 2 and 12 never check, but that is a rule for monsters: a retainer always rolls.
        lowest = FixedStream(dice(2, 3))
        assert check_loyalty("retainer-1", MIN_LOYALTY, stream=lowest).passed
        assert not check_loyalty("retainer-1", MIN_LOYALTY, stream=lowest).passed
        assert lowest.draws == 4
        highest = FixedStream(dice(12, 12))
        assert check_loyalty("retainer-1", MAX_LOYALTY, stream=highest).passed
        assert not check_loyalty("retainer-1", MAX_LOYALTY, modifier=-1, stream=highest).passed
        assert highest.draws == 4

    def test_a_modifier_changes_the_score_the_roll_is_compared_with(self):
        assert check_loyalty("retainer-1", 7, modifier=2, stream=FixedStream(dice(9))).passed
        assert not check_loyalty("retainer-1", 7, modifier=2, stream=FixedStream(dice(10))).passed
        assert check_loyalty("retainer-1", 7, modifier=-2, stream=FixedStream(dice(5))).passed
        assert not check_loyalty("retainer-1", 7, modifier=-2, stream=FixedStream(dice(6))).passed
        # A modifier of any size is taken as it is.
        assert not check_loyalty("retainer-1", 12, modifier=-11, stream=FixedStream(dice(2))).passed
        assert check_loyalty("retainer-1", 2, modifier=10, stream=FixedStream(dice(12))).passed

    def test_the_event_has_the_check_and_agrees_with_the_result(self):
        for seed in range(100):
            modifier = seed % 5 - 2
            loyalty = MIN_LOYALTY + seed % 11
            checked = check_loyalty("retainer-9", loyalty, modifier=modifier, stream=loyalty_stream(seed))
            (event,) = checked.events
            assert isinstance(event, LoyaltyCheckedEvent)
            assert event.retainer_id == "retainer-9"
            assert (event.loyalty, event.roll, event.modifier) == (loyalty, checked.roll, modifier)
            assert event.passed is checked.passed is (checked.roll <= loyalty + modifier)
            assert event.code == ("retainer.loyalty.passed" if checked.passed else "retainer.loyalty.failed")
            assert checked.modifier == modifier

    def test_the_first_rolls_of_the_loyalty_stream_are_locked(self):
        stream = RngStreams(master_seed=16).get(LOYALTY_STREAM)
        rolls = [check_loyalty("retainer-1", 7, stream=stream).roll for _ in range(4)]
        assert rolls == [7, 7, 12, 10]

    @pytest.mark.parametrize(
        "arguments",
        [
            {"loyalty": 1},
            {"loyalty": 13},
            {"loyalty": 0},
            {"loyalty": 7.0},
            {"loyalty": "7"},
            {"loyalty": None},
            {"loyalty": True},
            {"loyalty": 7, "modifier": 0.5},
            {"loyalty": 7, "modifier": "1"},
            {"loyalty": 7, "modifier": None},
            {"loyalty": 7, "modifier": False},
            {"loyalty": 7, "retainer_id": None},
            {"loyalty": 7, "retainer_id": 7},
            {"loyalty": 7, "retainer_id": ""},
            {"loyalty": 7, "retainer_id": ["retainer-1"]},
        ],
    )
    def test_a_bad_argument_raises_and_takes_no_draw(self, arguments):
        stream = loyalty_stream(4)
        before = stream.export_state()
        with pytest.raises(ValueError, match=list(arguments)[-1]):
            check_loyalty(stream=stream, **{"retainer_id": "retainer-1", **arguments})
        assert stream.export_state() == before

    def test_the_event_is_for_the_referee_and_has_no_players_copy(self):
        for seed in range(20):
            (event,) = check_loyalty("retainer-1", 7, stream=loyalty_stream(seed)).events
            assert event.visibility is Visibility.REFEREE
            assert player_copy(event) is None
            assert player_copy(event.model_dump(mode="json")) is None
        assert LoyaltyCheckedEvent.model_fields["visibility"].default is Visibility.REFEREE

    def test_the_event_survives_a_round_trip(self):
        (event,) = check_loyalty("retainer-1", 9, modifier=-1, stream=loyalty_stream(3)).events
        assert parse_any_event(event.model_dump(mode="json")) == event


class TestStreams:
    def test_the_constants_are_the_enum_members(self):
        assert HIRING_STREAM is StreamName.HIRING
        assert LOYALTY_STREAM is StreamName.LOYALTY
        assert (HIRING_STREAM, LOYALTY_STREAM) == ("hiring", "loyalty")

    def test_each_roll_draws_only_from_the_stream_it_is_given(self):
        streams = RngStreams(master_seed=11)
        others = [name for name in StreamName if name not in (HIRING_STREAM, LOYALTY_STREAM)]
        before = {name: streams.get(name).export_state() for name in others}
        loyalty_before = streams.get(LOYALTY_STREAM).export_state()
        roll_hiring_reaction("pc-1", "applicant-1", stream=streams.get(HIRING_STREAM))
        assert streams.get(LOYALTY_STREAM).export_state() == loyalty_before
        hiring_after = streams.get(HIRING_STREAM).export_state()
        check_loyalty("retainer-1", 7, stream=streams.get(LOYALTY_STREAM))
        assert streams.get(HIRING_STREAM).export_state() == hiring_after
        assert {name: streams.get(name).export_state() for name in others} == before

    def test_a_game_that_never_hires_saves_no_state_for_either_stream(self):
        streams = RngStreams(master_seed=11)
        streams.get(StreamName.COMBAT).randbelow(20)
        streams.get(StreamName.ENCOUNTER).randbelow(6)
        assert sorted(streams.export_states()) == ["combat", "encounter"]
        roll_hiring_reaction("pc-1", "applicant-1", stream=streams.get(HIRING_STREAM))
        check_loyalty("retainer-1", 7, stream=streams.get(LOYALTY_STREAM))
        assert sorted(streams.export_states()) == ["combat", "encounter", "hiring", "loyalty"]

    def test_asking_for_a_stream_creates_it_even_when_the_call_is_refused(self):
        # A save lists every stream that exists, so a session asks for these two only when it makes the roll.
        streams = RngStreams(master_seed=11)
        assert sorted(streams.export_states()) == []
        with pytest.raises(ValueError):
            roll_hiring_reaction("pc-1", "applicant-1", offer_modifier=5, stream=streams.get(HIRING_STREAM))
        assert sorted(streams.export_states()) == ["hiring"]
        with pytest.raises(ValueError):
            check_loyalty("retainer-1", 13, stream=streams.get(LOYALTY_STREAM))
        assert sorted(streams.export_states()) == ["hiring", "loyalty"]
        untouched = RngStreams(master_seed=11)
        assert streams.export_states()[HIRING_STREAM] == untouched.get(HIRING_STREAM).export_state()
        assert streams.export_states()[LOYALTY_STREAM] == untouched.get(LOYALTY_STREAM).export_state()

    def test_the_two_streams_differ_from_each_other_and_from_combat(self):
        firsts = {
            name: RngStream.from_seed_material(5, name).next_uint64()
            for name in (HIRING_STREAM, LOYALTY_STREAM, StreamName.COMBAT, StreamName.ENCOUNTER)
        }
        assert len(set(firsts.values())) == len(firsts)


class TestMessages:
    def test_the_hiring_line_shows_every_roll_and_the_answer(self):
        rolled = roll_hiring_reaction("hild", "applicant-1", charisma_modifier=1, stream=FixedStream(dice(6, 11)))
        assert format_message(rolled.events[0]) == (
            "Hiring roll for applicant-1, offered by hild: rolled 6, 11, +1 = 12 (offer accepted, +1 loyalty)."
        )
        refused = roll_hiring_reaction("hild", "applicant-2", offer_modifier=-1, stream=FixedStream(dice(5)))
        assert format_message(refused.events[0]) == (
            "Hiring roll for applicant-2, offered by hild: rolled 5, -1 = 4 (offer refused)."
        )
        ill_will = roll_hiring_reaction("hild", "applicant-3", stream=FixedStream(dice(2)))
        assert format_message(ill_will.events[0]).endswith("rolled 2, +0 = 2 (ill will).")

    def test_the_loyalty_lines(self):
        passed = check_loyalty("retainer-1", 7, stream=FixedStream(dice(7)))
        assert (
            format_message(passed.events[0])
            == "Loyalty check for retainer-1 (loyalty 7): rolled 7, so they stay loyal."
        )
        eased = check_loyalty("retainer-1", 7, modifier=1, stream=FixedStream(dice(8)))
        assert format_message(eased.events[0]) == (
            "Loyalty check for retainer-1 (loyalty 7+1): rolled 8, so they stay loyal."
        )
        failed = check_loyalty("retainer-1", 7, modifier=-2, stream=FixedStream(dice(6)))
        assert format_message(failed.events[0]) == (
            "Loyalty check for retainer-1 (loyalty 7-2): rolled 6, so their loyalty fails."
        )

"""Individual initiative settles a tie with a roll-off among the tied, so any number of participants can roll (#568)."""

from hypothesis import given, settings
from hypothesis import strategies as st

from crawl_fixtures import build_adventure, build_party
from osrlib.core.combat import COMBAT_STREAM, Participant, roll_initiative
from osrlib.core.rng import RngStream, RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.commands import (
    BattleDeclaration,
    EngageBattle,
    EnterDungeon,
    ResolveBattleRound,
    SessionMode,
    SpawnMonsters,
)
from osrlib.crawl.session import GameSession

INDIVIDUAL = Ruleset(individual_initiative=True)
DRAW_BUDGET = 10_000
"""More draws than any of these calls needs. A call that goes past it is a tie loop that doesn't end."""


class DrawBudgetExceeded(Exception):
    pass


class BudgetedStream:
    """A stream that draws from a real one and raises once it has drawn `DRAW_BUDGET` times."""

    def __init__(self, stream):
        self.stream = stream
        self.draws = 0

    def randbelow(self, n):
        self.draws += 1
        if self.draws > DRAW_BUDGET:
            raise DrawBudgetExceeded(f"more than {DRAW_BUDGET} draws")
        return self.stream.randbelow(n)


class FixedStream:
    """A stream stub that returns scripted `randbelow` results."""

    def __init__(self, values):
        self.values = list(values)
        self.draws = 0

    def randbelow(self, n):
        self.draws += 1
        return self.values.pop(0) % n


def _roll(participants, seed=1):
    stream = BudgetedStream(RngStreams(master_seed=seed).get(COMBAT_STREAM))
    return roll_initiative(participants, ruleset=INDIVIDUAL, stream=stream)


class TestManyParticipants:
    def test_seven_twelve_and_forty_participants_on_one_modifier_return(self):
        for count in (7, 12, 40):
            participants = [Participant(key=f"p{index}", side="party") for index in range(count)]

            result = _roll(participants)

            assert sorted(result.order) == sorted(participant.key for participant in participants)
            assert len(result.entries) == count

    def test_a_party_of_four_against_three_groups_resolves_a_round(self, monkeypatch):
        session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=1, ruleset=INDIVIDUAL)
        session.execute(EnterDungeon(dungeon_id="delve"))
        for template in ("goblin", "orc", "kobold"):
            session.execute(SpawnMonsters(template_id=template, count_fixed=1, distance_feet=60))
        if session.mode is SessionMode.ENCOUNTER:
            session.execute(EngageBattle())
        assert session.mode is SessionMode.BATTLE
        session.battle.monsters_hold_rounds = 0
        declarations = tuple(
            BattleDeclaration(character_id=member.id, action="hold") for member in session.party.living_members()
        )

        # Every stream of the session shares one draw budget for the round, so a tie loop fails at once.
        real_randbelow = RngStream.randbelow
        draws = {"count": 0}

        def budgeted(stream, n):
            draws["count"] += 1
            if draws["count"] > DRAW_BUDGET:
                raise DrawBudgetExceeded(f"more than {DRAW_BUDGET} draws")
            return real_randbelow(stream, n)

        monkeypatch.setattr(RngStream, "randbelow", budgeted)
        result = session.execute(ResolveBattleRound(declarations=declarations))

        assert result.accepted
        assert "combat.initiative.rolled" in [event.code for event in result.events]


class TestTheRollOff:
    def test_the_roll_off_orders_only_the_tied(self):
        participants = [
            Participant(key="a", side="party"),
            Participant(key="b", side="party"),
            Participant(key="c", side="monsters"),
            Participant(key="d", side="monsters"),
        ]
        # a 4, b 4, c 6, d 2. The roll-off: a 1, b 5. Neither can pass c or fall below d.
        stream = FixedStream([3, 3, 5, 1, 0, 4])

        result = roll_initiative(participants, ruleset=INDIVIDUAL, stream=stream)

        assert stream.draws == 6
        assert result.order == ("c", "b", "a", "d")
        by_key = {entry.key: entry for entry in result.entries}
        assert (by_key["a"].rolls, by_key["a"].total) == ((4, 1), 4)
        assert (by_key["b"].rolls, by_key["b"].total) == ((4, 5), 4)
        assert (by_key["c"].rolls, by_key["d"].rolls) == ((6,), (2,))

    def test_a_tie_in_the_roll_off_rolls_again_among_those_still_tied(self):
        participants = [Participant(key=key, side="party") for key in "abc"]
        # All three at 3. The roll-off: a 2, b 5, c 5. Then b and c again: b 1, c 6.
        stream = FixedStream([2, 2, 2, 1, 4, 4, 0, 5])

        result = roll_initiative(participants, ruleset=INDIVIDUAL, stream=stream)

        assert stream.draws == 8
        assert result.order == ("c", "b", "a")
        assert [entry.rolls for entry in result.entries] == [(3, 2), (3, 5, 1), (3, 5, 6)]
        assert {entry.total for entry in result.entries} == {3}

    def test_the_modifier_places_and_the_roll_off_does_not_add_it(self):
        participants = [Participant(key="h", side="party", modifier=1), Participant(key="g", side="monsters")]
        # h 3 + 1 = 4, g 4. The roll-off: h 2, g 3.
        stream = FixedStream([2, 3, 1, 2])

        result = roll_initiative(participants, ruleset=INDIVIDUAL, stream=stream)

        assert result.order == ("g", "h")
        assert [(entry.key, entry.total) for entry in result.entries] == [("h", 4), ("g", 4)]

    def test_a_slow_and_a_quick_participant_with_one_total_do_not_roll_off(self):
        participants = [Participant(key="slow", side="party", slow=True), Participant(key="quick", side="monsters")]
        stream = FixedStream([3, 3])  # both 4

        result = roll_initiative(participants, ruleset=INDIVIDUAL, stream=stream)

        assert stream.draws == 2
        assert result.order == ("quick", "slow")
        assert [entry.rolls for entry in result.entries] == [(4,), (4,)]

    def test_two_slow_participants_with_one_total_roll_off_among_themselves(self):
        participants = [
            Participant(key="quick", side="party"),
            Participant(key="axe", side="party", slow=True),
            Participant(key="maul", side="monsters", slow=True),
        ]
        stream = FixedStream([3, 3, 3, 0, 5])  # all 4; axe and maul roll off, 1 and 6

        result = roll_initiative(participants, ruleset=INDIVIDUAL, stream=stream)

        assert stream.draws == 5
        assert result.order == ("quick", "maul", "axe")

    def test_a_slow_participant_still_acts_after_every_participant_that_is_not(self):
        participants = [Participant(key="slow", side="party", slow=True), Participant(key="quick", side="monsters")]
        stream = FixedStream([5, 0])  # slow 6, quick 1

        assert roll_initiative(participants, ruleset=INDIVIDUAL, stream=stream).order == ("quick", "slow")

    def test_side_initiative_still_re_rolls_both_sides(self):
        participants = [Participant(key="pc-1", side="party"), Participant(key="m-1", side="monsters")]
        stream = FixedStream([3, 3, 2, 5])

        result = roll_initiative(participants, ruleset=Ruleset(), stream=stream)

        assert [(entry.rolls, entry.total) for entry in result.entries] == [((4, 3), 3), ((4, 6), 6)]
        assert result.order == ("m-1", "pc-1")


@settings(max_examples=150, deadline=None)
@given(
    specs=st.lists(st.tuples(st.integers(-2, 2), st.booleans()), min_size=1, max_size=30),
    seed=st.integers(0, 2**32 - 1),
)
def test_the_order_is_a_total_order_that_follows_the_rule_and_replays(specs, seed):
    participants = [
        Participant(key=f"p{index}", side="party" if index % 2 else "monsters", modifier=modifier, slow=slow)
        for index, (modifier, slow) in enumerate(specs)
    ]

    result = _roll(participants, seed)
    again = _roll(participants, seed)

    assert result == again
    keys = [participant.key for participant in participants]
    assert sorted(result.order) == sorted(keys)
    entry = {item.key: item for item in result.entries}
    slow = {participant.key: participant.slow for participant in participants}
    for key in keys:
        assert entry[key].total == entry[key].rolls[0] + entry[key].modifier
        # Only a participant whose order is still open after the slow flag and the total rolls off.
        partners = [other for other in keys if (slow[other], entry[other].total) == (slow[key], entry[key].total)]
        assert (len(entry[key].rolls) > 1) == (len(partners) > 1)
    for earlier, later in zip(result.order, result.order[1:], strict=False):
        first, second = entry[earlier], entry[later]
        if slow[earlier] != slow[later]:
            assert not slow[earlier]
            continue
        assert first.total >= second.total
        if first.total == second.total:
            # Equal totals and the same slow flag: the first roll-off roll where they differ puts the higher first.
            pairs = list(zip(first.rolls[1:], second.rolls[1:], strict=False))
            differing = next(((a, b) for a, b in pairs if a != b), None)
            assert differing is not None and differing[0] > differing[1]

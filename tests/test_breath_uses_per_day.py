"""A breath weapon's daily uses start again each day (issue #573).

The OSE SRD's dragons breathe "Up to three times per day", and `MonsterInstance.breath_uses_today` counted up and was
never set back, so a dragon that had breathed three times never breathed again. The count now starts again when the
monster's group comes to act on a later day of the session's clock.
"""

import json
from pathlib import Path

from osrlib.core.clock import ROUNDS_PER_DAY, TimeUnit
from osrlib.core.events import DamageDealtEvent
from osrlib.core.tables import ReactionResult
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.battle import MonsterAction
from osrlib.crawl.commands import AdvanceTime, EndEncounter, EngageBattle, ResolveBattleRound, SessionMode
from osrlib.persistence import load_game
from test_battle import battle_session, hold_all

SAVE_2_16_0 = Path(__file__).parent / "saves" / "white_dragon_breathed_2.16.0.json"
"""A battle against a white dragon at 5' that has breathed three times on day 0, saved by osrlib 2.16.0."""


class Breathe:
    """A game's own policy: every monster breathes."""

    def choose(self, session, group, stream):
        return [MonsterAction(monster_id=monster_id, kind="breath") for monster_id in group.monster_ids]


def _dragon_battle():
    session = battle_session("white_dragon", count=1, distance=5, seed=1)
    for member in session.party.members:
        member.max_hp = member.current_hp = 500
    session.action_policies[session.encounter.groups[0].id] = Breathe()
    return session, session.monsters[session.encounter.groups[0].monster_ids[0]]


def _breathes(session) -> bool:
    """Resolve a round in which the party holds, and say whether the dragon's breath dealt damage."""
    dragon_id = session.encounter.groups[0].monster_ids[0]
    result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
    assert result.accepted
    return any(isinstance(event, DamageDealtEvent) and event.attacker_id == dragon_id for event in result.events)


class TestADayInOneLongBattle:
    def test_three_breaths_then_none_then_three_more_the_next_day(self):
        session, dragon = _dragon_battle()
        assert [_breathes(session) for _ in range(4)] == [True, True, True, False]
        assert (dragon.breath_uses_today, dragon.breath_day) == (3, 0)

        assert session.execute(AdvanceTime(n=1, unit=TimeUnit.DAY)).accepted
        assert [_breathes(session) for _ in range(4)] == [True, True, True, False]
        assert (dragon.breath_uses_today, dragon.breath_day) == (3, 1)

    def test_breaths_spent_late_in_a_day_return_when_the_next_day_starts(self):
        session, dragon = _dragon_battle()
        to_midnight = ROUNDS_PER_DAY - session.clock.rounds % ROUNDS_PER_DAY
        assert session.execute(AdvanceTime(n=to_midnight - 10, unit=TimeUnit.ROUND)).accepted
        day = session.clock.days
        assert [_breathes(session) for _ in range(4)] == [True, True, True, False]
        assert session.clock.days == day

        assert session.execute(AdvanceTime(n=10, unit=TimeUnit.ROUND)).accepted
        assert session.clock.days == day + 1
        assert _breathes(session)


class TestTwoEncounters:
    def test_a_dragon_met_again_the_next_day_breathes_again(self):
        session, dragon = _dragon_battle()
        assert [_breathes(session) for _ in range(3)] == [True, True, True]
        assert session.execute(EndEncounter(outcome="departed")).accepted

        assert session.execute(AdvanceTime(n=1, unit=TimeUnit.DAY)).accepted
        encounter_module.start_encounter(
            session,
            groups=[("white_dragon", [dragon])],
            kind="spawned",
            distance_feet=5,
            pinned_stance=ReactionResult.HOSTILE,
            party_aware=True,
        )
        assert session.execute(EngageBattle()).accepted
        assert session.mode is SessionMode.BATTLE
        session.action_policies[session.encounter.groups[0].id] = Breathe()

        assert _breathes(session)

    def test_a_dragon_met_again_the_same_day_has_no_breath_left(self):
        session, dragon = _dragon_battle()
        assert [_breathes(session) for _ in range(3)] == [True, True, True]
        assert session.execute(EndEncounter(outcome="departed")).accepted
        encounter_module.start_encounter(
            session,
            groups=[("white_dragon", [dragon])],
            kind="spawned",
            distance_feet=5,
            pinned_stance=ReactionResult.HOSTILE,
            party_aware=True,
        )
        assert session.execute(EngageBattle()).accepted
        session.action_policies[session.encounter.groups[0].id] = Breathe()

        assert not _breathes(session)


class TestASaveFrom2160:
    def test_a_dragon_saved_with_its_breaths_spent_keeps_them_until_the_next_day(self):
        session = load_game(json.loads(SAVE_2_16_0.read_text(encoding="utf-8")))
        dragon = session.monsters[session.encounter.groups[0].monster_ids[0]]
        assert (dragon.breath_uses_today, dragon.breath_day) == (3, None)
        session.action_policies[session.encounter.groups[0].id] = Breathe()

        assert not _breathes(session)
        assert dragon.breath_day == 0, "the battle counts the saved breaths as spent on the day it first sees them"

        assert session.execute(AdvanceTime(n=1, unit=TimeUnit.DAY)).accepted
        assert _breathes(session)

    def test_a_monster_that_never_breathed_keeps_no_day(self):
        session, dragon = _dragon_battle()
        assert dragon.breath_day is None

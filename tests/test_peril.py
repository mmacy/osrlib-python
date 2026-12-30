"""A retainer in peril checks loyalty: the checks the session rolls itself.

`Morale_(Optional_Rule).md`: "Retainers do not make morale checks in combat, but a loyalty check may be required in
extreme peril". `Retainers.md` has the check made "**Peril:** In situations of unexpectedly great danger. If the
roll fails, the retainer will likely flee." The SRD names no situation, so osrlib counts two, which
`docs/adaptations.md` states:

- A retainer's employer is killed or turned to stone, in a battle or out of one.
- Half or more of the members who began a battle are dead, paralysed, turned to stone, or asleep. A member who
  was any of those when the battle opened didn't begin it.

Each is rolled once for each retainer in a battle, with `check_loyalty` on the `loyalty` stream, while
`Ruleset.retainer_peril_checks` is on. `test_desertion.py` covers what a failed check does, and
`test_check_loyalty.py` covers the referee's command.
"""

import json

import pytest

from crawl_fixtures import build_party
from osrlib.core.character import party_to_document
from osrlib.core.combat import COMBAT_STREAM
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import LoyaltyCheckedEvent, MoraleCheckedEvent, Visibility
from osrlib.core.retainers import LOYALTY_STREAM, check_loyalty
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.battle import BattlePeril, BattleState
from osrlib.crawl.commands import (
    BattleDeclaration,
    ClearMemberCondition,
    DamageMember,
    DeclareTacticalRound,
    EndEncounter,
    EndTacticalTurn,
    EngageBattle,
    MakePlayerCharacter,
    PromoteRetainer,
    ResolveBattleRound,
    RevokeControl,
    SessionMode,
    SetMemberCondition,
    SetRetainer,
    SpawnMonsters,
    TravelToTown,
)
from osrlib.crawl.events import ControlChangedEvent, MemberRemovedEvent, RetainerSetEvent, player_copy
from osrlib.crawl.party import LoyaltyCheckCause, MemberLeaveReason
from osrlib.crawl.session import GameSession
from osrlib.persistence import load_game, replay_game, save_game, session_state
from test_add_member import enter, guard_adventure, into_guardroom, new_session, session_in, stream_states
from test_battle import battle_session, hold_all
from test_party_records import CLERIC, LEAD, MAGE, THIEF
from test_tactical_battle import ALL_RULESETS, RULESET_IDS, park, tactical_session

SEED = 5
"""The seed of every battle here, which `battle_session` and `tactical_session` both default to."""


# ---------------------------------------------------------------------- fixtures


def loyalty_rolls(count: int, seed: int = SEED) -> list[int]:
    """The first `count` loyalty rolls a session with this seed makes, read from a stream of its own."""
    stream = RngStreams(master_seed=seed).get(LOYALTY_STREAM)
    return [check_loyalty("anyone", 7, stream=stream).roll for _ in range(count)]


def passing(roll: int) -> int:
    """A loyalty score the roll passes against."""
    return roll


def failing(roll: int) -> int:
    """A loyalty score the roll fails against."""
    assert roll >= 3, "a roll of 2 passes against every score, so the seed needs a higher roll here"
    return roll - 1


def hire(session: GameSession, member_id: str = MAGE, employer_id: str = LEAD, loyalty: int = 12) -> None:
    """Make a member a retainer. A loyalty of 12 never fails, because 2d6 never rolls higher."""
    result = session.execute(SetRetainer(member_id=member_id, employer_id=employer_id, loyalty=loyalty))
    assert result.accepted, result.rejections


def abstract_battle(*hires: tuple[str, str, int], ruleset: Ruleset | None = None) -> GameSession:
    """An abstract battle against two goblins 40' away that hold, with the hires made before it opens."""
    session = battle_session(engage=False, ruleset=ruleset)
    for member_id, employer_id, loyalty in hires:
        hire(session, member_id, employer_id, loyalty)
    assert session.execute(EngageBattle()).accepted
    assert session.mode is SessionMode.BATTLE
    session.battle.monsters_hold_rounds = 99
    return session


def grid_battle(ruleset: Ruleset, *hires: tuple[str, str, int]) -> GameSession:
    """A tactical battle with the two sides parked apart and the monsters holding, with the hires made before it."""
    session = tactical_session(ruleset, engage=False)
    for member_id, employer_id, loyalty in hires:
        hire(session, member_id, employer_id, loyalty)
    assert session.execute(EngageBattle()).accepted
    assert session.mode is SessionMode.TACTICAL
    session.battle.monsters_hold_rounds = 99
    park(session)
    return session


def fell(session: GameSession, member_id: str):
    """Kill a member with a referee's damage, which draws nothing, and return the result."""
    result = session.execute(DamageMember(character_id=member_id, amount=999))
    assert result.accepted, result.rejections
    assert has_condition(session.member(member_id), Condition.DEAD)
    return result


def afflict(session: GameSession, member_id: str, condition: str):
    result = session.execute(SetMemberCondition(character_id=member_id, condition=condition))
    assert result.accepted, result.rejections
    return result


def checks(result) -> list[LoyaltyCheckedEvent]:
    return [event for event in result.events if isinstance(event, LoyaltyCheckedEvent)]


def checked(result) -> list[tuple[str, str | None]]:
    """Who checked and why, in the order of the events."""
    return [(event.retainer_id, event.cause) for event in checks(result)]


def loyalty_state(session: GameSession):
    return stream_states(session).get(LOYALTY_STREAM.value)


def record(session: GameSession, member_id: str = MAGE):
    found = session.party.retainer_record(member_id)
    assert found is not None
    return found


# ---------------------------------------------------------------------- an employer falls in a battle


class TestTheEmployerFallsInABattle:
    def test_each_of_the_employer_s_retainers_checks_in_marching_order(self):
        # The mage is hired first, so the order is the marching order and not the order of the records.
        session = abstract_battle((MAGE, LEAD, 12), (CLERIC, LEAD, 12))
        assert loyalty_state(session) is None, "nothing has been rolled, so the stream doesn't exist yet"

        result = fell(session, LEAD)

        stream = RngStreams(master_seed=SEED).get(LOYALTY_STREAM)
        expected = [
            *check_loyalty(CLERIC, 12, cause="employer_fell", stream=stream).events,
            *check_loyalty(MAGE, 12, cause="employer_fell", stream=stream).events,
        ]
        assert checks(result) == expected
        assert all(event.visibility is Visibility.REFEREE for event in checks(result))
        assert loyalty_state(session) == stream.export_state().model_dump(mode="json")

    def test_the_checks_follow_the_events_of_the_fall(self):
        session = abstract_battle((MAGE, LEAD, 12))
        result = fell(session, LEAD)
        codes = [event.code for event in result.events]
        assert codes.index("combat.death.died") < codes.index("retainer.loyalty.passed")

    def test_a_retainer_who_passes_carries_on_and_the_players_learn_nothing(self):
        (roll,) = loyalty_rolls(1)
        session = abstract_battle((MAGE, LEAD, passing(roll)))
        before = record(session)

        result = fell(session, LEAD)

        (check,) = checks(result)
        assert (check.code, check.roll, check.passed) == ("retainer.loyalty.passed", roll, True)
        assert record(session) == before
        assert player_copy(check) is None
        assert not [event for event in result.events if isinstance(event, RetainerSetEvent | ControlChangedEvent)]

    def test_a_retainer_who_fails_deserts(self):
        (roll,) = loyalty_rolls(1)
        session = abstract_battle((MAGE, LEAD, failing(roll)))

        result = fell(session, LEAD)

        assert [event for event in result.events if "retainer" in event.code] == [
            LoyaltyCheckedEvent(
                code="retainer.loyalty.failed",
                retainer_id=MAGE,
                loyalty=failing(roll),
                roll=roll,
                passed=False,
                cause="employer_fell",
            ),
            RetainerSetEvent(
                character_id=MAGE,
                employer_id=LEAD,
                wage_cp_per_day=100,
                treasure_share_pct=50,
                xp_share_pct=50,
                owed_cp=0,
                deserting=True,
                cause=LoyaltyCheckCause.EMPLOYER_FELL,
            ),
            ControlChangedEvent(
                code="session.retainer.deserting",
                character_id=MAGE,
                controller_id=None,
                previous_controller_id=LEAD,
                cause=LoyaltyCheckCause.EMPLOYER_FELL,
            ),
        ]
        assert record(session).deserting is True
        assert record(session).controller_id is None
        assert record(session).loyalty == failing(roll), "a check never changes the score"
        assert [member.id for member in session.party.members] == [LEAD, THIEF, CLERIC, MAGE], "they stay for now"

    def test_a_retainer_the_referee_runs_already_changes_no_control(self):
        (roll,) = loyalty_rolls(1)
        session = abstract_battle((MAGE, LEAD, failing(roll)))
        assert session.execute(RevokeControl(member_id=MAGE)).accepted

        result = fell(session, LEAD)

        assert [type(event) for event in result.events if "retainer" in event.code] == [
            LoyaltyCheckedEvent,
            RetainerSetEvent,
        ]
        assert record(session).deserting is True

    def test_a_statue_is_a_fallen_employer(self):
        session = abstract_battle((MAGE, LEAD, 12))
        result = afflict(session, LEAD, "petrified")
        assert checked(result) == [(MAGE, "employer_fell")]

    @pytest.mark.parametrize("condition", ["paralysed", "asleep"])
    def test_an_employer_who_is_only_helpless_has_not_fallen(self, condition):
        session = abstract_battle((MAGE, LEAD, 12))
        result = afflict(session, LEAD, condition)
        assert checks(result) == []
        assert loyalty_state(session) is None

    def test_another_character_s_retainer_does_not_check(self):
        session = abstract_battle((MAGE, THIEF, 12))
        result = fell(session, LEAD)
        assert checks(result) == []
        assert loyalty_state(session) is None

    def test_a_retainer_s_own_death_and_a_fellow_retainer_s_are_no_cause(self):
        session = abstract_battle((MAGE, LEAD, 12), (CLERIC, LEAD, 12))
        result = fell(session, CLERIC)
        assert checks(result) == []

    def test_the_check_is_made_once_in_a_battle(self):
        session = abstract_battle((MAGE, LEAD, 12))
        assert checked(fell(session, LEAD)) == [(MAGE, "employer_fell")]
        rolled = loyalty_state(session)

        again = session.execute(DamageMember(character_id=THIEF, amount=1))
        round_ = session.execute(ResolveBattleRound(declarations=hold_all(session)))

        assert again.accepted and round_.accepted
        assert checks(again) == checks(round_) == []
        assert loyalty_state(session) == rolled
        assert session.battle.peril == BattlePeril(
            began=[LEAD, THIEF, CLERIC, MAGE], employers_fallen=[LEAD], checked={MAGE: ["employer_fell"]}
        )


# ---------------------------------------------------------------------- half the party falls


class TestHalfThePartyFalls:
    def test_nobody_checks_until_half_have_fallen(self):
        session = abstract_battle((MAGE, LEAD, 12))
        assert checks(fell(session, THIEF)) == [], "one of four"
        assert loyalty_state(session) is None
        assert checked(fell(session, CLERIC)) == [(MAGE, "half_fallen")], "two of four"

    def test_the_paralysed_and_the_sleeping_count_as_fallen(self):
        session = abstract_battle((MAGE, LEAD, 12))
        assert checks(afflict(session, THIEF, "paralysed")) == []
        assert checked(afflict(session, CLERIC, "asleep")) == [(MAGE, "half_fallen")]

    def test_every_retainer_checks_whoever_employs_them(self):
        session = abstract_battle((CLERIC, THIEF, 12), (MAGE, LEAD, 12))
        fell(session, THIEF)
        # The thief's fall is the cleric's `employer_fell`, and half haven't fallen yet.
        result = afflict(session, LEAD, "paralysed")
        assert checked(result) == [(CLERIC, "half_fallen"), (MAGE, "half_fallen")]

    def test_a_member_who_fell_before_the_battle_did_not_begin_it(self):
        session = battle_session(engage=False)
        hire(session)
        fell(session, THIEF)
        assert session.execute(EngageBattle()).accepted
        assert session.battle.peril.began == [LEAD, CLERIC, MAGE]

        # Two of the four members are down now, and one of the three who began the battle.
        result = afflict(session, CLERIC, "paralysed")

        assert checks(result) == []

    @pytest.mark.parametrize("condition", ["paralysed", "asleep", "petrified"])
    def test_a_member_helpless_before_the_battle_did_not_begin_it(self, condition):
        session = battle_session(engage=False)
        hire(session)
        afflict(session, THIEF, condition)
        afflict(session, CLERIC, condition)

        opened = session.execute(EngageBattle())

        # Two of the four were down before a blow was struck, so opening the battle is no cause.
        assert opened.accepted and checks(opened) == []
        assert session.battle.peril.began == [LEAD, MAGE]
        assert loyalty_state(session) is None
        assert checks(session.execute(DamageMember(character_id=LEAD, amount=1))) == []

    def test_only_the_members_who_began_the_battle_count_as_fallen(self):
        session = battle_session(engage=False)
        hire(session, MAGE, THIEF)
        afflict(session, THIEF, "paralysed")
        assert session.execute(EngageBattle()).accepted
        assert session.battle.peril.began == [LEAD, CLERIC, MAGE]

        # One of the three who began it is down, which isn't half, though two of the four members are.
        assert checks(afflict(session, CLERIC, "asleep")) == []
        assert checked(fell(session, LEAD)) == [(MAGE, "half_fallen")]

    def test_the_next_battle_doesn_t_check_again_for_the_same_fallen_members(self):
        session = new_session(guard_adventure())
        enter(session, "crypt")
        into_guardroom(session)
        hire(session)
        assert session.execute(EngageBattle()).accepted
        afflict(session, THIEF, "paralysed")
        assert checked(afflict(session, CLERIC, "paralysed")) == [(MAGE, "half_fallen")]
        assert session.execute(EndEncounter(outcome="departed")).accepted
        state = loyalty_state(session)

        assert session.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=40)).accepted
        opened = session.execute(EngageBattle())

        assert opened.accepted and session.battle is not None
        assert session.battle.peril.began == [LEAD, MAGE]
        assert checks(opened) == [] and loyalty_state(session) == state

    def test_a_member_who_has_left_the_party_no_longer_counts(self):
        session = abstract_battle((MAGE, LEAD, 12))
        peril = session.battle.peril
        peril.began = [*peril.began, "character-0099"]
        fell(session, THIEF)
        # With the member who left counted, the two who have fallen would be fewer than half of five.
        assert checked(fell(session, CLERIC)) == [(MAGE, "half_fallen")]

    def test_the_check_is_made_once_in_a_battle(self):
        session = abstract_battle((MAGE, THIEF, 12))
        fell(session, LEAD)
        assert checked(fell(session, CLERIC)) == [(MAGE, "half_fallen")]
        rolled = loyalty_state(session)

        round_ = session.execute(ResolveBattleRound(declarations=hold_all(session)))

        assert round_.accepted and checks(round_) == []
        assert loyalty_state(session) == rolled

    def test_a_fall_that_is_both_causes_checks_for_the_employer_first(self):
        session = abstract_battle((CLERIC, LEAD, 12), (MAGE, LEAD, 12))
        fell(session, THIEF)

        result = fell(session, LEAD)

        assert checked(result) == [
            (CLERIC, "employer_fell"),
            (MAGE, "employer_fell"),
            (CLERIC, "half_fallen"),
            (MAGE, "half_fallen"),
        ]
        assert session.battle.peril.checked == {
            CLERIC: ["employer_fell", "half_fallen"],
            MAGE: ["employer_fell", "half_fallen"],
        }

    def test_a_retainer_who_failed_the_first_check_makes_no_second(self):
        first, second, third = loyalty_rolls(3)
        session = abstract_battle((CLERIC, LEAD, failing(first)), (MAGE, LEAD, 12))
        fell(session, THIEF)

        result = fell(session, LEAD)

        assert checked(result) == [(CLERIC, "employer_fell"), (MAGE, "employer_fell"), (MAGE, "half_fallen")]
        assert [event.roll for event in checks(result)] == [first, second, third]
        assert record(session, CLERIC).deserting is True
        # The second cause is recorded for the deserter with no roll, so it isn't owed if the referee keeps them.
        assert session.battle.peril.checked[CLERIC] == ["employer_fell", "half_fallen"]


# ---------------------------------------------------------------------- who checks


class TestWhoChecks:
    @pytest.mark.parametrize("condition", ["asleep", "paralysed", "petrified"])
    def test_a_helpless_retainer_checks_when_they_can_act_again(self, condition):
        session = abstract_battle((MAGE, LEAD, 12))
        afflict(session, MAGE, condition)

        result = fell(session, LEAD)

        assert checks(result) == [], "a retainer who can't act doesn't know the danger"
        assert session.battle.peril.employers_fallen == [LEAD]
        assert session.battle.peril.checked == {}
        assert loyalty_state(session) is None

        roused = session.execute(ClearMemberCondition(character_id=MAGE, condition=condition))

        assert roused.accepted
        assert checked(roused) == [(MAGE, "employer_fell")]
        assert session.battle.peril.checked == {MAGE: ["employer_fell"]}

    def test_a_check_still_owed_lapses_when_the_battle_ends(self):
        session = abstract_battle((MAGE, LEAD, 12))
        afflict(session, MAGE, "asleep")
        fell(session, LEAD)

        ended = session.execute(EndEncounter(outcome="departed"))
        woken = session.execute(ClearMemberCondition(character_id=MAGE, condition="asleep"))

        assert ended.accepted and woken.accepted
        assert session.battle is None
        assert checks(ended) == checks(woken) == []
        assert loyalty_state(session) is None

    def test_a_check_still_owed_lapses_when_the_employer_stands_again(self):
        session = abstract_battle((MAGE, LEAD, 12))
        afflict(session, MAGE, "asleep")
        afflict(session, LEAD, "petrified")
        assert session.battle.peril.employers_fallen == [LEAD]
        assert session.execute(ClearMemberCondition(character_id=LEAD, condition="petrified")).accepted

        woken = session.execute(ClearMemberCondition(character_id=MAGE, condition="asleep"))

        assert woken.accepted and checks(woken) == []

    def test_a_dead_retainer_never_checks(self):
        session = abstract_battle((MAGE, LEAD, 12))
        fell(session, MAGE)
        assert checks(fell(session, LEAD)) == [], "the fall is the second of four, so both causes hold"
        assert loyalty_state(session) is None

    def test_a_retainer_who_is_deserting_already_doesn_t_check(self):
        session = abstract_battle((MAGE, LEAD, 12))
        assert session.execute(SetRetainer(member_id=MAGE, deserting=True)).accepted
        assert checks(fell(session, LEAD)) == []
        assert loyalty_state(session) is None

    def test_a_referee_who_keeps_a_deserter_isn_t_overruled_by_a_cause_that_arose_meanwhile(self):
        # The magic-user fails for the employer's fall, and half the party has fallen with the same blow. They
        # were deserting when that second cause arose, so it's recorded for them with no roll.
        session = abstract_battle((MAGE, LEAD, 2))
        afflict(session, THIEF, "paralysed")
        result = fell(session, LEAD)
        assert checked(result) == [(MAGE, "employer_fell")] and record(session).deserting is True
        assert session.battle.peril.checked == {MAGE: ["employer_fell", "half_fallen"]}
        state = loyalty_state(session)

        kept = session.execute(SetRetainer(member_id=MAGE, deserting=False))

        assert kept.accepted and [type(event) for event in kept.events] == [RetainerSetEvent]
        assert record(session).deserting is False
        assert checks(afflict(session, CLERIC, "asleep")) == []
        assert loyalty_state(session) == state and record(session).deserting is False

    def test_a_retainer_made_to_desert_by_a_ruling_owes_no_check_for_a_fall_after_it(self):
        session = abstract_battle((MAGE, LEAD, 2))
        assert session.execute(SetRetainer(member_id=MAGE, deserting=True)).accepted
        assert checks(fell(session, LEAD)) == []
        assert session.battle.peril.checked == {MAGE: ["employer_fell"]}

        kept = session.execute(SetRetainer(member_id=MAGE, deserting=False))

        assert kept.accepted and checks(kept) == []
        assert record(session).deserting is False and loyalty_state(session) is None

    @pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
    def test_the_same_holds_on_the_grid(self, ruleset):
        session = grid_battle(ruleset, (MAGE, LEAD, 2))
        afflict(session, THIEF, "paralysed")
        assert checked(fell(session, LEAD)) == [(MAGE, "employer_fell")]
        kept = session.execute(SetRetainer(member_id=MAGE, deserting=False))
        assert checks(kept) == [] and record(session).deserting is False

    def test_a_helpless_retainer_s_check_is_still_owed_and_a_deserter_s_isn_t(self):
        session = abstract_battle((CLERIC, LEAD, 12), (MAGE, LEAD, 12))
        afflict(session, CLERIC, "asleep")
        assert session.execute(SetRetainer(member_id=MAGE, deserting=True)).accepted
        assert checks(fell(session, LEAD)) == []
        assert session.battle.peril.checked == {MAGE: ["employer_fell", "half_fallen"]}
        woken = session.execute(ClearMemberCondition(character_id=CLERIC, condition="asleep"))
        # Awake, the cleric checks for the employer. Half the party is no longer down, so that cause has lapsed.
        assert checked(woken) == [(CLERIC, "employer_fell")]

    def test_a_member_made_a_retainer_during_the_battle_checks_from_then_on(self):
        session = abstract_battle()
        assert session.battle.peril is None
        fell(session, THIEF)

        hire(session)

        # The battle's record starts when the first retainer does, with the three members who stand then.
        assert session.battle.peril == BattlePeril(began=[LEAD, CLERIC, MAGE])
        assert checked(fell(session, LEAD)) == [(MAGE, "employer_fell")], "one of the three, so no second check"

    def test_a_retainer_who_becomes_a_player_character_stops_checking(self):
        session = abstract_battle((MAGE, LEAD, 12))
        assert session.execute(MakePlayerCharacter(member_id=MAGE)).accepted
        assert checks(fell(session, LEAD)) == []


# ---------------------------------------------------------------------- the ruleset's switch, and no retainers


class TestTheSwitch:
    def test_the_flag_is_on_by_default(self):
        assert Ruleset().retainer_peril_checks is True

    def test_turned_off_the_session_rolls_no_check_of_its_own(self):
        session = abstract_battle((MAGE, LEAD, 2), ruleset=Ruleset(retainer_peril_checks=False))
        assert session.battle.peril is None

        results = [fell(session, LEAD), fell(session, THIEF)]

        assert [checks(result) for result in results] == [[], []]
        assert session.battle.peril is None
        assert "peril" not in session.battle.model_dump(mode="json")
        assert loyalty_state(session) is None
        assert record(session).deserting is False

    def test_turned_off_an_employer_s_death_outside_a_battle_rolls_nothing(self):
        session = GameSession.new(
            new_session().party, new_session().adventure, seed=SEED, ruleset=Ruleset(retainer_peril_checks=False)
        )
        hire(session, loyalty=2)
        assert checks(fell(session, LEAD)) == []
        assert loyalty_state(session) is None

    def test_a_party_with_no_retainers_rolls_nothing_and_saves_as_before(self):
        session = abstract_battle()
        assert session.battle.peril is None

        results = [fell(session, LEAD), fell(session, THIEF), afflict(session, CLERIC, "paralysed")]

        assert all(checks(result) == [] for result in results)
        assert session.battle.peril is None
        saved = save_game(session)["payload"]
        assert "peril" not in saved["run"]["battle"]
        assert LOYALTY_STREAM.value not in saved["run"]["rng_streams"]

    def test_a_battle_with_no_record_serializes_without_the_field(self):
        dumped = BattleState(started_round=0).model_dump(mode="json")
        assert "peril" not in dumped
        assert BattleState.model_validate(dumped).peril is None
        assert "peril" in BattleState.model_json_schema()["properties"]

    def test_a_battle_s_record_round_trips(self):
        state = BattleState(started_round=0, peril=BattlePeril(began=[LEAD], checked={MAGE: ["half_fallen"]}))
        assert BattleState.model_validate(json.loads(state.model_dump_json())) == state


# ---------------------------------------------------------------------- a retainer never checks morale


class TestARetainerNeverChecksMorale:
    def test_felling_half_a_party_rolls_loyalty_and_never_morale(self):
        # First death and half fallen are the two moments a monster group checks morale.
        session = abstract_battle((CLERIC, LEAD, 12), (MAGE, LEAD, 12))
        before = stream_states(session)

        results = [fell(session, LEAD), fell(session, THIEF)]

        events = [event for result in results for event in result.events]
        assert not [event for event in events if isinstance(event, MoraleCheckedEvent)]
        assert len([event for event in events if isinstance(event, LoyaltyCheckedEvent)]) == 4
        after = stream_states(session)
        assert {name for name in after if after[name] != before.get(name)} == {LOYALTY_STREAM.value}

    def test_a_fought_battle_checks_morale_for_monster_groups_alone(self):
        session = battle_session(count=4, distance=5, engage=False, seed=3)
        hire(session, CLERIC, LEAD)
        hire(session, MAGE, LEAD)
        assert session.execute(EngageBattle()).accepted
        for _ in range(30):
            if session.battle is None:
                break
            result = session.execute(ResolveBattleRound(declarations=hold_all(session)))
            assert result.accepted, result.rejections
        members = {member.id for member in session.party.members}
        groups = {entry["subject"] for entry in logged(session, "morale_checked")}
        assert not groups & members
        assert all(subject.startswith("group-") for subject in groups)
        assert stream_states(session).get(COMBAT_STREAM.value) is not None


def logged(session: GameSession, event_type: str) -> list[dict]:
    """The session's logged events of one type, as serialized entries."""
    entries = [json.loads(event.model_dump_json()) for event in session.event_log]
    return [entry for entry in entries if entry["event_type"] == event_type]


# ---------------------------------------------------------------------- the tactical battle


@pytest.mark.parametrize("ruleset", ALL_RULESETS, ids=RULESET_IDS)
class TestOnTheGrid:
    def test_the_battle_records_who_began_it(self, ruleset):
        session = grid_battle(ruleset, (MAGE, LEAD, 12))
        assert session.battle.peril == BattlePeril(began=[LEAD, THIEF, CLERIC, MAGE])

    def test_an_employer_s_fall_is_checked_once(self, ruleset):
        session = grid_battle(ruleset, (CLERIC, LEAD, 12), (MAGE, LEAD, 12))

        result = fell(session, LEAD)
        again = session.execute(DamageMember(character_id=THIEF, amount=1))

        assert checked(result) == [(CLERIC, "employer_fell"), (MAGE, "employer_fell")]
        assert again.accepted and checks(again) == []

    def test_half_the_party_s_fall_is_checked_once(self, ruleset):
        session = grid_battle(ruleset, (MAGE, LEAD, 12))
        assert checks(fell(session, THIEF)) == []
        assert checked(afflict(session, CLERIC, "paralysed")) == [(MAGE, "half_fallen")]
        assert checks(fell(session, CLERIC)) == []

    def test_a_retainer_who_fails_deserts(self, ruleset):
        (roll,) = loyalty_rolls(1)
        session = grid_battle(ruleset, (MAGE, LEAD, failing(roll)))

        result = fell(session, LEAD)

        assert [event.code for event in result.events if "retainer" in event.code] == [
            "retainer.loyalty.failed",
            "session.retainer.set",
            "session.retainer.deserting",
        ]
        assert record(session).deserting is True and record(session).controller_id is None

    def test_a_round_of_turns_rolls_no_check_twice(self, ruleset):
        session = grid_battle(ruleset, (MAGE, LEAD, 12))
        fell(session, LEAD)
        rolled = loyalty_state(session)
        assert session.execute(session_declare()).accepted
        for _ in range(20):
            if session.battle.grid.round is None:
                break
            assert session.execute(EndTacticalTurn()).accepted
        assert session.battle.grid.round is None, "the round ended"
        assert loyalty_state(session) == rolled

    def test_a_save_at_every_command_boundary_plays_the_same_game(self, ruleset):
        first, _ = loyalty_rolls(2)
        commands = [
            SetRetainer(member_id=CLERIC, employer_id=LEAD, loyalty=failing(first)),
            SetRetainer(member_id=MAGE, employer_id=LEAD, loyalty=12),
            EngageBattle(),
            DamageMember(character_id=THIEF, amount=999),
            DamageMember(character_id=LEAD, amount=999),
            session_declare(),
            EndTacticalTurn(),
            EndEncounter(outcome="departed"),
            # The deserter stays while no player character stands, and leaves when the mage becomes one.
            PromoteRetainer(member_id=MAGE),
        ]
        straight = tactical_session(ruleset, engage=False)
        reloaded = tactical_session(ruleset, engage=False)
        for command in commands:
            one = straight.execute(command)
            two = reloaded.execute(command)
            assert one.accepted, (command, one.rejections)
            assert two.events == one.events
            reloaded = load_game(json.loads(json.dumps(save_game(reloaded))))
            assert session_state(reloaded) == session_state(straight)
        assert [member.id for member in straight.party.members] == [LEAD, THIEF, MAGE], "the deserter left"


def session_declare() -> DeclareTacticalRound:
    """A round in which nobody declares anything."""
    return DeclareTacticalRound()


# ---------------------------------------------------------------------- outside a battle


class TestOutsideABattle:
    @pytest.mark.parametrize("mode", ["town", "exploring", "encounter"])
    def test_an_employer_s_death_is_checked_at_once(self, mode):
        session = session_in(mode)
        hire(session, CLERIC, LEAD)
        hire(session, MAGE, LEAD)

        result = fell(session, LEAD)

        assert checked(result) == [(CLERIC, "employer_fell"), (MAGE, "employer_fell")]
        assert all(event.passed for event in checks(result)), "a loyalty of 12 never fails"

    def test_a_statue_is_a_fallen_employer(self):
        session = session_in("exploring")
        hire(session)
        assert checked(afflict(session, LEAD, "petrified")) == [(MAGE, "employer_fell")]

    def test_nothing_is_owed_afterwards(self):
        session = session_in("exploring")
        hire(session)
        fell(session, LEAD)
        rolled = loyalty_state(session)

        later = session.execute(DamageMember(character_id=THIEF, amount=1))

        assert later.accepted and checks(later) == []
        assert loyalty_state(session) == rolled

    def test_a_helpless_retainer_makes_no_check_then_or_later(self):
        session = session_in("exploring")
        hire(session)
        afflict(session, MAGE, "asleep")

        fallen = fell(session, LEAD)
        woken = session.execute(ClearMemberCondition(character_id=MAGE, condition="asleep"))

        assert woken.accepted
        assert checks(fallen) == checks(woken) == []
        assert loyalty_state(session) is None

    def test_half_the_party_falling_is_a_battle_s_cause_alone(self):
        session = session_in("exploring")
        hire(session)
        results = [fell(session, THIEF), fell(session, CLERIC)]
        assert [checks(result) for result in results] == [[], []]
        assert loyalty_state(session) is None

    def test_a_retainer_who_fails_while_exploring_leaves_with_the_command(self):
        session = session_in("exploring")
        (roll,) = loyalty_rolls(1, seed=session.master_seed)
        hire(session, loyalty=failing(roll))

        result = fell(session, LEAD)

        assert [event.code for event in result.events if "retainer" in event.code or "removed" in event.code] == [
            "retainer.loyalty.failed",
            "session.retainer.set",
            "session.retainer.deserting",
            "session.member.removed",
        ]
        assert result.events[-1] == MemberRemovedEvent(
            character_id=MAGE, name="Elara", reason=MemberLeaveReason.DESERTED, waits_in_town=False
        )
        assert [member.id for member in session.party.members] == [LEAD, THIEF, CLERIC]
        assert session.party.retainers == []

    def test_a_retainer_who_fails_in_an_encounter_stays_until_it_ends(self):
        session = session_in("encounter")
        (roll,) = loyalty_rolls(1, seed=session.master_seed)
        hire(session, loyalty=failing(roll))

        result = fell(session, LEAD)

        assert record(session).deserting is True
        assert not [event for event in result.events if isinstance(event, MemberRemovedEvent)]
        ended = session.execute(EndEncounter(outcome="departed"))
        assert ended.accepted
        assert [event for event in ended.events if isinstance(event, MemberRemovedEvent)] == [
            MemberRemovedEvent(character_id=MAGE, name="Elara", reason=MemberLeaveReason.DESERTED, waits_in_town=False)
        ]


# ---------------------------------------------------------------------- saves and replays


class TestSavesAndReplays:
    def commands(self, seed: int = SEED) -> list:
        # The cleric checks twice and passes, and the mage's one check, the third roll, fails.
        *_, third = loyalty_rolls(3, seed=seed)
        return [
            SetRetainer(member_id=CLERIC, employer_id=LEAD, loyalty=12),
            SetRetainer(member_id=MAGE, employer_id=LEAD, loyalty=failing(third)),
            EngageBattle(),
            DamageMember(character_id=THIEF, amount=999),
            SetMemberCondition(character_id=MAGE, condition="asleep"),
            DamageMember(character_id=LEAD, amount=999),
            ClearMemberCondition(character_id=MAGE, condition="asleep"),
            ResolveBattleRound(
                declarations=(
                    BattleDeclaration(character_id=CLERIC, action="hold"),
                    BattleDeclaration(character_id=MAGE, action="move", move="retreat"),
                )
            ),
            EndEncounter(outcome="departed"),
            TravelToTown(),
            # The deserter stays while no player character stands, and leaves when the cleric becomes one.
            PromoteRetainer(member_id=CLERIC),
        ]

    def played(self) -> tuple[GameSession, list]:
        session = battle_session(engage=False)
        results = []
        for command in self.commands():
            result = session.execute(command)
            assert result.accepted, (command, result.rejections)
            results.append(result)
        return session, results

    def test_the_scenario_checks_and_deserts(self):
        session, results = self.played()
        # The sleeping mage is the second of four to fall, the employer's death is the cleric's second cause, and
        # the mage checks for it on waking and fails, so they make no check for the half.
        assert [checked(result) for result in results if checks(result)] == [
            [(CLERIC, "half_fallen")],
            [(CLERIC, "employer_fell")],
            [(MAGE, "employer_fell")],
        ]
        assert [member.id for member in session.party.members] == [LEAD, THIEF, CLERIC]

    def test_a_save_at_every_command_boundary_neither_repeats_nor_skips_a_check(self):
        straight, results = self.played()
        session = battle_session(engage=False)
        for command, expected in zip(self.commands(), results, strict=True):
            result = session.execute(command)
            assert result.events == expected.events
            document = json.loads(json.dumps(save_game(session)))
            session = load_game(document)
            assert save_game(session) == document, "a loaded game saves to the same document"
        assert session_state(session) == session_state(straight)

    def test_a_save_in_the_battle_keeps_the_record_of_the_checks(self):
        session = battle_session(engage=False)
        for command in self.commands()[:6]:
            assert session.execute(command).accepted
        saved = save_game(session)["payload"]["run"]["battle"]["peril"]
        assert saved == {
            "began": [LEAD, THIEF, CLERIC, MAGE],
            "employers_fallen": [LEAD],
            "checked": {CLERIC: ["half_fallen", "employer_fell"]},
        }
        loaded = load_game(json.loads(json.dumps(save_game(session))))
        assert loaded.battle.peril == session.battle.peril

    def test_a_replay_reaches_the_same_state(self):
        # The guardroom's encounter opens by play, so the command log holds the whole game.
        session = session_in("encounter")
        # The guardroom's goblins don't hold, so the scenario skips the round, in which they could kill the deserter.
        # The room is two cells from the entrance, so the party doesn't travel to town at the end either.
        commands = [
            command
            for command in self.commands(seed=session.master_seed)
            if not isinstance(command, ResolveBattleRound | TravelToTown)
        ]
        for command in commands:
            result = session.execute(command)
            assert result.accepted, (command, result.rejections)
        assert [member.id for member in session.party.members] == [LEAD, THIEF, CLERIC]

        again = replay_game(
            session.master_seed,
            party_to_document(build_party().members),
            guard_adventure(),
            Ruleset(),
            [json.loads(command.model_dump_json()) for command in session.command_log],
        )

        assert session_state(again) == session_state(session)
        assert [event.model_dump(mode="json") for event in again.event_log] == [
            event.model_dump(mode="json") for event in session.event_log
        ]

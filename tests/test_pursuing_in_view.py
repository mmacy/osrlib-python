"""Acceptance tests for issue 410: the player view says which groups are pursuing the party.

`EncounterGroupView.pursuing` is true while a chase runs and the group is one of its pursuers. A group that hasn't fled
can still be out of the chase, because it's paralysed or afraid, or because it dropped out and fell more than 120'
behind. The view asks the check that the next chase round runs, so after a command that ran a round, the flag names
the groups that moved as pursuers in it, and the next round moves the same groups.

The party runs at 120' a round, or at 60' when the fighter wears plate mail. Orcs run at 120' and rats at 60', so each
keeps pace with its party and a pursuer's distance holds while a group out of the chase falls behind.
"""

from osrlib.core.clock import TimeUnit
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import Visibility
from osrlib.core.tables import ReactionResult
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.commands import (
    AdvanceTime,
    BattleDeclaration,
    EngageBattle,
    Evade,
    ResolveBattleRound,
    SpawnMonsters,
    UseItem,
    Wait,
)
from osrlib.crawl.session import GameSession, SessionMode
from osrlib.crawl.views import PlayerView
from osrlib.persistence import load_game, save_game
from test_afraid_members_break_away import frightened
from test_battle import hold_all
from test_encounter import quiet_session
from test_pursuit_distances import MAGIC_USER, PARTY_RATE, WAND_ID, chase, give_wand, use_wand


def pursuing(session: GameSession) -> list[bool]:
    return [group.pursuing for group in session.view(Visibility.PLAYER).encounter.groups]


def distances(session: GameSession) -> list[int]:
    return [group.distance_feet for group in session.view(Visibility.PLAYER).encounter.groups]


def assert_next_round_moves_the_flagged_groups(session: GameSession, *, rate: int = PARTY_RATE) -> None:
    """Run one round with `Wait` and check that it moves as pursuers exactly the groups the view flagged before it.

    The pursuers here keep pace with the party, so a pursuer's distance holds and every other group falls `rate`
    further behind.
    """
    view = session.view(Visibility.PLAYER).encounter
    flagged = [group.id for group in view.groups if group.pursuing]
    before = {group.id: group.distance_feet for group in view.groups}

    assert session.execute(Wait()).accepted

    assert session.encounter is not None and session.encounter.pursuit is not None, "precondition: the chase goes on"
    assert session.encounter.pursuit.pursuer_ids == flagged
    for group in session.encounter.groups:
        moved = 0 if group.id in flagged else rate
        assert group.distance_feet == before[group.id] + moved, group.id


def test_a_single_pursuer_is_flagged_through_the_chase():
    session = chase(1, ("orc", 2), distance=40)

    assert pursuing(session) == [True]
    for _ in range(3):
        assert_next_round_moves_the_flagged_groups(session)
        assert pursuing(session) == [True]


def test_a_group_paralysed_mid_chase_stops_pursuing_in_the_view_after_the_wand():
    """Two orc groups chase at 40' (seed 1), and the wand paralyses the first in the chase's second round."""
    session = chase(1, ("orc", 2), ("orc", 2), distance=40)
    assert pursuing(session) == [True, True]
    give_wand(session, "wand_of_paralysation")
    first = session.encounter.groups[0]

    use_wand(session, first.id)

    assert all(has_condition(session.combatant(m), Condition.PARALYSED) for m in first.monster_ids)
    assert pursuing(session) == [False, True]
    assert distances(session) == [40 + PARTY_RATE, 40], "the paralysed orcs stood still in the wand's round"
    view = session.view(Visibility.PLAYER).encounter
    assert (view.groups[0].fled, view.groups[0].fleeing) == (False, False), "a group left behind isn't routed"
    for _ in range(2):
        assert_next_round_moves_the_flagged_groups(session)
        assert pursuing(session) == [False, True]


def test_an_afraid_orc_that_splits_off_mid_chase_isnt_a_pursuer():
    """Two orcs chase at 40' (seed 6), and the wand of fear frightens one of them in the chase's second round."""
    session = quiet_session(seed=6)
    encounter_module.start_encounter(
        session,
        groups=[("orc", session.spawn("orc", 2))],
        kind="spawned",
        distance_feet=40,
        pinned_stance=ReactionResult.HOSTILE,
    )
    give_wand(session, "wand_of_fear")
    assert session.execute(Evade()).accepted and session.encounter.pursuit is not None
    orcs = session.encounter.groups[0]

    result = session.execute(UseItem(character_id=MAGIC_USER, item_id=WAND_ID, target_id=orcs.id))

    (orc_id,) = frightened(result.events)
    assert [group.monster_ids for group in session.encounter.groups][1] == [orc_id], "precondition: the orc split off"
    assert pursuing(session) == [True, False]
    assert_next_round_moves_the_flagged_groups(session)
    assert pursuing(session) == [True, False]


def rats_with_one_group_paralysed() -> GameSession:
    """Two rat groups chase a party in plate at 40' (seed 1), and the wand leaves the first 100' behind, paralysed."""
    session = chase(1, ("normal_rat", 2), ("normal_rat", 2), distance=40, armoured=True)
    give_wand(session, "wand_of_paralysation")
    use_wand(session, session.encounter.groups[0].id)
    assert distances(session) == [100, 40], "precondition: the paralysed rats are 100' behind"
    return session


def test_a_group_that_recovers_within_120_feet_is_flagged_again_and_rejoins():
    """The referee lets the wand's six turns pass, and the rats 100' back can follow again."""
    session = rats_with_one_group_paralysed()
    assert pursuing(session) == [False, True]

    assert session.execute(AdvanceTime(n=7, unit=TimeUnit.TURN)).accepted

    first = session.encounter.groups[0]
    assert not any(has_condition(session.combatant(m), Condition.PARALYSED) for m in first.monster_ids)
    assert pursuing(session) == [True, True], "the next round would move both groups"
    assert_next_round_moves_the_flagged_groups(session, rate=60)
    assert pursuing(session) == [True, True]


def test_a_group_that_recovers_beyond_120_feet_stays_out_of_the_chase():
    session = rats_with_one_group_paralysed()
    assert_next_round_moves_the_flagged_groups(session, rate=60)
    assert distances(session) == [160, 40], "precondition: the rats have lost sight of the party"

    assert session.execute(AdvanceTime(n=7, unit=TimeUnit.TURN)).accepted

    assert pursuing(session) == [False, True]
    assert_next_round_moves_the_flagged_groups(session, rate=60)
    assert pursuing(session) == [False, True]
    assert distances(session) == [220, 40]


def test_a_group_that_cant_pursue_when_a_chase_starts_isnt_flagged():
    """Orcs at 40' and orcs a referee adds at 200' (seed 1). The wand paralyses the nearer orcs in the battle's first
    round, and the party retreats in the next.

    A wand used against hostile monsters outside a battle starts one, so the party meets a group that can't pursue at
    the start of a chase by retreating from the battle. Only the second group follows, and the view shows that before
    the chase's first round.
    """
    session = quiet_session(seed=1)
    encounter_module.start_encounter(
        session,
        groups=[("orc", session.spawn("orc", 2))],
        kind="spawned",
        distance_feet=40,
        pinned_stance=ReactionResult.HOSTILE,
    )
    assert session.execute(SpawnMonsters(template_id="orc", count_fixed=2, distance_feet=200)).accepted
    assert session.execute(EngageBattle()).accepted
    give_wand(session, "wand_of_paralysation")
    first = session.encounter.groups[0]
    wand = BattleDeclaration(character_id=MAGIC_USER, action="use_item", item_id=WAND_ID, target_group_id=first.id)
    assert session.execute(ResolveBattleRound(declarations=hold_all(session, extra=(wand,)))).accepted
    assert all(has_condition(session.combatant(m), Condition.PARALYSED) for m in first.monster_ids)
    assert pursuing(session) == [False, False], "no chase runs in a battle"

    retreat = tuple(
        BattleDeclaration(character_id=member_id, action="move", move="retreat")
        for member_id in session.view(Visibility.PLAYER).encounter.declarers
    )
    result = session.execute(ResolveBattleRound(declarations=retreat))
    assert result.accepted, result.rejections

    assert session.mode is SessionMode.ENCOUNTER and session.encounter.pursuit is not None
    assert pursuing(session) == [False, True]
    assert_next_round_moves_the_flagged_groups(session)
    assert pursuing(session) == [False, True]


def test_no_group_is_flagged_without_a_chase_or_in_a_battle():
    session = quiet_session(seed=1)
    encounter_module.start_encounter(
        session,
        groups=[("orc", session.spawn("orc", 2))],
        kind="spawned",
        distance_feet=40,
        pinned_stance=ReactionResult.HOSTILE,
    )
    assert pursuing(session) == [False]

    assert session.execute(EngageBattle()).accepted

    assert session.mode is SessionMode.BATTLE
    assert pursuing(session) == [False]


def test_the_pursuers_that_catch_the_party_arent_flagged_in_the_battle():
    """Wolves at 100' close to 40' in the round `Evade` runs (seed 1) and catch the party in the next."""
    session = chase(1, ("normal_wolf", 2), distance=100)
    assert pursuing(session) == [True]

    session.execute(Wait())

    assert session.mode is SessionMode.BATTLE
    assert pursuing(session) == [False]


def test_a_chase_saved_without_pursuer_ids_is_flagged_before_its_next_round():
    """The first of two orc groups is paralysed mid-chase, and the save loses `pursuer_ids` as an older engine's did."""
    session = chase(1, ("orc", 2), ("orc", 2), distance=40)
    give_wand(session, "wand_of_paralysation")
    use_wand(session, session.encounter.groups[0].id)
    document = save_game(session)
    del document["payload"]["encounter"]["pursuit"]["pursuer_ids"]

    restored = load_game(document)

    assert restored.encounter.pursuit.pursuer_ids is None
    assert pursuing(restored) == [False, True]
    assert_next_round_moves_the_flagged_groups(restored)


def test_a_view_without_the_flag_validates_with_it_false():
    session = chase(1, ("orc", 2), distance=40)
    document = session.view(Visibility.PLAYER).model_dump(mode="json")
    assert document["encounter"]["groups"][0]["pursuing"] is True
    for group in document["encounter"]["groups"]:
        del group["pursuing"]

    view = PlayerView.model_validate(document)

    assert [group.pursuing for group in view.encounter.groups] == [False]

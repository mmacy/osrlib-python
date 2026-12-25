"""Acceptance tests for issue 379: during a pursuit, each group's distance follows the chase.

Each round of a chase, a pursuing group's `distance_feet` grows by the party's running rate and shrinks by the group's
own running rate, and the pursuit's gap is the nearest pursuer's distance. A group that doesn't pursue stands where
it is while the party runs on, so its distance grows by the party's rate. A wand used during the chase measures from
these distances, and the player view shows one distance for each group. When the pursuers catch the party, only the
groups that reached it stand at 5' when the battle opens.

A group that has dropped out of the chase joins it again only while it stands within 120' of the party, because "Most
monsters will stop pursuing if they lose sight of characters".

The party runs at 120' a round. Orcs run at 120' too, so they chase at a steady gap, and wolves run at 180'.

A group can't open an encounter farther away than the party can see, so these chases start in `long_corridor`, where the
party sees far enough down the corridor for every distance the tests ask for.
"""

from crawl_fixtures import build_party
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import ConditionGainedEvent, SavingThrowRolledEvent, Visibility
from osrlib.core.items import MagicItemInstance
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import (
    EngageBattle,
    EnterDungeon,
    EquipItem,
    Evade,
    GrantItem,
    LightSource,
    SpawnMonsters,
    UseItem,
    Wait,
)
from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec, WanderingSpec
from osrlib.crawl.encounter import PURSUIT_ROUND_CAP
from osrlib.crawl.events import EncounterEndedEvent, PursuitEvent
from osrlib.crawl.session import GameSession, SessionMode
from osrlib.persistence import load_game, save_game

MAGIC_USER = "character-0004"
WAND_ID = "magic-item-9001"
PARTY_RATE = 120
CORRIDOR_CELLS = 100


def long_corridor() -> Adventure:
    """The delve as one straight 10' corridor, 1,000' long, with the entrance at its west end and no wandering monsters.

    From the entrance the party sees 990' down the corridor, so a group spawned there at any distance up to 990' opens
    at that distance. The delve's dungeon id and travel time are those of `build_adventure`, so entering it and lighting
    a torch draws what the stock delve draws, and a seed plays the same here.
    """
    edges = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, CORRIDOR_CELLS)}
    level = LevelSpec(
        number=1,
        width=CORRIDOR_CELLS,
        height=1,
        entrance=(0, 0),
        edges=edges,
        wandering=WanderingSpec(chance_in_six=0),
    )
    return Adventure(
        name="The Long Corridor",
        town=TownSpec(name="Startingdale", travel_turns={"delve": 6}),
        dungeons=(DungeonSpec(id="delve", name="The Delve", levels=(level,)),),
    )


def corridor_session(seed: int = 5, ruleset: Ruleset | None = None) -> GameSession:
    """The stock party at the west end of `long_corridor`, torch lit, as `test_encounter.quiet_session` sets it up."""
    session = GameSession.new(build_party(), long_corridor(), seed=seed, ruleset=ruleset)
    session.execute(GrantItem(character_id="character-0001", item_id="torch", quantity=6))
    session.execute(GrantItem(character_id="character-0001", item_id="tinder_box"))
    session.execute(EnterDungeon(dungeon_id="delve"))
    for _ in range(20):
        lit = session.execute(LightSource(character_id="character-0001", item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lit.events):
            break
    return session


def chase(seed: int, *groups: tuple[str, int], distance: int, armoured: bool = False) -> GameSession:
    """Open a hostile encounter with `groups` of `(template_id, count)` at `distance` and evade it.

    With `armoured`, the fighter wears plate mail, so the party runs at 60' a round.
    """
    session = corridor_session(seed=seed)
    if armoured:
        assert session.execute(GrantItem(character_id="character-0001", item_id="plate_mail")).accepted
        assert session.execute(EquipItem(character_id="character-0001", item_id="plate_mail")).accepted
    encounter_module.start_encounter(
        session,
        groups=[(template_id, session.spawn(template_id, count)) for template_id, count in groups],
        kind="spawned",
        distance_feet=distance,
        pinned_stance=ReactionResult.HOSTILE,
    )
    assert session.execute(Evade()).accepted
    assert session.encounter is not None and session.encounter.pursuit is not None, "precondition: a chase runs"
    return session


def give_wand(session: GameSession, template_id: str) -> None:
    session.member(MAGIC_USER).inventory.items.append(
        MagicItemInstance(instance_id=WAND_ID, template_id=template_id, identified=True, charges_remaining=5)
    )


def use_wand(session: GameSession, group_id: str):
    result = session.execute(UseItem(character_id=MAGIC_USER, item_id=WAND_ID, target_id=group_id))
    assert result.accepted, result.rejections
    return result.events


def saves(events) -> list[str]:
    """The creatures that rolled a saving throw: the ones a wand's cone reached."""
    return [event.target_id for event in events if isinstance(event, SavingThrowRolledEvent)]


def view_distances(session: GameSession) -> list[int]:
    return [group.distance_feet for group in session.view(Visibility.PLAYER).encounter.groups]


def distances(session: GameSession) -> list[int]:
    return [group.distance_feet for group in session.encounter.groups]


def test_a_pursuing_groups_distance_is_the_gap_after_every_round():
    """Wolves at 100' gain 60' a round: the gap is 40' after the round `Evade` runs, and they catch the party next."""
    session = chase(1, ("normal_wolf", 2), distance=100)
    pursuit = session.encounter.pursuit
    assert pursuit.gap_feet == 40
    assert distances(session) == view_distances(session) == [40]
    assert session.view(Visibility.PLAYER).encounter.pursuit_gap_feet == 40

    events = session.execute(Wait()).events

    assert [event.code for event in events if isinstance(event, PursuitEvent)] == ["encounter.pursuit.caught"]
    assert session.mode is SessionMode.BATTLE
    assert distances(session) == view_distances(session) == [5]


def test_the_distances_hold_the_gap_through_a_chase_that_reaches_the_round_limit():
    """Orcs keep pace with the party, so the gap holds at 40' until the 30-round limit lets the party go."""
    session = chase(1, ("orc", 2), distance=40)
    while session.encounter is not None:
        assert distances(session) == view_distances(session) == [session.encounter.pursuit.gap_feet] == [40]
        events = session.execute(Wait()).events

    (escaped,) = [event for event in events if isinstance(event, PursuitEvent)]
    assert (escaped.code, escaped.round) == ("encounter.pursuit.escaped", PURSUIT_ROUND_CAP)
    assert session.mode is SessionMode.EXPLORING


def test_a_wand_reaches_a_pursuer_that_the_chase_brought_within_its_cone():
    """The wolves started 100' away, past the 60' cone, but they're 40' behind the party when the wand goes off."""
    session = chase(1, ("normal_wolf", 2), distance=100)
    give_wand(session, "wand_of_paralysation")
    wolves = session.encounter.groups[0]

    events = use_wand(session, wolves.id)

    assert saves(events) == wolves.monster_ids


def test_a_group_that_drops_out_falls_behind_and_a_wand_no_longer_reaches_it():
    """Two orc groups chase at 40' (seed 1), and the wand paralyses the first group in the chase's second round.

    The paralysed orcs stand still while the party runs 120' a round, so they're 160' behind after that round and 280'
    after the next. A wand of fear aimed at them then reaches nobody, although they stood 40' away when the encounter
    opened. The second group still chases at 40', and when the party turns to fight, each group stands where the chase
    left it.
    """
    session = chase(1, ("orc", 2), ("orc", 2), distance=40)
    give_wand(session, "wand_of_paralysation")
    first, second = session.encounter.groups

    events = use_wand(session, first.id)

    paralysed = [
        event.target_id
        for event in events
        if isinstance(event, ConditionGainedEvent) and event.condition == "paralysed"
    ]
    assert paralysed == first.monster_ids, "precondition: the wand paralyses both orcs of the first group"
    assert distances(session) == view_distances(session) == [40 + PARTY_RATE, 40]
    assert session.encounter.pursuit.gap_feet == 40

    session.member(MAGIC_USER).inventory.items.clear()
    give_wand(session, "wand_of_fear")
    assert saves(use_wand(session, first.id)) == [], "the paralysed orcs are 160' away, past the 60' cone"
    assert distances(session) == view_distances(session) == [40 + 2 * PARTY_RATE, 40]

    assert session.execute(EngageBattle()).accepted
    assert session.mode is SessionMode.BATTLE
    assert distances(session) == view_distances(session) == [40 + 2 * PARTY_RATE, 40]


def test_only_the_groups_that_caught_the_party_stand_at_melee_range():
    """Orcs and wolves chase from 100' (seed 1), each group at its own rate.

    The orcs keep pace with the party and stay 100' back. The wolves gain 60' a round, so they're 40' back after the
    round `Evade` runs and catch the party in the next. The battle opens with the wolves at 5' and the orcs 100' back,
    where the chase left them.
    """
    session = chase(1, ("orc", 2), ("normal_wolf", 2), distance=100)
    assert distances(session) == view_distances(session) == [100, 40]

    events = session.execute(Wait()).events

    assert [event.code for event in events if isinstance(event, PursuitEvent)] == ["encounter.pursuit.caught"]
    assert session.mode is SessionMode.BATTLE
    assert distances(session) == view_distances(session) == [100, 5]


def test_the_party_escapes_when_the_last_pursuer_drops_out_and_nothing_reads_the_distances_after():
    """Orcs at 40' (seed 1): the wand paralyses them, so the party gets away, and the encounter closes."""
    session = chase(1, ("orc", 2), distance=40)
    give_wand(session, "wand_of_paralysation")

    events = use_wand(session, session.encounter.groups[0].id)

    (ended,) = [event for event in events if isinstance(event, EncounterEndedEvent)]
    assert ended.outcome == "escaped"
    assert session.encounter is None


def release_paralysis(session: GameSession, group_id: str) -> None:
    """End the wand's paralysis on every member of the group, as if its six turns had passed."""
    group = next(group for group in session.encounter.groups if group.id == group_id)
    for monster_id in group.monster_ids:
        for effect in list(session.ledger.active_on(monster_id)):
            session.ledger.release(effect.effect_id, session.registry())


def rats_with_one_group_paralysed() -> GameSession:
    """Two groups of rats chase a party in plate at 40' (seed 1), and the wand paralyses the first group.

    Rats and the armoured party both run at 60' a round, so the gap holds at 40', and the paralysed rats fall 60'
    further behind each round.
    """
    session = chase(1, ("normal_rat", 2), ("normal_rat", 2), distance=40, armoured=True)
    give_wand(session, "wand_of_paralysation")
    first = session.encounter.groups[0]
    use_wand(session, first.id)
    assert all(has_condition(session.combatant(m), Condition.PARALYSED) for m in first.monster_ids)
    assert distances(session) == [100, 40], "precondition: the paralysed rats are 100' behind"
    return session


def test_a_group_that_recovers_within_120_feet_rejoins_the_chase():
    session = rats_with_one_group_paralysed()
    release_paralysis(session, session.encounter.groups[0].id)

    session.execute(Wait())

    assert distances(session) == [100, 40], "both groups run at the party's pace again"
    assert session.encounter.pursuit.pursuer_ids == [group.id for group in session.encounter.groups]


def test_a_group_that_recovers_beyond_120_feet_has_lost_sight_of_the_party():
    session = rats_with_one_group_paralysed()
    session.execute(Wait())
    assert distances(session) == [160, 40], "precondition: the rats are out of sight"
    release_paralysis(session, session.encounter.groups[0].id)

    session.execute(Wait())

    assert distances(session) == [220, 40], "the rats stay out of the chase and the party runs on"
    assert session.encounter.pursuit.pursuer_ids == [session.encounter.groups[1].id]
    assert not session.encounter.groups[0].fled, "a group that lost sight of the party isn't routed"


def test_a_pursuer_farther_than_120_feet_keeps_up_the_chase():
    """Orcs that a referee spawns 200' away chase the party from there, as they did before the sight rule."""
    session = corridor_session(seed=1)
    assert session.execute(SpawnMonsters(template_id="orc", count_fixed=2, distance_feet=200)).accepted
    session.encounter.stance = ReactionResult.HOSTILE.value
    assert session.execute(Evade()).accepted and session.encounter.pursuit is not None
    for _ in range(3):
        session.execute(Wait())
        assert distances(session) == [session.encounter.pursuit.gap_feet] == [200]


def test_the_gap_grows_to_the_next_pursuer_when_the_nearest_drops_out():
    """Orcs at 40' and orcs a referee adds at 100' (seed 1). The wand paralyses the nearer orcs mid-chase."""
    session = corridor_session(seed=1)
    encounter_module.start_encounter(
        session,
        groups=[("orc", session.spawn("orc", 2))],
        kind="spawned",
        distance_feet=40,
        pinned_stance=ReactionResult.HOSTILE,
    )
    assert session.execute(SpawnMonsters(template_id="orc", count_fixed=2, distance_feet=100)).accepted
    assert session.execute(Evade()).accepted and session.encounter.pursuit.gap_feet == 40
    give_wand(session, "wand_of_paralysation")

    events = use_wand(session, session.encounter.groups[0].id)

    (step,) = [event for event in events if isinstance(event, PursuitEvent)]
    assert (step.code, step.gap_feet) == ("encounter.pursuit.round", 100)
    assert distances(session) == [40 + PARTY_RATE, 100]


def legacy_chase() -> GameSession:
    """Wolves at 100' close to 40' in the round `Evade` runs (seed 1), and the chase is saved as an older engine did.

    An engine that didn't record `pursuer_ids` saved the wolves at their starting distance of 100' with the gap of
    40' in the pursuit state alone. `load_game` moves them to the gap.
    """
    session = chase(1, ("normal_wolf", 2), distance=100)
    document = save_game(session)
    encounter = document["payload"]["run"]["encounter"]
    del encounter["pursuit"]["pursuer_ids"]
    for group in encounter["groups"]:
        group["distance_feet"] = 100
    restored = load_game(document)
    assert restored.encounter.pursuit.pursuer_ids is None
    return restored


def test_an_older_chase_loads_with_its_groups_at_the_gap():
    session = legacy_chase()

    assert distances(session) == view_distances(session) == [40]
    assert session.view(Visibility.PLAYER).encounter.pursuit_gap_feet == 40


def test_an_older_chase_turned_to_fight_opens_the_battle_at_the_gap():
    session = legacy_chase()

    assert session.execute(EngageBattle()).accepted

    assert session.mode is SessionMode.BATTLE
    assert distances(session) == [40]


def test_a_wand_used_in_an_older_chase_measures_from_the_gap():
    """The wolves are 40' away, inside the 60' cone, though the save recorded them at 100'."""
    session = legacy_chase()
    give_wand(session, "wand_of_paralysation")
    wolves = session.encounter.groups[0]

    assert saves(use_wand(session, wolves.id)) == wolves.monster_ids


def test_an_older_chase_resumes_from_the_gap():
    """The wolves catch the party in the next round, as they do in an unbroken run."""
    restored = legacy_chase()

    events = restored.execute(Wait()).events

    assert [(event.code, event.gap_feet) for event in events if isinstance(event, PursuitEvent)] == [
        ("encounter.pursuit.caught", 0)
    ]
    assert restored.mode is SessionMode.BATTLE
    assert distances(restored) == [5]

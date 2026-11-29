"""How fast monsters move in a battle and a chase, and when a chase starts and ends (issues #474 and #475).

Up to 2.16.0 a monster always moved at its mode with no descriptor, so a normal bat (9' (3') / 120' (40') flying)
closed on the party at 3' a round. A retreat of the whole party from a battle started a chase against every group that
could follow, whatever the two sides' speeds, and a chase ran at the pace of its slowest pursuer until it caught the
party, a distraction ended it, every pursuer dropped out, or 30 rounds passed.

The contract these tests pin:

- A monster moves in the fastest of its modes that works in a dungeon: the mode with no descriptor, `"flying"`, and
  `"gliding"`. Swimming, `"in water"`, `"in webs"`, and `"in human form"` never count, and the built-in insect swarms
  keep their ground rate.
- The SRD's dungeon evasion rule decides who chases, for an `Evade`, a battle retreat, and every chase round: "Fleeing
  side faster: The evasion automatically succeeds, unless the fleeing side is forced to stop." A group pursues only
  while it runs at least as fast as the party, and a group whose running rate is 0 never pursues.
- Each pursuing group runs at its own rate.

The stock party runs at 120' a round. Under detailed encumbrance, a member who carries 500 gp slows it to 90'.
"""

import pytest

from crawl_fixtures import build_adventure, build_party
from osrlib.core.effects import EffectDefinition, kill
from osrlib.core.events import Visibility
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.commands import (
    BattleDeclaration,
    DropItems,
    EngageBattle,
    EnterDungeon,
    Evade,
    GrantCoins,
    GrantItem,
    LightSource,
    ResolveBattleRound,
    SessionMode,
    Wait,
)
from osrlib.crawl.dungeon import KeyedEncounter, KeyedMonster
from osrlib.crawl.events import EncounterEndedEvent, GroupMovedEvent, PursuitEvent
from osrlib.crawl.session import GameSession
from osrlib.data import load_monsters
from osrlib.persistence import save_game
from test_battle import battle_session
from test_keyed_areas import enter_den, new_game, recorded_ids


def encounter(seed: int, *groups: tuple[str, int], distance: int, ruleset: Ruleset | None = None) -> GameSession:
    """Open a hostile encounter with `groups` of `(template_id, count)`, all at `distance`, with a lit torch."""
    session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=seed, ruleset=ruleset)
    session.execute(GrantItem(character_id="character-0001", item_id="torch", quantity=6))
    session.execute(GrantItem(character_id="character-0001", item_id="tinder_box"))
    session.execute(EnterDungeon(dungeon_id="delve"))
    for _ in range(20):
        lit = session.execute(LightSource(character_id="character-0001", item_id="torch"))
        if any(event.code == "exploration.light.lit" for event in lit.events):
            break
    encounter_module.start_encounter(
        session,
        groups=[(template_id, session.spawn(template_id, count)) for template_id, count in groups],
        kind="spawned",
        distance_feet=distance,
        pinned_stance=ReactionResult.HOSTILE,
        party_aware=True,
    )
    return session


def battle(seed: int, *groups: tuple[str, int], distance: int) -> GameSession:
    session = encounter(seed, *groups, distance=distance)
    assert session.execute(EngageBattle()).accepted
    assert session.mode is SessionMode.BATTLE, "precondition: the battle opens"
    return session


def hold(session: GameSession) -> ResolveBattleRound:
    return ResolveBattleRound(
        declarations=tuple(
            BattleDeclaration(character_id=member.id, action="hold") for member in session.party.living_members()
        )
    )


def retreat(session: GameSession) -> ResolveBattleRound:
    return ResolveBattleRound(
        declarations=tuple(
            BattleDeclaration(character_id=member.id, action="move", move="retreat")
            for member in session.party.living_members()
        )
    )


DETAILED = Ruleset(encumbrance="detailed")


def codes(result) -> list[str]:
    return [event.code for event in result.events]


def stream_states(session: GameSession) -> dict:
    return {key: state.model_dump(mode="json") for key, state in session.streams.export_states().items()}


# ---------------------------------------------------------------------- #474: the mode a monster moves in


def test_every_movement_descriptor_in_the_built_in_data_has_a_reading():
    """A new descriptor in the compiled data fails here until the adaptations register gives it a reading."""
    descriptors = {mode.descriptor for template in load_monsters().monsters for mode in template.movement}
    assert descriptors == {None, "flying", "gliding", "swimming", "in water", "in webs", "in human form"}


def test_bats_close_on_the_party_at_their_flying_rate():
    """Normal bats fly at 120' (40'), so from 60' they stop 20' away after one round and reach melee in the next."""
    session = battle(5, ("normal_bat", 4), distance=60)
    bats = session.encounter.groups[0]

    first = session.execute(hold(session))
    assert [event.distance_feet for event in first.events if isinstance(event, GroupMovedEvent)] == [20]
    session.execute(hold(session))

    assert bats.distance_feet == 5


def test_a_swimming_mode_doesnt_count_in_a_dungeon():
    """A water elemental walks at 60' (20') and swims at 180' (60'), so it closes 20' a round."""
    session = battle(5, ("water_elemental_lesser", 1), distance=60)

    result = session.execute(hold(session))

    assert [event.distance_feet for event in result.events if isinstance(event, GroupMovedEvent)] == [40]


@pytest.mark.parametrize("template_id", ["insect_swarm_2", "insect_swarm_3", "insect_swarm_4"])
def test_an_insect_swarm_keeps_its_ground_rate(template_id):
    """A swarm moves 30' (10') or 60' (20') flying, and may be creepers or flyers, so it closes 10' a round."""
    session = battle(5, (template_id, 1), distance=60)

    result = session.execute(hold(session))

    assert [event.distance_feet for event in result.events if isinstance(event, GroupMovedEvent)] == [50]


def test_bats_that_break_flee_at_their_flying_rate():
    session = battle(5, ("normal_bat", 4), distance=60)
    bats = session.encounter.groups[0]
    bats.fleeing = True

    session.execute(hold(session))

    assert bats.distance_feet == 60 + 120


def test_bats_chase_an_evading_party_at_their_flying_rate():
    """The bats fly as fast as the party runs, so a chase starts and the gap holds at 60'."""
    session = encounter(5, ("normal_bat", 4), distance=60)

    result = session.execute(Evade(drop="none"))

    assert codes(result)[:2] == ["encounter.evasion.pursuit", "encounter.pursuit.round"]
    assert session.encounter.pursuit.gap_feet == 60


# ---------------------------------------------------------------------- #475: who chases


@pytest.mark.parametrize("template_id", ["zombie", "yellow_mould"])
def test_a_retreat_from_slower_monsters_gets_away_at_once(template_id):
    """Zombies run at 60' and a yellow mould doesn't move, so a party running at 120' gets away with no chase."""
    session = battle(3, (template_id, 2), distance=20)

    result = session.execute(retreat(session))

    assert result.accepted
    assert codes(result)[-3:] == ["battle.ended.fled", "encounter.evasion.succeeded", "encounter.ended"]
    (ended,) = [event for event in result.events if isinstance(event, EncounterEndedEvent)]
    assert ended.outcome == "evaded"
    assert session.mode is SessionMode.EXPLORING and session.encounter is None


def test_a_retreat_from_monsters_as_fast_as_the_party_starts_a_chase():
    session = battle(1, ("orc", 2), distance=20)

    result = session.execute(retreat(session))

    assert codes(result)[-1] == "battle.ended.fled"
    assert "encounter.evasion.succeeded" not in codes(result)
    assert session.mode is SessionMode.ENCOUNTER and session.encounter.pursuit is not None


def test_a_retreat_leaves_the_slower_group_out_of_the_chase():
    session = battle(1, ("orc", 2), ("zombie", 2), distance=20)
    orcs, zombies = session.encounter.groups

    session.execute(retreat(session))

    assert session.encounter.pursuit.pursuer_ids == [orcs.id]
    pursuing = {group.id: group.pursuing for group in session.view(Visibility.PLAYER).encounter.groups}
    assert pursuing == {orcs.id: True, zombies.id: False}


def test_an_evade_from_a_fast_group_and_a_slow_group_is_chased_by_the_fast_one():
    """In 2.16.0 the zombies set the pace for the wolves too, so the party got away from both at once."""
    session = encounter(3, ("normal_wolf", 2), ("zombie", 2), distance=200)
    wolves, zombies = session.encounter.groups

    result = session.execute(Evade(drop="none"))

    assert codes(result)[:2] == ["encounter.evasion.pursuit", "encounter.pursuit.round"]
    assert session.encounter.pursuit.pursuer_ids == [wolves.id]
    assert (wolves.distance_feet, zombies.distance_feet) == (200 - 60, 200 + 120)


def test_each_pursuer_runs_at_its_own_rate():
    """Wolves run at 180' and orcs at 120': the wolves gain 60' a round and the orcs hold their distance."""
    session = encounter(1, ("normal_wolf", 2), ("orc", 2), distance=200)
    wolves, orcs = session.encounter.groups

    session.execute(Evade(drop="none"))
    assert (wolves.distance_feet, orcs.distance_feet) == (140, 200)
    session.execute(Wait())
    assert (wolves.distance_feet, orcs.distance_feet) == (80, 200)
    assert session.encounter.pursuit.gap_feet == 80


# ---------------------------------------------------------------------- #475: when a chase ends


def gnolls_chasing_a_party_with_treasure() -> GameSession:
    """Gnolls run at 90', as fast as the party while a member carries coins, so a chase starts."""
    session = encounter(1, ("gnoll", 2), distance=60, ruleset=DETAILED)
    assert session.execute(GrantCoins(character_id="character-0001", coins={"gp": 500})).accepted
    assert session.execute(Evade(drop="none")).accepted
    assert session.encounter.pursuit is not None, "precondition: a chase runs"
    return session


def test_a_party_that_drops_what_slowed_it_gets_away_at_once():
    """Dropping the coins brings the party back to 120', faster than the gnolls, so the evasion succeeds that round.

    Dropped coins would tempt the gnolls, but the party gets away before any distraction roll.
    """
    session = gnolls_chasing_a_party_with_treasure()
    before = stream_states(session)

    result = session.execute(DropItems(character_id="character-0001", coins={"gp": 500}))

    assert result.accepted
    (pursuit,) = [event for event in result.events if isinstance(event, PursuitEvent)]
    assert (pursuit.code, pursuit.round) == ("encounter.pursuit.escaped", 2)
    assert "encounter.exhaustion.gained" not in codes(result)
    assert session.mode is SessionMode.EXPLORING
    assert stream_states(session) == before, "the escape rolls no distraction die"


def test_a_chase_goes_on_while_the_party_is_no_faster():
    session = gnolls_chasing_a_party_with_treasure()

    result = session.execute(Wait())

    assert [event.code for event in result.events if isinstance(event, PursuitEvent)] == ["encounter.pursuit.round"]
    assert session.encounter.pursuit.gap_feet == 60


def test_the_party_gets_away_once_it_outruns_every_pursuer_left():
    """Wolves (180') and gnolls (90') chase a party slowed to 90' by coins.

    The wolves turn to run, so the gnolls chase alone at the party's pace and the chase goes on. When the party drops
    its coins it runs at 120', faster than the gnolls, and gets away. The wolves' flight is set on the group, because
    a chase has no morale check that could start it.
    """
    session = encounter(1, ("normal_wolf", 2), ("gnoll", 2), distance=300, ruleset=DETAILED)
    assert session.execute(GrantCoins(character_id="character-0001", coins={"gp": 500})).accepted
    assert session.execute(Evade(drop="none")).accepted
    wolves, gnolls = session.encounter.groups
    assert session.encounter.pursuit.pursuer_ids == [wolves.id, gnolls.id]
    assert (wolves.distance_feet, gnolls.distance_feet) == (210, 300)

    wolves.fleeing = True
    result = session.execute(Wait())
    assert [event.code for event in result.events if isinstance(event, PursuitEvent)] == ["encounter.pursuit.round"]
    assert session.encounter.pursuit.pursuer_ids == [gnolls.id]
    assert (wolves.distance_feet, gnolls.distance_feet) == (300, 300)

    result = session.execute(DropItems(character_id="character-0001", coins={"gp": 500}))
    assert [event.code for event in result.events if isinstance(event, PursuitEvent)] == ["encounter.pursuit.escaped"]
    assert session.mode is SessionMode.EXPLORING


def test_a_refused_evade_still_draws_nothing():
    session = gnolls_chasing_a_party_with_treasure()
    before = save_game(session)

    refused = session.execute(Evade(drop="none"))

    assert [rejection.code for rejection in refused.rejections] == ["encounter.evade.already_evading"]
    assert save_game(session) == before


# ---------------------------------------------------------------------- #475 and #478: a keyed area


def test_a_retreat_from_a_keyed_area_that_succeeds_at_once_goes_back_outside():
    """Zombies in the den: the retreat gets away at once, the party is back on (5, 0), and the zombies stay."""
    game = new_game(
        KeyedEncounter(
            monsters=(KeyedMonster(template_id="zombie", count_fixed=3),), stance=ReactionResult.HOSTILE, aware=True
        ),
        seed=1,
    )
    enter_den(game)
    assert game.execute(EngageBattle()).accepted

    result = game.execute(retreat(game))

    fled = codes(result).index("battle.ended.fled")
    assert codes(result)[fled + 1] == "encounter.evasion.succeeded"
    assert codes(result)[-1] == "exploration.party.moved"
    assert game.dungeon_state.location.position == (5, 0)
    assert game.mode is SessionMode.EXPLORING
    assert len(recorded_ids(game)) == 3


def test_an_npc_band_runs_at_its_slowest_living_members_rate():
    """An NPC band with its slow members dead runs at the rate of the member left, and chases the party.

    The band has three members at 60' and one at 120' (seed 1). With the three slow members dead, it runs at 120', as
    fast as the party. In 2.17.0 the dead members still set the band's rate, so the party got away at once.
    """
    session = battle_session(npc=True, count=4, distance=100, seed=1, engage=False)
    band = session.encounter.groups[0]
    members = [session.combatant(monster_id) for monster_id in band.monster_ids]
    assert sorted(member.movement_rate(session.ruleset) for member in members) == [60, 60, 60, 120], "precondition"
    for member in members:
        if member.movement_rate(session.ruleset) == 60:
            kill(member)
    session.encounter.stance = ReactionResult.HOSTILE.value

    result = session.execute(Evade(drop="none"))

    assert codes(result)[:2] == ["encounter.evasion.pursuit", "encounter.pursuit.round"]


# ---------------------------------------------------------------------- #592: haste in an evasion and a chase

HASTE = EffectDefinition(kind="haste", params={"attacks_multiplier": 2, "movement_multiplier": 2})


def haste(session: GameSession, *entity_ids: str) -> None:
    for entity_id in entity_ids:
        session.ledger.attach(
            HASTE, entity_id, clock=session.clock, allocator=session.allocator, registry=session.registry()
        )


def hasted_party(session: GameSession, *, skip: int = 0) -> None:
    """Haste every living member but the last `skip` in marching order."""
    members = session.party.living_members()
    haste(session, *(member.id for member in members[: len(members) - skip]))


def test_a_hasted_party_outruns_orcs_at_once():
    """Every member hasted runs at 240', faster than the orcs' 120', so the evasion succeeds."""
    session = encounter(1, ("orc", 2), distance=60)
    hasted_party(session)

    result = session.execute(Evade(drop="none"))

    assert codes(result)[:2] == ["encounter.evasion.succeeded", "encounter.ended"]


def test_a_hasted_partys_retreat_from_orcs_gets_away_at_once():
    session = battle(1, ("orc", 2), distance=20)
    hasted_party(session)

    result = session.execute(retreat(session))

    fled = codes(result).index("battle.ended.fled")
    assert codes(result)[fled + 1] == "encounter.evasion.succeeded"
    assert session.mode is SessionMode.EXPLORING


def test_a_party_with_one_member_unhasted_runs_at_its_slowest_members_rate():
    """One member without haste runs at 120', so the party does too, and the orcs chase it."""
    session = encounter(1, ("orc", 2), distance=60)
    hasted_party(session, skip=1)

    result = session.execute(Evade(drop="none"))

    assert codes(result)[:2] == ["encounter.evasion.pursuit", "encounter.pursuit.round"]


def test_hasted_goblins_keep_pace_with_the_party():
    """Goblins run at 60', doubled to 120' by haste, as fast as the party, so they chase it."""
    session = encounter(1, ("goblin", 2), distance=60)
    haste(session, *session.encounter.groups[0].monster_ids)

    result = session.execute(Evade(drop="none"))

    assert codes(result)[:2] == ["encounter.evasion.pursuit", "encounter.pursuit.round"]
    assert session.encounter.pursuit.gap_feet == 60


def test_hasted_goblins_close_at_twice_their_encounter_rate():
    """Goblins close 20' a round, and 40' with haste on every one of them."""
    session = battle(5, ("goblin", 2), distance=60)
    haste(session, *session.encounter.groups[0].monster_ids)

    result = session.execute(hold(session))

    assert [event.distance_feet for event in result.events if isinstance(event, GroupMovedEvent)] == [20]

"""How fast monsters move in a battle and a chase (issue #474).

Up to 2.16.0 a monster always moved at its mode with no descriptor, so a normal bat (9' (3') / 120' (40') flying)
closed on the party at 3' a round.

The contract these tests pin: a monster moves in the fastest of its modes that works in a dungeon, the mode with no
descriptor, `"flying"`, and `"gliding"`. Swimming, `"in water"`, `"in webs"`, and `"in human form"` never count.

The stock party runs at 120' a round. Under detailed encumbrance, a member who carries 500 gp slows it to 90'.
"""

from crawl_fixtures import build_adventure, build_party
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import ReactionResult
from osrlib.crawl import encounter as encounter_module
from osrlib.crawl.commands import (
    BattleDeclaration,
    EngageBattle,
    EnterDungeon,
    Evade,
    GrantItem,
    LightSource,
    ResolveBattleRound,
    SessionMode,
)
from osrlib.crawl.events import GroupMovedEvent
from osrlib.crawl.session import GameSession
from osrlib.data import load_monsters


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

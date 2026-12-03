"""A condition event states whether its creature is dead or turned to stone, so no client words a body as acting (#541).

A condition from an effect lasts until the effect ends, and the session reports its end for a dead member as for a
living one. A client worded "Wren breaks free." for a member who died entangled. The events now say the target is
dead or petrified at that moment, and the default line names the body.
"""

import pytest

from crawl_fixtures import build_adventure, build_party
from osrlib.core.effects import Condition, grant_condition, kill, remove_condition
from osrlib.core.events import ConditionGainedEvent, ConditionRemovedEvent, Visibility
from osrlib.core.monsters import MONSTER_SPAWN_STREAM, spawn_monster
from osrlib.core.rng import RngStreams
from osrlib.crawl.commands import AdvanceTime, DamageMember, EnterDungeon, SetMemberCondition, TimeUnit
from osrlib.crawl.events import parse_any_event, player_copy
from osrlib.crawl.session import GameSession
from osrlib.data import load_monsters
from osrlib.messages import format_message

WREN = "character-0002"


def session() -> GameSession:
    game = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=3)
    assert game.execute(EnterDungeon(dungeon_id="delve")).accepted
    return game


def condition_events(result) -> list:
    return [event for event in result.events if isinstance(event, (ConditionGainedEvent, ConditionRemovedEvent))]


def test_an_entangled_member_who_dies_has_the_end_of_the_hold_stated_for_a_body():
    game = session()
    held = game.execute(SetMemberCondition(character_id=WREN, condition=Condition.ENTANGLED, rounds=3))
    (gained,) = condition_events(held)
    assert (gained.target_dead, gained.target_petrified) == (False, False)
    assert format_message(gained) == f"{WREN} is entangled."
    died = game.execute(DamageMember(character_id=WREN, amount=100))
    (death,) = condition_events(died)
    assert (death.condition, death.target_dead) == ("dead", True)
    assert format_message(death) == f"{WREN} is dead."
    ended = game.execute(AdvanceTime(n=5, unit=TimeUnit.ROUND))
    (removed,) = condition_events(ended)
    assert (removed.condition, removed.target_dead, removed.target_petrified) == ("entangled", True, False)
    assert removed.visibility is Visibility.PLAYER
    assert player_copy(removed) == removed.model_copy(
        update={"effect_id": removed.player_effect_id, "player_effect_id": None}
    ), "the copy gives the players' id for the effect and changes nothing else"
    assert format_message(removed) == f"{WREN}'s body is no longer entangled."
    member = next(view for view in game.view(Visibility.PLAYER).party if view.id == WREN)
    assert "dead" in member.conditions, "the view shows the death the event states"


def test_a_living_member_s_hold_ends_as_before():
    game = session()
    game.execute(SetMemberCondition(character_id=WREN, condition=Condition.ENTANGLED, rounds=3))
    (removed,) = condition_events(game.execute(AdvanceTime(n=5, unit=TimeUnit.ROUND)))
    assert (removed.target_dead, removed.target_petrified) == (False, False)
    assert format_message(removed) == f"{WREN} is no longer entangled."


def goblin():
    stream = RngStreams(master_seed=5).get(MONSTER_SPAWN_STREAM)
    return spawn_monster(load_monsters().get("goblin"), id="monster-0001", stream=stream)


def test_a_statue_s_lost_condition_names_the_stone():
    creature = goblin()
    grant_condition(creature, Condition.ASLEEP, "effect-0001")
    (stone,) = grant_condition(creature, Condition.PETRIFIED, "effect-0002")
    assert (stone.target_petrified, format_message(stone)) == (True, "monster-0001 is petrified.")
    (woke,) = remove_condition(creature, Condition.ASLEEP, "effect-0001")
    assert (woke.target_dead, woke.target_petrified) == (False, True)
    assert format_message(woke) == "monster-0001, turned to stone, is no longer asleep."
    (flesh,) = remove_condition(creature, Condition.PETRIFIED, "effect-0002")
    assert (flesh.target_petrified, format_message(flesh)) == (False, "monster-0001 is no longer petrified.")


def test_a_body_that_gains_a_condition_is_named_as_a_body():
    creature = goblin()
    kill(creature)
    (gained,) = grant_condition(creature, Condition.ENTANGLED, "effect-0001")
    assert gained.target_dead
    assert format_message(gained) == "monster-0001's body is entangled."
    (revived,) = remove_condition(creature, Condition.DEAD, None)
    assert (revived.target_dead, format_message(revived)) == (False, "monster-0001 is no longer dead.")


@pytest.mark.parametrize("event_type", ["condition_gained", "condition_removed"])
def test_an_event_from_an_older_log_parses_with_both_flags_false(event_type):
    code = "effects.condition.gained" if event_type == "condition_gained" else "effects.condition.removed"
    record = {"event_type": event_type, "code": code, "visibility": "player", "target_id": WREN, "condition": "asleep"}
    event = parse_any_event(record)
    assert (event.target_dead, event.target_petrified) == (False, False)

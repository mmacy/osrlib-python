"""A member weakened by *raise dead* can't use a class ability (Refs #604).

The OSE SRD's Raise Dead page says the subject "cannot attack, cast spells, or use other class abilities" until two
weeks of bed rest. Attacks, casting, and turning undead were refused before. A weakened thief is now refused a lock
pick, a treasure trap inspection or removal, and a hide in shadows, in the command and in the view's rejection maps.
Every weakened member listens and searches at the chance any class has, because each better chance is a class ability
on the class's page, and anyone can still listen or search.
"""

import json

import pytest

import positions_fixtures as pf
from attempt_fixtures import EAST_DOOR, vault_session
from osrlib.core.classes import detection_chance
from osrlib.core.effects import Condition, grant_condition
from osrlib.core.events import Visibility
from osrlib.core.validation import Rejection
from osrlib.crawl.commands import (
    InspectTreasure,
    ListenAtDoor,
    PickLock,
    RemoveTreasureTrap,
    SetMemberCondition,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.session import GameSession
from osrlib.persistence import save_game

THIEF = "character-0002"
WEAKENED = (Rejection(code="session.command.member_weakened", params={"character": THIEF}),)


def weakened_thief() -> GameSession:
    session = vault_session()
    assert session.execute(SetMemberCondition(character_id=THIEF, condition=Condition.WEAKENED)).accepted
    return session


def refused(session: GameSession, command) -> tuple[Rejection, ...]:
    before = json.dumps(save_game(session), sort_keys=True)
    result = session.execute(command)
    assert json.dumps(save_game(session), sort_keys=True) == before
    return result.rejections


def test_a_weakened_thief_cant_pick_a_lock():
    session = weakened_thief()
    assert refused(session, PickLock(character_id=THIEF, direction=Direction.EAST)) == WEAKENED
    (explored,) = session.view(Visibility.PLAYER).explored
    assert explored.edges[EAST_DOOR].pick_lock_rejections[THIEF] == WEAKENED


def test_a_weakened_thief_cant_inspect_or_remove_a_treasure_trap():
    session = weakened_thief()
    view = session.view(Visibility.PLAYER)
    (explored,) = view.explored
    for handle in view.features_here:
        cache = next(entry for entry in explored.features if entry.id == handle)
        assert refused(session, InspectTreasure(character_id=THIEF, feature_id=handle)) == WEAKENED
        assert cache.inspect_rejections[THIEF] == WEAKENED
        assert refused(session, RemoveTreasureTrap(character_id=THIEF, feature_id=handle)) == WEAKENED
        assert cache.remove_trap_rejections[THIEF] == WEAKENED


def test_a_weakened_thief_listens_at_the_chance_anyone_has():
    session = weakened_thief()
    thief = session.member(THIEF)
    assert detection_chance(thief, thief.definition, "listening") == 1
    result = session.execute(ListenAtDoor(character_id=THIEF, direction=Direction.EAST))
    assert result.accepted
    (rolled,) = [event for event in result.events if event.event_type == "detection_rolled"]
    assert rolled.chance == 1


def test_a_whole_thief_keeps_the_skills():
    session = vault_session()
    thief = session.member(THIEF)
    assert detection_chance(thief, thief.definition, "listening") == thief.definition.thief_skills[0].hear_noise
    (explored,) = session.view(Visibility.PLAYER).explored
    assert explored.edges[EAST_DOOR].pick_lock_rejections[THIEF] != WEAKENED


def test_a_weakened_thief_cant_hide_in_a_battle():
    game = pf.battle(distance=60)
    nim = pf.named(game, "Nim")
    assert nim in game.view(Visibility.PLAYER).encounter.can_hide, "precondition: the thief can hide"
    assert game.execute(SetMemberCondition(character_id=nim, condition=Condition.WEAKENED)).accepted
    assert nim not in game.view(Visibility.PLAYER).encounter.can_hide
    result = pf.round_(game, pf.declare(nim, "hide"))
    assert Rejection(code="session.command.member_weakened", params={"character": nim}) in result.rejections


@pytest.mark.parametrize(
    ("class_id", "kind", "whole"),
    [
        ("dwarf", "listening", 2),
        ("elf", "secret_doors", 2),
        ("dwarf", "room_traps", 2),
        ("dwarf", "construction", 2),
        ("halfling", "listening", 2),
        ("fighter", "construction", 0),
    ],
)
def test_a_weakened_demihuman_searches_at_the_chance_any_class_has(class_id, kind, whole):
    """The demihumans' chances are on their class pages, used by choice in a listen or a search."""
    member = pf.character("Cass", class_id)
    assert detection_chance(member, member.definition, kind) == whole
    grant_condition(member, Condition.WEAKENED, None)
    assert detection_chance(member, member.definition, kind) == (0 if kind == "construction" else 1)


def test_a_referees_weakened_halves_movement_as_the_spell_does():
    game = pf.session(1, roster=(pf.WREN,))
    wren = pf.named(game, "Wren")
    assert next(m for m in game.view(Visibility.PLAYER).party if m.id == wren).movement_rate_feet == 120
    assert game.execute(SetMemberCondition(character_id=wren, condition=Condition.WEAKENED)).accepted
    assert next(m for m in game.view(Visibility.PLAYER).party if m.id == wren).movement_rate_feet == 60


def test_a_weakened_dwarfs_construction_search_makes_no_roll_but_spends_the_attempt_and_the_turn():
    from osrlib.crawl.commands import Search

    game = pf.session(1, roster=(("Dain", "dwarf"),), light=True)
    dain = pf.named(game, "Dain")
    assert game.execute(SetMemberCondition(character_id=dain, condition=Condition.WEAKENED)).accepted
    stream_before = json.dumps(save_game(game)["payload"]["run"]["rng_streams"], sort_keys=True, default=str)
    clock = game.clock.rounds
    result = game.execute(Search(character_id=dain, kind="construction"))
    assert result.accepted, result.rejections
    assert game.clock.rounds > clock
    (rolled,) = [event for event in result.events if event.event_type == "detection_rolled"]
    assert rolled.chance == 0 and not rolled.passed
    streams = save_game(game)["payload"]["run"]["rng_streams"]
    assert json.dumps(streams.get("exploration"), sort_keys=True, default=str) == json.dumps(
        json.loads(stream_before).get("exploration"), sort_keys=True, default=str
    )
    again = game.execute(Search(character_id=dain, kind="construction"))
    assert [rejection.code for rejection in again.rejections] == ["exploration.search.already_tried"]

"""`SpawnMonsters.hit_points`: a spawned creature has the hit points the author states for it (#804)."""

import pytest
from pydantic import ValidationError

from crawl_fixtures import build_adventure, build_party
from osrlib.core.character import party_to_document
from osrlib.core.monsters import MONSTER_SPAWN_STREAM
from osrlib.crawl.commands import EnterDungeon, SpawnMonsters
from osrlib.crawl.session import GameSession
from osrlib.persistence import replay_game


def delving() -> GameSession:
    session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=7)
    session.execute(EnterDungeon(dungeon_id="delve"))
    return session


def test_spawned_monsters_have_the_stated_hit_points_and_roll_none():
    session = delving()
    stream = session.streams.get(MONSTER_SPAWN_STREAM)
    before = stream.export_state()
    result = session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30, hit_points=(40, 3)))
    assert result.accepted
    spawned = list(session.monsters.values())
    assert [(monster.current_hp, monster.max_hp) for monster in spawned] == [(40, 40), (3, 3)]
    assert stream.export_state() == before


def test_a_group_that_joins_an_open_encounter_has_the_stated_hit_points():
    session = delving()
    session.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=30))
    known = set(session.monsters)
    result = session.execute(SpawnMonsters(template_id="orc", count_fixed=1, distance_feet=30, hit_points=(33,)))
    assert result.accepted
    assert [session.monsters[key].max_hp for key in session.monsters if key not in known] == [33]


def test_a_replay_gives_the_same_hit_points():
    session = GameSession.new(build_party(), build_adventure(wandering_chance=0), seed=7)
    starting_party = party_to_document(session.party.members)
    session.execute(EnterDungeon(dungeon_id="delve"))
    session.execute(SpawnMonsters(template_id="goblin", count_fixed=1, distance_feet=30, hit_points=(17,)))
    replayed = replay_game(7, starting_party, session.adventure, session.ruleset, session.command_log)
    assert [monster.max_hp for monster in replayed.monsters.values()] == [17]


@pytest.mark.parametrize(
    "fields",
    [
        {"count_fixed": 2, "hit_points": (40,)},
        {"count_fixed": 1, "hit_points": (4, 4)},
        {"count_dice": "1d4", "hit_points": (4,)},
        {"count_fixed": 1, "hit_points": (0,)},
        {"count_fixed": 1, "hit_points": (1000,)},
    ],
)
def test_hit_points_that_dont_fit_the_count_are_refused(fields):
    with pytest.raises(ValidationError):
        SpawnMonsters(template_id="goblin", distance_feet=30, **fields)

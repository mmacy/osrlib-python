"""B/X wilderness rules, with draw sequences scoped to individual streams."""

from unittest.mock import Mock

import pytest

from osrlib.core.clock import ROUNDS_PER_DAY
from osrlib.core.rng import RngStreams
from osrlib.core.tables import EncounterTableRow, select_encounter_individuals
from osrlib.core.wilderness import (
    HEX_PARTS,
    TERRAIN_RULES,
    TRAVEL_STREAM,
    WILDERNESS_STREAM,
    Terrain,
    TerrainRules,
    crossed_after,
    evasion_chance,
    roll_catch_up,
    roll_encounter_check,
    roll_encounter_distance,
    roll_encounter_hour,
    roll_evasion,
    roll_flight_direction,
    roll_foraging,
    roll_losing_direction,
    roll_wilderness_encounter,
    rounds_to_leave,
)
from osrlib.data import load_encounter_tables

HOUR = ROUNDS_PER_DAY // 24


def test_terrain_costs_and_chances():
    assert set(TERRAIN_RULES) == set(Terrain)
    assert {r.column for r in TERRAIN_RULES.values() if r.walkable} == set(
        load_encounter_tables().wilderness_by_terrain
    )
    assert TERRAIN_RULES[Terrain.BARREN] == TerrainRules(90, 2, 2, "Barren, Hills, Mountains")
    assert TERRAIN_RULES[Terrain.MOUNTAINS] == TerrainRules(120, 2, 3, "Barren, Hills, Mountains")
    assert TERRAIN_RULES[Terrain.FOREST] == TerrainRules(90, 2, 2, "Forest", True)
    assert TERRAIN_RULES[Terrain.DESERT] == TerrainRules(90, 3, 2, "Desert")
    assert not TERRAIN_RULES[Terrain.WATER].walkable


def test_six_miles_per_hex_and_exact_partial_distance():
    assert rounds_to_leave(Terrain.CLEAR, 120) == 2 * HOUR
    assert crossed_after(Terrain.CLEAR, 120, 2 * HOUR) == HEX_PARTS
    assert rounds_to_leave(Terrain.HILLS, 15) == 24 * HOUR
    half = crossed_after(Terrain.MOUNTAINS, 30, 8 * HOUR)
    assert half == HEX_PARTS // 2
    assert rounds_to_leave(Terrain.MOUNTAINS, 30, crossed=half) == 8 * HOUR
    assert rounds_to_leave(Terrain.MOUNTAINS, 30, road=True, crossed=half) == 960
    # 75' on a road takes 768 rounds. A single round already counts exactly.
    step = crossed_after(Terrain.FOREST, 75, 1, road=True)
    assert step * 768 == HEX_PARTS
    assert rounds_to_leave(Terrain.FOREST, 75, crossed=step) == 1726
    assert crossed_after(Terrain.FOREST, 75, 1725, crossed=step) < HEX_PARTS
    assert crossed_after(Terrain.FOREST, 75, 1726, crossed=step) == HEX_PARTS


def test_refuse_impossible_march():
    with pytest.raises(ValueError):
        rounds_to_leave(Terrain.WATER, 120, road=True)
    with pytest.raises(ValueError):
        rounds_to_leave(Terrain.HILLS, 0)
    with pytest.raises(ValueError):
        crossed_after(Terrain.CLEAR, 120, 2 * HOUR + 1)
    with pytest.raises(ValueError):
        rounds_to_leave(Terrain.CLEAR, 120, crossed=HEX_PARTS)


def test_evasion_sizes_speed_woodland_and_minimum():
    assert evasion_chance(Terrain.CLEAR, fleeing=4, pursuers=3, fleeing_rate=60, pursuit_rate=60) == 70
    assert evasion_chance(Terrain.CLEAR, fleeing=5, pursuers=3, fleeing_rate=60, pursuit_rate=60) == 35
    assert evasion_chance(Terrain.FOREST, fleeing=12, pursuers=8, fleeing_rate=120, pursuit_rate=60) == 100
    assert evasion_chance(Terrain.SWAMP, fleeing=13, pursuers=16, fleeing_rate=120, pursuit_rate=60) == 60
    assert evasion_chance(Terrain.CLEAR, fleeing=25, pursuers=10, fleeing_rate=30, pursuit_rate=90) == 5
    assert evasion_chance(Terrain.JUNGLE, fleeing=25, pursuers=10, fleeing_rate=30, pursuit_rate=60) == 10


def test_surprise_precedes_modifiers_except_when_mutual():
    sizes = dict(fleeing=4, pursuers=1, fleeing_rate=120, pursuit_rate=60)
    assert evasion_chance(Terrain.CLEAR, **sizes, fleeing_surprised=True) == 0
    assert evasion_chance(Terrain.JUNGLE, **sizes, fleeing_surprised=True) == 10
    assert evasion_chance(Terrain.CLEAR, **sizes, pursuers_surprised=True) == 100
    assert evasion_chance(Terrain.CLEAR, **sizes, fleeing_surprised=True, pursuers_surprised=True) == 75


def test_travel_stream():
    stream = RngStreams(42).get(TRAVEL_STREAM)
    assert roll_losing_direction(Terrain.JUNGLE, stream) == (1, -1)
    assert roll_foraging(stream) == (5, 0)
    assert stream.next_uint64() == 15656936632516047079
    assert roll_foraging(Mock(randbelow=Mock(side_effect=[0, 5]))) == (1, 6)


def test_wilderness_stream():
    stream = RngStreams(42).get(WILDERNESS_STREAM)
    assert roll_encounter_hour(stream) == 4
    assert roll_encounter_check(3, stream) == (3, True)
    assert roll_encounter_distance(surprised=False, stream=stream) == 450
    assert roll_encounter_distance(surprised=True, stream=stream) == 90
    assert roll_evasion(50, stream) == (95, False)
    assert roll_catch_up(fleeing_rate=30, pursuit_rate=60, stream=stream) == (2, False)
    assert roll_flight_direction(stream) == 5
    row = roll_wilderness_encounter(Terrain.FOREST, stream)
    assert isinstance(row, EncounterTableRow)
    assert (row.roll, row.name, row.entry.monster_ids, row.count_dice) == (8, "Robber Fly", ("robber_fly",), "2d6")
    assert stream.next_uint64() == 11695356376174960654


def test_no_draw_for_automatic_results_or_invalid_arguments():
    stream = RngStreams(2).get(WILDERNESS_STREAM)
    before = stream.export_state()
    assert roll_losing_direction(Terrain.SETTLED, stream) == (None, 0)
    assert roll_encounter_check(0, stream) == (None, False)
    assert roll_catch_up(fleeing_rate=60, pursuit_rate=60, stream=stream) == (None, False)
    assert roll_evasion(100, stream) == (None, True)
    assert roll_evasion(0, stream) == (None, False)
    with pytest.raises(ValueError):
        roll_wilderness_encounter(Terrain.WATER, stream)
    with pytest.raises(ValueError):
        roll_losing_direction("unknown", stream)
    with pytest.raises(ValueError):
        roll_encounter_distance(surprised=1, stream=stream)
    with pytest.raises(ValueError):
        roll_encounter_check(7, stream)
    with pytest.raises(ValueError):
        roll_catch_up(fleeing_rate=-1, pursuit_rate=60, stream=stream)
    with pytest.raises(ValueError):
        roll_evasion(True, stream)
    with pytest.raises(ValueError):
        roll_foraging(None)
    assert stream.export_state() == before


def test_one_variant_per_group_and_its_own_count():
    stream = Mock(randbelow=Mock(side_effect=[0, 5, 1, 2, 11, 1]))
    herd = roll_wilderness_encounter(Terrain.GRASSLAND, stream)
    assert herd.count_dice == "3d10"
    assert select_encounter_individuals(herd.entry, 3, stream) == ["medium_herd_animal"] * 3
    frost = roll_wilderness_encounter(Terrain.GRASSLAND, stream)
    assert frost.entry.monster_ids == ("frost_salamander",)
    assert frost.count_dice == "1d3"

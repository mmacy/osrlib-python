"""The hex map of a setting: addresses, directions, distances, and what is around a hex."""

import pytest
from pydantic import ValidationError

from osrlib.core.wilderness import Terrain
from osrlib.crawl.region import (
    MAX_ROUTE_HEXES,
    MAX_ROUTES,
    MAX_ZONES,
    HexDirection,
    HexSpec,
    RegionSpec,
    RouteSpec,
    ZoneSpec,
    hex_address,
    hex_distance,
    parse_address,
)

N, NE, SE, S, SW, NW = HexDirection

# Four columns and three rows. The odd columns, 1 and 3, sit half a hex higher than the even ones, 2 and 4.
ROAD = RouteSpec(kind="road", path=("0101", "0201", "0302", "0402"))
RIVER = RouteSpec(kind="river", path=("0301", "0302", "0303"))
REGION = RegionSpec(
    rows=("PFHP", "PFWP", "PFHP"),
    legend={"P": "clear", "F": "forest", "H": "hills", "W": "water"},
    routes=(ROAD, RIVER),
)


def test_an_address_is_the_column_and_then_the_row():
    assert hex_address(3, 4) == "0304"
    assert parse_address("0304") == (3, 4)
    assert parse_address(hex_address(99, 1)) == (99, 1)
    for column, row in ((0, 1), (1, 100), (True, 1), ("1", 1)):
        with pytest.raises(ValueError, match="must be"):
            hex_address(column, row)
    for text in ("0001", "0100", "304", "03045", "0304\n", "٠٣٠٤", 304, None):
        with pytest.raises(ValueError, match="four digits"):
            parse_address(text)


@pytest.mark.parametrize(
    ("address", "around"),
    [
        # An odd column: both diagonals to the north reach the row above.
        ("0302", {N: "0301", NE: "0401", SE: "0402", S: "0303", SW: "0202", NW: "0201"}),
        # An even one: both diagonals to the south reach the row below.
        ("0202", {N: "0201", NE: "0302", SE: "0303", S: "0203", SW: "0103", NW: "0102"}),
        # The corners.
        ("0101", {N: None, NE: None, SE: "0201", S: "0102", SW: None, NW: None}),
        ("0401", {N: None, NE: None, SE: None, S: "0402", SW: "0302", NW: "0301"}),
        ("0103", {N: "0102", NE: "0202", SE: "0203", S: None, SW: None, NW: None}),
        ("0403", {N: "0402", NE: None, SE: None, S: None, SW: None, NW: "0303"}),
    ],
)
def test_the_neighbours_of_a_hex(address, around):
    assert {way: REGION.neighbour(address, way) for way in HexDirection} == around
    for way, neighbour in around.items():
        if neighbour is not None:
            assert REGION.neighbour(neighbour, way.turned(3)) == address
            assert hex_distance(address, neighbour) == 1


def test_the_distance_between_two_hexes():
    distances = {
        ("0302", "0302"): 0,
        ("0101", "0401"): 3,
        ("0101", "0403"): 4,
        ("0103", "0401"): 3,
        ("0201", "0203"): 2,
        ("0101", "0301"): 2,
        ("0101", "9999"): 147,
    }
    assert {pair: hex_distance(*pair) for pair in distances} == distances
    assert {pair: hex_distance(*reversed(pair)) for pair in distances} == distances


def test_what_is_on_the_map():
    assert (REGION.width, REGION.height) == (4, 3)
    assert [REGION.in_bounds(address) for address in ("0403", "0501", "0104")] == [True, False, False]
    assert REGION.terrain("0302") is Terrain.WATER
    for ask in (REGION.terrain, REGION.routes_from, lambda address: REGION.neighbour(address, N)):
        with pytest.raises(ValueError, match="off the map"):
            ask("0501")


def test_the_routes_out_of_a_hex():
    assert REGION.routes_from("0302") == ((ROAD, NW), (ROAD, SE), (RIVER, N), (RIVER, S))
    assert REGION.routes_from("0101") == ((ROAD, SE),)
    assert REGION.routes_from("0203") == ()


def test_a_direction_turns_in_steps_of_60_degrees():
    assert [N.turned(steps) for steps in (0, 1, -1, 3, 7, -8)] == [N, NE, NW, S, NE, SW]
    with pytest.raises(ValueError, match="must be an integer"):
        N.turned(0.5)


def test_the_open_way_nearest_to_where_the_party_strays():
    # The way is open, so the party takes it.
    assert REGION.open_way("0202", N, NE) is N
    # Northeast is water. North and southeast are as near, and north is nearer to northwest, southeast to south.
    assert REGION.open_way("0202", NE, NW) is N
    assert REGION.open_way("0202", NE, S) is SE
    # With nothing to choose by, the party turns clockwise.
    assert REGION.open_way("0202", NE) is SE
    # In a corner, south is off the map, and so are the ways beside it.
    assert REGION.open_way("0403", S, SE) is NW
    # An island has no way off it.
    assert RegionSpec(rows=("WPW",), legend={"P": "clear", "W": "water"}).open_way("0201", N) is None


@pytest.mark.parametrize(
    ("fields", "problem"),
    [
        ({"rows": ()}, "at least 1 item"),
        ({"rows": ("P" * 100,)}, "at most 99 characters"),
        ({"rows": ("P",) * 100}, "at most 99 items"),
        ({"rows": ("PP", "P", "PPP")}, "every row needs the 2 hexes of row 1, unlike row 2, 3"),
        ({"rows": ("PQ",)}, "the legend has no terrain for 'Q'"),
        ({"legend": {"P": "lava"}}, "Input should be 'clear'"),
        ({"legend": {"P": "clear", "PP": "clear"}}, "at most 1 character"),
        ({"charted": ("0100",)}, "should match pattern"),
        ({"charted": "some"}, "Input should be 'all'"),
        ({"routes": (RouteSpec.model_construct(kind="road", path=("0101",)).model_dump(),)}, "at least 2 items"),
    ],
)
def test_a_map_with_no_shape_is_refused(fields, problem):
    with pytest.raises(ValidationError, match=problem):
        RegionSpec.model_validate({"rows": ("PP",), "legend": {"P": "clear"}, **fields})


def test_a_map_has_a_limit_on_its_routes_and_zones():
    """Each is refused by its count, before anything reads the entries, which are no routes and no zones here."""
    long = {"path": ["0101"] * (MAX_ROUTE_HEXES // 2 + 1)}
    for fields, problem in (
        ({"routes": [{}] * (MAX_ROUTES + 1)}, "at most 1000 routes, got 1001"),
        ({"zones": [{}] * (MAX_ZONES + 1)}, "at most 9801 zones, got 9802"),
        ({"routes": [long, long]}, "at most 29403 hexes together, got 29404"),
    ):
        with pytest.raises(ValidationError, match=problem) as refused:
            RegionSpec.model_validate({"rows": ["PP"], "legend": {"P": "clear"}, **fields})
        assert refused.value.error_count() == 1


def test_a_place_has_a_name_that_players_can_see():
    with pytest.raises(ValidationError, match="a place's name can't be blank"):
        HexSpec(at="0101", name=" \t")


def test_a_zone_replaces_something():
    with pytest.raises(ValidationError, match="a chance_in_six, a table, or both"):
        ZoneSpec(id="quiet", hexes=("0101",))
    assert ZoneSpec(id="quiet", hexes=("0101",), chance_in_six=0).chance_in_six == 0

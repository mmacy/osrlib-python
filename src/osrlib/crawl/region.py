r"""The hex map of a setting, and the geometry of its hexes.

A [`RegionSpec`][osrlib.crawl.region.RegionSpec] is a map of hexes that are 6 miles across. You draw its terrain as rows
of letters with a legend, and everything else on it names a hex by its address: four digits, the column and then the
row, such as `"0304"` for column 3 and row 4. Put the region in a [`Setting`][osrlib.crawl.adventure.Setting], which
adds the towns.

Columns run north to south, and an even column sits half a hex lower than the odd ones beside it. So each hex has six
neighbours, in the six [`HexDirection`][osrlib.crawl.region.HexDirection]s:

```text
 ____      ____
/0101\____/0301\
\____/0201\____/
/0102\____/0302\
\____/0202\____/
     \____/
```

The members:

- [`RegionSpec`][osrlib.crawl.region.RegionSpec]: the map, and what there is to ask about one of its hexes.
- [`RouteSpec`][osrlib.crawl.region.RouteSpec]: a road, a trail, or a river.
- [`HexSpec`][osrlib.crawl.region.HexSpec]: a named place on the map.
- [`ZoneSpec`][osrlib.crawl.region.ZoneSpec]: a group of hexes with encounters of its own.
- [`HexDirection`][osrlib.crawl.region.HexDirection]: the way from one hex to the next.
- [`HexAddress`][osrlib.crawl.region.HexAddress]: the type of a field with an address.
- [`hex_address`][osrlib.crawl.region.hex_address] and [`parse_address`][osrlib.crawl.region.parse_address]: write an
  address from a column and a row, and read one.
- [`hex_distance`][osrlib.crawl.region.hex_distance]: the distance between two hexes.
"""

import re
from collections.abc import Mapping
from functools import cached_property
from itertools import pairwise
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StrictInt, model_validator

from osrlib.core._arguments import _require_int
from osrlib.core._descriptions import _StrEnum
from osrlib.core.frozen import FrozenMap, _Model
from osrlib.core.wilderness import TERRAIN_RULES, Terrain
from osrlib.crawl.dungeon import WanderingTable

__all__ = [
    "MAX_ROUTES",
    "MAX_ROUTE_HEXES",
    "MAX_ZONES",
    "HexAddress",
    "HexDirection",
    "HexSpec",
    "RegionSpec",
    "RouteSpec",
    "ZoneSpec",
    "hex_address",
    "hex_distance",
    "parse_address",
]

MAX_ROUTES = 1_000
"""The most routes a map may have: 1,000."""

MAX_ROUTE_HEXES = 29_403
"""The most hexes that all the routes of a map may have together: 29,403.

That's a road, a trail, and a river through every hex of the largest map. A hex counts once for each time a route names
it."""

MAX_ZONES = 9_801
"""The most zones a map may have: 9,801, one for each hex of the largest map."""

HexAddress = Annotated[str, Field(pattern=r"^(0[1-9]|[1-9][0-9]){2}$")]
"""The address of a hex: four digits, the column and then the row, each from `01` to `99`, such as `"0304"`.

Annotate a field with it, and pydantic refuses any other string."""

_ADDRESS = re.compile(r"(0[1-9]|[1-9][0-9])(0[1-9]|[1-9][0-9])")


class HexDirection(_StrEnum):
    """The six ways from a hex to its neighbours, in clockwise order from north."""

    NORTH = "north"
    """To the next row up in the same column."""
    NORTHEAST = "northeast"
    """To the higher of the two neighbours in the next column."""
    SOUTHEAST = "southeast"
    """To the lower of the two neighbours in the next column."""
    SOUTH = "south"
    """To the next row down in the same column."""
    SOUTHWEST = "southwest"
    """To the lower of the two neighbours in the column before."""
    NORTHWEST = "northwest"
    """To the higher of the two neighbours in the column before."""

    def turned(self, steps: int) -> HexDirection:
        """Return the direction after a turn of 60° for each step, clockwise, or counterclockwise for a negative number.

        Args:
            steps: How many times to turn by 60°.

        Returns:
            The new direction.

        Raises:
            ValueError: If `steps` isn't a whole number.

        Examples:
            ```python
            from osrlib.crawl.region import HexDirection

            print(HexDirection.NORTH.turned(1).value, HexDirection.NORTH.turned(-1).value)
            # northeast northwest
            ```
        """
        _require_int("steps", steps)
        return _CLOCKWISE[(_CLOCKWISE.index(self) + steps) % 6]


_CLOCKWISE = tuple(HexDirection)

# On these axes a step in one direction adds the same two numbers from every hex. `_axes` reads an address onto them.
_STEPS: Mapping[HexDirection, tuple[int, int]] = {
    HexDirection.NORTH: (0, -1),
    HexDirection.NORTHEAST: (1, -1),
    HexDirection.SOUTHEAST: (1, 0),
    HexDirection.SOUTH: (0, 1),
    HexDirection.SOUTHWEST: (-1, 1),
    HexDirection.NORTHWEST: (-1, 0),
}
_DIRECTIONS: Mapping[tuple[int, int], HexDirection] = {step: direction for direction, step in _STEPS.items()}


def hex_address(column: int, row: int) -> str:
    """Return the address of the hex in a column and a row, such as `"0304"` for column 3 and row 4.

    Args:
        column: The column, from 1 at the west edge of the map to 99.
        row: The row, from 1 at the north edge of the map to 99.

    Returns:
        The address.

    Raises:
        ValueError: If `column` or `row` isn't a whole number from 1 to 99.
    """
    _require_int("column", column, 1, 99)
    _require_int("row", row, 1, 99)
    return f"{column:02}{row:02}"


def parse_address(address: str) -> tuple[int, int]:
    """Return the column and the row of an address, such as `(3, 4)` for `"0304"`.

    Args:
        address: The address.

    Returns:
        The column and the row, each from 1 to 99. They can be off a map.

    Raises:
        ValueError: If `address` isn't the address of a hex.
    """
    match = _ADDRESS.fullmatch(address) if isinstance(address, str) else None
    if match is None:
        raise ValueError(f"a hex address is four digits, the column and the row from 01 to 99, got {address!r}")
    return int(match[1]), int(match[2])


def hex_distance(start: str, end: str) -> int:
    """Return the distance between two hexes: the fewest steps from one to the other, whatever the terrain.

    Args:
        start: The address of one hex.
        end: The address of the other.

    Returns:
        The number of steps, which is 1 for neighbours and 0 for one hex.

    Raises:
        ValueError: If `start` or `end` isn't the address of a hex.

    Examples:
        ```python
        from osrlib.crawl.region import hex_distance

        print(hex_distance("0101", "0201"), hex_distance("0101", "0302"))
        # 1 2
        ```
    """
    across, down = _offset(start, end)
    return max(abs(across), abs(down), abs(across + down))


def _axes(address: str) -> tuple[int, int]:
    """Return the column, and the row less the half steps that the columns before this one add."""
    column, row = parse_address(address)
    return column, row - (column - 1) // 2


def _offset(start: str, end: str) -> tuple[int, int]:
    (from_across, from_down), (to_across, to_down) = _axes(start), _axes(end)
    return to_across - from_across, to_down - from_down


class RouteSpec(_Model):
    """A road, a trail, or a river, which runs from hex to neighbouring hex.

    A party that follows a route of any kind can't lose its way. Only a road is faster to travel.

    Examples:
        ```python
        from osrlib.crawl.region import RouteSpec

        river = RouteSpec(kind="river", name="The Ash", path=("0301", "0302", "0303"))
        print(river.kind, len(river.path))
        # river 3
        ```
    """

    model_config = ConfigDict(frozen=True)

    kind: Literal["road", "trail", "river"]
    """What the route is."""
    name: str = ""
    """What the players call it, such as `"The King's Road"`, or an empty string, the default, for no name."""
    path: tuple[HexAddress, ...] = Field(min_length=2)
    """The hexes it runs through, in order. Each one is a neighbour of the one before it, on dry land. The party can
    follow the route in either direction."""


class HexSpec(_Model):
    """A named place on the map, with what the players and the referee read about it."""

    model_config = ConfigDict(frozen=True)

    at: HexAddress
    """The hex the place is in. A hex has at most one place."""
    name: str = Field(min_length=1)
    """What the players call the place."""
    description: str = ""
    """What the players read about the place, or an empty string, the default, for nothing."""
    referee_notes: str = ""
    """What the referee reads about the place, and the players never do."""
    landmark_range: StrictInt | None = Field(default=None, ge=0, le=99)
    """The greatest distance in hexes from which everyone recognizes the place, such as 2 for a lone mountain, or 0 for
    a place that everyone recognizes on its own hex. `None`, the default, is a place that isn't a landmark."""


class ZoneSpec(_Model):
    """A group of hexes that replaces the chance of an encounter, the table of what the party meets, or both.

    Raises:
        ValueError: If the zone has neither a `chance_in_six` nor a `table`.
    """

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    """The zone's id, unique in the region."""
    hexes: tuple[HexAddress, ...] = Field(min_length=1)
    """The hexes of the zone. They don't have to touch. A hex is in at most one zone."""
    chance_in_six: StrictInt | None = Field(default=None, ge=0, le=6)
    """The chance of an encounter in six, or `None`, the default, for the chance of each hex's terrain. With 0, the
    party meets nobody."""
    table: WanderingTable | None = None
    """The table of what the party meets, as for [`WanderingSpec.table`][osrlib.crawl.dungeon.WanderingSpec.table] on a
    dungeon level, or `None`, the default, for the table of each hex's terrain."""

    @model_validator(mode="after")
    def _replaces_something(self) -> ZoneSpec:
        if self.chance_in_six is None and self.table is None:
            raise ValueError("a zone needs a chance_in_six, a table, or both")
        return self


class RegionSpec(_Model):
    """A map of hexes, 6 miles across each: the terrain, and the routes, the places, and the zones on it.

    Its methods answer questions about one hex. Each takes an address and raises `ValueError` for a string that isn't
    one, and for a hex off the map where the answer would mean nothing.

    Raises:
        ValueError: If the rows don't all have the same width, one has a letter that isn't in the `legend`, or there are
            too many routes, zones, or hexes in the routes.

    Examples:
        ```python
        from osrlib.crawl.region import HexDirection, RegionSpec, RouteSpec

        region = RegionSpec(
            rows=("FFH", "FPP", "PPW"),
            legend={"F": "forest", "P": "clear", "H": "hills", "W": "water"},
            routes=(RouteSpec(kind="road", path=("0103", "0202", "0302")),),
        )
        print(region.width, region.height, region.terrain("0301").value)
        # 3 3 hills
        print(region.neighbour("0202", HexDirection.SOUTHEAST))
        # 0303
        print([(route.kind, way.value) for route, way in region.routes_from("0202")])
        # [('road', 'southwest'), ('road', 'northeast')]
        ```
    """

    model_config = ConfigDict(frozen=True)

    rows: tuple[Annotated[str, Field(min_length=1, max_length=99)], ...] = Field(min_length=1, max_length=99)
    """The terrain, one string for each row from north to south, and one letter in it for each column from west to east.
    A map has at most 99 rows and 99 columns, and every row has the same width."""
    legend: Annotated[Mapping[Annotated[str, Field(min_length=1, max_length=1)], Terrain], FrozenMap]
    """The [`Terrain`][osrlib.core.wilderness.Terrain] of each letter in the `rows`, such as `{"F": "forest"}`. A letter
    can be any one character. Two letters can have the same terrain, to tell one forest from another, and a letter that
    no row has does no harm, so several maps can share a legend."""
    routes: tuple[RouteSpec, ...] = Field(default=(), max_length=MAX_ROUTES)
    """The roads, the trails, and the rivers, at most [`MAX_ROUTES`][osrlib.crawl.region.MAX_ROUTES] of them, with at
    most [`MAX_ROUTE_HEXES`][osrlib.crawl.region.MAX_ROUTE_HEXES] hexes in all their paths together."""
    places: tuple[HexSpec, ...] = ()
    """The named places."""
    zones: tuple[ZoneSpec, ...] = Field(default=(), max_length=MAX_ZONES)
    """The groups of hexes with encounters of their own, at most [`MAX_ZONES`][osrlib.crawl.region.MAX_ZONES]."""
    charted: tuple[HexAddress, ...] | Literal["all"] = ()
    """The hexes on the players' map when play starts, or `"all"` for every hex. The default is none."""

    @model_validator(mode="before")
    @classmethod
    def _few_enough_routes_and_zones(cls, data: object) -> object:
        """Count what a document has before anything builds a model for each of them."""
        if not isinstance(data, Mapping):
            return data
        counts = {name: len(data[name]) for name in ("routes", "zones") if isinstance(data.get(name), list | tuple)}
        for name, most in (("routes", MAX_ROUTES), ("zones", MAX_ZONES)):
            if counts.get(name, 0) > most:
                raise ValueError(f"a map has at most {most} {name}, got {counts[name]}")
        routes = data["routes"] if "routes" in counts else ()
        paths = [route.get("path") if isinstance(route, Mapping) else getattr(route, "path", None) for route in routes]
        hexes = sum(len(path) for path in paths if isinstance(path, list | tuple))
        if hexes > MAX_ROUTE_HEXES:
            raise ValueError(f"the routes of a map have at most {MAX_ROUTE_HEXES} hexes together, got {hexes}")
        return data

    @model_validator(mode="after")
    def _every_hex_has_a_terrain(self) -> RegionSpec:
        problems = []
        if uneven := [str(row) for row, letters in enumerate(self.rows, 1) if len(letters) != self.width]:
            problems.append(f"every row needs the {self.width} hexes of row 1, unlike row {', '.join(uneven)}")
        if unknown := sorted(set("".join(self.rows)) - self.legend.keys()):
            problems.append(f"the legend has no terrain for {', '.join(map(repr, unknown))}")
        if problems:
            raise ValueError("; ".join(problems))
        return self

    @property
    def width(self) -> int:
        """The number of columns."""
        return len(self.rows[0])

    @property
    def height(self) -> int:
        """The number of rows."""
        return len(self.rows)

    def in_bounds(self, address: str) -> bool:
        """Return whether a hex is on the map.

        Args:
            address: The hex's address.

        Raises:
            ValueError: If `address` isn't the address of a hex.
        """
        column, row = parse_address(address)
        return column <= self.width and row <= self.height

    def terrain(self, address: str) -> Terrain:
        """Return the terrain of a hex.

        Args:
            address: The hex's address.

        Raises:
            ValueError: If the hex isn't on the map.
        """
        self._require_hex(address)
        column, row = parse_address(address)
        return self.legend[self.rows[row - 1][column - 1]]

    def neighbour(self, address: str, direction: HexDirection) -> str | None:
        """Return the address of the next hex in a direction, or `None` at the edge of the map.

        Args:
            address: The hex to start from.
            direction: The way to the neighbour.

        Raises:
            ValueError: If the hex isn't on the map, or `direction` isn't a direction.
        """
        self._require_hex(address)
        across, down = _axes(address)
        step_across, step_down = _STEPS[HexDirection(direction)]
        column = across + step_across
        row = down + step_down + (column - 1) // 2
        return hex_address(column, row) if 1 <= column <= self.width and 1 <= row <= self.height else None

    def routes_from(self, address: str) -> tuple[tuple[RouteSpec, HexDirection], ...]:
        """Return each route that leads out of a hex, with the way it leads.

        A route that runs through the hex is there twice, once for each way.

        Args:
            address: The hex's address.

        Returns:
            The routes in the order of `routes`, and each one's ways in the order of its `path`.

        Raises:
            ValueError: If the hex isn't on the map.
        """
        self._require_hex(address)
        return self._ways.get(address, ())

    @cached_property
    def _ways(self) -> dict[str, tuple[tuple[RouteSpec, HexDirection], ...]]:
        """The answers of `routes_from`, collected once, because a view asks for every hex the players know."""
        ways: dict[str, dict[tuple[int, HexDirection], RouteSpec]] = {}
        for index, route in enumerate(self.routes):
            for one, other in pairwise(route.path):
                for start, end in ((one, other), (other, one)):
                    # Hexes that aren't neighbours have no way between them. `validate_setting` reports them.
                    if way := _DIRECTIONS.get(_offset(start, end)):
                        ways.setdefault(start, {})[index, way] = route
        return {address: tuple((route, way) for (_, way), route in found.items()) for address, found in ways.items()}

    def open_way(
        self, address: str, direction: HexDirection, intended: HexDirection | None = None
    ) -> HexDirection | None:
        """Return the open direction nearest to the one given, for a party on foot that can't choose its way.

        A direction is open if it leads to a hex of the map that isn't water. If the direction given isn't open, the
        party turns aside as little as it can. When it could turn as little to either side, it takes the side nearer to
        the direction it `intended`, or turns clockwise if that doesn't settle it.

        Args:
            address: The hex the party is in.
            direction: The way it's going.
            intended: The way it means to go, when that's another.

        Returns:
            The direction to take, or `None` when no direction is open.

        Raises:
            ValueError: If the hex isn't on the map, or `direction` or `intended` isn't a direction.

        Examples:
            ```python
            from osrlib.crawl.region import HexDirection, RegionSpec

            region = RegionSpec(rows=("PPP", "PPP"), legend={"P": "clear"})
            # The party means to go south from the bottom row, and it's straying to the southeast.
            print(region.open_way("0202", HexDirection.SOUTHEAST, HexDirection.SOUTH).value)
            # northeast
            ```
        """
        heading = HexDirection(direction)
        aim = heading if intended is None else HexDirection(intended)
        turns = sorted((0, 1, -1, 2, -2, 3), key=lambda turn: (abs(turn), _turns(heading.turned(turn), aim)))
        for turn in turns:
            way = heading.turned(turn)
            onward = self.neighbour(address, way)
            if onward is not None and TERRAIN_RULES[self.terrain(onward)].walkable:
                return way
        return None

    def _require_hex(self, address: str) -> None:
        if not self.in_bounds(address):
            raise ValueError(f"hex {address} is off the map, which has {self.width} columns and {self.height} rows")


def _turns(one: HexDirection, other: HexDirection) -> int:
    """Return how many steps of 60° there are between two directions, from 0 to 3."""
    around = (_CLOCKWISE.index(one) - _CLOCKWISE.index(other)) % 6
    return min(around, 6 - around)

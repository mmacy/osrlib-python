r"""Draw a map of six-mile hexes and find distances, neighbours, and routes.

Build a [`RegionSpec`][osrlib.crawl.region.RegionSpec] from rows of letters and a terrain legend. Add towns and monsters
by putting the map in a [`Setting`][osrlib.crawl.adventure.Setting].

Each [`HexAddress`][osrlib.crawl.region.HexAddress] has four digits. Read the column first, then the row, starting at
`"0101"` in the northwest. Even columns sit half a hex lower than odd columns. From `"0201"`, the hex to the northeast
is `"0301"` and the one to the southeast is `"0302"`.

```text
 ____      ____
/0101\____/0301\
\____/0201\____/
/0102\____/0302\
\____/0202\____/
     \____/
```

Use [`RouteSpec`][osrlib.crawl.region.RouteSpec] for a road, trail, or river, [`HexSpec`][osrlib.crawl.region.HexSpec]
for a named place, and [`ZoneSpec`][osrlib.crawl.region.ZoneSpec] to change encounters in part of the region.

```python
from osrlib.crawl.region import HexDirection, RegionSpec, hex_distance

region = RegionSpec(rows=("FFF", "HPP"), legend={"F": "forest", "H": "hills", "P": "clear"})
next_hex = region.neighbour("0201", HexDirection.SOUTHEAST)
assert next_hex is not None
print(next_hex, region.terrain(next_hex).value, hex_distance("0101", next_hex))
# 0302 clear 2
```
"""

import re
from collections.abc import Mapping
from functools import cached_property
from itertools import pairwise
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StrictInt, field_validator, model_validator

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
"""A region can contain up to 1,000 roads, trails, and rivers combined."""

MAX_ROUTE_HEXES = 29_403
"""A region can contain up to 29,403 addresses across all route paths.

Count each occurrence, including repeated visits to a hex and intersections shared by several routes."""

MAX_ZONES = 9_801
"""A region can have up to 9,801 encounter zones, one per hex on a 99 by 99 map."""

HexAddress = Annotated[str, Field(pattern=r"^(0[1-9]|[1-9][0-9]){2}$")]
"""A four-digit string with the column first and the row second, each from `01` to `99`.

Use this annotation on a Pydantic field to check the format. For example, `"0304"` means column 3, row 4.
Use [`RegionSpec.in_bounds`][osrlib.crawl.region.RegionSpec.in_bounds] to check a particular map."""

_ADDRESS = re.compile(r"(0[1-9]|[1-9][0-9])(0[1-9]|[1-9][0-9])")


class HexDirection(_StrEnum):
    """The six ways from a flat-topped hex to its neighbours, clockwise from north.

    Columns start at 01 in the west. Even columns sit half a hex lower than odd columns.
    """

    NORTH = "north"
    """To the next row up in the same column."""
    NORTHEAST = "northeast"
    """To the upper neighbour in the column to the east."""
    SOUTHEAST = "southeast"
    """To the lower neighbour in the column to the east."""
    SOUTH = "south"
    """To the next row down in the same column."""
    SOUTHWEST = "southwest"
    """To the lower neighbour in the column to the west."""
    NORTHWEST = "northwest"
    """To the upper neighbour in the column to the west."""

    def turned(self, steps: int) -> HexDirection:
        """Turn clockwise in steps of 60° and return the new direction.

        Args:
            steps: Number of steps. Use a negative integer to turn counterclockwise.

        Returns:
            The new direction.

        Raises:
            ValueError: If `steps` isn't an integer or is a boolean.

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

# In axial coordinates, each direction has the same offset in odd and even columns.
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
        A four-digit string. Use [`parse_address`][osrlib.crawl.region.parse_address] for the inverse.

    Raises:
        ValueError: If either coordinate is a boolean or isn't an integer from 1 to 99.

    Examples:
        ```python
        from osrlib.crawl.region import hex_address

        print([hex_address(column, 2) for column in range(1, 4)])
        # ['0102', '0202', '0302']
        ```
    """
    _require_int("column", column, 1, 99)
    _require_int("row", row, 1, 99)
    return f"{column:02}{row:02}"


def parse_address(address: str) -> tuple[int, int]:
    """Return the column and the row of an address, such as `(3, 4)` for `"0304"`.

    Args:
        address: Four digits as returned by [`hex_address`][osrlib.crawl.region.hex_address].

    Returns:
        The column and row, each from 1 to 99, regardless of the size of any particular map.

    Raises:
        ValueError: If the string lacks four ASCII digits or either coordinate is `00`.

    Examples:
        ```python
        from osrlib.crawl.region import parse_address

        column, row = parse_address("0304")
        print(row - 1, column - 1)  # Index the row first in a grid of strings.
        # 3 2
        ```
    """
    match = _ADDRESS.fullmatch(address) if isinstance(address, str) else None
    if match is None:
        raise ValueError(f"a hex address is four digits, the column and the row from 01 to 99, got {address!r}")
    return int(match[1]), int(match[2])


def hex_distance(start: str, end: str) -> int:
    """Return the fewest steps between two hexes, ignoring terrain and map boundaries.

    Args:
        start: A [`HexAddress`][osrlib.crawl.region.HexAddress] such as `"0101"`.
        end: The address of the other.

    Returns:
        The distance in hexes. Neighbours are one step apart. Identical addresses give zero.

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
    """Convert staggered columns to axial coordinates for distance and direction calculations."""
    column, row = parse_address(address)
    return column, row - (column - 1) // 2


def _offset(start: str, end: str) -> tuple[int, int]:
    (from_across, from_down), (to_across, to_down) = _axes(start), _axes(end)
    return to_across - from_across, to_down - from_down


class RouteSpec(_Model):
    """A road, trail, or river that the party can follow in either direction.

    Add the route to [`RegionSpec.routes`][osrlib.crawl.region.RegionSpec.routes].
    [`validate_setting`][osrlib.crawl.adventure.validate_setting] checks each step for adjacency, bounds, and dry land.

    Raises:
        ValueError: If the kind is unknown, an address is malformed, or the path has fewer than two addresses.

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
    """Use `"road"`, `"trail"`, or `"river"`. All three mark a way to follow without getting lost. Only roads increase
    travel speed."""
    name: str = ""
    """Name to show players, up to 200 characters. Leave it empty for an unnamed route."""
    path: tuple[HexAddress, ...] = Field(min_length=2)
    """List at least two [`HexAddress`][osrlib.crawl.region.HexAddress] strings in travel order. Each successive pair
    must be neighbours on dry land. For a river, trace the hexes along its banks. Routes can cross or share hexes."""


class HexSpec(_Model):
    """A named place to add to [`RegionSpec.places`][osrlib.crawl.region.RegionSpec.places].

    Set `landmark_range` for a place that helps travellers get their bearings.

    Raises:
        ValueError: If the name is blank, the address is malformed, or a range is outside 0 to 99 or isn't an integer.

    Examples:
        ```python
        from osrlib.crawl.region import HexSpec, hex_distance

        tor = HexSpec(at="0401", name="Crow Tor", landmark_range=2)
        assert tor.landmark_range is not None
        print(hex_distance("0303", tor.at) <= tor.landmark_range)
        # True
        ```
    """

    model_config = ConfigDict(frozen=True)

    at: HexAddress
    """The place's [`HexAddress`][osrlib.crawl.region.HexAddress] on the map. Only one place can occupy a hex, but it
    can share the hex with a town or a dungeon entrance."""
    name: str = Field(min_length=1)
    """A nonblank name for players, such as `"Crow Tor"`. Setting validation limits it to 200 characters.
    To recognize a place on arrival, the party needs a unique combination of name and description.
    From a distance, only the landmark's name identifies it."""
    description: str = ""
    """Text for players who have the hex on their chart, whether they've been there or the map charts it from the
    start. Leave it empty to supply only a name."""
    referee_notes: str = ""
    """Optional text for the referee alone. Put secrets here and leave this field off player maps."""
    landmark_range: StrictInt | None = Field(default=None, ge=0, le=99)
    """Maximum distance in hexes at which travellers recognize the landmark, from 0 to 99 inclusive. Use 0 for a
    landmark visible only on its hex. Seeing a landmark with a unique name restores bearings. Moving closer to
    any visible landmark prevents a wrong turn. The default, `None`, marks an ordinary place."""

    @field_validator("name")
    @classmethod
    def _name_is_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("a place's name can't be blank")
        return value


class ZoneSpec(_Model):
    """Override the terrain's encounter chance, encounter table, or both for a group of hexes.

    Add the zone to [`RegionSpec.zones`][osrlib.crawl.region.RegionSpec.zones]. A zone can span several terrains.

    Raises:
        ValueError: If `id` or `hexes` is empty, an address or chance is invalid, or both overrides are `None`.

    Examples:
        ```python
        from osrlib.crawl.region import ZoneSpec

        sanctuary = ZoneSpec(id="sanctuary", hexes=("0101", "0201"), chance_in_six=0)
        print(sanctuary.hexes)
        # ('0101', '0201')
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    """Unique ID among the region's zones. Use 1 to 200 characters and avoid the reserved form `@<key>/<id>`."""
    hexes: tuple[HexAddress, ...] = Field(min_length=1)
    """One or more [`HexAddress`][osrlib.crawl.region.HexAddress] strings on the map. The hexes can be far apart,
    but two zones can't include the same hex."""
    chance_in_six: StrictInt | None = Field(default=None, ge=0, le=6)
    """Number of chances in six of a wandering encounter, from 0 (never) to 6 (certain). Omit it or use `None`
    to retain each hex's terrain chance. In that case, supply `table`."""
    table: WanderingTable | None = None
    """A [`WanderingTable`][osrlib.crawl.dungeon.WanderingTable] to use throughout the zone. Rows can reference
    built-in monsters and [`Setting.monsters`][osrlib.crawl.adventure.Setting.monsters]. Conditions use the setting's
    flags. Omit the table or use `None` to retain each terrain's table and supply `chance_in_six` instead."""

    @model_validator(mode="after")
    def _replaces_something(self) -> ZoneSpec:
        if self.chance_in_six is None and self.table is None:
            raise ValueError("a zone needs a chance_in_six, a table, or both")
        return self


class RegionSpec(_Model):
    """A rectangular grid of six-mile hexes with routes, named places, and encounter zones.

    Put the map in [`Setting.region`][osrlib.crawl.adventure.Setting.region] and call
    [`validate_setting`][osrlib.crawl.adventure.validate_setting] to check positions, paths, and references.

    Raises:
        ValueError: If the grid is empty, uneven, or larger than 99 by 99, a symbol lacks a terrain, a field has
            the wrong format, or a route or zone limit is exceeded.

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
    """One string per row, north to south. Write one character per hex, west to east, without indentation for
    the stagger. All rows must have the same width. Both dimensions range from 1 to 99. The first character of the
    first row sets the terrain at `"0101"`."""
    legend: Annotated[Mapping[Annotated[str, Field(min_length=1, max_length=1)], Terrain], FrozenMap]
    """Give every symbol in `rows` a [`Terrain`][osrlib.core.wilderness.Terrain] value. Each key must be one
    character. Two letters can share a terrain. For example, use `{"P": "forest", "O": "forest"}` to distinguish
    pine from oak while applying the same terrain rules. Unused letters are valid, so you can reuse a legend
    across maps."""
    routes: tuple[RouteSpec, ...] = Field(default=(), max_length=MAX_ROUTES)
    """Roads, trails, and rivers as [`RouteSpec`][osrlib.crawl.region.RouteSpec] entries. Omit for no routes.
    The limits are 1,000 routes ([`MAX_ROUTES`][osrlib.crawl.region.MAX_ROUTES]) and 29,403 addresses
    ([`MAX_ROUTE_HEXES`][osrlib.crawl.region.MAX_ROUTE_HEXES]) across their paths, counting repeats."""
    places: tuple[HexSpec, ...] = ()
    """Optional [`HexSpec`][osrlib.crawl.region.HexSpec] entries for named places and landmarks. Give each a
    different address on the map. Other hexes need no entry."""
    zones: tuple[ZoneSpec, ...] = Field(default=(), max_length=MAX_ZONES)
    """Up to 9,801 [`ZoneSpec`][osrlib.crawl.region.ZoneSpec] entries with distinct IDs and no overlapping hexes.
    Use [`MAX_ZONES`][osrlib.crawl.region.MAX_ZONES] for the limit. By default every hex uses its terrain's rules."""
    charted: tuple[HexAddress, ...] | Literal["all"] = ()
    """Addresses to show on the players' starting map, each with its terrain, routes, shore, named place, and town.
    Supply a sequence such as `("0101", "0201")`, or `"all"` for the whole region. The default empty tuple adds
    no hexes beyond those the party discovers, starting with its first hex. Mark each entrance separately with
    [`SitePlacement.charted`][osrlib.crawl.adventure.SitePlacement.charted]."""

    @model_validator(mode="before")
    @classmethod
    def _few_enough_routes_and_zones(cls, data: object) -> object:
        """Reject oversized collections before parsing individual routes and zones."""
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
        """Number of columns, also the easternmost column number."""
        return len(self.rows[0])

    @property
    def height(self) -> int:
        """Number of rows, also the southernmost row number."""
        return len(self.rows)

    def in_bounds(self, address: str) -> bool:
        """Return whether a well-formed address falls within this map.

        Args:
            address: A [`HexAddress`][osrlib.crawl.region.HexAddress] such as `"0304"`.

        Raises:
            ValueError: If the address is malformed. A valid address outside the map returns `False`.

        Examples:
            ```python
            from osrlib.crawl.region import RegionSpec

            region = RegionSpec(rows=("PP",), legend={"P": "clear"})
            print(region.in_bounds("0201"), region.in_bounds("0202"))
            # True False
            ```
        """
        column, row = parse_address(address)
        return column <= self.width and row <= self.height

    def terrain(self, address: str) -> Terrain:
        """Return the terrain of a hex.

        Args:
            address: A [`HexAddress`][osrlib.crawl.region.HexAddress] on this map.

        Raises:
            ValueError: If the address is malformed or outside the map.

        Examples:
            ```python
            from osrlib.crawl.region import RegionSpec

            coast = RegionSpec(rows=("PW",), legend={"P": "clear", "W": "water"})
            print(coast.terrain("0201").value)
            # water
            ```
        """
        self._require_hex(address)
        column, row = parse_address(address)
        return self.legend[self.rows[row - 1][column - 1]]

    def neighbour(self, address: str, direction: HexDirection) -> str | None:
        """Return the address of the next hex in a direction, or `None` at the edge of the map.

        Args:
            address: Starting [`HexAddress`][osrlib.crawl.region.HexAddress] on this map.
            direction: One of the six [`HexDirection`][osrlib.crawl.region.HexDirection] values.

        Returns:
            The adjacent address, including water, or `None` if the step would leave the map.

        Raises:
            ValueError: If the starting address is malformed or off the map, or the direction is invalid.

        Examples:
            ```python
            from osrlib.crawl.region import HexDirection, RegionSpec

            region = RegionSpec(rows=("PPP", "PPP"), legend={"P": "clear"})
            print(region.neighbour("0201", HexDirection.NORTHEAST))
            # 0301
            ```
        """
        self._require_hex(address)
        across, down = _axes(address)
        step_across, step_down = _STEPS[HexDirection(direction)]
        column = across + step_across
        row = down + step_down + (column - 1) // 2
        return hex_address(column, row) if 1 <= column <= self.width and 1 <= row <= self.height else None

    def routes_from(self, address: str) -> tuple[tuple[RouteSpec, HexDirection], ...]:
        """Return the directions in which each route leaves a hex.

        Args:
            address: A [`HexAddress`][osrlib.crawl.region.HexAddress] on this map.

        Returns:
            One pair per route and distinct direction, or an empty tuple if no route leaves the hex. Pairs follow
            route order, then the order in which each direction first occurs along the path. Both directions count.

        Raises:
            ValueError: If the address is malformed or outside the map.

        Examples:
            ```python
            from osrlib.crawl.region import RegionSpec, RouteSpec

            road = RouteSpec(kind="road", path=("0101", "0201", "0301"))
            region = RegionSpec(rows=("PPP",), legend={"P": "clear"}, routes=(road,))
            print([way.value for route, way in region.routes_from("0201")])
            # ['northwest', 'northeast']
            ```
        """
        self._require_hex(address)
        return self._ways.get(address, ())

    @cached_property
    def _ways(self) -> dict[str, tuple[tuple[RouteSpec, HexDirection], ...]]:
        """Index exits once so a map display can look up each charted hex without scanning every route."""
        ways: dict[str, dict[tuple[int, HexDirection], RouteSpec]] = {}
        for index, route in enumerate(self.routes):
            for one, other in pairwise(route.path):
                for start, end in ((one, other), (other, one)):
                    # Hexes that aren't neighbours have no way between them. `validate_setting` reports them.
                    if way := _DIRECTIONS.get(_offset(start, end)):
                        ways.setdefault(start, {})[index, way] = route
        return {address: tuple((route, way) for (_, way), route in found.items()) for address, found in ways.items()}

    @cached_property
    def _zones_by_hex(self) -> dict[str, ZoneSpec]:
        return {address: zone for zone in self.zones for address in zone.hexes}

    @cached_property
    def _places_by_hex(self) -> dict[str, HexSpec]:
        return {place.at: place for place in self.places}

    def open_way(
        self, address: str, direction: HexDirection, intended: HexDirection | None = None
    ) -> HexDirection | None:
        """Find the smallest turn that leads to dry land on this map.

        If two turns are equally small, prefer the one closer to `intended`. If the tie remains or you omit
        `intended`, turn clockwise. Use [`neighbour`][osrlib.crawl.region.RegionSpec.neighbour] for the destination.

        Args:
            address: Starting [`HexAddress`][osrlib.crawl.region.HexAddress] on this map.
            direction: The party's actual heading, which can differ from its intended course.
            intended: The direction the party meant to take before it went off course, if known.

        Returns:
            The original heading if open, the nearest open direction otherwise, or `None` if every exit is blocked.

        Raises:
            ValueError: If the address is malformed or outside the map, or either direction is invalid.

        Examples:
            ```python
            from osrlib.crawl.region import HexDirection, RegionSpec

            region = RegionSpec(rows=("PWP", "PPP"), legend={"P": "clear", "W": "water"})
            # North is water. Both diagonals are open.
            print(region.open_way("0202", HexDirection.NORTH).value)
            # northeast
            print(region.open_way("0202", HexDirection.NORTH, HexDirection.NORTHWEST).value)
            # northwest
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

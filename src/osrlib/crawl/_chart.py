"""Describe visible terrain and reconstruct the players' chart.

`_look` describes a hex without giving its address. `_Chart` places discoveries at the party's estimated
addresses until it regains its bearings. The caller handles landmarks and dungeon entrances separately.
"""

from functools import cached_property
from sys import intern
from typing import Literal, NamedTuple

from osrlib.core.wilderness import TERRAIN_RULES, Terrain
from osrlib.crawl.adventure import Setting
from osrlib.crawl.region import HexAddress, HexDirection, HexSpec, RegionSpec, hex_address, hex_distance
from osrlib.crawl.states import Journey, KnownSite, RegionState

_RouteKind = Literal["road", "trail", "river"]


class _Route(NamedTuple):
    """The routes of one kind and name that leave a hex, and the ways they lead."""

    kind: _RouteKind
    name: str
    ways: tuple[HexDirection, ...]


class _Look(NamedTuple):
    """Terrain and features visible on a hex.

    Sort routes by kind and name so their order in the setting can't give away the party's position.
    """

    terrain: Terrain
    routes: tuple[_Route, ...]
    shore: tuple[HexDirection, ...]
    """The ways that lead to water. Empty for a hex of water, where nobody stands."""
    edge: tuple[HexDirection, ...]
    """The ways that lead off the map."""
    place: tuple[str, str] | None
    """The name and description of the named place here."""
    town: str | None
    """The id of the town here."""

    def has_road(self, way: HexDirection) -> bool:
        """Return whether a road leads this way."""
        return any(route.kind == "road" and way in route.ways for route in self.routes)

    def follows(self, way: HexDirection) -> frozenset[tuple[str, str]]:
        """Return the kind and name of each route that leads this way."""
        return frozenset((route.kind, route.name) for route in self.routes if way in route.ways)


def _is_only_place(region: RegionSpec, place: tuple[str, str]) -> bool:
    """Return whether no other place has this name and description. Players can't tell two that share them apart."""
    return sum((one.name.strip(), one.description.strip()) == place for one in region.places) == 1


def _is_only_landmark(region: RegionSpec, name: str) -> bool:
    """Return whether no other landmark has this name, which is all that a party sees of one from afar."""
    return sum(one.landmark_range is not None and one.name.strip() == name for one in region.places) == 1


def _look(setting: Setting, address: HexAddress) -> _Look:
    """Return what a hex of the map looks like."""
    region = setting.region
    ways: dict[tuple[_RouteKind, str], set[HexDirection]] = {}
    for route, way in region.routes_from(address):
        ways.setdefault((route.kind, route.name.strip()), set()).add(way)
    place = region._places_by_hex.get(address)
    town = setting._towns_by_hex.get(address)
    return _Look(
        terrain=region.terrain(address),
        routes=tuple(
            _Route(*route, tuple(way for way in HexDirection if way in ways[route])) for route in sorted(ways)
        ),
        shore=_shore(region, address),
        edge=_edge(region, address),
        # An event has the name, and two places with one name mustn't differ as objects either.
        place=None if place is None else (intern(place.name.strip()), place.description.strip()),
        town=None if town is None else town.id,
    )


def _edge(region: RegionSpec, address: HexAddress) -> tuple[HexDirection, ...]:
    return tuple(way for way in HexDirection if region.neighbour(address, way) is None)


def _is_water(region: RegionSpec, address: HexAddress) -> bool:
    return not TERRAIN_RULES[region.terrain(address)].walkable


def _shore(region: RegionSpec, address: HexAddress) -> tuple[HexDirection, ...]:
    if _is_water(region, address):
        return ()
    onward = ((way, region.neighbour(address, way)) for way in HexDirection)
    return tuple(way for way, to in onward if to is not None and _is_water(region, to))


class _Landmark(NamedTuple):
    """A landmark in sight, and the ways that lead closer to it, or none when the party is there."""

    name: str
    ways: tuple[HexDirection, ...]


def _landmarks(region: RegionSpec, address: HexAddress) -> tuple[_Landmark, ...]:
    """Return the landmarks in sight of a hex, in order of name and direction."""
    found = (_landmark(region, place, place.at, address) for place in region.places)
    order = tuple(HexDirection)
    return tuple(sorted(filter(None, found), key=lambda one: (one.name, [order.index(way) for way in one.ways])))


def _landmark(region: RegionSpec, place: HexSpec, at: HexAddress, seen_from: HexAddress) -> _Landmark | None:
    """Return the landmark that a place on `at` is to a party on `seen_from`, or `None` when it isn't in sight."""
    distance = hex_distance(seen_from, at)
    if place.landmark_range is None or distance > place.landmark_range:
        return None
    onward = ((way, region.neighbour(seen_from, way)) for way in HexDirection)
    return _Landmark(
        place.name.strip(), tuple(way for way, to in onward if to is not None and hex_distance(to, at) < distance)
    )


class _Chart:
    """The players' chart of a map.

    Combine the starting chart and confirmed discoveries with the notes a party made while lost.
    Those notes can put a hex or site at the wrong address.
    """

    def __init__(self, setting: Setting, state: RegionState, journey: Journey | None) -> None:
        self.setting = setting
        self.region = setting.region
        self._state = state
        self._notes = [] if journey is None else journey.notes

    @cached_property
    def _true(self) -> set[HexAddress]:
        """The addresses of the hexes that the chart has in their true places."""
        region = self.region
        if region.charted == "all":
            columns, rows = range(1, region.width + 1), range(1, region.height + 1)
            return {hex_address(column, row) for column in columns for row in rows}
        return {*region.charted, *self._state.charted}

    def addresses(self) -> list[HexAddress]:
        """Return each address with a hex drawn on it, in order."""
        return sorted(self._true.union(note.reckoned for note in self._notes))

    def drawn_at(self, address: HexAddress) -> HexAddress | None:
        """Return the true address of the hex that the chart shows at an address, or `None` for a blank one."""
        if address in self._true:
            return address
        return next((note.at for note in self._notes if note.reckoned == address), None)

    def shows(self, address: HexAddress) -> set[HexAddress]:
        """Return every address where the chart shows a hex, given its true one."""
        shown = {note.reckoned for note in self._notes if note.at == address}
        return shown | {address} if address in self._true else shown

    def sites(self) -> dict[tuple[str, str], tuple[HexAddress, KnownSite]]:
        """Return each dungeon on the chart with the address it's shown at, by adventure key and dungeon id."""
        shown = {
            (key, site.dungeon_id): (note.reckoned, site)
            for note in self._notes
            for key, sites in note.sites.items()
            for site in sites
        }
        true = {(key, site.dungeon_id): (site.at, site) for key, sites in self._state.sites.items() for site in sites}
        return shown | true

    def piles(self) -> dict[HexAddress, HexAddress]:
        """Return the address where the chart shows each pile, by its true one.

        The players know of every pile, because goods only land where a party stands. A lost party has its piles where
        it believed it was, even on a hex that the chart also has in its true place.
        """
        noted = {note.at: note.reckoned for note in self._notes if note.pile}
        return {address: noted.get(address, address) for address in self._state.piles}

    @cached_property
    def _dry(self) -> set[HexAddress]:
        """The addresses that the players know to be dry land from what stands there, even where the chart is blank."""
        return {*(address for address, _ in self.sites().values()), *self.piles().values()}

    def disagrees(self, look: _Look, landmarks: tuple[_Landmark, ...], address: HexAddress) -> bool:
        """Return whether a party that sees this could tell from the chart that it isn't at `address`.

        The caller compares the sites and piles.
        """
        # The players know how large the map is, even where the chart is blank.
        if look.edge != _edge(self.region, address) or self._water(address):
            return True
        drawn = self.drawn_at(address)
        if drawn is not None and _look(self.setting, drawn) != look:
            return True
        for way in HexDirection:
            if (onward := self.region.neighbour(address, way)) is None:
                continue
            if self._water(onward) not in (None, way in look.shore):
                return True
            beyond = self.drawn_at(onward)
            if beyond is not None and _look(self.setting, beyond).follows(way.turned(3)) != look.follows(way):
                return True
        return any(
            expected is not None and expected not in landmarks
            for place in self.region.places
            for shown in self.shows(place.at)
            for expected in (_landmark(self.region, place, shown, address),)
        )

    def _water(self, address: HexAddress) -> bool | None:
        """Return whether the chart has water at an address, or `None` when it doesn't say."""
        if (drawn := self.drawn_at(address)) is not None:
            return _is_water(self.region, drawn)
        if address in self._dry:
            return False
        for way in HexDirection:
            beside = self.region.neighbour(address, way)
            drawn = None if beside is None else self.drawn_at(beside)
            if drawn is not None and not _is_water(self.region, drawn):
                return way.turned(3) in _shore(self.region, drawn)
        return None

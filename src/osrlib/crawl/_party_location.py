"""Where the party stands in a dungeon, the features on its cell, and the reference strings built from them.

Each reference string identifies one area, cell, door edge, or feature anywhere in the adventure.
"""

from typing import Literal, NamedTuple

from osrlib.crawl.dungeon import Direction, DropPile, FeatureSpec, PartyLocation, Position, cell_ref, edge_ref


def _location(session) -> PartyLocation:
    return session.dungeon_state.location


def _range_scale(session) -> Literal[1, 3]:
    """Triple rates and ranges on a wilderness hex, except in a battle on a grid.

    An open-air dungeon level still uses dungeon distances.
    """
    if session.battle is not None:
        return session.battle.range_scale
    return 3 if _location(session).kind == "wilderness" else 1


def _level(session):
    dungeon_id, level_number, _ = _dungeon_coords(session)
    return session.adventure.dungeon(dungeon_id).level(level_number)


def _open_sky(session) -> bool:
    """Whether the party is on the road, or stands on a dungeon level whose `light` is `"open_sky"`."""
    location = _location(session)
    if location.kind == "wilderness":
        return True
    if location.kind != "dungeon":
        return False
    try:
        return _level(session).light == "open_sky"
    except ValueError:
        return False


def _daylight(session) -> bool:
    """Whether the party is on the road by day, or stands on a dungeon level that daylight lights now. False in town.

    A level whose `light` is `"daylight"` is lit at every hour, and one whose `light` is `"open_sky"` is lit while
    `session.daytime` is True. Every rule of a level lit by daylight reads this one function.
    """
    location = _location(session)
    if location.kind == "wilderness":
        return session.daytime
    if location.kind != "dungeon":
        return False
    try:
        light = _level(session).light
    except ValueError:
        return False
    return light == "daylight" or (light == "open_sky" and session.daytime)


def _dungeon_coords(session) -> tuple[str, int, Position]:
    """The dungeon location's fields, narrowed: callers run only while the party is in a dungeon."""
    location = _location(session)
    if location.dungeon_id is None or location.level_number is None or location.position is None:
        raise ValueError("the party is not at a dungeon location")
    return location.dungeon_id, location.level_number, location.position


def _position(session) -> Position:
    return _dungeon_coords(session)[2]


def _area_ref(session, area_id: str) -> str:
    dungeon_id, level_number, _ = _dungeon_coords(session)
    return f"{dungeon_id}:{level_number}:{area_id}"


def _cell_ref(session, position=None) -> str:
    dungeon_id, level_number, party_position = _dungeon_coords(session)
    return cell_ref(dungeon_id, level_number, position if position is not None else party_position)


def _effect_site(session) -> str | None:
    """Anchor a stationary spell to a dungeon cell or to just this encounter on the road."""
    if _location(session).kind == "dungeon":
        return _cell_ref(session)
    if _location(session).kind == "wilderness" and session.encounter and session.encounter.groups:
        return f"encounter:{session.encounter.groups[0].id}"
    return None


class _PileSite(NamedTuple):
    """The pile collection and key for the ground under the party."""

    piles: dict[str, DropPile]
    key: str

    def get(self) -> DropPile | None:
        return self.piles.get(self.key)

    def ensure(self) -> DropPile:
        return self.piles.setdefault(self.key, DropPile())


def _pile_site(session) -> _PileSite | None:
    """Return the dungeon cell or true hex where goods land, or `None` in town."""
    if _location(session).kind == "wilderness":
        journey = session.party_state.journey
        return _PileSite(session.setting_state.regions[journey.setting].piles, journey.at)
    if _location(session).kind == "dungeon":
        return _PileSite(session.dungeon_state.piles, _cell_ref(session))
    return None


def _edge_ref(session, direction: Direction) -> str:
    dungeon_id, level_number, position = _dungeon_coords(session)
    return edge_ref(dungeon_id, level_number, position, direction)


def _features_here(session) -> list[FeatureSpec]:
    level = _level(session)
    position = _position(session)
    features: list[FeatureSpec] = []
    area = level.area_at(position)
    if area is not None:
        features.extend(feature for feature in area.features if feature.cell is None or feature.cell == position)
    features.extend(feature for feature in level.features if feature.cell == position)
    return features


def _can_travel_to_town(session) -> bool:
    """Return whether the current exploring party stands on a dungeon entrance."""
    from osrlib.crawl.commands import SessionMode

    if session.mode is not SessionMode.EXPLORING:
        return False
    try:
        _, _, position = _dungeon_coords(session)
        level = _level(session)
    except ValueError:
        return False
    return level.entrance is not None and position == level.entrance


def _feature_ref(session, feature: FeatureSpec) -> str:
    location = _location(session)
    return f"{location.dungeon_id}:{location.level_number}:{feature.id}"

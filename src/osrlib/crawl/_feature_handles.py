"""Opaque player feature, use, and area handles, and current-location feature resolution."""

import hmac
from collections.abc import Iterable
from dataclasses import dataclass
from hashlib import sha256

from osrlib._parsing import _quoted
from osrlib.crawl._adventure_index import _adventure_index
from osrlib.crawl._hidden import _cache_unfound
from osrlib.crawl._party_location import _area_ref, _cell_ref, _feature_ref, _features_here, _level, _position
from osrlib.crawl.adventure import _town_feature_ref
from osrlib.crawl.dungeon import (
    _USE_HANDLE_PREFIX,
    AreaSpec,
    FeatureSpec,
    FeatureUseSpec,
    GeneratedCache,
    Position,
    cell_ref,
)

__all__ = []

_AUTHORED_DOMAIN = b"osrlib:player-feature-handle:authored:v1\0"
_GENERATED_DOMAIN = b"osrlib:player-feature-handle:generated:v1\0"
_SEED_KEY_DOMAIN = b"osrlib:player-feature-handle-key:v1\0"
_HANDLE_PREFIX = "feature:"
_USE_DOMAIN = b"osrlib:player-use-handle:v1\0"
_AREA_DOMAIN = b"osrlib:player-area-handle:v1\0"
_AREA_HANDLE_PREFIX = "area:"


@dataclass(frozen=True)
class _ResolvedFeature:
    """One public feature candidate resolved to its internal identity."""

    raw_id: str
    public_id: str
    feature: FeatureSpec | None = None
    cache_id: str | None = None
    ref: str | None = None
    dungeon_id: str | None = None
    """The dungeon the feature is in, or `None` in town."""
    level_number: int | None = None
    """The number of the feature's level, or `None` in town."""
    town_id: str | None = None
    """The town of the map the feature is in, or `None` in a dungeon and in a game without a map."""
    guarded: bool = False
    """Whether the monsters the party met in the area stand guard over this cache, so the feature commands refuse
    it with `exploration.feature.guarded`."""


class _FeatureCandidates(list[_ResolvedFeature]):
    """The features the feature commands resolve against, with a lookup by id that takes the same time for any number.

    The player view resolves the handle of every feature here, so a search of the list for each one would take time
    that grows with the square of their number. The lookup is built the first time it's asked for, so finish the list
    first.
    """

    def __init__(self, candidates: Iterable[_ResolvedFeature] = ()) -> None:
        super().__init__(candidates)
        self._by_id: dict[str, list[_ResolvedFeature]] | None = None

    def only(self, identifier: str) -> _ResolvedFeature | None:
        """Return the one candidate that a handle or a raw id names, or `None` when none or several have it."""
        if self._by_id is None:
            self._by_id = {}
            for candidate in self:
                self._by_id.setdefault(candidate.public_id, []).append(candidate)
                # An identifier that starts like a handle is read as a handle, so such a raw id names nothing.
                if not candidate.raw_id.startswith(_HANDLE_PREFIX):
                    self._by_id.setdefault(candidate.raw_id, []).append(candidate)
        matches = self._by_id.get(identifier, ())
        return matches[0] if len(matches) == 1 else None


def _player_handle_key(session) -> bytes:
    supplied = session._player_handle_key
    if supplied is not None:
        return supplied
    seed_bytes = str(session.master_seed).encode("ascii")
    return hmac.digest(_SEED_KEY_DOMAIN, seed_bytes, sha256)


def _encode_identity(dungeon_id: str | None, level_number: int | None, *item_ids: str) -> bytes:
    """Encode one structured feature, use, or area identity without delimiter ambiguity.

    A feature of a town has `None` for both, which encode as an empty dungeon id on level 0. A level's number is 1 or
    more, so no feature of a dungeon has the same identity. On a map, the town's id is the first of the `item_ids`.
    """
    dungeon_id, level_number = dungeon_id or "", level_number or 0
    encoded = []
    for value in (dungeon_id.encode(), str(level_number).encode(), *(item_id.encode() for item_id in item_ids)):
        encoded.append(len(value).to_bytes(8, "big"))
        encoded.append(value)
    return b"".join(encoded)


def _town_feature_id(session, town_id: str | None, feature_id: str) -> str:
    return _authored_feature_id(session, None, None, *_in_town(town_id, feature_id))


def _in_town(town_id: str | None, *item_ids: str) -> tuple[str, ...]:
    return item_ids if town_id is None else (town_id, *item_ids)


def _authored_feature_id(session, dungeon_id: str | None, level_number: int | None, *item_ids: str) -> str:
    identity = _encode_identity(dungeon_id, level_number, *item_ids)
    digest = hmac.digest(_player_handle_key(session), _AUTHORED_DOMAIN + identity, sha256)
    return _HANDLE_PREFIX + digest.hex()


def _use_handle(session, dungeon_id: str | None, level_number: int | None, feature_id: str, use_id: str) -> str:
    """Return the opaque `use:` handle of one use of a feature, which names it without its authored id.

    It's derived like a `feature:` handle, with the feature's id in the identity, so two features whose uses share an
    id have different handles, and a use with no id has one too.
    """
    town_id = session._town_id if dungeon_id is None else None
    identity = _encode_identity(dungeon_id, level_number, *_in_town(town_id, feature_id, use_id))
    return _USE_HANDLE_PREFIX + hmac.digest(_player_handle_key(session), _USE_DOMAIN + identity, sha256).hex()


def _setting_feature(session, feature: FeatureSpec) -> bool:
    """Return whether the setting supplies this feature. At home the adventure takes precedence for matching IDs."""
    if session._placed is None or session.dungeon_state.location.kind != "town":
        return False
    return session._town_id != session._home_id or feature.id not in _adventure_index(session).home_feature_ids


def _feature_shown(session, feature: FeatureSpec) -> bool:
    """Whether a feature's `shown_when` lets the players see it now.

    The player view and the commands both ask this function, so a feature the view leaves out is one the commands
    don't know.
    """
    setting = _setting_feature(session, feature)
    return all(session._condition_holds(condition, setting=setting) for condition in feature.shown_when)


def _shown_uses(session, feature: FeatureSpec) -> tuple[FeatureUseSpec, ...]:
    """The uses of a feature on offer to the players now, in the order the author wrote them.

    The player view lists these uses, and `UseFeature` resolves its `use_id` against them alone.
    """
    setting = _setting_feature(session, feature)
    return tuple(
        use
        for use in feature.all_uses
        if all(session._condition_holds(condition, setting=setting) for condition in use.shown_when)
    )


def _generated_feature_id(session, dungeon_id: str, level_number: int, cache_id: str) -> str:
    identity = _encode_identity(dungeon_id, level_number, cache_id)
    digest = hmac.digest(_player_handle_key(session), _GENERATED_DOMAIN + identity, sha256)
    return _HANDLE_PREFIX + digest.hex()


def _area_handle(session, dungeon_id: str, level_number: int, area_id: str) -> str:
    """Return the opaque `area:` handle of one authored area, which names it without its authored id.

    The handle is derived like a `feature:` handle, from the session's handle key and the area's structured identity,
    so it is the same in every view and event of a session and of a replay from the same seed. The player view shows
    it on [`EnteredAreaView.handle`][osrlib.crawl.views.EnteredAreaView.handle] once the party has entered the area.
    """
    identity = _encode_identity(dungeon_id, level_number, area_id)
    digest = hmac.digest(_player_handle_key(session), _AREA_DOMAIN + identity, sha256)
    return _AREA_HANDLE_PREFIX + digest.hex()


def _parse_cell_location(session, ref: str) -> tuple[str, int, Position] | None:
    """Resolve a canonical cell reference against the session's adventure."""
    if not isinstance(ref, str) or not ref.startswith("cell:"):
        return None
    try:
        dungeon_id, level_text, cell_text = ref.removeprefix("cell:").rsplit(":", 2)
        x_text, y_text = cell_text.split(",", 1)
        position = (int(x_text), int(y_text))
        level_number = int(level_text)
        level = _adventure_index(session).level(dungeon_id, level_number)
    except TypeError, ValueError:
        return None
    if not dungeon_id or not level.in_bounds(position) or ref != cell_ref(dungeon_id, level_number, position):
        return None
    return dungeon_id, level_number, position


def _area_at_ref(session, ref: str) -> tuple[str, int, AreaSpec] | None:
    """Return the area a reference names, with its dungeon and level, or `None` when no one area has it."""
    return _adventure_index(session).area(ref)


def _dungeon_state_reference_problems(session) -> list[str]:
    """Return a message for each part of the dungeon state that names something the adventure doesn't have.

    The session writes only references that resolve, so these come from a hand-edited or damaged save. A cache or a
    pile on a cell that doesn't exist, or a cache whose lair reference doesn't match its origin and its cell, contains
    treasure that every command refuses and every view leaves out. A party location on a missing dungeon, level, or
    cell makes every view raise.
    """
    problems = []
    state = session.dungeon_state
    location = state.location
    if location.kind == "dungeon":
        problems.extend(_location_problems(session, location))
    area_cells: dict[str, frozenset[Position]] = {}
    for cache_id, cache in state.generated_caches.items():
        parsed_cell = _parse_cell_location(session, cache.cell_ref)
        if parsed_cell is None:
            problems.append(
                f"generated cache {cache_id!r} has cell_ref {cache.cell_ref!r}, which names no cell of the adventure"
            )
        problem = _lair_reference_problem(session, cache, parsed_cell, area_cells)
        if problem is not None:
            problems.append(f"generated cache {cache_id!r} {problem}")
    for ref in state.piles:
        if _parse_cell_location(session, ref) is None:
            problems.append(f"drop pile key {ref!r} names no cell of the adventure")
    for ref in state.keyed_groups:
        parsed_area = _area_at_ref(session, ref)
        if parsed_area is None or parsed_area[2].encounter is None:
            problems.append(f"keyed_groups key {ref!r} names no area of the adventure with a keyed encounter")
            continue
        lines = len(parsed_area[2].encounter.monsters)
        for group in state.keyed_groups[ref]:
            if group.line is not None and group.line >= lines:
                problems.append(
                    f"keyed_groups entry {_quoted(ref)} has line {group.line}, and the area's encounter has {lines}"
                )
    trapped = _trap_refs(session)
    for ref in state.trap_beliefs:
        if ref not in trapped:
            problems.append(f"trap_beliefs key {ref!r} names no trap of the adventure")
        elif ref in state.unnoticed_traps:
            # A trap in unnoticed_traps is one the party never knew of, so the party can believe nothing about it.
            problems.append(f"trap_beliefs key {ref!r} names a trap in unnoticed_traps, which the party never knew of")
    if state.entry_checked_area is not None and _area_at_ref(session, state.entry_checked_area) is None:
        problems.append(f"entry_checked_area {state.entry_checked_area!r} names no area of the adventure")
    if state.entry_found_away is not None and state.entry_found_away != state.entry_checked_area:
        problems.append(f"entry_found_away {state.entry_found_away!r} isn't the entry_checked_area")
    return problems


def _trap_refs(session) -> set[str]:
    """The references of every trap the adventure has: each trapped area's, and each trapped cache's."""
    refs: set[str] = set()
    for dungeon in session.adventure.dungeons:
        for level in dungeon.levels:
            prefix = f"{dungeon.id}:{level.number}:"
            features = (*level.features, *(feature for area in level.areas for feature in area.features))
            refs.update(prefix + area.id for area in level.areas if area.trap is not None)
            refs.update(prefix + feature.id for feature in features if feature.trap is not None)
    return refs


def _location_problems(session, location) -> list[str]:
    """Return a message when a dungeon location's dungeon, level, or cell isn't in the adventure."""
    try:
        level = session.adventure.dungeon(location.dungeon_id).level(location.level_number)
    except ValueError:
        return [
            f"party location names dungeon {location.dungeon_id!r} level {location.level_number}, "
            "which the adventure doesn't have"
        ]
    if not level.in_bounds(location.position):
        return [
            f"party location {tuple(location.position)} is off the grid of dungeon {location.dungeon_id!r} "
            f"level {location.level_number}"
        ]
    return []


def _lair_reference_problem(
    session, cache: GeneratedCache, parsed_cell, area_cells: dict[str, frozenset[Position]]
) -> str | None:
    """Return what is wrong with a cache's `lair_area_ref` for its `origin`, or `None` when nothing is.

    Area and legacy caches have no lair reference. A lair cache's reference names an area with a keyed encounter on
    the cache's level whose cells include the cache's cell. Whether the encounter is resolved isn't checked, because a
    lair cache stays hidden until it is, in normal play. `area_cells` keeps each area's cells, by its reference, from
    one cache to the next.
    """
    ref = cache.lair_area_ref
    if cache.origin != "lair":
        if ref is None:
            return None
        return f"has origin {cache.origin!r} and lair_area_ref {ref!r}, but only a lair cache has a lair_area_ref"
    if ref is None:
        return "has origin 'lair' and no lair_area_ref"
    parsed_area = _area_at_ref(session, ref)
    if parsed_area is None:
        return f"has lair_area_ref {ref!r}, which names no area of the adventure"
    area_dungeon_id, area_level_number, area = parsed_area
    if area.encounter is None:
        return f"has lair_area_ref {ref!r}, an area with no keyed encounter"
    if parsed_cell is None:
        return None
    dungeon_id, level_number, position = parsed_cell
    if ref not in area_cells:
        area_cells[ref] = frozenset(area.cells)
    if (dungeon_id, level_number) != (area_dungeon_id, area_level_number) or position not in area_cells[ref]:
        return f"has lair_area_ref {ref!r}, an area whose cells don't include its cell_ref {cache.cell_ref!r}"
    return None


class _CacheFinder:
    """Whether players may see and act on each of a session's generated caches.

    Build one for each run through the caches and drop it afterwards, because it doesn't notice a change to the
    session. It reads the cells of a lair's area, and the areas on a cell, once for all of the caches there.
    """

    def __init__(self, session) -> None:
        self._session = session
        self._area_cells: dict[str, frozenset[Position]] = {}
        self._cleared: dict[tuple[str, int, Position], bool] = {}

    def available(self, cache: GeneratedCache) -> bool:
        """Return whether players may see and act on a generated cache."""
        parsed = _parse_cell_location(self._session, cache.cell_ref)
        if parsed is None:
            return False
        if cache.origin == "area":
            return cache.lair_area_ref is None
        if cache.origin == "lair":
            return self._lair_available(cache.lair_area_ref or "", parsed)
        if cache.lair_area_ref is not None:
            return False
        if parsed not in self._cleared:
            self._cleared[parsed] = self._every_encounter_resolved(*parsed)
        return self._cleared[parsed]

    def _lair_available(self, ref: str, place: tuple[str, int, Position]) -> bool:
        parsed_area = _area_at_ref(self._session, ref)
        if parsed_area is None:
            return False
        dungeon_id, level_number, area = parsed_area
        if ref not in self._area_cells:
            self._area_cells[ref] = frozenset(area.cells)
        return (
            place[:2] == (dungeon_id, level_number)
            and area.encounter is not None
            and place[2] in self._area_cells[ref]
            and ref in self._session.dungeon_state.resolved_encounters
        )

    def _every_encounter_resolved(self, dungeon_id: str, level_number: int, position: Position) -> bool:
        """Return whether the keyed encounter of every area on a cell is resolved."""
        index = _adventure_index(self._session)
        resolved = self._session.dungeon_state.resolved_encounters
        return all(
            f"{dungeon_id}:{level_number}:{area.id}" in resolved
            for area in index.areas_by_cell(index.level(dungeon_id, level_number)).get(position, ())
            if area.encounter is not None
        )


def _guarded_here(session) -> bool:
    """Return whether the monsters the party has met in the keyed area of its cell stand there, guarding its caches.

    That holds while the area isn't resolved, its monsters are home, and its record in `DungeonState.keyed_groups`
    has a monster standing. Two kinds of room guard nothing, so their caches look and act as an empty room's would
    and nothing tells the players the monsters are there: one whose monsters the party has never met, which a
    referee's `PlaceParty` can put the party in without opening its encounter, and one whose entry check found the
    monsters away, which `DungeonState.entry_found_away` latches for the stay. A lair hoard stays hidden until the
    area is resolved in either case, through `_CacheFinder`, and it doesn't exist before the monsters are
    met.
    """
    from osrlib.core.effects import Condition, has_condition
    from osrlib.crawl._arrival import _monsters_home

    area = _level(session).area_at(_position(session))
    if area is None or area.encounter is None:
        return False
    ref = _area_ref(session, area.id)
    if ref in session.dungeon_state.resolved_encounters or not _monsters_home(session, area):
        return False
    return any(
        (monster := session.monsters.get(monster_id)) is not None and not has_condition(monster, Condition.DEAD)
        for group in session.dungeon_state.keyed_groups.get(ref, ())
        for monster_id in group.monster_ids
    )


def _town_feature_candidates(session) -> _FeatureCandidates:
    """The features of the town that the players see now, all of which a party in town reaches."""
    town_id = session._town_id
    return _FeatureCandidates(
        _ResolvedFeature(
            raw_id=feature.id,
            public_id=_town_feature_id(session, town_id, feature.id),
            feature=feature,
            town_id=town_id,
        )
        for feature in session._town.features
        if _feature_shown(session, feature)
    )


def _current_feature_candidates(session) -> _FeatureCandidates:
    location = session.dungeon_state.location
    if location.kind == "town":
        return _town_feature_candidates(session)
    candidates = _FeatureCandidates()
    if location.dungeon_id is None or location.level_number is None:
        return candidates
    dungeon_id = location.dungeon_id
    level_number = location.level_number
    guarded = _guarded_here(session)
    for feature in _features_here(session):
        ref = _feature_ref(session, feature)
        if _cache_unfound(session, ref, feature) or not _feature_shown(session, feature):
            continue
        candidates.append(
            _ResolvedFeature(
                raw_id=feature.id,
                public_id=_authored_feature_id(session, dungeon_id, level_number, feature.id),
                feature=feature,
                ref=ref,
                dungeon_id=dungeon_id,
                level_number=level_number,
                guarded=guarded and feature.kind == "treasure_cache" and feature.guarded,
            )
        )
    location_ref = _cell_ref(session)
    finder = _CacheFinder(session)
    for cache_id, cache in session.dungeon_state.generated_caches.items():
        if cache.cell_ref != location_ref or not finder.available(cache):
            continue
        candidates.append(
            _ResolvedFeature(
                raw_id=cache_id,
                public_id=_generated_feature_id(session, dungeon_id, level_number, cache_id),
                cache_id=cache_id,
                dungeon_id=dungeon_id,
                level_number=level_number,
                guarded=guarded,
            )
        )
    return candidates


def _is_cache(candidate: _ResolvedFeature) -> bool:
    """Return whether a candidate is a treasure cache, the only feature the feature commands act on.

    The commands resolve a `feature_id` with `_resolve_current_feature` and refuse any other resolved
    feature with `exploration.feature.unknown`.
    """
    return candidate.cache_id is not None or (
        candidate.feature is not None and candidate.feature.kind == "treasure_cache"
    )


def _current_cache_handles(session, candidates: list[_ResolvedFeature] | None = None) -> set[str]:
    """Return the handles of the caches the feature commands accept from where the party stands.

    They are the treasure caches among the candidates that `_resolve_current_feature` resolves a
    command's `feature_id` against, so the player view's `features_here` and the commands agree. The
    set is empty unless the session is exploring, because the commands are legal only then.
    """
    from osrlib.crawl.commands import SessionMode

    location = session.dungeon_state.location
    if session.mode is not SessionMode.EXPLORING or location.position is None:
        return set()
    if candidates is None:
        candidates = _current_feature_candidates(session)
    return {candidate.public_id for candidate in candidates if _is_cache(candidate)}


def _session_feature_handles(session) -> dict[str, str]:
    """Return every feature's player handle, keyed by the reference the save uses for the feature.

    An authored feature's key is `"{dungeon}:{level}:{feature id}"`, for every feature the adventure
    authors on a level or in an area. A feature of the town has the key `"town:{feature id}"`, or
    `"town:{town id}:{feature id}"` for each town on a map. A generated cache's key is its id in the session's
    generated caches, for every cache whose cell reference names a cell of the adventure. `load_game` refuses a save
    with a cache whose cell reference names none, so only a caller that writes the overlay directly can leave one, and
    it has no level to derive a handle from.
    """
    handles: dict[str, str] = {
        _town_feature_ref(town_id, feature.id): _town_feature_id(session, town_id, feature.id)
        for town_id, town in session._towns.items()
        for feature in town.features
    }
    for dungeon in session.adventure.dungeons:
        for level in dungeon.levels:
            features = [*level.features, *(feature for area in level.areas for feature in area.features)]
            for feature in features:
                handles[f"{dungeon.id}:{level.number}:{feature.id}"] = _authored_feature_id(
                    session, dungeon.id, level.number, feature.id
                )
    for cache_id, cache in session.dungeon_state.generated_caches.items():
        parsed = _parse_cell_location(session, cache.cell_ref)
        if parsed is None:
            continue
        dungeon_id, level_number, _ = parsed
        handles[cache_id] = _generated_feature_id(session, dungeon_id, level_number, cache_id)
    return handles


def _resolve_current_feature(
    session, identifier: str, candidates: _FeatureCandidates | None = None
) -> _ResolvedFeature | None:
    """Resolve a public handle or unambiguous legacy raw id at the current location.

    Pass `candidates` as `_current_feature_candidates` returns them to skip building them again, when one view
    resolves several handles against the same state.
    """
    if identifier == "pile":
        return None
    if candidates is None:
        candidates = _current_feature_candidates(session)
    return candidates.only(identifier)

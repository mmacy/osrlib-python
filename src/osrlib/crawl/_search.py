"""Searching the party's cell, and finding and removing the trap on a treasure cache.

`Search` looks for secret doors and the hidden caches and transitions, room traps, or construction tricks.
`InspectTreasure` finds a cache's trap, and `RemoveTreasureTrap` disarms it.
"""

from collections.abc import Sequence
from typing import Any

from osrlib.core.classes import detection_chance, detection_check, thief_skill_check
from osrlib.core.events import Event
from osrlib.core.validation import Rejection
from osrlib.crawl._arrival import _areas_at_door, _record_trap_door, _resolve_trap
from osrlib.crawl._doors import _door_state, _materialize_door, _read_door_state
from osrlib.crawl._feature_handles import _area_handle, _authored_feature_id, _resolve_current_feature
from osrlib.crawl._hidden import _cache_unfound, _transition_ref, _transition_unfound
from osrlib.crawl._odometer import _spend_turn
from osrlib.crawl._party_location import (
    _area_ref,
    _cell_ref,
    _dungeon_coords,
    _edge_ref,
    _feature_ref,
    _features_here,
    _level,
    _position,
)
from osrlib.crawl._party_members import _weakened_rejection
from osrlib.crawl._readings import _Readings
from osrlib.crawl.commands import InspectTreasure, RemoveTreasureTrap, Search
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    EdgeKind,
    Position,
    _edge_ref_parts,
    _known_trap_state,
    _learn_trap,
    _trap_found,
    cell_ref,
    edge_ref,
    step,
)
from osrlib.crawl.events import DetectionRolledEvent, SearchCompletedEvent, SearchFind, TrapEvent


def _search_place(readings: _Readings, kinds: Sequence[str]) -> dict[str, Sequence[str]]:
    """The cell's part of the `Search` check: who has searched the party's cell for each kind."""
    cell = _cell_ref(readings.session)
    return {kind: readings.session.dungeon_state.search_attempts.get(f"{cell}:{kind}", ()) for kind in kinds}


def _search_rejections(
    readings: _Readings, kinds: Sequence[str]
) -> dict[str, dict[str, tuple[Any, tuple[Rejection, ...]]]]:
    """Return, for each member and kind, the member and the rejections that their `Search` of that kind gets now.

    `_handle_search` asks for its one member and kind, and the player view's `PlayerView.search_rejections` asks for
    the whole party and every kind, so the view and the command can't disagree. The checks for each member run in
    this order: whether the member can act, the party's light and the member's infravision, and whether the member
    has searched the party's cell for the kind before. They read nothing about what the cell hides. The cell's
    attempts are read the first time a member passes the member check, and once for all the members. The call draws
    nothing and changes nothing.

    Args:
        readings: The readings of the session, built for the searchers' ids.
        kinds: [`Search.kind`][osrlib.crawl.commands.Search.kind] values.

    Returns:
        A map from each id to a map from each kind to a pair: the member, or `None` when the member check refuses,
            and the rejections, empty when the handler would accept the command.
    """
    answers: dict[str, dict[str, tuple[Any, tuple[Rejection, ...]]]] = {}
    for character_id, (member, rejections) in readings.able.items():
        if rejections:
            answers[character_id] = {kind: (member, rejections) for kind in kinds}
            continue
        rejections = readings.light_rejections(member, infravision_suffices=True)
        if rejections:
            answers[character_id] = {kind: (member, rejections) for kind in kinds}
            continue
        attempts = readings.once(("search", tuple(kinds)), lambda: _search_place(readings, kinds))
        answers[character_id] = {
            kind: (
                member,
                (Rejection(code="exploration.search.already_tried", params={"character": member.id}),)
                if member.id in attempts[kind]
                else (),
            )
            for kind in kinds
        }
    return answers


def _handle_search(session, command: Search) -> tuple[list[Rejection], list[Event]]:
    member, rejections = _search_rejections(_Readings(session, (command.character_id,)), (command.kind,))[
        command.character_id
    ][command.kind]
    if rejections:
        return list(rejections), []
    attempts = session.dungeon_state.search_attempts.setdefault(f"{_cell_ref(session)}:{command.kind}", [])
    from osrlib.crawl.session import EXPLORATION_STREAM

    attempts.append(member.id)
    definition = member.definition
    chance = detection_chance(member, definition, command.kind)
    check = detection_check(chance, stream=session.streams.get(EXPLORATION_STREAM))
    events: list[Event] = [
        DetectionRolledEvent(
            character_id=member.id, kind=command.kind, chance=chance, roll=check.roll, passed=check.passed
        )
    ]
    found: list[str] = []
    handles: list[str] = []
    finds: list[SearchFind] = []
    if check.passed:
        found, handles, finds = _reveal(session, member, command.kind, events)
    code = "exploration.search.found" if found else "exploration.search.nothing"
    events.append(
        SearchCompletedEvent(
            code=code,
            character_id=member.id,
            kind=command.kind,
            found=tuple(found),
            feature_ids=tuple(handles),
            finds=tuple(finds),
        )
    )
    turn_events, _ = _spend_turn(session)
    events.extend(turn_events)
    return [], events


def _refund_trap_search(session, dungeon_id: str, level_number: int, position: Position, direction: Direction) -> None:
    """Clear both cells' `room_traps` search attempts, so every member on either side may search again.

    Call this when the secret door on `position`'s `direction` side is discovered. A secret door is
    one edge shared by two cells, and a `room_traps` search from either cell covers that edge. While
    the door is undiscovered it reads as blank wall from both cells, and the trap behind it is out
    of reach from both, so a member who searched the far cell had no chance at that trap either. So
    on discovery, this function refunds both cells, not only the one it was named from. Attempts of
    other kinds, and attempts on every other cell, stand.

    Args:
        session (osrlib.crawl.session.GameSession): The running session.
        dungeon_id: The dungeon the edge is in.
        level_number: The 1-based level number.
        position: The cell the discovery was named from.
        direction: Which side of `position` the door sits on. The cell across it shares the edge.
    """
    for cell in (position, step(position, direction)):
        session.dungeon_state.search_attempts.pop(f"{cell_ref(dungeon_id, level_number, cell)}:room_traps", None)


def _refund_door_search(session, dungeon_id: str, level_number: int, position: Position, direction: Direction) -> None:
    """Clear both cells' `secret_doors` search attempts, so every member on either side may search again.

    Call this when a referee hides a discovered secret door again. The player view showed the door, so the players see
    it go, and the party can look for it from either cell it joins. Attempts of other kinds stand.
    """
    for cell in (position, step(position, direction)):
        session.dungeon_state.search_attempts.pop(f"{cell_ref(dungeon_id, level_number, cell)}:secret_doors", None)


def _room_trap_candidates(
    session, dungeon_id: str, level_number: int, level, position: Position
) -> list[tuple[AreaSpec, Direction | None]]:
    """The room traps a `room_traps` search on `position` can find, each with the side it is found across.

    The side is `None` for the trap of the area the cell belongs to. A door trap threatens from the corridor side
    too: the cell's door edges count as part of it, so an open-trigger trap in the area beyond is findable before
    the door is ever opened. An enter-trigger trap springs on the floor of its area, so the search covers the
    threshold: the cell across each side of the searched cell that the party can see into, which is an open edge or
    a door that stands open now. An enter-trigger trap of another area on that cell is findable, and a shut door
    hides it. An undiscovered secret door stays blank wall, since finding the trap would leak the door. The walk
    shares `_areas_at_door` with the spring path, so a door trap is findable from exactly the cells it can spring
    from. `_reveal` searches with it. It reads the traps' authored specs and the doors' state, never whether a trap
    is found or sprung.
    """
    candidates: list[tuple[AreaSpec, Direction | None]] = []
    own = level.area_at(position)
    if own is not None and own.trap is not None:
        candidates.append((own, None))
    for direction in Direction:
        edge = level.edge(position, direction)
        if edge.kind is EdgeKind.OPEN:
            see_through = True
        elif edge.kind is EdgeKind.DOOR:
            door = _read_door_state(session, edge, edge_ref(dungeon_id, level_number, position, direction))
            if edge.door.kind == "secret" and not door.discovered:
                continue
            for area in _areas_at_door(level, position, direction):
                if area is not own and area.trap is not None and area.trap.trigger == "open":
                    candidates.append((area, direction))
            see_through = door.open
        else:
            continue
        beyond = step(position, direction)
        threshold = level.area_at(beyond) if see_through and level.in_bounds(beyond) else None
        if (
            threshold is not None
            and threshold is not own
            and threshold.trap is not None
            and threshold.trap.trigger == "enter"
            and all(area is not threshold for area, _ in candidates)
        ):
            candidates.append((threshold, direction))
    return candidates


def _room_trap_refund_cells(session, dungeon_id: str, level_number: int, level, area: AreaSpec) -> list[Position]:
    """The cells, in `(x, y)` order, whose `room_traps` attempts come back when a referee arms `area`'s known trap.

    The cells come from what the players know of the trap, never from the area's authored extent, so the refund
    can't show how far the room reaches. The known cells are the area's walked cells and both cells of each edge
    that `DungeonState.trap_doors` records for the trap, where the party found it from outside or a door sprang it.
    The refund covers those cells and each neighbour across an open side or a door the party knows of, so an
    undiscovered secret door counts as wall. It doesn't read whether a door is open. Call it before the arming
    clears `trap_doors`.
    """
    key = f"{dungeon_id}:{level_number}"
    walked = set(session.dungeon_state.explored.get(key, ()))
    known = {cell for cell in area.cells if cell in walked and level.area_at(cell) is area}
    for ref in session.dungeon_state.trap_doors.get(f"{key}:{area.id}", ()):
        _, _, position, side = _edge_ref_parts(ref)
        known.update((position, step(position, Direction(side))))
    cells = set(known)
    for cell in known:
        for direction in Direction:
            beyond = step(cell, direction)
            if not level.in_bounds(beyond):
                continue
            edge = level.edge(cell, direction)
            if edge.kind is EdgeKind.OPEN:
                cells.add(beyond)
            elif edge.kind is EdgeKind.DOOR:
                ref = edge_ref(dungeon_id, level_number, cell, direction)
                if edge.door.kind != "secret" or _read_door_state(session, edge, ref).discovered:
                    cells.add(beyond)
    return sorted(cell for cell in cells if level.in_bounds(cell))


def _reveal(session, member, kind: str, events: list[Event]) -> tuple[list[str], list[str], list[SearchFind]]:
    """Reveal every hidden feature of one kind on the party's cell, and no other cell.

    `member` is the member who searched, and each reveal event has that member's id as its
    `character_id`. Appends the reveal events to `events` and returns three lists: the reference tokens
    for what turned up, which `_handle_search` puts in
    [`SearchCompletedEvent.found`][osrlib.crawl.events.SearchCompletedEvent.found], the `feature:`
    handles of the construction tricks among them, which it puts in
    [`SearchCompletedEvent.feature_ids`][osrlib.crawl.events.SearchCompletedEvent.feature_ids], and the
    finds that match the tokens one for one, with each authored id replaced by its handle, which it puts in
    [`SearchCompletedEvent.finds`][osrlib.crawl.events.SearchCompletedEvent.finds]. Discovering a secret
    door also clears the room-trap search attempts on both cells its edge joins, this one and the
    one across it, through `_refund_trap_search`.
    """
    level = _level(session)
    position = _position(session)
    state = session.dungeon_state
    found: list[str] = []
    handles: list[str] = []
    finds: list[SearchFind] = []
    if kind == "secret_doors":
        discovered_directions: list[Direction] = []
        for direction in Direction:
            edge = level.edge(position, direction)
            if edge.kind is EdgeKind.DOOR and edge.door.kind == "secret":
                if not _door_state(session, _position(session), direction).discovered:
                    _materialize_door(session, _position(session), direction).discovered = True
                    found.append(f"secret_door:{direction.value}")
                    finds.append(SearchFind(kind="secret_door", direction=direction.value))
                    discovered_directions.append(direction)
        dungeon_id, level_number, _ = _dungeon_coords(session)
        for direction in discovered_directions:
            # The door that just appeared may have a trapped area behind it, which was
            # unfindable while the door was wall, on either of the two cells it joins.
            # Everyone on both sides gets their trap search back.
            _refund_trap_search(session, dungeon_id, level_number, position, direction)
        _reveal_hidden(session, dungeon_id, level_number, level, position, found, finds)
    elif kind == "room_traps":
        # Each candidate records the side it was found across, a door or a threshold,
        # or `None` for the trap in the searcher's area. Only this walk computes the door's direction.
        # A renderer that had to work it out again would also have to repeat the
        # guards below, so the search records it on the token and on the event.
        dungeon_id, level_number, _ = _dungeon_coords(session)
        candidates = _room_trap_candidates(session, dungeon_id, level_number, level, position)
        for candidate, direction_found in candidates:
            trap_ref = _area_ref(session, candidate.id)
            if trap_ref not in (*state.sprung_traps, *state.removed_traps) and not _trap_found(state, trap_ref):
                _record_find(state, trap_ref)
                if direction_found is not None:
                    # A door trap is recorded at its door. A threshold trap is recorded at the side it was found
                    # across, which tells the view the cell beyond holds the trap.
                    _record_trap_door(session, trap_ref, _edge_ref(session, direction_found))
                bearing = None if direction_found is None else direction_found.value
                door = f":{bearing}" if bearing is not None else ""
                area_handle = _area_handle(session, dungeon_id, level_number, candidate.id)
                found.append(f"room_trap:{candidate.id}{door}")
                finds.append(SearchFind(kind="room_trap", direction=bearing, area_handle=area_handle))
                events.append(
                    TrapEvent(
                        code="exploration.trap.found",
                        trap_ref=trap_ref,
                        character_id=member.id,
                        direction=bearing,
                        area_handle=area_handle,
                        narrative=None if candidate.trap is None else candidate.trap.found_text or None,
                    )
                )
    elif kind == "construction":
        dungeon_id, level_number, _ = _dungeon_coords(session)
        for feature in _features_here(session):
            if feature.kind != "construction_trick":
                continue
            ref = _feature_ref(session, feature)
            if ref not in state.found_tricks:
                state.found_tricks.append(ref)
                handle = _authored_feature_id(session, dungeon_id, level_number, feature.id)
                found.append(f"construction:{feature.id}")
                handles.append(handle)
                finds.append(SearchFind(kind="construction", feature_id=handle))
    return found, handles, finds


def _reveal_hidden(session, dungeon_id: str, level_number: int, level, position: Position, found, finds) -> None:
    """Find the hidden caches and transitions on the party's cell, for a `secret_doors` search whose roll passed.

    One roll finds every hidden thing on the cell, as it finds every secret door on the cell's sides, and as one
    `construction` roll finds every construction trick there. A cache comes after the doors, in the order
    `_features_here` lists the cell's features, and a transition after the caches, in the level's order. Each find
    adds its token to `found` and its `SearchFind` to `finds`, and records the thing in the dungeon state.
    """
    state = session.dungeon_state
    for feature in _features_here(session):
        ref = _feature_ref(session, feature)
        if not _cache_unfound(session, ref, feature):
            continue
        state.found_caches.append(ref)
        found.append(f"treasure_cache:{feature.id}")
        finds.append(
            SearchFind(
                kind="treasure_cache", feature_id=_authored_feature_id(session, dungeon_id, level_number, feature.id)
            )
        )
    for transition in level.transitions:
        if transition.position != position or not _transition_unfound(session, dungeon_id, level_number, transition):
            continue
        state.found_transitions.append(_transition_ref(dungeon_id, level_number, transition))
        side = None if transition.side is None else transition.side.value
        found.append(f"transition:{transition.kind}" + (f":{side}" if side is not None else ""))
        finds.append(SearchFind(kind="transition", direction=side, transition_kind=transition.kind))


def _treasure_trap_member_rejections(readings: _Readings, character_id: str) -> tuple[Any, tuple[Rejection, ...]]:
    """The first steps of the `InspectTreasure` and `RemoveTreasureTrap` checks, which read only the member.

    They ask whether a living member is a thief, whether the member can act, and whether *raise dead*'s weakness keeps
    them from using a class ability. The two commands make the same steps with the same codes. A living member who
    isn't a thief gets `exploration.trap.not_a_thief` even when they can't act, and a dead member or an unknown id
    gets the refusal of `_member_able`.
    """
    outsider = readings.living_non_thief(character_id)
    if outsider is not None:
        return outsider, (Rejection(code="exploration.trap.not_a_thief", params={"character": outsider.id}),)
    member, rejections = readings.able[character_id]
    if not rejections and (weakened := _weakened_rejection(member)) is not None:
        rejections = (weakened,)
    return member, rejections


def _inspect_place(readings: _Readings, feature_id: str) -> tuple[Any, str | None, Sequence[str]]:
    """The cache's part of the `InspectTreasure` check: the resolved cache, its reference, and who has inspected it.

    The cache is `None` when `feature_id` names no treasure cache where the party stands.
    """
    target = _resolve_current_feature(readings.session, feature_id, readings.feature_candidates())
    if target is None or (target.feature is not None and target.feature.kind != "treasure_cache"):
        return None, None, ()
    ref = target.ref if target.feature is not None else target.cache_id
    attempts = readings.session.dungeon_state.inspect_attempts.get(ref, ()) if ref is not None else ()
    return target, ref, attempts


def _inspect_rejections(readings: _Readings, feature_id: str) -> dict[str, tuple[Any, Any, tuple[Rejection, ...]]]:
    """Return, for each member, the member, the resolved cache, and the rejections that their `InspectTreasure` gets.

    `_handle_inspect_treasure` asks for its one member, and the player view's `MapFeatureView.inspect_rejections`
    asks for the whole party, so the view and the command can't disagree. The checks for each member run in this
    order: whether a living member is a thief and can act, whether `feature_id` names a treasure cache where the party
    stands, the party's light, and whether the member has inspected the cache before. They read nothing about whether
    the cache is trapped. The steps that read only the member run once for each member, in
    `_treasure_trap_member_rejections`. The cache is resolved the first time a member passes them, and once for all
    the members, so a command refused on a member step resolves no cache. The call draws nothing and changes
    nothing.

    Args:
        readings: The readings of the session, built for the thieves' ids.
        feature_id: The cache's `feature:` handle or raw id, as the command sends it.

    Returns:
        A triple for each id: the member, the resolved cache, and the rejections, empty when the handler would accept
            the command. The member or the cache is `None` when a check refuses before it resolves them.
    """
    unknown = (Rejection(code="exploration.feature.unknown", params={"feature": feature_id}),)
    answers: dict[str, tuple[Any, Any, tuple[Rejection, ...]]] = {}
    for character_id in readings.able:
        member, rejections = readings.member_answer("treasure_trap", character_id, _treasure_trap_member_rejections)
        if rejections:
            answers[character_id] = (member, None, rejections)
            continue
        target, ref, attempts = readings.once(("inspect", feature_id), lambda: _inspect_place(readings, feature_id))
        if target is None:
            rejections = unknown
        elif target.guarded:
            rejections = (Rejection(code="exploration.feature.guarded", params={"feature": feature_id}),)
        if not rejections:
            rejections = readings.light_rejections(member, infravision_suffices=False)
        if not rejections and ref is None:  # a resolved candidate always has one internal identity
            rejections = unknown
        if not rejections and member.id in attempts:
            rejections = (Rejection(code="exploration.search.already_tried", params={"character": member.id}),)
        answers[character_id] = (member, target, rejections)
    return answers


def _record_find(state, ref: str) -> None:
    """Record that the party found the armed trap `ref`, and drop what it believed about the trap.

    A trap the party found before, then saw removed or sprung, and that a referee re-armed while it wasn't looking, is
    already in `found_traps`. The party now learns that it was armed again, so the removal attempts spent on it come
    back, as they do when the party sees a referee arm it.
    """
    if ref in state.trap_beliefs:
        state.removal_attempts.pop(ref, None)
    if ref not in state.found_traps:
        state.found_traps.append(ref)
    _learn_trap(state, ref)


def _handle_inspect_treasure(session, command: InspectTreasure) -> tuple[list[Rejection], list[Event]]:
    member, target, rejections = _inspect_rejections(_Readings(session, (command.character_id,)), command.feature_id)[
        command.character_id
    ]
    if rejections:
        return list(rejections), []
    definition = member.definition
    feature = target.feature
    ref = target.ref if feature is not None else target.cache_id
    attempts = session.dungeon_state.inspect_attempts.setdefault(ref, [])
    from osrlib.crawl.session import EXPLORATION_STREAM

    attempts.append(member.id)
    result = thief_skill_check(
        member, definition, "find_remove_treasure_traps", stream=session.streams.get(EXPLORATION_STREAM)
    )
    events: list[Event] = [
        DetectionRolledEvent(
            character_id=member.id, kind="treasure_traps", chance=result.chance, roll=result.roll, passed=result.passed
        )
    ]
    state = session.dungeon_state
    trap = None if feature is None else feature.trap
    armed = ref not in state.sprung_traps and ref not in state.removed_traps
    if result.passed and trap is not None and armed and not _trap_found(state, ref):
        _record_find(state, ref)
        events.append(
            TrapEvent(
                code="exploration.trap.found",
                trap_ref=ref,
                character_id=member.id,
                feature_id=target.public_id,
                narrative=trap.found_text or None,
            )
        )
    else:
        events.append(
            SearchCompletedEvent(code="exploration.search.nothing", character_id=member.id, kind="treasure_traps")
        )
    turn_events, _ = _spend_turn(session)
    events.extend(turn_events)
    return [], events


def _remove_trap_place(readings: _Readings, feature_id: str) -> tuple[Any, tuple[Rejection, ...], Sequence[str]]:
    """The cache's part of the `RemoveTreasureTrap` check: the resolved cache, its rejection, and who has tried it.

    The cache is `None` when `feature_id` names no treasure cache here whose trap the party has found.
    """
    state = readings.session.dungeon_state
    target = _resolve_current_feature(readings.session, feature_id, readings.feature_candidates())
    unknown = (Rejection(code="exploration.feature.unknown", params={"feature": feature_id}),)
    if target is None:
        return None, unknown, ()
    if target.guarded:
        return target, (Rejection(code="exploration.feature.guarded", params={"feature": feature_id}),), ()
    feature = target.feature
    if (
        feature is None
        or feature.kind != "treasure_cache"
        or feature.trap is None
        or target.ref is None
        or target.ref not in state.found_traps
    ):
        return None, unknown, ()
    # The party's belief answers, not the trap's true state, so a trap that changed while the party wasn't looking
    # reads as the party last saw it.
    if _known_trap_state(state, target.ref) in ("removed", "sprung"):
        return target, (Rejection(code="exploration.trap.already_resolved", params={"feature": feature_id}),), ()
    return target, (), state.removal_attempts.get(target.ref, ())


def _remove_trap_rejections(readings: _Readings, feature_id: str) -> dict[str, tuple[Any, Any, tuple[Rejection, ...]]]:
    """Return, for each member, the member, the resolved cache, and the rejections that their `RemoveTreasureTrap` gets.

    `_handle_remove_treasure_trap` asks for its one member, and the player view's
    `MapFeatureView.remove_trap_rejections` asks for the whole party, so the view and the command can't disagree. The
    checks for each member run in this order: whether a living member is a thief and can act, whether `feature_id`
    names a treasure cache where the party stands whose trap the party has found, whether the trap has been removed
    or has sprung, the party's light, and whether the member has tried to remove the trap before. A cache with no trap
    and a cache whose trap the party hasn't found get the same rejection, so the answer doesn't tell the players which
    one a cache is. The steps that read only the member run once for each member, in `_treasure_trap_member_rejections`.
    The cache and its trap are read the first time a member passes them, and once for all the members, so a command
    refused on a member step resolves no cache. The call draws nothing and changes nothing.

    Args:
        readings: The readings of the session, built for the thieves' ids.
        feature_id: The cache's `feature:` handle or raw id, as the command sends it.

    Returns:
        A triple for each id: the member, the resolved cache, and the rejections, empty when the handler would accept
            the command. The member or the cache is `None` when a check refuses before it resolves them.
    """
    answers: dict[str, tuple[Any, Any, tuple[Rejection, ...]]] = {}
    for character_id in readings.able:
        member, rejections = readings.member_answer("treasure_trap", character_id, _treasure_trap_member_rejections)
        if rejections:
            answers[character_id] = (member, None, rejections)
            continue
        target, feature_rejections, attempts = readings.once(
            ("remove_trap", feature_id), lambda: _remove_trap_place(readings, feature_id)
        )
        rejections = feature_rejections or readings.light_rejections(member, infravision_suffices=False)
        if not rejections and member.id in attempts:
            rejections = (Rejection(code="exploration.search.already_tried", params={"character": member.id}),)
        answers[character_id] = (member, target, rejections)
    return answers


def _handle_remove_treasure_trap(session, command: RemoveTreasureTrap) -> tuple[list[Rejection], list[Event]]:
    member, target, rejections = _remove_trap_rejections(
        _Readings(session, (command.character_id,)), command.feature_id
    )[command.character_id]
    if rejections:
        return list(rejections), []
    definition = member.definition
    feature = target.feature
    ref = target.ref
    state = session.dungeon_state
    attempts = state.removal_attempts.setdefault(ref, [])
    from osrlib.crawl.session import EXPLORATION_STREAM

    attempts.append(member.id)
    result = thief_skill_check(
        member, definition, "find_remove_treasure_traps", stream=session.streams.get(EXPLORATION_STREAM)
    )
    events: list[Event] = [
        DetectionRolledEvent(
            character_id=member.id, kind="treasure_traps", chance=result.chance, roll=result.roll, passed=result.passed
        )
    ]
    if ref in state.removed_traps or ref in state.sprung_traps:
        # The party believes the trap is there, but it changed while the party wasn't looking. The roll stands as for
        # any attempt, so the change never moves a draw, and its result is ignored: the thief finds no trap to take
        # out, and the players now know it's gone.
        _learn_trap(state, ref)
        events.append(
            SearchCompletedEvent(code="exploration.search.nothing", character_id=member.id, kind="treasure_traps")
        )
    elif result.passed:
        _learn_trap(state, ref)
        state.removed_traps.append(ref)
        events.append(
            TrapEvent(
                code="exploration.trap.removed", trap_ref=ref, character_id=member.id, feature_id=target.public_id
            )
        )
    elif not session.ruleset.failed_trap_removal_springs:
        _learn_trap(state, ref)
        # RAW says only "attempted once per trap". With failed_trap_removal_springs off, a
        # failure leaves the trap armed and found, and only this thief is barred from retrying.
        events.append(
            TrapEvent(
                code="exploration.trap.removal_failed",
                trap_ref=ref,
                character_id=member.id,
                feature_id=target.public_id,
            )
        )
    else:
        # With failed_trap_removal_springs on (the default), a failed removal springs the trap
        # on the thief, the classic reading. RAW says only "attempted once per trap".
        _learn_trap(state, ref)
        state.sprung_traps.append(ref)
        events.append(
            TrapEvent(
                code="exploration.trap.sprung",
                trap_ref=ref,
                character_id=member.id,
                feature_id=target.public_id,
                narrative=feature.trap.sprung_text or None,
            )
        )
        events.extend(_resolve_trap(session, feature.trap, triggerer=member))
    turn_events, _ = _spend_turn(session)
    events.extend(turn_events)
    return [], events

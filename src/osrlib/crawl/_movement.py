"""The commands that move the party around a dungeon, and between a dungeon and town.

They're `MoveParty`, `TurnParty`, `ReorderParty`, `SetPartyColumns`, `UseStairs`, `EnterDungeon`, and
`TravelToTown`. A step and a crossing both end in the arrival checks of `osrlib.crawl._arrival`.
"""

from osrlib.core.events import Event
from osrlib.core.validation import Rejection
from osrlib.crawl import _expeditions, _journey
from osrlib.crawl._arrival import (
    _boundary_events,
    _cannot_move_rejection,
    _enter_hooks,
    _keyed_encounter_check,
    _leave_trap_check,
    _relocate,
    _room_trap_check,
    _swing_shut,
)
from osrlib.crawl._doors import _door_state
from osrlib.crawl._gating import _gate_refusal, _gate_success, _pay_toll
from osrlib.crawl._hidden import _find_way_back, _passage_at, _transition_at
from osrlib.crawl._odometer import _accrue_movement
from osrlib.crawl._party_location import (
    _can_travel_to_town,
    _cell_ref,
    _dungeon_coords,
    _level,
    _location,
    _position,
)
from osrlib.crawl._treasure import _area_treasure_check
from osrlib.crawl.commands import (
    EnterDungeon,
    MoveParty,
    ReorderParty,
    SessionMode,
    SetPartyColumns,
    TravelToTown,
    TurnParty,
    UseStairs,
)
from osrlib.crawl.dungeon import Direction, EdgeKind, LevelSpec, PartyLocation, TransitionSpec, step
from osrlib.crawl.events import PartyColumnsSetEvent, PartyMovedEvent, PartyReorderedEvent


def _handle_move_party(session, command: MoveParty) -> tuple[list[Rejection], list[Event]]:
    level = _level(session)
    position = _position(session)
    if (stuck := _cannot_move_rejection(session)) is not None:
        return [stuck], []
    dungeon_id, level_number, _ = _dungeon_coords(session)
    passage = _passage_at(session, dungeon_id, level_number, level, position, command.direction)
    if passage is not None:
        return _cross_passage(session, passage)
    if not _step_passable(session, command.direction):
        return [Rejection(code="exploration.move.blocked", params={"direction": command.direction.value})], []

    target = step(position, command.direction)
    leave_events, cancelled = _leave_trap_check(session, dungeon_id, level_number, target)
    if cancelled:
        return [], leave_events
    old_area = level.area_at(position)
    state = session.dungeon_state
    explored_before = state.is_explored(_location(session).dungeon_id, _location(session).level_number, target)
    location = _location(session)
    state.location = PartyLocation(
        kind="dungeon",
        dungeon_id=location.dungeon_id,
        level_number=location.level_number,
        position=target,
        facing=command.direction,
    )
    events: list[Event] = [
        *leave_events,
        PartyMovedEvent(code="exploration.party.moved", x=target[0], y=target[1], facing=command.direction.value),
    ]
    events.extend(_arrive(session, position, old_area))
    events.extend(_accrue_movement(session, 10 if explored_before else 30))
    return [], events


def _arrive(session, from_position, old_area) -> list[Event]:
    """Run what a step does once the party stands on its new cell, and return the events.

    The cell is marked explored, then come the area entry, doors swinging shut behind the party, the cell's effects,
    the area's treasure and trap checks, and the area's own encounter, in that order. `MoveParty` calls this after
    each step, and so does a flight through a door when the encounter it fled ends, so the two arrivals can't
    differ. `from_position` is the cell the party stepped from, and `old_area` the area it stood in there. The
    caller charges any time the step takes.
    """
    location = _location(session)
    target = location.position
    session.dungeon_state.mark_explored(location.dungeon_id, location.level_number, target)
    events = _boundary_events(session, old_area, target)
    events.extend(_swing_shut(session.dungeon_state))
    events.extend(_enter_hooks(session))
    events.extend(_area_treasure_check(session))
    events.extend(_room_trap_check(session))
    events.extend(_keyed_encounter_check(session, entered_from=from_position))
    return events


def _step_passable(session, direction: Direction) -> bool:
    """Return whether the party can step from its cell through the edge on its `direction` side.

    An open edge lets the party through, and a door does when the party can see it and it stands open. `MoveParty`
    and the move back out of a keyed area after an evasion both ask this, so they agree on which edges pass.
    """
    edge = _level(session).edge(_position(session), direction)
    if edge.kind is EdgeKind.DOOR:
        state = _door_state(session, _position(session), direction)
        visible = edge.door.kind != "secret" or state.discovered
        return visible and state.open
    return edge.kind is EdgeKind.OPEN


def _cross_passage(session, passage: TransitionSpec) -> tuple[list[Rejection], list[Event]]:
    """Walk the party through a passage, in place of a step that the wall on its side would block.

    The gate is the last validation step, as it is for `UseStairs`: a refusal costs no
    draw, no time, and no item. The crossing reports what `UseStairs` reports for the
    same destination, then the step itself, and it costs what a step onto the landing
    cell costs.
    """
    refusal = _gate_refusal(session, passage.requires)
    if refusal is not None:
        params: dict[str, int | str | tuple[int | str, ...]] = {}
        if refusal:
            params["refusal"] = refusal
        return [Rejection(code="exploration.transition.gate_refused", params=params)], []
    explored_before = session.dungeon_state.is_explored(
        passage.to_dungeon_id, passage.to_level_number, passage.to_position
    )
    dungeon_id, level_number, _ = _dungeon_coords(session)
    leave_events, cancelled = _leave_trap_check(
        session, passage.to_dungeon_id, passage.to_level_number, passage.to_position
    )
    if cancelled:
        return [], leave_events
    _find_way_back(session, passage, dungeon_id, level_number)
    events = leave_events + _pay_toll(session, passage.requires)
    events.extend(
        _relocate(
            session,
            passage.to_dungeon_id,
            passage.to_level_number,
            passage.to_position,
            passage.to_facing,
            narrative=_gate_success(passage.requires),
            via="passage",
            transition_ref=_cell_ref(session, passage.position),
            walked=True,
        )
    )
    events.extend(_accrue_movement(session, 10 if explored_before else 30))
    return [], events


def _handle_turn_party(session, command: TurnParty) -> tuple[list[Rejection], list[Event]]:
    location = _location(session)
    position = _position(session)
    session.dungeon_state.location = location.model_copy(update={"facing": command.facing})
    return [], [
        PartyMovedEvent(code="exploration.party.turned", x=position[0], y=position[1], facing=command.facing.value)
    ]


def _handle_reorder_party(session, command: ReorderParty) -> tuple[list[Rejection], list[Event]]:
    by_id = {member.id for member in session.party.members}
    if sorted(command.order) != sorted(by_id):
        return [Rejection(code="exploration.party.bad_order")], []
    session.party.reorder(command.order)
    return [], [PartyReorderedEvent(order=tuple(command.order))]


def _most_columns(session) -> int:
    """The largest `SetPartyColumns` the session accepts: every member of the party, or the setting in force if larger.

    The dead count, because a dead member keeps a place in the party and can be raised, so a death never takes the
    setting in force out of bounds. A `RemoveMember` can leave fewer members than the setting, and the setting in
    force then stays sendable too.
    """
    return max(len(session.party.members), session.party.columns or 0)


def _party_columns_rejections(session, columns: int | None) -> list[Rejection]:
    """Why the session would refuse a `SetPartyColumns` with `columns` now, or nothing when it accepts one.

    The handler and the player view's `party_columns_rejections` both call this, so the view never offers a value the
    session refuses. The mode check is the one `GameSession.execute` makes first, with the same params. The call reads
    state and takes no draw.
    """
    if session.mode not in SetPartyColumns.allowed_modes:
        return [
            Rejection(
                code="session.command.wrong_mode",
                params={"command": SetPartyColumns.model_fields["command_type"].default, "mode": session.mode.value},
            )
        ]
    most = _most_columns(session)
    if columns is not None and not 1 <= columns <= most:
        return [Rejection(code="exploration.party.bad_columns", params={"columns": columns, "max_columns": most})]
    return []


def _handle_set_party_columns(session, command: SetPartyColumns) -> tuple[list[Rejection], list[Event]]:
    rejections = _party_columns_rejections(session, command.columns)
    if rejections:
        return rejections, []
    session.party.columns = command.columns
    return [], [PartyColumnsSetEvent(columns=command.columns)]


def _handle_use_stairs(session, command: UseStairs) -> tuple[list[Rejection], list[Event]]:
    """Take the transition on the party's cell, paying its gate's toll at the threshold.

    The gate is the last validation step: a refusal costs no draw, no time, and no
    item, and the toll is taken only once the crossing is certain. A room trap of the party's area that springs when
    the party leaves rolls next, and a spring that moves the party, leaves no one standing, or leaves the party unable
    to walk cancels the climb, with no toll and no time spent. The toll's event comes before the arrival's cascade.
    """
    if (stuck := _cannot_move_rejection(session)) is not None:
        return [stuck], []
    dungeon_id, level_number, position = _dungeon_coords(session)
    transition = _transition_at(session, dungeon_id, level_number, _level(session), position)
    if transition is None:
        return [Rejection(code="exploration.stairs.none")], []
    refusal = _gate_refusal(session, transition.requires)
    if refusal is not None:
        params: dict[str, int | str | tuple[int | str, ...]] = {}
        if refusal:
            params["refusal"] = refusal
        return [Rejection(code="exploration.transition.gate_refused", params=params)], []
    leave_events, cancelled = _leave_trap_check(
        session, transition.to_dungeon_id, transition.to_level_number, transition.to_position
    )
    if cancelled:
        return [], leave_events
    _find_way_back(session, transition, dungeon_id, level_number)
    events = leave_events + _pay_toll(session, transition.requires)
    events.extend(
        _relocate(
            session,
            transition.to_dungeon_id,
            transition.to_level_number,
            transition.to_position,
            transition.to_facing,
            narrative=_gate_success(transition.requires),
            via=transition.kind,
            # The cell the party leaves from, which is the cell the transition stands
            # on: the engine uses it to find the spec again, gate and all, on the far side.
            transition_ref=_cell_ref(session, transition.position),
        )
    )
    events.extend(_accrue_movement(session, 30))
    return [], events


def _entrance_level(session, dungeon_id: str) -> LevelSpec | None:
    """Return the level that the party comes in on, or `None` for an unknown dungeon or one with no entrance."""
    try:
        dungeon = session.adventure.dungeon(dungeon_id)
    except ValueError:
        return None
    return next((level for level in dungeon.levels if level.entrance is not None), None)


def _enter_dungeon_refusal(session, dungeon_id: str) -> Rejection | None:
    """Return why the party can't go into a dungeon from where it is, in town or on the road."""
    on_road = session.mode is SessionMode.TRAVELING
    if session._placed is not None and not on_road:
        return Rejection(code="travel.map.use_road")
    if (refusal := _expeditions._setting_out_refusal(session)) is not None:
        return refusal
    if on_road and not _journey._site_here(session, dungeon_id):
        # The players hear the same of a dungeon that's elsewhere, one that's hidden, and one that doesn't exist.
        return Rejection(code="travel.site.none_here", params={"dungeon": dungeon_id})
    if _entrance_level(session, dungeon_id) is None:
        return Rejection(code="session.command.unknown_location", params={"dungeon": dungeon_id})
    return None


def _handle_enter_dungeon(session, command: EnterDungeon) -> tuple[list[Rejection], list[Event]]:
    if (refusal := _enter_dungeon_refusal(session, command.dungeon_id)) is not None:
        return [refusal], []
    entrance_level = _entrance_level(session, command.dungeon_id)
    assert entrance_level is not None, "the check above found the entrance"
    events: list[Event] = []
    if session.mode is SessionMode.TRAVELING:
        _expeditions._join_expedition(session)
    else:
        # Record the starting value before travel so the award counts only the gain on this trip.
        session.snapshot_treasure()
        travel = session.adventure.town.travel_turns.get(command.dungeon_id, 0)
        events, _ = session.advance_turns(travel, field=False)
    session.mode = SessionMode.EXPLORING
    events.extend(
        _relocate(
            session,
            command.dungeon_id,
            entrance_level.number,
            entrance_level.entrance,
            Direction.NORTH,
            via="entrance",
        )
    )
    return [], events


def _handle_travel_to_town(session, command: TravelToTown) -> tuple[list[Rejection], list[Event]]:
    if session._placed is not None:
        return [Rejection(code="travel.map.use_road")], []
    if (stuck := _cannot_move_rejection(session)) is not None:
        return [stuck], []
    if not _can_travel_to_town(session):
        return [Rejection(code="exploration.travel.not_at_entrance")], []
    travel = session.adventure.town.travel_turns.get(_location(session).dungeon_id, 0)
    # The party is off the dungeon's level while it travels, and the arrival comes at the end.
    *events, arrival = _journey._enter_town(session, None)
    travel_events, _ = session.advance_turns(travel, field=False)
    events.extend(travel_events)
    events.append(arrival)
    events.extend(_expeditions._come_home(session, settle=True))
    return [], events

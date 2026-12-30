"""Doors in a tactical battle: a member opening or closing one, a monster opening one, and the field that follows.

A battle fought on a field the session built from the dungeon map has the field's door records (see
[`DerivedField`][osrlib.crawl.tactical.DerivedField]). A member opens or closes a door with
[`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction], which takes the checks of `OpenDoor` and `CloseDoor`
in their order, at the cell under the member's square. A monster opens a door as its action when its way to its goal
is shortest through it. Either way the dungeon's door state changes as the exploration commands change it, and the
field changes with it, through [`DerivedField.open_door`][osrlib.crawl.tactical.DerivedField.open_door] and
[`DerivedField.close_door`][osrlib.crawl.tactical.DerivedField.close_door].

The door state is the authority. After every accepted command the session brings the field into line with it, so a
door that a referee's `SetDoorState` or a spell opens or closes in a battle changes the battlefield too, and a save
whose field disagrees with the door states is refused on load. Nothing here draws a random number.
"""

from osrlib.core import tactical as _kernel
from osrlib.core.events import Event, Visibility
from osrlib.core.tactical import Battlefield, Facing, MoveProblem, Square
from osrlib.core.validation import Rejection
from osrlib.crawl import _doors
from osrlib.crawl._gating import _gate_success, _pay_toll
from osrlib.crawl._party_location import _level
from osrlib.crawl.dungeon import Direction, EdgeKind, Position
from osrlib.crawl.events import DoorEvent
from osrlib.crawl.tactical import DerivedField, FieldExit, TacticalBattle

_ACTIONS = ("open_door", "close_door")
"""The kinds of `TacticalAction` this module judges and resolves."""


class _DoorPlan:
    """An accepted door action: the door's reference, the cell and side it's named from, and what opening needs."""

    def __init__(self, ref: str, cell: Position, side: Direction, edge, *, holder=None, passer=None) -> None:
        self.ref = ref
        self.cell = cell
        self.side = side
        self.edge = edge
        self.holder = holder
        self.passer = passer


# ---------------------------------------------------------------------- the field's doors


def _records(field: DerivedField) -> list[tuple[str, Position, Direction]]:
    """Every door of the field, of the four kinds, as its reference, the cell it's named from, and its side."""
    found: list[tuple[str, Position, Direction]] = []
    for record in (*field.closed_doors, *field.open_doors, *field.door_exits):
        found.append((record.edge_ref, record.cell, record.direction))
    for record in field.exits:
        if record.door_ref is not None:
            found.append((record.door_ref, record.cell, record.direction))
    return found


def _set_field_door(grid: TacticalBattle, ref: str, opened: bool) -> None:
    """Open or close a door on the grid's field and battlefield. A door already in that state is left alone."""
    field = grid.field
    if field is None or field.door_is_open(ref) is opened:
        return
    field = field.open_door(ref) if opened else field.close_door(ref)
    grid.field = field
    grid.battlefield = field.battlefield


def _door_disagreements(session, grid: TacticalBattle) -> list[tuple[str, bool]]:
    """Each door of the grid's field whose state on the field isn't the dungeon's, with the dungeon's state.

    The dungeon's state is the door's `DoorState.open`, read as the exploration commands read it, so a door play
    hasn't touched reads as its authored `starts_open`. A secret door the party doesn't know of is a wall, as
    [`derive_field`][osrlib.crawl.tactical.derive_field] makes it, so it reads as shut whatever its state, as after a
    referee's `SetDoorState` hides a door again. The call reads only.
    """
    field = grid.field
    if field is None:
        return []
    found = []
    for ref, cell, direction in _records(field):
        opened = _doors._known_door(session, cell, direction) is not None and (
            _doors._door_state(session, cell, direction).open is True
        )
        if field.door_is_open(ref) is not opened:
            found.append((ref, opened))
    return found


def _sync_field(session) -> None:
    """Bring the open battle's field into line with the dungeon's door states, after any command.

    A referee's `SetDoorState`, or a spell that opens or closes a door, changes the door state alone, and the field
    follows here, before the order of the round moves on. The call draws nothing and emits nothing: the command that
    changed the door emitted its event.
    """
    battle = session.battle
    grid = battle.grid if battle is not None else None
    if grid is None or grid.field is None or session.dungeon_state.location.kind != "dungeon":
        return
    for ref, opened in _door_disagreements(session, grid):
        _set_field_door(grid, ref, opened)


# ---------------------------------------------------------------------- a member's door action


def _door_rejections(session, grid: TacticalBattle, member, action) -> tuple[list[Rejection], _DoorPlan | None]:
    """Judge a member's `open_door` or `close_door`, after the actor and turn checks, and return the plan.

    The checks come in this order: a member who flees, afraid or deserting, a member who declared a retreat, a
    battlefield a referee supplied, an action with no `door_side`, the phase under `"phases"`, the door on that
    side of the member's square, and then the checks `OpenDoor` or `CloseDoor` makes, at the cell under the
    member's square. The call reads state and takes no draw.
    """
    from osrlib.crawl._tactical_actions import _phase_rejection
    from osrlib.crawl._tactical_battle import _declared_move
    from osrlib.crawl.battle import _flight_refusal

    params: dict[str, int | str | tuple[int | str, ...]] = {"character": member.id}
    fleeing = _flight_refusal(session, member)
    if fleeing is not None:
        return [fleeing], None
    if _declared_move(grid, member.id) == "retreat":
        return [Rejection(code="tactical.action.retreating", params=params)], None
    field = grid.field
    if field is None:
        return [Rejection(code="tactical.door.supplied_field", params=params)], None
    side = action.door_side
    if side is None:
        return [Rejection(code="tactical.door.no_side", params=params)], None
    refused = _phase_rejection(session, grid, member.id, "movement")
    if refused is not None:
        return [refused], None
    square = grid.positions[member.id].square
    ref = field.door_on(square, side.value)
    if ref is None:
        return [Rejection(code="exploration.door.no_door", params={"direction": side.value})], None
    cell = field.cell_of(square)
    if action.action == "open_door":
        rejections, door = _doors._open_door_rejections(session, cell, side)
        if door is None:
            return rejections, None
        edge, holder, passer = door
        state = _doors._door_state(session, cell, side)
        # In a battle the member at the door turns its key and passes its wizard lock, not a member elsewhere.
        if holder is not None and not _carries(member, edge.door.key_item_id):
            return [Rejection(code="exploration.door.locked")], None
        if passer is not None and not _passes(member, state):
            return [Rejection(code="exploration.door.locked")], None
        return [], _DoorPlan(
            ref, cell, side, edge, holder=member if holder else None, passer=member if passer else None
        )
    rejections, edge = _doors._close_door_rejections(session, cell, side)
    if edge is None:
        return rejections, None
    return [], _DoorPlan(ref, cell, side, edge)


def _carries(member, key: str | None) -> bool:
    """Whether `member` carries the door's key, in their pack or in their hand."""
    from osrlib.crawl.gates import first_holder

    return key is not None and first_holder([member], key) is member


def _passes(member, state) -> bool:
    """Whether `member` passes the door's *wizard lock*, by the rule `_doors._wizard_lock_passer` applies to the party.

    The OSE SRD's *Wizard Lock* page lets the caster pass, and "Magic-using characters 3 or more levels higher than the
    caster of wizard lock".
    """
    from osrlib.core.spells import caster_profile

    if state.wizard_lock_caster_id is not None and member.id == state.wizard_lock_caster_id:
        return True
    profile = caster_profile(member.definition)
    return profile is not None and profile.kind == "arcane" and member.level >= state.wizard_lock_level + 3


def _door_traps(session, member, cell: Position, side: Direction) -> list[Event]:
    """Roll the open-trigger room traps of the door a member opened in a battle, on the member alone.

    It runs `_arrival._door_trap_check`'s procedure at the door's cell, with its spring die and its effect on the
    exploration stream, for each trap that lands on the one creature who springs it, with the member as that creature.
    A trap that lands on the whole party, or whose effect would move the party, doesn't spring in a battle and stays
    armed, because the party is spread across the field and the fight goes on where it stands.
    """
    from osrlib.crawl import _arrival
    from osrlib.crawl.dungeon import edge_ref

    location = session.dungeon_state.location
    dungeon_id, level_number = location.dungeon_id, location.level_number
    state = session.dungeon_state
    events: list[Event] = []
    for area in _arrival._areas_at_door(_level(session), cell, side):
        trap = area.trap
        if trap is None or trap.trigger != "open" or trap.affects != "triggerer" or trap.effect.transition is not None:
            continue
        trap_ref = f"{dungeon_id}:{level_number}:{area.id}"
        if trap_ref in state.sprung_traps or _arrival._trap_found(state, trap_ref) or trap_ref in state.removed_traps:
            continue
        if member not in _arrival._walkers(session):
            break
        spring_events, sprung, _ = _arrival._spring_check(
            session,
            trap,
            trap_ref,
            triggerer=member,
            area_handle=_arrival._area_handle(session, dungeon_id, level_number, area.id),
            direction=side,
        )
        if sprung:
            _arrival._record_trap_door(session, trap_ref, edge_ref(dungeon_id, level_number, cell, side))
        events.extend(spring_events)
    return events


def _resolve_door(session, grid: TacticalBattle, member, action, plan: _DoorPlan) -> list[Event]:
    """Open or close the door of an accepted action, as `OpenDoor` or `CloseDoor` does, and change the field."""
    x, y = plan.cell
    if action.action == "close_door":
        stored = _doors._materialize_door(session, plan.cell, plan.side)
        stored.open = False
        _doors._learn_not_locked(plan.edge, stored)
        _set_field_door(grid, plan.ref, False)
        return [DoorEvent(code="exploration.door.closed", x=x, y=y, direction=plan.side.value, character_id=member.id)]
    # The key turns first, and the toll is paid at the threshold, as for an `OpenDoor`.
    events: list[Event] = _doors._turn_key(session, plan.cell, plan.side, plan.holder)
    events.extend(_doors._pass_wizard_lock(session, plan.cell, plan.side, plan.passer))
    events.extend(_pay_toll(session, plan.edge.door.requires))
    stored = _doors._materialize_door(session, plan.cell, plan.side)
    stored.open = True
    stored.opened_by_party = True
    stored.known_stuck = False
    stored.lock_observation = None
    _doors._learn_not_locked(plan.edge, stored)
    _set_field_door(grid, plan.ref, True)
    events.append(
        DoorEvent(
            code="exploration.door.opened",
            x=x,
            y=y,
            direction=plan.side.value,
            character_id=member.id,
            narrative=_gate_success(plan.edge.door.requires),
        )
    )
    events.extend(_door_traps(session, member, plan.cell, plan.side))
    return events


# ---------------------------------------------------------------------- monsters and doors


def _monster_can_open(session, cell: Position, direction: Direction, monster) -> bool:
    """Whether `monster` can open the shut door on side `direction` of `cell`, by the chase's test.

    The OSE SRD's Dungeon Adventuring page says "Monsters that live in the dungeon can usually open doors (even stuck
    doors), unless they are blocked, magically closed, or wedged shut with spikes." The test is the one
    `encounter._door_check` makes of a pursuer: a wedged door stops it, a *wizard lock* stops it unless it passes the
    lock, and a *hold portal* stops it unless it has the Hit Dice to break the hold. A lock and a gate don't stop it,
    as they don't stop a pursuer. A secret door the party hasn't found is a wall on the field, so it's a wall to the
    monster too. The call reads only.
    """
    from osrlib.crawl import encounter as encounter_module

    if _doors._known_door(session, cell, direction) is None:
        return False
    state = _doors._door_state(session, cell, direction)
    if state.open or state.wedged:
        return False
    if state.wizard_lock_level is not None and not encounter_module._passes_wizard_lock(
        monster, state.wizard_lock_level
    ):
        return False
    return not (
        _doors._held(session, state) and not encounter_module._breaks_hold(monster, state.hold_caster_level or 1)
    )


def _planning(session, grid: TacticalBattle, monster_id: str, *, flee: bool) -> tuple[Battlefield, dict[str, str]]:
    """The battlefield a monster plans its way on, and the square edges of the doors it would open, by reference.

    It's the grid's battlefield with every shut door between two cells of the field that a monster can open taken out
    of the walls. For a monster that flees, every door exit it can open is an exit too. A field with no such door
    plans on the grid's own battlefield. The call reads only.
    """
    field = grid.field
    monster = session.combatant(monster_id)
    if field is None or monster is None:
        return grid.battlefield, {}
    doors: dict[str, str] = {}
    walls = set(grid.battlefield.walls)
    exits = set(grid.battlefield.exits)
    for record in field.closed_doors:
        if _monster_can_open(session, record.cell, record.direction, monster):
            walls.difference_update(record.square_edges)
            doors.update(dict.fromkeys(record.square_edges, record.edge_ref))
    if flee:
        for record in field.door_exits:
            if _monster_can_open(session, record.cell, record.direction, monster):
                exits.update(record.square_edges)
                doors.update(dict.fromkeys(record.square_edges, record.edge_ref))
    if not doors:
        return grid.battlefield, {}
    return grid.battlefield.model_copy(update={"walls": tuple(walls), "exits": tuple(exits)}), doors


def _door_at_step(grid: TacticalBattle, doors: dict[str, str], a: Square, b: Square) -> str | None:
    """The door a step from `a` to `b` is stopped by on the grid, when it touches `a`, else `None`.

    The step is stopped by a wall or a cut corner on the grid's battlefield that the planning battlefield doesn't
    have, which is a door. A straight step crosses the door on that side of `a`. A diagonal step is stopped by a door
    on either of the two sides of `a` it passes, north or south first. A door that stops a diagonal step without
    touching `a` gives `None`.
    """
    facing = _kernel.facing_toward(a, b)
    if _kernel.check_step(grid.battlefield, a, facing) not in (MoveProblem.WALL, MoveProblem.CUT_CORNER):
        return None
    dx, dy = facing.vector
    sides = [facing] if not facing.is_diagonal else [Facing.NORTH if dy < 0 else Facing.SOUTH]
    if facing.is_diagonal:
        sides.append(Facing.WEST if dx < 0 else Facing.EAST)
    for side in sides:
        ref = doors.get(_kernel.edge_key(a, side))
        if ref is not None:
            return ref
    return None


def _stops(grid: TacticalBattle, path: list[Square]) -> int | None:
    """The index of the first step of `path` that the grid's battlefield refuses as a wall or a cut corner."""
    for index in range(1, len(path)):
        facing = _kernel.facing_toward(path[index - 1], path[index])
        if _kernel.check_step(grid.battlefield, path[index - 1], facing) in (MoveProblem.WALL, MoveProblem.CUT_CORNER):
            return index
    return None


def _to_door(
    session, grid: TacticalBattle, monster_id: str, path: list[Square], doors: dict[str, str]
) -> tuple[list[Square] | None, str | None, bool]:
    """Cut a path planned through doors at the first door the grid shuts, and name the door.

    Returns the part of the path up to the square before the door, the door, and whether the plan holds. The plan
    doesn't hold when the door that stops the path doesn't touch the square the monster would stand on, or that
    square holds a fellow combatant, where nobody stops. The caller then plans on the grid's own battlefield.
    """
    from osrlib.crawl._tactical_battle import _present, _sides

    index = _stops(grid, path)
    if index is None:
        return path, None, True
    door = _door_at_step(grid, doors, path[index - 1], path[index])
    allies, _ = _sides(session, _present(session, grid), monster_id)
    if door is None or path[index - 1] in set(allies.values()):
        return None, None, False
    walked = path[:index]
    return (walked if len(walked) > 1 else None), door, True


def _cut(session, grid: TacticalBattle, monster_id: str, path: list[Square]) -> list[Square]:
    """`path` cut to what the monster's budget pays for, and back off a fellow combatant's square, as a move is."""
    from osrlib.crawl._tactical_battle import _budget, _present, _sides

    budget = _budget(session, monster_id, None)
    walked = [path[0]]
    spent = 0
    for square in path[1:]:
        spent += _kernel.distance_points(walked[-1], square)
        if spent > budget:
            break
        walked.append(square)
    allies, _ = _sides(session, _present(session, grid), monster_id)
    taken = set(allies.values())
    while len(walked) > 1 and walked[-1] in taken:
        walked.pop()
    return walked


def _monster_route(session, grid: TacticalBattle, monster_id: str) -> tuple[list[Square] | None, str | None]:
    """A fighting monster's move, through the doors it can open: the path to walk, and the door to open after it.

    The monster plans its move as `_tactical_turns._monster_path` does, on the battlefield of `_planning`, so it
    heads for a member it would see and reach with the doors open. When the way is shortest through a shut door, it
    walks toward the square before the door, as far as its budget pays for, and the door comes back only when it
    gets there, to open as its action. The call reads only.
    """
    from osrlib.crawl._tactical_turns import _monster_path

    planning, doors = _planning(session, grid, monster_id, flee=False)
    if not doors:
        return _monster_path(session, grid, monster_id), None
    route = _monster_path(session, grid, monster_id, battlefield=planning, whole=True)
    if route is None:
        return None, None
    to_door, door, holds = _to_door(session, grid, monster_id, route, doors)
    if not holds:
        return _monster_path(session, grid, monster_id), None
    if door is None:
        return _monster_path(session, grid, monster_id, battlefield=planning), None
    target = to_door or route[:1]
    walked = _cut(session, grid, monster_id, target)
    arrived = walked[-1] == target[-1]
    return (walked if len(walked) > 1 else None), (door if arrived else None)


def _monster_flight(session, grid: TacticalBattle, monster_id: str) -> tuple[list[Square], str, str | None] | None:
    """A fleeing monster's way out, through the doors it can open: the path, the exit's key, and a door to open.

    The monster looks for its exit as `_tactical_actions._flight` does, on the battlefield of `_planning` for a
    monster that flees, so a door exit it can open counts as an exit. When the way is shortest through a shut door,
    or ends at a shut door exit, the door is the one it opens when it gets to the end of the path. `None` when it
    has no way out. The call reads only.
    """
    from osrlib.crawl._tactical_actions import _flight

    planning, doors = _planning(session, grid, monster_id, flee=True)
    if not doors:
        way = _flight(session, grid, monster_id)
        return None if way is None else (way[0], way[1], None)
    way = _flight(session, grid, monster_id, battlefield=planning)
    if way is None:
        return None
    path, exit_key = way
    walked, door, holds = _to_door(session, grid, monster_id, path, doors)
    if not holds:
        way = _flight(session, grid, monster_id)
        return None if way is None else (way[0], way[1], None)
    if door is not None:
        return (walked or path[:1]), exit_key, door
    if exit_key not in grid.battlefield.exits:
        return path, exit_key, doors.get(exit_key)
    return path, exit_key, None


def _monster_opens(session, grid: TacticalBattle, monster_id: str, ref: str) -> list[Event]:
    """A monster opens a shut door as its action: the dungeon's door state, the field, and the door's event.

    The door opens as one the party didn't open, so it doesn't swing shut behind the party, whoever opened it before.
    A stuck door is freed for good under the ruleset's `forced_doors_stay_unstuck`, as one the party forces is.
    A held door's hold ends, as when a pursuer breaks it, with a referee `exploration.door.hold_broken` event that
    names the monster. The events name the door from the cell its reference names, and the players get the
    `exploration.door.opened` one when they see the monster or a square beside the door. Opening a door springs no
    trap.
    """
    from osrlib.crawl._tactical_battle import _seen_monsters, _seen_squares

    field = grid.field
    if field is None:  # unreachable: a monster plans through doors only on a field with door records
        return []
    cell, direction = next((cell, side) for found, cell, side in _records(field) if found == ref)
    stored = _doors._materialize_door(session, cell, direction)
    events: list[Event] = []
    if _doors._held(session, stored):
        _doors._end_hold(stored)
        events.append(
            DoorEvent(
                code="exploration.door.hold_broken",
                x=cell[0],
                y=cell[1],
                direction=direction.value,
                character_id=monster_id,
                visibility=Visibility.REFEREE,
            )
        )
    stored.open = True
    stored.opened_by_party = False
    _doors._work_loose(session, _level(session).edge(cell, direction), stored)
    seen = _seen_squares(session, grid)
    shown = monster_id in _seen_monsters(session, grid) or (
        seen is None or any(square in seen for square in field.door_squares(ref))
    )
    _set_field_door(grid, ref, True)
    events.append(
        DoorEvent(
            code="exploration.door.opened",
            x=cell[0],
            y=cell[1],
            direction=direction.value,
            visibility=Visibility.PLAYER if shown else Visibility.REFEREE,
        )
    )
    return events


# ---------------------------------------------------------------------- the party's flight through a door


def _shut_behind(session, grid: TacticalBattle, record: FieldExit) -> list[Event]:
    """Shut the door a fleeing party left the field through, as an `Evade` through a door shuts it.

    The party stands on the exit's cell by then. A door that's wedged stays open, as `CloseDoor` leaves it, and an
    exit across open floor has no door to shut.
    """
    from osrlib.crawl import encounter as encounter_module

    if record.door_ref is None:
        return []
    state = _doors._door_state(session, record.cell, record.direction)
    if not state.open or state.wedged:
        return []
    return encounter_module._shut_flight_door(session, record.direction)


def _field_problems(session, grid: TacticalBattle) -> list[str]:
    """A message for each way a saved grid's field disagrees with the battlefield, the level, or the door states.

    The field's battlefield is the grid's, the field is of the party's level, each door record names a door of the
    level, and each door is open on the field exactly when the dungeon's door state says it's open. A session never
    saves a field that disagrees, because it brings the field into line after every command. The call reads only.
    """
    field = grid.field
    if field is None:
        return []
    problems = []
    if field.battlefield != grid.battlefield:
        problems.append("battle grid battlefield isn't the battlefield of its field")
    location = session.dungeon_state.location
    dungeon = next((found for found in session.adventure.dungeons if found.id == field.dungeon_id), None)
    level = next((found for found in dungeon.levels if found.number == field.level_number), None) if dungeon else None
    here = (location.dungeon_id, location.level_number) if location.kind == "dungeon" else None
    if level is None or here != (field.dungeon_id, field.level_number):
        problems.append(
            f"battle grid field is of level {field.level_number} of {field.dungeon_id!r}, which isn't the party's level"
        )
        return problems
    for ref, cell, direction in _records(field):
        if not level.in_bounds(cell) or level.edge(cell, direction).kind is not EdgeKind.DOOR:
            problems.append(f"battle grid field has the door {ref!r}, which is no door of the level")
    if problems:
        return problems
    for ref, opened in _door_disagreements(session, grid):
        problems.append(
            f"battle grid field has the door {ref!r} {'closed' if opened else 'open'}, and the door state has it "
            f"{'open' if opened else 'closed'}"
        )
    return problems

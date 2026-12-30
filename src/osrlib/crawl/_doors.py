"""The door commands, and the door state they read and change.

A door gets an entry in `DungeonState.doors` the first time a command or the referee changes it. Until then, the
helpers here read a default built from the door's authored spec, so reading a door never changes the state.
"""

from collections.abc import Mapping, Sequence
from typing import Any

from osrlib.core.classes import detection_chance, detection_check, thief_skill_check
from osrlib.core.combat import incapacitated
from osrlib.core.events import Event, Visibility
from osrlib.core.items import _item_name_fields
from osrlib.core.spells import caster_profile
from osrlib.core.validation import Rejection
from osrlib.crawl._arrival import _door_trap_check, _monsters_home
from osrlib.crawl._gating import _gate_refusal, _gate_success, _pay_toll
from osrlib.crawl._odometer import _spend_turn
from osrlib.crawl._party_location import _area_ref, _dungeon_coords, _edge_ref, _level, _position
from osrlib.crawl._party_members import _consume_item, _consumed_item_id, _find_item, _member_able, _weakened_rejection
from osrlib.crawl._readings import _Readings
from osrlib.crawl.commands import CloseDoor, ForceDoor, ListenAtDoor, OpenDoor, PickLock, WedgeDoor
from osrlib.crawl.dungeon import Direction, DoorState, EdgeKind, Position, door_ref, edge_ref, step
from osrlib.crawl.events import DetectionRolledEvent, DoorEvent, ItemConsumedEvent, ListenedEvent
from osrlib.crawl.gates import first_holder


def _seed(edge, state: DoorState) -> DoorState:
    """Apply the authored `starts_open` and `wizard_lock_level` to a fresh overlay entry."""
    if edge.kind is EdgeKind.DOOR:
        if edge.door.starts_open:
            state.open = True
        if edge.door.wizard_lock_level is not None:
            state.wizard_lock_level = edge.door.wizard_lock_level
    return state


def _new_door_state(adventure, ref: str) -> DoorState:
    """A new state for the door at `ref`, seeded from its authored spec and never stored.

    [`DungeonState.door`][osrlib.crawl.dungeon.DungeonState.door] calls this for a door with no
    entry, so the state it returns reads the same as the entry `_store_door_state` would store. A
    reference that names no door in the adventure gets an all-`False` state.

    Args:
        adventure (osrlib.crawl.adventure.Adventure): The session's adventure.
        ref: The door's [`edge_ref`][osrlib.crawl.dungeon.edge_ref].

    Returns:
        A new state, with `open` set when the door starts open and `wizard_lock_level` set from the door's `DoorSpec`.
    """
    try:
        dungeon_id, level_number, cell, side = ref.rsplit(":", 3)
        level = adventure.dungeon(dungeon_id).level(int(level_number))
    except ValueError:
        return DoorState()
    edge = level.edges.get(f"{cell}:{side}")
    return DoorState() if edge is None else _seed(edge, DoorState())


def _read_door_state(session, edge, ref: str) -> DoorState:
    """The overlay entry for one door, for reading, never stored.

    A door that has never been operated has no entry, so this returns a transient default
    seeded from the authored spec, which reads identically to the entry an
    operation would store. Reading never writes, so a refused command leaves the
    overlay exactly as it found it.

    Args:
        session (osrlib.crawl.session.GameSession): The running session.
        edge (osrlib.crawl.dungeon.Edge): The authored edge the door sits on.
        ref: The door's [`edge_ref`][osrlib.crawl.dungeon.edge_ref].

    Returns:
        The stored entry when one exists, else a transient seeded default.
    """
    state = session.dungeon_state.doors.get(ref)
    return state if state is not None else _seed(edge, DoorState())


def _store_door_state(session, edge, ref: str) -> DoorState:
    """The overlay entry for one door, for writing, created and seeded on first touch.

    Every mutation of a door goes through here: opening, closing, wedging,
    unlocking, discovering a secret door, and the referee's door writes. The
    authored `starts_open` seeds only a brand-new entry, so materializing a door
    that is already stored never rewrites what play did to it.

    Args:
        session (osrlib.crawl.session.GameSession): The running session.
        edge (osrlib.crawl.dungeon.Edge): The authored edge the door sits on.
        ref: The door's [`edge_ref`][osrlib.crawl.dungeon.edge_ref].

    Returns:
        The stored, mutable entry.
    """
    state = session.dungeon_state.doors.get(ref)
    if state is None:
        state = _seed(edge, DoorState())
        session.dungeon_state.doors[ref] = state
    return state


def _door_key(session, position: Position, direction: Direction) -> str:
    """The `DungeonState.doors` key of the edge on one side of `position`, on the party's level."""
    dungeon_id, level_number, _ = _dungeon_coords(session)
    return edge_ref(dungeon_id, level_number, position, direction)


def _door_state(session, position: Position, direction: Direction) -> DoorState:
    """The read-only overlay entry for the door on one side of the cell at `position`, on the party's level."""
    edge = _level(session).edge(position, direction)
    return _read_door_state(session, edge, _door_key(session, position, direction))


def _materialize_door(session, position: Position, direction: Direction) -> DoorState:
    """The stored overlay entry for the door on one side of the cell at `position`, on the party's level.

    When the party forces or opens a door, the handler sets `opened_by_party` on
    this entry, and the code that swings doors shut behind the party reads that flag.
    """
    edge = _level(session).edge(position, direction)
    return _store_door_state(session, edge, _door_key(session, position, direction))


def _known_door(session, position: Position, direction: Direction):
    """Return `(edge, state)` when a known door is on side `direction` of the cell at `position`, else `None`.

    An undiscovered secret door is a wall to the party. A command against it is
    rejected exactly as one against blank stone, so the rejection doesn't reveal the door.
    """
    edge = _level(session).edge(position, direction)
    if edge.kind is not EdgeKind.DOOR:
        return None
    state = _read_door_state(session, edge, _door_key(session, position, direction))
    if edge.door.kind == "secret" and not state.discovered:
        return None
    return edge, state


def _learn_not_locked(edge, stored: DoorState) -> None:
    """Record that the party has learned a door with no lock isn't locked, as a command past the lock check shows.

    A lock stops either command, so an `OpenDoor` that opens the door, or a `ForceDoor` attempt at
    a stuck door, shows the party that the door isn't locked. A `CloseDoor` shows it too, because the party saw the
    open door's edge. A door with a lock isn't marked: its `unlocked` is what
    the party knows, and a referee's `SetDoorState` can lock it again.
    """
    if not edge.door.locked:
        stored.known_not_locked = True


def _lock_holder(session, edge, state: DoorState):
    """Whether the door's lock keeps it shut, and who turns its key: `(locked, turner)`.

    The key counts wherever it is in the party, as a gate's item does, in a dead member's pack too, so a key that
    rides a corpse still opens its door. The lock keeps the door shut while the door is locked and not unlocked, and
    either no member carries the key that [`DoorSpec.key_item_id`][osrlib.crawl.dungeon.DoorSpec.key_item_id] names
    or no member can act to turn it. The turner is the member who carries the key when that member can act, and
    otherwise the first member in marching order who can: a dead, paralysed, petrified, or sleeping member can't. It's
    `None` when the lock is already open or the door has no key. The call reads only, so a refusal after it changes
    nothing.
    """
    if not edge.door.locked or state.unlocked:
        return False, None
    key = edge.door.key_item_id
    holder = None if key is None else first_holder(session.party.members, key)
    if holder is None:
        return True, None
    if incapacitated(holder):
        holder = next((member for member in session.party.members if not incapacitated(member)), None)
    return holder is None, holder


def _turn_key(session, position: Position, direction: Direction, holder) -> list[Event]:
    """Unlock the door on side `direction` of `position` with the key `holder` carries, and return the event."""
    if holder is None:
        return []
    stored = _materialize_door(session, position, direction)
    stored.unlocked = True
    stored.lock_observation = None
    x, y = position
    return [DoorEvent(code="exploration.door.unlocked", x=x, y=y, direction=direction.value, character_id=holder.id)]


def _sticks(edge, state: DoorState) -> bool:
    """Whether the door is stuck when it's shut: its author wrote it stuck, and nothing has worked it loose for good."""
    return edge.door.stuck and not state.unstuck


def _work_loose(session, edge, stored: DoorState) -> None:
    """Record that a stuck door was opened by effort or magic, so it doesn't stick again under the table's ruling.

    Everything in play that opens a door while it's stuck calls this: a `ForceDoor` that succeeds or breaks a hold, a
    *knock*, and a monster in a chase or a tactical battle. A referee's `SetDoorState` doesn't, because it changes only
    the fields it names, so a stuck portcullis that a lever raises is stuck again once it drops. The fact is recorded
    only under [`Ruleset.forced_doors_stay_unstuck`][osrlib.core.ruleset.Ruleset.forced_doors_stay_unstuck]. With the
    flag off the door does stick again, so a record would be false, and a save from before the flag would differ from
    a replay of its command log.
    """
    stored.known_stuck = False
    stored.lock_observation = None
    if edge.door.stuck and session.ruleset.forced_doors_stay_unstuck:
        stored.unstuck = True


def _held(session, state: DoorState) -> bool:
    """Whether a *hold portal* holds the door now: the clock hasn't reached the round the hold ends."""
    return state.held_until_round is not None and session.clock.rounds < state.held_until_round


def _end_hold(state: DoorState) -> None:
    """End the door's *hold portal*, as a *knock* or a member who breaks it does."""
    state.held_until_round = None
    state.hold_caster_level = None
    state.known_held = False


def _ref_event(
    ref: str,
    code: str,
    *,
    known: bool,
    at: tuple[tuple[int, int], Direction] | None = None,
    located: bool = False,
) -> DoorEvent:
    """A door event for the door at the edge reference `ref`: a player event when the party knew of what changed.

    The event names the door from `at`, a cell and the side of it the door is on, or else from the cell on the
    door's south or east side, as a door that swings shut is named. With `located`, it also names the door's dungeon
    and level, for an event that can happen where the party isn't.
    """
    if at is None:
        _, _, cell, side = ref.rsplit(":", 3)
        x_text, y_text = cell.split(",", 1)
        position, side_name = (int(x_text), int(y_text)), side
    else:
        position, side_name = at[0], at[1].value
    dungeon_id, level_text, _, _ = ref.rsplit(":", 3)
    return DoorEvent(
        code=code,
        x=position[0],
        y=position[1],
        direction=side_name,
        visibility=Visibility.PLAYER if known else Visibility.REFEREE,
        dungeon_id=dungeon_id if located else None,
        level_number=int(level_text) if located else None,
    )


def _expire_holds(session) -> list[Event]:
    """End each *hold portal* whose last round the clock has reached, and return a `hold_ended` event for each.

    `GameSession.advance_rounds` calls this after every advance, wherever the party is, so a hold ends on time on
    another level or while the party is in town. The event is a player event when the party knew of the hold, and a
    referee event otherwise, and it names the door's dungeon and level. The session keeps the references of the doors
    that a hold may end on, so an advance where no door is held reads no door and draws nothing.
    """
    held = session._held_door_refs
    if not held:
        return []
    events: list[Event] = []
    # The stored doors give the order, so a loaded save, whose set is rebuilt from them, ends holds in the same order
    # as the session that wrote it.
    for ref, state in session.dungeon_state.doors.items():
        if ref not in held:
            continue
        if state.held_until_round is None:
            held.discard(ref)
            continue
        if session.clock.rounds < state.held_until_round:
            continue
        known = state.known_held
        _end_hold(state)
        held.discard(ref)
        events.append(_ref_event(ref, "exploration.door.hold_ended", known=known, located=True))
    return events


def _dispel_doors(session, cell: str, caster_level: int, pct_per_level: int) -> list[Event]:
    """*Dispel magic* at a cell: end the holds and wizard locks on the doors on the cell's sides, and return the events.

    The OSE SRD's *Dispel Magic* "ends spell effects within a 20' cube area", and a cast at a cell centres that cube
    on the cell, so it covers the four doors on the cell's sides, a secret door the party hasn't found included.
    Each hold and each wizard lock is a spell effect of its caster's level, so it gets the roll a ledger effect gets:
    "Effects created by lower level casters are automatically dispelled. Effects created by higher level casters have
    a 5% chance per level difference of not being dispelled." A hold or a lock of a higher-level caster takes one d%
    on the magic stream, in the order north, east, south, west, the hold before the lock, and nothing else is rolled.
    An ended hold reports `exploration.door.hold_ended`, and an ended lock `exploration.door.wizard_lock_dispelled`,
    each a player event when the party knew of it and a referee event otherwise.
    """
    from osrlib.core.dice import roll
    from osrlib.core.spells import MAGIC_STREAM
    from osrlib.crawl._feature_handles import _parse_cell_location

    parsed = _parse_cell_location(session, cell)
    if parsed is None:
        return []
    dungeon_id, level_number, position = parsed
    level = session.adventure.dungeon(dungeon_id).level(level_number)

    def survives(effect_level: int) -> bool:
        if effect_level <= caster_level:
            return False
        chance = pct_per_level * (effect_level - caster_level)
        return roll("d%", session.streams.get(MAGIC_STREAM)).total <= chance

    events: list[Event] = []
    for direction in Direction:
        edge = level.edge(position, direction)
        if edge.kind is not EdgeKind.DOOR:
            continue
        ref = edge_ref(dungeon_id, level_number, position, direction)
        state = _read_door_state(session, edge, ref)
        if _held(session, state) and not survives(state.hold_caster_level or 1):
            stored = _store_door_state(session, edge, ref)
            known = stored.known_held
            _end_hold(stored)
            events.append(_ref_event(ref, "exploration.door.hold_ended", known=known, at=(position, direction)))
        if state.wizard_lock_level is not None and not survives(state.wizard_lock_level):
            stored = _store_door_state(session, edge, ref)
            known = _lift_wizard_lock(session, ref, stored)
            events.append(
                _ref_event(ref, "exploration.door.wizard_lock_dispelled", known=known, at=(position, direction))
            )
    return events


def _lift_wizard_lock(session, ref: str, state: DoorState) -> bool:
    """Lift the door's *wizard lock*, and return whether the party knew of it.

    A pick at the lock while the party didn't know of it was recorded as a failed pick, which locks the thief out of
    the door. When the party knows of the lock as it's lifted, those attempts are given back, because the players
    already know they were made against the wizard lock, so the refund tells them nothing new. When the party doesn't
    know of it, the attempts stay used: a refund would show that something about the door had changed.
    """
    known = state.known_wizard_locked
    if known:
        if state.lock_observation == "under_wizard_lock":
            state.lock_observation = None
        failures = session.dungeon_state.lock_failures.get(ref, {})
        for member_id, level in state.wizard_lock_pick_failures.items():
            if failures.get(member_id) == level:
                del failures[member_id]
        if not failures:
            session.dungeon_state.lock_failures.pop(ref, None)
    state.wizard_lock_level = None
    state.wizard_lock_caster_id = None
    state.known_wizard_locked = False
    state.wizard_lock_pick_failures = {}
    return known


def _wizard_lock_passer(session, state: DoorState):
    """The first living member in marching order who passes the door's *wizard lock*, or `None`.

    The OSE SRD's *wizard lock* lets two kinds of character pass: "The caster: Can freely pass through any portals
    locked by their own spell", and "Higher level casters: Magic-using characters 3 or more levels higher than the
    caster of wizard lock may pass." A magic-using character is a member whose class casts arcane spells. A door with
    no wizard lock returns `None`.
    """
    level = state.wizard_lock_level
    if level is None:
        return None
    for member in session.party.living_members():
        if state.wizard_lock_caster_id is not None and member.id == state.wizard_lock_caster_id:
            return member
        profile = caster_profile(member.definition)
        if profile is not None and profile.kind == "arcane" and member.level >= level + 3:
            return member
    return None


def _lock_refusal(session, edge, state: DoorState):
    """The lock checks of `OpenDoor` and `ForceDoor`: `(refused, key_holder, passer)`.

    The door's lock refuses while it's locked and no member carries its key, and its *wizard lock* refuses
    while no living member passes it. Both refuse with `exploration.door.locked`, so the party can't tell a wizard lock
    from a lock by trying the door. The call reads only.
    """
    locked, holder = _lock_holder(session, edge, state)
    if locked:
        return True, None, None
    if state.wizard_lock_level is None:
        return False, holder, None
    passer = _wizard_lock_passer(session, state)
    return passer is None, holder, passer


def _pass_wizard_lock(session, position: Position, direction: Direction, passer) -> list[Event]:
    """Record that `passer` passed the wizard lock of the door on side `direction` of `position`, and say so."""
    if passer is None:
        return []
    _materialize_door(session, position, direction).known_wizard_locked = True
    x, y = position
    return [
        DoorEvent(
            code="exploration.door.wizard_lock_passed", x=x, y=y, direction=direction.value, character_id=passer.id
        )
    ]


def _open_door_rejections(session, position: Position, direction: Direction):
    """Return why the party can't open the door on side `direction` of `position`, in the order `OpenDoor` checks.

    The checks come in this order: `exploration.door.no_door` for a side with no door the party knows,
    `exploration.door.already_open`, `exploration.door.held` for a *hold portal* the party knows of and
    `exploration.door.stuck` for one it doesn't, `exploration.door.stuck` for a stuck door,
    `exploration.door.gate_refused` for a gate the party doesn't meet, and `exploration.door.locked` last. The lock is
    checked last, so a refusal for a hold, a stuck door, or a gate says nothing about whether the door has a lock:
    each states one true fact, and only a door that would otherwise open is refused as locked. The call reads state
    and takes no draw.

    Returns:
        The rejections and `None`, or no rejection and the door's `(edge, key_holder, passer)`: its edge, the member
            whose key turns its lock or None, and the member who passes its *wizard lock* or None.
    """
    known = _known_door(session, position, direction)
    if known is None:
        return [Rejection(code="exploration.door.no_door", params={"direction": direction.value})], None
    edge, state = known
    if state.open:
        return [Rejection(code="exploration.door.already_open")], None
    if _held(session, state):
        # A hold the party doesn't know of reads as a stuck door, so the refusal tells it nothing more.
        if state.known_held:
            return [Rejection(code="exploration.door.held")], None
        return [Rejection(code="exploration.door.stuck")], None
    if _sticks(edge, state):
        return [Rejection(code="exploration.door.stuck")], None
    refusal = _gate_refusal(session, edge.door.requires)
    if refusal is not None:
        params: dict[str, int | str | tuple[int | str, ...]] = {"direction": direction.value}
        if refusal:
            params["refusal"] = refusal
        return [Rejection(code="exploration.door.gate_refused", params=params)], None
    locked, holder, passer = _lock_refusal(session, edge, state)
    if locked:
        return [Rejection(code="exploration.door.locked")], None
    return [], (edge, holder, passer)


def _blocked_door(
    session, position: Position, direction: Direction, rejection: Rejection, character_id: str | None = None
) -> tuple[list[Rejection], list[Event]]:
    """Report a newly discovered obstacle to the whole party. Refuse a repeat without changing the door.

    Only record what the attempt told the players. A hidden hold and a hidden wizard lock look just like a
    stuck door and a lock, even when the magic later ends out of sight.
    """
    state = _door_state(session, position, direction)
    stuck = rejection.code == "exploration.door.stuck"
    # Reaching a lock on OpenDoor also shows that a door once found stuck no longer sticks.
    # ForceDoor can meet both obstacles.
    clears_stuck = not stuck and character_id is None and state.known_stuck
    already_known = state.known_stuck if stuck else state.lock_observation is not None
    if already_known and not clears_stuck:
        return [rejection], []
    stored = _materialize_door(session, position, direction)
    if stuck:
        stored.known_stuck = True
    else:
        if stored.lock_observation is None:
            stored.lock_observation = "under_wizard_lock" if state.known_wizard_locked else "locked"
        if clears_stuck:
            stored.known_stuck = False
    x, y = position
    return [], [DoorEvent(code=rejection.code, x=x, y=y, direction=direction.value, character_id=character_id)]


def _handle_open_door(session, command: OpenDoor) -> tuple[list[Rejection], list[Event]]:
    position = _position(session)
    rejections, door = _open_door_rejections(session, position, command.direction)
    if door is None:
        if rejections[0].code in ("exploration.door.stuck", "exploration.door.locked"):
            return _blocked_door(session, position, command.direction, rejections[0])
        return rejections, []
    edge, holder, passer = door
    # The key turns first, and the toll is paid at the threshold: both events come before the door's event.
    events: list[Event] = _turn_key(session, position, command.direction, holder)
    events.extend(_pass_wizard_lock(session, position, command.direction, passer))
    events.extend(_pay_toll(session, edge.door.requires))
    stored = _materialize_door(session, position, command.direction)
    stored.open = True
    stored.opened_by_party = True
    stored.known_stuck = False
    stored.lock_observation = None
    _learn_not_locked(edge, stored)
    x, y = position
    events.append(
        DoorEvent(
            code="exploration.door.opened",
            x=x,
            y=y,
            direction=command.direction.value,
            narrative=_gate_success(edge.door.requires),
        )
    )
    events.extend(_door_trap_check(session, command.direction))
    return [], events


def _close_door_rejections(session, position: Position, direction: Direction):
    """Return why the party can't close the door on side `direction` of `position`, in the order `CloseDoor` checks.

    The checks are `exploration.door.no_door`, `exploration.door.already_closed`, and `exploration.door.wedged`.
    The call reads state and takes no draw.

    Returns:
        The rejections and `None`, or no rejection and the door's edge.
    """
    known = _known_door(session, position, direction)
    if known is None:
        return [Rejection(code="exploration.door.no_door", params={"direction": direction.value})], None
    edge, state = known
    if not state.open:
        return [Rejection(code="exploration.door.already_closed")], None
    if state.wedged:
        return [Rejection(code="exploration.door.wedged")], None
    return [], edge


def _handle_close_door(session, command: CloseDoor) -> tuple[list[Rejection], list[Event]]:
    position = _position(session)
    rejections, edge = _close_door_rejections(session, position, command.direction)
    if edge is None:
        return rejections, []
    stored = _materialize_door(session, position, command.direction)
    stored.open = False
    # The party saw the open door's edge as it shut it, so it keeps what it saw of the lock.
    _learn_not_locked(edge, stored)
    x, y = position
    return [], [DoorEvent(code="exploration.door.closed", x=x, y=y, direction=command.direction.value)]


def _handle_force_door(session, command: ForceDoor) -> tuple[list[Rejection], list[Event]]:
    member, rejections = _member_able(session, command.character_id)
    if rejections:
        return rejections, []
    position = _position(session)
    known = _known_door(session, position, command.direction)
    if known is None:
        return [Rejection(code="exploration.door.no_door", params={"direction": command.direction.value})], []
    edge, state = known
    if state.open:
        return [Rejection(code="exploration.door.already_open")], []
    breaks_hold = masked = False
    if _held(session, state):
        # "Creatures with at least 3 Hit Dice more than the caster can open the held portal with one round of effort."
        if state.hold_caster_level is not None and member.level >= state.hold_caster_level + 3:
            breaks_hold = True
        elif state.known_held:
            return [Rejection(code="exploration.door.held")], []
        else:
            # A hold the party doesn't know of reads as a stuck door: the attempt is accepted and fails.
            masked = True
    if not breaks_hold and not masked and not _sticks(edge, state):
        return [Rejection(code="exploration.door.not_stuck")], []
    refusal = _gate_refusal(session, edge.door.requires)
    if refusal is not None:
        # A gate-refused forcing never happened: no noise, no denied surprise, no
        # draw. The gate is checked before the attempt.
        params: dict[str, int | str | tuple[int | str, ...]] = {"direction": command.direction.value}
        if refusal:
            params["refusal"] = refusal
        return [Rejection(code="exploration.door.gate_refused", params=params)], []
    # The lock is checked last, as `OpenDoor` checks it, so the refusals before it say nothing about a lock.
    locked, holder, passer = _lock_refusal(session, edge, state)
    if locked:
        return _blocked_door(session, position, command.direction, Rejection(code="exploration.door.locked"), member.id)
    from osrlib.crawl.session import EXPLORATION_STREAM

    # Any attempt makes noise, so the noise flag marks the next wandering
    # check. Only a *failed* attempt denies the party surprise (RAW). On a level
    # whose checks are off, there is no check for the noise to mark, so it isn't
    # recorded and can't follow the party to another level.
    if _level(session).wandering.enabled:
        session.noise_since_check = True
    stored = _materialize_door(session, position, command.direction)
    stored.lock_observation = None
    _learn_not_locked(edge, stored)
    # The key turns before the member puts a shoulder to the door, so a failed attempt leaves the door unlocked.
    events: list[Event] = _turn_key(session, position, command.direction, holder)
    events.extend(_pass_wizard_lock(session, position, command.direction, passer))
    if breaks_hold:
        return [], events + _break_hold(session, command, edge, member)
    x, y = position
    # A masked attempt rolls as any attempt does, so a hold the party doesn't know of never moves a draw, and its
    # result is ignored, because no roll could open a held door.
    check = detection_check(member.open_doors_chance, stream=session.streams.get(EXPLORATION_STREAM))
    passed = check.passed and not masked
    if passed:
        events.extend(_pay_toll(session, edge.door.requires))
        stored.open = True
        stored.opened_by_party = True
        _work_loose(session, edge, stored)
        events.append(
            DoorEvent(
                code="exploration.door.forced",
                x=x,
                y=y,
                direction=command.direction.value,
                character_id=member.id,
                narrative=_gate_success(edge.door.requires),
            )
        )
        # The member who forces the door open takes the trap rigged to it.
        events.extend(_door_trap_check(session, command.direction, triggerer=member))
        return [], events
    stored.known_stuck = True
    beyond = step(position, command.direction)
    area = _level(session).area_at(beyond)
    if area is not None:
        ref = _area_ref(session, area.id)
        if ref not in session.alerted_areas:
            session.alerted_areas.append(ref)
    events.append(
        DoorEvent(code="exploration.door.stuck", x=x, y=y, direction=command.direction.value, character_id=member.id)
    )
    return [], events


def _break_hold(session, command: ForceDoor, edge, member) -> list[Event]:
    """A member at least 3 levels above the hold's caster opens the held door with one round of effort.

    The door opens, stuck or not, with no roll, and the hold ends, because the spell's one effect is to keep the door
    from opening. The events are the toll, an `exploration.door.hold_broken` door event, the door's trap checks, and
    the round's events.
    """
    position = _position(session)
    events: list[Event] = _pay_toll(session, edge.door.requires)
    stored = _materialize_door(session, position, command.direction)
    stored.open = True
    stored.opened_by_party = True
    _work_loose(session, edge, stored)
    _end_hold(stored)
    x, y = position
    events.append(
        DoorEvent(
            code="exploration.door.hold_broken",
            x=x,
            y=y,
            direction=command.direction.value,
            character_id=member.id,
            narrative=_gate_success(edge.door.requires),
        )
    )
    events.extend(_door_trap_check(session, command.direction, triggerer=member))
    events.extend(session.advance_rounds(1))
    return events


def _handle_wedge_door(session, command: WedgeDoor) -> tuple[list[Rejection], list[Event]]:
    position = _position(session)
    known = _known_door(session, position, command.direction)
    if known is None:
        return [Rejection(code="exploration.door.no_door", params={"direction": command.direction.value})], []
    _, state = known
    if state.wedged:
        return [Rejection(code="exploration.door.wedged")], []
    from osrlib.crawl import encounter

    spike_carrier = encounter._spike_carrier(session)
    if spike_carrier is None:
        return [Rejection(code="exploration.door.no_spike")], []
    spike = _consume_item(spike_carrier, "iron_spikes")
    if spike is None:  # unreachable: the carrier was found by the same lookup
        raise ValueError(f"{spike_carrier.name} carries no iron spikes")
    _materialize_door(session, position, command.direction).wedged = True
    x, y = position
    return [], [
        ItemConsumedEvent(
            character_id=spike_carrier.id, item_id=_consumed_item_id(spike), **_item_name_fields([spike])
        ),
        DoorEvent(code="exploration.door.wedged", x=x, y=y, direction=command.direction.value),
    ]


def _door_reading(readings: _Readings, direction: Direction):
    """`_known_door`'s answer for `direction`, and the door's reference, read once for the readings."""

    def read():
        known = _known_door(readings.session, _position(readings.session), direction)
        return known, _edge_ref(readings.session, direction) if known is not None else None

    return readings.once(("door", direction), read)


def _listen_place(readings: _Readings, direction: Direction) -> tuple[tuple[Rejection, ...], Sequence[str]]:
    """The door's part of the `ListenAtDoor` check: the rejection for no known door, and who has listened at it."""
    known, ref = _door_reading(readings, direction)
    if known is None:
        return (Rejection(code="exploration.door.no_door", params={"direction": direction.value}),), ()
    return (), readings.session.dungeon_state.listen_attempts.get(ref, ())


def _listen_rejections(readings: _Readings, direction: Direction) -> dict[str, tuple[Any, tuple[Rejection, ...]]]:
    """Return, for each member, the member and the rejections that their `ListenAtDoor` toward `direction` gets now.

    `_handle_listen_at_door` asks for its one member, and the player view's `EdgeView.listen_rejections` asks for the
    whole party, so the view and the command can't disagree. The checks for each member run in this order: whether
    the member can act, whether a door the party knows of faces `direction`, the party's light and the member's
    infravision, and whether the member has listened at that door before. An undiscovered secret door gets the
    rejection that blank wall gets. The door is read the first time a member passes the member check, and once for
    all the members, so a command refused because its member can't act reads no door. The attempt is recorded for
    the door, so a member who listened at it from one side is refused from the other. The call draws nothing and
    changes nothing.

    Args:
        readings: The readings of the session, built for the listeners' ids.
        direction: The side of the party's cell that the door is on.

    Returns:
        A pair for each id: the member, or `None` when the member check refuses, and the rejections, empty when the
            handler would accept the command.
    """
    answers: dict[str, tuple[Any, tuple[Rejection, ...]]] = {}
    for character_id, (member, rejections) in readings.able.items():
        if rejections:
            answers[character_id] = (member, rejections)
            continue
        no_door, attempts = readings.once(("listen", direction), lambda: _listen_place(readings, direction))
        rejections = no_door or readings.light_rejections(member, infravision_suffices=True)
        if not rejections and member.id in attempts:
            rejections = (Rejection(code="exploration.listen.already_tried", params={"character": member.id}),)
        answers[character_id] = (member, rejections)
    return answers


def _area_makes_noise(session, area, area_ref: str) -> bool:
    """Return whether a keyed area's monsters make a noise a listener can hear: any of them that isn't undead.

    Undead make no noise until they attack. Once the party has met the area's monsters, the survivors the area keeps
    are the ones that count, so a room where only skeletons are left standing is silent even though its author also
    wrote goblins into it. Before that, the authored lines count.
    """
    from osrlib.core.effects import Condition, has_condition

    record = session.dungeon_state.keyed_groups.get(area_ref)
    if record is not None:
        survivors = [
            monster
            for monster in (session.monsters.get(monster_id) for group in record for monster_id in group.monster_ids)
            if monster is not None and not has_condition(monster, Condition.DEAD)
        ]
        return any("undead" not in monster.template.categories for monster in survivors)
    monsters = session.effective_monsters
    return any("undead" not in monsters.get(keyed.template_id).categories for keyed in area.encounter.monsters)


def _handle_listen_at_door(session, command: ListenAtDoor) -> tuple[list[Rejection], list[Event]]:
    member, rejections = _listen_rejections(_Readings(session, (command.character_id,)), command.direction)[
        command.character_id
    ]
    if rejections:
        return list(rejections), []
    attempts = session.dungeon_state.listen_attempts.setdefault(_edge_ref(session, command.direction), [])
    from osrlib.crawl.session import EXPLORATION_STREAM

    attempts.append(member.id)
    definition = member.definition
    chance = detection_chance(member, definition, "listening")
    check = detection_check(chance, stream=session.streams.get(EXPLORATION_STREAM))
    events: list[Event] = [
        DetectionRolledEvent(
            character_id=member.id, kind="listening", chance=chance, roll=check.roll, passed=check.passed
        )
    ]
    heard = False
    beyond = step(_position(session), command.direction)
    area = _level(session).area_at(beyond)
    if check.passed and area is not None and area.encounter is not None:
        area_ref = _area_ref(session, area.id)
        if area_ref not in session.dungeon_state.resolved_encounters and _monsters_home(session, area):
            if _area_makes_noise(session, area, area_ref):
                heard = True
                if area_ref not in session.heard_areas:
                    session.heard_areas.append(area_ref)
    code = "exploration.listen.heard" if heard else "exploration.listen.silent"
    events.append(ListenedEvent(code=code, character_id=member.id, direction=command.direction.value))
    return [], events


def _pick_lock_member_rejections(readings: _Readings, character_id: str) -> tuple[Any, tuple[Rejection, ...]]:
    """The first steps of the `PickLock` check, which read only the member.

    They ask whether a living member is a thief, whether the member can act, whether *raise dead*'s weakness keeps
    them from using a class ability, and whether the member carries thieves' tools, in that order. A living member
    who isn't a thief gets `exploration.lock.not_a_thief` even when they can't act, and a dead member or an unknown id
    gets the refusal of `_member_able`.
    """
    outsider = readings.living_non_thief(character_id)
    if outsider is not None:
        return outsider, (Rejection(code="exploration.lock.not_a_thief", params={"character": outsider.id}),)
    member, rejections = readings.able[character_id]
    if not rejections and (weakened := _weakened_rejection(member)) is not None:
        rejections = (weakened,)
    if not rejections and _find_item(member, "thieves_tools") is None:
        rejections = (Rejection(code="exploration.lock.no_tools", params={"character": member.id}),)
    return member, rejections


def _pick_lock_place(readings: _Readings, direction: Direction) -> tuple[tuple[Rejection, ...], Mapping[str, int]]:
    """The door's part of the `PickLock` check: its rejection, if any, and the level at which each thief failed it.

    It reads what the players know of the lock, never the authored lock of a door they haven't learned about.
    """
    known, ref = _door_reading(readings, direction)
    if known is None:
        return (Rejection(code="exploration.door.no_door", params={"direction": direction.value}),), {}
    edge, state = known
    if state.known_wizard_locked and state.wizard_lock_level is not None:
        return (Rejection(code="exploration.lock.wizard_locked"),), {}
    # The players know a door with no lock isn't locked once play has shown them: a thief found no lock, the party
    # opened the door or tried to force it while it was stuck, which OpenDoor and ForceDoor refuse when it's
    # locked, or the party shut it. A door the party opened shows it too, open or shut, until a monster or a
    # referee opens it, which clears `opened_by_party`. A save from osrlib 2.16.0 or earlier has `opened_by_party`
    # on such a door and no record. A door that stands open shows the party its edge, so the party sees whether it
    # has a lock, however it came to be open. A door with a lock reads only `unlocked`, which a referee's
    # SetDoorState can clear. A wizard lock the party doesn't know of locks the shut door whatever they learned of
    # its ordinary lock, as OpenDoor says, so the shortcut is skipped and the pick takes the masked path of
    # `_handle_pick_lock`. While the door stands open, the wizard lock doesn't hold it, so the map reads as for an
    # ordinary lock until it shuts.
    lock_seen = state.known_not_locked or state.opened_by_party or state.open
    unknown_wizard_lock = state.wizard_lock_level is not None and not state.open
    if not unknown_wizard_lock and ((lock_seen and not edge.door.locked) or state.unlocked):
        return (Rejection(code="exploration.lock.not_locked"),), {}
    return (), readings.session.dungeon_state.lock_failures.get(ref, {})


def _pick_lock_rejections(readings: _Readings, direction: Direction) -> dict[str, tuple[Any, tuple[Rejection, ...]]]:
    """Return, for each member, the member and the rejections that their `PickLock` toward `direction` gets now.

    `_handle_pick_lock` asks for its one member, and the player view's `EdgeView.pick_lock_rejections` asks for the
    whole party, so the view and the command can't disagree. The checks for each member run in this order: whether
    a living member is a thief, whether the member can act, whether the member carries thieves' tools, whether a door
    the party knows of faces `direction`, whether the door is locked, the party's light, and whether the thief failed
    at this lock at their current level or higher. The steps that read only the member run once for each member, in
    `_pick_lock_member_rejections`. The door and its lock are read the first time a member passes them, and once for
    all the members, so a command refused on a member step reads no door. The call draws nothing and changes
    nothing.

    Whether a door is locked is authored and hidden: the players learn it by trying the door. The lock check reads
    only what the party has learned, so the view and the command give the same answer at a door with a lock and at
    one without until the party learns which it is. A door with no wizard lock counts as not locked once its state is
    `unlocked`, or once the door has no lock and the party has learned that: its state is `known_not_locked` or
    `opened_by_party`, or it stands open, where the party can see its edge. A door with a wizard lock that the party
    knows of gets `exploration.lock.wizard_locked`, and one whose wizard lock the party doesn't know of counts as
    locked while it's shut. Every other door counts as locked, including a shut door that started open or that the
    referee opened and shut while the party was elsewhere. At a door with no
    lock that counts as locked, the handler accepts the pick and reports that the door isn't locked, with no roll and
    no time spent.

    Args:
        readings: The readings of the session, built for the thieves' ids.
        direction: The side of the party's cell that the door is on.

    Returns:
        A pair for each id: the member, or `None` when the member check refuses, and the rejections, empty when the
            handler would accept the command.
    """
    answers: dict[str, tuple[Any, tuple[Rejection, ...]]] = {}
    for character_id in readings.able:
        member, rejections = readings.member_answer("pick_lock", character_id, _pick_lock_member_rejections)
        if rejections:
            answers[character_id] = (member, rejections)
            continue
        door_rejections, failures = readings.once(
            ("pick_lock", direction), lambda: _pick_lock_place(readings, direction)
        )
        rejections = door_rejections
        if not rejections:
            rejections = readings.light_rejections(member, infravision_suffices=False)
        failed_at = failures.get(member.id) if not rejections else None
        if failed_at is not None and member.level <= failed_at:
            rejections = (Rejection(code="exploration.lock.locked_out", params={"character": member.id}),)
        answers[character_id] = (member, rejections)
    return answers


def _handle_pick_lock(session, command: PickLock) -> tuple[list[Rejection], list[Event]]:
    member, rejections = _pick_lock_rejections(_Readings(session, (command.character_id,)), command.direction)[
        command.character_id
    ]
    if rejections:
        return list(rejections), []
    position = _position(session)
    x, y = position
    edge = _level(session).edge(position, command.direction)
    if _door_state(session, position, command.direction).wizard_lock_level is not None:
        # A thief can't pick a wizard lock: the OSE SRD's page lists the ways past one, and open locks isn't among
        # them. The party hasn't learned of the lock, or the check would have refused, so the attempt reads as any
        # failed pick: it spends the turn and locks the thief out of this door until they gain a level. The skill
        # roll is made as for any pick, so the lock never moves a draw, and its result is ignored. The referee's
        # event gives the chance as 0, which is the thief's chance against a wizard lock.
        from osrlib.crawl.session import EXPLORATION_STREAM

        result = thief_skill_check(
            member, member.definition, "open_locks", stream=session.streams.get(EXPLORATION_STREAM)
        )
        session.dungeon_state.lock_failures.setdefault(_edge_ref(session, command.direction), {})[member.id] = (
            member.level
        )
        stored = _materialize_door(session, position, command.direction)
        stored.wizard_lock_pick_failures[member.id] = member.level
        stored.lock_observation = "locked"
        events: list[Event] = [
            DetectionRolledEvent(character_id=member.id, kind="open_locks", chance=0, roll=result.roll, passed=False),
            DoorEvent(
                code="exploration.door.pick_failed",
                x=x,
                y=y,
                direction=command.direction.value,
                character_id=member.id,
            ),
        ]
        turn_events, _ = _spend_turn(session)
        events.extend(turn_events)
        return [], events
    if not edge.door.locked:
        # The check counted the door as locked because the party hadn't learned otherwise. The thief finds no lock,
        # with no roll and no time spent, as the refusal of a door known to have none costs nothing.
        stored = _materialize_door(session, position, command.direction)
        stored.known_not_locked = True
        stored.lock_observation = None
        return [], [
            DoorEvent(
                code="exploration.door.not_locked",
                x=x,
                y=y,
                direction=command.direction.value,
                character_id=member.id,
            )
        ]
    definition = member.definition
    ref = _edge_ref(session, command.direction)
    from osrlib.crawl.session import EXPLORATION_STREAM

    result = thief_skill_check(member, definition, "open_locks", stream=session.streams.get(EXPLORATION_STREAM))
    events: list[Event] = [
        DetectionRolledEvent(
            character_id=member.id, kind="open_locks", chance=result.chance, roll=result.roll, passed=result.passed
        )
    ]
    stored = _materialize_door(session, position, command.direction)
    stored.lock_observation = None if result.passed else "locked"
    if result.passed:
        stored.unlocked = True
        events.append(
            DoorEvent(
                code="exploration.door.unlocked", x=x, y=y, direction=command.direction.value, character_id=member.id
            )
        )
    else:
        session.dungeon_state.lock_failures.setdefault(ref, {})[member.id] = member.level
        # Open locks isn't among the rolls the referee hides, so the thief knows the lock held.
        events.append(
            DoorEvent(
                code="exploration.door.pick_failed",
                x=x,
                y=y,
                direction=command.direction.value,
                character_id=member.id,
            )
        )
    turn_events, _ = _spend_turn(session)
    events.extend(turn_events)
    return [], events


def _parse_door_ref(target_ref: str):
    """Split a door reference into `(dungeon_id, level_number, position, side)`, or return `None` when it isn't one.

    The form is `door:{dungeon}:{level}:{x},{y}:{side}`, with the level and the coordinates written as plain whole
    numbers. The cell can be either cell beside the door, named with the side of that cell the door is on, so
    `door:vault:1:1,1:east` and `door:vault:1:2,1:west` name the same door.
    """
    if not target_ref.startswith("door:"):
        return None
    try:
        dungeon_id, level_text, cell_text, side = target_ref.removeprefix("door:").rsplit(":", 3)
        x_text, y_text = cell_text.split(",", 1)
        level_number, x, y = int(level_text), int(x_text), int(y_text)
        direction = Direction(side)
    except ValueError:
        return None
    if (str(level_number), str(x), str(y)) != (level_text, x_text, y_text):
        return None
    return dungeon_id, level_number, (x, y), direction


def _known_doors_here(session) -> list[tuple[Direction, str, DoorState]]:
    """The doors the party knows of on the sides of its cell: each side, its canonical door reference, and its state.

    The sides come in the order of `Direction`, and an undiscovered secret door is left out, as the view shows it as
    a wall. Outside a dungeon the list is empty. The call reads only.
    """
    location = session.dungeon_state.location
    if location.kind != "dungeon" or location.dungeon_id is None or location.level_number is None:
        return []
    position = _position(session)
    doors = []
    for direction in Direction:
        known = _known_door(session, position, direction)
        if known is not None:
            doors.append(
                (direction, door_ref(location.dungeon_id, location.level_number, position, direction), known[1])
            )
    return doors


def _spell_door(session, target_ref: str) -> tuple[Direction, str] | None:
    """The side of the party's cell that a spell's door reference names, and the canonical reference, or `None`.

    A reference names a door when it parses (see `_parse_door_ref`) and the door it names is on a side of the party's
    cell and known to the party, so an undiscovered secret door gets the answer that blank wall gets. Either cell
    beside the door can name it. The canonical reference is the one [`door_ref`][osrlib.crawl.dungeon.door_ref]
    builds, which the cast's event records. The reach is the party's cell, as for the door commands, which keeps
    *hold portal* and *wizard lock* within their 10' and *knock* within its 60'. The call reads only.
    """
    parsed = _parse_door_ref(target_ref)
    if parsed is None:
        return None
    named = door_ref(*parsed)
    for direction, ref, _ in _known_doors_here(session):
        if ref == named:
            return direction, ref
    return None


def _door_spell_rejections(session, spell_mode, targets) -> list[Rejection]:
    """Why the session refuses a cast's door targets now, checked after `validate_cast` and before the copy is spent.

    A door effect, as *knock*'s, *hold portal*'s, and *wizard lock*'s, acts on a closed door, so a target door that
    stands open gets `exploration.door.already_open`. A *knock* opens the door, so it gets the door's gate check last,
    as [`OpenDoor`][osrlib.crawl.commands.OpenDoor] does, and a gate the party doesn't meet refuses the cast with
    `exploration.door.gate_refused`. An automated usage with any other effect can't act on a door, so a door reference
    among its targets gets `magic.cast.unknown_target`. A manual usage records whatever it's given. The call reads
    only.
    """
    effect = spell_mode.effect
    if effect is None or effect.kind != "door":
        if spell_mode.manual:
            return []
        return [
            Rejection(code="magic.cast.unknown_target", params={"target": target})
            for target in targets
            if isinstance(target, str) and target.startswith("door:")
        ]
    rejections: list[Rejection] = []
    for target in targets:
        found = _spell_door(session, target)
        if found is None:  # unreachable: `_named_spell_target` resolved it
            continue
        direction = found[0]
        edge, state = _known_door(session, _position(session), direction) or (None, None)
        if edge is None or state is None:
            continue
        if state.open:
            rejections.append(Rejection(code="exploration.door.already_open"))
            continue
        if effect.params.get("door_effect") == "knock":
            refusal = _gate_refusal(session, edge.door.requires)
            if refusal is not None:
                params: dict[str, int | str | tuple[int | str, ...]] = {"direction": direction.value}
                if refusal:
                    params["refusal"] = refusal
                rejections.append(Rejection(code="exploration.door.gate_refused", params=params))
    return rejections


def _door_spell_outcome(
    session, spell, effect, *, reversed: bool, caster_id: str, caster_level: int, target_ref: str
) -> list[Event]:
    """Apply a cast's door effect to the door `target_ref` names, and return the events.

    - *Knock* opens the door. The OSE SRD's page: "Causes locked, barred, secured, or stuck doors, gates, chests, and
      so forth to open." A lock is unlocked, as a picked lock is, and a *hold portal* ends ("A knock spell opens the
      held portal instantly"). A *wizard lock* stays, because "Bypassing does not destroy a wizard lock", so it
      applies again once the door shuts. A stuck door is stuck again once it shuts, as a forced one is, unless the
      ruleset's `forced_doors_stay_unstuck` is on, which frees both for good. The door counts as opened by the party,
      so it swings shut behind it, and its gate's toll is paid and its trap checks run as for an `OpenDoor`.
    - *Hold portal* holds the door shut for the spell's duration, 2d6 turns for the built-in spell, rolled on the
      effects stream, the stream that rolls spell durations. A spell that an adventure bundles with the same effect
      holds the door for its own duration, with its per-level bonus, as an attached effect would last.
    - *Wizard lock* locks the door by magic for good, with the caster's id and level.
    """
    found = _spell_door(session, target_ref)
    if found is None:  # unreachable: `_door_spell_rejections` passed the target
        return []
    direction = found[0]
    door_effect = effect.params.get("door_effect")
    position = _position(session)
    edge = _level(session).edge(position, direction)
    stored = _materialize_door(session, position, direction)
    x, y = position
    events: list[Event] = []
    if door_effect == "knock":
        events.extend(_pay_toll(session, edge.door.requires))
        stored.open = True
        stored.opened_by_party = True
        _work_loose(session, edge, stored)
        if edge.door.locked:
            stored.unlocked = True
        _end_hold(stored)
        events.append(
            DoorEvent(
                code="exploration.door.knocked",
                x=x,
                y=y,
                direction=direction.value,
                character_id=caster_id,
                narrative=_gate_success(edge.door.requires),
            )
        )
        events.extend(_door_trap_check(session, direction))
        return events
    if door_effect == "hold_portal":
        from osrlib.core.clock import _ROUNDS_PER_UNIT, TimeUnit
        from osrlib.core.dice import roll
        from osrlib.core.effects import EFFECTS_STREAM
        from osrlib.core.spells import _resolved_duration

        # The spell's template checked that its duration is a fixed length, as an attached effect's would be.
        fields = _resolved_duration(spell, reversed, caster_level, effect.params)
        if "duration_dice" in fields:
            length = roll(fields["duration_dice"], session.streams.get(EFFECTS_STREAM)).total
        else:
            length = int(fields["duration_amount"])
        ends = session.clock.rounds + max(0, length) * _ROUNDS_PER_UNIT[TimeUnit(fields["duration_unit"])]
        # A hold already on the door keeps the higher caster level and the later end, as a wizard lock keeps the
        # stronger lock, so a party can't weaken a hold it doesn't know the strength of. The cast's events are the
        # same either way, and the party knows of a hold, whichever it is.
        if _held(session, stored) and stored.held_until_round is not None:
            stored.held_until_round = max(stored.held_until_round, ends)
            stored.hold_caster_level = max(stored.hold_caster_level or 1, caster_level)
        else:
            stored.held_until_round = ends
            stored.hold_caster_level = caster_level
        stored.known_held = True
        session._held_door_refs.add(_edge_ref(session, direction))
        code = "exploration.door.held"
    else:
        # A lock already on the door at the new caster's level or higher stays, with its caster, so a party can't
        # take a stronger lock over. A higher new lock replaces it. The cast's events are the same either way.
        if stored.wizard_lock_level is None or caster_level > stored.wizard_lock_level:
            stored.wizard_lock_level = caster_level
            stored.wizard_lock_caster_id = caster_id
        stored.known_wizard_locked = True
        code = "exploration.door.wizard_locked"
    events.append(DoorEvent(code=code, x=x, y=y, direction=direction.value, character_id=caster_id))
    return events

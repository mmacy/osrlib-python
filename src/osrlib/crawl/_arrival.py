"""What happens when the party arrives on a cell, and how a trap springs and what it does.

After a step, a stair, a passage, the way in from town, or a trap's slide puts the party on a cell, the engine checks
the cell for a new area, the effects on it, the area's treasure, the area's trap, and its keyed encounter, in that
order. A slide can drop the party into another trapped area, so the trap functions and `_relocate` call each other.
Opening a door, opening a treasure cache, and working a feature spring their traps through the same `_spring_check`.
A hazard that a trigger applies strikes through `_apply_effect`, as a trap does.
"""

from typing import Literal

from osrlib.core.classes import detection_check
from osrlib.core.combat import DamageSource, SaveCategory, cannot_move, deal_damage, falling_damage, saving_throw
from osrlib.core.dice import roll
from osrlib.core.effects import (
    EFFECTS_STREAM,
    Condition,
    EffectDefinition,
    _burning_oil_dice,
    _web_entangle_definition,
    has_condition,
)
from osrlib.core.events import Event
from osrlib.core.tables import ReactionResult
from osrlib.core.validation import Rejection
from osrlib.crawl._descriptions import _current_description
from osrlib.crawl._feature_handles import _area_handle
from osrlib.crawl._lasting_modifiers import _lay_modifier
from osrlib.crawl._light import _CELL_FEET
from osrlib.crawl._party_location import _area_ref, _cell_ref, _dungeon_coords, _level, _location, _position
from osrlib.crawl._treasure import (
    _area_treasure_check,
    _assign_carried,
    _generate_carried_treasure,
    _generate_lair_hoard,
)
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DungeonState,
    FeatureSpec,
    PartyLocation,
    Position,
    TrapEffect,
    TrapSpec,
    _edge_ref_parts,
    _known_trap_state,
    _learn_trap,
    _trap_found,
    edge_ref,
    step,
)
from osrlib.crawl.events import DetectionRolledEvent, DoorEvent, LocationEnteredEvent, PartyMovedEvent, TrapEvent
from osrlib.crawl.party import _stands

_CALM_STANCES = frozenset({ReactionResult.INDIFFERENT, ReactionResult.FRIENDLY})
"""The stances of a group that lets the party be: it doesn't attack, and it doesn't pursue."""


def _boundary_events(session, old_area, new_position) -> list[Event]:
    dungeon_id, _, _ = _dungeon_coords(session)
    level = _level(session)
    area = level.area_at(new_position)
    if area is not None and area is not old_area:
        # Area ids are level-scoped, so the crossing includes the whole triple:
        # dungeon, level, area. The ids of the other kinds are unique without it.
        return [
            LocationEnteredEvent(
                location_kind="area",
                location_id=area.id,
                area_name=area.name.strip(),
                level_number=level.number,
                dungeon_id=dungeon_id,
            )
        ]
    return []


def _enter_hooks(session) -> list[Event]:
    """Run location-bound effect enter behaviors, in attachment order.

    The burning-oil pool deals its 1d8 to each member who walks into the cell.
    A *web* cell entangles each member who walks in, with the escape countdown. A
    stationary *silence* has no enter behavior (it gates casting while there).
    A statue the party carries doesn't walk in, so neither touches it, as neither
    touches a dead member's body (see `_walkers`).
    """
    from osrlib.crawl.session import EXPLORATION_STREAM

    events: list[Event] = []
    ref = _cell_ref(session)
    for effect in list(session.ledger.active_on(ref)):
        kind = effect.definition.kind
        if kind == "burning_oil_pool":
            dice = _burning_oil_dice(effect.definition.params)
            for member in _walkers(session):
                result = roll(dice, session.streams.get(EXPLORATION_STREAM))
                events.extend(
                    deal_damage(
                        member,
                        result.total,
                        source=DamageSource(element="fire", kind="effect"),
                        rolls=result.rolls,
                        clock=session.clock,
                    )
                )
        elif kind == "web":
            entangle = _web_entangle_definition(effect.definition.params)
            for member in _walkers(session):
                if session.ledger.active_on(member.id, "web"):
                    continue
                _, attach_events = session.ledger.attach(
                    entangle,
                    member.id,
                    clock=session.clock,
                    allocator=session.allocator,
                    registry=session.registry(),
                    stream=session.streams.get(EFFECTS_STREAM),
                )
                events.extend(attach_events)
    return events


def _spring_check(
    session,
    trap: TrapSpec,
    trap_ref: str,
    *,
    triggerer,
    feature_id: str | None = None,
    area_handle: str | None = None,
    direction: Direction | None = None,
) -> tuple[list[Event], bool, bool]:
    """Roll one trap's spring die against its `chance_in_six` and resolve the hit.

    The one mechanism behind every springing action, whether the party enters a
    trapped area, opens a door of one, or opens a trapped cache: the referee-only
    spring die, then, on a spring, the sprung record, the player-facing event,
    and the effect resolution on the triggerer. Each caller decides which traps
    get a spring roll, and handles any follow-up for a trap the party already found (the
    cache path's `exploration.trap.safe`). A cache's caller passes the cache's `feature:` handle as
    `feature_id`, a room's caller passes the area's `area:` handle as `area_handle`, and a door's caller
    passes the side of the door it opened as `direction`. The sprung event includes each one passed.
    A trap that springs is recorded in `sprung_traps`, or in `reset_traps` when it resets, so it rolls
    again at the next trigger and the player view still knows the party saw it go off. The players see it spring, so
    what they believed about it gives way to what it is.

    A trap rolls at most once in a command. A chute's arrival runs the arrival checks again, so a resetting trap whose
    chute lands in its own area, or two whose chutes land in each other's areas, would otherwise spring without end.
    A trap that has rolled in the command rolls nothing more, draws nothing, and reports that it didn't spring.

    Returns the events, whether the trap sprang, and whether its effect moved the party (a chute), which is true even
    when the chute lands on the cell the party stood on.
    """
    from osrlib.crawl.session import EXPLORATION_STREAM

    if trap_ref in session._rolled_traps:
        return [], False, False
    session._rolled_traps.add(trap_ref)

    chance = trap.chance_in_six
    check = detection_check(chance, stream=session.streams.get(EXPLORATION_STREAM))
    events: list[Event] = [
        DetectionRolledEvent(kind="trap_spring", chance=chance, roll=check.roll, passed=check.passed)
    ]
    relocated = False
    if check.passed:
        state = session.dungeon_state
        _learn_trap(state, trap_ref)
        if not trap.resets:
            state.sprung_traps.append(trap_ref)
        elif trap_ref not in state.reset_traps:
            state.reset_traps.append(trap_ref)
        events.append(
            TrapEvent(
                code="exploration.trap.sprung",
                trap_ref=trap_ref,
                character_id=triggerer.id,
                feature_id=feature_id,
                area_handle=area_handle,
                direction=None if direction is None else direction.value,
                narrative=trap.sprung_text or None,
            )
        )
        effect_events, relocated = _trap_effect(session, trap, triggerer=triggerer)
        events.extend(effect_events)
    return events, check.passed, relocated


def _feature_trap_check(session, feature: FeatureSpec, trap_ref: str, handle: str, *, triggerer) -> list[Event]:
    """The trap on a feature, as the party opens the cache or works the custom feature: its chance in six to spring.

    `trap_ref` is the feature's reference, and `handle` its `feature:` handle. A trap that has sprung or been removed
    rolls nothing. A found one still rolls, because finding a treasure trap doesn't disarm it.
    """
    from osrlib.crawl.session import EXPLORATION_STREAM

    trap = feature.trap
    if trap is None:
        return []
    state = session.dungeon_state
    safe = TrapEvent(code="exploration.trap.safe", trap_ref=trap_ref, character_id=triggerer.id, feature_id=handle)
    if trap_ref not in state.sprung_traps and trap_ref not in state.removed_traps:
        events, sprung, _ = _spring_check(session, trap, trap_ref, triggerer=triggerer, feature_id=handle)
        if not sprung and _trap_found(state, trap_ref):
            # The party knows the trap is there and sees it fail to fire. An
            # unknown trap that doesn't spring stays referee-only (no leak).
            _learn_trap(state, trap_ref)
            events.append(safe)
        return events
    if _known_trap_state(state, trap_ref) == "found":
        # The party believes a found trap guards the feature, but it was disarmed or sprung while the party wasn't
        # looking. The spring die is thrown as for the trap the party believes in, so the change never moves a draw,
        # and the result is ignored. The players see the trap fail to fire, as they would at an armed one.
        detection_check(trap.chance_in_six, stream=session.streams.get(EXPLORATION_STREAM))
        return [safe]
    return []


def _record_trap_door(session, trap_ref: str, door: str) -> None:
    """Record that the party learned of the room trap `trap_ref` at the door whose `edge_ref` is `door`.

    The player view reads the record for `EdgeView.trap_state`, so the door shows the trap before the
    party enters the trapped area. The callers build `door` from the cell the party searched or opened
    the door from, not from where the party stands afterwards, because a sprung chute moves the party.
    """
    doors = session.dungeon_state.trap_doors.setdefault(trap_ref, [])
    if door not in doors:
        doors.append(door)


def _areas_at_door(level, position: Position, direction: Direction) -> list[AreaSpec]:
    """The keyed areas a door edge adjoins, far side first, each area once.

    The one definition of a door's areas, shared by the spring path and the
    room-trap search, so a door trap is findable from exactly the cells it can
    spring from.
    """
    far = level.area_at(step(position, direction))
    near = level.area_at(position)
    if near is far:
        near = None
    return [area for area in (far, near) if area is not None]


def _room_trap_check(session) -> list[Event]:
    """The enter-trigger room trap: its chance in six to spring, and a found trap never springs.

    A trap needs a victim who walked in: the engine rolls no spring die for a party with no one left standing, and
    a spring hits the first member in marching order who stands. A statue the party brings along is carried, as a
    dead member's body is, so it doesn't spring the trap (see `_cannot_move_rejection`).
    """
    level = _level(session)
    area = level.area_at(_position(session))
    if area is None or area.trap is None or area.trap.trigger != "enter":
        return []
    trap_ref = _area_ref(session, area.id)
    state = session.dungeon_state
    if trap_ref in state.sprung_traps or _trap_found(state, trap_ref) or trap_ref in state.removed_traps:
        return []
    walkers = _walkers(session)
    if not walkers:
        return []
    dungeon_id, level_number, _ = _dungeon_coords(session)
    handle = _area_handle(session, dungeon_id, level_number, area.id)
    events, _, _ = _spring_check(session, area.trap, trap_ref, triggerer=walkers[0], area_handle=handle)
    return events


def _walkers(session) -> list:
    """The members who walk when the party moves: the living members who aren't petrified, in marching order.

    A statue doesn't walk. The party brings it along as it brings a dead member's body, so it neither sets the pace
    nor leads the marching order on a step, and nothing on the way harms it, tests it, or loads it: a cell's effects,
    a trap that hits the whole party, and a share of a haul all pass it by.
    """
    return [member for member in session.party.living_members() if _stands(member)]


def _cannot_move_rejection(session) -> Rejection | None:
    """Why the party can't walk now, or `None` when it can: no one is living, or it's overloaded, or a member is stuck.

    `MoveParty`, `UseStairs`, and every command that travels refuse with it, and a leave trap whose spring leaves
    the party unable to walk cancels the step it interrupted, so the commands and the trap agree on when a party can
    move. A member who is paralysed, asleep, or held can't move, as `cannot_move` reads the conditions. The OSE SRD's
    Confusion page says its subjects "become unable to control their actions", so a party whose walking members are
    all confused goes nowhere, with the `reason` param `confused`. A party with one member who isn't confused leads the
    others along. A party with no living member goes nowhere, with the `reason` param `no_living_member`, which the
    check gives before the walking rate because that rate is 0 for such a party too.

    A petrified member doesn't stop the party. The SRD doesn't say what a party does with a companion turned to stone,
    so osrlib reads it as a dead member's body: the others bring the statue along, and its load and its rate don't
    count (see the adaptations register). A party whose living members are all petrified has nobody to walk, so it's
    refused with the `character` param naming the first of them in marching order, as for any member who can't move.
    """
    from osrlib.crawl.exploration import exploration_rate

    living = session.party.living_members()
    if not living:
        return Rejection(code="exploration.move.cannot_move", params={"reason": "no_living_member"})
    walkers = _walkers(session)
    if not walkers:
        return Rejection(code="exploration.move.cannot_move", params={"character": living[0].id})
    if exploration_rate(session) <= 0:
        return Rejection(code="exploration.move.cannot_move", params={"reason": "overloaded"})
    for member in walkers:
        if cannot_move(member):
            return Rejection(code="exploration.move.cannot_move", params={"character": member.id})
    if all(has_condition(member, Condition.CONFUSED) for member in walkers):
        return Rejection(code="exploration.move.cannot_move", params={"reason": "confused"})
    return None


def _leave_trap_check(session, dungeon_id: str, level_number: int, destination: Position) -> tuple[list[Event], bool]:
    """The leave-trigger room trap: a step out of the trapped area springs it, before the step resolves.

    The party is about to move from its cell to `destination` on level `level_number` of `dungeon_id`: a `MoveParty`
    step, a walk through a passage, a climb by `UseStairs`, or the move back out of a keyed area after an evasion. The
    trap of the area the party stands in rolls when that area's trigger is `"leave"` and `destination` lies outside the
    area, so a step between two cells of the area rolls nothing. A trap that has sprung and doesn't reset, a found
    trap, and a disarmed trap roll nothing, and the engine rolls no die for a party with no one left standing. A spring
    hits the first member in marching order who stands, so a statue the party carries never springs it.

    Returns the events and whether the step is cancelled. It is cancelled when the spring moved the party (a chute),
    left no one standing, or left the party unable to walk, as `_cannot_move_rejection` decides: a member paralysed or
    put to sleep can't take the step, and nor can a party whose living members are all confused. The caller then
    makes no move.
    """
    level = _level(session)
    location = _location(session)
    area = level.area_at(location.position)
    if area is None or area.trap is None or area.trap.trigger != "leave":
        return [], False
    if (dungeon_id, level_number) == (location.dungeon_id, location.level_number) and level.area_at(
        destination
    ) is area:
        return [], False
    trap_ref = _area_ref(session, area.id)
    state = session.dungeon_state
    if trap_ref in state.sprung_traps or _trap_found(state, trap_ref) or trap_ref in state.removed_traps:
        return [], False
    walkers = _walkers(session)
    if not walkers:
        return [], False
    here_dungeon, here_level, _ = _dungeon_coords(session)
    handle = _area_handle(session, here_dungeon, here_level, area.id)
    events, sprung, relocated = _spring_check(session, area.trap, trap_ref, triggerer=walkers[0], area_handle=handle)
    if not sprung:
        return events, False
    stopped = not session.party.living_members() or _cannot_move_rejection(session) is not None
    return events, relocated or stopped


def _door_trap_check(session, direction: Direction, *, triggerer=None) -> list[Event]:
    """The open-trigger room trap: opening a door of the trapped area springs it.

    A door belongs to an area when either adjoining cell lies inside it, so the
    blade over the lintel drops on the way in and the way out alike. The trap's chance in six to
    spring on each opening, like every triggering action. A found trap never
    springs, just as it doesn't when the party enters its area. The engine rolls for
    the far side first when a door joins two trapped areas. Each spring hits the opener,
    meaning the named `triggerer`, or the first member in marching order who stands,
    and passes to the next member standing if an earlier spring killed the opener.
    A statue the party carries never takes it. The engine rolls no die for a trap
    with nobody left standing, and a spring whose effect
    moved the party (a chute) cancels the springs after it, even when the chute lands on the cell it left:
    the party went down the chute and is no longer at the door it opened.
    """
    dungeon_id, level_number, position = _dungeon_coords(session)
    level = _level(session)
    state = session.dungeon_state
    events: list[Event] = []
    for area in _areas_at_door(level, position, direction):
        if area.trap is None or area.trap.trigger != "open":
            continue
        trap_ref = f"{dungeon_id}:{level_number}:{area.id}"
        if trap_ref in state.sprung_traps or _trap_found(state, trap_ref) or trap_ref in state.removed_traps:
            continue
        walkers = _walkers(session)
        if not walkers:
            break
        victim = triggerer if triggerer in walkers else walkers[0]
        spring_events, sprung, relocated = _spring_check(
            session,
            area.trap,
            trap_ref,
            triggerer=victim,
            area_handle=_area_handle(session, dungeon_id, level_number, area.id),
            direction=direction,
        )
        if sprung:
            _record_trap_door(session, trap_ref, edge_ref(dungeon_id, level_number, position, direction))
        events.extend(spring_events)
        if relocated:
            break
    return events


def _resolve_trap(session, trap: TrapSpec, *, triggerer) -> list[Event]:
    """Resolve a sprung trap's effect and return its events, as `_trap_effect` does."""
    events, _ = _trap_effect(session, trap, triggerer=triggerer)
    return events


def _trap_effect(session, trap: TrapSpec, *, triggerer) -> tuple[list[Event], bool]:
    """Resolve a sprung trap's effect on the members it hits, as `_apply_effect` does."""
    # A trap that hits the whole party hits the members who stand, so a statue the party carries is spared, as a dead
    # member's body is.
    victims = [triggerer] if trap.affects == "triggerer" else _walkers(session)
    return _apply_effect(session, trap.effect, victims)


def _apply_effect(session, effect: TrapEffect, victims) -> tuple[list[Event], bool]:
    """Resolve a `TrapEffect` on the given members: damage is automatic, with no attack roll.

    A sprung trap and an `ApplyHazard` both resolve here, so a hazard strikes exactly as a trap does.

    A passed save spares the victim outright when it negates, and always spares
    them from the kill, the condition, and the lasting modifier, whatever `on_save` is, the rule
    [`_resolve_kill`][osrlib.core.spells] and [`_resolve_attachment`][osrlib.core.spells]
    apply on the spell side. A passed `half` save halves damage, rolled and
    falling alike. A transition moves the whole party when at least one victim
    fails the save, and always when the effect allows no save.

    Draws run on the exploration stream, since these are the trap
    procedure's dice. Durations rolled when a condition attaches run on the effects stream
    instead, matching every other effect attachment in the engine.

    Returns the events and whether the transition moved the party, so a caller can tell a chute that lands on the
    party's own cell from no chute at all.
    """
    from osrlib.crawl.session import EXPLORATION_STREAM

    stream = session.streams.get(EXPLORATION_STREAM)
    events: list[Event] = []
    # A chute with no save takes everyone. With a save, it takes the party only
    # when some victim fails it.
    someone_failed = effect.save is None
    for victim in victims:
        passed = False
        if effect.save is not None:
            save = saving_throw(
                victim, SaveCategory(effect.save.category), modifier=effect.save.modifier, stream=stream
            )
            events.extend(save.events)
            passed = save.passed
            someone_failed = someone_failed or not passed
            if passed and effect.save.on_save == "negates":
                continue
        # Past the negates gate, `passed` means a made "half" save: damage halves,
        # the kill and the condition are spared.
        if effect.kills:
            if passed:
                continue
            from osrlib.core.effects import kill

            events.extend(kill(victim, poison=effect.poison))
            continue
        if effect.damage_dice is not None:
            if effect.volley_dice is not None:
                volley = roll(effect.volley_dice, stream).total
                rolls: list[int] = []
                total = 0
                for _ in range(max(0, volley)):
                    result = roll(effect.damage_dice, stream)
                    rolls.extend(result.rolls)
                    total += result.total
            else:
                result = roll(effect.damage_dice, stream)
                rolls, total = list(result.rolls), result.total
            if passed:
                total //= 2
            if total > 0:
                events.extend(
                    deal_damage(
                        victim,
                        total,
                        source=DamageSource(kind="trap"),
                        rolls=tuple(rolls),
                        clock=session.clock,
                    )
                )
        if effect.fall_feet is not None:
            fall = falling_damage(effect.fall_feet, stream)
            if fall is not None:
                total = fall.total // 2 if passed else fall.total
                if total > 0:
                    events.extend(
                        deal_damage(
                            victim,
                            total,
                            source=DamageSource(kind="falling"),
                            rolls=fall.rolls,
                            clock=session.clock,
                        )
                    )
        if effect.condition is not None and not passed:
            definition = EffectDefinition(
                kind=f"trap_{effect.condition.value}",
                condition=effect.condition,
                duration_unit=effect.condition_duration_unit,
                duration_amount=effect.condition_duration_amount,
                duration_dice=effect.condition_duration_dice,
            )
            _, attach_events = session.ledger.attach(
                definition,
                victim.id,
                clock=session.clock,
                allocator=session.allocator,
                registry=session.registry(),
                stream=session.streams.get(EFFECTS_STREAM),
            )
            events.extend(attach_events)
        if effect.modifier is not None and not passed and not has_condition(victim, Condition.DEAD):
            events.extend(_lay_modifier(session, victim, effect.modifier))
    transition = effect.transition if someone_failed else None
    if transition is not None:
        events.extend(_leave_calm_creatures(session))
        # A slide relocates the whole party. The party model has one location,
        # so a trap transition moves everyone or no one.
        events.extend(
            _relocate(
                session,
                transition.to_dungeon_id,
                transition.to_level_number,
                transition.to_position,
                transition.to_facing,
                via="trap",
            )
        )
    return events, transition is not None


def _leave_calm_creatures(session) -> list[Event]:
    """End the encounter with calm creatures as `departed` before a trap moves the party away, and return the events.

    A keyed group stays in its area and is remembered at its stance, and a wandering group is gone. The call comes
    before the move because `end_encounter` reads where the party stands. When the trap left no one standing, the
    encounter closes as it does for any fallen party. With no encounter open, or with creatures that aren't calm, it
    does nothing.
    """
    from osrlib.crawl import encounter as encounter_module

    if session.encounter is None or not encounter_module._calm(session.encounter):
        return []
    if not _walkers(session):
        return encounter_module._abandon_encounter(session)
    return encounter_module.end_encounter(session, "departed")


def _relocate(
    session,
    dungeon_id: str,
    level_number: int,
    position,
    facing,
    *,
    narrative=None,
    via: str | None = None,
    transition_ref: str | None = None,
    walked: bool = False,
    placed: bool = False,
) -> list[Event]:
    """Move the party to a cell (transitions, slides): explore, events, hooks.

    `narrative` is the success text the author wrote on the gate the party passed to
    get here. It goes on the `LocationEnteredEvent` for crossing into a new level or
    dungeon. A relocation within one level has no such event, so the text goes on a
    `PartyMovedEvent` for the landing cell instead. A relocation that isn't `walked`
    emits that event only when there's text to report.

    `via` and `transition_ref` describe the crossing. For `UseStairs` and for a passage,
    they're the kind of the transition taken and the cell it stands on. For a slide,
    `via` is `"trap"`, and for the way in, `"entrance"`, with no `transition_ref`, because the
    party took no transition that stands on a cell. Every caller passes `via`, so a consumer
    never has to work out the crossing from where the party ended up. Both go
    on the same `LocationEnteredEvent` as `narrative`, so a relocation within one level
    drops them.

    `walked` is for a passage, which the party crosses on foot with `MoveParty`. The
    relocation then reports the step as well: a `PartyMovedEvent` for the landing cell
    after the crossing's events and before the landing cell's events. Within one level,
    the doors the party opened also swing shut behind it, as they do after any step.
    A relocation to another level shuts them on the way out whether or not the party
    walked.
    """
    from osrlib.crawl._journey import _go_underground

    state = session.dungeon_state
    old_location = state.location
    old_area = None
    leave_events: list[Event] = []
    same_level = (
        old_location.kind == "dungeon"
        and old_location.dungeon_id == dungeon_id
        and old_location.level_number == level_number
    )
    if same_level:
        old_area = _level(session).area_at(old_location.position)
    elif old_location.kind == "dungeon":
        leave_events = _swing_shut(state, leaving_level=True)
    state.location = PartyLocation(
        kind="dungeon", dungeon_id=dungeon_id, level_number=level_number, position=position, facing=facing
    )
    _go_underground(session, dungeon_id)
    # A relocation is an entry into the area the party lands in, even the area it left. A placement runs no
    # arrival checks, so it keeps the record of the area whose keyed encounter the party has met only when it puts
    # the party back in that area, and the next step into an area from outside opens it.
    met_area, found_away = state.entry_checked_area, state.entry_found_away
    _set_entry_checked(session, None)
    events: list[Event] = []
    dungeon_name = session.adventure.dungeon(dungeon_id).name.strip()
    if old_location.kind != "dungeon" or old_location.dungeon_id != dungeon_id:
        events.append(
            LocationEnteredEvent(
                location_kind="dungeon",
                location_id=dungeon_id,
                display_name=dungeon_name,
                level_number=level_number,
                narrative=narrative,
                via=via,
                transition_ref=transition_ref,
            )
        )
    elif old_location.level_number != level_number:
        events.append(
            LocationEnteredEvent(
                location_kind="level",
                location_id=dungeon_id,
                display_name=dungeon_name,
                level_number=level_number,
                narrative=narrative,
                via=via,
                transition_ref=transition_ref,
            )
        )
    events.extend(leave_events)
    # Within one level there is no crossing event, so the PartyMovedEvent for the landing cell
    # contains the gate's success text. The session emits that event for every passage, and for
    # stairs only when there is text to show.
    beat = narrative if same_level else None
    if walked or beat or (placed and same_level):
        events.append(
            PartyMovedEvent(
                # A placement isn't a step: the cell needn't be next to the one the party left.
                code="exploration.party.placed" if placed else "exploration.party.moved",
                x=position[0],
                y=position[1],
                facing=facing.value,
                narrative=beat,
            )
        )
    state.mark_explored(dungeon_id, level_number, position)
    events.extend(_boundary_events(session, old_area, position))
    if (walked or placed) and same_level:
        events.extend(_swing_shut(state))
    if placed:
        area = _level(session).area_at(position)
        if area is not None and _area_ref(session, area.id) == met_area:
            state.entry_checked_area, state.entry_found_away = met_area, found_away
        return events
    events.extend(_enter_hooks(session))
    events.extend(_area_treasure_check(session))
    events.extend(_room_trap_check(session))
    events.extend(_keyed_encounter_check(session))
    return events


def _keyed_encounter_check(session, *, entered_from: Position | None = None) -> list[Event]:
    """Open the keyed encounter of the area the party has just entered.

    The party enters an area when the area it stands in differs from
    `DungeonState.entry_checked_area`, the area this check last ran for. The check sets that field
    and, for an unresolved keyed area, opens the encounter. A step between two cells of one area
    opens nothing. `entered_from` is the cell the party stepped in from, which the encounter keeps
    so a party that evades can go back to it. Only a step passes one.

    The first opening spawns the area's monsters and records their groups in
    `DungeonState.keyed_groups`. A later opening spawns nothing: it brings back the recorded
    survivors, healed for the days since the last encounter with them ended. When no survivor is
    left, the area is resolved and no encounter opens. When the group was left calm, indifferent or friendly, no
    encounter opens either: the group lets the party be, and `Approach` opens the encounter when the players choose
    to.

    After a wipe earlier in the same command, like a chute that killed everyone on
    the way down, the engine spawns no monsters and opens no encounter for the
    dead. An encounter already open leaves the check for a later arrival.
    """
    if session.encounter is not None or session.battle is not None:
        return []
    if not session.party.living_members():
        return []
    level = _level(session)
    area = level.area_at(_position(session))
    state = session.dungeon_state
    if not _set_entry_checked(session, area):
        return []
    assert area is not None and area.encounter is not None, "_set_entry_checked opens only a keyed area"
    area_ref = _area_ref(session, area.id)
    recorded = _recorded_stance(session, area_ref)
    if recorded in _CALM_STANCES:
        # The party knows this group, and it lets the party be, so walking in opens nothing. `Approach` does.
        return []
    # The text reads the state before the meeting, so a variant can tell a first meeting from a later one.
    description = _current_description(session, area.encounter)
    events: list[Event] = []
    if area_ref in state.keyed_groups:
        healing, groups, carried = _keyed_survivors(session, area_ref)
        if not groups:
            del state.keyed_groups[area_ref]
            state.resolved_encounters.append(area_ref)
            return []
        events.extend(healing)
    else:
        groups, carried = _spawn_keyed(session, area, area_ref, events)
    if recorded in (ReactionResult.HOSTILE, ReactionResult.ATTACKS) and not _attacks_on_sight(area, groups):
        # The group remembers the party as an enemy, whatever the author's stance for their first meeting.
        resumed = ReactionResult.HOSTILE
    else:
        resumed = None
    events.extend(_open_keyed(session, area, area_ref, groups, entered_from, description=description, resumed=resumed))
    _assign_carried(session, carried)
    return events


def _attacks_on_sight(area: AreaSpec, groups) -> bool:
    """Whether the area's monsters are of kinds that always attack, with no stance from the author to overrule it.

    Such monsters open every encounter by attacking, so a remembered fight doesn't slow them down.
    """
    from osrlib.crawl.encounter import _always_attacks

    assert area.encounter is not None, "only a keyed area has a record"
    return area.encounter.stance is None and all(
        _always_attacks(instance) for _, _, instances in groups for instance in instances
    )


def _recorded_stance(session, area_ref: str) -> ReactionResult | None:
    """Return the stance the area's group was left in, when some of the group still stands.

    It's `None` for an area whose monsters the party hasn't met or is meeting now, because the record holds no stance
    while the area's encounter is open. A group from a save that recorded no stance has none either. The call draws
    nothing.
    """
    from osrlib.core.effects import Condition, has_condition

    for group in session.dungeon_state.keyed_groups.get(area_ref, ()):
        for monster_id in group.monster_ids:
            monster = session.monsters.get(monster_id)
            if monster is not None and not has_condition(monster, Condition.DEAD):
                return group.stance
    return None


def _calm_group_here(session) -> tuple[AreaSpec, str, ReactionResult] | None:
    """Return the party's area, its reference, and its group's stance, when a calm keyed group stands there.

    `Approach` and the player view both ask this, so the view lists a group exactly where the command accepts one. A
    group the entry check found away under `requires` isn't here. The call draws nothing.
    """
    location = _location(session)
    if location.kind != "dungeon":
        return None
    area = _level(session).area_at(_position(session))
    if area is None or area.encounter is None:
        return None
    area_ref = _area_ref(session, area.id)
    if area_ref in session.dungeon_state.resolved_encounters or not _monsters_home(session, area):
        return None
    stance = _recorded_stance(session, area_ref)
    return (area, area_ref, stance) if stance is not None and stance in _CALM_STANCES else None


def _approach_keyed(session, area: AreaSpec, area_ref: str, stance: ReactionResult) -> list[Event]:
    """Open the encounter with the calm group of the party's area at the stance it was left in.

    Neither side is surprised, because each knows the other is there, and the stance is known, so the session rolls
    neither. The survivors heal for the days since they were last met, and the distance is set, as at any later opening.
    """
    assert area.encounter is not None, "_calm_group_here gives an area with a keyed encounter"
    description = _current_description(session, area.encounter)
    events, groups, carried = _keyed_survivors(session, area_ref)
    events.extend(_open_keyed(session, area, area_ref, groups, None, description=description, resumed=stance))
    _assign_carried(session, carried)
    return events


def _keyed_group_state(session, area_ref: str) -> Literal["calm", "present", "gone"]:
    """Return whether an area's keyed group is calm, present in another stance or unmet, or gone.

    [`GameSession.keyed_group_state`][osrlib.crawl.session.GameSession.keyed_group_state] documents the answers. A
    reference that names no keyed area gives `"gone"`, because nothing is there. The call draws nothing.
    """
    from osrlib.crawl._feature_handles import _area_at_ref
    from osrlib.crawl.encounter import _calm

    parsed = _area_at_ref(session, area_ref)
    if parsed is None or parsed[2].encounter is None or area_ref in session.dungeon_state.resolved_encounters:
        return "gone"
    if session.encounter is not None and session.encounter.area_ref == area_ref:
        return "calm" if _calm(session.encounter) else "present"
    return "calm" if _recorded_stance(session, area_ref) in _CALM_STANCES else "present"


def _monsters_home(session, area: AreaSpec) -> bool:
    """Return whether a keyed area's monsters are home.

    An encounter with no `requires` is always home. For the area the party is in, the answer is the one its entry
    check found, which `DungeonState.entry_found_away` latches for the party's stay, so the cache guard and a listen
    at the room's own door can't follow a condition that changes while the party stands there. Until that check has
    run, after a referee's `PlaceParty` or an evasion's move back, the monsters count as home, and the party's first
    step inside runs the check. For any other area, such as the room beyond a door the party listens at, the
    condition is read as it stands. It draws nothing.
    """
    encounter = area.encounter
    if encounter is None or encounter.requires is None:
        return True
    ref = _area_ref(session, area.id)
    state = session.dungeon_state
    if state.location.kind == "dungeon" and _level(session).area_at(_position(session)) is area:
        return not (ref == state.entry_checked_area and ref == state.entry_found_away)
    return _condition_holds_now(session, area)


def _condition_holds_now(session, area: AreaSpec) -> bool:
    """Return whether a keyed encounter's `requires` holds as the state stands now. It draws nothing."""
    encounter = area.encounter
    if encounter is None or encounter.requires is None:
        return True
    return session._condition_holds(encounter.requires)


def _set_entry_checked(session, area: AreaSpec | None, *, met: bool = False, opens: bool = True) -> bool:
    """Record the party's entry into `area`, decide whether its monsters are home, and say whether to meet them.

    Every path that changes `DungeonState.entry_checked_area` in a dungeon goes through here, so each entry decides
    the away latch, `DungeonState.entry_found_away`, in one place. `area` is the area the party now stands in, on the
    level it is on, or `None` for a corridor or for a party leaving the level. When it's the area already recorded,
    nothing changes and the call returns False. Otherwise:

    - A cell outside every keyed area, or a resolved area, is recorded with no latch.
    - An area whose `requires` doesn't hold now is recorded with the latch set: nobody is home for the stay.
    - With `met`, the party has just met the area's monsters, so they are home whatever the condition says now.
    - With `opens` False, the arrival runs no encounter check, as the move back after an evasion doesn't. An area
      whose monsters are home is then left unrecorded, so the party's first step inside runs the check and meets
      them, and until then they count as home for the cache guard.

    Returns True when the caller should open the area's encounter: the party has entered a keyed area whose monsters
    are home, and `opens` is True and `met` is False. It draws nothing.
    """
    state = session.dungeon_state
    ref = None if area is None else _area_ref(session, area.id)
    if ref == state.entry_checked_area:
        return False
    state.entry_found_away = None
    if area is None or area.encounter is None or ref in state.resolved_encounters:
        state.entry_checked_area = ref
        return False
    if not met and not _condition_holds_now(session, area):
        # Nobody is home, and the answer holds for the stay.
        state.entry_checked_area = state.entry_found_away = ref
        return False
    if not opens and not met:
        state.entry_checked_area = None
        return False
    state.entry_checked_area = ref
    return not met


def _spawn_keyed(session, area: AreaSpec, area_ref: str, events: list[Event]):
    """Spawn an area's monsters for its first opening, record their groups, and roll the lair hoard.

    Returns the groups as `_open_encounter` takes them and the carried treasure for `_assign_carried`, and adds
    the hoard's events to `events`.
    """
    from osrlib.crawl import encounter as encounter_module
    from osrlib.crawl.dungeon import KeyedGroupState
    from osrlib.crawl.session import WANDERING_STREAM

    encounter = area.encounter
    assert encounter is not None, "the caller checks that the area has a keyed encounter"
    groups = []
    carried = []
    templates = []
    for keyed in encounter.monsters:
        if keyed.count_fixed is not None:
            count = keyed.count_fixed
        else:
            assert keyed.count_dice is not None, "a keyed line sets count_fixed or count_dice"
            count = max(1, roll(keyed.count_dice, session.streams.get(WANDERING_STREAM)).total)
        template = session.effective_monsters.get(keyed.template_id)
        templates.append(template)
        instances = session.spawn(keyed.template_id, count, alignment=encounter.alignment, hit_points=keyed.hit_points)
        groups.append((*encounter_module._group_labels(session, instances), instances))
        # Carried treasure is generated at spawn, one keyed line at a time in the order
        # the author listed them, and the lair hoard after that. Keep this order: it
        # fixes the draws on the treasure stream. An author who lists the room's treasure
        # turns the roll off, and then the line draws nothing for it.
        carried.append(_generate_carried_treasure(session, instances) if encounter.carried_treasure else ({}, None))
    session.dungeon_state.keyed_groups[area_ref] = [
        KeyedGroupState(monster_ids=[instance.id for instance in instances], line=line)
        for line, (_, _, instances) in enumerate(groups)
    ]
    # A keyed encounter whose `hoard` is False gets no cache, as for a monster room the
    # stocking roll gave no treasure. The session rolls a lair's hoard once, so a party
    # that evades and comes back finds the same cache.
    if encounter.hoard and area_ref not in session.dungeon_state.generated_lair_hoards:
        session.dungeon_state.generated_lair_hoards.append(area_ref)
        events.extend(_generate_lair_hoard(session, area, templates))
    return groups, carried


def _keyed_survivors(session, area_ref: str):
    """Bring back a keyed area's recorded survivors for a later opening.

    Each recorded group that still has a monster neither dead nor missing comes back in its order, with the
    treasure the record kept. Each wounded survivor first recovers 1d3 hit points for each full day since the
    encounter with it ended, as `natural_healing` heals a resting creature, and the rolls stop once it's at its
    maximum, so a long absence costs at most one draw for each hit point it lacked. The record then lists the
    survivors' ids with no treasure, because the encounter's groups hold it while the encounter is open.

    Returns the referee's healing events (the players didn't see the wounds close), the groups as
    `_open_encounter` takes them, and the carried treasure for `_assign_carried`.
    """
    from osrlib.core.clock import ROUNDS_PER_DAY
    from osrlib.core.combat import natural_healing
    from osrlib.core.effects import Condition, has_condition
    from osrlib.core.events import Visibility
    from osrlib.crawl import encounter as encounter_module
    from osrlib.crawl.dungeon import KeyedGroupState

    healing: list[Event] = []
    groups = []
    carried = []
    kept = []
    for record in session.dungeon_state.keyed_groups[area_ref]:
        instances = [
            monster
            for monster in (session.monsters.get(monster_id) for monster_id in record.monster_ids)
            if monster is not None and not has_condition(monster, Condition.DEAD)
        ]
        if not instances:
            continue
        if record.ended_round is not None:
            days = max(0, session.clock.rounds - record.ended_round) // ROUNDS_PER_DAY
            for monster in instances:
                for _ in range(days):
                    if monster.current_hp >= monster.max_hp:
                        break
                    healing.extend(
                        event
                        for event in natural_healing(
                            monster, session.streams.get(EFFECTS_STREAM), ledger=session.ledger
                        )
                        if event.visibility is Visibility.REFEREE
                    )
        groups.append((*encounter_module._group_labels(session, instances), instances))
        carried.append(
            (
                {
                    monster.id: record.member_treasure[monster.id]
                    for monster in instances
                    if monster.id in record.member_treasure
                },
                record.group_treasure,
            )
        )
        kept.append(KeyedGroupState(monster_ids=[monster.id for monster in instances], line=record.line))
    session.dungeon_state.keyed_groups[area_ref] = kept
    return healing, groups, carried


def _open_keyed(
    session,
    area: AreaSpec,
    area_ref: str,
    groups,
    entered_from: Position | None,
    *,
    description: str,
    resumed: ReactionResult | None = None,
) -> list[Event]:
    """Open the encounter of a keyed area with `groups`, and record the cell the party came in from.

    `description` is the encounter's text for the players. `resumed` is the stance the group remembers, which it takes
    with no reaction roll, or `None` for a meeting that rolls what the author left open. A calm group that the party
    approaches rolls no surprise either, because each side knows the other is there.
    """
    from osrlib.crawl import encounter as encounter_module

    approached = resumed in _CALM_STANCES
    encounter = area.encounter
    assert encounter is not None, "the caller checks that the area has a keyed encounter"
    events = encounter_module._open_encounter(
        session,
        groups=groups,
        kind="keyed",
        area_ref=area_ref,
        monsters_aware=approached or encounter.aware or area_ref in session.alerted_areas,
        party_aware=approached or encounter.party_aware or area_ref in session.heard_areas,
        pinned_stance=encounter.stance if resumed is None else resumed,
        stance_fixed=encounter.stance_fixed,
        distance_feet=encounter.distance_feet,
        description=description,
    )
    if session.encounter is not None and entered_from is not None and _level(session).area_at(entered_from) is not area:
        # Only a step from outside the area leads back out of it. A step inside the area that opens the encounter,
        # after a `PlaceParty` or on a save from an older engine, records no cell.
        session.encounter.entered_from = entered_from
    return events


def _area_extent_feet(area: AreaSpec, origin: Position) -> int:
    """How far a keyed area reaches from the party's cell, in feet: the farthest of its cells, at least one cell.

    It's the grid (Chebyshev) distance to the farthest cell of the area, times 10 feet, the measure the sight line
    takes inside a rectangular room. The monsters are in the area with the party, so an encounter distance can't be
    longer than this. A one-cell area gives one cell, 10 feet, so the cap never brings a distance down to 0 feet.
    The walls don't shorten it, so an area that bends round a corner reaches its far end. It draws nothing.
    """
    farthest = max(max(abs(x - origin[0]), abs(y - origin[1])) for x, y in area.cells)
    return max(1, farthest) * _CELL_FEET


def _swing_shut(state: DungeonState, *, leaving_level: bool = False) -> list[Event]:
    """Doors the party opened swing shut behind it unless wedged.

    With `leaving_level` (a transition or the trip to town), every party-opened
    unwedged door on the departed level shuts, because the party is gone from all
    of them.
    """
    location = state.location
    events: list[Event] = []
    for ref, door in state.doors.items():
        dungeon_id, level_number, (x, y), side = _edge_ref_parts(ref)
        if (dungeon_id, level_number) != (location.dungeon_id, location.level_number):
            continue
        if not door.open or door.wedged or not door.opened_by_party:
            continue
        # The canonical key identifies the edge from its south/east cell's north/west
        # side: the two adjoining cells are (x, y) and its north/west neighbour.
        neighbour = step((x, y), Direction.NORTH if side == "north" else Direction.WEST)
        if leaving_level or location.position not in ((x, y), neighbour):
            door.open = False
            events.append(DoorEvent(code="exploration.door.swung_shut", x=x, y=y, direction=side))
    return events


def _leave_level(state: DungeonState) -> list[Event]:
    """Close the unwedged doors that the party opened on the level it's leaving, for a town or for the road.

    The caller sets the party's new location.
    """
    events = _swing_shut(state, leaving_level=True)
    state.entry_checked_area = state.entry_found_away = None
    return events

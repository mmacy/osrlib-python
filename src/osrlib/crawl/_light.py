"""Light and sight in a dungeon, and the commands that light and put out a light source.

After every accepted command, the session adds the cells the party sees by its light to `DungeonState.seen`. The
encounter procedure limits how far away monsters appear to the party's longest straight line of sight. The handlers
for actions that need light, like picking a lock or reading a scroll, call `_requires_light` before they change
anything.
"""

from functools import cache
from typing import Any

from osrlib.core.clock import ROUNDS_PER_TURN, TimeUnit
from osrlib.core.combat import burning_oil_pool_definition
from osrlib.core.effects import _DEFAULT_LIGHT_FEET, EffectDefinition, _light_radius_feet
from osrlib.core.events import Event
from osrlib.core.items import MagicItemInstance
from osrlib.core.validation import Rejection
from osrlib.crawl._party_location import _cell_ref, _level, _location, _position
from osrlib.crawl._party_members import _consume_item, _find_item, _member_able
from osrlib.crawl.commands import ExtinguishSource, LightSource
from osrlib.crawl.dungeon import Direction, EdgeKind, Position, edge_ref, step
from osrlib.crawl.events import LightEvent, player_copy
from osrlib.data import load_equipment

# The dungeon grid is authored at the classic ten-foot square, so a torch's
# thirty-foot radius reaches three cells of open floor and a straight run of
# three cells is thirty feet of sight.
_CELL_FEET = 10


def _sight_passes(session, level, location, cell: Position, direction: Direction) -> bool:
    """Whether sight (and torchlight) crosses one cell edge.

    Open floor and an open, non-secret door let light through. Walls, blocked
    edges, and shut or undiscovered-secret doors stop it, the same passability
    rules that movement and the edge projection use.

    Args:
        session (osrlib.crawl.session.GameSession): The running session.
        level (osrlib.crawl.dungeon.LevelSpec): The level that contains the cell.
        location: The party's dungeon location, for the door overlay's refs.
        cell: The cell sight leaves.
        direction: Which of the cell's four edges sight crosses.

    Returns:
        True when sight crosses the edge.
    """
    edge = level.edge(cell, direction)
    if edge.kind is EdgeKind.OPEN:
        return True
    if edge.kind is EdgeKind.DOOR:
        ref = edge_ref(location.dungeon_id, location.level_number, cell, direction)
        state = session.dungeon_state.doors.get(ref)
        if edge.door.kind == "secret" and (state is None or not state.discovered):
            return False
        return bool(state.open) if state is not None else edge.door.starts_open
    return False


def _sight_line_feet(session) -> int | None:
    """The longest unobstructed straight sight line from the party's cell, in feet.

    Sight runs cell by cell along each of the four grid directions, crossing only
    the edges `_sight_passes` allows, and the longest of the four runs is how far
    the space lets the party see from where it stands: the chamber's span inside
    a chamber, the whole passage down a straight corridor. On a rectangular room
    this equals the room's extent from the party's cell, since the farthest corner
    is exactly the longer of the two runs away in grid (Chebyshev) distance.

    It measures geometry, not light: darkness doesn't shorten the line, because a
    monster the party can't see is just as far away. Light affects surprise, not
    distance.

    Args:
        session (osrlib.crawl.session.GameSession): The running session.

    Returns:
        The sight line in feet (never shorter than one cell), or `None` when the
        party is not standing on a dungeon cell.
    """
    location = _location(session)
    if location.kind != "dungeon":
        return None
    try:
        level = _level(session)
    except ValueError:
        return None
    origin = _position(session)
    longest = 0
    for direction in Direction:
        cell = origin
        run = 0
        while _sight_passes(session, level, location, cell, direction):
            cell = step(cell, direction)
            run += 1
        longest = max(longest, run)
    return max(1, longest) * _CELL_FEET


def _light_reveal(session) -> tuple[str | None, set[Position]]:
    """Cells the party sees *right now* by the party's light, keyed to their level.

    This is sight, not exploration: the party glimpses the lit room it stands in
    and a few cells down open passages, but these cells never enter the persisted
    explored set, so seeing a room doesn't make walking it later any cheaper. The
    session does persist the result as map memory. After every accepted command it
    adds these cells to
    [`DungeonState.seen`][osrlib.crawl.dungeon.DungeonState.seen], so an
    automap can still show the glimpsed room after the party walks on. Torchlight
    fills the keyed room whole and spills through open doorways out to the light's
    radius. Walls, and shut or undiscovered doors, stop it. Empty unless the party
    stands in a dungeon with a light burning, or on a level lit by daylight
    ([`LevelSpec.light`][osrlib.crawl.dungeon.LevelSpec.light]). In daylight no light's
    radius limits the reveal, so the party sees every cell that sight reaches from where it
    stands, past corners included, and only walls and shut or undiscovered doors stop it.

    Returns:
        The `"{dungeon}:{level}"` explored-map key for the party's level and the
        set of seen cells, or `(None, set())` when nothing is lit.
    """
    location = session.dungeon_state.location
    if location.kind != "dungeon":
        return None, set()
    lit, _ = session.party_light()
    if not lit:
        return None, set()
    try:
        level = session.adventure.dungeon(location.dungeon_id).level(location.level_number)
    except ValueError:
        return None, set()

    from osrlib.crawl._party_location import _daylight
    from osrlib.crawl.session import LIGHT_EFFECT_KINDS

    daylight = _daylight(session)
    living_ids = {member.id for member in session.party.living_members()}
    radius_cells = max(
        (
            _light_radius_feet(effect.definition.params) // _CELL_FEET
            for effect in session.ledger.effects
            if effect.target_ref in living_ids and effect.definition.kind in LIGHT_EFFECT_KINDS
        ),
        default=_DEFAULT_LIGHT_FEET // _CELL_FEET,
    )
    origin = tuple(location.position)
    # The keyed room the party stands in is lit to its far corners, because the
    # party is standing inside it, so its open-connected cells are revealed even
    # past the torch's reach. Elsewhere, light spills through open passages only
    # within that straight-line (Chebyshev) reach. Both cases follow passability:
    # the flood only crosses an edge sight passes, so walls and shut or undiscovered
    # doors stop it, and an alcove sealed off inside a keyed room stays dark.
    area = level.area_at(origin)
    in_room = {tuple(cell) for cell in area.cells} if area is not None else frozenset()
    seen: set[Position] = {origin}
    frontier = [origin]
    while frontier:
        cell = frontier.pop()
        for direction in Direction:
            neighbour = step(cell, direction)
            if neighbour in seen or not level.in_bounds(neighbour):
                continue
            within_reach = daylight or max(abs(neighbour[0] - origin[0]), abs(neighbour[1] - origin[1])) <= radius_cells
            if not (within_reach or neighbour in in_room):
                continue
            if not _sight_passes(session, level, location, cell, direction):
                continue
            seen.add(neighbour)
            frontier.append(neighbour)
    return f"{location.dungeon_id}:{location.level_number}", seen


def _requires_light(
    session, member, *, infravision_suffices: bool, light: tuple[bool, bool] | None = None
) -> list[Rejection]:
    """Return the rejection for an action that `member` can't do without light, or an empty list.

    Pass `light` as the pair that [`party_light`][osrlib.crawl.session.GameSession.party_light] returns to skip
    asking for it again, when one check runs for many members against the same state.
    """
    lit, infravision_allowed = light if light is not None else session.party_light()
    if lit:
        return []
    if infravision_suffices and infravision_allowed and session.member_has_infravision(member):
        return []
    return [Rejection(code="exploration.action.requires_light", params={"character": member.id})]


def _light_checks(session, command: LightSource) -> tuple[Any, list[Rejection], bool]:
    """The checks `LightSource` makes before its first strike, and whether the member needs the tinder box.

    Returns:
        `(member, [], needs_tinder)` when the command passes, else `(None, rejections, False)`. The call reads state
            and takes no draw.
    """
    member, rejections = _member_able(session, command.character_id)
    if rejections:
        return None, rejections, False
    if command.item_id not in ("torch", "lantern", "oil_flask"):
        return None, [Rejection(code="exploration.light.not_a_source", params={"item": command.item_id})], False
    if command.item_id == "oil_flask":
        # Lighting oil ignites a dropped pool on the party's cell, and there is
        # no cell to pool on in town.
        if _location(session).kind != "dungeon":
            return None, [Rejection(code="exploration.item.not_carried", params={"item": "oil_flask"})], False
        pile = session.dungeon_state.piles.get(_cell_ref(session))
        in_pile = pile is not None and any(entry.item_id == "oil_flask" and entry.quantity > 0 for entry in pile.items)
        if not in_pile:
            return None, [Rejection(code="exploration.item.not_carried", params={"item": "oil_flask"})], False
    needs_tinder = not _party_open_flame(session)
    carried = {item_id for item_id in _LIGHTING_ITEMS if _find_item(member, item_id) is not None}
    rejection = _light_carry_rejection(
        member.id, command.item_id, carried, open_flame=not needs_tinder, lantern_free=_lantern_free(session, member)
    )
    if rejection is not None:
        return None, [rejection], False
    return member, [], needs_tinder


def _handle_light_source(session, command: LightSource) -> tuple[list[Rejection], list[Event]]:
    member, rejections, needs_tinder = _light_checks(session, command)
    if rejections:
        return rejections, []
    from osrlib.crawl.session import EXPLORATION_STREAM

    events: list[Event] = []
    # Each try is one strike and one round, as one command without `until_lit` makes it. With `until_lit`, a failed
    # try's round stops the run when it has an event the players see, so they learn of it when a single command
    # would have told them. Otherwise the round's events, which only the referee sees, stay in the result in order,
    # and the next try runs here when the command's own checks still pass, a strike is still needed, and the party's
    # light is as it was. The session's work after a command reads only player events and the state those checks
    # read, so the tries and their draws are the ones that a run of single commands makes.
    tries = 0
    if needs_tinder:
        stream = session.streams.get(EXPLORATION_STREAM)
        while True:
            tries += 1
            if stream.randbelow(6) + 1 <= 2:
                break
            light_before = session.party_light()
            round_events = session.advance_rounds(1)
            if not command.until_lit:
                return [], [
                    LightEvent(code="exploration.light.failed", character_id=member.id, source=command.item_id),
                    *round_events,
                ]
            seen = any(player_copy(event) is not None for event in round_events)
            if not seen:
                _, rejections, still_needs_tinder = _light_checks(session, command)
                seen = bool(rejections) or not still_needs_tinder or session.party_light() != light_before
            if seen or tries == _UNTIL_LIT_TRIES:
                failed = LightEvent(
                    code="exploration.light.failed",
                    character_id=member.id,
                    source=command.item_id,
                    tries=tries,
                    rounds=tries,
                    stopped_by="interrupted" if seen else "limit",
                )
                return [], [*events, failed, *round_events]
            events.extend(round_events)
    if command.item_id == "torch":
        # The torch lit from a stack the member wields stays in their hand, so they can swing it once it burns, as
        # `battle._default_weapon_id` reads `in_hand`. Lighting takes from the pack first, so a member wielding torches
        # lights one from that stack only when the pack has none left.
        held = member.inventory.carried_item("torch")
        in_hand = any(instance is held for instance in member.inventory.wielded)
        _consume_item(member, "torch")
        definition = _light_definition("torch", getattr(load_equipment().get("torch"), "params", {}))
        if in_hand:
            definition = definition.model_copy(update={"params": {**definition.params, "in_hand": True}})
        _, attach_events = _attach_light(session, definition, member.id)
        events.extend(attach_events)
    elif command.item_id == "lantern":
        _consume_item(member, "oil_flask")
        definition = _light_definition("lantern", getattr(load_equipment().get("lantern"), "params", {}))
        _, attach_events = _attach_light(session, definition, member.id)
        events.extend(attach_events)
    else:
        pile = session.dungeon_state.piles[_cell_ref(session)]
        entry = next(entry for entry in pile.items if entry.item_id == "oil_flask")
        if entry.quantity == 1:
            pile.items.remove(entry)
        else:
            entry.quantity -= 1
        if not pile.items and pile.coins.total_coins == 0 and not pile.valuables and not pile.magic_items:
            del session.dungeon_state.piles[_cell_ref(session)]
        _, attach_events = session.ledger.attach(
            burning_oil_pool_definition(),
            _cell_ref(session),
            clock=session.clock,
            allocator=session.allocator,
            registry=session.registry(),
        )
        events.extend(attach_events)
    events.append(
        LightEvent(
            code="exploration.light.lit",
            character_id=member.id,
            source="oil" if command.item_id == "oil_flask" else command.item_id,
            tries=tries if command.until_lit else None,
            rounds=max(tries, 1) if command.until_lit else None,
        )
    )
    events.extend(session.advance_rounds(1))
    return [], events


_UNTIL_LIT_TRIES = ROUNDS_PER_TURN
"""The most tries one [`LightSource`][osrlib.crawl.commands.LightSource] with `until_lit` makes: one turn of rounds."""


_LIGHTING_ITEMS = ("torch", "lantern", "oil_flask", "tinder_box")
"""The catalog ids that `_light_carry_rejection` asks about."""


def _light_carry_rejection(
    member_id: str, item_id: str, carried, *, open_flame: bool, lantern_free: bool = True
) -> Rejection | None:
    """The carrying checks `LightSource` applies to one member, or `None` when they pass.

    The command handler and the player view's supplies summary both decide with this function, so the view's
    `light_reserve_usable` can't disagree with the command. A torch needs a torch. A lantern needs a lantern and an
    oil flask on the same member, and a lantern of theirs that isn't burning: a lantern burns one flask at a time, so
    a member whose lanterns all burn can't light another. When no living member has a flame burning, the member also
    needs a tinder box.
    Lighting a dropped `oil_flask` checks the pile on the party's cell instead of the member's pack, so the handler
    checks the pile before this function and this function asks only for the tinder box.

    Args:
        member_id: The id of the member who would strike the light.
        item_id: `"torch"`, `"lantern"`, or `"oil_flask"`.
        carried: The ids from `_LIGHTING_ITEMS` that the member carries, as `_find_item` finds them.
        open_flame: Whether a living member already has a flame burning, as `_party_open_flame` reports it.
        lantern_free: Whether the member carries a lantern that isn't burning, as `_lantern_free` reports it.

    Returns:
        The rejection the command reports, or `None` when the member passes every carrying check.
    """
    if item_id in ("torch", "lantern") and item_id not in carried:
        return Rejection(code="exploration.item.not_carried", params={"item": item_id})
    if item_id == "lantern" and "oil_flask" not in carried:
        return Rejection(code="exploration.item.not_carried", params={"item": "oil_flask"})
    if item_id == "lantern" and not lantern_free:
        return Rejection(code="exploration.light.already_burning", params={"character": member_id})
    if not open_flame and "tinder_box" not in carried:
        return Rejection(code="exploration.light.no_flame", params={"character": member_id})
    return None


@cache
def _burn_rounds(source: str) -> int:
    """How long one lit torch, or one oil flask in a lantern, burns, in rounds.

    It reads the same catalog params as `_light_definition`, so the supplies summary reports the time a lit source
    burns. That catalog is the built-in one, which doesn't change, so the result is cached.

    Args:
        source: `"torch"` or `"lantern"`.
    """
    return _burn_turns(getattr(load_equipment().get(source), "params", {})) * ROUNDS_PER_TURN


def _burn_turns(params) -> int:
    """The burn time in a torch's or a lantern's catalog params, in turns, with six turns as the default."""
    return int(params.get("burn_turns", params.get("burn_turns_per_flask", 6)))


def _light_definition(source: str, params) -> EffectDefinition:
    burn = _burn_turns(params)
    return EffectDefinition(
        kind="light",
        duration_unit=TimeUnit.TURN,
        duration_amount=burn,
        params={
            "source": source,
            "light_radius_feet": int(params.get("light_radius_feet", 30)),
            "brightness": str(params.get("brightness", "flame")),
        },
    )


def _attach_light(session, definition: EffectDefinition, bearer_id: str):
    return session.ledger.attach(
        definition, bearer_id, clock=session.clock, allocator=session.allocator, registry=session.registry()
    )


def _party_open_flame(session) -> bool:
    living_ids = {member.id for member in session.party.living_members()}
    return any(
        effect.target_ref in living_ids
        and effect.definition.kind == "light"
        and effect.definition.params.get("brightness") == "flame"
        for effect in session.ledger.effects
    )


def _handle_extinguish_source(session, command: ExtinguishSource) -> tuple[list[Rejection], list[Event]]:
    member, rejections = _member_able(session, command.character_id)
    if rejections:
        return rejections, []
    burning = [
        effect
        for effect in session.ledger.active_on(member.id, "light")
        if effect.definition.params.get("source") in ("torch", "lantern")
    ]
    if not burning:
        return [Rejection(code="exploration.light.not_burning", params={"character": member.id})], []
    events: list[Event] = []
    for effect in burning:
        source = str(effect.definition.params.get("source"))
        events.extend(session.ledger.release(effect.effect_id, session.registry()))
        events.append(LightEvent(code="exploration.light.extinguished", character_id=member.id, source=source))
    return [], events


def _burning_lanterns(session, member_id: str) -> list:
    """The `lantern` light effects burning on a member, in the ledger's order."""
    return [
        effect
        for effect in session.ledger.active_on(member_id, "light")
        if effect.definition.params.get("source") == "lantern"
    ]


def _lanterns_carried(member) -> int:
    """How many lanterns a member carries, by the mundane lookup `LightSource` uses."""
    return sum(
        instance.quantity
        for instance in member.inventory.all_instances()
        if not isinstance(instance, MagicItemInstance) and instance.template.id == "lantern"
    )


_NO_LANTERN = "no_lantern"
"""The key in a lantern light's effect state that marks a light with no lantern under it.

Only a save from osrlib 2.18.0 or earlier can hold such a light, because those versions left a lantern's light on the
member a lantern left. [`load_game`][osrlib.persistence.load_game] marks it, through `_mark_lights_without_lanterns`.
A marked light keeps burning on its holder until it runs out, lights the party as any light does, and never moves,
goes out with a lantern, or counts against a lantern the member carries."""


def _held_lanterns(session, member) -> list:
    """The member's burning lantern lights that a lantern of theirs holds, in the ledger's order.

    A lantern stays in the pack while it burns, so the member carries a lantern for each of these. A light that
    `_mark_lights_without_lanterns` marked isn't one of them.
    """
    return [effect for effect in _burning_lanterns(session, member.id) if not effect.state.get(_NO_LANTERN)]


def _mark_lights_without_lanterns(session) -> None:
    """Mark each lantern light that no lantern of its holder holds, the newest first, in a session just loaded.

    A save from osrlib 2.18.0 or earlier can hold more lantern lights on a member than the lanterns they carry. Each
    light beyond the member's lanterns gets `_NO_LANTERN` in its state, so a lantern the member carries, or picks up
    later, can still be lit. The call draws nothing and adds no event.
    """
    for member in session.party.members:
        held = _held_lanterns(session, member)
        spare = len(held) - _lanterns_carried(member)
        for effect in held[len(held) - spare :] if spare > 0 else []:
            effect.state = {**effect.state, _NO_LANTERN: True}


def _lantern_free(session, member) -> bool:
    """Whether the member carries a lantern that isn't burning: more lanterns than the lights their lanterns hold."""
    return _lanterns_carried(member) > len(_held_lanterns(session, member))


def _lights_that_left(session, member, lanterns_left: int, *, burning_first: bool) -> list:
    """The held lantern lights that leave `member` with `lanterns_left` of their lanterns, the newest first.

    With `burning_first`, as when a companion takes a helpless member's goods, each lantern that leaves is a burning
    one while the member has one. Otherwise the member chooses, as when they give or drop, and an unlit spare goes
    before a burning lantern, so the lights leave only once the unlit lanterns are gone. Either way, no more lights
    leave than lanterns did.
    """
    held = _held_lanterns(session, member)
    if burning_first:
        count = min(lanterns_left, len(held))
    else:
        unlit = max(0, _lanterns_carried(member) + lanterns_left - len(held))
        count = min(len(held), lanterns_left, max(0, lanterns_left - unlit))
    return held[len(held) - count :] if count > 0 else []


def _burning_torches(session, member_id: str) -> list:
    """The `torch` light effects burning on a member, in the ledger's order.

    Lighting a torch uses the item up, so these are the member's burning torches.
    """
    return [
        effect
        for effect in session.ledger.active_on(member_id, "light")
        if effect.definition.params.get("source") == "torch"
    ]


def _carry_lantern_lights(session, giver, recipient, lanterns_left: int, *, burning_first: bool) -> int:
    """Move to `recipient` the lights of the burning lanterns among the `lanterns_left` that left `giver`.

    `GiveItems`, `TakeItems`, a battle's `give_item` declaration, and `RemoveMember` with `give_to` call this after
    the lanterns move, with the number of lanterns that left. `_lights_that_left` picks the lights, so a take moves a
    burning lantern before an unlit one and a give hands over an unlit spare first. Each light keeps its effect id
    and its expiry, so it burns for the time it had. The lantern is in the event that reports the hand-over, which
    lists it in `lit_item_ids`, and the player view shows the light on its new carrier, so the move adds no event of
    its own. Returns how many lights moved.
    """
    moving = _lights_that_left(session, giver, lanterns_left, burning_first=burning_first)
    for effect in moving:
        effect.target_ref = recipient.id
    return len(moving)


def _douse_lanterns(session, member, effects) -> list[Event]:
    """Put out the given lantern lights of `member`, with the ledger's release and a player `LightEvent` for each."""
    events: list[Event] = []
    for effect in effects:
        events.extend(session.ledger.release(effect.effect_id, session.registry()))
        events.append(LightEvent(code="exploration.light.extinguished", character_id=member.id, source="lantern"))
    return events


def _douse_dropped_lanterns(session, member, lanterns_left: int) -> list[Event]:
    """Put out the lights of the burning lanterns among the `lanterns_left` that `member` dropped, with events.

    A dropped lantern goes out, as [`ExtinguishSource`][osrlib.crawl.commands.ExtinguishSource] puts one out: the oil
    left in it is lost. The session has no light that burns on a cell and lights the party, so a lantern on the floor
    can't go on lighting the party. The member chooses what to drop, so an unlit spare goes before a burning lantern.
    Each light out gives the ledger's release and a player-visible `LightEvent` at `exploration.light.extinguished`.
    """
    return _douse_lanterns(session, member, _lights_that_left(session, member, lanterns_left, burning_first=False))


def _settle_lantern_lights(session) -> list[Event]:
    """Put out each held lantern light whose lantern left its holder some other way, and return the events.

    The hand-overs and the drops move or put out the lights of the lanterns they move. A lantern can also leave a
    member through a referee's `RemoveItem`, a toll a gate or a trigger takes, or an attack that destroys equipment,
    and the session calls this after every accepted command to put such a light out, the newest first, with an
    `exploration.light.extinguished` event. A light that `_mark_lights_without_lanterns` marked isn't held, so it
    burns on. The call draws nothing.
    """
    events: list[Event] = []
    for member in session.party.members:
        held = _held_lanterns(session, member)
        spare = len(held) - _lanterns_carried(member)
        if spare > 0:
            events.extend(_douse_lanterns(session, member, held[len(held) - spare :]))
    return events

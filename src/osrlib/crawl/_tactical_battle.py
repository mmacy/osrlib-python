"""The grid of a tactical battle: opening it, who stands where, who sees whom, entering, and leaving.

The commands that play a tactical battle are in `_tactical_turns`. This module holds what they and the rest of the
session read and change about the grid: the battlefield a battle opens on, the placement, the occupancy rules of a
move, the party's sight of each monster, the entry of a combatant waiting off the field, and the party's flight
through an exit. Nothing here draws a random number.
"""

import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar

from osrlib.core import tactical as _kernel
from osrlib.core.combat import cannot_move, incapacitated
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import Event, Visibility
from osrlib.core.tactical import Battlefield, Facing, Square
from osrlib.core.validation import Rejection
from osrlib.crawl._group_fields import _group_fields
from osrlib.crawl.commands import SessionMode
from osrlib.crawl.dungeon import PartyLocation
from osrlib.crawl.events import BattlefieldSetEvent, CombatantPlacedEvent, PartyMovedEvent
from osrlib.crawl.tactical import (
    OPEN_FIELD_FEET,
    CombatantSquare,
    DerivedField,
    Placement,
    SuppliedField,
    TacticalBattle,
    choose_anchors,
    derive_field,
    door_edges,
    open_field,
    place_combatants,
)

_FAR = 10**9
"""A distance no light, infravision, or missile reaches, for a combatant out of line of sight or off the field."""

_MELEE_FEET = 5
"""The reach of a melee attack, the SRD's "5’ or less", which a combatant on a square next to another has."""

_EDGE = re.compile(r"(0|[1-9][0-9]*),(0|[1-9][0-9]*):(north|west)")


def _fights_on_grid(session) -> bool:
    """Whether a battle that opens now is on a grid at any distance: the ruleset asks for one, in a dungeon.

    For a battle on a hex, `_tactical_hex._close_in` decides.
    """
    return session.ruleset.combat_mode == "tactical" and session.dungeon_state.location.kind == "dungeon"


def _on_hex(session) -> bool:
    """Whether the party is on a hex, where a tactical battle has no dungeon map under it."""
    return session.dungeon_state.location.kind == "wilderness"


def _grid(session) -> TacticalBattle | None:
    """The open battle's grid, or `None` when no battle is open or it's an abstract battle."""
    return session.battle.grid if session.battle is not None else None


# ---------------------------------------------------------------------- who is on the field


def _members_by_id(session) -> dict:
    return {member.id: member for member in session.party.members}


def _group_of(session, combatant_id: str):
    """The encounter group a monster belongs to, or `None` for a party member or a monster in no group."""
    if session.encounter is None:
        return None
    for group in session.encounter.groups:
        if combatant_id in group.monster_ids:
            return group
    return None


def _creature(session, combatant_id: str):
    """The party member or monster with this id, or `None`."""
    member = _members_by_id(session).get(combatant_id)
    return member if member is not None else session.combatant(combatant_id)


def _is_member(session, combatant_id: str) -> bool:
    return combatant_id in _members_by_id(session)


_MEMO: ContextVar[dict | None] = ContextVar("_tactical_memo", default=None)
"""The answers `_memo` keeps while a preview runs, or `None` outside one."""


@contextmanager
def _memoized() -> Iterator[None]:
    """Keep the answers of `_present`, `_members_seeing`, `_seen_monsters`, `_seen_squares`, and the shown walls.

    A preview reads the session and changes nothing, so within one preview call each of those answers stays the same,
    and the checks it runs a few hundred times can share them. Nothing outside a preview uses the memo, because a
    command changes what they answer. A block inside another keeps the outer block's memo.
    """
    if _MEMO.get() is not None:
        yield
        return
    token = _MEMO.set({})
    try:
        yield
    finally:
        _MEMO.reset(token)


def _memo(name: str, session, grid: TacticalBattle, key, compute: Callable[[], object]):
    """The answer `compute` gives, kept in the memo by the session, the grid, and `key` while a preview runs.

    The memo holds the session and the grid it keyed each answer by, so no other object takes their ids while it
    lasts.
    """
    memo = _MEMO.get()
    if memo is None:
        return compute()
    slot = (name, id(session), id(grid), key)
    kept = memo.get(slot)
    if kept is None or kept[0] is not session or kept[1] is not grid:
        kept = (session, grid, compute())
        memo[slot] = kept
    return kept[2]


def _present(session, grid: TacticalBattle) -> dict[str, Square]:
    """The squares of the living combatants on the field, keyed by id, in the order of `positions`.

    A dead combatant, a monster of a group that fled, and an id that is no member and no monster of the encounter
    aren't present, so they stop nobody. A statue is present, because it still fills its square.
    """
    return dict(_memo("present", session, grid, None, lambda: _present_now(session, grid)))  # type: ignore[arg-type]


def _present_now(session, grid: TacticalBattle) -> dict[str, Square]:
    """`_present`'s answer, worked out from the session."""
    members = _members_by_id(session)
    present: dict[str, Square] = {}
    for combatant_id, where in grid.positions.items():
        if combatant_id in members:
            creature = members[combatant_id]
        else:
            group = _group_of(session, combatant_id)
            if group is None or group.fled:
                continue
            creature = session.combatant(combatant_id)
        if creature is None or has_condition(creature, Condition.DEAD):
            continue
        present[combatant_id] = where.square
    return present


def _sides(session, present: dict[str, Square], mover_id: str) -> tuple[dict[str, Square], dict[str, Square]]:
    """The present allies of `mover_id`, itself left out, and its present enemies, each keyed by id."""
    mine = _is_member(session, mover_id)
    allies = {cid: sq for cid, sq in present.items() if cid != mover_id and _is_member(session, cid) == mine}
    enemies = {cid: sq for cid, sq in present.items() if _is_member(session, cid) != mine}
    return allies, enemies


def _able(session, combatant_id: str) -> bool:
    """Whether a combatant is in the fight: not dead, paralysed, turned to stone, or asleep."""
    creature = _creature(session, combatant_id)
    return creature is not None and not incapacitated(creature)


def _neighbours(battlefield: Battlefield, square: Square) -> list[Square]:
    """The squares next to `square` in melee reach, clockwise from north (see `adjacent`)."""
    found = []
    for facing in Facing:
        dx, dy = facing.vector
        other = (square[0] + dx, square[1] + dy)
        if battlefield.in_bounds(other) and _kernel.adjacent(battlefield, square, other):
            found.append(other)
    return found


def _side_sees(session, grid: TacticalBattle, viewer_id: str) -> frozenset[str]:
    """The ids of the present enemies of `viewer_id` that its side can see.

    The party sees every monster on the field that isn't invisible (see `_seen_monsters`), and the monsters see every
    member who isn't invisible.
    """
    present = _present(session, grid)
    if _is_member(session, viewer_id):
        return _seen_monsters(session, grid)
    members = _members_by_id(session)
    return frozenset(
        member_id
        for member_id in present
        if member_id in members and not has_condition(members[member_id], Condition.INVISIBLE)
    )


def _visible_enemies(session, grid: TacticalBattle, mover_id: str, present: dict[str, Square]) -> dict[str, Square]:
    """The present enemies of `mover_id` its side can see, keyed by id, in the order of `positions`."""
    _, enemies = _sides(session, present, mover_id)
    seen = _side_sees(session, grid, mover_id)
    return {enemy: square for enemy, square in enemies.items() if enemy in seen}


def _engaged_with(session, grid: TacticalBattle, combatant_id: str, present: dict[str, Square]) -> list[str]:
    """The ids of the able enemies next to the combatant that its side can see, in the order of `positions`.

    An enemy the combatant's side can't see doesn't put it in melee.
    """
    here = present.get(combatant_id)
    if here is None:
        return []
    return [
        enemy
        for enemy, square in _visible_enemies(session, grid, combatant_id, present).items()
        if _able(session, enemy) and _kernel.adjacent(grid.battlefield, here, square)
    ]


def _stopping_squares(
    session, grid: TacticalBattle, enemies: dict[str, Square], leaving: Iterable[str] = ()
) -> frozenset[Square]:
    """The squares next to an able enemy, where a move ends, except next to the enemies in `leaving`.

    A fighting withdrawal or a retreat breaks off from the enemies the mover stood next to, so squares next to those
    enemies alone don't stop it.
    """
    skip = set(leaving)
    squares: set[Square] = set()
    for enemy, square in enemies.items():
        if enemy in skip or not _able(session, enemy):
            continue
        squares.update(_neighbours(grid.battlefield, square))
    return frozenset(squares)


def _budget(session, combatant_id: str, declared: str | None) -> int:
    """The movement points the combatant spends in a round.

    The rate is its encounter rate, doubled by *haste* and halved for a fighting withdrawal, as the abstract battle's
    `_fall_back_feet` reads it.
    """
    from osrlib.crawl.battle import _encounter_rate, _haste_multiplier

    creature = _creature(session, combatant_id)
    if creature is None:
        return 0
    rate = _encounter_rate(creature, session)
    if declared == "fighting_withdrawal":
        rate //= 2
    return _kernel.movement_points(rate * _haste_multiplier(session, combatant_id, "movement_multiplier"))


def _declared_move(grid: TacticalBattle, member_id: str) -> str | None:
    """The melee movement the member declared for the open round, or `None`."""
    round_ = grid.round
    declaration = round_.declarations.get(member_id) if round_ is not None else None
    return declaration.move if declaration is not None else None


def _movement_left(session, grid: TacticalBattle, member_id: str) -> int:
    """The points a member has left this round, or their whole budget between rounds."""
    round_ = grid.round
    declared = _declared_move(grid, member_id)
    spent = round_.movement_spent.get(member_id, 0) if round_ is not None else 0
    return max(0, _budget(session, member_id, declared) - spent)


# ---------------------------------------------------------------------- sight


class _GridGeometry:
    """The battle helpers' geometry on a grid: distances in feet between squares, along lines of sight.

    It measures a member to a group as the nearest of the group's present monsters the member has line of sight
    to, and two members by the squares they stand on. A combatant off the field, or out of line of sight, is too far
    for any light or infravision. A member is in a group's front rank when they stand next to one of its monsters.
    """

    aim: Square | None = None
    """The square an area is placed on, which `_tactical_magic._Cast` sets for a magic action."""
    toward: Square | None = None
    """The square a line from a point runs toward, which `_tactical_magic._Cast` sets for a magic action."""

    def __init__(self, session, grid: TacticalBattle, moved: dict[str, Square] | None = None) -> None:
        self._grid = grid
        self._present = {**_present(session, grid), **(moved or {})}

    def _feet(self, a: str, b: str) -> int:
        here, there = self._present.get(a), self._present.get(b)
        if here is None or there is None or not _kernel.has_line_of_sight(self._grid.battlefield, here, there):
            return _FAR
        return _kernel.distance_feet(here, there)

    def distance(self, member_id: str, group) -> int:
        return min((self._feet(member_id, monster_id) for monster_id in group.monster_ids), default=_FAR)

    def between(self, member_id: str, other_id: str) -> int:
        return self._feet(member_id, other_id)

    def in_front_rank(self, member_id: str, group) -> bool:
        here = self._present.get(member_id)
        return here is not None and any(
            (there := self._present.get(monster_id)) is not None
            and _kernel.adjacent(self._grid.battlefield, here, there)
            for monster_id in group.monster_ids
        )

    def reaches(self, session, member_id: str, creature, group) -> bool:
        """Whether the creature stands on one of the eight squares next to the member, in melee reach."""
        here, there = self._present.get(member_id), self._present.get(creature.id)
        return here is not None and there is not None and _kernel.adjacent(self._grid.battlefield, here, there)

    def front_rows(self, session) -> frozenset[str]:
        """The members who stand next to an able enemy the party can see, and so can't hide."""
        return frozenset(
            member_id
            for member_id in self._present
            if _is_member(session, member_id) and _engaged_with(session, self._grid, member_id, self._present)
        )

    def cast_targets(self, session, declaration, spell, mode):
        """A spell's targets on the grid, as `_tactical_magic._grid_cast_targets` finds them."""
        from osrlib.crawl._tactical_magic import _grid_cast_targets

        return _grid_cast_targets(session, self, declaration, spell, mode)

    def device_area(self, session, declaration, member, template):
        """The creatures on the squares a device's area covers, as `_tactical_magic._grid_device_area` finds them."""
        from osrlib.crawl._tactical_magic import _grid_device_area

        return _grid_device_area(session, self, member, template)

    def turns(self, session, member_id: str, monster) -> bool:
        """Whether the member has the monster in view (see `_members_seeing`), which a turning on the grid needs."""
        return member_id in _members_seeing(session, self._grid, monster.id)

    def silenced(self, session, member_id: str) -> bool:
        """Whether a stationary *silence* lies on the cell under the member's square (see `_silenced`)."""
        from osrlib.crawl._tactical_magic import _silenced

        return _silenced(session, self._grid, member_id)

    def from_campfire(self, group) -> int:
        """The distance from the party's anchor, where the fire burns, to the group's nearest monster on the field."""
        fire = self._grid.party_anchor
        return min(
            (
                _kernel.distance_feet(fire, self._present[monster_id])
                for monster_id in group.monster_ids
                if monster_id in self._present
            ),
            default=_FAR,
        )


class _Aim(_GridGeometry):
    """The grid's geometry for one attack: every distance to a group is the distance to the one creature `focus_id`.

    A combatant next to the creature, in melee reach, is 5' from it. Any other combatant is at least 6' from it, the
    kernel's distance in feet along a line of sight, and out of reach of light, infravision, and missiles without
    one. The abstract battle's checks for an attack on a group then judge the attack on that creature.
    """

    def __init__(self, session, grid: TacticalBattle, focus_id: str) -> None:
        super().__init__(session, grid)
        self._focus = focus_id

    def distance(self, member_id: str, group) -> int:
        here, there = self._present.get(member_id), self._present.get(self._focus)
        if here is None or there is None:
            return _FAR
        if _kernel.adjacent(self._grid.battlefield, here, there):
            return _MELEE_FEET
        if not _kernel.has_line_of_sight(self._grid.battlefield, here, there):
            return _FAR
        return max(_kernel.distance_feet(here, there), _MELEE_FEET + 1)

    def in_front_rank(self, member_id: str, group) -> bool:
        return self.distance(member_id, group) == _MELEE_FEET


def _members_seeing(session, grid: TacticalBattle, monster_id: str) -> tuple[str, ...]:
    """The members on the field who have the monster in view, in marching order.

    A member has a monster in view when the member is living and isn't blind, the monster is on the field and isn't
    invisible, and the member has line of sight to its square. Light and infravision don't enter into it, because in
    a tactical battle the party sees every monster on the field that isn't invisible (see `_seen_monsters`). This
    test says which members have it in view, which a turning needs and `EncounterGroupView.seen_by` reports.
    """
    return _memo(  # type: ignore[return-value]
        "seeing", session, grid, monster_id, lambda: _members_seeing_now(session, grid, monster_id)
    )


def _members_seeing_now(session, grid: TacticalBattle, monster_id: str) -> tuple[str, ...]:
    """`_members_seeing`'s answer, worked out from the session."""
    present = _present(session, grid)
    there = present.get(monster_id)
    if there is None or not _visible_monster(session, monster_id):
        return ()
    return tuple(
        member.id
        for member in session.party.living_members()
        if not has_condition(member, Condition.BLIND)
        and (here := present.get(member.id)) is not None
        and _kernel.has_line_of_sight(grid.battlefield, here, there)
    )


def _visible_monster(session, monster_id: str) -> bool:
    """Whether the monster isn't invisible, so the party sees it while it's on the field."""
    monster = session.combatant(monster_id)
    return monster is not None and not has_condition(monster, Condition.INVISIBLE)


def _seen_monsters(session, grid: TacticalBattle) -> frozenset[str]:
    """The ids of the monsters the party sees: every monster of the encounter on the field that isn't invisible.

    Light, infravision, and line of sight don't hide a monster in a tactical battle. The OSE SRD's one rule of sight
    in combat is that a blind character can't attack, and the abstract battle accepts an attack at a group in the
    dark, so every monster of a group the party meets is on the field for the players from the moment the battle
    opens, and stays there when it walks out of the light or around a corner. Only invisibility takes a monster out
    of view, until an attack or a spell ends it. This is the party's knowledge, which `TacticalView.combatants`, the
    group's `distance_feet`, the visibility of the events about a monster, and the squares in `TacticalView.seen`
    read. Which members have a monster in view is `_members_seeing`.
    """
    return _memo("seen", session, grid, None, lambda: _seen_monsters_now(session, grid))  # type: ignore[return-value]


def _seen_monsters_now(session, grid: TacticalBattle) -> frozenset[str]:
    """`_seen_monsters`'s answer, worked out from the session."""
    members = _members_by_id(session)
    return frozenset(
        combatant_id
        for combatant_id in _present(session, grid)
        if combatant_id not in members and _visible_monster(session, combatant_id)
    )


def _unseen_creatures(session, grid: TacticalBattle) -> frozenset[str]:
    """The ids of the encounter's creatures the party can't see: every one that isn't on the field and visible."""
    seen = _seen_monsters(session, grid)
    return frozenset(
        monster_id for group in session.encounter.groups for monster_id in group.monster_ids if monster_id not in seen
    )


def _group_sight(session, grid: TacticalBattle, group) -> tuple[bool, tuple[str, ...]]:
    """Whether the party's light reaches one of the group's monsters, and the members who have one of them in view.

    These are `EncounterGroupView.lit` and `seen_by` on the grid. Neither decides whether the players see the group's
    monsters, which `_seen_monsters` does.
    """
    from osrlib.crawl.battle import _group_lit

    lit = _group_lit(session, group, _GridGeometry(session, grid))
    seeing: set[str] = set()
    for monster_id in group.monster_ids:
        seeing.update(_members_seeing(session, grid, monster_id))
    return lit, tuple(member.id for member in session.party.living_members() if member.id in seeing)


def _group_distance(session, grid: TacticalBattle, group) -> int | None:
    """The distance on the grid from the nearest member to the nearest monster of the group that the party sees.

    The distance is in feet, a straight line between squares as [`distance_feet`][osrlib.core.tactical.distance_feet]
    measures it. The monsters it measures to are the ones `TacticalView.combatants` lists (see `_seen_monsters`), so
    the number shows the players nothing that the battlefield doesn't. It's `None` when the party sees no monster of
    the group on the field, such as a group whose monsters are all invisible, dead, or gone, or a battle with no member
    on the field. A group on its way to the field is as far away as `TacticalBattle.approaching` says, while it has a
    living monster.
    """
    if group.id in grid.approaching:
        living = any(_alive(session, monster_id) for monster_id in group.monster_ids)
        return grid.approaching[group.id] if living else None
    present = _present(session, grid)
    seen = _seen_monsters(session, grid)
    monsters = [present[monster_id] for monster_id in group.monster_ids if monster_id in seen]
    members = [present[member.id] for member in session.party.members if member.id in present]
    if not monsters or not members:
        return None
    return min(_kernel.distance_feet(member, monster) for member in members for monster in monsters)


def _visibility(session, grid: TacticalBattle, combatant_id: str) -> Visibility:
    """Player visibility for an event about a member, or about a monster the party sees (see `_seen_monsters`)."""
    if _is_member(session, combatant_id) or combatant_id in _seen_monsters(session, grid):
        return Visibility.PLAYER
    return Visibility.REFEREE


def _naming(session, combatant_id: str) -> dict:
    """The `group_id` and `label` fields of an event about a combatant: empty for a member."""
    group = _group_of(session, combatant_id)
    if group is None:
        return {"group_id": None, "label": ""}
    return {"group_id": group.id, "label": _group_fields(session, group)["label"]}


def _seen_squares(session, grid: TacticalBattle) -> frozenset[Square] | None:
    """The squares of a derived battlefield the party sees, or `None` for a supplied one, where it sees them all.

    They're the squares of cells in the party's map memory, the cells it has walked into or its light has shown it,
    the squares of the members, of the monsters the party sees (see `_seen_monsters`), and of the bodies on the field
    (see `_tactical_monsters._bodies`), and the squares along each open line of sight from a member to one of those
    monsters or bodies (see `_sight_line_squares`). The view, the previews, and every check that asks whether ground
    is seen read this one answer.
    """
    return _memo("squares", session, grid, None, lambda: _seen_squares_now(session, grid))  # type: ignore[return-value]


def _seen_squares_now(session, grid: TacticalBattle) -> frozenset[Square] | None:
    """`_seen_squares`'s answer, worked out from the session."""
    field = grid.field
    if field is None:
        return None
    location = session.dungeon_state.location
    key = f"{location.dungeon_id}:{location.level_number}"
    memory = session.dungeon_state
    cells = {tuple(cell) for source in (memory.explored, memory.seen) for cell in source.get(key, ())}
    squares: set[Square] = set()
    for cell in sorted(cells):
        try:
            squares.update(field.squares_of(cell))
        except ValueError:
            continue
    from osrlib.crawl._tactical_monsters import _bodies

    shown = set(_members_by_id(session)) | set(_seen_monsters(session, grid))
    squares.update(where.square for combatant_id, where in grid.positions.items() if combatant_id in shown)
    squares.update(_bodies(session, grid).values())
    squares.update(_sight_line_squares(session, grid))
    return frozenset(squares)


def _sight_line_squares(session, grid: TacticalBattle) -> set[Square]:
    """The squares along each open line of sight from a member to a monster the party sees or a body on the field.

    The members are the ones `_members_seeing` counts: on the field, living, and not blind. The squares of a line are
    the ones the kernel's `sight_line` walks from the member's square to the target's, so they're exactly the ground
    the line-of-sight test found open, and a line the test refuses gives none. They show the players nothing the
    monster's or the body's place on the field doesn't: the way between is open. The squares are worked out from
    where the combatants stand now and never join the party's map memory, so a line's squares go dark again when a
    wall, a closed door, or a move closes it, unless something else shows them.
    """
    from osrlib.crawl._tactical_monsters import _bodies

    present = _present(session, grid)
    eyes = [
        present[member.id]
        for member in session.party.living_members()
        if member.id in present and not has_condition(member, Condition.BLIND)
    ]
    targets = {present[monster_id] for monster_id in _seen_monsters(session, grid)}
    targets.update(_bodies(session, grid).values())
    squares: set[Square] = set()
    for here in eyes:
        for there in targets:
            squares.update(_kernel.sight_line(grid.battlefield, here, there) or ())
    return squares


def _edge_squares(key: str) -> tuple[Square, Square]:
    """The two squares a battlefield's edge key lies between: the one to its north or west, then the one it names."""
    match = _EDGE.fullmatch(key)
    assert match is not None, key
    x, y = int(match[1]), int(match[2])
    return ((x, y - 1) if match[3] == "north" else (x - 1, y)), (x, y)


def _edge_between(a: Square, b: Square) -> str:
    """The key of the edge between two squares that share a side, spelled as the kernel's `edge_key` spells it.

    `edge_key` refuses a square with a negative coordinate, and a path the check of a move reads may hold one. For
    two squares off the level's north or west this gives a key with a negative number, which no battlefield holds.
    """
    if a[0] != b[0]:
        return f"{max(a[0], b[0])},{a[1]}:west"
    return f"{a[0]},{max(a[1], b[1])}:north"


def _edge_order(key: str) -> tuple[int, int, str]:
    """Where an edge key sorts in a battlefield's order: by `y`, then `x`, with `north` before `west`."""
    _, (x, y) = _edge_squares(key)
    return y, x, key.rpartition(":")[2]


def _shown_exits(session, grid: TacticalBattle) -> tuple[str, ...]:
    """The exits the player view lists, `TacticalView.exits`: the battlefield's exits beside a square the party sees."""
    squares = _seen_squares(session, grid)
    exits = grid.battlefield.exits
    if squares is None:
        return tuple(exits)
    return tuple(key for key in exits if any(square in squares for square in _edge_squares(key)))


def _shown_walls(session, grid: TacticalBattle) -> tuple[str, ...]:
    """The walls the player view lists, `TacticalView.walls`, in the battlefield's order.

    On a supplied battlefield they're the battlefield's walls. On a derived one they're the battlefield's walls beside
    a square the party sees, and each side of a seen square a combatant can stand on where the ground ends: the
    square on the other side is off the battlefield or is a blocked square the party hasn't seen, and the edge isn't
    one of the battlefield's exits. `derive_field` records neither kind of edge as a wall, since the boundary and a
    blocked square stop a move without one, so without them the view would show solid rock and floor the party hasn't
    seen alike. On the level such an edge is a wall, a closed door, or a passage's side, because the field's flood
    stops at open floor only where it leaves an exit. A blocked square the party has seen gets no walls of its own,
    since it's a cell off the field and nothing says what lies past it.

    The keys are `edge_key`'s, each once. The view and the check of a move (see `_barring_walls`) both read this
    list, so a move is never refused for a wall the players aren't shown, nor accepted across one they are.
    """
    return _memo("walls", session, grid, None, lambda: _shown_walls_now(session, grid))  # type: ignore[return-value]


def _shown_walls_now(session, grid: TacticalBattle) -> tuple[str, ...]:
    """`_shown_walls`'s answer, worked out from the session."""
    battlefield = grid.battlefield
    squares = _seen_squares(session, grid)
    if squares is None:
        return tuple(battlefield.walls)
    blocked = set(battlefield.blocked)
    exits = set(battlefield.exits)
    walls = {key for key in battlefield.walls if any(square in squares for square in _edge_squares(key))}
    for square in squares:
        if square in blocked:
            continue
        for side in (Facing.NORTH, Facing.EAST, Facing.SOUTH, Facing.WEST):
            dx, dy = side.vector
            beyond = (square[0] + dx, square[1] + dy)
            if not battlefield.in_bounds(beyond) or (beyond in blocked and beyond not in squares):
                key = _kernel.edge_key(square, side)
                if key not in exits:
                    walls.add(key)
    return tuple(sorted(walls, key=_edge_order))


def _barring_walls(session, grid: TacticalBattle) -> frozenset[str]:
    """The sides the player view lists as walls and not as exits, which the check of a move lets no step cross.

    A side the view lists in both `walls` and `exits` is an exit inside the battlefield, and it's left out, so a step
    across it is judged as a step across any exit is. `_tactical_turns._shown_problem` applies the rule.
    """
    return _memo(  # type: ignore[return-value]
        "barring",
        session,
        grid,
        None,
        lambda: frozenset(_shown_walls(session, grid)) - frozenset(_shown_exits(session, grid)),
    )


def _shown_blocked(session, grid: TacticalBattle) -> tuple[Square, ...]:
    """The blocked squares the player view lists, `TacticalView.blocked`: the battlefield's that the party sees."""
    squares = _seen_squares(session, grid)
    return tuple(square for square in grid.battlefield.blocked if squares is None or square in squares)


def _remember(session, grid: TacticalBattle, squares: Iterable[Square]) -> None:
    """Add the cells under squares a member stands on to the party's map memory, on a derived battlefield.

    The cells join the cells the party has walked into. Nothing else a step into a cell does happens: no trap, no
    area entry, and no keyed encounter.
    """
    field = grid.field
    location = session.dungeon_state.location
    if field is None or location.kind != "dungeon":
        return
    for square in squares:
        if grid.battlefield.in_bounds(square):
            cell = field.cell_of(square)
            session.dungeon_state.mark_explored(location.dungeon_id, location.level_number, cell)


def _remember_members(session, grid: TacticalBattle) -> None:
    """Add the cells under every member on the field to the party's map memory."""
    members = _members_by_id(session)
    _remember(session, grid, [where.square for member_id, where in grid.positions.items() if member_id in members])


# ---------------------------------------------------------------------- opening the field


def _area_cells(session, level) -> tuple | None:
    """The cells of the keyed area the encounter belongs to, or `None` for an encounter of no area on this level."""
    state = session.encounter
    if state is None or state.area_ref is None:
        return None
    location = session.dungeon_state.location
    prefix = f"{location.dungeon_id}:{location.level_number}:"
    if not state.area_ref.startswith(prefix):
        return None
    area_id = state.area_ref[len(prefix) :]
    area = next((candidate for candidate in level.areas if candidate.id == area_id), None)
    return tuple(area.cells) if area is not None else None


def _encounter_distance(session) -> int:
    """The distance the field has to reach: the nearest group's distance from the party, in feet."""
    return min((group.distance_feet for group in session.encounter.groups if not group.fled), default=0)


def _derive(session) -> tuple[DerivedField, Square, Square, frozenset[Square] | None]:
    """Build the field from the dungeon map around the party, its anchors, and the squares the monsters may take."""
    location = session.dungeon_state.location
    level = session.adventure.dungeon(location.dungeon_id).level(location.level_number)
    opened, found = door_edges(session.dungeon_state, location.dungeon_id, level)
    distance = _encounter_distance(session)
    field = derive_field(
        level,
        location.dungeon_id,
        location.position,
        distance_feet=distance,
        open_doors=opened,
        known_secret_doors=found,
    )
    cells = _area_cells(session, level)
    party_anchor, monster_anchor = choose_anchors(
        field, location.position, location.facing, distance_feet=distance, area_cells=cells
    )
    squares: frozenset[Square] | None = None
    if cells is not None:
        inside: set[Square] = set()
        for cell in cells:
            try:
                inside.update(field.squares_of(cell))
            except ValueError:
                continue
        squares = frozenset(inside)
    return field, party_anchor, monster_anchor, squares


def _place(
    session,
    battlefield: Battlefield,
    party_anchor: Square,
    monster_anchor: Square,
    monster_squares,
    approaching: Collection[str] = (),
) -> tuple[dict[str, CombatantSquare], list[str]]:
    """Place the living members in marching order and the monsters of the groups that haven't fled.

    A group whose id is in `approaching` isn't on the field yet. On a hex the party stands as many abreast as it does
    in an abstract battle there.
    """
    from osrlib.crawl.battle import _rank_width

    members = [member.id for member in session.party.living_members()]
    groups = [
        (group.id, [monster_id for monster_id in group.monster_ids if _alive(session, monster_id)])
        for group in session.encounter.groups
        if not group.fled and group.id not in approaching
    ]
    placement = place_combatants(
        battlefield,
        party_anchor,
        monster_anchor,
        members,
        groups,
        columns=_rank_width(session) if _on_hex(session) else session.party.columns,
        monster_squares=monster_squares,
    )
    return _positions(placement), list(placement.unplaced)


def _positions(placement: Placement) -> dict[str, CombatantSquare]:
    return {placed.id: CombatantSquare(square=placed.square, facing=placed.facing) for placed in placement.placed}


def _alive(session, combatant_id: str) -> bool:
    creature = _creature(session, combatant_id)
    return creature is not None and not has_condition(creature, Condition.DEAD)


def _facing_from(square: Square, other: Square) -> Facing:
    """The way a combatant faces to look from one square at another, or north when they're the same square."""
    return _kernel.facing_toward(square, other) if square != other else Facing.NORTH


def _lay_bodies(session, grid: TacticalBattle, squares: Mapping[str, Square]) -> None:
    """Put each dead combatant in `squares` on its square. A body fills no square and gets no event.

    It fell before it was put there, so if it comes back to life in the same command, it stands on a free square as
    one that fell on the grid does (see `_tactical_monsters._stand_risen`).
    """
    laid = {}
    for combatant_id, square in squares.items():
        if not _alive(session, combatant_id):
            other = grid.monster_anchor if _is_member(session, combatant_id) else grid.party_anchor
            laid[combatant_id] = CombatantSquare(square=square, facing=_facing_from(square, other))
    if laid:
        grid.positions = {**grid.positions, **laid}
        session._bodies_laid.update(laid)


def _lay_the_fallen(session, grid: TacticalBattle, squares: Mapping[str, Square] | None = None) -> None:
    """Lay the battle's dead on a field that opens or is replaced on a hex.

    A member lies at the party's anchor. A monster lies on its group's square in `squares`, or at the monsters'
    anchor. The dead of a group that has fled or is still on its way aren't on the field.
    """
    squares = squares or {}
    bodies = {member.id: grid.party_anchor for member in session.party.members}
    for group in session.encounter.groups:
        if not group.fled and group.id not in grid.approaching:
            bodies.update(dict.fromkeys(group.monster_ids, squares.get(group.id, grid.monster_anchor)))
    _lay_bodies(session, grid, bodies)


def _placed_events(session, grid: TacticalBattle, code: str = "tactical.combatant.placed") -> list[Event]:
    """One event for each living combatant on the field, in the order of `positions`."""
    return [
        CombatantPlacedEvent(
            code=code,
            combatant_id=combatant_id,
            square=where.square,
            facing=where.facing.value,
            visibility=_visibility(session, grid, combatant_id),
            **_naming(session, combatant_id),
        )
        for combatant_id, where in grid.positions.items()
        if _alive(session, combatant_id)
    ]


def _open_field(session) -> list[Event]:
    """Build the grid of a battle that opens now, place everyone on it, and return the events.

    The field is the one a referee supplied for the encounter, or else one derived from the dungeon map. The call
    takes no draw.
    """
    supplied = session.encounter.supplied_field
    if supplied is not None:
        battlefield, field = supplied.battlefield, None
        party_anchor, monster_anchor, monster_squares = supplied.party_anchor, supplied.monster_anchor, None
        code = "tactical.field.supplied"
    else:
        field, party_anchor, monster_anchor, monster_squares = _derive(session)
        battlefield = field.battlefield
        code = "tactical.field.derived"
    positions, waiting = _place(session, battlefield, party_anchor, monster_anchor, monster_squares)
    grid = TacticalBattle(
        battlefield=battlefield,
        field=field,
        party_anchor=party_anchor,
        monster_anchor=monster_anchor,
        positions=positions,
        waiting=waiting,
    )
    session.battle.grid = grid
    _remember_members(session, grid)
    return [
        BattlefieldSetEvent(code=code, width=battlefield.width, height=battlefield.height),
        *_placed_events(session, grid),
    ]


def _supplied_field_rejections(session, battlefield: Battlefield, party_anchor, monster_anchor) -> list[Rejection]:
    """The refusals of a `SetBattlefield` whose anchors the battlefield can't take."""
    blocked = set(battlefield.blocked)
    rejections = []
    for name, anchor in (("party", party_anchor), ("monsters", monster_anchor)):
        if not battlefield.in_bounds(anchor) or anchor in blocked:
            rejections.append(Rejection(code="tactical.field.bad_anchor", params={"anchor": name}))
    if not rejections and party_anchor == monster_anchor:
        rejections.append(Rejection(code="tactical.field.same_anchors"))
    return rejections


def _handle_set_battlefield(session, command) -> tuple[list[Rejection], list[Event]]:
    if session.encounter is None:
        return [Rejection(code="encounter.none_active")], []
    tactical = session.mode is SessionMode.TACTICAL
    grid = _grid(session)
    if session.ruleset.combat_mode != "tactical":
        return [Rejection(code="tactical.field.abstract")], []
    if tactical and (grid is None or grid.round is not None or session.battle.round > grid.opened_after):
        return [Rejection(code="tactical.field.round_declared")], []
    party_anchor, monster_anchor = tuple(command.party_anchor), tuple(command.monster_anchor)
    rejections = _supplied_field_rejections(session, command.battlefield, party_anchor, monster_anchor)
    if rejections:
        return rejections, []
    supplied = SuppliedField(battlefield=command.battlefield, party_anchor=party_anchor, monster_anchor=monster_anchor)
    session.encounter.supplied_field = supplied
    battlefield = supplied.battlefield
    if not tactical or grid is None:
        return [], [
            BattlefieldSetEvent(code="tactical.field.stored", width=battlefield.width, height=battlefield.height)
        ]
    positions, waiting = _place(
        session, battlefield, supplied.party_anchor, supplied.monster_anchor, None, grid.approaching
    )
    grid = TacticalBattle(
        battlefield=battlefield,
        party_anchor=supplied.party_anchor,
        monster_anchor=supplied.monster_anchor,
        positions=positions,
        waiting=waiting,
        opened_after=grid.opened_after,
        approaching=grid.approaching,
    )
    session.battle.grid = grid
    if _on_hex(session):
        _lay_the_fallen(session, grid)
    return [], [
        BattlefieldSetEvent(code="tactical.field.supplied", width=battlefield.width, height=battlefield.height),
        *_placed_events(session, grid),
    ]


# ---------------------------------------------------------------------- entering the field


def _entry_squares(battlefield: Battlefield, anchor: Square, toward: Square) -> list[Square]:
    """The anchor, then the squares one step from it, clockwise from the direction of `toward`."""
    squares = [anchor]
    start = list(Facing).index(_kernel.facing_toward(anchor, toward)) if anchor != toward else 0
    facings = list(Facing)
    for index in range(8):
        facing = facings[(start + index) % 8]
        if _kernel.check_step(battlefield, anchor, facing) is None:
            dx, dy = facing.vector
            squares.append((anchor[0] + dx, anchor[1] + dy))
    return squares


def _nearest_free_square(battlefield: Battlefield, start: Square, taken: Collection[Square]) -> Square | None:
    """The free square of the field nearest `start`, or `None` when every square is taken or blocked.

    It's the cheapest to walk to, the squares the walls and doors let `start` reach, ignoring who stands in the way. A
    tie goes to the square with the smaller `y`, then `x`. When none can be walked to, it's the nearest in a straight
    line, with the same tie order.
    """
    blocked = set(battlefield.blocked)
    open_squares = [
        (x, y)
        for x in range(battlefield.origin[0], battlefield.origin[0] + battlefield.width)
        for y in range(battlefield.origin[1], battlefield.origin[1] + battlefield.height)
        if (x, y) not in taken and (x, y) not in blocked
    ]
    # `nearest` orders the cheapest free squares by `y`, then `x`, so the first is the tie-break's square.
    free = _kernel.nearest(battlefield, start, open_squares)
    if free:
        return free[0][0]
    return min(
        open_squares, key=lambda found: (_kernel.distance_points(start, found), found[1], found[0]), default=None
    )


def _is_open_field(grid: TacticalBattle) -> bool:
    """Whether the grid has the battlefield and the anchors of `open_field`."""
    field = open_field()
    return (grid.battlefield, grid.party_anchor, grid.monster_anchor) == (
        field.battlefield,
        field.party_anchor,
        field.monster_anchor,
    )


def _enter_waiting(session, grid: TacticalBattle) -> list[Event]:
    """Bring each waiting combatant that can come on onto the field, in order, and return the events.

    A combatant that died or whose group fled while it waited leaves the queue. The rest each take the first free
    square of `_entry_squares` from their side's anchor, facing the other side's anchor, or wait on.

    On a hex, one that finds those squares taken enters on the free square nearest the anchor, so nobody keeps it off
    the field by standing there. One that died while it waited lies at the anchor, so it's there if it rises. On the
    open field, a monster tries every square of the east edge first, the nearest to the anchor and then the northern of
    two, so it never comes on behind a party that stands at the edge.
    """
    on_hex = _on_hex(session)
    edge: list[Square] = []
    # A save can lack the referee's field and still have the grid built from it, so the grid itself has to match.
    if on_hex and session.encounter.supplied_field is None and _is_open_field(grid):
        x, y = grid.monster_anchor
        edge = sorted(((x, row) for row in range(grid.battlefield.height)), key=lambda square: abs(square[1] - y))
    events: list[Event] = []
    still: list[str] = []
    for combatant_id in grid.waiting:
        member = _is_member(session, combatant_id)
        group = None if member else _group_of(session, combatant_id)
        anchor, other = (grid.party_anchor, grid.monster_anchor) if member else (grid.monster_anchor, grid.party_anchor)
        if not member and (group is None or group.fled):
            continue
        if not _alive(session, combatant_id):
            if on_hex:
                _lay_bodies(session, grid, {combatant_id: anchor})
            continue
        taken = set(_present(session, grid).values())
        entries = [*(() if member else edge), *_entry_squares(grid.battlefield, anchor, other)]
        square = next((sq for sq in entries if sq not in taken), None)
        if square is None and on_hex:
            square = _nearest_free_square(grid.battlefield, anchor, taken)
        if square is None:
            still.append(combatant_id)
            continue
        facing = _facing_from(square, other)
        positions = dict(grid.positions)
        positions[combatant_id] = CombatantSquare(square=square, facing=facing)
        grid.positions = positions
        if member:
            _remember(session, grid, [square])
        events.append(
            CombatantPlacedEvent(
                code="tactical.combatant.entered",
                combatant_id=combatant_id,
                square=square,
                facing=facing.value,
                visibility=_visibility(session, grid, combatant_id),
                **_naming(session, combatant_id),
            )
        )
    grid.waiting = still
    return events


def _note_arrivals(session, group) -> None:
    """Queue a group that joins an open tactical battle, such as from a spawn, to enter at the next round.

    On a hex, a group that joins from more than 120 feet away approaches first, and one that left at once isn't queued.
    """
    grid = _grid(session)
    if grid is None or (_on_hex(session) and group.fled):
        return
    if _on_hex(session) and group.distance_feet > OPEN_FIELD_FEET:
        grid.approaching = {**grid.approaching, group.id: group.distance_feet}
        return
    grid.waiting = [
        *grid.waiting,
        *(monster_id for monster_id in group.monster_ids if monster_id not in grid.positions),
    ]


# ---------------------------------------------------------------------- leaving the field


def _exit_squares(battlefield: Battlefield, key: str) -> list[Square]:
    """The squares of the field beside an exit, a combatant stands on to cross it."""
    match = _EDGE.fullmatch(key)
    if match is None:
        return []
    x, y = int(match[1]), int(match[2])
    beside = [(x, y), (x, y - 1) if match[3] == "north" else (x - 1, y)]
    blocked = set(battlefield.blocked)
    return [square for square in beside if battlefield.in_bounds(square) and square not in blocked]


def _flight_gap(session, grid: TacticalBattle, group, exit_key: str) -> int:
    """How far the group is from the exit, in feet: its nearest present monster's walk to the exit, and across it.

    The walk ignores everyone on the field. A group with no monster on the field measures from the monsters' anchor,
    and a group that can't walk to the exit at all measures in a straight line.
    """
    present = _present(session, grid)
    starts = [present[monster_id] for monster_id in group.monster_ids if monster_id in present] or [grid.monster_anchor]
    targets = _exit_squares(grid.battlefield, exit_key)
    best = None
    for start in starts:
        for target in targets:
            found = _kernel.nearest(grid.battlefield, start, (target,))
            cost = found[0][1] if found else _kernel.distance_points(start, target)
            if best is None or cost < best:
                best = cost
    points = (best if best is not None else 0) + _kernel.STRAIGHT_STEP_COST
    return points * _kernel.SQUARE_FEET // _kernel.STRAIGHT_STEP_COST


def _party_fled(session, grid: TacticalBattle) -> bool:
    """Whether the party has fled: a member has left, and no member who can still move stands on the field."""
    members = _members_by_id(session)
    if not any(left.id in members for left in grid.left):
        return False
    present = _present(session, grid)
    return not any(combatant_id in members and not cannot_move(members[combatant_id]) for combatant_id in present)


def _flee(session, grid: TacticalBattle) -> list[Event]:
    """Start the party's flight through the exit the last member to leave crossed, and return the events.

    On a derived field the party goes to the cell inside the exit, facing out, and flees in the exit's direction.
    The member who left from there walked into that cell, so it's already in the party's map memory, and the party's
    arrival on it runs nothing else, as the start of an `Evade` runs nothing for the party's cell. The cell beyond the
    exit gets the whole arrival of a step when the flight ends, from `encounter._leave_through_door`.
    An exit through a door that stands open is shut behind the party, as an `Evade` through a door shuts it, unless
    the door is wedged, and the chase then reads the door (see `encounter._door_check`). A supplied field has no
    cells, so the party stays where it is and flees in no direction, and on a hex it then runs for a day as
    `encounter._start_flight` decides. Every group's gap is
    its walk to that exit (see `_flight_gap`). The members still on the field, who can't move, are carried, as an
    `Evade` carries them, and nothing is dropped.
    """
    from osrlib.crawl import _tactical_doors
    from osrlib.crawl import encounter as encounter_module

    members = _members_by_id(session)
    exit_key = next(left.exit for left in reversed(grid.left) if left.id in members)
    distances = {
        group.id: _flight_gap(session, grid, group, exit_key) for group in session.encounter.groups if not group.fled
    }
    events: list[Event] = []
    direction = None
    if grid.field is not None:
        record = next((found for found in grid.field.exits if exit_key in found.square_edges), None)
        if record is not None:
            direction = record.direction
            location = session.dungeon_state.location
            if location.position != record.cell or location.facing != direction:
                session.dungeon_state.location = PartyLocation(
                    kind="dungeon",
                    dungeon_id=location.dungeon_id,
                    level_number=location.level_number,
                    position=record.cell,
                    facing=direction,
                )
                events.append(
                    PartyMovedEvent(
                        code="exploration.party.moved", x=record.cell[0], y=record.cell[1], facing=direction.value
                    )
                )
            events.extend(_tactical_doors._shut_behind(session, grid, record))
    events.extend(encounter_module._start_flight(session, distances, fled_through=direction))
    return events

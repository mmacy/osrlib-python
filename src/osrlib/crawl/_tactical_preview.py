"""The previews of a tactical battle: what a member may do now, and what each member may declare for a round.

The public functions are [`preview_tactical_turn`][osrlib.crawl.tactical.preview_tactical_turn],
[`preview_tactical_path`][osrlib.crawl.tactical.preview_tactical_path],
[`preview_tactical_declaration`][osrlib.crawl.tactical.preview_tactical_declaration], and
[`preview_tactical_command`][osrlib.crawl.tactical.preview_tactical_command] in `osrlib.crawl.tactical`, which call
the functions here. Every answer comes from the checks the tactical commands run: the actor, turn, attack, hide,
door, and declaration checks called with the options the preview judges, the kernel's step check for each step of a
planned move, and the move check for each exit. Nothing here changes the session or draws a random number.

The preview is the players': it plans over the squares the party has seen, judges attacks only at the monsters a
member sees, and offers only the doors the field shows.
"""

from typing import Literal

from osrlib.core import tactical as _kernel
from osrlib.core.combat import AttackContext, _range_band_modifier
from osrlib.core.items import MagicItemInstance
from osrlib.core.tactical import Battlefield, MoveProblem, Square
from osrlib.core.validation import Rejection
from osrlib.crawl._tactical_battle import (
    _able,
    _Aim,
    _budget,
    _declared_move,
    _grid,
    _members_by_id,
    _present,
    _seen_monsters,
    _seen_squares,
    _sides,
    _stopping_squares,
    _visible_enemies,
)
from osrlib.crawl.commands import (
    DeclareTacticalRound,
    MoveCombatant,
    TacticalAction,
    TacticalDeclaration,
)
from osrlib.crawl.dungeon import Direction
from osrlib.crawl.tactical import (
    TacticalAttackOption,
    TacticalBattle,
    TacticalDeclarationOption,
    TacticalDeclarationPreview,
    TacticalDoorOption,
    TacticalExitOption,
    TacticalMoveOption,
    TacticalTurnPreview,
)

_BANDS: dict[int | None, Literal["short", "medium", "long"]] = {1: "short", 0: "medium", -1: "long"}
"""The range band of a missile attack, by the modifier `_range_band_modifier` gives it."""

_MOVES = ("fighting_withdrawal", "retreat")
"""The moves a member may declare for a round, in the order the preview lists them."""


# ---------------------------------------------------------------------- whether the member can act


def _acting_rejection(session, grid: TacticalBattle | None, member_id: str) -> Rejection | None:
    """The rejection every action of the member's turn would get now, as the tactical commands check it first."""
    from osrlib.crawl._tactical_turns import _actor_rejection, _turn_rejection

    if grid is None or grid.round is None:
        return Rejection(code="tactical.round.not_open")
    return _actor_rejection(session, grid, member_id) or _turn_rejection(session, grid, member_id)


# ---------------------------------------------------------------------- moving


class _Plan:
    """The ground a member's move is planned over, as `_move_rejections` checks a path for this member now."""

    def __init__(self, session, grid: TacticalBattle, member_id: str) -> None:
        from osrlib.crawl._tactical_turns import _holding

        present = _present(session, grid)
        self.start = present[member_id]
        self.declared = _declared_move(grid, member_id)
        self.holding = _holding(session, grid, member_id, present)[1] if self.declared is not None else []
        allies, _ = _sides(session, present, member_id)
        enemies = _visible_enemies(session, grid, member_id, present)
        self.enemies = {enemy: present[enemy] for enemy in self.holding}
        self.stopping = _stopping_squares(session, grid, enemies, self.holding)
        self.allies = frozenset(allies.values())
        seen = _seen_squares(session, grid)
        # A square the party hasn't seen blocks the plan, so a planned path never crosses ground the players don't
        # know. `MoveCombatant` itself accepts a path across such ground.
        unseen = (
            frozenset()
            if seen is None
            else frozenset(
                square
                for square in _all_squares(grid.battlefield)
                if square not in seen and square not in self.allies and square != self.start
            )
        )
        self.blocking = frozenset(enemies.values()) | unseen
        spent = grid.round.movement_spent.get(member_id, 0) if grid.round is not None else 0
        self.left = _budget(session, member_id, self.declared) - spent
        self.battlefield = grid.battlefield


def _all_squares(battlefield: Battlefield):
    ox, oy = battlefield.origin
    for y in range(oy, oy + battlefield.height):
        for x in range(ox, ox + battlefield.width):
            yield (x, y)


def _costs(plan: _Plan) -> tuple[dict[Square, int], dict[Square, Square]]:
    """Every square the member can end a move in, with its cost, and the step before each square the search reached.

    The search is the kernel's: each step is one `check_path` allows with the occupancy `_move_rejections` passes it,
    nothing goes on past a square that stops the move, and no walk costs more than the points the member has left.
    For a member who declared a fighting withdrawal or a retreat, it takes only steps that come no nearer to an enemy
    they stood next to, and no square next to one of those enemies ends the move. A square a fellow member stands on
    is walked through, and ends no move.
    """
    import heapq

    best = {plan.start: 0}
    before: dict[Square, Square] = {}
    queue = [(0, plan.start[1], plan.start[0])]
    while queue:
        cost, y, x = heapq.heappop(queue)
        here = (x, y)
        if cost > best[here] or (here != plan.start and here in plan.stopping):
            continue
        for facing in _kernel.Facing:
            dx, dy = facing.vector
            there = (x + dx, y + dy)
            total = cost + _kernel.distance_points(here, there)
            if total > plan.left or total >= best.get(there, total + 1):
                continue
            step = _kernel.check_path(plan.battlefield, [here, there], blocking=plan.blocking, pass_through=plan.allies)
            if not step.allowed and step.problem is not MoveProblem.CANNOT_STOP:
                continue
            if any(
                _kernel.distance_points(there, square) < _kernel.distance_points(here, square)
                for square in plan.enemies.values()
            ):
                continue
            best[there] = total
            before[there] = here
            heapq.heappush(queue, (total, there[1], there[0]))
    ends = {
        square: cost
        for square, cost in best.items()
        if square == plan.start
        or (
            square not in plan.allies
            and not any(_kernel.adjacent(plan.battlefield, square, enemy) for enemy in plan.enemies.values())
        )
    }
    return ends, before


def _path_to(plan: _Plan, before: dict[Square, Square], square: Square) -> list[Square] | None:
    """The cheapest planned path from the member's square to `square`, or `None` when the search didn't reach it."""
    if square != plan.start and square not in before:
        return None
    path = [square]
    while path[-1] != plan.start:
        path.append(before[path[-1]])
    return path[::-1]


def _moves(session, grid: TacticalBattle, member_id: str):
    """The squares the member can move to, the exits they can leave by, and why they can't move, if they can't."""
    from osrlib.crawl._tactical_turns import _move_rejections

    start = grid.positions[member_id].square
    refused = _move_rejections(session, grid, MoveCombatant(character_id=member_id, path=(start,)))
    if [rejection.code for rejection in refused] != ["tactical.move.no_steps"]:
        return refused[0], (), ()
    plan = _Plan(session, grid, member_id)
    costs, before = _costs(plan)
    moves = tuple(
        TacticalMoveOption(square=square, cost=cost, movement_left=plan.left - cost, stops=square in plan.stopping)
        for square, cost in sorted(costs.items(), key=lambda item: (item[1], item[0][1], item[0][0]))
        if square != plan.start
    )
    exits = []
    shown = _seen_squares(session, grid)
    for key in sorted(grid.battlefield.exits, key=_kernel_edge_order):
        for square in _exit_squares(grid.battlefield, key):
            if shown is not None and square not in shown:
                continue
            path = _exit_path(plan, before, square)
            if path is None:
                continue
            command = MoveCombatant(character_id=member_id, path=tuple(path), exit=key)
            if _move_rejections(session, grid, command):
                continue
            cost = sum(_kernel.distance_points(path[i - 1], path[i]) for i in range(1, len(path)))
            total = cost + _kernel.STRAIGHT_STEP_COST
            exits.append(TacticalExitOption(exit=key, square=square, cost=total, movement_left=plan.left - total))
    return None, moves, tuple(exits)


def _kernel_edge_order(key: str):
    x, y, side = key.replace(":", ",").split(",")
    return (int(y), int(x), side)


def _exit_squares(battlefield: Battlefield, key: str) -> list[Square]:
    from osrlib.crawl._tactical_battle import _exit_squares as squares

    return squares(battlefield, key)


def _exit_path(plan: _Plan, before: dict[Square, Square], square: Square) -> list[Square] | None:
    """The cheapest planned path to `square`, beside an exit, to leave across the exit from, or `None`.

    A member may leave from a square a fellow member stands on, where a move can't end, so the path may end on one.
    """
    if square in plan.stopping and square != plan.start:
        return None
    return _path_to(plan, before, square)


# ---------------------------------------------------------------------- attacks, hiding, and doors


def _weapon_ids(session, member) -> list[str]:
    """The weapons a member wields that an attack or a declaration can name, in the order the member wields them."""
    from osrlib.crawl.battle import _declaration_facet

    found: list[str] = []
    for instance in member.inventory.wielded:
        weapon_id = instance.instance_id if isinstance(instance, MagicItemInstance) else instance.template.id
        attack = instance if isinstance(instance, MagicItemInstance) else instance.template
        if _declaration_facet(attack) is not None and weapon_id not in found:
            found.append(weapon_id)
    return found


def _attacks(session, grid: TacticalBattle, member) -> tuple[TacticalAttackOption, ...]:
    """Every attack the member can make now: each seen monster with each weapon, and the back-stab where it's open."""
    from osrlib.crawl._tactical_actions import _attack_rejections, _engaged_route
    from osrlib.crawl._tactical_battle import _group_of
    from osrlib.crawl.battle import _find_wielded

    present = _present(session, grid)
    seen = _seen_monsters(session, grid)
    options: list[TacticalAttackOption] = []
    taken: set[tuple[str, str | None, str]] = set()
    targets = [
        monster_id
        for group in session.encounter.groups
        for monster_id in group.monster_ids
        if monster_id in present and monster_id in seen
    ]
    for target_id in targets:
        for weapon_id in (None, *_weapon_ids(session, member)):
            action = TacticalAction(character_id=member.id, action="attack", targets=(target_id,), weapon_id=weapon_id)
            rejections, plan = _attack_rejections(session, grid, member, action)
            if rejections:
                continue
            chosen = plan.declaration.weapon_id
            kind = "missile" if plan.missile else "melee"
            if (target_id, chosen, kind) in taken:
                continue
            taken.add((target_id, chosen, kind))
            band = None
            if plan.missile:
                weapon = _find_wielded(session, member, chosen)
                distance = _Aim(session, grid, target_id).distance(member.id, _group_of(session, target_id))
                band = _BANDS.get(_range_band_modifier(weapon, AttackContext(distance_feet=distance)))
            back_stab = None
            if not plan.missile:
                stab = action.model_copy(update={"back_stab": True, "weapon_id": chosen})
                if not _attack_rejections(session, grid, member, stab)[0]:
                    if grid.round is not None and grid.round.monsters_held:
                        back_stab = "surprise"
                    elif _engaged_route(session, grid, member.id, target_id):
                        back_stab = "engaged"
                    else:
                        back_stab = "hiding"
            options.append(
                TacticalAttackOption(
                    target_id=target_id, weapon_id=chosen, kind=kind, range_band=band, back_stab=back_stab
                )
            )
    return tuple(options)


def _doors(session, grid: TacticalBattle, member) -> tuple[TacticalDoorOption, ...]:
    """The doors the member can open or close from their square, by the side of the square each is on."""
    from osrlib.crawl._tactical_doors import _door_rejections

    if grid.field is None:
        return ()
    options = []
    for side in Direction:
        if grid.field.door_on(grid.positions[member.id].square, side.value) is None:
            continue
        for kind in ("open_door", "close_door"):
            action = TacticalAction(character_id=member.id, action=kind, door_side=side)
            if not _door_rejections(session, grid, member, action)[0]:
                options.append(TacticalDoorOption(door_side=side.value, action=kind))
    return tuple(options)


# ---------------------------------------------------------------------- the previews


def _preview_turn(session, character_id: str) -> TacticalTurnPreview:
    from osrlib.crawl._tactical_actions import _hide_rejections

    grid = _grid(session)
    if grid is None:
        raise ValueError("preview_tactical_turn needs a tactical battle")
    refused = _acting_rejection(session, grid, character_id)
    if refused is not None:
        return TacticalTurnPreview(character_id=character_id, rejection=refused)
    member = _members_by_id(session)[character_id]
    move_rejection, moves, exits = _moves(session, grid, character_id)
    return TacticalTurnPreview(
        character_id=character_id,
        move_rejection=move_rejection,
        moves=moves,
        exits=exits,
        attacks=_attacks(session, grid, member),
        can_hide=not _hide_rejections(session, grid, member),
        doors=_doors(session, grid, member),
    )


def _preview_path(session, character_id: str, square: Square, exit_key: str | None) -> tuple[Square, ...] | None:
    grid = _grid(session)
    if grid is None:
        raise ValueError("preview_tactical_path needs a tactical battle")
    if _acting_rejection(session, grid, character_id) is not None:
        return None
    from osrlib.crawl._tactical_turns import _move_rejections

    start = grid.positions[character_id].square
    refused = _move_rejections(session, grid, MoveCombatant(character_id=character_id, path=(start,)))
    if [rejection.code for rejection in refused] != ["tactical.move.no_steps"]:
        return None
    plan = _Plan(session, grid, character_id)
    costs, before = _costs(plan)
    path = _exit_path(plan, before, square) if exit_key is not None else None
    if exit_key is None:
        path = _path_to(plan, before, square) if square in costs and square != plan.start else None
    if path is None:
        return None
    command = MoveCombatant(character_id=character_id, path=tuple(path), exit=exit_key)
    return None if _move_rejections(session, grid, command) else tuple(path)


def _preview_declaration(session) -> TacticalDeclarationPreview:
    from osrlib.crawl._tactical_actions import _slow
    from osrlib.crawl._tactical_turns import _declaration_rejections
    from osrlib.crawl.battle import _find_wielded

    grid = _grid(session)
    if grid is None:
        raise ValueError("preview_tactical_declaration needs a tactical battle")
    if grid.round is not None:
        return TacticalDeclarationPreview(rejection=Rejection(code="tactical.round.already_open"))
    present = _present(session, grid)
    options = []
    for member in session.party.living_members():
        if member.id not in present or not _able(session, member.id):
            continue

        def accepted(declaration: TacticalDeclaration) -> bool:
            return not _declaration_rejections(session, grid, DeclareTacticalRound(declarations=(declaration,)))

        moves = tuple(
            move
            for move in _MOVES
            if accepted(TacticalDeclaration(character_id=member.id, move=move))  # type: ignore[arg-type]
        )
        weapons = tuple(
            weapon_id
            for weapon_id in _weapon_ids(session, member)
            if accepted(TacticalDeclaration(character_id=member.id, weapon_id=weapon_id))
        )
        slow = tuple(weapon_id for weapon_id in weapons if _slow(_find_wielded(session, member, weapon_id)))
        options.append(
            TacticalDeclarationOption(character_id=member.id, moves=moves, weapons=weapons, slow_weapons=slow)
        )
    return TacticalDeclarationPreview(members=tuple(options))


def _preview_command(session, command) -> tuple[Rejection, ...]:
    from osrlib.persistence import load_game, save_game

    copy = load_game(save_game(session))
    return tuple(copy.execute(command).rejections)

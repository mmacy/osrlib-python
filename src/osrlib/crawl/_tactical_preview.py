"""The previews of a tactical battle: what a member may do now, and what each member may declare for a round.

The public functions are [`preview_tactical_turn`][osrlib.crawl.tactical.preview_tactical_turn],
[`preview_tactical_declaration`][osrlib.crawl.tactical.preview_tactical_declaration], and
[`preview_tactical_area`][osrlib.crawl.tactical.preview_tactical_area] in `osrlib.crawl.tactical`, which call
the functions here. Every answer comes from the checks the tactical commands run: the actor, turn, attack, hide,
door, and declaration checks called with the options the preview judges, the kernel's step check for each step of a
planned move, and the move check for each exit. Nothing here changes the session or draws a random number.

The preview is the players': it plans over the squares the party has seen, judges attacks only at the monsters a
member sees, and offers only the doors the field shows.
"""

from typing import Literal

from osrlib.core import tactical as _kernel
from osrlib.core.combat import AttackContext, TargetingMode, _range_band_modifier
from osrlib.core.items import MagicItemCategory, MagicItemInstance, WeaponQuality, magic_item_template
from osrlib.core.tactical import Battlefield, MoveProblem, Square
from osrlib.core.validation import Rejection
from osrlib.crawl import _readying
from osrlib.crawl._tactical_battle import (
    _able,
    _Aim,
    _budget,
    _declared_move,
    _grid,
    _members_by_id,
    _memoized,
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
    TacticalAimRule,
    TacticalAreaPreview,
    TacticalAttackOption,
    TacticalBattle,
    TacticalBodyAttackOption,
    TacticalDeclarationOption,
    TacticalDeclarationPreview,
    TacticalDoorOption,
    TacticalExitOption,
    TacticalMagicOption,
    TacticalMoveOption,
    TacticalSpellChoice,
    TacticalTurnPreview,
)

_BANDS: dict[int | None, Literal["short", "medium", "long"]] = {1: "short", 0: "medium", -1: "long"}
"""The range band of a missile attack, by the modifier `_range_band_modifier` gives it."""

_MOVES = ("fighting_withdrawal", "retreat")
_GAZE_DEFENSES: tuple[Literal["avert_eyes", "mirror"], ...] = ("avert_eyes", "mirror")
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
        self.grid = grid
        self.field = grid.field
        self.hazards = _hazards(session, grid, seen)
        self.start_cell = grid.field.cell_of(self.start) if grid.field is not None else None

    def cell(self, square: Square):
        """The map cell under a square of a field built from the map, or `None` on a field the referee supplied."""
        return self.field.cell_of(square) if self.field is not None else None

    def caught(self, square: Square) -> bool:
        """Whether a walk that reaches `square` is caught there by a *web* the party sees, as `_web_stop` stops it."""
        cell = self.cell(square)
        return cell is not None and cell != self.start_cell and "web" in self.hazards.get(cell, ())


def _hazards(session, grid: TacticalBattle, seen) -> dict:
    """The kinds of the effects in each cell that the view shows the party, in the ledger's order, by cell.

    They're the *webs* and burning-oil pools of [`TacticalView.effects`][osrlib.crawl.views.TacticalView.effects], so
    the plan knows only what the players are shown. A field the referee supplied has none.
    """
    from osrlib.crawl.views import _tactical_effects

    if grid.field is None:
        return {}
    shown = seen if seen is not None else frozenset(_all_squares(grid.battlefield))
    found: dict = {}
    for effect in _tactical_effects(session, grid, shown):
        cell = grid.field.cell_of(effect.squares[0])
        found[cell] = (*found.get(cell, ()), effect.kind)
    return found


def _met(plan: _Plan, path: list[Square]) -> tuple[str, ...]:
    """The kinds of the shown effects a path meets, in order, as `_tactical_magic._entered` meets them cell by cell."""
    from osrlib.crawl._tactical_magic import _cells

    return tuple(kind for cell in _cells(plan.grid, path) for kind in plan.hazards.get(cell, ()))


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

    Each square keeps the one path that enters the fewest cells with a *web* or burning oil the party sees, and the
    cheapest of those, so the paths form a tree that `TacticalMoveOption.via` describes. A square in a seen *web*
    ends every path that reaches it, as the web catches the walker there.
    """
    import heapq

    best = {plan.start: (0, 0)}
    before: dict[Square, Square] = {}
    queue = [(0, 0, plan.start[1], plan.start[0])]
    while queue:
        met, cost, y, x = heapq.heappop(queue)
        here = (x, y)
        if (met, cost) > best[here] or (here != plan.start and (here in plan.stopping or plan.caught(here))):
            continue
        for facing in _kernel.Facing:
            dx, dy = facing.vector
            there = (x + dx, y + dy)
            total = cost + _kernel.distance_points(here, there)
            if total > plan.left or not plan.battlefield.in_bounds(there):
                continue
            cell = plan.cell(there)
            entered = met + (1 if cell is not None and cell != plan.cell(here) and cell in plan.hazards else 0)
            if (entered, total) >= best.get(there, (entered, total + 1)):
                continue
            step = _kernel.check_path(plan.battlefield, [here, there], blocking=plan.blocking, pass_through=plan.allies)
            if not step.allowed and step.problem is not MoveProblem.CANNOT_STOP:
                continue
            if any(
                _kernel.distance_points(there, square) < _kernel.distance_points(here, square)
                for square in plan.enemies.values()
            ):
                continue
            best[there] = (entered, total)
            before[there] = here
            heapq.heappush(queue, (entered, total, there[1], there[0]))
    ends = {
        square: cost
        for square, (_, cost) in best.items()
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
    """Plan the member's moves: why they can't move, the squares and exits they can reach, and the squares passed.

    The squares passed are those a planned path goes through without ending on, each with the square before it.
    """
    from osrlib.crawl._tactical_turns import _move_rejections

    start = grid.positions[member_id].square
    refused = _move_rejections(session, grid, MoveCombatant(character_id=member_id, path=(start,)))
    if [rejection.code for rejection in refused] != ["tactical.move.no_steps"]:
        return refused[0], (), (), ()
    plan = _Plan(session, grid, member_id)
    costs, before = _costs(plan)
    passes = tuple(
        (square, before[square])
        for square in sorted(before, key=lambda square: (square[1], square[0]))
        if square not in costs
    )
    moves = tuple(
        TacticalMoveOption(
            square=square,
            via=before[square],
            cost=cost,
            movement_left=plan.left - cost,
            ends_move=square in plan.stopping or plan.caught(square),
            hazards=_met(plan, _path_to(plan, before, square) or []) if plan.hazards else (),  # type: ignore[arg-type]
        )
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
    return None, moves, tuple(exits), passes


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
    from osrlib.crawl import _light
    from osrlib.crawl.battle import _declaration_facet

    found: list[str] = []
    for instance in member.inventory.wielded:
        weapon_id = instance.instance_id if isinstance(instance, MagicItemInstance) else instance.template.id
        attack = instance if isinstance(instance, MagicItemInstance) else instance.template
        if _declaration_facet(attack) is not None and weapon_id not in found:
            found.append(weapon_id)
    # A torch burning on the member is in their hand, as `_find_wielded` finds it.
    if "torch" not in found and _light._burning_torches(session, member.id):
        found.append("torch")
    return found


def _ammunition_ids(member) -> list[str]:
    """The ammunition stacks a member carries, as an attack's `ammunition_id` names them, in the order carried.

    An enchanted stack is named by its instance id and plain ammunition by its catalog id, once for each id.
    """
    from osrlib.crawl.battle import _ammunition_template

    found: list[str] = []
    for item in member.inventory.items:
        if _ammunition_template(item) is None:
            continue
        item_id = item.instance_id if isinstance(item, MagicItemInstance) else item.template.id
        if item_id not in found:
            found.append(item_id)
    return found


def _attacks(session, grid: TacticalBattle, member) -> tuple[TacticalAttackOption, ...]:
    """Every attack the member can make now: each seen monster with each weapon, and the back-stab where it's open."""
    from osrlib.crawl._tactical_actions import _engaged_route
    from osrlib.crawl._tactical_battle import _group_of
    from osrlib.crawl.battle import _find_wielded, _needs_ammunition

    present = _present(session, grid)
    seen = _seen_monsters(session, grid)
    options: list[TacticalAttackOption] = []
    taken: set[tuple[str, str | None, str, str | None]] = set()
    stacks = _ammunition_ids(member)
    targets = [
        monster_id
        for group in session.encounter.groups
        for monster_id in group.monster_ids
        if monster_id in present and monster_id in seen
    ]
    for target_id in targets:
        for weapon_id, ammunition_id in [
            (weapon_id, ammunition_id)
            for weapon_id in (None, *_weapon_ids(session, member))
            for ammunition_id in (None, *stacks)
        ]:
            action = TacticalAction(
                character_id=member.id,
                action="attack",
                targets=(target_id,),
                weapon_id=weapon_id,
                ammunition_id=ammunition_id,
            )
            rejections, plan, _, _ = _judge(session, grid, member, action)
            if rejections or plan is None:
                continue
            chosen = plan.declaration.weapon_id
            kind = "missile" if plan.missile else "melee"
            # A shot from a weapon that fires ammunition is listed once for each stack it can fire, by the stack's
            # id, and the shot that names none fires plain ammunition, one of those stacks. No other attack names a
            # stack.
            fires = plan.missile and _needs_ammunition(session, _find_wielded(session, member, chosen))
            if (ammunition_id is not None) is not fires:
                continue
            if (target_id, chosen, kind, ammunition_id) in taken:
                continue
            taken.add((target_id, chosen, kind, ammunition_id))
            band = None
            if plan.missile:
                weapon = _find_wielded(session, member, chosen)
                distance = _Aim(session, grid, target_id).distance(member.id, _group_of(session, target_id))
                band = _BANDS.get(_range_band_modifier(weapon, AttackContext(distance_feet=distance)))
            back_stab = None
            if not plan.missile:
                stab = action.model_copy(update={"back_stab": True, "weapon_id": chosen})
                if not _judge(session, grid, member, stab)[0]:
                    if grid.round is not None and grid.round.monsters_held:
                        back_stab = "surprise"
                    elif _engaged_route(session, grid, member.id, target_id):
                        back_stab = "engaged"
                    else:
                        back_stab = "hiding"
            options.append(
                TacticalAttackOption(
                    target_id=target_id,
                    weapon_id=chosen,
                    ammunition_id=ammunition_id,
                    kind=kind,
                    range_band=band,
                    back_stab=back_stab,
                )
            )
    return tuple(options)


def _body_attacks(session, grid: TacticalBattle, member) -> tuple[TacticalBodyAttackOption, ...]:
    """Every blow or shot the member can make now at a body on the field, by the attack's own checks.

    A shot from a weapon that fires ammunition is listed once for each stack it can fire, as in `_attacks`.
    """
    from osrlib.crawl import _tactical_monsters
    from osrlib.crawl.battle import _find_wielded, _needs_ammunition

    options: list[TacticalBodyAttackOption] = []
    stacks = _ammunition_ids(member)
    for body_id in _tactical_monsters._bodies(session, grid):
        taken: set[tuple[str | None, str, str | None]] = set()
        for weapon_id in (None, *_weapon_ids(session, member)):
            for ammunition_id in (None, *stacks):
                action = TacticalAction(
                    character_id=member.id,
                    action="attack",
                    targets=(body_id,),
                    weapon_id=weapon_id,
                    ammunition_id=ammunition_id,
                )
                rejections, plan, _, _ = _judge(session, grid, member, action)
                if rejections or plan is None or not plan.body:
                    continue
                chosen = plan.declaration.weapon_id
                kind = "missile" if plan.missile else "melee"
                fires = plan.missile and _needs_ammunition(session, _find_wielded(session, member, chosen))
                if (ammunition_id is not None) is not fires or (chosen, kind, ammunition_id) in taken:
                    continue
                taken.add((chosen, kind, ammunition_id))
                options.append(
                    TacticalBodyAttackOption(
                        target_id=body_id, weapon_id=chosen, ammunition_id=ammunition_id, kind=kind
                    )
                )
    return tuple(options)


def _doors(session, grid: TacticalBattle, member) -> tuple[TacticalDoorOption, ...]:
    """The doors the member can open or close from their square, by the side of the square each is on."""
    if grid.field is None:
        return ()
    options = []
    for side in Direction:
        if grid.field.door_on(grid.positions[member.id].square, side.value) is None:
            continue
        for kind in ("open_door", "close_door"):
            action = TacticalAction(character_id=member.id, action=kind, door_side=side)
            if not _judge(session, grid, member, action)[0]:
                options.append(TacticalDoorOption(door_side=side, action=kind))
    return tuple(options)


# ---------------------------------------------------------------------- magic


def _judge(session, grid: TacticalBattle, member, action: TacticalAction):
    """`TakeTacticalAction`'s own judgement of an action, after the actor and turn checks: refusals and plans."""
    from osrlib.crawl._tactical_actions import _judge as judge

    return judge(session, grid, member, action)


def _spell_form(session, spell_id: str | None, reversed: bool):
    """The spell and the usages of its form, or `None` when the catalog has no such spell."""
    if spell_id is None:
        return None, ()
    try:
        spell = session.effective_spells.get(spell_id)
    except ValueError:
        return None, ()
    form = spell.reversed_form if reversed and spell.reversed_form is not None else spell
    return spell, tuple(mode.key for mode in form.modes)


def _magic_candidates(session, grid: TacticalBattle, member) -> list[dict]:
    """The magic actions the member has the means for, as `TacticalAction` fields, in the order the preview lists them.

    They're the declared cast in each usage of its form, the declared scroll's read in each usage, each other magic
    item, each flask the member can throw, the turning for a class that turns, each item the member carries to hand
    over, the wake, and each weapon or shield in the member's pack to ready (see `_readying._readyable_ids`).
    """
    from osrlib.core.items import _scroll_spells
    from osrlib.core.spells import validate_turn_undead
    from osrlib.crawl._tactical_magic import _casts_from_memory, _declared

    declared = _declared(grid, member.id)
    found: list[dict] = []
    if declared is not None and _casts_from_memory(declared):
        _, keys = _spell_form(session, declared.spell_id, declared.reversed)
        found.extend(
            {"action": "cast", "spell_id": declared.spell_id, "spell_mode": key, "reversed": declared.reversed}
            for key in keys
        )
    for item in member.inventory.items:
        if isinstance(item, MagicItemInstance):
            if magic_item_template(item).category is MagicItemCategory.SCROLL:
                if declared is None or declared.item_id != item.instance_id:
                    continue
                if not item.identified:
                    # The players don't know the scroll's spell, so its read is offered with no usage, and nothing
                    # about it comes from the spell.
                    found.append(
                        {
                            "action": "use_item",
                            "item_id": item.instance_id,
                            "spell_id": declared.spell_id,
                            "reversed": declared.reversed,
                        }
                    )
                    continue
                inscribed = _scroll_spells(item)
                spell_id = declared.spell_id or (inscribed[0] if inscribed else None)
                _, keys = _spell_form(session, spell_id, declared.reversed)
                found.extend(
                    {
                        "action": "use_item",
                        "item_id": item.instance_id,
                        "spell_id": declared.spell_id,
                        "spell_mode": key,
                        "reversed": declared.reversed,
                    }
                    for key in keys or (None,)
                )
                continue
            found.append({"action": "use_item", "item_id": item.instance_id})
            continue
        facet = getattr(item.template, "combat", None)
        if facet is not None and WeaponQuality.SPLASH in facet.qualities:
            found.append({"action": "use_item", "item_id": item.template.id})
    if not validate_turn_undead(member, member.definition):
        found.append({"action": "turn_undead"})
    given: set[str] = set()
    for item in member.inventory.items:
        item_id = item.instance_id if isinstance(item, MagicItemInstance) else item.template.id
        if item_id not in given:
            given.add(item_id)
            found.append({"action": "give_item", "item_id": item_id})
    found.append({"action": "wake"})
    found.extend({"action": "ready_item", "item_id": item_id} for item_id in _readying._readyable_ids(member))
    return found


def _nameable(session, grid: TacticalBattle) -> list[str]:
    """The creatures an action may name: the members with a square, then the seen monsters, then the bodies.

    The members come in marching order, and a dead member's body is among them, because it's the target of *raise
    dead*. A fallen monster's body on the field follows, because a thrown flask and a damaging spell can name it. The
    action's checks decide which of them each action accepts.
    """
    from osrlib.crawl import _tactical_monsters

    present = _present(session, grid)
    seen = _seen_monsters(session, grid)
    members = [member.id for member in session.party.members if member.id in grid.positions]
    monsters = [
        monster_id
        for group in session.encounter.groups
        for monster_id in group.monster_ids
        if monster_id in present and monster_id in seen
    ]
    return [*members, *monsters, *_tactical_monsters._bodies(session, grid)]


def _aim_rule(session, member, fields: dict) -> TacticalAimRule | None:
    """The rule an action's aim must meet, read from the spell usage's or the device's area, or `None` for no aim.

    The shapes and the placement are `_tactical_magic`'s: a usage that `includes_caster` is centred on the caster and
    takes no aim, a cone points from the user, and a line runs from its aim toward a second square. The range is the
    one the action's checks hold the aim's distance to: the spell's at the caster's level, or at a scroll's lowest
    casting level, and a device's own.
    """
    from osrlib.core._params import _flag_param
    from osrlib.core.spells import _max_range_feet, minimum_caster_level
    from osrlib.crawl._tactical_magic import _CONE, _LINE

    def rule(shape: str, reach: int | None) -> TacticalAimRule:
        if shape == _CONE:
            return TacticalAimRule(kind="direction")
        return TacticalAimRule(kind="line" if shape == _LINE else "point", range_feet=reach)

    item_id = fields.get("item_id")
    instance = member.inventory.magic_item(item_id) if item_id is not None else None
    if instance is not None and not instance.identified:
        return None
    if fields["action"] == "cast" or (
        instance is not None and magic_item_template(instance).category is MagicItemCategory.SCROLL
    ):
        spell_id = fields.get("spell_id")
        if spell_id is None and instance is not None:
            from osrlib.core.items import _scroll_spells

            inscribed = _scroll_spells(instance)
            spell_id = inscribed[0] if inscribed else None
        spell, _ = _spell_form(session, spell_id, fields.get("reversed", False))
        if spell is None or fields.get("spell_mode") is None:
            return None
        try:
            mode = spell.mode(fields["spell_mode"], reversed=fields.get("reversed", False))
        except ValueError:
            return None
        targeting = mode.targeting
        params = mode.effect.params if mode.effect is not None else {}
        if (
            targeting is None
            or targeting.shape is None
            or targeting.mode not in (TargetingMode.AREA, TargetingMode.UP_TO_N, TargetingMode.HD_BUDGET)
            or _flag_param(params, "includes_caster")
        ):
            return None
        try:
            level = minimum_caster_level(spell) if fields["action"] == "use_item" else member.level
        except ValueError:
            return None
        return rule(str(targeting.shape), _max_range_feet(spell, level, reversed=fields.get("reversed", False)))
    if instance is None or not instance.identified or fields["action"] != "use_item":
        return None
    template = magic_item_template(instance)
    effect = template.effect
    if (
        template.category not in (MagicItemCategory.ROD, MagicItemCategory.STAFF, MagicItemCategory.WAND)
        or effect is None
        or effect.kind not in ("damage_area", "condition_area")
        or effect.shape is None
    ):
        return None
    return rule(str(effect.shape), effect.range_feet)


def _magic(session, grid: TacticalBattle, member) -> tuple[TacticalMagicOption, ...]:
    """Each magic action the member has the means for, judged by `TakeTacticalAction`'s own checks."""
    options = []
    names = _nameable(session, grid)
    for fields in _magic_candidates(session, grid, member):
        base = TacticalAction(character_id=member.id, **fields)
        bare = _judge(session, grid, member, base)[0]
        ready = not bare
        if fields["action"] == "ready_item":
            # A readying takes no target and no aim. What it puts away comes from the rule the readying itself runs.
            options.append(
                TacticalMagicOption(
                    **fields,
                    accepted_untargeted=ready,
                    rejection=None if ready else bare[0],
                    puts_away=_readying._ready_rejections(member, fields["item_id"]).put_away_ids,
                )
            )
            continue
        aim = None if ready else _aim_rule(session, member, fields)
        item_id = fields.get("item_id")
        instance = member.inventory.magic_item(item_id) if item_id is not None else None
        # Which creatures an unidentified item's checks accept would tell the players what it is.
        unknown = instance is not None and not instance.identified
        targets: tuple[str, ...] = ()
        if not ready and aim is None and not unknown:
            targets = tuple(
                name
                for name in names
                if not _judge(session, grid, member, base.model_copy(update={"targets": (name,)}))[0]
            )
        aimed = aim is not None and bare[0].code == "tactical.aim.missing"
        if fields["action"] in ("give_item", "wake") and not (ready or targets):
            continue
        options.append(
            TacticalMagicOption(
                **fields,
                accepted_untargeted=ready,
                targets=targets,
                aim=aim,
                rejection=None if ready or targets or aimed else bare[0],
            )
        )
    return tuple(options)


def _area_of(session, grid: TacticalBattle, member, magic) -> tuple[tuple[Square, ...], list]:
    """The squares an accepted magic action's area covers and the creatures it takes, as its resolution finds them."""
    from osrlib.core.items import _scroll_spells
    from osrlib.crawl._magic_items import _first_scroll_mode
    from osrlib.crawl._tactical_magic import _device_area, _spell_area

    declaration = magic.declaration
    geometry = magic.geometry
    if magic.kind in ("throw", "strike"):
        return (), [magic.target]
    instance = member.inventory.magic_item(declaration.item_id) if declaration.item_id is not None else None
    template = magic_item_template(instance) if instance is not None else None
    if instance is not None and not instance.identified:
        # What an unidentified item would cover or take would tell the players what it is.
        return (), []
    scroll = template is not None and template.category is MagicItemCategory.SCROLL
    if declaration.action == "cast" or scroll:
        spell_id = declaration.spell_id
        if spell_id is None and instance is not None:
            inscribed = _scroll_spells(instance)
            spell_id = inscribed[0] if inscribed else None
        spell, _ = _spell_form(session, spell_id, declaration.reversed)
        if spell is None:
            return (), []
        key = declaration.spell_mode or _first_scroll_mode(spell, reversed=declaration.reversed)
        mode = spell.mode(key, reversed=declaration.reversed)
        resolved = declaration.model_copy(update={"spell_id": spell.id, "spell_mode": key})
        creatures, _, _ = geometry.cast_targets(session, resolved, spell, mode)
        targeting = mode.targeting
        squares: tuple[Square, ...] = ()
        if (
            targeting is not None
            and targeting.shape is not None
            and targeting.mode
            in (
                TargetingMode.AREA,
                TargetingMode.UP_TO_N,
                TargetingMode.HD_BUDGET,
            )
        ):
            squares = _spell_area(session, grid, member.id, mode, geometry.aim, geometry.toward)[0]
        return squares, list(creatures)
    if (
        template is not None
        and instance is not None
        and instance.identified
        and template.effect is not None
        and template.effect.kind in ("damage_area", "condition_area")
        and template.effect.shape is not None
    ):
        creatures, _ = geometry.device_area(session, declaration, member, template)
        squares = _device_area(session, grid, member.id, template, geometry.aim, geometry.toward)[0]
        return squares, list(creatures)
    return (), [session.combatant(target) for target in declaration.targets if session.combatant(target) is not None]


# ---------------------------------------------------------------------- the previews


def _referee_controls(session, character_id: object) -> Rejection | None:
    """The rejection a players' preview gives for a companion the referee controls, or `None` for anyone else."""
    from osrlib.crawl._stated_hit_points import _referee_companion_ids

    if isinstance(character_id, str) and character_id in _referee_companion_ids(session):
        return Rejection(code="party.control.referee_controls", params={"character": character_id})
    return None


def _preview_turn(session, character_id: str) -> TacticalTurnPreview:
    with _memoized():
        return _preview_turn_now(session, character_id)


def _preview_turn_now(session, character_id: str) -> TacticalTurnPreview:
    if not isinstance(character_id, str):
        raise ValueError(f"preview_tactical_turn needs a member id, not {character_id!r}")
    grid = _grid(session)
    if grid is None:
        raise ValueError("preview_tactical_turn needs a tactical battle")
    disrupted = grid.round is not None and character_id in grid.round.disrupted
    refused = _acting_rejection(session, grid, character_id)
    if refused is not None:
        return TacticalTurnPreview(character_id=character_id, rejection=refused, disrupted=disrupted)
    member = _members_by_id(session)[character_id]
    move_rejection, moves, exits, passes = _moves(session, grid, character_id)
    hide = TacticalAction(character_id=character_id, action="hide")
    return TacticalTurnPreview(
        character_id=character_id,
        move_rejection=move_rejection,
        moves=moves,
        pass_through=passes,
        exits=exits,
        attacks=_attacks(session, grid, member),
        body_attacks=_body_attacks(session, grid, member),
        can_hide=not _judge(session, grid, member, hide)[0],
        doors=_doors(session, grid, member),
        disrupted=disrupted,
        magic=_magic(session, grid, member),
    )


def _preview_declaration(session) -> TacticalDeclarationPreview:
    with _memoized():
        return _preview_declaration_now(session)


def _preview_declaration_now(session) -> TacticalDeclarationPreview:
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
        spells: list[TacticalSpellChoice] = []
        for spell_id in dict.fromkeys(copy.spell_id for copy in getattr(member, "memorized_spells", ())):
            for reversed_form in (False, True):
                if accepted(TacticalDeclaration(character_id=member.id, spell_id=spell_id, reversed=reversed_form)):
                    spells.append(TacticalSpellChoice(spell_id=spell_id, reversed=reversed_form))
        scrolls = tuple(
            item.instance_id
            for item in member.inventory.items
            if isinstance(item, MagicItemInstance)
            and magic_item_template(item).category is MagicItemCategory.SCROLL
            and accepted(TacticalDeclaration(character_id=member.id, item_id=item.instance_id))
        )
        gaze_defenses: tuple[Literal["avert_eyes", "mirror"], ...] = tuple(
            defense
            for defense in _GAZE_DEFENSES
            if accepted(TacticalDeclaration(character_id=member.id, gaze_defense=defense))
        )
        options.append(
            TacticalDeclarationOption(
                character_id=member.id,
                moves=moves,
                weapons=weapons,
                slow_weapons=slow,
                spells=tuple(spells),
                scrolls=scrolls,
                gaze_defenses=gaze_defenses,
            )
        )
    return TacticalDeclarationPreview(members=tuple(options))


def _preview_area(session, action: TacticalAction) -> TacticalAreaPreview:
    with _memoized():
        return _preview_area_now(session, action)


def _preview_area_now(session, action: TacticalAction) -> TacticalAreaPreview:
    from osrlib.crawl import _tactical_monsters

    if not isinstance(action, TacticalAction):
        raise ValueError(f"preview_tactical_area needs a TacticalAction, not {type(action).__name__}")
    grid = _grid(session)
    if grid is None:
        raise ValueError("preview_tactical_area needs a tactical battle")
    refused = _acting_rejection(session, grid, action.character_id)
    if refused is not None:
        return TacticalAreaPreview(rejections=(refused,))
    member = _members_by_id(session)[action.character_id]
    rejections, _, _, magic = _judge(session, grid, member, action)
    if rejections:
        return TacticalAreaPreview(rejections=tuple(rejections))
    if magic is None:
        return TacticalAreaPreview()
    squares, creatures = _area_of(session, grid, member, magic)
    shown = _seen_squares(session, grid)
    # A body the action names is shown. A body an area covers isn't, because which bodies its damage still counts
    # against would tell the players that a body regenerates before the damage lands (see `_standing_on`).
    named = set(magic.declaration.targets) & set(_tactical_monsters._bodies(session, grid))
    seen = _seen_monsters(session, grid) | {member.id for member in session.party.members} | named
    covered = sorted(
        {square for square in squares if shown is None or square in shown}, key=lambda square: (square[1], square[0])
    )
    affected: list[str] = []
    for creature in creatures:
        if creature.id in seen and creature.id not in affected:
            affected.append(creature.id)
    return TacticalAreaPreview(squares=tuple(covered), affected=tuple(affected))

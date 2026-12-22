"""The actions of a tactical battle: the members' attacks and hides, and the monsters' attacks and flight.

The magic actions, a cast, a turning, an item's use, a hand-over, and a wake, are judged and resolved in
`_tactical_magic`, which this module's handler sends them to.

[`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction] runs here. It builds the
[`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] an abstract battle would judge, and judges it with the
abstract battle's checks against `_Aim`, the grid's geometry for one target. The attack then resolves through the
abstract battle's `_party_attack`, with the grid's distance, rear arc, and back-stab routes.

The monsters' turns run here too: each monster checks its group's morale, moves or runs for an exit, and then attacks
an enemy next to it or shoots. Every draw is on a stream an abstract battle uses for the same thing: the attack rolls,
the hide in shadows and move silently rolls, and the morale checks on the combat stream, and the monsters' choice of
target and routine on the monster-action stream.
"""

from osrlib.core import tactical as _kernel
from osrlib.core.combat import cannot_move, incapacitated
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import Event
from osrlib.core.items import WeaponQuality, magic_item_template
from osrlib.core.monsters import MonsterInstance
from osrlib.core.tactical import Battlefield, Square
from osrlib.core.validation import Rejection
from osrlib.crawl import _tactical_doors, _tactical_monsters
from osrlib.crawl._group_fields import _group_fields
from osrlib.crawl._tactical_battle import (
    _FAR,
    _MELEE_FEET,
    _able,
    _Aim,
    _budget,
    _declared_move,
    _engaged_with,
    _exit_squares,
    _grid,
    _group_of,
    _is_member,
    _members_by_id,
    _naming,
    _present,
    _seen_monsters,
    _side_sees,
    _sides,
    _stopping_squares,
    _visibility,
    _visible_enemies,
)
from osrlib.crawl._tactical_turns import (
    _actor_rejection,
    _advance,
    _blocked_event,
    _by_phases,
    _finish,
    _leave,
    _path_cost,
    _relocate,
    _round,
    _settle,
    _spend,
    _start,
    _turn_rejection,
    _walk,
)
from osrlib.crawl.commands import BattleDeclaration, TacticalAction, TakeTacticalAction
from osrlib.crawl.events import CombatantFacedEvent, CombatantMovedEvent, MonsterEscapedEvent
from osrlib.crawl.tactical import CombatantSquare, TacticalBattle

_PHASES = ("movement", "missiles", "spells", "melee")
"""The phases of the party's turn under `"phases"`, in order: the SRD's movement, missile attacks, spell casting, and
melee attacks."""


# ---------------------------------------------------------------------- facing


def _face(session, grid: TacticalBattle, combatant_id: str, toward_id: str) -> list[Event]:
    """Turn a combatant on the field to face another, and return the event, or nothing when it faces that way."""
    here, there = grid.positions.get(combatant_id), grid.positions.get(toward_id)
    if here is None or there is None or here.square == there.square:
        return []
    facing = _kernel.facing_toward(here.square, there.square)
    if facing is here.facing:
        return []
    grid.positions = {**grid.positions, combatant_id: CombatantSquare(square=here.square, facing=facing)}
    return [
        CombatantFacedEvent(
            combatant_id=combatant_id,
            facing=facing.value,
            toward_id=toward_id,
            visibility=_visibility(session, grid, combatant_id),
            **_naming(session, combatant_id),
        )
    ]


def _from_rear(grid: TacticalBattle, attacker_id: str, target_id: str) -> bool:
    """Whether the attacker stands in the target's rear arc, as the target faces now."""
    where, attacker = grid.positions.get(target_id), grid.positions.get(attacker_id)
    if where is None or attacker is None or where.square == attacker.square:
        return False
    return _kernel.in_rear_arc(where.square, where.facing, attacker.square)


def _sees_attacker(session, grid: TacticalBattle, target_id: str, attacker_id: str) -> bool:
    if _is_member(session, target_id) == _is_member(session, attacker_id):
        attacker = _members_by_id(session).get(attacker_id) or session.combatant(attacker_id)
        return attacker is not None and not has_condition(attacker, Condition.INVISIBLE)
    return attacker_id in _side_sees(session, grid, target_id)


def _after_melee(session, grid: TacticalBattle, attacker_id: str, target_id: str, *, rear: bool) -> list[Event]:
    """Record a melee attack on the target, and turn the target to face the attacker when the rules say it turns.

    The target turns unless the attack came from its rear arc, it has turned to face another attacker since its last
    turn started, it can't act, or its side can't see the attacker. A side sees each of its own who isn't invisible,
    which matters when a confused combatant strikes a fellow. The attack counts in `TacticalBattle.struck_at`
    whether it hit or missed.
    """
    struck = grid.struck_at.get(target_id, [])
    if attacker_id not in struck:
        grid.struck_at = {**grid.struck_at, target_id: [*struck, attacker_id]}
    if (
        rear
        or target_id in grid.turned
        or target_id not in _present(session, grid)
        or not _able(session, target_id)
        or not _sees_attacker(session, grid, target_id, attacker_id)
    ):
        return []
    events = _face(session, grid, target_id, attacker_id)
    if events:
        grid.turned = [*grid.turned, target_id]
    return events


# ---------------------------------------------------------------------- the party's actions


def _phase_rejection(session, grid: TacticalBattle, member_id: str, phase: str) -> Rejection | None:
    """`tactical.phase.passed` when the party's turn has moved past `phase` under `"phases"`, else `None`."""
    current = _round(grid).phase
    if not _by_phases(session) or current is None or _PHASES.index(current) <= _PHASES.index(phase):
        return None
    return Rejection(code="tactical.phase.passed", params={"character": member_id, "phase": current})


def _advance_phase(session, grid: TacticalBattle, phase: str) -> None:
    round_ = _round(grid)
    if _by_phases(session) and round_.phase is not None and _PHASES.index(round_.phase) < _PHASES.index(phase):
        round_.phase = phase  # type: ignore[assignment]


def _seen_target(session, grid: TacticalBattle, target_id: str):
    """The monster with this id when the party sees it on the field (see `_seen_monsters`), with its group, else `None`.

    The party needn't have it in a member's line of sight: the attack's or the magic's own checks judge the reach.
    """
    group = _group_of(session, target_id)
    if group is None or target_id not in _seen_monsters(session, grid):
        return None
    return session.combatant(target_id), group


def _engaged_route(session, grid: TacticalBattle, member_id: str, target_id: str) -> bool:
    """Whether the target counts as unaware for a back-stab because another combatant is fighting it.

    The ruleset's `back_stab_engaged_foe` is on, the member stands next to the target in its rear arc, and another
    combatant has attacked the target in melee since the target's last turn started.
    """
    if not session.ruleset.back_stab_engaged_foe:
        return False
    present = _present(session, grid)
    here, there = present.get(member_id), present.get(target_id)
    if here is None or there is None or not _kernel.adjacent(grid.battlefield, here, there):
        return False
    return _from_rear(grid, member_id, target_id) and any(
        other != member_id for other in grid.struck_at.get(target_id, [])
    )


def _slow(weapon) -> bool:
    from osrlib.crawl.battle import _declaration_facet

    facet = _declaration_facet(weapon) if weapon is not None else None
    return facet is not None and WeaponQuality.SLOW in getattr(facet, "qualities", ())


class _Plan:
    """An accepted attack: the declaration to resolve, the target, and what the grid decided about it.

    `body` says the target is a fallen creature's body, which takes blows with no attack roll.
    """

    def __init__(
        self, declaration: BattleDeclaration, target, group, *, missile: bool, unaware: bool, body: bool = False
    ) -> None:
        self.declaration = declaration
        self.target = target
        self.group = group
        self.missile = missile
        self.unaware = unaware
        self.body = body


def _declared_gaze_defense(grid: TacticalBattle, member_id: str):
    """The guard against a gaze the member declared this round, which sets the penalty on their attack rolls."""
    declared = _round(grid).declarations.get(member_id)
    return None if declared is None else declared.gaze_defense


def _attack_rejections(session, grid: TacticalBattle, member, action: TacticalAction) -> tuple[list[Rejection], _Plan]:
    """Judge an attack, and return the rejections and the plan. The plan is only good when there are none."""
    from osrlib.crawl.battle import (
        _check_attack,
        _declaration_rejection,
        _find_wielded,
        _is_missile_declaration,
        _with_default_weapon,
    )

    params: dict[str, int | str | tuple[int | str, ...]] = {"character": member.id}
    empty = _Plan(BattleDeclaration(character_id=member.id, action="hold"), None, None, missile=False, unaware=False)
    if _declared_move(grid, member.id) == "retreat":
        return [Rejection(code="tactical.action.retreating", params=params)], empty
    targets = list(action.targets)
    if not targets:
        return [Rejection(code="tactical.action.no_target", params=params)], empty
    if len(targets) > 1:
        return [
            Rejection(code="tactical.action.too_many_targets", params={**params, "supplied": len(action.targets)})
        ], empty
    target_id = targets[0]
    seen = _seen_target(session, grid, target_id)
    body = seen is None
    if seen is None:
        seen = _tactical_monsters._body_target(session, grid, target_id)
    if seen is None:
        return [Rejection(code="tactical.target.unknown", params={**params, "target": target_id})], empty
    target, group = seen
    unaware = action.back_stab and (_round(grid).monsters_held or _engaged_route(session, grid, member.id, target.id))
    declaration = BattleDeclaration(
        character_id=member.id,
        action="attack",
        target_group_id=group.id,
        targets=(target.id,),
        weapon_id=action.weapon_id,
        ammunition_id=action.ammunition_id,
        back_stab=action.back_stab,
        gaze_defense=_declared_gaze_defense(grid, member.id),
    )
    aim = _tactical_monsters._BodyAim(session, grid, target.id) if body else _Aim(session, grid, target.id)
    refused = _declaration_rejection(session, declaration, member, unaware=unaware)
    if refused is not None:
        return [refused], empty
    declaration = _with_default_weapon(session, declaration, member, aim)
    weapon = _find_wielded(session, member, declaration.weapon_id)
    if declaration.weapon_id is None or weapon is not None:
        distance = aim.distance(member.id, group)
        missile = _is_missile_declaration(weapon, distance)
        if missile and distance == _MELEE_FEET:
            return [Rejection(code="tactical.action.missile_adjacent", params={**params, "target": target.id})], empty
        if missile and distance >= _FAR:
            return [Rejection(code="tactical.action.out_of_sight", params={**params, "target": target.id})], empty
        if not missile and distance != _MELEE_FEET:
            return [Rejection(code="tactical.action.not_adjacent", params={**params, "target": target.id})], empty
        declared = _round(grid).declarations.get(member.id)
        declared_weapon = (
            _find_wielded(session, member, declared.weapon_id)
            if declared is not None and declared.weapon_id is not None
            else None
        )
        if _slow(weapon) and not _slow(declared_weapon):
            refused_weapon = declaration.weapon_id or ""
            return [
                Rejection(code="tactical.action.slow_weapon_undeclared", params={**params, "item": refused_weapon})
            ], empty
        refused = _phase_rejection(session, grid, member.id, "missiles" if missile else "melee")
        if refused is not None:
            return [refused], empty
    rejections, missile = _check_attack(session, declaration, member, aim)
    plan = _Plan(declaration, target, group, missile=bool(missile), unaware=bool(unaware), body=body)
    return rejections, plan


def _hide_rejections(session, grid: TacticalBattle, member) -> list[Rejection]:
    from osrlib.crawl._tactical_battle import _GridGeometry
    from osrlib.crawl.battle import _declaration_rejection, _hide_rejection

    declaration = BattleDeclaration(character_id=member.id, action="hide")
    refused = (
        _declaration_rejection(session, declaration, member)
        or _phase_rejection(session, grid, member.id, "movement")
        or _hide_rejection(session, member, _GridGeometry(session, grid))
    )
    return [] if refused is None else [refused]


def _hold_rejections(session, member) -> list[Rejection]:
    from osrlib.crawl.battle import _declaration_rejection

    refused = _declaration_rejection(session, BattleDeclaration(character_id=member.id, action="hold"), member)
    return [] if refused is None else [refused]


def _resolve_attack(session, grid: TacticalBattle, member, plan: _Plan) -> list[Event]:
    """Resolve an accepted attack: the facing, the back-stab, the swings, and what the attack leaves behind."""
    from osrlib.crawl.battle import (
        _back_stab_from_hiding,
        _find_wielded,
        _gaze_stance_modifier,
        _group_runs,
        _party_attack,
        _release_concentration,
        _stop_hiding,
    )

    state = session.battle
    round_ = _round(grid)
    target, group, declaration = plan.target, plan.group, plan.declaration
    if plan.body:
        return _strike_at_body(session, grid, member, plan)
    rear = not plan.missile and _from_rear(grid, member.id, target.id)
    events: list[Event] = _face(session, grid, member.id, target.id)
    if declaration.back_stab and not plan.unaware and member.id in state.hiding:
        declaration, rolled = _back_stab_from_hiding(session, member, declaration)
        events.extend(rolled)
    _stop_hiding(session, member.id)
    events.extend(_release_concentration(session, member.id, state))
    stab = declaration.back_stab
    weapon = _find_wielded(session, member, declaration.weapon_id)
    distance = _Aim(session, grid, target.id).distance(member.id, group)

    def next_target():
        if has_condition(target, Condition.DEAD) or target.id not in _present(session, grid):
            return None
        return target, _group_runs(session, group)

    fired = list(round_.fired)
    fire_damaged = set(round_.fire_damaged)
    events.extend(
        _party_attack(
            session,
            member,
            declaration,
            weapon,
            group,
            next_target,
            distance_feet=distance,
            missile=plan.missile,
            situational_modifier=_gaze_stance_modifier(member, declaration),
            fired_last_round=member.id in state.fired_last_round,
            behind_target=stab or rear,
            target_unaware=stab,
            fired=fired,
            fire_damaged=fire_damaged,
        )
    )
    round_.fired = fired
    round_.fire_damaged = sorted(fire_damaged)
    if not plan.missile:
        if member.id not in state.fought_in_melee:
            state.fought_in_melee.append(member.id)
        events.extend(_after_melee(session, grid, member.id, target.id, rear=rear))
    return events


def _judge(session, grid: TacticalBattle, member, action: TacticalAction):
    """Judge a member's action after the actor and turn checks, and return the refusals and the plan of its kind.

    A member who declared a spell or a scroll read can take only that action or none. A fellow member named in
    `targets` has to have a square on the field, or the action gets `tactical.target.unknown`, as any creature off
    the field does (#739). Each kind then has its own checks. The result is the refusals, then the attack's, the door
    action's, and the magic action's plan, each `None` for another kind. The call reads state and takes no draw, so
    the previews call it too.
    """
    from osrlib.crawl import _tactical_magic

    refused = _tactical_magic._casting_rejection(grid, member.id, action)
    if refused is not None:
        return [refused], None, None, None
    for target_ref in action.targets:
        if _is_member(session, target_ref) and target_ref not in grid.positions:
            params = {"character": member.id, "target": target_ref}
            return [Rejection(code="tactical.target.unknown", params=params)], None, None, None
    plan = None
    door = None
    magic = None
    if action.action == "attack":
        rejections, plan = _attack_rejections(session, grid, member, action)
    elif action.action in _tactical_doors._ACTIONS:
        rejections, door = _tactical_doors._door_rejections(session, grid, member, action)
    elif action.action == "hide":
        rejections = _hide_rejections(session, grid, member)
    elif action.action == "hold":
        rejections = _hold_rejections(session, member)
    else:
        rejections, magic = _tactical_magic._magic_plan(session, grid, member, action)
    return rejections, plan, door, magic


def _strike_at_body(session, grid: TacticalBattle, member, plan: _Plan) -> list[Event]:
    """Resolve an accepted attack at a fallen creature's body, a blow from a square next to it or a shot.

    The blows go through the abstract battle's `_strike_body`, with no attack roll, so fire put to a fallen troll counts
    against its regeneration. The member faces the body, and the blow turns nobody. A shot is measured on the grid.
    """
    from osrlib.crawl._tactical_monsters import _BodyAim
    from osrlib.crawl.battle import _find_wielded, _release_concentration, _stop_hiding, _strike_body

    round_ = _round(grid)
    events: list[Event] = _face(session, grid, member.id, plan.target.id)
    _stop_hiding(session, member.id)
    events.extend(_release_concentration(session, member.id, session.battle))
    weapon = _find_wielded(session, member, plan.declaration.weapon_id)
    fired = list(round_.fired)
    fire_damaged = set(round_.fire_damaged)
    events.extend(
        _strike_body(
            session,
            member,
            plan.declaration,
            weapon,
            plan.target,
            plan.group,
            distance_feet=_BodyAim(session, grid, plan.target.id).distance(member.id, plan.group),
            missile=plan.missile,
            fired=fired,
            fire_damaged=fire_damaged,
        )
    )
    round_.fired = fired
    round_.fire_damaged = sorted(fire_damaged)
    return events


def _handle_take_action(session, command: TakeTacticalAction) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl import _tactical_confusion, _tactical_magic
    from osrlib.crawl.battle import _hides, _note_damage, _release_concentration, _split_off_shaken

    grid = _grid(session)
    if grid is None or grid.round is None:
        return [Rejection(code="tactical.round.not_open")], []
    action = command.action
    member_id = action.character_id
    refused = _actor_rejection(session, grid, member_id) or _turn_rejection(session, grid, member_id)
    if refused is not None:
        return [refused], []
    member = _members_by_id(session)[member_id]
    rejections, plan, door, magic = _judge(session, grid, member, action)
    hidden: tuple[int, frozenset[str]] | None = None
    if rejections:
        return rejections, []
    events, taken = _tactical_confusion._command_saves(session, grid, member_id)
    if taken:
        return [], [*events, *_advance(session)]
    round_ = _round(grid)
    if round_.acting is None and not _by_phases(session) and not session.ruleset.individual_initiative:
        round_.acting = member_id
    events.extend(_start(session, grid, member_id))
    if plan is not None:
        _advance_phase(session, grid, "missiles" if plan.missile else "melee")
        tail = len(events)
        events.extend(_resolve_attack(session, grid, member, plan))
        _note_damage(session, events[tail:])
        events.extend(_split_off_shaken(session))
        events.extend(_tactical_magic._watch(session, grid, events[tail:], acted=(member_id,)))
    elif door is not None:
        events.extend(_tactical_doors._resolve_door(session, grid, member, action, door))
        events.extend(_release_concentration(session, member_id, session.battle))
    elif action.action == "hide":
        declaration = BattleDeclaration(character_id=member_id, action="hide")
        events.extend(_hides(session, {member_id: (member, declaration)}))
        events.extend(_release_concentration(session, member_id, session.battle))
    elif magic is not None:
        tail = len(events)
        hidden = (tail, _tactical_magic._unseen_now(session, grid))
        events.extend(_tactical_magic._resolve(session, grid, member, magic))
        _note_damage(session, events[tail:])
        events.extend(_split_off_shaken(session))
        events.extend(_tactical_magic._watch(session, grid, events[tail:], acted=(member_id,)))
    events.extend(_finish(session, grid, member_id, announce=True))
    end = _settle(session)
    if end is not None:
        events.extend(end)
    if hidden is not None:
        events[hidden[0] :] = _tactical_magic._withhold(events[hidden[0] :], hidden[1])
    if end is not None:
        return [], events
    events.extend(_advance(session))
    return [], events


# ---------------------------------------------------------------------- the monsters' turns


def _ring_bonus(session, grid: TacticalBattle, defender_id: str) -> int:
    """The AC bonus a ring of protection 5' radius on a fellow member next to the defender gives it, 1 or 0.

    The ring's "Allies within 5’" are the members on the eight squares next to the defender, across no wall.
    """
    present = _present(session, grid)
    here = present.get(defender_id)
    if here is None or not _is_member(session, defender_id):
        return 0
    for ally_id, square in present.items():
        if ally_id == defender_id or not _is_member(session, ally_id):
            continue
        if not _kernel.adjacent(grid.battlefield, here, square):
            continue
        for ring in session.member(ally_id).inventory.rings:
            if magic_item_template(ring).params.get("radius_rank"):
                return 1
    return 0


def _members_by_order(session, ids) -> list:
    wanted = set(ids)
    return [member for member in session.party.members if member.id in wanted]


def _melee_targets(session, grid: TacticalBattle, monster) -> list:
    """The members next to the monster that it can see and start a melee with, in marching order, as it picks."""
    from osrlib.crawl._tactical_monsters import _curser
    from osrlib.crawl.battle import _passing_over_statues, _preferred_targets

    present = _present(session, grid)
    here = present.get(monster.id)
    if here is None or _curser(monster):
        return []
    near = [
        member_id
        for member_id, square in _visible_enemies(session, grid, monster.id, present).items()
        if _kernel.adjacent(grid.battlefield, here, square)
    ]
    pool = _strikeable(session, monster, near)
    if isinstance(monster, MonsterInstance):
        return _preferred_targets(monster, pool)
    return _passing_over_statues(pool)


def _strikeable(session, monster, member_ids) -> list:
    """The members among `member_ids` the monster may start a melee with, in marching order.

    A ward or *protection from evil* bars it from some, and it passes over an unnoticed hiding member while it could
    pick another (see `battle._reachable_targets` and `battle._passing_over_hidden`).
    """
    from osrlib.crawl.battle import _passing_over_hidden, _reachable_targets

    members = _members_by_order(session, member_ids)
    return _passing_over_hidden(session, _reachable_targets(session, monster, members))


def _shot(session, grid: TacticalBattle, monster, stream):
    """The default policy's shot for a monster with a ranged routine, or `None` when it has none to take.

    The targets are the members the monster can see, not next to it, in its line of sight, and in range of a
    routine, picked as the abstract battle's `_monster_shot` picks them. A monster with no ranged routine draws nothing.
    """
    from osrlib.crawl.battle import _monster_shot, _passing_over_hidden

    group = _group_of(session, monster.id)
    if not isinstance(monster, MonsterInstance) or group is None:
        return None
    present = _present(session, grid)
    seen = _visible_enemies(session, grid, monster.id, present)
    candidates = _passing_over_hidden(session, _members_by_order(session, seen))
    return _monster_shot(session, monster, group, candidates, stream, geometry=_Aim(session, grid, monster.id))


def _has_shot(session, grid: TacticalBattle, monster) -> bool:
    """Whether the monster has a shot from where it stands, which the session finds without a draw."""
    from osrlib.crawl.battle import _passing_over_hidden, _ranged_routine, _shot_rejected

    group = _group_of(session, monster.id)
    if not isinstance(monster, MonsterInstance) or group is None:
        return False
    routines = [index for index, routine in enumerate(monster.template.attacks) if _ranged_routine(routine)]
    if not routines:
        return False
    aim = _Aim(session, grid, monster.id)
    present = _present(session, grid)
    seen = _passing_over_hidden(
        session, _members_by_order(session, _visible_enemies(session, grid, monster.id, present))
    )
    return any(not _shot_rejected(session, monster, member, group, aim, index) for member in seen for index in routines)


def _retreating(grid: TacticalBattle, member_id: str) -> bool:
    return _declared_move(grid, member_id) == "retreat"


def _count_attack(session, grid: TacticalBattle, group) -> None:
    round_ = _round(grid)
    if group.id in round_.groups_attacked:
        return
    round_.groups_attacked = [*round_.groups_attacked, group.id]
    session.battle.attack_rounds[group.id] = session.battle.attack_rounds.get(group.id, 0) + 1


def _monster_melee(session, grid: TacticalBattle, monster, stream) -> list[Event]:
    """A monster's melee attack on a member next to it, picked on the monster-action stream, and its effects."""
    from osrlib.crawl.battle import _haste_swings, _pick_routine

    targets = _melee_targets(session, grid, monster)
    if not targets:
        return []
    target = targets[stream.randbelow(len(targets))]
    routine = _pick_routine(monster, stream) if isinstance(monster, MonsterInstance) else None
    state = session.battle
    if monster.id not in state.fought_in_melee:
        state.fought_in_melee.append(monster.id)
    _count_attack(session, grid, _group_of(session, monster.id))
    return _monster_blows(session, grid, monster, target, routine=routine, swings=_haste_swings(session, monster))


def _monster_blows(
    session, grid: TacticalBattle, monster, target, *, routine: int | None, swings: int, by_choice: bool = True
) -> list[Event]:
    """Resolve a monster's or an NPC adventurer's melee attack on a creature next to it, and what the attack does.

    The target is a member, or for a confused attacker perhaps a fellow of its own group. `routine` is the monster's
    attack routine, its first when `None`, and the attack resolves `swings` times. With `by_choice` off, as for a
    confused attacker's blow, an NPC thief's blow is never a back-stab, because a back-stab is a choice.
    """
    from osrlib.crawl.battle import (
        MELEE_RANGE_FEET,
        _end_attacker_invisibility,
        _resolve_npc_attack,
        _resolve_routine,
        _routine,
        _stop_hiding,
        _sun_penalty,
    )

    group = _group_of(session, monster.id)
    events = _face(session, grid, monster.id, target.id)
    rear = _from_rear(grid, monster.id, target.id)
    for _ in range(swings):
        if has_condition(target, Condition.DEAD) or target.id not in _present(session, grid):
            break
        _stop_hiding(session, target.id)
        if isinstance(monster, MonsterInstance):
            chosen = _routine(monster, routine)
            if chosen is None:
                break
            events.extend(
                _resolve_routine(
                    session,
                    monster,
                    target,
                    chosen,
                    distance_feet=MELEE_RANGE_FEET,
                    retreating=_retreating(grid, target.id),
                    sun_penalty=_sun_penalty(session, monster, group, _Aim(session, grid, monster.id)),
                    ally_ac_bonus=_ring_bonus(session, grid, target.id),
                    behind_target=rear,
                )
            )
        else:
            stab = by_choice and _tactical_monsters._npc_back_stab(session, grid, monster, target.id)
            events.extend(
                _resolve_npc_attack(
                    session,
                    monster,
                    target,
                    group,
                    missile=False,
                    retreating=_retreating(grid, target.id),
                    ally_ac_bonus=_ring_bonus(session, grid, target.id),
                    behind_target=rear or stab,
                    target_unaware=stab,
                )
            )
    events.extend(_end_attacker_invisibility(session, monster, events))
    events.extend(_after_melee(session, grid, monster.id, target.id, rear=rear))
    return events


def _monster_shoot(session, grid: TacticalBattle, monster, stream) -> list[Event]:
    """A monster's shot at a member, through the abstract battle's `_resolve_monster_shot`."""
    from osrlib.crawl.battle import (
        _end_attacker_invisibility,
        _haste_swings,
        _resolve_monster_shot,
        _shot_rejected,
        _stop_hiding,
    )

    action = _shot(session, grid, monster, stream)
    if action is None:
        return []
    target = session.member(action.target_id)
    group = _group_of(session, monster.id)
    aim = _Aim(session, grid, monster.id)
    events = _face(session, grid, monster.id, target.id)
    _count_attack(session, grid, group)
    for _ in range(_haste_swings(session, monster)):
        if has_condition(target, Condition.DEAD):
            break
        if _shot_rejected(session, monster, target, group, aim, action.routine):
            break
        _stop_hiding(session, target.id)
        events.extend(
            _resolve_monster_shot(
                session,
                monster,
                target,
                group,
                aim,
                retreating=_retreating(grid, target.id),
                routine=action.routine,
                ally_ac_bonus=_ring_bonus(session, grid, target.id),
            )
        )
    events.extend(_end_attacker_invisibility(session, monster, events))
    return events


def _flight(
    session, grid: TacticalBattle, monster_id: str, *, battlefield: Battlefield | None = None
) -> tuple[list[Square], str] | None:
    """The fleeing monster's way out: the path to the exit it reaches for the fewest points, and the exit's key.

    The walk keeps to the squares it can move through and stop on, as a move does, and may break away from the
    enemies next to it. The exit is the one whose crossing costs least, then the square with the smaller `y`, then
    `x`, then the exit's key. A closed door is a wall, so it's no exit. `None` when no exit can be reached. The plan
    is made on `battlefield`, or on the grid's when it's `None`: `_tactical_doors._monster_flight` passes the one
    with the doors the monster can open opened.
    """
    battlefield = grid.battlefield if battlefield is None else battlefield
    present = _present(session, grid)
    start = present[monster_id]
    allies, _ = _sides(session, present, monster_id)
    enemies = _visible_enemies(session, grid, monster_id, present)
    engaged = _engaged_with(session, grid, monster_id, present)
    blocking = frozenset(enemies.values()) | frozenset(grid.blocked_memory.get(monster_id, []))
    pass_through = frozenset(allies.values())
    stopping = _stopping_squares(session, grid, enemies, engaged)
    beside = {square for key in battlefield.exits for square in _exit_squares(battlefield, key)} - pass_through
    if not beside:
        return None
    cheapest = _kernel.nearest(
        battlefield, start, beside, blocking=blocking, pass_through=pass_through, stopping=stopping
    )
    if not cheapest:
        return None
    # `nearest` orders its squares by `y`, then `x`, so the first is the tie-break's square.
    target = cheapest[0][0]
    route = _kernel.shortest_path(
        battlefield, start, target, blocking=blocking, pass_through=pass_through, stopping=stopping
    )
    return (list(route), min(_kernel.exits_from(battlefield, target))) if route is not None else None


def _gone(session, grid: TacticalBattle, group) -> list[Event]:
    """Mark a group fled once every living monster of it has left the field across an exit."""
    left = {entry.id for entry in grid.left}
    living = [
        monster_id
        for monster_id in group.monster_ids
        if (creature := session.combatant(monster_id)) is not None and not has_condition(creature, Condition.DEAD)
    ]
    if group.fled or not living or not all(monster_id in left for monster_id in living):
        return []
    group.fled = True
    return [MonsterEscapedEvent(group_id=group.id, **_group_fields(session, group))]


def _run(session, grid: TacticalBattle, monster_id: str) -> tuple[list[Event], bool]:
    """Move a fleeing monster toward its exit and across it when its budget allows.

    A monster whose way out is through a door it can open walks to the door and opens it as its action when it gets
    there, and goes on in its next turn (see `_tactical_doors._monster_flight`). A *web* stops the run on the first
    square of its cell, and the cells the run enters burn or entangle the monster, as on a monster's other walks.
    Returns the events and whether it ran: `False` when it has no exit to reach and stands its ground.
    """
    way = _tactical_doors._monster_flight(session, grid, monster_id)
    if way is None:
        return [], False
    path, exit_key, door = way
    budget = _budget(session, monster_id, None) - _round(grid).movement_spent.get(monster_id, 0)
    walked = [path[0]]
    spent = 0
    for square in path[1:]:
        spent += _kernel.distance_points(walked[-1], square)
        if spent > budget:
            break
        walked.append(square)
    from osrlib.crawl import _tactical_magic

    walked, blocked = _walk(session, grid, monster_id, _tactical_magic._web_stop(session, grid, walked))
    events = _moved(session, grid, monster_id, walked, blocked)
    events.extend(_cell_effects(session, grid, monster_id, walked))
    if door is not None:
        if blocked is None and walked[-1] == path[-1]:
            events.extend(_tactical_doors._monster_opens(session, grid, monster_id, door))
        return events, True
    if blocked is None and walked[-1] == path[-1] and _path_cost(walked) + _kernel.STRAIGHT_STEP_COST <= budget:
        _spend(grid, monster_id, _kernel.STRAIGHT_STEP_COST)
        group = _group_of(session, monster_id)
        events.extend(_leave(session, grid, monster_id, exit_key))
        if group is not None:
            events.extend(_gone(session, grid, group))
    return events, True


def _cell_effects(session, grid: TacticalBattle, monster_id: str, walked: list[Square]) -> list[Event]:
    """The burns and entanglements of the cells a monster's walk entered, the referee's alone when nobody sees it."""
    from osrlib.crawl import _tactical_magic

    entered = _tactical_magic._entered(session, grid, monster_id, walked)
    if not entered:
        return []
    return _tactical_magic._withhold(entered, _tactical_magic._unseen_now(session, grid))


def _moved(session, grid: TacticalBattle, monster_id: str, walked: list[Square], blocked: Square | None) -> list[Event]:
    """Carry out a monster's walk, and return its move and any block. The block goes into the monster's memory."""
    events: list[Event] = []
    if len(walked) > 1:
        facing = _relocate(grid, monster_id, walked)
        _spend(grid, monster_id, _path_cost(walked))
        # The party sees a monster on the field that isn't invisible wherever it walks, and a walk changes no
        # invisibility, so the players get the whole walk or none of it.
        events.append(
            CombatantMovedEvent(
                combatant_id=monster_id,
                path=tuple(walked),
                facing=facing.value,
                cost=_path_cost(walked),
                visibility=_visibility(session, grid, monster_id),
                **_naming(session, monster_id),
            )
        )
    if blocked is not None:
        memory = grid.blocked_memory.get(monster_id, [])
        if blocked not in memory:
            grid.blocked_memory = {**grid.blocked_memory, monster_id: [*memory, blocked]}
        events.append(_blocked_event(session, grid, monster_id, blocked))
    return events


def _forget_seen(session, grid: TacticalBattle, monster_id: str) -> None:
    """Take off the monster's memory each square where a creature its side can see now stands."""
    memory = grid.blocked_memory.get(monster_id)
    if not memory:
        return
    present = _present(session, grid)
    seen = _side_sees(session, grid, monster_id)
    shown = {
        square
        for combatant_id, square in present.items()
        if not _is_member(session, combatant_id) or combatant_id in seen
    }
    kept = [square for square in memory if square not in shown]
    if kept == memory:
        return
    grid.blocked_memory = {key: value for key, value in grid.blocked_memory.items() if key != monster_id} | (
        {monster_id: kept} if kept else {}
    )


def _fleeing(session, group) -> bool:
    from osrlib.crawl.battle import _group_all_shaken

    return group.fleeing or _group_all_shaken(session, group)


def _monster_begin(session, grid: TacticalBattle, monster_id: str) -> list[Event]:
    """Start a monster's turn: the turn's event, its group's morale, any shaken monsters splitting off, and its gaze.

    A monster that confusion caught since the round opened makes the round's save before its gaze, as in an abstract
    battle, unless its group runs.
    """
    from osrlib.crawl import _tactical_confusion
    from osrlib.crawl.battle import _group_morale, _split_off_shaken

    events = _start(session, grid, monster_id)
    _forget_seen(session, grid, monster_id)
    events.extend(_split_off_shaken(session))
    group = _group_of(session, monster_id)
    if group is not None:
        fire_damaged = set(_round(grid).fire_damaged)
        events.extend(_group_morale(session, group, fire_damaged))
        if not _fleeing(session, group):
            events.extend(_tactical_confusion._turn_saves(session, grid, [monster_id]))
    events.extend(_tactical_monsters._gaze_turn(session, grid, monster_id))
    return events


def _monster_move(session, grid: TacticalBattle, monster_id: str) -> tuple[list[Event], bool]:
    """A monster's move: a run for an exit, a stand to shoot, or the default walk toward the nearest member.

    A monster whose way to the nearest member is through a door it can open walks to the door, and opens it as its
    action when it gets there with no member next to it to strike (see `_tactical_doors._monster_route`). A walk into
    a cell a *web* fills stops on the web's first square, and the cells it enters burn or entangle the monster as they
    do a member (see `_tactical_magic._entered`). A monster doesn't plan around them.

    Returns the events and whether the monster may still attack this turn. A monster that ran for an exit, or
    opened a door, may not.
    """
    group = _group_of(session, monster_id)
    monster = session.combatant(monster_id)
    if group is not None and _fleeing(session, group):
        if cannot_move(monster):
            return [], False
        events, ran = _run(session, grid, monster_id)
        if ran:
            return events, False
        return events, True
    present = _present(session, grid)
    if not _engaged_with(session, grid, monster_id, present) and _has_shot(session, grid, monster):
        return [], True
    path, door = _tactical_doors._monster_route(session, grid, monster_id)
    events: list[Event] = []
    arrived = True
    if path is not None:
        from osrlib.crawl import _tactical_magic

        walked, blocked = _walk(session, grid, monster_id, _tactical_magic._web_stop(session, grid, path))
        events = _moved(session, grid, monster_id, walked, blocked)
        events.extend(_cell_effects(session, grid, monster_id, walked))
        arrived = blocked is None and walked[-1] == path[-1]
    if door is not None and arrived and not _melee_targets(session, grid, monster):
        events.extend(_tactical_doors._monster_opens(session, grid, monster_id, door))
        return events, False
    return events, True


def _monster_attack(
    session, grid: TacticalBattle, monster_id: str, *, shots: bool, blows: bool, plan=None
) -> list[Event]:
    """A monster's action after its move: its plan, a blow at a member next to it, or else a shot. The choice draws.

    A plan from `_tactical_monsters._plan`, such as a breath or an NPC's cast, is carried out in place of the rest. A
    monster that curses with its fellows leads a curse when it can, and never strikes a blow. An NPC adventurer with
    nobody to strike wakes a sleeping fellow next to it.
    """
    from osrlib.crawl.session import MONSTER_ACTION_STREAM

    monster = session.combatant(monster_id)
    if monster is None or incapacitated(monster) or monster_id not in _present(session, grid):
        return []
    if plan is not None:
        return _tactical_monsters._carry_out(session, grid, monster_id, plan)
    if _tactical_monsters._curser(monster):
        return _tactical_monsters._curse(session, grid, monster) if shots else []
    stream = session.streams.get(MONSTER_ACTION_STREAM)
    if _melee_targets(session, grid, monster):
        return _monster_melee(session, grid, monster, stream) if blows else []
    if _tactical_monsters._npc(monster):
        woken = _tactical_monsters._npc_wake(session, grid, monster)
        if woken:
            return woken
    if shots:
        return _monster_shoot(session, grid, monster, stream)
    return []


def _monster_turn_move(
    session, grid: TacticalBattle, monster_id: str
) -> tuple[list[Event], bool, _tactical_monsters._Special | None]:
    """A monster's plan for its turn and its move.

    A creature with a plan stays where it stands (see `_plan`), and so does an NPC whose band-mate declared a cure on
    it this round, so the cure's touch still reaches it on the caster's turn (see `_held_for_cure`).
    """
    plan = _tactical_monsters._plan(session, grid, monster_id)
    if plan is not None:
        return [], True, plan
    if _tactical_monsters._held_for_cure(session, grid, monster_id):
        return [], True, None
    moved, may_act = _monster_move(session, grid, monster_id)
    return moved, may_act, None


def _will_strike(session, grid: TacticalBattle, monster_id: str) -> bool:
    monster = session.combatant(monster_id)
    return monster is not None and bool(_melee_targets(session, grid, monster))


def _acts_before_melee(session, grid: TacticalBattle, monster_id: str, plan) -> bool:
    """Whether a monster acts ahead of the monsters in melee under `"phases"`: it has a plan, or nobody to strike.

    A creature that acts by the confusion table comes with the ones in melee, because a blow is all the table gives it.
    """
    if plan is not None:
        return plan.kind != "confused"
    return not _will_strike(session, grid, monster_id)


def _off_field(session, grid: TacticalBattle, monster_id: str) -> bool:
    """Whether a combatant of the block is no longer on the field, slain or fled since the block was formed."""
    return monster_id not in _present(session, grid)


def _monster_run(session, grid: TacticalBattle, block: list[str]) -> tuple[list[Event], bool]:
    """Run the monsters' turns in `block`, and return the events and whether the battle ended.

    Under side initiative with `"phases"` every monster in the block moves first, then each that shoots acts, then
    each in melee. Otherwise each monster moves and acts in turn. A monster that acts by the confusion table does so
    in one piece, its walk and its blow together: among those in melee under `"phases"`, and otherwise on its own turn.
    """
    from osrlib.crawl import _tactical_confusion, _tactical_magic
    from osrlib.crawl.battle import _note_damage

    events: list[Event] = []
    plans: dict[str, _tactical_monsters._Special | None] = {}
    if _by_phases(session):
        free: dict[str, bool] = {}
        for monster_id in block:
            if _off_field(session, grid, monster_id):
                events.extend(_finish(session, grid, monster_id))
                continue
            events.extend(_monster_begin(session, grid, monster_id))
            moved, free[monster_id], plans[monster_id] = _monster_turn_move(session, grid, monster_id)
            events.extend(moved)
            end = _settle(session)
            if end is not None:
                events.extend(end)
                return events, True
        acting = [monster_id for monster_id in block if free.get(monster_id)]
        shooters = [
            monster_id for monster_id in acting if _acts_before_melee(session, grid, monster_id, plans.get(monster_id))
        ]
        fighters = [monster_id for monster_id in acting if monster_id not in shooters]
        for monster_id, shots in [*((m, True) for m in shooters), *((m, False) for m in fighters)]:
            if monster_id in _round(grid).finished or _off_field(session, grid, monster_id):
                continue  # a curse it joined has spent its turn, or a breath or a spell has slain it
            # Another monster's spell can have confused this one since it moved.
            events.extend(_tactical_confusion._turn_saves(session, grid, [monster_id]))
            plan = _tactical_confusion._monster_plan(session, monster_id, plans.get(monster_id))
            tail = len(events)
            events.extend(_monster_attack(session, grid, monster_id, shots=shots, blows=not shots, plan=plan))
            _note_damage(session, events[tail:])
            events.extend(_tactical_magic._watch(session, grid, events[tail:], acted=(monster_id,)))
            end = _settle(session)
            if end is not None:
                events.extend(end)
                return events, True
        for monster_id in block:
            if session.battle is not None and grid.round is not None:
                events.extend(_finish(session, grid, monster_id, announce=True))
        end = _settle(session)
        if end is not None:
            events.extend(end)
            return events, True
        return events, False
    for monster_id in block:
        if monster_id in _round(grid).finished:
            continue  # a curse it joined has spent its turn
        if _off_field(session, grid, monster_id):
            # A friendly-fire breath, or another monster's act, slew it or took it off the field before its turn.
            events.extend(_finish(session, grid, monster_id))
            continue
        events.extend(_monster_begin(session, grid, monster_id))
        moved, may_act, plan = _monster_turn_move(session, grid, monster_id)
        events.extend(moved)
        if may_act:
            # A confused monster whose group runs, with no way out, has made no save yet.
            events.extend(_tactical_confusion._turn_saves(session, grid, [monster_id]))
            plan = _tactical_confusion._monster_plan(session, monster_id, plan)
            tail = len(events)
            events.extend(_monster_attack(session, grid, monster_id, shots=True, blows=True, plan=plan))
            _note_damage(session, events[tail:])
            events.extend(_tactical_magic._watch(session, grid, events[tail:], acted=(monster_id,)))
        if grid.round is not None:
            events.extend(_finish(session, grid, monster_id, announce=True))
        end = _settle(session)
        if end is not None:
            events.extend(end)
            return events, True
    return events, False


_HANDLERS = {TakeTacticalAction: _handle_take_action}
"""The tactical battle's action command, keyed by command class, which the session merges into its handler table."""

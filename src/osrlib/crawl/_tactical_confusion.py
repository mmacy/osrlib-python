"""Confused combatants in a tactical battle: the round's saving throws, and the turns the behaviour table takes over.

The rule is the abstract battle's, and its dice are rolled by the abstract battle's functions. Each confused combatant
of 2+1 Hit Dice or more saves once a round (see `battle._late_confusion_saves`). One that makes the save acts with free
will, and one that doesn't acts by the *confusion* spell's behaviour table (see `battle._confused_behaviour`).

The grid adds what a turn is made of. The outcome of the roll replaces the combatant's whole turn, its move and its
action (see `_behave`):

- An attack goes at a target next to the combatant. With none next to it, the combatant first walks toward the nearest
  target it sees, as a monster's default turn does.
- No action leaves it where it stands.

The saves are on the magic stream, and the behaviour roll and the pick of a target on the combat stream, so a battle
with nobody confused draws nothing here.
"""

from osrlib.core import tactical as _kernel
from osrlib.core.combat import AttackContext, cannot_move, incapacitated
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import Event
from osrlib.core.monsters import MonsterInstance
from osrlib.crawl._tactical_actions import (
    _after_melee,
    _cell_effects,
    _face,
    _fleeing,
    _from_rear,
    _monster_blows,
    _moved,
    _ring_bonus,
    _strikeable,
)
from osrlib.crawl._tactical_battle import (
    _MELEE_FEET,
    _able,
    _creature,
    _engaged_with,
    _group_of,
    _is_member,
    _present,
    _visible_enemies,
)
from osrlib.crawl._tactical_monsters import _Special
from osrlib.crawl._tactical_turns import (
    _approach,
    _block,
    _blocked_event,
    _finish,
    _member_moved,
    _path_cost,
    _round,
    _settle,
    _spend,
    _start,
    _walk,
)
from osrlib.crawl.tactical import TacticalBattle

# ---------------------------------------------------------------------- the round's saves


def _round_saves(session, grid: TacticalBattle) -> list[Event]:
    """Make the confusion saves of a round that has just opened, and void what those who act by the table declared.

    The party's members on the field save in marching order, and then the monsters and NPC adventurers of each group
    that acts this round, in the group's order. A group that is running, or that the party's surprise holds, makes no
    saves. A member who acts by the table declared nothing, so the round posts no spell and no move for them (see
    `_void_declaration`). Call it before anything of the round is announced.
    """
    round_ = _round(grid)
    present = _present(session, grid)
    combatant_ids = [] if round_.free else [member.id for member in session.party.members if member.id in present]
    if not round_.monsters_held:
        combatant_ids.extend(
            monster_id
            for group in session.encounter.groups
            if not group.fled and not _fleeing(session, group)
            for monster_id in group.monster_ids
            if monster_id in present
        )
    events = _saves(session, grid, combatant_ids)
    for member_id in list(round_.declarations):
        if _turn_is_taken(session, grid, member_id):
            _void_declaration(grid, member_id)
    return events


def _turn_saves(session, grid: TacticalBattle, combatant_ids: list[str]) -> list[Event]:
    """Settle the round's save for each of these combatants that confusion caught since the round opened.

    Call it when their turns come up. A combatant whose save is settled already draws nothing. A member who acts by
    the table gives up what they declared, and the event of a declared cast's loss follows the saves, because the
    table saw the cast begin.
    """
    events = _saves(session, grid, combatant_ids)
    for combatant_id in combatant_ids:
        if _is_member(session, combatant_id) and _turn_is_taken(session, grid, combatant_id):
            events.extend(_void_declaration(grid, combatant_id))
    return events


def _command_saves(session, grid: TacticalBattle, member_id: str | None) -> tuple[list[Event], bool]:
    """Settle the saves outstanding as an accepted turn command comes up, and say if the table takes the member's turn.

    Only a round saved by an osrlib with no confusion on the grid has any outstanding, because `_advance` settles them
    before it offers a turn. In any other round the call changes and draws nothing. When the table takes the turn of
    `member_id`, the member the command names, the command isn't carried out: call `_advance`, which plays that turn.
    """
    events = _turn_saves(session, grid, _block(session, _round(grid)))
    return events, member_id is not None and _turn_is_taken(session, grid, member_id)


def _saves(session, grid: TacticalBattle, combatant_ids: list[str]) -> list[Event]:
    """Make the saves, giving the referee alone those of a creature the party can't see."""
    from osrlib.crawl import _tactical_magic
    from osrlib.crawl.battle import _late_confusion_saves

    creatures = [_creature(session, combatant_id) for combatant_id in combatant_ids if _able(session, combatant_id)]
    events = _late_confusion_saves(session, creatures)
    return _tactical_magic._withhold(events, _tactical_magic._unseen_now(session, grid)) if events else events


def _turn_is_taken(session, grid: TacticalBattle, combatant_id: str) -> bool:
    """Whether the behaviour table takes the combatant's turn this round: it's confused, and its save didn't free it.

    A combatant whose save isn't settled yet still has its own will. The session settles every save before it asks a
    player for an order, so a member is in that state on their turn only in a round that was saved by an osrlib with
    no confusion on the grid. Such a member is offered their turn, and the first turn command settles their save
    before it does anything else (see `_command_saves`).
    """
    from osrlib.crawl.battle import _by_table, _confusion_settled

    if grid.round is None or not _confusion_settled(session, combatant_id):
        return False
    return _by_table(session, _creature(session, combatant_id))


def _void_declaration(grid: TacticalBattle, member_id: str) -> list[Event]:
    """Void what a member who acts by the table declared, and return the event of a declared cast's loss, if any.

    The spell or the scroll read, the weapon, and the melee movement go. The guard against a gaze stays, as it does in
    an abstract battle, where a confused member's blow takes its penalty. So does a withdrawal or a retreat the member
    has begun, because its penalties last the round.
    """
    from osrlib.crawl import _tactical_magic

    round_ = _round(grid)
    events = _tactical_magic._drop_cast(grid, member_id, "confused")
    declaration = round_.declarations.get(member_id)
    if declaration is not None:
        begun = round_.movement_spent.get(member_id, 0) > 0
        move = declaration.move if begun else None
        _tactical_magic._keep_declaration(grid, declaration.model_copy(update={"weapon_id": None, "move": move}))
    return events


# ---------------------------------------------------------------------- the turn


def _member_turn(session, grid: TacticalBattle, member_id: str) -> tuple[list[Event], bool]:
    """Take a confused member's turn by the behaviour table, and return the events and whether the battle ended."""
    from osrlib.crawl import _tactical_magic
    from osrlib.crawl.battle import _note_damage, _split_off_shaken

    events = _start(session, grid, member_id)
    tail = len(events)
    events.extend(_behave(session, grid, member_id))
    _note_damage(session, events[tail:])
    events.extend(_split_off_shaken(session))
    events.extend(_tactical_magic._watch(session, grid, events[tail:], acted=(member_id,)))
    events.extend(_finish(session, grid, member_id, announce=True))
    end = _settle(session)
    if end is not None:
        events.extend(end)
    return events, end is not None


def _monster_plan(session, monster_id: str, plan: _Special | None) -> _Special | None:
    """A monster's plan as its action comes up: the `"confused"` one when it acts by the table now, else its own."""
    from osrlib.crawl.battle import _by_table

    if _by_table(session, session.combatant(monster_id)):
        return _Special("confused")
    return None if plan is not None and plan.kind == "confused" else plan


def _behave(session, grid: TacticalBattle, combatant_id: str) -> list[Event]:
    """Roll the behaviour table for a combatant and carry the outcome out in place of its turn.

    `attack_caster_group` sends it at the other side and `attack_own_group` at its own: a member at a fellow member,
    and a monster at another of its encounter group (see `_targets`). It strikes one of the targets next to it, picked
    with equal chance on the combat stream. With none next to it, it first walks toward the nearest it has a line of
    sight to, with the movement it has left this round, and strikes if the walk brings it next to one. A combatant in
    melee, next to an able enemy its side sees, or one that can't move, doesn't walk. With no target to reach, it does
    nothing more. The attack is one melee attack, a member's with the weapon the abstract battle picks and a monster's
    by its first routine, never doubled by *haste* and never a back-stab.
    """
    from osrlib.crawl.battle import _confused_behaviour

    creature = _creature(session, combatant_id)
    if creature is None or incapacitated(creature) or combatant_id not in _present(session, grid):
        return []
    outcome = _confused_behaviour(session, creature)
    if outcome not in ("attack_caster_group", "attack_own_group"):
        return []
    own = outcome == "attack_own_group"
    events: list[Event] = []
    near = _targets(session, grid, creature, own=own, beside=True)
    if not near:
        events.extend(_walk_toward(session, grid, creature, _targets(session, grid, creature, own=own, beside=False)))
        if incapacitated(creature):
            return events  # burning oil it walked into
        near = _targets(session, grid, creature, own=own, beside=True)
    if near:
        events.extend(_strike(session, grid, creature, near))
    return events


def _targets(session, grid: TacticalBattle, creature, *, own: bool, beside: bool) -> list:
    """The creatures a confused combatant can attack: of its own group or of the other side, `beside` it or anywhere.

    They're the living, visible ones on the field, members in marching order and monsters in the encounter's order. A
    monster's attack on the party leaves out the members a ward or a hide keeps it from (see
    `_tactical_actions._strikeable`), as an abstract battle's does.
    """
    present = _present(session, grid)
    member = _is_member(session, creature.id)
    enemies = _visible_enemies(session, grid, creature.id, present)
    group = _group_of(session, creature.id)
    if own:
        candidates = (
            [other.id for other in session.party.members]
            if member
            else list(group.monster_ids if group is not None else ())
        )
        candidates = [
            other_id
            for other_id in candidates
            if other_id != creature.id
            and other_id in present
            and not has_condition(_creature(session, other_id), Condition.INVISIBLE)
        ]
    elif member:
        candidates = [
            monster_id
            for other in session.encounter.groups
            for monster_id in other.monster_ids
            if monster_id in enemies
        ]
    else:
        candidates = list(enemies)
    if beside:
        here = present[creature.id]
        candidates = [
            other_id for other_id in candidates if _kernel.adjacent(grid.battlefield, here, present[other_id])
        ]
    if not own and not member:
        return _strikeable(session, creature, candidates)
    return [_creature(session, other_id) for other_id in candidates]


def _walk_toward(session, grid: TacticalBattle, creature, targets: list) -> list[Event]:
    """Walk a confused combatant toward the nearest of `targets`, as far as its movement goes, and return the events.

    The walk obeys what stops any walk: an able enemy's reach, a *web*, and a creature the walker's side can't see.
    """
    from osrlib.crawl import _tactical_magic
    from osrlib.crawl.battle import _release_concentration, _stop_hiding

    if cannot_move(creature) or _engaged_with(session, grid, creature.id, _present(session, grid)):
        return []
    path = _approach(session, grid, creature.id, [target.id for target in targets])
    if path is None:
        return []
    walked, blocked = _walk(session, grid, creature.id, _tactical_magic._web_stop(session, grid, path))
    if not _is_member(session, creature.id):
        return [
            *_moved(session, grid, creature.id, walked, blocked),
            *_cell_effects(session, grid, creature.id, walked),
        ]
    _stop_hiding(session, creature.id)
    cost = _path_cost(walked)
    events = _member_moved(session, grid, creature.id, walked, cost, _spend(grid, creature.id, cost))
    if blocked is not None:
        events.append(_blocked_event(session, grid, creature.id, blocked))
    events.extend(_tactical_magic._entered(session, grid, creature.id, walked))
    events.extend(_release_concentration(session, creature.id, session.battle))
    return events


def _strike(session, grid: TacticalBattle, creature, near: list) -> list[Event]:
    """Strike one of the targets next to a confused combatant, picked with equal chance, and return the events."""
    from osrlib.crawl import _tactical_monsters
    from osrlib.crawl.battle import COMBAT_STREAM, _routine

    if isinstance(creature, MonsterInstance) and _routine(creature, None) is None:
        return []  # a first routine the session never rolls, such as a special attack the referee handles
    target = near[session.streams.get(COMBAT_STREAM).randbelow(len(near))]
    if _is_member(session, creature.id):
        return _member_blow(session, grid, creature, target)
    before = _tactical_monsters._unseen(session, grid)
    blows = _monster_blows(session, grid, creature, target, routine=None, swings=1, by_choice=False)
    if _is_member(session, target.id):
        return blows
    # The players see a blow between two of the monsters only when they see both.
    return _tactical_monsters._withheld(session, grid, blows, before, creature.id)


def _member_blow(session, grid: TacticalBattle, member, target) -> list[Event]:
    """A confused member's one melee attack on a creature next to them, a monster or a fellow member."""
    from osrlib.crawl.battle import (
        BattleDeclaration,
        _confused_member_blow,
        _gaze_stance_modifier,
        _group_runs,
        _note_fire,
        _release_concentration,
        _stop_hiding,
    )

    round_ = _round(grid)
    group = _group_of(session, target.id)
    declared = round_.declarations.get(member.id)
    stance = BattleDeclaration(
        character_id=member.id, action="hold", gaze_defense=None if declared is None else declared.gaze_defense
    )
    rear = _from_rear(grid, member.id, target.id)
    events = _face(session, grid, member.id, target.id)
    _stop_hiding(session, member.id)
    events.extend(_release_concentration(session, member.id, session.battle))
    context = AttackContext(
        distance_feet=_MELEE_FEET,
        situational_modifier=_gaze_stance_modifier(member, stance),
        defender_retreating=group is not None and _group_runs(session, group),
        defender_ally_ac_bonus=_ring_bonus(session, grid, target.id),
        behind_target=rear,
    )
    blow = _confused_member_blow(session, member, target, context)
    if group is not None:
        fire_damaged = set(round_.fire_damaged)
        _note_fire(blow, group, fire_damaged)
        round_.fire_damaged = sorted(fire_damaged)
    events.extend(blow)
    events.extend(_after_melee(session, grid, member.id, target.id, rear=rear))
    return events

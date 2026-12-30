"""What monsters and NPC adventurers do on the tactical grid beyond a walk and a blow.

A monster breathes, gazes, and curses here, and an NPC adventurer declares a spell before initiative, then casts it,
shoots, drinks a potion, or wakes a sleeping fellow on its turn. Each rule is the abstract battle's, with the grid's
squares, reach, and lines of sight where an abstract battle reads its ranks:

- A breath weapon is placed by the area code the members' magic uses (see `_breath_area`), aimed by the policy at the
  square that catches the most enemies it sees (see `_breath_aim`). When a monster breathes is the abstract battle's
  `ScriptedPolicy` rule, with the same draws on the monster-action stream.
- A petrifying gaze reaches the members on the squares next to the gazer, in its melee reach, at the start of the
  gazer's turn (see `_gaze_turn`).
- A curse, such as five sprites', is led by one of the group at a member in its line of sight, and the others that join
  it spend their turns (see `_curse`).
- An NPC adventurer's choices follow `NpcPartyPolicy`, measured on the grid (see `_npc_declarations` and `_npc_plan`).

Every event about a creature the party can't see goes to the referee alone, as a spell's area events are withheld
(see `_tactical_magic._withhold`).
"""

from typing import NamedTuple

from osrlib.core import tactical as _kernel
from osrlib.core.combat import incapacitated
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import Event, Visibility
from osrlib.core.items import magic_item_template
from osrlib.core.monsters import MonsterInstance
from osrlib.core.spells import TargetingMode
from osrlib.core.tactical import Square
from osrlib.crawl._tactical_battle import (
    _FAR,
    _MELEE_FEET,
    _able,
    _Aim,
    _engaged_with,
    _group_of,
    _is_member,
    _members_by_id,
    _on_hex,
    _present,
    _visible_enemies,
)
from osrlib.crawl._tactical_turns import _finish, _round
from osrlib.crawl.tactical import NpcCast, TacticalBattle

_CONE = "cone"
_LINE = "line"


class _Special(NamedTuple):
    """What a monster or an NPC adventurer does on its turn in place of the default walk and blow.

    `kind` is `"breath"`, `"cast"`, `"drink"`, `"shoot"`, `"hold"`, or `"confused"`. A breath has its `aim`, a shot its
    `target_id`, and a drink the potion's `item_id`. A `"confused"` creature acts by the *confusion* spell's behaviour
    table (see `_tactical_confusion._behave`), and that walk and blow are its whole turn.
    """

    kind: str
    target_id: str | None = None
    aim: Square | None = None
    item_id: str | None = None


# ---------------------------------------------------------------------- sight and sides


def _npc(creature) -> bool:
    """Whether a creature of the encounter is an NPC adventurer, a character, rather than a monster."""
    return getattr(creature, "definition", None) is not None


def _in_sight(grid: TacticalBattle, here: Square, there: Square) -> bool:
    return here == there or _kernel.has_line_of_sight(grid.battlefield, here, there)


def _enemies_in_sight(session, grid: TacticalBattle, combatant_id: str) -> dict[str, Square]:
    """The present enemies its side sees that the combatant has a line of sight to, in the order of `positions`."""
    present = _present(session, grid)
    here = present.get(combatant_id)
    if here is None:
        return {}
    return {
        enemy: square
        for enemy, square in _visible_enemies(session, grid, combatant_id, present).items()
        if _in_sight(grid, here, square)
    }


def _members_in_sight(session, grid: TacticalBattle, combatant_id: str) -> list:
    """The members in `_enemies_in_sight`, in marching order.

    An unnoticed hiding member is passed over while another can be picked, as the abstract battle's policies do (see
    `battle._passing_over_hidden`).
    """
    from osrlib.crawl.battle import _passing_over_hidden

    seen = _enemies_in_sight(session, grid, combatant_id)
    return _passing_over_hidden(session, [member for member in session.party.members if member.id in seen])


def _creatures_on(session, grid: TacticalBattle, squares, *, leaving_out: str | None = None) -> list:
    """The living creatures on `squares`: the members in marching order, then the monsters group by group."""
    covered = set(squares)
    present = _present(session, grid)
    found: list = [member for member in session.party.members if present.get(member.id) in covered]
    for group in session.encounter.groups:
        if group.fled:
            continue
        for monster_id in group.monster_ids:
            if monster_id != leaving_out and present.get(monster_id) in covered:
                found.append(session.combatant(monster_id))
    return found


def _withheld(
    session, grid: TacticalBattle, events: list[Event], before: frozenset[str], *actor_ids: str
) -> list[Event]:
    """Give the referee alone the events about a creature the party couldn't see before the action or can't see now.

    The actors are left out of the creatures unseen before, because an actor's attack shows it when it ends its
    invisibility. Every caster of a curse made together is an actor, so the players see each one's invisibility end.
    """
    from osrlib.crawl import _tactical_magic

    unseen = (before - set(actor_ids)) | _tactical_magic._unseen_now(session, grid)
    return _tactical_magic._withhold(events, unseen)


def _unseen(session, grid: TacticalBattle) -> frozenset[str]:
    from osrlib.crawl import _tactical_magic

    return _tactical_magic._unseen_now(session, grid)


# ---------------------------------------------------------------------- breath


def _breath_params(monster):
    """The params of the monster's breath weapon, or `None` for a monster with none, an NPC adventurer included."""
    if not isinstance(monster, MonsterInstance):
        return None
    ability = monster.template.ability("breath_weapon")
    return None if ability is None else ability.params


def _spittle(params) -> bool:
    """Whether the breath lands at a square, as the sea dragon's spittle does, rather than starting at the breather."""
    return str(params.get("shape", _CONE)) == "cloud" and "diameter_feet" in params


def _breath_area(grid: TacticalBattle, here: Square, params, aim: Square) -> tuple[Square, ...]:
    """The squares a breath aimed at `aim` covers.

    A cone, a line, and a cloud with a length start at the breather's square, point toward `aim`, and leave out the
    breather's own square, as a cone from a wand does. A cloud with a diameter, the sea dragon's spittle, is centred
    on `aim`. The kernel's `area_squares` places each, so a wall shields what lies behind it.

    An adventure's own monster can give a breath a shape or dimensions the kernel can't place, such as a line with no
    width, which the monster's checks accept because an abstract battle reads only a length. Such a breath covers no
    square on the grid, so the monster never uses it there.
    """
    shape = str(params.get("shape", _CONE))
    try:
        if _spittle(params):
            return _kernel.area_squares(grid.battlefield, "cloud", {"diameter_feet": params["diameter_feet"]}, aim)
        covered = _kernel.area_squares(grid.battlefield, shape, dict(params), here, aim)
    except ValueError:
        return ()
    return tuple(square for square in covered if square != here)


def _breath_caught(session, grid: TacticalBattle, monster, squares) -> list:
    """The creatures a breath on `squares` catches: the members, and the breather's own side under friendly fire.

    The ruleset's `aoe_friendly_fire` decides whether an area aimed at the other side catches a creature of the
    side that made it, with the sides reversed from a member's cast. The breather is never caught.
    """
    caught = _creatures_on(session, grid, squares, leaving_out=monster.id)
    if session.ruleset.aoe_friendly_fire:
        return caught
    return [creature for creature in caught if _is_member(session, creature.id)]


def _breath_aim(session, grid: TacticalBattle, monster, params) -> Square | None:
    """The square the breather aims an area breath at, or `None` when no aim catches an enemy it sees.

    The candidates are the squares of the members it sees and has a line of sight to, in marching order, and for a
    breath with a range, the sea dragon's 100', only those within it. The aim catches the most of those members. A
    tie goes to the aim that catches fewer of the breather's own side, and then to the member first in marching
    order. The choice takes no draw.
    """
    here = _present(session, grid).get(monster.id)
    if here is None:
        return None
    range_feet = params.get("range_feet")
    seen = _members_in_sight(session, grid, monster.id)
    present = _present(session, grid)
    seen_ids = {member.id for member in seen}
    best: tuple[tuple[int, int], Square] | None = None
    for member in seen:
        square = present[member.id]
        if range_feet is not None and _kernel.distance_feet(here, square) > int(range_feet):
            continue
        caught = _breath_caught(session, grid, monster, _breath_area(grid, here, params, square))
        hit = sum(1 for creature in caught if creature.id in seen_ids)
        friends = sum(1 for creature in caught if not _is_member(session, creature.id))
        key = (-hit, friends)
        if hit and (best is None or key < best[0]):
            best = (key, square)
    return None if best is None else best[1]


def _single_breath(params) -> bool:
    return str(params.get("targeting")) == "single"


def _breath_choice(session, grid: TacticalBattle, monster, stream) -> _Special | None:
    """Whether the monster breathes this turn, by the abstract battle's rule and draws, and where it aims.

    The breath has to reach someone first. A breath with one target, the hellhound's, needs a member the breather sees
    in its line of sight, at any distance. An area breath needs an aim that catches such a member (see `_breath_aim`).
    Then, as `ScriptedPolicy` decides it in an abstract battle, a breath on a chance in six rolls the chance, and a
    breath with uses a day is used at once when none is spent today, and after that with an even chance while uses
    remain. The rolls are on the monster-action stream, in that order, and a monster whose breath reaches nobody draws
    nothing.
    """
    from osrlib.crawl.battle import _breath_usable, _optional_whole_number_param

    params = _breath_params(monster)
    if params is None:
        return None
    here = _present(session, grid).get(monster.id)
    seen = _members_in_sight(session, grid, monster.id)
    if here is None or not seen:
        return None
    present = _present(session, grid)
    nearest = min(_kernel.distance_feet(here, present[member.id]) for member in seen)
    if _single_breath(params):
        aim = None
        if not _breath_usable(monster, 0):
            return None
    else:
        aim = _breath_aim(session, grid, monster, params)
        if aim is None or not _breath_usable(monster, nearest if _spittle(params) else 0):
            return None
    chance_in_six = _optional_whole_number_param(params, "per_round_chance_in_six")
    uses_per_day = _optional_whole_number_param(params, "uses_per_day")
    if chance_in_six is not None:
        if stream.randbelow(6) + 1 <= chance_in_six:
            return _Special("breath", aim=aim)
        return None
    if uses_per_day is not None:
        if monster.breath_uses_today == 0:
            return _Special("breath", aim=aim)
        if monster.breath_uses_today < uses_per_day and stream.randbelow(2) == 0:
            return _Special("breath", aim=aim)
    return None


def _breathe(session, grid: TacticalBattle, monster, plan: _Special) -> list[Event]:
    """Resolve a breath the monster chose: its targets where they stand now, their saves, and the breath's use.

    A breath with one target picks a member the breather sees in its line of sight, with equal chance on the
    monster-action stream, as the abstract battle's `_resolve_breath` picks one, and ends the member's hide. An area
    breath catches the creatures on the squares its aim covers now. A breath that finds nobody is spent on nothing, so
    it takes no use. The saves are on the combat stream, through the abstract battle's `_breathe_on`.
    """
    from osrlib.crawl._tactical_actions import _count_attack, _face
    from osrlib.crawl.battle import _breathe_on, _stop_hiding
    from osrlib.crawl.session import MONSTER_ACTION_STREAM

    params = _breath_params(monster)
    here = _present(session, grid).get(monster.id)
    if params is None or here is None:
        return []
    before = _unseen(session, grid)
    events: list[Event] = []
    if _single_breath(params):
        pool = _members_in_sight(session, grid, monster.id)
        if not pool:
            return []
        target = pool[session.streams.get(MONSTER_ACTION_STREAM).randbelow(len(pool))]
        _stop_hiding(session, target.id)
        events.extend(_face(session, grid, monster.id, target.id))
        targets = [target]
    else:
        if plan.aim is None:
            return []
        targets = _breath_caught(session, grid, monster, _breath_area(grid, here, params, plan.aim))
        if not targets:
            return []
    events.extend(_breathe_on(session, monster, targets))
    group = _group_of(session, monster.id)
    if group is not None:
        _count_attack(session, grid, group)
    return _withheld(session, grid, events, before, monster.id)


# ---------------------------------------------------------------------- gaze


def _mirrored(grid: TacticalBattle) -> frozenset[str]:
    """The members who declared that they fight by a mirror this round."""
    round_ = grid.round
    if round_ is None:
        return frozenset()
    return frozenset(
        member_id for member_id, declaration in round_.declarations.items() if declaration.gaze_defense == "mirror"
    )


def _gaze_turn(session, grid: TacticalBattle, monster_id: str) -> list[Event]:
    """Start a monster's turn with its breath count for the day and its petrifying gaze.

    The gaze reaches every living member on a square next to the gazer, in its melee reach, so a wall or a closed door
    between them keeps it off, and a diagonal past a wall's corner does too (see `adjacent`). A member who declared a
    mirror is passed by, and the abstract battle's `resolve_gaze` passes by a member averting their eyes, blind, or
    already helpless, and rolls a save versus paralysis on the combat stream for each of the others. A gazer that
    can't act, or whose group is running, doesn't gaze. In the monsters' free round after they surprised the party, a
    gazer whose surprise already met the party's eyes, the basilisk's, doesn't gaze again, as in an abstract battle.
    """
    from osrlib.core.monsters import _settle_breath
    from osrlib.crawl._tactical_actions import _fleeing
    from osrlib.crawl.battle import _gaze, _petrifying_gaze, _surprise_gaze

    monster = session.combatant(monster_id)
    if not isinstance(monster, MonsterInstance):
        return []
    _settle_breath(monster, session.clock.days)
    group = _group_of(session, monster_id)
    if incapacitated(monster) or _petrifying_gaze(monster) is None or group is None or _fleeing(session, group):
        return []
    round_ = _round(grid)
    if round_.free and session.encounter.party_surprised and _surprise_gaze(monster):
        return []
    present = _present(session, grid)
    here = present.get(monster_id)
    if here is None:
        return []
    mirrored = _mirrored(grid)
    engaged = [
        member
        for member in session.party.living_members()
        if member.id not in mirrored
        and (square := present.get(member.id)) is not None
        and _kernel.adjacent(grid.battlefield, here, square)
    ]
    if not engaged:
        return []
    before = _unseen(session, grid)
    return _withheld(session, grid, _gaze(session, monster, engaged), before, "")


def _open_averting(session, grid: TacticalBattle) -> None:
    """Give the members who declared `avert_eyes` the `averted_eyes` condition as the round opens."""
    from osrlib.core.effects import grant_condition

    round_ = _round(grid)
    members = _members_by_id(session)
    averting = []
    for member_id, declaration in round_.declarations.items():
        member = members.get(member_id)
        if declaration.gaze_defense == "avert_eyes" and member is not None:
            if grant_condition(member, Condition.AVERTED_EYES, None):
                averting.append(member_id)
    round_.averting = averting


def _end_averting(session, grid: TacticalBattle) -> None:
    """Take back the `averted_eyes` condition the round's declarations gave, as the round ends, with no event."""
    from osrlib.core.effects import remove_condition

    round_ = grid.round
    if round_ is None:
        return
    members = _members_by_id(session)
    for member_id in round_.averting:
        if member_id in members:
            remove_condition(members[member_id], Condition.AVERTED_EYES, None)


def _recover_weapons(session, *, party_holds: bool) -> None:
    """Return thrown weapons to those who hold the field, leaving the others at the site before any pursuit."""
    from osrlib.core.items import ItemInstance, validate_equip
    from osrlib.crawl import _hauling
    from osrlib.crawl.battle import _group_runs
    from osrlib.crawl.dungeon import DroppedItem, DropPile

    members = _members_by_id(session)
    left = DropPile()
    recovered = []
    for thrower_id, index, weapon in session.battle.thrown_weapons:
        thrower = members.get(thrower_id)
        recover = party_holds
        if thrower is None:
            thrower = session.npcs[thrower_id]
            group = _group_of(session, thrower_id)
            recover = group is not None and not group.fled and not _group_runs(session, group)
            # A slain NPC's equipment goes to the pile with the rest of the encounter's loot.
        if recover:
            recovered.append((thrower, index, weapon))
        elif isinstance(weapon, ItemInstance):
            session._define_dropped(weapon.template)
            left.items.append(DroppedItem(item_id=weapon.template.id, quantity=weapon.quantity))
        else:
            left.magic_items.append(weapon)
    if left.items or left.magic_items:
        _hauling._add_to_pile(session, left)
    # Undo removals in reverse order so the next attack with no weapon named picks the same one as before.
    for thrower, index, weapon in reversed(recovered):
        inventory = thrower.inventory
        wielded = inventory.wielded
        held = wielded[index] if index < len(wielded) else None
        if (
            isinstance(weapon, ItemInstance)
            and isinstance(held, ItemInstance)
            and held.template.id == weapon.template.id
        ):
            held.quantity += weapon.quantity
        elif validate_equip(thrower.definition, weapon, inventory):
            # A shield readied in the meantime may rule out a two-handed weapon.
            inventory.items.append(weapon)
        else:
            wielded.insert(index, weapon)


def _close_battle(session, *, party_holds: bool) -> None:
    """Close the session's battle, taking back first what an open tactical round granted, with no event.

    Every way a battle closes comes here: a victory, a defeat, the party's flight, each `EndEncounter` outcome, and an
    adventure that concludes mid-battle. A round that is open as the battle closes gave its `averted_eyes` conditions
    for that round alone, so the members don't keep them, and their penalties, after the battle.
    """
    battle = session.battle
    if battle is not None and battle.thrown_weapons:
        _recover_weapons(session, party_holds=party_holds)
    if battle is not None and battle.grid is not None:
        _end_averting(session, battle.grid)
        battle.grid.round = None
    session.battle = None


def _gaze_defense_rejections(session, declarations) -> list:
    """`battle.declaration.no_mirror` for each member who declares a mirror and carries none, as in abstract battles."""
    from osrlib.core.validation import Rejection
    from osrlib.crawl.battle import _MIRROR_ITEM_ID

    members = _members_by_id(session)
    found = []
    for declaration in declarations:
        member = members.get(declaration.character_id)
        if (
            member is not None
            and declaration.gaze_defense == "mirror"
            and member.inventory.carried_item(_MIRROR_ITEM_ID) is None
        ):
            found.append(Rejection(code="battle.declaration.no_mirror", params={"character": member.id}))
    return found


# ---------------------------------------------------------------------- curse


def _curser(monster) -> bool:
    """Whether the monster curses with its fellows, as a sprite does, and so never strikes a blow."""
    from osrlib.crawl.battle import _curse_ability

    return _curse_ability(monster) is not None


def _curse(session, grid: TacticalBattle, monster) -> list[Event]:
    """A curse the monster leads at a member, with as many of its group as the curse needs, or nothing.

    The SRD's Sprite page says "Five sprites can collectively curse a target (no attack roll; save versus spells)". On
    the grid the monster whose turn it is leads, when it can join a curse and enough others of its group on the field
    can join and haven't finished their turns, in the group's order (see `battle._curse_casters`). The target is a
    member the leader sees in its line of sight, at any distance, picked with equal chance on the monster-action
    stream, and the save and the referee's effect are the abstract battle's `_resolve_curse`. The others' turns end with
    the curse. With too few to join, or nobody in sight, nobody curses and nothing is drawn.
    """
    from osrlib.crawl._tactical_actions import _count_attack
    from osrlib.crawl.battle import _can_join_curse, _curse_casters, _resolve_curse, _stop_hiding
    from osrlib.crawl.session import MONSTER_ACTION_STREAM

    group = _group_of(session, monster.id)
    if group is None or not _can_join_curse(session, monster):
        return []
    present = _present(session, grid)
    round_ = _round(grid)
    away = {monster_id for monster_id in group.monster_ids if monster_id not in present}
    casters = _curse_casters(session, group, monster, {*round_.finished, *away})
    pool = _members_in_sight(session, grid, monster.id)
    if casters is None or not pool:
        return []
    target = pool[session.streams.get(MONSTER_ACTION_STREAM).randbelow(len(pool))]
    before = _unseen(session, grid)
    _stop_hiding(session, target.id)
    events = _resolve_curse(session, group, casters, target)
    _count_attack(session, grid, group)
    for caster in casters[1:]:
        events.extend(_finish(session, grid, caster.id, announce=True))
    return _withheld(session, grid, events, before, *(caster.id for caster in casters))


# ---------------------------------------------------------------------- NPC adventurers


def _apart(grid: TacticalBattle, present: dict[str, Square], a: str, b: str) -> int:
    """The distance between two combatants on the field for a spell or a shot.

    It's 0 on one square, 5' next to each other, and otherwise the kernel's distance along a line of sight, at least
    6', or too far without one.
    """
    here, there = present.get(a), present.get(b)
    if here is None or there is None:
        return _FAR
    if here == there:
        return 0
    if _kernel.adjacent(grid.battlefield, here, there):
        return _MELEE_FEET
    if not _kernel.has_line_of_sight(grid.battlefield, here, there):
        return _FAR
    return max(_kernel.distance_feet(here, there), _MELEE_FEET + 1)


def _area_usage(mode) -> bool:
    targeting = mode.targeting
    return targeting is not None and targeting.mode is TargetingMode.AREA


def _npc_area_squares(grid: TacticalBattle, here: Square, mode, cast: NpcCast) -> tuple[tuple[Square, ...], int]:
    """The squares an NPC's area spell covers and the distance its range is checked against, as a member's would be.

    An area the page centres on the caster covers the squares around it, at 0'. A cone starts at the caster and leaves
    out its square, at 0'. A line goes off at the aim and runs toward `toward`. Any other shape is centred on the aim.

    An aim that isn't a square of the field nobody can enter covers nothing and is out of range, so the cast fizzles,
    and so does any aim the kernel refuses to place an area at, such as a cone aimed at the caster's own square. The
    call never raises for an aim, as a member's placement doesn't.
    """
    try:
        return _npc_area_placed(grid, here, mode, cast)
    except ValueError:
        return (), _FAR


def _npc_area_placed(grid: TacticalBattle, here: Square, mode, cast: NpcCast) -> tuple[tuple[Square, ...], int]:
    from osrlib.core._params import _flag_param
    from osrlib.crawl._tactical_magic import _cell_block

    battlefield = grid.battlefield
    if cast.aim is not None and (not battlefield.in_bounds(cast.aim) or cast.aim in set(battlefield.blocked)):
        return (), _FAR
    targeting = mode.targeting
    shape, dimensions = str(targeting.shape), dict(targeting.dimensions)
    params = mode.effect.params if mode.effect is not None else {}
    if _flag_param(params, "includes_caster"):
        return _kernel.area_squares(grid.battlefield, shape, dimensions, here), 0
    if cast.aim is None:
        return (), 0
    if shape == _CONE:
        covered = _kernel.area_squares(grid.battlefield, shape, dimensions, here, cast.aim)
        return tuple(square for square in covered if square != here), 0
    distance = _kernel.distance_feet(here, cast.aim) if cast.aim != here else 0
    if shape == _LINE:
        toward = cast.toward if cast.toward is not None and cast.toward != cast.aim else None
        if toward is None:
            return (), distance
        return _kernel.area_squares(grid.battlefield, shape, dimensions, cast.aim, toward), distance
    block = _cell_block(grid, shape, dimensions, cast.aim)
    if block is not None:
        return block, distance
    return _kernel.area_squares(grid.battlefield, shape, dimensions, cast.aim), distance


def _npc_scope(session, grid: TacticalBattle, npc, creatures: list, mode) -> list:
    """The creatures an NPC's area covers that its page's scope names, with the sides reversed from a member's cast.

    The NPC's side is the encounter's monsters and NPCs, and the other side the party. Under the ruleset's
    `aoe_friendly_fire`, an area whose page names every creature covers them all, and otherwise it covers only the
    other side when it doesn't help, and only the NPC's side when it does.
    """
    from osrlib.core._params import _flag_param
    from osrlib.crawl._tactical_magic import _helps
    from osrlib.crawl.battle import _area_scope

    scope = _area_scope(mode)
    helps = _helps(mode)
    friendly = session.ruleset.aoe_friendly_fire
    params = mode.effect.params if mode.effect is not None else {}
    if scope == "allies" or (scope == "all" and not friendly and helps):
        present = _present(session, grid)
        return [
            creature
            for creature in creatures
            if not _is_member(session, creature.id)
            and not (_flag_param(params, "excludes_in_melee") and _engaged_with(session, grid, creature.id, present))
        ]
    if scope == "enemies" or (scope == "all" and not friendly):
        return [creature for creature in creatures if _is_member(session, creature.id)]
    return creatures


def _npc_targets(session, grid: TacticalBattle, npc, mode, cast: NpcCast) -> tuple[list, int]:
    """The targets an NPC's declared cast takes on the grid, and the distance its range is checked against.

    An area takes the creatures on its squares that its scope names (see `_npc_scope`). A spell with one target is
    measured to that creature (see `_apart`), and *magic missile*'s missiles all go to it, as in an abstract battle.
    """
    from osrlib.crawl.battle import _npc_missiles

    present = _present(session, grid)
    if _area_usage(mode):
        here = present.get(npc.id)
        if here is None:
            return [], _FAR
        squares, distance = _npc_area_squares(grid, here, mode, cast)
        return _npc_scope(session, grid, npc, _creatures_on(session, grid, squares), mode), distance
    if cast.target_id is None:
        return [], 0
    target = session.registry().get(cast.target_id)
    if target is None:
        return [], _FAR
    distance = _apart(grid, present, npc.id, cast.target_id)
    return [target] * _npc_missiles(mode, npc.level), distance


def _hex_silence(session) -> bool:
    """Whether a stationary *silence* lies on the site of a battle on a hex, where no NPC can cast either."""
    from osrlib.crawl._spells import _in_stationary_silence

    return _on_hex(session) and _in_stationary_silence(session)


def _npc_cast_refused(session, grid: TacticalBattle, npc, spell, mode, cast: NpcCast) -> bool:
    """Whether the rules refuse the NPC's cast now, by its target's checks and `validate_cast`, measured on the grid."""
    from osrlib.core.spells import caster_profile, validate_cast
    from osrlib.crawl._spells import _cast_context
    from osrlib.crawl.battle import _npc_target_rejection

    if _hex_silence(session):
        return True
    target = session.registry().get(cast.target_id) if cast.target_id is not None else None
    if cast.target_id is not None and target is None:
        return True
    if _npc_target_rejection(session, npc, target) is not None:
        return True
    targets, distance = _npc_targets(session, grid, npc, mode, cast)
    if distance >= _FAR:
        return True
    if _area_usage(mode) and not any(_is_member(session, creature.id) for creature in targets):
        return True
    return bool(
        validate_cast(
            npc,
            spell,
            mode.key,
            profile=caster_profile(npc.definition),
            targets=targets,
            context=_cast_context(session, targets, in_combat=True, distance_feet=distance),
            ledger=session.ledger,
        )
    )


def _npc_cure(session, grid: TacticalBattle, npc, living: list) -> NpcCast | None:
    """The cure an NPC casts this round, as `NpcPartyPolicy`'s first rule picks it, measured on the grid.

    The NPC heals the most wounded NPC of its group below half its hit points that it can reach with the cure: itself,
    or one on a square next to it, since a cure is cast by touch. Of two with the same ratio of hit points, it heals
    the one first in the group's order. The choice takes no draw.
    """
    from osrlib.crawl.battle import _npc_cure_spell

    cure = _npc_cure_spell(npc, session._all_spells)
    if cure is None:
        return None
    spell, mode_key = cure
    mode = spell.mode(mode_key)
    wounded = [other for other in living if other.current_hp * 2 < other.max_hp]
    for other in sorted(wounded, key=lambda creature: creature.current_hp / creature.max_hp):
        cast = NpcCast(spell_id=spell.id, spell_mode=mode_key, target_id=other.id)
        if not _npc_cast_refused(session, grid, npc, spell, mode, cast):
            return cast
    return None


def _npc_offense(session, grid: TacticalBattle, npc, stream) -> NpcCast | None:
    """The attack spell an NPC casts this round, as `NpcPartyPolicy`'s third rule picks it, measured on the grid.

    The spell is the NPC's highest-level memorized spell that deals damage, ties by id. An area spell is aimed at the
    square of a member the NPC sees in its line of sight and in the spell's range, the one whose area catches the
    most members the NPC sees, then the fewest of the NPC's side, then the member first in marching order. A line
    goes off at that square and runs on away from the NPC. A spell with one target is cast at a member the NPC sees in
    its line of sight whom the rules let it name, picked with equal chance on the monster-action stream. When no aim
    or target works, the NPC casts nothing.
    """
    from osrlib.crawl.battle import _npc_offensive_spell

    offense = _npc_offensive_spell(npc, session._all_spells)
    if offense is None:
        return None
    spell, mode_key = offense
    mode = spell.mode(mode_key)
    present = _present(session, grid)
    here = present.get(npc.id)
    seen = _members_in_sight(session, grid, npc.id)
    if here is None or not seen:
        return None
    if _area_usage(mode):
        seen_ids = {member.id for member in seen}
        best: tuple[tuple[int, int], NpcCast] | None = None
        for member in seen:
            square = present[member.id]
            toward = None
            if mode.targeting is not None and str(mode.targeting.shape) == _LINE:
                toward = (2 * square[0] - here[0], 2 * square[1] - here[1]) if square != here else None
            cast = NpcCast(spell_id=spell.id, spell_mode=mode_key, aim=square, toward=toward)
            if _npc_cast_refused(session, grid, npc, spell, mode, cast):
                continue
            caught, _ = _npc_targets(session, grid, npc, mode, cast)
            hit = sum(1 for creature in caught if creature.id in seen_ids)
            friends = sum(1 for creature in caught if not _is_member(session, creature.id))
            key = (-hit, friends)
            if best is None or key < best[0]:
                best = (key, cast)
        return None if best is None else best[1]
    candidates = [
        cast
        for member in seen
        if not _npc_cast_refused(
            session,
            grid,
            npc,
            spell,
            mode,
            cast := NpcCast(spell_id=spell.id, spell_mode=mode_key, target_id=member.id),
        )
    ]
    if not candidates:
        return None
    return candidates[stream.randbelow(len(candidates))]


def _npc_declarations(session, grid: TacticalBattle, held: bool) -> tuple[dict[str, NpcCast], list[Event]]:
    """The spells the NPC adventurers declare as a round opens, and the events that post them.

    Each NPC on the field that can act, isn't confused, and whose band isn't running declares a cure or an attack
    spell, as `NpcPartyPolicy` picks one (see `_npc_cure` and `_npc_offense`), before initiative, as a member does.
    The policy's order holds across the band: every cure is chosen first, then an NPC below half its hit points with a
    healing potion declares nothing when no band-mate cures, because it drinks on its turn, and the rest may declare an
    attack spell. A band the party's surprise holds declares nothing. Each cast is posted by a
    [`SpellDeclaredEvent`][osrlib.crawl.events.SpellDeclaredEvent], which goes to the referee alone when the party
    can't see the caster.
    """
    from osrlib.crawl._tactical_actions import _fleeing
    from osrlib.crawl.battle import _by_table, _living_monsters
    from osrlib.crawl.events import SpellDeclaredEvent
    from osrlib.crawl.session import MONSTER_ACTION_STREAM

    casts: dict[str, NpcCast] = {}
    events: list[Event] = []
    if held:
        return casts, events
    stream = session.streams.get(MONSTER_ACTION_STREAM)
    present = _present(session, grid)
    unseen = _unseen(session, grid)
    for group in session.encounter.groups:
        if group.fled or _fleeing(session, group):
            continue
        living = [creature for creature in _living_monsters(session, group) if _npc(creature)]
        able = [npc for npc in living if npc.id in present and _able(session, npc.id) and not _by_table(session, npc)]
        chosen: dict[str, NpcCast] = {}
        for npc in able:
            cure = _npc_cure(session, grid, npc, [other for other in living if other.id in present])
            if cure is not None:
                chosen[npc.id] = cure
        curing = bool(chosen)
        for npc in able:
            if npc.id in chosen or (not curing and _npc_drinks(npc)):
                continue  # a cure comes first, then a potion, and only then an attack spell
            offense = _npc_offense(session, grid, npc, stream)
            if offense is not None:
                chosen[npc.id] = offense
        for npc in able:
            cast = chosen.get(npc.id)
            if cast is None:
                continue
            casts[npc.id] = cast
            visibility = Visibility.REFEREE if npc.id in unseen else Visibility.PLAYER
            events.append(SpellDeclaredEvent(caster_id=npc.id, spell_id=cast.spell_id, visibility=visibility))
    return casts, events


def _npc_drinks(npc) -> bool:
    """Whether an NPC is below half its hit points and carries a healing potion, so it drinks if nobody cures."""
    from osrlib.crawl.battle import _npc_healing_potion

    return npc.current_hp * 2 < npc.max_hp and _npc_healing_potion(npc) is not None


def _npc_shot(session, grid: TacticalBattle, npc, stream) -> _Special | None:
    """An NPC's shot, as `NpcPartyPolicy`'s fourth rule picks it, or `None`.

    An NPC with no enemy next to it shoots at a member it sees in its line of sight within the long range of a missile
    weapon it wields with something to fire, picked with equal chance on the monster-action stream.
    """
    from osrlib.crawl.battle import _npc_wielded

    present = _present(session, grid)
    if _engaged_with(session, grid, npc.id, present):
        return None
    in_range = [
        member
        for member in _members_in_sight(session, grid, npc.id)
        if _npc_wielded(npc, missile=True, distance_feet=_apart(grid, present, npc.id, member.id), session=session)
        is not None
    ]
    if not in_range:
        return None
    target = in_range[stream.randbelow(len(in_range))]
    return _Special("shoot", target_id=target.id)


def _npc_plan(session, grid: TacticalBattle, npc, stream) -> _Special | None:
    """What an NPC adventurer does on its turn in place of the default walk and blow, or `None` for those.

    In `NpcPartyPolicy`'s order: an NPC that declared a cast casts it, or does nothing when it was disrupted, and
    doesn't move either way. An NPC below half its hit points in a band where nobody declared a cure drinks a healing
    potion it carries. An NPC with a shot takes it (see `_npc_shot`). Otherwise it walks and strikes as a monster
    does, and wakes a sleeping fellow next to it when it has nobody to strike (see `_npc_wake`).
    """
    from osrlib.crawl.battle import _npc_healing_potion

    round_ = _round(grid)
    if npc.id in round_.npc_casts:
        return _Special("hold") if npc.id in round_.disrupted else _Special("cast")
    group = _group_of(session, npc.id)
    if npc.current_hp * 2 < npc.max_hp and group is not None:
        curing = any(_heals(session, round_.npc_casts.get(other)) for other in group.monster_ids)
        potion = _npc_healing_potion(npc)
        if potion is not None and not curing:
            return _Special("drink", item_id=potion.instance_id)
    return _npc_shot(session, grid, npc, stream)


def _held_for_cure(session, grid: TacticalBattle, npc_id: str) -> bool:
    """Whether a band-mate's declared cure is still to come at this NPC, so it holds its square.

    The cure is cast by touch, and the target stands next to the caster when the cure is declared, so the target
    stays put that round, as the caster does, and the touch still reaches it on the caster's turn. The hold lasts
    only while the cure can still come: the caster is on the field, can act, isn't confused, its band isn't running,
    its turn isn't over, its cast wasn't disrupted, and it still holds the spell.
    """
    from osrlib.crawl._tactical_actions import _fleeing
    from osrlib.crawl.battle import _by_table

    round_ = _round(grid)
    present = _present(session, grid)
    for caster_id, cast in round_.npc_casts.items():
        if caster_id == npc_id or cast.target_id != npc_id or not _heals(session, cast):
            continue
        if caster_id in round_.disrupted or caster_id in round_.finished or caster_id not in present:
            continue
        caster = session.combatant(caster_id)
        group = _group_of(session, caster_id)
        if caster is None or group is None or not _able(session, caster_id) or _by_table(session, caster):
            continue
        if _fleeing(session, group) or not any(
            copy.spell_id == cast.spell_id and not copy.reversed for copy in caster.memorized_spells
        ):
            continue
        return True
    return False


def _heals(session, cast: NpcCast | None) -> bool:
    """Whether a declared cast is a cure."""
    if cast is None:
        return False
    mode = session._all_spells.get(cast.spell_id).mode(cast.spell_mode)
    return mode.effect is not None and mode.effect.kind == "heal"


def _npc_cast(session, grid: TacticalBattle, npc) -> list[Event]:
    """Resolve an NPC's declared cast on its turn through the abstract battle's `_resolve_npc_cast`, placed on the grid.

    The targets and the distance are found again where everyone stands now, so a cast whose target moved out of range
    or out of sight fizzles, losing the memorized copy, as a member's does. So does one that a *silence* has reached
    since the NPC declared it.
    """
    from osrlib.core.spells import disrupt_casting
    from osrlib.crawl.battle import MonsterAction, _fizzle_event, _npc_cast_ready, _resolve_npc_cast

    round_ = _round(grid)
    cast = round_.npc_casts.get(npc.id)
    group = _group_of(session, npc.id)
    if cast is None or group is None:
        return []
    action = MonsterAction(
        monster_id=npc.id, kind="npc_cast", target_id=cast.target_id, spell_id=cast.spell_id, spell_mode=cast.spell_mode
    )
    ready = _npc_cast_ready(session, npc, action, group)
    if ready is None:
        return []
    before = _unseen(session, grid)
    if _hex_silence(session):
        spell_id = ready.spell.id
        disrupt_casting(npc, spell_id, reversed=False)
        fizzled = _fizzle_event(npc.id, spell_id, reversed=False, reason="magic.cast.silenced_area")
        return _withheld(session, grid, [fizzled], before, npc.id)
    targets, distance = _npc_targets(session, grid, npc, ready.mode, cast)
    events = _resolve_npc_cast(session, npc, group, ready, set(), placed=(targets, distance))
    return _withheld(session, grid, events, before, npc.id)


def _npc_shoot(session, grid: TacticalBattle, npc, plan: _Special) -> list[Event]:
    """Resolve an NPC's shot, twice under *haste*, at the member it picked, while the member is still in its sight."""
    from osrlib.crawl._tactical_actions import _count_attack, _face, _retreating, _ring_bonus
    from osrlib.crawl.battle import (
        _end_attacker_invisibility,
        _haste_swings,
        _npc_wielded,
        _resolve_npc_attack,
        _stop_hiding,
    )

    group = _group_of(session, npc.id)
    target = _members_by_id(session).get(plan.target_id or "")
    if group is None or target is None:
        return []
    before = _unseen(session, grid)
    events: list[Event] = []
    for swing in range(_haste_swings(session, npc)):
        present = _present(session, grid)
        distance = _apart(grid, present, npc.id, target.id)
        visible = target.id in _enemies_in_sight(session, grid, npc.id)
        if not visible or distance <= _MELEE_FEET or distance >= _FAR:
            break
        if _npc_wielded(npc, missile=True, distance_feet=distance, session=session) is None:
            break
        if not swing:
            events.extend(_face(session, grid, npc.id, target.id))
            _count_attack(session, grid, group)
        _stop_hiding(session, target.id)
        events.extend(
            _resolve_npc_attack(
                session,
                npc,
                target,
                group,
                missile=True,
                retreating=_retreating(grid, target.id),
                ally_ac_bonus=_ring_bonus(session, grid, target.id),
                distance_feet=distance,
            )
        )
    events.extend(_end_attacker_invisibility(session, npc, events))
    return _withheld(session, grid, events, before, npc.id)


def _npc_wake(session, grid: TacticalBattle, npc) -> list[Event]:
    """Wake the first sleeping NPC of the band on a square next to this one, as `NpcPartyPolicy`'s sixth rule does.

    It's an NPC's action when it has nobody to strike. The sleeper is the first in the band's order whom a *sleep*
    spell put to sleep, and the waking takes no draw. The event is the referee's, as in an abstract battle.
    """
    from osrlib.crawl import _waking
    from osrlib.crawl.battle import _living_monsters

    group = _group_of(session, npc.id)
    present = _present(session, grid)
    here = present.get(npc.id)
    if group is None or here is None:
        return []
    for other in _living_monsters(session, group):
        square = grid.positions.get(other.id)
        if other.id == npc.id or square is None or _waking._sleeper_rejection(session, other) is not None:
            continue
        if _kernel.adjacent(grid.battlefield, here, square.square):
            return _waking._wake(session, npc, other, visibility=Visibility.REFEREE)
    return []


def _npc_back_stab(session, grid: TacticalBattle, npc, target_id: str) -> bool:
    """Whether an NPC thief's blow at a member is a back-stab by the grid's engaged-foe route.

    The NPC has the class's back-stab ability, the ruleset's `back_stab_engaged_foe` is on, the NPC stands in the
    member's rear arc, and another combatant has struck the member in melee since the member's turn started, as a
    member thief's back-stab on the grid needs.
    """
    from osrlib.crawl._tactical_actions import _from_rear

    definition = getattr(npc, "definition", None)
    if definition is None or not any(ability.tag == "back_stab" for ability in definition.abilities):
        return False
    if not session.ruleset.back_stab_engaged_foe or not _from_rear(grid, npc.id, target_id):
        return False
    return any(other != npc.id for other in grid.struck_at.get(target_id, []))


def _npc_drink(session, grid: TacticalBattle, npc, plan: _Special) -> list[Event]:
    """The NPC drinks the healing potion it picked, through the abstract battle's `_use_potion`."""
    from osrlib.crawl import _magic_items

    potion = npc.inventory.magic_item(plan.item_id or "")
    if potion is None:
        return []
    before = _unseen(session, grid)
    events = _magic_items._use_potion(session, npc, npc, potion, magic_item_template(potion))
    return _withheld(session, grid, events, before, "")


# ---------------------------------------------------------------------- the turn


def _plan(session, grid: TacticalBattle, monster_id: str) -> _Special | None:
    """What the monster or NPC does this turn in place of the default walk and blow, or `None` for those.

    A creature whose group is running, or that can't act, has no such plan. An NPC follows `_npc_plan`. A monster with
    a breath weapon breathes when `_breath_choice` says so. The plan is made at the start of the creature's move, and
    a creature with a plan stays where it stands. A confused creature that didn't make the round's save has the
    `"confused"` plan, unless its group is running, because a creature that flees harms nobody.
    """
    from osrlib.crawl._tactical_actions import _fleeing
    from osrlib.crawl.battle import _by_table
    from osrlib.crawl.session import MONSTER_ACTION_STREAM

    creature = session.combatant(monster_id)
    group = _group_of(session, monster_id)
    if creature is None or group is None or _fleeing(session, group) or incapacitated(creature):
        return None
    if _by_table(session, creature):
        return _Special("confused")
    stream = session.streams.get(MONSTER_ACTION_STREAM)
    if _npc(creature):
        return _npc_plan(session, grid, creature, stream)
    return _breath_choice(session, grid, creature, stream)


def _carry_out(session, grid: TacticalBattle, monster_id: str, plan: _Special) -> list[Event]:
    """Resolve the plan `_plan` made for the creature's turn."""
    from osrlib.crawl import _tactical_confusion

    creature = session.combatant(monster_id)
    if creature is None or incapacitated(creature) or monster_id not in _present(session, grid):
        return []
    if plan.kind == "breath":
        return _breathe(session, grid, creature, plan)
    if plan.kind == "cast":
        return _npc_cast(session, grid, creature)
    if plan.kind == "shoot":
        return _npc_shoot(session, grid, creature, plan)
    if plan.kind == "drink":
        return _npc_drink(session, grid, creature, plan)
    if plan.kind == "confused":
        return _tactical_confusion._behave(session, grid, monster_id)
    return []


# ---------------------------------------------------------------------- bodies


class _BodyAim(_Aim):
    """The grid's geometry for a blow at a fallen creature's body: `_Aim`, measured to the square the body lies on."""

    def __init__(self, session, grid: TacticalBattle, focus_id: str) -> None:
        super().__init__(session, grid, focus_id)
        where = grid.positions.get(focus_id)
        if where is not None:
            self._present = {**self._present, focus_id: where.square}


def _bodies(session, grid: TacticalBattle) -> dict[str, Square]:
    """The squares of the fallen creatures of the encounter's groups on the field, keyed by id, in `positions` order.

    A creature that falls keeps its square in `positions`, so its body lies where it fell. A body fills no square: it
    stops nobody's move or sight, because only present creatures do (see `_present`). The bodies of a group that fled
    aren't listed. The party sees every body listed here, in the light or not, as it sees every monster on the field
    that isn't invisible (see `_tactical_battle._seen_monsters`), and a body is never invisible. Line of sight limits
    only what a member can do to a body, through the reach checks of an attack or a magic action.
    """
    found: dict[str, Square] = {}
    for combatant_id, where in grid.positions.items():
        group = _group_of(session, combatant_id)
        if group is None or group.fled:
            continue
        creature = session.combatant(combatant_id)
        if creature is not None and has_condition(creature, Condition.DEAD):
            found[combatant_id] = where.square
    return found


def _body_target(session, grid: TacticalBattle, target_id: str):
    """The fallen creature with this id and its group when its body lies on the field (see `_bodies`), else `None`."""
    group = _group_of(session, target_id)
    if group is None or target_id not in _bodies(session, grid):
        return None
    return session.combatant(target_id), group


def _fallen(session, grid: TacticalBattle) -> frozenset[str]:
    """The ids of the combatants on the field who are dead now, members and monsters, their bodies on their squares."""
    members = _members_by_id(session)
    return frozenset(
        combatant_id
        for combatant_id in grid.positions
        if (creature := members.get(combatant_id) or session.combatant(combatant_id)) is not None
        and has_condition(creature, Condition.DEAD)
    )


def _stand_risen(session, grid: TacticalBattle, fallen_before: frozenset[str]) -> list[Event]:
    """Stand each creature that got up since `fallen_before` on a free square, and return the events of any move.

    `GameSession.execute` calls this after every accepted command in a tactical battle, with the creatures that lay
    dead before the command, so a creature is placed however it came back to life: a troll that regenerates as a
    round ends or as a referee advances the clock, or a member raised by *raise dead*. A member or a monster may stand
    on its body by then. Each creature that got up is placed in the order of the battle's positions. It keeps its
    square when nobody else stands there, leaving out the creatures that got up and come later in that order. Otherwise
    it stands on the nearest free square it could walk to from its body, the squares the field's walls and doors let it
    reach, ignoring who stands in the way. A tie goes to the square with the smaller `y`, then `x`. When no free square
    can be walked to, it takes the nearest free square of the field in a straight line, with the same tie order. A
    [`CombatantPlacedEvent`][osrlib.crawl.events.CombatantPlacedEvent] reports a move. When the field has no free
    square at all, the creature leaves the field with no event and waits off it, as a combatant that didn't fit as
    the battle opened does, and it comes on by the rule that brings waiting combatants on (see
    `TacticalBattle.waiting`). The call takes no draw.
    """
    from osrlib.crawl._tactical_battle import _naming, _nearest_free_square, _remember, _visibility
    from osrlib.crawl.events import CombatantPlacedEvent
    from osrlib.crawl.tactical import CombatantSquare

    present = _present(session, grid)
    pending = [
        combatant_id for combatant_id in grid.positions if combatant_id in fallen_before and combatant_id in present
    ]
    if not pending:
        return []
    events: list[Event] = []
    for combatant_id in list(pending):
        pending.remove(combatant_id)
        present = _present(session, grid)
        where = grid.positions[combatant_id]
        taken = {square for other, square in present.items() if other != combatant_id and other not in pending}
        if where.square not in taken:
            continue
        square = _nearest_free_square(grid.battlefield, where.square, taken)
        if square is None:
            grid.positions = {other: place for other, place in grid.positions.items() if other != combatant_id}
            grid.waiting = [*grid.waiting, combatant_id]
            continue
        grid.positions = {**grid.positions, combatant_id: CombatantSquare(square=square, facing=where.facing)}
        if _is_member(session, combatant_id):
            _remember(session, grid, [square])
        events.append(
            CombatantPlacedEvent(
                combatant_id=combatant_id,
                square=square,
                facing=where.facing.value,
                visibility=_visibility(session, grid, combatant_id),
                **_naming(session, combatant_id),
            )
        )
    return events

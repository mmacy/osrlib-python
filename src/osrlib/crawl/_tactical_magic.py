"""Magic and items in a tactical battle: declared casts, disruption, the grid's targeting, and the magic actions.

[`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction] sends a cast, a turning, an item's use, a hand-over,
or a wake here. Each builds the [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] an abstract battle
would judge, and judges and resolves it with the abstract battle's own checks and resolvers, `_validate_declaration` and
`_member_magic` among them, against `_Cast`, the grid's geometry for one magic action. Those rules ask that
geometry for a spell's targets, a device's area, a turning's reach, and a stationary *silence*, so every measure is the
grid's while every rule is the abstract battle's.

The rules the grid adds are here too: a declared caster's spell, its disruption by a hit or a failed saving throw before
the cast, the aim of an area, and a 10-foot cell's effects on the squares it covers. Every draw is on the stream an
abstract battle uses for the same thing: a cast's on the magic and effects streams, a thrown flask's attack and a
staff's strike on the combat stream, and a burning-oil pool's damage on the exploration stream, as when the party walks
into it.
"""

from typing import Any, Literal

from osrlib.core import tactical as _kernel
from osrlib.core._params import _flag_param
from osrlib.core.combat import TargetingMode
from osrlib.core.effects import Condition, has_condition
from osrlib.core.events import Event
from osrlib.core.items import MagicItemCategory, WeaponQuality, magic_item_template
from osrlib.core.tactical import Square
from osrlib.core.validation import Rejection
from osrlib.crawl._tactical_actions import (
    _advance_phase,
    _after_melee,
    _face,
    _from_rear,
    _phase_rejection,
    _seen_target,
)
from osrlib.crawl._tactical_battle import (
    _FAR,
    _MELEE_FEET,
    _engaged_with,
    _GridGeometry,
    _group_of,
    _is_member,
    _members_by_id,
    _present,
    _seen_monsters,
)
from osrlib.crawl._tactical_turns import _round
from osrlib.crawl.commands import BattleDeclaration, TacticalAction, TacticalDeclaration
from osrlib.crawl.tactical import TacticalBattle

_LINE = "line"
"""The shape of an area that goes off at a point and runs toward a second square, such as *lightning bolt*'s."""

_CONE = "cone"
"""The shape of an area that starts at its user's square and points toward the aim, such as a wand of cold's."""

_CELL_FEET = 10
"""The side of a dungeon cell. A cube or a square this wide, such as *web*'s, covers the four squares of one cell."""


# ---------------------------------------------------------------------- the grid's geometry for one magic action


class _Cast(_GridGeometry):
    """The grid's geometry for one magic action: distances, reach, the aim of an area, and its targets.

    `focus` is the creature a single-target use is aimed at. Every distance to a group is then the distance to that
    creature: 5' from a square next to it, in melee reach, and otherwise the kernel's distance in feet along a line of
    sight, at least 6', or too far for anything without one. Two members are 5' apart when they stand next to each
    other, so a hand-over, a wake, a potion given to drink, and a touch reach exactly the eight squares around the
    member. `aim` and `toward` place an area (see `TacticalAction.aim`).
    """

    def __init__(
        self,
        session,
        grid: TacticalBattle,
        *,
        focus: str | None = None,
        aim: Square | None = None,
        toward: Square | None = None,
    ) -> None:
        super().__init__(session, grid)
        self.focus = focus
        self.aim = aim
        self.toward = toward

    def _apart(self, a: str, b: str) -> int:
        here, there = self._present.get(a), self._present.get(b)
        if here is None or there is None:
            here = here or _square(self._grid, a)
            there = there or _square(self._grid, b)
        if here is None or there is None:
            return _FAR
        if here == there:
            return 0
        if _kernel.adjacent(self._grid.battlefield, here, there):
            return _MELEE_FEET
        if not _kernel.has_line_of_sight(self._grid.battlefield, here, there):
            return _FAR
        return max(_kernel.distance_feet(here, there), _MELEE_FEET + 1)

    def distance(self, member_id: str, group) -> int:
        if self.focus is None:
            return super().distance(member_id, group)
        return self._apart(member_id, self.focus)

    def between(self, member_id: str, other_id: str) -> int:
        return self._apart(member_id, other_id)

    def in_front_rank(self, member_id: str, group) -> bool:
        if self.focus is None:
            return super().in_front_rank(member_id, group)
        return self.distance(member_id, group) == _MELEE_FEET


def _square(grid: TacticalBattle, combatant_id: str) -> Square | None:
    """The square a combatant stands or lies on, a body's included, or `None` off the field."""
    where = grid.positions.get(combatant_id)
    return where.square if where is not None else None


def _in_sight(grid: TacticalBattle, here: Square, there: Square) -> bool:
    return here == there or _kernel.has_line_of_sight(grid.battlefield, here, there)


# ---------------------------------------------------------------------- targets


def _target_rejection(
    session,
    grid: TacticalBattle,
    caster_id: str,
    target_ref: str,
    *,
    revives: bool = False,
    damaging: bool = False,
) -> Rejection | None:
    """Why a magic action can't name this id in `targets` on the grid, or `None` if the abstract battle's checks decide.

    A member has to be living and on the field, and in the caster's line of sight unless it's the caster. A dead
    member's body on the field is a target only of a usage that `revives` a dead character (see `_revives`), whose
    resolution then decides whether this one comes back, as in an abstract battle. For any other usage a dead member
    gets `tactical.target.unknown` (#739). Any other id that
    isn't a `cell:` or `door:` reference has to name a living monster on the field that the party sees. A usage that's
    `damaging` can also name a fallen creature's body that the view lists (see `_tactical_monsters._bodies`), as it
    names a fallen creature in an abstract battle. Any other id gets `tactical.target.unknown`, the code an id that
    names nothing gets, so the refusal never tells an unseen creature from no creature. A seen monster or a body out of
    the caster's line of sight gets `tactical.action.out_of_sight`. A reference is the abstract battle's to judge.
    """
    from osrlib.crawl import _tactical_monsters

    params: dict[str, int | str | tuple[int | str, ...]] = {"character": caster_id, "target": target_ref}
    here = _square(grid, caster_id)
    if _is_member(session, target_ref):
        there = _square(grid, target_ref)
        if there is None or (target_ref not in _present(session, grid) and not revives):
            return Rejection(code="tactical.target.unknown", params=params)
    elif target_ref.startswith(("cell:", "door:")):
        return None
    elif target_ref in _seen_monsters(session, grid):
        there = _present(session, grid)[target_ref]
    elif damaging and target_ref in (bodies := _tactical_monsters._bodies(session, grid)):
        there = bodies[target_ref]
    else:
        return Rejection(code="tactical.target.unknown", params=params)
    if here is None or not _in_sight(grid, here, there):
        return Rejection(code="tactical.action.out_of_sight", params=params)
    return None


def _revives(mode) -> bool:
    """Whether a spell usage can bring a dead character back, so it can name a dead member's body.

    *Raise dead*'s does by its effect's kind, and *neutralize poison*'s cure by its `revives_poison_dead` param, for a
    character poison killed. The kernel checks the cause and the time of the death as the cast resolves.
    """
    effect = mode.effect
    return effect is not None and (
        effect.kind == "restore_life" or (effect.kind == "cure" and _flag_param(effect.params, "revives_poison_dead"))
    )


def _named_targets(session, geometry: _GridGeometry, declaration: BattleDeclaration, spell, mode):
    """The targets a cast names, each judged as an abstract battle judges it, measured to that creature on the grid.

    A usage that deals damage can name a body, as `battle._deals_damage` decides for an abstract battle.
    """
    from osrlib.crawl.battle import _deals_damage, _named_cast_targets

    grid = geometry._grid
    touch = spell.range_spec_for(reversed=declaration.reversed).kind == "touch"
    damaging = _deals_damage(mode)
    revives = _revives(mode)
    targets: list = []
    distance: int | None = None
    for target_ref in declaration.targets:
        refused = _target_rejection(
            session,
            grid,
            declaration.character_id,
            target_ref,
            revives=revives,
            damaging=damaging,
        )
        if refused is not None:
            return [], None, [refused]
        one = declaration.model_copy(update={"targets": (target_ref,)})
        found, far, rejections = _named_cast_targets(
            session, one, _Cast(session, grid, focus=target_ref), touch=touch, damaging=damaging
        )
        if rejections:
            return [], None, rejections
        targets.extend(found)
        if far is not None:
            distance = max(distance or 0, far)
    return targets, distance, []


def _helps(mode) -> bool:
    """Whether an area usage helps the creatures it covers (see `battle._area_helps`), *haste* included.

    *Haste* asks no saving throw and only attaches its effect, which doubles its subjects' movement and attacks, so
    it helps them, though `_area_helps` names only bonuses and invisibility.
    """
    from osrlib.crawl.battle import _area_helps, _area_scope

    if _area_helps(mode):
        return True
    effect = mode.effect
    return effect is not None and mode.save is None and effect.kind == "attach_only" and _area_scope(mode) != "enemies"


def _aim_rejection(
    session, grid: TacticalBattle, user_id: str, square: Square | None, *, point: bool
) -> Rejection | None:
    """Why an area can't be aimed at `square`, or `None` when it can.

    A point an area goes off at, `point`, has to be a square the user sees. One the party hasn't seen, on a field
    derived from the map, gets `tactical.aim.out_of_sight` before any other check, whatever lies there, so a sweep of
    refusals never maps unseen ground. A square the party has seen then gets `tactical.aim.off_field` off the field,
    `tactical.aim.blocked` on a blocked square, and `tactical.aim.out_of_sight` out of the user's line of sight. A
    supplied field is the party's to see whole, so its edges and blocked squares answer as seen. A direction a cone
    points in can be any square other than the user's own, on the field or off it.
    """
    from osrlib.crawl._tactical_battle import _seen_squares

    params: dict[str, int | str | tuple[int | str, ...]] = {"character": user_id}
    if square is None:
        return Rejection(code="tactical.aim.missing", params=params)
    params = {**params, "square": square}
    here = _square(grid, user_id)
    if not point:
        return Rejection(code="tactical.aim.no_direction", params=params) if square == here else None
    battlefield = grid.battlefield
    known = _seen_squares(session, grid)
    if known is not None and (not battlefield.in_bounds(square) or square not in known):
        return Rejection(code="tactical.aim.out_of_sight", params=params)
    if not battlefield.in_bounds(square):
        return Rejection(code="tactical.aim.off_field", params=params)
    if square in set(battlefield.blocked):
        return Rejection(code="tactical.aim.blocked", params=params)
    if here is None or not _in_sight(grid, here, square):
        return Rejection(code="tactical.aim.out_of_sight", params=params)
    return None


def _toward_rejection(user_id: str, origin: Square, toward: Square | None) -> Rejection | None:
    """`tactical.aim.no_direction` when a line from `origin` has no `toward` square, or it's `origin`, else `None`.

    Any other square gives the line its direction, on the field or off it, with no bounds check.
    """
    if toward is None or toward == origin:
        return Rejection(code="tactical.aim.no_direction", params={"character": user_id})
    return None


def _cell_block(grid: TacticalBattle, shape: str, dimensions, origin: Square) -> tuple[Square, ...] | None:
    """The open squares of the cell under `origin`, for a 10-foot cube or square on a field derived from the map."""
    side = dimensions.get("side_feet")
    if grid.field is None or shape not in ("cube", "square") or side != _CELL_FEET:
        return None
    blocked = set(grid.battlefield.blocked)
    return tuple(
        square
        for square in grid.field.squares_of(grid.field.cell_of(origin))
        if grid.battlefield.in_bounds(square) and square not in blocked
    )


def _area_place(
    session,
    grid: TacticalBattle,
    user_id: str,
    shape: str,
    dimensions,
    aim: Square | None,
    toward: Square | None,
    *,
    centred,
) -> tuple[tuple[Square, ...], int, Rejection | None]:
    """The squares an area covers, the distance its range is checked against, and any refusal of its aim.

    - An area centred on its user, `centred`, covers the squares around the user's own square, at 0'.
    - A cone starts at the user's square and points toward `aim`, at 0'. It leaves out the user's own square, which
      `area_squares` always covers, because the cone goes out from the user as a breath goes out from a mouth.
    - A line goes off at `aim` and runs toward `toward`, at the user's distance to `aim`.
    - Any other shape is centred on `aim`, at the user's distance to it. A 10-foot cube or square covers the four
      squares of the cell under `aim` on a field derived from the map (see `_cell_block`).
    """
    here = _square(grid, user_id)
    if here is None:
        return (), 0, Rejection(code="tactical.target.unknown", params={"character": user_id})
    if centred:
        return _kernel.area_squares(grid.battlefield, shape, dimensions, here), 0, None
    if shape == _CONE:
        refused = _aim_rejection(session, grid, user_id, aim, point=False)
        if refused is not None or aim is None:
            return (), 0, refused
        cone = _kernel.area_squares(grid.battlefield, shape, dimensions, here, aim)
        return tuple(square for square in cone if square != here), 0, None
    refused = _aim_rejection(session, grid, user_id, aim, point=True)
    if refused is not None or aim is None:
        return (), 0, refused
    distance = _kernel.distance_feet(here, aim) if aim != here else 0
    if shape == _LINE:
        refused = _toward_rejection(user_id, aim, toward)
        if refused is not None or toward is None:
            return (), 0, refused
        return (
            _kernel.area_squares(grid.battlefield, shape, dimensions, aim, toward),
            distance,
            None,
        )
    block = _cell_block(grid, shape, dimensions, aim)
    if block is not None:
        return block, distance, None
    return _kernel.area_squares(grid.battlefield, shape, dimensions, aim), distance, None


def _spell_area(session, grid: TacticalBattle, user_id: str, mode, aim: Square | None, toward: Square | None):
    """The squares a spell usage with a shape covers, the distance its range is checked against, and any refusal.

    A usage whose effect `includes_caster` is centred on its caster. Any other is placed at its aim (see
    `_area_place`).
    """
    targeting = mode.targeting
    params = mode.effect.params if mode.effect is not None else {}
    return _area_place(
        session,
        grid,
        user_id,
        str(targeting.shape),
        dict(targeting.dimensions),
        aim,
        toward,
        centred=_flag_param(params, "includes_caster"),
    )


def _device_area(session, grid: TacticalBattle, user_id: str, template, aim: Square | None, toward: Square | None):
    """The squares a rod's, staff's, or wand's area covers, the user's distance to its aim, and any refusal."""
    effect = template.effect
    return _area_place(session, grid, user_id, str(effect.shape), dict(effect.dimensions), aim, toward, centred=False)


def _standing_on(session, grid: TacticalBattle, squares, *, element: str | None = None) -> list:
    """The creatures on `squares`: the living members in marching order, then the living monsters group by group.

    With the `element` of an area's damage, the bodies the damage still counts against follow, as an area aimed at a
    group covers them in an abstract battle (see `battle._area_candidates`).
    """
    from osrlib.core.combat import _damage_counts

    covered = set(squares)
    present = _present(session, grid)
    found: list = [member for member in session.party.members if present.get(member.id) in covered]
    monsters = [
        monster_id
        for group in session.encounter.groups
        if not group.fled
        for monster_id in group.monster_ids
        if monster_id in grid.positions
    ]
    found.extend(session.combatant(monster_id) for monster_id in monsters if present.get(monster_id) in covered)
    if element is not None:
        for monster_id in monsters:
            body = session.combatant(monster_id)
            if (
                monster_id not in present
                and _square(grid, monster_id) in covered
                and has_condition(body, Condition.DEAD)
                and _damage_counts(body, element)
            ):
                found.append(body)
    return found


def _by_scope(session, grid: TacticalBattle, creatures: list, scope: str, *, helps: bool, excludes_in_melee=False):
    """The creatures an area covers that its page's scope names, under the ruleset's `aoe_friendly_fire`.

    A usage whose page names allies covers only members, and with `excludes_in_melee`, as *bless*'s "not yet in
    melee", none next to an able enemy the party sees. One whose page names enemies covers only monsters. One whose page
    names every creature covers them all under `aoe_friendly_fire`, and otherwise only the members when it helps them
    and only the monsters when it doesn't: an area aimed at the other side never catches a member.
    """
    members = {member.id for member in session.party.members}
    if scope == "allies" or (scope == "all" and not session.ruleset.aoe_friendly_fire and helps):
        present = _present(session, grid)
        return [
            creature
            for creature in creatures
            if creature.id in members and not (excludes_in_melee and _engaged_with(session, grid, creature.id, present))
        ]
    if scope == "enemies" or (scope == "all" and not session.ruleset.aoe_friendly_fire):
        return [creature for creature in creatures if creature.id not in members]
    return creatures


def _seen_among(session, grid: TacticalBattle, creatures: list) -> bool:
    """Whether the party sees one of the creatures: a member, or a monster the party sees (see `_seen_monsters`)."""
    seen = _seen_monsters(session, grid)
    return any(_is_member(session, creature.id) or creature.id in seen for creature in creatures)


def _nobody(mode_key: str) -> Rejection:
    return Rejection(code="magic.cast.target_count", params={"mode": mode_key, "expected": 1, "supplied": 0})


def _area_targets(session, geometry: _GridGeometry, declaration: BattleDeclaration, mode):
    """The creatures on an area's squares that its usage takes, in the order the kernel spends its count or budget.

    An `area` usage takes them all. An `up_to_n` usage with a shape, *confusion* and *haste*, takes them nearest the
    centre first, with ties in the order `_standing_on` gives. A `hd_budget` usage with a shape, *death spell*, gives
    them to the kernel, which spends the budget weakest first. A usage that needs a creature is refused with
    `magic.cast.target_count` when the party sees none on the squares, whether or not an unseen one stands there, so
    the refusal never tells the players about one.
    """
    from osrlib.crawl.battle import _area_scope, _damage_element

    grid = geometry._grid
    targeting = mode.targeting
    params = mode.effect.params if mode.effect is not None else {}
    squares, distance, refused = _spell_area(
        session, grid, declaration.character_id, mode, geometry.aim, geometry.toward
    )
    if refused is not None:
        return [], None, [refused]
    element = _damage_element(mode) if targeting.mode is TargetingMode.AREA else None
    standing = _standing_on(session, grid, squares, element=element)
    if mode.effect is not None and mode.effect.kind == "dispel":
        # *Dispel magic* ends the spells on every creature in its area, friend or foe, whatever the flag, as in an
        # abstract battle, where a dispel names the creatures it reaches.
        creatures = standing
    else:
        creatures = _by_scope(
            session,
            grid,
            standing,
            _area_scope(mode),
            helps=_helps(mode),
            excludes_in_melee=_flag_param(params, "excludes_in_melee"),
        )
    if targeting.mode is TargetingMode.AREA:
        return creatures, distance, []
    if not _seen_among(session, grid, creatures):
        return [], None, [_nobody(declaration.spell_mode or "")]
    if targeting.mode is TargetingMode.UP_TO_N:
        centre = geometry.aim or _present(session, grid)[declaration.character_id]
        present = _present(session, grid)
        order = {creature.id: index for index, creature in enumerate(creatures)}
        creatures = sorted(
            creatures, key=lambda creature: (_kernel.distance_feet(centre, present[creature.id]), order[creature.id])
        )
    return creatures, distance, []


def _group_budget(session, geometry: _GridGeometry, declaration: BattleDeclaration, spell, mode):
    """*Sleep*'s targets on the grid: the aimed group's creatures in range and in sight, for the kernel's budget.

    The one id in `targets` names the creature the spell is aimed at, and its group is the aimed group: its encounter
    group, or the party for a member. The candidates are that group's living creatures on the field that the party
    sees, in the caster's line of sight and within the spell's range, and the kernel spends the Hit Dice on them
    weakest first. The distance the range is checked against is the aimed creature's.
    """
    grid = geometry._grid
    caster_id = declaration.character_id
    params: dict[str, int | str | tuple[int | str, ...]] = {"character": caster_id}
    if not declaration.targets:
        return [], None, [Rejection(code="tactical.action.no_target", params=params)]
    if len(declaration.targets) > 1:
        refused = Rejection(
            code="tactical.action.too_many_targets", params={**params, "supplied": len(declaration.targets)}
        )
        return [], None, [refused]
    aimed = list(declaration.targets)[0]
    _, distance, rejections = _named_targets(session, geometry, declaration, spell, mode)
    if rejections:
        return [], None, rejections
    present = _present(session, grid)
    here = present[caster_id]
    reach = spell.range_spec_for(reversed=declaration.reversed).feet
    if _is_member(session, aimed):
        pool = [member for member in session.party.members if member.id in present]
    else:
        group = _group_of(session, aimed)
        seen = _seen_monsters(session, grid)
        monster_ids = group.monster_ids if group is not None else ()
        pool = [session.combatant(monster_id) for monster_id in monster_ids if monster_id in seen]
    candidates = [
        creature
        for creature in pool
        if _in_sight(grid, here, present[creature.id])
        and (reach is None or _kernel.distance_feet(here, present[creature.id]) <= reach)
    ]
    return candidates, distance, []


def _grid_cast_targets(session, geometry: _GridGeometry, declaration: BattleDeclaration, spell, mode):
    """A spell's targets on the grid, the distance its range is checked against, and its refusals.

    `_cast_targets` asks for these through `_GridGeometry.cast_targets`, so a cast and a scroll read on the grid both
    come here. An area, and a count or a Hit Dice budget with a shape, takes the creatures on the squares its aim
    covers (see `_area_targets`). *Sleep*'s budget with no shape takes the aimed group (see `_group_budget`). Any other
    usage takes the creatures `targets` names, each judged by `_target_rejection` and then by the abstract battle's
    checks measured to that one creature.
    """
    targeting = mode.targeting
    if targeting is not None and (
        targeting.mode is TargetingMode.AREA
        or (targeting.mode in (TargetingMode.UP_TO_N, TargetingMode.HD_BUDGET) and targeting.shape is not None)
    ):
        return _area_targets(session, geometry, declaration, mode)
    if targeting is not None and targeting.mode is TargetingMode.HD_BUDGET:
        return _group_budget(session, geometry, declaration, spell, mode)
    return _named_targets(session, geometry, declaration, spell, mode)


def _grid_device_area(session, geometry: _GridGeometry, member, template):
    """The creatures a rod's, staff's, or wand's area covers on the grid, with the refusals of its aim.

    A cone starts at the user and points toward the aim. A sphere goes off at the aim and a line at the aim toward
    `toward`, and those need the aim within the device's `range_feet`, or they get `tactical.aim.out_of_range`. The
    area covers every creature on its squares under `aoe_friendly_fire`, and otherwise only the monsters, as a device's
    area at a group does in an abstract battle. A device's damage takes the bodies it counts against.
    """
    grid = geometry._grid
    effect = template.effect
    squares, distance, refused = _device_area(session, grid, member.id, template, geometry.aim, geometry.toward)
    if refused is not None:
        return [], [refused]
    reach = effect.range_feet
    if reach is not None and distance > reach:
        params: dict[str, int | str | tuple[int | str, ...]] = {
            "character": member.id,
            "distance_feet": distance,
            "range_feet": reach,
        }
        return [], [Rejection(code="tactical.aim.out_of_range", params=params)]
    element = effect.element if effect.kind == "damage_area" else None
    creatures = _standing_on(session, grid, squares, element=element)
    return _by_scope(session, grid, creatures, "all", helps=False), []


def _silenced(session, grid: TacticalBattle, member_id: str) -> bool:
    """Whether a stationary *silence* lies on the cell under the member's square, where nobody can cast.

    A field derived from the map has the map's cells under its squares. A supplied field and a hex have none, so the
    party's cell or the encounter's site counts, as in an abstract battle.
    """
    from osrlib.crawl._party_location import _cell_ref
    from osrlib.crawl._spells import _in_stationary_silence

    square = _square(grid, member_id)
    if grid.field is None or square is None:
        return _in_stationary_silence(session)
    return bool(session.ledger.active_on(_cell_ref(session, grid.field.cell_of(square)), "silence"))


# ---------------------------------------------------------------------- declarations


def _declared(grid: TacticalBattle, member_id: str) -> TacticalDeclaration | None:
    """The member's declaration of a spell or a scroll read for the open round, or `None`."""
    round_ = grid.round
    declaration = round_.declarations.get(member_id) if round_ is not None else None
    if declaration is None or (declaration.spell_id is None and declaration.item_id is None):
        return None
    return declaration


def _casts_from_memory(declaration: TacticalDeclaration | None) -> bool:
    return declaration is not None and declaration.spell_id is not None and declaration.item_id is None


def _declaration_rejections(
    session, member, declaration: TacticalDeclaration, *, memorized: bool = True, carried: bool = True
) -> list[Rejection]:
    """The refusals of a declared spell or scroll read, judged when the round is declared. The call takes no draw.

    The checks are the ones a cast or a read takes that don't depend on where anyone stands: no melee movement and no
    weapon with it, a spell the catalog knows in the form named, a member who casts spells, a memorized copy, and a
    scroll the member carries. With `memorized` off the memorized copy isn't checked, as when a save is loaded after
    the member cast or lost the spell. With `carried` off the member need not carry the scroll, as when a save is
    loaded after the member read it or lost it, but an item the member carries under that id must still be a scroll.
    """
    from osrlib.core.spells import _memorized_index, caster_profile

    if declaration.spell_id is None and declaration.item_id is None:
        return []
    params: dict[str, int | str | tuple[int | str, ...]] = {"character": member.id}
    if declaration.move is not None:
        return [Rejection(code="battle.declaration.cast_cannot_move", params=params)]
    if declaration.weapon_id is not None:
        return [Rejection(code="tactical.declaration.cast_with_weapon", params=params)]
    if declaration.item_id is not None:
        instance = member.inventory.magic_item(declaration.item_id)
        if instance is None and not carried:
            return []
        if instance is None or magic_item_template(instance).category is not MagicItemCategory.SCROLL:
            return [Rejection(code="tactical.declaration.not_a_scroll", params={**params, "item": declaration.item_id})]
        return []
    spell_id = str(declaration.spell_id)
    try:
        spell = session._named_spell(spell_id) if memorized else session._all_spells.get(spell_id)
    except ValueError:
        return [Rejection(code="magic.cast.unknown_spell", params={**params, "spell": spell_id})]
    if declaration.reversed and spell.reversed_form is None:
        return [Rejection(code="magic.cast.not_reversible", params={**params, "spell": spell.id})]
    profile = caster_profile(member.definition)
    if profile is None or (memorized and _memorized_index(member, spell, declaration.reversed, profile) is None):
        return [
            Rejection(
                code="magic.cast.not_memorized", params={**params, "spell": spell.id, "reversed": declaration.reversed}
            )
        ]
    return []


def _declared_events(session, declarations) -> list[Event]:
    """A `SpellDeclaredEvent` for each spell declared from memory, posted to the table as in an abstract battle."""
    from osrlib.crawl.events import SpellDeclaredEvent

    return [
        SpellDeclaredEvent(
            caster_id=declaration.character_id, spell_id=str(declaration.spell_id), reversed=declaration.reversed
        )
        for declaration in declarations
        if _casts_from_memory(declaration)
    ]


def _casting(grid: TacticalBattle, member_id: str) -> bool:
    """Whether the member declared a spell or a scroll read for the open round, so can't move."""
    return _declared(grid, member_id) is not None


def _casting_rejection(grid: TacticalBattle, member_id: str, action: TacticalAction) -> Rejection | None:
    """`tactical.action.casting` when the member declared a spell or a read and takes another action, else `None`.

    The SRD's Combat page says "When casting a spell, no other actions may be taken in the round." A member who
    declared one may take only that cast or read, or no action.
    """
    declared = _declared(grid, member_id)
    if declared is None or action.action == "hold":
        return None
    if action.action == "cast" and declared.item_id is None:
        return None
    if action.action == "use_item" and declared.item_id is not None:
        return None
    return Rejection(code="tactical.action.casting", params={"character": member_id})


def _fleeing(session, member_id: str) -> bool:
    """Whether the member flees: afraid, or a retainer whom a desertion binds (see `battle._flight_refusal`)."""
    from osrlib.crawl.battle import _flight_refusal

    member = _members_by_id(session).get(member_id)
    return member is not None and _flight_refusal(session, member) is not None


def _drop_fleeing(session) -> list[Event]:
    """Drop the declared spell or scroll read of each member who began to flee before their turn, and report each.

    A member who flees takes no action, and a member who declared a cast can't move, so a member who became afraid
    or began to desert after the round opened would be stuck. `GameSession.execute` calls this at the end of every
    accepted command, after the retainers' loyalty checks, so it catches a fear or a desertion from any source. For
    each such member whose turn isn't over, in the order of the declarations, it removes the cast from the
    declaration, keeping only the declaration's `gaze_defense`, or removes the whole declaration when it has none. It
    also takes the member out of `disrupted`, because no declared spell is left to have been disrupted. The call
    returns a [`DeclarationDroppedEvent`][osrlib.crawl.events.DeclarationDroppedEvent] for each member. Nobody casts
    anything, so a spell still memorized stays memorized. The call takes no draw.
    """
    from osrlib.crawl import _party_members

    state = session.battle
    grid = state.grid if state is not None else None
    if grid is None or grid.round is None or not grid.round.declarations:
        return []
    round_ = grid.round
    events: list[Event] = []
    for member_id in list(round_.declarations):
        if member_id in round_.finished or _declared(grid, member_id) is None or not _fleeing(session, member_id):
            continue
        afraid = _party_members._afraid(_members_by_id(session)[member_id])
        events.extend(_drop_cast(grid, member_id, "afraid" if afraid else "deserting"))
    return events


def _drop_cast(grid: TacticalBattle, member_id: str, cause: Literal["afraid", "deserting", "confused"]) -> list[Event]:
    """Take the spell or the scroll read out of a member's declaration, and return the event that reports it.

    The rest of the declaration stays (see `_keep_declaration`). The member also leaves `disrupted`, because no
    declared spell is left to have been disrupted. A member who declared neither gets no event.
    """
    from osrlib.crawl.events import DeclarationDroppedEvent

    declaration = _declared(grid, member_id)
    if declaration is None:
        return []
    round_ = _round(grid)
    _keep_declaration(grid, declaration.model_copy(update={"spell_id": None, "item_id": None, "reversed": False}))
    round_.disrupted = [caster_id for caster_id in round_.disrupted if caster_id != member_id]
    scroll = declaration.item_id is not None
    dropped = DeclarationDroppedEvent(
        character_id=member_id,
        cause=cause,
        spell_id=None if scroll else declaration.spell_id,
        reversed=False if scroll else declaration.reversed,
        scroll=scroll,
    )
    return [dropped]


def _keep_declaration(grid: TacticalBattle, kept: TacticalDeclaration) -> None:
    """Put `kept` in place of the member's declaration for the open round, or remove it when nothing is left in it."""
    round_ = _round(grid)
    declarations = dict(round_.declarations)
    if kept == TacticalDeclaration(character_id=kept.character_id):
        declarations.pop(kept.character_id, None)
    else:
        declarations[kept.character_id] = kept
    round_.declarations = declarations


# ---------------------------------------------------------------------- disruption


def _watch(session, grid: TacticalBattle, events: list[Event], *, acted: tuple[str, ...] = ()) -> list[Event]:
    """Disrupt each declared caster whom `events` hit with an attack or saw fail a saving throw before the cast.

    It's the abstract battle's trigger, `_watch_disruption`, over the members who declared a spell from memory and the
    NPC adventurers who declared one (see `TacticalRound.npc_casts`), whose turn isn't over, leaving out those in
    `acted`, who took their action in the events. So a caster whose own *fire ball* catches them has cast it already.
    Each disrupted caster loses the memorized copy at once, with the abstract battle's `magic.cast.disrupted` event, and
    releases the spell they concentrate on. The call takes no draw.
    """
    from osrlib.crawl.battle import _disrupted_cast, _release_concentration, _watch_disruption

    round_ = grid.round
    if round_ is None or session.battle is None:
        return []
    # A member who began to flee in this command has given the cast up, so a hit can't take the spell. The command's
    # end drops the declaration (see `_drop_fleeing`).
    pending: dict[str, tuple[str, bool]] = {
        member_id: (str(declaration.spell_id), declaration.reversed)
        for member_id, declaration in round_.declarations.items()
        if _casts_from_memory(declaration) and not _fleeing(session, member_id)
    }
    pending.update({npc_id: (cast.spell_id, False) for npc_id, cast in round_.npc_casts.items()})
    if not pending:
        return []
    disrupted = set(round_.disrupted)
    before = set(disrupted)
    _watch_disruption(events, pending, disrupted, {*round_.finished, *acted})
    added: list[Event] = []
    for caster_id, (spell_id, reversed_) in pending.items():
        if caster_id in disrupted and caster_id not in before:
            caster = _members_by_id(session).get(caster_id) or session.combatant(caster_id)
            round_.disrupted = [*round_.disrupted, caster_id]
            added.extend(_disrupted_cast(caster, spell_id, reversed=reversed_))
            added.extend(_release_concentration(session, caster_id, session.battle))
    return _withhold(added, _unseen_now(session, grid))


# ---------------------------------------------------------------------- what the players learn


def _unseen_now(session, grid: TacticalBattle) -> frozenset[str]:
    """The living monsters of the encounter that the party doesn't see now (see `_seen_monsters`).

    They're the invisible ones on the field and those waiting off the field. A body on the field isn't among them,
    because the party saw the creature fall or sees the body where it lies.
    """
    seen = _seen_monsters(session, grid)
    present = _present(session, grid)
    return frozenset(
        monster_id
        for group in session.encounter.groups
        for monster_id in group.monster_ids
        if monster_id not in seen
        and (monster_id in present or monster_id not in grid.positions)
        and not has_condition(session.combatant(monster_id), Condition.DEAD)
    )


def _names(event: Event, ids: frozenset[str]) -> bool:
    """Whether a field of the event holds one of `ids`, alone or in a tuple."""
    for name in type(event).model_fields:
        value = getattr(event, name)
        if isinstance(value, str) and value in ids:
            return True
        if isinstance(value, tuple) and any(isinstance(item, str) and item in ids for item in value):
            return True
    return False


def _withhold(events: list[Event], unseen: frozenset[str]) -> list[Event]:
    """Give the referee alone every event of a magic action about a creature in `unseen`.

    A save, damage, a hit-point report, a condition, a death, and a defeat that name such a creature get referee
    visibility. A [`SpellCastEvent`][osrlib.core.events.SpellCastEvent] that lists one among its targets lists only the
    others, and a referee [`TargetsSelectedEvent`][osrlib.core.events.TargetsSelectedEvent] with the whole list follows
    it, unless the action's events have one already, so the players' copy names only the targets the party sees and
    the log still names them all. The call takes no draw.
    """
    from osrlib.core.events import SpellCastEvent, TargetsSelectedEvent, Visibility

    if not unseen:
        return events
    selected = any(isinstance(event, TargetsSelectedEvent) for event in events)
    kept: list[Event] = []
    for event in events:
        if event.visibility is not Visibility.PLAYER or not _names(event, unseen):
            kept.append(event)
        elif isinstance(event, SpellCastEvent):
            shown = tuple(target for target in event.target_ids if target not in unseen)
            kept.append(event.model_copy(update={"target_ids": shown}))
            if not selected:
                kept.append(TargetsSelectedEvent(mode="area", target_ids=event.target_ids))
        else:
            kept.append(event.model_copy(update={"visibility": Visibility.REFEREE}))
    return kept


# ---------------------------------------------------------------------- the actions


class _Magic:
    """An accepted magic action: the declaration to resolve, its geometry, its phase, and how it resolves.

    `kind` is `"magic"` for what the abstract battle's `_member_magic` resolves, `"throw"` for a thrown flask, and
    `"strike"` for a staff's charged strike. A throw and a strike have a `target` and its `group`, and `body` says a
    throw's target is a fallen creature's body.
    """

    def __init__(
        self,
        declaration: BattleDeclaration,
        geometry: _Cast,
        phase: str,
        kind: str,
        target=None,
        group=None,
        *,
        body: bool = False,
    ) -> None:
        self.declaration = declaration
        self.geometry = geometry
        self.phase = phase
        self.kind = kind
        self.target: Any = target
        self.group: Any = group
        self.body = body


def _single(member_id: str, targets) -> Rejection | None:
    params: dict[str, int | str | tuple[int | str, ...]] = {"character": member_id}
    if not targets:
        return Rejection(code="tactical.action.no_target", params=params)
    if len(targets) > 1:
        return Rejection(code="tactical.action.too_many_targets", params={**params, "supplied": len(targets)})
    return None


def _strikes(instance, targets, session) -> bool:
    """Whether a staff's use with these targets is a charged strike: a monster in `targets`, and a staff that strikes.

    A staff the party hasn't identified that names a monster counts as a strike whatever its kind, as one aimed at a
    group does in an abstract battle, so the players learn nothing from where its use comes in the round.
    """
    template = magic_item_template(instance)
    if template.category is not MagicItemCategory.STAFF or len(targets) != 1 or _is_member(session, targets[0]):
        return False
    if not instance.identified:
        return True
    return template.effect is not None and template.effect.kind == "striking"


def _creature_plan(
    session, grid: TacticalBattle, member, action: TacticalAction, *, missile: bool
) -> tuple[Any, Any, Rejection | None]:
    """The seen monster a throw or a strike names, with its group, or the refusal: one target, its distance, sight.

    A throw can name a fallen creature's body on the field instead, as a thrown flask in an abstract battle
    can. A staff's strike can't, because it's a blow at a living foe.
    """
    from osrlib.crawl import _tactical_monsters

    params: dict[str, int | str | tuple[int | str, ...]] = {"character": member.id}
    refused = _single(member.id, action.targets)
    if refused is not None:
        return None, None, refused
    target_id = action.targets[0]
    seen = _seen_target(session, grid, target_id)
    if seen is None and missile:
        seen = _tactical_monsters._body_target(session, grid, target_id)
    if seen is None:
        return None, None, Rejection(code="tactical.target.unknown", params={**params, "target": target_id})
    target, group = seen
    distance = _Cast(session, grid, focus=target_id).distance(member.id, group)
    params = {**params, "target": target_id}
    if missile and distance == _MELEE_FEET:
        return None, None, Rejection(code="tactical.action.missile_adjacent", params=params)
    if missile and distance >= _FAR:
        return None, None, Rejection(code="tactical.action.out_of_sight", params=params)
    if not missile and distance != _MELEE_FEET:
        return None, None, Rejection(code="tactical.action.not_adjacent", params=params)
    return target, group, None


def _use_plan(session, grid: TacticalBattle, member, action: TacticalAction):
    """Plan a `use_item`: a scroll read, a potion, a device's use or strike, another magic item, or a thrown flask."""
    from osrlib.crawl import _party_members
    from osrlib.crawl.battle import _find_wielded

    params: dict[str, int | str | tuple[int | str, ...]] = {"character": member.id}
    item_id = action.item_id or ""
    focus = action.targets[0] if len(action.targets) == 1 else None
    geometry = _Cast(session, grid, focus=focus, aim=action.aim, toward=action.toward)
    instance = member.inventory.magic_item(item_id)
    base = BattleDeclaration(character_id=member.id, action="use_item", item_id=action.item_id, targets=action.targets)
    if instance is None:
        found = _party_members._find_item(member, item_id) if item_id else None
        facet = getattr(found.template, "combat", None) if found is not None else None
        if found is None or facet is None or WeaponQuality.SPLASH not in facet.qualities:
            return [Rejection(code="battle.declaration.item_unusable", params={"item": item_id})], None
        target, group, refused = _creature_plan(session, grid, member, action, missile=True)
        if refused is not None:
            return [refused], None
        declaration = base.model_copy(update={"target_group_id": group.id, "targets": (target.id,)})
        body = has_condition(target, Condition.DEAD)
        geometry = _Cast(session, grid, focus=target.id)
        return [], _Magic(declaration, geometry, "missiles", "throw", target, group, body=body)
    template = magic_item_template(instance)
    if template.category is MagicItemCategory.SCROLL:
        declared = _declared(grid, member.id)
        spell_id = action.spell_id or (declared.spell_id if declared is not None else None)
        if (
            declared is None
            or declared.item_id != item_id
            or (declared.spell_id is not None and spell_id != declared.spell_id)
            or declared.reversed != action.reversed
        ):
            return [Rejection(code="tactical.cast.undeclared", params={**params, "item": item_id})], None
        declaration = base.model_copy(
            update={"spell_id": spell_id, "spell_mode": action.spell_mode, "reversed": action.reversed}
        )
        return [], _Magic(declaration, geometry, "spells", "magic")
    if _strikes(instance, action.targets, session):
        target, group, refused = _creature_plan(session, grid, member, action, missile=False)
        if refused is not None:
            return [refused], None
        declared = grid.round.declarations.get(member.id) if grid.round is not None else None
        weapon = _find_wielded(session, member, declared.weapon_id) if declared and declared.weapon_id else None
        if weapon is not instance:
            return [Rejection(code="tactical.action.slow_weapon_undeclared", params={**params, "item": item_id})], None
        declaration = base.model_copy(update={"target_group_id": group.id, "targets": (target.id,)})
        return [], _Magic(declaration, _Cast(session, grid, focus=target.id), "melee", "strike", target, group)
    return [], _Magic(base, geometry, "spells", "magic")


def _magic_plan(session, grid: TacticalBattle, member, action: TacticalAction) -> tuple[list[Rejection], _Magic | None]:
    """Judge a magic action on the grid, and return the refusals and the plan, which is good only when there are none.

    The grid's own refusals come first: another action by a declared caster, a cast or a read that wasn't declared, a
    disrupted caster's cast, and a phase already passed. The abstract battle's checks for the same declaration then run,
    measured by `_Cast`.
    """
    from osrlib.crawl.battle import _validate_declaration

    params: dict[str, int | str | tuple[int | str, ...]] = {"character": member.id}
    round_ = _round(grid)
    if action.action == "cast":
        declared = _declared(grid, member.id)
        if (
            not _casts_from_memory(declared)
            or declared is None
            or declared.spell_id != action.spell_id
            or declared.reversed != action.reversed
        ):
            return [Rejection(code="tactical.cast.undeclared", params={**params, "spell": action.spell_id or ""})], None
        if member.id in round_.disrupted:
            return [Rejection(code="tactical.cast.disrupted", params=params)], None
        declaration = BattleDeclaration(
            character_id=member.id,
            action="cast",
            spell_id=action.spell_id,
            spell_mode=action.spell_mode,
            reversed=action.reversed,
            targets=action.targets,
        )
        plan = _Magic(declaration, _Cast(session, grid, aim=action.aim, toward=action.toward), "spells", "magic")
    elif action.action == "use_item":
        rejections, use = _use_plan(session, grid, member, action)
        if use is None:
            return rejections, None
        plan = use
    elif action.action in ("turn_undead", "give_item", "wake"):
        declaration = BattleDeclaration(
            character_id=member.id, action=action.action, item_id=action.item_id, targets=action.targets
        )
        plan = _Magic(declaration, _Cast(session, grid), "spells", "magic")
    elif action.action == "ready_item":
        # A readying takes no target, so the declaration carries none whatever the action names.
        declaration = BattleDeclaration(character_id=member.id, action="ready_item", item_id=action.item_id)
        plan = _Magic(declaration, _Cast(session, grid), "spells", "magic")
    else:
        raise ValueError(f"not a magic action: {action.action}")
    refused = _phase_rejection(session, grid, member.id, plan.phase)
    if refused is not None:
        return [refused], None
    rejections = _validate_declaration(session, plan.declaration, member, placement=plan.geometry)
    if rejections:
        return rejections, None
    return [], plan


def _resolve(session, grid: TacticalBattle, member, plan: _Magic) -> list[Event]:
    """Resolve an accepted magic action with the abstract battle's resolvers, and return the events.

    A cast, a read, a turning, an item's use, a hand-over, a wake, and a readying go through `_member_magic`. A thrown
    flask leaves the pack and attacks its target, and a staff's strike is a melee blow that turns the target as an
    attack does.
    Every action but a cast releases the spell the member concentrates on, as every declaration but a cast or a hold
    does in an abstract battle. Fire or acid damage to a group counts toward its fear of fire this round.
    """
    from osrlib.crawl import _party_members
    from osrlib.crawl.battle import (
        _break_invisibility,
        _member_magic,
        _note_fire,
        _release_concentration,
        _stop_hiding,
        _throw_at_fallen,
        _throw_flask,
    )

    state = session.battle
    round_ = _round(grid)
    _advance_phase(session, grid, plan.phase)
    events: list[Event] = []
    declaration = plan.declaration
    if plan.kind == "throw":
        events.extend(_face(session, grid, member.id, plan.target.id))
        _stop_hiding(session, member.id)
        flask = _party_members._consume_item(member, str(declaration.item_id))
        fire_damaged = set(round_.fire_damaged)
        if plan.body:
            # A flask at a body lands with no attack roll, as in an abstract battle, and burns a troll for good.
            thrown = _throw_at_fallen(
                session,
                member,
                plan.target,
                plan.group,
                flask.template,  # type: ignore[union-attr]
                distance_feet=plan.geometry.distance(member.id, plan.group),
            )
            _note_fire(thrown, plan.group, fire_damaged)
            events.extend(thrown)
            events.extend(_break_invisibility(session, member))
        else:
            events.extend(
                _throw_flask(
                    session,
                    member,
                    declaration,
                    flask.template,  # type: ignore[union-attr]
                    plan.target,
                    plan.group,
                    plan.geometry.distance(member.id, plan.group),
                    fire_damaged,
                )
            )
        round_.fire_damaged = sorted(fire_damaged)
    elif plan.kind == "strike":
        events.extend(_strike(session, grid, member, plan))
    else:
        events.extend(_member_magic(session, member, declaration, plan.geometry, set(), set(), state))
    if declaration.action != "cast":
        events.extend(_release_concentration(session, member.id, state))
    fire_damaged = set(round_.fire_damaged)
    for group in session.encounter.groups if session.encounter is not None else ():
        _note_fire(events, group, fire_damaged)
    round_.fire_damaged = sorted(fire_damaged)
    return events


def _strike(session, grid: TacticalBattle, member, plan: _Magic) -> list[Event]:
    """A staff's charged strike at the creature next to the member, through the abstract battle's `_resolve_strike`.

    A staff the party hasn't identified strikes only when it's of a kind that strikes and its own checks pass, and
    otherwise does nothing, with `items.device.unusable`, as a held staff's use does in an abstract battle.
    """
    from osrlib.crawl import _magic_items
    from osrlib.crawl.battle import _masked_device_use, _resolve_strike, _stop_hiding

    instance = member.inventory.magic_item(str(plan.declaration.item_id))
    if instance is None:  # unreachable: the plan proved the member carries the staff, and nothing ran since
        return []
    template = magic_item_template(instance)
    _stop_hiding(session, member.id)
    striking = template.effect is not None and template.effect.kind == "striking"
    if not instance.identified and (
        not striking or _masked_device_use(session, plan.declaration, member, plan.geometry)
    ):
        return _magic_items._nothing_happens(session, member, instance, "items.device.unusable")
    rear = _from_rear(grid, member.id, plan.target.id)
    events = _face(session, grid, member.id, plan.target.id)
    events.extend(_resolve_strike(session, member, plan.declaration, target=plan.target, behind_target=rear))
    state = session.battle
    if member.id not in state.fought_in_melee:
        state.fought_in_melee.append(member.id)
    events.extend(_after_melee(session, grid, member.id, plan.target.id, rear=rear))
    return events


# ---------------------------------------------------------------------- a cell's effects on the squares it covers


def _cells(grid: TacticalBattle, walked) -> list:
    """The cells a walk enters, in order: each cell under a square of the walk other than the cell it started in."""
    field = grid.field
    if field is None or len(walked) < 2:
        return []
    entered: list = []
    last = field.cell_of(walked[0])
    for square in walked[1:]:
        cell = field.cell_of(square)
        if cell != last and cell not in entered:
            entered.append(cell)
        last = cell
    return entered


def _web_stop(session, grid: TacticalBattle, walked: list[Square]) -> list[Square]:
    """The walk up to and including its first square in a cell a *web* fills, where the walker is caught.

    The search ends at a square off the field, where the terrain stops the walk before any web could.
    """
    from osrlib.crawl._party_location import _cell_ref

    field = grid.field
    if field is None:
        return walked
    start = field.cell_of(walked[0])
    for index, square in enumerate(walked[1:], start=1):
        if not grid.battlefield.in_bounds(square):
            break
        cell = field.cell_of(square)
        if cell != start and session.ledger.active_on(_cell_ref(session, cell), "web"):
            return walked[: index + 1]
    return walked


def _entered(session, grid: TacticalBattle, member_id: str, walked: list[Square]) -> list[Event]:
    """Run the effects of each cell a walk enters: a burning-oil pool's 1d8, and a *web*'s entanglement.

    They're the effects a member who walks into the cell meets when the party explores, from `_arrival._enter_hooks`,
    in the cell's attachment order, with the pool's damage on the exploration stream. A monster's walk meets them by
    the same rule, so `member_id` can name a monster.
    """
    from osrlib.core.combat import DamageSource, deal_damage
    from osrlib.core.dice import roll
    from osrlib.core.effects import _burning_oil_dice, _web_entangle_definition
    from osrlib.crawl._party_location import _cell_ref
    from osrlib.crawl.session import EFFECTS_STREAM, EXPLORATION_STREAM

    member = _members_by_id(session).get(member_id) or session.combatant(member_id)
    events: list[Event] = []
    if member is None:
        return events
    for cell in _cells(grid, walked):
        for effect in list(session.ledger.active_on(_cell_ref(session, cell))):
            if has_condition(member, Condition.DEAD):
                return events
            kind = effect.definition.kind
            if kind == "burning_oil_pool":
                result = roll(_burning_oil_dice(effect.definition.params), session.streams.get(EXPLORATION_STREAM))
                events.extend(
                    deal_damage(
                        member,
                        result.total,
                        source=DamageSource(element="fire", kind="effect"),
                        rolls=result.rolls,
                        clock=session.clock,
                    )
                )
            elif kind == "web" and not session.ledger.active_on(member_id, "web"):
                _, attached = session.ledger.attach(
                    _web_entangle_definition(effect.definition.params),
                    member_id,
                    clock=session.clock,
                    allocator=session.allocator,
                    registry=session.registry(),
                    stream=session.streams.get(EFFECTS_STREAM),
                )
                events.extend(attached)
    return events

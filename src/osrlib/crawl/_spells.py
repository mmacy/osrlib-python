"""The spell commands outside battle: `PrepareSpells`, `LearnSpell`, and `CastSpell`.

The crawl adds results to a cast that the spell kernel in `osrlib.core.spells` doesn't handle: a *silence 15'
radius* whose target saves anchors to the party's cell, *remove curse* lifts the curses on its target's items, a
*dispel magic* at a cell ends the holds and wizard locks on its doors, and the door spells act on their door.
`_cast_outcomes` adds them, and every cast in a session calls it once the kernel has resolved the cast: `CastSpell`,
a scroll read outside a battle, a `cast` declaration and a scroll read in a battle, an NPC adventurer's cast, and the
temple's services. Each of those casts builds its context with `_cast_context`. Every level drain in a session
runs through `_drain_character`, because a drain looks up each memorized spell.
"""

from collections.abc import Callable, Sequence

from osrlib.core._params import _whole_number_param
from osrlib.core.character import Character
from osrlib.core.clock import TimeUnit
from osrlib.core.creature import Creature
from osrlib.core.effects import EFFECTS_STREAM, Condition, EffectDefinition
from osrlib.core.events import Event, SavingThrowRolledEvent, SpellCastEvent, Visibility
from osrlib.core.items import MagicItemInstance
from osrlib.core.spells import (
    MAGIC_STREAM,
    CastContext,
    CasterProfile,
    CastResult,
    SpellCatalog,
    SpellEffect,
    SpellTemplate,
    _learnable_spell_ids,
    _not_a_caster,
    _preparable_spell_ids,
    add_spell_to_book,
    cast_spell,
    caster_profile,
    memorize_spells,
    validate_cast,
)
from osrlib.core.validation import Rejection
from osrlib.crawl._doors import _dispel_doors, _door_spell_outcome, _door_spell_rejections
from osrlib.crawl._lasting_modifiers import _is_curse, _lift_effect
from osrlib.crawl._party_location import _cell_ref, _effect_site, _range_scale
from osrlib.crawl._party_members import _living_member, _member_able, _named_spell_target
from osrlib.crawl._stated_hit_points import _referee_companion_ids
from osrlib.crawl.commands import CastSpell, LearnSpell, PrepareSpells
from osrlib.crawl.events import DoorEvent


def _handle_prepare_spells(session, command: PrepareSpells) -> tuple[list[Rejection], list[Event]]:
    """Check and apply a `PrepareSpells`.

    A living member whose class casts nothing gets `magic.memorize.not_a_caster` before the check of whether they can
    act, because a sleeping fighter is no more a caster than an awake one. A caster who can't act, a dead member, and
    an id that names no party member get the refusals of `_member_able`.
    """
    living = _living_member(session, command.character_id)
    if living is not None and caster_profile(living.definition) is None:
        return [_not_a_caster(living.definition)], []
    member, rejections = _member_able(session, command.character_id)
    if rejections:
        return rejections, []
    definition = member.definition
    refusal = _prepare_refusal(session, member, caster_profile(definition))
    if refusal is not None:
        return [refusal], []
    result = memorize_spells(member, definition, session._member_spells(member), command.selections)
    if result.rejections:
        return list(result.rejections), []
    session.last_prepared_sleep[member.id] = session.sleep_count
    events = list(result.events)
    turn_events, _ = session.advance_turns(6)
    events.extend(turn_events)
    return [], events


def _prepare_refusal(session, member, profile: CasterProfile | None) -> Rejection | None:
    """Return why a `PrepareSpells` from a member who can act is refused whatever the selections, or None.

    `profile` is the member's `caster_profile`. It checks the class before the sleep rule, so a class that casts
    nothing is refused with `magic.memorize.not_a_caster` whether or not the party has slept.
    """
    if profile is None:
        return _not_a_caster(member.definition)
    if _needs_sleep(session, member):
        return Rejection(code="magic.memorize.needs_sleep", params={"character": member.id})
    return None


def _needs_sleep(session, member: Character) -> bool:
    """Return whether the party hasn't slept since the member last prepared, which is the sleep rule of `PrepareSpells`.

    It reads the session's sleep counts, which a save includes, and never the event log. It's the member view's
    `needs_sleep_to_prepare` for a caster.
    """
    return session.sleep_count == 0 or session.last_prepared_sleep.get(member.id, 0) >= session.sleep_count


def _prepare_now(session, member, profile: CasterProfile | None) -> tuple[bool, bool]:
    """Return the member view's `can_prepare_now` and `needs_sleep_to_prepare`, with `profile` the member's.

    It computes `can_prepare_now` from the checks of `PrepareSpells` that don't read the selections: the mode, the
    class, whether the member can act, and the sleep rule. The session checks a living member's class first, and
    `can_prepare_now` is false for a class that casts nothing whether or not the member can act. `member` is a party
    member, so the check of whether the member can act is `_member_able`'s, which refuses a confused member as well as
    one who can't act.
    """
    able = session.mode in PrepareSpells.allowed_modes and not _member_able(session, member.id)[1]
    can_prepare_now = able and _prepare_refusal(session, member, profile) is None
    return can_prepare_now, profile is not None and _needs_sleep(session, member)


def _handle_learn_spell(session, command: LearnSpell) -> tuple[list[Rejection], list[Event]]:
    member, rejections = _member_able(session, command.character_id)
    if rejections:
        return rejections, []
    catalog = session._member_spells(member)
    unknown = _unknown_book_spell(catalog, member)
    if unknown is not None:
        spell_id = command.spell_id if member.id in _referee_companion_ids(session) else unknown
        return [Rejection(code="magic.book.unknown_spell", params={"spell": spell_id})], []
    result = add_spell_to_book(member, member.definition, catalog, command.spell_id)
    return list(result.rejections), list(result.events)


def _unknown_book_spell(catalog: SpellCatalog, member: Character) -> str | None:
    """Return the first id in the member's spell book that the catalog lacks, or None when it has them all.

    The room left at a spell level depends on the level of each spell already in the book, so the session can't
    check a book with a spell its catalog doesn't have, and `LearnSpell` refuses every spell while the book has one.
    """
    if not member.spell_book:
        return None
    known = {spell.id for spell in catalog.spells}
    return next((spell_id for spell_id in member.spell_book if spell_id not in known), None)


def _spell_lists(session, member: Character) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return the member view's `preparable_spells` and `learnable_spells`, stored for each member.

    `_preparable_spells` and `_learnable_spells` compute the lists. They depend only on the member's class, level,
    and spell book, and on the session's catalog, which never changes in a session. The session stores each member's
    lists in `GameSession._spell_lists` with the class, level, and book they came from, and computes them again when
    any of the three differs from the stored value. So no code has to clear an entry when it changes a member. A
    class definition is frozen, so the stored one is compared by identity before equality. When the map has more
    entries than the party has members, it drops the entries of the members who have left.
    """
    definition = member.definition
    kept = session._spell_lists.get(member.id)
    if (
        kept is not None
        and (kept[0] is definition or kept[0] == definition)
        and kept[1] == member.level
        and kept[2] == member.spell_book
    ):
        return kept[3], kept[4]
    preparable = _preparable_spells(session, member)
    learnable = _learnable_spells(session, member)
    lists = session._spell_lists
    lists[member.id] = (definition, member.level, member.spell_book, preparable, learnable)
    if len(lists) > len(session.party.members):
        current = {party_member.id for party_member in session.party.members}
        for member_id in [member_id for member_id in lists if member_id not in current]:
            del lists[member_id]
    return preparable, learnable


def _preparable_spells(session, member: Character) -> tuple[str, ...]:
    """Return the ids of the spells a `PrepareSpells` accepts one normal-form copy of, in the catalog's order.

    The checks that belong to the moment don't apply: whether the party has slept, the session's mode, and whether
    the member can act. It's the member view's `preparable_spells`, which `_spell_lists` stores for each member.
    """
    return _preparable_spell_ids(member, member.definition, session._member_spells(member))


def _learnable_spells(session, member: Character) -> tuple[str, ...]:
    """Return the ids of the spells a `LearnSpell` accepts, in the catalog's order.

    It makes the same checks as `_handle_learn_spell` after `_member_able`, which checks the moment, so it's the
    member view's `learnable_spells`, which `_spell_lists` stores for each member.
    """
    catalog = session._member_spells(member)
    if _unknown_book_spell(catalog, member) is not None:
        return ()
    return _learnable_spell_ids(member, member.definition, catalog)


def _handle_cast_spell(session, command: CastSpell) -> tuple[list[Rejection], list[Event]]:
    """Check and apply a `CastSpell`.

    A living member whose class casts nothing skips the check of whether they can act, so a sleeping fighter gets the
    refusals an awake fighter gets: the checks of the spell, the *silence*, and the targets, then
    `magic.cast.not_memorized`. A caster who can't act, a dead member, and an id that names no party member get the
    refusals of `_member_able`.
    """
    member = _living_member(session, command.character_id)
    if member is None or caster_profile(member.definition) is not None:
        member, rejections = _member_able(session, command.character_id)
        if rejections:
            return rejections, []
    try:
        spell = session._named_spell(command.spell_id)
    except ValueError:
        return [Rejection(code="magic.cast.unknown_spell", params={"spell": command.spell_id})], []
    if _in_stationary_silence(session):
        return [Rejection(code="magic.cast.silenced_area", params={"caster": member.id})], []
    targets: list[Creature | str] = []
    for target_ref in command.targets:
        target, _, refused = _named_spell_target(session, target_ref, in_battle=False)
        if refused is not None:
            return [refused], []
        targets.append(target)
    context = _cast_context(session, targets, in_combat=False)
    profile = caster_profile(member.definition)
    if profile is None:
        # A member with no casting profile can never have a memorized copy.
        return [
            Rejection(code="magic.cast.not_memorized", params={"spell": spell.id, "reversed": command.reversed})
        ], []
    cast_rejections = validate_cast(
        member,
        spell,
        command.mode,
        profile=profile,
        reversed=command.reversed,
        targets=targets,
        context=context,
        ledger=session.ledger,
    )
    if cast_rejections:
        return cast_rejections, []
    door_rejections = _door_spell_rejections(session, spell.mode(command.mode, reversed=command.reversed), targets)
    if door_rejections:
        return door_rejections, []
    result = cast_spell(
        member,
        spell,
        command.mode,
        profile=profile,
        reversed=command.reversed,
        targets=targets,
        context=context,
        ledger=session.ledger,
        clock=session.clock,
        allocator=session.allocator,
        registry=session.registry(),
        ruleset=session.ruleset,
        stream=session.streams.get(MAGIC_STREAM),
        effects_stream=session.streams.get(EFFECTS_STREAM),
    )
    events = _cast_events(session, spell, result, targets)
    events.extend(session.advance_rounds(1))
    return [], events


_FLIGHT_DOOR_EFFECTS = frozenset({"hold_portal", "wizard_lock"})
"""The `door_effect` params of the door spells an [`Evade`][osrlib.crawl.commands.Evade] can cast as the party flees."""


def _flight_door_mode(spell: SpellTemplate) -> str | None:
    """The key of the spell's first mode whose effect holds or wizard-locks a door, or `None`.

    The session knows a door spell by its data, the effect's `door_effect` param, as `_door_spell_outcome` does, so a
    spell an adventure bundles with the effect of *hold portal* or *wizard lock* qualifies too. A manual mode applies
    no effect, so it never qualifies.
    """
    for mode in spell.modes:
        effect = mode.effect
        if (
            not mode.manual
            and effect is not None
            and effect.kind == "door"
            and effect.params.get("door_effect") in _FLIGHT_DOOR_EFFECTS
        ):
            return mode.key
    return None


def _flight_cast_rejections(session, caster_id: str, spell_id: str, target_ref: str) -> list[Rejection]:
    """Why the session refuses the door spell an [`Evade`][osrlib.crawl.commands.Evade] casts as the party flees.

    These are the checks `_handle_cast_spell` makes of its caster and its spell, with its codes and in its order. A
    member whose class casts nothing skips `_member_able`, as in `_handle_cast_spell`, so a sleeping fighter gets
    `magic.cast.not_memorized`. Then come `magic.cast.unknown_spell` for an unknown or hidden spell,
    the *silence* on the party's cell, and `encounter.evade.not_a_door_spell` for a spell with no mode that holds or
    wizard-locks a door (see `_flight_door_mode`), and last [`validate_cast`][osrlib.core.spells.validate_cast],
    which refuses a caster without a memorized copy. The door check of a `CastSpell` is left out, because the party
    casts on the door after it shuts it, and `Evade` has already checked the door. The call reads only and draws
    nothing.
    """
    member = _living_member(session, caster_id)
    if member is None or caster_profile(member.definition) is not None:
        member, rejections = _member_able(session, caster_id)
        if rejections:
            return rejections
    try:
        spell = session._named_spell(spell_id)
    except ValueError:
        return [Rejection(code="magic.cast.unknown_spell", params={"spell": spell_id})]
    if _in_stationary_silence(session):
        return [Rejection(code="magic.cast.silenced_area", params={"caster": member.id})]
    mode = _flight_door_mode(spell)
    if mode is None:
        return [Rejection(code="encounter.evade.not_a_door_spell", params={"spell": spell.id})]
    profile = caster_profile(member.definition)
    if profile is None:
        return [Rejection(code="magic.cast.not_memorized", params={"spell": spell.id, "reversed": False})]
    return validate_cast(
        member,
        spell,
        mode,
        profile=profile,
        targets=[target_ref],
        context=_cast_context(session, [target_ref], in_combat=False),
        ledger=session.ledger,
    )


def _flight_cast(session, caster_id: str, spell_id: str, target_ref: str) -> list[Event]:
    """Cast the door spell of an `Evade` on the shut door the party fled through, and return the events.

    The cast is the one a [`CastSpell`][osrlib.crawl.commands.CastSpell] at the door makes: the kernel spends the
    memorized copy and draws nothing, and `_cast_events` applies the door effect through
    `_doors._door_spell_outcome`, where a *hold portal* rolls its duration on the effects stream. The chase round
    covers the time, so no round passes here. When the checks of `_flight_cast_rejections` no longer pass, because
    the round that just ran left the caster unable to cast, nothing is cast and nothing is spent.
    """
    if _flight_cast_rejections(session, caster_id, spell_id, target_ref):
        return []
    member = session.member(caster_id)
    profile = caster_profile(member.definition)
    spell = session._all_spells.get(spell_id)
    mode = _flight_door_mode(spell)
    if profile is None or mode is None:  # unreachable: `_flight_cast_rejections` refuses both
        return []
    targets: list[Creature | str] = [target_ref]
    result = cast_spell(
        member,
        spell,
        mode,
        profile=profile,
        targets=targets,
        context=_cast_context(session, targets, in_combat=False),
        ledger=session.ledger,
        clock=session.clock,
        allocator=session.allocator,
        registry=session.registry(),
        ruleset=session.ruleset,
        stream=session.streams.get(MAGIC_STREAM),
        effects_stream=session.streams.get(EFFECTS_STREAM),
    )
    return _cast_events(session, spell, result, targets)


_DISPELLED_DOOR_CODES = frozenset({"exploration.door.hold_ended", "exploration.door.wizard_lock_dispelled"})


def _cast_events(session, spell: SpellTemplate, result: CastResult, targets, *, caster_level: int | None = None):
    """The kernel's events for a cast outside a battle followed by `_cast_outcomes`' events.

    A *dispel magic* that the kernel found nothing to end in the ledger reports `magic.cast.no_effect`. When it ends a
    hold or a wizard lock on a door that the party knew of, the players see that, so the cast reports
    `magic.cast.cast` instead. One that ends only a hold or a lock the party didn't know of keeps `no_effect`, the
    report of a cast that ended nothing, so the code tells the players nothing they don't see.
    """
    kernel_events = _kernel_events(session, spell, result, targets)
    outcomes = _cast_outcomes(session, spell, result, targets, caster_level=caster_level)
    worked = any(
        isinstance(event, DoorEvent) and event.code in _DISPELLED_DOOR_CODES and event.visibility is Visibility.PLAYER
        for event in outcomes
    )
    events: list[Event] = []
    for event in kernel_events:
        if worked and isinstance(event, SpellCastEvent) and event.code == "magic.cast.no_effect":
            event = event.model_copy(update={"code": "magic.cast.cast"})
        events.append(event)
    events.extend(outcomes)
    return events


def _cast_context(
    session, targets, *, in_combat: bool, distance_feet: int | None = None, target_retreating: bool = False
) -> CastContext:
    """Build the cast context of a cast in the session, with the time since death from the death records.

    Every cast in a session builds its context here, for its checks and for the kernel: `CastSpell`, a scroll read
    with `UseItem`, a cast or a scroll read in a battle, abstract or on the grid, an NPC adventurer's cast, and the
    temple's services. So a revival spell works the same wherever it's cast. The first target with a death record
    gives `days_since_death`, the whole days since that death, for *raise dead*, and `rounds_since_death` when poison
    was the cause, for *neutralize poison*. A target with no record leaves both unset, and the spells then raise
    nobody. The call reads state and takes no draw.

    Args:
        session: The session the cast happens in.
        targets: The cast's targets, creatures and references.
        in_combat: Whether the cast happens in a battle.
        distance_feet: The distance the range check measures, or `None` for no range check.
        target_retreating: Whether the target of a touch attack is retreating, as
            [`CastContext.target_retreating`][osrlib.core.spells.CastContext.target_retreating] describes.
    """
    from osrlib.core.clock import ROUNDS_PER_DAY

    days_since_death = None
    rounds_since_death = None
    for target in targets:
        target_id = getattr(target, "id", None)
        record = session.death_records.get(target_id) if target_id else None
        if record is not None:
            days_since_death = (session.clock.rounds - record.round) // ROUNDS_PER_DAY
            if record.cause == "poison":
                rounds_since_death = session.clock.rounds - record.round
            break
    return CastContext(
        in_combat=in_combat,
        range_scale=_range_scale(session),
        distance_feet=distance_feet,
        days_since_death=days_since_death,
        rounds_since_death=rounds_since_death,
        target_retreating=target_retreating,
    )


_REMOVE_CURSE_SPELL_IDS = frozenset({"remove_curse_c", "remove_curse_mu"})
"""The ids of the built-in *remove curse* spells, the cleric's and the magic-user's.

The session knows *remove curse* by these ids alone. Its mode is manual and has no effect, so no data marks it. An
adventure can't bundle a spell under a built-in id, so a bundled spell is never one of these, whatever its id starts
with.
"""


def _kernel_events(session, spell: SpellTemplate, result: CastResult, targets) -> tuple[Event, ...]:
    """The kernel's events for a cast, with `manual` cleared when the session resolves the cast itself.

    *Remove curse*'s mode is manual in the data, because the kernel resolves nothing for it, and the session lifts
    the curse (see `_cast_outcomes`). A cast with no curse to lift stays manual, so whoever words it can still rule
    on a curse the session doesn't hold. Call this before `_cast_outcomes`, which lifts the curses this looks for.
    """
    if (
        spell.id not in _REMOVE_CURSE_SPELL_IDS
        or result.reversed
        or not any(
            getattr(target, "definition", None) is not None and _has_curse_to_lift(session, target)
            for target in targets
        )
    ):
        return result.events
    return tuple(
        event.model_copy(update={"manual": False}) if isinstance(event, SpellCastEvent) else event
        for event in result.events
    )


def _cast_outcomes(
    session, spell: SpellTemplate, result: CastResult, targets, *, caster_level: int | None = None
) -> list[Event]:
    """Add to a resolved cast what the session does and the spell kernel doesn't, and return the events.

    Every cast in a session calls this once the kernel has resolved it, from memory or from a scroll, in a battle or
    outside one, by a party member, an NPC adventurer, or the temple. So a spell does the same thing however it's
    cast. It adds two outcomes:

    - A *silence 15' radius* whose target saves leaves a stationary silence in the party's cell (see
      `_stationary_silence`).
    - *Remove curse* frees each member it targets from the cursed items they carry and from the lasting modifiers
      their author marked as curses (see `_lift_curses`). The reversed
      spell, *curse*, frees nothing. `result.reversed` says which form the kernel cast.
    - A *dispel magic* at a cell ends the holds and wizard locks on the doors on that cell's sides, with the
      survival roll a ledger effect gets (see `_doors._dispel_doors`). Only a cell target reaches a door, and a
      cell is a target only of `CastSpell` and a scroll read with `UseItem`, so a cast in a battle reaches none.
    - A `door` effect, as *knock*'s, *hold portal*'s, and *wizard lock*'s, acts on each door it targets (see
      `_doors._door_spell_outcome`). The session knows the effect by its data, the `door_effect` param, so a spell an
      adventure bundles with the same effect does the same. A door is a target only outside a battle, so only
      `CastSpell` and a scroll read with `UseItem` reach this.

    Args:
        session: The session the cast happened in.
        spell: The spell that was cast.
        result: The kernel's result for the cast.
        targets: The targets the cast was given, creatures, cell references, and door references.
        caster_level: The level the cast resolved at, for a scroll's spell, which resolves at the lowest level that
            could cast it. `None` reads the caster's own level.
    """
    events = _stationary_silence(session, spell, result, targets)
    if spell.id in _REMOVE_CURSE_SPELL_IDS and not result.reversed:
        for target in targets:
            if getattr(target, "definition", None) is not None:
                events.extend(_lift_curses(session, target))
    effect = None if result.manual else spell.mode(result.mode, reversed=result.reversed).effect
    cells = [target for target in targets if isinstance(target, str) and target.startswith("cell:")]
    if effect is not None and effect.kind == "dispel" and cells:
        caster_id = next(event.caster_id for event in result.events if isinstance(event, SpellCastEvent))
        level = caster_level if caster_level is not None else session.member(caster_id).level
        pct = _whole_number_param(effect.params, "survival_pct_per_level", 5)
        for cell in cells:
            events.extend(_dispel_doors(session, cell, level, pct))
    if effect is not None and effect.kind == "door":
        caster_id = next(event.caster_id for event in result.events if isinstance(event, SpellCastEvent))
        level = caster_level if caster_level is not None else session.member(caster_id).level
        for target in targets:
            if isinstance(target, str):
                events.extend(
                    _door_spell_outcome(
                        session,
                        spell,
                        effect,
                        reversed=result.reversed,
                        caster_id=caster_id,
                        caster_level=level,
                        target_ref=target,
                    )
                )
    return events


def _silence_effect(spell: SpellTemplate, result: CastResult) -> SpellEffect | None:
    """Return the effect of the mode the cast resolved when it's *silence 15' radius*'s, or None when it isn't.

    The session knows silence by its data and not by its id: a mode whose effect puts the `silenced` condition on
    its target, with `silence` as the `effect_kind` param. A spell an adventure bundles that copies the mode under
    another id is silence too.
    """
    effect = spell.mode(result.mode, reversed=result.reversed).effect
    if effect is None or effect.condition is not Condition.SILENCED or effect.params.get("effect_kind") != "silence":
        return None
    return effect


def _in_stationary_silence(session) -> bool:
    """Whether the party's cell or its encounter site lies in a stationary silence."""
    site = _effect_site(session)
    return site is not None and bool(session.ledger.active_on(site, "silence"))


def _stationary_silence(session, spell, result, targets) -> list[Event]:
    """*Silence 15' radius*'s save-passed outcome: the area anchors to a cell.

    On a passed save RAW leaves a stationary area the creature can step out of. As
    a documented adaptation (see the adaptations register), the effect instead
    attaches to the party's cell (the encounter's abstract location), or in a tactical battle to the cell under the
    creature that saved (see `_silence_cell`), and creatures in that cell cannot cast while it lasts.
    `_silence_effect` decides which casts are silence, and the area takes the spell's `radius_feet` param.
    """
    effect = _silence_effect(spell, result)
    if effect is None:
        return []
    passed = {
        event.target_id
        for event in result.events
        if isinstance(event, SavingThrowRolledEvent) and event.code == "combat.save.passed"
    }
    if not any(getattr(target, "id", None) in passed for target in targets):
        return []
    spec = spell.duration_spec
    definition = EffectDefinition(
        kind="silence",
        duration_unit=spec.unit or TimeUnit.TURN,
        duration_amount=(spec.amount or 12),
        dispellable=True,
        params={**_radius_param(effect), "stationary": True},
    )
    saver = next(target for target in targets if getattr(target, "id", None) in passed)
    site = _silence_cell(session, saver.id)
    if site is None:
        return []
    _, attach_events = session.ledger.attach(
        definition,
        site,
        clock=session.clock,
        allocator=session.allocator,
        registry=session.registry(),
    )
    return attach_events


def _silence_cell(session, creature_id: str) -> str | None:
    """Anchor a stationary *silence* to the encounter site on a hex, or to a dungeon cell.

    On a battlefield derived from the dungeon map, the creature that saved stands on a square of one of the map's
    cells, and the silence anchors there. A supplied battlefield has no cells, so the silence anchors to the party's
    cell, as it does in an abstract battle.
    """
    battle = session.battle
    grid = battle.grid if battle is not None else None
    where = grid.positions.get(creature_id) if grid is not None else None
    if grid is None or grid.field is None or where is None:
        return _effect_site(session)
    return _cell_ref(session, grid.field.cell_of(where.square))


def _radius_param(effect: SpellEffect) -> dict[str, int]:
    """The spell's `radius_feet` param, for the silence left in the cell, or nothing when the spell has none."""
    radius = effect.params.get("radius_feet")
    return {"radius_feet": radius} if isinstance(radius, int) and not isinstance(radius, bool) else {}


_ITEM_CURSE_EFFECT_KINDS = frozenset({"ring_of_weakness", "ring_of_weakness_onset", "cursed_slow_healing"})
"""The ledger effect kinds that item curses attach and *remove curse* releases: the Ring of Weakness's STR set and
its onset, and the cursed scroll's slow healing."""


def _has_curse_to_lift(session, member) -> bool:
    """Return whether *remove curse* would lift anything from the member, which is what `_lift_curses` changes.

    That's a carried item whose curse has been revealed, an effect of a kind in `_ITEM_CURSE_EFFECT_KINDS` on the
    member, or a lasting modifier whose author marked it as a curse. The temple refuses the service when this is false.
    The check only reads the session.
    """
    if any(
        isinstance(instance, MagicItemInstance) and instance.cursed_revealed
        for instance in member.inventory.all_instances()
    ):
        return True
    return any(
        effect.definition.kind in _ITEM_CURSE_EFFECT_KINDS or _is_curse(effect)
        for effect in session.ledger.active_on(member.id)
    )


def _lift_curses(session, member) -> list[Event]:
    """*Remove curse* lifts every curse the member carries: stuck items become discardable, and marked modifiers end.

    The item stays cursed and identified, the stuck marker clears, and item
    curse effects (the Ring of Weakness's STR set, the cursed scroll's slow
    healing) release. A lasting modifier marked as a curse is lifted with the event a
    [`LiftModifier`][osrlib.crawl.commands.LiftModifier] gives. `_has_curse_to_lift` says whether this changes
    anything.
    """
    events: list[Event] = []
    for instance in member.inventory.all_instances():
        if isinstance(instance, MagicItemInstance) and instance.cursed_revealed:
            instance.cursed_revealed = False
    for effect in list(session.ledger.active_on(member.id)):
        if effect.definition.kind in _ITEM_CURSE_EFFECT_KINDS:
            events.extend(session.ledger.release(effect.effect_id, session.registry()))
        elif _is_curse(effect):
            events.extend(_lift_effect(session, effect))
    return events


def _drain_character(session, character: Character, drain: Callable[[SpellCatalog], Sequence[Event]]) -> list[Event]:
    """Drain levels from a party member or an NPC adventurer, and return the drain's events.

    Include spells from other adventures when checking slots. The kernel needs a level for
    every spell, so set aside copies without a definition and restore them in order afterwards.
    """
    catalog = session._all_spells
    known = {spell.id for spell in catalog.spells}
    held = character.memorized_spells
    character.memorized_spells = tuple(copy for copy in held if copy.spell_id in known)
    try:
        return list(drain(catalog))
    finally:
        # The drain forgets the last of equal copies first, so matching from the front puts each kept copy back
        # where it was.
        kept = list(character.memorized_spells)
        restored = []
        for copy in held:
            if copy.spell_id not in known:
                restored.append(copy)
            elif kept and kept[0] == copy:
                restored.append(kept.pop(0))
        character.memorized_spells = tuple(restored)

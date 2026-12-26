"""Using magic items, and identifying them and attaching the effects of worn ones.

`UseItem` drinks a potion, reads a scroll, activates a rod, staff, or wand, or turns a sword's light on or off. A
command of another item the party hasn't identified is accepted and does nothing when the item has no such power. A
battle's item declarations use the same functions, and `EquipItem` and `UnequipItem` attach and release a worn item's
effects through them.
"""

from collections.abc import Callable, Mapping
from typing import Any

from osrlib.core._params import _whole_number_param
from osrlib.core.clock import TimeUnit
from osrlib.core.combat import SaveCategory, saving_throw
from osrlib.core.creature import Creature
from osrlib.core.dice import roll
from osrlib.core.effects import EFFECTS_STREAM, Condition, EffectDefinition, ModifierSpec, has_condition
from osrlib.core.events import ConditionGainedEvent, DamageDealtEvent, DeathEvent, Event, SavingThrowRolledEvent
from osrlib.core.items import (
    MagicItemCategory,
    MagicItemInstance,
    _item_name_fields,
    _scroll_spells,
    magic_item_template,
    usable_by_class,
)
from osrlib.core.spells import (
    MAGIC_STREAM,
    cast_from_scroll,
    caster_profile,
    minimum_caster_level,
    validate_scroll_cast,
)
from osrlib.core.validation import Rejection
from osrlib.crawl._doors import _door_spell_rejections
from osrlib.crawl._light import _requires_light
from osrlib.crawl._party_members import _actable_target, _member_able, _named_spell_target, _remove_instance
from osrlib.crawl._spells import _cast_context, _cast_events, _drain_character
from osrlib.crawl.commands import SessionMode, UseItem
from osrlib.crawl.events import CurseRevealedEvent, ItemIdentifiedEvent, ItemUsedEvent, LightEvent
from osrlib.crawl.party import _stands


def _int_param(params: Mapping[str, Any], key: str, default: int = 0) -> int:
    """Read an integer param: schema-validated data whose union type the type checker can't index by key name."""
    return int(params.get(key, default))


def _identify_item_events(session, member, instance: MagicItemInstance) -> list:
    """Identify an item (and reveal its curse) on its first meaningful use.

    Cursed items identify as their true nature at the same trigger and stick to
    their bearer (`items.curse.stuck` on unequip, drop, and sale) until *remove
    curse*. The armour that reads as +1 gives itself away at first battle use,
    which is when the SRD rules reveal it.
    """
    template = magic_item_template(instance)
    events: list[Event] = []
    if not instance.identified:
        instance.identified = True
        events.append(
            ItemIdentifiedEvent(
                instance_id=instance.instance_id,
                template_id=instance.template_id,
                display_name=template.display_name,
                display_name_plural=template.display_name_plural,
            )
        )
    if template.cursed and not instance.cursed_revealed:
        instance.cursed_revealed = True
        events.append(
            CurseRevealedEvent(
                character_id=member.id,
                instance_id=instance.instance_id,
                **_item_name_fields([instance]),
                template_id=instance.template_id,
            )
        )
    return events


def _scroll_spell(session, spell_id: str, *, named: bool):
    """Return the spell to read, or `None` if the reader can't use that spell.

    A player can name a spell from another adventure only when the player view shows its ID.
    Without a choice, try the first spell left, even on an unidentified scroll. Either way,
    the game needs a definition and a [`minimum_caster_level`][osrlib.core.spells.minimum_caster_level].
    An identified scroll fails either check with `items.scroll.unknown_spell`. For an unidentified
    scroll the caller resolves the attempt without disclosing the reason for failure.
    """
    try:
        spell = session._named_spell(spell_id) if named else session._all_spells.get(spell_id)
        minimum_caster_level(spell)
    except ValueError:
        return None
    return spell


def _release_instance_effects(session, instance: MagicItemInstance) -> list:
    """Release the ledger effects a worn item attached (its state records them)."""
    events: list[Event] = []
    effect_ids = instance.state.get("effect_ids", ())
    for effect_id in effect_ids if isinstance(effect_ids, tuple) else ():
        if any(effect.effect_id == effect_id for effect in session.ledger.effects):
            events.extend(session.ledger.release(str(effect_id), session.registry()))
    if "effect_ids" in instance.state:
        instance.state = {key: value for key, value in instance.state.items() if key != "effect_ids"}
    return events


def _attach_worn_item_effects(session, member, instance: MagicItemInstance) -> list:
    """Attach a worn item's ledger effects: the regeneration ring, the weakness onset.

    Item-sourced ledger effects attach undispellable (RAW's dispel exemption for
    items), and the instance's state records the effect ids so unequipping releases
    them. A cursed ring reveals when its curse takes effect. The onset is
    automatic at wearing, so the reveal is too (RAW: "the ring cannot be removed,
    once worn").
    """
    template = magic_item_template(instance)
    events: list[Event] = []
    if template.effect is None:
        return events
    definition = None
    if template.effect.kind == "regeneration":
        definition = EffectDefinition(
            kind="regeneration",
            tick="regeneration",
            stacking="ignore",
            params={
                str(key): value if not isinstance(value, list) else tuple(value)
                for key, value in template.effect.params.items()
            },
        )
    elif template.effect.kind == "weakness":
        events.extend(_identify_item_events(session, member, instance))
        definition = EffectDefinition(
            kind="ring_of_weakness_onset",
            duration_unit=TimeUnit.ROUND,
            duration_amount=_int_param(template.effect.params, "onset_rounds"),
            expiry="weakness_strength_set",
            params={"strength_set": _int_param(template.effect.params, "strength_set")},
        )
    if definition is None:
        return events
    effect, attach_events = session.ledger.attach(
        definition, member.id, clock=session.clock, allocator=session.allocator, registry=session.registry()
    )
    events.extend(attach_events)
    if effect is not None:
        held = instance.state.get("effect_ids", ())
        held_ids = held if isinstance(held, tuple) else ()
        instance.state = {**instance.state, "effect_ids": (*held_ids, effect.effect_id)}
    return events


def _potion_effect_definition(template, instance) -> EffectDefinition:
    """Build a potion's timed item effect: 1d6+6 turns, undispellable, referee-tracked."""
    effect = template.effect
    params: dict[str, int | str | bool | tuple[int | str, ...]] = {
        str(key): value for key, value in effect.params.items() if key != "effect_kind"
    }
    params["item_source"] = "potion"
    condition = Condition(effect.condition) if effect.condition is not None else None
    return EffectDefinition(
        kind=str(effect.params.get("effect_kind", template.id)),
        duration_unit=TimeUnit.TURN,
        duration_dice="1d6+6",
        condition=condition,
        modifiers=effect.modifiers,
        stacking="stack",
        params=params,
    )


def _potion_drinker(session, carrier, instance: MagicItemInstance, target_id: str | None):
    """Return who drinks a potion the carrier uses, with every reason they can't, as a `(drinker, rejections)` pair.

    With no `target_id`, or the carrier's own id, the carrier drinks. Any other id has to be a party member's,
    or the use gets `items.use.target_not_allowed`. A member who is dead or turned to stone can't drink, and the
    use gets `items.use.target_cannot_drink`. A member who is asleep or paralysed can be given a potion to drink.
    Both rejections have the potion's instance id as `item` and the id as `target`. The drinker is None when
    there are rejections. A battle adds a check of reach (see `battle._drinker`). The call reads state and takes
    no draw.
    """
    if target_id is None or target_id == carrier.id:
        return carrier, []
    drinker = next((member for member in session.party.members if member.id == target_id), None)
    if drinker is None:
        return None, [
            Rejection(code="items.use.target_not_allowed", params={"item": instance.instance_id, "target": target_id})
        ]
    if not _stands(drinker):
        return None, [
            Rejection(code="items.use.target_cannot_drink", params={"item": instance.instance_id, "target": target_id})
        ]
    return drinker, []


def _healing_target(session, user, instance: MagicItemInstance, target_id: str | None, *, in_battle: bool = False):
    """Return whom a staff of healing heals, with every reason it can't, as a `(target, rejections)` pair.

    With no `target_id`, or the user's own id, the staff heals its user. Any other id has to be a party member's or
    a creature's in a group of the open encounter that hasn't fled (see `_party_members._actable_target`), or the
    use gets `items.use.unknown_target` with the id as `target`, so a creature of an encounter that has ended gets
    the answer an id that matches nothing gets, alive or dead. A creature the party can act on that's dead or
    turned to stone can't be healed, and the use gets `items.use.target_cannot_be_healed`, with the staff's
    instance id as `item` and the creature's id as `target`. Then an invisible monster or NPC adventurer of the open
    encounter gets `items.use.invisible_target` with the id as `target`, as a spell aimed at it does (see
    `_party_members._named_spell_target`). With `in_battle`, for the battle's touch, another member who is invisible
    gets it too, because a battle refuses any invisible target. The invisibility check comes after the check of
    death and stone, so a dead creature gets the answer it got before it was invisible. The OSE SRD's staff "Is
    effective on any individual at most once per day", so a creature the staff already healed today gets
    `items.use.target_healed_today` after those checks (see `_healed_today`), with the same params as
    `items.use.target_cannot_be_healed`. [`UseItem`][osrlib.crawl.commands.UseItem] takes
    these checks, and a battle adds checks of reach (see `battle._healing_touch`). The target is None when there
    are rejections. The call reads state and takes no draw.
    """
    if target_id is None or target_id == user.id:
        target = user
    else:
        target, group = _actable_target(session, target_id)
        if target is None:
            return None, [Rejection(code="items.use.unknown_target", params={"target": target_id})]
        if not _stands(target):
            return None, [
                Rejection(
                    code="items.use.target_cannot_be_healed",
                    params={"item": instance.instance_id, "target": target_id},
                )
            ]
        # Only a creature that stands is checked, because the player view counts the conditions of living creatures
        # alone. The rule is the one a spell aimed at the creature follows (see `_party_members._named_spell_target`).
        if has_condition(target, Condition.INVISIBLE) and (in_battle or group is not None):
            from osrlib.crawl.battle import _invisible_to_party

            # In a battle, a creature of a group the members can't see is touched as a visible one is (see
            # `battle._invisible_to_party`).
            if not in_battle or _invisible_to_party(session, target, group):
                return None, [Rejection(code="items.use.invisible_target", params={"target": target_id})]
    if _healed_today(session, instance, target.id):
        return None, [
            Rejection(code="items.use.target_healed_today", params={"item": instance.instance_id, "target": target.id})
        ]
    return target, []


_HEALED = "healed:"


def _healed_key(target_id: str) -> str:
    """The key in a staff of healing's `MagicItemInstance.state` that stores the day it last healed `target_id`.

    The value is the session clock's day count. A save stores the instance's state, so the key is part of the
    save's format.
    """
    return f"{_HEALED}{target_id}"


def _forget_last_game(instance: MagicItemInstance) -> None:
    """Take out what an item's state records by a game's ledger or clock: its wearer's effects and the days it healed.

    A plain party brings neither of them to its next game (see `_start._clean`).
    """
    instance.state = {
        name: value for name, value in instance.state.items() if name != "effect_ids" and not name.startswith(_HEALED)
    }


def _healed_today(session, instance: MagicItemInstance, target_id: str) -> bool:
    """Return whether a staff whose effect is once a day for each creature already healed `target_id` today."""
    effect = magic_item_template(instance).effect
    once_a_day = effect is not None and bool(effect.params.get("once_per_target_per_day"))
    return once_a_day and instance.state.get(_healed_key(target_id)) == session.clock.days


def _heal_with_device(session, instance: MagicItemInstance, template, target) -> list[Event]:
    """Heal `target` with a staff of healing, and record the day, so `_healed_today` refuses another use today.

    The heal rolls the effect's `heal_dice` on the magic stream. The caller has checked the target with
    `_healing_target`.
    """
    from osrlib.core.combat import apply_healing

    instance.state = {**instance.state, _healed_key(target.id): session.clock.days}
    amount = roll(str(template.effect.heal_dice), session.streams.get(MAGIC_STREAM)).total
    return apply_healing(target, amount, source="magical")


def _use_potion(session, carrier, drinker, instance: MagicItemInstance, template) -> list[Event]:
    """Use up a potion the carrier carries, and apply its effect to the drinker, who can be the carrier.

    The potion leaves the carrier's pack, and the carrier's use identifies it. The drinker gets the potion's
    effect, its mixing with another potion still in effect on them, and its weekly limit. Its events report
    the carrier in `character_id`, and the drinker in `target_id` when the drinker is another member.
    """
    from osrlib.core.combat import apply_healing

    stream = session.streams.get(MAGIC_STREAM)
    events: list[Event] = []
    effect_spec = template.effect
    instantaneous = effect_spec is not None and bool(effect_spec.params.get("instantaneous"))
    fed_to = drinker.id if drinker is not carrier else None
    active_potions = [
        effect
        for effect in session.ledger.effects
        if effect.target_ref == drinker.id and effect.definition.params.get("item_source") == "potion"
    ]
    _remove_instance(carrier, instance)
    events.extend(_identify_item_events(session, carrier, instance))
    if active_potions and not instantaneous and effect_spec is not None:
        # Mixing applies both printed consequences: both effects cancel and the
        # drinker is disabled for 3 turns. Neither applies to an instantaneous or
        # permanent potion.
        events.append(
            ItemUsedEvent(
                code="items.potion.mixed",
                character_id=carrier.id,
                instance_id=instance.instance_id,
                **_item_name_fields([instance]),
                target_id=fed_to,
            )
        )
        for effect in active_potions:
            events.extend(session.ledger.release(effect.effect_id, session.registry()))
        sickness = EffectDefinition(
            kind="potion_sickness",
            duration_unit=TimeUnit.TURN,
            duration_amount=3,
            condition=Condition.PARALYSED,
            params={"item_source": "potion_sickness"},
        )
        _, attach_events = session.ledger.attach(
            sickness, drinker.id, clock=session.clock, allocator=session.allocator, registry=session.registry()
        )
        events.extend(attach_events)
        return events
    events.append(
        ItemUsedEvent(
            code="items.potion.drunk",
            character_id=carrier.id,
            instance_id=instance.instance_id,
            **_item_name_fields([instance]),
            manual=template.manual if effect_spec is None else (),
            target_id=fed_to,
        )
    )
    if effect_spec is None:
        return events
    if effect_spec.kind == "healing":
        paralysing = [
            effect
            for effect in session.ledger.active_on(drinker.id)
            if effect.definition.condition is Condition.PARALYSED
        ]
        if paralysing:
            # The potion's second usage: paralysing effects are negated instead.
            for effect in paralysing:
                events.extend(session.ledger.release(effect.effect_id, session.registry()))
        else:
            amount = roll(str(effect_spec.heal_dice), stream).total
            events.extend(apply_healing(drinker, amount, source="magical"))
        return events
    if effect_spec.kind == "save_or_die":
        save = saving_throw(drinker, SaveCategory(str(effect_spec.save_category)), magical=True, stream=stream)
        events.extend(save.events)
        if not save.passed:
            from osrlib.core.effects import kill

            events.extend(kill(drinker, poison=effect_spec.params.get("poison") is True))
        return events
    definition = _potion_effect_definition(template, instance)
    if effect_spec.params.get("weekly_inversion"):
        # More than one in a week inverts the benefits. The week runs per character
        # on the clock's day, tracked as a ledger marker so it serializes.
        cooldown_active = bool(session.ledger.active_on(drinker.id, "invulnerability_cooldown"))
        if cooldown_active:
            inverted = tuple(spec.model_copy(update={"value": -spec.value}) for spec in definition.modifiers)
            definition = definition.model_copy(update={"modifiers": inverted})
        marker = EffectDefinition(
            kind="invulnerability_cooldown", duration_unit=TimeUnit.DAY, duration_amount=7, stacking="refresh"
        )
        _, marker_events = session.ledger.attach(
            marker, drinker.id, clock=session.clock, allocator=session.allocator, registry=session.registry()
        )
        events.extend(marker_events)
    _, attach_events = session.ledger.attach(
        definition,
        drinker.id,
        clock=session.clock,
        allocator=session.allocator,
        registry=session.registry(),
        stream=session.streams.get(EFFECTS_STREAM),
    )
    events.extend(attach_events)
    return events


def _thief_scroll_use(definition) -> dict | None:
    for ability in definition.abilities:
        if ability.tag == "scroll_use":
            return ability.params
    return None


def _read_spell_scroll(session, member, instance: MagicItemInstance, command) -> tuple[list[Rejection], list]:
    """Read a spell off a spell scroll that has spells left, as `UseItem` does, or say why it can't be read.

    The checks come first and change nothing: the reader's class, the spell named, the mode, the targets, and the
    kernel's check of the cast at the scroll's level. Then the spell is struck off, the scroll is identified, and the
    spell resolves. The call draws only once its checks pass.
    """
    events: list[Event] = []
    remaining = _scroll_spells(instance)
    definition = member.definition
    profile = caster_profile(definition)
    thief_params = _thief_scroll_use(definition)
    divine_scroll = instance.state.get("spell_list") == "cleric"
    thief_reading = False
    if divine_scroll:
        if profile is None or profile.kind != "divine":
            return [Rejection(code="items.scroll.wrong_caster", params={"item": instance.instance_id})], []
    elif profile is None or profile.kind != "arcane":
        if thief_params is not None and member.level >= _whole_number_param(thief_params, "min_level", 10):
            thief_reading = True
        else:
            return [Rejection(code="items.scroll.wrong_caster", params={"item": instance.instance_id})], []
    # The reader's class is checked before the spell they name, so a member who can't read the scroll gets the
    # same refusal whatever spell they guess, and learns nothing about what's on it.
    spell_id = command.spell_id or remaining[0]
    if spell_id not in remaining:
        return [Rejection(code="items.scroll.no_such_spell", params={"spell": spell_id})], []
    spell = _scroll_spell(session, spell_id, named=command.spell_id is not None)
    if spell is None:
        return [Rejection(code="items.scroll.unknown_spell", params={"item": instance.instance_id})], []
    mode = command.mode or _first_scroll_mode(spell, reversed=command.reversed)
    targets: list[Creature | str] = []
    target_refs = command.targets or ((command.target_id,) if command.target_id else ())
    for target_ref in target_refs:
        target, _, refused = _named_spell_target(session, target_ref, in_battle=False)
        if refused is not None:
            return [refused], []
        targets.append(target)
    context = _cast_context(session, targets, in_combat=False)
    # The kernel's pre-check, asked about a caster at the scroll's level, which is
    # the level `cast_from_scroll` resolves at. This handler refuses here what the kernel
    # would refuse there, before the scroll is spent.
    cast_rejections = validate_scroll_cast(
        member,
        spell,
        mode,
        reversed=command.reversed,
        targets=targets,
        context=context,
        ledger=session.ledger,
    )
    if cast_rejections:
        return cast_rejections, []
    door_rejections = _door_spell_rejections(session, spell.mode(mode, reversed=command.reversed), targets)
    if door_rejections:
        return door_rejections, []
    # Ask for the stream only now, because the first `get` adds it to the session's saved RNG state, and a
    # refused read must change no state.
    stream = session.streams.get(MAGIC_STREAM)
    left = tuple(spell for spell in remaining if spell != spell_id) + tuple(
        spell_id for _ in range(remaining.count(spell_id) - 1)
    )
    if left:
        instance.state = {**instance.state, "spells": left}
    else:
        _remove_instance(member, instance)
    events.extend(_identify_item_events(session, member, instance))
    events.append(
        ItemUsedEvent(
            code="items.scroll.read",
            character_id=member.id,
            instance_id=instance.instance_id,
            **_item_name_fields([instance]),
        )
    )
    if thief_reading and thief_params is not None:
        error_pct = _whole_number_param(thief_params, "error_pct", 10)
        if stream.randbelow(100) + 1 <= error_pct:
            # The 10% error resolves as a fizzle that consumes the spell.
            # RAW leaves the "unusual or deleterious effect" to the referee,
            # so osrlib picks the fizzle and records it in the adaptations
            # register.
            return [], events
    result = cast_from_scroll(
        member,
        spell,
        mode,
        reversed=command.reversed,
        targets=targets,
        context=context,
        ledger=session.ledger,
        clock=session.clock,
        allocator=session.allocator,
        registry=session.registry(),
        ruleset=session.ruleset,
        stream=stream,
        effects_stream=session.streams.get(EFFECTS_STREAM),
    )
    events.extend(_cast_events(session, spell, result, targets, caster_level=minimum_caster_level(spell)))
    return [], events


def _first_scroll_mode(spell, *, reversed: bool) -> str:
    """The usage a scroll read takes when it names none: the first usage of the form the read asks for.

    A reversed read of a spell with no reverse takes the normal form's first usage, so the cast's check refuses it
    with `magic.cast.not_reversible`, the code a memorized cast gets.
    """
    form = spell.reversed_form if reversed and spell.reversed_form is not None else spell
    return form.modes[0].key


def _scroll_reader_can_use(member, instance: MagicItemInstance) -> bool:
    """Whether the member's class can use the spell scroll.

    A divine caster can use divine spells, and an arcane caster, or a thief of the level the class's scroll-reading
    ability gives, can use arcane ones.
    """
    definition = member.definition
    profile = caster_profile(definition)
    if instance.state.get("spell_list") == "cleric":
        return profile is not None and profile.kind == "divine"
    if profile is not None and profile.kind == "arcane":
        return True
    thief_params = _thief_scroll_use(definition)
    return thief_params is not None and member.level >= _whole_number_param(thief_params, "min_level", 10)


def _unidentified_read_rejections(session, member, target_refs, *, in_battle: bool) -> list[Rejection]:
    """Return why a member can't try to read a scroll the party hasn't identified, or `[]`.

    This checks only what the players know, and nothing that depends on what the scroll is or holds: each target the
    read names has to be a target a spell can name (see `_party_members._named_spell_target`). The member's ability to
    act, the scroll being carried, and the checks of `_scroll_read_rejections` come before this. Every kind of scroll
    takes the same check, so the answer is the same for a spell scroll, a cursed scroll, a protection scroll, and a
    map. The call reads state and takes no draw.
    """
    for target_ref in target_refs:
        _, _, refused = _named_spell_target(session, target_ref, in_battle=in_battle, caster_id=member.id)
        if refused is not None:
            return [refused]
    return []


def _read_unidentified_scroll(session, member, instance: MagicItemInstance, command) -> tuple[list[Rejection], list]:
    """Try to read a spell scroll whose spells the party doesn't know, as `UseItem` does outside a battle.

    The SRD's Magic Items page says "The most common way of identifying magic items is by trial and error", and a
    refusal costs nothing, so a refusal that depended on the scroll's spells would let a player learn them for
    free. `_use_scroll` has refused the read already for the facts `_scroll_read_rejections` and
    `_unidentified_read_rejections` check, and every other read is accepted and takes the round a read takes:

    - A reader whose class can't use the scroll casts nothing and spends nothing, and the scroll stays unidentified,
      with `items.scroll.unusable`.
    - A reader whose class can use it reads the spell it names, or its first spell, as an identified scroll is read
      (see `_read_spell_scroll`), when the spell is on the scroll and the mode and targets are ones the cast accepts.
    - Otherwise nothing is cast or spent, and the scroll is identified, with `items.scroll.misread`. That includes a
      reader who can't cast now, such as one who is silenced, because they can still look at the scroll.

    No path draws before it has decided, and the two that cast nothing draw nothing, so a read that misreads takes
    the draws a refused read took before.
    """
    if not _scroll_reader_can_use(member, instance):
        return [], _nothing_happens(session, member, instance, "items.scroll.unusable")
    refused, events = _read_spell_scroll(session, member, instance, command)
    if refused:
        return [], _nothing_happens(session, member, instance, "items.scroll.misread")
    return [], events


def _is_spell_scroll(template) -> bool:
    """Whether a scroll template is a spell scroll, whose reads cast the spells on it.

    The cursed scroll, the protection scrolls, and the treasure maps aren't: a read of one of them resolves in
    `_read_scroll_without_spells`.
    """
    return not template.cursed and template.effect is None and "spell_count" in template.params


def _scroll_read_rejections(session, member, instance: MagicItemInstance, template) -> list[Rejection]:
    """Return why a member can't read a scroll now, from facts the player view shows, or `[]`.

    `UseItem` and a battle's `use_item` declaration both make these checks, after the member's ability to act and
    the scroll being carried, and in this order:

    1. `items.scroll.reader_blind` for a member who is blind. The OSE SRD's Scrolls and Maps page says "A scroll can
       only be used if there is enough light to read by", and a blind reader sees by no light. The cursed scroll's
       curse comes from "looking at the baneful script", and a treasure map is read by sight too, so the refusal
       holds for every kind of scroll.
    2. `exploration.action.requires_light` when the party has no light. Infravision doesn't suffice.
    3. `items.scroll.spent` for a spell scroll with no spells left. Play removes a spent scroll, so only a save made
       elsewhere holds one.
    4. `magic.cast.caster_incapacitated` with the `condition` `silenced` for a silenced member reading an identified
       scroll that is read aloud to work, a protection scroll. The page's protection scroll works by "Reading the
       script aloud". A spell scroll is read aloud too, and its reader takes the cast's own checks. A silenced reader of
       an unidentified protection scroll isn't refused, because the refusal would tell the players its kind (see
       `_read_scroll_without_spells`).

    Every answer rests on the member's conditions, the party's light, or what the view lists of the scroll, so it's the
    same for every scroll the players can't tell apart. The call reads state and takes no draw.
    """
    if has_condition(member, Condition.BLIND):
        return [Rejection(code="items.scroll.reader_blind", params={"character": member.id})]
    light_rejections = _requires_light(session, member, infravision_suffices=False)
    if light_rejections:
        return light_rejections
    if _is_spell_scroll(template) and not _scroll_spells(instance):
        return [Rejection(code="items.scroll.spent", params={"item": instance.instance_id})]
    if instance.identified and _silenced_reader(member, template):
        return [
            Rejection(
                code="magic.cast.caster_incapacitated",
                params={"caster": member.id, "condition": Condition.SILENCED.value},
            )
        ]
    return []


def _silenced_reader(member, template) -> bool:
    """Whether a silenced member reads a scroll without spells that works only when it's read aloud.

    The template's `read_aloud` param marks a scroll that works by being read aloud. A spell scroll has it too, but
    its reader takes the cast's own check of silence, so this is False for it.
    """
    return (
        not _is_spell_scroll(template)
        and bool(template.params.get("read_aloud"))
        and has_condition(member, Condition.SILENCED)
    )


def _use_scroll(session, member, instance: MagicItemInstance, template, command) -> tuple[list[Rejection], list]:
    """Read a scroll as `UseItem` does, outside a battle, or say why it can't be read.

    The checks of `_shown_use_rejections` come first: those of `_scroll_read_rejections`, and for a scroll the party
    hasn't identified, the check of the targets the read names (see `_unidentified_read_rejections`). Nothing else is
    refused for an unidentified scroll. A spell
    scroll is read by `_read_spell_scroll` or `_read_unidentified_scroll`, and any other scroll by
    `_read_scroll_without_spells`, which refuses nothing. A battle's `use_item` declaration makes its own checks
    and calls the readers itself.
    """
    target_refs = command.targets or ((command.target_id,) if command.target_id else ())
    rejections = _shown_use_rejections(
        session,
        member,
        instance,
        template,
        lambda: _unidentified_read_rejections(session, member, target_refs, in_battle=False),
    )
    if rejections:
        return rejections, []
    if _is_spell_scroll(template):
        if not instance.identified:
            return _read_unidentified_scroll(session, member, instance, command)
        return _read_spell_scroll(session, member, instance, command)
    return [], _read_scroll_without_spells(session, member, instance, template)


def _read_scroll_without_spells(session, member, instance: MagicItemInstance, template) -> list[Event]:
    """Read a cursed scroll, a protection scroll, or a treasure map whose checks have passed, and return the events.

    `UseItem` and a battle's `use_item` declaration call it once their checks have passed, and it refuses nothing. A
    silenced reader of an unidentified protection scroll reads it silently: the scroll is identified, nothing is
    conjured or spent, and the read reports `items.scroll.misread`, as a misread spell scroll does.
    """
    if _silenced_reader(member, template):
        return _nothing_happens(session, member, instance, "items.scroll.misread")
    events: list[Event] = []
    if template.cursed:
        # Looking at a cursed scroll curses the reader, whatever their class.
        _remove_instance(member, instance)
        events.extend(_identify_item_events(session, member, instance))
        curse = template.curses[session.streams.get(EFFECTS_STREAM).randbelow(len(template.curses))]
        events.append(
            ItemUsedEvent(
                code="items.scroll.cursed",
                character_id=member.id,
                instance_id=instance.instance_id,
                **_item_name_fields([instance]),
                manual=(f"{curse.name}: {curse.prose}",) if not curse.wired else (),
            )
        )
        if curse.id == "energy_drain":
            from osrlib.core.character import ADVANCEMENT_STREAM
            from osrlib.core.classes import drain_levels

            stream = session.streams.get(ADVANCEMENT_STREAM)
            events.extend(
                _drain_character(
                    session,
                    member,
                    lambda spells: (
                        drain_levels(
                            member,
                            member.definition,
                            levels=1,
                            xp_policy="halfway",
                            stream=stream,
                            spell_catalog=spells,
                        ).events
                    ),
                )
            )
        elif curse.id == "slow_healing":
            # Not a disease: the curse halves healing spells where *cause
            # disease* voids them, so DISEASED (the magical-healing block)
            # would overshoot RAW. Natural healing doubles via the rest-day
            # cadence, magical halves via the modifier.
            slow = EffectDefinition(
                kind="cursed_slow_healing",
                modifiers=(ModifierSpec(kind="magical_healing_half", value=1, from_item=True),),
                params={"healing_rest_days": 2, "item_source": "cursed_scroll"},
            )
            _, attach_events = session.ledger.attach(
                slow, member.id, clock=session.clock, allocator=session.allocator, registry=session.registry()
            )
            events.extend(attach_events)
        return events
    if template.effect is not None and template.effect.kind == "ward":
        stream = session.streams.get(MAGIC_STREAM)
        _remove_instance(member, instance)
        events.extend(_identify_item_events(session, member, instance))
        events.append(
            ItemUsedEvent(
                code="items.scroll.read",
                character_id=member.id,
                instance_id=instance.instance_id,
                **_item_name_fields([instance]),
            )
        )
        params: dict[str, int | str | bool | tuple[int | str, ...]] = {"party_wide": True}
        for key in ("targets", "bars_categories", "bars_template_ids"):
            if key in template.effect.params:
                params[key] = template.effect.params[key]
        for band in template.effect.params.get("bands", ()):
            band_label, _, dice = str(band).partition(":")
            params[f"affected_{band_label.replace('-', '_').replace('+', '_plus')}"] = roll(dice, stream).total
        if template.effect.params.get("all_affected"):
            params["all_affected"] = True
        ward = EffectDefinition(
            kind="protection_ward",
            duration_unit=TimeUnit(str(template.effect.duration_unit)),
            duration_amount=template.effect.duration_amount,
            params=params,
        )
        _, attach_events = session.ledger.attach(
            ward, member.id, clock=session.clock, allocator=session.allocator, registry=session.registry()
        )
        events.extend(attach_events)
        return events
    # The engine resolves no other scroll, like protection from magic or a treasure
    # map. Reading one is allowed, and the event includes its `manual` text for the
    # game to narrate.
    _remove_instance(member, instance)
    events.extend(_identify_item_events(session, member, instance))
    events.append(
        ItemUsedEvent(
            code="items.scroll.read",
            character_id=member.id,
            instance_id=instance.instance_id,
            **_item_name_fields([instance]),
            manual=template.manual,
        )
    )
    return events


def _device_area_events(
    session, member, instance: MagicItemInstance, template, group, *, candidates: list | None = None
) -> list:
    """Resolve a device's area effect (cone or sphere) against one encounter group, or against `candidates`.

    Cones and spheres resolve through the battle footprint rule, and each caught
    target saves per the item's spec. A tactical battle passes the creatures on the area's squares in `candidates`
    instead, and `group` is then unused. Device damage presents `magic` and is
    destructive: the SRD's equipment-destruction examples are all energy-type
    deaths.
    """
    from osrlib.core.combat import DamageSource, deal_damage
    from osrlib.crawl import battle as battle_module

    effect_spec = template.effect
    stream = session.streams.get(MAGIC_STREAM)
    events: list[Event] = []
    if candidates is None:
        candidates = battle_module._area_candidates(
            session,
            group,
            effect_spec.shape,
            dict(effect_spec.dimensions),
            caster_id=member.id,
            damage_element=effect_spec.element if effect_spec.kind == "damage_area" else None,
        )
    for target in candidates:
        # A body in the area, such as a fallen troll under a wand of fire balls, can't save, so it takes full damage.
        body = has_condition(target, Condition.DEAD)
        save = None
        if not body:
            save = saving_throw(
                target,
                SaveCategory(str(effect_spec.save_category)),
                magical=True,
                element=effect_spec.element,
                stream=stream,
            )
            events.extend(save.events)
        if effect_spec.kind == "damage_area":
            source = DamageSource(
                keys=("magic",), element=effect_spec.element, magical=True, kind="device", destructive=True
            )
            result = roll(str(effect_spec.damage_dice), stream)
            if result.total < 1:
                continue
            events.extend(
                deal_damage(
                    target,
                    result.total,
                    source=source,
                    attacker_id=member.id,
                    rolls=result.rolls,
                    clock=session.clock,
                    ruleset=session.ruleset,
                    stream=stream,
                    halved_by_save=save is not None and save.passed,
                )
            )
        else:
            if save is None or save.passed:
                continue
            condition = Condition(str(effect_spec.condition))
            definition = EffectDefinition(
                kind=str(effect_spec.params.get("effect_kind", template.id)),
                duration_unit=TimeUnit(str(effect_spec.duration_unit)),
                duration_amount=effect_spec.duration_amount,
                condition=condition,
                params={"item_source": "device"},
            )
            _, attach_events = session.ledger.attach(
                definition,
                str(getattr(target, "id", target)),
                clock=session.clock,
                allocator=session.allocator,
                registry=session.registry(),
            )
            events.extend(attach_events)
    return events


def _spend_device_charge(instance: MagicItemInstance, template) -> None:
    """Spend one charge, leaving the item inert at zero and emitting no event for it (RAW)."""
    if template.charges_dice is not None and instance.charges_remaining is not None:
        instance.charges_remaining -= 1


def _left_to_referee(template, *, strikes_a_group: bool) -> bool:
    """Return whether a use of a device is one the session leaves to the referee, with the device's `manual` text.

    That's every use of a device with no effect the session resolves. It's also a use of a staff that strikes and
    has other powers, like the staff of power, when the use doesn't strike a group: a `use_item` declaration that
    has no `target_group_id`, or any use outside a battle. The template's `manual_powers` param marks such a staff.

    Args:
        template: The device's template.
        strikes_a_group: Whether the use has a group to strike, a `use_item` declaration's `target_group_id`.
    """
    effect = template.effect
    if effect is None:
        return True
    return effect.kind == "striking" and not strikes_a_group and bool(template.params.get("manual_powers"))


def _device_use_rejections(session, member, instance: MagicItemInstance, template, command):
    """Return why a `UseItem` can't use the device, and what it would act on, as `(rejections, target, group)`.

    These are the checks of an identified device, in this order: `items.use.not_usable` for a class the device's
    `usable_by` leaves out, `items.device.inert` for a charged device with no charges left, then, in an open
    encounter, `items.use.target_required` and `items.use.unknown_target` for an area device whose `target_id`
    names no group that hasn't fled, `items.use.battle_only` for a staff whose only power is its strike, and the
    touch checks of a staff of healing (see `_healing_target`). `target` is the creature a staff of healing touches
    and `group` the group an area device covers, each `None` when the use has none. A device the party hasn't
    identified takes the same checks, but a failure doesn't refuse its use (see `_use_device`). The call reads state
    and takes no draw.
    """
    definition = member.definition
    if not usable_by_class(template, definition):
        return [Rejection(code="items.use.not_usable", params={"item": instance.instance_id})], None, None
    if template.charges_dice is not None and (instance.charges_remaining or 0) <= 0:
        return [Rejection(code="items.device.inert", params={"item": instance.instance_id})], None, None
    effect_spec = template.effect
    referee = _left_to_referee(template, strikes_a_group=False)
    group = None
    if effect_spec is not None and effect_spec.kind in ("damage_area", "condition_area"):
        if session.encounter is not None:
            if command.target_id is None:
                return [Rejection(code="items.use.target_required", params={"item": instance.instance_id})], None, None
            group = next((entry for entry in session.encounter.groups if entry.id == command.target_id), None)
            if group is None or group.fled:
                rejection = Rejection(code="items.use.unknown_target", params={"target": command.target_id or ""})
                return [rejection], None, None
    if effect_spec is not None and effect_spec.kind == "striking" and not referee:
        return [Rejection(code="items.use.battle_only", params={"item": instance.instance_id})], None, None
    target: Any = None
    if effect_spec is not None and effect_spec.kind == "healing":
        target, rejections = _healing_target(session, member, instance, command.target_id)
        if rejections:
            return rejections, None, None
    return [], target, group


def _unidentified_device_rejections(session, member, target_refs, *, in_battle: bool) -> list[Rejection]:
    """Return why a member can't use a device the party hasn't identified on `target_refs`, from what they see, or `[]`.

    The player view names every unidentified rod, staff, or wand by its category alone, so the checks are of the ids
    the use names, and they're the same for every device. `UseItem` passes its `target_id`, and a battle's `use_item`
    declaration its `targets`, after the check of its group (see `battle._unidentified_device_declaration`). Each id
    has to be a party member's or a creature's in a group of the open encounter that hasn't fled (see
    `_party_members._actable_target`), or `items.use.unknown_target` with the id as `target`. `UseItem` also takes
    the id of such a group. A creature that stands and is invisible gets `items.use.invisible_target`, as a staff of
    healing's touch does (see `_healing_target`): outside a battle, a monster or NPC adventurer of the open
    encounter, and in a battle, any creature but the member whose invisibility keeps the party from naming it (see
    `battle._invisible_to_party`). The member's ability to act and the device being carried are checked before this.
    The call reads state and takes no draw.
    """
    from osrlib.crawl.battle import _invisible_to_party

    for target_ref in target_refs:
        target, group = _actable_target(session, target_ref)
        if target is None:
            if (
                not in_battle
                and session.encounter is not None
                and any(entry.id == target_ref and not entry.fled for entry in session.encounter.groups)
            ):
                continue
            return [Rejection(code="items.use.unknown_target", params={"target": target_ref})]
        if target is member or not _stands(target) or not has_condition(target, Condition.INVISIBLE):
            continue
        if _invisible_to_party(session, target, group) if in_battle else group is not None:
            return [Rejection(code="items.use.invisible_target", params={"target": target_ref})]
    return []


def _use_device(session, member, instance: MagicItemInstance, template, command) -> tuple[list[Rejection], list]:
    """Use a rod, staff, or wand as `UseItem` does, outside a battle, or say why it can't be used.

    An identified device takes the checks of `_device_use_rejections`, and any failure refuses the use. A device the
    party hasn't identified is refused only by `_unidentified_device_rejections`, for what the players can see,
    because a refusal that depended on what the device is would tell the players for free which device it is. When
    the device's own checks then fail,
    the use is accepted and does nothing (see `_nothing_happens`), with `items.device.unusable`: it spends no charge,
    and the device stays unidentified. A use that passes activates the device (see `_activate_device`).
    """
    if not instance.identified:
        target_refs = () if command.target_id is None else (command.target_id,)
        refused = _unidentified_device_rejections(session, member, target_refs, in_battle=False)
        if refused:
            return refused, []
        rejections, target, group = _device_use_rejections(session, member, instance, template, command)
        if rejections:
            return [], _nothing_happens(session, member, instance, "items.device.unusable")
        return [], _activate_device(session, member, instance, template, target, group)
    rejections, target, group = _device_use_rejections(session, member, instance, template, command)
    if rejections:
        return rejections, []
    return [], _activate_device(session, member, instance, template, target, group)


def _activate_device(session, member, instance: MagicItemInstance, template, target, group) -> list[Event]:
    """Activate a device whose `UseItem` passed its checks, spend a charge, and return the events.

    The use identifies the device. A staff of healing heals `target`, and an area device covers `group` when the
    use has one. A use the session leaves to the referee (see `_left_to_referee`) has the device's `manual` text.
    """
    effect_spec = template.effect
    referee = _left_to_referee(template, strikes_a_group=False)
    events: list[Event] = []
    events.extend(_identify_item_events(session, member, instance))
    events.append(
        ItemUsedEvent(
            code="items.device.activated",
            character_id=member.id,
            instance_id=instance.instance_id,
            **_item_name_fields([instance]),
            manual=template.manual if referee else (),
        )
    )
    if effect_spec is not None and effect_spec.kind == "healing":
        events.extend(_heal_with_device(session, instance, template, target))
    elif group is not None:
        events.extend(_device_area_events(session, member, instance, template, group))
    _spend_device_charge(instance, template)
    return events


_LIGHT_SWORD = "sword_plus_1_light"
"""The catalog id of the Sword +1, Light, the one sword whose command lit a light before the flaming sword's did."""


def _sword_flames(session, instance_id: str) -> list:
    """The light effects that the command of the sword `instance_id` lit, on whoever they're on.

    A light in a save from before the session recorded the sword's id in the effect's `instance_id` param belongs to
    each Sword +1, Light that the member it's on carries. In those versions only that sword's command lit a light, so
    such a light never belongs to a flaming sword.
    """
    flames = []
    for effect in session.ledger.effects:
        if effect.definition.kind != "light" or effect.definition.params.get("source") != "sword":
            continue
        named = effect.definition.params.get("instance_id")
        if named is None:
            bearer = next((m for m in session.party.members if m.id == effect.target_ref), None)
            sword = bearer.inventory.magic_item(instance_id) if bearer is not None else None
            if sword is not None and sword.template_id == _LIGHT_SWORD:
                flames.append(effect)
        elif named == instance_id:
            flames.append(effect)
    return flames


def _carry_sword_flames(session) -> list[Event]:
    """Keep each commanded sword's light on the member who carries the sword, and return the events.

    The session calls this after every accepted command, so every way a sword changes hands passes through it: a
    give, a take, a battle's `give_item`, a drop, and a referee's removal. `RemoveMember` with `give_to` also
    calls it after the hand-over, before the departing member's effects end. A light whose sword another member now
    carries moves to that member, keeping its effect id. The moving sword is in the event that reports the
    hand-over, and the player view shows the light on its new carrier, so the move adds no event. A light whose
    sword has left the party goes out, with a player-visible `LightEvent` at
    `exploration.light.extinguished` on the member it was on, because the session has no light that burns on a cell
    and lights the party. A light from a save that names no sword stays where it is. The call takes no draw.
    """
    events: list[Event] = []
    for effect in list(session.ledger.effects):
        if effect.definition.kind != "light" or effect.definition.params.get("source") != "sword":
            continue
        instance_id = effect.definition.params.get("instance_id")
        if not isinstance(instance_id, str):
            continue
        holder = next((m for m in session.party.members if m.inventory.magic_item(instance_id) is not None), None)
        if holder is None:
            bearer = effect.target_ref
            events.extend(session.ledger.release(effect.effect_id, session.registry()))
            events.append(LightEvent(code="exploration.light.extinguished", character_id=bearer, source="sword"))
        elif holder.id != effect.target_ref:
            effect.target_ref = holder.id
    return events


def _sword_burns(session, instance: MagicItemInstance) -> bool:
    """Whether the flame or light that a sword's command lights burns now."""
    return bool(_sword_flames(session, instance.instance_id))


def _toggle_sword_light(session, member, instance: MagicItemInstance, template) -> tuple[list[Rejection], list]:
    """The command toggle of a sword whose effect is a `light`: the Sword +1, Light, and the Sword +1, Flaming.

    The command lights the sword, or puts it out when it burns, through the light-effect machinery. The light is an
    effect on the bearer whose `instance_id` param names the sword, so `_carry_sword_flames` keeps it with the sword.
    The SRD gives the light no duration ("The sword blazes until commanded to cease"), so the effect has none. The
    command identifies the sword, as any first use of an item does.
    """
    events: list[Event] = []
    events.extend(_identify_item_events(session, member, instance))
    active = [effect for effect in _sword_flames(session, instance.instance_id) if effect.target_ref == member.id]
    if active:
        for effect in active:
            events.extend(session.ledger.release(effect.effect_id, session.registry()))
        events.append(LightEvent(code="exploration.light.extinguished", character_id=member.id, source="sword"))
        return [], events
    definition = EffectDefinition(
        kind="light",
        params={
            "source": "sword",
            "instance_id": instance.instance_id,
            "light_radius_feet": int(template.effect.params.get("light_radius_feet", 30)),
            "brightness": "flame",
        },
    )
    _, attach_events = session.ledger.attach(
        definition, member.id, clock=session.clock, allocator=session.allocator, registry=session.registry()
    )
    events.extend(attach_events)
    events.append(LightEvent(code="exploration.light.lit", character_id=member.id, source="sword"))
    return [], events


def _unidentified_item_answers(instance: MagicItemInstance, template) -> bool:
    """Whether a use of the item takes the path of an unidentified item that `_use_unidentified_item` resolves.

    That's an item the party hasn't identified whose category has no use of its own: a sword, any other magic
    weapon, armour or a shield, a ring, or a miscellaneous item. A potion, a scroll, and a rod, staff, or wand have
    their own uses and their own checks. The player view names such an item only by its category or by the weapon
    or armour underneath it, so one rule covers all of them: whether the command is accepted depends only on the
    category, which the view shows, and the players find out what the item does by trying it.
    """
    return not instance.identified and template.category not in (
        MagicItemCategory.POTION,
        MagicItemCategory.SCROLL,
        MagicItemCategory.ROD,
        MagicItemCategory.STAFF,
        MagicItemCategory.WAND,
    )


def _nothing_happens(session, member, instance: MagicItemInstance, code: str) -> list[Event]:
    """Report a command of an unidentified item, or a read of an unidentified scroll, that puts nothing to work.

    The command is accepted and costs what a real one costs, and nothing is cast, conjured, or spent. The
    `ItemUsedEvent`'s code says what the member learned, and the call identifies the item only when the member learned
    what it is:

    - `items.item.no_effect`: a command of an item other than a potion, a scroll, or a device that has no power a
      command sets off. Nothing happens, and the item stays unidentified.
    - `items.scroll.unusable`: a read of a spell scroll whose list the reader's class can't use. The reader sees only
      script of a kind they can't use, and the scroll stays unidentified.
    - `items.scroll.misread`: a read of a scroll the reader has read and learned without putting it to work: a spell
      scroll whose cast can't take the read, or a protection scroll read by a silenced member. The scroll is identified
      first.
    - `items.device.unusable`: a use of a rod, staff, or wand that the device's own checks refuse: the member's class
      can't use it, it has no charges left, it works only in a battle, or it can't act on what the use names. Nothing
      is spent, and the device stays unidentified.

    The event names the item by the name the player view gives it after the call. The call draws nothing.
    """
    events: list[Event] = []
    if code == "items.scroll.misread":
        events.extend(_identify_item_events(session, member, instance))
    events.append(
        ItemUsedEvent(
            code=code, character_id=member.id, instance_id=instance.instance_id, **_item_name_fields([instance])
        )
    )
    return events


def _shown_use_rejections(
    session, member, instance: MagicItemInstance, template, target_rejections: Callable[[], list[Rejection]]
) -> list[Rejection]:
    """Return why a member can't read the scroll or command the unidentified item, from what the players know, or `[]`.

    `UseItem` and a battle's `use_item` declaration both call it, after the checks of the member's ability to act and
    the item being carried, for a scroll of any kind and for an unidentified item that `_unidentified_item_answers`
    accepts. `UseItem` makes the ability check with `_party_members._member_able`, which refuses a confused member,
    and a frightened one while an encounter is open, before anything about the item. In a battle the declaration's own
    checks come first: a frightened member may only retreat, and a confused member's use is voided when the round's
    confusion save fails.

    A scroll takes the checks of `_scroll_read_rejections`, its reader's sight, the light, a spent scroll, and a
    silenced reader of an identified protection scroll, and then, while the party hasn't identified it, the check of
    the targets the read names, which the caller passes as `target_rejections` because a battle names targets by its
    own rules. An unidentified item of any other kind takes no further check, because the player view shows
    nothing more of it than its category. Every answer is the same for every item the players can't tell apart. The
    call reads state and takes no draw.
    """
    if template.category is not MagicItemCategory.SCROLL:
        return []
    rejections = _scroll_read_rejections(session, member, instance, template)
    if rejections or instance.identified:
        return rejections
    return target_rejections()


def _use_ends_invisibility(template, events: list[Event]) -> bool:
    """Whether a battle's item use, which produced `events`, ends the member's invisibility.

    The OSE SRD's Invisibility page says "If the subject attacks or casts a spell, the invisibility is broken". A use
    that puts a power of the item to work ends it, whether the session resolves the power or leaves it to the referee:
    a spell read from a spell scroll, which spends the spell whether it takes effect or fizzles, a protection scroll's
    circle, and a rod's, staff's, or wand's power. The session can't tell whether a power it leaves to the referee is
    an attack, and a referee can give back an invisibility that ended wrongly with `SetMemberCondition`, but can't end
    one that wrongly lasted. A use where nothing happens leaves the member invisible: `items.item.no_effect`,
    `items.scroll.unusable`, `items.scroll.misread`, `items.scroll.fizzled`, and `items.device.unusable`. So do a
    treasure map, a cursed scroll, whose curse falls on the reader, a potion, and a sword's light. A staff's charged
    strike is a blow, and `_resolve_strike` ends invisibility for it.

    Args:
        template: The item's template.
        events: What the use produced, from `battle._resolve_magic_item_use`.
    """
    codes = {event.code for event in events if isinstance(event, ItemUsedEvent)}
    if template.category is MagicItemCategory.SCROLL:
        # The spell scrolls and the protection scrolls work by being read aloud (see `_silenced_reader`).
        return "items.scroll.read" in codes and bool(template.params.get("read_aloud"))
    if template.category in (MagicItemCategory.ROD, MagicItemCategory.STAFF, MagicItemCategory.WAND):
        return "items.device.activated" in codes
    return False


def _use_unidentified_item(session, member, instance: MagicItemInstance, template) -> list[Event]:
    """Command an item that `_unidentified_item_answers` accepts, as `UseItem` and a battle's `use_item` do.

    The SRD's Magic Items page says "The most common way of identifying magic items is by trial and error", and a
    refusal costs nothing, so a refusal that depended on what the item is would tell the players for free whether
    it has a power a command sets off. Every such command is accepted and takes what a real command takes: the
    round outside a battle, and the member's action in one. An item whose effect is a `light`, as the Sword +1, Light
    and the Sword +1, Flaming have, lights and is identified (see `_toggle_sword_light`). Any other item does nothing
    and stays unidentified (see `_nothing_happens`). Neither draws. A battle's magic phase also resolves here
    the use of a worn item that a monster's attack identified after the round was accepted, so the declaration still
    ends in its event.
    """
    if template.effect is not None and template.effect.kind == "light":
        return _toggle_sword_light(session, member, instance, template)[1]
    return _nothing_happens(session, member, instance, "items.item.no_effect")


def _handle_use_item(session, command: UseItem) -> tuple[list[Rejection], list[Event]]:
    member, rejections = _member_able(session, command.character_id)
    if rejections:
        return rejections, []
    instance = member.inventory.magic_item(command.item_id)
    if instance is None:
        return [Rejection(code="exploration.item.not_carried", params={"item": command.item_id})], []
    template = magic_item_template(instance)
    if template.category is MagicItemCategory.POTION:
        drinker, rejections = _potion_drinker(session, member, instance, command.target_id)
        events = [] if drinker is None else _use_potion(session, member, drinker, instance, template)
    elif template.category is MagicItemCategory.SCROLL:
        rejections, events = _use_scroll(session, member, instance, template, command)
    elif template.category in (MagicItemCategory.ROD, MagicItemCategory.STAFF, MagicItemCategory.WAND):
        rejections, events = _use_device(session, member, instance, template, command)
    elif _unidentified_item_answers(instance, template):
        rejections = _shown_use_rejections(session, member, instance, template, list)
        events = [] if rejections else _use_unidentified_item(session, member, instance, template)
    elif template.effect is not None and template.effect.kind == "light":
        rejections, events = _toggle_sword_light(session, member, instance, template)
    else:
        return [Rejection(code="items.use.not_usable", params={"item": command.item_id})], []
    if rejections:
        return rejections, []
    if session.mode is SessionMode.ENCOUNTER:
        from osrlib.crawl import encounter as encounter_module

        if _attacked_monsters(session, events):
            events.extend(encounter_module._take_as_attack(session))
        events.extend(encounter_module._pass_round(session))
    else:
        events.extend(session.advance_rounds(1))
    return [], events


_ATTACK_EVENTS = (DamageDealtEvent, DeathEvent, ConditionGainedEvent, SavingThrowRolledEvent)
"""The events about a monster that make the item use behind them an attack on it. A *disintegrate* or a *death spell*
kills with no damage event, and a save that holds leaves nothing but its roll."""


def _attacked_monsters(session, events: list[Event]) -> bool:
    """Whether an item use outside a battle, which produced `events`, attacked the open encounter's monsters.

    A use that damaged a monster, killed it, put a condition on it, or made it roll a saving throw did, whether or not
    the save held (see the adaptations register). The call draws nothing.
    """
    if session.encounter is None:
        return False
    monster_ids = {monster_id for group in session.encounter.groups for monster_id in group.monster_ids}
    return any(isinstance(event, _ATTACK_EVENTS) and event.target_id in monster_ids for event in events)

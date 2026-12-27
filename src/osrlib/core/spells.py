"""Spell memorization, casting, spell resolution, and turning undead.

The functions in this module run the magic rules: preparing spells for the day, casting them,
resolving what they do, and turning undead. The functions that act on a caster change the caster and the effects
ledger in place and return events, and the functions named `validate_` change nothing. Everything
here runs without a game session, and every random draw comes from a seeded RNG stream you pass in.

The module uses these terms:

- A caster's *spell slots* are how many spells of each spell level they can prepare. They are the
  `spell_slots` of the progression row for the caster's level in their
  [`ClassDefinition`][osrlib.core.classes.ClassDefinition].
- A *memorized copy* is one prepared spell, a [`MemorizedSpell`][osrlib.core.spells.MemorizedSpell].
  Casting a spell spends one copy.
- A *mode* is one castable usage of a spell, a [`SpellMode`][osrlib.core.spells.SpellMode]. A spell
  page that prints two numbered usages has two modes.
- The *effects ledger* is the [`EffectsLedger`][osrlib.core.effects.EffectsLedger] that contains what
  a cast leaves running, like a condition or a timed bonus. Its
  [`advance`][osrlib.core.effects.EffectsLedger.advance] method counts each effect down and
  releases it when it ends.

The members, in the order you use them:

- [`load_spells`][osrlib.data.load_spells] returns the
  [`SpellCatalog`][osrlib.core.spells.SpellCatalog]. Its
  [`get`][osrlib.core.spells.SpellCatalog.get] takes a spell id and returns a
  [`SpellTemplate`][osrlib.core.spells.SpellTemplate], and its
  [`by_list`][osrlib.core.spells.SpellCatalog.by_list] returns the spells of one class's list.
- [`caster_profile`][osrlib.core.spells.caster_profile] takes a class definition and returns its
  [`CasterProfile`][osrlib.core.spells.CasterProfile], or `None` for a class that casts nothing.
- [`add_spell_to_book`][osrlib.core.spells.add_spell_to_book] writes a spell into an arcane
  caster's spell book and returns a [`SpellBookResult`][osrlib.core.spells.SpellBookResult].
  [`open_book_capacity`][osrlib.core.spells.open_book_capacity] returns the room left at each
  spell level.
- [`memorize_spells`][osrlib.core.spells.memorize_spells] takes a list of memorized copies,
  replaces the caster's prepared list, and returns a
  [`MemorizationResult`][osrlib.core.spells.MemorizationResult].
- [`validate_cast`][osrlib.core.spells.validate_cast] takes the caster, a template, a mode key,
  the targets, and a [`CastContext`][osrlib.core.spells.CastContext], and returns the reasons the
  cast is illegal.
- [`cast_spell`][osrlib.core.spells.cast_spell] spends a memorized copy, resolves the mode, and
  returns a [`CastResult`][osrlib.core.spells.CastResult].
- [`validate_scroll_cast`][osrlib.core.spells.validate_scroll_cast] and
  [`cast_from_scroll`][osrlib.core.spells.cast_from_scroll] do the same for a spell read off a
  scroll, at the caster level [`minimum_caster_level`][osrlib.core.spells.minimum_caster_level]
  returns.
- [`disrupt_casting`][osrlib.core.spells.disrupt_casting] removes a copy from a caster whose spell
  was disrupted before they could cast it.
- [`pop_mirror_image`][osrlib.core.spells.pop_mirror_image] removes one of a caster's mirror
  images when an attack is aimed at them.
- [`forget_excess_memorized`][osrlib.core.spells.forget_excess_memorized] removes the copies a
  caster has no slots for after losing levels.
- [`validate_turn_undead`][osrlib.core.spells.validate_turn_undead] and
  [`turn_undead`][osrlib.core.spells.turn_undead] check and run a cleric's attempt to turn undead,
  which returns a [`TurnUndeadResult`][osrlib.core.spells.TurnUndeadResult].

A template's fields contain the rest as models you read: one
[`SpellMode`][osrlib.core.spells.SpellMode] per mode, each with a
[`TargetingSpec`][osrlib.core.spells.TargetingSpec], a [`SaveSpec`][osrlib.core.spells.SaveSpec],
and a [`SpellEffect`][osrlib.core.spells.SpellEffect], and the
[`ReversedForm`][osrlib.core.spells.ReversedForm],
[`DurationSpec`][osrlib.core.spells.DurationSpec], and
[`RangeSpec`][osrlib.core.spells.RangeSpec]. [`EFFECT_KINDS`][osrlib.core.spells.EFFECT_KINDS]
lists what an effect can do, and [`MAGIC_STREAM`][osrlib.core.spells.MAGIC_STREAM] is the name of
the RNG stream for spell draws. Every model in this module is frozen: assigning to one of its fields raises
`pydantic.ValidationError`.

In a game session, you execute commands instead of calling these functions, and the crawl layer,
the [`osrlib.crawl`][osrlib.crawl] package, calls them after the session's checks pass.
[`PrepareSpells`][osrlib.crawl.commands.PrepareSpells] requires a night's sleep before
preparation, [`UseItem`][osrlib.crawl.commands.UseItem] lets a character read a scroll only when there's
light to read by, and [`LearnSpell`][osrlib.crawl.commands.LearnSpell],
[`CastSpell`][osrlib.crawl.commands.CastSpell], and
[`TurnUndead`][osrlib.crawl.commands.TurnUndead] check the session's mode. Call this module's
functions directly when you run the rules yourself.

The OSE SRD's spell pages compile into the catalog of
[`SpellTemplate`][osrlib.core.spells.SpellTemplate] models. A template has the page's printed
duration, range, and text, and one mode per castable usage. Each mode has its targeting, its saving
throw, and, when osrlib resolves the mode itself, the effect that casting runs. A mode osrlib
doesn't resolve is marked `manual=True` and has the SRD's text. Casting a manual mode still spends
the copy and returns the cast event, and you decide what happens.

A reversible spell's reverse, like *cause light wounds* for *cure light wounds*, isn't a separate
catalog entry. It's the template's `reversed_form`, a
[`ReversedForm`][osrlib.core.spells.ReversedForm]. A spell the SRD prints twice, once on a cleric
page and once on a magic-user page with different rules, is two entries: the cleric one has the id
suffix `_c` and the magic-user one `_mu`, like `light_c` and `light_mu`.

Casters are [`Caster`][osrlib.core.creature.Caster] values, which a
[`Character`][osrlib.core.character.Character] satisfies and a monster doesn't. Targets are
[`Creature`][osrlib.core.creature.Creature] values, which characters and
[`MonsterInstance`][osrlib.core.monsters.MonsterInstance] objects satisfy, or location strings for
effects you attach to places rather than to creatures.

Every random draw made while a spell resolves comes from the
[`MAGIC_STREAM`][osrlib.core.spells.MAGIC_STREAM] stream: targeting dice, damage dice, touch
attack rolls, the targets' saving throws, *dispel magic*'s survival rolls, and both turning
rolls. Spell results and combat draws therefore replay independently of each other. Draws made
for an attached effect, like a duration rolled as it attaches or a charmed creature's later
saving throws to break free, come from the [`EFFECTS_STREAM`][osrlib.core.effects.EFFECTS_STREAM]
stream.

Typical usage:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.clock import GameClock
from osrlib.core.effects import EFFECTS_STREAM, EffectsLedger
from osrlib.core.monsters import IdAllocator
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MAGIC_STREAM, MemorizedSpell, cast_spell, caster_profile, memorize_spells
from osrlib.data import load_classes, load_spells

rules = Ruleset()
streams = RngStreams(master_seed=7)
catalog = load_spells()
definition = load_classes().get("cleric")

aldis = create_character(
    name="Aldis",
    class_id="cleric",
    alignment=Alignment.LAWFUL,
    ruleset=rules,
    stream=streams.get(CHARACTER_CREATION_STREAM),
).character
aldis.id = "pc-1"
aldis.level = 2  # a 2nd-level cleric has one first-level slot

# Prepare the day's list, then cast the spell to heal the caster.
prepared = memorize_spells(aldis, definition, catalog, [MemorizedSpell(spell_id="cure_light_wounds")])
assert prepared.accepted
aldis.current_hp = 1
result = cast_spell(
    aldis,
    catalog.get("cure_light_wounds"),
    "heal",
    profile=caster_profile(definition),
    targets=[aldis],
    ledger=EffectsLedger(),
    clock=GameClock(),
    allocator=IdAllocator(),
    registry={"pc-1": aldis},
    ruleset=rules,
    stream=streams.get(MAGIC_STREAM),
    effects_stream=streams.get(EFFECTS_STREAM),
)
assert result.affected_ids == ("pc-1",)
assert aldis.current_hp == aldis.max_hp  # healing never exceeds the normal maximum
assert aldis.memorized_spells == ()  # the cast spent the copy
```
"""

# Import direction: the data loaders import these models and character.py imports
# the loaders, so this module must never import character.py. Casting, memorization,
# and turning therefore take their caster as the `Caster` protocol, which a character
# satisfies, and character.py imports MemorizedSpell from here, never the reverse.

from collections.abc import Callable, Mapping, Sequence
from typing import Annotated, Any, Literal

from pydantic import ConfigDict, Field, ValidationError, field_validator, model_validator

from osrlib.core._arguments import _require_bool, _require_collaborators, _require_sequence
from osrlib.core._descriptions import _StrEnum
from osrlib.core._params import (
    _dice_param,
    _flag_param,
    _optional_whole_number_param,
    _save_category_param,
    _time_unit_param,
    _whole_number_param,
)
from osrlib.core.abilities import AbilityScore
from osrlib.core.alignment import Alignment
from osrlib.core.classes import ClassDefinition
from osrlib.core.clock import ROUNDS_PER_DAY, GameClock, TimeUnit
from osrlib.core.combat import (
    MELEE_REACH_FEET,
    AttackContext,
    DamageSource,
    SaveCategory,
    TargetingMode,
    _absorbed,
    _scaled_feet,
    _select_from,
    apply_healing,
    attack_roll,
    check_immunity,
    deal_damage,
    destroy_equipment,
    effective_hd,
    saving_throw,
    select_targets,
)
from osrlib.core.creature import Caster, Creature
from osrlib.core.dice import _MAX_MODIFIER, DiceExpression, _lowest_total, parse, roll
from osrlib.core.effects import (
    _NONMAGICAL_FEAR_PARAM,
    ActiveCondition,
    ActiveEffect,
    ActiveModifier,
    Condition,
    EffectDefinition,
    EffectsLedger,
    ModifierSpec,
    has_condition,
    kill,
    remove_condition,
)
from osrlib.core.events import (
    EffectTickedEvent,
    Event,
    HitPointsReportedEvent,
    MagicDispelledEvent,
    MirrorImageDestroyedEvent,
    PreparedSpell,
    SpellBookUpdatedEvent,
    SpellCastEvent,
    SpellDisruptedEvent,
    SpellForgottenEvent,
    SpellsMemorizedEvent,
    TurningTypeOutcome,
    UndeadTurnedEvent,
)
from osrlib.core.frozen import FrozenMap, _Model
from osrlib.core.monsters import MonsterTemplate, _id_words
from osrlib.core.rng import RngStream, StreamName
from osrlib.core.ruleset import Ruleset
from osrlib.core.tables import turning_column
from osrlib.core.validation import Rejection
from osrlib.errors import ContentValidationError

__all__ = [
    "CastContext",
    "CastResult",
    "CasterProfile",
    "DOOR_EFFECTS",
    "DurationSpec",
    "EFFECT_KINDS",
    "MAGIC_STREAM",
    "ManualTarget",
    "MemorizationResult",
    "MemorizedSpell",
    "RangeSpec",
    "ReversedForm",
    "SaveSpec",
    "SpellBookResult",
    "SpellCatalog",
    "SpellEffect",
    "SpellMode",
    "SpellTemplate",
    "TargetingSpec",
    "TurnUndeadResult",
    "add_spell_to_book",
    "cast_from_scroll",
    "cast_spell",
    "caster_profile",
    "disrupt_casting",
    "forget_excess_memorized",
    "memorize_spells",
    "minimum_caster_level",
    "open_book_capacity",
    "pop_mirror_image",
    "turn_undead",
    "validate_cast",
    "validate_scroll_cast",
    "validate_turn_undead",
]

MAGIC_STREAM = StreamName.MAGIC
"""The name of the RNG stream that every draw made while a spell resolves comes from.

Pass `streams.get(MAGIC_STREAM)` as the `stream` argument of
[`cast_spell`][osrlib.core.spells.cast_spell],
[`cast_from_scroll`][osrlib.core.spells.cast_from_scroll], and
[`turn_undead`][osrlib.core.spells.turn_undead], where `streams` is an
[`RngStreams`][osrlib.core.rng.RngStreams]. The draws on it are targeting dice, damage dice,
touch attack rolls, the targets' saving throws, *dispel magic*'s survival rolls, and both
turning rolls.

Because magic has a separate stream, a replay reproduces a spell result even after the combat
draws around it have changed, and the reverse. Draws made for an attached effect come from
[`EFFECTS_STREAM`][osrlib.core.effects.EFFECTS_STREAM] instead, so pass that stream as
`effects_stream` rather than this one.
"""

EFFECT_KINDS = frozenset(
    {"damage", "heal", "cure", "condition", "modifiers", "kill", "restore_life", "dispel", "attach_only", "door"}
)
"""The effect kinds osrlib can resolve when a spell is cast.

[`SpellEffect.kind`][osrlib.core.spells.SpellEffect.kind] must be one of these, so a spell you
write yourself has to use one of these behaviors, or have its mode marked
[`manual`][osrlib.core.spells.SpellMode.manual] and left to you. Each kind is a branch of
osrlib's resolution code, so a new kind needs a change to osrlib, not only new data.

- `damage`: casting rolls damage dice against each target.
- `heal`: casting rolls healing dice for each target.
- `cure`: casting releases the effects that put named conditions on a target, or effects of named
  kinds.
- `condition`: casting attaches an effect that puts a condition on each target.
- `modifiers`: casting attaches an effect that gives each target bonuses or penalties.
- `attach_only`: casting attaches an effect with no condition, as for *light*, *fly*, and *mirror
  image*.
- `kill`: casting kills each target, as for *death spell* and *disintegrate*.
- `restore_life`: casting brings a dead character back, as for *raise dead*.
- `dispel`: casting releases magical effects, as for *dispel magic*.
- `door`: casting acts on a door, as for *knock*, *hold portal*, and *wizard lock*. Each target is a door reference,
  a location string that starts with `door:`, as [`door_ref`][osrlib.crawl.dungeon.door_ref] in the crawl builds it.
  The kernel counts each target as affected and changes nothing, and a crawl session applies the effect that the
  `door_effect` param names to the door's state. Outside a session, you apply it yourself.
"""

DOOR_EFFECTS = frozenset({"knock", "hold_portal", "wizard_lock"})
"""The values of a `door` effect's `door_effect` param, which say what a crawl session does to the door.

- `knock`: open the door, whether it's locked, stuck, or held, as *knock* does.
- `hold_portal`: hold the door shut for the spell's duration, as *hold portal* does, rolled or fixed as the spell's
  duration line says, with its per-level bonus.
- `wizard_lock`: lock the door by magic for good, as *wizard lock* does.
"""

_DOOR_REF_PREFIX = "door:"
"""The start of a door reference, the target of a `door` effect."""


class DurationSpec(_Model):
    """How long a spell lasts, parsed out of the printed duration line.

    Read one from [`SpellTemplate.duration_spec`][osrlib.core.spells.SpellTemplate.duration_spec],
    or from [`ReversedForm.duration_spec`][osrlib.core.spells.ReversedForm.duration_spec] when the
    reverse lasts a different length. Casting reads it for you and turns it into the duration of
    the effect it attaches to the ledger. You need this model when you show a spell, sort or filter
    spells by how long they last, or write a spell of your own.

    The printed line is the template's `duration`, and that's what you show a player. A printed
    duration that has no structure osrlib can read, like `"Special"`, is stored here as
    `kind="special"` with no other field set.

    Constructing one raises `pydantic.ValidationError` when `dice` isn't a valid dice expression,
    or when a `fixed` duration has no `unit`, or has no `amount`, `dice`, or `per_level`. It raises the same
    error for `dice` with a multiplier, such as `"1d6×10"`, together with a `per_level` bonus, because casting
    adds the bonus to the dice's modifier, before the multiplier.

    Examples:
        ```python
        from osrlib.core.clock import TimeUnit
        from osrlib.data import load_spells

        catalog = load_spells()
        light = catalog.get("light_mu")
        assert light.duration == "6 turns +1 per level"  # the printed line
        spec = light.duration_spec
        assert (spec.kind, spec.unit, spec.amount, spec.per_level) == ("fixed", TimeUnit.TURN, 6, 1)
        # So a 3rd-level caster's light lasts 6 + 1 * 3 turns.
        assert catalog.get("cure_light_wounds").duration_spec.kind == "instant"
        ```
    """

    model_config = ConfigDict(frozen=True)

    kind: Literal["instant", "permanent", "concentration", "fixed", "special"]
    """Which kind of duration this is.

    - `instant`: the spell resolves and is over.
    - `permanent`: the effect never ends on its own.
    - `concentration`: the effect lasts while the caster concentrates. Casting attaches it with no
      end, and you release it from the ledger when the caster stops.
    - `fixed`: a length counted in `unit`.
    - `special`: the printed line has no structure osrlib can read. Casting attaches the effect
      with no end, and you release it when the printed line describes.
    """

    unit: TimeUnit | None = None
    """The time unit a `fixed` duration counts in: rounds, turns, or days. `None` on every other kind.

    See [`TimeUnit`][osrlib.core.clock.TimeUnit].
    """

    amount: int | None = None
    """How many `unit` a `fixed` duration lasts, before the per-level bonus.

    `None` when the length is rolled with `dice`. When `amount` and `dice` are both `None`, the
    length is `per_level` times the caster's level.
    """

    dice: str | None = None
    """A dice expression for a rolled length, in place of `amount`.

    *Sleep* lasts `"4d4"` turns. osrlib rolls the dice on the effects stream when the effect attaches.
    """

    per_level: int = 0
    """How many extra `unit` the duration lasts per caster level.

    Casting adds it to `amount`, or to the modifier of `dice`. *Light* prints `6 turns +1 per
    level`, so `amount` is 6 and `per_level` is 1, and a 3rd-level caster's light lasts 9 turns.
    """

    concentration_cap_unit: TimeUnit | None = None
    """The unit of the longest a `concentration` duration can last, when the page prints a limit.

    *Insect plague* prints `Concentration (up to 1 day)`, so this is days and
    `concentration_cap_amount` is 1. `None` when the page prints no limit. Casting doesn't apply the
    limit.
    """

    concentration_cap_amount: int | None = None
    """How many `concentration_cap_unit` a `concentration` duration can last. `None` when the page prints no limit."""

    @field_validator("dice")
    @classmethod
    def _dice_must_parse(cls, value: str | None) -> str | None:
        if value is not None:
            parse(value)
        return value

    @model_validator(mode="after")
    def _fixed_durations_carry_a_length(self) -> DurationSpec:
        if self.kind == "fixed":
            if self.unit is None:
                raise ValueError("a fixed duration needs a unit")
            if self.amount is None and self.dice is None and self.per_level == 0:
                raise ValueError("a fixed duration needs an amount, dice, or a per-level bonus")
        if self.dice is not None and self.per_level != 0 and parse(self.dice).multiplier != 1:
            # Casting adds the bonus to the dice's modifier, which the multiplier would multiply too.
            raise ValueError("a dice duration with a multiplier can't have a per-level bonus")
        return self


class RangeSpec(_Model):
    """How far a spell reaches, parsed out of the printed range line.

    Read one from [`SpellTemplate.range_spec`][osrlib.core.spells.SpellTemplate.range_spec].
    [`validate_cast`][osrlib.core.spells.validate_cast] reads it for you, but only when you pass
    the distance to the target in
    [`CastContext.distance_feet`][osrlib.core.spells.CastContext.distance_feet]. osrlib has no map,
    so with no distance there's no range check. Read this model yourself when you draw a range
    indicator, filter spells by reach, or decide which targets to offer.

    The printed line is the template's `range`, and that's what you show a player. A printed range
    with no structure osrlib can read, like `"Appears in the caster’s presence"`, is stored as
    `kind="special"` with no distance.

    Examples:
        ```python
        from osrlib.data import load_spells

        catalog = load_spells()
        assert catalog.get("fire_ball").range == "240’"
        fire_ball = catalog.get("fire_ball").range_spec
        assert (fire_ball.kind, fire_ball.feet) == ("feet", 240)
        assert catalog.get("cure_light_wounds").range_spec.kind == "touch"
        ```
    """

    model_config = ConfigDict(frozen=True)

    kind: Literal["caster", "touch", "feet", "yards", "per_level", "special"]
    """Which kind of range this is.

    - `caster`: the spell affects only the caster.
    - `touch`: the spell affects a creature the caster touches, which can be the caster. It reaches 5', as far
      as a melee attack ([`MELEE_REACH_FEET`][osrlib.core.combat.MELEE_REACH_FEET]), so `validate_cast` refuses
      a touch spell at a `distance_feet` beyond that with `magic.cast.out_of_range`.
    - `feet` and `yards`: a fixed distance, in `feet`.
    - `per_level`: a distance that grows with caster level.
    - `special`: the printed line has no structure osrlib can read.
    """

    feet: int | None = None
    """The distance in feet, for the `feet`, `yards`, and `per_level` kinds. `None` on the other kinds.

    Yards are converted, so a range printed as 240 yards is 720 here. On a `per_level` range this is
    the distance before the per-level bonus, and it is `None` when the printed range is only a
    distance per level, like `10’ per level`.
    """

    per_level_feet: int | None = None
    """Extra feet of reach per caster level on a `per_level` range. `None` on the other kinds.

    A range printed `60’ +10’ per level` is `feet` 60 and `per_level_feet` 10, so a 5th-level caster
    reaches 110 feet.
    """


class TargetingSpec(_Model):
    """Who one castable usage of a spell can hit, and how many of them.

    Read one from [`SpellMode.targeting`][osrlib.core.spells.SpellMode.targeting] to find out how
    many targets to collect before you call [`cast_spell`][osrlib.core.spells.cast_spell]. `mode` is
    the [`TargetingMode`][osrlib.core.combat.TargetingMode] that
    [`select_targets`][osrlib.core.combat.select_targets] also uses, and the other fields are the
    numbers that size and limit it for this spell.

    The targets you pass to casting are candidates, not the final list. Casting drops the ones the
    mode can't affect and then applies `mode` to the rest, so an ineligible creature in the list
    uses up no Hit Dice and no place in a group. An ineligible target is therefore an outcome of the
    cast rather than a reason to refuse it. If no candidate is eligible, casting returns a
    [`CastResult`][osrlib.core.spells.CastResult] with `no_effect` set, and the memorized copy is
    still spent.

    Constructing one raises `pydantic.ValidationError` when `count_dice` or `hd_budget_dice` isn't
    a valid dice expression, and when the targeting could pick nobody:

    - `count` is below 1.
    - The mode is `up_to_n`, and `count_dice` can roll a total below 1.
    - The mode is `hd_budget`, and `hd_budget_dice` is `None` or can roll a total below 1.

    `up_to_n` targeting with neither `count` nor `count_dice` builds, because *magic missile*'s
    targeting has neither: the caster's level sets how many missiles it shoots.
    [`SpellMode`][osrlib.core.spells.SpellMode] refuses that targeting in an automated mode whose
    effect has no `missiles_base` param.

    Examples:
        ```python
        from osrlib.core.combat import TargetingMode
        from osrlib.data import load_spells

        sleep = load_spells().get("sleep").mode("hd_budget").targeting
        assert sleep.mode is TargetingMode.HD_BUDGET
        assert (sleep.hd_budget_dice, sleep.hd_cap) == ("2d8", 4)

        fire_ball = load_spells().get("fire_ball").mode("damage").targeting
        assert fire_ball.mode is TargetingMode.AREA
        assert (fire_ball.shape, fire_ball.dimensions) == ("sphere", {"radius_feet": 20})
        ```
    """

    model_config = ConfigDict(frozen=True)

    mode: TargetingMode
    """Which targeting mode the spell's mode uses, and so how many targets you pass.

    - `self`: no targets. The spell affects the caster.
    - `single`: exactly one target.
    - `up_to_n`: a group, sized by `count` or `count_dice`. *Magic missile* is the exception: it
      takes exactly one target per missile, and the same target can appear more than once.
    - `hd_budget`: as many creatures as a rolled pool of Hit Dice pays for.
    - `area`: every candidate you pass, which should be the creatures inside the area.
    - `gaze`: every candidate you pass, for a gaze that reaches everyone engaged with the gazer.
    """

    count: int | None = Field(default=None, ge=1)
    """The fixed size of an `up_to_n` group, when the page prints a number rather than dice. At least 1."""

    count_dice: str | None = None
    """The dice rolled when the spell is cast to size an `up_to_n` group, on the magic stream.

    *Hold person*'s group mode is `"1d4"` and *charm monster*'s is `"3d6"`. In the `up_to_n` mode, the
    lowest total the dice can roll is at least 1.
    """

    hd_budget_dice: str | None = None
    """The dice rolled to size an `hd_budget` pool, like `"2d8"` for *sleep*. The `hd_budget` mode needs them, and the
    lowest total they can roll is at least 1.

    The spell affects creatures in order of Hit Dice, fewest first, until the pool can't pay for
    the next one. The rest of the pool is lost rather than spent on anyone else.
    """

    hd_cap: int | None = None
    """The most Hit Dice a creature may have and still be eligible.

    *Sleep*'s `hd_budget` mode sets 4, and *charm monster*'s group mode sets 3.
    """

    hd_min: int | None = None
    """The fewest Hit Dice a creature must have to be eligible.

    *Charm monster*'s single-target mode sets 4, for the page's "more than 3 Hit Dice".
    """

    shape: str | None = None
    """The name of the area an `area` mode covers, like `"sphere"`. `None` on every other mode."""

    dimensions: Annotated[Mapping[str, int], FrozenMap] = FrozenMap()
    """The area's measurements in feet, keyed by name. *Fire ball*'s sphere is `{"radius_feet": 20}`.

    osrlib doesn't work out which creatures are inside the area. You decide who is caught and pass
    them as candidates.
    """

    creatures_only: bool = False
    """True when every target has to be a creature, not a location string.

    [`validate_cast`][osrlib.core.spells.validate_cast] refuses a location string as a target of a mode that sets
    it, with `magic.cast.target_must_be_creature`. Set it on a mode whose effect does something only on a creature,
    when neither the mode's save nor its effect already requires a creature. An effect with no condition and no
    modifiers, like *light*'s, would otherwise take a location. In the built-in catalog, *fly*, *infravision*, *water
    breathing*, and *haste* set it, because their pages name a creature as the subject. `False`, the default, leaves
    the decision to the mode's save and effect.
    """

    @field_validator("count_dice", "hd_budget_dice")
    @classmethod
    def _dice_must_parse(cls, value: str | None) -> str | None:
        if value is not None:
            parse(value)
        return value

    @model_validator(mode="after")
    def _must_pick_someone(self) -> TargetingSpec:
        if self.mode is TargetingMode.UP_TO_N and self.count_dice is not None:
            if _lowest_total(parse(self.count_dice)) < 1:
                raise ValueError(f"an up_to_n group's count_dice {self.count_dice!r} can roll a total below 1")
        if self.mode is TargetingMode.HD_BUDGET:
            if self.hd_budget_dice is None:
                raise ValueError("hd_budget targeting needs hd_budget_dice")
            if _lowest_total(parse(self.hd_budget_dice)) < 1:
                raise ValueError(f"hd_budget_dice {self.hd_budget_dice!r} can roll a total below 1")
        return self


class SaveSpec(_Model):
    """The saving throw one castable usage of a spell allows its targets, and what passing it does.

    Read one from [`SpellMode.save`][osrlib.core.spells.SpellMode.save], which is `None` when the
    mode allows no save. Casting rolls each target's save for you on the magic stream, with
    [`saving_throw`][osrlib.core.combat.saving_throw]. Read this model to show a player what a
    target faces before they cast, or to explain why a target came through unharmed.

    A spell's save counts as a save against magic, so a character's WIS adjustment applies. A
    monster with an automatic save against the element of a damage spell, like a red dragon against
    *fire ball*, passes without a roll.

    Examples:
        ```python
        from osrlib.core.combat import SaveCategory
        from osrlib.data import load_spells

        catalog = load_spells()
        assert catalog.get("magic_missile").mode("missiles").save is None  # no save: it always hits
        fire_ball = catalog.get("fire_ball").mode("damage").save
        assert (fire_ball.category, fire_ball.on_save) == (SaveCategory.SPELLS, "half")
        assert catalog.get("hold_person_mu").mode("individual").save.modifier == -2
        ```
    """

    model_config = ConfigDict(frozen=True)

    category: SaveCategory
    """Which saving throw the target rolls, as a [`SaveCategory`][osrlib.core.combat.SaveCategory]."""

    modifier: int = 0
    """The adjustment added to the target's roll. A negative value makes the save harder.

    *Hold person*'s single-target mode is −2, and *feeblemind* is −4.
    """

    on_save: Literal["negates", "half"] = "negates"
    """What passing the save does.

    `negates` means the spell does nothing to that target. `half` means the target still takes half
    the damage, rounded down.
    """


class SpellEffect(_Model):
    """What one castable usage of a spell does to its targets.

    Read one from [`SpellMode.effect`][osrlib.core.spells.SpellMode.effect]. Casting runs it for
    you. You need this model to describe a spell in an interface, to decide whether a spell is worth
    casting on a given target, or to write a spell of your own.

    A mode marked [`manual`][osrlib.core.spells.SpellMode.manual] in the built-in catalog has no
    effect: its `effect` is `None`, and casting it spends the copy, returns the cast event, and
    leaves the outcome to you. Every other mode has an effect.

    Constructing one raises `pydantic.ValidationError` when `kind` isn't one of
    [`EFFECT_KINDS`][osrlib.core.spells.EFFECT_KINDS].

    Examples:
        ```python
        from osrlib.core.effects import Condition
        from osrlib.data import load_spells

        catalog = load_spells()
        fire_ball = catalog.get("fire_ball").mode("damage").effect
        assert fire_ball.kind == "damage"
        assert fire_ball.params["dice_per_level"] == "1d6"  # 1d6 per caster level
        assert fire_ball.params["element"] == "fire"

        blind = catalog.get("light_mu").mode("blind").effect
        assert (blind.kind, blind.condition) == ("condition", Condition.BLIND)
        ```
    """

    model_config = ConfigDict(frozen=True)

    kind: str
    """What casting does, one of [`EFFECT_KINDS`][osrlib.core.spells.EFFECT_KINDS]."""

    condition: Condition | None = None
    """The [`Condition`][osrlib.core.effects.Condition] a `condition` effect puts on each target, like `blind` or
    `charmed`. `None` on every other kind.
    """

    cures_conditions: tuple[Condition, ...] = ()
    """The conditions a `cure` effect lifts. *Cure light wounds*' `cure_paralysis` mode lifts `paralysed`.

    Casting releases each effect in the target's [`EffectsLedger`][osrlib.core.effects.EffectsLedger] that puts one
    of these conditions on it. Paralysis, disease, and poison come off however they were put on. Casting also removes
    a `paralysed`, `diseased`, or `poisoned` condition in this tuple that has no ledger effect behind it, like one
    granted with [`grant_condition`][osrlib.core.effects.grant_condition]. The other conditions come off only with the
    ledger effect that granted them.
    """

    cures_effect_kinds: tuple[str, ...] = ()
    """The kinds of ledger effect a `cure` effect releases, by name.

    This is for spells that cancel a named magic rather than a condition. *Light*'s `cancel` mode
    releases `"darkness"`.
    """

    modifiers: tuple[ModifierSpec, ...] = ()
    """The bonuses and penalties a `modifiers` effect gives, as [`ModifierSpec`][osrlib.core.effects.ModifierSpec]
    models.

    A bonus to armour class or to saves, for example. They belong to the attached effect and end
    when it ends.
    """

    params: Annotated[Mapping[str, int | str | bool | tuple[int | str, ...]], FrozenMap] = FrozenMap()
    """The numbers and options for this spell that casting reads for `kind`, keyed by name.

    They include damage dice, per-level scaling, which creatures are eligible, how long after death
    a spell can revive, and area sizes. The keys differ by spell and by kind, so read them for the
    mode you have rather than expecting a fixed set.

    Constructing the [`SpellTemplate`][osrlib.core.spells.SpellTemplate] raises `pydantic.ValidationError` when a
    param that play reads has a value play can't use, so `model_validate` refuses an adventure or a save whose
    spell has one. A whole number is checked with `int()`, as play reads it, so `"3"` passes, and a boolean is
    refused. A flag is
    read by its meaning: `True`, `1`, and `"true"` in any letter case are true, and `False`, `0`, and `"false"` in
    any letter case are false, and any other value is refused. A dice expression is checked with
    [`parse`][osrlib.core.dice.parse]. The checked params of an automated mode, by kind:

    - Every kind: `excludes_undead`, `undead_only`, `person_gate`, `arcane_caster_only`, `hd_bonus_required`,
      `excludes_hd_4_plus`, `includes_caster`, and `excludes_in_melee` are flags. With `hd_bonus_required`,
      `hd_count` is a whole number. `area_scope` is `"allies"`, `"enemies"`, or `"all"`: which creatures an `area`
      mode's page says it covers. A battle reads it, and `excludes_in_melee`, when a member centres the area on the
      party (see [`BattleDeclaration.target_group_id`][osrlib.crawl.commands.BattleDeclaration.target_group_id]).
      Every built-in `area` mode has an `area_scope`.
    - `damage`: `destructive` and `touch_attack` are flags. With `missiles_base` or `touch_attack`, `dice` is
      required and can't roll below 0, because each roll is dealt as damage. Otherwise `dice_per_level` is a dice
      expression, or `dice` is required when there's no `dice_per_level`.
    - `heal`: `dice` is required and can't roll below 0.
    - `cure`: `magical_fear_save` is a [`SaveCategory`][osrlib.core.combat.SaveCategory] value, and with it
      `save_bonus_per_level` is a whole number. `revives_poison_dead` is a flag, and with it
      `revive_window_rounds` is a whole number.
    - `condition`, `modifiers`, and `attach_only`: `permanent` and `indefinite` are flags. With `duration_dice` or
      `duration_amount`, `duration_unit` is required and is a [`TimeUnit`][osrlib.core.clock.TimeUnit] value,
      `duration_dice` is a dice expression, and `duration_amount` is a whole number. `expiry` is a name that
      [`EffectDefinition.expiry`][osrlib.core.effects.EffectDefinition.expiry] accepts, and `effect_kind` isn't
      empty. With `escape_dice`, `escape_unit` is required and is a `TimeUnit` value, and
      `augmented_strength_rounds` and `giant_strength_rounds`, when given, are whole numbers. A creature of a
      strength tier whose rounds the params leave out escapes as a creature of normal strength. `images_dice` is a dice
      expression. The params the cast copies onto the effect it attaches are checked as
      [`EffectDefinition.params`][osrlib.core.effects.EffectDefinition.params] lists, for an effect whose kind is
      the `effect_kind` param, or the spell's id when there's none.
    - `kill`: `permanent` and `destroy_equipment` are flags.
    - `dispel`: `survival_pct_per_level` is a whole number.
    - `restore_life`: `days_per_level_above` and `weakness_days` are whole numbers.
    - `door`: `door_effect` is required and is one of [`DOOR_EFFECTS`][osrlib.core.spells.DOOR_EFFECTS]. The mode's
      targeting must be `single`, because the effect acts on the one door the cast names. For `hold_portal`, the
      spell's duration must be a fixed length, such as *hold portal*'s 2d6 turns, because the hold lasts that long.
    - A missile mode, whose targeting is `up_to_n` and whose params have `missiles_base`: `missiles_base`,
      `missiles_step`, and `missiles_per_levels` are whole numbers, and `missiles_per_levels` isn't 0, because
      the missile count divides by it. The count can't fall below 1 at any caster level, so `missiles_base` is at
      least 1, `missiles_step` is at least 0, and `missiles_per_levels` is at least 1 when `missiles_step` is above
      0. This is checked on a manual mode too, because
      [`validate_cast`][osrlib.core.spells.validate_cast] counts a manual mode's missiles.

    Any other key can have any value, and casting reads nothing else from a manual mode.
    """

    @field_validator("kind")
    @classmethod
    def _kind_must_be_known(cls, value: str) -> str:
        if value not in EFFECT_KINDS:
            raise ValueError(f"effect kind must be one of {sorted(EFFECT_KINDS)}, got {value!r}")
        return value


class ManualTarget(_StrEnum):
    """What a manual spell usage is aimed at, as the spell's page states it, so a cast dialog knows what to ask for.

    It's the value of [`SpellMode.manual_target`][osrlib.core.spells.SpellMode.manual_target]. osrlib resolves
    nothing for a manual usage, and the session accepts a cast of one with or without targets, so the value is a
    statement for a client and changes nothing the session checks. For each value, a cast dialog collects this:

    - `none`: nothing. The usage works around the caster or conjures something beside them, as *find traps* and
      *create food* do. Send no targets.
    - `caster`: the caster alone, as *read magic* and *commune* do. Send no targets.
    - `creature`: a creature, as *remove curse* and *know alignment* do. Offer the creatures the party can act on,
      the caster included, and send the chosen ids in `targets` so the referee sees who the caster named.
    - `object_or_place`: a thing or a place, such as a patch of ground for *wall of stone*. The session can name a
      place by a cell reference in the form that [`cell_ref`][osrlib.crawl.dungeon.cell_ref] builds, or a door by a
      door reference in the form that [`door_ref`][osrlib.crawl.dungeon.door_ref] builds, so offer those, or no
      target and a note for the referee.

    The values stay fixed within a `schema_version`, the version stamp of the saved format.
    """

    NONE = "none"
    """The usage names no target."""

    CASTER = "caster"
    """The usage affects the caster alone."""

    CREATURE = "creature"
    """The usage names a creature, which can be the caster."""

    OBJECT_OR_PLACE = "object_or_place"
    """The usage names an object or a place."""


class SpellMode(_Model):
    """One castable usage of a spell: what it targets, what it allows, and what it does.

    Many SRD spell pages print more than one numbered usage. *Cure light wounds* heals or lifts
    paralysis, and *light* lights an area, blinds a creature, or cancels darkness. Each usage is a
    mode, and you choose one by its `key`, which is the `mode` argument of
    [`cast_spell`][osrlib.core.spells.cast_spell]. Get a spell's modes from
    [`SpellTemplate.modes`][osrlib.core.spells.SpellTemplate.modes], or one mode by key from
    [`SpellTemplate.mode`][osrlib.core.spells.SpellTemplate.mode].

    A mode is either automated or manual, and the difference changes what casting does for you. An
    automated mode has both `targeting` and `effect`, and osrlib resolves it: it picks the targets,
    rolls the saves and the dice, applies the outcome, and attaches any lasting effect. A manual
    mode has `manual=True`, and in the built-in catalog it has no targeting and no effect, because
    the SRD page gives osrlib nothing to resolve. Casting a manual mode still spends the memorized
    copy and returns a [`CastResult`][osrlib.core.spells.CastResult] with `manual` set and the
    mode's `prose`, and you decide what happens. Check `manual` before you
    promise a player an outcome, and read `manual_target` to learn whether the mode names a target.

    Constructing one raises `pydantic.ValidationError` when `manual` is False and `targeting` or
    `effect` is `None`. It raises the same error for an automated `up_to_n` mode that can't size its
    group: its targeting has neither `count` nor `count_dice`, and its effect has no
    `missiles_base` param, which *magic missile* uses to count its missiles.

    Examples:
        ```python
        from osrlib.data import load_spells

        light = load_spells().get("light_mu")
        assert [mode.key for mode in light.modes] == ["illuminate", "blind", "cancel"]
        assert not any(mode.manual for mode in light.modes)

        blind = light.mode("blind")
        assert blind.save is not None  # the target may save against being blinded
        assert blind.display_name == "Blind a creature"  # the label a cast dialog shows
        assert blind.prose.startswith("Blinding a creature:")
        ```
    """

    model_config = ConfigDict(frozen=True)

    key: str = Field(min_length=1)
    """The mode's name, like `"heal"`. No two modes of the same form have the same key.

    Pass it as `mode` to [`cast_spell`][osrlib.core.spells.cast_spell] and
    [`validate_cast`][osrlib.core.spells.validate_cast]. A spell with a single usage still has a
    mode, like *fire ball*'s `"damage"`. To show a mode to a player, use `display_name`.
    """

    display_name: str = ""
    """A short label for the mode, like `"Blind a creature"`. Show it where a player chooses one of a form's modes.

    The label says what the caster does, as an instruction in sentence case with no closing punctuation:
    `"Conjure light"`, `"Cancel darkness"`, and `"Hold a group"`. In the built-in catalog, no two modes of one
    form have the same label, in the normal form or in the reverse, so a cast dialog can list a form's
    modes by label alone. A built-in label comes from the lead-in that the OSE SRD prints before the
    usage, like "Blinding a creature:". A mode whose page prints no lead-in, or a lead-in that names a
    situation rather than an action, like *bless*'s "Battle:", has a label written for it from the
    page's words, like `"Bless allies in battle"` and the reverse of *light*'s `"Conjure darkness"`.

    When you write a mode and leave the label out, or give one that is empty or only spaces, the
    mode gets a label made from its key: each run of underscores becomes one space, the spaces at
    either end are dropped, and the first letter becomes a capital, so `"darken"` is labelled
    `"Darken"` and `"kill_green_slime"` is labelled `"Kill green slime"`. A key made only of
    underscores is its own label, so a label is never empty. A spell you wrote for an earlier osrlib
    loads this way, with a label on every mode. A spell with a single mode has nothing to choose
    between, so the built-in catalog gives that mode the label from its key too, like *fire ball*'s
    `"Damage"`. For a form with one mode, show the spell's name and not the mode's label.

    The cast event includes the label of the mode that was cast, in
    [`SpellCastEvent.mode_display_name`][osrlib.core.events.SpellCastEvent.mode_display_name].
    """

    targeting: TargetingSpec | None = None
    """Who the mode can affect and how many, as a [`TargetingSpec`][osrlib.core.spells.TargetingSpec].

    `None` only on a manual mode.
    """

    save: SaveSpec | None = None
    """The saving throw the targets get, as a [`SaveSpec`][osrlib.core.spells.SaveSpec]. `None` when the mode allows
    no save.
    """

    effect: SpellEffect | None = None
    """What the mode does, as a [`SpellEffect`][osrlib.core.spells.SpellEffect].

    `None` only on a manual mode.
    """

    manual: bool = False
    """True when casting spends the copy and returns the event, and you decide the outcome."""

    manual_target: ManualTarget | None = None
    """What a manual mode is aimed at, as a [`ManualTarget`][osrlib.core.spells.ManualTarget], or `None` when the
    mode doesn't say.

    Read it to decide what a cast dialog collects for a manual mode: no target for `none` or `caster`, a creature for
    `creature`, and a place for `object_or_place`. Treat `None` on a manual mode as a mode that may name a target, and
    offer a target list. Every manual mode in the built-in catalog has a value, which the compiler takes from the
    spell's page: its **Range** line and the sentence that says what the spell affects. Where a page could be read
    either way, the built-in value is the one that has a client offer a target list.

    The value is a statement for a client. It changes nothing that casting checks or does: the session accepts a
    manual cast with targets or without, whatever the value, and records the targets it's given. On an automated
    mode, `targeting` says who the mode affects, the built-in catalog leaves this field `None`, and nothing reads it.
    A spell you write for an adventure can set it on its own manual modes, and a spell written for an earlier osrlib
    loads with `None`.
    """

    prose: str = ""
    """The SRD text for this usage.

    Show it to the player. For a manual mode, it's all the information osrlib has about the result.

    In the built-in catalog, the value is line-oriented text, and lines are separated by a single newline. Each
    line is one paragraph, list item, heading, table row, or stat line of the page, and no line is empty. The
    lines have no inline markup: the page's bold and italic markers and its link targets are removed, and an
    asterisk that remains, such as the one in a stat line's `HD 12*`, is part of the data. A run of consecutive
    lines that start with `|` is a table. Its first line is the header row, its second is the delimiter row,
    such as `| --- | --- |`, and every row of the run has the same number of cells. The text as a whole is not
    Markdown, so lay it out line by line rather than passing it to a Markdown renderer. A heading is a line like
    any paragraph, such as `"Tornado"` on the *control weather* page, and nothing in the value marks it as a
    heading.

    A mode that covers one numbered usage has that usage's line, followed by the text the page prints after its
    usages that applies to the mode. Both modes of *hold person* and of *hold monster* end with the
    **Restrictions** line. The `hd_budget` mode of *sleep* has the rules for creatures of 4 HD or less, and both
    of its modes have the **Killing** and **Awakening** rules. The `restore_life` mode of *raise dead* has the
    stipulations for restoring life. Every other built-in mode has the whole text of its form, except where the
    page describes several usages in one passage, as the next paragraph says. Each line of a spell page's text
    is in the prose of at least one mode, in the reverse's prose, or in the template's `intro`.

    In the built-in catalog, no two modes of one form have the same prose. Where the page describes several
    usages in one passage, like the reverse of *light*, each mode's prose is the part of the passage that covers
    that usage, and the whole passage is the form's own prose, such as
    [`ReversedForm.prose`][osrlib.core.spells.ReversedForm.prose].
    """

    @model_validator(mode="before")
    @classmethod
    def _label_from_key(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        label = data.get("display_name")
        if label is not None and not (isinstance(label, str) and not label.strip()):
            return data
        key = data.get("key")
        if not isinstance(key, str):
            return data
        words = _id_words(key)
        if not words.strip():
            return {**data, "display_name": key}
        capital = words[0].upper()
        if len(capital) == 1:
            words = capital + words[1:]
        return {**data, "display_name": words}

    @model_validator(mode="after")
    def _automated_modes_carry_structure(self) -> SpellMode:
        if self.manual:
            return self
        if self.effect is None or self.targeting is None:
            raise ValueError(f"mode {self.key!r} is automated but lacks targeting or an effect")
        targeting = self.targeting
        if (
            targeting.mode is TargetingMode.UP_TO_N
            and targeting.count is None
            and targeting.count_dice is None
            and "missiles_base" not in self.effect.params
        ):
            raise ValueError(
                f"mode {self.key!r} targets an up_to_n group but has no count, count_dice, or missiles_base"
            )
        return self


class ReversedForm(_Model):
    """The reverse of a reversible spell, stored on the spell's entry.

    *Cure light wounds* reverses into *cause light wounds*, and *light* into *darkness*. The reverse
    is never a separate catalog entry. Read it from
    [`SpellTemplate.reversed_form`][osrlib.core.spells.SpellTemplate.reversed_form], which is
    `None` on a spell that doesn't reverse. To cast it, pass `reversed=True` to
    [`cast_spell`][osrlib.core.spells.cast_spell] with a `mode` key from this form's `modes`. The
    reverse's keys can differ from the normal form's: *cure light wounds* has `heal` and
    `cure_paralysis`, and its reverse has `harm`.

    When the form is chosen depends on the kind of caster. An arcane caster chooses normal or
    reversed when memorizing, and the choice is the
    [`MemorizedSpell`][osrlib.core.spells.MemorizedSpell]'s `reversed` field. A divine caster
    memorizes the normal form and chooses when casting, by speaking the words backwards, so any of
    their memorized copies can be cast either way.

    Constructing one raises `pydantic.ValidationError` when only one of `range` and `range_spec` is
    set, so the range a client shows is always the range casting checks.

    Examples:
        ```python
        from osrlib.data import load_spells

        cure = load_spells().get("cure_light_wounds")
        assert cure.reversed_form.name == "Cause Light Wounds"
        assert [mode.key for mode in cure.modes] == ["heal", "cure_paralysis"]
        assert [mode.key for mode in cure.reversed_form.modes] == ["harm"]  # different keys
        assert load_spells().get("magic_missile").reversed_form is None  # not reversible
        ```
    """

    model_config = ConfigDict(frozen=True)

    name: str = Field(min_length=1)
    """The reverse's name, as the SRD prints it, like `"Cause Light Wounds"`.

    Show this rather than the template's `name` when a cast is reversed.
    """

    prose: str = ""
    """The SRD text for the reverse, all of it.

    Each of the reverse's `modes` has the part of this text that covers that mode as its own
    [`prose`][osrlib.core.spells.SpellMode.prose]. In the built-in catalog, the format is the same as a mode's
    prose: line-oriented text with no inline markup, one paragraph, list item, heading, table row, or stat line
    per line, where a run of lines that start with `|` is a table whose first line is the header row and whose
    second is the delimiter row. It's not Markdown, so lay it out line by line.
    """

    modes: tuple[SpellMode, ...] = Field(min_length=1)
    """One [`SpellMode`][osrlib.core.spells.SpellMode] per castable usage of the reverse, at least one, each with a
    different key.
    """

    duration: str | None = None
    """The reverse's printed duration, when the page prints a different one for it.

    `None` means the normal form's duration applies.
    """

    duration_spec: DurationSpec | None = None
    """The structured form of `duration`, as a [`DurationSpec`][osrlib.core.spells.DurationSpec].

    `None` means the reverse lasts as long as the normal form, which is the usual case. A page that
    prints two durations in one line, like *remove curse*'s `Instant / Permanent (curse)`, gives
    the second one to the reverse.
    """

    range: str | None = None
    """The reverse's range, when the reverse's text states one of its own, such as `"120’"`. Show this to a player.

    `None` means the normal form's printed `range` applies to the reverse too, which is the usual case. The
    page's range line belongs to the normal form, so a reverse states a different range in its text. In the
    built-in catalog, only *cause fear*, the reverse of *remove fear*, does: it "Causes a target within
    120’ to flee", while *remove fear* reaches "The caster or a creature touched".
    """

    range_spec: RangeSpec | None = None
    """The structured form of `range`, as a [`RangeSpec`][osrlib.core.spells.RangeSpec].

    `None` means the reverse reaches as far as the normal form. Casting reads it for a reversed cast, and
    [`SpellTemplate.range_spec_for`][osrlib.core.spells.SpellTemplate.range_spec_for] returns the range
    that applies to either form.

    Set both `range` and `range_spec`, or neither of them.
    """

    @model_validator(mode="after")
    def _range_and_spec_together(self) -> ReversedForm:
        if (self.range is None) != (self.range_spec is None):
            raise ValueError("a reversed form's range and range_spec must be set together, or both left out")
        return self


class SpellTemplate(_Model):
    """One spell, compiled from its SRD page: the data that casting it uses.

    Get one by id from [`SpellCatalog.get`][osrlib.core.spells.SpellCatalog.get], or a class's
    whole list from [`SpellCatalog.by_list`][osrlib.core.spells.SpellCatalog.by_list]. The catalog
    comes from [`load_spells`][osrlib.data.load_spells]. Pass the template to
    [`validate_cast`][osrlib.core.spells.validate_cast],
    [`cast_spell`][osrlib.core.spells.cast_spell], or
    [`cast_from_scroll`][osrlib.core.spells.cast_from_scroll], and read its `modes` for the mode
    keys those calls accept.

    A template is frozen and shared, and it doesn't change during play. What changes during play are the
    [`MemorizedSpell`][osrlib.core.spells.MemorizedSpell] copies a caster has prepared and the
    effects a cast leaves on the ledger. Both refer to the template by id.

    Constructing one raises `pydantic.ValidationError` when two modes of the same form have the
    same key, or when a param of a mode's effect has a value play can't use, as
    [`SpellEffect.params`][osrlib.core.spells.SpellEffect.params] describes.

    Examples:
        ```python
        from osrlib.data import load_spells

        fire_ball = load_spells().get("fire_ball")
        assert (fire_ball.name, fire_ball.spell_list, fire_ball.level) == ("Fire Ball", "magic_user", 3)
        assert [mode.key for mode in fire_ball.modes] == ["damage"]
        assert fire_ball.range == "240’" and fire_ball.duration == "Instant"
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    """The id you look the spell up by, made from its name in lowercase with underscores, like `"fire_ball"`.

    A few spells appear in the SRD as a cleric page and a magic-user page with different rules.
    Each such pair is two entries: the cleric one has the suffix `_c` and the magic-user one `_mu`,
    like `"light_c"` and `"light_mu"`. For the built-in ids, iterate
    [`load_spells`][osrlib.data.load_spells]`().spells` or see [the spell id
    index](https://mmacy.github.io/osrlib-python/reference/content-ids/spells/).
    """

    name: str = Field(min_length=1)
    """The spell's printed name, like `"Cure Light Wounds"`. Show this, not the id."""

    spell_list: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    """Which class's spell list the spell belongs to, in lowercase letters, digits, and underscores.

    The built-in catalog has `"cleric"` and `"magic_user"`. A spell you write can use another list,
    for a class you write. It must match the
    [`CasterProfile.spell_list`][osrlib.core.spells.CasterProfile.spell_list] of any caster who
    memorizes or learns the spell.
    """

    level: int = Field(ge=1, le=6)
    """The spell's level, 1 to 6.

    A caster's slots are counted by spell level, not by the caster's level.
    """

    duration: str = Field(min_length=1)
    """The duration line as printed. Show this to a player."""

    duration_spec: DurationSpec
    """The structured form of `duration`, as a [`DurationSpec`][osrlib.core.spells.DurationSpec].

    Casting reads it to set how long an attached effect lasts.
    """

    range: str = Field(min_length=1)
    """The range line as printed. Show this to a player."""

    range_spec: RangeSpec
    """The structured form of `range`, as a [`RangeSpec`][osrlib.core.spells.RangeSpec].

    It's the normal form's range. A reverse can state a range of its own, in
    [`ReversedForm.range_spec`][osrlib.core.spells.ReversedForm.range_spec], so read the range of a
    cast from [`range_spec_for`][osrlib.core.spells.SpellTemplate.range_spec_for].
    """

    reversed_form: ReversedForm | None = None
    """The spell's reverse, as a [`ReversedForm`][osrlib.core.spells.ReversedForm].

    `None` when the spell doesn't reverse.
    """

    modes: tuple[SpellMode, ...] = Field(min_length=1)
    """One [`SpellMode`][osrlib.core.spells.SpellMode] per numbered usage on the page, in the page's order.

    There's at least one. Their keys are the values casting accepts as its `mode` argument.
    """

    intro: str = ""
    """The page's opening text, above the numbered usages.

    On a page with several usages, it's the lead-in, like `"This spell has two usages:"`. On a
    page with one usage, it's the opening of the spell's description, and that mode's `prose` is
    the full text. In the built-in catalog, it's the first line of the page's text, in the format of
    [`SpellMode.prose`][osrlib.core.spells.SpellMode.prose]: one line with no inline markup, never a
    table row. It's not Markdown.
    """

    conjured_monsters: tuple[MonsterTemplate, ...] = ()
    """Monster stat blocks printed on the spell's page rather than in the monster catalog.

    The *sticks to snakes* page, for example, prints the snake's stat block. Spawn them with
    [`spawn_monster`][osrlib.core.monsters.spawn_monster] when you resolve the spell. Casting
    doesn't spawn them.
    """

    conjured_monster_ids: tuple[str, ...] = ()
    """Ids of monsters the spell summons that are in the monster catalog.

    Look them up with [`load_monsters`][osrlib.data.load_monsters]`().get(monster_id)`. *Conjure
    elemental* lists its four elementals this way. Casting doesn't spawn them.
    """

    overrides_applied: tuple[str, ...] = ()
    """The field paths that a correction changed when this template was compiled from the SRD page.

    Empty when the page compiled without corrections. It lists where the data departs from the
    SRD, for anyone checking it, and osrlib never reads it during play.
    """

    @model_validator(mode="after")
    def _mode_keys_unique_per_form(self) -> SpellTemplate:
        forms: list[tuple[SpellMode, ...]] = [self.modes]
        if self.reversed_form is not None:
            forms.append(self.reversed_form.modes)
        for modes in forms:
            keys = [mode.key for mode in modes]
            if len(set(keys)) != len(keys):
                raise ValueError(f"{self.id} mode keys must be unique within a form")
        return self

    @model_validator(mode="after")
    def _effect_params_can_play(self) -> SpellTemplate:
        forms = [("", self.modes)]
        if self.reversed_form is not None:
            forms.append(("reversed ", self.reversed_form.modes))
        for form, modes in forms:
            for mode in modes:
                # Every error becomes a ValueError, so constructing the template always raises pydantic's
                # ValidationError.
                try:
                    _check_mode_params(self.id, mode)
                except ValidationError as error:
                    first = error.errors()[0]
                    field = ".".join(str(part) for part in first["loc"])
                    detail = f"{field}: {first['msg']}" if field else first["msg"]
                    raise ValueError(f"the {form}{mode.key} mode's params can't be played: {detail}") from None
                except (ContentValidationError, TypeError, ValueError) as error:
                    raise ValueError(f"the {form}{mode.key} mode's params can't be played: {error}") from None
                if (
                    not mode.manual
                    and mode.effect is not None
                    and mode.effect.kind == "door"
                    and mode.effect.params.get("door_effect") == "hold_portal"
                ):
                    fields = _resolved_duration(self, bool(form), 1, mode.effect.params)
                    spec = self.duration_spec
                    if form and self.reversed_form is not None and self.reversed_form.duration_spec is not None:
                        spec = self.reversed_form.duration_spec
                    if "duration_dice" not in fields and "duration_amount" not in fields:
                        raise ValueError(
                            f"the {form}{mode.key} mode holds a door for the spell's duration, which must be a fixed"
                            f" length in rounds, turns, or days, but its duration_spec has kind {spec.kind!r},"
                            f" unit {spec.unit!r}, dice {spec.dice!r}, and amount {spec.amount!r}"
                        )
        return self

    def range_spec_for(self, *, reversed: bool = False) -> RangeSpec:
        """Return how far a cast of the spell reaches, in its normal form or its reverse.

        Use this when you draw a range indicator or decide which targets to offer for a cast, because a
        reverse can reach a different distance from the normal form. It's the range that
        [`validate_cast`][osrlib.core.spells.validate_cast] checks a cast against. To show the range, show
        the reverse's [`range`][osrlib.core.spells.ReversedForm.range] when it's set, and the template's
        `range` otherwise.

        Args:
            reversed: True for a reversed cast.

        Returns:
            The reverse's [`range_spec`][osrlib.core.spells.ReversedForm.range_spec] when `reversed` is True
            and the reverse has one, and the template's `range_spec` otherwise, also for a spell that has no
            reverse.

        Examples:
            ```python
            from osrlib.data import load_spells

            remove_fear = load_spells().get("remove_fear")
            assert remove_fear.range_spec_for().kind == "touch"
            cause_fear = remove_fear.range_spec_for(reversed=True)  # "a target within 120’"
            assert (cause_fear.kind, cause_fear.feet) == ("feet", 120)
            ```
        """
        if reversed and self.reversed_form is not None and self.reversed_form.range_spec is not None:
            return self.reversed_form.range_spec
        return self.range_spec

    def mode(self, key: str, *, reversed: bool = False) -> SpellMode:
        """Return one castable usage of the spell by its key.

        Use this when you know which usage you want, to read its targeting, its save, or its prose
        before you cast it. To offer a player a choice instead, iterate
        [`modes`][osrlib.core.spells.SpellTemplate.modes] and show each mode's `display_name`, with its
        `prose` for the details. The key you
        pass here is the same string casting takes as its `mode` argument.

        Args:
            key: The mode's key, like `"damage"` or `"blind"`. No two modes of one form share a key,
                but the normal and reversed forms are separate, so the reverse can reuse a key of
                the normal form or use different ones.
            reversed: True to look in the spell's reversed form instead of its normal one.

        Returns:
            The [`SpellMode`][osrlib.core.spells.SpellMode].

        Raises:
            ValueError: If `reversed` is True and the spell has no reversed form, or if the form has
                no mode with that key. The message includes the spell id, and the key when the
                key is missing. Read the form's `modes` for the keys it has.

        Examples:
            ```python
            from osrlib.data import load_spells

            cure = load_spells().get("cure_light_wounds")
            assert cure.mode("heal").effect.params["dice"] == "1d6+1"
            assert cure.mode("harm", reversed=True).effect.kind == "damage"
            try:
                cure.mode("harm")  # "harm" is a mode of the reverse, not of the normal form
            except ValueError as error:
                assert "no normal mode 'harm'" in str(error)
            ```
        """
        if reversed:
            if self.reversed_form is None:
                raise ValueError(f"{self.id} has no reversed form")
            modes = self.reversed_form.modes
        else:
            modes = self.modes
        for mode in modes:
            if mode.key == key:
                return mode
        form = "reversed" if reversed else "normal"
        raise ValueError(f"{self.id} has no {form} mode {key!r}")


class SpellCatalog(_Model):
    """A set of spell templates, with lookup by id and by class list.

    [`load_spells`][osrlib.data.load_spells] returns the built-in catalog. It validates the data on
    the first call and returns the same object on every later call. Every function in this module
    that needs spell data takes either a catalog or one
    [`SpellTemplate`][osrlib.core.spells.SpellTemplate] from it. To add spells of your own, build a
    catalog from the built-in `spells` and yours, and pass it instead.

    Use [`get`][osrlib.core.spells.SpellCatalog.get] when you have an id, and
    [`by_list`][osrlib.core.spells.SpellCatalog.by_list] when you build a menu of the spells a
    caster may choose. To find which list a caster's class uses, call
    [`caster_profile`][osrlib.core.spells.caster_profile] on their class definition.

    Constructing one raises `pydantic.ValidationError` when two templates have the same id.

    Examples:
        ```python
        from osrlib.data import load_spells

        catalog = load_spells()
        assert catalog.get("sleep").level == 1
        assert catalog.spells == tuple(sorted(catalog.spells, key=lambda spell: spell.id))
        ```
    """

    model_config = ConfigDict(frozen=True)

    spells: tuple[SpellTemplate, ...]
    """Every spell template in the catalog, each with a different id.

    The built-in catalog is in id order. A catalog you build is in the order you gave it. Iterate
    this to search on something the two lookup methods don't cover, like a name or an effect kind.
    """

    @model_validator(mode="after")
    def _ids_must_be_unique(self) -> SpellCatalog:
        ids = [template.id for template in self.spells]
        if len(set(ids)) != len(ids):
            raise ValueError("spell ids must be unique")
        return self

    def get(self, spell_id: str) -> SpellTemplate:
        """Return one spell by its id.

        A [`MemorizedSpell`][osrlib.core.spells.MemorizedSpell], a caster's `spell_book`, and the
        events this module returns all refer to spells by id. Call this to turn an id back into the
        spell's data, then pass the template to [`cast_spell`][osrlib.core.spells.cast_spell].

        Args:
            spell_id: The spell's id, like `"fire_ball"` or `"hold_person_c"`. Iterate `spells`
                for every id in this catalog, or see [the spell id
                index](https://mmacy.github.io/osrlib-python/reference/content-ids/spells/) for the built-in ones.

        Returns:
            The [`SpellTemplate`][osrlib.core.spells.SpellTemplate].

        Raises:
            ValueError: If no spell has that id. The message includes the id you passed. An id
                that osrlib gave you resolves in the catalog it came from, so this error means the
                id came from somewhere else, like a typo or a save made with a different catalog.

        Examples:
            ```python
            from osrlib.data import load_spells

            catalog = load_spells()
            assert catalog.get("hold_person_c").name == "Hold Person"
            try:
                catalog.get("fireball")  # the id is "fire_ball"
            except ValueError as error:
                assert str(error) == "unknown spell id 'fireball'"
            ```
        """
        for template in self.spells:
            if template.id == spell_id:
                return template
        raise ValueError(f"unknown spell id {spell_id!r}")

    def by_list(self, spell_list: str, level: int | None = None) -> tuple[SpellTemplate, ...]:
        """Return the spells a class may draw on, optionally narrowed to one spell level.

        This is the menu a caster chooses from: what an arcane caster may add to their spell book
        with [`add_spell_to_book`][osrlib.core.spells.add_spell_to_book], and what a divine caster
        may prepare with [`memorize_spells`][osrlib.core.spells.memorize_spells]. Pass `level` to
        fill one slot, because a caster's slots are counted per spell level.

        Get the list id from the `spell_list` of
        [`caster_profile`][osrlib.core.spells.caster_profile] rather than typing it, so your code
        also works for a class you write with a new spell list.

        Args:
            spell_list: The list id, like `"cleric"` or `"magic_user"`. For an id that matches no
                spell, it returns an empty tuple instead of raising.
            level: A spell level, 1 to 6, to filter by. `None` returns the whole list.

        Returns:
            The matching [`SpellTemplate`][osrlib.core.spells.SpellTemplate] models in the catalog's
            order, which for the built-in catalog is id order. Empty when nothing matches.

        Examples:
            ```python
            from osrlib.core.spells import caster_profile
            from osrlib.data import load_classes, load_spells

            catalog = load_spells()
            profile = caster_profile(load_classes().get("cleric"))
            first_level = catalog.by_list(profile.spell_list, 1)
            assert [spell.id for spell in first_level][:3] == [
                "cure_light_wounds",
                "detect_evil_c",
                "detect_magic_c",
            ]
            assert len(catalog.by_list(profile.spell_list)) > len(first_level)
            assert catalog.by_list("druid") == ()  # no such list in the built-in catalog
            ```
        """
        return tuple(
            template
            for template in self.spells
            if template.spell_list == spell_list and (level is None or template.level == level)
        )


class MemorizedSpell(_Model):
    """One spell a caster has ready to cast: which spell, and in which form.

    Construct one for each slot you want filled, and pass them to
    [`memorize_spells`][osrlib.core.spells.memorize_spells] or to the
    [`PrepareSpells`][osrlib.crawl.commands.PrepareSpells] command. Read them back from a
    character's `memorized_spells`, in the order they were prepared. Which copy goes depends on
    the order: casting spends the first copy that matches, and
    [`forget_excess_memorized`][osrlib.core.spells.forget_excess_memorized], which
    [`drain_levels`][osrlib.core.classes.drain_levels] calls, removes the last ones first.

    A copy has only a spell id and a form. What the spell can do comes from the template you get
    with [`SpellCatalog.get`][osrlib.core.spells.SpellCatalog.get].

    Examples:
        ```python
        from osrlib.core.spells import MemorizedSpell

        prepared = [MemorizedSpell(spell_id="magic_missile"), MemorizedSpell(spell_id="light_mu", reversed=True)]
        assert prepared[1].reversed  # this copy casts *darkness*, not *light*
        ```
    """

    model_config = ConfigDict(frozen=True)

    spell_id: str = Field(min_length=1)
    """The spell's id, like `"magic_missile"`.

    For the built-in ids, iterate [`load_spells`][osrlib.data.load_spells]`().spells` or see
    [the spell id index](https://mmacy.github.io/osrlib-python/reference/content-ids/spells/).
    """

    reversed: bool = False
    """True when this copy is prepared as the spell's reversed form.

    Only an arcane caster sets it, because in the SRD an arcane caster chooses the form when the
    spell is memorized. A divine caster memorizes the normal form and chooses the form when casting,
    so a divine caster's copies are always False, and
    [`memorize_spells`][osrlib.core.spells.memorize_spells] rejects a copy marked True.
    """


class CasterProfile(_Model):
    """What kind of caster a class is, and which spell list it draws on.

    Get one from [`caster_profile`][osrlib.core.spells.caster_profile], which reads it from a class
    definition. Pass it as the `profile` argument of
    [`validate_cast`][osrlib.core.spells.validate_cast] and
    [`cast_spell`][osrlib.core.spells.cast_spell].
    """

    model_config = ConfigDict(frozen=True)

    kind: Literal["divine", "arcane"]
    """`"divine"` for a class that prays for its spells, `"arcane"` for one that studies them from a book.

    The two kinds differ in three ways. Only an arcane caster has a spell book, which
    [`add_spell_to_book`][osrlib.core.spells.add_spell_to_book] adds to. Only an arcane caster
    chooses a spell's reversed form when memorizing it. Only a divine caster can cast any memorized
    copy in either form.
    """

    spell_list: str
    """The id of the spell list the class uses, like `"cleric"` or `"magic_user"`.

    It has to match [`SpellTemplate.spell_list`][osrlib.core.spells.SpellTemplate.spell_list] for
    the class to memorize or learn a spell. Pass it to
    [`SpellCatalog.by_list`][osrlib.core.spells.SpellCatalog.by_list] for the spells the class can
    choose from.
    """


def caster_profile(definition: ClassDefinition) -> CasterProfile | None:
    """Return how a class casts, or `None` if it casts nothing.

    Call this first when you're about to do anything with a character's spells. The result
    shows whether the class casts at all, and it returns the `profile` argument that
    [`validate_cast`][osrlib.core.spells.validate_cast] and
    [`cast_spell`][osrlib.core.spells.cast_spell] take. Use a `None` answer to leave spells out of
    a fighter's interface. [`memorize_spells`][osrlib.core.spells.memorize_spells] and
    [`add_spell_to_book`][osrlib.core.spells.add_spell_to_book] return a rejection, not an error,
    for a class with no profile.

    The answer comes from the class's ability tags, not from a list of built-in classes. A class you
    write casts when it has a `divine_magic` or `arcane_magic` ability. A
    [`ClassDefinition`][osrlib.core.classes.ClassDefinition] refuses such an ability without a
    `spell_list` in its `params`, and the profile's `spell_list` is that value.

    Args:
        definition: The class, as a [`ClassDefinition`][osrlib.core.classes.ClassDefinition]. For a
            character's class, pass [`Character.definition`][osrlib.core.character.Character.definition],
            which is the built-in class or the character's `custom_class`.

    Returns:
        The [`CasterProfile`][osrlib.core.spells.CasterProfile], or `None` when the class has
        neither casting tag.

    Examples:
        ```python
        from osrlib.core.spells import caster_profile
        from osrlib.data import load_classes

        classes = load_classes()
        magic_user = caster_profile(classes.get("magic_user"))
        assert (magic_user.kind, magic_user.spell_list) == ("arcane", "magic_user")
        assert caster_profile(classes.get("cleric")).kind == "divine"
        assert caster_profile(classes.get("fighter")) is None
        ```
    """
    for ability in getattr(definition, "abilities", ()):
        if ability.tag == "divine_magic":
            return CasterProfile(kind="divine", spell_list=str(ability.params["spell_list"]))
        if ability.tag == "arcane_magic":
            return CasterProfile(kind="arcane", spell_list=str(ability.params["spell_list"]))
    return None


def _entity_id(combatant: Any) -> str:
    identifier = getattr(combatant, "id", None)
    return identifier if identifier is not None else getattr(combatant, "name", "unknown")


def _target_ref(target: Any) -> str:
    """An explicit string target is a location ref. Anything else is an entity."""
    return target if isinstance(target, str) else _entity_id(target)


class MemorizationResult(_Model):
    """What came of a call to [`memorize_spells`][osrlib.core.spells.memorize_spells].

    One of the two fields is always empty. When the preparation was legal, the caster's memorized
    list was replaced, and `events` reports it. When it wasn't, `rejections` gives the reasons, and
    nothing changed. Check [`accepted`][osrlib.core.spells.MemorizationResult.accepted] rather
    than testing either tuple yourself.
    """

    model_config = ConfigDict(frozen=True)

    rejections: tuple[Rejection, ...] = ()
    """Why the preparation was refused, as [`Rejection`][osrlib.core.validation.Rejection] models.

    Each has a `code` and `params` you can turn into a message in your own words. Each problem found
    in the list has a rejection, not only the first, so a player can fix the whole list at once.
    Empty on success.
    """

    events: tuple[Event, ...] = ()
    """The one [`SpellsMemorizedEvent`][osrlib.core.events.SpellsMemorizedEvent], which lists what was prepared.

    Empty on a rejection.
    """

    @property
    def accepted(self) -> bool:
        """Whether the caster's memorized list was replaced.

        False means nothing changed, and `rejections` gives the reasons.
        """
        return not self.rejections


def memorize_spells(
    caster: Caster, definition: ClassDefinition, catalog: SpellCatalog, selections: Sequence[MemorizedSpell]
) -> MemorizationResult:
    """Fill a caster's spell slots for the day, replacing whatever was memorized before.

    Preparing comes before casting each day, and a caster with an empty memorized list can cast
    nothing. The list you pass replaces the old one entirely, because B/X has no way to refill one
    slot. A caster who casts one spell prepares the whole list again at the next opportunity. Then
    cast the copies with [`cast_spell`][osrlib.core.spells.cast_spell].

    What a caster may choose depends on the kind of caster, which
    [`caster_profile`][osrlib.core.spells.caster_profile] reports. A divine caster chooses from the
    whole class list and never marks a copy reversed, because they choose the form when casting. An
    arcane caster chooses only from their spell book, which
    [`add_spell_to_book`][osrlib.core.spells.add_spell_to_book] adds to, and chooses each copy's
    form now. For both, the number of copies at each spell level must fit the slots for the
    caster's current level, and the same spell can be prepared more than once.

    The rules about when a caster may prepare (once a day, after an uninterrupted night's sleep,
    over an hour) are part of exploration, so the
    [`PrepareSpells`][osrlib.crawl.commands.PrepareSpells] command in the crawl layer checks them.
    This function doesn't, so when you run the rules yourself, you decide when preparation is
    allowed.

    Args:
        caster: The [`Caster`][osrlib.core.creature.Caster] preparing spells, which a
            [`Character`][osrlib.core.character.Character] satisfies. This replaces its
            `memorized_spells`. Nothing changes when the call is rejected.
        definition: The caster's class, as a
            [`ClassDefinition`][osrlib.core.classes.ClassDefinition] from
            [`load_classes`][osrlib.data.load_classes]. Its progression row for the caster's level
            gives the slot counts.
        catalog: The spell catalog, from [`load_spells`][osrlib.data.load_spells].
        selections: The [`MemorizedSpell`][osrlib.core.spells.MemorizedSpell] copies to prepare, in
            the order you want them stored. Casting spends the first matching copy, and
            [`forget_excess_memorized`][osrlib.core.spells.forget_excess_memorized] removes the last
            ones first.

    Returns:
        A [`MemorizationResult`][osrlib.core.spells.MemorizationResult]. On success it has the
        memorized event. Otherwise it has every rejection found, and the caster is unchanged. The
        rejection codes are `magic.memorize.not_a_caster`, `magic.memorize.unknown_spell`,
        `magic.memorize.wrong_list`, `magic.memorize.divine_reverses_at_cast`,
        `magic.memorize.not_in_book`, `magic.memorize.not_reversible`, and
        `magic.memorize.slots_exceeded`.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.spells import MemorizedSpell, memorize_spells
        from osrlib.data import load_classes, load_spells

        streams = RngStreams(master_seed=3)
        catalog = load_spells()
        definition = load_classes().get("magic_user")
        zelia = create_character(
            name="Zelia",
            class_id="magic_user",
            alignment=Alignment.NEUTRAL,
            ruleset=Ruleset(),
            stream=streams.get(CHARACTER_CREATION_STREAM),
            starting_spell_ids=["sleep"],
        ).character

        prepared = memorize_spells(zelia, definition, catalog, [MemorizedSpell(spell_id="sleep")])
        assert prepared.accepted
        assert zelia.memorized_spells == (MemorizedSpell(spell_id="sleep"),)

        # A 1st-level magic-user has one first-level slot, so asking for two is refused whole.
        refused = memorize_spells(
            zelia, definition, catalog, [MemorizedSpell(spell_id="sleep"), MemorizedSpell(spell_id="sleep")]
        )
        assert not refused.accepted
        assert [rejection.code for rejection in refused.rejections] == ["magic.memorize.slots_exceeded"]
        assert zelia.memorized_spells == (MemorizedSpell(spell_id="sleep"),)  # the old list stands
        ```
    """
    profile = caster_profile(definition)
    if profile is None:
        return MemorizationResult(rejections=(_not_a_caster(definition),))
    rejections: list[Rejection] = []
    counts: dict[int, int] = {}
    for selection in selections:
        try:
            template = catalog.get(selection.spell_id)
        except ValueError:
            rejections.append(Rejection(code="magic.memorize.unknown_spell", params={"spell": selection.spell_id}))
            continue
        rejection = _selection_rejection(caster, profile, template, selection)
        if rejection is not None:
            rejections.append(rejection)
            continue
        counts[template.level] = counts.get(template.level, 0) + 1
    slots = definition.row(caster.level).spell_slots
    for spell_level, count in sorted(counts.items()):
        allowed = _slot_count(slots, spell_level)
        if count > allowed:
            rejections.append(
                Rejection(
                    code="magic.memorize.slots_exceeded",
                    params={"spell_level": spell_level, "slots": allowed, "selected": count},
                )
            )
    if rejections:
        return MemorizationResult(rejections=tuple(rejections))
    caster.memorized_spells = tuple(selections)
    event = SpellsMemorizedEvent(
        caster_id=_entity_id(caster),
        prepared=tuple(PreparedSpell(spell_id=copy.spell_id, reversed=copy.reversed) for copy in selections),
    )
    return MemorizationResult(events=(event,))


def _not_a_caster(definition: ClassDefinition) -> Rejection:
    """Return the refusal of a preparation for a class that casts nothing, for which `caster_profile` is None."""
    return Rejection(code="magic.memorize.not_a_caster", params={"class": definition.id})


def _reverses_at(profile: CasterProfile) -> Literal["memorize", "cast"]:
    """Return when a caster of this kind chooses the form of a spell that reverses.

    An arcane caster chooses it when memorizing, so `memorize_spells` takes a reversed selection and a cast must match
    the copy's form. A divine caster chooses it when casting, so `memorize_spells` refuses a reversed selection with
    `magic.memorize.divine_reverses_at_cast` and a cast matches any copy of the spell. It's the member view's
    `reverses_at`.
    """
    return "cast" if profile.kind == "divine" else "memorize"


def _slot_count(slots: Sequence[int], spell_level: int) -> int:
    """Return a progression row's slot count at a spell level, which is 0 past the end of the row."""
    return slots[spell_level - 1] if spell_level <= len(slots) else 0


def _selection_rejection(
    caster: Caster, profile: CasterProfile, template: SpellTemplate, selection: MemorizedSpell
) -> Rejection | None:
    """Return why `memorize_spells` refuses one copy for its spell and its form, or None when it doesn't.

    These are the checks of a single copy against the caster, once the spell is known to be in the catalog. The
    slot counts are checked over the whole selection, with `_slot_count`.
    """
    if template.spell_list != profile.spell_list:
        return Rejection(
            code="magic.memorize.wrong_list", params={"spell": selection.spell_id, "list": template.spell_list}
        )
    if _reverses_at(profile) == "cast" and selection.reversed:
        return Rejection(code="magic.memorize.divine_reverses_at_cast", params={"spell": selection.spell_id})
    if profile.kind == "arcane":
        if selection.spell_id not in getattr(caster, "spell_book", ()):
            return Rejection(code="magic.memorize.not_in_book", params={"spell": selection.spell_id})
        if selection.reversed and template.reversed_form is None:
            return Rejection(code="magic.memorize.not_reversible", params={"spell": selection.spell_id})
    return None


def _preparable_spell_ids(caster: Caster, definition: ClassDefinition, catalog: SpellCatalog) -> tuple[str, ...]:
    """Return the ids of the spells `memorize_spells` accepts one normal-form copy of, in the catalog's order.

    A spell is here exactly when that one-copy selection gets none of the rejections that belong to the spell and
    the caster: `not_a_caster`, `unknown_spell`, `wrong_list`, `not_in_book`, and `slots_exceeded`. Every spell in
    the catalog is known, and one copy exceeds the slots at its level only when there are none.
    """
    profile = caster_profile(definition)
    if profile is None:
        return ()
    slots = definition.row(caster.level).spell_slots
    book = set(getattr(caster, "spell_book", ())) if profile.kind == "arcane" else None
    return tuple(
        template.id
        for template in catalog.spells
        # The first three tests skip only spells that the checks after them refuse, and they cost less than the
        # MemorizedSpell and Rejection models those checks build. `_selection_rejection` decides every spell left.
        if template.spell_list == profile.spell_list
        and (book is None or template.id in book)
        and _slot_count(slots, template.level) > 0
        and _selection_rejection(caster, profile, template, MemorizedSpell(spell_id=template.id)) is None
    )


class SpellBookResult(_Model):
    """What came of a call to [`add_spell_to_book`][osrlib.core.spells.add_spell_to_book].

    One of the two fields is always empty. Either the spell went into the book and `events` reports
    it, or it didn't, `rejections` gives the reason, and the book is unchanged. Check
    [`accepted`][osrlib.core.spells.SpellBookResult.accepted] rather than testing either tuple
    yourself.
    """

    model_config = ConfigDict(frozen=True)

    rejections: tuple[Rejection, ...] = ()
    """Why the addition was refused, as [`Rejection`][osrlib.core.validation.Rejection] models.

    Each has a `code` and `params`. There's at most one, because the call stops at the first
    problem. Empty on success.
    """

    events: tuple[Event, ...] = ()
    """The one [`SpellBookUpdatedEvent`][osrlib.core.events.SpellBookUpdatedEvent] for the new spell.

    Empty on a rejection.
    """

    @property
    def accepted(self) -> bool:
        """Whether the spell went into the book.

        False means the book is unchanged, and `rejections` gives the reason.
        """
        return not self.rejections


def open_book_capacity(caster: Caster, definition: ClassDefinition, catalog: SpellCatalog) -> tuple[int, ...]:
    """Return how many more spells fit in an arcane caster's book, at each spell level.

    Call this before you offer a player a spell to learn, so the menu shows only the spell levels
    with room. [`add_spell_to_book`][osrlib.core.spells.add_spell_to_book] makes the same check and
    returns a rejection when there's no room. This function gives you the answer before that call.

    At each spell level, a book has room for as many spells as the caster could memorize at that
    level. Entry `i` of the answer is the room left at spell level `i + 1`: the caster's current slot
    count there, minus the spells the book already has there, and never below zero.

    A book loses no pages when its owner loses levels, so a drained caster can have more spells at
    a level than the level has room for. The count for that level is 0, and the caster can add nothing
    there until they regain levels.

    Args:
        caster: The [`Caster`][osrlib.core.creature.Caster], which a
            [`Character`][osrlib.core.character.Character] satisfies. The function reads its
            `spell_book` and `level` and changes nothing.
        definition: The caster's class, as a
            [`ClassDefinition`][osrlib.core.classes.ClassDefinition] from
            [`load_classes`][osrlib.data.load_classes].
        catalog: The spell catalog, from [`load_spells`][osrlib.data.load_spells], used to look up
            the level of each spell in the book.

    Returns:
        One count per spell level in the caster's `spell_slots`, lowest level first. An empty
        tuple for a class with no spell book, which is every divine caster and every class that
        casts nothing.

    Raises:
        ValueError: If the book has a spell id that isn't in `catalog`. The message includes the id.
            Pass the catalog the book's spells came from.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.spells import open_book_capacity
        from osrlib.data import load_classes, load_spells

        streams = RngStreams(master_seed=3)
        catalog = load_spells()
        classes = load_classes()
        definition = classes.get("magic_user")
        zelia = create_character(
            name="Zelia",
            class_id="magic_user",
            alignment=Alignment.NEUTRAL,
            ruleset=Ruleset(),
            stream=streams.get(CHARACTER_CREATION_STREAM),
            starting_spell_ids=["sleep"],
        ).character

        # One first-level slot, and the starting book already fills it.
        assert open_book_capacity(zelia, definition, catalog) == (0, 0, 0, 0, 0, 0)
        zelia.level = 3  # two first-level slots and one second-level
        assert open_book_capacity(zelia, definition, catalog) == (1, 1, 0, 0, 0, 0)
        assert open_book_capacity(zelia, classes.get("cleric"), catalog) == ()  # clerics keep no book
        ```
    """
    profile = caster_profile(definition)
    if profile is None or profile.kind != "arcane":
        return ()
    slots = definition.row(caster.level).spell_slots
    held: dict[int, int] = {}
    for held_id in caster.spell_book:
        spell_level = catalog.get(held_id).level
        held[spell_level] = held.get(spell_level, 0) + 1
    return tuple(max(0, capacity - held.get(index + 1, 0)) for index, capacity in enumerate(slots))


def add_spell_to_book(
    caster: Caster, definition: ClassDefinition, catalog: SpellCatalog, spell_id: str
) -> SpellBookResult:
    """Write a spell into an arcane caster's spell book.

    An arcane caster prepares spells only from their spell book, so this is how they get more spells
    to choose from: when they gain a level, find a mentor, or copy a captured book. Call
    [`open_book_capacity`][osrlib.core.spells.open_book_capacity] first to show only the spell
    levels with room, and [`SpellCatalog.by_list`][osrlib.core.spells.SpellCatalog.by_list] to list
    what the class can learn. Once a spell is in the book,
    [`memorize_spells`][osrlib.core.spells.memorize_spells] can prepare it.

    At each spell level, the book has room for as many spells as the caster could memorize at that
    level, and it never has the same spell twice. A caster who loses levels keeps every spell in the
    book, and can add no more at a level until it has room again.

    This function only writes the spell in. What learning costs and how long it takes are up to
    you, and this function doesn't charge money or spend game time. In a session,
    [`LearnSpell`][osrlib.crawl.commands.LearnSpell] calls this function, and the command spends no
    game time either.

    Args:
        caster: The [`Caster`][osrlib.core.creature.Caster] learning the spell, a
            [`Character`][osrlib.core.character.Character] with an arcane class. The function adds
            one id to its `spell_book`. Nothing changes when the call is rejected.
        definition: The caster's class, as a
            [`ClassDefinition`][osrlib.core.classes.ClassDefinition] from
            [`load_classes`][osrlib.data.load_classes].
        catalog: The spell catalog, from [`load_spells`][osrlib.data.load_spells].
        spell_id: The spell to write in. For the ids the class may learn, call
            [`SpellCatalog.by_list`][osrlib.core.spells.SpellCatalog.by_list], or see
            [the spell id index](https://mmacy.github.io/osrlib-python/reference/content-ids/spells/) for every built-in
            id.

    Returns:
        A [`SpellBookResult`][osrlib.core.spells.SpellBookResult]. On success it has the
        book-updated event. Otherwise it has one rejection, and the book is unchanged. The rejection
        codes are `magic.book.not_arcane` for a class with no book, `magic.book.unknown_spell`,
        `magic.book.wrong_list` for a spell from another class's list, `magic.book.duplicate` for a
        spell already in the book, and `magic.book.capacity_exceeded` for a spell level with no
        room.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.spells import add_spell_to_book
        from osrlib.data import load_classes, load_spells

        streams = RngStreams(master_seed=3)
        catalog = load_spells()
        definition = load_classes().get("magic_user")
        zelia = create_character(
            name="Zelia",
            class_id="magic_user",
            alignment=Alignment.NEUTRAL,
            ruleset=Ruleset(),
            stream=streams.get(CHARACTER_CREATION_STREAM),
            starting_spell_ids=["sleep"],
        ).character
        zelia.level = 3  # room for one more first-level spell

        learned = add_spell_to_book(zelia, definition, catalog, "magic_missile")
        assert learned.accepted
        assert zelia.spell_book == ("sleep", "magic_missile")

        refused = add_spell_to_book(zelia, definition, catalog, "cure_light_wounds")
        assert [rejection.code for rejection in refused.rejections] == ["magic.book.wrong_list"]
        ```
    """
    rejection = _book_rejection(caster, definition, catalog, spell_id)
    if rejection is not None:
        return SpellBookResult(rejections=(rejection,))
    caster.spell_book = (*caster.spell_book, spell_id)
    return SpellBookResult(events=(SpellBookUpdatedEvent(caster_id=_entity_id(caster), spell_id=spell_id),))


def _book_rejection(
    caster: Caster, definition: ClassDefinition, catalog: SpellCatalog, spell_id: str
) -> Rejection | None:
    """Return why `add_spell_to_book` refuses a spell, or None when it accepts it.

    The checks run in a fixed order and stop at the first that fails. This function makes the checks of the class
    and of the spell's id, and `_book_template_rejection` makes the rest.
    """
    profile = caster_profile(definition)
    if profile is None or profile.kind != "arcane":
        return Rejection(code="magic.book.not_arcane", params={"class": definition.id})
    try:
        template = catalog.get(spell_id)
    except ValueError:
        return Rejection(code="magic.book.unknown_spell", params={"spell": spell_id})
    return _book_template_rejection(caster, definition, catalog, profile, template)


def _book_template_rejection(
    caster: Caster,
    definition: ClassDefinition,
    catalog: SpellCatalog,
    profile: CasterProfile,
    template: SpellTemplate,
    *,
    open_slots: tuple[int, ...] | None = None,
) -> Rejection | None:
    """Return why `add_spell_to_book` refuses a spell of the catalog for an arcane caster, or None when it accepts it.

    `profile` is the caster's arcane profile, and `template` is the spell from `catalog`. `open_slots` is the
    caster's `open_book_capacity`, which a caller checking many spells against one book passes so that it's computed
    once. Without it, the capacity is computed only for a spell that passes every earlier check.
    """
    if template.spell_list != profile.spell_list:
        return Rejection(code="magic.book.wrong_list", params={"spell": template.id, "list": template.spell_list})
    if template.id in caster.spell_book:
        return Rejection(code="magic.book.duplicate", params={"spell": template.id})
    if open_slots is None:
        open_slots = open_book_capacity(caster, definition, catalog)
    if _slot_count(open_slots, template.level) == 0:
        capacity = _slot_count(definition.row(caster.level).spell_slots, template.level)
        return Rejection(
            code="magic.book.capacity_exceeded",
            params={"spell": template.id, "spell_level": template.level, "capacity": capacity},
        )
    return None


def _learnable_spell_ids(caster: Caster, definition: ClassDefinition, catalog: SpellCatalog) -> tuple[str, ...]:
    """Return the ids of the spells `add_spell_to_book` accepts, in the catalog's order.

    It's empty for a class with no spell book. Like `open_book_capacity`, it raises `ValueError` when the book has a
    spell that isn't in `catalog`.
    """
    profile = caster_profile(definition)
    if profile is None or profile.kind != "arcane":
        return ()
    open_slots = open_book_capacity(caster, definition, catalog)
    book = set(caster.spell_book)
    return tuple(
        template.id
        for template in catalog.spells
        # The first three tests skip only spells that `_book_template_rejection` refuses, without building the
        # Rejection model. It decides every spell left.
        if template.spell_list == profile.spell_list
        and template.id not in book
        and _slot_count(open_slots, template.level) > 0
        and _book_template_rejection(caster, definition, catalog, profile, template, open_slots=open_slots) is None
    )


def forget_excess_memorized(caster: Caster, definition: ClassDefinition, catalog: SpellCatalog) -> list[Event]:
    """Remove the memorized copies a caster no longer has slots for.

    Call this after anything that lowers a caster's level, which in B/X means energy drain. The
    caster's slots shrink with the level, and the spells they had prepared may no longer fit. This
    call removes the extra copies. [`drain_levels`][osrlib.core.classes.drain_levels] calls it for
    you. If you lower a caster's level some other way, call it yourself, or the caster keeps spells
    they no longer have slots for.

    When everything still fits, nothing changes, so you can call this after any level change. Each
    spell level is counted separately: a caster who lost a second-level slot forgets a second-level
    spell and keeps their first-level ones.

    The SRD doesn't say which copy goes, so osrlib removes the most recently prepared copies first,
    the ones at the end of the caster's `memorized_spells`. That choice depends only on the list,
    so it's the same on every replay.

    Args:
        caster: The [`Caster`][osrlib.core.creature.Caster] who lost levels, which a
            [`Character`][osrlib.core.character.Character] satisfies. The function removes copies
            from its `memorized_spells`.
        definition: The caster's class, as a
            [`ClassDefinition`][osrlib.core.classes.ClassDefinition] from
            [`load_classes`][osrlib.data.load_classes]. Its row for the caster's new level gives
            the slot counts.
        catalog: The spell catalog, from [`load_spells`][osrlib.data.load_spells], used to look up
            the level of each memorized spell.

    Returns:
        One [`SpellForgottenEvent`][osrlib.core.events.SpellForgottenEvent] per copy removed, the
        last-prepared copy first. Empty when everything still fits.

    Raises:
        ValueError: If a memorized copy has a spell id that isn't in `catalog`. The message
            includes the id. Pass the catalog the copies came from.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.spells import MemorizedSpell, forget_excess_memorized, memorize_spells
        from osrlib.data import load_classes, load_spells

        streams = RngStreams(master_seed=3)
        catalog = load_spells()
        definition = load_classes().get("cleric")
        aldis = create_character(
            name="Aldis",
            class_id="cleric",
            alignment=Alignment.LAWFUL,
            ruleset=Ruleset(),
            stream=streams.get(CHARACTER_CREATION_STREAM),
        ).character
        aldis.level = 3  # two first-level slots
        memorize_spells(
            aldis,
            definition,
            catalog,
            [MemorizedSpell(spell_id="cure_light_wounds"), MemorizedSpell(spell_id="light_c")],
        )

        aldis.level = 2  # drained back to one slot
        forgotten = forget_excess_memorized(aldis, definition, catalog)
        assert [event.spell_id for event in forgotten] == ["light_c"]  # the copy prepared last
        assert aldis.memorized_spells == (MemorizedSpell(spell_id="cure_light_wounds"),)
        assert forget_excess_memorized(aldis, definition, catalog) == []  # nothing left over
        ```
    """
    memorized = list(getattr(caster, "memorized_spells", ()))
    if not memorized:
        return []
    slots = definition.row(caster.level).spell_slots
    counts: dict[int, int] = {}
    levels: list[int] = []
    for copy in memorized:
        spell_level = catalog.get(copy.spell_id).level
        levels.append(spell_level)
        counts[spell_level] = counts.get(spell_level, 0) + 1
    overage = {
        spell_level: count - (slots[spell_level - 1] if spell_level <= len(slots) else 0)
        for spell_level, count in counts.items()
    }
    events: list[Event] = []
    dropped: set[int] = set()
    for index in range(len(memorized) - 1, -1, -1):
        spell_level = levels[index]
        if overage.get(spell_level, 0) > 0:
            overage[spell_level] -= 1
            dropped.add(index)
            copy = memorized[index]
            events.append(
                SpellForgottenEvent(caster_id=_entity_id(caster), spell_id=copy.spell_id, reversed=copy.reversed)
            )
    if dropped:
        caster.memorized_spells = tuple(copy for index, copy in enumerate(memorized) if index not in dropped)
    return events


class CastContext(_Model):
    """Facts about a cast's situation that osrlib can't work out, which you state for the rules to use.

    Construct one and pass it to [`validate_cast`][osrlib.core.spells.validate_cast],
    [`cast_spell`][osrlib.core.spells.cast_spell],
    [`validate_scroll_cast`][osrlib.core.spells.validate_scroll_cast], or
    [`cast_from_scroll`][osrlib.core.spells.cast_from_scroll]. Every field is optional. The default
    context sets none of them, which is right when none of these facts applies.

    At the table, a referee answers these questions, and osrlib has nothing to answer them from. It has
    no map, so it can't work out how far away the target is. It has no model of restraints, so it
    can't tell that the caster is tied up. It doesn't record the cause of death, so it can't tell that the
    target died of poison.

    A rule whose field you leave unset doesn't apply. Range goes unchecked if you give no
    distance, and *raise dead* raises nobody if you give no number of days since death.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.spells import CastContext, MemorizedSpell, caster_profile, memorize_spells, validate_cast
        from osrlib.data import load_classes, load_spells

        catalog = load_spells()
        definition = load_classes().get("magic_user")
        zelia = create_character(
            name="Zelia",
            class_id="magic_user",
            alignment=Alignment.NEUTRAL,
            ruleset=Ruleset(),
            stream=RngStreams(master_seed=5).get(CHARACTER_CREATION_STREAM),
            starting_spell_ids=["sleep"],
        ).character
        memorize_spells(zelia, definition, catalog, [MemorizedSpell(spell_id="sleep")])
        profile = caster_profile(definition)
        sleep = catalog.get("sleep")

        # Her captors have gagged her, so she can't speak the words.
        refused = validate_cast(zelia, sleep, "hd_budget", profile=profile, context=CastContext(gagged=True))
        print([(rejection.code, rejection.params["restraint"]) for rejection in refused])
        # [('magic.cast.caster_restrained', 'gagged')]
        ```
    """

    model_config = ConfigDict(frozen=True)

    in_combat: bool = False
    """True when the cast happens in a fight.

    In combat, a touch spell like *cause light wounds* needs a melee attack roll and can miss. A touch on a target
    under *mirror image* destroys one image instead, with no roll and no effect on the target, as
    [`pop_mirror_image`][osrlib.core.spells.pop_mirror_image] describes. Outside combat, the caster touches the target
    without a roll.
    """

    range_scale: Literal[1, 3] = Field(default=1, exclude_if=lambda scale: scale == 1)
    """Multiplier for the spell's base range and extra feet per level. Use 1 in a dungeon or in a battle on a
    grid (the default), or 3 in an abstract battle on a wilderness hex.

    Pass the catalog spell and the actual distance in feet. With `CastContext(distance_feet=450, range_scale=3)`,
    *magic missile* reaches its target. Touch still reaches 5 feet. Areas and ranges already in yards stay unchanged."""

    distance_feet: int | None = None
    """How far the target is from the caster, in feet.

    Setting it turns on the range check in validation. Validation rejects the cast when the distance is
    more than the spell's [`RangeSpec`][osrlib.core.spells.RangeSpec] reaches at the caster level
    in use. For a reversed cast, that's the reverse's own range when it states one, as
    [`SpellTemplate.range_spec_for`][osrlib.core.spells.SpellTemplate.range_spec_for] returns it. A touch
    spell reaches 5', so a touch spell at more than 5' is rejected too. Leave it unset,
    and no range check happens.
    """

    bound: bool = False
    """True when the caster is tied or held so that they can't gesture. Validation rejects the cast."""

    gagged: bool = False
    """True when the caster can't speak. Validation rejects the cast."""

    rounds_since_death: int | None = None
    """How many rounds ago the target died, for *neutralize poison*.

    That spell revives a character killed by poison within the last 10 rounds. The kernel doesn't track the cause of
    death, so when you set this field, you state that poison was the cause. Leave it unset for a death by any other
    cause. A [`GameSession`][osrlib.crawl.session.GameSession] sets it from its death records, and only for a death
    by poison.
    """

    days_since_death: int | None = None
    """How many days ago the target died, for *raise dead*.

    That spell can raise a character dead up to 4 days for each caster level above 7th. Leave it
    unset, and nobody is raised. A [`GameSession`][osrlib.crawl.session.GameSession] sets it from its death records
    for every cast, in a battle or outside one.
    """

    target_retreating: bool = False
    """True when the target of a touch spell is retreating, for the touch attack roll in combat.

    The OSE SRD's Combat page gives the opponent of a retreating combatant "a +2 bonus to all attacks against the
    retreating combatant" and ignores its shield. With this field set, the touch attack that
    [`in_combat`][osrlib.core.spells.CastContext.in_combat] calls for is rolled with
    [`AttackContext.defender_retreating`][osrlib.core.combat.AttackContext.defender_retreating] set, so it gets the
    +2, ignores the shield, and its [`AttackRolledEvent`][osrlib.core.events.AttackRolledEvent] has
    `defender_retreating` set. It changes nothing else about the cast. A
    [`GameSession`][osrlib.crawl.session.GameSession] sets it in a battle on a member's cast or scroll at a monster in a
    group that runs, and on an NPC adventurer's cast at a member who declared a retreat that round.
    """

    strength_tiers: dict[str, str] = {}
    """Entity ids mapped to `"augmented"` or `"giant"`, for *web*.

    A stronger creature breaks free of a web sooner. A creature you don't list breaks free at
    normal strength. You state it here because *web* doesn't check a creature's items or effects for strength,
    not even a girdle of giant strength.
    """


_CANNOT_CAST_CONDITIONS = (
    Condition.DEAD,
    Condition.PETRIFIED,
    Condition.PARALYSED,
    Condition.ASLEEP,
    Condition.SILENCED,
    Condition.FEEBLEMINDED,
    Condition.WEAKENED,
)


def _mode_effect(mode: SpellMode) -> SpellEffect:
    """The mode's effect, model-validated as present on every automated mode."""
    if mode.effect is None:
        raise ValueError(f"mode {mode.key!r} is manual and carries no effect")
    return mode.effect


def _missile_terms(params: Mapping[str, Any]) -> tuple[int, int, int]:
    """Return a missile effect's `missiles_base`, `missiles_step`, and `missiles_per_levels`, as `_missile_count` uses.

    Raises:
        ValueError: If one isn't a whole number, or `missiles_per_levels` is 0, which the count divides by, or the
            count can be below 1 at some caster level: `missiles_base` is below 1, `missiles_step` is below 0, or
            `missiles_per_levels` is below 1 while `missiles_step` is above 0.
    """
    base = _whole_number_param(params, "missiles_base", 1)
    step = _whole_number_param(params, "missiles_step", 0)
    per = _whole_number_param(params, "missiles_per_levels", 1)
    if per == 0:
        raise ValueError("the missiles_per_levels param can't be 0, because the missile count divides by it")
    if base < 1:
        raise ValueError(
            f"the missiles_base param can't be below 1, got {base}, because it's how many missiles a 1st-level caster "
            "shoots"
        )
    if step < 0:
        raise ValueError(
            f"the missiles_step param can't be below 0, got {step}, because the missile count would fall below 1 at a "
            "high enough level"
        )
    if per < 0 and step > 0:
        raise ValueError(
            f"the missiles_per_levels param can't be below 1 while missiles_step is above 0, got {per}, because the "
            "missile count would fall below 1 at a high enough level"
        )
    return base, step, per


def _missile_count(effect: SpellEffect, caster_level: int) -> int:
    base, step, per = _missile_terms(effect.params)
    return base + step * ((caster_level - 1) // per)


def _scaled_range(spell: SpellTemplate, range_scale: Literal[1, 3], *, reversed: bool) -> RangeSpec:
    """Return the range for both casting and display, including any extra feet per level."""
    spec = spell.range_spec_for(reversed=reversed)
    if range_scale == 1 or spec.kind not in ("feet", "per_level"):
        return spec
    form = spell.reversed_form if reversed and spell.reversed_form is not None else spell
    if form.modes and all(
        mode.targeting is not None
        and mode.targeting.mode is TargetingMode.AREA
        and mode.effect is not None
        and _flag_param(mode.effect.params, "includes_caster")
        for mode in form.modes
    ):
        # A ward centred on the caster gives its radius as its range.
        return spec
    return spec.model_copy(
        update={
            "feet": _scaled_feet(spec.feet, range_scale) if spec.feet is not None else None,
            "per_level_feet": _scaled_feet(spec.per_level_feet, range_scale)
            if spec.per_level_feet is not None
            else None,
        }
    )


def _max_range_feet(
    spell: SpellTemplate, caster_level: int, *, reversed: bool, range_scale: Literal[1, 3] = 1
) -> int | None:
    """How far the cast reaches at the caster level, in feet, or None when its range has no distance to check.

    A reversed cast reaches as far as `spell.range_spec_for(reversed=True)` says. A touch spell reaches as far as a
    melee attack, `MELEE_REACH_FEET`, because the caster has to touch the target.
    """
    spec = _scaled_range(spell, range_scale, reversed=reversed)
    if spec.kind == "touch":
        return MELEE_REACH_FEET
    if spec.kind in ("feet", "yards"):
        return spec.feet
    if spec.kind == "per_level":
        return (spec.feet or 0) + (spec.per_level_feet or 0) * caster_level
    return None


def _needs_creatures(mode: SpellMode) -> bool:
    """Return whether every target of an automated mode has to be a creature, not a location string.

    A location can't roll a saving throw, take damage or healing, die, come back to life, or count against a pool
    of Hit Dice. An effect on a location grants no condition or modifiers either. *Web* is the one condition mode
    that works on a location, because cast there it drops the condition and entangles whoever enters the cell. A
    cure that ends only conditions, like *cure disease*, needs a creature, because only a creature has conditions.
    A cure that ends effects, like *light*'s `cancel`, takes a location.
    """
    effect, targeting = mode.effect, mode.targeting
    if effect is None or targeting is None:
        return False
    if targeting.creatures_only:
        return True
    if mode.save is not None or targeting.mode is TargetingMode.HD_BUDGET:
        return True
    if effect.kind in ("damage", "heal", "kill", "restore_life") or effect.modifiers:
        return True
    if effect.kind == "cure" and effect.cures_conditions and not effect.cures_effect_kinds:
        return True
    return effect.condition is not None and "escape_dice" not in effect.params


def _memorized_index(caster: Any, spell: SpellTemplate, reversed: bool, profile: CasterProfile) -> int | None:
    """Return the index of the first matching memorized copy (lowest index).

    Divine casters match any copy of the spell, since the reversed flag is chosen freely at cast,
    whatever their spell list. Arcane casters fixed the form at memorization, so the flag must
    match.
    """
    for index, copy in enumerate(getattr(caster, "memorized_spells", ())):
        if copy.spell_id != spell.id:
            continue
        if _reverses_at(profile) == "cast" or copy.reversed == reversed:
            return index
    return None


def validate_cast(
    caster: Caster,
    spell: SpellTemplate,
    mode: str,
    *,
    profile: CasterProfile | None,
    reversed: bool = False,
    targets: Sequence[Creature | str] = (),
    context: CastContext | None = None,
    ledger: EffectsLedger | None = None,
) -> list[Rejection]:
    """Check whether a cast is legal, without casting it.

    Call this to decide whether to offer a cast at all, to grey out a spell in a menu, or to explain
    to a player why they can't cast it. Then call [`cast_spell`][osrlib.core.spells.cast_spell],
    which runs the same checks and raises if any fail, so a cast that passes here and is then made
    with the same arguments isn't refused.

    This function draws nothing from an RNG stream and changes neither the caster nor the ledger,
    so you can call it as often as you like. It doesn't check whether a target is the kind of
    creature the spell affects. Casting settles that, because a check that rejected *charm person*
    aimed at a disguised doppelganger would tell the player what the doppelganger is. Such a cast
    is legal: it resolves, spends the copy, and affects nobody.

    It checks these things:

    - The caster can cast. A dead, petrified, paralysed, asleep, silenced, feebleminded, weakened,
      bound, or gagged caster can't, and neither can a caster inside their *anti-magic shell*.
    - The caster has a memorized copy in the form asked for.
    - The spell has the form and the mode asked for.
    - The number of targets suits the mode. For *magic missile*, that's exactly one target per
      missile the caster's level gives.
    - Each target is a creature when the mode works only on creatures. A location string can't
      make a saving throw, take damage or healing, die, come back to life, or count against a
      pool of Hit Dice, and an effect on a location grants no condition or modifiers. *Web*,
      *dispel magic*, the cure modes that end effects, like *light*'s `cancel`, and the modes that
      attach an effect with no condition or modifiers, like *light*'s `illuminate`, still take a
      location. A cure mode that ends only conditions, such as *cure disease*'s, needs a creature,
      and so does a mode whose targeting sets
      [`creatures_only`][osrlib.core.spells.TargetingSpec.creatures_only], such as *fly*'s.
    - Each target is a door reference when the mode's effect is a `door` effect, such as *knock*'s. A door
      reference is a location string that starts with `door:`.
    - The target is in range, but only when the context gives a distance. A reversed cast is checked
      against the reverse's own range when it has one. For example, *cause fear* reaches 120 feet by default
      or 360 feet with [`CastContext.range_scale`][osrlib.core.spells.CastContext.range_scale] set to 3.

    It doesn't check for a cleric's holy symbol. In the SRD, a cleric carries one as part of their
    class, not as a condition of casting, so if you require one, check the inventory yourself.

    Args:
        caster: The [`Caster`][osrlib.core.creature.Caster], which a
            [`Character`][osrlib.core.character.Character] satisfies. Read, never written.
        spell: The [`SpellTemplate`][osrlib.core.spells.SpellTemplate] to cast, from
            [`SpellCatalog.get`][osrlib.core.spells.SpellCatalog.get].
        mode: Which usage of the spell, by its [`SpellMode.key`][osrlib.core.spells.SpellMode.key].
            A key the chosen form doesn't have is a rejection, not an exception.
        profile: The caster's [`CasterProfile`][osrlib.core.spells.CasterProfile], from
            [`caster_profile`][osrlib.core.spells.caster_profile]. Which memorized copies match
            depends on it: a divine caster's copy can be cast in either form, and an arcane caster's only in
            the form it was prepared in. `None` skips the memorized-copy check, which is how
            [`validate_scroll_cast`][osrlib.core.spells.validate_scroll_cast] calls this for a
            scroll.
        reversed: True to cast the spell's reversed form.
        targets: The candidate targets: [`Creature`][osrlib.core.creature.Creature] values, which a
            `Character` and a [`MonsterInstance`][osrlib.core.monsters.MonsterInstance] both
            satisfy, or location strings for spells you attach to a place rather than a
            creature. The checks count them and look for a location where the mode needs a
            creature. They don't check what kind of creature each one is.
        context: The [`CastContext`][osrlib.core.spells.CastContext] with the facts you state about
            the situation. `None` states nothing.
        ledger: The [`EffectsLedger`][osrlib.core.effects.EffectsLedger], checked for an effect on
            the caster that prevents casting, like *anti-magic shell*. With `None`, the check finds
            no such effect, so pass the ledger that contains the caster's effects.

    Returns:
        The reasons the cast is illegal, as [`Rejection`][osrlib.core.validation.Rejection] models
        with a `code` and `params`. Empty when the cast may go ahead. A caster who can't cast, or a
        form or mode the spell doesn't have, returns that one rejection alone. The other checks
        each add a rejection, and each location where the mode needs a creature adds one. The codes
        are `magic.cast.caster_incapacitated`, `magic.cast.caster_restrained`,
        `magic.cast.anti_magic_shell`, `magic.cast.not_reversible`, `magic.cast.unknown_mode`,
        `magic.cast.not_memorized`, `magic.cast.target_count`,
        `magic.cast.target_must_be_creature`, `magic.cast.target_must_be_door`, and `magic.cast.out_of_range`. The
        params of `magic.cast.target_must_be_creature` are `spell`, `mode`, and the location in `target`, and those of
        `magic.cast.target_must_be_door` are `spell`, `mode`, and the id or location in `target`.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.monsters import MONSTER_SPAWN_STREAM, spawn_monster
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.spells import CastContext, MemorizedSpell, caster_profile, memorize_spells, validate_cast
        from osrlib.data import load_classes, load_monsters, load_spells

        streams = RngStreams(master_seed=5)
        catalog = load_spells()
        definition = load_classes().get("magic_user")
        zelia = create_character(
            name="Zelia",
            class_id="magic_user",
            alignment=Alignment.NEUTRAL,
            ruleset=Ruleset(),
            stream=streams.get(CHARACTER_CREATION_STREAM),
            starting_spell_ids=["magic_missile"],
        ).character
        memorize_spells(zelia, definition, catalog, [MemorizedSpell(spell_id="magic_missile")])
        template = load_monsters().get("goblin")
        goblin = spawn_monster(template, id="monster-0001", stream=streams.get(MONSTER_SPAWN_STREAM))

        profile = caster_profile(definition)
        missile = catalog.get("magic_missile")
        assert validate_cast(zelia, missile, "missiles", profile=profile, targets=[goblin]) == []

        # The same cast at a goblin 200 feet away, which is past the spell's 150 feet.
        refused = validate_cast(
            zelia,
            missile,
            "missiles",
            profile=profile,
            targets=[goblin],
            context=CastContext(distance_feet=200),
        )
        assert [rejection.code for rejection in refused] == ["magic.cast.out_of_range"]
        assert refused[0].params["range_feet"] == 150
        ```
    """
    context = context or CastContext()
    caster_id = _entity_id(caster)
    rejections: list[Rejection] = []
    for condition in _CANNOT_CAST_CONDITIONS:
        if has_condition(caster, condition):
            return [
                Rejection(
                    code="magic.cast.caster_incapacitated",
                    params={"caster": caster_id, "condition": condition.value},
                )
            ]
    if context.bound or context.gagged:
        return [
            Rejection(
                code="magic.cast.caster_restrained",
                params={"caster": caster_id, "restraint": "bound" if context.bound else "gagged"},
            )
        ]
    if ledger is not None and any(
        effect.definition.kind == "anti_magic_shell" for effect in ledger.active_on(caster_id)
    ):
        return [Rejection(code="magic.cast.anti_magic_shell", params={"caster": caster_id})]
    if reversed and spell.reversed_form is None:
        return [Rejection(code="magic.cast.not_reversible", params={"spell": spell.id})]
    try:
        spell_mode = spell.mode(mode, reversed=reversed)
    except ValueError:
        return [Rejection(code="magic.cast.unknown_mode", params={"spell": spell.id, "mode": mode})]
    if profile is not None and _memorized_index(caster, spell, reversed, profile) is None:
        rejections.append(Rejection(code="magic.cast.not_memorized", params={"spell": spell.id, "reversed": reversed}))
    targeting = spell_mode.targeting
    if targeting is not None:
        count = len(targets)
        if targeting.mode is TargetingMode.SELF and count != 0:
            rejections.append(
                Rejection(code="magic.cast.target_count", params={"mode": mode, "expected": 0, "supplied": count})
            )
        elif targeting.mode is TargetingMode.SINGLE and count != 1:
            rejections.append(
                Rejection(code="magic.cast.target_count", params={"mode": mode, "expected": 1, "supplied": count})
            )
        elif targeting.mode is TargetingMode.UP_TO_N and spell_mode.effect is not None:
            if "missiles_base" in spell_mode.effect.params:
                required = _missile_count(spell_mode.effect, caster.level)
                if count != required:
                    rejections.append(
                        Rejection(
                            code="magic.cast.target_count",
                            params={"mode": mode, "expected": required, "supplied": count},
                        )
                    )
            elif count < 1:
                rejections.append(
                    Rejection(code="magic.cast.target_count", params={"mode": mode, "expected": 1, "supplied": 0})
                )
        elif targeting.mode is TargetingMode.HD_BUDGET and count < 1:
            rejections.append(
                Rejection(code="magic.cast.target_count", params={"mode": mode, "expected": 1, "supplied": 0})
            )
    if _needs_creatures(spell_mode):
        rejections.extend(
            Rejection(
                code="magic.cast.target_must_be_creature",
                params={"spell": spell.id, "mode": mode, "target": target},
            )
            for target in targets
            if isinstance(target, str)
        )
    if spell_mode.effect is not None and spell_mode.effect.kind == "door":
        rejections.extend(
            Rejection(
                code="magic.cast.target_must_be_door",
                params={"spell": spell.id, "mode": mode, "target": _target_ref(target)},
            )
            for target in targets
            if not (isinstance(target, str) and target.startswith(_DOOR_REF_PREFIX))
        )
    if context.distance_feet is not None:
        maximum = _max_range_feet(spell, caster.level, reversed=reversed, range_scale=context.range_scale)
        if maximum is not None and context.distance_feet > maximum:
            rejections.append(
                Rejection(
                    code="magic.cast.out_of_range",
                    params={"spell": spell.id, "distance_feet": context.distance_feet, "range_feet": maximum},
                )
            )
    return rejections


class CastResult(_Model):
    """What a cast did: which copy was spent, who it reached, and everything that happened.

    [`cast_spell`][osrlib.core.spells.cast_spell] and
    [`cast_from_scroll`][osrlib.core.spells.cast_from_scroll] return one. A result always describes
    a cast that happened, because an illegal cast raises instead. By the time you have a result,
    the copy is spent, and the targets, the caster, and the ledger have changed. Publish `events`
    to whatever shows the game, and read `manual`, `no_effect`, and `affected_ids` to tell the
    player what happened.

    Two outcomes need more than the events. `manual` means osrlib spent the copy and resolved
    nothing: `prose` has the SRD text, and you decide what happened. `no_effect`
    means the cast resolved and reached nobody, because no candidate was eligible, every target
    saved or was immune, or a touch attack missed. In both cases the copy is gone. osrlib
    refunds nothing once a cast resolves, because a refund would tell the player something they had no
    way to know, like the fact that the creature they aimed at was immune.
    """

    model_config = ConfigDict(frozen=True)

    spell_id: str
    """The id of the spell that was cast, which [`SpellCatalog.get`][osrlib.core.spells.SpellCatalog.get] takes."""

    mode: str
    """The [`SpellMode.key`][osrlib.core.spells.SpellMode.key] of the mode that was cast."""

    reversed: bool = False
    """True when the reversed form was cast."""

    manual: bool = False
    """True when the mode is one osrlib doesn't resolve. Read `prose`, and decide what happens."""

    no_effect: bool = False
    """True when the cast resolved and reached nobody. The copy is still spent."""

    prose: str = ""
    """The SRD text of the mode that was cast, to show a player."""

    affected_ids: tuple[str, ...] = ()
    """The entity id of each creature the cast reached, in the order it was reached, each once.

    For a cast at a place, it has the location string you passed as a target instead. Empty when
    `no_effect` or `manual` is set.
    """

    events: tuple[Event, ...] = ()
    """Everything that happened, in order.

    The [`SpellCastEvent`][osrlib.core.events.SpellCastEvent] comes first. Its `target_ids` are the
    candidates you passed, not only the ones reached. Then come the events for each saving throw,
    each wound, and each effect attached or released. Publish these, and keep them for a replay.
    """


class _CastState:
    """Mutable bookkeeping shared by the branches of the interpreter that resolve a mode."""

    def __init__(self) -> None:
        self.events: list[Event] = []
        self.affected: list[str] = []

    def affect(self, target: Any) -> None:
        ref = _target_ref(target)
        if ref not in self.affected:
            self.affected.append(ref)


def _check_cast_arguments(reversed: object, targets: object) -> None:
    """Refuse the `reversed` and `targets` of a cast that are of the wrong type, before any draw, with `ValueError`."""
    _require_bool("reversed", reversed)
    _require_sequence("targets", targets, (str, Creature))


def cast_spell(
    caster: Caster,
    spell: SpellTemplate,
    mode: str,
    *,
    profile: CasterProfile,
    reversed: bool = False,
    targets: Sequence[Creature | str] = (),
    context: CastContext | None = None,
    ledger: EffectsLedger,
    clock: GameClock,
    allocator: Any,
    registry: dict[str, Any],
    ruleset: Ruleset,
    stream: RngStream,
    effects_stream: RngStream,
) -> CastResult:
    """Cast a memorized spell: spend the copy, resolve the mode, and hand back what happened.

    This is the module's entry point. Before you call it, the caster needs a memorized copy, from
    [`memorize_spells`][osrlib.core.spells.memorize_spells], and you need the profile
    [`caster_profile`][osrlib.core.spells.caster_profile] returns. Afterwards, publish the
    [`CastResult`][osrlib.core.spells.CastResult]'s events, and keep the ledger you passed. It now
    contains any effect the spell left running, and
    [`EffectsLedger.advance`][osrlib.core.effects.EffectsLedger.advance] counts those effects down
    as game time passes. To cast a spell off a scroll, with no memorized copy, use
    [`cast_from_scroll`][osrlib.core.spells.cast_from_scroll] instead.

    The copy is spent whatever comes of the cast: when every target saves, when no target is
    eligible, and when a touch attack misses, because B/X has no rule for holding a spell back once
    it's cast. Call [`validate_cast`][osrlib.core.spells.validate_cast] first to find out whether
    the cast is legal without spending anything. For an illegal cast, this function raises instead of
    returning a refusal.

    Which copy goes depends on the kind of caster. A divine caster spends any copy of the spell and
    chooses the form as they cast. An arcane caster chose the form when preparing, so the copy has
    to be in the form you ask for. Either way, the first matching copy in the caster's
    `memorized_spells` is spent.

    Casting any spell ends the caster's *invisibility* before the new spell resolves, the same way
    attacking does.

    The cast uses two RNG streams, kept separate so that each replays independently. Everything
    the cast rolls (targeting dice, damage dice, the touch attack, the targets' saving throws)
    comes from `stream`. Every roll for an attached effect, like a duration rolled as it
    attaches, comes from `effects_stream`.

    Args:
        caster: The [`Caster`][osrlib.core.creature.Caster] with a matching memorized copy, which a
            [`Character`][osrlib.core.character.Character] satisfies. That copy is removed from its
            `memorized_spells`.
        spell: The [`SpellTemplate`][osrlib.core.spells.SpellTemplate] to cast, from
            [`SpellCatalog.get`][osrlib.core.spells.SpellCatalog.get].
        mode: Which usage of the spell, by its [`SpellMode.key`][osrlib.core.spells.SpellMode.key].
        profile: The caster's [`CasterProfile`][osrlib.core.spells.CasterProfile], from
            [`caster_profile`][osrlib.core.spells.caster_profile].
        reversed: True to cast the spell's reversed form.
        targets: The candidate targets, in your order: [`Creature`][osrlib.core.creature.Creature]
            values, which a `Character` and a
            [`MonsterInstance`][osrlib.core.monsters.MonsterInstance] both satisfy, or location
            strings for spells you attach to a place. Casting drops the ineligible ones and
            then applies the mode's targeting to the rest, so for an area or group mode you can pass
            more candidates than the spell takes.
        context: The [`CastContext`][osrlib.core.spells.CastContext] with the facts you state about
            the situation. `None` states nothing. In combat, set its `in_combat` for a touch spell's attack
            roll, and its `target_retreating` when the target is retreating, which gives that roll +2.
        ledger: The [`EffectsLedger`][osrlib.core.effects.EffectsLedger] that lasting effects attach
            to. Pass the same ledger every time, not a new one, or the spell's effect is lost when you
            discard the new ledger.
        clock: The [`GameClock`][osrlib.core.clock.GameClock], read to record when attached effects
            begin and end.
        allocator: The [`IdAllocator`][osrlib.core.monsters.IdAllocator] that gives each attached
            effect its id. Pass the same allocator every time, so ids stay unique across the game.
        registry: Every live combatant by entity id, as
            [`Character`][osrlib.core.character.Character] and
            [`MonsterInstance`][osrlib.core.monsters.MonsterInstance] objects. Resolution uses it to
            change creatures other than the targets, like the creature an ending effect was on.
        ruleset: The [`Ruleset`][osrlib.core.ruleset.Ruleset] in play, read for the optional rules
            that change attack rolls and damage.
        stream: The [`RngStream`][osrlib.core.rng.RngStream] every draw the cast makes comes from,
            conventionally `streams.get(`[`MAGIC_STREAM`][osrlib.core.spells.MAGIC_STREAM]`)`.
        effects_stream: The stream that attaching effects draw from, conventionally
            `streams.get(`[`EFFECTS_STREAM`][osrlib.core.effects.EFFECTS_STREAM]`)`.

    Returns:
        The [`CastResult`][osrlib.core.spells.CastResult]: who was reached, and every event, in
        order.

    Raises:
        ValueError: If [`validate_cast`][osrlib.core.spells.validate_cast] would return any
            rejection for the same arguments, `reversed` isn't `True` or `False`, or `targets`
            isn't a sequence of creatures and location strings. The message lists the
            rejection codes. The function spends, draws, and changes nothing before it raises.
            Retrying with the same arguments fails the same way, so call `validate_cast` first
            and offer only the casts it allows.
            Also if `ledger` isn't an `EffectsLedger`, `clock` isn't a `GameClock`,
            `allocator` isn't an `IdAllocator`, `registry` isn't a mapping, `ruleset` isn't a
            `Ruleset`, `stream` isn't an `RngStream`, or `effects_stream` isn't an
            `RngStream`.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.clock import GameClock
        from osrlib.core.effects import EFFECTS_STREAM, EffectsLedger
        from osrlib.core.monsters import MONSTER_SPAWN_STREAM, IdAllocator, spawn_monster
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.spells import MAGIC_STREAM, MemorizedSpell, cast_spell, caster_profile, memorize_spells
        from osrlib.data import load_classes, load_monsters, load_spells

        rules = Ruleset()
        streams = RngStreams(master_seed=11)
        catalog = load_spells()
        definition = load_classes().get("magic_user")

        # A 1st-level magic-user with *magic missile* in her book, memorized for the day.
        created = create_character(
            name="Zelia",
            class_id="magic_user",
            alignment=Alignment.NEUTRAL,
            ruleset=rules,
            stream=streams.get(CHARACTER_CREATION_STREAM),
            starting_spell_ids=["magic_missile"],
        )
        zelia = created.character
        prepared = memorize_spells(zelia, definition, catalog, [MemorizedSpell(spell_id="magic_missile")])
        assert prepared.accepted

        # One goblin target. The registry maps entity ids to the live objects.
        template = load_monsters().get("goblin")
        goblin = spawn_monster(template, id="monster-0001", stream=streams.get(MONSTER_SPAWN_STREAM))
        outcome = cast_spell(
            zelia,
            catalog.get("magic_missile"),
            "missiles",
            profile=caster_profile(definition),
            targets=[goblin],
            ledger=EffectsLedger(),
            clock=GameClock(),
            allocator=IdAllocator(),
            registry={"monster-0001": goblin},
            ruleset=rules,
            stream=streams.get(MAGIC_STREAM),
            effects_stream=streams.get(EFFECTS_STREAM),
        )
        assert outcome.spell_id == "magic_missile" and not outcome.no_effect
        assert outcome.affected_ids == ("monster-0001",)
        assert zelia.memorized_spells == ()  # the cast spent the memorized copy
        assert goblin.max_hp - goblin.current_hp == 3  # 1d6+1 missile damage, stable under this seed
        ```
    """
    _require_collaborators(
        ledger=ledger,
        clock=clock,
        allocator=allocator,
        registry=registry,
        ruleset=ruleset,
        stream=stream,
        effects_stream=effects_stream,
    )
    _check_cast_arguments(reversed, targets)
    context = context or CastContext()
    rejections = validate_cast(
        caster, spell, mode, profile=profile, reversed=reversed, targets=targets, context=context, ledger=ledger
    )
    if rejections:
        raise ValueError(f"illegal cast: {[rejection.code for rejection in rejections]}")
    spell_mode = spell.mode(mode, reversed=reversed)
    index = _memorized_index(caster, spell, reversed, profile)
    if index is None:
        raise ValueError(f"{spell.id} is not memorized in the requested form")
    copies = list(caster.memorized_spells)
    del copies[index]
    caster.memorized_spells = tuple(copies)
    return _perform_cast(
        caster,
        spell,
        spell_mode,
        reversed,
        targets,
        context=context,
        ledger=ledger,
        clock=clock,
        allocator=allocator,
        registry=registry,
        ruleset=ruleset,
        stream=stream,
        effects_stream=effects_stream,
    )


def _perform_cast(
    caster: Caster,
    spell: SpellTemplate,
    spell_mode: SpellMode,
    reversed: bool,
    targets: Sequence[Creature | str],
    *,
    context: CastContext,
    ledger: EffectsLedger,
    clock: GameClock,
    allocator: Any,
    registry: dict[str, Any],
    ruleset: Ruleset,
    stream: RngStream,
    effects_stream: RngStream,
) -> CastResult:
    """Resolve a validated cast whose cost is already paid, shared by memory and scroll."""
    caster_id = _entity_id(caster)
    state = _CastState()
    # Casting breaks the caster's invisibility, before the new spell resolves.
    for effect in list(ledger.active_on(caster_id, "invisibility")):
        state.events.extend(ledger.release(effect.effect_id, registry))

    if spell_mode.manual:
        event = SpellCastEvent(
            code="magic.cast.cast",
            caster_id=caster_id,
            spell_id=spell.id,
            mode=spell_mode.key,
            mode_display_name=spell_mode.display_name,
            reversed=reversed,
            target_ids=tuple(_target_ref(target) for target in targets),
            manual=True,
        )
        return CastResult(
            spell_id=spell.id,
            mode=spell_mode.key,
            reversed=reversed,
            manual=True,
            prose=spell_mode.prose,
            events=(event, *state.events),
        )

    selected, selection_events = _select_cast_targets(caster, spell_mode, targets, stream)
    state.events.extend(selection_events)
    _resolve_effect(
        caster,
        spell,
        spell_mode,
        reversed,
        selected,
        state,
        context=context,
        ledger=ledger,
        clock=clock,
        allocator=allocator,
        registry=registry,
        ruleset=ruleset,
        stream=stream,
        effects_stream=effects_stream,
    )
    code = "magic.cast.cast" if state.affected else "magic.cast.no_effect"
    event = SpellCastEvent(
        code=code,
        caster_id=caster_id,
        spell_id=spell.id,
        mode=spell_mode.key,
        mode_display_name=spell_mode.display_name,
        reversed=reversed,
        target_ids=tuple(_target_ref(target) for target in targets),
    )
    return CastResult(
        spell_id=spell.id,
        mode=spell_mode.key,
        reversed=reversed,
        no_effect=not state.affected,
        prose=spell_mode.prose,
        affected_ids=tuple(state.affected),
        events=(event, *state.events),
    )


class _ScrollReader:
    """A caster proxy: the scroll's reader, with `level` replaced by the scroll's caster level.

    Attribute reads and writes pass through to the reader, so conditions and modifiers apply to the
    real character. Only `level` is answered here, because a scroll spell resolves at the minimum
    class level able to cast it. The proxy is passed where a
    [`Caster`][osrlib.core.creature.Caster] is expected, so it declares that surface rather than
    leaving every member to `__getattr__`.
    """

    __slots__ = ("_reader", "level")

    # Forwarded to the reader at runtime, and declared here so the type checker sees the
    # `Caster` interface the proxy stands in for.
    id: str | None
    name: str
    alignment: Alignment | None
    current_hp: int
    max_hp: int
    conditions: tuple[ActiveCondition, ...]
    stat_modifiers: tuple[ActiveModifier, ...]
    spell_book: tuple[str, ...]
    memorized_spells: tuple[MemorizedSpell, ...]
    level: int
    """The scroll's caster level, the only attribute the proxy doesn't forward to the reader."""

    def __init__(self, reader: Caster, level: int) -> None:
        object.__setattr__(self, "_reader", reader)
        object.__setattr__(self, "level", level)

    def __getattr__(self, name: str):
        return getattr(object.__getattribute__(self, "_reader"), name)

    def __setattr__(self, name: str, value: object) -> None:
        setattr(object.__getattribute__(self, "_reader"), name, value)


def minimum_caster_level(spell: SpellTemplate) -> int:
    """Return the lowest class level that could cast a spell at all.

    A spell read off a scroll resolves at this caster level, so
    [`validate_scroll_cast`][osrlib.core.spells.validate_scroll_cast] and
    [`cast_from_scroll`][osrlib.core.spells.cast_from_scroll] call it for you. Call it yourself to
    show what a scroll will do before anyone reads it, because a spell's damage, duration, and
    number of targets depend on caster level.

    The answer is the lowest level at which a class that uses the spell's list has a slot of the
    spell's level. It reads only the built-in classes from
    [`load_classes`][osrlib.data.load_classes], so a class you write doesn't change it.

    The SRD doesn't say at what level a scroll's spell was written. osrlib uses the lowest level
    that could cast it, so a scroll's spell is never stronger than the same spell cast by the
    lowest-level caster able to cast it. Neither [`validate_scroll_cast`][osrlib.core.spells.validate_scroll_cast] nor
    [`cast_from_scroll`][osrlib.core.spells.cast_from_scroll] accepts a different level.

    Args:
        spell: The [`SpellTemplate`][osrlib.core.spells.SpellTemplate] to look up.

    Returns:
        The caster level, 1 or higher.

    Raises:
        ValueError: If no built-in class that uses the spell's list ever has a slot of the spell's
            level. That happens for a spell on a list you wrote, or for a spell level beyond every
            built-in class's slots.

    Examples:
        ```python
        from osrlib.core.spells import minimum_caster_level
        from osrlib.data import load_spells

        catalog = load_spells()
        assert minimum_caster_level(catalog.get("magic_missile")) == 1
        assert minimum_caster_level(catalog.get("fire_ball")) == 5  # a fire ball scroll deals 5d6
        ```
    """
    from osrlib.data import load_classes

    best: int | None = None
    for definition in load_classes().classes:
        profile = caster_profile(definition)
        if profile is None or profile.spell_list != spell.spell_list:
            continue
        for row in definition.progression:
            if len(row.spell_slots) >= spell.level and row.spell_slots[spell.level - 1] > 0:
                best = row.level if best is None else min(best, row.level)
                break
    if best is None:
        raise ValueError(f"no class casts level-{spell.level} {spell.spell_list} spells")
    return best


def validate_scroll_cast(
    reader: Caster,
    spell: SpellTemplate,
    mode: str,
    *,
    reversed: bool = False,
    targets: Sequence[Creature | str] = (),
    context: CastContext | None = None,
    ledger: EffectsLedger | None = None,
) -> list[Rejection]:
    """Check whether reading a scroll is legal, without reading it.

    This is [`validate_cast`][osrlib.core.spells.validate_cast] for a spell read off a scroll, and
    [`cast_from_scroll`][osrlib.core.spells.cast_from_scroll] makes the same check before it
    resolves anything. Call it to decide whether to offer a read, and before every read. osrlib has
    no model of the scroll, so call this before you mark the scroll used:
    `cast_from_scroll` raises on an illegal read.

    It differs from `validate_cast` in the caster level it checks at. A scroll's spell resolves at
    the level [`minimum_caster_level`][osrlib.core.spells.minimum_caster_level] returns, whatever
    the reader's level, so this runs `validate_cast` for a caster of that level. The two checks
    that depend on caster level follow the scroll's level. One is how many targets a mode takes, so
    a 6th-level reader of a *magic missile* scroll passes one target, and three are refused. The
    other is how far a per-level range reaches. The memorized-copy check is skipped, because the
    scroll takes the place of the copy.

    It doesn't check two things that depend on the game rather than on the spell: whether this
    reader can read this scroll at all, which depends on a thief's scroll-reading ability and on
    whether the scroll is arcane or divine, and whether there's light to read by. In a session, the
    [`UseItem`][osrlib.crawl.commands.UseItem] command checks both.

    Args:
        reader: The [`Caster`][osrlib.core.creature.Caster] reading the scroll, which a
            [`Character`][osrlib.core.character.Character] satisfies. Read, never changed.
        spell: The [`SpellTemplate`][osrlib.core.spells.SpellTemplate] written on the scroll, from
            [`SpellCatalog.get`][osrlib.core.spells.SpellCatalog.get].
        mode: Which usage of the spell, by its [`SpellMode.key`][osrlib.core.spells.SpellMode.key].
            A key the chosen form doesn't have is a rejection, not an exception.
        reversed: True to ask about the spell's reversed form.
        targets: The candidate targets, [`Creature`][osrlib.core.creature.Creature] values or
            location strings, as [`cast_from_scroll`][osrlib.core.spells.cast_from_scroll] takes
            them. The checks count them and look for a location where the mode needs a creature,
            as `validate_cast` does. Leave it out for a spell with no targets.
        context: The [`CastContext`][osrlib.core.spells.CastContext] with the facts you state about
            the situation. `None` states nothing.
        ledger: The [`EffectsLedger`][osrlib.core.effects.EffectsLedger], checked for an effect on
            the reader that prevents casting. With `None`, the check finds no such effect, so pass
            the ledger that contains the reader's effects.

    Returns:
        The reasons the read is illegal, as [`Rejection`][osrlib.core.validation.Rejection] models
        with a `code` and `params`, the same codes `validate_cast` returns. Empty when the read may
        go ahead, which means `cast_from_scroll` with the same arguments won't raise.

    Raises:
        ValueError: If [`minimum_caster_level`][osrlib.core.spells.minimum_caster_level] raises for
            `spell`, because no built-in class can cast it.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.monsters import MONSTER_SPAWN_STREAM, spawn_monster
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.spells import validate_scroll_cast
        from osrlib.data import load_monsters, load_spells

        streams = RngStreams(master_seed=5)
        zelia = create_character(
            name="Zelia",
            class_id="magic_user",
            alignment=Alignment.NEUTRAL,
            ruleset=Ruleset(),
            stream=streams.get(CHARACTER_CREATION_STREAM),
            starting_spell_ids=["read_magic"],
        ).character
        zelia.level = 6  # three missiles from memory, one off a 1st-level scroll
        template = load_monsters().get("goblin")
        spawns = streams.get(MONSTER_SPAWN_STREAM)
        goblins = [spawn_monster(template, id=f"monster-000{number}", stream=spawns) for number in (1, 2, 3)]
        missile = load_spells().get("magic_missile")

        refused = validate_scroll_cast(zelia, missile, "missiles", targets=goblins)
        assert [rejection.code for rejection in refused] == ["magic.cast.target_count"]
        assert refused[0].params["expected"] == 1  # the scroll's level, not the reader's
        assert validate_scroll_cast(zelia, missile, "missiles", targets=goblins[:1]) == []
        ```
    """
    return validate_cast(
        _ScrollReader(reader, minimum_caster_level(spell)),
        spell,
        mode,
        profile=None,
        reversed=reversed,
        targets=targets,
        context=context,
        ledger=ledger,
    )


def cast_from_scroll(
    reader: Caster,
    spell: SpellTemplate,
    mode: str,
    *,
    reversed: bool = False,
    targets: Sequence[Creature | str] = (),
    context: CastContext | None = None,
    ledger: EffectsLedger,
    clock: GameClock,
    allocator: Any,
    registry: dict[str, Any],
    ruleset: Ruleset,
    stream: RngStream,
    effects_stream: RngStream,
) -> CastResult:
    """Cast a spell off a scroll, with the scroll standing in for the memorized copy.

    Use this rather than [`cast_spell`][osrlib.core.spells.cast_spell] when the spell is read off a
    scroll instead of cast from memory. The reader needs no memorized copy, no slot, and no ability
    to cast the spell. The legality checks, targeting, resolution, and
    [`CastResult`][osrlib.core.spells.CastResult] are otherwise the same as for `cast_spell`.

    You track the scroll. Reading a spell uses up that spell, because the words vanish from the
    page. osrlib has no model of the scroll, so mark the spell used yourself after this
    returns. Two other checks are yours too, or the [`UseItem`][osrlib.crawl.commands.UseItem]
    command's in a session: whether this reader can read this scroll at all, which depends on a
    thief's scroll-reading ability and on whether the scroll is arcane or divine, and whether there
    is light to read by.

    The whole read uses one caster level: the level
    [`minimum_caster_level`][osrlib.core.spells.minimum_caster_level] returns for the spell,
    whatever the reader's level. The checks and the resolution both use it, so a *fire ball* off a
    scroll always does 5d6 damage, and a per-level duration uses the same level. The two checks
    that depend on caster level follow the scroll, not the reader:

    - How many targets a mode takes. *Magic missile* takes one target per missile, and the
      scroll's level gives one missile, so even a 6th-level reader passes one target, and three are
      refused.
    - How far a spell reaches when its printed range grows per level, when you give a
      `distance_feet` in the [`CastContext`][osrlib.core.spells.CastContext].

    A condition, a modifier, or a wound the spell puts on its caster goes on the reader, as it
    would for a spell they had memorized.

    Args:
        reader: The [`Caster`][osrlib.core.creature.Caster] reading the scroll, which a
            [`Character`][osrlib.core.character.Character] satisfies. The function removes nothing
            from its memorized spells.
        spell: The [`SpellTemplate`][osrlib.core.spells.SpellTemplate] written on the scroll, from
            [`SpellCatalog.get`][osrlib.core.spells.SpellCatalog.get].
        mode: Which usage of the spell, by its [`SpellMode.key`][osrlib.core.spells.SpellMode.key].
        reversed: True to cast the spell's reversed form.
        targets: The candidate targets, in your order: [`Creature`][osrlib.core.creature.Creature]
            values, which a `Character` and a
            [`MonsterInstance`][osrlib.core.monsters.MonsterInstance] both satisfy, or location
            strings for spells you attach to a place.
        context: The [`CastContext`][osrlib.core.spells.CastContext] with the facts you state about
            the situation. `None` states nothing. In combat, set its `in_combat` for a touch spell's attack
            roll, and its `target_retreating` when the target is retreating, which gives that roll +2.
        ledger: The [`EffectsLedger`][osrlib.core.effects.EffectsLedger] that lasting effects attach
            to. Pass the same ledger every time.
        clock: The [`GameClock`][osrlib.core.clock.GameClock], read to record when attached effects
            begin and end.
        allocator: The [`IdAllocator`][osrlib.core.monsters.IdAllocator] that gives each attached
            effect its id. Pass the same allocator every time.
        registry: Every live combatant by entity id, as
            [`Character`][osrlib.core.character.Character] and
            [`MonsterInstance`][osrlib.core.monsters.MonsterInstance] objects.
        ruleset: The [`Ruleset`][osrlib.core.ruleset.Ruleset] in play.
        stream: The [`RngStream`][osrlib.core.rng.RngStream] the cast's draws come from,
            conventionally `streams.get(`[`MAGIC_STREAM`][osrlib.core.spells.MAGIC_STREAM]`)`.
        effects_stream: The stream that attached effects draw from, conventionally
            `streams.get(`[`EFFECTS_STREAM`][osrlib.core.effects.EFFECTS_STREAM]`)`.

    Returns:
        The [`CastResult`][osrlib.core.spells.CastResult]: who was reached, and every event, in
        order.

    Raises:
        ValueError: If [`validate_scroll_cast`][osrlib.core.spells.validate_scroll_cast] would
            return any rejection for the same arguments, if no built-in class can cast `spell`, if
            `reversed` isn't `True` or `False`, or if `targets` isn't a sequence of creatures
            and location strings. The message lists the rejection codes. The function draws and
            changes nothing before it raises. Call `validate_scroll_cast` first to get the reasons
            as rejections.
            Also if `ledger` isn't an `EffectsLedger`, `clock` isn't a `GameClock`, `allocator`
            isn't an `IdAllocator`, `registry` isn't a mapping, `ruleset` isn't a `Ruleset`,
            `stream` isn't an `RngStream`, or `effects_stream` isn't an `RngStream`.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.clock import GameClock
        from osrlib.core.effects import EFFECTS_STREAM, EffectsLedger
        from osrlib.core.monsters import MONSTER_SPAWN_STREAM, IdAllocator, spawn_monster
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.spells import MAGIC_STREAM, cast_from_scroll
        from osrlib.data import load_monsters, load_spells

        rules = Ruleset()
        streams = RngStreams(master_seed=5)
        catalog = load_spells()

        # A 1st-level magic-user who could never memorize *fire ball* reads one off a scroll.
        zelia = create_character(
            name="Zelia",
            class_id="magic_user",
            alignment=Alignment.NEUTRAL,
            ruleset=rules,
            stream=streams.get(CHARACTER_CREATION_STREAM),
            starting_spell_ids=["read_magic"],
        ).character
        template = load_monsters().get("goblin")
        goblin = spawn_monster(template, id="monster-0001", stream=streams.get(MONSTER_SPAWN_STREAM))

        outcome = cast_from_scroll(
            zelia,
            catalog.get("fire_ball"),
            "damage",
            targets=[goblin],
            ledger=EffectsLedger(),
            clock=GameClock(),
            allocator=IdAllocator(),
            registry={"monster-0001": goblin},
            ruleset=rules,
            stream=streams.get(MAGIC_STREAM),
            effects_stream=streams.get(EFFECTS_STREAM),
        )
        assert outcome.affected_ids == ("monster-0001",)
        assert goblin.current_hp == 0  # 5d6 at the scroll's caster level, and the goblin failed its save
        assert zelia.memorized_spells == ()  # nothing was spent from memory
        ```
    """
    _require_collaborators(
        ledger=ledger,
        clock=clock,
        allocator=allocator,
        registry=registry,
        ruleset=ruleset,
        stream=stream,
        effects_stream=effects_stream,
    )
    _check_cast_arguments(reversed, targets)
    context = context or CastContext()
    caster = _ScrollReader(reader, minimum_caster_level(spell))
    rejections = validate_scroll_cast(
        reader,
        spell,
        mode,
        reversed=reversed,
        targets=targets,
        context=context,
        ledger=ledger,
    )
    if rejections:
        raise ValueError(f"illegal scroll cast: {[rejection.code for rejection in rejections]}")
    return _perform_cast(
        caster,
        spell,
        spell.mode(mode, reversed=reversed),
        reversed,
        targets,
        context=context,
        ledger=ledger,
        clock=clock,
        allocator=allocator,
        registry=registry,
        ruleset=ruleset,
        stream=stream,
        effects_stream=effects_stream,
    )


def disrupt_casting(caster: Caster, spell_id: str, *, reversed: bool = False) -> list[Event]:
    """Remove a spell a caster declared but was stopped from casting.

    In the SRD, a caster who loses initiative and is then successfully attacked, or fails a saving
    throw, before their turn loses the spell they were casting, as though they had cast it. Call
    this when that happens. You decide that it happened. In a game session's battle, the
    [`osrlib.crawl`][osrlib.crawl] package decides and calls this for you.

    It resolves nothing and rolls nothing. It removes one memorized copy and returns one
    event. The copy it removes is the first one in the declared form, or, when there's none, the
    first copy of the spell in either form. That's how a divine caster's declared reverse costs
    them a normally prepared copy.

    Args:
        caster: The [`Caster`][osrlib.core.creature.Caster] who was interrupted, which a
            [`Character`][osrlib.core.character.Character] satisfies. The function removes one copy
            from its `memorized_spells`.
        spell_id: The id of the spell they declared, as it appears in a
            [`MemorizedSpell`][osrlib.core.spells.MemorizedSpell] in the caster's
            `memorized_spells`. [The spell id
            index](https://mmacy.github.io/osrlib-python/reference/content-ids/spells/) lists the built-in ids.
        reversed: True when the declared cast was of the reversed form.

    Returns:
        A list with one [`SpellDisruptedEvent`][osrlib.core.events.SpellDisruptedEvent], to publish
        with whatever caused the disruption.

    Raises:
        ValueError: If the caster has no memorized copy of that spell. Nothing changes. The caster
            can't have declared a spell they hadn't memorized, so check how you recorded the
            declaration.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.spells import MemorizedSpell, disrupt_casting, memorize_spells
        from osrlib.data import load_classes, load_spells

        streams = RngStreams(master_seed=5)
        definition = load_classes().get("magic_user")
        zelia = create_character(
            name="Zelia",
            class_id="magic_user",
            alignment=Alignment.NEUTRAL,
            ruleset=Ruleset(),
            stream=streams.get(CHARACTER_CREATION_STREAM),
            starting_spell_ids=["magic_missile"],
        ).character
        memorize_spells(zelia, definition, load_spells(), [MemorizedSpell(spell_id="magic_missile")])

        events = disrupt_casting(zelia, "magic_missile")
        assert [event.code for event in events] == ["magic.cast.disrupted"]
        assert zelia.memorized_spells == ()  # gone, the same as if she had cast it
        ```
    """
    memorized = list(getattr(caster, "memorized_spells", ()))
    index = next(
        (i for i, copy in enumerate(memorized) if copy.spell_id == spell_id and copy.reversed == reversed),
        None,
    )
    if index is None:
        index = next((i for i, copy in enumerate(memorized) if copy.spell_id == spell_id), None)
    if index is None:
        raise ValueError(f"{_entity_id(caster)} has no memorized copy of {spell_id!r} to disrupt")
    del memorized[index]
    caster.memorized_spells = tuple(memorized)
    return [SpellDisruptedEvent(caster_id=_entity_id(caster), spell_id=spell_id, reversed=reversed)]


def _is_undead(target: Any) -> bool:
    template = getattr(target, "template", None)
    return template is not None and "undead" in template.categories


def _is_person(target: Any) -> bool:
    """The *hold/charm person* gate: any character, or a monster with the `person` category."""
    if getattr(target, "definition", None) is not None:
        return True
    template = getattr(target, "template", None)
    return template is not None and "person" in template.categories


def _is_arcane_caster(target: Any) -> bool:
    """The *feeblemind* gate: a target whose class has the `arcane_magic` tag."""
    definition = getattr(target, "definition", None)
    if definition is None:
        return False
    profile = caster_profile(definition)
    return profile is not None and profile.kind == "arcane"


def _monster_hit_dice(target: Any) -> Any | None:
    """Return a monster's current Hit Dice: the template's, less any Hit Dice energy drain has taken.

    A 4+1 ogre drained of one Hit Die is a 3+1 creature to *sleep*. Returns `None` for a target that isn't a monster.
    """
    template = getattr(target, "template", None)
    if template is None:
        return None
    drained = getattr(target, "drained_hd", 0)
    if drained == 0:
        return template.hit_dice
    return template.hit_dice.model_copy(update={"count": target.hit_dice_count})


def _eligible(target: Any, mode: SpellMode) -> bool:
    """Resolve a mode's eligibility gates: resolution outcomes, never rejections.

    A mode that puts its target to sleep leaves out a creature that is already asleep.
    """
    if isinstance(target, str):
        return True
    params = mode.effect.params if mode.effect is not None else {}
    if (
        mode.effect is not None
        and mode.effect.condition is Condition.ASLEEP
        and has_condition(target, Condition.ASLEEP)
    ):
        # *Sleep* "Causes creatures (except undead) to fall into a magical slumber", and a creature already in that
        # slumber can't fall into it, so it takes none of the spell's Hit Dice.
        return False
    if _flag_param(params, "excludes_undead") and _is_undead(target):
        return False
    if _flag_param(params, "undead_only") and not _is_undead(target):
        return False
    if _flag_param(params, "person_gate") and not _is_person(target):
        return False
    if _flag_param(params, "arcane_caster_only") and not _is_arcane_caster(target):
        return False
    hit_dice = _monster_hit_dice(target)
    if _flag_param(params, "hd_bonus_required"):
        # *Sleep* mode 1 reads "a single creature with 4+1 Hit Dice" as a monster
        # whose HD count equals `hd_count` and whose HD modifier is positive.
        if hit_dice is None or hit_dice.count != _whole_number_param(params, "hd_count", 4) or hit_dice.modifier <= 0:
            return False
    if (
        _flag_param(params, "excludes_hd_4_plus")
        and hit_dice is not None
        and hit_dice.count == 4
        and hit_dice.modifier > 0
    ):
        return False
    targeting = mode.targeting
    if targeting is not None:
        if targeting.hd_cap is not None and effective_hd(target) > targeting.hd_cap:
            return False
        if targeting.hd_min is not None and effective_hd(target) < targeting.hd_min:
            return False
    return True


def _select_cast_targets(
    caster: Caster, mode: SpellMode, targets: Sequence[Creature | str], stream: RngStream
) -> tuple[list[Any], list[Event]]:
    """Filter eligibility, then resolve the targeting mode over the survivors.

    Eligibility filtering happens inside resolution, never as a rejection, so ineligible candidates
    consume no HD budget and no group-count slot. A wight in a *sleep* candidate list isn't
    selected.
    """
    targeting = mode.targeting
    if targeting is None:
        return list(targets), []
    if targeting.mode is TargetingMode.SELF:
        return [caster], []
    eligible: list[Any] = [target for target in targets if _eligible(target, mode)]
    if targeting.mode is TargetingMode.SINGLE or (mode.effect is not None and "missiles_base" in mode.effect.params):
        return eligible, []
    if targeting.mode is TargetingMode.HD_BUDGET:
        budget = roll(str(targeting.hd_budget_dice), stream).total
        return select_targets(TargetingMode.HD_BUDGET, eligible, stream=stream, hd_budget=budget)
    if targeting.mode is TargetingMode.UP_TO_N:
        # A spell like this can reach a location, which the public `select_targets` refuses.
        return _select_from(
            TargetingMode.UP_TO_N, eligible, stream=stream, count=targeting.count, count_dice=targeting.count_dice
        )
    # Area modes take every supplied candidate. A radius ward centered on the caster,
    # like *protection from evil 10' radius*, covers the caster too.
    if (
        mode.effect is not None
        and _flag_param(mode.effect.params, "includes_caster")
        and all(target is not caster for target in eligible)
    ):
        return [caster, *eligible], []
    return list(eligible), []


def _spell_save(
    target: Any, mode: SpellMode, caster: Any, stream: RngStream, *, element: str | None = None
) -> tuple[bool, list[Event]]:
    """Roll a mode's saving throw and return `(passed, events)`.

    Spell saves pass `magical=True`, so the WIS modifier applies, along with the mode's modifier and
    the effect's element. An energy `auto_save` defense resolves through the same pipeline.
    """
    save = mode.save
    if save is None:
        raise ValueError(f"mode {mode.key!r} carries no saving throw")
    result = saving_throw(
        target,
        SaveCategory(save.category),
        modifier=save.modifier,
        magical=True,
        element=element,
        source=caster,
        stream=stream,
    )
    return result.passed, list(result.events)


def _touch_attack(
    caster: Any, target: Any, spell: SpellTemplate, *, retreating: bool, ruleset: Ruleset, stream: RngStream
) -> tuple[bool, list[Event]]:
    """Roll the in-combat touch attack: a melee attack roll from the magic stream.

    With `retreating`, the roll gets the retreat's +2 and ignores the target's shield.
    """
    context = AttackContext(defender_retreating=retreating)
    result = attack_roll(caster, target, None, context=context, ruleset=ruleset, stream=stream)
    events = [
        event.model_copy(update={"attack_name": spell.id}) if hasattr(event, "attack_name") else event
        for event in result.events
    ]
    return result.hit, events


def _per_level_dice(expression: str, caster_level: int) -> DiceExpression:
    """Scale a per-level dice expression: `1d6` per level at level 5 becomes `5d6`.

    The dice and the modifier scale with the level, and the multiplier stays, so `1d6+1×2` per level at level 3 is
    `(3d6+3)×2`, the sum of three rolls of `(1d6+1)×2`. The result is built from its parts, not from a string, so
    no level makes a count or a modifier that the dice grammar can't write.
    """
    parsed = parse(expression)
    return DiceExpression(
        count=parsed.count * caster_level,
        sides=parsed.sides,
        modifier=parsed.modifier * caster_level,
        multiplier=parsed.multiplier,
    )


def _resolved_duration(
    spell: SpellTemplate, reversed: bool, caster_level: int, params: Mapping[str, Any]
) -> dict[str, Any]:
    """Build an effect definition's duration fields from the spell and overrides.

    Per-level durations are computed at cast. A fixed amount gains `per_level × caster level`, and a
    dice duration adds the bonus to the dice modifier, so `1d6 turns +1 per level` at level 3
    attaches `1d6+3`, which is still rolled on the effects stream when the effect attaches. The modifier is held at
    999,999 either way, the largest a dice expression can write. A concentration duration attaches indefinite,
    since the caller releases concentration effects.

    An effect param overrides all of that: `permanent`, `indefinite`, or an explicit
    `duration_dice`, `duration_amount`, and `duration_unit` (*cause disease*'s 2d12 days).
    """
    override = _duration_override(params)
    if override is not None:
        return override
    spec = spell.duration_spec
    if reversed and spell.reversed_form is not None and spell.reversed_form.duration_spec is not None:
        spec = spell.reversed_form.duration_spec
    if spec.kind == "permanent":
        return {"permanent": True}
    if spec.kind in ("instant", "special", "concentration"):
        return {}
    unit = TimeUnit(spec.unit)
    bonus = spec.per_level * caster_level
    if spec.dice is not None:
        parsed = parse(spec.dice)
        # An expression string can't write a larger modifier, and no game lasts that many units.
        modifier = max(-_MAX_MODIFIER, min(_MAX_MODIFIER, parsed.modifier + bonus))
        suffix = f"{modifier:+d}" if modifier else ""
        times = f"x{parsed.multiplier}" if parsed.multiplier != 1 else ""
        return {"duration_unit": unit, "duration_dice": f"{parsed.count}d{parsed.sides}{suffix}{times}"}
    return {"duration_unit": unit, "duration_amount": (spec.amount or 0) + bonus}


def _duration_override(params: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return the duration fields an effect's params set in place of the spell's duration, or None for none.

    Raises:
        ValueError: If a flag isn't true or false, or a `duration_dice` or `duration_amount` has no `duration_unit`, or
            one of the three can't be read.
    """
    if _flag_param(params, "permanent"):
        return {"permanent": True}
    if _flag_param(params, "indefinite"):
        return {}
    if "duration_dice" in params or "duration_amount" in params:
        fields: dict[str, Any] = {"duration_unit": _time_unit_param(params, "duration_unit")}
        if "duration_dice" in params:
            fields["duration_dice"] = _dice_param(params, "duration_dice")
        else:
            fields["duration_amount"] = _whole_number_param(params, "duration_amount")
        return fields
    return None


def _charm_interval_rounds(target: Any) -> int:
    """The charm re-save interval in rounds, by the target's INT band.

    The page's monthly band counts as 30 days and its weekly band as 7. A monster has no INT score
    and falls to the middle, weekly band, which an override can correct per monster.
    """
    scores = getattr(target, "scores", None)
    if scores is None:
        days = 7
    else:
        intelligence = scores[AbilityScore.INT]
        if intelligence <= 8:
            days = 30
        elif intelligence <= 12:
            days = 7
        else:
            days = 1
    return days * ROUNDS_PER_DAY


def _effect_params(params: Mapping[str, Any]) -> dict[str, Any]:
    """The params copied onto the attached effect: the per-spell data, minus the consumed keys."""
    consumed = {
        "permanent",
        "indefinite",
        "duration_dice",
        "duration_amount",
        "duration_unit",
        "effect_kind",
        "tick",
        "expiry",
        "excludes_undead",
        "undead_only",
        "person_gate",
        "arcane_caster_only",
        "hd_count",
        "hd_bonus_required",
        "excludes_hd_4_plus",
        "escape_dice",
        "escape_unit",
        "augmented_strength_rounds",
        "giant_strength_rounds",
        "area_scope",
        "excludes_in_melee",
    }
    return {key: value for key, value in params.items() if key not in consumed}


def _condition_definition(
    spell: SpellTemplate,
    mode: SpellMode,
    reversed: bool,
    caster: Any,
    target: Any,
    context: CastContext,
) -> EffectDefinition:
    """Build the per-cast effect definition for a condition-attaching mode."""
    effect = _mode_effect(mode)
    params = effect.params
    duration = _resolved_duration(spell, reversed, caster.level, params)
    fields: dict[str, Any] = {**_attachment_fields(spell.id, effect), **duration}
    if params.get("tick") == "charm_resave":
        fields["tick"] = "charm_resave"
        fields["tick_interval_rounds"] = _charm_interval_rounds(target)
    if "escape_dice" in params:
        if isinstance(target, str):
            # A web cast at a cell has the spell's duration, since the web
            # stays put, and stores the escape params on the effect. The crawl
            # layer's enter hook reads them and attaches the per-creature entangled
            # countdown when someone walks in.
            fields["params"] = {**fields["params"], **_cell_escape_params(params)}
            fields["condition"] = None
        else:
            # *Web*'s escape countdown goes by strength. For normal strength, this rolls
            # the escape dice. The augmented and giant tiers come from the caller's
            # context, not from the creature's items or effects.
            tier = context.strength_tiers.get(_target_ref(target))
            # A tier the params give no rounds for escapes as normal strength does.
            unit, dice, augmented_rounds, giant_rounds = _escape_terms(params)
            if tier == "augmented" and augmented_rounds is not None:
                fields.update(duration_unit=TimeUnit.ROUND, duration_amount=augmented_rounds)
                fields.pop("duration_dice", None)
            elif tier == "giant" and giant_rounds is not None:
                fields.update(duration_unit=TimeUnit.ROUND, duration_amount=giant_rounds)
                fields.pop("duration_dice", None)
            else:
                fields.update(duration_unit=unit, duration_dice=dice)
                fields.pop("duration_amount", None)
    return EffectDefinition(**fields)


def _attachment_fields(spell_id: str, effect: SpellEffect) -> dict[str, Any]:
    """Return the fields of an attached effect's definition that don't depend on the caster, target, or duration.

    They're the definition's kind, condition, modifiers, params, and expiry.
    """
    params = effect.params
    fields: dict[str, Any] = {
        "kind": str(params.get("effect_kind", spell_id)),
        "condition": effect.condition,
        "modifiers": effect.modifiers,
        "dispellable": True,
        "params": _effect_params(params),
    }
    if params.get("expiry"):
        fields["expiry"] = str(params["expiry"])
    return fields


def _escape_terms(params: Mapping[str, Any]) -> tuple[TimeUnit, str, int | None, int | None]:
    """Return how long *web* holds a creature, by the strength of the creature it holds.

    That's the `escape_unit` and `escape_dice` for normal strength, and the `augmented_strength_rounds` and
    `giant_strength_rounds` for the stronger tiers, each None when it's absent.

    Raises:
        ValueError: If `escape_unit` or `escape_dice` is missing, or one of the four can't be read.
    """
    return (
        _time_unit_param(params, "escape_unit"),
        _dice_param(params, "escape_dice"),
        _optional_whole_number_param(params, "augmented_strength_rounds"),
        _optional_whole_number_param(params, "giant_strength_rounds"),
    )


def _cell_escape_params(params: Mapping[str, Any]) -> dict[str, str]:
    """Return the escape params a *web* cast at a cell stores on its effect, for the crawl's enter hook to read."""
    return {"escape_dice": str(params["escape_dice"]), "escape_unit": str(params["escape_unit"])}


def _check_mode_params(spell_id: str, mode: SpellMode) -> None:
    """Check the params of a mode's effect that play reads, by the effect's kind, as `SpellTemplate` does.

    `validate_cast` and the spell views count a missile mode's targets even when the mode is manual. Casting reads
    nothing else from a manual mode.
    """
    effect = mode.effect
    if effect is None:
        return
    params = effect.params
    if mode.targeting is not None and mode.targeting.mode is TargetingMode.UP_TO_N and "missiles_base" in params:
        _missile_terms(params)
    if mode.manual:
        return
    if effect.kind == "door" and (mode.targeting is None or mode.targeting.mode is not TargetingMode.SINGLE):
        raise ValueError("a door effect acts on the one door its cast names, so its targeting must be single")
    _check_eligibility_params(params)
    check = _SPELL_EFFECT_PARAM_CHECKS.get(effect.kind)
    if check is not None:
        check(spell_id, effect)


def _check_eligibility_params(params: Mapping[str, Any]) -> None:
    """Check the params that `_eligible` and `_select_cast_targets` read from an automated mode of any kind."""
    for key in ("excludes_undead", "undead_only", "person_gate", "arcane_caster_only", "excludes_hd_4_plus"):
        _flag_param(params, key)
    if _flag_param(params, "hd_bonus_required"):
        _whole_number_param(params, "hd_count", 4)
    _flag_param(params, "includes_caster")
    _flag_param(params, "excludes_in_melee")
    if "area_scope" in params and params["area_scope"] not in ("allies", "enemies", "all"):
        raise ValueError(f"area_scope has to be 'allies', 'enemies', or 'all', got {params['area_scope']!r}")


def _check_damage_params(spell_id: str, effect: SpellEffect) -> None:
    params = effect.params
    _flag_param(params, "destructive")
    if "missiles_base" in params or _flag_param(params, "touch_attack"):
        _dice_param(params, "dice", minimum=0)
    else:
        _damage_dice(params, 1)


def _check_heal_params(spell_id: str, effect: SpellEffect) -> None:
    _dice_param(effect.params, "dice", minimum=0)


def _check_cure_params(spell_id: str, effect: SpellEffect) -> None:
    params = effect.params
    if "magical_fear_save" in params:
        _save_category_param(params, "magical_fear_save")
        _whole_number_param(params, "save_bonus_per_level")
    if _flag_param(params, "revives_poison_dead"):
        _whole_number_param(params, "revive_window_rounds", 10)


def _check_attachment_params(spell_id: str, effect: SpellEffect) -> None:
    """Build the definition a cast of the effect attaches, as `_condition_definition` does, for any caster and target.

    The definition checks the params the crawl reads from the attached effect.
    """
    params = effect.params
    fields = {**_attachment_fields(spell_id, effect), **(_duration_override(params) or {})}
    if "escape_dice" in params:
        _escape_terms(params)
        fields["params"] = {**fields["params"], **_cell_escape_params(params)}
    if "images_dice" in params:
        _dice_param(params, "images_dice")
    EffectDefinition(**fields)


def _check_kill_params(spell_id: str, effect: SpellEffect) -> None:
    _flag_param(effect.params, "permanent")
    _flag_param(effect.params, "destroy_equipment")


def _check_dispel_params(spell_id: str, effect: SpellEffect) -> None:
    _whole_number_param(effect.params, "survival_pct_per_level", 5)


def _check_restore_life_params(spell_id: str, effect: SpellEffect) -> None:
    _whole_number_param(effect.params, "days_per_level_above", 7)
    _whole_number_param(effect.params, "weakness_days", 14)


def _check_door_params(spell_id: str, effect: SpellEffect) -> None:
    value = effect.params.get("door_effect")
    if value not in DOOR_EFFECTS:
        raise ValueError(f"door_effect must be one of {sorted(DOOR_EFFECTS)}, got {value!r}")


_SPELL_EFFECT_PARAM_CHECKS: dict[str, Callable[[str, SpellEffect], None]] = {
    "damage": _check_damage_params,
    "heal": _check_heal_params,
    "cure": _check_cure_params,
    "condition": _check_attachment_params,
    "modifiers": _check_attachment_params,
    "attach_only": _check_attachment_params,
    "kill": _check_kill_params,
    "dispel": _check_dispel_params,
    "restore_life": _check_restore_life_params,
    "door": _check_door_params,
}
"""The check of each effect kind's params, keyed by kind, for an automated mode.

Each check calls the functions the readers call, so it accepts what play accepts. Every kind in
[`EFFECT_KINDS`][osrlib.core.spells.EFFECT_KINDS] is here, and a test keeps it so. A check takes the spell's id
because an attached effect's kind is the spell's id unless the params give an `effect_kind`.
"""


def _resolve_effect(
    caster: Any,
    spell: SpellTemplate,
    mode: SpellMode,
    reversed: bool,
    selected: list[Any],
    state: _CastState,
    *,
    context: CastContext,
    ledger: EffectsLedger,
    clock: GameClock,
    allocator: Any,
    registry: dict[str, Any],
    ruleset: Ruleset,
    stream: RngStream,
    effects_stream: RngStream,
) -> None:
    """Dispatch one automated mode's resolution: the casting interpreter."""
    kind = _mode_effect(mode).kind
    if kind == "damage":
        _resolve_damage(
            caster,
            spell,
            mode,
            selected,
            state,
            context,
            ruleset=ruleset,
            stream=stream,
            clock=clock,
            ledger=ledger,
            registry=registry,
        )
    elif kind == "heal":
        _resolve_heal(mode, selected, state, stream)
    elif kind == "cure":
        _resolve_cure(caster, mode, selected, state, context, ledger, registry, stream)
    elif kind in ("condition", "modifiers", "attach_only"):
        _resolve_attachment(
            caster,
            spell,
            mode,
            reversed,
            selected,
            state,
            context=context,
            ledger=ledger,
            clock=clock,
            allocator=allocator,
            registry=registry,
            stream=stream,
            effects_stream=effects_stream,
        )
    elif kind == "kill":
        _resolve_kill(caster, mode, selected, state, stream, ruleset)
    elif kind == "dispel":
        _resolve_dispel(caster, mode, selected, state, ledger, registry, stream)
    elif kind == "door":
        # The session applies the door effect. `validate_cast` has checked that every target is a door reference.
        for target in selected:
            state.affect(target)
    elif kind == "restore_life":
        _resolve_restore_life(
            caster,
            spell,
            mode,
            selected,
            state,
            context=context,
            ledger=ledger,
            clock=clock,
            allocator=allocator,
            registry=registry,
            effects_stream=effects_stream,
        )
    else:
        raise ValueError(f"unknown effect kind {kind!r} on {spell.id}")


def _resolve_damage(
    caster: Any,
    spell: SpellTemplate,
    mode: SpellMode,
    selected: list[Any],
    state: _CastState,
    context: CastContext,
    *,
    ruleset: Ruleset,
    stream: RngStream,
    clock: GameClock,
    ledger: EffectsLedger,
    registry: dict[str, Any],
) -> None:
    effect = _mode_effect(mode)
    params = effect.params
    caster_id = _entity_id(caster)
    element = str(params["element"]) if "element" in params else None
    # Spell damage is magical and presents the `magic` key, so a wight's
    # silver-or-magic gate admits *magic missile* and a gargoyle's magic-only gate
    # admits *fire ball*.
    source = DamageSource(
        keys=("magic",),
        element=element,
        magical=True,
        kind="spell",
        destructive=_flag_param(params, "destructive"),
    )
    if "missiles_base" in params:
        # *Magic missile* takes one supplied target per missile, and repeating a
        # target stacks the missiles on it. Each missile hits without an attack roll
        # and allows no save, and rolls damage separately. The whole thing resolves at
        # cast and attaches nothing, so the printed 1-turn duration never applies.
        for target in selected:
            if check_immunity(target, source, ruleset=ruleset, attacker=caster):
                state.events.append(_absorbed(target, caster, source))
                continue
            result = roll(_dice_param(params, "dice", minimum=0), stream)
            state.events.extend(
                deal_damage(
                    target,
                    result.total,
                    source=source,
                    attacker_id=caster_id,
                    rolls=result.rolls,
                    clock=clock,
                    ruleset=ruleset,
                    stream=stream,
                )
            )
            state.affect(target)
        return
    if _flag_param(params, "touch_attack"):
        target = selected[0] if selected else None
        if target is None:
            return
        # A body can't defend itself, so a touch on a dead target lands without a roll, as a blow at one does.
        fallen = has_condition(target, Condition.DEAD)
        if context.in_combat and not fallen and ledger.active_on(_entity_id(target), "mirror_image"):
            # The Mirror Image page: "Attacks on the caster: Destroy one of the mirror images (even if the attack
            # misses)". The touch destroys an image with no roll and has no effect on the target.
            state.events.extend(
                pop_mirror_image(ledger, _entity_id(target), registry=registry, clock=clock, attacker_id=caster_id)
            )
            return
        if context.in_combat and not fallen:
            hit, touch_events = _touch_attack(
                caster, target, spell, retreating=context.target_retreating, ruleset=ruleset, stream=stream
            )
            state.events.extend(touch_events)
            if not hit:
                return
        if check_immunity(target, source, ruleset=ruleset, attacker=caster):
            state.events.append(_absorbed(target, caster, source))
            return
        result = roll(_dice_param(params, "dice", minimum=0), stream)
        state.events.extend(
            deal_damage(
                target,
                result.total,
                source=source,
                attacker_id=caster_id,
                rolls=result.rolls,
                clock=clock,
                ruleset=ruleset,
                stream=stream,
            )
        )
        state.affect(target)
        return
    for target in selected:
        if check_immunity(target, source, ruleset=ruleset, attacker=caster):
            state.events.append(_absorbed(target, caster, source))
            continue
        passed = False
        save = mode.save
        # A dead target makes no saving throw, so the spell deals its full damage to a body.
        if save is not None and not has_condition(target, Condition.DEAD):
            passed, save_events = _spell_save(target, mode, caster, stream, element=element)
            state.events.extend(save_events)
            if passed and save.on_save == "negates":
                continue
        result = roll(_damage_dice(params, caster.level), stream)
        if result.total < 1:
            continue
        # A made save for half passes the whole roll, so a reduction per die comes off each die before the halving.
        dealt = deal_damage(
            target,
            result.total,
            source=source,
            attacker_id=caster_id,
            rolls=result.rolls,
            clock=clock,
            ruleset=ruleset,
            stream=stream,
            halved_by_save=passed and save is not None and save.on_save == "half",
        )
        if not dealt:
            continue  # the half came to 0
        state.events.extend(dealt)
        state.affect(target)


def _damage_dice(params: Mapping[str, Any], caster_level: int) -> str | DiceExpression:
    """Return the dice a damage effect without missiles or a touch attack rolls against each target.

    That's its `dice_per_level` scaled to the caster level, or its `dice` when it has no `dice_per_level`.
    """
    if "dice_per_level" in params:
        return _per_level_dice(_dice_param(params, "dice_per_level"), caster_level)
    return _dice_param(params, "dice")


def _resolve_heal(mode: SpellMode, selected: list[Any], state: _CastState, stream: RngStream) -> None:
    for target in selected:
        result = roll(_dice_param(_mode_effect(mode).params, "dice", minimum=0), stream)
        events = apply_healing(target, result.total, source="magical")
        state.events.extend(events)
        if any(event.code == "combat.healing.applied" for event in events):
            state.affect(target)


def _resolve_cure(
    caster: Any,
    mode: SpellMode,
    selected: list[Any],
    state: _CastState,
    context: CastContext,
    ledger: EffectsLedger,
    registry: dict[str, Any],
    stream: RngStream,
) -> None:
    effect = _mode_effect(mode)
    params = effect.params
    for target in selected:
        ref = _target_ref(target)
        for active in list(ledger.active_on(ref)):
            if not _cure_releases(effect, active):
                continue
            definition = active.definition
            magical_fear = definition.condition is Condition.AFRAID and not _flag_param(
                definition.params, _NONMAGICAL_FEAR_PARAM
            )
            if "magical_fear_save" in params and magical_fear:
                # Against magical fear, *remove fear* lets the subject save with +1
                # per caster level to shake it. After a failed save, the fear stays.
                result = saving_throw(
                    target,
                    _save_category_param(params, "magical_fear_save"),
                    modifier=_whole_number_param(params, "save_bonus_per_level") * caster.level,
                    magical=True,
                    stream=stream,
                )
                state.events.extend(result.events)
                if not result.passed:
                    continue
            state.events.extend(ledger.release(active.effect_id, registry))
            state.affect(target)
        if not isinstance(target, str):
            # *Cure light wounds* negates paralysis, *cure disease* cures "any disease", and *neutralize poison*
            # neutralizes "the effects of poison", however each was put on. So this also removes a record of
            # one of those conditions that has no ledger effect behind it.
            for record in [record for record in target.conditions if _cure_lifts_record(effect, record.condition)]:
                state.events.extend(remove_condition(target, record.condition, record.effect_id))
                state.affect(target)
        if not isinstance(target, str) and _revives_poison_dead(effect, target, context):
            # Revival undoes the poison death and stands the subject up at 1 hp.
            # The rules as written give no hit point total, so osrlib sets the lowest one.
            state.events.extend(remove_condition(target, Condition.DEAD, None))
            target.current_hp = 1
            state.events.append(
                HitPointsReportedEvent(target_id=ref, current_hp=1, max_hp=getattr(target, "max_hp", 1))
            )
            state.affect(target)


_CURED_HOWEVER_PUT_ON = frozenset({Condition.PARALYSED, Condition.DISEASED, Condition.POISONED})
"""The conditions a cure lifts however they were put on, with or without a ledger effect behind them."""


def _cure_lifts_record(effect: SpellEffect, condition: Condition) -> bool:
    """Return whether a cure effect removes a condition record that may have no ledger effect behind it."""
    return condition in _CURED_HOWEVER_PUT_ON and condition in effect.cures_conditions


def _cure_releases(effect: SpellEffect, active: ActiveEffect) -> bool:
    """Return whether a cure effect releases this ledger effect, as `_resolve_cure` does.

    No cure ends an effect that a rule of osrlib's keeps, whatever kinds the spell names.
    """
    definition = active.definition
    return active.rule is None and (
        definition.condition in effect.cures_conditions or definition.kind in effect.cures_effect_kinds
    )


def _cure_changes(effect: SpellEffect, target: Creature, context: CastContext, ledger: EffectsLedger) -> bool:
    """Return whether a cure effect cast on a creature would release, remove, or revive anything.

    It asks the same questions `_resolve_cure` acts on: an active ledger effect on the target that the cure releases,
    a `paralysed`, `diseased`, or `poisoned` condition that the cure lifts however it was put on, and a poison death
    the cure undoes. A cure that lets the
    target save against magical fear counts the fear it might lift. The temple calls it, so the temple sells a cure
    only when the cast would change the patient. The check only reads its arguments.
    """
    if any(_cure_releases(effect, active) for active in ledger.active_on(_entity_id(target))):
        return True
    if any(_cure_lifts_record(effect, record.condition) for record in getattr(target, "conditions", ())):
        return True
    return _revives_poison_dead(effect, target, context)


def _revives_poison_dead(effect: SpellEffect, target: Creature, context: CastContext) -> bool:
    """Return whether a cure effect, like *neutralize poison*'s, revives a target that poison killed.

    The page titles its revival usage "Characters", so only a `Character` revives. osrlib records
    no cause of death, so setting `context.rounds_since_death` is the caller's assertion that the
    target died of poison that many rounds ago. The session gets it from its death records, and
    leaves it unset for a death by any other means. The check only reads its arguments.
    """
    params = effect.params
    return (
        _flag_param(params, "revives_poison_dead")
        and getattr(target, "definition", None) is not None
        and has_condition(target, Condition.DEAD)
        and context.rounds_since_death is not None
        and context.rounds_since_death <= _whole_number_param(params, "revive_window_rounds", 10)
    )


def _restores_life(effect: SpellEffect, caster_level: int, target: Creature, context: CastContext) -> bool:
    """Return whether a restore-life effect, like *raise dead*'s, brings the target back at a caster level.

    The target has to be a dead `Character`, dead no longer than 4 days for each caster level above
    7th, which is 0 days at level 7. `context.days_since_death` gives how long ago the target died,
    and when it's unset, nobody is raised. The check only reads its arguments.
    """
    if getattr(target, "definition", None) is None or not has_condition(target, Condition.DEAD):
        return False
    reach_days = 4 * max(0, caster_level - _whole_number_param(effect.params, "days_per_level_above", 7))
    return context.days_since_death is not None and context.days_since_death <= reach_days


def _resolve_attachment(
    caster: Any,
    spell: SpellTemplate,
    mode: SpellMode,
    reversed: bool,
    selected: list[Any],
    state: _CastState,
    *,
    context: CastContext,
    ledger: EffectsLedger,
    clock: GameClock,
    allocator: Any,
    registry: dict[str, Any],
    stream: RngStream,
    effects_stream: RngStream,
) -> None:
    """Attach a condition, modifier bundle, or structured attach-only effect per target."""
    params = _mode_effect(mode).params
    for target in selected:
        if not _eligible(target, mode):
            continue
        if mode.save is not None:
            passed, save_events = _spell_save(target, mode, caster, stream)
            state.events.extend(save_events)
            if passed:
                continue
        definition = _condition_definition(spell, mode, reversed, caster, target, context)
        effect, attach_events = ledger.attach(
            definition,
            _target_ref(target),
            clock=clock,
            allocator=allocator,
            registry=registry,
            stream=effects_stream,
            caster_level=caster.level,
        )
        state.events.extend(attach_events)
        if effect is None:
            continue
        if "images_dice" in params:
            # *Mirror image*'s 1d4 images live in effect state. The count is rolled
            # as the effect attaches, so it comes from the effects stream.
            effect.state["images"] = roll(_dice_param(params, "images_dice"), effects_stream).total
        state.affect(target)


def _resolve_kill(
    caster: Any,
    mode: SpellMode,
    selected: list[Any],
    state: _CastState,
    stream: RngStream,
    ruleset: Ruleset,
) -> None:
    params = _mode_effect(mode).params
    for target in selected:
        if not _eligible(target, mode):
            continue
        if mode.save is not None:
            passed, save_events = _spell_save(target, mode, caster, stream)
            state.events.extend(save_events)
            if passed:
                continue
        events = kill(target, permanent=_flag_param(params, "permanent"))
        if not events:
            continue
        state.events.extend(events)
        if _flag_param(params, "destroy_equipment"):
            spell_source = DamageSource(kind="spell", destructive=True)
            state.events.extend(destroy_equipment(target, source=spell_source, ruleset=ruleset, stream=stream))
        state.affect(target)


def _resolve_dispel(
    caster: Any,
    mode: SpellMode,
    selected: list[Any],
    state: _CastState,
    ledger: EffectsLedger,
    registry: dict[str, Any],
    stream: RngStream,
) -> None:
    """*Dispel magic*: release dispellable effects, though a higher-level effect may survive.

    Per effect, when the recorded caster level exceeds the dispelling caster's, the effect survives
    on a d100 roll at or under 5% per level of deficit (RAW: "a 5% chance per level difference of
    *not* being dispelled"). Only effects whose definition sets `dispellable` are considered at all,
    and that flag defaults to False.
    """
    pct_per_level = _whole_number_param(_mode_effect(mode).params, "survival_pct_per_level", 5)
    released: list[str] = []
    survived: list[str] = []
    for target in selected:
        ref = _target_ref(target)
        for active in list(ledger.active_on(ref)):
            if not active.definition.dispellable:
                continue
            if active.caster_level is not None and active.caster_level > caster.level:
                chance = pct_per_level * (active.caster_level - caster.level)
                if roll("d%", stream).total <= chance:
                    survived.append(active.effect_id)
                    continue
            state.events.extend(ledger.release(active.effect_id, registry))
            released.append(active.effect_id)
            state.affect(target)
    state.events.append(
        MagicDispelledEvent(
            caster_id=_entity_id(caster),
            released_effect_ids=tuple(released),
            surviving_effect_ids=tuple(survived),
        )
    )


def _resolve_restore_life(
    caster: Any,
    spell: SpellTemplate,
    mode: SpellMode,
    selected: list[Any],
    state: _CastState,
    *,
    context: CastContext,
    ledger: EffectsLedger,
    clock: GameClock,
    allocator: Any,
    registry: dict[str, Any],
    effects_stream: RngStream,
) -> None:
    """*Raise dead*'s restore-life usage.

    Restores a dead human or demihuman, which means any `Character`, all four Classic races
    included, and never a monster. The subject must have been dead no longer than 4 days × (caster
    level − 7), which is 0 days at level 7, following the rules as written. Revival sets 1 hp, removes `dead`, and
    attaches the weakness effect: can't attack or cast, half movement, fixed at 14 elapsed days as
    a simplification of RAW's "two full weeks of bed rest". Rest tracking is crawl procedure, so to
    require the full bed rest, extend or release the effect through the ledger.
    Magical healing doesn't shorten it, per the page.
    """
    effect = _mode_effect(mode)
    params = effect.params
    target = selected[0] if selected else None
    if target is None or isinstance(target, str) or not _restores_life(effect, caster.level, target, context):
        return
    state.events.extend(remove_condition(target, Condition.DEAD, None))
    target.current_hp = 1
    state.events.append(
        HitPointsReportedEvent(target_id=_target_ref(target), current_hp=1, max_hp=getattr(target, "max_hp", 1))
    )
    weakness = EffectDefinition(
        kind="raise_dead_weakness",
        condition=Condition.WEAKENED,
        duration_unit=TimeUnit.DAY,
        duration_amount=_whole_number_param(params, "weakness_days", 14),
        dispellable=True,
        params={"movement_multiplier_pct": 50, "cannot_carry_heavy": True},
    )
    _, attach_events = ledger.attach(
        weakness,
        _target_ref(target),
        clock=clock,
        allocator=allocator,
        registry=registry,
        stream=effects_stream,
        caster_level=caster.level,
    )
    state.events.extend(attach_events)
    state.affect(target)


def pop_mirror_image(
    ledger: EffectsLedger,
    target_ref: str,
    *,
    registry: dict[str, Any],
    clock: GameClock,
    attacker_id: str | None = None,
) -> list[Event]:
    """Destroy one of a caster's mirror images.

    *Mirror image* surrounds its caster with illusory copies. In the SRD, each attack on the caster
    destroys one image, even if the attack misses. This module resolves only one kind of attack, the
    touch attack of a spell cast with
    [`CastContext.in_combat`][osrlib.core.spells.CastContext.in_combat] set, and that touch calls this
    in place of its attack roll. For every other attack, call this once for each attack aimed at a
    caster who has images, in place of resolving that attack against the caster. In a game session's
    battle, the [`osrlib.crawl`][osrlib.crawl] package calls this for you.

    You can call it for anyone. For a target with no mirror images, it returns an empty list, so you
    don't need to check first. When the last image goes, the function releases the effect from the
    ledger, and the events from that release are in the returned list.

    Args:
        ledger: The [`EffectsLedger`][osrlib.core.effects.EffectsLedger] the cast attached the
            images' effect to.
        target_ref: The entity id of the caster being attacked.
        registry: Every live combatant by entity id, as
            [`Character`][osrlib.core.character.Character] and
            [`MonsterInstance`][osrlib.core.monsters.MonsterInstance] objects. Read when the last
            image goes and the effect is released.
        clock: The [`GameClock`][osrlib.core.clock.GameClock], read for the current round, which
            the event records.
        attacker_id: The entity id of the attacker, which the player event names. Leave it `None`
            when there's no attacker to name.

    Returns:
        A [`MirrorImageDestroyedEvent`][osrlib.core.events.MirrorImageDestroyedEvent], which the
        players see, and an [`EffectTickedEvent`][osrlib.core.events.EffectTickedEvent] for the
        referee, then the release events when it was the last image. Empty when the target has no
        images.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.clock import GameClock
        from osrlib.core.effects import EFFECTS_STREAM, EffectsLedger
        from osrlib.core.monsters import IdAllocator
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.spells import (
            MAGIC_STREAM,
            MemorizedSpell,
            cast_spell,
            caster_profile,
            memorize_spells,
            pop_mirror_image,
        )
        from osrlib.data import load_classes, load_spells

        rules = Ruleset()
        streams = RngStreams(master_seed=5)
        catalog = load_spells()
        definition = load_classes().get("magic_user")
        zelia = create_character(
            name="Zelia",
            class_id="magic_user",
            alignment=Alignment.NEUTRAL,
            ruleset=rules,
            stream=streams.get(CHARACTER_CREATION_STREAM),
            starting_spell_ids=["magic_missile"],
        ).character
        zelia.id = "pc-1"
        zelia.level = 3
        zelia.spell_book = ("magic_missile", "mirror_image")
        memorize_spells(zelia, definition, catalog, [MemorizedSpell(spell_id="mirror_image")])

        ledger = EffectsLedger()
        clock = GameClock()
        cast_spell(
            zelia,
            catalog.get("mirror_image"),
            "images",
            profile=caster_profile(definition),
            ledger=ledger,
            clock=clock,
            allocator=IdAllocator(),
            registry={"pc-1": zelia},
            ruleset=rules,
            stream=streams.get(MAGIC_STREAM),
            effects_stream=streams.get(EFFECTS_STREAM),
        )
        effect = ledger.active_on("pc-1", "mirror_image")[0]
        assert effect.state["images"] == 2  # 1d4 images, stable under this seed

        popped = pop_mirror_image(ledger, "pc-1", registry={"pc-1": zelia}, clock=clock)
        assert [event.code for event in popped] == ["effects.mirror_image.destroyed", "effects.effect.ticked"]
        assert effect.state["images"] == 1
        assert pop_mirror_image(ledger, "pc-2", registry={"pc-1": zelia}, clock=clock) == []
        ```
    """
    effects = ledger.active_on(target_ref, "mirror_image")
    if not effects:
        return []
    effect = effects[0]
    effect.state["images"] = max(0, effect.state.get("images", 0) - 1)
    events: list[Event] = [
        MirrorImageDestroyedEvent(target_id=target_ref, attacker_id=attacker_id),
        EffectTickedEvent(effect_id=effect.effect_id, kind="mirror_image", target_ref=target_ref, round=clock.rounds),
    ]
    if effect.state["images"] <= 0:
        events.extend(ledger.release(effect.effect_id, registry))
    return events


class TurnUndeadResult(_Model):
    """What came of a turning attempt: the dice, the result for each kind of undead, and who fled.

    [`turn_undead`][osrlib.core.spells.turn_undead] returns one. For an illegal attempt, it raises
    instead, so a result always describes an attempt that was made, and it has no `accepted` flag. Read
    `outcomes` to explain the result, and `affected_ids` to find the monsters to move.
    """

    model_config = ConfigDict(frozen=True)

    roll: int
    """The 2d6 total the cleric rolled to turn.

    It's compared with the turning table's number for each kind of undead present, so one roll
    can turn some kinds and fail against others.
    """

    hd_pool: int | None = None
    """The second 2d6 total: how many Hit Dice of undead the attempt can affect.

    It's rolled when at least one kind came out `turn` or `destroy`. `None` when no kind did, and
    no second roll was made.
    """

    outcomes: tuple[TurningTypeOutcome, ...] = ()
    """One [`TurningTypeOutcome`][osrlib.core.events.TurningTypeOutcome] per kind of monster among the candidates.

    They are in the order each kind first appears among the candidates. Each `outcome` is `turn`
    for a kind that flees, `destroy` for a kind destroyed outright, `fail` for a kind that held,
    and `unaffected` for a kind that isn't undead.
    """

    affected_ids: tuple[str, ...] = ()
    """The entity ids of the monsters the attempt reached, as many as `hd_pool` paid for.

    A successful attempt reaches at least one living monster of a kind that came out `turn` or
    `destroy`, even when `hd_pool` is too small for it. Empty when no kind came out `turn` or
    `destroy`.
    """

    destroyed_ids: tuple[str, ...] = ()
    """The entity ids of the affected monsters that were destroyed rather than turned.

    They are dead permanently, and *raise dead* can't bring them back.
    """

    events: tuple[Event, ...] = ()
    """The [`UndeadTurnedEvent`][osrlib.core.events.UndeadTurnedEvent], then the events of what followed.

    That's a death for each monster destroyed and an attached `turned` condition for each one that
    fled. Publish these.
    """


def validate_turn_undead(cleric: Caster, definition: ClassDefinition) -> list[Rejection]:
    """Check whether a character may attempt to turn undead, without rolling.

    Call this to decide whether to offer turning as an action at all. Then call
    [`turn_undead`][osrlib.core.spells.turn_undead], which runs the same checks and raises if any
    fail. This function rolls no dice and changes nothing.

    Two things can stop an attempt. The character's class may not turn undead: a class can only if
    it has a `turn_undead` ability, so a class you write gets the power when you add that ability.
    Or the character may be unable to present a holy symbol, because they are dead, petrified,
    paralysed, asleep, or weakened. Weakened is the state *raise dead* leaves a character in, and it
    prevents class abilities.

    It doesn't check whether the character has a holy symbol. In the SRD, a cleric carries one as
    part of their class, not as a condition of turning, so if you require one, check the
    inventory yourself.

    Args:
        cleric: The [`Caster`][osrlib.core.creature.Caster] attempting the turning, a
            [`Character`][osrlib.core.character.Character] whose class can turn undead. Read, never
            changed.
        definition: Their class, as a [`ClassDefinition`][osrlib.core.classes.ClassDefinition] from
            [`load_classes`][osrlib.data.load_classes].

    Returns:
        Why the attempt can't be made, as [`Rejection`][osrlib.core.validation.Rejection] models
        with a `code` and `params`. Empty when the attempt may go ahead. There's at most one,
        because the call stops at the first problem: `magic.turning.not_a_turner` for a class that
        can't turn undead, or `magic.turning.caster_incapacitated`, whose `condition` param gives
        the condition.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.spells import validate_turn_undead
        from osrlib.data import load_classes

        streams = RngStreams(master_seed=5)
        classes = load_classes()
        aldis = create_character(
            name="Aldis",
            class_id="cleric",
            alignment=Alignment.LAWFUL,
            ruleset=Ruleset(),
            stream=streams.get(CHARACTER_CREATION_STREAM),
        ).character

        assert validate_turn_undead(aldis, classes.get("cleric")) == []
        refused = validate_turn_undead(aldis, classes.get("fighter"))
        assert [rejection.code for rejection in refused] == ["magic.turning.not_a_turner"]
        ```
    """
    if not _turns_undead(definition):
        return [Rejection(code="magic.turning.not_a_turner", params={"class": definition.id})]
    incapacity = (Condition.DEAD, Condition.PETRIFIED, Condition.PARALYSED, Condition.ASLEEP, Condition.WEAKENED)
    for condition in incapacity:
        if has_condition(cleric, condition):
            return [
                Rejection(
                    code="magic.turning.caster_incapacitated",
                    params={"caster": _entity_id(cleric), "condition": condition.value},
                )
            ]
    return []


def _turns_undead(definition: ClassDefinition) -> bool:
    """Return whether a class can turn undead, which it can when it has a `turn_undead` ability.

    It's the class check of `validate_turn_undead`, which refuses any other class with `magic.turning.not_a_turner`.
    """
    return any(ability.tag == "turn_undead" for ability in getattr(definition, "abilities", ()))


def turn_undead(
    cleric: Caster,
    definition: ClassDefinition,
    candidates: Sequence[Creature],
    *,
    ledger: EffectsLedger,
    clock: GameClock,
    allocator: Any,
    registry: dict[str, Any],
    stream: RngStream,
) -> TurnUndeadResult:
    """Drive off or destroy undead with a cleric's holy symbol, the whole procedure in one call.

    Turning isn't a spell and uses no slot, so the caster's memorized spells don't change. Call
    [`validate_turn_undead`][osrlib.core.spells.validate_turn_undead] first, because an attempt the
    character can't make raises rather than returning a refusal. Afterwards, publish the result's
    events, and read `affected_ids` to move the undead that fled. How the monsters flee is up to
    you. This function only gives them the `turned` condition.

    The attempt uses two rolls. First, one 2d6 roll is compared with the turning table once for
    each kind of monster among the candidates, not once per monster, because a whole kind either
    turns or doesn't. Some kinds turn automatically, some are destroyed outright, and some are
    beyond the cleric's power at their level.

    If any kind came out turned or destroyed, a second 2d6 roll gives a pool of Hit Dice. The
    monsters of those kinds are affected in order of Hit Dice, fewest first, until the pool can't
    pay for the next one. Monsters with the same Hit Dice stay in the order you passed them in. The
    rest of the pool is lost rather than spent on anyone else, and a successful attempt always
    reaches at least one monster, even when the pool is too small for it.

    Monsters of a kind that came out `destroy` die permanently, and *raise dead* can't bring them
    back. The others get the `turned` condition through an effect that doesn't end on its own and
    can't be dispelled. Release it from the ledger when the encounter ends. In a session, ending
    the encounter releases it.

    Pass any monsters as candidates. A candidate that isn't undead comes out `unaffected` rather
    than causing a refusal, so an attempt can't be used to find out what is undead. A candidate
    that's already dead still counts toward its kind's result, but the Hit Dice pool skips it. You can
    pass a character too, such as an NPC adventurer standing with the monsters. A character has no
    monster template, so it gets no outcome of its own and the turning never affects it.

    Args:
        cleric: The [`Caster`][osrlib.core.creature.Caster] turning, which a
            [`Character`][osrlib.core.character.Character] satisfies. Its `level` picks the row of
            the turning table.
        definition: Their class, as a [`ClassDefinition`][osrlib.core.classes.ClassDefinition] from
            [`load_classes`][osrlib.data.load_classes]. It must have a `turn_undead` ability.
        candidates: The creatures present, as
            [`MonsterInstance`][osrlib.core.monsters.MonsterInstance] and
            [`Character`][osrlib.core.character.Character] objects. When the pool runs
            out, monsters with the same Hit Dice are taken in this order, so pass them in the same
            order every time to get the same result on a replay.
        ledger: The [`EffectsLedger`][osrlib.core.effects.EffectsLedger] the `turned` effects
            attach to. Pass the same ledger every time.
        clock: The [`GameClock`][osrlib.core.clock.GameClock], read to record when the attached
            effects begin.
        allocator: The [`IdAllocator`][osrlib.core.monsters.IdAllocator] that gives each attached
            effect its id.
        registry: Every live combatant by entity id, as
            [`Character`][osrlib.core.character.Character] and
            [`MonsterInstance`][osrlib.core.monsters.MonsterInstance] objects.
        stream: The [`RngStream`][osrlib.core.rng.RngStream] both 2d6 rolls come from,
            conventionally `streams.get(`[`MAGIC_STREAM`][osrlib.core.spells.MAGIC_STREAM]`)`.
            The player sees both rolls in the event, because in B/X the player rolls them.

    Returns:
        The [`TurnUndeadResult`][osrlib.core.spells.TurnUndeadResult]: the rolls, the result for
        each kind, the monsters reached, and every event.

    Raises:
        ValueError: If [`validate_turn_undead`][osrlib.core.spells.validate_turn_undead] refuses the
            attempt, because the class can't turn undead, or the cleric is dead, petrified,
            paralysed, asleep, or weakened, or if `candidates` isn't a sequence of
            [`Creature`][osrlib.core.creature.Creature] objects. The message lists the rejection code. The function
            rolls and changes nothing before it raises. Call `validate_turn_undead` first to get the reason
            as a rejection.
            Also if `ledger` isn't an `EffectsLedger`, `clock` isn't a `GameClock`, `allocator` isn't an
            `IdAllocator`, `registry` isn't a mapping, or `stream` isn't an `RngStream`.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.clock import GameClock
        from osrlib.core.effects import Condition, EffectsLedger, has_condition
        from osrlib.core.monsters import MONSTER_SPAWN_STREAM, IdAllocator, spawn_monster
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.core.spells import MAGIC_STREAM, turn_undead
        from osrlib.data import load_classes, load_monsters

        streams = RngStreams(master_seed=12)
        definition = load_classes().get("cleric")
        aldis = create_character(
            name="Aldis",
            class_id="cleric",
            alignment=Alignment.LAWFUL,
            ruleset=Ruleset(),
            stream=streams.get(CHARACTER_CREATION_STREAM),
        ).character

        template = load_monsters().get("skeleton")
        spawn = streams.get(MONSTER_SPAWN_STREAM)
        skeletons = [spawn_monster(template, id=f"monster-000{n}", stream=spawn) for n in (1, 2, 3)]
        result = turn_undead(
            aldis,
            definition,
            skeletons,
            ledger=EffectsLedger(),
            clock=GameClock(),
            allocator=IdAllocator(),
            registry={monster.id: monster for monster in skeletons},
            stream=streams.get(MAGIC_STREAM),
        )
        assert (result.roll, result.hd_pool) == (7, 4)  # met the threshold, then 4 Hit Dice of effect
        assert [outcome.outcome for outcome in result.outcomes] == ["turn"]
        assert result.affected_ids == ("monster-0001", "monster-0002", "monster-0003")
        assert result.destroyed_ids == ()  # turned, not destroyed
        assert all(has_condition(monster, Condition.TURNED) for monster in skeletons)
        ```
    """
    _require_collaborators(ledger=ledger, clock=clock, allocator=allocator, registry=registry, stream=stream)
    _require_sequence("candidates", candidates, Creature)
    rejections = validate_turn_undead(cleric, definition)
    if rejections:
        raise ValueError(f"illegal turning: {[rejection.code for rejection in rejections]}")
    from osrlib.data import load_combat_tables

    turning = load_combat_tables().turning
    caster_id = _entity_id(cleric)
    turn_roll = roll("2d6", stream).total

    outcomes: list[TurningTypeOutcome] = []
    verdicts: dict[str, TurningTypeOutcome] = {}
    for candidate in candidates:
        template = getattr(candidate, "template", None)
        if template is None or template.id in verdicts:
            continue
        if "undead" not in template.categories:
            outcome = TurningTypeOutcome(template_id=template.id, outcome="unaffected", family_id=template.family_id)
        else:
            column = turning_column(template.hit_dice)
            if column is None:
                outcome = TurningTypeOutcome(
                    template_id=template.id, column=None, outcome="fail", family_id=template.family_id
                )
            else:
                cell = turning.result(cleric.level, column)
                if cell.outcome == "number":
                    succeeded = cell.threshold is not None and turn_roll >= cell.threshold
                    outcome = TurningTypeOutcome(
                        template_id=template.id,
                        column=column,
                        outcome="turn" if succeeded else "fail",
                        threshold=cell.threshold,
                        family_id=template.family_id,
                    )
                else:
                    outcome = TurningTypeOutcome(
                        template_id=template.id, column=column, outcome=cell.outcome, family_id=template.family_id
                    )
        verdicts[template.id] = outcome
        outcomes.append(outcome)

    succeeded_types = {outcome.template_id for outcome in outcomes if outcome.outcome in ("turn", "destroy")}
    if not succeeded_types:
        event = UndeadTurnedEvent(
            code="magic.turning.failed", caster_id=caster_id, roll=turn_roll, types=tuple(outcomes)
        )
        return TurnUndeadResult(roll=turn_roll, outcomes=tuple(outcomes), events=(event,))

    hd_pool = roll("2d6", stream).total
    eligible = [
        candidate
        for candidate in candidates
        if getattr(getattr(candidate, "template", None), "id", None) in succeeded_types
        and not has_condition(candidate, Condition.DEAD)
    ]
    ordered = sorted(enumerate(eligible), key=lambda pair: (effective_hd(pair[1]), pair[0]))
    affected: list[Any] = []
    remaining = hd_pool
    for _, monster in ordered:
        cost = effective_hd(monster)
        if cost > remaining:
            break  # the rest of the pool is wasted, never spent on another monster
        affected.append(monster)
        remaining -= cost
    if not affected and ordered:
        affected.append(ordered[0][1])  # RAW minimum effect: the cheapest eligible monster

    events: list[Event] = []
    destroyed: list[str] = []
    affected_ids = tuple(_entity_id(monster) for monster in affected)
    consequence_events: list[Event] = []
    for monster in affected:
        if verdicts[monster.template.id].outcome == "destroy":
            consequence_events.extend(kill(monster, permanent=True))
            destroyed.append(_entity_id(monster))
        else:
            definition_turned = EffectDefinition(kind="turned", condition=Condition.TURNED, stacking="ignore")
            _, attach_events = ledger.attach(
                definition_turned, _entity_id(monster), clock=clock, allocator=allocator, registry=registry
            )
            consequence_events.extend(attach_events)
    code = "magic.turning.destroyed" if destroyed else "magic.turning.turned"
    events.append(
        UndeadTurnedEvent(
            code=code,
            caster_id=caster_id,
            roll=turn_roll,
            hd_pool=hd_pool,
            types=tuple(outcomes),
            affected_ids=affected_ids,
        )
    )
    events.extend(consequence_events)
    return TurnUndeadResult(
        roll=turn_roll,
        hd_pool=hd_pool,
        outcomes=tuple(outcomes),
        affected_ids=affected_ids,
        destroyed_ids=tuple(destroyed),
        events=tuple(events),
    )

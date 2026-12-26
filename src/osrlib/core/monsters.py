"""Monster templates, the creatures spawned from them, and the ids they are given.

A monster has two models. A [`MonsterTemplate`][osrlib.core.monsters.MonsterTemplate] is a stat
block: the shared description of one kind of creature, so one troll template describes every
troll. A [`MonsterInstance`][osrlib.core.monsters.MonsterInstance] is one creature in play, with
separate hit points, wounds, and conditions. You spawn an instance from a template, and a change
to the instance doesn't change the template or the other instances spawned from it.

The members, in the order you use them:

- [`load_monsters`][osrlib.data.load_monsters] returns the built-in
  [`MonsterCatalog`][osrlib.core.monsters.MonsterCatalog]. Its
  [`get`][osrlib.core.monsters.MonsterCatalog.get] takes a monster id, like `"troll"`, and returns
  the [`MonsterTemplate`][osrlib.core.monsters.MonsterTemplate].
- [`IdAllocator.allocate`][osrlib.core.monsters.IdAllocator.allocate] takes a prefix, like
  `"monster"`, and returns a new entity id, like `"monster-0001"`. Events refer to a creature by
  its entity id.
- [`spawn_monster`][osrlib.core.monsters.spawn_monster] takes a template, an entity id, and the
  stream named by [`MONSTER_SPAWN_STREAM`][osrlib.core.monsters.MONSTER_SPAWN_STREAM], rolls hit
  points, and returns a [`MonsterInstance`][osrlib.core.monsters.MonsterInstance].
- The template's fields contain the rest of the stat block as models you read:
  [`MonsterHitDice`][osrlib.core.monsters.MonsterHitDice],
  [`AttackRoutine`][osrlib.core.monsters.AttackRoutine] with
  [`RoutineUse`][osrlib.core.monsters.RoutineUse], and
  [`MonsterAttack`][osrlib.core.monsters.MonsterAttack],
  [`MovementMode`][osrlib.core.monsters.MovementMode],
  [`MonsterSaves`][osrlib.core.monsters.MonsterSaves],
  [`MoraleAlternate`][osrlib.core.monsters.MoraleAlternate],
  [`AlignmentSpec`][osrlib.core.monsters.AlignmentSpec], [`XpNote`][osrlib.core.monsters.XpNote],
  [`NumberAppearing`][osrlib.core.monsters.NumberAppearing] and
  [`NumberAppearingValue`][osrlib.core.monsters.NumberAppearingValue],
  [`TreasureRef`][osrlib.core.monsters.TreasureRef],
  [`MonsterAbility`][osrlib.core.monsters.MonsterAbility],
  [`AcAlternate`][osrlib.core.monsters.AcAlternate], and
  [`Defenses`][osrlib.core.monsters.Defenses] with
  [`DamageKey`][osrlib.core.monsters.DamageKey],
  [`DamageReduction`][osrlib.core.monsters.DamageReduction],
  [`Element`][osrlib.core.monsters.Element], and
  [`EnergyDefense`][osrlib.core.monsters.EnergyDefense].

Every model here except `MonsterInstance` and `IdAllocator` is frozen: assigning to one of its
fields raises `pydantic.ValidationError`. Their mapping fields, like an ability's `params`, are
read-only [`FrozenMap`][osrlib.core.frozen.FrozenMap]s, so a template can't be changed at any depth.

A monster instance is a combatant. Pass it to the functions in
[`osrlib.core.combat`][osrlib.core.combat], which take a
[`Character`][osrlib.core.character.Character] or a monster instance as attacker or target, and to
[`osrlib.core.effects`][osrlib.core.effects] for conditions and timed modifiers. For its treasure,
pass the template's [`TreasureRef`][osrlib.core.monsters.TreasureRef] to
[`plan_treasure_ref`][osrlib.core.treasure.plan_treasure_ref]. The experience it's worth is the
template's `xp`.

What a monster can do beyond its attacks is on the template as
[`MonsterAbility`][osrlib.core.monsters.MonsterAbility] records. Each record has a tag, the OSE
SRD's text, and the numbers the OSE SRD gives, in `params`. The combat functions read four tags:
`regeneration` in [`deal_damage`][osrlib.core.combat.deal_damage], `energy_drain` in
[`resolve_energy_drain`][osrlib.core.combat.resolve_energy_drain], `breath_weapon` in
[`resolve_breath`][osrlib.core.combat.resolve_breath], and `uses_fire` in
[`check_immunity`][osrlib.core.combat.check_immunity]. A battle in a
[`GameSession`][osrlib.crawl.session.GameSession] also reads `paralysis`, `poison`, `disease`,
`petrification`, and `blindness` when a monster's attack hits. An ability whose
[`manual`][osrlib.core.monsters.MonsterAbility.manual] is True is text for a referee to read, and
osrlib doesn't act on it. What a monster resists is in [`Defenses`][osrlib.core.monsters.Defenses], which
the combat functions check every time an attack hits.

The catalog has a separate template for each creature the OSE SRD describes. Where one monster
entry covers several sizes, like the hydras, each size has its own template. The templates of one
creature share a [`family_id`][osrlib.core.monsters.MonsterTemplate.family_id], and
[`MonsterCatalog.family`][osrlib.core.monsters.MonsterCatalog.family] returns them.

[`spawn_monster`][osrlib.core.monsters.spawn_monster] rolls hit points from the stream named by
[`MONSTER_SPAWN_STREAM`][osrlib.core.monsters.MONSTER_SPAWN_STREAM], not the combat stream. So in a
game with a fixed seed, combat rolls never change the hit points of monsters that spawn later.

Typical usage:

```python
from osrlib.core.monsters import MONSTER_SPAWN_STREAM, IdAllocator, spawn_monster
from osrlib.core.rng import RngStreams
from osrlib.data import load_monsters

allocator = IdAllocator()
stream = RngStreams(master_seed=3).get(MONSTER_SPAWN_STREAM)
template = load_monsters().get("troll")
troll = spawn_monster(template, id=allocator.allocate("monster"), stream=stream)
print(troll.id, troll.name, troll.max_hp, troll.armour_class, troll.thac0)
# monster-0001 Troll 42 4 13
print(template.xp, template.ability("regeneration").params["per_round"])
# 650 3
```
"""

import re
from collections.abc import Callable, Mapping
from typing import Annotated, Any, Literal

from pydantic import (
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_serializer,
    model_validator,
)

from osrlib._parsing import _MOST_IDS
from osrlib.core._arguments import _require_collaborators, _require_optional_int, _require_str
from osrlib.core._descriptions import _StrEnum
from osrlib.core._params import _flag_param, _optional_whole_number_param, _whole_number_param
from osrlib.core._presentations import _armour_class_disagreement, _attack_bonus_disagreement
from osrlib.core.alignment import Alignment
from osrlib.core.classes import SavingThrows
from osrlib.core.clock import TimeUnit
from osrlib.core.creature import _assign_or_restore
from osrlib.core.dice import parse
from osrlib.core.effects import (
    ActiveCondition,
    ActiveModifier,
    Condition,
    EffectDefinition,
    regeneration_definition,
)
from osrlib.core.frozen import FrozenMap, _Model
from osrlib.core.rng import RngStream, StreamName
from osrlib.errors import ContentValidationError

__all__ = [
    "MONSTER_SPAWN_STREAM",
    "AcAlternate",
    "AlignmentSpec",
    "AttackRoutine",
    "DamageKey",
    "DamageReduction",
    "Defenses",
    "Element",
    "EnergyDefense",
    "IdAllocator",
    "MissileSupply",
    "MonsterAbility",
    "MonsterAttack",
    "MonsterCatalog",
    "MonsterHitDice",
    "MonsterInstance",
    "MonsterSaves",
    "MonsterTemplate",
    "MoraleAlternate",
    "MovementMode",
    "NumberAppearing",
    "NumberAppearingValue",
    "RoutineUse",
    "TreasureRef",
    "XpNote",
    "spawn_monster",
]

MONSTER_SPAWN_STREAM = StreamName.MONSTER_SPAWN
"""The stream key every session uses for rolling a spawned monster's hit points.

A stream key identifies one independent random-number sequence inside an
[`RngStreams`][osrlib.core.rng.RngStreams] set. Pass `streams.get(MONSTER_SPAWN_STREAM)` as the
`stream` argument of [`spawn_monster`][osrlib.core.monsters.spawn_monster].

It is separate from the combat stream so that a change to how a fight resolves never changes the
creatures that spawn in a seeded scenario.
"""


def _id_words(identifier: str) -> str:
    """Return the words of a snake_case id, with each run of underscores as one space, like `"cave goblin"`.

    An id with no words, such as `"_"`, is returned as it is.
    """
    words = " ".join(part for part in identifier.split("_") if part).strip()
    return words or identifier


def _regular_plural(name: str) -> str:
    """Return `name` with the regular English plural ending that `MonsterTemplate.display_name_plural` describes.

    The ending is `es` after `s`, `x`, `z`, `ch`, or `sh`, `ies` in place of a `y` that follows a
    consonant, and `s` otherwise. Only the last word changes, so `"grey shape in the brush"` becomes
    `"grey shape in the brushes"`.
    """
    if name.endswith(("s", "x", "z", "ch", "sh")):
        return name + "es"
    if len(name) > 1 and name.endswith("y") and name[-2] not in "aeiou":
        return name[:-1] + "ies"
    return name + "s"


class DamageKey(_StrEnum):
    """A kind of damage source that a monster's defenses can list.

    For a monster that only certain kinds of attack can hurt,
    [`Defenses.harmed_only_by`][osrlib.core.monsters.Defenses.harmed_only_by] lists them. For a
    monster that takes reduced damage from a kind,
    [`DamageReduction.keys`][osrlib.core.monsters.DamageReduction.keys] lists it. The damage rules
    compare these with the keys and the element of the attack's
    [`DamageSource`][osrlib.core.combat.DamageSource].

    `holy` works differently from the others. Holy water presents it, and against an undead target
    it gets past any `harmed_only_by` list, because in the SRD holy water harms undead. Without that
    exception, the wight's silver-or-magic list would stop holy water. Against a target that isn't
    undead, a `holy` source does no damage.
    """

    SILVER = "silver"
    """A silver weapon, which harms a wight, a wraith, or a werewolf that steel can't."""

    MAGIC = "magic"
    """An enchanted weapon or a spell."""

    FIRE = "fire"
    """Fire, whether from a torch, a flask of oil, or a spell."""

    COLD = "cold"
    """Cold, from a creature's attack or a spell."""

    HOLY = "holy"
    """Holy water, which harms undead whatever else they resist."""


class Element(_StrEnum):
    """A kind of energy that a breath weapon, an attack, or a spell can deal, and a monster can resist.

    A dragon's breath has one of these elements, and so does each entry in
    [`Defenses.energy`][osrlib.core.monsters.Defenses.energy]. Before any damage is rolled, the
    combat functions look up the attack's element there to decide whether the attack hurts the monster
    at all.
    """

    FIRE = "fire"
    """Fire, as a red dragon breathes and a fire giant ignores."""

    COLD = "cold"
    """Cold, as a white dragon breathes."""

    LIGHTNING = "lightning"
    """Lightning, as a blue dragon breathes."""

    ACID = "acid"
    """Acid, as a black dragon breathes."""

    GAS = "gas"
    """Poisonous gas, as a green dragon breathes."""

    POISON = "poison"
    """Poison that isn't a gas, as a sea dragon spits."""

    STEAM = "steam"
    """Scalding steam, as a dragon turtle breathes."""


class EnergyDefense(_Model):
    """How a monster resists one kind of energy.

    Read them from [`Defenses.energy`][osrlib.core.monsters.Defenses.energy], keyed by
    [`Element`][osrlib.core.monsters.Element]. Before rolling damage,
    [`check_immunity`][osrlib.core.combat.check_immunity] looks up the element of the incoming
    attack, and [`saving_throw`][osrlib.core.combat.saving_throw] reads `auto_save_magical`. Frozen.
    """

    model_config = ConfigDict(frozen=True)

    immunity: Literal["all", "nonmagical"]
    """How much of this element the creature ignores.

    `"all"` means no damage of this element hurts the creature, magical or not, as with a fire giant
    and fire. `"nonmagical"` means only magical damage of this element hurts it. A red dragon takes
    no damage from a dragon's fire breath or a flask of burning oil, and still takes damage from a
    *fire ball*.
    """

    auto_save_magical: bool = False
    """True when the creature passes every saving throw against a magical form of this element without rolling.

    This is a dragon's automatic save against a spell of the element it resists, like a red dragon's save
    against *fire ball*, so it takes half damage.
    """


class DamageReduction(_Model):
    """A reduction of the damage a monster takes, applied after the dice are rolled.

    Read them from [`Defenses.reductions`][osrlib.core.monsters.Defenses.reductions].
    [`deal_damage`][osrlib.core.combat.deal_damage] divides the damage by `divisor` and rounds
    down, and a hit that gets through always does at least 1 point. Frozen.
    """

    model_config = ConfigDict(frozen=True)

    keys: tuple[DamageKey, ...] = ()
    """Which sources of damage are reduced.

    Empty means every source that gets past `harmed_only_by`, as with the mummy, which takes half
    damage from everything. A list of keys limits the reduction to sources that present one of
    them, as with the wraith, which takes half damage from silver weapons only.
    """

    divisor: int = Field(default=2, ge=2)
    """What the damage is divided by, 2 or more. The SRD prints only halving, which is 2."""


class Defenses(_Model):
    """What a monster resists, in the form the damage rules check.

    Read it as [`MonsterTemplate.defenses`][osrlib.core.monsters.MonsterTemplate.defenses]. Every
    time an attack hits, [`check_immunity`][osrlib.core.combat.check_immunity] reads it before any
    damage is rolled, and [`deal_damage`][osrlib.core.combat.deal_damage] applies the reductions.
    The SRD's wording for the same defenses is in the template's `abilities`, for you to show.
    Frozen.
    """

    model_config = ConfigDict(frozen=True)

    harmed_only_by: tuple[DamageKey, ...] = ()
    """The kinds of damage that can hurt this creature at all.

    An attack that presents none of them is absorbed, and no damage is rolled. That is how a wight
    ignores an ordinary sword. Empty means anything hurts it.
    """

    reductions: tuple[DamageReduction, ...] = ()
    """Reductions of the damage that does get through. See
    [`DamageReduction`][osrlib.core.monsters.DamageReduction].
    """

    energy: Annotated[Mapping[Element, EnergyDefense], FrozenMap] = FrozenMap()
    """How the creature resists each kind of energy, keyed by element. See
    [`EnergyDefense`][osrlib.core.monsters.EnergyDefense]. An element with no entry hurts it as usual.
    """

    condition_immunities: tuple[Condition, ...] = ()
    """Conditions the creature can never be put into, like the undead's immunity to being poisoned, charmed, or put
    to sleep. [`grant_condition`][osrlib.core.effects.grant_condition] grants nothing when you try.
    """


class MonsterHitDice(_Model):
    """A monster's Hit Dice, as the stat block prints them.

    Read it as [`MonsterTemplate.hit_dice`][osrlib.core.monsters.MonsterTemplate.hit_dice].
    [`spawn_monster`][osrlib.core.monsters.spawn_monster] rolls hit points from it, and
    [`osrlib.core.tables`][osrlib.core.tables] uses it to place the monster on the attack matrix
    and in an experience band. The SRD's `6+3*` is a `count` of 6, a `modifier` of 3, and one
    asterisk.

    Constructing one raises `pydantic.ValidationError` when `die` is not 8 or 4, or when `count` is
    0 and `fixed_hp` is `None`. Frozen.
    """

    model_config = ConfigDict(frozen=True)

    count: int = Field(default=0, ge=0, le=100)
    """How many dice are rolled, at most 100. 0 for a creature whose hit points are fixed. Spawning the monster rolls
    each die, so the bound keeps a bundled monster from making a spawn run without end."""

    die: int = 8
    """The size of each die: 8, or 4 for a creature with half a Hit Die, which rolls 1d4."""

    modifier: int = 0
    """Hit points added to the rolled total, or taken from it when negative. The SRD's `1-1` is a modifier of −1.

    A positive modifier also makes the creature attack as though it had one more Hit Die, and moves
    it to the higher `+` row of its experience band. A negative modifier drops it a row.
    """

    asterisks: int = Field(default=0, ge=0)
    """How many asterisks the SRD prints after the Hit Dice, one per special ability. Each one raises the experience
    award.
    """

    average_hp: int | None = None
    """The average hit points the SRD prints, for a referee who would rather not roll. `spawn_monster` ignores it and
    rolls.
    """

    fixed_hp: int | None = None
    """Hit points that are not rolled, like a normal bat's 1 or a hydra's 8 per head. `None` when they're rolled."""

    @model_validator(mode="after")
    def _rollable_or_fixed(self) -> MonsterHitDice:
        if self.die not in (4, 8):
            raise ValueError(f"monster hit die must be d8, or d4 for ½ HD, got d{self.die}")
        if self.count == 0 and self.fixed_hp is None:
            raise ValueError("a monster needs hit dice to roll or fixed hit points")
        return self


class MissileSupply(_Model):
    """How many missiles a monster carries for an attack, and how many it regains each day.

    Read it from [`MonsterAttack.supply`][osrlib.core.monsters.MonsterAttack.supply]. The manticore's entry in the
    OSE SRD says "24 in total; 2 regrow each day", so its tail spike has a total of 24 and regrows 2 a day. Each
    missile the monster throws or shoots in battle spends one, as
    [`MonsterInstance.missiles_spent`][osrlib.core.monsters.MonsterInstance.missiles_spent] counts. Frozen.
    """

    model_config = ConfigDict(frozen=True)

    total: int = Field(ge=1, le=1000)
    """How many missiles the monster has when it's spawned, and the most it can have, from 1 to 1,000."""

    regrows_per_day: int = Field(default=0, ge=0, le=1000)
    """How many spent missiles the monster regains each time the session's clock starts a new day, from 0 to 1,000.

    The day turns over when [`GameClock.days`][osrlib.core.clock.GameClock.days] goes up, every 8,640 rounds, the
    same moment at which the party eats a day's rations."""


class MonsterAttack(_Model):
    """One attack a monster makes: its name, how often it's made, how much it hurts, and what else it does.

    Read them from [`AttackRoutine.attacks`][osrlib.core.monsters.AttackRoutine.attacks], and pass
    one to [`resolve_attack`][osrlib.core.combat.resolve_attack] as the attack. A troll's routine
    is two talon attacks and a bite, so it has two of these, and the talon's `count` is 2.

    Constructing one raises `pydantic.ValidationError` when `damage` is not a valid dice
    expression. Frozen.
    """

    model_config = ConfigDict(frozen=True)

    count: int = Field(default=1, ge=1, le=100)
    """How many of this attack the monster makes in a round, from 1 to 100. A battle resolves each one in turn."""

    name: str = Field(min_length=1)
    """The attack's name as the SRD prints it, like `"talon"`, `"bite"`, or `"weapon"`."""

    damage: str | None = None
    """The damage as a dice expression, like `"1d6"`, which [`roll`][osrlib.core.dice.roll] evaluates.

    `None` when the damage is fixed, and when the attack has no damage dice, like a
    dragon's breath, whose damage comes from its `breath_weapon` ability.
    """

    fixed_damage: int | None = None
    """Damage that is a flat number rather than a roll. `None` when `damage` is set."""

    fixed_damage_options: tuple[int, ...] = ()
    """The alternative damage values the SRD prints when the referee decides between them.

    An insect swarm does 2 or 4 damage depending on the target's armour, and the referee picks one.
    Empty for every other attack.
    """

    by_weapon: bool = False
    """True when the monster attacks with whatever weapon it has, so `damage` is the SRD's typical value rather than
    a fixed property of the creature.
    """

    by_weapon_modifier: int = 0
    """The bonus or penalty the SRD prints with a by-weapon attack, like a bugbear's +1 to damage."""

    effects: tuple[str, ...] = ()
    """What a hit does beyond damage, as tags like `"poison"`, `"paralysis"`, or `"energy_drain"`.

    For the numbers behind a tag, call [`MonsterTemplate.ability`][osrlib.core.monsters.MonsterTemplate.ability]
    with the same tag. It returns `None` when the template has no ability with that tag.
    """

    range_feet: int | None = Field(default=None, ge=1, le=1000)
    """How far the attack reaches, in feet, for an attack the monster throws, shoots, or spits, or `None` for one
    that strikes only in melee.

    The OSE SRD gives a monster's missile attack one limit, not the short, medium, and long bands of a missile weapon,
    so the attack is possible up to this distance and takes no range bonus or penalty. Beyond it, the attack isn't
    possible. In the built-in catalog it's set from the monster's entry: 200 for the cloud, fire, and frost giants'
    boulders ("Boulder throwing: Up to 200'"), 300 for the stone giant's, 200 for the cyclops's rock, 180 for the
    manticore's tail spikes, 6 for the spitting cobra's spit, and 10 for the cave locust's spit. The white ape's
    thrown rock has none, because its entry gives no range. The player view never shows it.
    """

    small_missile: bool = False
    """True when the attack is a small missile, which *protection from normal missiles* blocks.

    The OSE SRD's spell protects against "small, non-magical missiles (e.g. no protection is granted against hurled
    boulders or enchanted missiles)". In the built-in catalog only the manticore's tail spikes are small missiles. A
    boulder or a rock isn't, and neither is a spit. It needs a `range_feet`.
    """

    target_ac: int | None = Field(default=None, ge=-10, le=9)
    """The descending armour class the attack is rolled against whatever the target wears, from -10 to 9, or `None`
    to roll against the target's own. The ascending value is 19 less this, as for every armour class in osrlib.

    The OSE SRD's cave locust page says of its spit "Target treated as AC 9 [10]", so the spit has 9. The value
    takes the place of everything that sets or improves the target's armour class: armour, a shield, a *shield*
    spell, a ring of protection's aura, and the like. What changes the attack roll itself still applies, such as
    cover the referee passes as a situational modifier, the +2 against a retreating target, or *bless*, because the
    page sets the armour class and says nothing of the roll. The player view never shows it.
    """

    supply: MissileSupply | None = None
    """How many of these missiles the monster carries, or `None` when the supply has no limit, as for a boulder.

    In the built-in catalog only the manticore's tail spikes have one (see
    [`MissileSupply`][osrlib.core.monsters.MissileSupply]). A battle spends one for each spike the monster throws,
    and a monster with none left doesn't use the routine. It needs a `range_feet`, and a template can give a supply
    to one attack at most. The player view never shows it.
    """

    @field_validator("damage")
    @classmethod
    def _damage_must_parse(cls, value: str | None) -> str | None:
        if value is not None:
            parse(value)
        return value

    @model_validator(mode="after")
    def _small_missile_has_a_range(self) -> MonsterAttack:
        if self.small_missile and self.range_feet is None:
            raise ValueError(f"the {self.name!r} attack is a small missile but has no range_feet")
        if self.supply is not None and self.range_feet is None:
            raise ValueError(f"the {self.name!r} attack has a supply of missiles but no range_feet")
        return self


class RoutineUse(_StrEnum):
    """When a monster may use one of its attack routines, taken from the monster's OSE SRD entry.

    Each [`AttackRoutine`][osrlib.core.monsters.AttackRoutine] has one of these values in its
    [`use`][osrlib.core.monsters.AttackRoutine.use] field. There are four values:

    - `PRIMARY`: the first routine the stat block prints.
    - `ALTERNATIVE`: a routine the monster may use instead of the first in any round.
    - `SITUATIONAL`: a routine for a situation osrlib doesn't model, like a charge or a ship.
    - `SPECIAL`: a breath, a gaze, or a spell, which battle never rolls as an attack.

    The first routine of every built-in template is `PRIMARY`, and each later routine has one of
    the other three values. In battle, an [`ActionPolicy`][osrlib.crawl.battle.ActionPolicy]
    chooses what each monster does in a round. It reads this value to decide whether it may pick
    the routine for a round of melee. The default policy,
    [`ScriptedPolicy`][osrlib.crawl.battle.ScriptedPolicy], picks with equal chance among a
    monster's `PRIMARY` and `ALTERNATIVE` routines for a melee, and shoots with a routine whose attacks have a
    range, whatever its label. A policy of your own can pick any routine by
    its index in [`MonsterAction.routine`][osrlib.crawl.battle.MonsterAction.routine].
    """

    PRIMARY = "primary"
    """The first routine the stat block prints. Battle uses it when a policy picks no routine."""

    ALTERNATIVE = "alternative"
    """A routine the monster may use in place of the first in any round, as the SRD's "or" offers.

    A thoul claws or uses a weapon, and a mule kicks or bites. The default policy picks it as often
    as the first routine.
    """

    SITUATIONAL = "situational"
    """A routine the SRD ties to a situation osrlib doesn't model. The default policy never picks it for a melee.

    The situation can be a range, a charge, a chance to trample, water, a ship, a form, or what the
    monster carries. Examples are an elephant's trample, a giant's thrown boulder, and a sperm
    whale's ram against a ship. A policy of your own can name the routine when your game decides the
    situation applies. Battle then rolls its attacks as melee attacks. A routine whose attacks all have a
    [`range_feet`][osrlib.core.monsters.MonsterAttack.range_feet], such as the giant's boulder, is the exception: the
    default policy shoots with it from where the group stands, in a `"shoot"` action.
    """

    SPECIAL = "special"
    """A routine battle never rolls as an attack: a breath, a gaze, or a spell.

    A dragon breathes through a `"breath"` action. A petrifying gaze takes effect once a round,
    before the gazer's group acts. The referee handles the rest. If a policy picks this routine in a
    `"melee"` action, the monster rolls nothing that round.
    """


class AttackRoutine(_Model):
    """One set of attacks a monster can make in a round, chosen as a whole.

    Read them from [`MonsterTemplate.attacks`][osrlib.core.monsters.MonsterTemplate.attacks]. Most
    creatures have one. A creature with more than one uses one of them in a round, not all of them:
    a dragon either claws and bites or breathes. Each attack in the routine is a
    [`MonsterAttack`][osrlib.core.monsters.MonsterAttack]. The routine's `use` says when the OSE SRD
    lets the monster use it. In battle, an [`ActionPolicy`][osrlib.crawl.battle.ActionPolicy] picks
    one each round. The model is frozen (immutable).
    """

    model_config = ConfigDict(frozen=True)

    attacks: tuple[MonsterAttack, ...] = Field(min_length=1)
    """The attacks the routine makes, at least one. See [`MonsterAttack`][osrlib.core.monsters.MonsterAttack]."""

    use: RoutineUse = RoutineUse.PRIMARY
    """When the monster uses this routine. See [`RoutineUse`][osrlib.core.monsters.RoutineUse].

    The first routine of a template is `PRIMARY`. In the built-in catalog, every later routine has
    one of the other values, taken from the OSE SRD's text for that monster. In a template of your
    own, set `use` on each later routine. A routine you leave unset is `PRIMARY` too, so the default
    policy picks it as often as the first.
    """


class MovementMode(_Model):
    """One way a monster moves, and how fast.

    Read them from [`MonsterTemplate.movement`][osrlib.core.monsters.MonsterTemplate.movement]. The
    first is the rate the stat block prints first, which is the creature's main way of moving.
    Later ones are its other ways of moving, and you pick the one the situation calls for. Frozen.

    In an encounter, a battle, and a chase, the session moves a monster in the fastest of its modes
    that works in a dungeon: the mode with no descriptor, and a mode whose descriptor is `"flying"`
    or `"gliding"`, ignoring letter case. A monster with none of those moves in its first mode, and so
    do the built-in insect swarms, whose page says a swarm may be made of creepers or of flyers. So a
    normal bat, at 9' (3') and 120' (40') flying, closes on the party at 40' a round.
    """

    model_config = ConfigDict(frozen=True)

    rate_feet: int = Field(ge=0)
    """Feet covered in one exploration turn of 10 minutes, the rate used while mapping and searching."""

    encounter_rate_feet: int = Field(ge=0)
    """Feet covered in one combat round, a third of `rate_feet`, rounded down."""

    descriptor: str | None = None
    """How the creature is moving, in the SRD's word: `"flying"`, `"swimming"`, `"in webs"`. `None` for walking.

    The session uses a mode in a dungeon only when this is `None`, `"flying"`, or `"gliding"`."""


class MonsterSaves(_Model):
    """A monster's saving throws, and the stat block's entry for which class and level it saves as.

    Read it as [`MonsterTemplate.saves`][osrlib.core.monsters.MonsterTemplate.saves]. To get the
    values adjusted for a creature that has been drained of Hit Dice, read
    [`MonsterInstance.saves`][osrlib.core.monsters.MonsterInstance.saves] instead. Frozen.
    """

    model_config = ConfigDict(frozen=True)

    values: SavingThrows
    """The five saving throw targets. See [`SavingThrows`][osrlib.core.classes.SavingThrows]."""

    save_as: str
    """The stat block's save-as entry, like `"2"` for a 2nd-level fighter, `"NH"` for a normal human, or `"Cleric 1"`.

    Show it, or use it to check `values` against the SRD's tables. osrlib uses only `values`.
    """


class MoraleAlternate(_Model):
    """A morale score that applies only in a particular situation.

    Read them from [`MonsterTemplate.morale_alternates`][osrlib.core.monsters.MonsterTemplate.morale_alternates]. A
    creature that fights bravely except when fire is involved has its usual score in the template's
    `morale` and the exception here.

    The functions in `osrlib.core` never apply these, because deciding whether the situation holds
    is the referee's call. In a game session's battle, the [`osrlib.crawl`][osrlib.crawl] package
    applies them from state the battle holds and facts the adventure states. It uses an alternate whose `condition`
    mentions fire once the group has taken fire damage. It uses one whose `condition` is `"in melee"`, the driver
    ant's, once one of the group's monsters has made a melee attack in the battle, once a party member
    has made a melee attack on one of them, or while the group stands within 5' of a living member. It
    uses one whose `condition` is `"in larger packs"`, the wolf's, while the monster side's members with
    the template numbered 4 or more at the start and at least half of them are neither dead nor fled. It uses
    `"with leader"`, `"with king"`, `"with chieftain"`, and `"in sight of leader or chieftain"` for a keyed group
    whose line names a [`leader_line`][osrlib.crawl.dungeon.KeyedMonster.leader_line] while that leader stands,
    and `"in lair"` for a keyed encounter's own monsters when it sets
    [`in_lair`][osrlib.crawl.dungeon.KeyedEncounter.in_lair]. An alternate with any other condition doesn't apply,
    and a referee's [`SetGroupMorale`][osrlib.crawl.commands.SetGroupMorale] overrides them all. Frozen.
    """

    model_config = ConfigDict(frozen=True)

    score: int = Field(ge=2, le=12)
    """The morale score in this situation, from 2 to 12. A morale check is a 2d6 roll, and the creature holds on a
    result at or under the score.
    """

    condition: str = Field(min_length=1)
    """When it applies, in the SRD's words, like `"in melee"` or `"fear of fire"`."""


class AlignmentSpec(_Model):
    """Which alignments a monster may have, and which it usually has.

    Read it as [`MonsterTemplate.alignment`][osrlib.core.monsters.MonsterTemplate.alignment].
    [`spawn_monster`][osrlib.core.monsters.spawn_monster] gives each creature it spawns one
    alignment, because the wards that depend on alignment, like *protection from evil*, need one
    alignment to test against. Frozen.
    """

    model_config = ConfigDict(frozen=True)

    options: tuple[Alignment, ...] = Field(min_length=1)
    """The alignments this creature may have, at least one. A troll is always chaotic. A creature the SRD prints
    as any alignment has all three here.
    """

    usual: Alignment | None = None
    """Which of the options the creature usually has, when the SRD gives one. `None` when it doesn't.

    A creature with several options and no usual one spawns with no alignment unless you pass one to
    [`spawn_monster`][osrlib.core.monsters.spawn_monster].
    """


class XpNote(_Model):
    """What a leader or other special member of a group of these creatures is worth in experience.

    Read them from [`MonsterTemplate.xp_notes`][osrlib.core.monsters.MonsterTemplate.xp_notes]. A band of
    gnolls has a leader worth more than the rest, and this is that number. What else makes the
    leader different is prose in the template's `abilities`, because the SRD gives it as prose.
    Frozen.
    """

    model_config = ConfigDict(frozen=True)

    role: str = Field(min_length=1)
    """The group member's role, like `"leader"`, `"chieftain"`, or `"bodyguard"`."""

    xp: int = Field(ge=0)
    """The experience for defeating one."""


class NumberAppearingValue(_Model):
    """How many of a creature appear, as either dice to roll or a flat number.

    Read it from [`NumberAppearing.dungeon`][osrlib.core.monsters.NumberAppearing.dungeon] or
    [`NumberAppearing.lair`][osrlib.core.monsters.NumberAppearing.lair]. Exactly one of the three
    fields applies. When `dice` is set, roll it with [`roll`][osrlib.core.dice.roll]. When `fixed`
    is set, use it. When `see_below` is True, read the number from the creature's description.

    Constructing one raises `pydantic.ValidationError` when `dice` is not a valid dice expression,
    or when the fields don't set exactly one of the three. Frozen.
    """

    model_config = ConfigDict(frozen=True)

    dice: str | None = None
    """The dice to roll, like `"1d8"`. `None` when the count is fixed or given in prose."""

    fixed: int | None = None
    """A flat count. `None` when the count is rolled or given in prose."""

    see_below: bool = False
    """True when the SRD gives no number here and the creature's description gives it instead. `dice` and `fixed`
    are both `None` then.
    """

    @field_validator("dice")
    @classmethod
    def _dice_must_parse(cls, value: str | None) -> str | None:
        if value is not None:
            parse(value)
        return value

    @model_validator(mode="after")
    def _dice_or_fixed(self) -> NumberAppearingValue:
        if self.see_below:
            if self.dice is not None or self.fixed is not None:
                raise ValueError("a 'see below' value carries no dice or fixed count")
        elif (self.dice is None) == (self.fixed is None):
            raise ValueError("exactly one of dice or fixed is required")
        return self


class NumberAppearing(_Model):
    """How many of a creature appear, which depends on where they are met.

    Read it as
    [`MonsterTemplate.number_appearing`][osrlib.core.monsters.MonsterTemplate.number_appearing], and
    roll the value that matches the encounter. Frozen.
    """

    model_config = ConfigDict(frozen=True)

    dungeon: NumberAppearingValue
    """How many appear when they are met wandering in a dungeon."""

    lair: NumberAppearingValue
    """How many appear in their lair or in the wilderness, where they are usually found in larger numbers."""


class TreasureRef(_Model):
    """What treasure a monster has, as the stat block prints it.

    Read it as [`MonsterTemplate.treasure`][osrlib.core.monsters.MonsterTemplate.treasure], then
    pass it to [`plan_treasure_ref`][osrlib.core.treasure.plan_treasure_ref]. That function sorts
    the letters into lair, per-creature, and per-group treasure, and returns `extra_gp` and
    `multiplier` with them. Generate each letter in the plan with
    [`generate_treasure`][osrlib.core.treasure.generate_treasure]. Each letter is the `letter` of
    one table in [`load_treasure_tables`][osrlib.data.load_treasure_tables]`().treasure_types`, and
    [the treasure type index](https://mmacy.github.io/osrlib-python/reference/content-ids/treasure-types/) lists them.

    Use the plan rather than passing each of `letters` to `generate_treasure` yourself. A loop over
    `letters` drops the bracketed letters, the extra gold, and the multiplier, and it treats a
    per-creature letter as a lair hoard.

    A creature with no treasure has an empty reference. Frozen.
    """

    model_config = ConfigDict(frozen=True)

    letters: tuple[str, ...] = ()
    """The treasure type letters, like `("D",)`.

    When there is more than one, each of them is generated.
    [`plan_treasure_ref`][osrlib.core.treasure.plan_treasure_ref] sorts them by section, so each
    letter goes to the lair, to each creature, or to the group, according to its table.
    """

    parenthetical: tuple[str, ...] = ()
    """The letters the SRD prints in brackets.

    [`plan_treasure_ref`][osrlib.core.treasure.plan_treasure_ref] adds them to the lair treasure,
    whatever section their tables are in, so a bandit's `U (A)` puts U on the group and A in the
    lair.
    """

    extra_gp: int = Field(default=0, ge=0)
    """Gold pieces added to the lair hoard on top of the rolled treasure, like a cloud giant's 5,000."""

    multiplier: int = Field(default=1, ge=1, le=100)
    """How many times to generate every listed letter, as with a noble's `V × 3`, from 1 to 100.

    1 unless the SRD prints a multiplier. Spawning the monster generates its treasure this many times, so the bound
    keeps a bundled monster from making a spawn run without end.
    """

    special: tuple[str, ...] = ()
    """Valuables that are not treasure types, like an elephant's tusks or a killer bee's honey.

    osrlib doesn't generate these, so show them to the referee.
    """

    see_below: bool = False
    """True when the creature's description, not its treasure line, gives what it has."""


class MonsterAbility(_Model):
    """One thing a monster can do, as a tag plus the SRD text it came from.

    Read them from [`MonsterTemplate.abilities`][osrlib.core.monsters.MonsterTemplate.abilities], or
    look one up by tag with [`MonsterTemplate.ability`][osrlib.core.monsters.MonsterTemplate.ability].
    The combat functions find an ability by its tag and read the numbers in `params`, so a monster's
    special powers are data rather than code. Frozen.

    An ability marked `manual` is text for a referee to read and act on, and osrlib doesn't use it.
    """

    model_config = ConfigDict(frozen=True)

    tag: str = Field(min_length=1)
    """The ability's identifier, a lowercase name like `"regeneration"`.

    The combat functions read four tags: `"regeneration"`, `"energy_drain"`, `"breath_weapon"`, and
    `"uses_fire"`. A battle in a [`GameSession`][osrlib.crawl.session.GameSession] also reads these:

    - `"paralysis"`, `"poison"`, `"disease"`, `"petrification"`, and `"blindness"`, when a
      monster's attack hits.
    - `"averting_eyes"`, for the bonus a gazer gets against a creature that averts its eyes.
    - `"attack_penalty"`, whose `attack_bonus` param is added to every attack roll the monster makes, melee and
      thrown, such as the cyclops's -2 for "limited depth perception".
    - `"hate_the_sun"`, for the −1 to an orc's or a goblin's attack rolls on a level lit by daylight, or in the
      light of the cleric's *continual light*.
    - `"sunlight"`, for the vampire's save versus death at the end of each round of an encounter or a battle on a
      level lit by daylight, which destroys it when it fails.
    - `"surprise"`, when its `params` have `meets_gaze`. Every character the monster surprises
      is then affected by its gaze, as with a basilisk.
    - `"initiative"`, at the start of each round. `place` gives the group a place in the order that
      needs no roll, `"first"` before the party or `"last"` after it, as the zombie's "Always lose
      (no roll)." does, and `first_attack_place` gives it one in every round until the group has
      attacked, as the giant shrew's does. `modifier`, and `second_attack_modifier` in the round
      after the first round in which the group attacked, change the group's roll only under the
      `individual_initiative` ruleset flag, because the SRD's Combat page gives monsters an
      initiative modifier only under that optional rule.
    - `"curse"`, for a curse that several of a group's monsters make together with no attack roll, as the
      sprite's "Five sprites can collectively curse a target (no attack roll; save versus spells)". Its `casters`
      param says how many monsters it takes and its `save` param which save the target rolls. The target's
      referee rules on the effect.
    - `attacks_others` in the `params` of a `"paralysis"` ability, as the ghoul's and the thoul's
      have. The default action policy then has the monster pass over every paralysed member,
      whoever paralysed them, while a target that's neither paralysed nor turned to stone is in
      reach.
    """

    name: str = Field(min_length=1)
    """The ability's name as the SRD prints it, for display, like `"Infravision"` or `"Hate goblins"`.

    Where the SRD links a word in the name to another page, the name contains only the link text.
    """

    prose: str
    """The SRD's description, to show a player or referee."""

    manual: bool = False
    """True when osrlib doesn't act on this ability, so the referee applies it from the description."""

    params: Annotated[Mapping[str, int | str | bool | tuple[int | str, ...]], FrozenMap] = FrozenMap()
    """The numbers and options the SRD gives for the ability, keyed by name.

    A troll's regeneration has `delay_rounds` 3 and `per_round` 3, and a wight's energy drain has
    `levels` 1. The keys differ by tag. Empty when the SRD gives no numbers.

    Constructing the ability raises `pydantic.ValidationError` when a param that play reads has a value play can't
    use, so `model_validate` refuses an adventure, a content pack, or a save that contains such a monster. A whole
    number is checked with `int()`, as play reads it, so `"90"` passes, and a boolean is refused. A flag is read by
    its meaning:
    `True`, `1`, and `"true"` in any letter case are true, `False`, `0`, and `"false"` in any letter case are false,
    and any other value is refused. The checked params, by tag:

    - `breath_weapon`: `damage` is `"current_hp"` or a dice expression, such as a hellhound's `"3d6"`, unless `outcome`
      is `"death"`, as the sea dragon's is. `per_round_chance_in_six`, `uses_per_day`, `length_feet`, and `range_feet`
      are whole numbers. Unless `targeting` is `"single"`, the param that sizes the area for its `shape` is a whole
      number: `radius_feet` for a `"sphere"`, `side_feet` for a `"cube"`, and `length_feet` for a `"cone"`, which is
      also the shape when `shape` is absent. For any other shape, it's the first of `length_feet`, `side_feet`, and
      `diameter_feet` that the params have. That param is 1 or more, because an area of no size covers nobody, so a
      shape with none of its params, such as a `"cloud"` with only a `width_feet`, is refused.
    - `energy_drain`: `levels` is a whole number of at least 1, and `xp_policy` is `"halfway"` or
      `"level_minimum"`.
    - `paralysis`: `unit` is a [`TimeUnit`][osrlib.core.clock.TimeUnit] value, `duration` is a dice expression,
      `unaffected` is a list or a string, and `attacks_others` is a flag.
    - `poison`: `save_modifier` is a whole number. When `onset_unit` is given, it's a `TimeUnit` value, and
      exactly one of `onset_amount`, a whole number, and `onset_dice`, a dice expression, goes with it.
    - `disease`: `kind` isn't empty.
    - `regeneration`: the params build an effect through
      [`regeneration_definition`][osrlib.core.effects.regeneration_definition], so `per_round` and
      `delay_rounds` are whole numbers of at least 0, `revive` is a dice expression, and `while_alive` is a flag.
      `blocked_by` is a list of elements or one element as a string. A `revive` roll of N has a dead monster fight
      again in the Nth round after the round it died in. It gets back up with 1 hit point at the end of the round
      before, so a roll of 1 has it up at the end of the round it died in.
    - `surprise`: `meets_gaze` is a flag, unless the ability is `manual`, which a battle never reads.
    - `attack_penalty`: `attack_bonus` is a whole number from -20 to 20, unless the ability is `manual`, which a
      battle never reads.
    - `initiative`, unless the ability is `manual`: `place` and `first_attack_place` are `"first"` or `"last"`, and
      `modifier` and `second_attack_modifier` are whole numbers.
    - `curse`, unless the ability is `manual`: `casters` is a whole number from 1 to 100, and `save` is a
      [`SaveCategory`][osrlib.core.combat.SaveCategory] value. The cyclops's curse, "once a week", is `manual`.

    A hit with a `paralysis`, `poison`, `disease`, or `energy_drain` effect uses the first ability with that tag that
    isn't `manual` and whose `vector` is `"touch"` or absent, and a battle reads no other ability with those tags.
    The check covers each ability that a hit can use, so it skips one that's `manual` or has another vector. Any
    key the list leaves out, and every key of a tag the list leaves out, can have any value.
    """

    @model_validator(mode="after")
    def _params_can_play(self) -> MonsterAbility:
        check = _PLAY_PARAM_CHECKS.get(self.tag)
        if check is None:
            return self
        if self.tag in _HIT_EFFECT_TAGS and not _applies_on_hit(self):
            # A battle reads a hit effect's params only from an ability that `_hit_effect_ability` selects.
            return self
        if self.tag in ("surprise", "attack_penalty", "initiative", "curse") and self.manual:
            # A battle reads a surprise's gaze, an attack penalty, an initiative's place, and a curse only from an
            # ability that isn't manual.
            return self
        # Every error becomes a ValueError, so constructing the ability always raises pydantic's ValidationError.
        try:
            check(self.params)
        except ValidationError as error:
            raise ValueError(f"the {self.tag} params can't be played: {error.errors()[0]['msg']}") from None
        except (ContentValidationError, TypeError, ValueError) as error:
            raise ValueError(f"the {self.tag} params can't be played: {error}") from None
        return self


def _applies_on_hit(ability: MonsterAbility) -> bool:
    """Return whether a hit applies the ability's effect: it isn't manual, and its vector is touch or absent."""
    return not ability.manual and ability.params.get("vector", "touch") == "touch"


def _hit_effect_ability(template: MonsterTemplate, tag: str) -> MonsterAbility | None:
    """Return the ability whose params a hit with the effect `tag` uses, or None when a hit doesn't apply it.

    It's the first ability with the tag that `_applies_on_hit` accepts. A battle reads a hit's paralysis, poison,
    disease, petrification, blindness, and energy drain through it, as
    [`resolve_energy_drain`][osrlib.core.combat.resolve_energy_drain] does, and the
    [`MonsterAbility`][osrlib.core.monsters.MonsterAbility] check covers exactly the abilities it can return.
    """
    return next((ability for ability in template.abilities if ability.tag == tag and _applies_on_hit(ability)), None)


def _missile_supply(template: MonsterTemplate) -> MissileSupply | None:
    """Return the supply of the template's one attack that has one, or None when no attack has a supply."""
    return next(
        (attack.supply for routine in template.attacks for attack in routine.attacks if attack.supply is not None),
        None,
    )


def _missiles_left(monster: MonsterInstance, day: int) -> int | None:
    """Return how many missiles the monster has on the clock's `day`, or None when its template has no supply.

    Every day after `missiles_day` gives back the supply's `regrows_per_day`, up to what was spent. It reads state
    and changes nothing.
    """
    supply = _missile_supply(monster.template)
    if supply is None:
        return None
    regrown = supply.regrows_per_day * max(0, day - monster.missiles_day)
    return supply.total - max(0, monster.missiles_spent - regrown)


def _spend_missile(monster: MonsterInstance, day: int) -> None:
    """Spend one of the monster's missiles on the clock's `day`, counting what has regrown since `missiles_day` first.

    Raises:
        ValueError: If the template has no supply, or the monster has none left on `day`.
    """
    left = _missiles_left(monster, day)
    if left is None or left < 1:
        raise ValueError(f"{monster.id} has no missile to spend")
    supply = _missile_supply(monster.template)
    assert supply is not None
    monster.missiles_spent = supply.total - left + 1
    monster.missiles_day = max(day, monster.missiles_day)


def _settle_breath(monster: MonsterInstance, day: int) -> None:
    """Start the monster's count of breaths again when the clock's `day` is later than the day it counted them on.

    A monster with no breaths counted changes nothing. One with breaths counted and no `breath_day`, from a save
    made before the field, takes `day` as the day it counted them on.
    """
    if monster.breath_uses_today == 0:
        return
    if monster.breath_day is None:
        monster.breath_day = day
    elif day > monster.breath_day:
        monster.breath_uses_today = 0
        monster.breath_day = day


def _breath_damage_rolls(params: Mapping[str, Any]) -> bool:
    """Return whether a `breath_weapon` ability's params give a breath that `resolve_breath` can resolve.

    A breath whose `outcome` is `"death"` rolls no damage. Any other breath needs a `damage` that is `"current_hp"`
    or a dice expression. [`MonsterAbility`][osrlib.core.monsters.MonsterAbility] asks this when an ability is built,
    and [`resolve_breath`][osrlib.core.combat.resolve_breath] asks it of its argument before it counts the use.
    """
    if params.get("outcome") == "death":
        return True
    damage = params.get("damage")
    if damage == "current_hp":
        return True
    try:
        parse(str(damage))
    except ContentValidationError:
        return False
    return True


def _area_extent_feet(shape: str | None, dimensions: Mapping[str, Any]) -> int:
    """Return an area's extent in feet from its shape: a sphere's diameter, a cube's side, or a length or diameter.

    A battle reads a breath's footprint and a spell's area through this, and a cone's span is this length less the
    gap the cone crosses first.
    """
    if shape == "sphere":
        return 2 * _whole_number_param(dimensions, "radius_feet")
    if shape == "cube":
        return _whole_number_param(dimensions, "side_feet")
    if shape == "cone":
        return _whole_number_param(dimensions, "length_feet")
    for key in ("length_feet", "side_feet"):
        if key in dimensions:
            return _whole_number_param(dimensions, key)
    return _whole_number_param(dimensions, "diameter_feet")


def _check_breath_weapon(params: Mapping[str, Any]) -> None:
    if not _breath_damage_rolls(params):
        raise ValueError(
            f"the damage param {params.get('damage')!r} has to be 'current_hp' or a dice expression, or the outcome "
            "'death'"
        )
    _optional_whole_number_param(params, "per_round_chance_in_six")
    _optional_whole_number_param(params, "uses_per_day")
    _optional_whole_number_param(params, "length_feet")
    _optional_whole_number_param(params, "range_feet")
    if str(params.get("targeting")) != "single":
        shape = str(params.get("shape", "cone"))
        if _area_extent_feet(shape, params) < 1:
            raise ValueError(
                f"the {shape} area covers nobody: it needs {_AREA_SIZE_KEYS.get(shape, _OTHER_AREA_SIZE)} of 1 or more"
            )


_AREA_SIZE_KEYS = {"sphere": "a radius_feet", "cube": "a side_feet", "cone": "a length_feet"}
"""The param that sizes each shape's area, as `_area_extent_feet` reads it."""

_OTHER_AREA_SIZE = "a length_feet, a side_feet, or a diameter_feet"
"""What sizes any other shape's area, such as a line's or a cloud's, read in that order."""


def _energy_drain_terms(params: Mapping[str, Any]) -> tuple[int, str]:
    """Return an `energy_drain` ability's levels and XP policy, the terms `resolve_energy_drain` drains by.

    Raises:
        ValueError: If `levels` isn't a whole number of at least 1, or `xp_policy` isn't `"halfway"` or
            `"level_minimum"`.
    """
    levels = _whole_number_param(params, "levels", 1)
    if levels < 1:
        raise ValueError(f"the levels param has to be at least 1, got {levels}")
    xp_policy = str(params.get("xp_policy", "level_minimum"))
    if xp_policy not in ("halfway", "level_minimum"):
        raise ValueError(f"the xp_policy param has to be 'halfway' or 'level_minimum', got {xp_policy!r}")
    return levels, xp_policy


def _paralysis_definition(params: Mapping[str, Any]) -> EffectDefinition:
    """Return the effect a failed save against a `paralysis` ability's hit attaches: its `duration` in its `unit`."""
    return EffectDefinition(
        kind="paralysis",
        condition=Condition.PARALYSED,
        duration_unit=TimeUnit(str(params.get("unit", "turn"))),
        duration_dice=str(params.get("duration", "2d4")),
    )


def _spares_elves(params: Mapping[str, Any]) -> bool:
    """Return whether a `paralysis` ability's `unaffected` list, or its one string, includes `elf`.

    Raises:
        ValueError: If `unaffected` is a number or a boolean.
    """
    unaffected = params.get("unaffected", ())
    if not isinstance(unaffected, str | tuple | list):
        raise ValueError(f"the unaffected param has to be a list or a string, got {unaffected!r}")
    return "elf" in unaffected


def _check_paralysis(params: Mapping[str, Any]) -> None:
    _paralysis_definition(params)
    _spares_elves(params)
    _flag_param(params, "attacks_others")


def _attack_penalty_bonus(params: Mapping[str, Any]) -> int:
    """Return an `attack_penalty` ability's `attack_bonus`, the amount added to the monster's attack rolls.

    Raises:
        ValueError: If the param isn't a whole number from -20 to 20.
    """
    bonus = _whole_number_param(params, "attack_bonus")
    if not -20 <= bonus <= 20:
        raise ValueError(f"the attack_bonus param has to be from -20 to 20, got {bonus}")
    return bonus


_SAVE_CATEGORY_NAMES = frozenset({"death", "wands", "paralysis", "breath", "spells"})
"""The values of [`SaveCategory`][osrlib.core.combat.SaveCategory], which this module can't import."""


def _curse_terms(params: Mapping[str, Any]) -> tuple[int, str]:
    """Return a `curse` ability's number of casters and the save category its target rolls, from its params.

    `casters` is how many of the monsters curse together, from 1 to 100, and `save` is a save category's name. The
    sprite's are 5 and `"spells"`, from its page: "Five sprites can collectively curse a target (no attack roll;
    save versus spells)".

    Raises:
        ValueError: If `casters` is missing, isn't a whole number, or is outside 1 to 100, or `save` isn't a save
            category.
    """
    if "casters" not in params:
        raise ValueError("a curse needs a casters param")
    casters = _whole_number_param(params, "casters")
    if not 1 <= casters <= 100:
        raise ValueError(f"the casters param has to be from 1 to 100, got {casters}")
    save = params.get("save")
    if save not in _SAVE_CATEGORY_NAMES:
        raise ValueError(f"the save param has to be a save category, got {save!r}")
    return casters, str(save)


def _check_attack_penalty(params: Mapping[str, Any]) -> None:
    _attack_penalty_bonus(params)


def _check_surprise(params: Mapping[str, Any]) -> None:
    _flag_param(params, "meets_gaze")


def _initiative_place(params: Mapping[str, Any], key: str) -> Literal["first", "last"] | None:
    """Return an `initiative` param that fixes a place in the round's order, `"first"` or `"last"`, or None.

    Raises:
        ValueError: If the param is anything else.
    """
    value = params.get(key)
    if value is None:
        return None
    if value == "first" or value == "last":
        return value
    raise ValueError(f"the {key} param has to be 'first' or 'last', got {value!r}")


def _initiative_terms(params: Mapping[str, Any], attack_rounds: int) -> tuple[Literal["first", "last"] | None, int]:
    """Return a monster's fixed place in a round's order, or None, and its modifier to an individual roll.

    The `initiative` ability's params give them. `place` fixes the place in every round, as the zombie's "Always
    lose (no roll)." does, and `modifier` is the modifier in every round, as the wood golem's "-1 penalty due to stiff
    movement." is. `first_attack_place` fixes the place in every round until the group has attacked, and
    `second_attack_modifier` adds to the modifier in the round after the first round in which it attacked. That's
    osrlib's reading of the giant shrew's "Always win initiative in the round of their first attack. +1 to
    initiative in the round of their second attack.", because initiative comes before a round's attacks.
    `attack_rounds` is the number of earlier rounds in which the group attacked: 0 until it has attacked, and 1 in
    the round after its first attacking round.
    """
    place = _initiative_place(params, "place")
    first_attack = _initiative_place(params, "first_attack_place")
    modifier = _whole_number_param(params, "modifier", 0)
    second_attack = _whole_number_param(params, "second_attack_modifier", 0)
    if attack_rounds == 0 and first_attack is not None:
        place = first_attack
    if attack_rounds == 1:
        modifier += second_attack
    return place, modifier


def _check_initiative(params: Mapping[str, Any]) -> None:
    for attack_rounds in (0, 1):
        _initiative_terms(params, attack_rounds)


def _poison_onset(params: Mapping[str, Any]) -> EffectDefinition | None:
    """Return the effect that kills when a poison's onset runs out, or None for a poison that kills at once.

    The effect's kind is `poison`, so the ledger reports the death it causes with
    [`DeathEvent.poison`][osrlib.core.events.DeathEvent.poison] set, and the session records a poison death.
    """
    unit = params.get("onset_unit")
    if unit is None:
        return None
    dice = params.get("onset_dice")
    return EffectDefinition(
        kind="poison",
        condition=Condition.POISONED,
        duration_unit=TimeUnit(str(unit)),
        duration_amount=_optional_whole_number_param(params, "onset_amount"),
        duration_dice=str(dice) if dice is not None else None,
        expiry="death",
    )


def _check_poison(params: Mapping[str, Any]) -> None:
    _whole_number_param(params, "save_modifier")
    _poison_onset(params)


def _disease_definition(params: Mapping[str, Any]) -> EffectDefinition:
    """Return the effect a `disease` ability's hit attaches: the disease named by its `kind`, until magic cures it."""
    return EffectDefinition(
        kind=str(params.get("kind", "disease")), condition=Condition.DISEASED, permanent=True, stacking="ignore"
    )


def _regeneration_blocked_by(params: Mapping[str, Any]) -> tuple[str, ...]:
    """Return the elements whose damage a regeneration can't heal, from its `blocked_by` param.

    A string is one element, so `"fire"` blocks fire.

    Raises:
        ValueError: If `blocked_by` is a number or a boolean.
    """
    value = params.get("blocked_by", ())
    if isinstance(value, str):
        return (value,)
    if not isinstance(value, tuple | list):
        raise ValueError(f"the blocked_by param has to be a list or a string, got {value!r}")
    return tuple(str(element) for element in value)


def _check_regeneration(params: Mapping[str, Any]) -> None:
    regeneration_definition(params)
    _regeneration_blocked_by(params)


_PLAY_PARAM_CHECKS: dict[str, Callable[[Mapping[str, Any]], object]] = {
    "attack_penalty": _check_attack_penalty,
    "breath_weapon": _check_breath_weapon,
    "curse": _curse_terms,
    "disease": _disease_definition,
    "energy_drain": _energy_drain_terms,
    "initiative": _check_initiative,
    "paralysis": _check_paralysis,
    "poison": _check_poison,
    "regeneration": _check_regeneration,
    "surprise": _check_surprise,
}
"""The check of each tag whose params play reads and converts, keyed by tag.

Each check calls the functions the readers call, so it accepts what play accepts. A tag that isn't here has no
params that play converts, so any params load.
"""

_HIT_EFFECT_TAGS = frozenset({"disease", "energy_drain", "paralysis", "poison"})
"""The checked tags that a battle reads only from an ability that isn't manual and has the touch vector."""


class AcAlternate(_Model):
    """An armour class a monster has only in particular circumstances.

    Read them from
    [`MonsterTemplate.ac_alternates`][osrlib.core.monsters.MonsterTemplate.ac_alternates]. The SRD
    prints more than one armour class for a creature that changes shape, or for a band whose members
    wear different armour. The template's `ac` is the usual value, and these are the others.
    Deciding when one applies is the referee's call, and osrlib never switches to one. Frozen.
    """

    model_config = ConfigDict(frozen=True)

    ac: int
    """The armour class in the descending presentation, where lower is better."""

    ac_ascending: int
    """The same armour class in the ascending presentation, where higher is better. It is 19 minus `ac`."""

    condition: str = ""
    """When this value applies, in the SRD's words, like `"in human form"`.

    Empty when the SRD prints the alternative without a condition, as it does for a band whose
    members wear different armour.
    """

    @model_validator(mode="after")
    def _presentations_agree(self) -> AcAlternate:
        problem = _armour_class_disagreement(self.ac, self.ac_ascending)
        if problem:
            raise ValueError(problem)
        return self


class MonsterTemplate(_Model):
    """A monster's stat block: everything true of every creature of that kind.

    Get one from [`load_monsters`][osrlib.data.load_monsters]`().get(monster_id)`.
    [The monster id index](https://mmacy.github.io/osrlib-python/reference/content-ids/monsters/) lists the ids. Then
    call [`spawn_monster`][osrlib.core.monsters.spawn_monster] to put a creature into play.
    To write a monster of your own, construct one, and pass it to `spawn_monster` the same way.

    A template is frozen, and play never changes it. Every creature of its kind shares it. The hit
    points one creature has left, the wounds it has taken, and the conditions on it are on the
    [`MonsterInstance`][osrlib.core.monsters.MonsterInstance] spawned from it, so a wounded troll
    doesn't weaken every other troll in the dungeon.

    Constructing one raises `pydantic.ValidationError` when `attack_roll_required` is True and
    either armour class is `None`, or when it is False and either armour class is set. It raises it too
    when `ac` and `ac_ascending` don't add up to 19, or when `attack_bonus` isn't 19 minus `thac0`,
    because each pair states one value in two presentations. The error message identifies the monster
    and both values.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    """The monster id, like `"troll"`.

    Pass it to [`MonsterCatalog.get`][osrlib.core.monsters.MonsterCatalog.get] to look the template up. A monster you
    bundle in an adventure can't have an id that starts with `npc:`, which names an NPC adventurer in a session
    (see [`validate_adventure`][osrlib.crawl.adventure.validate_adventure]).
    """

    name: str
    """The creature's name as the SRD prints it, like `"Centipede, Giant"` or `"Veteran (2)"`.

    Many of the SRD's names are written for a rulebook's index. To name the creature to the players, use
    `display_name`.
    """

    display_name: str = Field(default="", validate_default=True)
    """What to call one of these creatures in a sentence, like `"giant centipede"`.

    It's lowercase unless a word is a proper noun, so capitalize the first letter where it starts a line. It
    leaves out what the players can't see. `"Veteran (2)"`, a 2nd-level veteran, is `"veteran"`, and
    `"Hellhound (5)"`, a hellhound with 5 Hit Dice, is `"hellhound"`. The session gives a group of these
    creatures this name as its [`label`][osrlib.crawl.encounter.EncounterGroup.label].

    A template you write that leaves it out gets its `name`. When `name` is empty or only spaces too, it gets the
    words of its `id`, so `cave_goblin` is called `"cave goblin"`.
    """

    display_name_plural: str = Field(default="", validate_default=True)
    """What to call two or more of these creatures, like `"giant centipedes"` or `"wolves"`.

    A template you write that leaves it out gets `display_name` with the regular English ending: `s`, or `es`
    after `s`, `x`, `z`, `ch`, or `sh`, or `ies` in place of a `y` that follows a consonant. Set it yourself
    when the plural is irregular.
    """

    family_id: str = Field(default="", validate_default=True)
    """The id this template shares with the other forms of the same creature, like `"hellhound"`.

    The SRD gives some creatures several stat blocks, and each one is a template. A veteran of each level is a
    template, `veteran_1` to `veteran_3`, and the family of all three is `"veteran"`. The players see a
    veteran and can't see its level, so the player view reports a group's family and not its template, in
    [`EncounterGroupView.family_id`][osrlib.crawl.views.EncounterGroupView.family_id]. Pass a family id to
    [`MonsterCatalog.family`][osrlib.core.monsters.MonsterCatalog.family] to get every form.

    A creature with one form is a family of one, and its family id is its `id`. A template you write that
    leaves this out gets its `id` too. The player view shows the family id to the players, so a template
    that disguises one creature as another, like a doppelganger the players see as a goblin, sets this to
    the family the players should see, `"goblin"`. The players also see the template's `display_name`
    and its `categories`, so a disguise written that way shows the creature's own categories. To disguise a creature
    as another, set `appears_as` instead.
    """

    appears_as: str | None = None
    """The id of the template that the players see this creature as, or `None` for a creature that isn't disguised.

    Set it on a template you write to disguise one creature as another, such as a doppelganger the players see as a
    goblin: `"goblin"`. While the disguise holds, everything the player view and the players' copy of an event show
    of the creature is what they'd show for a creature of that template: its group's
    [`label`][osrlib.crawl.encounter.EncounterGroup.label], the
    [`family_id`][osrlib.crawl.views.EncounterGroupView.family_id] and
    [`categories`][osrlib.crawl.views.EncounterGroupView.categories] of its group, and the `family_id` of the events
    that report its group. The rules still act on this template: its Hit Dice, its attacks, its saving throws, and
    its own `categories`, which spells, turning, and wards read, and how it behaves, such as `always_attacks`. So what
    the players see happen, such as a *sleep* that doesn't take, a bite where a goblin would swing a weapon, or a
    zombie that attacks on sight where goblins would roll a reaction, can still give the creature away, as it can at
    a table.

    The disguise ends when the creature dies, because the OSE SRD's Doppelgänger page says "Reversion: If killed,
    reverts to its original form." Death is the only end the session applies. From the creature's death on, the
    players see this template's own names, family, and categories, and a
    [`MonsterRevealedEvent`][osrlib.crawl.events.MonsterRevealedEvent] reports it at the moment it dies.

    The id names a template of the session's catalog, built in or bundled in
    [`Adventure.monsters`][osrlib.crawl.adventure.Adventure.monsters]. An adventure whose template names an id that
    isn't in the catalog, its own id, or a template that is disguised itself is refused when it loads. A template
    left at `None` behaves as before, so a disguise written with `display_name` and `family_id` alone still loads
    and shows what it showed.
    """

    page: str
    """The file name of the SRD page this template was compiled from, like `"Hydra.md"`.

    Templates with the same page describe related creatures, like the sizes of hydra or the colours of
    dragon. The sizes of hydra are forms of one creature and the colours of dragon aren't, so to find the
    forms of one creature, use `family_id`.
    """

    intro: str = ""
    """The description of the creature, for the referee. On a built-in template, it's the OSE SRD's.

    On a template you write, a session never shows it to the players, so it can say what the creature really is and
    what it wants. To describe the creature to the players, set `player_intro`.

    On a built-in template with no `player_intro`, the players are shown this text when they meet the creature,
    because the SRD's description says what they see.
    """

    player_intro: str = ""
    """What the players are told they see when they meet the creature, or the empty string, the default, for a
    template with no text for the players.

    On a template you bundle in [`Adventure.monsters`][osrlib.crawl.adventure.Adventure.monsters], this is the only
    description the players are shown. If you leave it empty, they're shown none. Write what a character would see,
    such as `"A stooped clerk with ink on both cuffs."`, and keep the creature's secrets in `intro`.

    Among the built-in templates, every creature with the `"person"` category sets it, and so does each creature whose
    SRD description reads as rules text, such as the shadow's "incorporeal (but not undead)". The SRD calls bandits
    "NPC thieves who live by robbery", for example, and this text says what they look like. The wording is osrlib's,
    not the SRD's. For every other built-in template, the players are shown `intro`.

    A session gives the players the text in
    [`EncounterStartedEvent.group_intros`][osrlib.crawl.events.EncounterStartedEvent.group_intros],
    [`EncounterGroupJoinedEvent.intro`][osrlib.crawl.events.EncounterGroupJoinedEvent.intro], and
    [`EncounterGroupView.intro`][osrlib.crawl.views.EncounterGroupView.intro]. For a creature disguised with
    `appears_as`, they get the text of the template it appears as. A group whose label isn't one of the creature's
    names has no text, as `EncounterGroupView.intro` explains.

    If you copy a built-in template and give the copy another `display_name`, write a `player_intro` for the copy too.
    The text you copied describes the built-in creature, so the players are shown it only under that creature's name.

    A template that leaves it empty serializes without the field, as osrlib 2.35.0 and earlier wrote it.
    """

    ac: int | None = None
    """Armour class in the descending presentation, where lower is better.

    `None` for a creature that every attack hits without a roll, when `attack_roll_required` is False.
    """

    ac_ascending: int | None = None
    """The same armour class in the ascending presentation, where higher is better. `None` when `ac` is.

    It is 19 minus `ac`, so `ac` 9 is `ac_ascending` 10, as the SRD prints `AC 9 [10]`.
    """

    ac_alternates: tuple[AcAlternate, ...] = ()
    """Armour classes that apply only in particular circumstances. See
    [`AcAlternate`][osrlib.core.monsters.AcAlternate].
    """

    attack_roll_required: bool = True
    """False for a creature that every attack hits without a roll, like a green slime. Both armour class fields are
    `None` then.
    """

    hit_dice: MonsterHitDice
    """The dice its hit points are rolled on. See [`MonsterHitDice`][osrlib.core.monsters.MonsterHitDice]."""

    attacks: tuple[AttackRoutine, ...] = ()
    """The sets of attacks it can make, one set per round.
    See [`AttackRoutine`][osrlib.core.monsters.AttackRoutine]."""

    thac0: int = Field(ge=2, le=20)
    """Its THAC0 ("to hit armour class 0"): the d20 roll it needs to hit armour class 0 under descending armour class.

    To read the value for a creature that has been drained of Hit Dice, use
    [`MonsterInstance.thac0`][osrlib.core.monsters.MonsterInstance.thac0].
    """

    attack_bonus: int = Field(ge=-1)
    """The bonus it adds to a d20 attack roll under ascending armour class. It is the same attack skill as `thac0`.

    It is 19 minus `thac0`, so `thac0` 19 is an `attack_bonus` of 0. Combat rolls against `thac0`, and this is
    the number to show players who use ascending armour class.
    """

    movement: tuple[MovementMode, ...] = Field(min_length=1)
    """How it gets around and how fast, ordinary movement first. See
    [`MovementMode`][osrlib.core.monsters.MovementMode].
    """

    saves: MonsterSaves
    """Its saving throws. See [`MonsterSaves`][osrlib.core.monsters.MonsterSaves]."""

    morale: int | None = Field(default=None, ge=2, le=12)
    """How willing it is to keep fighting, from 2 to 12. A morale check is a 2d6 roll, and the creature holds on a
    result at or under the score. Pass it to [`check_morale`][osrlib.core.combat.check_morale]. `None` when the stat
    block prints no morale score.
    """

    morale_alternates: tuple[MoraleAlternate, ...] = ()
    """Morale scores that apply only in particular circumstances. See
    [`MoraleAlternate`][osrlib.core.monsters.MoraleAlternate].
    """

    alignment: AlignmentSpec
    """Which alignments it may have. See [`AlignmentSpec`][osrlib.core.monsters.AlignmentSpec]."""

    xp: int = Field(ge=0)
    """The experience for defeating one, as the SRD prints it."""

    xp_notes: tuple[XpNote, ...] = ()
    """What a leader or other special member of a group is worth instead of `xp`. See
    [`XpNote`][osrlib.core.monsters.XpNote].
    """

    number_appearing: NumberAppearing
    """How many appear, which depends on where they are met. See
    [`NumberAppearing`][osrlib.core.monsters.NumberAppearing].
    """

    treasure: TreasureRef = TreasureRef()
    """What treasure they have. See [`TreasureRef`][osrlib.core.monsters.TreasureRef]."""

    abilities: tuple[MonsterAbility, ...] = ()
    """What it can do beyond its attacks. See [`MonsterAbility`][osrlib.core.monsters.MonsterAbility]."""

    defenses: Defenses = Defenses()
    """What it resists, in the form the damage rules check. See [`Defenses`][osrlib.core.monsters.Defenses]."""

    categories: tuple[str, ...] = ()
    """What kind of creature it is, as tags like `"undead"`, `"person"`, and `"enchanted"`.

    Spells and turning check these. *Hold person* affects a monster only when it has `"person"`, and
    turning affects only `"undead"`.

    The player view shows them to the players, in
    [`EncounterGroupView.categories`][osrlib.crawl.views.EncounterGroupView.categories], unless the creature is
    disguised with `appears_as`. Then the players see the categories of the template it appears as, and the rules
    still read these.
    """

    intelligent: bool | None = None
    """Whether the creature is intelligent, as its SRD page states, or `None` when the page doesn't say.

    The session reads it when monsters pursue a fleeing party. Intelligent pursuers may stop for dropped
    treasure, and unintelligent ones for dropped food. For a template that leaves it `None`, the session
    judges the monster by its treasure type instead: a monster whose `treasure` lists letters counts as
    intelligent, and any other monster counts as unintelligent.

    The built-in templates set it only where the SRD page says so in its prose, such as the invisible stalker's
    "Highly intelligent" (`True`) or the basilisk's "Unintelligent" (`False`). A page that calls its creature
    semi-intelligent or of low intelligence leaves it `None`. Set it on a template you write to say which
    bait tempts the creature.
    """

    always_attacks: bool = False
    """Whether the creature attacks whenever it meets the party, as its SRD page states.

    The session reads it where it would otherwise roll a reaction. An encounter whose monsters all always attack
    rolls no reaction and takes the stance `attacks`, so the battle opens at once, with the usual free round for a
    side that surprised the other. A keyed encounter's own `stance` wins over it. The built-in templates set it
    where the SRD page says the creature attacks on sight with no condition a party can change: the zombie's
    "Guardians: Always attack on sight." and the minotaur's "Attack same size or smaller creatures on sight.",
    since every party member is a minotaur's size or smaller, which is osrlib's reading. A page that says
    "normally", "usually", or "almost always", that names one foe, or whose condition the party controls, such as
    the giant crab's "Attack any moving creature", leaves it `False`. Set it on a template you write for a creature
    that can't be reasoned with. The players see the stance and the battle, and nothing else.
    """

    large: bool = False
    """Whether the creature is larger than human-sized, as its SRD page describes it.

    The OSE SRD's Halfling page says "halflings gain a +2 bonus to Armour Class when attacked by large opponents
    (greater than human-sized)". A battle in a [`GameSession`][osrlib.crawl.session.GameSession] reads this field
    for each attack a monster makes and sets
    [`AttackContext.attacker_large`][osrlib.core.combat.AttackContext.attacker_large] from it, so a halfling's
    defensive bonus applies against a large monster.

    The SRD stat blocks have no size row, so the built-in templates set it by osrlib's reading of each page: where the
    page's description uses a size word for the creature (large, huge, massive, gigantic, gargantuan, or the
    tyrannosaurus's "Great"), states a height, length, or wingspan greater than 6', such as the ogre's "8–10’ tall"
    or the dragons' "gigantic, carnivorous, winged reptiles", or gives the creature Trample, whose "+4 to-hit
    human-sized or smaller creatures" is the Halfling page's measure. "Giant" alone doesn't count, because the
    SRD uses it for creatures bigger than their ordinary kind, such as the 3' giant ferret, but the lesser efreeti's
    "giant men" does. A page that says none of these leaves it `False`. Set it on a template you write for a creature
    larger than a human. The player view doesn't show it.
    """

    overrides_applied: tuple[str, ...] = ()
    """The field paths, like `"categories"`, that a correction changed when this template was compiled from the SRD.

    Empty when the SRD page compiled without corrections. Read it when you check osrlib's data
    against the SRD. osrlib doesn't read it during play.
    """

    @model_serializer(mode="wrap")
    def _omit_unset_player_intro(self, handler: SerializerFunctionWrapHandler):
        # A template with no text for the players serializes as it did before the field existed, so an adventure or a
        # save that bundles one doesn't change. The method has no return annotation on purpose: pydantic would build
        # the serialization JSON schema from it, and with none it keeps the schema the fields give.
        dumped = handler(self)
        if not self.player_intro:
            dumped.pop("player_intro", None)
        return dumped

    @field_validator("display_name")
    @classmethod
    def _display_name_defaults_to_name(cls, value: str, info: ValidationInfo) -> str:
        if value:
            return value
        name = info.data.get("name", "")
        return name if name.strip() else _id_words(info.data.get("id", ""))

    @field_validator("display_name_plural")
    @classmethod
    def _plural_defaults_to_regular_ending(cls, value: str, info: ValidationInfo) -> str:
        # osrlib 2.11.0 wrote "s", the plural of an empty name, for a template with no name.
        if value and not (value == "s" and not info.data.get("name", "").strip()):
            return value
        return _regular_plural(info.data.get("display_name", ""))

    @field_validator("family_id")
    @classmethod
    def _family_defaults_to_id(cls, value: str, info: ValidationInfo) -> str:
        return value or info.data.get("id", "")

    @model_validator(mode="after")
    def _one_missile_supply_at_most(self) -> MonsterTemplate:
        supplied = [attack.name for routine in self.attacks for attack in routine.attacks if attack.supply is not None]
        if len(supplied) > 1:
            raise ValueError(f"{self.id} gives a supply of missiles to more than one attack: {supplied}")
        return self

    @model_validator(mode="after")
    def _ac_present_when_rolled_against(self) -> MonsterTemplate:
        has_ac = self.ac is not None and self.ac_ascending is not None
        if self.attack_roll_required and not has_ac:
            raise ValueError(f"{self.id} requires attack rolls but has no armour class")
        if not self.attack_roll_required and (self.ac is not None or self.ac_ascending is not None):
            raise ValueError(f"{self.id} needs no hit roll and must not carry an armour class")
        return self

    @model_validator(mode="after")
    def _presentations_agree(self) -> MonsterTemplate:
        problems = [
            problem
            for problem in (
                _armour_class_disagreement(self.ac, self.ac_ascending),
                _attack_bonus_disagreement(self.thac0, self.attack_bonus),
            )
            if problem
        ]
        if problems:
            raise ValueError(f"{self.id}: {'; '.join(problems)}")
        return self

    def ability(self, tag: str) -> MonsterAbility | None:
        """Return this monster's ability with `tag`, or `None` when it has none.

        Use it to find out whether a creature has a power and to read the numbers behind it in one
        step: the troll's regeneration rate, the number of levels a wight's touch drains, the
        `shape` and `element` of a dragon's breath.

        Args:
            tag: The ability tag to look for, like `"regeneration"` or `"energy_drain"`.

        Returns:
            The first ability in `abilities` with that tag, or `None`. Read its `params` for the
            numbers.

        Examples:
            ```python
            from osrlib.data import load_monsters

            wight = load_monsters().get("wight")
            drain = wight.ability("energy_drain")
            print(drain.params["levels"], drain.params["xp_policy"])
            # 1 halfway
            print(wight.ability("breath_weapon"))
            # None
            ```
        """
        for ability in self.abilities:
            if ability.tag == tag:
                return ability
        return None


class MonsterCatalog(_Model):
    """A set of monster templates with lookup by id.

    [`load_monsters`][osrlib.data.load_monsters] returns the built-in catalog. It validates the data
    on the first call and returns the same object on every later call. Look a monster up by id with
    [`get`][osrlib.core.monsters.MonsterCatalog.get], or iterate `monsters` to filter by Hit Dice,
    category, or anything else you need for an encounter table.

    Constructing one raises `pydantic.ValidationError` when two templates have the same id. Frozen.
    """

    model_config = ConfigDict(frozen=True)

    monsters: tuple[MonsterTemplate, ...]
    """The templates, each with a different id. The built-in catalog is in id order."""

    @model_validator(mode="after")
    def _ids_must_be_unique(self) -> MonsterCatalog:
        ids = [template.id for template in self.monsters]
        if len(set(ids)) != len(ids):
            raise ValueError("monster ids must be unique")
        return self

    def get(self, monster_id: str) -> MonsterTemplate:
        """Return the monster with `monster_id`.

        Args:
            monster_id: The id to look up, like `"troll"` or `"red_dragon"`. Each template's `id` in
                `monsters` is one, and [the monster id
                index](https://mmacy.github.io/osrlib-python/reference/content-ids/monsters/) lists the built-in ids.

        Returns:
            The monster template. Spawn a creature from it with
            [`spawn_monster`][osrlib.core.monsters.spawn_monster].

        Raises:
            ValueError: If no monster has that id. The message includes the id you passed. Check
                the spelling against the monster id index.

        Examples:
            ```python
            from osrlib.data import load_monsters

            catalog = load_monsters()
            troll = catalog.get("troll")
            print(troll.name, troll.hit_dice.count, troll.xp)
            # Troll 6 650
            centipede = catalog.get("centipede_giant")
            print(f"{centipede.name} / {centipede.display_name}")
            # Centipede, Giant / giant centipede
            ```
        """
        for template in self.monsters:
            if template.id == monster_id:
                return template
        raise ValueError(f"unknown monster id {monster_id!r}")

    def family(self, family_id: str) -> tuple[MonsterTemplate, ...]:
        """Return every form of one creature: the templates whose `family_id` is `family_id`.

        Use it when you know what kind of creature a group is and not which form, as a client does that
        reads [`EncounterGroupView.family_id`][osrlib.crawl.views.EncounterGroupView.family_id]. For
        example, read the forms' Hit Dice to tell the players how dangerous a hellhound can be.

        Args:
            family_id: A template's [`family_id`][osrlib.core.monsters.MonsterTemplate.family_id], like
                `"hellhound"` or `"goblin"`.

        Returns:
            The templates of that family, in the order of `monsters`. A creature with one form gives a
            tuple of one template.

        Raises:
            ValueError: If no template has that family id. The message includes the id you passed.

        Examples:
            ```python
            from osrlib.data import load_monsters

            catalog = load_monsters()
            hellhounds = catalog.family("hellhound")
            print([template.id for template in hellhounds])
            # ['hellhound_3', 'hellhound_4', 'hellhound_5', 'hellhound_6', 'hellhound_7']
            print(hellhounds[0].display_name, hellhounds[0].display_name_plural)
            # hellhound hellhounds
            print([template.id for template in catalog.family("goblin")])
            # ['goblin']
            ```
        """
        forms = tuple(template for template in self.monsters if template.family_id == family_id)
        if not forms:
            raise ValueError(f"unknown monster family id {family_id!r}")
        return forms


class MonsterInstance(_Model):
    """One creature in play, spawned from a frozen [`MonsterTemplate`][osrlib.core.monsters.MonsterTemplate].

    Get one from [`spawn_monster`][osrlib.core.monsters.spawn_monster]. An instance is what takes
    damage, gains conditions, and dies. The template it came from never changes, and what happens to
    one instance doesn't affect the other creatures spawned from the same template.

    An instance has the same rules attributes as a [`Character`][osrlib.core.character.Character]:
    THAC0, attack bonus, both armour classes, saving throws, conditions, and stat modifiers. The
    functions in [`osrlib.core.combat`][osrlib.core.combat] and
    [`osrlib.core.effects`][osrlib.core.effects] therefore accept either one, through the protocols
    in [`osrlib.core.creature`][osrlib.core.creature].

    The instance doesn't copy what the template defines. Read that through `template`. For the
    values a drain changes, read the instance's properties, like
    [`thac0`][osrlib.core.monsters.MonsterInstance.thac0] and
    [`saves`][osrlib.core.monsters.MonsterInstance.saves], rather than the template's fields.

    An instance isn't frozen. Each assignment to a field is validated. A value that breaks a rule, like
    a negative `current_hp` or a `current_hp` above `max_hp`, raises `pydantic.ValidationError`, and
    every field still has the value it had before the assignment.
    """

    model_config = ConfigDict(validate_assignment=True)

    __setattr__ = _assign_or_restore

    id: str
    """The entity id, usually from [`IdAllocator.allocate`][osrlib.core.monsters.IdAllocator.allocate]. Events refer
    to the creature by it.
    """

    template: MonsterTemplate
    """The stat block this creature was spawned from. Read anything the creature shares with its kind from here."""

    max_hp: int = Field(ge=1)
    """The hit points it was spawned with, 1 or more."""

    current_hp: int = Field(ge=0)
    """The hit points it has left, from 0 up to `max_hp`.

    [`deal_damage`][osrlib.core.combat.deal_damage] stops it at 0 and applies the `dead` condition
    through [`kill`][osrlib.core.effects.kill]. Healing stops it at `max_hp`.
    """

    conditions: tuple[ActiveCondition, ...] = ()
    """The conditions on it. Apply and clear them through [`osrlib.core.effects`][osrlib.core.effects]."""

    stat_modifiers: tuple[ActiveModifier, ...] = ()
    """Timed bonuses and penalties on it, from spells and effects."""

    alignment: Alignment | None = None
    """The alignment this creature has, set when it was spawned.

    `None` when the template offered several alignments with no usual one, and you passed none to
    [`spawn_monster`][osrlib.core.monsters.spawn_monster]. A ward that depends on alignment treats
    such a creature as being of a different alignment, so the ward protects the party.
    """

    nonregen_damage: int = Field(default=0, ge=0)
    """Damage a regenerating creature can never heal, up to `max_hp`.

    Damage of an element in the `blocked_by` param of the template's `regeneration` ability counts
    here, which is fire and acid for a troll. A troll stays dead only once this damage alone reaches
    its maximum hit points.
    """

    last_damaged_round: int | None = None
    """The combat round in which it was last hurt, from which the regeneration delay is counted. `None` before anything
    has hurt it.
    """

    breath_uses_today: int = Field(default=0, ge=0)
    """How many times it has used its breath weapon today.

    [`resolve_breath`][osrlib.core.combat.resolve_breath] adds 1 each time when the breath has a
    daily limit. The limit is the `uses_per_day` param of the template's `breath_weapon` ability,
    which is 3 for a dragon. A breath weapon with no `uses_per_day` has no daily limit. A battle sets it back to 0
    when the monster's group acts on a day after `breath_day`.
    """

    breath_day: int | None = Field(default=None, ge=0)
    """The day of the session's clock, as [`GameClock.days`][osrlib.core.clock.GameClock.days] counts it, on which
    `breath_uses_today` was counted, or `None` when it hasn't breathed since osrlib had the field.

    A battle sets it each time the monster uses a breath weapon with a daily limit. When the monster's group comes
    to act on a later day, the battle sets `breath_uses_today` back to 0, so a dragon breathes three times a day
    rather than three times in all. A monster from a save made before osrlib had the field, with breaths spent,
    counts them as spent on the day the battle first sees it, so it keeps them until the next day starts.
    """

    missiles_spent: int = Field(default=0, ge=0)
    """How many missiles of its template's supply it had spent on `missiles_day`, for a monster whose attack has a
    [`MonsterAttack.supply`][osrlib.core.monsters.MonsterAttack.supply], such as the manticore's tail spikes. 0 for
    every other monster.

    A battle adds 1 for each missile the monster throws or shoots. Each day the session's clock starts after
    `missiles_day` gives back the supply's `regrows_per_day`, so the monster has `total` less what it spent and hasn't
    regrown. A save from before osrlib had the field loads with nothing spent.
    """

    missiles_day: int = Field(default=0, ge=0)
    """The day of the session's clock, as [`GameClock.days`][osrlib.core.clock.GameClock.days] counts it, on which
    `missiles_spent` was last counted. A battle sets it when the monster throws or shoots."""

    drained_hd: int = Field(default=0, ge=0)
    """How many Hit Dice have been drained from it, which [`drain_monster_hd`][osrlib.core.combat.drain_monster_hd]
    adds to. Its THAC0, attack bonus, and saving throws follow the Hit Dice it has left.

    When it's above 0, it's less than the template's Hit Dice count, because a drain that would take the last Hit
    Die kills the creature instead. Setting a value at or above that count raises `pydantic.ValidationError`.
    """

    disguise_ended: bool = False
    """True once the disguise that the template's [`appears_as`][osrlib.core.monsters.MonsterTemplate.appears_as]
    gives the creature has ended, which happens when the creature dies.

    The session sets it at the end of the command in which the creature dies. From then on the players see the
    creature as what it is, even if it's raised again. It's always False for a creature whose template isn't
    disguised."""

    @model_validator(mode="after")
    def _hit_points_within_maximum(self) -> MonsterInstance:
        if self.current_hp > self.max_hp:
            raise ValueError(f"current hp {self.current_hp} exceeds max hp {self.max_hp}")
        supply = _missile_supply(self.template)
        if self.missiles_spent and (supply is None or self.missiles_spent > supply.total):
            raise ValueError(
                f"missiles_spent {self.missiles_spent} is more than the template's supply of "
                f"{supply.total if supply is not None else 0}"
            )
        if self.drained_hd and self.drained_hd >= self.template.hit_dice.count:
            raise ValueError(
                f"drained_hd {self.drained_hd} leaves no Hit Die of the template's {self.template.hit_dice.count}"
            )
        return self

    @property
    def name(self) -> str:
        """The creature's printed name, the template's `name`, like `"Centipede, Giant"`.

        To name the creature to the players in a sentence, use the template's
        [`display_name`][osrlib.core.monsters.MonsterTemplate.display_name].
        """
        return self.template.name

    @property
    def hit_dice_count(self) -> int:
        """How many Hit Dice this creature still has: the template's count less `drained_hd`, never below 0.

        Its THAC0, attack bonus, and saving throws all follow from this rather than from the
        template, so draining a creature weakens it in every way at once.
        """
        return max(0, self.template.hit_dice.count - self.drained_hd)

    @property
    def thac0(self) -> int:
        """The d20 roll this creature needs to hit armour class 0 under descending armour class.

        For a creature that hasn't been drained, it's the template's printed value. That value
        already includes the rule that a creature with a positive Hit Dice modifier attacks as
        though it had one more Hit Die. For a drained creature, the value is looked up again for
        the Hit Dice it has left, with the same rule.
        """
        if self.drained_hd == 0:
            return self.template.thac0
        from osrlib.core.tables import thac0_for_hd

        return thac0_for_hd(self.hit_dice_count, bonus_modifier=self.template.hit_dice.modifier > 0)[0]

    @property
    def attack_bonus(self) -> int:
        """The bonus this creature adds to an attack roll under ascending armour class.

        It is the ascending form of [`thac0`][osrlib.core.monsters.MonsterInstance.thac0], and a
        drain changes it the same way.
        """
        if self.drained_hd == 0:
            return self.template.attack_bonus
        from osrlib.core.tables import thac0_for_hd

        return thac0_for_hd(self.hit_dice_count, bonus_modifier=self.template.hit_dice.modifier > 0)[1]

    @property
    def armour_class(self) -> int | None:
        """The creature's armour class, where lower is better. `None` for a creature no attack roll is made against."""
        return self.template.ac

    @property
    def armour_class_ascending(self) -> int | None:
        """The creature's armour class, where higher is better. `None` for a creature no attack roll is made against."""
        return self.template.ac_ascending

    @property
    def saves(self) -> SavingThrows:
        """The five saving throw targets for this creature.

        For a creature that hasn't been drained, these are the template's printed values. A drained
        creature saves as a monster with the Hit Dice it has left, from the monster saving throw
        table.
        """
        if self.drained_hd == 0:
            return self.template.saves.values
        from osrlib.core.tables import monster_save_band_label
        from osrlib.data import load_combat_tables

        dice = self.template.hit_dice.model_copy(update={"count": self.hit_dice_count})
        return load_combat_tables().save_band(monster_save_band_label(dice)).saves

    @property
    def melee_modifier(self) -> int:
        """Always 0, because monsters have no STR score and the SRD gives them no melee bonus in its place.

        The combat functions read this property on a monster the same way they read it on a
        [`Character`][osrlib.core.character.Character].
        """
        return 0

    @property
    def missile_modifier(self) -> int:
        """Always 0, because monsters have no DEX score and the SRD gives them no missile bonus in its place."""
        return 0

    @property
    def initiative_modifier(self) -> int:
        """Always 0, because a monster has no DEX score to give it one.

        A monster's own modifier, like the wood golem's, is in the params of its `initiative` ability (see
        [`MonsterAbility.tag`][osrlib.core.monsters.MonsterAbility.tag]), and a session's battle reads it from
        there. To give a monster one in your own initiative roll, pass it as `monster_modifier` to
        [`participant_modifier`][osrlib.core.combat.participant_modifier].
        """
        return 0


def spawn_monster(
    template: MonsterTemplate,
    *,
    id: str,
    stream: RngStream,
    alignment: Alignment | None = None,
    hit_points: int | None = None,
) -> MonsterInstance:
    """Put one creature into play: roll its hit points and give it an entity id.

    Call it once for each creature in an encounter. You can spawn from the
    same template as often as you like. Each creature gets separate hit points, wounds, and
    conditions, and what happens to one doesn't affect the template or the other creatures spawned
    from it.

    Pass the creature to the functions in [`osrlib.core.combat`][osrlib.core.combat] to fight it.
    For its treasure, pass the template's `treasure` to
    [`plan_treasure_ref`][osrlib.core.treasure.plan_treasure_ref]. In a game session,
    [`GameSession.spawn`][osrlib.crawl.session.GameSession.spawn] calls this for you with the
    session's allocator and stream.

    Hit points are one roll of each of the template's Hit Dice plus its modifier, and never less
    than 1. A creature whose hit points the SRD fixes, like a normal bat's 1 or a hydra's 8 per
    head, gets that number, and nothing is rolled.

    The creature gets one alignment here, because a ward like *protection from evil* needs one
    alignment to test against. The alignment is the one you pass, or else the template's usual
    alignment, or else the template's only option. When the template offers several alignments
    with no usual one and you pass none, the creature's `alignment` is `None`. Such a ward treats
    it as being of a different alignment, so the ward protects the party.

    Args:
        template: The stat block to spawn from, from
            [`load_monsters`][osrlib.data.load_monsters]`().get(monster_id)`.
            [The monster id index](https://mmacy.github.io/osrlib-python/reference/content-ids/monsters/) lists the ids.
        id: The entity id to give it, usually `allocator.allocate("monster")` from an
            [`IdAllocator`][osrlib.core.monsters.IdAllocator]. Use a different id for each
            creature, because events refer to creatures by id.
        stream: The stream to roll hit points on, conventionally
            `streams.get(`[`MONSTER_SPAWN_STREAM`][osrlib.core.monsters.MONSTER_SPAWN_STREAM]`)`.
            It takes one draw per Hit Die, and none for a creature with fixed hit points.
        alignment: The alignment to give this creature. It must be one of the template's
            `alignment.options`. `None` uses the template's usual or only alignment.
        hit_points: The creature's hit points, instead of a roll, for a creature whose hit points an
            adventure states. Nothing is drawn. `None`, the default, rolls them or takes the template's
            fixed number. The value can be more than the Hit Dice could roll, as a printed adventure's can.

    Returns:
        The creature, at full hit points, with no conditions and no wounds.

    Raises:
        ValueError: If `id` isn't a string, `alignment` is not one of the template's options, or
            `hit_points` isn't an integer or is less than 1. Nothing is rolled before the error. Pass one of
            `template.alignment.options`, or `None`.
            Also if `stream` isn't an `RngStream`.

    Examples:
        ```python
        from osrlib.core.monsters import MONSTER_SPAWN_STREAM, IdAllocator, spawn_monster
        from osrlib.core.rng import RngStreams
        from osrlib.data import load_monsters

        allocator = IdAllocator()
        stream = RngStreams(master_seed=3).get(MONSTER_SPAWN_STREAM)
        template = load_monsters().get("troll")
        first = spawn_monster(template, id=allocator.allocate("monster"), stream=stream)
        second = spawn_monster(template, id=allocator.allocate("monster"), stream=stream)
        print(first.id, first.max_hp, second.id, second.max_hp)
        # monster-0001 42 monster-0002 22

        first.current_hp -= 10
        print(first.current_hp, second.current_hp)
        # 32 22
        ```
    """
    _require_collaborators(stream=stream)
    _require_str("id", id)
    if alignment is not None and alignment not in template.alignment.options:
        raise ValueError(f"{template.id} alignment options are {template.alignment.options}, got {alignment}")
    _require_optional_int("hit_points", hit_points)
    if hit_points is not None and hit_points < 1:
        raise ValueError(f"a creature has at least 1 hit point, got hit_points={hit_points}")
    resolved = alignment or template.alignment.usual
    if resolved is None and len(template.alignment.options) == 1:
        resolved = template.alignment.options[0]
    dice = template.hit_dice
    if hit_points is not None:
        hp = hit_points
    elif dice.fixed_hp is not None:
        hp = dice.fixed_hp
    else:
        rolls = [stream.randbelow(dice.die) + 1 for _ in range(dice.count)]
        hp = max(1, sum(rolls) + dice.modifier)
    return MonsterInstance(id=id, template=template, max_hp=hp, current_hp=hp, alignment=resolved)


class IdAllocator(_Model):
    """Assign unique IDs to creatures, effects, and treasure across the party's adventures.

    Every creature, effect, and valuable in a game needs an id, and an allocator gives it one.
    A [`GameSession`][osrlib.crawl.session.GameSession] has one allocator and uses it everywhere it
    needs an id, so inside a session, pass the session's `allocator` rather than a new one. Outside
    a session, construct one and pass the same one to every call that takes an allocator.

    Ids count up per prefix and never repeat, so a save and its replay refer to the same creature by
    the same id. The counters are a plain field, so you can save and load an allocator with
    `model_dump` and `model_validate`, and it continues the count.

    Examples:
        ```python
        from osrlib.core.monsters import IdAllocator

        allocator = IdAllocator()
        print(allocator.allocate("monster"), allocator.allocate("monster"))
        # monster-0001 monster-0002
        print(allocator.allocate("effect"))
        # effect-0001
        ```
    """

    model_config = ConfigDict(validate_assignment=True)

    counters: dict[str, int] = {}
    """The highest number reserved for each prefix. The next ID uses one more than this number.

    [`allocate`][osrlib.core.monsters.IdAllocator.allocate] updates it. Don't set it yourself, or
    the allocator can hand out an id it has already given.
    """

    def allocate(self, prefix: str) -> str:
        """Return the next unused id under `prefix`.

        Each prefix counts independently and never repeats, so calling it twice with the same
        prefix gives two different ids. It mutates the allocator, so an id is spent once
        it is returned.

        Args:
            prefix: What kind of thing the id is for, like `"monster"`, `"effect"`, `"npc"`,
                or `"valuable"`.

        Returns:
            The id, which is the prefix, a hyphen, and a number padded to at least four digits,
            counting from `0001`.

        Examples:
            ```python
            from osrlib.core.monsters import MONSTER_SPAWN_STREAM, IdAllocator, spawn_monster
            from osrlib.core.rng import RngStreams
            from osrlib.data import load_monsters

            allocator = IdAllocator()
            stream = RngStreams(master_seed=3).get(MONSTER_SPAWN_STREAM)
            goblin = load_monsters().get("goblin")
            goblins = [spawn_monster(goblin, id=allocator.allocate("monster"), stream=stream) for _ in range(3)]
            print([goblin.id for goblin in goblins])
            # ['monster-0001', 'monster-0002', 'monster-0003']

            # The counters are plain data, so a saved allocator resumes the count.
            restored = IdAllocator.model_validate(allocator.model_dump())
            print(restored.allocate("monster"))
            # monster-0004
            ```
        """
        n = self.counters.get(prefix, 0) + 1
        self.counters[prefix] = n
        return f"{prefix}-{n:04d}"

    def _count_past(self, prefix: str, used: str) -> None:
        """Move a counter past an id that something already has, so `allocate` never returns it.

        An id that `allocate` can't return needs nothing: one of another form, or with a number past `_MOST_IDS`,
        the highest count that a save can have.
        """
        digits = used.removeprefix(f"{prefix}-")
        if not re.fullmatch(r"[0-9]{4,13}", digits) or used != f"{prefix}-{int(digits):04d}":
            return
        if self.counters.get(prefix, 0) < int(digits) <= _MOST_IDS:
            self.counters[prefix] = int(digits)

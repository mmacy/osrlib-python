"""Equipment, inventories, magic items, identification, and curses.

The models and functions in this module turn the two item catalogs that
[`load_equipment`][osrlib.data.load_equipment] and
[`load_magic_items`][osrlib.data.load_magic_items] return into what a
character carries. Start at [`Inventory`][osrlib.core.items.Inventory], which contains one
character's items, coins, and equipped slots. Every character built by
[`create_character`][osrlib.core.character.create_character] has one inventory, and
combat resolution in [`osrlib.core.combat`][osrlib.core.combat] reads the templates
here to score an attack.

The functions, in the order you use them:

- [`EquipmentCatalog.get`][osrlib.core.items.EquipmentCatalog.get] takes an equipment id
  and returns its template.
- [`purchase`][osrlib.core.items.purchase] takes an inventory and a template, charges the
  purse, and returns the new [`ItemInstance`][osrlib.core.items.ItemInstance].
  [`validate_purchase`][osrlib.core.items.validate_purchase] returns the reasons a
  purchase would fail instead of raising, as a list that's empty when it would succeed.
- [`equip`][osrlib.core.items.equip] and [`unequip`][osrlib.core.items.unequip] move an
  instance into use and back. [`validate_equip`][osrlib.core.items.validate_equip] and
  [`validate_unequip`][osrlib.core.items.validate_unequip] return the reasons a move
  would fail instead of raising, as a list that's empty when it would succeed.
- [`magic_item_template`][osrlib.core.items.magic_item_template] takes a magic item
  instance and returns its template.
- [`equipped_item_modifiers`][osrlib.core.items.equipped_item_modifiers] takes an
  inventory and returns the stat modifiers its worn magic items grant.
- [`movement_rate_feet`][osrlib.core.items.movement_rate_feet] takes an inventory and a
  [`Ruleset`][osrlib.core.ruleset.Ruleset] and returns the exploration movement rate.
  [`encounter_movement_rate`][osrlib.core.items.encounter_movement_rate] turns that into
  the rate for one combat round, and
  [`tracked_weight_coins`][osrlib.core.items.tracked_weight_coins] returns the weight
  behind it.

In a running game you drive all of this through commands
([`PurchaseEquipment`][osrlib.crawl.commands.PurchaseEquipment],
[`EquipItem`][osrlib.crawl.commands.EquipItem],
[`UnequipItem`][osrlib.crawl.commands.UnequipItem]), which validate, emit events, and
record the change in the save. Call the functions here directly when you're using the
rules without a session.

The catalogs and their templates are frozen and shared, so a template never changes during play. Each item in play is an
instance made from one: [`ItemInstance`][osrlib.core.items.ItemInstance] for mundane
equipment, [`MagicItemInstance`][osrlib.core.items.MagicItemInstance] for magic items.
A magic item instance starts unidentified. In a session, the engine reveals a cursed item's curse
the first time a character uses the item. From then on the bearer can't take the item off until the
*remove curse* spell lifts the curse.
[`validate_equip`][osrlib.core.items.validate_equip] enforces what a class may wear or
wield: armour and weapon policies, the two-ring cap, and the rule that a two-handed weapon
and a shield can't be used together.

Torch, holy water, and burning oil appear on both the OSE SRD's weapon table and its gear
list. In osrlib, each is one gear item with one id. Its `combat` field contains its combat
stats, as a [`CombatFacet`][osrlib.core.items.CombatFacet]. The weapon catalog
lists only the other weapons. Class weapon policies apply only to that catalog, so a cleric
may use holy water and a magic-user may throw oil or swing a torch. This is an adaptation, a
reading osrlib chooses where the rules are unclear (see the
[adaptations register](https://mmacy.github.io/osrlib-python/adaptations/)).

All weights are in coins, the OSE SRD's unit of encumbrance at ten coins to the pound.
Coins themselves weigh 1 each. The `encumbrance` setting of
[`Ruleset`][osrlib.core.ruleset.Ruleset] picks what is weighed: nothing, treasure alone
(basic), or treasure and equipment (detailed). Under basic and detailed encumbrance, a
character whose tracked weight is above the maximum load can't move. The maximum load is
[`MAX_LOAD_COINS`][osrlib.core.items.MAX_LOAD_COINS]. Under detailed encumbrance, worn
gauntlets of ogre power raise it. osrlib doesn't cap how much an inventory contains.

Typical usage:

```python
from osrlib.core.items import Inventory, equip, movement_rate_feet, purchase
from osrlib.core.ruleset import Ruleset
from osrlib.data import load_classes, load_equipment

catalog = load_equipment()
fighter = load_classes().get("fighter")

inventory = Inventory()
inventory.purse.gp = 100
plate = purchase(inventory, catalog.get("plate_mail"))
sword = purchase(inventory, catalog.get("sword"))
torches = purchase(inventory, catalog.get("torch"))
equip(inventory, fighter, plate)
equip(inventory, fighter, sword)

print(torches.quantity, inventory.purse.gp, movement_rate_feet(inventory, Ruleset()))
# 6 29 60
```
"""

import re
import unicodedata
from collections.abc import Iterable, Mapping
from functools import cache
from typing import TYPE_CHECKING, Annotated, Any, Literal, TypedDict

from pydantic import (
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    ValidationInfo,
    field_validator,
    model_serializer,
    model_validator,
)

import osrlib.core
from osrlib.core._arguments import _require_collaborators
from osrlib.core._descriptions import _StrEnum
from osrlib.core._params import _whole_number_param
from osrlib.core._presentations import _armour_class_disagreement
from osrlib.core.classes import ArmourPolicyKind, ClassDefinition, WeaponPolicyKind
from osrlib.core.dice import parse
from osrlib.core.effects import ModifierSpec
from osrlib.core.frozen import FrozenMap, _Model
from osrlib.core.monsters import _regular_plural
from osrlib.core.rng import RngStream
from osrlib.core.ruleset import EncumbranceMode, Ruleset
from osrlib.core.treasure import _ROLLED_VALUABLE_NAMES, MagicItemType, TreasureEntry
from osrlib.core.validation import Rejection

# `osrlib.core.character` imports this module, and so do modules that `character` needs. So this module can't
# import `character`, even at its end. The annotation of `sword_control_check` reads `Character` through
# `osrlib.core`, which loads the module the first time something asks for the signature.
if TYPE_CHECKING:
    import osrlib.core.character

__all__ = [
    "AmmunitionTemplate",
    "AnyInstance",
    "ArmourCategory",
    "ArmourTemplate",
    "ArmourTypeRow",
    "BASE_MOVEMENT_FEET",
    "COIN_VALUES_CP",
    "CoinPurse",
    "Coins",
    "CombatFacet",
    "EquipmentCatalog",
    "GearTemplate",
    "GeneratedTreasure",
    "Inventory",
    "ItemInstance",
    "ItemTemplate",
    "MAX_LOAD_COINS",
    "MAX_RINGS_WORN",
    "MISC_GEAR_WEIGHT_COINS",
    "MagicArmourTypeTable",
    "MagicItemCatalog",
    "MagicItemCategory",
    "MagicItemEffect",
    "MagicItemInstance",
    "MagicItemTemplate",
    "MagicSubTable",
    "MagicSubTableRow",
    "Material",
    "MissileRanges",
    "RangeBand",
    "ScrollCurse",
    "ScrollSpellLevelRow",
    "ScrollSpellLevelTable",
    "SentientSwordTables",
    "SwordCommunicationRow",
    "SwordControlResult",
    "SwordPower",
    "SwordPowersRow",
    "SwordSentience",
    "SwordTableBand",
    "TreasureWeight",
    "UsableBy",
    "ValuableInstance",
    "VersusBonus",
    "WeaponQuality",
    "WeaponTemplate",
    "encounter_movement_rate",
    "equip",
    "equipment_weight_coins",
    "equipped_item_modifiers",
    "magic_item_template",
    "movement_rate_feet",
    "purchase",
    "sword_control_check",
    "tracked_weight_coins",
    "treasure_weight_coins",
    "unequip",
    "usable_by_class",
    "validate_equip",
    "validate_purchase",
    "validate_unequip",
]

MAX_RINGS_WORN = 2
"""How many magic rings a character can wear at once: one on each hand.

In the tabletop rules, none of a character's rings work while they wear more than two. So
instead of letting a third ring on, [`validate_equip`][osrlib.core.items.validate_equip]
rejects it with `items.ring.hands_full` when you pass it the inventory.
[`equip`][osrlib.core.items.equip] always passes the inventory, so it raises on a third
ring.
"""

MAX_LOAD_COINS = 1600
"""The most a character can carry in coins of weight before movement drops to 0.

Ten coins weigh a pound, so this is 160 pounds. Every weight the functions in this module
return is in coins. Under basic and detailed encumbrance,
[`movement_rate_feet`][osrlib.core.items.movement_rate_feet] returns 0 above this figure,
and the slowest band of detailed encumbrance ends here. osrlib doesn't stop you from
putting more in an [`Inventory`][osrlib.core.items.Inventory], but the movement rate is
then 0. Under detailed encumbrance, worn gauntlets of ogre power raise this limit, and every
band below it, by 1,000 coins.
"""

BASE_MOVEMENT_FEET = 120
"""The unencumbered exploration movement rate in feet per turn, printed as 120' (40').

[`movement_rate_feet`][osrlib.core.items.movement_rate_feet] returns this under basic
encumbrance for an unarmoured character who isn't hauling treasure, and under detailed
encumbrance for a load of 400 coins or less. It always returns this when the ruleset's
`encumbrance` setting is `none`. The 40' in parentheses is the encounter rate, a third of the base, which
[`encounter_movement_rate`][osrlib.core.items.encounter_movement_rate] computes.
"""

MISC_GEAR_WEIGHT_COINS = 80
"""The flat weight in coins that any amount of miscellaneous gear adds under detailed encumbrance.

The SRD lists a weight for each weapon and suit of armour but none for adventuring gear.
So [`equipment_weight_coins`][osrlib.core.items.equipment_weight_coins] adds this figure
once when a character carries any gear at all, however much gear that is.
"""

COIN_VALUES_CP = {"pp": 500, "gp": 100, "ep": 50, "sp": 10, "cp": 1}
"""What one coin of each denomination is worth in copper pieces.

The keys are the denomination names the purse and the treasure tables use (`pp`, `gp`,
`ep`, `sp`, `cp`). [`CoinPurse`][osrlib.core.items.CoinPurse] and
[`Coins`][osrlib.core.items.Coins] convert with it, and
[`CoinPurse.spend`][osrlib.core.items.CoinPurse.spend] pays and makes change in these
values. osrlib does all coin arithmetic in copper, so mixed purses convert without rounding.
The experience award for treasure is 1 XP per gold piece of value.
"""


class WeaponQuality(_StrEnum):
    """What a weapon can do in combat, as the SRD's weapon table prints it.

    Every [`WeaponTemplate`][osrlib.core.items.WeaponTemplate] and every gear
    [`CombatFacet`][osrlib.core.items.CombatFacet] has a tuple of these, and attack
    resolution in [`osrlib.core.combat`][osrlib.core.combat] reads them: they are what makes
    a bow behave differently from a mace. Compiled equipment already has its qualities. You
    set them yourself only when you build a weapon template to bundle with an adventure.

    The lowercase values appear in the compiled equipment data and in saves.
    """

    BLUNT = "blunt"
    """A crushing weapon rather than an edged one. Only an edged melee weapon kills a sleeping target outright with a
    single hit.
    """
    BRACE = "brace"
    """Damage doubles when the wielder sets the weapon against a charging enemy."""
    CHARGE = "charge"
    """Damage doubles when the wielder charges with it."""
    MELEE = "melee"
    """Usable hand to hand, within melee reach."""
    MISSILE = "missile"
    """Usable at range. A template with this quality also has [`MissileRanges`][osrlib.core.items.MissileRanges], and
    the range band sets the attack modifier.
    """
    RELOAD = "reload"
    """Can't fire in two rounds in a row. The engine rejects the second shot only when the `weapon_reload` flag of
    [`Ruleset`][osrlib.core.ruleset.Ruleset] is on. With the flag off, this quality has no effect.
    """
    SLOW = "slow"
    """The wielder always acts after everyone not using a slow weapon, regardless of the initiative roll."""
    SPLASH = "splash"
    """Thrown to burst on the target. A damaging hit deals the same damage dice again at the start of the next round.
    Holy water and burning oil have this quality.
    """
    TWO_HANDED = "two_handed"
    """Occupies both hands, so it can't be wielded with a shield equipped."""


class Material(_StrEnum):
    """What a weapon or piece of ammunition is made of, where the rules care.

    Some monsters are hurt only by silver or magical weapons. The `material` field of
    [`WeaponTemplate`][osrlib.core.items.WeaponTemplate] and
    [`AmmunitionTemplate`][osrlib.core.items.AmmunitionTemplate] marks a mundane weapon as
    silver, and the damage pipeline in [`osrlib.core.combat`][osrlib.core.combat] reads it
    when it checks a target's immunities. The field defaults to `STANDARD`. The compiled
    catalog uses `SILVER` for the silver dagger and silver-tipped arrows.

    The values `"standard"` and `"silver"` appear in the compiled equipment data.
    """

    STANDARD = "standard"
    """Ordinary steel, wood, or stone, which doesn't hurt a monster that only silver or magic can hurt."""
    SILVER = "silver"
    """Silver or silver-tipped, so it harms a monster that only silver or magic can hurt."""


class ArmourCategory(_StrEnum):
    """How bulky a suit of body armour is, for the basic encumbrance rates.

    Under basic encumbrance, a character's movement rate depends on the armour they wear
    rather than on the weight they carry.
    [`movement_rate_feet`][osrlib.core.items.movement_rate_feet] reads the category of the
    armour in the worn slot to pick the rate. No member stands for wearing nothing: an empty
    worn slot means the unarmoured rate. The shield has no category. A character in
    enchanted armour moves at the rate of the mundane armour it's made from, because
    enchantment halves a suit's weight without making it less bulky.

    The values `"light"` and `"heavy"` appear in the compiled equipment data.
    """

    LIGHT = "light"
    """Leather. 90' unencumbered, 60' carrying treasure."""
    HEAVY = "heavy"
    """Chainmail and plate mail. 60' unencumbered, 30' carrying treasure."""


class RangeBand(_Model):
    """One missile range band in feet, as the SRD prints it (`5'–80'`).

    Three of these make up a weapon's [`MissileRanges`][osrlib.core.items.MissileRanges],
    and the band a shot falls into sets its attack modifier. Bands come from the
    compiled equipment data ([`load_equipment`][osrlib.data.load_equipment]). Construct one
    yourself only when you build a missile weapon template to bundle with an adventure.
    Both bounds are inclusive. The engine rejects an attack at a distance past the long
    band's maximum with `combat.attack.out_of_range`.
    """

    model_config = ConfigDict(frozen=True)

    min_feet: int = Field(ge=0)
    """The band's nearest distance in feet, inclusive."""
    max_feet: int = Field(ge=0)
    """The band's farthest distance in feet, inclusive. Never less than `min_feet`: building a band with a reversed pair
    raises a pydantic `ValidationError`.
    """

    @model_validator(mode="after")
    def _band_must_be_ordered(self) -> RangeBand:
        if self.min_feet > self.max_feet:
            raise ValueError(f"range band minimum {self.min_feet} exceeds maximum {self.max_feet}")
        return self


class MissileRanges(_Model):
    """A missile weapon's three range bands, near to far.

    Attack resolution measures the distance to the target, finds the band it falls in, and
    applies that band's modifier: +1 at short range, nothing at medium, −1 at long. Beyond
    the long band the shot is out of range. A
    [`WeaponTemplate`][osrlib.core.items.WeaponTemplate] or a
    [`CombatFacet`][osrlib.core.items.CombatFacet] has one of these exactly when it has the
    `MISSILE` quality of [`WeaponQuality`][osrlib.core.items.WeaponQuality]. Building either
    with one and not the other raises a pydantic `ValidationError`. The compiled combat facets
    of holy water and burning oil have ranges and the missile quality. The torch's has neither.
    """

    model_config = ConfigDict(frozen=True)

    short: RangeBand
    """The nearest band, worth +1 to hit."""
    medium: RangeBand
    """The middle band, with no attack modifier."""
    long: RangeBand
    """The farthest band, worth −1 to hit, and the limit of the weapon's range."""


def _check_missile_ranges(qualities: tuple[WeaponQuality, ...], missile_ranges: MissileRanges | None) -> None:
    """Raise `ValueError` unless the ranges are present exactly when the qualities include the missile quality."""
    if (WeaponQuality.MISSILE in qualities) != (missile_ranges is not None):
        raise ValueError("missile ranges are present exactly when the missile quality is")


_IRREGULAR_PLURALS = {"staff": "staves"}
"""The plural of every word that names an item and doesn't take the regular English ending."""

_HEAD_NOUN_END = re.compile(r" (?i:of|with|vs) |, | [+-]\d| (?=[IVX]+$)| \(")
"""Where the words that name an item end and the words that qualify it begin: `of`, `with`, or `vs` in any case, a
comma, a bonus like `+1`, a closing Roman numeral, or an opening parenthesis."""

_LAST_WORD = re.compile(r"(?P<words>.*?)(?P<noun>\S+)(?P<space>\s*)")
"""The words before the last word, the last word, and any whitespace after it."""


def _item_plural(name: str) -> str:
    """Return the plural of an item's display name, with the ending on the word that names the item.

    That word is the last one before the first match of `_HEAD_NOUN_END`, or the last word of a name with no match, so
    `"vial of holy water"` becomes `"vials of holy water"`, `"Staff Of Power"` becomes `"Staves Of Power"`, and
    `"Lantern (hooded)"` becomes `"Lanterns (hooded)"`. It takes the ending of `_regular_plural`, unless
    `_IRREGULAR_PLURALS` lists it, and keeps its capital, so `"Staff of the Magi"` becomes `"Staves of the Magi"`.
    The ending goes straight on the word, and any whitespace after the word stays after the ending, so a name with
    two spaces before its `of` keeps them after the ending. The SRD compiler writes the plural of every built-in
    template with this function, and a template written without a plural gets it from this function too.
    """
    end = _HEAD_NOUN_END.search(name)
    head, tail = (name[: end.start()], name[end.start() :]) if end else (name, "")
    match = _LAST_WORD.fullmatch(head)
    if match is None:
        return name
    noun = match["noun"]
    irregular = _IRREGULAR_PLURALS.get(noun.lower())
    if irregular is None:
        noun = _regular_plural(noun)
    else:
        noun = irregular.capitalize() if noun[:1].isupper() else irregular
    return match["words"] + noun + match["space"] + tail


class _EquipmentTemplate(_Model):
    """The base of the four equipment templates, which leaves an unwritten `description` out of the serialized form."""

    @model_serializer(mode="wrap")
    def _omit_empty_description(self, handler: SerializerFunctionWrapHandler):
        # The compiled catalogs and every saved stack embed a template, so one without the text serializes as it did
        # before the field existed. The method has no return annotation on purpose: pydantic would build the
        # serialization JSON schema from it, and with none it keeps the schema the fields give.
        dumped = handler(self)
        if not dumped.get("description"):
            dumped.pop("description", None)
        return dumped


class WeaponTemplate(_EquipmentTemplate):
    """A mundane weapon, from the SRD's weapon table.

    One of the four kinds of equipment template. Get one from the compiled catalog with
    [`EquipmentCatalog.get`][osrlib.core.items.EquipmentCatalog.get], then buy it with
    [`purchase`][osrlib.core.items.purchase], which creates the
    [`ItemInstance`][osrlib.core.items.ItemInstance] a character carries.
    Templates are frozen and shared. Construct one yourself only to bundle a weapon of your
    own in an [`Adventure`][osrlib.crawl.adventure.Adventure].
    """

    model_config = ConfigDict(frozen=True)

    item_type: Literal["weapon"] = "weapon"
    """Always `"weapon"`. This field distinguishes the four template kinds when they are stored or loaded together."""
    id: str
    """The catalog id, for example `"sword"`. Unique across every equipment list. Get every id from
    [`load_equipment`][osrlib.data.load_equipment], or see [the equipment id
    index](https://mmacy.github.io/osrlib-python/reference/content-ids/equipment/).
    """
    name: str
    """The display name, for example `"Sword"`."""
    display_name: str = Field(default="", validate_default=True)
    """What to call one of these weapons in a sentence, like `"sword"` or `"two-handed sword"`.

    It's lowercase unless a word is a proper noun or an abbreviation, and it has no article, so put a number or an
    article in front of it: "a sword", "2 swords".
    [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] gives it to the players' client.

    A template you write that leaves it out gets its `name`.
    """
    display_name_plural: str = Field(default="", validate_default=True)
    """What to call two or more of these weapons, like `"swords"` or `"staves"`.

    [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural] gives it to the players' client. A
    template you write that leaves it out gets `display_name` with the regular English ending on the word that names the
    item: the last word before the first `of`, `with`, or `vs`, a comma, a bonus like `+1`, a closing Roman numeral, or
    an opening parenthesis, or the last word when the name has none of them. So `"Idol of the drowned saint"` becomes
    `"Idols of the drowned saint"`, and `"Lantern (hooded)"` becomes `"Lanterns (hooded)"`. The ending is `s`, or `es`
    after `s`, `x`, `z`, `ch`, or `sh`, or `ies` in place of a `y` that follows a consonant, and `staff` becomes
    `staves` with its capital kept, so `"Staff of the Magi"` becomes `"Staves of the Magi"`. The connecting words count
    in any case, so `"Staff Of Power"` becomes `"Staves Of Power"`, and any spaces after the word stay after the ending.
    The compiled plural of every built-in template follows the same rule. Set it yourself when the name is already
    plural, like `"Torches (6)"`, or when the plural is irregular.
    """
    cost_gp: int = Field(ge=0)
    """The listed price in gold pieces, for one weapon."""
    weight_coins: int = Field(ge=0)
    """The weight in coins. For a missile weapon this already includes its ammunition and quiver, which is why
    ammunition itself weighs nothing.
    """
    damage: str
    """The damage the weapon deals, as a dice expression, for example `"1d8"`. Ignored when the `variable_weapon_damage`
    flag of [`Ruleset`][osrlib.core.ruleset.Ruleset] is off, and then every weapon deals 1d6.
    """
    qualities: tuple[WeaponQuality, ...]
    """What the weapon can do. See [`WeaponQuality`][osrlib.core.items.WeaponQuality]."""
    missile_ranges: MissileRanges | None = None
    """The three range bands, present exactly when `qualities` includes the missile quality."""
    material: Material = Material.STANDARD
    """What it's made of, for monsters that only silver or magic can hurt. Standard unless the weapon is silvered."""
    description: str = ""
    """What the players read about the item, such as the words of a letter or what a map shows, or an empty string, the
    default, for none.

    Write it for an item your adventure defines in [`Adventure.items`][osrlib.crawl.adventure.Adventure.items]. The
    player view shows it with the item to whoever carries one, as the `description` of the item's `template` in
    [`MemberView.inventory`][osrlib.crawl.views.MemberView.inventory]. It's text for the players, so leave out what
    only the referee knows. No built-in item has one, and osrlib never reads it. When it's empty, the serialized
    template leaves the field out."""
    overrides_applied: tuple[str, ...] = ()
    """Which fields were corrected when this row was compiled from the SRD text, as dotted paths. Empty when none were.
    osrlib doesn't read it during play.
    """

    @field_validator("display_name")
    @classmethod
    def _display_name_defaults_to_name(cls, value: str, info: ValidationInfo) -> str:
        return value or info.data.get("name", "")

    @field_validator("display_name_plural")
    @classmethod
    def _plural_defaults_to_regular_ending(cls, value: str, info: ValidationInfo) -> str:
        return value or _item_plural(info.data.get("display_name", ""))

    @field_validator("damage")
    @classmethod
    def _damage_must_parse(cls, value: str) -> str:
        parse(value)
        return value

    @model_validator(mode="after")
    def _missile_quality_needs_ranges(self) -> WeaponTemplate:
        _check_missile_ranges(self.qualities, self.missile_ranges)
        return self


class ArmourTemplate(_EquipmentTemplate):
    """A suit of body armour or the shield, from the SRD's armour table.

    Body armour sets a wearer's armour class outright and a shield adds a bonus to it, so
    one of the two field groups is filled and the other is empty: body armour has `ac`,
    `ac_ascending`, and `category`, while the shield has `ac_bonus` alone. Use
    [`is_shield`][osrlib.core.items.ArmourTemplate.is_shield] to tell which kind you have
    instead of testing the fields. Get one from
    [`EquipmentCatalog.get`][osrlib.core.items.EquipmentCatalog.get], buy it with
    [`purchase`][osrlib.core.items.purchase], and put it on with
    [`equip`][osrlib.core.items.equip], which routes body armour to the worn slot and the
    shield to the shield slot.

    Both armour class formats are here because the tabletop rules print both: the
    descending scale, where lower is better and unarmoured is 9, and the ascending scale in
    brackets, where higher is better and unarmoured is 10. You choose which one to show
    players. The rules give the same result either way. The two add up to 19, and constructing
    body armour whose `ac` and `ac_ascending` don't raises `pydantic.ValidationError`.
    """

    model_config = ConfigDict(frozen=True)

    item_type: Literal["armour"] = "armour"
    """Always `"armour"`."""
    id: str
    """The catalog id, for example `"plate_mail"`. Get every id from
    [`load_equipment`][osrlib.data.load_equipment], or see [the equipment id
    index](https://mmacy.github.io/osrlib-python/reference/content-ids/equipment/)."""
    name: str
    """The display name."""
    display_name: str = Field(default="", validate_default=True)
    """What to call one of these in a sentence, like `"shield"` or `"suit of chainmail"`.

    Body armour is named as a suit, so a count reads "2 suits of chainmail". It's lowercase unless a
    word is a proper noun or an abbreviation, and it has no article, so put a number or an article in
    front of it. [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] gives it to the players' client.

    A template you write that leaves it out gets its `name`.
    """
    display_name_plural: str = Field(default="", validate_default=True)
    """What to call two or more of these, like `"shields"` or `"suits of chainmail"`.

    [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural] gives it to the players' client. A
    template you write that leaves it out gets `display_name` with the regular English ending on the word that names the
    item: the last word before the first `of`, `with`, or `vs`, a comma, a bonus like `+1`, a closing Roman numeral, or
    an opening parenthesis, or the last word when the name has none of them. So `"Idol of the drowned saint"` becomes
    `"Idols of the drowned saint"`, and `"Lantern (hooded)"` becomes `"Lanterns (hooded)"`. The ending is `s`, or `es`
    after `s`, `x`, `z`, `ch`, or `sh`, or `ies` in place of a `y` that follows a consonant, and `staff` becomes
    `staves` with its capital kept, so `"Staff of the Magi"` becomes `"Staves of the Magi"`. The connecting words count
    in any case, so `"Staff Of Power"` becomes `"Staves Of Power"`, and any spaces after the word stay after the ending.
    The compiled plural of every built-in template follows the same rule. Set it yourself when the name is already
    plural, like `"Torches (6)"`, or when the plural is irregular.
    """
    cost_gp: int = Field(ge=0)
    """The listed price in gold pieces."""
    weight_coins: int = Field(ge=0)
    """The weight in coins. Enchanted armour weighs half this."""
    ac: int | None = None
    """Body armour's armour class on the descending scale. `None` on the shield."""
    ac_ascending: int | None = None
    """The same protection on the ascending scale, which is 19 minus `ac`. `None` on the shield."""
    ac_bonus: int | None = None
    """The shield's bonus to armour class, 1 on the compiled shield. It lowers descending AC and raises ascending AC
    by that much. `None` on body armour.
    """
    category: ArmourCategory | None = None
    """How bulky the suit is, for the basic encumbrance movement rates. See
    [`ArmourCategory`][osrlib.core.items.ArmourCategory]. `None` on the shield.
    """
    description: str = ""
    """What the players read about the item, such as the words of a letter or what a map shows, or an empty string, the
    default, for none.

    Write it for an item your adventure defines in [`Adventure.items`][osrlib.crawl.adventure.Adventure.items]. The
    player view shows it with the item to whoever carries one, as the `description` of the item's `template` in
    [`MemberView.inventory`][osrlib.crawl.views.MemberView.inventory]. It's text for the players, so leave out what
    only the referee knows. No built-in item has one, and osrlib never reads it. When it's empty, the serialized
    template leaves the field out."""
    overrides_applied: tuple[str, ...] = ()
    """Which fields were corrected when this row was compiled from the SRD text, as dotted paths. Empty when none were.
    osrlib doesn't read it during play.
    """

    @field_validator("display_name")
    @classmethod
    def _display_name_defaults_to_name(cls, value: str, info: ValidationInfo) -> str:
        return value or info.data.get("name", "")

    @field_validator("display_name_plural")
    @classmethod
    def _plural_defaults_to_regular_ending(cls, value: str, info: ValidationInfo) -> str:
        return value or _item_plural(info.data.get("display_name", ""))

    @model_validator(mode="after")
    def _body_armour_or_shield(self) -> ArmourTemplate:
        body_fields = (self.ac is not None, self.ac_ascending is not None, self.category is not None)
        if self.ac_bonus is not None:
            if any(body_fields):
                raise ValueError("a shield has an AC bonus only, not base AC values or a category")
        elif not all(body_fields):
            raise ValueError("body armour needs descending AC, ascending AC, and a basic-encumbrance category")
        problem = _armour_class_disagreement(self.ac, self.ac_ascending)
        if problem:
            raise ValueError(f"{self.id}: {problem}")
        return self

    @property
    def is_shield(self) -> bool:
        """Whether this row is the shield rather than a suit of body armour.

        Read it instead of testing the armour class fields yourself: the shield has an
        armour class bonus and body armour has base values, and
        [`equip`][osrlib.core.items.equip] sends the two to different slots.

        Returns:
            True for the shield, False for body armour.
        """
        return self.ac_bonus is not None


class CombatFacet(_Model):
    """The combat statistics of a piece of gear that can also be used as a weapon.

    Torch, holy water, and burning oil are printed on both the SRD's weapon table and its
    gear list. osrlib compiles each as one gear item whose `combat` field contains this facet,
    so the item has a single id and a single weight. Attack resolution reads the facet's
    damage, qualities, and ranges as it reads those of a
    [`WeaponTemplate`][osrlib.core.items.WeaponTemplate]. Class weapon policies don't apply
    to it, so a cleric may throw holy water and a magic-user may swing a torch. That
    exemption is an adaptation, a reading osrlib chooses where the rules are unclear (see
    the [adaptations register](https://mmacy.github.io/osrlib-python/adaptations/)).
    """

    model_config = ConfigDict(frozen=True)

    damage: str
    """The damage dealt, as a dice expression."""
    qualities: tuple[WeaponQuality, ...]
    """What the item can do when used as a weapon. See [`WeaponQuality`][osrlib.core.items.WeaponQuality]. Holy water
    and burning oil have the splash quality, which makes them damage the target again the following round.
    """
    missile_ranges: MissileRanges | None = None
    """The three range bands, present exactly when `qualities` includes the missile quality."""

    @field_validator("damage")
    @classmethod
    def _damage_must_parse(cls, value: str) -> str:
        parse(value)
        return value

    @model_validator(mode="after")
    def _missile_quality_needs_ranges(self) -> CombatFacet:
        _check_missile_ranges(self.qualities, self.missile_ranges)
        return self


class GearTemplate(_EquipmentTemplate):
    """A piece of adventuring gear: a torch, a rope, a backpack, a flask of oil.

    Every item on the equipment list that isn't a weapon, armour, or ammunition is gear. Get
    one from [`EquipmentCatalog.get`][osrlib.core.items.EquipmentCatalog.get] and buy it
    with [`purchase`][osrlib.core.items.purchase]. Gear sells in lots: one purchase at the
    listed price delivers `lot_size` units, so buying torches once costs 1 gp and yields
    six torches in one [`ItemInstance`][osrlib.core.items.ItemInstance].

    [`equip`][osrlib.core.items.equip] accepts only gear with a `combat` facet: the torch,
    holy water, and burning oil. Gear has no per-item weight in the SRD, so detailed
    encumbrance adds a flat
    [`MISC_GEAR_WEIGHT_COINS`][osrlib.core.items.MISC_GEAR_WEIGHT_COINS] once for carrying
    any of it.
    """

    model_config = ConfigDict(frozen=True)

    item_type: Literal["gear"] = "gear"
    """Always `"gear"`."""
    id: str
    """The catalog id, for example `"torch"`. Get every id from [`load_equipment`][osrlib.data.load_equipment], or see
    [the equipment id index](https://mmacy.github.io/osrlib-python/reference/content-ids/equipment/)."""
    name: str
    """The display name as the price list prints it, which includes the lot size for gear sold in lots:
    `"Torches (6)"`, `"Iron spikes (12)"`.
    """
    display_name: str = Field(default="", validate_default=True)
    """What to call one unit of this gear in a sentence, like `"torch"` or `"vial of holy water"`.

    It names one of the units that [`ItemInstance.quantity`][osrlib.core.items.ItemInstance.quantity]
    counts, not a lot from the price list, so `"Torches (6)"` is `"torch"`, and a stack of six reads
    "6 torches". Where the price list names a substance, it names the container or the measure the
    session counts: `"vial of holy water"`, `"flask of oil"`, `"pint of wine"`. It's lowercase unless a
    word is a proper noun or an abbreviation, and it has no article, so put a number or an article in
    front of it. [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] gives it to the players' client.

    A template you write that leaves it out gets its `name`.
    """
    display_name_plural: str = Field(default="", validate_default=True)
    """What to call two or more units, like `"torches"` or `"vials of holy water"`.

    [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural] gives it to the players' client. A
    template you write that leaves it out gets `display_name` with the regular English ending on the word that names the
    item: the last word before the first `of`, `with`, or `vs`, a comma, a bonus like `+1`, a closing Roman numeral, or
    an opening parenthesis, or the last word when the name has none of them. So `"Idol of the drowned saint"` becomes
    `"Idols of the drowned saint"`, and `"Lantern (hooded)"` becomes `"Lanterns (hooded)"`. The ending is `s`, or `es`
    after `s`, `x`, `z`, `ch`, or `sh`, or `ies` in place of a `y` that follows a consonant, and `staff` becomes
    `staves` with its capital kept, so `"Staff of the Magi"` becomes `"Staves of the Magi"`. The connecting words count
    in any case, so `"Staff Of Power"` becomes `"Staves Of Power"`, and any spaces after the word stay after the ending.
    The compiled plural of every built-in template follows the same rule. Set it yourself when the name is already
    plural, like `"Torches (6)"`, or when the plural is irregular.
    """
    cost_gp: int = Field(ge=0)
    """The listed price in gold pieces, for one lot."""
    lot_size: int = Field(default=1, ge=1)
    """How many units one purchase at `cost_gp` delivers. 1 for gear sold singly."""
    capacity_coins: int | None = None
    """How much fits in the container, in coins of weight, where the SRD gives a figure (backpack, small sack, large
    sack). `None` for gear that contains nothing. osrlib doesn't enforce the figure, so if you want container
    limits, enforce them yourself.
    """
    combat: CombatFacet | None = None
    """The combat statistics for the three items that are also weapons. See
    [`CombatFacet`][osrlib.core.items.CombatFacet]. `None` for everything else.
    """
    params: Annotated[Mapping[str, int | str | bool], FrozenMap] = FrozenMap()
    """The exploration mechanics the SRD's gear table prints, keyed by name: a torch's `burn_turns` and
    `light_radius_feet`, the tinder box's `light_chance_in_six`, and so on. The dungeon-crawl procedures in
    [`osrlib.crawl.exploration`][osrlib.crawl.exploration] read these.
    """
    description: str = ""
    """What the players read about the item, such as the words of a letter or what a map shows, or an empty string, the
    default, for none.

    Write it for an item your adventure defines in [`Adventure.items`][osrlib.crawl.adventure.Adventure.items]. The
    player view shows it with the item to whoever carries one, as the `description` of the item's `template` in
    [`MemberView.inventory`][osrlib.crawl.views.MemberView.inventory]. It's text for the players, so leave out what
    only the referee knows. No built-in item has one, and osrlib never reads it. When it's empty, the serialized
    template leaves the field out."""
    overrides_applied: tuple[str, ...] = ()
    """Which fields were corrected when this row was compiled from the SRD text, as dotted paths. Empty when none were.
    osrlib doesn't read it during play.
    """

    @field_validator("display_name")
    @classmethod
    def _display_name_defaults_to_name(cls, value: str, info: ValidationInfo) -> str:
        return value or info.data.get("name", "")

    @field_validator("display_name_plural")
    @classmethod
    def _plural_defaults_to_regular_ending(cls, value: str, info: ValidationInfo) -> str:
        return value or _item_plural(info.data.get("display_name", ""))


class AmmunitionTemplate(_EquipmentTemplate):
    """Ammunition for a missile weapon: arrows, quarrels, sling stones.

    Bought like gear, in lots: one purchase at the listed price delivers `lot_size`
    units. Compiled ammunition weighs nothing, because the SRD counts the weight of the
    ammunition and its container in the missile weapon's listed weight and gives the
    ammunition table no weight column. Ammunition can't be equipped: wield the bow, and
    the arrows stay in the item list. Sling stones are free, so their compiled cost is 0.
    """

    model_config = ConfigDict(frozen=True)

    item_type: Literal["ammunition"] = "ammunition"
    """Always `"ammunition"`."""
    id: str
    """The catalog id, for example `"arrows"`. Get every id from [`load_equipment`][osrlib.data.load_equipment], or see
    [the equipment id index](https://mmacy.github.io/osrlib-python/reference/content-ids/equipment/)."""
    name: str
    """The display name as the price list prints it, which includes the lot: `"Arrows (quiver of 20)"`."""
    display_name: str = Field(default="", validate_default=True)
    """What to call one unit of this ammunition in a sentence, like `"arrow"` or `"crossbow bolt"`.

    It names one of the units that [`ItemInstance.quantity`][osrlib.core.items.ItemInstance.quantity]
    counts, not the lot, so `"Arrows (quiver of 20)"` is `"arrow"`, and a full quiver reads "20 arrows".
    It's lowercase unless a word is a proper noun or an abbreviation, and it has no article.
    [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] gives it to the players' client.

    A template you write that leaves it out gets its `name`.
    """
    display_name_plural: str = Field(default="", validate_default=True)
    """What to call two or more units, like `"arrows"` or `"crossbow bolts"`.

    [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural] gives it to the players' client. A
    template you write that leaves it out gets `display_name` with the regular English ending on the word that names the
    item: the last word before the first `of`, `with`, or `vs`, a comma, a bonus like `+1`, a closing Roman numeral, or
    an opening parenthesis, or the last word when the name has none of them. So `"Idol of the drowned saint"` becomes
    `"Idols of the drowned saint"`, and `"Lantern (hooded)"` becomes `"Lanterns (hooded)"`. The ending is `s`, or `es`
    after `s`, `x`, `z`, `ch`, or `sh`, or `ies` in place of a `y` that follows a consonant, and `staff` becomes
    `staves` with its capital kept, so `"Staff of the Magi"` becomes `"Staves of the Magi"`. The connecting words count
    in any case, so `"Staff Of Power"` becomes `"Staves Of Power"`, and any spaces after the word stay after the ending.
    The compiled plural of every built-in template follows the same rule. Set it yourself when the name is already
    plural, like `"Torches (6)"`, or when the plural is irregular.
    """
    cost_gp: int = Field(ge=0)
    """The listed price in gold pieces, for one lot. 0 for sling stones."""
    lot_size: int = Field(default=1, ge=1)
    """How many units one purchase delivers, for example 20 arrows."""
    weight_coins: int = Field(default=0, ge=0)
    """The weight in coins for one unit. 0 on every compiled template. Ammunition you bundle with an adventure can set a
    weight, and [`equipment_weight_coins`][osrlib.core.items.equipment_weight_coins] counts it per unit.
    """
    material: Material = Material.STANDARD
    """What the ammunition is made of, for monsters that only silver or magic can hurt. See
    [`Material`][osrlib.core.items.Material].
    """
    fired_by: tuple[str, ...] = ()
    """The ids of the missile weapons that fire this ammunition, like `("short_bow", "long_bow")` for arrows.

    A magic weapon fires it when the mundane weapon underneath is in this list, so a bow +1, whose base is the long bow,
    fires arrows. In a battle, a weapon in this list, or in the list of any ammunition the adventure bundles, needs a
    unit of ammunition for every shot, and a shot uses one up. A stack of this ammunition can be named in a battle
    attack as [`BattleDeclaration.ammunition_id`][osrlib.crawl.commands.BattleDeclaration.ammunition_id] only with a
    weapon in this list. The SRD doesn't say which weapon fires which ammunition, so the compiled values are osrlib's
    reading of the names: arrows and silver tipped arrows for the short bow and the long bow, crossbow bolts for the
    crossbow, and sling stones for the sling. A shot reads the list from the built-in catalog's entry for the ammunition
    under an enchanted stack, and from a plain stack's own template.
    """
    description: str = ""
    """What the players read about the item, such as the words of a letter or what a map shows, or an empty string, the
    default, for none.

    Write it for an item your adventure defines in [`Adventure.items`][osrlib.crawl.adventure.Adventure.items]. The
    player view shows it with the item to whoever carries one, as the `description` of the item's `template` in
    [`MemberView.inventory`][osrlib.crawl.views.MemberView.inventory]. It's text for the players, so leave out what
    only the referee knows. No built-in item has one, and osrlib never reads it. When it's empty, the serialized
    template leaves the field out."""
    overrides_applied: tuple[str, ...] = ()
    """Which fields were corrected when this row was compiled from the SRD text, as dotted paths. Empty when none were.
    osrlib doesn't read it during play.
    """

    @field_validator("display_name")
    @classmethod
    def _display_name_defaults_to_name(cls, value: str, info: ValidationInfo) -> str:
        return value or info.data.get("name", "")

    @field_validator("display_name_plural")
    @classmethod
    def _plural_defaults_to_regular_ending(cls, value: str, info: ValidationInfo) -> str:
        return value or _item_plural(info.data.get("display_name", ""))


ItemTemplate = Annotated[
    WeaponTemplate | ArmourTemplate | GearTemplate | AmmunitionTemplate,
    Field(discriminator="item_type"),
]
"""Any one of the four mundane equipment templates, told apart by its `item_type` field.

Annotate a parameter or a field with this when it takes equipment of any kind:
[`purchase`][osrlib.core.items.purchase] and
[`validate_purchase`][osrlib.core.items.validate_purchase] do, and so does the `items`
field of [`Adventure`][osrlib.crawl.adventure.Adventure]. Because the union is
discriminated, pydantic reads a serialized item back as the right class without
guessing, and a `match` on `item_type` covers every case.

The members are [`WeaponTemplate`][osrlib.core.items.WeaponTemplate],
[`ArmourTemplate`][osrlib.core.items.ArmourTemplate],
[`GearTemplate`][osrlib.core.items.GearTemplate], and
[`AmmunitionTemplate`][osrlib.core.items.AmmunitionTemplate]. Only weapons, armour, and
ammunition have a weight. Only gear and ammunition have a lot size.
"""


class TreasureWeight(_Model):
    """What one unit of a kind of treasure weighs, from the SRD's encumbrance table.

    Each row gives a weight in coins: `coin` and `gem` weigh 1 each, `jewellery` 10, and
    potions, scrolls, rods, staves, and wands each have a separate figure. osrlib copies the
    figures onto what they weigh. The magic item kinds are compiled into the `weight_coins`
    of each [`MagicItemTemplate`][osrlib.core.items.MagicItemTemplate], and treasure
    generation copies the gem and jewellery figures onto each
    [`ValuableInstance`][osrlib.core.items.ValuableInstance] it creates.
    [`treasure_weight_coins`][osrlib.core.items.treasure_weight_coins] reads those copies,
    not these rows. The rows come with the equipment catalog
    ([`load_equipment`][osrlib.data.load_equipment]) rather than the treasure tables,
    because the SRD prints them on its encumbrance page.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    """What is being weighed: `"coin"`, `"gem"`, `"jewellery"`, or a magic item kind like `"potion"` or `"staff"`."""
    weight_coins: int = Field(ge=0)
    """The weight of one of them, in coins."""


class EquipmentCatalog(_Model):
    """The whole mundane equipment list, which is what a shop sells and what a character can buy.

    Call [`load_equipment`][osrlib.data.load_equipment] to get the compiled catalog. It's
    frozen, and every call returns the same cached object. Look up an item by id with
    [`get`][osrlib.core.items.EquipmentCatalog.get], or iterate a list when you are
    building a shop screen. A [`GameSession`][osrlib.crawl.session.GameSession] that plays an
    [`Adventure`][osrlib.crawl.adventure.Adventure] with bundled item templates looks items up
    in a catalog with those templates added.

    Ids are unique across the four equipment lists, and building a catalog with a repeated
    id raises a pydantic `ValidationError`. No compiled equipment id is also a magic item
    id, so an id refers to exactly one thing anywhere in the library.
    """

    model_config = ConfigDict(frozen=True)

    weapons: tuple[WeaponTemplate, ...]
    """Every weapon."""
    armour: tuple[ArmourTemplate, ...]
    """Every suit of body armour, plus the shield."""
    gear: tuple[GearTemplate, ...]
    """Every piece of adventuring gear."""
    ammunition: tuple[AmmunitionTemplate, ...]
    """Every kind of ammunition."""
    treasure_weights: tuple[TreasureWeight, ...]
    """What each kind of treasure weighs. See [`TreasureWeight`][osrlib.core.items.TreasureWeight]."""

    @model_validator(mode="after")
    def _ids_must_be_unique(self) -> EquipmentCatalog:
        ids = [template.id for template in (*self.weapons, *self.armour, *self.gear, *self.ammunition)]
        if len(set(ids)) != len(ids):
            raise ValueError("equipment ids must be unique across weapons, armour, gear, and ammunition")
        weight_ids = [row.id for row in self.treasure_weights]
        if len(set(weight_ids)) != len(weight_ids):
            raise ValueError("treasure weight ids must be unique")
        return self

    def get(self, item_id: str) -> WeaponTemplate | ArmourTemplate | GearTemplate | AmmunitionTemplate:
        """Return the template with `item_id`, whichever of the four lists contains it.

        Use this whenever you have an id and need the item: before
        [`purchase`][osrlib.core.items.purchase], when rendering what a character carries, or
        when resolving an id an adventure supplied. Lookup is a scan, so hoist it out of a hot
        loop if you're resolving many ids at once.

        Args:
            item_id: Any equipment id this catalog contains. For the compiled catalog
                ([`load_equipment`][osrlib.data.load_equipment]) that's an id from
                [the equipment id index](https://mmacy.github.io/osrlib-python/reference/content-ids/equipment/), for
                example `"sword"` or `"torch"`. A catalog built for an adventure also contains the ids that adventure
                bundles, and the id index doesn't list those.

        Returns:
            The template.

        Raises:
            ValueError: If no item has that id. The message includes the id.

        Examples:
            ```python
            from osrlib.data import load_equipment

            catalog = load_equipment()
            torch = catalog.get("torch")
            print(torch.name, torch.cost_gp, torch.lot_size)
            # Torches (6) 1 6
            ```
        """
        for template in (*self.weapons, *self.armour, *self.gear, *self.ammunition):
            if template.id == item_id:
                return template
        raise ValueError(f"unknown item id {item_id!r}")


class MagicItemCategory(_StrEnum):
    """What kind of magic item a template is, in the magic item catalog.

    Every [`MagicItemTemplate`][osrlib.core.items.MagicItemTemplate] has one. The category
    governs how the item is handled: what [`equip`][osrlib.core.items.equip] does with it,
    whether [`treasure_weight_coins`][osrlib.core.items.treasure_weight_coins] weighs it as
    treasure, and whether generation rolls sentience for it.

    These are the categories of the catalog, not the types of the random-generation table.
    The table's rod, staff, and wand row covers three categories here. See
    [`MagicItemType`][osrlib.core.treasure.MagicItemType] for the table's types and
    [`MagicItemCatalog.sub_table`][osrlib.core.items.MagicItemCatalog.sub_table] for how one
    maps to the other.

    The lowercase values appear in the compiled magic item data.
    """

    ARMOUR = "armour"
    """Enchanted armour and shields. Worn in the armour or shield slot."""
    MISC = "misc"
    """Every magic item that fits no other category: cloaks, boots, bags, crystal balls."""
    POTION = "potion"
    """Drunk once, then gone. Not equippable."""
    RING = "ring"
    """Worn, and capped at [`MAX_RINGS_WORN`][osrlib.core.items.MAX_RINGS_WORN]."""
    ROD = "rod"
    """Rods. Wielded, with charges rolled when the rod is created."""
    STAFF = "staff"
    """Staves. Each one is also a mundane staff, wielded as a two-handed weapon. Most have charges, rolled when the
    staff is created."""
    WAND = "wand"
    """Wands. Wielded, with charges rolled when the wand is created, and usable only by arcane casters."""
    SCROLL = "scroll"
    """Scrolls and treasure maps. Not equippable."""
    SWORD = "sword"
    """Enchanted swords, the only items that can be sentient."""
    WEAPON = "weapon"
    """Every other enchanted weapon, and enchanted ammunition."""


class VersusBonus(_Model):
    """A magic weapon's bonus against particular enemies, as in `+2 vs Lycanthropes`.

    When the target matches, this bonus replaces the item's ordinary attack and damage
    bonus rather than adding to it. Attack resolution reads the clause off the template. You
    read it to show a player what a weapon is good against.

    The engine never matches a clause's printed label against a monster's name. Instead, `categories`
    lists tags a monster template has, like `undead` or `enchanted`, and `template_ids`
    lists compiled monster ids from [`load_monsters`][osrlib.data.load_monsters]. A clause
    matches a target whose template has any of the listed tags or ids. Characters have no
    monster template, so a clause never matches a character.
    """

    model_config = ConfigDict(frozen=True)

    label: str = Field(min_length=1)
    """The clause as the item's page prints it, for example `"+2 vs Lycanthropes"`. Show this to players. Don't parse
    it.
    """
    bonus: int
    """The attack and damage bonus that applies against a matching target, replacing the item's base bonus."""
    categories: tuple[str, ...] = ()
    """Monster category tags that match, for example `("undead",)`."""
    template_ids: tuple[str, ...] = ()
    """Monster template ids that match, from [`load_monsters`][osrlib.data.load_monsters] (listed in
    [the monster id index](https://mmacy.github.io/osrlib-python/reference/content-ids/monsters/)). At least one of
    `categories` and `template_ids` is non-empty.
    """
    attack_only: bool = False
    """True when the clause replaces only the attack bonus, and the damage roll keeps the item's `damage_bonus`. The
    flaming sword's clauses are, because its page says "Grants an attack bonus". False on every other built-in
    clause.
    """
    while_lit: bool = False
    """True when the clause applies only while the weapon's flame burns, which
    [`AttackContext.lit`][osrlib.core.combat.AttackContext.lit] states. The flaming sword's clauses are, because its
    page lists them under "When flaming". False on every other built-in clause.
    """

    @model_validator(mode="after")
    def _targets_must_resolve(self) -> VersusBonus:
        if not self.categories and not self.template_ids:
            raise ValueError(f"versus clause {self.label!r} resolves no categories or template ids")
        return self


class UsableBy(_Model):
    """Which characters a magic item works for.

    [`usable_by_class`][osrlib.core.items.usable_by_class] checks a class against this
    model, and [`validate_equip`][osrlib.core.items.validate_equip] applies it to rods, wands,
    and miscellaneous items, rejecting with `items.equip.not_usable`.

    Enchanted swords, weapons, and armour stay at the default `all`: their pages print "per
    normal class restrictions", and those restrictions are the class's armour and weapon
    policies, applied to the mundane item underneath rather than here. A magic staff's
    usability decides who can use its powers. Who can wield it follows the class's weapon
    policy for the mundane staff, as [`validate_equip`][osrlib.core.items.validate_equip] says.
    """

    model_config = ConfigDict(frozen=True)

    kind: Literal["all", "classes", "caster"] = "all"
    """`"all"` for anything a character can use, `"classes"` to restrict to named classes, `"caster"` to restrict to
    spell casters of a kind.
    """
    class_ids: tuple[str, ...] = ()
    """The classes that may use it, when `kind` is `"classes"`, as ids from [`load_classes`][osrlib.data.load_classes].
    They're listed in [the class id index](https://mmacy.github.io/osrlib-python/reference/content-ids/classes/). Empty
    otherwise.
    """
    caster: Literal["arcane", "divine", "any"] | None = None
    """Which kind of caster may use it, when `kind` is `"caster"`: `"arcane"` (magic-users and elves), `"divine"`
    (clerics), or `"any"`. `None` otherwise. Wands are arcane-only. Each staff follows the rule on its page.
    """

    @model_validator(mode="after")
    def _shape_must_match_kind(self) -> UsableBy:
        if self.kind == "classes" and not self.class_ids:
            raise ValueError("a 'classes' usability names at least one class id")
        if (self.kind == "caster") != (self.caster is not None):
            raise ValueError("a caster kind is present exactly when the usability kind is 'caster'")
        return self


class MagicItemEffect(_Model):
    """The part of a magic item's behavior the engine resolves for you.

    An item whose page describes something the engine can execute has one of these. The rest
    have their page text in the template's `manual` field, for you to narrate and
    adjudicate yourself. `kind` selects which behavior runs, and the behavior reads the fields
    it needs, so most fields are empty on most items.

    Read `kind` to find out which behavior the engine runs for an item. Read `modifiers` to
    show what a worn item grants, since
    [`equipped_item_modifiers`][osrlib.core.items.equipped_item_modifiers] returns exactly
    those for every equipped always-active item.

    The kinds the compiled catalog uses are `worn_modifiers`, `potion`, `damage_area`,
    `condition_area`, `healing`, `save_or_die`, `on_hit_drain`, `striking`, `ward`,
    `regeneration`, `light`, `giant_strength`, and `weakness`.
    """

    model_config = ConfigDict(frozen=True)

    kind: str = Field(min_length=1)
    """Which behavior the engine runs for the item."""
    modifiers: tuple[ModifierSpec, ...] = ()
    """Stat modifiers the item grants. See [`ModifierSpec`][osrlib.core.effects.ModifierSpec]."""
    condition: str | None = None
    """The condition the item inflicts, for the behaviors that inflict one."""
    damage_dice: str | None = None
    """The damage it deals, as a dice expression."""
    heal_dice: str | None = None
    """The hit points it restores, as a dice expression."""
    element: str | None = None
    """The damage element, for example `"fire"`, for the target's immunity checks. On a `light` weapon, such as the
    flaming sword, it's the element of the weapon's damage while its flame burns, as
    [`damage_source_for`][osrlib.core.combat.damage_source_for] describes."""
    save_category: str | None = None
    """Which saving throw column the target rolls against."""
    save_on: Literal["negates", "half"] | None = None
    """What a successful save does: `"negates"` the effect entirely, or `"half"` the damage."""
    shape: str | None = None
    """What kind of area an area effect covers, like `"cone"` or `"sphere"`."""
    dimensions: Annotated[Mapping[str, int], FrozenMap] = FrozenMap()
    """The area's measurements in feet, keyed by name."""
    range_feet: int | None = None
    """How far the effect reaches."""
    duration_unit: str | None = None
    """The unit the duration counts in, for example `"turns"` or `"rounds"`."""
    duration_amount: int | None = None
    """A fixed duration, in `duration_unit`s."""
    duration_dice: str | None = None
    """A rolled duration, as a dice expression, in `duration_unit`s."""
    params: Annotated[Mapping[str, int | str | bool | tuple[int | str, ...]], FrozenMap] = FrozenMap()
    """Per-item scalars the behavior reads, keyed by name. A `save_or_die` item kills by poison when `poison` is
    the boolean `true`, as on the potion of poison, so *neutralize poison* can revive the character it kills. A
    string such as `"true"` doesn't count."""

    @field_validator("damage_dice", "heal_dice", "duration_dice")
    @classmethod
    def _dice_must_parse(cls, value: str | None) -> str | None:
        if value is not None:
            parse(value)
        return value


class ScrollCurse(_Model):
    """One of the cursed scroll's example curses.

    The SRD lists example curses a cursed scroll can have and leaves the choice to the
    referee. osrlib compiles them into the
    [`curses`][osrlib.core.items.MagicItemTemplate] field of the cursed scroll's template.
    In a session, when a character reads the cursed scroll, the engine picks one of them at
    random. The engine resolves the curses marked `wired`. The rest are prose for you to adjudicate.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    """The curse id, for example `"energy_drain"`."""
    name: str
    """The display name."""
    prose: str
    """The curse as its page prints it. Show this to the referee or the player."""
    wired: bool = False
    """True when the engine resolves the curse itself. In the compiled catalog these are energy drain, which takes a
    level, and slow healing, under which natural healing needs two days of rest instead of one and healing magic
    restores half, rounded down.
    False means the curse is only prose, and you decide what happens.
    """


class MagicItemTemplate(_Model):
    """A magic item, compiled from the generation tables and the per-item pages.

    Get one from [`MagicItemCatalog.get`][osrlib.core.items.MagicItemCatalog.get], or from
    [`magic_item_template`][osrlib.core.items.magic_item_template] when what you have is an
    instance. Templates are frozen and shared. In play, each
    copy is a [`MagicItemInstance`][osrlib.core.items.MagicItemInstance], which
    [`instantiate_magic_item`][osrlib.core.treasure.instantiate_magic_item] creates from a template.
    That function rolls the details that differ from copy to copy.

    A cursed item's penalty is a negative bonus, so the arithmetic is the same as for a good
    item. The cursed armour and cursed shield that set armour class to a fixed value use
    `ac_set` instead.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    """The catalog id, for example `"potion_of_healing"`. Get every id from
    [`load_magic_items`][osrlib.data.load_magic_items], or see [the magic item id
    index](https://mmacy.github.io/osrlib-python/reference/content-ids/magic-items/)."""
    name: str
    """The display name. Show this only once the instance is identified."""
    display_name: str = Field(default="", validate_default=True)
    """What to call one of these items in a sentence once the party knows what it is, like
    `"potion of healing"` or `"sword +1"`.

    It's lowercase unless a word is a proper noun or an abbreviation, like the `ESP` of
    `"potion of ESP"`, and it has no article, so put a number or an article in front of it. For
    enchanted ammunition it names one of the units that
    [`MagicItemInstance.quantity`][osrlib.core.items.MagicItemInstance.quantity] counts, so
    `"Arrows +1 (3d10 arrows)"` is `"arrow +1"`. Footwear and gloves are named as a pair, like
    `"pair of boots of speed"`, so a count reads "2 pairs of boots of speed".

    Like `name`, show it only once the instance is identified. Until then,
    [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] names the item by its masked name.

    A template you construct yourself that leaves it out gets its `name`.
    """
    display_name_plural: str = Field(default="", validate_default=True)
    """What to call two or more of these items, like `"potions of healing"` or `"swords +1"`.

    [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural] gives it to the players' client. A
    template you construct yourself that leaves it out gets `display_name` with the regular English ending on the word
    that names the item: the last word before the first `of`, `with`, or `vs`, a comma, a bonus like `+1`, a closing
    Roman numeral, or an opening parenthesis, or the last word when the name has none of them. So `"Idol of the drowned
    saint"` becomes `"Idols of the drowned saint"`, and `"Lantern (hooded)"` becomes `"Lanterns (hooded)"`. The ending
    is `s`, or `es` after `s`, `x`, `z`, `ch`, or `sh`, or `ies` in place of a `y` that follows a consonant, and `staff`
    becomes `staves` with its capital kept, so `"Staff of the Magi"` becomes `"Staves of the Magi"`. The connecting
    words count in any case, so `"Staff Of Power"` becomes `"Staves Of Power"`, and any spaces after the word stay after
    the ending. The compiled plural of every built-in template follows the same rule. Set it yourself when the name is
    already plural, like `"Torches (6)"`, or when the plural is irregular.
    """
    category: MagicItemCategory
    """What kind of item it is. See [`MagicItemCategory`][osrlib.core.items.MagicItemCategory]."""
    base_item_id: str | None = None
    """The mundane equipment id the enchantment overlays, for an enchanted sword, weapon, ammunition, or shield, and
    `"staff"` for every magic staff. Look it up with [`load_equipment`][osrlib.data.load_equipment] (ids listed in [the
    equipment id index](https://mmacy.github.io/osrlib-python/reference/content-ids/equipment/)). `None` for everything
    else, including generic enchanted armour, whose base is rolled for each copy on the *Magic Armour Type* table and
    recorded on the instance's `base_item_id`.
    """
    attack_bonus: int = 0
    """What the item adds to an attack roll. Negative when cursed. The staves of wizardry and snakes add 1."""
    damage_bonus: int = 0
    """What it adds to damage. Negative when cursed."""
    ac_bonus: int = 0
    """What it adds to the wearer's armour class. Negative when cursed."""
    ac_set: int | None = None
    """The armour class the item forces, on the descending scale, for the cursed armour and shield whose pages print
    `AC 9 [10]`. `None` on every other item.
    """
    ac_set_ascending: int | None = None
    """The same forced armour class on the ascending scale. When both are set, it is 19 minus `ac_set`."""
    versus: tuple[VersusBonus, ...] = ()
    """Bonuses against particular enemies. See [`VersusBonus`][osrlib.core.items.VersusBonus]."""
    cursed: bool = False
    """True when the item is cursed. In a session, the engine reveals the curse the first time a character uses
    the item. From then on the bearer can't take it off until the *remove curse* spell lifts the curse.
    """
    charges_dice: str | None = None
    """How many charges are in a new copy, as a dice expression, for a rod, staff, or wand. `None` for an item with no
    charges, like the staves of healing and snakes, whose pages say "Does not use charges".
    """
    quantity_dice: str | None = None
    """How many arrive at once, as a dice expression, for enchanted ammunition."""
    usable_by: UsableBy = UsableBy()
    """Who can use it. See [`UsableBy`][osrlib.core.items.UsableBy]."""
    always_active: bool = False
    """True when the item works while it's worn or wielded, with nothing to invoke."""
    effect: MagicItemEffect | None = None
    """What the engine resolves for the item. See [`MagicItemEffect`][osrlib.core.items.MagicItemEffect]. `None` for an
    item whose behavior is left to you, which has `manual` prose instead.
    """
    params: Annotated[Mapping[str, int | str | bool | tuple[int | str, ...]], FrozenMap] = FrozenMap()
    """Per-item scalars, keyed by name, for behaviors that read them. On a staff, `melee_class_ids` lists the classes
    that may wield it whatever their weapon policy says, once the staff is identified: the magic-user, on the staves of
    power, striking, and wizardry. `manual_powers` is true on a staff that strikes and has other powers, which the
    session leaves to the referee in `manual`: the staves of power and wizardry. A use of such a staff that strikes no
    group is one of those powers. `read_aloud` is true on a scroll that works by being read aloud, the spell scrolls
    and the protection scrolls, and a silenced member can't put one to work.
    """
    manual: tuple[str, ...] = ()
    """The item's page text, for the parts you adjudicate yourself. Show these lines to the referee."""
    weight_coins: int = Field(default=0, ge=0)
    """The weight of one item in coins, for the potions, scrolls, rods, staves, and wands that weigh as treasure. The
    figure comes from the [`TreasureWeight`][osrlib.core.items.TreasureWeight] rows. 0 on every other item: an
    enchanted weapon or suit of armour weighs as its mundane base item (see
    [`equipment_weight_coins`][osrlib.core.items.equipment_weight_coins]), and the SRD gives rings and miscellaneous
    items no weight.
    """
    hoard_recipe: tuple[TreasureEntry, ...] = ()
    """The treasure a map leads to, as printed treasure entries. See
    [`TreasureEntry`][osrlib.core.treasure.TreasureEntry]. Empty on everything but a treasure map. Generate the hoard
    with [`generate_treasure_entries`][osrlib.core.treasure.generate_treasure_entries].
    """
    curses: tuple[ScrollCurse, ...] = ()
    """The cursed scroll's example curses. See [`ScrollCurse`][osrlib.core.items.ScrollCurse]. Empty on every other
    item.
    """
    overrides_applied: tuple[str, ...] = ()
    """Which fields were corrected when this item was compiled from the SRD text, as dotted paths. Empty when none were.
    osrlib doesn't read it during play.
    """

    @field_validator("display_name")
    @classmethod
    def _display_name_defaults_to_name(cls, value: str, info: ValidationInfo) -> str:
        return value or info.data.get("name", "")

    @field_validator("display_name_plural")
    @classmethod
    def _plural_defaults_to_regular_ending(cls, value: str, info: ValidationInfo) -> str:
        return value or _item_plural(info.data.get("display_name", ""))

    @model_validator(mode="after")
    def _forced_armour_class_presentations_agree(self) -> MagicItemTemplate:
        problem = _armour_class_disagreement(self.ac_set, self.ac_set_ascending, names=("ac_set", "ac_set_ascending"))
        if problem:
            raise ValueError(f"{self.id}: {problem}")
        return self

    @field_validator("charges_dice", "quantity_dice")
    @classmethod
    def _dice_must_parse(cls, value: str | None) -> str | None:
        if value is not None:
            parse(value)
        return value


class MagicSubTableRow(_Model):
    """One outcome of a magic item generation sub-table, with the item it yields and the rolls that select it.

    The rules print two probability columns for every generation table, B for Basic play and
    X for Expert, and osrlib calls the choice between them the tier. The two columns index the
    same list of outcomes independently, so a row can sit in the X column without appearing
    in the B column at all.

    You rarely read a row yourself:
    [`generate_magic_item`][osrlib.core.treasure.generate_magic_item] rolls one and hands
    the result to
    [`instantiate_magic_item`][osrlib.core.treasure.instantiate_magic_item]. Read rows when
    you're showing a referee what a table can produce.
    """

    model_config = ConfigDict(frozen=True)

    item_ids: tuple[str, ...] = Field(min_length=1)
    """What the row yields, as ids you look up with [`load_magic_items`][osrlib.data.load_magic_items] (listed in
    [the magic item id index](https://mmacy.github.io/osrlib-python/reference/content-ids/magic-items/)). One id
    usually, two for the armour rows that come with a shield.
    """
    basic_value: int | None = None
    """The single face of the sub-table's small die that selects this row in the B column. `None` when the printed cell
    is blank, which means the B column can't produce this row.
    """
    expert_min: int = Field(ge=1, le=100)
    """The lowest d% roll that selects this row in the X column."""
    expert_max: int = Field(ge=1, le=100)
    """The highest, with a printed `00` read as 100. The X bands are contiguous and cover the whole d%."""
    params: Annotated[Mapping[str, int | str | bool | tuple[int | str, ...]], FrozenMap] = FrozenMap()
    """Generation values that replace the template's for this row, keyed by name: the quantity dice a printed band gives
    for arrows and bolts (`quantity_dice`), a fixed quantity for the B column (`basic_quantity_fixed`), and the wish
    count for a ring of wishes (`wish_count_dice`).
    [`instantiate_magic_item`][osrlib.core.treasure.instantiate_magic_item] takes them as its `params`.
    """


class MagicSubTable(_Model):
    """One magic item type's generation table, with everything that type can produce and the rolls that produce it.

    There's one of these for each type of the master *Magic Item Type* table. Get the one
    you want with
    [`MagicItemCatalog.sub_table`][osrlib.core.items.MagicItemCatalog.sub_table].

    The rules print two columns, B for Basic play and X for Expert, and osrlib calls the
    choice between them the tier. The B column is a small die whose faces reach only part
    of the outcome list. The X column is a d% covering all of it. Roll on the table with
    [`row_for_basic`][osrlib.core.items.MagicSubTable.row_for_basic] or
    [`row_for_expert`][osrlib.core.items.MagicSubTable.row_for_expert], depending on the
    tier. Or let [`generate_magic_item`][osrlib.core.treasure.generate_magic_item] pick the
    type, roll the sub-table, and create the item.
    """

    model_config = ConfigDict(frozen=True)

    category: MagicItemType
    """The type on the master *Magic Item Type* table that this table generates. See
    [`MagicItemType`][osrlib.core.treasure.MagicItemType].
    """
    basic_die: int = Field(ge=2)
    """How many sides the B column's die has, for example 8 for a d8."""
    rows: tuple[MagicSubTableRow, ...] = Field(min_length=1)
    """The outcomes, in printed order. See [`MagicSubTableRow`][osrlib.core.items.MagicSubTableRow]."""

    @model_validator(mode="after")
    def _columns_must_cover_their_dice(self) -> MagicSubTable:
        expected = 1
        for row in self.rows:
            if row.expert_min != expected:
                raise ValueError(f"{self.category} expert bands must be contiguous from 01")
            expected = row.expert_max + 1
        if expected != 101:
            raise ValueError(f"{self.category} expert bands must cover the whole d%")
        basic_values = [row.basic_value for row in self.rows if row.basic_value is not None]
        if basic_values != list(range(1, self.basic_die + 1)):
            raise ValueError(f"{self.category} basic column must cover 1-{self.basic_die} in order")
        return self

    def row_for_basic(self, roll: int) -> MagicSubTableRow:
        """Return the row a Basic-tier roll of the table's small die selects.

        Call this when you're rolling a table by hand and the game is at the Basic tier. For
        the Expert tier call
        [`row_for_expert`][osrlib.core.items.MagicSubTable.row_for_expert]. Roll the die
        yourself, from the treasure stream, so the draw is part of the reproducible sequence.

        Args:
            roll: The die result, 1 through `basic_die`.

        Returns:
            The selected row.

        Raises:
            ValueError: If no row has that face, which includes every roll outside the
                die's range.

        Examples:
            ```python
            from osrlib.core.treasure import MagicItemType
            from osrlib.data import load_magic_items

            potions = load_magic_items().sub_table(MagicItemType.POTION)
            print(potions.basic_die, potions.row_for_basic(1).item_ids)
            # 8 ('potion_of_diminution',)
            ```
        """
        for row in self.rows:
            if row.basic_value == roll:
                return row
        raise ValueError(f"{self.category} basic roll must be 1-{self.basic_die}, got {roll}")

    def row_for_expert(self, roll: int) -> MagicSubTableRow:
        """Return the row an Expert-tier d% roll selects.

        The X column covers the whole d%, so every roll from 1 to 100 selects a row. For the
        Basic tier call [`row_for_basic`][osrlib.core.items.MagicSubTable.row_for_basic].

        Args:
            roll: The d% result, 1 to 100, with a rolled `00` passed as 100.

        Returns:
            The selected row.

        Raises:
            ValueError: If the roll is outside 1 to 100.

        Examples:
            ```python
            from osrlib.core.treasure import MagicItemType
            from osrlib.data import load_magic_items

            potions = load_magic_items().sub_table(MagicItemType.POTION)
            print(potions.row_for_expert(1).item_ids)
            # ('potion_of_clairaudience',)
            ```
        """
        for row in self.rows:
            if row.expert_min <= roll <= row.expert_max:
                return row
        raise ValueError(f"{self.category} expert roll must be 1-100, got {roll}")


class ArmourTypeRow(_Model):
    """One band of the *Magic Armour Type* table, which gives the mundane armour a generated suit is made of.

    The bands are in [`MagicArmourTypeTable.rows`][osrlib.core.items.MagicArmourTypeTable].
    [`MagicArmourTypeTable.base_for_roll`][osrlib.core.items.MagicArmourTypeTable.base_for_roll]
    reads them for a d8 roll, so read a band directly only to show the table.
    """

    model_config = ConfigDict(frozen=True)

    roll_min: int = Field(ge=1, le=8)
    """The lowest d8 result in this band."""
    roll_max: int = Field(ge=1, le=8)
    """The highest d8 result in this band."""
    base_item_id: str
    """The mundane armour the band yields, for example `"chainmail"`. Look it up with
    [`load_equipment`][osrlib.data.load_equipment], or see [the equipment id
    index](https://mmacy.github.io/osrlib-python/reference/content-ids/equipment/)."""


class MagicArmourTypeTable(_Model):
    """The *Magic Armour Type* table, which gives the mundane armour a generated suit of `Armour +N` is made of.

    An `Armour +N` template has no mundane base item, so
    [`instantiate_magic_item`][osrlib.core.treasure.instantiate_magic_item] rolls this d8 to
    pick one and records it on the instance's `base_item_id`. Roll it yourself with
    [`base_for_roll`][osrlib.core.items.MagicArmourTypeTable.base_for_roll] only when you
    are placing armour by hand and want the same distribution.
    """

    model_config = ConfigDict(frozen=True)

    rows: tuple[ArmourTypeRow, ...] = Field(min_length=1)
    """The bands, in order, covering the whole d8. See [`ArmourTypeRow`][osrlib.core.items.ArmourTypeRow]."""

    @model_validator(mode="after")
    def _rows_cover_the_d8(self) -> MagicArmourTypeTable:
        expected = 1
        for row in self.rows:
            if row.roll_min != expected:
                raise ValueError("armour type rows must be contiguous from 1")
            expected = row.roll_max + 1
        if expected != 9:
            raise ValueError("armour type rows must cover the whole d8")
        return self

    def base_for_roll(self, roll: int) -> str:
        """Return the mundane armour a d8 roll makes a generated suit out of.

        Args:
            roll: The d8 result, 1 to 8.

        Returns:
            The mundane armour id, one of `"leather"`, `"chainmail"`, or `"plate_mail"` in the
            compiled table. Look it up with
            [`EquipmentCatalog.get`][osrlib.core.items.EquipmentCatalog.get].

        Raises:
            ValueError: If the roll is outside 1 to 8.

        Examples:
            ```python
            from osrlib.data import load_magic_items

            table = load_magic_items().armour_type
            print(table.base_for_roll(1), table.base_for_roll(8))
            # leather plate_mail
            ```
        """
        for row in self.rows:
            if row.roll_min <= roll <= row.roll_max:
                return row.base_item_id
        raise ValueError(f"armour type roll must be 1-8, got {roll}")


class ScrollSpellLevelRow(_Model):
    """One row of the *Random Scroll Spell Level* table, with the rolls that select it and the spell level it gives.

    The B column here is bands of a d6 rather than single faces, and its bounds are `None`
    on the rows only the X column can reach.
    """

    model_config = ConfigDict(frozen=True)

    basic_min: int | None = None
    """The lowest d6 result in this row's B band, or `None` when the row is Expert-only."""
    basic_max: int | None = None
    """The highest d6 result in the row's B band, or `None` when the row is Expert-only."""
    expert_min: int = Field(ge=1, le=100)
    """The lowest d% result in this row's X band."""
    expert_max: int = Field(ge=1, le=100)
    """The highest d% result in the row's X band."""
    arcane_level: int = Field(ge=1, le=6)
    """The spell level this row gives a magic-user scroll."""
    divine_level: int = Field(ge=1, le=5)
    """The spell level it gives a cleric scroll. Clerics have no sixth-level spells, so the last row gives them a
    fifth-level one.
    """


class ScrollSpellLevelTable(_Model):
    """The *Random Scroll Spell Level* table, which gives the level of each spell on a generated scroll.

    [`instantiate_magic_item`][osrlib.core.treasure.instantiate_magic_item] rolls this once
    per spell on a scroll, then picks a spell of that level from the scroll's spell list,
    cleric or magic-user.
    Roll it yourself with
    [`level_for_basic`][osrlib.core.items.ScrollSpellLevelTable.level_for_basic] or
    [`level_for_expert`][osrlib.core.items.ScrollSpellLevelTable.level_for_expert] when you
    are writing a scroll by hand.
    """

    model_config = ConfigDict(frozen=True)

    rows: tuple[ScrollSpellLevelRow, ...] = Field(min_length=1)
    """The rows, in printed order. See [`ScrollSpellLevelRow`][osrlib.core.items.ScrollSpellLevelRow]."""

    @model_validator(mode="after")
    def _columns_cover_their_dice(self) -> ScrollSpellLevelTable:
        expected = 1
        for row in self.rows:
            if row.expert_min != expected:
                raise ValueError("scroll spell level expert bands must be contiguous from 01")
            expected = row.expert_max + 1
        if expected != 101:
            raise ValueError("scroll spell level expert bands must cover the whole d%")
        expected = 1
        for row in self.rows:
            if row.basic_min is None:
                continue
            if row.basic_min != expected:
                raise ValueError("scroll spell level basic bands must be contiguous from 1")
            expected = (row.basic_max or 0) + 1
        if expected != 7:
            raise ValueError("scroll spell level basic bands must cover the whole d6")
        return self

    def level_for_basic(self, roll: int, *, divine: bool) -> int:
        """Return the spell level a Basic-tier d6 roll gives.

        Args:
            roll: The d6 result, 1 to 6.
            divine: True for a cleric scroll, False for a magic-user scroll.

        Returns:
            The spell level. Pass it to
            [`SpellCatalog.by_list`][osrlib.core.spells.SpellCatalog.by_list] to get the
            spells you can choose among.

        Raises:
            ValueError: If the roll is outside 1 to 6.

        Examples:
            ```python
            from osrlib.data import load_magic_items

            table = load_magic_items().scroll_spell_levels
            print(table.level_for_basic(1, divine=False), table.level_for_basic(6, divine=True))
            # 1 3
            ```
        """
        for row in self.rows:
            if row.basic_min is not None and row.basic_min <= roll <= (row.basic_max or 0):
                return row.divine_level if divine else row.arcane_level
        raise ValueError(f"scroll spell level basic roll must be 1-6, got {roll}")

    def level_for_expert(self, roll: int, *, divine: bool) -> int:
        """Return the spell level an Expert-tier d% roll gives.

        The X column also reaches spell levels 4 and up, which the B column can't.

        Args:
            roll: The d% result, 1 to 100.
            divine: True for a cleric scroll, False for a magic-user scroll.

        Returns:
            The spell level.

        Raises:
            ValueError: If the roll is outside 1 to 100.

        Examples:
            ```python
            from osrlib.data import load_magic_items

            table = load_magic_items().scroll_spell_levels
            print(table.level_for_expert(100, divine=False), table.level_for_expert(100, divine=True))
            # 6 5
            ```
        """
        for row in self.rows:
            if row.expert_min <= roll <= row.expert_max:
                return row.divine_level if divine else row.arcane_level
        raise ValueError(f"scroll spell level roll must be 1-100, got {roll}")


class SwordCommunicationRow(_Model):
    """How a sentient sword of a given intelligence communicates, from the *Communication* table.

    There's one row per intelligence score, in
    [`SentientSwordTables.communication`][osrlib.core.items.SentientSwordTables].
    [`instantiate_magic_item`][osrlib.core.treasure.instantiate_magic_item] reads the row for
    the sword's intelligence and copies it onto the sword's
    [`SwordSentience`][osrlib.core.items.SwordSentience]. Read the rows directly only to show
    the table or to write a sword by hand.
    """

    model_config = ConfigDict(frozen=True)

    int_score: int = Field(ge=7, le=12)
    """The sword's intelligence, 7 to 12."""
    reading: bool
    """True when the sword can read. In the compiled table, swords of intelligence 11 and 12 can."""
    communication: str
    """How it makes itself understood: `"empathy"` for a sword that only sends feelings, `"speech"` for one that talks.
    osrlib rolls languages only for a speaking sword.
    """


class SwordPowersRow(_Model):
    """How many powers a sentient sword of a given intelligence has, from the *Powers* table.

    There's one row per intelligence score, in
    [`SentientSwordTables.powers`][osrlib.core.items.SentientSwordTables].
    [`instantiate_magic_item`][osrlib.core.treasure.instantiate_magic_item] reads the row for
    the sword's intelligence and rolls that many powers on the sensory and extraordinary
    tables. Read the rows directly only to show the table or to write a sword by hand.
    """

    model_config = ConfigDict(frozen=True)

    int_score: int = Field(ge=7, le=12)
    """The sword's intelligence, 7 to 12."""
    sensory: int = Field(ge=0)
    """How many sensory powers it gets, the ones that detect things."""
    extraordinary: int = Field(ge=0)
    """How many extraordinary powers it gets, the ones that do things. In the compiled table, only intelligence 12 gets
    one."""


class SwordTableBand(_Model):
    """One band of a sentient sword roll table, whose result is either an outcome or an instruction to roll again.

    The sentient sword roll tables share this structure: a roll range and a result. The result is usually
    a value, like an alignment or the id of a power, and sometimes an instruction:
    `roll_twice` on the language and both power tables, `roll_thrice` on an extraordinary
    result of `00`, and `roll_extraordinary` on a high sensory roll, which trades the
    sensory power for an extraordinary one.
    [`instantiate_magic_item`][osrlib.core.treasure.instantiate_magic_item] resolves the
    instructions for you when it rolls up a sword. Read the bands yourself only to show a
    referee the table.
    """

    model_config = ConfigDict(frozen=True)

    roll_min: int = Field(ge=1)
    """The lowest roll in this band."""
    roll_max: int = Field(ge=1)
    """The highest roll in this band."""
    result: str = Field(min_length=1)
    """What the band yields: an alignment, a language count, a power id, or one of the instructions above."""


class SwordPower(_Model):
    """One power a sentient sword can have.

    Each power is text for you to adjudicate. osrlib rolls which powers a sword has and
    leaves what they do to the referee. Look one up by id with
    [`SentientSwordTables.power`][osrlib.core.items.SentientSwordTables.power], and show
    `prose` to the referee.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    """The power id, for example `"detect_magic"`. This is what a sword's
    [`SwordSentience`][osrlib.core.items.SwordSentience] records.
    """
    name: str
    """The display name."""
    prose: str
    """The power as its page prints it."""
    extraordinary: bool = False
    """True for an extraordinary power, False for a sensory one. The two are rolled on separate tables."""
    duplicates_allowed: bool = False
    """True when rolling the same power twice means something, so the roll stands instead of being re-rolled."""


class SentientSwordTables(_Model):
    """Every table that goes into rolling up a sentient sword.

    [`instantiate_magic_item`][osrlib.core.treasure.instantiate_magic_item] runs these for
    you whenever it creates a sword, in the order the rules print them. First comes a
    1-in-20 check for a sword with a special purpose, which is always sentient, with
    intelligence 12 and ego 12. Any other sword has a 30% chance of sentience. A sentient
    sword then rolls intelligence on 1d6+6, then communication, languages, alignment, and
    powers, and finally ego on 1d12. The result is a
    [`SwordSentience`][osrlib.core.items.SwordSentience] on the instance.

    Read these tables directly when you're writing a sword by hand and want the printed
    odds.
    """

    model_config = ConfigDict(frozen=True)

    communication: tuple[SwordCommunicationRow, ...]
    """How a sword of each intelligence communicates. See
    [`SwordCommunicationRow`][osrlib.core.items.SwordCommunicationRow].
    """
    languages: tuple[SwordTableBand, ...]
    """How many languages a speaking sword knows."""
    alignment: tuple[SwordTableBand, ...]
    """The sword's alignment."""
    powers: tuple[SwordPowersRow, ...]
    """How many powers a sword of each intelligence has. See [`SwordPowersRow`][osrlib.core.items.SwordPowersRow]."""
    sensory_bands: tuple[SwordTableBand, ...]
    """Which sensory power a roll yields."""
    extraordinary_bands: tuple[SwordTableBand, ...]
    """Which extraordinary power a roll yields."""
    powers_catalog: tuple[SwordPower, ...]
    """Every power, with its text. See [`SwordPower`][osrlib.core.items.SwordPower]."""
    special_purposes: tuple[SwordTableBand, ...]
    """The purposes a special sword can be made for, like slaying a kind of creature."""
    special_purpose_prose: str = ""
    """The rule for the extra power a special sword brings to bear on its purpose. Show it to the referee."""
    alignment_touch_prose: str = ""
    """The rule for the damage a sword deals to a bearer of the wrong alignment, which is also the only way to learn its
    alignment. Show it to the referee. The engine doesn't apply it.
    """

    def power(self, power_id: str) -> SwordPower:
        """Return the power with `power_id`.

        Use it to turn the ids on a sword's
        [`SwordSentience`][osrlib.core.items.SwordSentience] into names and text you can show.

        Args:
            power_id: The power id, for example `"detect_magic"`, as recorded on a sword's
                sentience.

        Returns:
            The power.

        Raises:
            ValueError: If no power has that id.

        Examples:
            ```python
            from osrlib.data import load_magic_items

            tables = load_magic_items().sentient_swords
            print(tables.power("detect_magic").name)
            # Detect Magic
            ```
        """
        for power in self.powers_catalog:
            if power.id == power_id:
                return power
        raise ValueError(f"unknown sword power {power_id!r}")


class MagicItemCatalog(_Model):
    """The whole magic item list, with the tables that generate from it.

    Call [`load_magic_items`][osrlib.data.load_magic_items] to get the compiled catalog. It's
    frozen, and every call returns the same cached object. Look up an item by id with
    [`get`][osrlib.core.items.MagicItemCatalog.get], and a type's generation table with
    [`sub_table`][osrlib.core.items.MagicItemCatalog.sub_table]. Treasure generation in
    [`osrlib.core.treasure`][osrlib.core.treasure] loads this catalog itself, so you need it
    only to read items, not to generate them.

    Magic item ids never collide with equipment ids, so a single id refers to one thing across
    both catalogs. An adventure can't bundle magic item templates. It places the compiled
    ones.
    """

    model_config = ConfigDict(frozen=True)

    items: tuple[MagicItemTemplate, ...]
    """Every magic item template."""
    sub_tables: tuple[MagicSubTable, ...]
    """One generation table per type on the master *Magic Item Type* table. See
    [`MagicSubTable`][osrlib.core.items.MagicSubTable].
    """
    armour_type: MagicArmourTypeTable
    """What a generated suit of enchanted armour is made of. See
    [`MagicArmourTypeTable`][osrlib.core.items.MagicArmourTypeTable].
    """
    scroll_spell_levels: ScrollSpellLevelTable
    """Which spell level each spell on a generated scroll is. See
    [`ScrollSpellLevelTable`][osrlib.core.items.ScrollSpellLevelTable].
    """
    sentient_swords: SentientSwordTables
    """The tables for rolling up a sentient sword.
    See [`SentientSwordTables`][osrlib.core.items.SentientSwordTables]."""

    @model_validator(mode="after")
    def _ids_unique_and_rows_resolve(self) -> MagicItemCatalog:
        ids = [template.id for template in self.items]
        if len(set(ids)) != len(ids):
            raise ValueError("magic item ids must be unique")
        known = set(ids)
        for sub_table in self.sub_tables:
            for row in sub_table.rows:
                for item_id in row.item_ids:
                    if item_id not in known:
                        raise ValueError(f"{sub_table.category} row references unknown item {item_id!r}")
        return self

    def get(self, item_id: str) -> MagicItemTemplate:
        """Return the magic item template with `item_id`.

        Use it to turn an id into an item: the `template_id` on a
        [`MagicItemInstance`][osrlib.core.items.MagicItemInstance] (for which
        [`magic_item_template`][osrlib.core.items.magic_item_template] is the shorthand), an id
        an adventure places, or an id you're generating from. Lookup is a scan, so hoist it out
        of a hot loop.

        Args:
            item_id: A magic item id from
                [`load_magic_items`][osrlib.data.load_magic_items], for example
                `"potion_of_healing"`. The ids are listed in
                [the magic item id index](https://mmacy.github.io/osrlib-python/reference/content-ids/magic-items/).

        Returns:
            The template.

        Raises:
            ValueError: If no item has that id.

        Examples:
            ```python
            from osrlib.data import load_magic_items

            potion = load_magic_items().get("potion_of_healing")
            print(potion.name, potion.category, potion.weight_coins)
            # Potion of Healing potion 10
            ```
        """
        for template in self.items:
            if template.id == item_id:
                return template
        raise ValueError(f"unknown magic item id {item_id!r}")

    def sub_table(self, category: MagicItemType) -> MagicSubTable:
        """Return the generation table for one type of the master *Magic Item Type* table.

        Call it when you're rolling a type's table yourself. When you want a whole item rolled,
        call [`generate_magic_item`][osrlib.core.treasure.generate_magic_item] instead, which
        rolls the master table, this one, and the item's details.

        The master table's rod, staff, and wand row covers three catalog categories, and passing
        `ROD_STAFF_WAND` returns the one table that produces all three.

        Args:
            category: The type on the master *Magic Item Type* table. See
                [`MagicItemType`][osrlib.core.treasure.MagicItemType].

        Returns:
            The sub-table.

        Raises:
            ValueError: If no sub-table covers that type.

        Examples:
            ```python
            from osrlib.core.treasure import MagicItemType
            from osrlib.data import load_magic_items

            devices = load_magic_items().sub_table(MagicItemType.ROD_STAFF_WAND)
            print(devices.basic_die, devices.row_for_basic(1).item_ids)
            # 6 ('rod_of_cancellation',)
            ```
        """
        for sub_table in self.sub_tables:
            if sub_table.category is category:
                return sub_table
        raise ValueError(f"no sub-table for category {category!r}")


class SwordSentience(_Model):
    """A sentient sword's mind, alignment, and powers.

    [`instantiate_magic_item`][osrlib.core.treasure.instantiate_magic_item] rolls it once when it creates the
    sword, and it doesn't change after that. It's the `sentience` field of the sword's
    [`MagicItemInstance`][osrlib.core.items.MagicItemInstance]. Most swords have none, and
    the field is `None` for those. Pass the sword to
    [`sword_control_check`][osrlib.core.items.sword_control_check] to find out whether it
    takes charge of its wielder.
    """

    model_config = ConfigDict(frozen=True)

    intelligence: int = Field(ge=7, le=12)
    """The sword's intelligence, 7 to 12. It sets how the sword communicates and how many powers it has."""
    ego: int = Field(ge=1, le=12)
    """The sword's ego, 1 to 12, or 12 for a sword of special purpose. In a contest of wills, the sword's total starts
    from its intelligence plus its ego.
    """
    communication: str
    """How it makes itself understood: `"empathy"` or `"speech"`."""
    reading: bool
    """True when the sword can read."""
    alignment: str
    """The sword's alignment, as a lowercase name. A bearer of a different alignment takes damage for holding it, which
    the rules leave to the referee to apply.
    """
    languages: int = Field(default=0, ge=0)
    """How many languages a speaking sword knows. 0 for an empathic sword."""
    sensory_powers: tuple[str, ...] = ()
    """The ids of its sensory powers, the ones that detect things. Look them up with
    [`SentientSwordTables.power`][osrlib.core.items.SentientSwordTables.power].
    """
    extraordinary_powers: tuple[str, ...] = ()
    """The ids of its extraordinary powers, the ones that do things. Look them up the same way."""
    special_purpose: str | None = None
    """What the sword was made to do, for example `"chaotic_creatures"`, or `None` for a sword with no special
    purpose."""


class MagicItemInstance(_Model):
    """One magic item a character has, with everything that differs from copy to copy.

    Templates are shared and frozen. This is the copy in play, and it's mutable. Treasure
    generation makes them
    ([`instantiate_magic_item`][osrlib.core.treasure.instantiate_magic_item] and
    [`generate_magic_item`][osrlib.core.treasure.generate_magic_item]), an
    [`Inventory`][osrlib.core.items.Inventory] contains them, and
    [`magic_item_template`][osrlib.core.items.magic_item_template] gets you back to the
    template behind one.

    An instance starts unidentified, and a player-facing view shows it as an unknown item
    until it's identified. In a session, the engine identifies it the first time a character
    uses it: drinks the potion, swings the sword, or puts on the ring. A referee can also
    identify it with [`IdentifyItem`][osrlib.crawl.commands.IdentifyItem]. The engine reveals a
    cursed item's curse at the same moment. From then on the bearer can't take it off until the *remove curse* spell
    lifts the curse, and [`unequip`][osrlib.core.items.unequip] raises a `ValueError` whose
    message includes `items.curse.stuck`.

    Constructing an instance raises `pydantic.ValidationError` when play couldn't use it, so `model_validate` refuses
    a character, a party, or a save that contains one. It refuses an instance whose `template_id` isn't in
    [`load_magic_items`][osrlib.data.load_magic_items], whose `base_item_id` isn't empty and isn't in
    [`load_equipment`][osrlib.data.load_equipment], or whose `state` has a `drains_remaining` that's a boolean or
    that `int()` can't read,
    as a hit with an energy-drain sword reads it.
    """

    model_config = ConfigDict(validate_assignment=True)

    @model_validator(mode="after")
    def _play_can_use(self) -> MagicItemInstance:
        from osrlib.data import load_equipment, load_magic_items

        # Play looks both ids up in the built-in catalogs. An adventure can't add a magic item, and every base item
        # lookup reads the built-in equipment. An empty base_item_id reads as none there, so the template's applies.
        load_magic_items().get(self.template_id)
        if self.base_item_id:
            load_equipment().get(self.base_item_id)
        _drains_remaining(self)
        return self

    instance_type: Literal["magic_item"] = "magic_item"
    """Always `"magic_item"`. This field distinguishes it from a mundane
    [`ItemInstance`][osrlib.core.items.ItemInstance] when both are stored in one list.
    """
    instance_id: str
    """The id of this copy, for example `"magic-item-0003"`, allocated by
    [`IdAllocator`][osrlib.core.monsters.IdAllocator]. Commands that act on a magic item identify it by this, not by its
    template id.
    """
    template_id: str
    """Which item it is. Get its template with
    [`magic_item_template`][osrlib.core.items.magic_item_template]. Every id is in
    [`load_magic_items`][osrlib.data.load_magic_items] and in [the magic item id
    index](https://mmacy.github.io/osrlib-python/reference/content-ids/magic-items/)."""
    charges_remaining: int | None = None
    """How many charges are left in a rod, staff, or wand, or `None` for an item that has no charges. Keep this out of
    the player's view: in the tabletop rules a charge count can't be discovered.
    """
    quantity: int = Field(default=1, ge=0)
    """How many the stack contains, for enchanted ammunition. A stack at 0 is spent and no longer counts as carried."""
    identified: bool = False
    """True once the party knows what the item is. A player-facing view masks an unidentified item's name and
    properties.
    """
    cursed_revealed: bool = False
    """True once the engine has revealed the curse. From then on the item can't be unequipped or given away until the
    *remove curse* spell lifts the curse, which sets this back to False.
    """
    base_item_id: str | None = None
    """The mundane item underneath an enchanted weapon, arrow, suit of armour, or staff. Look it up with
    [`load_equipment`][osrlib.data.load_equipment] (ids listed in [the equipment id
    index](https://mmacy.github.io/osrlib-python/reference/content-ids/equipment/)). For generic enchanted armour, this
    is what the *Magic Armour Type* roll chose.
    """
    sentience: SwordSentience | None = None
    """The sword's mind, for a sentient sword. See [`SwordSentience`][osrlib.core.items.SwordSentience]. `None` on
    everything else.
    """
    state: dict[str, int | str | bool | tuple[int | str, ...]] = {}
    """State specific to this copy, keyed by name: the effects a worn item has attached, an energy-drain sword's
    remaining drains, a ring of wishes' remaining wishes, the day a staff of healing last healed each target, the
    spells left on a scroll.
    """


def _drains_remaining(instance: MagicItemInstance) -> int:
    """Return how many drains an energy-drain sword has left, as `int()` reads its state, or 0 without the key.

    Raises:
        ValueError: If `int()` can't read the value. The message names the key.
    """
    return _whole_number_param(instance.state, "drains_remaining")


def _scroll_spells(instance: MagicItemInstance) -> tuple[str, ...]:
    """Return the spell ids left on a scroll, or none when its `spells` state isn't a list.

    Every reader of a scroll's spells reads them through this, the views and the reads in and out of a battle alike,
    so a scroll whose state contains a word or a number reads as spent everywhere.
    """
    inscribed = instance.state.get("spells", ())
    return tuple(str(spell) for spell in inscribed) if isinstance(inscribed, tuple) else ()


class ItemInstance(_Model):
    """A stack of mundane items a character has.

    [`purchase`][osrlib.core.items.purchase] makes one. Construct one yourself to give a
    character an item without charging for it, and add it to their
    [`Inventory`][osrlib.core.items.Inventory]. Unlike a magic item, a mundane instance has
    no instance id. Its template identifies it, so two stacks of the same item are
    interchangeable.
    """

    model_config = ConfigDict(validate_assignment=True)

    instance_type: Literal["item"] = "item"
    """Always `"item"`."""
    template: ItemTemplate
    """The item itself, one of the four equipment templates. See [`ItemTemplate`][osrlib.core.items.ItemTemplate]. The
    whole template is embedded rather than referenced by id, so an instance of an item an adventure bundled stays
    readable without that adventure.

    [`GameSession`][osrlib.crawl.session.GameSession] copies the display names for the same ID from
    [`GameSession.effective_equipment`][osrlib.crawl.session.GameSession.effective_equipment] or from
    the saved equipment definitions for other adventures.
    It does this to every stack a party member or an NPC adventurer carries when the session starts, when
    [`load_game`][osrlib.persistence.load_game] restores it, and when [`AddMember`][osrlib.crawl.commands.AddMember]
    adds a member. Only `display_name` and `display_name_plural` change, with the entries of `overrides_applied` that
    name those two fields, which record where the names came from. The rest of the template is rules data that travels
    with the character. So a stack from a save or a party document that osrlib 2.7.0 wrote, whose
    template has no display names, is named as the catalog names it, in the views and in the next save. A template
    with no matching definition retains its display names.
    """
    quantity: int = Field(default=1, ge=1)
    """How many units the stack contains, counting individual items rather than lots: buying one lot of torches gives
    you one instance of quantity 6.
    """


class Coins(_Model):
    """A fixed pile of coins, like generated treasure, the contents of a chest, or a pile dropped on the floor.

    Frozen, unlike the [`CoinPurse`][osrlib.core.items.CoinPurse] a character carries.
    [`generate_treasure`][osrlib.core.treasure.generate_treasure] returns its coins in this
    form, and a dungeon feature contains its coins this way until someone picks them up. To
    give the coins to a character, add each denomination to their purse.
    """

    model_config = ConfigDict(frozen=True)

    pp: int = Field(default=0, ge=0)
    """Platinum pieces, worth 5 gp each."""
    gp: int = Field(default=0, ge=0)
    """Gold pieces."""
    ep: int = Field(default=0, ge=0)
    """Electrum pieces, worth half a gold piece each."""
    sp: int = Field(default=0, ge=0)
    """Silver pieces, ten to the gold piece."""
    cp: int = Field(default=0, ge=0)
    """Copper pieces, a hundred to the gold piece."""

    @property
    def total_coins(self) -> int:
        """How many coins are in the pile, whatever they are worth.

        This is also its weight in coins, since every coin weighs 1 whatever its metal.

        Returns:
            The number of coins.
        """
        return self.pp + self.gp + self.ep + self.sp + self.cp

    @property
    def value_cp(self) -> int:
        """What the pile is worth in copper pieces.

        osrlib does coin arithmetic in copper, because totalling a mixed pile in gold would lose
        the odd silver and copper to rounding.

        Returns:
            The value in copper pieces.
        """
        return sum(getattr(self, denomination) * value for denomination, value in COIN_VALUES_CP.items())

    @property
    def value_gp(self) -> int:
        """What the pile is worth in whole gold pieces, rounding down.

        The experience award for treasure is 1 XP per gold piece of value.

        Returns:
            The value in gold pieces, with any fraction dropped.
        """
        return self.value_cp // 100


class ValuableInstance(_Model):
    """One gem or piece of jewellery a character carries.

    Treasure generation rolls the value once, when the piece is created, and it never
    changes. [`generate_treasure`][osrlib.core.treasure.generate_treasure] returns these
    alongside the coins. [`SellTreasure`][osrlib.crawl.commands.SellTreasure] sells a piece
    for exactly `value_gp`, with no haggling or appraisal. The SRD gives no rate at which a
    town buys treasure, and selling at full value makes a piece's sale price equal to the
    experience it's worth. If you want haggling or appraisal, add them yourself.
    """

    model_config = ConfigDict(validate_assignment=True)

    instance_type: Literal["valuable"] = "valuable"
    """Always `"valuable"`."""
    instance_id: str
    """The id of this piece, for example `"valuable-0001"`, allocated by
    [`IdAllocator`][osrlib.core.monsters.IdAllocator].
    """
    kind: Literal["gem", "jewellery"]
    """`"gem"` or `"jewellery"`."""
    name: str = ""
    """A display name for the piece. Generation sets a plain one. When you place treasure by hand in an adventure, you
    can give it any name.
    """
    phrase: str = ""
    """What to call the piece in the middle of a sentence, with its article and its case, like
    `"the abbot's seal ring"`. The session copies it from the
    [`ValuableSpec.phrase`][osrlib.crawl.dungeon.ValuableSpec.phrase] that placed the piece, as it copies `name`. It's
    empty for a piece that treasure generation rolls, for a piece placed with no phrase, and for a piece from a save
    that osrlib 2.9.0 or earlier wrote.

    To word a sentence, read
    [`PlayerView.valuable_phrases`][osrlib.crawl.views.PlayerView.valuable_phrases], which has this phrase when it's
    set and, when it's empty or only whitespace, the phrase osrlib makes from `name`. A piece with no name of its own,
    whose `name` is empty, is only whitespace, or is the one treasure generation gives its kind, has no phrase in the
    view, whatever this field holds.
    """
    authored_id: str = ""
    """The id the adventure's author gave the piece, like `"abbot_seal_ring"`, or empty for a piece with none. The
    session copies it from the [`ValuableSpec.id`][osrlib.crawl.dungeon.ValuableSpec.id] that placed the piece, as it
    copies `name`, or from the [`GrantValuable.id`][osrlib.crawl.commands.GrantValuable.id] that granted it, and the
    piece keeps it wherever it goes. It's empty for a piece that treasure generation rolls, for a piece placed or
    granted with no id, and for a piece from a save written before the field existed.

    A trigger, a condition, or a removal in the adventure names the piece by this id, as
    [`ValuableSpec.id`][osrlib.crawl.dungeon.ValuableSpec.id] describes. An
    [`ItemAcquiredEvent`][osrlib.crawl.events.ItemAcquiredEvent] has it in `valuable_authored_ids`, keyed by the
    piece's `instance_id`, and every other event lists the piece by `instance_id` alone.
    [`RemoveItem`][osrlib.crawl.commands.RemoveItem] accepts this id or the instance id, and every other command names
    the piece by `instance_id`.
    """
    value_gp: int = Field(ge=0)
    """What it's worth in gold pieces, and what it pays when sold."""
    weight_coins: int = Field(default=0, ge=0)
    """The weight in coins, taken from the treasure encumbrance rows when the piece was generated. See
    [`TreasureWeight`][osrlib.core.items.TreasureWeight].
    """


class GeneratedTreasure(_Model):
    """Everything one roll of a treasure table produced.

    [`generate_treasure`][osrlib.core.treasure.generate_treasure],
    [`generate_unguarded_treasure`][osrlib.core.treasure.generate_unguarded_treasure], and
    [`generate_treasure_entries`][osrlib.core.treasure.generate_treasure_entries] return
    one. These functions don't place the treasure or give it to anyone. Put the coins in a purse, the valuables and
    magic items in an
    [`Inventory`][osrlib.core.items.Inventory], or keep the whole thing in a dungeon feature
    until the party opens it. Any of the three fields can be empty, and an unlucky roll
    leaves all three empty.
    """

    model_config = ConfigDict(frozen=True)

    coins: Coins = Coins()
    """The coins, by denomination. See [`Coins`][osrlib.core.items.Coins]."""
    valuables: tuple[ValuableInstance, ...] = ()
    """The gems and jewellery. See [`ValuableInstance`][osrlib.core.items.ValuableInstance]."""
    magic_items: tuple[MagicItemInstance, ...] = ()
    """The magic items, already rolled up as instances.
    See [`MagicItemInstance`][osrlib.core.items.MagicItemInstance]."""


class CoinPurse(_Model):
    """The coins a character is carrying, by denomination.

    Every [`Inventory`][osrlib.core.items.Inventory] has one. Unlike
    [`Coins`][osrlib.core.items.Coins], it's mutable, because this is the money that gets
    spent. Call [`can_afford`][osrlib.core.items.CoinPurse.can_afford] before
    you charge, and [`spend`][osrlib.core.items.CoinPurse.spend] to charge. Both work in
    whole gold pieces, the unit the equipment lists price in.

    Paying takes the smallest coins first, and change comes back as the fewest coins that
    make it up. Each coin weighs 1 whatever its metal, so spending small coins first
    lightens the purse. A purse full of copper slows a character down.
    """

    model_config = ConfigDict(validate_assignment=True)

    pp: int = Field(default=0, ge=0)
    """Platinum pieces, worth 5 gp each."""
    gp: int = Field(default=0, ge=0)
    """Gold pieces."""
    ep: int = Field(default=0, ge=0)
    """Electrum pieces, worth half a gold piece each."""
    sp: int = Field(default=0, ge=0)
    """Silver pieces, ten to the gold piece."""
    cp: int = Field(default=0, ge=0)
    """Copper pieces, a hundred to the gold piece."""

    @property
    def value_cp(self) -> int:
        """What the purse is worth in copper pieces.

        osrlib does coin arithmetic in copper, because totalling a mixed purse in gold would lose
        the odd silver and copper to rounding.

        Returns:
            The value in copper pieces.
        """
        return sum(getattr(self, denomination) * value for denomination, value in COIN_VALUES_CP.items())

    @property
    def total_coins(self) -> int:
        """How many coins are in the purse, which is also its weight in coins.

        Every coin weighs 1 whatever its metal, so this figure goes straight into
        [`treasure_weight_coins`][osrlib.core.items.treasure_weight_coins].

        Returns:
            The number of coins.
        """
        return self.pp + self.gp + self.ep + self.sp + self.cp

    def can_afford(self, cost_gp: int) -> bool:
        """Return whether the purse can cover a price in gold pieces.

        Call this before you charge: [`spend`][osrlib.core.items.CoinPurse.spend] raises rather than
        going into debt. Coins of every denomination count, so a purse with no gold at all can
        still afford a gold-priced item.

        Args:
            cost_gp: The price in whole gold pieces. Not negative.

        Returns:
            True when the purse is worth at least that much.

        Raises:
            ValueError: If `cost_gp` is negative.

        Examples:
            ```python
            from osrlib.core.items import CoinPurse

            purse = CoinPurse(sp=250)
            print(purse.can_afford(25), purse.can_afford(26))
            # True False
            ```
        """
        if cost_gp < 0:
            raise ValueError(f"cost must be non-negative, got {cost_gp}")
        return self.value_cp >= cost_gp * 100

    def spend(self, cost_gp: int) -> None:
        """Pay a price in gold pieces out of the purse, making change.

        Mutates the purse. Coins go out smallest denomination first. Any overpayment comes back
        as the fewest coins that make up the difference, largest denomination first. For
        example, paying 1 gp from a purse of two gold and five silver spends the five silver,
        then a gold piece to cover the rest, and returns the change as one electrum piece. The
        result is deterministic and preserves value exactly, so a purse can be spent from and
        saved without drifting.

        [`purchase`][osrlib.core.items.purchase] calls this for you when a character buys
        equipment. Call it directly for anything else you charge for, like lodging or
        travel.

        Args:
            cost_gp: The price in whole gold pieces. Not negative.

        Raises:
            ValueError: If `cost_gp` is negative, or the purse can't cover it. Call
                [`can_afford`][osrlib.core.items.CoinPurse.can_afford] first. Overspending is
                a programming mistake, not a rejection a player should see.

        Examples:
            ```python
            from osrlib.core.items import CoinPurse

            purse = CoinPurse(gp=2, sp=5)
            purse.spend(1)
            print(purse.gp, purse.sp, purse.ep)
            # 1 0 1
            ```
        """
        if not self.can_afford(cost_gp):
            raise ValueError(f"insufficient funds: {cost_gp} gp costs more than the purse holds")
        self._pay_cp(cost_gp * 100)

    def _pay_cp(self, cost_cp: int) -> tuple[Coins, Coins]:
        """Pay `cost_cp` copper pieces out of the purse, smallest coins first, and take back the change.

        This is [`spend`][osrlib.core.items.CoinPurse.spend] in copper, so a referee's
        [`RemoveCoins`][osrlib.crawl.commands.RemoveCoins] with `value_cp` pays a price that isn't a whole number of
        gold pieces by the same rule. The caller checks that the purse is worth at least `cost_cp`.

        Returns:
            The coins that left the purse, and the change that came back as the fewest coins.
        """
        paid = 0
        taken: dict[str, int] = {}
        for denomination in ("cp", "sp", "ep", "gp", "pp"):
            value = COIN_VALUES_CP[denomination]
            held = getattr(self, denomination)
            used = min(held, -(-max(cost_cp - paid, 0) // value))
            setattr(self, denomination, held - used)
            taken[denomination] = used
            paid += used * value
            if paid >= cost_cp:
                break
        change = _fewest_coins(paid - cost_cp)
        for denomination in ("pp", "gp", "ep", "sp", "cp"):
            setattr(self, denomination, getattr(self, denomination) + getattr(change, denomination))
        return Coins(**taken), change


def _fewest_coins(value_cp: int) -> Coins:
    """Return the fewest coins worth `value_cp` copper pieces, largest denomination first.

    Each denomination's value in copper (1, 10, 50, 100, 500) divides the next larger one's, so taking as many of
    each coin as fit, largest first, gives the fewest coins. [`CoinPurse.spend`][osrlib.core.items.CoinPurse.spend]
    makes change with it, and so does an exchange `into="fewest"` in town.
    """
    counts: dict[str, int] = {}
    for denomination in ("pp", "gp", "ep", "sp", "cp"):
        counts[denomination], value_cp = divmod(value_cp, COIN_VALUES_CP[denomination])
    return Coins(**counts)


AnyInstance = Annotated[
    ItemInstance | MagicItemInstance,
    Field(discriminator="instance_type"),
]
"""Any owned item, mundane or magic, told apart by its `instance_type` field.

This is what an [`Inventory`][osrlib.core.items.Inventory] contains: its item list, its
armour and shield slots, and its wielded list take either kind, because a character
wields a sword and a sword +1 the same way. Its ring slots take magic items only. Because
the union is discriminated, pydantic reads a saved inventory back as the right classes,
and a `match` on `instance_type` covers both cases.

The members are [`ItemInstance`][osrlib.core.items.ItemInstance] and
[`MagicItemInstance`][osrlib.core.items.MagicItemInstance]. Only a magic instance has an
instance id. A mundane one is identified by its template.
"""


class Inventory(_Model):
    """Everything one character carries, including items, coins, valuables, and what is in hand or worn.

    Every [`Character`][osrlib.core.character.Character] has one. Build it up with
    [`purchase`][osrlib.core.items.purchase] and [`equip`][osrlib.core.items.equip], search
    it with [`carried_item`][osrlib.core.items.Inventory.carried_item] and
    [`magic_item`][osrlib.core.items.Inventory.magic_item], and weigh it with
    [`tracked_weight_coins`][osrlib.core.items.tracked_weight_coins] or
    [`movement_rate_feet`][osrlib.core.items.movement_rate_feet]. In a running game the
    commands do all of this and record it in the save.

    To give a character treasure you generated outside a session, append each magic item to
    `items` and each valuable to `valuables`, and add each denomination of the coins to the
    matching field of `purse`.

    An instance is in exactly one place: equipping moves it out of the item list and into
    its slot, and unequipping moves it back. So iterate
    [`all_instances`][osrlib.core.items.Inventory.all_instances] rather than `items` when
    you want everything a character has. The item list is in the order items were added,
    and an unequipped item goes back on the end.

    osrlib doesn't cap what a character can carry. Weight affects the movement rate instead.
    Past the maximum load, the character can't move. The maximum load is
    [`MAX_LOAD_COINS`][osrlib.core.items.MAX_LOAD_COINS]. Under detailed encumbrance, worn
    gauntlets of ogre power raise it.
    """

    model_config = ConfigDict(validate_assignment=True)

    items: list[AnyInstance] = []
    """What is carried but not in use, in the order it was acquired.
    See [`AnyInstance`][osrlib.core.items.AnyInstance]."""
    purse: CoinPurse = CoinPurse()
    """The coins. See [`CoinPurse`][osrlib.core.items.CoinPurse]."""
    valuables: list[ValuableInstance] = []
    """Carried gems and jewellery. See [`ValuableInstance`][osrlib.core.items.ValuableInstance]."""
    worn_armour: AnyInstance | None = None
    """The suit of body armour being worn, or `None`."""
    shield: AnyInstance | None = None
    """The shield being carried, or `None`."""
    wielded: list[AnyInstance] = []
    """Everything equipped that isn't armour, a shield, or a ring: weapons, a torch, a wand, and worn miscellaneous
    magic items like gauntlets. A two-handed weapon here rules out a shield.
    """
    rings: list[MagicItemInstance] = []
    """The worn rings, at most [`MAX_RINGS_WORN`][osrlib.core.items.MAX_RINGS_WORN]."""

    def all_instances(self) -> list[ItemInstance | MagicItemInstance]:
        """Return every instance the character has, carried or equipped.

        Use it whenever "what does this character have" is the question: weighing a load,
        looking for an item, rendering a character sheet. Equipped items aren't in `items`, so
        reading that field alone misses the sword in hand.

        Returns:
            A new list: the item list first, then worn armour, the shield, what is wielded,
            and the rings. The order is stable, so anything that iterates it behaves the same
            on replay.

        Examples:
            ```python
            from osrlib.core.items import CoinPurse, Inventory, equip, purchase
            from osrlib.data import load_classes, load_equipment

            catalog = load_equipment()
            inventory = Inventory(purse=CoinPurse(gp=50))
            sword = purchase(inventory, catalog.get("sword"))
            purchase(inventory, catalog.get("rope"))
            equip(inventory, load_classes().get("fighter"), sword)

            print([instance.template.id for instance in inventory.items])
            # ['rope']
            print([instance.template.id for instance in inventory.all_instances()])
            # ['rope', 'sword']
            ```
        """
        equipped: list[ItemInstance | MagicItemInstance] = []
        if self.worn_armour is not None:
            equipped.append(self.worn_armour)
        if self.shield is not None:
            equipped.append(self.shield)
        return [*self.items, *equipped, *self.wielded, *self.rings]

    def equipped_instances(self) -> list[ItemInstance | MagicItemInstance]:
        """Return only what the character has in use.

        This is the set that grants bonuses:
        [`equipped_item_modifiers`][osrlib.core.items.equipped_item_modifiers] scans exactly
        this. For everything a character has, carried items included, call
        [`all_instances`][osrlib.core.items.Inventory.all_instances].

        Returns:
            A new list: worn armour, the shield, what is wielded, then the rings, in that
            order.

        Examples:
            ```python
            from osrlib.core.items import Inventory, ItemInstance, MagicItemInstance
            from osrlib.data import load_equipment

            ring = MagicItemInstance(instance_id="magic-item-0001", template_id="ring_of_protection")
            rope = ItemInstance(template=load_equipment().get("rope"))
            inventory = Inventory(items=[rope], rings=[ring])
            print([getattr(instance, "template_id", None) for instance in inventory.equipped_instances()])
            # ['ring_of_protection']
            ```
        """
        equipped: list[ItemInstance | MagicItemInstance] = []
        if self.worn_armour is not None:
            equipped.append(self.worn_armour)
        if self.shield is not None:
            equipped.append(self.shield)
        return [*equipped, *self.wielded, *self.rings]

    def magic_item(self, instance_id: str) -> MagicItemInstance | None:
        """Return the carried magic item with `instance_id`, or `None`.

        Commands take the instance id of the magic item to drink, read, or take off, so this
        is the lookup for it. It searches the item list and every equipped slot.

        Args:
            instance_id: The instance id, for example `"magic-item-0003"`, from the item's
                [`MagicItemInstance`][osrlib.core.items.MagicItemInstance].

        Returns:
            The instance, or `None` when this character isn't carrying it.

        Examples:
            ```python
            from osrlib.core.items import Inventory, MagicItemInstance

            potion = MagicItemInstance(instance_id="magic-item-0002", template_id="potion_of_healing")
            inventory = Inventory(items=[potion])
            assert inventory.magic_item("magic-item-0002") is potion
            assert inventory.magic_item("magic-item-0099") is None
            ```
        """
        for instance in self.all_instances():
            if isinstance(instance, MagicItemInstance) and instance.instance_id == instance_id:
                return instance
        return None

    def carried_item(self, item_id: str) -> ItemInstance | MagicItemInstance | None:
        """Return the first instance of a catalog id the character is carrying, mundane or magic, or `None`.

        Call this when you know what you want but not which copy: does anyone have a torch, does
        this character still have arrows. It searches in
        [`all_instances`][osrlib.core.items.Inventory.all_instances] order: the item list, then
        worn armour, the shield, what is wielded, and the rings. A mundane instance matches on
        its template's id and a magic one on its `template_id`. Equipment ids and magic item
        ids never collide, so an id matches only one of the two kinds.

        A spent stack never matches. Only a magic instance can have a quantity of zero, like an
        emptied bundle of arrows +1, and it means the character has none left. So you can take
        a unit from whatever this returns.

        Valuables never match either: a gem has no catalog id, only an instance id. A piece's
        [`authored_id`][osrlib.core.items.ValuableInstance.authored_id] isn't a catalog id, so it doesn't match here.
        [`condition_holds`][osrlib.crawl.gates.condition_holds] looks for it in `valuables` itself.

        Args:
            item_id: The catalog id to look for. It's an equipment id from
                [`load_equipment`][osrlib.data.load_equipment] (see [the equipment id
                index](https://mmacy.github.io/osrlib-python/reference/content-ids/equipment/)), an equipment id an
                adventure bundles, or a magic item id from [`load_magic_items`][osrlib.data.load_magic_items] (see [the
                magic item id index](https://mmacy.github.io/osrlib-python/reference/content-ids/magic-items/)).

        Returns:
            The instance, or `None` when the character has none.

        Examples:
            ```python
            from osrlib.core.items import Inventory, ItemInstance
            from osrlib.data import load_equipment

            inventory = Inventory(items=[ItemInstance(template=load_equipment().get("torch"), quantity=6)])
            carried = inventory.carried_item("torch")
            assert carried is not None and carried.quantity == 6
            assert inventory.carried_item("lantern") is None
            ```
        """
        for instance in self.all_instances():
            if instance.quantity < 1:
                continue
            if isinstance(instance, MagicItemInstance):
                if instance.template_id == item_id:
                    return instance
            elif instance.template.id == item_id:
                return instance
        return None


def _ammunition_base(instance: MagicItemInstance) -> AmmunitionTemplate | None:
    """The mundane ammunition under an enchanted stack, like arrows under arrows +1, or None for any other item.

    The base comes from the built-in equipment catalog by the instance's `base_item_id`, or its template's, so a stack
    restored from a save fires what the catalog says the base fires.
    """
    return _built_in_ammunition(_magic_base_item_id(instance))


def _built_in_ammunition(item_id: str | None) -> AmmunitionTemplate | None:
    """The built-in catalog's ammunition template with `item_id`, or None when the catalog has no such ammunition."""
    from osrlib.data import load_equipment

    if not item_id:
        return None
    return next((template for template in load_equipment().ammunition if template.id == item_id), None)


def _ammunition_template(stack: ItemInstance | MagicItemInstance) -> AmmunitionTemplate | None:
    """The mundane ammunition a stack is, or None for any item that isn't ammunition.

    Every reader of which weapons fire a stack goes through this function: the battle's checks and shots, the combat
    functions, an NPC's choice, and the player view. An enchanted stack's ammunition is its base in the built-in
    catalog (see `_ammunition_base`). A plain stack of built-in ammunition also reads the built-in catalog's template
    by its id, so a stack restored from a save written before `fired_by` existed fires what the catalog says. Plain
    ammunition the catalog doesn't know, such as ammunition an adventure bundles, reads the template saved in the
    stack.
    """
    if isinstance(stack, MagicItemInstance):
        return _ammunition_base(stack)
    if not isinstance(stack.template, AmmunitionTemplate):
        return None
    return _built_in_ammunition(stack.template.id) or stack.template


def _mundane_weapon_id(weapon) -> str | None:
    """The plain weapon id under a weapon: a magic weapon's mundane base id, or a mundane weapon's own id.

    `weapon` is a held [`ItemInstance`][osrlib.core.items.ItemInstance] or
    [`MagicItemInstance`][osrlib.core.items.MagicItemInstance], or a template, as a battle's attack is.
    """
    if isinstance(weapon, MagicItemInstance):
        return _magic_base_item_id(weapon)
    if isinstance(weapon, ItemInstance):
        return weapon.template.id
    return getattr(weapon, "id", None)


def _fires_ammunition(weapon, stack: ItemInstance | MagicItemInstance) -> bool:
    """Whether a weapon fires an ammunition stack: its plain weapon id is in the stack's `fired_by`.

    `weapon` is what `_mundane_weapon_id` takes. The stack's `fired_by` comes from `_ammunition_template`.
    """
    base = _ammunition_template(stack)
    return base is not None and _mundane_weapon_id(weapon) in base.fired_by


def magic_item_template(instance: MagicItemInstance) -> MagicItemTemplate:
    """Return the template behind a magic item instance.

    It looks the instance's `template_id` up in the compiled catalog. Call it to get from the
    copy a character carries to the item's name, category, bonuses, and text. When you have
    an id rather than an instance, call
    [`MagicItemCatalog.get`][osrlib.core.items.MagicItemCatalog.get] on the catalog that
    [`load_magic_items`][osrlib.data.load_magic_items] returns, which does the same lookup.

    Args:
        instance: The instance whose template to look up.

    Returns:
        The frozen template.

    Raises:
        ValueError: If the instance refers to an item the catalog doesn't have.

    Examples:
        ```python
        from osrlib.core.items import MagicItemInstance, magic_item_template

        instance = MagicItemInstance(instance_id="magic-item-0001", template_id="ring_of_protection")
        print(magic_item_template(instance).name)
        # Ring of Protection
        ```
    """
    global _templates_by_id
    from osrlib.data import load_magic_items

    catalog = load_magic_items()
    kept = _templates_by_id
    if kept is None or kept[0] is not catalog:
        kept = _templates_by_id = (catalog, {template.id: template for template in catalog.items})
    template = kept[1].get(instance.template_id)
    # An id the catalog lacks gets the catalog's own error.
    return template if template is not None else catalog.get(instance.template_id)


_templates_by_id: tuple[MagicItemCatalog, dict[str, MagicItemTemplate]] | None = None
"""The compiled magic item catalog and its templates by id, which `magic_item_template` builds on its first call.

The catalog is frozen, and the index is built again only if `load_magic_items` returns a different catalog.
"""


_MASKED_CATEGORY_NAMES = {
    MagicItemCategory.POTION: ("potion", "potions"),
    MagicItemCategory.SCROLL: ("scroll", "scrolls"),
    MagicItemCategory.RING: ("ring", "rings"),
    MagicItemCategory.WAND: ("wand", "wands"),
    MagicItemCategory.STAFF: ("staff", "staves"),
    MagicItemCategory.ROD: ("rod", "rods"),
    MagicItemCategory.MISC: ("curious device", "curious devices"),
}
"""What the players call an unidentified item of each category that isn't an enchanted arm."""


def _masked_names(instance: MagicItemInstance) -> tuple[str, str]:
    """Return what the players call an unidentified magic item, for one and for two or more, with no article.

    An item whose category has a name in `_MASKED_CATEGORY_NAMES` gets that name, like `"potion"`. An enchanted
    weapon, piece of ammunition, suit of armour, or shield is named after one unit of the mundane item underneath it,
    its `display_name` followed by "with a faint aura", the concession made because *detect magic* exists: `"arrow
    with a faint aura"`, `"suit of chainmail with a faint aura"`. A suit of enchanted armour with no mundane item
    recorded is `"suit of armour with a faint aura"`.

    The name depends on the category and the base alone, so a cursed item has the names of the item it passes for,
    and neither the bonus nor the curse shows.
    """
    from osrlib.data import load_equipment

    template = magic_item_template(instance)
    category_names = _MASKED_CATEGORY_NAMES.get(template.category)
    if category_names is not None:
        return category_names
    base_id = instance.base_item_id or template.base_item_id
    if base_id is not None:
        base = load_equipment().get(base_id)
        singular, plural = base.display_name, base.display_name_plural
    elif template.category is MagicItemCategory.ARMOUR:
        singular, plural = "suit of armour", "suits of armour"
    else:
        singular, plural = "weapon", "weapons"
    return f"{singular} with a faint aura", f"{plural} with a faint aura"


def _with_article(name: str) -> str:
    """Return `name` after the indefinite article, `"an"` before a vowel and `"a"` otherwise.

    A vowel with an accent, like the `É` of `"Émeraude"`, counts as a vowel.
    """
    first = unicodedata.normalize("NFD", name[:1])[:1].lower()
    return f"{'an' if first in ('a', 'e', 'i', 'o', 'u') else 'a'} {name}"


_VALUABLE_NAMES = {"gem": ("gem", "gems"), "jewellery": ("piece of jewellery", "pieces of jewellery")}
"""What the players call a valuable of each kind, whatever name the piece has."""

_ARTICLES = frozenset({"the", "a", "an"})
"""The first words that make a valuable's name a phrase already, in lowercase."""


def _valuable_own_names(valuable: ValuableInstance) -> tuple[str, str] | None:
    """Return a piece's own name and its phrase for the middle of a sentence, or `None` when it has no name of its own.

    [`PlayerView.valuable_names`][osrlib.crawl.views.PlayerView.valuable_names], its `valuable_phrases`, and the
    `valuable_names` and `valuable_phrases` of the player-visible item events all come from this function, so an event
    and the view can't word a piece differently. A piece has no name of its own when its trimmed name is empty or is
    the one treasure generation gives its kind. The phrase is the piece's trimmed `phrase` unless that's empty.
    Otherwise a name whose first word is "the", "a", or "an" keeps its words with that first word in lowercase, and
    any other name gets its first character in lowercase and the indefinite article in front.
    """
    name = valuable.name.strip()
    if not name or name == _ROLLED_VALUABLE_NAMES[valuable.kind]:
        return None
    if phrase := valuable.phrase.strip():
        return name, phrase
    first = name.split(maxsplit=1)[0]
    if first.lower() in _ARTICLES:
        return name, first.lower() + name[len(first) :]
    return name, _with_article(name[0].lower() + name[1:])


def _player_item_names(item: ItemInstance | MagicItemInstance | ValuableInstance | ItemTemplate) -> tuple[str, str]:
    """Return what the players call one of an item and two or more of it, as the player view names it.

    [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] and the player-visible item events both name
    items through this function, so an event and the view can't name the same item differently. An identified magic
    item has its template's display names, and an unidentified one its masked names, so the names never tell the
    players more than the inventory does. A gem or a piece of jewellery is named by its kind. A mundane stack is named
    by the display names of the template it embeds, and a catalog template by its own.
    """
    if isinstance(item, MagicItemInstance):
        if not item.identified:
            return _masked_names(item)
        template = magic_item_template(item)
        return template.display_name, template.display_name_plural
    if isinstance(item, ValuableInstance):
        return _VALUABLE_NAMES[item.kind]
    template = item.template if isinstance(item, ItemInstance) else item
    return template.display_name, template.display_name_plural


def _player_item_id(item: ItemInstance | MagicItemInstance | ValuableInstance | ItemTemplate) -> str:
    """Return the id the player-visible events list an item by: an instance id, or a mundane item's catalog id."""
    if isinstance(item, MagicItemInstance | ValuableInstance):
        return item.instance_id
    return item.template.id if isinstance(item, ItemInstance) else item.id


class _ItemNameFields(TypedDict):
    """The `item_names` and `item_names_plural` keywords of a player-visible item event."""

    item_names: dict[str, str]
    item_names_plural: dict[str, str]


def _item_name_fields(
    items: Iterable[ItemInstance | MagicItemInstance | ValuableInstance | ItemTemplate],
) -> _ItemNameFields:
    """Return an item event's `item_names` and `item_names_plural`, keyed by the ids the event lists the items by.

    Each item is named as it stands when the event is built, so an item a command identified before the event is
    named by its true name, as the command's [`ItemIdentifiedEvent`][osrlib.crawl.events.ItemIdentifiedEvent] names
    it. The first item with an id names it.
    """
    names: dict[str, str] = {}
    plurals: dict[str, str] = {}
    for item in items:
        item_id = _player_item_id(item)
        if item_id not in names:
            names[item_id], plurals[item_id] = _player_item_names(item)
    return {"item_names": names, "item_names_plural": plurals}


class _GoodsNameFields(_ItemNameFields):
    """The name keywords of a player-visible item event that can list a gem or a piece of jewellery.

    They are the `item_names` and `item_names_plural` of `_ItemNameFields`, with `valuable_names` and
    `valuable_phrases`.
    """

    valuable_names: dict[str, str]
    valuable_phrases: dict[str, str]


def _goods_name_fields(
    items: Iterable[ItemInstance | MagicItemInstance | ValuableInstance | ItemTemplate],
) -> _GoodsNameFields:
    """Return an item event's names, as `_item_name_fields` does, with the own names and phrases of its valuables.

    `valuable_names` and `valuable_phrases` are keyed by the instance id of each gem or piece of jewellery in `items`
    that has a name of its own, and they have the name and the phrase that `_valuable_own_names` gives it. A piece
    with no name of its own isn't a key, as it isn't one in
    [`PlayerView.valuable_names`][osrlib.crawl.views.PlayerView.valuable_names].
    """
    items = list(items)
    valuable_names: dict[str, str] = {}
    valuable_phrases: dict[str, str] = {}
    for item in items:
        if isinstance(item, ValuableInstance) and item.instance_id not in valuable_names:
            own = _valuable_own_names(item)
            if own is not None:
                valuable_names[item.instance_id], valuable_phrases[item.instance_id] = own
    return {**_item_name_fields(items), "valuable_names": valuable_names, "valuable_phrases": valuable_phrases}


def _shield_ac_parts(shield: AnyInstance | None, *, ascending: bool) -> tuple[int | None, int]:
    """Return the armour class a shield sets, or None, and the bonus the shield adds to armour class.

    A mundane shield adds its +1. A magic shield adds its enchantment on top of the +1 an ordinary
    shield gives, so a cursed shield's negative enchantment can make the sum a penalty. The cursed
    shield that prints AC 9 [10] sets the wearer's armour class outright and adds nothing.
    `Character._armour_parts` and the attack roll both read a shield here, so they agree on what it
    gives.
    """
    from osrlib.data import load_equipment

    if isinstance(shield, MagicItemInstance):
        template = magic_item_template(shield)
        if template.ac_set is not None and template.ac_set_ascending is not None:
            return (template.ac_set_ascending if ascending else template.ac_set), 0
        mundane = load_equipment().get("shield")
        return None, (getattr(mundane, "ac_bonus", None) or 0) + template.ac_bonus
    if shield is not None and isinstance(shield.template, ArmourTemplate) and shield.template.ac_bonus is not None:
        return None, shield.template.ac_bonus
    return None, 0


def equipped_item_modifiers(inventory: Inventory) -> list[ModifierSpec]:
    """Return the stat modifiers a character's equipped magic items grant.

    The combat functions in [`osrlib.core.combat`][osrlib.core.combat] already count these
    modifiers in attack rolls, damage, and saving throws. Call this yourself to show what a
    character's worn items grant, or when you resolve a roll of your own. An item
    contributes only while it's equipped and only if its template's `always_active` is
    True, so taking a ring off takes its bonus away with no bookkeeping. An item's bonus to
    armour class isn't a modifier: it's the `ac_bonus` of the item's template.

    This function computes item bonuses from the inventory each time you call it, instead of
    storing them as effects. They stack freely with spell bonuses. The cap that
    [`modifier_total`][osrlib.core.effects.modifier_total] applies to spell modifiers, which
    counts only the largest bonus and the largest penalty, never applies to them.

    Args:
        inventory: The inventory to scan.

    Returns:
        The modifiers, in equipped order: worn armour, shield, wielded, rings. Empty when
        no equipped item grants one.

    Examples:
        ```python
        from osrlib.core.items import Inventory, MagicItemInstance, equipped_item_modifiers

        ring = MagicItemInstance(instance_id="magic-item-0001", template_id="ring_of_protection")
        modifiers = equipped_item_modifiers(Inventory(rings=[ring]))
        print([(modifier.kind, modifier.value) for modifier in modifiers])
        # [('save_bonus', 1)]
        ```
    """
    modifiers: list[ModifierSpec] = []
    for instance in inventory.equipped_instances():
        if not isinstance(instance, MagicItemInstance):
            continue
        template = magic_item_template(instance)
        if not template.always_active or template.effect is None:
            continue
        modifiers.extend(template.effect.modifiers)
    return modifiers


class SwordControlResult(_Model):
    """The totals and the winner of one contest of wills between a sentient sword and its wielder.

    Returned by
    [`sword_control_check`][osrlib.core.items.sword_control_check]. It contains the two
    totals and who won. The check does nothing else: it emits no events, applies no conditions,
    and changes neither party. What a sword in control makes its wielder do is the referee's to narrate.
    """

    model_config = ConfigDict(frozen=True)

    sword_will: int
    """The sword's total in the contest."""
    wielder_will: int
    """The wielder's total in the contest."""
    sword_controls: bool
    """True when the sword's total is higher and it takes charge. A tie goes to the wielder."""


def sword_control_check(
    character: osrlib.core.character.Character,
    sword: MagicItemInstance,
    *,
    stream: RngStream,
) -> SwordControlResult:
    """Resolve one contest of wills between a sentient sword and the character holding it.

    A sentient sword can try to take charge of its wielder. This runs that contest and
    reports who won. It changes nothing, because what a controlling sword makes its
    wielder do is a referee's call. The crawl never calls this, so you decide when a sword
    tries to take charge, and you narrate the result.

    The sword's will is its intelligence plus its ego, plus 1 for each extraordinary power,
    plus 1d10 when wielder and sword are of different alignments. The wielder's will is
    strength plus wisdom, less 1d4 when they are hurt at all and 2d4 when they are below half
    their hit points. The sword takes charge when its total is higher than the wielder's. A
    tie goes to the wielder.

    The wielder's strength is
    [`Character.effective_strength`][osrlib.core.character.Character.effective_strength], so a
    wielder who wears gauntlets of ogre power adds 18 for it, and one under the curse of a ring
    of weakness adds 3.

    Args:
        character: The wielder. It must be a [`Character`][osrlib.core.character.Character],
            because the contest uses ability scores, which monsters don't have. It isn't
            changed.
        sword: The sword, which must have a
            [`SwordSentience`][osrlib.core.items.SwordSentience].
        stream: The RNG stream the situational dice come from. Pass a session stream so
            the draws replay. Which stream is yours to choose.

    Returns:
        The two totals and who won. See
        [`SwordControlResult`][osrlib.core.items.SwordControlResult].

    Raises:
        ValueError: If the sword isn't sentient.
            Also if `stream` isn't an `RngStream`.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.items import MagicItemInstance, SwordSentience, sword_control_check
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset

        streams = RngStreams(master_seed=7)
        wielder = create_character(
            name="Aleran",
            class_id="fighter",
            alignment=Alignment.LAWFUL,
            ruleset=Ruleset(),
            stream=streams.get(CHARACTER_CREATION_STREAM),
        ).character
        sentience = SwordSentience(intelligence=12, ego=12, communication="speech", reading=True, alignment="chaotic")
        sword = MagicItemInstance(
            instance_id="magic-item-0001", template_id="sword_plus_1", base_item_id="sword", sentience=sentience
        )

        result = sword_control_check(wielder, sword, stream=streams.get("treasure"))
        print(result.sword_will, result.wielder_will, result.sword_controls)
        # 25 23 True
        ```
    """
    _require_collaborators(stream=stream)
    from osrlib.core.abilities import AbilityScore

    if sword.sentience is None:
        raise ValueError(f"{sword.instance_id} is not sentient")
    sentience = sword.sentience
    sword_will = sentience.intelligence + sentience.ego + len(sentience.extraordinary_powers)
    wielder_alignment = getattr(getattr(character, "alignment", None), "value", None)
    if wielder_alignment != sentience.alignment:
        sword_will += stream.randbelow(10) + 1
    wielder_will = character.effective_strength + character.scores[AbilityScore.WIS]
    if character.current_hp < character.max_hp:
        if character.current_hp * 2 < character.max_hp:
            wielder_will -= stream.randbelow(4) + 1 + stream.randbelow(4) + 1
        else:
            wielder_will -= stream.randbelow(4) + 1
    return SwordControlResult(
        sword_will=sword_will, wielder_will=wielder_will, sword_controls=sword_will > wielder_will
    )


def treasure_weight_coins(inventory: Inventory) -> int:
    """Return the weight of the treasure a character is carrying, in coins.

    This is the figure basic encumbrance tracks: coins, gems, jewellery, and the magic items
    the encumbrance table weighs as treasure, which are potions, scrolls, rods, staves, and
    wands. Every coin weighs 1, whatever its metal.

    A stack of those magic items weighs its template's `weight_coins` times its quantity, so
    a spent stack, at quantity 0, weighs nothing. Rings and miscellaneous magic items weigh
    nothing, because the OSE SRD gives them no weight. Enchanted weapons and armour count as
    equipment, like the mundane kind, rather than as treasure. That way basic encumbrance
    measures what the rules mean by it: how much loot is being hauled out.

    A character puts treasure in an identified bag of holding when that makes the load
    lighter, so each bag weighs the smaller of what it holds and 600 coins, the weight the
    SRD states for a full bag. A bag takes up to 10,000 coins of weight, and treasure past
    its capacity weighs what it weighs. With two bags, the character fills one before
    starting the next, so 15,000 coins weigh 1,200. An unidentified bag holds nothing, so
    the weight never shows what an unidentified item is. In a session, the engine identifies
    a bag the first time the treasure outside its carrier's identified bags weighs more than
    600 coins, under every encumbrance option. The
    [adaptations register](https://mmacy.github.io/osrlib-python/adaptations/) records this
    ruling.

    Call [`tracked_weight_coins`][osrlib.core.items.tracked_weight_coins] instead when you
    want whatever the ruleset in play tracks.

    Args:
        inventory: The inventory to weigh.

    Returns:
        The treasure weight in coins.

    Examples:
        The 290 gold pieces left after you buy a sword count as treasure. The sword doesn't:

        ```python
        from osrlib.core.items import CoinPurse, Inventory, purchase, treasure_weight_coins
        from osrlib.data import load_equipment

        inventory = Inventory(purse=CoinPurse(gp=300))
        purchase(inventory, load_equipment().get("sword"))
        print(treasure_weight_coins(inventory))
        # 290
        ```

        With an identified bag of holding, 5,000 gold pieces weigh what the full bag weighs,
        and 300 gold pieces weigh 300:

        ```python
        from osrlib.core.items import CoinPurse, Inventory, MagicItemInstance, treasure_weight_coins

        bag = MagicItemInstance(instance_id="magic-item-0001", template_id="bag_of_holding", identified=True)
        print(treasure_weight_coins(Inventory(purse=CoinPurse(gp=5000), items=[bag])))
        # 600
        print(treasure_weight_coins(Inventory(purse=CoinPurse(gp=300), items=[bag])))
        # 300
        ```
    """
    return _treasure_weight(inventory, unidentified_bags=False)


def _treasure_weight(inventory: Inventory, *, unidentified_bags: bool) -> int:
    """Return what the character's treasure weighs, in coins, packed in their bags of holding.

    Args:
        inventory: The inventory to weigh.
        unidentified_bags: Whether the bags the party hasn't identified take treasure too. The haul spreader counts
            them, because a bag that a haul makes lighter is identified at the end of the same command.
    """
    bags = _bags_of_holding(inventory, unidentified=unidentified_bags)
    return _packed_weight(_loose_treasure_coins(inventory), bags)


def _loose_treasure_coins(inventory: Inventory) -> int:
    """Return what the character's treasure weighs outside any bag of holding, in coins."""
    total = inventory.purse.total_coins
    total += sum(valuable.weight_coins for valuable in inventory.valuables)
    for instance in inventory.all_instances():
        if isinstance(instance, MagicItemInstance):
            total += _loose_magic_coins(instance)
    return total


def _loose_magic_coins(instance: MagicItemInstance) -> int:
    """Return what a magic item weighs as treasure, in coins, which is 0 for one that weighs as equipment or nothing."""
    template = magic_item_template(instance)
    return template.weight_coins * instance.quantity if template.category in _TREASURE_CATEGORIES else 0


_TREASURE_CATEGORIES = frozenset(
    {
        MagicItemCategory.POTION,
        MagicItemCategory.SCROLL,
        MagicItemCategory.ROD,
        MagicItemCategory.STAFF,
        MagicItemCategory.WAND,
    }
)
"""The magic item categories that weigh as treasure, from the SRD's encumbrance table, and never as equipment."""


@cache
def _bag_template_ids() -> frozenset[str]:
    """Return the ids of the magic item templates that are bags of holding, from the built-in catalog.

    A bag of holding's template has both `capacity_coins` and `loaded_weight_coins` params. The bag of devouring
    looks the same to the party, but its template has neither param, so it's never in the set. An adventure can't
    add a magic item, so the built-in catalog is the only one, and the set is built once.
    """
    from osrlib.data import load_magic_items

    return frozenset(
        template.id
        for template in load_magic_items().items
        if "capacity_coins" in template.params and "loaded_weight_coins" in template.params
    )


def _is_bag_of_holding(instance: MagicItemInstance) -> bool:
    """Return whether the item is a bag of holding."""
    return instance.template_id in _bag_template_ids()


def _bag_figures(instance: MagicItemInstance) -> list[tuple[int, int]]:
    """Return the capacity and the full weight, in coins, of each bag in the stack, one entry for each bag."""
    params = magic_item_template(instance).params
    return [(_int_param(params, "capacity_coins"), _int_param(params, "loaded_weight_coins"))] * instance.quantity


def _bags_of_holding(inventory: Inventory, *, unidentified: bool = False) -> list[tuple[int, int]]:
    """Return the capacity and the full weight, in coins, of each bag of holding the character has.

    The bags come in inventory order, which is the order the character fills them in. Only identified bags count,
    because an unidentified bag holds nothing, unless `unidentified` is true.
    """
    bags: list[tuple[int, int]] = []
    for instance in inventory.all_instances():
        if isinstance(instance, MagicItemInstance) and (unidentified or instance.identified):
            if _is_bag_of_holding(instance):
                bags.extend(_bag_figures(instance))
    return bags


def _packed_weight(loose: int, bags: list[tuple[int, int]]) -> int:
    """Return what `loose` coins of treasure weigh once the character packs it in the bags to make it lightest.

    Each bag takes up to its capacity and weighs the smaller of what it holds and its full weight. Filling one bag
    before starting the next gives the lightest load, because a bag that holds less than its full weight saves
    nothing. A load never weighs more with a bag than without one.
    """
    weight = 0
    for capacity, loaded in bags:
        if loose <= 0:
            break
        taken = min(loose, capacity)
        loose -= taken
        weight += min(taken, loaded)
    return weight + loose


def _bags_to_identify(inventory: Inventory) -> list[MagicItemInstance]:
    """Return the unidentified bags of holding that would take the character's treasure, in inventory order.

    A bag takes treasure when the treasure that the identified bags don't hold weighs more than the bag's full
    weight of 600 coins, because only then does the bag make the treasure lighter. Taking treasure is using the bag,
    and the first use of a magic item identifies it, so these are the bags the session identifies. The answer
    doesn't depend on the encumbrance option, because it's about what the party learns of the item, not about a
    load. Each bag returned counts as identified for the bags after it.

    Args:
        inventory: The inventory to check. It isn't changed.

    Returns:
        The bags to identify, empty for a character with no unidentified bag of holding.
    """
    candidates = [
        instance
        for instance in inventory.all_instances()
        if isinstance(instance, MagicItemInstance) and not instance.identified and _is_bag_of_holding(instance)
    ]
    if not candidates:
        return []
    loose = _loose_treasure_coins(inventory)
    known = _bags_of_holding(inventory)
    found: list[MagicItemInstance] = []
    for instance in candidates:
        with_bag = [*known, *_bag_figures(instance)]
        if _packed_weight(loose, with_bag) < _packed_weight(loose, known):
            found.append(instance)
            known = with_bag
    return found


def _room_left_coins(inventory: Inventory, mode: EncumbranceMode, *, limit: int | None = None) -> int | None:
    """Return how many more coins of treasure the character can take and still move, or `None` under `none`.

    Only identified bags of holding count, so the answer never shows what an unidentified item is. Past the
    maximum load every coin a character carries is in a bag, so the maximum load plus the bags' capacity is more
    than any character can take, and the search stops there. A `limit` lower than the maximum load replaces it, as
    the crawl's limit for a character who can't carry heavy items does.
    """
    if mode is EncumbranceMode.NONE:
        return None
    ceiling = _max_load_coins(inventory, mode) + sum(capacity for capacity, _ in _bags_of_holding(inventory)) + 1
    return _treasure_room_coins(inventory, mode, ceiling, limit=limit)


def _treasure_room_coins(
    inventory: Inventory,
    mode: EncumbranceMode,
    wanted: int,
    *,
    unidentified_bags: bool = False,
    limit: int | None = None,
) -> int:
    """Return how many more coins, up to `wanted`, the character can take and stay within the maximum load.

    It isn't the maximum load minus the weight carried, because of a bag of holding. Once a bag holds its full
    weight of 600 coins, the coins after it add nothing until the bag is full. Adding coins never makes the load
    lighter, so the function searches for the largest number that fits.

    Args:
        inventory: The inventory that takes the coins.
        mode: The encumbrance mode in play. Under `none`, nothing is weighed and the answer is `wanted`.
        wanted: The most coins on offer.
        unidentified_bags: Whether the bags the party hasn't identified take coins too, as they do for the haul
            spreader.
        limit: The load to stay within, in coins, when it's lower than the maximum load. `None` uses the maximum
            load.

    Returns:
        The number of coins, from 0 to `wanted`.
    """
    if mode is EncumbranceMode.NONE:
        return wanted
    if limit is None:
        limit = _max_load_coins(inventory, mode)
    equipment = equipment_weight_coins(inventory) if mode is EncumbranceMode.DETAILED else 0
    loose = _loose_treasure_coins(inventory)
    bags = _bags_of_holding(inventory, unidentified=unidentified_bags)

    def fits(coins: int) -> bool:
        return equipment + _packed_weight(loose + coins, bags) <= limit

    if not fits(0):
        return 0
    low, high = 0, wanted
    while low < high:
        middle = (low + high + 1) // 2
        if fits(middle):
            low = middle
        else:
            high = middle - 1
    return low


def equipment_weight_coins(inventory: Inventory) -> int:
    """Return the weight of a character's weapons, armour, and gear, in coins.

    Detailed encumbrance adds this to
    [`treasure_weight_coins`][osrlib.core.items.treasure_weight_coins]. Weapons, armour, and
    ammunition weigh their listed weights, times the number carried. Ammunition in the
    built-in catalog weighs 0, because the OSE SRD includes ammunition in the missile
    weapon's weight. Ammunition that an adventure bundles with a weight of its own counts
    that weight. Gear has no per-item weights, so carrying any gear at all adds a flat
    [`MISC_GEAR_WEIGHT_COINS`][osrlib.core.items.MISC_GEAR_WEIGHT_COINS] and no more.

    An enchanted weapon weighs what its mundane base item weighs. Enchanted armour or an
    enchanted shield weighs half of what its base item weighs, rounded down, because the
    rules make enchanted armour lighter than the mundane kind. The base item is the one in
    the instance's `base_item_id`, or in the template's when the instance has none. A magic
    staff has the mundane staff as its base, but it weighs as treasure, so it adds nothing here.

    Args:
        inventory: The inventory to weigh.

    Returns:
        The equipment weight in coins.

    Examples:
        A sword weighs 60 coins and chainmail 400. The rope is gear, so it adds a flat 80
        coins, which is what any amount of gear weighs:

        ```python
        from osrlib.core.items import CoinPurse, Inventory, equipment_weight_coins, purchase
        from osrlib.data import load_equipment

        catalog = load_equipment()
        inventory = Inventory(purse=CoinPurse(gp=100))
        for item_id in ("sword", "chainmail", "rope"):
            purchase(inventory, catalog.get(item_id))
        print(equipment_weight_coins(inventory))
        # 540
        ```
    """
    total, has_gear = _equipment_parts(inventory.all_instances())
    return total + MISC_GEAR_WEIGHT_COINS if has_gear else total


def _equipment_parts(instances: Iterable[ItemInstance | MagicItemInstance]) -> tuple[int, bool]:
    """Return what the weapons, armour, and ammunition among these items weigh, in coins, and whether any is gear."""
    from osrlib.data import load_equipment

    total = 0
    has_gear = False
    for instance in instances:
        if isinstance(instance, MagicItemInstance):
            template = magic_item_template(instance)
            base_id = _magic_base_item_id(instance)
            if base_id is None or template.category in _TREASURE_CATEGORIES:
                continue
            base = load_equipment().get(base_id)
            weight = getattr(base, "weight_coins", 0)
            if template.category is MagicItemCategory.ARMOUR:
                weight //= 2
            total += weight
            continue
        template = instance.template
        if isinstance(template, WeaponTemplate | ArmourTemplate | AmmunitionTemplate):
            total += template.weight_coins * instance.quantity
        else:
            has_gear = True
    return total, has_gear


def tracked_weight_coins(inventory: Inventory, mode: EncumbranceMode) -> int:
    """Return the weight the encumbrance rules in play count, in coins.

    Call this instead of the two weighing functions, because the answer depends on
    the `encumbrance` setting of [`Ruleset`][osrlib.core.ruleset.Ruleset]. This is the
    weight [`movement_rate_feet`][osrlib.core.items.movement_rate_feet] compares against
    [`MAX_LOAD_COINS`][osrlib.core.items.MAX_LOAD_COINS].

    Args:
        inventory: The inventory to weigh.
        mode: The encumbrance mode in play, the `encumbrance` field of the ruleset.

    Returns:
        0 when nothing is tracked, the treasure weight under basic encumbrance, and
        treasure plus equipment under detailed.

    Examples:
        ```python
        from osrlib.core.items import CoinPurse, Inventory, tracked_weight_coins
        from osrlib.core.ruleset import EncumbranceMode

        inventory = Inventory(purse=CoinPurse(gp=300))
        print(
            tracked_weight_coins(inventory, EncumbranceMode.NONE),
            tracked_weight_coins(inventory, EncumbranceMode.BASIC),
        )
        # 0 300
        ```
    """
    return _tracked_weight(inventory, mode, unidentified_bags=False)


def _tracked_weight(inventory: Inventory, mode: EncumbranceMode, *, unidentified_bags: bool) -> int:
    """Return the weight the encumbrance mode counts, in coins, with or without the unidentified bags of holding."""
    if mode is EncumbranceMode.NONE:
        return 0
    treasure = _treasure_weight(inventory, unidentified_bags=unidentified_bags)
    if mode is EncumbranceMode.BASIC:
        return treasure
    return treasure + equipment_weight_coins(inventory)


class _HaulWeight:
    """What a carrier's load weighs as a haul is packed, kept up item by item.

    It gives the weight that `_tracked_weight` gives with the unidentified bags of holding counted, under the basic or
    the detailed mode. That function reads the whole inventory, so asking it before each item of a haul takes time that
    grows with the square of the haul.
    """

    def __init__(self, inventory: Inventory, mode: EncumbranceMode) -> None:
        self._detailed = mode is EncumbranceMode.DETAILED
        self._loose = _loose_treasure_coins(inventory)
        self._bags = _bags_of_holding(inventory, unidentified=True)
        self._equipment = equipment_weight_coins(inventory) if self._detailed else 0
        self._has_gear = self._detailed and _equipment_parts(inventory.all_instances())[1]

    @property
    def coins(self) -> int:
        """The weight the encumbrance mode counts, in coins."""
        return _packed_weight(self._loose, self._bags) + self._equipment

    def coins_with(self, goods: ItemInstance | MagicItemInstance | ValuableInstance) -> int:
        """Return what the load would weigh with one more item or valuable in it."""
        loose, bags, equipment, _ = self._parts(goods)
        return _packed_weight(self._loose + loose, self._bags + bags) + self._equipment + equipment

    def add(self, goods: ItemInstance | MagicItemInstance | ValuableInstance) -> None:
        """Count one more item or valuable."""
        loose, bags, equipment, has_gear = self._parts(goods)
        self._loose += loose
        self._bags += bags
        self._equipment += equipment
        self._has_gear = self._has_gear or has_gear

    def _parts(
        self, goods: ItemInstance | MagicItemInstance | ValuableInstance
    ) -> tuple[int, list[tuple[int, int]], int, bool]:
        """Return what one more item adds: its treasure weight, its bags, its equipment weight, and if it's gear."""
        if isinstance(goods, ValuableInstance):
            return goods.weight_coins, [], 0, False
        equipment, has_gear = _equipment_parts((goods,)) if self._detailed else (0, False)
        if has_gear and not self._has_gear:
            equipment += MISC_GEAR_WEIGHT_COINS
        if not isinstance(goods, MagicItemInstance):
            return 0, [], equipment, has_gear
        return _loose_magic_coins(goods), _bag_figures(goods) if _is_bag_of_holding(goods) else [], equipment, False


_BASIC_RATES: dict[ArmourCategory | None, tuple[int, int]] = {
    None: (120, 90),
    ArmourCategory.LIGHT: (90, 60),
    ArmourCategory.HEAVY: (60, 30),
}

_DETAILED_RATES: tuple[tuple[int, int], ...] = ((400, 120), (600, 90), (800, 60), (MAX_LOAD_COINS, 30))


def _int_param(params: Mapping[str, Any], key: str, default: int = 0) -> int:
    """Read an integer param from schema-validated data the type checker can't narrow by key."""
    return int(params.get(key, default))


def _tuple_param(params: Mapping[str, Any], key: str) -> tuple[int | str, ...]:
    """Read a tuple param from schema-validated data, or an empty tuple when the key is absent."""
    value = params.get(key, ())
    return value if isinstance(value, tuple) else ()


def _magic_base_item_id(instance: MagicItemInstance) -> str | None:
    """Return the equipment id of an enchanted item's mundane base, or `None` when it has none.

    The instance's `base_item_id` comes first, because
    [`instantiate_magic_item`][osrlib.core.treasure.instantiate_magic_item] records a rolled
    item's base there. Otherwise the template's `base_item_id` applies. That covers an item whose
    template sets its base, like a shield +1 whose instance has no `base_item_id`.
    """
    return instance.base_item_id or magic_item_template(instance).base_item_id


def _load_bonus_coins(inventory: Inventory, mode: EncumbranceMode) -> int:
    """Return how far worn items raise the detailed encumbrance bands and the maximum load, in coins.

    Gauntlets of ogre power add their template's `max_load_bonus_coins` while they're worn.
    Their page gives the extra weight in terms of detailed encumbrance, so the bonus is 0 under
    the other modes. Two items with the bonus don't stack. The largest applies.

    Args:
        inventory: The inventory whose equipped items to read.
        mode: The encumbrance mode in play.

    Returns:
        The bonus in coins, 0 when nothing worn grants one.
    """
    if mode is not EncumbranceMode.DETAILED:
        return 0
    return max(
        (
            _int_param(magic_item_template(instance).params, "max_load_bonus_coins")
            for instance in inventory.equipped_instances()
            if isinstance(instance, MagicItemInstance)
        ),
        default=0,
    )


def _max_load_coins(inventory: Inventory, mode: EncumbranceMode) -> int:
    """Return the most weight the character can carry and still move, in coins.

    It's [`MAX_LOAD_COINS`][osrlib.core.items.MAX_LOAD_COINS], raised under detailed
    encumbrance by worn gauntlets of ogre power.

    Args:
        inventory: The inventory whose equipped items to read.
        mode: The encumbrance mode in play.

    Returns:
        The maximum load in coins.
    """
    return MAX_LOAD_COINS + _load_bonus_coins(inventory, mode)


def _movement_bands(inventory: Inventory, mode: EncumbranceMode) -> tuple[tuple[int, int], ...]:
    """Return the detailed encumbrance bands as `(up_to_coins, movement_rate_feet)` pairs, lightest first.

    Each band's limit includes its own value, and worn gauntlets of ogre power raise every limit by their bonus.
    [`movement_rate_feet`][osrlib.core.items.movement_rate_feet] reads its detailed rate from these bands, and the
    player view shows them, so the two can't disagree. The other modes have no weight bands, so the answer is empty
    for them.

    Args:
        inventory: The inventory whose equipped items to read.
        mode: The encumbrance mode in play.

    Returns:
        The bands, or an empty tuple under `none` and `basic`.
    """
    if mode is not EncumbranceMode.DETAILED:
        return ()
    bonus = _load_bonus_coins(inventory, mode)
    return tuple((threshold + bonus, rate) for threshold, rate in _DETAILED_RATES)


def _worn_armour_category(worn: Any) -> ArmourCategory | None:
    """Return the worn body armour's category, resolving enchanted armour's base.

    Enchanted armour has the movement rate of its mundane base: enchantment halves the weight, not the
    bulk, so +1 plate is still heavy for the basic encumbrance rates.

    Args:
        worn: The `worn_armour` slot's instance, or `None`.

    Returns:
        The armour category, or `None` for unarmoured.
    """
    if worn is None:
        return None
    if isinstance(worn, MagicItemInstance):
        base_id = _magic_base_item_id(worn)
        if base_id is None:
            return None
        from osrlib.data import load_equipment

        base = load_equipment().get(base_id)
        return base.category if isinstance(base, ArmourTemplate) else None
    return worn.template.category if isinstance(worn.template, ArmourTemplate) else None


def movement_rate_feet(inventory: Inventory, ruleset: Ruleset, carrying_treasure: bool = False) -> int:
    """Return how far a character moves in one exploration turn, in feet.

    A dungeon crawl uses this number: how far a party gets on a turn of careful
    movement. [`Character.movement_rate`][osrlib.core.character.Character.movement_rate] is
    the shorthand when you have a character rather than a bare inventory. Pass the result to
    [`encounter_movement_rate`][osrlib.core.items.encounter_movement_rate] for the rate
    inside a fight, a third of this one.

    What sets the rate depends on the `encumbrance` setting of
    [`Ruleset`][osrlib.core.ruleset.Ruleset]:

    - `none`: always
      [`BASE_MOVEMENT_FEET`][osrlib.core.items.BASE_MOVEMENT_FEET]. Nothing is weighed and
      no load limit applies.
    - `basic`: the armour being worn, and `carrying_treasure`. Unarmoured, the rate is
      120', or 90' when carrying treasure. Light armour gives 90' or 60', and heavy armour
      60' or 30'.
    - `detailed`: the weight carried. The rate is 120' up to 400 coins, 90' up to 600, 60'
      up to 800, and 30' up to the maximum load. Each limit includes its own value. Worn
      gauntlets of ogre power add 1,000 coins to every limit and to the maximum load. So the
      wearer moves at 120' up to 1,400 coins.

    Under `basic` and `detailed`, a character carrying more than the maximum load can't move
    at all. The maximum load is [`MAX_LOAD_COINS`][osrlib.core.items.MAX_LOAD_COINS], plus
    the gauntlets' bonus under `detailed`.

    Args:
        inventory: The inventory to weigh.
        ruleset: The ruleset whose `encumbrance` setting selects the rule.
        carrying_treasure: Whether the character is carrying a significant amount of
            treasure, under basic encumbrance. The tabletop rules leave "significant" to
            the referee, and so does osrlib: you set this, and osrlib has no threshold
            for it. Ignored under the other two modes.

    Returns:
        The movement rate in feet per turn: 120, 90, 60, 30, or 0.

    Examples:
        ```python
        from osrlib.core.items import Inventory, ItemInstance, movement_rate_feet
        from osrlib.core.ruleset import Ruleset
        from osrlib.data import load_equipment

        plate = ItemInstance(template=load_equipment().get("plate_mail"))
        inventory = Inventory(worn_armour=plate)
        print(
            movement_rate_feet(inventory, Ruleset()),
            movement_rate_feet(inventory, Ruleset(), carrying_treasure=True),
        )
        # 60 30
        ```
    """
    mode = ruleset.encumbrance
    if mode is EncumbranceMode.NONE:
        return BASE_MOVEMENT_FEET
    tracked = tracked_weight_coins(inventory, mode)
    if tracked > _max_load_coins(inventory, mode):
        return 0
    if mode is EncumbranceMode.BASIC:
        without, with_treasure = _BASIC_RATES[_worn_armour_category(inventory.worn_armour)]
        return with_treasure if carrying_treasure else without
    for up_to_coins, rate in _movement_bands(inventory, mode):
        if tracked <= up_to_coins:
            return rate
    return 0  # unreachable: tracked past the maximum load returned above


def encounter_movement_rate(base_rate_feet: int) -> int:
    """Return how far a character moves in one combat round, in feet.

    The encounter rate is a third of the exploration rate, rounded down. It's the figure
    printed in parentheses on the movement tables, as in 120' (40'). osrlib doesn't store it,
    so compute it again from a fresh exploration rate whenever the load changes.

    Args:
        base_rate_feet: The exploration movement rate, from
            [`movement_rate_feet`][osrlib.core.items.movement_rate_feet]. Not negative.

    Returns:
        The rate in feet per round.

    Raises:
        ValueError: If `base_rate_feet` is negative.

    Examples:
        ```python
        from osrlib.core.items import encounter_movement_rate

        print(encounter_movement_rate(120), encounter_movement_rate(60))
        # 40 20
        ```
    """
    if base_rate_feet < 0:
        raise ValueError(f"movement rate must be non-negative, got {base_rate_feet}")
    return base_rate_feet // 3


def validate_purchase(purse: CoinPurse, template: ItemTemplate, lots: int = 1) -> list[Rejection]:
    """Check whether a character can afford to buy `lots` of an item.

    The check half of [`purchase`][osrlib.core.items.purchase], which raises where this
    reports. Call this when you want a reason to show a player rather than an exception:
    a shop screen that greys out what the party can't afford, or a command that rejects.

    A purchase lot is what one purchase at the item's listed price delivers. See
    [`purchase`][osrlib.core.items.purchase] for what a lot buys.

    Args:
        purse: The buyer's purse.
        template: The item to buy.
        lots: How many purchase lots. Positive.

    Returns:
        The reasons the purchase can't go ahead, as
        [`Rejection`][osrlib.core.validation.Rejection]s. Empty when it can. The only
        reason here is `items.purchase.insufficient_funds`.

    Raises:
        ValueError: If `lots` isn't positive.

    Examples:
        ```python
        from osrlib.core.items import CoinPurse, validate_purchase
        from osrlib.data import load_equipment

        purse = CoinPurse(gp=5)
        sword = load_equipment().get("sword")
        print([rejection.code for rejection in validate_purchase(purse, sword)])
        # ['items.purchase.insufficient_funds']
        ```
    """
    if lots < 1:
        raise ValueError(f"lots must be positive, got {lots}")
    cost = template.cost_gp * lots
    if not purse.can_afford(cost):
        return [Rejection(code="items.purchase.insufficient_funds", params={"item": template.id, "cost_gp": cost})]
    return []


def purchase(inventory: Inventory, template: ItemTemplate, lots: int = 1) -> ItemInstance:
    """Buy `lots` of an item, pay for it out of the purse, and add it to the inventory.

    Call this to buy equipment for a character outside a session. In a session the
    [`PurchaseEquipment`][osrlib.crawl.commands.PurchaseEquipment] command does this and
    records it. Check first with
    [`validate_purchase`][osrlib.core.items.validate_purchase] if you would rather have a
    reason than an exception.

    A purchase lot is what one purchase at the item's listed price delivers. Gear and
    ammunition come in lots of the size the catalog prints, so one purchase of torches costs
    1 gp and yields six torches. Weapons and armour have no lot size, so one lot is one
    item. `lots` multiplies both the price and what you get: two lots of torches cost 2 gp
    and yield twelve torches, in one stack.

    Args:
        inventory: The buyer's inventory. Mutated: the purse is charged and the new stack
            is appended to the item list.
        template: The item to buy, from
            [`EquipmentCatalog.get`][osrlib.core.items.EquipmentCatalog.get].
        lots: How many purchase lots. Positive.

    Returns:
        The new stack, which is also now in the inventory's item list. Pass it to
        [`equip`][osrlib.core.items.equip] to put it to use.

    Raises:
        ValueError: If `lots` isn't positive, or the purse can't cover the price.
            Buying what you can't afford is a programming mistake, not a rejection a
            player should see. Call
            [`validate_purchase`][osrlib.core.items.validate_purchase] first.

    Examples:
        ```python
        from osrlib.core.items import CoinPurse, Inventory, purchase
        from osrlib.data import load_equipment

        inventory = Inventory(purse=CoinPurse(gp=10))
        torches = purchase(inventory, load_equipment().get("torch"), lots=2)
        print(torches.quantity, inventory.purse.gp)
        # 12 8
        ```
    """
    rejections = validate_purchase(inventory.purse, template, lots)
    if rejections:
        raise ValueError(f"illegal purchase: {[rejection.code for rejection in rejections]}")
    inventory.purse.spend(template.cost_gp * lots)
    instance = ItemInstance(template=template, quantity=_lot_quantity(template) * lots)
    inventory.items.append(instance)
    return instance


def _lot_quantity(template: ItemTemplate) -> int:
    """How many units one purchase of an item at its listed price delivers."""
    return template.lot_size if isinstance(template, GearTemplate | AmmunitionTemplate) else 1


def _wielded_qualities(instance: ItemInstance | MagicItemInstance) -> tuple[WeaponQuality, ...]:
    """Return a wielded instance's weapon qualities. For an enchanted weapon, return its base item's."""
    if isinstance(instance, MagicItemInstance):
        base_id = _magic_base_item_id(instance)
        if base_id is None:
            return ()
        from osrlib.data import load_equipment

        base = load_equipment().get(base_id)
        return getattr(base, "qualities", ())
    template = instance.template
    facet = getattr(template, "combat", None) or template
    return getattr(facet, "qualities", ()) or ()


def _enchanted_weapon(instance: ItemInstance | MagicItemInstance) -> bool:
    """Return whether an item is a magic weapon whose enchantment reaches the attack roll when it's swung or shot.

    Every enchanted sword and weapon counts, cursed ones too. A magic staff counts only when its swing takes a bonus,
    which in the built-in catalog is the staff of snakes and the staff of wizardry. Every other staff swings as the
    mundane staff (see [`attack_facet`][osrlib.core.combat.attack_facet]).
    """
    if not isinstance(instance, MagicItemInstance):
        return False
    template = magic_item_template(instance)
    if template.category in (MagicItemCategory.SWORD, MagicItemCategory.WEAPON):
        return True
    return template.category is MagicItemCategory.STAFF and (template.attack_bonus != 0 or template.damage_bonus != 0)


def _caster_kind(definition: ClassDefinition) -> str | None:
    """Return `"arcane"` or `"divine"` from the class's casting tag, or `None` for no caster."""
    for ability in definition.abilities:
        if ability.tag == "arcane_magic":
            return "arcane"
        if ability.tag == "divine_magic":
            return "divine"
    return None


def usable_by_class(template: MagicItemTemplate, definition: ClassDefinition) -> bool:
    """Return whether a character of this class can use a magic item.

    The rules restrict some items to particular classes or to spell casters, and this function
    checks a class against those restrictions.
    [`validate_equip`][osrlib.core.items.validate_equip] applies it to rods, wands, and
    miscellaneous items. A session applies it when a character uses a staff's powers. Call it
    directly when you decide which magic items to offer a player.

    Enchanted swords, weapons, and armour aren't restricted here: their pages defer to the
    class's ordinary armour and weapon policies, which apply to the mundane item underneath.
    Neither is wielding a magic staff, which follows the weapon policy for the mundane staff.

    Args:
        template: The magic item template.
        definition: The character's class definition, from
            [`ClassCatalog.get`][osrlib.core.classes.ClassCatalog.get].

    Returns:
        True when the class may use the item.

    Examples:
        ```python
        from osrlib.core.items import usable_by_class
        from osrlib.data import load_classes, load_magic_items

        staff = load_magic_items().get("staff_of_healing")
        classes = load_classes()
        print(
            usable_by_class(staff, classes.get("cleric")),
            usable_by_class(staff, classes.get("magic_user")),
        )
        # True False
        ```
    """
    usable = template.usable_by
    if usable.kind == "all":
        return True
    if usable.kind == "classes":
        return definition.id in usable.class_ids
    kind = _caster_kind(definition)
    if kind is None:
        return False
    return usable.caster == "any" or usable.caster == kind


def _validate_equip_magic(
    definition: ClassDefinition, instance: MagicItemInstance, inventory: Inventory | None
) -> list[Rejection]:
    """Validate equipping a magic item against the base item's policies and the item's usability.

    Enchanted arms and magic staves resolve through the base item's armour and weapon policies exactly like
    their mundane counterparts, so a magic staff takes the rules of the mundane staff. The one exception is a
    class that an identified staff's `melee_class_ids` param lists, which wields that staff whatever its weapon
    policy says, though the staff is still two-handed. An unidentified staff takes the mundane staff's rules for
    every class, so the answer can't tell one unidentified staff from another. Rings cap at two
    (`items.ring.hands_full`, the slot cap standing in for the rule that more than two rings make none of them work).
    Rods, wands, and miscellaneous items are checked against the item's `usable_by`. Potions, scrolls, and ammunition
    are not equippable.
    """
    from osrlib.data import load_equipment

    template = magic_item_template(instance)
    if template.category is MagicItemCategory.RING:
        if inventory is not None and len(inventory.rings) >= MAX_RINGS_WORN:
            return [Rejection(code="items.ring.hands_full", params={"item": instance.instance_id})]
        return []
    if template.category in (MagicItemCategory.POTION, MagicItemCategory.SCROLL):
        return [Rejection(code="items.equip.not_equippable", params={"item": instance.instance_id})]
    if template.category in _ARMS_CATEGORIES:
        base_id = _magic_base_item_id(instance)
        if base_id is None:
            return [Rejection(code="items.equip.not_equippable", params={"item": instance.instance_id})]
        base = load_equipment().get(base_id)
        if isinstance(base, AmmunitionTemplate):
            return [Rejection(code="items.equip.not_equippable", params={"item": instance.instance_id})]
        if (
            isinstance(base, WeaponTemplate)
            and instance.identified
            and definition.id in _tuple_param(template.params, "melee_class_ids")
        ):
            return _two_handed_rejections(base, inventory)
        return validate_equip(definition, ItemInstance(template=base), inventory)
    if not usable_by_class(template, definition):
        return [Rejection(code="items.equip.not_usable", params={"item": instance.instance_id})]
    return []


_ARMS_CATEGORIES = frozenset(
    {MagicItemCategory.SWORD, MagicItemCategory.WEAPON, MagicItemCategory.ARMOUR, MagicItemCategory.STAFF}
)
"""The magic item categories whose items equip as the mundane item underneath them."""


def _weapon_policy_rejections(definition: ClassDefinition, template: WeaponTemplate) -> list[Rejection]:
    """Return the rejection of a weapon the class's weapon policy doesn't allow, or nothing when it does."""
    policy = definition.weapons
    if policy.kind is WeaponPolicyKind.ALLOWED and template.id not in policy.weapon_ids:
        return [Rejection(code="items.equip.weapon_not_allowed", params={"class": definition.id, "item": template.id})]
    if policy.kind is WeaponPolicyKind.FORBIDDEN and template.id in policy.weapon_ids:
        return [Rejection(code="items.equip.weapon_forbidden", params={"class": definition.id, "item": template.id})]
    return []


def _two_handed_rejections(template: WeaponTemplate, inventory: Inventory | None) -> list[Rejection]:
    """Return the rejection of a two-handed weapon while a shield is worn, or nothing when there's no clash."""
    if WeaponQuality.TWO_HANDED in template.qualities and inventory is not None and inventory.shield is not None:
        return [Rejection(code="items.equip.two_handed_with_shield", params={"item": template.id})]
    return []


def _displaced_rejections(inventory: Inventory | None, slot: Literal["shield", "worn_armour"]) -> list[Rejection]:
    """Return why the item in a single-item slot can't make room for another, or nothing when it can.

    Equipping a shield or a suit of armour sends the one already worn back to the item list, which is taking it off.
    So the answer is [`validate_unequip`][osrlib.core.items.validate_unequip]'s for the worn item: `items.curse.stuck`
    when its curse is revealed, and nothing for an empty slot, an item whose curse isn't revealed, or no inventory.
    """
    if inventory is None:
        return []
    worn = inventory.shield if slot == "shield" else inventory.worn_armour
    return [] if worn is None else validate_unequip(inventory, worn)


def validate_unequip(inventory: Inventory, instance: ItemInstance | MagicItemInstance) -> list[Rejection]:
    """Check whether an equipped item can be taken off.

    The check half of [`unequip`][osrlib.core.items.unequip], which raises where this
    reports. There's one reason it can fail: a cursed item whose curse is revealed
    stays on its bearer until the *remove curse* spell lifts the curse. Every cursed item's
    page in the SRD prints that rule.

    Args:
        inventory: The inventory that contains the item.
        instance: The equipped item, the object itself in one of the inventory's slots.

    Returns:
        The reasons it can't come off, as
        [`Rejection`][osrlib.core.validation.Rejection]s. Empty when it can. The only
        reason is `items.curse.stuck`.

    Raises:
        ValueError: If the item isn't equipped in this inventory, whatever curse it has. Only
            an equipped item can be taken off, so asking about any other item is a mistake in
            the call, not a move the rules refuse.

    Examples:
        ```python
        from osrlib.core.items import Inventory, MagicItemInstance, validate_unequip

        ring = MagicItemInstance(instance_id="magic-item-0001", template_id="ring_of_weakness", cursed_revealed=True)
        inventory = Inventory(rings=[ring])
        print([rejection.code for rejection in validate_unequip(inventory, ring)])
        # ['items.curse.stuck']
        ```
    """
    if not any(existing is instance for existing in inventory.equipped_instances()):
        raise ValueError("only an equipped instance can be unequipped, and this one is not equipped")
    if isinstance(instance, MagicItemInstance) and instance.cursed_revealed:
        return [Rejection(code="items.curse.stuck", params={"item": instance.instance_id})]
    return []


def _remove_by_identity(collection: list, instance: object) -> None:
    """Remove the instance itself, by identity, from a list of instances.

    Two stacks of the same mundane item compare equal, so `list.remove` could take the wrong one
    and leave the instance in two places.
    """
    for index, existing in enumerate(collection):
        if existing is instance:
            del collection[index]
            return
    raise ValueError("the instance isn't in the list")


def validate_equip(
    definition: ClassDefinition, instance: ItemInstance | MagicItemInstance, inventory: Inventory | None = None
) -> list[Rejection]:
    """Check whether a character of this class can equip an item.

    The check half of [`equip`][osrlib.core.items.equip], which raises where this reports.
    Call it to decide what to offer a player: which weapons a magic-user can pick
    up, why a cleric can't draw the sword the party just found.

    What it enforces:

    - The class's armour policy: whether armour is allowed at all, and whether this suit is,
      and whether shields are.
    - The class's weapon policy, which covers the weapons list only. Gear with a combat use
      (torch, holy water, burning oil) is exempt and always equippable, so a magic-user can
      throw oil. That exemption is an adaptation, a reading osrlib chooses where the rules
      are unclear. Nobody can equip gear without a combat use, or ammunition.
    - Two-handed weapons and shields, which can't be used together. Whichever of the pair
      comes second is rejected, so this check reads what is already equipped: pass
      `inventory` whenever you have one.
    - The shield and suit already worn, which an equip sends back to the item list. The
      equip is refused with whatever [`validate_unequip`][osrlib.core.items.validate_unequip]
      says for the worn item, `items.curse.stuck` for one whose curse is revealed. A worn item
      that can come off is displaced. This check reads the inventory too, and runs after the
      class checks.
    - For magic items: enchanted arms and magic staves resolve through the policies of the
      mundane item underneath, rings against the two-ring cap, and rods, wands, and
      miscellaneous items against the usability of the item. See
      [`usable_by_class`][osrlib.core.items.usable_by_class]. Potions and scrolls aren't
      equipment.
    - A magic staff is a mundane staff underneath, so a class that may wield a staff wields
      every magic staff, whoever may use its powers. A class that an identified staff's
      `melee_class_ids` param lists wields that staff whatever its weapon policy says. In the
      built-in catalog that's the magic-user, who may use only daggers otherwise, and the staves
      of power, striking, and wizardry, because the OSE SRD says a magic-user can "use the
      *staff of power*, *staff of striking*, and *staff of wizardry* in melee". Until the staff
      is identified, every class gets the mundane staff's answer for it, so a magic-user's equip
      of any unidentified staff is refused with `items.equip.weapon_not_allowed` and the refusal
      doesn't tell the staves apart. A staff is two-handed either way.

    Args:
        definition: The character's class definition, from
            [`ClassCatalog.get`][osrlib.core.classes.ClassCatalog.get].
        instance: The item to equip.
        inventory: The inventory whose equipped items the check reads, for the rule against a
            two-handed weapon with a shield and for the ring cap. Leave it out only when there's no
            inventory yet. Without it, neither check runs.

    Returns:
        The reasons it can't be equipped, as
        [`Rejection`][osrlib.core.validation.Rejection]s. Empty when it can. The reasons
        are `items.equip.armour_forbidden`, `items.equip.armour_not_allowed`,
        `items.equip.shield_forbidden`, `items.equip.weapon_not_allowed`,
        `items.equip.weapon_forbidden`, `items.equip.two_handed_with_shield`,
        `items.equip.not_equippable`, `items.equip.not_usable`, `items.ring.hands_full`, and
        `items.curse.stuck`, for the worn shield or suit that the item would displace.

    Examples:
        ```python
        from osrlib.core.items import ItemInstance, validate_equip
        from osrlib.data import load_classes, load_equipment

        catalog = load_equipment()
        cleric = load_classes().get("cleric")
        print([rejection.code for rejection in validate_equip(cleric, ItemInstance(template=catalog.get("sword")))])
        # ['items.equip.weapon_not_allowed']
        print([rejection.code for rejection in validate_equip(cleric, ItemInstance(template=catalog.get("mace")))])
        # []
        ```
    """
    if isinstance(instance, MagicItemInstance):
        return _validate_equip_magic(definition, instance, inventory)
    template = instance.template
    if isinstance(template, ArmourTemplate):
        if template.is_shield:
            if not definition.armour.shields_allowed:
                return [Rejection(code="items.equip.shield_forbidden", params={"class": definition.id})]
            if inventory is not None and any(
                WeaponQuality.TWO_HANDED in _wielded_qualities(wielded) for wielded in inventory.wielded
            ):
                return [Rejection(code="items.equip.two_handed_with_shield", params={"class": definition.id})]
            return _displaced_rejections(inventory, "shield")
        if definition.armour.kind is ArmourPolicyKind.NONE:
            return [Rejection(code="items.equip.armour_forbidden", params={"class": definition.id})]
        if definition.armour.kind is ArmourPolicyKind.LEATHER_ONLY and template.id != "leather":
            return [
                Rejection(
                    code="items.equip.armour_not_allowed",
                    params={"class": definition.id, "item": template.id},
                )
            ]
        return _displaced_rejections(inventory, "worn_armour")
    if isinstance(template, WeaponTemplate):
        return _weapon_policy_rejections(definition, template) or _two_handed_rejections(template, inventory)
    if isinstance(template, GearTemplate) and template.combat is not None:
        return []
    return [Rejection(code="items.equip.not_equippable", params={"item": template.id})]


def _is_shield_instance(instance: ItemInstance | MagicItemInstance) -> bool:
    """Return whether an instance is the shield, mundane or enchanted."""
    if isinstance(instance, MagicItemInstance):
        return _magic_base_item_id(instance) == "shield"
    return isinstance(instance.template, ArmourTemplate) and instance.template.is_shield


def _is_body_armour_instance(instance: ItemInstance | MagicItemInstance) -> bool:
    """Return whether an instance is a suit of body armour, mundane or enchanted."""
    if isinstance(instance, MagicItemInstance):
        template = magic_item_template(instance)
        return template.category is MagicItemCategory.ARMOUR and not _is_shield_instance(instance)
    return isinstance(instance.template, ArmourTemplate) and not instance.template.is_shield


def equip(inventory: Inventory, definition: ClassDefinition, instance: ItemInstance | MagicItemInstance) -> None:
    """Move an item out of the item list and into use.

    Call this to arm a character outside a session. In a session the
    [`EquipItem`][osrlib.crawl.commands.EquipItem] command does this and records it. Check
    first with [`validate_equip`][osrlib.core.items.validate_equip] if you would rather have
    a reason than an exception.

    Where the item goes depends on what it is: body armour to the worn slot, a shield to the
    shield slot, rings to the ring slots, and everything else that can be equipped to the
    wielded list. That includes weapons, torches, wands, and other magic devices and
    miscellaneous magic items. Whatever was in the armour or shield slot
    goes back to the item list, taken off as [`unequip`][osrlib.core.items.unequip] takes it
    off, so a worn item whose curse is revealed can't make room and the call raises. The item
    leaves the item list, so it's in exactly one place afterwards.

    Args:
        inventory: The inventory. Mutated.
        definition: The character's class definition, from
            [`ClassCatalog.get`][osrlib.core.classes.ClassCatalog.get].
        instance: The item to equip. It must be in this inventory's item list. Equip what
            the character is carrying, not a template or a copy.

    Raises:
        ValueError: If the item isn't in the item list, the class can't equip it, or it's a
            shield or suit of armour and the one already worn has a revealed curse, so it can't
            come off. The message for a revealed curse includes `items.curse.stuck`. The call
            checks before it changes anything, so a refused equip leaves the inventory as it was.
            Call [`validate_equip`][osrlib.core.items.validate_equip] first for the reason.

    Examples:
        ```python
        from osrlib.core.items import CoinPurse, Inventory, equip, purchase
        from osrlib.data import load_classes, load_equipment

        inventory = Inventory(purse=CoinPurse(gp=50))
        fighter = load_classes().get("fighter")
        sword = purchase(inventory, load_equipment().get("sword"))
        equip(inventory, fighter, sword)
        print(len(inventory.items), [held.template.id for held in inventory.wielded])
        # 0 ['sword']
        ```
    """
    if not any(existing is instance for existing in inventory.items):
        raise ValueError("only an instance in the inventory's item list can be equipped")
    rejections = validate_equip(definition, instance, inventory)
    if rejections:
        raise ValueError(f"illegal equip: {[rejection.code for rejection in rejections]}")
    _remove_by_identity(inventory.items, instance)
    if isinstance(instance, MagicItemInstance) and magic_item_template(instance).category is MagicItemCategory.RING:
        inventory.rings.append(instance)
    elif _is_shield_instance(instance):
        if inventory.shield is not None:
            inventory.items.append(inventory.shield)
        inventory.shield = instance
    elif _is_body_armour_instance(instance):
        if inventory.worn_armour is not None:
            inventory.items.append(inventory.worn_armour)
        inventory.worn_armour = instance
    else:
        inventory.wielded.append(instance)


def unequip(inventory: Inventory, instance: ItemInstance | MagicItemInstance) -> None:
    """Take an item out of use and put it back in the item list.

    The reverse of [`equip`][osrlib.core.items.equip]. In a session the
    [`UnequipItem`][osrlib.crawl.commands.UnequipItem] command does this and records it.
    Check first with [`validate_unequip`][osrlib.core.items.validate_unequip] if you would
    rather have a reason than an exception, since a revealed cursed item can't be taken off
    at all.

    Args:
        inventory: The inventory. Mutated.
        instance: The equipped item, the object itself, from whichever slot it's in.

    Raises:
        ValueError: If the item isn't equipped in this inventory, whatever curse it has, or if
            it's equipped and its curse has been revealed. The message for a revealed curse
            includes `items.curse.stuck`.

    Examples:
        ```python
        from osrlib.core.items import CoinPurse, Inventory, equip, purchase, unequip
        from osrlib.data import load_classes, load_equipment

        inventory = Inventory(purse=CoinPurse(gp=50))
        sword = purchase(inventory, load_equipment().get("sword"))
        equip(inventory, load_classes().get("fighter"), sword)

        unequip(inventory, sword)
        print(len(inventory.wielded), [held.template.id for held in inventory.items])
        # 0 ['sword']
        ```
    """
    rejections = validate_unequip(inventory, instance)
    if rejections:
        raise ValueError(f"illegal unequip: {[rejection.code for rejection in rejections]}")
    if inventory.worn_armour is instance:
        inventory.worn_armour = None
    elif inventory.shield is instance:
        inventory.shield = None
    elif any(existing is instance for existing in inventory.wielded):
        _remove_by_identity(inventory.wielded, instance)
    else:
        _remove_by_identity(inventory.rings, instance)
    inventory.items.append(instance)

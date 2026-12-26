"""NPC adventuring parties: rival groups of adventurers, generated with the SRD's procedure.

An NPC (non-player character) is a person in the game who isn't one of the players' characters. An
NPC party is a group of NPC adventurers with classes, levels, gear, and treasure, like the
players' party. A row of a wandering monster table can be an NPC party, or you can place one in
an adventure as rivals.

[`generate_npc_party`][osrlib.core.npc.generate_npc_party] is the entry point. Pass it the kind of
party, `"basic"` or `"expert"`, and how many members it has. Also pass two seeded streams and an
[`IdAllocator`][osrlib.core.monsters.IdAllocator] for the members' ids. It returns an
[`NpcParty`][osrlib.core.npc.NpcParty]: the members with their gear and memorized spells, the
alignment they share, and the treasure they carry. In a session, the engine generates a party
and opens an encounter with it for you when it resolves a
[`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty] command.

The members are [`Character`][osrlib.core.character.Character] models, the same model as the
players' characters, so every function that takes a character takes them. They fight with the
functions in [`osrlib.core.combat`][osrlib.core.combat] and cast with the functions in
[`osrlib.core.spells`][osrlib.core.spells]. When the players defeat one,
[`npc_defeat_xp`][osrlib.core.npc.npc_defeat_xp] returns the experience points it's worth.

For basic or expert adventurers, use the encounter row's `count_fixed` or roll its `count_dice`
to get `count`. If [`roll_wilderness_encounter`][osrlib.core.wilderness.roll_wilderness_encounter]
returns a [`HighLevelPartyRow`][osrlib.core.npc.HighLevelPartyRow], pass that row to
[`generate_high_level_party`][osrlib.core.npc.generate_high_level_party] to preserve the leader
and the number of followers in each role.

For one adventurer instead of a party, such as a person for hire,
[`generate_npc_adventurer`][osrlib.core.npc.generate_npc_adventurer] builds an adventurer of the
class and level you pass, with a basic party's gear and no treasure. Pass it ability scores, and
turn its kit off, for a person an adventure describes with scores and gear.
[`roll_npc_class_and_level`][osrlib.core.npc.roll_npc_class_and_level] rolls a class and level on
the SRD's NPC Adventurer Class and Level table. Both draw from the one stream you pass.

The members' rolls come from the stream keyed by
[`NPC_PARTY_STREAM`][osrlib.core.npc.NPC_PARTY_STREAM]: the shared alignment, and each member's
class, level, ability scores, hit points, and spells. The party's treasure and the expert members'
magic items come from the stream keyed by
[`TREASURE_STREAM`][osrlib.core.treasure.TREASURE_STREAM] instead, with the rest of a game's
treasure rolls.

In these places osrlib settles a rule the SRD leaves open, and
[the adaptations register](https://mmacy.github.io/osrlib-python/adaptations/), the site page that
lists every place osrlib commits to one reading of the rules, records each one:

- [`generate_npc_party`][osrlib.core.npc.generate_npc_party] doesn't check NPC adventurers
  against their class's minimum ability scores, because the SRD's procedure rolls the class
  before the scores and gives no re-roll.
- The equipment kits are osrlib's, in place of the SRD's "normal adventuring gear".
- A caster's spells are rolled at random from their class's list. The SRD lets the referee choose
  or roll, and only rolling gives the same party from the same seed.
- An expert member rolls for magic items at 5% per level for each kind of item they could use. An
  item the member's class can't use is dropped, not rolled again.
- A rolled magic weapon takes the place of the first wielded weapon that makes the same kind of
  attack, melee or missile, when it beats that weapon, and the member carries the loser. A magic
  staff counts as a magic weapon only when its swing takes a bonus.

Typical usage:

```python
from osrlib.core.monsters import IdAllocator
from osrlib.core.npc import NPC_PARTY_STREAM, generate_npc_party
from osrlib.core.rng import RngStreams
from osrlib.core.treasure import TREASURE_STREAM

streams = RngStreams(master_seed=5)
party = generate_npc_party(
    "basic",
    count=3,
    npc_stream=streams.get(NPC_PARTY_STREAM),
    treasure_stream=streams.get(TREASURE_STREAM),
    allocator=IdAllocator(),
)
print(party.alignment.value)
# neutral
for member in party.members:
    print(member.id, member.class_id, member.level, member.max_hp)
# npc-0001 halfling 2 4
# npc-0002 thief 3 14
# npc-0003 fighter 1 6
```
"""

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import ConfigDict, StrictInt, model_validator

from osrlib.core._arguments import _require_collaborators, _require_int
from osrlib.core.abilities import MAX_SCORE, MIN_SCORE, AbilityScore
from osrlib.core.alignment import Alignment
from osrlib.core.character import Character, _armour_as_tested, _item_as_tested, roll_ability_scores
from osrlib.core.classes import ClassDefinition, level_up
from osrlib.core.dice import _highest_total, _lowest_total, parse, roll
from osrlib.core.frozen import _Model
from osrlib.core.items import (
    GeneratedTreasure,
    ItemInstance,
    MagicItemInstance,
    Material,
    WeaponQuality,
    _ammunition_base,
    _ammunition_template,
    _enchanted_weapon,
    _fires_ammunition,
    _is_shield_instance,
    _mundane_weapon_id,
    _wielded_qualities,
    equip,
    magic_item_template,
    unequip,
    usable_by_class,
    validate_equip,
)
from osrlib.core.monsters import MonsterHitDice
from osrlib.core.rng import RngStream, StreamName
from osrlib.core.spells import MemorizedSpell, caster_profile
from osrlib.core.tables import _SPAWN_LIMIT, EncounterTableRow, NpcClassLevelRow, NpcRole, xp_band_label
from osrlib.core.treasure import MagicItemType, generate_magic_item, generate_treasure
from osrlib.data import load_classes, load_combat_tables, load_encounter_tables, load_equipment, load_spells

__all__ = [
    "NPC_PARTY_STREAM",
    "HighLevelPartyRow",
    "NpcClassLevel",
    "NpcParty",
    "generate_high_level_party",
    "generate_npc_adventurer",
    "generate_npc_party",
    "npc_defeat_xp",
    "roll_npc_class_and_level",
]

NPC_PARTY_STREAM = StreamName.NPC_PARTY
"""The stream key for generating NPC adventurers, `"npc_party"`.

A stream key is the name of one independent random-number sequence in an
[`RngStreams`][osrlib.core.rng.RngStreams] set. Pass `streams.get(NPC_PARTY_STREAM)` as the
`npc_stream` argument of [`generate_npc_party`][osrlib.core.npc.generate_npc_party]. It rolls the
party's alignment from this stream, and then each member's class, level, ability scores, hit
points, and spells. A [`GameSession`][osrlib.crawl.session.GameSession] uses this key when it
generates an NPC party.

The party's treasure and magic items come from
[`TREASURE_STREAM`][osrlib.core.treasure.TREASURE_STREAM] instead. Because the streams are
separate, a change to how NPC parties are generated doesn't change the treasure rolls in a save
you've already made.
"""

# The kits are osrlib's, in place of the SRD's "normal adventuring gear": weapons and armour for
# each class, worn and wielded at generation. Every member also gets one lot of standard rations,
# a waterskin, and one lot of torches, the supplies the survival rules read.
_KITS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    # class_id: (item ids granted, item ids equipped)
    "cleric": (("mace", "chainmail", "shield"), ("mace", "chainmail", "shield")),
    # The battle axe is two-handed, so the dwarf carries the shield without using it. The equip
    # validator refuses a shield with a two-handed weapon, so the kit grants the shield but doesn't
    # equip it.
    "dwarf": (("battle_axe", "chainmail", "shield"), ("battle_axe", "chainmail")),
    "elf": (("sword", "long_bow", "arrows", "chainmail"), ("sword", "long_bow", "chainmail")),
    "fighter": (("sword", "chainmail", "shield"), ("sword", "chainmail", "shield")),
    "halfling": (("sword", "sling", "sling_stones", "leather", "shield"), ("sword", "sling", "leather", "shield")),
    "magic_user": (("dagger",), ("dagger",)),
    "thief": (("sword", "leather", "thieves_tools"), ("sword", "leather")),
    # The SRD's Normal Human stat block has AC 9 and attacks with a weapon, so a normal human wears no armour and
    # carries a dagger, which is osrlib's choice of weapon. No SRD table rolls a normal human, so no party draws one.
    "normal_human": (("dagger",), ("dagger",)),
}

# How many units a kit grants of an item whose lot isn't a fair supply. The SRD prices sling stones as "Free" with no
# lot, so their compiled lot is one stone. A kit grants 20, osrlib's number, as many as a quiver of arrows holds.
_KIT_QUANTITIES = {"sling_stones": 20}

# In an expert party, clerics, dwarves, and fighters wear plate mail instead of chainmail.
_EXPERT_PLATE_CLASSES = ("cleric", "dwarf", "fighter")

_SUPPLIES = ("rations_standard", "waterskin", "torch")

# The magic item sub-tables, in the order they appear in the master table. An expert member's magic
# item rolls go through them in this order.
_SUB_TABLE_ORDER = (
    MagicItemType.ARMOUR,
    MagicItemType.MISC,
    MagicItemType.POTION,
    MagicItemType.RING,
    MagicItemType.ROD_STAFF_WAND,
    MagicItemType.SCROLL,
    MagicItemType.SWORD,
    MagicItemType.WEAPON,
)


class NpcParty(_Model):
    """A party of NPC adventurers, with the alignment they share and the treasure they carry.

    Both [`generate_npc_party`][osrlib.core.npc.generate_npc_party] and
    [`generate_high_level_party`][osrlib.core.npc.generate_high_level_party] return one. Run the members as an
    encounter: roll the monster reaction with [`roll_reaction`][osrlib.core.combat.roll_reaction],
    fight them with the functions in [`osrlib.core.combat`][osrlib.core.combat], and, if the
    players win, award [`npc_defeat_xp`][osrlib.core.npc.npc_defeat_xp] for each member defeated.
    In a session, execute a [`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty] command
    instead. The engine generates the party and opens the encounter for you.
    """

    model_config = ConfigDict(validate_assignment=True)

    kind: Literal["basic", "expert"]
    """`"basic"` for a party of low-level adventurers, or `"expert"` for a higher-level one.

    A high-level party uses `"expert"` for armour and magic items. Each member's role sets the level dice.
    """

    alignment: Alignment
    """The alignment every member shares, from one roll for the whole party. A spell that works differently against
    another alignment, like *protection from evil*, treats every member the same way.
    """

    members: list[Character]
    """The adventurers, as [`Character`][osrlib.core.character.Character] models.

    Each member's `id` comes from the allocator you passed, like `"npc-0001"`. Each member's `name` is the class name
    and the member's position, like `"Thief adventurer 2"`. Every function that takes a character takes these.
    """

    treasure: GeneratedTreasure
    """The coins, valuables, and magic items the party carries, rolled once for the whole party.

    In a session, the treasure drops where the players' party stands once every member is slain. If any member fled
    or routed, the party takes the treasure away with it.
    """


def npc_defeat_xp(level: int) -> int:
    """Return the experience points a party earns for defeating one NPC adventurer of this level.

    Call it once for each defeated member of an [`NpcParty`][osrlib.core.npc.NpcParty], and add
    the results to the rest of the party's experience. Divide the total among the surviving
    characters and award each share with [`apply_xp`][osrlib.core.classes.apply_xp]. In a
    session, the session counts defeated NPCs for you.

    The SRD gives experience for monsters by Hit Dice, and gives no rule for NPC adventurers. osrlib
    counts an NPC adventurer as a monster with as many Hit Dice as the NPC has levels, and no
    special abilities. [The adaptations register](https://mmacy.github.io/osrlib-python/adaptations/),
    the site page that lists every place osrlib commits to one reading of the rules, records this
    reading. A normal human, at level 0, counts as a monster of less than 1 Hit Die, as the normal human's own
    stat block on the SRD's Normal Human page gives them half a Hit Die.

    Args:
        level: The NPC's level, 0 for a normal human or 1 or higher for a classed NPC.

    Returns:
        The experience points for defeating the NPC.

    Raises:
        ValueError: If `level` is negative.

    Examples:
        ```python
        from osrlib.core.npc import npc_defeat_xp

        print(npc_defeat_xp(0), npc_defeat_xp(1), npc_defeat_xp(3), npc_defeat_xp(5))
        # 5 10 35 175
        ```
    """
    if level < 0:
        raise ValueError(f"an NPC's level can't be negative, got {level}")
    # Half a Hit Die is a d4 in the monster data, which puts a level-0 NPC in the "Less than 1" row.
    hit_dice = MonsterHitDice(count=1, die=4) if level == 0 else MonsterHitDice(count=level, die=8)
    label = xp_band_label(hit_dice)
    return load_combat_tables().xp_row(label).base


def _grant_kit(member: Character, definition: ClassDefinition, kind: str) -> None:
    equipment = load_equipment()
    granted, equipped = _KITS[definition.id]
    if kind == "expert" and definition.id in _EXPERT_PLATE_CLASSES:
        granted = tuple("plate_mail" if item_id == "chainmail" else item_id for item_id in granted)
        equipped = tuple("plate_mail" if item_id == "chainmail" else item_id for item_id in equipped)
    for item_id in (*granted, *_SUPPLIES):
        template = equipment.get(item_id)
        quantity = _KIT_QUANTITIES.get(item_id, getattr(template, "lot_size", 1))
        member.inventory.items.append(ItemInstance(template=template, quantity=quantity))
    for item_id in equipped:
        instance = next(
            candidate
            for candidate in member.inventory.items
            if not isinstance(candidate, MagicItemInstance) and candidate.template.id == item_id
        )
        equip(member.inventory, definition, instance)


def _roll_spells(member: Character, definition: ClassDefinition, stream: RngStream) -> None:
    """Fill each of a caster's memorization slots with a spell drawn at random from its level."""
    profile = caster_profile(definition)
    if profile is None:
        return
    slots = definition.row(member.level).spell_slots
    catalog = load_spells()
    picks: list[MemorizedSpell] = []
    for spell_level, count in enumerate(slots, start=1):
        candidates = catalog.by_list(profile.spell_list, spell_level)
        for _ in range(count):
            picks.append(MemorizedSpell(spell_id=candidates[stream.randbelow(len(candidates))].id))
    member.memorized_spells = tuple(picks)
    if profile.kind == "arcane":
        # An arcane NPC's spell book contains exactly the spells they have memorized.
        book: list[str] = []
        for pick in picks:
            if pick.spell_id not in book:
                book.append(pick.spell_id)
        member.spell_book = tuple(book)


def _item_usable(definition: ClassDefinition, instance: MagicItemInstance) -> bool:
    """Return whether the member's class can use a rolled magic item, whatever the member holds now.

    The SRD's "Rolled items that cannot be used by the NPC should be ignored (no re-roll)" is about the class. A
    two-handed weapon is usable by a fighter who wears a shield, so the fighter keeps it, and
    `_maybe_equip_upgrade` decides whether to wield it or carry it. So the check passes no inventory to
    [`validate_equip`][osrlib.core.items.validate_equip], which then checks the class's armour and weapon
    policies alone.
    """
    template = magic_item_template(instance)
    if template.category in ("sword", "weapon", "armour"):
        return not validate_equip(definition, instance, None)
    return usable_by_class(template, definition)


def _maybe_equip_upgrade(member: Character, definition: ClassDefinition, instance: MagicItemInstance) -> None:
    """Equip a rolled weapon or piece of armour when it beats the one from the kit.

    Better means a lower armour class for armour and shields, or any enchantment at all over a
    mundane weapon. An NPC knows no more than a player does, so it compares the armour class that
    every test shows, which `osrlib.core.character._armour_as_tested` returns. A cursed shield or
    suit tests as though it were a +1, which is what it appears to be, so the NPC equips it wherever
    it would equip that +1, and the curse comes out in play.

    `_equip_weapon_upgrade` says which kit weapon a rolled weapon replaces.
    """
    template = magic_item_template(instance)
    if template.category in ("sword", "weapon", "staff"):
        _equip_weapon_upgrade(member, definition, instance)
        return
    if template.category != "armour":
        return
    _wear_if_better(member, definition, instance)


def _wear_if_better(member: Character, definition: ClassDefinition, instance: ItemInstance | MagicItemInstance) -> None:
    """Put on a carried shield or suit of armour when the armour class it tests at is lower than the one worn."""
    inventory = member.inventory
    before = _armour_as_tested(member).armour_class
    slot = "shield" if _is_shield_instance(instance) else "worn_armour"
    previous = getattr(inventory, slot)
    if validate_equip(definition, instance, inventory):
        return
    equip(inventory, definition, instance)
    if _armour_as_tested(member).armour_class >= before:
        # Not better: put things back the way they were.
        unequip(inventory, instance)
        if previous is not None and any(existing is previous for existing in inventory.items):
            equip(inventory, definition, previous)


def _weapon_uses(instance: ItemInstance | MagicItemInstance) -> set[str]:
    """Return `"melee"`, `"missile"`, or both: the attacks a weapon makes, as a battle chooses an NPC's weapon."""
    qualities = _wielded_qualities(instance)
    uses = set()
    if WeaponQuality.MELEE in qualities or WeaponQuality.MISSILE not in qualities:
        uses.add("melee")
    if WeaponQuality.MISSILE in qualities:
        uses.add("missile")
    return uses


def _weapon_rank(instance: ItemInstance | MagicItemInstance) -> tuple[int, float]:
    """Return a wielded weapon's attack bonus and its average damage, with the damage bonus, for comparing weapons."""
    from osrlib.core.dice import parse
    from osrlib.data import load_equipment

    if isinstance(instance, MagicItemInstance):
        template = magic_item_template(instance)
        base_id = instance.base_item_id or template.base_item_id
        base = load_equipment().get(base_id) if base_id is not None else None
        attack_bonus, damage_bonus = template.attack_bonus, template.damage_bonus
    else:
        base = instance.template
        attack_bonus, damage_bonus = 0, 0
    facet = getattr(base, "combat", None) or base
    damage = getattr(facet, "damage", None)
    if not isinstance(damage, str):
        return attack_bonus, float(damage_bonus)
    dice = parse(damage)
    average = (dice.count * (dice.sides + 1) / 2 + dice.modifier) * dice.multiplier
    return attack_bonus, average + damage_bonus


def _weapon_beats(rolled: MagicItemInstance, wielded: ItemInstance | MagicItemInstance) -> bool:
    """Return whether a rolled enchanted weapon beats a wielded one that makes the same kind of attack.

    It beats any mundane weapon. It beats an enchanted one when its attack bonus is higher, or when the attack
    bonuses are equal and its average damage, with its damage bonus, is higher. An NPC knows no more than a player
    does, so both weapons are compared as every test shows them, which `osrlib.core.character._item_as_tested`
    returns: an undiscovered cursed sword counts as a sword +1. So a wielded sword -1, cursed, keeps its place
    against a rolled dagger +1, and the curse comes out in play.
    """
    if not _enchanted_weapon(wielded):
        return True
    return _weapon_rank(_item_as_tested(rolled)) > _weapon_rank(_item_as_tested(wielded))


def _equip_weapon_upgrade(member: Character, definition: ClassDefinition, instance: MagicItemInstance) -> None:
    """Wield a rolled magic weapon or magic staff in place of the kit weapon it beats.

    A magic staff counts only when its swing takes a bonus, which in the built-in catalog is the staff of snakes and
    the staff of wizardry. Every other staff swings as a mundane staff, so it beats nothing, and the member carries
    it.

    The rolled weapon is compared with the first wielded weapon that makes the same kind of attack, melee or
    missile. It beats a mundane weapon. It beats an enchanted one when its attack bonus is higher, or when the attack
    bonuses are equal and its average damage, with its damage bonus, is higher (see `_weapon_beats`). When it
    beats that weapon, it takes the weapon's place in the wielded list, and the weapon it replaced goes into the
    member's carried items. Otherwise the member carries the rolled weapon. Either way the member keeps everything.
    A wielded weapon of the other kind stays: a halfling who rolls a sword +2 keeps the sling. With no wielded
    weapon of the same kind, the rolled weapon is wielded beside the others.

    A cursed sword is compared as the sword +1 it tests as, because the NPC hasn't discovered the curse.

    The rolled weapon must pass [`validate_equip`][osrlib.core.items.validate_equip] as a player's would, so a
    two-handed weapon stays in the pack of a member who wears a shield. When a one-handed weapon replaces a
    two-handed one, such as a dwarf's battle axe, and no two-handed weapon is left wielded, the member takes up
    the best shield they carry, weighed as `_wear_if_better` weighs a rolled shield.
    """
    inventory = member.inventory
    if not _enchanted_weapon(instance) or validate_equip(definition, instance, inventory):
        return
    uses = _weapon_uses(instance)
    rivals = [existing for existing in inventory.wielded if _weapon_uses(existing) & uses]
    if rivals and not _weapon_beats(instance, rivals[0]):
        return
    if rivals:
        replaced = rivals[0]
        index = next(position for position, existing in enumerate(inventory.wielded) if existing is replaced)
        unequip(inventory, replaced)
        equip(inventory, definition, instance)
        inventory.wielded.insert(index, inventory.wielded.pop())
    else:
        equip(inventory, definition, instance)
    if inventory.shield is None:
        for carried in list(inventory.items):
            if _is_shield_instance(carried):
                _wear_if_better(member, definition, carried)


def _take_rolled_item(member: Character, definition: ClassDefinition, instance: MagicItemInstance) -> None:
    """Give a member a magic item they rolled: drop it when the class can't use it, and otherwise keep and equip it.

    An item the class can't use is dropped, with no re-roll, as the SRD says (see `_item_usable`). The member
    keeps any other item, and `_maybe_equip_upgrade` decides whether to wear it, wield it, or carry it. Enchanted
    ammunition is usable only with a weapon that fires it, so the member keeps a stack, carried, when a weapon they
    wield fires it, and drops it otherwise. With the built-in kits, that's an elf who rolls arrows.
    """
    if _ammunition_base(instance) is not None:
        # Enchanted ammunition is kept only when a weapon the member wields fires it. The weapon sub-table rolls
        # last and gives one item, so what the member wields now is what they'll fight with.
        if any(_fires_ammunition(held, instance) for held in member.inventory.wielded):
            member.inventory.items.append(instance)
        return
    if not _item_usable(definition, instance):
        return
    member.inventory.items.append(instance)
    _maybe_equip_upgrade(member, definition, instance)
    _supply_rolled_launcher(member, instance)


def _supply_rolled_launcher(member: Character, instance: MagicItemInstance) -> None:
    """Give a member one kit lot of ammunition for a rolled launcher they wield and have nothing to fire from.

    A rolled bow +1 or sling +1 that the member wields needs ammunition to shoot. When the member carries no
    ammunition the launcher fires, they get the first plain ammunition in the built-in catalog that it fires, as many
    units as a kit grants: 20 arrows for a bow, or 20 sling stones for a sling. A launcher the member only carries gets
    nothing. The grant takes no draw and no id.
    """
    if not any(held is instance for held in member.inventory.wielded):
        return
    base_id = _mundane_weapon_id(instance)
    if base_id is None:
        return
    if any(
        _fires_ammunition(instance, item) for item in member.inventory.items if _ammunition_template(item) is not None
    ):
        return
    for template in load_equipment().ammunition:
        if base_id in template.fired_by and template.material is Material.STANDARD:
            quantity = _KIT_QUANTITIES.get(template.id, template.lot_size)
            member.inventory.items.append(ItemInstance(template=template, quantity=quantity))
            return


def _roll_expert_items(
    member: Character, definition: ClassDefinition, kind: str, treasure_stream: RngStream, allocator: Any
) -> None:
    """Roll an Expert band member's magic items: 5% per level against each sub-table they could use."""
    if kind != "expert":
        return
    profile = caster_profile(definition)
    for category in _SUB_TABLE_ORDER:
        if category is MagicItemType.ARMOUR and definition.armour.kind.value == "none":
            continue
        if category is MagicItemType.SWORD and validate_equip(
            definition, ItemInstance(template=load_equipment().get("sword")), None
        ):
            continue
        if category in (MagicItemType.SCROLL, MagicItemType.ROD_STAFF_WAND) and profile is None:
            continue
        if treasure_stream.randbelow(100) + 1 > 5 * member.level:
            continue
        instances = generate_magic_item(category, tier="expert", stream=treasure_stream, allocator=allocator)
        for instance in instances:
            _take_rolled_item(member, definition, instance)


class NpcClassLevel(_Model):
    """One roll on the SRD's NPC Adventurer Class and Level table: a class, and a level for it.

    [`roll_npc_class_and_level`][osrlib.core.npc.roll_npc_class_and_level] returns one. Pass its
    `class_id` and `level` to [`generate_npc_adventurer`][osrlib.core.npc.generate_npc_adventurer]
    to build the adventurer. You can lower the level first, as a session does when it caps an
    applicant's level. The model is frozen.
    """

    model_config = ConfigDict(frozen=True)

    roll: int
    """The d8 result, from 1 to 8, which selected the table's row."""

    class_id: str
    """The id of the class in that row, such as `"cleric"` or `"fighter"`."""

    level: int
    """The level rolled on the row's level dice: 1 to 3 for a basic adventurer, and higher for an expert one."""


def roll_npc_class_and_level(kind: Literal["basic", "expert"], *, stream: RngStream) -> NpcClassLevel:
    """Roll one NPC adventurer's class and level on the SRD's NPC Adventurer Class and Level table.

    Use it to choose who an NPC adventurer is before you build them: roll here, then pass the
    class and level to [`generate_npc_adventurer`][osrlib.core.npc.generate_npc_adventurer].
    [`generate_npc_party`][osrlib.core.npc.generate_npc_party] makes this roll for each member
    itself, so don't call both.

    The function rolls a d8 for the table's row, and then the row's level dice: 1d3 in the Basic
    column, and dice that depend on the class, such as 1d6+3, in the Expert column. Two of the
    eight rows are a fighter's, so one adventurer in four is a fighter.

    Args:
        kind: Which level column to roll: `"basic"` for a level from 1 to 3, or `"expert"` for the
            class's higher dice.
        stream: The stream both rolls come from. `generate_npc_party` uses
            [`NPC_PARTY_STREAM`][osrlib.core.npc.NPC_PARTY_STREAM]. A procedure of your own
            should name the stream it belongs to.

    Returns:
        The d8 result, the class in that row, and the level rolled.

    Raises:
        ValueError: If `kind` is neither `"basic"` nor `"expert"`. The stream doesn't advance.
            Also if `stream` isn't an `RngStream`.

    Examples:
        ```python
        from osrlib.core.npc import NPC_PARTY_STREAM, roll_npc_class_and_level
        from osrlib.core.rng import RngStreams

        stream = RngStreams(master_seed=5).get(NPC_PARTY_STREAM)
        rolled = roll_npc_class_and_level("basic", stream=stream)
        print(rolled.roll, rolled.class_id, rolled.level)
        # 7 magic_user 2
        ```
    """
    _require_collaborators(stream=stream)
    if kind not in ("basic", "expert"):
        raise ValueError(f"kind must be 'basic' or 'expert', got {kind!r}")
    row = _roll_class(stream)
    level = roll(row.basic_dice if kind == "basic" else row.expert_dice, stream).total
    return NpcClassLevel(roll=row.roll, class_id=row.class_id, level=level)


def _roll_class(stream: RngStream) -> NpcClassLevelRow:
    class_roll = stream.randbelow(8) + 1
    return next(entry for entry in load_encounter_tables().npc_class_levels if entry.roll == class_roll)


def _roll_alignment(stream: RngStream) -> Alignment:
    """Roll a d6 on the SRD's NPC Adventurer Alignment table."""
    alignment_roll = stream.randbelow(6) + 1
    band = next(
        band for band in load_encounter_tables().npc_alignment if band.roll_min <= alignment_roll <= band.roll_max
    )
    return Alignment(band.alignment)


def _build_adventurer(
    definition: ClassDefinition,
    level: int,
    *,
    kind: str | None,
    id: str | None,
    name: str,
    alignment: Alignment,
    scores: dict[AbilityScore, int] | None = None,
    stream: RngStream,
) -> Character:
    """Build one NPC adventurer of a class and level: scores, hit points, experience, the kit, and spells.

    The draws come from `stream` in a fixed order: the six ability scores unless `scores` has them, the hit die of
    the class's lowest level, one [`level_up`][osrlib.core.classes.level_up] for each level above it, and then a
    caster's spells. The lowest level is 1, or 0 for the normal human, who rolls a d4 and nothing more. A `kind` of
    `None` gives no kit. This function checks no argument, so its callers validate every argument before they call
    it.
    [`generate_npc_party`][osrlib.core.npc.generate_npc_party] and
    [`generate_npc_adventurer`][osrlib.core.npc.generate_npc_adventurer] both build their adventurers here.
    """
    if scores is None:
        scores = roll_ability_scores(stream).scores
    con_modifier = _hit_point_modifier(scores)
    first_die = stream.randbelow(definition.hit_die) + 1
    member = Character(
        id=id,
        name=name,
        class_id=definition.id,
        race=definition.race,
        level=definition.min_level,
        xp=0,
        scores=scores,
        alignment=alignment,
        max_hp=max(1, first_die + con_modifier),
        current_hp=max(1, first_die + con_modifier),
    )
    for _ in range(level - definition.min_level):
        level_up(member, definition, stream)
    member.xp = definition.row(level).xp
    if kind is not None:
        _grant_kit(member, definition, kind)
    _roll_spells(member, definition, stream)
    return member


def _checked_scores(scores: object) -> dict[AbilityScore, int]:
    """Return a caller's six ability scores in the SRD's order, or raise `ValueError` for a set that isn't one."""
    if not isinstance(scores, Mapping):
        raise ValueError(f"scores must map each of the six abilities to a score, got {scores!r}")
    checked: dict[AbilityScore, int] = {}
    for key, score in scores.items():
        try:
            ability = AbilityScore(key)
        except ValueError:
            raise ValueError(f"scores has a key that isn't an ability: {key!r}") from None
        if isinstance(score, bool) or not isinstance(score, int) or not MIN_SCORE <= score <= MAX_SCORE:
            raise ValueError(f"{ability.value} must be an integer from {MIN_SCORE} to {MAX_SCORE}, got {score!r}")
        checked[ability] = score
    missing = [ability.value for ability in AbilityScore if ability not in checked]
    if missing:
        raise ValueError(f"scores must include all six abilities; missing {missing}")
    return {ability: checked[ability] for ability in AbilityScore}


def generate_npc_adventurer(
    class_id: str,
    level: int,
    *,
    stream: RngStream,
    alignment: Alignment | None = None,
    id: str | None = None,
    name: str | None = None,
    scores: Mapping[AbilityScore, int] | Mapping[str, int] | None = None,
    kit: bool = True,
) -> Character:
    """Generate one NPC adventurer of a class and level you choose, with their gear and spells.

    Use it when you need a single adventurer and already know their class and level, such as a
    person for hire or a guide. To roll the class and level as the SRD does, call
    [`roll_npc_class_and_level`][osrlib.core.npc.roll_npc_class_and_level] first. For a whole
    party with treasure, call [`generate_npc_party`][osrlib.core.npc.generate_npc_party] instead.

    For a person an adventure describes, pass what the adventure states: `alignment`, `scores`, and
    `kit=False` when they have gear of their own. The function rolls whatever you leave out.

    It builds a normal human too, with the class id `"normal_human"` and level 0: a person with no
    adventuring class, such as a porter or a torchbearer for hire. A normal human rolls 1d4 for hit
    points, the SRD's roll for ½ Hit Die, and their kit is a dagger, no armour, and the supplies below.

    The function builds the adventurer the way `generate_npc_party` builds each member of a basic party:

    - Ability scores, 3d6 for each ability in order, with no check against the class's minimum
      scores. With `scores`, the adventurer has those and the function rolls none.
    - Hit points for the level: the function rolls the hit die of the class's lowest level and adds
      the CON modifier, for at least 1 hit point, and then adds each later level with
      [`level_up`][osrlib.core.classes.level_up].
    - Experience points equal to the threshold for the level.
    - The class's equipment kit, worn and wielded, with rations, a waterskin, and torches. The
      armour is a basic party's, so a cleric, dwarf, or fighter wears chainmail. With `kit=False`,
      the adventurer has an empty inventory. Add their gear to `inventory.items` yourself, and
      call [`equip`][osrlib.core.items.equip] for what they wear and wield.
    - If they cast spells, memorized spells rolled at random from their class's list.

    The adventurer carries no coins, no treasure, and no magic items, whatever their level, so the
    function needs no treasure stream and assigns no item ids.

    Every draw comes from `stream`, in this order. What you pass removes a step's draws and changes
    no other step's:

    1. The alignment d6, unless you pass `alignment`.
    2. The six ability scores, 3d6 each, unless you pass `scores`.
    3. The hit die of the class's lowest level: level 1, or level 0 for a normal human.
    4. For each level above that, the hit die that [`level_up`][osrlib.core.classes.level_up]
       rolls. A level past the class's last hit die adds fixed hit points and rolls nothing.
    5. For a spell caster, one draw for each memorization slot, from the lowest spell level up.

    The kit takes no draw, so `kit` doesn't change the order. With `alignment` and `scores` both
    passed, the first draw is the first level's hit die.

    The hit dice are always rolled. To give an adventurer stated hit points, change the result in
    three steps, in this order, because a [`Character`][osrlib.core.character.Character] refuses
    an assignment that leaves `current_hp` above `max_hp`:

    1. Set `current_hp` to the lower of its value and the stated hit points.
    2. Set `max_hp` to the stated hit points.
    3. Set `current_hp` to the stated hit points.

    The steps work whether the stated hit points are below or above the rolled ones.

    Args:
        class_id: The adventurer's class, such as `"fighter"`: one of the classes that
            [`load_classes`][osrlib.data.load_classes] returns, the normal human included.
        level: The adventurer's level, a whole number from the class's
            [`min_level`][osrlib.core.classes.ClassDefinition.min_level] to its `max_level`: from 1 for
            an adventuring class, and 0 for the normal human.
        stream: The stream every draw comes from. Name the stream of the procedure the adventurer
            is generated for, so the draws don't change another procedure's rolls.
        alignment: The adventurer's alignment. Leave it out to roll it on the SRD's NPC Adventurer
            Alignment table, a d6 that comes before every other draw.
        id: The adventurer's id, a string that isn't empty, such as `allocator.allocate("npc")`
            from an [`IdAllocator`][osrlib.core.monsters.IdAllocator]. Leave it out for a character
            with no id, which is what [`AddMember`][osrlib.crawl.commands.AddMember] takes.
        name: The adventurer's name, a string with at least one character that isn't a space.
            Leave it out for the class name and the word "adventurer", such as
            `"Fighter adventurer"`, or for a normal human the class name alone, `"Normal Human"`.
        scores: The adventurer's six ability scores, keyed by
            [`AbilityScore`][osrlib.core.abilities.AbilityScore] or its string value, each a whole
            number from 3 to 18. Leave it out to roll them. The function doesn't check them against
            the class's minimum scores.
        kit: Whether the adventurer gets the class's basic equipment kit. Pass `False` for an
            adventurer whose gear you supply.

    Returns:
        The adventurer, as a [`Character`][osrlib.core.character.Character] at full hit points.

    Raises:
        ValueError: If no built-in class has `class_id`, `level` isn't a whole number from the
            class's `min_level` to its `max_level`, `id` or `name` is empty or isn't a string, `alignment` isn't an
            [`Alignment`][osrlib.core.alignment.Alignment] value, `scores` isn't the six abilities
            with a score from 3 to 18 each, or `kit` isn't a bool. The stream doesn't advance.
            Also if `stream` isn't an `RngStream`.

    Examples:
        ```python
        from osrlib.core.abilities import AbilityScore
        from osrlib.core.alignment import Alignment
        from osrlib.core.items import ItemInstance, equip
        from osrlib.core.npc import NPC_PARTY_STREAM, generate_npc_adventurer, roll_npc_class_and_level
        from osrlib.core.rng import RngStreams
        from osrlib.data import load_classes, load_equipment

        stream = RngStreams(master_seed=5).get(NPC_PARTY_STREAM)

        guard = generate_npc_adventurer("fighter", 2, stream=stream, name="Wulf")
        print(guard.name, guard.class_id, guard.level, guard.max_hp, guard.armour_class)
        # Wulf fighter 2 10 3

        # Roll the class and level as the SRD's table does, then build that adventurer.
        rolled = roll_npc_class_and_level("basic", stream=stream)
        stranger = generate_npc_adventurer(rolled.class_id, rolled.level, stream=stream)
        print(stranger.name, stranger.level, stranger.alignment.value)
        # Halfling adventurer 1 neutral

        # A person an adventure describes: stated alignment and scores, and gear of their own.
        stated = {"str": 9, "int": 16, "wis": 12, "dex": 13, "con": 10, "cha": 14}
        sage = generate_npc_adventurer(
            "magic_user", 3, stream=stream, alignment=Alignment.LAWFUL, name="Orla", scores=stated, kit=False
        )
        print(sage.scores[AbilityScore.INT], sage.max_hp, list(sage.inventory.all_instances()))
        # 16 8 []
        dagger = ItemInstance(template=load_equipment().get("dagger"))
        sage.inventory.items.append(dagger)
        equip(sage.inventory, load_classes().get("magic_user"), dagger)
        print([instance.template.id for instance in sage.inventory.wielded])
        # ['dagger']

        # The adventure states Orla's hit points too: 5, below the 8 rolled. Then 12, above them.
        for stated_hp in (5, 12):
            sage.current_hp = min(sage.current_hp, stated_hp)
            sage.max_hp = stated_hp
            sage.current_hp = stated_hp
        print(sage.max_hp, sage.current_hp)
        # 12 12
        ```
    """
    _require_collaborators(stream=stream)
    if not isinstance(class_id, str):
        raise ValueError(f"class_id must be a string, got {class_id!r}")
    definition = load_classes().get(class_id)
    if definition.id not in _KITS:
        raise ValueError(f"class {class_id!r} has no NPC adventurer equipment kit")
    if isinstance(level, bool) or not isinstance(level, int):
        raise ValueError(f"level must be an integer, got {level!r}")
    if not definition.min_level <= level <= definition.max_level:
        raise ValueError(f"{definition.id} levels are {definition.min_level}-{definition.max_level}, got {level}")
    if id is not None and (not isinstance(id, str) or not id):
        raise ValueError(f"id must be a string that isn't empty, or None, got {id!r}")
    if name is None:
        name = definition.name if definition.min_level == 0 else f"{definition.name} adventurer"
    elif not isinstance(name, str) or not name.strip():
        raise ValueError(f"name must be a string that isn't blank, got {name!r}")
    if not isinstance(kit, bool):
        raise ValueError(f"kit must be True or False, got {kit!r}")
    given_scores = None if scores is None else _checked_scores(scores)
    given_alignment = None if alignment is None else Alignment(alignment)
    # Every argument is checked by here, so a refused call has made no draw.
    chosen = _roll_alignment(stream) if given_alignment is None else given_alignment
    return _build_adventurer(
        definition,
        level,
        kind="basic" if kit else None,
        id=id,
        name=name,
        alignment=chosen,
        scores=given_scores,
        stream=stream,
    )


class HighLevelPartyRow(EncounterTableRow):
    """A high-level leader and followers from a wilderness encounter.

    Check the result of [`roll_wilderness_encounter`][osrlib.core.wilderness.roll_wilderness_encounter]
    with `isinstance(row, HighLevelPartyRow)`. These rows have `entry.party_kind="expert"`, but each
    role has its own class and level rules. Pass the row to
    [`generate_high_level_party`][osrlib.core.npc.generate_high_level_party].

    Raises:
        ValueError: If the name doesn't identify a high-level party, the entry isn't for
            expert NPCs, or the role counts disagree with the composition or `count_fixed`.
    """

    role_counts: tuple[StrictInt, ...]
    """One leader, then the count for each follower role in
    [`EncounterTables.high_level_parties`][osrlib.core.tables.EncounterTables.high_level_parties] order.
    The sum is `count_fixed`."""

    @model_validator(mode="after")
    def _valid_roles(self) -> HighLevelPartyRow:
        roles = load_encounter_tables().high_level_parties.get(self.name)
        if not roles or self.entry.kind != "npc_party" or self.entry.party_kind != "expert":
            raise ValueError("expected a high-level NPC party")
        if len(roles) != len(self.role_counts) or self.count_fixed != sum(self.role_counts):
            raise ValueError("role counts must cover the party")
        for role, count in zip(roles, self.role_counts, strict=True):
            if role.count_dice is None:
                if count != 1:
                    raise ValueError("a high-level party needs one leader")
            else:
                dice = parse(role.count_dice)
                if not _lowest_total(dice) <= count <= _highest_total(dice):
                    raise ValueError(f"role count {count} outside {role.count_dice}")
        return self


def generate_high_level_party(
    row: HighLevelPartyRow, *, npc_stream: RngStream, treasure_stream: RngStream, allocator: Any
) -> NpcParty:
    """Generate a high-level cleric, fighter, or magic-user and their followers.

    Use this for a [`HighLevelPartyRow`][osrlib.core.npc.HighLevelPartyRow] from
    [`roll_wilderness_encounter`][osrlib.core.wilderness.roll_wilderness_encounter].
    For ordinary basic and expert adventurers, use [`generate_npc_party`][osrlib.core.npc.generate_npc_party].

    Args:
        row: The encounter result with the number of followers already rolled.
        npc_stream: Stream for alignment and members, keyed by [`NPC_PARTY_STREAM`][osrlib.core.npc.NPC_PARTY_STREAM].
        treasure_stream: Stream for magic items and shared treasure, keyed by
            [`TREASURE_STREAM`][osrlib.core.treasure.TREASURE_STREAM].
        allocator: The [`IdAllocator`][osrlib.core.monsters.IdAllocator] for the members and their treasure.

    Returns:
        An expert [`NpcParty`][osrlib.core.npc.NpcParty] on foot, leader first, then followers in role order.
            Everyone shares the leader's alignment, including a magic-user's mercenaries.
            A fighter's retainers each get a random class (d8) and level (1d4+2).

    Raises:
        ValueError: Before any draw or allocation if `row` isn't a `HighLevelPartyRow`,
            either stream lacks `randbelow`, or the allocator lacks `allocate`.

    Examples:
        ```python
        from osrlib.core.monsters import IdAllocator
        from osrlib.core.npc import NPC_PARTY_STREAM, HighLevelPartyRow, generate_high_level_party
        from osrlib.core.rng import RngStreams
        from osrlib.core.tables import NpcPartyEncounterEntry
        from osrlib.core.treasure import TREASURE_STREAM

        row = HighLevelPartyRow(
            roll=7,
            name="High-Level Fighter",
            entry=NpcPartyEncounterEntry(party_kind="expert"),
            count_fixed=3,
            role_counts=(1, 2),
        )
        streams = RngStreams(42)
        party = generate_high_level_party(
            row,
            npc_stream=streams.get(NPC_PARTY_STREAM),
            treasure_stream=streams.get(TREASURE_STREAM),
            allocator=IdAllocator(),
        )
        print([(member.class_id, member.level) for member in party.members])
        # [('fighter', 8), ('cleric', 3), ('fighter', 3)]
        ```
    """
    _require_collaborators(npc_stream=npc_stream, treasure_stream=treasure_stream, allocator=allocator)
    if not isinstance(row, HighLevelPartyRow):
        raise ValueError("row must be a HighLevelPartyRow")
    roles = load_encounter_tables().high_level_parties[row.name]
    members = tuple(role for role, count in zip(roles, row.role_counts, strict=True) for _ in range(count))
    return _build_party("expert", members, npc_stream, treasure_stream, allocator)


def generate_npc_party(
    kind: Literal["basic", "expert"],
    *,
    count: int,
    npc_stream: RngStream,
    treasure_stream: RngStream,
    allocator: Any,
) -> NpcParty:
    """Generate a party of NPC adventurers, with their gear, spells, and treasure.

    Use it when you need other adventurers, like a wandering encounter or a rival party in a
    room of an adventure. You pass the number of members, because the encounter table or the adventure
    sets it. For a [`HighLevelPartyRow`][osrlib.core.npc.HighLevelPartyRow], use
    [`generate_high_level_party`][osrlib.core.npc.generate_high_level_party]. In a
    [`GameSession`][osrlib.crawl.session.GameSession], execute a
    [`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty] command instead. The engine calls this
    function and opens an encounter with the party.

    The party shares one alignment, rolled once. Then each member gets, in turn:

    - A class and a level, from the SRD's NPC party table.
    - Ability scores, 3d6 for each ability in order.
    - Hit points for that level.
    - Experience points equal to the threshold for that level.
    - An equipment kit their class can use, with rations, a waterskin, and torches.
    - If they cast spells, memorized spells rolled at random from their class's list.

    In an expert party, clerics, dwarves, and fighters wear plate mail instead of chainmail. Each
    expert member also has a 5% chance per level of a magic item from each kind of item they could
    use. A rolled magic weapon takes the place of the first wielded weapon that makes the same kind
    of attack, melee or missile, when it beats that weapon, and the member carries the loser. A member keeps rolled
    enchanted ammunition only when a weapon they wield fires it, so an elf keeps arrows for its bow, and drops it
    otherwise. A member who wields a rolled bow +1 or sling +1 and carries nothing it fires gets 20 arrows or 20 sling
    stones. Keeping, dropping, or supplying an item takes no draw and no id. The party's treasure
    is treasure types U and V, rolled once for the whole party and added together.

    The first level's hit die is rolled directly, with the CON modifier added, and gives at least
    1 hit point. Each level after the first is added with
    [`level_up`][osrlib.core.classes.level_up], which rolls a die only when that level adds a hit
    die. The expert level dice can put a dwarf, fighter, or thief above name level, the level at
    which a character may build a stronghold, and no die is rolled for a level past name level.

    This function doesn't check members against their class's minimum ability scores, because the
    SRD's procedure rolls the class before the scores. An elf here can have an INT too low for a
    player character elf.

    The rolls come from the two streams in a fixed order, so the same seeds give the same party.
    The alignment and then each member's rolls, in member order, come from `npc_stream`. Each
    member's magic items, and then the party's treasure, come from `treasure_stream`.

    Args:
        kind: `"basic"` for a party of levels 1 to 3, or `"expert"` for a higher-level party,
            whose level dice depend on the class rolled.
        count: How many adventurers appear, from 1 to 100. Roll it from the `count_dice` of the
            encounter table row for the party.
        npc_stream: The stream for the members, usually
            `streams.get(`[`NPC_PARTY_STREAM`][osrlib.core.npc.NPC_PARTY_STREAM]`)`.
        treasure_stream: The stream for the magic items and the party's treasure, usually
            `streams.get(`[`TREASURE_STREAM`][osrlib.core.treasure.TREASURE_STREAM]`)`.
        allocator: The [`IdAllocator`][osrlib.core.monsters.IdAllocator] that assigns ids to the
            members and to the magic items and valuables they carry. In a session, pass
            [`GameSession.allocator`][osrlib.crawl.session.GameSession.allocator], so the new ids
            don't repeat ids already in the game.

    Returns:
        The party: its members, their shared alignment, and their treasure.

    Raises:
        ValueError: If `kind` is neither `"basic"` nor `"expert"`, or `count` isn't an integer
            (`True` and `False` are refused) from 1 to 100. Neither stream advances, and the allocator
            assigns no id.
            Also if `npc_stream` isn't an `RngStream`, `treasure_stream` isn't an `RngStream`, or
            `allocator` isn't an `IdAllocator`.

    Examples:
        ```python
        from osrlib.core.monsters import IdAllocator
        from osrlib.core.npc import NPC_PARTY_STREAM, generate_npc_party, npc_defeat_xp
        from osrlib.core.rng import RngStreams
        from osrlib.core.treasure import TREASURE_STREAM

        streams = RngStreams(master_seed=5)
        party = generate_npc_party(
            "basic",
            count=2,
            npc_stream=streams.get(NPC_PARTY_STREAM),
            treasure_stream=streams.get(TREASURE_STREAM),
            allocator=IdAllocator(),
        )
        print(party.kind, party.alignment.value)
        # basic neutral
        for member in party.members:
            print(member.name, member.level, member.max_hp, member.armour_class)
        # Halfling adventurer 1 2 4 6
        # Thief adventurer 2 3 14 7
        print(sum(npc_defeat_xp(member.level) for member in party.members))
        # 55
        ```
    """
    _require_collaborators(npc_stream=npc_stream, treasure_stream=treasure_stream, allocator=allocator)
    if kind not in ("basic", "expert"):
        raise ValueError(f"kind must be 'basic' or 'expert', got {kind!r}")
    _require_int("count", count)
    if count < 1:
        raise ValueError(f"count must be positive, got {count}")
    if count > _SPAWN_LIMIT:
        raise ValueError(f"an NPC party has at most {_SPAWN_LIMIT} members, got {count}")
    return _build_party(kind, (None,) * count, npc_stream, treasure_stream, allocator)


def _build_party(
    kind: Literal["basic", "expert"],
    roles: tuple[NpcRole | None, ...],
    npc_stream: RngStream,
    treasure_stream: RngStream,
    allocator: Any,
) -> NpcParty:
    classes = load_classes()
    alignment = _roll_alignment(npc_stream)
    members: list[Character] = []
    for index, role in enumerate(roles):
        if role is None:
            rolled = roll_npc_class_and_level(kind, stream=npc_stream)
            class_id, level = rolled.class_id, rolled.level
        else:
            # A high-level fighter's retainers can be any class. Only their class comes from the d8 table.
            class_id = role.class_id or _roll_class(npc_stream).class_id
            level = roll(role.level_dice, npc_stream).total
        definition = classes.get(class_id)
        members.append(
            _build_adventurer(
                definition,
                level,
                kind=kind,
                id=allocator.allocate("npc"),
                name=f"{definition.name} adventurer {index + 1}",
                alignment=alignment,
                stream=npc_stream,
            )
        )
    for member in members:
        _roll_expert_items(member, member.definition, kind, treasure_stream, allocator)
    bundle_u = generate_treasure("U", tier=kind, stream=treasure_stream, allocator=allocator)
    bundle_v = generate_treasure("V", tier=kind, stream=treasure_stream, allocator=allocator)
    from osrlib.core.items import Coins

    combined = GeneratedTreasure(
        coins=Coins(
            **{
                denomination: getattr(bundle_u.coins, denomination) + getattr(bundle_v.coins, denomination)
                for denomination in ("pp", "gp", "ep", "sp", "cp")
            }
        ),
        valuables=(*bundle_u.valuables, *bundle_v.valuables),
        magic_items=(*bundle_u.magic_items, *bundle_v.magic_items),
    )
    return NpcParty(kind=kind, alignment=alignment, members=members, treasure=combined)


def _hit_point_modifier(scores: dict[AbilityScore, int]) -> int:
    from osrlib.data import load_ability_tables

    return load_ability_tables().hit_point_modifier(scores[AbilityScore.CON])

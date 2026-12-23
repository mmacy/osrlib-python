"""Roll a ready-made party of player characters in one call, outfitted and with spells memorized.

Making a party by hand takes one [`create_character`][osrlib.core.character.create_character] call for each
character, with a class, an alignment, a first spell, and a list of purchases for each.
[`generate_party`][osrlib.crawl.party_generation.generate_party] makes those choices for a player who wants to start
at once. Pass its characters to a [`Party`][osrlib.crawl.party.Party], and pass that party to
[`GameSession.new`][osrlib.crawl.session.GameSession.new].

The members, in the order you use them:

- [`generate_party`][osrlib.crawl.party_generation.generate_party]: takes a ruleset and a stream, and returns a
  [`GeneratedParty`][osrlib.crawl.party_generation.GeneratedParty]. Pass it the adventure's
  [`party`][osrlib.crawl.adventure.Adventure.party] for a party of the size and level the adventure is written for,
  and pass it the characters you already have to roll only the rest.
- [`GeneratedParty`][osrlib.crawl.party_generation.GeneratedParty]: the new characters and the alignment they share.
- [`GeneratedCharacter`][osrlib.crawl.party_generation.GeneratedCharacter]: one new character and the dice behind it.

The rules leave a player's choices to the player, so the order the classes are chosen in, the equipment each class
buys, and the spells a new character has memorized are osrlib's. Each one is stated in
[`generate_party`][osrlib.crawl.party_generation.generate_party] and in
[the adaptations register](https://mmacy.github.io/osrlib-python/adaptations/), the site page that lists every place
osrlib commits to one reading of the rules.

To generate rivals or a person for hire instead of player characters, call
[`generate_npc_party`][osrlib.core.npc.generate_npc_party] or
[`generate_npc_adventurer`][osrlib.core.npc.generate_npc_adventurer].

Typical usage:

```python
from osrlib.core.character import CHARACTER_CREATION_STREAM
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import TownSpec
from osrlib.crawl.generation import generate_adventure
from osrlib.crawl.party import Party
from osrlib.crawl.party_generation import generate_party
from osrlib.crawl.session import GameSession

adventure = generate_adventure(name="The Barrow", town=TownSpec(name="Hollin"), seed=7).adventure

rules = Ruleset()
stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
rolled = generate_party(ruleset=rules, stream=stream, party_spec=adventure.party)

session = GameSession.new(Party(members=list(rolled.characters)), adventure, seed=7, ruleset=rules)
print(len(session.party.members), session.mode.value)
# 6 town
```
"""

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from itertools import chain
from itertools import count as numbers_from

from pydantic import ConfigDict

from osrlib.core._arguments import _require_collaborators, _require_enum, _require_int, _require_sequence
from osrlib.core.abilities import AbilityScore
from osrlib.core.alignment import Alignment
from osrlib.core.character import (
    AbilityScoreRolls,
    Character,
    HitPointRoll,
    roll_ability_scores,
    roll_hit_points,
    roll_starting_gold,
    validate_class_choice,
)
from osrlib.core.classes import ClassDefinition, LevelUpResult, level_up
from osrlib.core.dice import RollResult
from osrlib.core.frozen import _Model
from osrlib.core.items import ItemInstance, equip, purchase
from osrlib.core.npc import _roll_alignment
from osrlib.core.rng import RngStream
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MemorizedSpell, caster_profile, memorize_spells
from osrlib.crawl._hiring import _NAMES, _free_name
from osrlib.crawl.adventure import PartySpec
from osrlib.data import load_ability_tables, load_classes, load_equipment, load_spells

__all__ = ["GeneratedCharacter", "GeneratedParty", "generate_party"]

_IDEAL_SIZE = 6
"""The size of a party for an adventure that states none: the low end of the OSE SRD's "between 6 and 8 characters"."""

_MAX_COUNT = 100
"""The most characters one call adds, the limit an NPC party and a keyed encounter have."""

_CLASS_ORDER = ("fighter", "cleric", "magic_user", "thief", "dwarf", "elf", "halfling")
"""The order classes are chosen in. The four classes with no minimum scores come first, so any rolls can fill them."""

type _Purchases = tuple[tuple[str, int], ...]
"""What one choice on a kit line buys, as `(item id, lots)` pairs."""

type _KitLine = tuple[_Purchases, ...]
"""One line of a kit: its choices, best first. A character buys the first one they can pay for, or none."""


def _line(*item_ids: str) -> _KitLine:
    """A kit line whose choices are one lot of each item, best first."""
    return tuple(((item_id, 1),) for item_id in item_ids)


_SUPPLIES = (_line("torch"), _line("tinder_box"), _line("rations_standard"), _line("waterskin"))
_ARMOUR = _line("plate_mail", "chainmail", "leather")
# The SRD prices sling stones as "Free", so their lot is one stone. The kit takes 20, as an NPC's kit does.
_SLING: _KitLine = ((("sling", 1), ("sling_stones", 20)),)
_PACK = (_line("backpack"), _line("iron_spikes"), _line("rope"))

_WARRIOR = (_line("sword"), *_SUPPLIES, _ARMOUR, _line("shield"), _SLING, *_PACK)

_PARTY_KITS: Mapping[str, tuple[_KitLine, ...]] = {
    # The lines are in buying order. Every class's first lines cost at most 30 gp, the least 3d6 × 10 gives, up to
    # the item the class can't do without: the holy symbol a cleric "must carry", and the tools a thief's locks need.
    "cleric": (
        _line("mace"),
        _line("holy_symbol"),
        *_SUPPLIES,
        _ARMOUR,
        _line("shield"),
        _SLING,
        *_PACK,
    ),
    "dwarf": _WARRIOR,
    # A long bow takes both hands, so an elf who buys one buys no shield.
    "elf": (
        _line("sword"),
        *_SUPPLIES,
        _ARMOUR,
        ((("long_bow", 1), ("arrows", 1)), (("shield", 1),)),
        *_PACK,
    ),
    "fighter": _WARRIOR,
    # A halfling's bonus is with missiles, so the sling comes before the supplies.
    "halfling": (_line("short_sword"), _SLING, *_SUPPLIES, _ARMOUR, _line("shield"), *_PACK),
    "magic_user": (
        _line("dagger"),
        *_SUPPLIES,
        _line("lantern"),
        ((("oil_flask", 3),), (("oil_flask", 1),)),
        *_PACK,
    ),
    "thief": (
        _line("dagger"),
        _line("thieves_tools"),
        *_SUPPLIES,
        _line("leather"),
        _line("sword"),
        _SLING,
        *_PACK,
    ),
}
"""The equipment each class buys, line by line. The kits are osrlib's, and every item is in the equipment catalog."""

_EQUIP_ORDER = (
    "sword",
    "short_sword",
    "mace",
    "dagger",
    "sling",
    "long_bow",
    "plate_mail",
    "chainmail",
    "leather",
    "shield",
)
"""The kit items a character wears or wields, in the order they're equipped."""


class GeneratedCharacter(_Model):
    """One character from [`generate_party`][osrlib.crawl.party_generation.generate_party], and the dice behind them.

    Use `character`, and show the rolls if you want a player to see how the character came out. It's the counterpart
    of the [`CharacterCreationResult`][osrlib.core.character.CharacterCreationResult] that
    [`create_character`][osrlib.core.character.create_character] returns, with the hit points of each later level.
    Frozen.
    """

    model_config = ConfigDict(frozen=True)

    character: Character
    """The new [`Character`][osrlib.core.character.Character], with their equipment worn or wielded and their spells
    memorized. Their `id` is `None` until [`GameSession.new`][osrlib.crawl.session.GameSession.new] assigns one."""

    ability_rolls: AbilityScoreRolls
    """The ability scores as rolled, which are the character's scores. Its
    [`sub_par`][osrlib.core.character.AbilityScoreRolls.sub_par] says whether a referee might allow a new
    character."""

    hit_point_roll: HitPointRoll
    """The first-level hit point roll, with every die thrown."""

    level_ups: tuple[LevelUpResult, ...] = ()
    """What each level after the first gave, in order, with the hit die rolled for it. Empty for a first-level
    character."""

    gold_roll: RollResult
    """The 3d6 × 10 roll for starting money. Its `total` is the gold pieces the character had before buying
    anything."""


class GeneratedParty(_Model):
    """What [`generate_party`][osrlib.crawl.party_generation.generate_party] returns: the new characters and their dice.

    It contains only the new characters. If you passed the function characters who are already in the party, put the
    two lists together in the marching order you want: `Party(members=[*friends, *rolled.characters])`. Frozen.
    """

    model_config = ConfigDict(frozen=True)

    members: tuple[GeneratedCharacter, ...]
    """Each new character with their rolls, in the order they were generated. Empty when the party already had
    enough characters."""

    alignment: Alignment
    """The alignment every new character has."""

    @property
    def characters(self) -> tuple[Character, ...]:
        """The new characters, in the order they were generated.

        Pass them to a [`Party`][osrlib.crawl.party.Party], which marches in the order you give it. In a new party
        the first two are the fighter and the cleric, so the front rank of a two-column march wears the armour.
        """
        return tuple(member.character for member in self.members)


def _choose_party_class(scores: dict[AbilityScore, int], level: int, present: Iterable[str]) -> ClassDefinition:
    """Choose the class that a character with these scores adds to a party with the classes in `present`.

    The classes open to the character are those whose minimum scores they meet and that reach `level`. Among those,
    the choice is the class with the fewest members in `present`, and `_CLASS_ORDER` breaks a tie. The fighter, the
    cleric, the magic-user, and the thief have no minimum score and reach the highest level any class has, so there's
    always a choice. An id in `present` that isn't a built-in class counts for nothing.
    """
    counts = Counter(present)
    catalog = load_classes()
    open_classes = [
        definition
        for definition in map(catalog.get, _CLASS_ORDER)
        if level <= definition.max_level and not validate_class_choice(scores, definition)
    ]
    return min(open_classes, key=lambda definition: counts[definition.id])


def _buy_kit(character: Character) -> None:
    """Buy the character's class kit out of their purse, line by line, and wear and wield what can be equipped.

    On each line the character buys the first choice the gold covers, and nothing when it covers none. What's left
    stays in the purse.
    """
    equipment = load_equipment()
    inventory = character.inventory
    for line in _PARTY_KITS[character.class_id]:
        for choice in line:
            wanted = [(equipment.get(item_id), lots) for item_id, lots in choice]
            if inventory.purse.can_afford(sum(template.cost_gp * lots for template, lots in wanted)):
                for template, lots in wanted:
                    purchase(inventory, template, lots)
                break
    for item_id in _EQUIP_ORDER:
        bought = next(
            (held for held in inventory.items if isinstance(held, ItemInstance) and held.template.id == item_id), None
        )
        if bought is not None:
            equip(inventory, character.definition, bought)


def _prepare_new_caster(character: Character, stream: RngStream) -> None:
    """Fill a new caster's slots with different spells drawn from their class's list, and memorize them.

    An arcane caster's spells also go in their spell book, which holds as many spells of each level as they can
    memorize. A character with no slots, such as a fighter or a first-level cleric, draws nothing.
    """
    definition = character.definition
    profile = caster_profile(definition)
    if profile is None:
        return
    catalog = load_spells()
    drawn: list[str] = []
    for spell_level, slots in enumerate(definition.row(character.level).spell_slots, start=1):
        # Every built-in list has at least as many spells of a level as its class ever has slots for that level.
        left = [template.id for template in catalog.by_list(profile.spell_list, spell_level)]
        drawn.extend(left.pop(stream.randbelow(len(left))) for _ in range(slots))
    if not drawn:
        return
    if profile.kind == "arcane":
        character.spell_book = tuple(drawn)
    memorize_spells(character, definition, catalog, [MemorizedSpell(spell_id=spell_id) for spell_id in drawn])


def _name_characters(count: int, members: Sequence[Character], names: Sequence[str], stream: RngStream) -> list[str]:
    """Name `count` new characters: the given names first, and a name from the engine's list for each one left.

    The function draws a name for every character, whether or not one was given, so `names` never changes a draw.
    """
    taken = {member.name for member in members}
    drawn: list[str] = []
    for number in range(1, count + 1):
        fallback = next(name for n in numbers_from(number) if (name := f"Adventurer {n}") not in taken)
        name = _free_name(taken, fallback, stream)
        taken.add(name)
        drawn.append(name)
    given = list(names[:count])
    # A given name can be one the engine drew for somebody else, who then gets a free name without a new draw.
    used = {member.name for member in members} | set(given) | set(drawn[len(given) :])
    spare = (name for name in chain(_NAMES, (f"Adventurer {number}" for number in numbers_from(1))) if name not in used)
    return given + [next(spare) if name in given else name for name in drawn[len(given) :]]


def _party_size(party_spec: PartySpec | None) -> int:
    """The number of characters in a party for an adventure with this spec, or with none."""
    if party_spec is None:
        return _IDEAL_SIZE
    if party_spec.min_size is not None:
        return party_spec.min_size
    return _IDEAL_SIZE if party_spec.max_size is None else min(_IDEAL_SIZE, party_spec.max_size)


def generate_party(
    count: int | None = None,
    level: int | None = None,
    *,
    ruleset: Ruleset,
    stream: RngStream,
    party_spec: PartySpec | None = None,
    members: Sequence[Character] = (),
    alignment: Alignment | None = None,
    names: Sequence[str] = (),
) -> GeneratedParty:
    """Roll a party of player characters who are ready to play: classes chosen, gear bought, and spells memorized.

    Call it for a player who wants to start at once, or to fill the places left when some players bring a character.
    Pass the characters to a [`Party`][osrlib.crawl.party.Party] and start a game with
    [`GameSession.new`][osrlib.crawl.session.GameSession.new]. When a player wants to choose, call
    [`create_character`][osrlib.core.character.create_character] instead.

    **Size and level.** `count` and `level` set them. Leave one out, and it comes from `party_spec`, the
    [`Adventure.party`][osrlib.crawl.adventure.Adventure.party] of the adventure to be played:

    - The party's size is `party_spec.min_size` when that's set. Otherwise it's 6, or `party_spec.max_size` when
      that's below 6. With no `party_spec` it's 6. The function adds enough characters to bring `members` up to
      that size, and none when `members` has that many.
    - The level is `party_spec.min_level`, or 1 with no `party_spec`.

    The 6 is the low end of the OSE SRD's "The ideal size of a group is between 6 and 8 characters".

    **The characters already in the party.** The function returns `members` unchanged and leaves them out of the
    result. They never change the new characters' ability scores, starting gold, or alignment. They do change which
    classes the new characters take, and so the hit points and spells that follow from a class, and the new
    characters take no name a member has. Every character you pass counts, whether alive or dead.

    **Class.** Each new character takes a class their scores allow, and one that reaches the level, as the dwarf,
    the elf, and the halfling don't reach the highest. Among those, they take the class with the fewest characters in
    the party so far. A tie goes to the first of fighter, cleric, magic-user, thief, dwarf, elf, and halfling. So a
    new party of four has one each of the first four, whatever the dice.

    **Equipment.** Each character rolls 3d6 × 10 gold pieces and buys their class's kit from top to bottom. At a
    choice they buy the first item the gold covers, and they skip a line it doesn't cover. What's left stays in their
    purse. Every kit ends with a backpack, iron spikes, and a rope, and "supplies" are torches, a tinder box, a week
    of standard rations, and a waterskin:

    - Fighter and dwarf: sword, supplies, armour (plate mail, chainmail, or leather), shield, sling with 20 stones.
    - Cleric: mace, holy symbol, supplies, armour (as a fighter), shield, sling with 20 stones.
    - Elf: sword, supplies, armour (as a fighter), long bow with 20 arrows or else a shield.
    - Halfling: short sword, sling with 20 stones, supplies, armour (as a fighter), shield.
    - Magic-user: dagger, supplies, lantern, 3 flasks of oil or else 1.
    - Thief: dagger, thieves' tools, supplies, leather, sword, sling with 20 stones.

    **Spells.** A character arrives with their spells memorized, so they can cast on the first day without a night's
    rest. The spells are different ones drawn from the class's list, one for every slot at the character's level. A
    magic-user's or an elf's are the spells in their spell book. A first-level cleric has no slots and no spells.

    **Above first level.** A character has the experience their level starts at, a hit die for each level that adds
    one, the spells of their level, and the same kit from the same 3d6 × 10 gold pieces, with no magic items.

    The scores stay as rolled, with no ability adjustment, and a character with a high INT has no extra languages. A
    character with poor scores isn't rolled again. Check
    [`sub_par`][osrlib.core.character.AbilityScoreRolls.sub_par] on their `ability_rolls`.

    The dice come from `stream` in a fixed order, so the same seed and arguments give the same party. A d6 for the
    alignment comes first, then each character's ability scores, then each one's gold, then each one's hit dice and
    spells, and then a name for each.

    Args:
        count: How many characters to add, from 0 to 100, or `None` for as many as `party_spec` calls for. It can't
            be 0 when `members` is empty.
        level: The level of every new character, from 1 to 14, or `None` for the level `party_spec` calls for.
        ruleset: The ruleset in play, read as [`create_character`][osrlib.core.character.create_character] reads it:
            `ability_score_method` for the scores, and `hp_reroll_at_first_level` and `max_hp_at_first_level` for the
            first hit die.
        stream: The stream every die comes from, usually
            `streams.get(`[`CHARACTER_CREATION_STREAM`][osrlib.core.character.CHARACTER_CREATION_STREAM]`)`.
        party_spec: The party the adventure is written for, or `None` for an adventure that doesn't say. Only
            `count` and `level` left as `None` read it.
        members: The characters already in the party.
        alignment: The alignment of every new character, or `None` to use the d6, read on the SRD's NPC Adventurer
            Alignment table as for an NPC party. The die is rolled either way, so this changes no other roll.
        names: Names for the new characters, in order. When there are fewer names than characters, the rest get
            names from osrlib's list, and names past the last character aren't used. A name you give can repeat one
            in the party. The names never change a roll. With no names, each character's is drawn from osrlib's list of
            40, without repeats, and once the list runs out they're called `"Adventurer 41"` and so on.

    Returns:
        The new characters with the dice rolled for each, and the alignment they share.

    Raises:
        ValueError: If `count` isn't an integer from 0 to 100, or is 0 with no `members`, or `level` isn't an integer
            from 1 to 14. A size or a level that comes from `party_spec` has the same limits, so pass `count` or
            `level` for an adventure outside them. Also if `party_spec` isn't a
            [`PartySpec`][osrlib.crawl.adventure.PartySpec], `members` isn't a sequence of characters, `alignment`
            isn't an alignment, `names` isn't a sequence of strings that aren't blank, `ruleset` isn't a `Ruleset`, or
            `stream` isn't an `RngStream`. The stream doesn't advance.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import PartySpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.party_generation import generate_party

        rules = Ruleset()
        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)

        # The adventure is for 4 to 6 characters of levels 3 to 5, so this rolls four of level 3.
        spec = PartySpec(min_level=3, max_level=5, min_size=4, max_size=6)
        rolled = generate_party(ruleset=rules, stream=stream, party_spec=spec)
        for hero in rolled.characters:
            print(hero.name, hero.class_id, hero.level, hero.max_hp, hero.armour_class, len(hero.memorized_spells))
        # Garrick fighter 3 16 2 0
        # Gisela cleric 3 7 8 2
        # Petra magic_user 3 6 10 3
        # Halvar thief 3 12 8 0

        # Hild's player brings a fighter, so the three characters rolled to join her are of other classes.
        hild = create_character(
            name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=stream
        ).character
        others = generate_party(3, ruleset=rules, stream=stream, members=[hild], names=["Osric", "Miri", "Wat"])
        party = Party(members=[hild, *others.characters])
        print([(member.name, member.class_id) for member in party.members])
        # [('Hild', 'fighter'), ('Osric', 'cleric'), ('Miri', 'magic_user'), ('Wat', 'thief')]
        ```
    """
    _require_collaborators(ruleset=ruleset, stream=stream)
    if party_spec is not None and not isinstance(party_spec, PartySpec):
        raise ValueError(f"party_spec must be a PartySpec or None, got {party_spec!r}")
    _require_sequence("members", members, Character)
    _require_sequence("names", names, str)
    if any(not name.strip() for name in names):
        raise ValueError("names has a blank name")
    given_alignment = None if alignment is None else _require_enum("alignment", alignment, Alignment)
    if count is None:
        count = max(0, _party_size(party_spec) - len(members))
    _require_int("count", count, 0, _MAX_COUNT)
    if count == 0 and not members:
        raise ValueError("count must be 1 or more when the party has no members")
    if level is None:
        level = 1 if party_spec is None else party_spec.min_level
    classes = load_classes()
    _require_int("level", level, 1, max(classes.get(class_id).max_level for class_id in _CLASS_ORDER))

    # Every argument is checked by here, so a refused call has made no draw.
    rolled_alignment = _roll_alignment(stream)
    shared = rolled_alignment if given_alignment is None else given_alignment
    # The rolls that don't depend on a class come first, so the characters in `members` can't change them.
    scores = [roll_ability_scores(stream, method=ruleset.ability_score_method) for _ in range(count)]
    gold = [roll_starting_gold(stream) for _ in range(count)]
    present = [member.class_id for member in members]
    created: list[GeneratedCharacter] = []
    for ability_rolls, gold_roll in zip(scores, gold, strict=True):
        definition = _choose_party_class(ability_rolls.scores, level, present)
        present.append(definition.id)
        con_modifier = load_ability_tables().hit_point_modifier(ability_rolls.scores[AbilityScore.CON])
        hit_point_roll = roll_hit_points(definition, con_modifier, ruleset, stream)
        character = Character(
            name=definition.name,
            class_id=definition.id,
            race=definition.race,
            level=definition.min_level,
            xp=0,
            scores=dict(ability_rolls.scores),
            alignment=shared,
            max_hp=hit_point_roll.hit_points,
            current_hp=hit_point_roll.hit_points,
        )
        level_ups = tuple(level_up(character, definition, stream) for _ in range(level - definition.min_level))
        character.xp = definition.row(level).xp
        character.inventory.purse.gp = gold_roll.total
        _buy_kit(character)
        _prepare_new_caster(character, stream)
        created.append(
            GeneratedCharacter(
                character=character,
                ability_rolls=ability_rolls,
                hit_point_roll=hit_point_roll,
                level_ups=level_ups,
                gold_roll=gold_roll,
            )
        )
    for member, name in zip(created, _name_characters(count, members, names, stream), strict=True):
        member.character.name = name
    return GeneratedParty(members=tuple(created), alignment=shared)

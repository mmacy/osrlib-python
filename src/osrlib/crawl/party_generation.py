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
- [`GeneratedParty`][osrlib.crawl.party_generation.GeneratedParty]: the new characters in marching order, and the
  alignment they share.
- [`GeneratedCharacter`][osrlib.crawl.party_generation.GeneratedCharacter]: one new character and the dice behind it.

The rules leave a player's choices to the player, so the class each character takes, the equipment they buy, the
alignment they have when you don't choose one, and the spells they have memorized are osrlib's choices. Each one is
stated in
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
)
from osrlib.core.classes import ClassDefinition, LevelUpResult, level_up
from osrlib.core.dice import RollResult
from osrlib.core.effects import Condition, has_condition
from osrlib.core.frozen import _Model
from osrlib.core.items import ItemInstance, equip, purchase
from osrlib.core.rng import RngStream
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MemorizedSpell, SpellTemplate, caster_profile, memorize_spells
from osrlib.crawl._class_choice import _allowed_classes
from osrlib.crawl._hiring import _NAMES
from osrlib.crawl.adventure import PartySpec
from osrlib.crawl.party import MAX_PARTY_MEMBERS
from osrlib.data import load_ability_tables, load_classes, load_equipment, load_spells

__all__ = ["GeneratedCharacter", "GeneratedParty", "generate_party"]

_IDEAL_SIZE = 6
"""The size of a party for an adventure that states none: the low end of the OSE SRD's "between 6 and 8 characters"."""

_MAX_COUNT = 100
"""The most characters one call adds, the limit an NPC party and a keyed encounter have."""

_CLASS_ORDER = ("fighter", "cleric", "magic_user", "thief", "dwarf", "elf", "halfling")
"""How a tie between classes is broken. The four with no minimum scores come first, so any rolls can fill them."""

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

    It contains only the new characters, in marching order: the best armour class first, then the most hit points.
    If you passed the function characters who are already in the party, put the two lists together in the order you
    want them to march: `Party(members=[*friends, *rolled.characters])`. Frozen.
    """

    model_config = ConfigDict(frozen=True)

    members: tuple[GeneratedCharacter, ...]
    """Each new character with their rolls, in marching order, front first. Empty when the party already had enough
    characters."""

    alignment: Alignment
    """The alignment every new character has."""

    @property
    def characters(self) -> tuple[Character, ...]:
        """The new characters, in marching order, front first.

        Pass them to a [`Party`][osrlib.crawl.party.Party], which marches in the order you give it, so the
        characters who are hardest to hit walk in front.
        """
        return tuple(member.character for member in self.members)


def _living(members: Iterable[Character]) -> list[Character]:
    """The characters who aren't dead. One who is petrified is living, as in `Party.living_members`."""
    return [member for member in members if not has_condition(member, Condition.DEAD)]


def _assign_classes(
    rolled: Sequence[Mapping[AbilityScore, int]], level: int, present: Iterable[str]
) -> list[ClassDefinition]:
    """Choose a class for each set of scores in `rolled`, for a party whose living members' classes are `present`.

    Each round takes the class with the fewest characters in the party so far, among those that somebody without a
    class may take at `level`, and `_CLASS_ORDER` breaks a tie. The class goes to whoever may take it and has the
    highest prime requisite for it, the lower one for a class with two, and to the first rolled in a tie. The
    fighter, the cleric, the magic-user, and the thief have no minimum score and reach the highest level any class
    has, so there's always a class to give. An id in `present` that isn't a built-in class counts for nothing.

    Returns:
        A class for each set of scores, in the order of `rolled`.
    """
    counts = Counter(present)
    catalog = load_classes()
    definitions = [catalog.get(class_id) for class_id in _CLASS_ORDER]
    choices = [{definition.id for definition in _allowed_classes(scores, level)} for scores in rolled]
    allowed = {
        class_id: [index for index, class_ids in enumerate(choices) if class_id in class_ids]
        for class_id in _CLASS_ORDER
    }
    assigned: dict[int, ClassDefinition] = {}
    while len(assigned) < len(rolled):
        open_classes = [
            definition for definition in definitions if any(index not in assigned for index in allowed[definition.id])
        ]
        chosen = min(open_classes, key=lambda definition: counts[definition.id])
        best = max(
            (index for index in allowed[chosen.id] if index not in assigned),
            key=lambda index: min(rolled[index][ability] for ability in chosen.prime_requisites),
        )
        assigned[best] = chosen
        counts[chosen.id] += 1
    return [assigned[index] for index in range(len(rolled))]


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


def _is_applied(spell: SpellTemplate) -> bool:
    """Whether the engine applies the spell's normal form in at least one of its modes, so casting it does something."""
    return any(not mode.manual for mode in spell.modes)


def _prepare_new_caster(character: Character, stream: RngStream) -> None:
    """Fill a new caster's slots with spells drawn from their class's list, and memorize them.

    At each spell level the draw is among the spells the engine applies, or among all of them when it applies none.
    No spell is drawn again until every one has been, so a caster has a spell again only when they have more slots
    than there are spells to draw from. An arcane caster's spell book has as many different spells of each level as
    they have slots: the ones they memorized, and then, when a spell repeats, others drawn from the level's list. A
    character with no slots, such as a fighter or a first-level cleric, draws nothing.
    """
    definition = character.definition
    profile = caster_profile(definition)
    if profile is None:
        return
    catalog = load_spells()
    drawn: list[str] = []
    book: list[str] = []
    for spell_level, slots in enumerate(definition.row(character.level).spell_slots, start=1):
        spells = catalog.by_list(profile.spell_list, spell_level)
        pool = [spell.id for spell in spells if _is_applied(spell)] or [spell.id for spell in spells]
        copies: list[str] = []
        left: list[str] = []
        for _ in range(slots):
            left = left or list(pool)
            copies.append(left.pop(stream.randbelow(len(left))))
        drawn.extend(copies)
        if profile.kind == "arcane":
            known = list(dict.fromkeys(copies))
            others = [spell.id for spell in spells if spell.id not in known]
            while len(known) < slots:
                known.append(others.pop(stream.randbelow(len(others))))
            book.extend(known)
    if not drawn:
        return
    character.spell_book = tuple(book)
    memorize_spells(character, definition, catalog, [MemorizedSpell(spell_id=spell_id) for spell_id in drawn])


def _draw_name(drawn: Sequence[str], stream: RngStream) -> str:
    """Draw a name that isn't in `drawn`, the names of the characters rolled before this one.

    The draw is one `randbelow` over the names left in osrlib's list. It doesn't look at the party's names or at the
    names the caller gives, so neither can change a later draw. Once the list runs out, no draw is made.
    """
    left = [name for name in _NAMES if name not in drawn]
    return left[stream.randbelow(len(left))] if left else f"Adventurer {len(drawn) + 1}"


def _settle_names(drawn: Sequence[str], members: Iterable[Character], names: Sequence[str]) -> list[str]:
    """Return each new character's name: a given name while there are any, and then the drawn name.

    A drawn name that a member, a given name, or a character before this one has is replaced by the first name of
    osrlib's list that's free, with no draw. That can be a name a later character drew, who then gets the next free
    one, so a name depends only on `members`, `names`, and the characters before this one.
    """
    settled = list(names[: len(drawn)])
    taken = {member.name for member in members} | set(settled)
    for name in drawn[len(settled) :]:
        if name in taken:
            spare = chain(_NAMES, (f"Adventurer {number}" for number in numbers_from(len(_NAMES) + 1)))
            name = next(candidate for candidate in spare if candidate not in taken)
        taken.add(name)
        settled.append(name)
    return settled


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
    alignment: Alignment = Alignment.LAWFUL,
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
      that's below 6. With no `party_spec` it's 6. The function adds enough characters to bring the living `members`
      up to that size, none when that many are living, and never more than
      [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members in all, the dead included.
    - The level is `party_spec.min_level`, or 14 when that's higher, because no class goes past 14. With no
      `party_spec` it's 1.

    The 6 is the low end of the OSE SRD's "The ideal size of a group is between 6 and 8 characters".

    **The characters already in the party.** The function doesn't change `members`, and the result has only the new
    characters. The living members count toward the party's size and decide which classes it lacks, and so the hit
    points and spells that follow from a class. A dead member counts for neither, but no new character gets a
    drawn name that any member has, alive or dead.

    **Class.** The function gives out the classes one at a time. It takes the class with the fewest living characters
    in the party so far, among those that somebody without a class can take: their scores meet its minimums, and it
    reaches the level. A tie goes to the first of fighter, cleric, magic-user, thief, dwarf, elf, and halfling. The
    class goes to the character without one who has the highest prime requisite for it, or the highest lower one of
    the two for the elf and the halfling, and a tie goes to the character rolled first. So a new party of four or
    more has a fighter, a cleric, a magic-user, and a thief, and the fighter is the strongest of them all.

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
    rest. Every slot has a spell drawn from the class's list. At each spell level the draw is among the spells osrlib
    applies: those with a [`SpellMode`][osrlib.core.spells.SpellMode] that isn't `manual`, or all of them when the
    level has none. A caster gets a spell more than once only when they have more slots of a level than it has such
    spells, as a high-level caster can. A magic-user's or an elf's spell book has as many different spells of each
    level as they can memorize. It has every spell they memorized, and when one of those repeats, the rest of the book
    is drawn from the level's other spells, which osrlib doesn't apply. A first-level cleric has no slots and no
    spells.

    **Above first level.** A character has the experience their level starts at, a hit die for each level that adds
    one, the spells of their level, and the same kit from the same 3d6 × 10 gold pieces, with no magic items.

    The scores stay as rolled, with no ability adjustment, and a character with a high INT has no extra languages. A
    character with poor scores isn't rolled again. Check
    [`sub_par`][osrlib.core.character.AbilityScoreRolls.sub_par] on their `ability_rolls`.

    **Marching order.** The result lists the new characters in the order a party should walk, because
    [`GameSession.new`][osrlib.crawl.session.GameSession.new] takes the order of the party's members as its marching
    order. The best armour class comes first, a tie goes to the most hit points, and then to the character rolled
    first. Each [`GeneratedCharacter`][osrlib.crawl.party_generation.GeneratedCharacter] has the dice rolled for that
    character.

    **Dice.** The dice come from `stream` in a fixed order, so the same seed and arguments give the same party:

    1. For each new character in turn: their ability scores, their gold, and their name.
    2. For each character in the same order: a hit die for each level that has one, and then their spells. The classes
       are chosen before this step, with no draw.

    So the scores, the gold, and the name drawn for the third character, say, are the same however many characters
    you ask for, at any level, with any `members`, and under either hit point option. A drawn name can still be
    replaced when it's taken, as `names` describes, but the scores and the gold never change.

    Args:
        count: How many characters to add, from 0 to 100, or `None` for as many as `party_spec` calls for. It can't
            be 0 when `members` is empty. With `members`, the dead included, it can't come to more than
            [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS], the most a session accepts.
        level: The level of every new character, from 1 to 14, or `None` for the level `party_spec` calls for.
        ruleset: The ruleset in play, read as [`create_character`][osrlib.core.character.create_character] reads it:
            `ability_score_method` for the scores, and `hp_reroll_at_first_level` and `max_hp_at_first_level` for the
            first hit die.
        stream: The stream every die comes from, usually
            `streams.get(`[`CHARACTER_CREATION_STREAM`][osrlib.core.character.CHARACTER_CREATION_STREAM]`)`.
        party_spec: The party the adventure is written for, or `None` for an adventure that doesn't say. Only
            `count` and `level` left as `None` read it.
        members: The characters already in the party.
        alignment: The alignment of every new character. The default, lawful, is osrlib's choice for a player who
            doesn't choose. It changes no roll.
        names: Names for the new characters, given out in the order the characters are rolled, which isn't the
            marching order. When there are fewer names than characters, the rest get names from osrlib's list, and
            names past the last character aren't used. A name you give can repeat one in the party. The names never
            change a roll. They're used as given, so a list with a repeat gives two characters the same name. With no
            names, each character's is drawn from osrlib's list of 40, without repeats, and once the list runs out
            they're called `"Adventurer 41"` and so on. A drawn name that a member, a given name, or a character
            rolled earlier has is replaced by the first free name on the list. That can be a name a later character
            drew, and that character then gets the next free one.

    Returns:
        The new characters in marching order, with the dice rolled for each, and the alignment they share.

    Raises:
        ValueError: If `count` isn't an integer from 0 to 100, is 0 with no `members`, or comes to more than
            [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] with them. Also if `level` isn't an integer
            from 1 to 14. A `party_spec` never causes this error, because the function lowers a size or a level that's
            too high. Also if `party_spec` isn't a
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
        # Kell cleric 3 11 2 2
        # Ivo fighter 3 9 4 0
        # Aldith magic_user 3 11 7 3
        # Maren thief 3 8 7 0

        # Hild's player brings a fighter, so the three characters rolled to join her are of other classes.
        hild = create_character(
            name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=stream
        ).character
        others = generate_party(3, ruleset=rules, stream=stream, members=[hild], names=["Osric", "Miri", "Wat"])
        party = Party(members=[hild, *others.characters])
        print([(member.name, member.class_id) for member in party.members])
        # [('Hild', 'fighter'), ('Miri', 'thief'), ('Osric', 'magic_user'), ('Wat', 'cleric')]
        ```
    """
    _require_collaborators(ruleset=ruleset, stream=stream)
    if party_spec is not None and not isinstance(party_spec, PartySpec):
        raise ValueError(f"party_spec must be a PartySpec or None, got {party_spec!r}")
    _require_sequence("members", members, Character)
    _require_sequence("names", names, str)
    if any(not name.strip() for name in names):
        raise ValueError("names has a blank name")
    alignment = _require_enum("alignment", alignment, Alignment)
    living = _living(members)
    if count is None:
        room = max(0, MAX_PARTY_MEMBERS - len(members))
        count = min(_MAX_COUNT, room, max(0, _party_size(party_spec) - len(living)))
    else:
        _require_int("count", count, 0, _MAX_COUNT)
        if count + len(members) > MAX_PARTY_MEMBERS:
            raise ValueError(
                f"count {count} and the {len(members)} members make more than {MAX_PARTY_MEMBERS}, the most in a party"
            )
    if count == 0 and not members:
        raise ValueError("count must be 1 or more when the party has no members")
    classes = load_classes()
    highest_level = max(classes.get(class_id).max_level for class_id in _CLASS_ORDER)
    if level is None:
        level = 1 if party_spec is None else min(highest_level, party_spec.min_level)
    _require_int("level", level, 1, highest_level)

    # Every argument is checked by here, so a refused call has made no draw.
    # Each character's scores, gold, and name are drawn together, before anything that depends on a class, so they
    # depend on nothing but the stream, the ability score method, and the character's place in this loop.
    scores: list[AbilityScoreRolls] = []
    gold: list[RollResult] = []
    drawn_names: list[str] = []
    for _ in range(count):
        scores.append(roll_ability_scores(stream, method=ruleset.ability_score_method))
        gold.append(roll_starting_gold(stream))
        drawn_names.append(_draw_name(drawn_names, stream))
    settled_names = _settle_names(drawn_names, members, names)
    definitions = _assign_classes([rolls.scores for rolls in scores], level, [member.class_id for member in living])

    created: list[GeneratedCharacter] = []
    for name, definition, ability_rolls, gold_roll in zip(settled_names, definitions, scores, gold, strict=True):
        con_modifier = load_ability_tables().hit_point_modifier(ability_rolls.scores[AbilityScore.CON])
        hit_point_roll = roll_hit_points(definition, con_modifier, ruleset, stream)
        character = Character(
            name=name,
            class_id=definition.id,
            race=definition.race,
            level=definition.min_level,
            xp=0,
            scores=dict(ability_rolls.scores),
            alignment=alignment,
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
    # The sort is stable, so characters who tie stay in the order they were rolled.
    created.sort(key=lambda member: (member.character.armour_class, -member.character.max_hp))
    return GeneratedParty(members=tuple(created), alignment=alignment)

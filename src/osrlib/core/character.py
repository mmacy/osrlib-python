"""Player characters: the model, the functions that create one, and the documents that store one.

Start here when you need a party. [`create_character`][osrlib.core.character.create_character] is
the entry point. Pass it a name, a class id, an alignment, a [`Ruleset`][osrlib.core.ruleset.Ruleset],
and a seeded random-number stream from [`osrlib.core.rng`][osrlib.core.rng]. It returns a
first-level [`Character`][osrlib.core.character.Character] and the raw dice it rolled. Put the
characters you create into a [`Party`][osrlib.crawl.party.Party] to play them, or pass them to the
combat, magic, and item functions in [`osrlib.core`][osrlib.core] on their own.

[`Character`][osrlib.core.character.Character] is a mutable pydantic model. Its derived values are
properties computed from the stored fields each time you read them. They include THAC0 (the d20
roll needed to hit armour class 0), the saving throws, the ability modifiers, both armour classes,
and the language list. Validation on the model is
structural: the scores are in range, the level is within the class's maximum, and current hit
points are no higher than maximum. The model can't check whether a character was created legally,
because a finished character has no record of the choices that made it. The creation functions
check each choice when it's made.

To create a character one step at a time while a player makes the choices, call these functions
in the order the SRD gives for creating a character:

1. [`roll_ability_scores`][osrlib.core.character.roll_ability_scores] rolls the six ability scores.
   The roll's [`sub_par`][osrlib.core.character.AbilityScoreRolls.sub_par] says whether they are sub-par,
   so that a referee may let the player discard the character and start again.
2. [`validate_class_choice`][osrlib.core.character.validate_class_choice] checks the scores against
   the class the player picks.
3. [`adjustment_limits`][osrlib.core.abilities.adjustment_limits] reports how far a trade of ability
   points can move each score, and
   [`validate_adjustment`][osrlib.core.abilities.validate_adjustment] and
   [`apply_adjustment`][osrlib.core.abilities.apply_adjustment] check and apply the trade, if the
   player wants one.
4. [`validate_starting_spells`][osrlib.core.character.validate_starting_spells] checks an arcane
   caster's first spell.
5. [`roll_hit_points`][osrlib.core.character.roll_hit_points] rolls first-level hit points.
6. [`validate_extra_languages`][osrlib.core.character.validate_extra_languages] checks the extra
   languages a high INT allows.
7. [`roll_starting_gold`][osrlib.core.character.roll_starting_gold] rolls the starting money.

Then construct the [`Character`][osrlib.core.character.Character] from the results. Pass the
scores as `scores`, the hit points as both `max_hp` and `current_hp`, `level=1` (`level=0` for a
normal human), `xp=0`, the class definition's `race`, and the name, class id, alignment, and
extra languages. For a class you wrote, pass its definition as `custom_class` too. To use scores a player
chose instead of rolled ones, skip step 1 and pass those scores. Write the spell
book with [`choose_starting_spells`][osrlib.core.character.choose_starting_spells], and buy and
equip gear with [`validate_purchase`][osrlib.core.items.validate_purchase],
[`purchase`][osrlib.core.items.purchase], and [`equip`][osrlib.core.items.equip]. Each validating
function returns a list of [`Rejection`][osrlib.core.validation.Rejection] records rather than
raising, so you can show the player what went wrong and let them choose again.
[`create_character`][osrlib.core.character.create_character] runs the same steps in one call when
every choice is known in advance, and raises `ValueError` on the first illegal choice instead. No
creation function emits events, because creation happens before a session starts.

Advancement is in [`osrlib.core.classes`][osrlib.core.classes]: experience awards, leveling up, and
energy drain, which takes levels away. A normal human, the class `"normal_human"` at level 0, gains no level by
experience. Instead, [`validate_chosen_class`][osrlib.core.character.validate_chosen_class] and
[`choose_class`][osrlib.core.character.choose_class] make one who has gained experience a 1st-level member of an
adventuring class. To store a character on its own, call
[`to_document`][osrlib.core.character.Character.to_document]. To store a group of characters, call
[`party_to_document`][osrlib.core.character.party_to_document]. To store a whole game in progress,
characters included, call [`save_game`][osrlib.persistence.save_game].

Creation and advancement draw from two separate streams, keyed by
[`CHARACTER_CREATION_STREAM`][osrlib.core.character.CHARACTER_CREATION_STREAM] and
[`ADVANCEMENT_STREAM`][osrlib.core.character.ADVANCEMENT_STREAM]. A stream key is the name of one
independent random-number sequence in an [`RngStreams`][osrlib.core.rng.RngStreams] set. The two
streams are separate so that a change to the creation rules never changes the level-up rolls in a
save you've already made.

Typical usage:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.party import Party

streams = RngStreams(master_seed=2)
stream = streams.get(CHARACTER_CREATION_STREAM)
result = create_character(
    name="Rurik",
    class_id="fighter",
    alignment=Alignment.LAWFUL,
    ruleset=Ruleset(),
    stream=stream,
    purchases=[("sword", 1), ("leather", 1)],
    equip_ids=["sword", "leather"],
)
party = Party(members=[result.character])
print(party.members[0].name, party.members[0].max_hp, party.members[0].armour_class)
# Rurik 8 6
```
"""

from collections.abc import Mapping, Sequence
from typing import Final, Literal

from pydantic import ConfigDict, Field, computed_field, field_validator, model_validator

from osrlib._parsing import _costly_keys_problem, _parse_problems
from osrlib.core._arguments import _require_collaborators, _require_enum, _require_int, _require_sequence
from osrlib.core.abilities import (
    AbilityAdjustment,
    AbilityScore,
    AbilityTables,
    _adjustment_rejections,
    _check_scores,
    apply_adjustment,
)
from osrlib.core.alignment import Alignment
from osrlib.core.classes import ClassDefinition, SavingThrows, _check_definition
from osrlib.core.creature import _assign_or_restore
from osrlib.core.dice import RollResult, roll
from osrlib.core.effects import ActiveCondition, ActiveModifier
from osrlib.core.frozen import _Model
from osrlib.core.items import (
    AnyInstance,
    CoinPurse,
    Inventory,
    ItemInstance,
    ItemTemplate,
    MagicItemCategory,
    MagicItemInstance,
    equip,
    equipped_item_modifiers,
    magic_item_template,
    movement_rate_feet,
    purchase,
    unequip,
    validate_equip,
    validate_purchase,
    validate_unequip,
)
from osrlib.core.rng import RngStream, StreamName
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import MemorizedSpell, SpellCatalog, caster_profile
from osrlib.core.validation import Rejection
from osrlib.data import load_ability_tables, load_classes, load_equipment, load_languages, load_spells
from osrlib.errors import ContentValidationError
from osrlib.versioning import check_document, stamp_document

__all__ = [
    "ABILITY_ROLL_ORDER",
    "ADVANCEMENT_STREAM",
    "CHARACTER_CREATION_STREAM",
    "AbilityScoreRolls",
    "Character",
    "CharacterCreationResult",
    "ClassChoiceResult",
    "HitPointRoll",
    "choose_class",
    "choose_starting_spells",
    "create_character",
    "party_from_document",
    "party_to_document",
    "roll_ability_scores",
    "roll_hit_points",
    "roll_starting_gold",
    "scores_are_sub_par",
    "validate_chosen_class",
    "validate_class_choice",
    "validate_extra_languages",
    "validate_starting_spells",
]

CHARACTER_CREATION_STREAM = StreamName.CHARACTER_CREATION
"""The stream key for character-creation draws, `"character_creation"`.

A stream key is the name of one independent random-number sequence in an
[`RngStreams`][osrlib.core.rng.RngStreams] set. Pass `streams.get(CHARACTER_CREATION_STREAM)` as the
`stream` argument of [`create_character`][osrlib.core.character.create_character] and of the
stepwise creation functions. `create_character` draws the ability scores, the first-level hit
points, and the starting gold from it, in that order.

To roll a whole party from one seed, pass the same stream to each call. Each character's draws
continue where the previous character's stopped, so the same seed and the same calls always give
the same party.
"""

ADVANCEMENT_STREAM = StreamName.ADVANCEMENT
"""The stream key for advancement draws, `"advancement"`: the hit dice rolled when a level is gained or lost.

Pass `streams.get(ADVANCEMENT_STREAM)` as the `stream` argument of
[`apply_xp`][osrlib.core.classes.apply_xp], [`level_up`][osrlib.core.classes.level_up], and
[`drain_levels`][osrlib.core.classes.drain_levels]. A
[`GameSession`][osrlib.crawl.session.GameSession] uses this key when it awards experience and when
it resolves energy drain.

It is separate from
[`CHARACTER_CREATION_STREAM`][osrlib.core.character.CHARACTER_CREATION_STREAM]. A change to the
creation rules can change how many draws creation takes. Because the streams are separate, that
change doesn't change the advancement rolls in a save you've already made.
"""

ABILITY_ROLL_ORDER: Final = (
    AbilityScore.STR,
    AbilityScore.INT,
    AbilityScore.WIS,
    AbilityScore.DEX,
    AbilityScore.CON,
    AbilityScore.CHA,
)
"""The order in which [`roll_ability_scores`][osrlib.core.character.roll_ability_scores] rolls the six abilities.

The order is STR, INT, WIS, DEX, CON, CHA, as the SRD lists them. Read it to show rolled scores in
the order the dice came up, or to match recorded rolls to their abilities by hand. The order never
changes, so the same stream always gives the same six scores.
"""


def _class_definition(class_id: str, custom_class: ClassDefinition | None) -> ClassDefinition:
    """Return the class of a character with `class_id` and `custom_class`.

    Raises:
        ValueError: If `custom_class` is `None` and `class_id` isn't the id of a built-in class, if
            `custom_class` has an id other than `class_id`, or if its id is the id of a built-in class.
    """
    built_in = next((definition for definition in load_classes().classes if definition.id == class_id), None)
    if custom_class is None:
        if built_in is None:
            raise ValueError(f"unknown class id {class_id!r}: pass the definition of a class you wrote as custom_class")
        return built_in
    if custom_class.id != class_id:
        raise ValueError(f"custom class {custom_class.id!r} does not match class id {class_id!r}")
    if built_in is not None:
        raise ValueError(f"custom class id {class_id!r} is the id of a built-in class")
    return custom_class


class Character(_Model):
    """A player character: the stored state of one character, and the values derived from it.

    Get one from [`create_character`][osrlib.core.character.create_character], or from
    [`from_document`][osrlib.core.character.Character.from_document] when you load a stored
    character. Construct one directly when you create a character step by step with the other
    creation functions in this module, or when you already have every value, as in a test.

    Put characters in a [`Party`][osrlib.crawl.party.Party] to explore with them. Pass one to the
    functions in [`osrlib.core.combat`][osrlib.core.combat] as an attacker or a target, to the
    functions in [`osrlib.core.spells`][osrlib.core.spells] as a caster, and to
    [`apply_xp`][osrlib.core.classes.apply_xp] or [`level_up`][osrlib.core.classes.level_up] to
    advance it. A [`MonsterInstance`][osrlib.core.monsters.MonsterInstance] has the same combat
    attributes, so the combat functions take either.

    The model is mutable and validates on assignment. Setting a field to a value that breaks a rule
    raises a pydantic `ValidationError`, and every field still has the value it had before the
    assignment. Validation is structural only. It checks that the six scores
    are present and in range, that `class_id` is the id of a class in
    [`load_classes`][osrlib.data.load_classes] or of the definition in
    [`custom_class`][osrlib.core.character.Character.custom_class], that the level is within the
    class's maximum, and that current hit points don't exceed maximum hit points. It doesn't check
    that the character was created legally, because a finished character has no record of how it was
    created.

    Nothing derived is stored. THAC0, attack bonus, saving throws, ability modifiers, both armour
    classes, and the language list are properties recomputed from the stored fields each time you
    read them, so a level change or a swapped piece of armour shows up at once.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset

        stream = RngStreams(master_seed=2).get(CHARACTER_CREATION_STREAM)
        character = create_character(
            name="Rurik",
            class_id="fighter",
            alignment=Alignment.LAWFUL,
            ruleset=Ruleset(),
            stream=stream,
        ).character
        print(character.level, character.thac0, character.saves.death)
        # 1 19 12
        character.current_hp -= 3
        print(character.current_hp, character.max_hp)
        # 5 8
        ```
    """

    model_config = ConfigDict(validate_assignment=True, extra="ignore")

    __setattr__ = _assign_or_restore

    id: str | None = None
    """The character's id within a game, like `"character-0001"`, or `None` before a session assigns one.

    [`GameSession.new`][osrlib.crawl.session.GameSession.new] assigns an id from the session's
    [`IdAllocator`][osrlib.core.monsters.IdAllocator] to each party member whose id is `None`.
    [`AddMember`][osrlib.crawl.commands.AddMember] does the same for a character who joins during play. Commands refer
    to a character by this id. An event about a character with no id uses the character's `name` instead.
    """

    name: str = Field(min_length=1)
    """The character's name, for display. It can't be empty."""

    class_id: str
    """The id of the character's class, like `"fighter"`.

    For a class osrlib includes, the id comes from [`load_classes`][osrlib.data.load_classes] and is listed in
    [the class id index](https://mmacy.github.io/osrlib-python/reference/content-ids/classes/). For a class you wrote,
    it's the `id` of the definition in [`custom_class`][osrlib.core.character.Character.custom_class]. Read
    [`definition`][osrlib.core.character.Character.definition] for the class itself.
    """

    custom_class: ClassDefinition | None = None
    """The definition of the character's class when it's a class you wrote, or `None` for a class osrlib includes.

    Set it to your [`ClassDefinition`][osrlib.core.classes.ClassDefinition], and set `class_id` to the definition's
    `id`. [`definition`][osrlib.core.character.Character.definition] returns it, so the kernel functions and a
    [`GameSession`][osrlib.crawl.session.GameSession] play the character under your class.
    [`create_character`][osrlib.core.character.create_character] sets it when you pass `custom_class`.

    The model refuses a definition whose `id` isn't `class_id`. It also refuses a definition whose `id` is the id of a
    built-in class, because a class id refers to one class. Give a variant of a built-in class a different id.

    The definition is part of the character, so [`to_document`][osrlib.core.character.Character.to_document],
    [`party_to_document`][osrlib.core.character.party_to_document], and [`save_game`][osrlib.persistence.save_game]
    include it, and loading the document gives it back. Your game doesn't supply the class again to load one.
    """

    race: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    """The character's race, like `"human"` or `"dwarf"`, as a lowercase identifier.

    Creation copies it from the class's [`race`][osrlib.core.classes.ClassDefinition.race]. No rules function reads it.
    What a race can do, like a dwarf's infravision, comes from the class's
    [`abilities`][osrlib.core.classes.ClassDefinition.abilities].
    """

    level: int = Field(ge=0)
    """The experience level, 1 through the class's maximum, or 0 for a normal human.

    Only a class whose one level is level 0, which is the normal human among the built-in classes, has characters at
    level 0. The model refuses level 0 for any other class, and refuses a level above 0 for a normal human. See
    [`ClassDefinition.min_level`][osrlib.core.classes.ClassDefinition.min_level].
    """

    xp: int = Field(ge=0)
    """The character's total experience points.

    Award experience with [`apply_xp`][osrlib.core.classes.apply_xp], which adds to this total and levels the character
    up when it reaches the next level's threshold. Assigning a new total here doesn't change the level.
    """

    scores: dict[AbilityScore, int]
    """The six ability scores, each 3 through 18, keyed by [`AbilityScore`][osrlib.core.abilities.AbilityScore]. All six
    must be present.

    They're the scores the character rolled, after any adjustment at creation. A STR that an item sets, like the 18 of
    gauntlets of ogre power, doesn't change them. Read
    [`effective_strength`][osrlib.core.character.Character.effective_strength] for the STR the rules use during play.
    """

    alignment: Alignment
    """Lawful, neutral, or chaotic. It sets the secret language in
    [`alignment_tongue`][osrlib.core.character.Character.alignment_tongue].
    """

    extra_languages: tuple[str, ...] = ()
    """The language ids chosen at creation because of a high INT. Check the choice with
    [`validate_extra_languages`][osrlib.core.character.validate_extra_languages] before you store it.
    """

    max_hp: int = Field(ge=1)
    """Maximum hit points, at least 1."""

    current_hp: int = Field(ge=0)
    """Current hit points, from 0 up to `max_hp`.

    A character at 0 hit points is out of the fight. Whether a character is dead is the `dead` condition, which
    [`kill`][osrlib.core.effects.kill] applies, not a hit point value.
    """

    nonregen_damage: int = Field(default=0, ge=0)
    """The fire and acid damage that a worn ring of regeneration can't heal, up to `max_hp`.

    While the character wears the ring, [`deal_damage`][osrlib.core.combat.deal_damage] adds fire and acid damage
    here. The ring heals the character only up to `max_hp` less this amount. Other healing, like a potion, heals this
    damage too. So each time the character takes damage while wearing the ring, `deal_damage` first lowers this value
    to the damage the character had before that hit. It's 0 for a character who has never worn the ring.
    """

    inventory: Inventory = Field(default_factory=Inventory)
    """Everything the character carries, wears, and wields, and their coins. See
    [`Inventory`][osrlib.core.items.Inventory] and the buying and equipping functions in
    [`osrlib.core.items`][osrlib.core.items].
    """

    carrying_treasure: bool = False
    """Whether the character is carrying enough treasure to slow them down, under basic encumbrance.

    The basic encumbrance rules leave the amount to the referee, so osrlib leaves it to you. Set this flag, and
    [`movement_rate`][osrlib.core.character.Character.movement_rate] drops the character to the next slower rate.
    The other encumbrance modes ignore it. In a session, a referee sets and clears it with
    [`SetCarryingTreasure`][osrlib.crawl.commands.SetCarryingTreasure], and the player view shows it in
    [`EncumbranceView.carrying_treasure`][osrlib.crawl.views.EncumbranceView.carrying_treasure].
    """

    conditions: tuple[ActiveCondition, ...] = ()
    """The conditions in effect, like poisoned or paralysed.

    Apply and clear them with the functions in [`osrlib.core.effects`][osrlib.core.effects]. Test for one with
    [`has_condition`][osrlib.core.effects.has_condition].
    """

    stat_modifiers: tuple[ActiveModifier, ...] = ()
    """Timed bonuses and penalties from spells and items. The functions in
    [`osrlib.core.effects`][osrlib.core.effects] apply and remove them.
    """

    spell_book: tuple[str, ...] = ()
    """The spell ids in an arcane caster's spell book, in the order they were added.

    An arcane caster memorizes spells only from this book. It's empty for divine casters like the cleric, who memorize
    from their whole class list, and for classes that cast no spells.
    """

    memorized_spells: tuple[MemorizedSpell, ...] = ()
    """The spells the caster has memorized and can cast, as [`MemorizedSpell`][osrlib.core.spells.MemorizedSpell]
    records in the order they were memorized.

    Fill it with [`memorize_spells`][osrlib.core.spells.memorize_spells]. Casting spends the first matching copy in
    the list, and energy drain removes copies from the end. How many spells of each level fit comes from the class's
    progression row for the current level, so it changes when the level does.
    """

    @field_validator("scores")
    @classmethod
    def _all_six_scores_in_range(cls, value: dict[AbilityScore, int]) -> dict[AbilityScore, int]:
        _check_scores(value)
        return value

    @model_validator(mode="after")
    def _structurally_consistent(self) -> Character:
        definition = _class_definition(self.class_id, self.custom_class)
        if self.level > definition.max_level:
            raise ValueError(f"{self.class_id} is capped at level {definition.max_level}, got {self.level}")
        if self.level < definition.min_level:
            raise ValueError(
                f"{self.class_id} levels are {definition.min_level}-{definition.max_level}, got {self.level}"
            )
        if self.current_hp > self.max_hp:
            raise ValueError(f"current hp {self.current_hp} exceeds max hp {self.max_hp}")
        return self

    @property
    def definition(self) -> ClassDefinition:
        """The character's class: [`custom_class`][osrlib.core.character.Character.custom_class] when it's set.

        When `custom_class` is `None`, it's the built-in class whose id is `class_id`, from
        [`load_classes`][osrlib.data.load_classes].

        Read it for anything that depends on the class: the progression table, the armour and weapon
        policies, the class abilities, and the level titles. Pass it as the `definition` argument of the
        functions in [`osrlib.core.classes`][osrlib.core.classes]. A
        [`GameSession`][osrlib.crawl.session.GameSession] reads it for each member too.
        [`load_classes`][osrlib.data.load_classes] loads the catalog once and caches it, so
        reading this property again costs almost nothing.
        """
        if self.custom_class is not None:
            return self.custom_class
        return load_classes().get(self.class_id)

    @property
    def thac0(self) -> int:
        """The d20 roll the character needs to hit armour class 0, from the current level's progression row.

        THAC0 goes with descending armour class, where a lower armour class is better. If you show
        ascending armour class instead, use
        [`attack_bonus`][osrlib.core.character.Character.attack_bonus]. The two describe the same
        attack.
        """
        return self.definition.row(self.level).thac0

    @property
    def attack_bonus(self) -> int:
        """The bonus added to an attack roll under ascending armour class, from the current level's progression row.

        It's [`thac0`][osrlib.core.character.Character.thac0] for ascending armour class, where a
        higher armour class is better. Both come from the same row, so they always agree.
        """
        return self.definition.row(self.level).attack_bonus

    @property
    def saves(self) -> SavingThrows:
        """The five saving throw targets for the current level, from the progression row.

        A save succeeds on a d20 roll equal to or higher than the target for the kind of danger.
        [`saving_throw`][osrlib.core.combat.saving_throw] rolls one for you. The targets change as
        soon as the level does.
        """
        return self.definition.row(self.level).saves

    def _tables(self) -> AbilityTables:
        return load_ability_tables()

    @property
    def effective_strength(self) -> int:
        """The STR score the rules use during play.

        It's the rolled STR in [`scores`][osrlib.core.character.Character.scores], unless something sets the
        character's STR to a fixed score:

        - A character who wears gauntlets of ogre power has STR 18.
        - A character under the curse of a ring of weakness has STR 3. The curse takes hold six rounds after the
          character puts the ring on. When the character also wears the gauntlets, the curse's 3 applies.

        These come from `strength_set` modifiers. If you write content of your own with one, the engine looks for a
        set score first on the effects attached to the character, in the order they were attached, and then on the
        equipped magic items, in equipped order.

        [`melee_modifier`][osrlib.core.character.Character.melee_modifier],
        [`open_doors_chance`][osrlib.core.character.Character.open_doors_chance], and the wielder's will in
        [`sword_control_check`][osrlib.core.items.sword_control_check] come from this score. The rules for creating
        and advancing a character read the rolled score instead: a class's minimum scores, the trade of ability points
        at creation, and the experience modifier for a prime requisite. A set score never changes `scores`, so to
        show a player what an item did, show both numbers. The player view has both, as
        [`MemberView.effective_strength`][osrlib.crawl.views.MemberView.effective_strength] and
        [`MemberView.scores`][osrlib.crawl.views.MemberView.scores].

        Examples:
            ```python
            from osrlib.core.abilities import AbilityScore
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
            from osrlib.core.items import MagicItemInstance, equip
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset

            stream = RngStreams(master_seed=2).get(CHARACTER_CREATION_STREAM)
            rurik = create_character(
                name="Rurik",
                class_id="fighter",
                alignment=Alignment.LAWFUL,
                ruleset=Ruleset(),
                stream=stream,
            ).character
            gauntlets = MagicItemInstance(instance_id="magic-item-0001", template_id="gauntlets_of_ogre_power")
            rurik.inventory.items.append(gauntlets)
            equip(rurik.inventory, rurik.definition, gauntlets)
            print(rurik.scores[AbilityScore.STR], rurik.effective_strength, rurik.melee_modifier)
            # 10 18 3
            ```
        """
        for modifier in self.stat_modifiers:
            if modifier.kind == "strength_set":
                return modifier.value
        for spec in equipped_item_modifiers(self.inventory):
            if spec.kind == "strength_set":
                return spec.value
        return self.scores[AbilityScore.STR]

    @property
    def melee_modifier(self) -> int:
        """The STR modifier added to melee attack rolls and to melee damage, unarmed attacks included, from −3 to +3.

        It comes from [`effective_strength`][osrlib.core.character.Character.effective_strength]. So a character who
        wears gauntlets of ogre power has the modifier for STR 18, which is +3, and a character under the curse of a
        ring of weakness has the modifier for STR 3, which is −3. The combat functions add this modifier for you.
        """
        return self._tables().melee_modifier(self.effective_strength)

    @property
    def open_doors_chance(self) -> int:
        """The chance in 6 of forcing a stuck door open, from STR.

        It comes from [`effective_strength`][osrlib.core.character.Character.effective_strength]. So it's 5 for a
        character who wears gauntlets of ogre power, and 1 for a character under the curse of a ring of weakness.

        Roll 1d6, and the door opens on a roll equal to or less than this number. To roll it, pass
        it to [`detection_check`][osrlib.core.classes.detection_check]. In a session, the engine
        reads it for you when it resolves a [`ForceDoor`][osrlib.crawl.commands.ForceDoor]
        command.
        """
        return self._tables().open_doors_chance(self.effective_strength)

    @property
    def missile_modifier(self) -> int:
        """The DEX modifier added to missile attack rolls, from −3 to +3. It doesn't change damage."""
        return self._tables().missile_modifier(self.scores[AbilityScore.DEX])

    @property
    def initiative_modifier(self) -> int:
        """The DEX modifier to an individual initiative roll, from −2 to +2.

        It applies only when the `individual_initiative` flag of the
        [`Ruleset`][osrlib.core.ruleset.Ruleset] is on. With group initiative, the default, each
        side rolls once, and this modifier doesn't apply.
        """
        return self._tables().initiative_modifier(self.scores[AbilityScore.DEX])

    @property
    def hit_point_modifier(self) -> int:
        """The CON modifier added to each hit die rolled, from −3 to +3.

        [`roll_hit_points`][osrlib.core.character.roll_hit_points] and
        [`level_up`][osrlib.core.classes.level_up] add it to each die, and a die always gains at
        least 1 hit point, however low the CON.
        """
        return self._tables().hit_point_modifier(self.scores[AbilityScore.CON])

    @property
    def magic_save_modifier(self) -> int:
        """The WIS modifier applied to saving throws against magical effects, from −3 to +3."""
        return self._tables().magic_save_modifier(self.scores[AbilityScore.WIS])

    @property
    def npc_reaction_modifier(self) -> int:
        """The CHA modifier to a monster reaction roll when this character talks to the monsters, from −2 to +2.

        Pass it as the `modifier` of [`roll_reaction`][osrlib.core.combat.roll_reaction]. In a
        session, the engine applies the speaker's modifier for you when it resolves a
        [`Parley`][osrlib.crawl.commands.Parley] command.
        """
        return self._tables().npc_reaction_modifier(self.scores[AbilityScore.CHA])

    @property
    def alignment_tongue(self) -> str:
        """The secret language everyone of this alignment speaks, as a language id.

        Every character speaks the tongue of their alignment and no other. The id is
        `alignment_` followed by the alignment's value, so a lawful character speaks
        `"alignment_lawful"`. These ids aren't in the language catalog that
        [`load_languages`][osrlib.data.load_languages] returns. This property builds the id from
        `alignment`, so a change of alignment changes the tongue at once.
        """
        return f"alignment_{self.alignment.value}"

    @property
    def languages(self) -> tuple[str, ...]:
        """Every language the character speaks, as language ids.

        The alignment tongue comes first. The languages the class grants come next, starting with
        `"common"`. The extra languages chosen at creation come last. To find out whether two
        characters can talk to each other, look for an id in both lists. Every id except the
        alignment tongue is a catalog id from [`load_languages`][osrlib.data.load_languages], listed
        in [the language id index](https://mmacy.github.io/osrlib-python/reference/content-ids/languages/).
        """
        return (self.alignment_tongue, *self.definition.languages, *self.extra_languages)

    def _armour_parts(self, *, ascending: bool) -> tuple[int, int]:
        """Return the worn armour's base armour class and the total bonus from shields and items.

        Magic armour adds its enchantment to the base item's printed armour class, except for the
        cursed forms, which set the base outright. A magic shield adds its enchantment on top of
        the +1 an ordinary shield gives. A worn item with an armour class bonus that is always
        active, like a ring of protection, adds to the bonus too.
        """
        from osrlib.core.items import ArmourTemplate, MagicItemInstance, _shield_ac_parts, magic_item_template
        from osrlib.data import load_equipment

        base = 10 if ascending else 9
        worn = self.inventory.worn_armour
        if isinstance(worn, MagicItemInstance):
            template = magic_item_template(worn)
            if template.ac_set is not None and template.ac_set_ascending is not None:
                base = template.ac_set_ascending if ascending else template.ac_set
            elif worn.base_item_id:
                # An empty base reads as none, as every other reader of the base reads it.
                mundane = load_equipment().get(worn.base_item_id)
                if isinstance(mundane, ArmourTemplate) and mundane.ac is not None and mundane.ac_ascending is not None:
                    printed = mundane.ac_ascending if ascending else mundane.ac
                    base = printed + template.ac_bonus if ascending else printed - template.ac_bonus
        elif worn is not None and isinstance(worn.template, ArmourTemplate) and worn.template.ac is not None:
            printed_ascending = worn.template.ac_ascending
            base = printed_ascending if ascending and printed_ascending is not None else worn.template.ac
        # The cursed shield's AC 9 [10] sets the wearer's base outright.
        shield_base, bonus = _shield_ac_parts(self.inventory.shield, ascending=ascending)
        if shield_base is not None:
            base = shield_base
        for ring in self.inventory.rings:
            template = magic_item_template(ring)
            if template.always_active:
                bonus += template.ac_bonus
        return base, bonus

    @property
    def armour_class(self) -> int:
        """The character's descending armour class, where lower is better.

        An unarmoured character is 9. Worn armour sets the base. A shield's bonus, the bonus of a
        worn ring that protects all the time, and the DEX modifier each subtract from it. It's
        computed from the inventory each time you read it, so equipping or removing armour changes
        it at once. If you show ascending armour class, use
        [`armour_class_ascending`][osrlib.core.character.Character.armour_class_ascending].
        """
        dex_modifier = self._tables().ac_modifier(self.scores[AbilityScore.DEX])
        base, bonus = self._armour_parts(ascending=False)
        return base - bonus - dex_modifier

    @property
    def armour_class_ascending(self) -> int:
        """The character's ascending armour class, where higher is better.

        An unarmoured character is 10, and every bonus adds to it. It describes the same defense
        as [`armour_class`][osrlib.core.character.Character.armour_class], so the two always
        agree.
        """
        dex_modifier = self._tables().ac_modifier(self.scores[AbilityScore.DEX])
        base, bonus = self._armour_parts(ascending=True)
        return base + bonus + dex_modifier

    def movement_rate(self, ruleset: Ruleset) -> int:
        """Return how far this character moves in one exploration turn, in feet.

        What sets the rate depends on the `encumbrance` mode of the ruleset. Under `none`, every
        character moves 120 feet. Under `basic`, the rate depends on the worn armour and on the
        [`carrying_treasure`][osrlib.core.character.Character.carrying_treasure] flag. Under
        `detailed`, it depends on the total weight carried. Under `basic` and `detailed`, a
        character carrying more than the maximum load can't move, and the rate is 0.

        A party moves at the rate of its slowest living member. For a party, call
        [`Party.movement_rate`][osrlib.crawl.party.Party.movement_rate] instead of calling this for
        each member.

        Args:
            ruleset: The ruleset in play. What counts depends on its `encumbrance` mode.

        Returns:
            The rate in feet per turn: 120, 90, 60, 30, or 0.

        Examples:
            ```python
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset

            ruleset = Ruleset()
            stream = RngStreams(master_seed=2).get(CHARACTER_CREATION_STREAM)
            character = create_character(
                name="Rurik",
                class_id="fighter",
                alignment=Alignment.LAWFUL,
                ruleset=ruleset,
                stream=stream,
                purchases=[("plate_mail", 1)],
                equip_ids=["plate_mail"],
            ).character
            print(character.movement_rate(ruleset))
            # 60
            ```
        """
        return movement_rate_feet(self.inventory, ruleset, self.carrying_treasure)

    def to_document(self) -> dict[str, object]:
        """Return this character as a JSON-ready document stamped with its schema and engine versions.

        Use it to store one character on its own, like a character a player keeps between games.
        To store a group of characters, use
        [`party_to_document`][osrlib.core.character.party_to_document]. To store a game in
        progress, use [`save_game`][osrlib.persistence.save_game], which includes the characters.
        Load the document with [`from_document`][osrlib.core.character.Character.from_document].
        The version stamp lets a later release of osrlib tell whether it can read the document.

        Returns:
            A dict with the keys `kind`, `schema_version`, `engine_version`, and `payload`.
            `kind` is `"character"`, and `payload` contains the character's fields. Every value is
            a JSON type, so you can pass the result straight to [`json.dump`][json.dump].

        Examples:
            ```python
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, Character, create_character
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset

            stream = RngStreams(master_seed=2).get(CHARACTER_CREATION_STREAM)
            character = create_character(
                name="Rurik",
                class_id="fighter",
                alignment=Alignment.LAWFUL,
                ruleset=Ruleset(),
                stream=stream,
            ).character
            document = character.to_document()
            print(sorted(document))
            # ['engine_version', 'kind', 'payload', 'schema_version']
            print(Character.from_document(document).name)
            # Rurik
            ```
        """
        return stamp_document("character", self.model_dump(mode="json"))

    @classmethod
    def from_document(cls, document: Mapping[str, object]) -> Character:
        """Rebuild a character from a document written by [`to_document`][osrlib.core.character.Character.to_document].

        This method ignores fields in the payload that this release doesn't recognize, so a
        document from a later release that only added fields still loads. It refuses a document
        with a newer schema version than this release supports, because the fields this release
        reads may mean something different in it.

        Args:
            document: The document [`to_document`][osrlib.core.character.Character.to_document]
                returned, or the same document read back from JSON.

        Returns:
            A new character, with every derived value computed from the loaded fields.

        Raises:
            ContentValidationError: If the document isn't a character document, or its payload
                doesn't validate as a character. The document is damaged or isn't one
                `to_document` wrote, so loading it again fails the same way. The message lists the first 20
                problems. It's also raised when a mapping in the payload has a key of more than 200 characters
                with many values under it.
            osrlib.errors.SaveVersionError: If the document's schema version is newer than this
                release supports. Upgrade osrlib to load it.

        Examples:
            Store a character as JSON and load it back:

            ```python
            import json
            from pathlib import Path

            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, Character, create_character
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset

            stream = RngStreams(master_seed=2).get(CHARACTER_CREATION_STREAM)
            rurik = create_character(
                name="Rurik",
                class_id="fighter",
                alignment=Alignment.LAWFUL,
                ruleset=Ruleset(),
                stream=stream,
                purchases=[("sword", 1)],
            ).character
            Path("rurik.json").write_text(json.dumps(rurik.to_document()))

            loaded = Character.from_document(json.loads(Path("rurik.json").read_text()))
            print(loaded.name, loaded.max_hp, loaded.thac0, [item.template.id for item in loaded.inventory.items])
            # Rurik 8 19 ['sword']
            ```
        """
        payload = check_document(document, "character")
        if problem := _costly_keys_problem(payload):
            raise ContentValidationError(f"character document payload failed validation: {problem}")
        try:
            return cls.model_validate(payload)
        except ValueError as error:
            raise ContentValidationError(
                f"character document payload failed validation: {_parse_problems(error)}"
            ) from error


_TESTS_AS: Final = {"shield": "shield_plus_1", "armour": "armour_plus_1", "sword": "sword_plus_1"}
"""The +1 template that every test shows for a cursed shield, suit of armour, or sword."""


def _item_as_tested(instance: AnyInstance) -> AnyInstance:
    """Return an item as every test shows it, for a choice that knows no more than a player does.

    The OSE SRD says "All types of tests indicate that a cursed shield or suit of armour is enchanted with a +1
    bonus. It is only when the armour is used in deadly combat that the curse is revealed." The Swords page says a
    cursed sword's curse takes hold "Once the sword has been used in combat" and gives no test result, so osrlib
    reads a cursed sword the same way, as a sword +1.
    So an unidentified cursed shield, suit, or sword whose curse isn't revealed comes back as a copy of itself made
    from the +1 template in `_TESTS_AS`, keeping its base item. Any other item comes back as it is. The copy is
    only read, so the item never changes.
    """
    if not isinstance(instance, MagicItemInstance) or instance.identified or instance.cursed_revealed:
        return instance
    template = magic_item_template(instance)
    if not template.cursed:
        return instance
    if template.category is MagicItemCategory.SWORD:
        kind = "sword"
    elif template.category is MagicItemCategory.ARMOUR:
        kind = "shield" if (instance.base_item_id or template.base_item_id) == "shield" else "armour"
    else:
        return instance
    return instance.model_copy(update={"template_id": _TESTS_AS[kind]})


def _armour_as_tested(member: Character) -> Character:
    """Return the member as every test shows their armour, for an armour class that knows no more than a player does.

    The OSE SRD says "All types of tests indicate that a cursed shield or suit of armour is enchanted with a +1
    bonus. It is only when the armour is used in deadly combat that the curse is revealed." So in the copy this
    returns, each worn cursed shield or suit that is unidentified and whose curse isn't revealed becomes a copy of
    itself made from the +1 template, `shield_plus_1` or `armour_plus_1`, keeping its base item (see
    `_item_as_tested`). Read
    `armour_class` or `armour_class_ascending` from the copy for the number the item tests as. Everything else the
    member wears counts as usual.

    With nothing to mask, it returns the member itself. The copy is shallow and only read, so the member never
    changes. The player view's armour class and the equipment choice of a generated NPC both read this, and the
    attack rolls and every other rule read the member's real armour class.
    """
    inventory = member.inventory
    masked = {}
    for slot in ("shield", "worn_armour"):
        worn = getattr(inventory, slot)
        if worn is not None and _item_as_tested(worn) is not worn:
            masked[slot] = _item_as_tested(worn)
    if not masked:
        return member
    return member.model_copy(update={"inventory": inventory.model_copy(update=masked)})


def party_to_document(characters: Sequence[Character]) -> dict[str, object]:
    """Return a group of characters as one JSON-ready document, stamped with its schema and engine versions.

    Use it to store a group of characters you create once and use again, like a set of ready-made
    characters a player can pick from. [`replay_game`][osrlib.persistence.replay_game] also
    takes one, as the party the game started with. For that, call this before you pass the
    characters to [`GameSession.new`][osrlib.crawl.session.GameSession.new], which assigns their
    ids.

    This document contains only the characters. Load it with
    [`party_from_document`][osrlib.core.character.party_from_document]. To preserve the party's formation,
    clock, effects, and retainers between adventures, call [`save_party_state`][osrlib.persistence.save_party_state]
    on the party state from [`GameSession.hand_off`][osrlib.crawl.session.GameSession.hand_off].
    Use [`save_game`][osrlib.persistence.save_game] for a game in progress.

    Args:
        characters: The characters to store, in the order you want them back.

    Returns:
        A dict with the keys `kind`, `schema_version`, `engine_version`, and `payload`. `kind`
        is `"party"`, and `payload` contains the characters as a list under `"characters"`. Every
        value is a JSON type.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import (
            CHARACTER_CREATION_STREAM,
            create_character,
            party_from_document,
            party_to_document,
        )
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset

        stream = RngStreams(master_seed=2).get(CHARACTER_CREATION_STREAM)
        roster = [
            create_character(
                name=name,
                class_id="fighter",
                alignment=Alignment.LAWFUL,
                ruleset=Ruleset(),
                stream=stream,
            ).character
            for name in ("Rurik", "Alia")
        ]
        document = party_to_document(roster)
        print([member.name for member in party_from_document(document)])
        # ['Rurik', 'Alia']
        ```
    """
    return stamp_document("party", {"characters": [character.model_dump(mode="json") for character in characters]})


def party_from_document(document: Mapping[str, object]) -> list[Character]:
    """Rebuild the characters in a document written by [`party_to_document`][osrlib.core.character.party_to_document].

    This function validates each character as it loads. If one fails, the whole load fails, so you never get
    part of the group. Pass the list to [`Party`][osrlib.crawl.party.Party] as its `members` to
    play them.

    Args:
        document: The document [`party_to_document`][osrlib.core.character.party_to_document]
            returned, or the same document read back from JSON.

    Returns:
        New characters, in the order they were stored.

    Raises:
        ContentValidationError: If the document isn't a party document, its payload has no
            `"characters"` list, or a character in it doesn't validate. The document is damaged
            or isn't one `party_to_document` wrote, so loading it again fails the same way. The
            message lists the first 20 problems. It's also raised when a mapping in a character has a
            key of more than 200 characters with many values under it.
        osrlib.errors.SaveVersionError: If the document's schema version is newer than this
            release supports. Upgrade osrlib to load it.

    Examples:
        Save a roster to a JSON file and load it back:

        ```python
        import json
        from pathlib import Path

        from osrlib.core.alignment import Alignment
        from osrlib.core.character import (
            CHARACTER_CREATION_STREAM,
            create_character,
            party_from_document,
            party_to_document,
        )
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset

        stream = RngStreams(master_seed=2).get(CHARACTER_CREATION_STREAM)
        roster = [
            create_character(
                name=name,
                class_id="fighter",
                alignment=Alignment.LAWFUL,
                ruleset=Ruleset(),
                stream=stream,
            ).character
            for name in ("Rurik", "Alia")
        ]
        Path("roster.json").write_text(json.dumps(party_to_document(roster)))

        characters = party_from_document(json.loads(Path("roster.json").read_text()))
        print([(member.name, member.max_hp) for member in characters])
        # [('Rurik', 8), ('Alia', 1)]
        ```
    """
    payload = check_document(document, "party")
    characters = payload.get("characters")
    if not isinstance(characters, list):
        raise ContentValidationError("party document payload must carry a 'characters' list")
    loaded: list[Character] = []
    for entry in characters:
        if problem := _costly_keys_problem(entry):
            raise ContentValidationError(f"party document member failed validation: {problem}")
        try:
            loaded.append(Character.model_validate(entry))
        except ValueError as error:
            raise ContentValidationError(
                f"party document member failed validation: {_parse_problems(error)}"
            ) from error
    return loaded


class AbilityScoreRolls(_Model):
    """The six rolled ability scores, with the dice behind each, so you can show them.

    [`roll_ability_scores`][osrlib.core.character.roll_ability_scores] returns one, and
    [`create_character`][osrlib.core.character.create_character] includes one in its result. Pass
    `scores` to [`validate_class_choice`][osrlib.core.character.validate_class_choice], and read
    `sub_par` to find out whether a referee may let the player start again. Frozen.

    Parsing a document raises `pydantic.ValidationError` when `scores`, `rolls`, or `dropped` breaks
    what its field says, so a roll you parse is one that the dice could have thrown.
    """

    model_config = ConfigDict(frozen=True)

    scores: dict[AbilityScore, int]
    """The total of each ability's three counted dice, keyed by [`AbilityScore`][osrlib.core.abilities.AbilityScore].
    All six abilities are present, each from 3 to 18.
    """

    rolls: dict[AbilityScore, tuple[int, int, int]]
    """The three d6 results that count towards each score, keyed the same way, in the order they were thrown.

    All six abilities are present, each die is from 1 to 6, and each score is the sum of its three
    dice. With the `"4d6_drop_lowest"` method, the die dropped from an ability's four is in `dropped`
    instead, and the other three keep their order here.
    """

    dropped: dict[AbilityScore, int] = {}
    """The die that didn't count towards each score, keyed the same way.

    A `"4d6_drop_lowest"` roll has an entry for all six abilities: the lowest of the four dice, or the
    first of them thrown when two or more tie for lowest. A `"3d6"` roll drops nothing, so this is
    empty, and so is a roll that osrlib 2.8.0 or earlier recorded. Read an ability with no entry as one
    with no die dropped. To show all four dice of an ability, show its three `rolls` and this die.
    When it isn't empty, all six abilities are present, and each die is from 1 to the lowest of the
    ability's three `rolls`.
    """

    @field_validator("scores")
    @classmethod
    def _all_six_scores_in_range(cls, value: dict[AbilityScore, int]) -> dict[AbilityScore, int]:
        _check_scores(value)
        return value

    @model_validator(mode="after")
    def _dice_match_scores(self) -> AbilityScoreRolls:
        missing = [ability.value for ability in AbilityScore if ability not in self.rolls]
        if missing:
            raise ValueError(f"rolls must include all six abilities; missing {missing}")
        for ability, dice in self.rolls.items():
            if not all(1 <= die <= 6 for die in dice):
                raise ValueError(f"rolls for {ability} must be d6 results from 1 to 6, got {list(dice)}")
            if sum(dice) != self.scores[ability]:
                raise ValueError(f"rolls for {ability} sum to {sum(dice)}, not to its score of {self.scores[ability]}")
        if not self.dropped:
            return self
        missing = [ability.value for ability in AbilityScore if ability not in self.dropped]
        if missing:
            raise ValueError(f"dropped must include all six abilities or none; missing {missing}")
        for ability, die in self.dropped.items():
            lowest = min(self.rolls[ability])
            if not 1 <= die <= lowest:
                raise ValueError(
                    f"dropped die for {ability} must be from 1 to {lowest}, the lowest die in its rolls, got {die}"
                )
        return self

    @computed_field
    @property
    def sub_par(self) -> bool:
        """Whether `scores` are sub-par, so that a referee may let the player discard the character and start again.

        The SRD's "Sub-Par Characters" rule says: "If you roll a character with very poor ability scores—for example an
        8 or less in every score or an extremely low rating in more than one ability—the referee may allow you to
        discard the character and start again." It's true when every score is 8 or less, or when two or more scores
        are 5 or less, as [`scores_are_sub_par`][osrlib.core.character.scores_are_sub_par] decides.

        The value is computed from `scores` each time you read it, so it's right for a roll that osrlib 2.8.0 or
        earlier recorded too. It's in `model_dump()` and in the JSON, so a client that receives the roll as a document
        can read it there. When you parse a document, a `sub_par` key in it is ignored.

        It answers for the scores as rolled, before the adjustment step, so the `ability_rolls` of a
        [`CharacterCreationResult`][osrlib.core.character.CharacterCreationResult] says whether the character was
        sub-par as rolled, whatever the adjustment changed afterwards. With the `"4d6_drop_lowest"` method, it's
        decided by the three dice that count. osrlib only reports it. Whether the referee allows the discard is your
        game's choice, so [`Ruleset`][osrlib.core.ruleset.Ruleset] has no flag for it, and
        [`create_character`][osrlib.core.character.create_character] never refuses or rerolls sub-par scores.
        """
        return scores_are_sub_par(self.scores)


class HitPointRoll(_Model):
    """A first-level hit point roll: every die thrown, and the hit points the character starts with.

    [`roll_hit_points`][osrlib.core.character.roll_hit_points] returns one, and
    [`create_character`][osrlib.core.character.create_character] includes one in its result. Use
    `hit_points` as the new character's `max_hp` and `current_hp`. Frozen.
    """

    model_config = ConfigDict(frozen=True)

    rolls: tuple[int, ...]
    """Every die result, before the CON modifier, in the order thrown.

    With the `hp_reroll_at_first_level` option of [`Ruleset`][osrlib.core.ruleset.Ruleset] on, the 1s and 2s that were
    thrown again are here too, and the last entry is the die that counts. Otherwise there's one entry. The
    `max_hp_at_first_level` option doesn't change what's thrown, so with both options on, the 1s and 2s set aside and
    the last die are all here, and `maximized` says the hit points come from the die's size instead.
    """

    hit_points: int = Field(ge=1)
    """The hit points the character starts with, and at least 1.

    They're the last die plus the CON modifier, or with `maximized` true, the hit die's size plus the CON modifier.
    """

    maximized: bool = False
    """Whether the hit die counted as its maximum, because `max_hp_at_first_level` was on in the ruleset.

    When it's true, `hit_points` is the die's size plus the CON modifier, whatever the last entry of `rolls` shows, so
    a client can say why. It's false for a roll that osrlib 2.8.0 or earlier recorded.
    """


class CharacterCreationResult(_Model):
    """What [`create_character`][osrlib.core.character.create_character] returns: the character, and the dice behind it.

    Use `character`, and show the rolls if you want a player to see how the character came out.
    Frozen.
    """

    model_config = ConfigDict(frozen=True)

    character: Character
    """The new [`Character`][osrlib.core.character.Character], at first level, with its purchases in its inventory and
    its equipment worn or wielded.
    """

    ability_rolls: AbilityScoreRolls
    """The ability scores as rolled, before any adjustment. Compare them with `character.scores` to show what the
    adjustment changed.
    """

    hit_point_roll: HitPointRoll
    """The first-level hit point roll, with every die thrown."""

    gold_roll: RollResult
    """The 3d6 × 10 roll for starting money. Its `total` is the gold pieces the character had before paying for the
    purchases.
    """


def roll_ability_scores(stream: RngStream, *, method: Literal["3d6", "4d6_drop_lowest"] = "3d6") -> AbilityScoreRolls:
    """Roll the six ability scores, in the SRD's order: STR, INT, WIS, DEX, CON, CHA.

    This is the first step of creating a character one step at a time. Show the result to the
    player, then pass the scores to
    [`validate_class_choice`][osrlib.core.character.validate_class_choice] to find out which
    classes they qualify for. If the player wants to trade points between abilities after choosing
    a class, get the limits on the trade with
    [`adjustment_limits`][osrlib.core.abilities.adjustment_limits], check the trade with
    [`validate_adjustment`][osrlib.core.abilities.validate_adjustment], and apply it with
    [`apply_adjustment`][osrlib.core.abilities.apply_adjustment].

    Call [`create_character`][osrlib.core.character.create_character] instead when the choices are
    already known and you want only the finished character. It passes the `ability_score_method` of
    its ruleset as `method`.

    With `"3d6"`, the SRD's method, each ability throws three d6 and the score is their sum. With
    `"4d6_drop_lowest"`, a house rule that the SRD doesn't print, each ability throws four d6 and the
    lowest one doesn't count. When two or more of the four tie for lowest, the first of them thrown is
    the one dropped. The result's `rolls` keeps the three dice that count, in the order thrown, and
    `dropped` has the one that doesn't.

    The same stream at the same position and the same method always give the same six scores.

    Args:
        stream: The stream to draw from, usually `streams.get(CHARACTER_CREATION_STREAM)`. It
            advances by 18 dice with `"3d6"` and by 24 with `"4d6_drop_lowest"`, all of them for
            STR before any for INT, and so on.
        method: How to roll each score: `"3d6"` or `"4d6_drop_lowest"`. Store it beside a seed if
            you roll the same scores again later, because the two methods give different scores from
            the same stream.

    Returns:
        The six scores, the three dice that count towards each, and any die dropped.

    Raises:
        ValueError: If `method` is neither `"3d6"` nor `"4d6_drop_lowest"`. The function checks it
            before the first draw, so the stream doesn't advance.
            Also if `stream` isn't an `RngStream`.

    Examples:
        ```python
        from osrlib.core.character import CHARACTER_CREATION_STREAM, roll_ability_scores
        from osrlib.core.rng import RngStreams

        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        rolled = roll_ability_scores(stream)
        print({ability.value: score for ability, score in rolled.scores.items()})
        # {'str': 14, 'int': 6, 'wis': 9, 'dex': 10, 'con': 11, 'cha': 11}
        ```
    """
    _require_collaborators(stream=stream)
    if method not in ("3d6", "4d6_drop_lowest"):
        raise ValueError(f"unknown ability score method {method!r}: use '3d6' or '4d6_drop_lowest'")
    scores: dict[AbilityScore, int] = {}
    rolls: dict[AbilityScore, tuple[int, int, int]] = {}
    dropped: dict[AbilityScore, int] = {}
    for ability in ABILITY_ROLL_ORDER:
        if method == "3d6":
            thrown = list(roll("3d6", stream).rolls)
        else:
            thrown = list(roll("4d6", stream).rolls)
            # `index` finds the first of the lowest dice thrown, so a tie drops the earliest one.
            dropped[ability] = thrown.pop(thrown.index(min(thrown)))
        scores[ability] = sum(thrown)
        rolls[ability] = (thrown[0], thrown[1], thrown[2])
    return AbilityScoreRolls(scores=scores, rolls=rolls, dropped=dropped)


def scores_are_sub_par(scores: Mapping[AbilityScore, int]) -> bool:
    """Say whether a set of ability scores as rolled is sub-par, so that a referee may let the player start again.

    The SRD's "Sub-Par Characters" rule says: "If you roll a character with very poor ability scores—for example an
    8 or less in every score or an extremely low rating in more than one ability—the referee may allow you to
    discard the character and start again." osrlib reads it as two tests, and the scores are sub-par when either
    one holds:

    - Every score is 8 or less, the SRD's own example.
    - Two or more scores are 5 or less. The SRD leaves "an extremely low rating" to the referee, so osrlib fixes it
      at 5 or less. Every ability's table in the SRD has a row boundary between 6 and 5: at 5 or less, STR's melee
      adjustment, WIS's and CON's, and DEX's armour class and missile adjustments are -2 or worse, INT leaves the
      character illiterate, CHA allows fewer retainers with lower loyalty, and a prime requisite costs 20% of the
      experience instead of 10%.

    Pass the scores as rolled, before any adjustment, which are the `scores` of the
    [`AbilityScoreRolls`][osrlib.core.character.AbilityScoreRolls] that
    [`roll_ability_scores`][osrlib.core.character.roll_ability_scores] returns. That roll's
    [`sub_par`][osrlib.core.character.AbilityScoreRolls.sub_par] gives the same answer, so you need this function
    only for scores you have on their own.

    osrlib only reports the fact. Whether the referee allows the discard is your game's choice, so
    [`Ruleset`][osrlib.core.ruleset.Ruleset] has no flag for it, and
    [`create_character`][osrlib.core.character.create_character] never refuses or rerolls sub-par scores. To start
    again, roll new scores from the same stream, and the new roll continues where the last one stopped.

    The function draws nothing and doesn't change `scores`.

    Args:
        scores: The six scores, keyed by [`AbilityScore`][osrlib.core.abilities.AbilityScore], each from 3 to 18.

    Returns:
        `True` when every score is 8 or less, or two or more are 5 or less, and `False` otherwise.

    Raises:
        ValueError: If `scores` is missing one of the six abilities, or has a score below 3 or above 18.

    Examples:
        ```python
        from osrlib.core.abilities import AbilityScore
        from osrlib.core.character import scores_are_sub_par

        scores = dict.fromkeys(AbilityScore, 12)
        scores[AbilityScore.STR] = 4
        print(scores_are_sub_par(scores))
        # False
        scores[AbilityScore.CHA] = 5
        print(scores_are_sub_par(scores))
        # True
        print(scores_are_sub_par(dict.fromkeys(AbilityScore, 8)))
        # True
        ```
    """
    _check_scores(dict(scores))
    values = [scores[ability] for ability in AbilityScore]
    return all(value <= 8 for value in values) or sum(value <= 5 for value in values) >= 2


def validate_class_choice(scores: dict[AbilityScore, int], definition: ClassDefinition) -> list[Rejection]:
    """Check whether a set of rolled scores meets a class's minimum ability scores.

    Call it after [`roll_ability_scores`][osrlib.core.character.roll_ability_scores] and before the
    ability adjustment. That's the order the SRD sets: a player picks a class they qualify for, then
    trades points. To build the list of classes to offer, call it for each class in
    [`load_classes`][osrlib.data.load_classes]`().classes` and keep the ones with no rejections.

    It returns rejections rather than raising, so you can show a player why a class is closed to
    them. Each rejection's `params` include the ability, the minimum the class requires, and the
    score that fell short. Among the built-in classes, only the demi-humans have requirements: the
    dwarf and the halfling require CON 9, the elf requires INT 9, and the halfling also requires
    DEX 9.

    For the built-in classes, checking before the adjustment is enough. The adjustment can lower
    only STR, INT, and WIS, never below 9, and no built-in requirement is above 9. If you write a
    class with a minimum above 9 in STR, INT, or WIS, check the scores again after the adjustment.

    Args:
        scores: The rolled scores, before any adjustment, with all six abilities present.
        definition: The class the player chose, from
            [`load_classes`][osrlib.data.load_classes]`().get(class_id)`.

    Returns:
        One [`Rejection`][osrlib.core.validation.Rejection] for each unmet requirement, or an
        empty list when the scores qualify for the class.

    Examples:
        ```python
        from osrlib.core.abilities import AbilityScore
        from osrlib.core.character import validate_class_choice
        from osrlib.data import load_classes

        scores = dict.fromkeys(AbilityScore, 12)
        scores[AbilityScore.CON] = 7
        rejections = validate_class_choice(scores, load_classes().get("dwarf"))
        print([(rejection.code, rejection.params) for rejection in rejections])
        # [('creation.class.requirements_not_met', {'class': 'dwarf', 'ability': 'con', 'minimum': 9, 'score': 7})]
        print(validate_class_choice(scores, load_classes().get("fighter")))
        # []
        ```
    """
    rejections: list[Rejection] = []
    for ability, minimum in definition.requirements.items():
        if scores[ability] < minimum:
            rejections.append(
                Rejection(
                    code="creation.class.requirements_not_met",
                    params={"class": definition.id, "ability": ability, "minimum": minimum, "score": scores[ability]},
                )
            )
    return rejections


def roll_hit_points(
    definition: ClassDefinition, con_modifier: int, ruleset: Ruleset, stream: RngStream
) -> HitPointRoll:
    """Roll a new character's hit points: the class's hit die plus the CON modifier, and at least 1.

    Call it after the class is chosen and the scores are adjusted, so the CON modifier you pass is
    the final one. Get the modifier from
    [`load_ability_tables`][osrlib.data.load_ability_tables]`().hit_point_modifier(score)`. Use the
    result's `hit_points` as the new character's `max_hp` and `current_hp`.

    This function is for a character's first level only, and it's the only one that applies the
    `hp_reroll_at_first_level` option. For the hit points a character gains at later levels, use
    [`level_up`][osrlib.core.classes.level_up]. The first level is level 1 for every adventuring class,
    and level 0 for the normal human, whose hit die is the d4 the SRD rolls for ½ Hit Die.
    [`choose_class`][osrlib.core.character.choose_class] calls it too, for the level 1 that a normal
    human takes in their new class.

    With `hp_reroll_at_first_level` on in the ruleset, this function throws a die that shows 1 or 2
    again until it shows 3 or more. The test is on the die before the CON modifier, and the result
    includes every throw.

    With `max_hp_at_first_level` on, a house rule that the SRD doesn't print, the hit points are the
    die's size plus the CON modifier, and at least 1, and the result's `maximized` is true. The
    function still throws exactly the dice it throws with the option off, so the stream ends in the
    same place, and `hp_reroll_at_first_level` changes only what `rolls` lists, never the hit points.

    Args:
        definition: The character's class. The progression row of its lowest level gives the hit die.
        con_modifier: The CON hit point modifier for the final scores. It may be negative, and the
            hit points are at least 1 either way.
        ruleset: The ruleset in play, read for the `hp_reroll_at_first_level` and
            `max_hp_at_first_level` options.
        stream: The stream to draw from, usually `streams.get(CHARACTER_CREATION_STREAM)`.

    Returns:
        Every die thrown, and the hit points the character starts with.

    Raises:
        ValueError: If `con_modifier` isn't an integer. The stream doesn't advance.
            Also if `ruleset` isn't a `Ruleset` or `stream` isn't an `RngStream`.

    Examples:
        ```python
        from osrlib.core.character import CHARACTER_CREATION_STREAM, roll_hit_points
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.data import load_classes

        fighter = load_classes().get("fighter")
        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        print(roll_hit_points(fighter, 0, Ruleset(), stream))
        # rolls=(2,) hit_points=2 maximized=False

        rerolling = Ruleset(hp_reroll_at_first_level=True)
        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        print(roll_hit_points(fighter, 0, rerolling, stream))
        # rolls=(2, 8) hit_points=8 maximized=False
        ```
    """
    _require_collaborators(ruleset=ruleset, stream=stream)
    _require_int("con_modifier", con_modifier)
    die = definition.row(definition.min_level).hit_dice.die
    rolls = [stream.randbelow(die) + 1]
    if ruleset.hp_reroll_at_first_level:
        while rolls[-1] <= 2:
            rolls.append(stream.randbelow(die) + 1)
    # The maximum replaces only the counted value, after every die has been thrown, so the draws are
    # the same with the option on or off.
    counted = die if ruleset.max_hp_at_first_level else rolls[-1]
    return HitPointRoll(
        rolls=tuple(rolls),
        hit_points=max(1, counted + con_modifier),
        maximized=ruleset.max_hp_at_first_level,
    )


def validate_extra_languages(definition: ClassDefinition, int_score: int, choices: Sequence[str]) -> list[Rejection]:
    """Check the extra languages a character with a high INT chooses.

    Every character speaks their alignment tongue and the languages their class grants. An INT of
    13 or more allows one to three extra languages, and an INT of 12 or less allows none. To find
    out how many a player may choose, call
    [`load_ability_tables`][osrlib.data.load_ability_tables]`().additional_languages(int_score)`.
    Offer the languages whose `choosable` is True in
    [`load_languages`][osrlib.data.load_languages], check the choices here, then store them in
    [`extra_languages`][osrlib.core.character.Character.extra_languages].

    This function rejects a choice when it isn't a choosable language, when it repeats another choice, or when
    the class already grants it. Each of these rejections includes the language, so you can show
    the player which choice to change. If the player chooses more languages than the INT allows,
    you get one rejection for the whole list, with the number allowed and the number chosen.

    Args:
        definition: The chosen class. The languages it grants can't be chosen again as extras.
        int_score: The final INT score, after any adjustment.
        choices: The chosen language ids, from [`load_languages`][osrlib.data.load_languages] and
            listed in [the language id index](https://mmacy.github.io/osrlib-python/reference/content-ids/languages/).

    Returns:
        One [`Rejection`][osrlib.core.validation.Rejection] for each problem, or an empty list
        when every choice is allowed.

    Examples:
        ```python
        from osrlib.core.character import validate_extra_languages
        from osrlib.data import load_ability_tables, load_classes

        fighter = load_classes().get("fighter")
        print(load_ability_tables().additional_languages(13))
        # 1
        print(validate_extra_languages(fighter, 13, ["elvish"]))
        # []
        rejections = validate_extra_languages(fighter, 9, ["elvish"])
        print([(rejection.code, rejection.params) for rejection in rejections])
        # [('creation.languages.too_many', {'allowed': 0, 'chosen': 1})]
        ```
    """
    rejections: list[Rejection] = []
    allowed = load_ability_tables().additional_languages(int_score)
    if len(choices) > allowed:
        rejections.append(
            Rejection(code="creation.languages.too_many", params={"allowed": allowed, "chosen": len(choices)})
        )
    return rejections + _language_choice_rejections(definition, choices)


def _language_choice_rejections(definition: ClassDefinition, choices: Sequence[str]) -> list[Rejection]:
    """Return the rejections of `validate_extra_languages` that don't depend on the INT score."""
    rejections: list[Rejection] = []
    catalog = load_languages()
    choosable = {language.id for language in catalog.languages if language.choosable}
    seen: set[str] = set()
    for choice in choices:
        if choice in seen:
            rejections.append(Rejection(code="creation.languages.duplicate_choice", params={"language": choice}))
            continue
        seen.add(choice)
        if choice not in choosable:
            rejections.append(Rejection(code="creation.languages.not_available", params={"language": choice}))
        elif choice in definition.languages:
            rejections.append(Rejection(code="creation.languages.duplicates_native", params={"language": choice}))
    return rejections


def validate_starting_spells(
    definition: ClassDefinition, catalog: SpellCatalog, spell_ids: Sequence[str]
) -> list[Rejection]:
    """Check the spells chosen for an arcane caster's starting spell book.

    An arcane caster, which among the built-in classes means the magic-user and the elf, starts with
    as many spells in their book as they can memorize. At first level that's exactly one
    first-level spell. To offer the player the first-level spells on their class's list, pass the
    `spell_list` from [`caster_profile`][osrlib.core.spells.caster_profile] and the level 1 to
    [`SpellCatalog.by_list`][osrlib.core.spells.SpellCatalog.by_list]. Check the choice here, then
    write it with [`choose_starting_spells`][osrlib.core.character.choose_starting_spells]. Whether the
    player or the referee chooses is up to you. This function only checks the choice.

    This function rejects a choice when the spell id is unknown, when it repeats, when the spell is on another
    class's list, or when the number of spells at any spell level doesn't match the book's size at
    that level. It rejects too few as well as too many, because the SRD gives a starting book a
    fixed size. A cleric has no spell book, because clerics receive their spells from a deity, so
    it rejects any choice for a cleric or for a class that casts no spells.

    Args:
        definition: The character's class.
        catalog: The spell catalog from [`load_spells`][osrlib.data.load_spells].
        spell_ids: The chosen spell ids, from `catalog` and listed in [the spell id
            index](https://mmacy.github.io/osrlib-python/reference/content-ids/spells/).

    Returns:
        One [`Rejection`][osrlib.core.validation.Rejection] for each problem, or an empty list
        when the book is legal. A class with no spell book and no spells chosen gives an empty
        list.

    Examples:
        ```python
        from osrlib.core.character import validate_starting_spells
        from osrlib.data import load_classes, load_spells

        catalog = load_spells()
        magic_user = load_classes().get("magic_user")
        print(validate_starting_spells(magic_user, catalog, ["sleep"]))
        # []
        rejections = validate_starting_spells(magic_user, catalog, ["sleep", "magic_missile"])
        print([(rejection.code, rejection.params) for rejection in rejections])
        # [('magic.book.capacity_mismatch', {'spell_level': 1, 'capacity': 1, 'chosen': 2})]
        cleric = load_classes().get("cleric")
        print([rejection.code for rejection in validate_starting_spells(cleric, catalog, ["cure_light_wounds"])])
        # ['magic.book.not_arcane']
        ```
    """
    profile = caster_profile(definition)
    if profile is None or profile.kind != "arcane":
        if spell_ids:
            return [Rejection(code="magic.book.not_arcane", params={"class": definition.id})]
        return []
    rejections: list[Rejection] = []
    counts: dict[int, int] = {}
    seen: set[str] = set()
    for spell_id in spell_ids:
        if spell_id in seen:
            rejections.append(Rejection(code="magic.book.duplicate", params={"spell": spell_id}))
            continue
        seen.add(spell_id)
        try:
            template = catalog.get(spell_id)
        except ValueError:
            rejections.append(Rejection(code="magic.book.unknown_spell", params={"spell": spell_id}))
            continue
        if template.spell_list != profile.spell_list:
            rejections.append(
                Rejection(code="magic.book.wrong_list", params={"spell": spell_id, "list": template.spell_list})
            )
            continue
        counts[template.level] = counts.get(template.level, 0) + 1
    slots = definition.row(1).spell_slots
    for spell_level in range(1, max((*counts, len(slots)), default=0) + 1):
        allowed = slots[spell_level - 1] if spell_level <= len(slots) else 0
        chosen = counts.get(spell_level, 0)
        if chosen != allowed:
            rejections.append(
                Rejection(
                    code="magic.book.capacity_mismatch",
                    params={"spell_level": spell_level, "capacity": allowed, "chosen": chosen},
                )
            )
    return rejections


def choose_starting_spells(
    character: Character, definition: ClassDefinition, catalog: SpellCatalog, spell_ids: Sequence[str]
) -> list[Rejection]:
    """Write an arcane caster's starting spell book onto the character.

    Use it when you create a character step by step and the player has chosen their first spell.
    It refuses a character whose book already has spells in it, checks the choice with
    [`validate_starting_spells`][osrlib.core.character.validate_starting_spells], and then stores
    the ids in [`spell_book`][osrlib.core.character.Character.spell_book]. When it refuses
    anything, it writes nothing. [`create_character`][osrlib.core.character.create_character]
    writes the book for you when you pass `starting_spell_ids`.

    A spell in the book can't be cast yet. To prepare spells for casting, call
    [`memorize_spells`][osrlib.core.spells.memorize_spells]. An arcane caster memorizes spells
    only from the book.

    Args:
        character: The character to write to. Changed in place when the choice is legal.
        definition: The character's class. Its `id` must match the character's `class_id`.
        catalog: The spell catalog from [`load_spells`][osrlib.data.load_spells].
        spell_ids: The chosen spell ids, from `catalog` and listed in [the spell id
            index](https://mmacy.github.io/osrlib-python/reference/content-ids/spells/).

    Returns:
        One [`Rejection`][osrlib.core.validation.Rejection] for each problem, or an empty list
        when the book was written.

    Raises:
        ValueError: If `definition` isn't the character's class. Nothing changes.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import (
            CHARACTER_CREATION_STREAM,
            choose_starting_spells,
            create_character,
        )
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.data import load_classes, load_spells

        magic_user = load_classes().get("magic_user")
        stream = RngStreams(master_seed=3).get(CHARACTER_CREATION_STREAM)
        character = create_character(
            name="Miri",
            class_id="magic_user",
            alignment=Alignment.NEUTRAL,
            ruleset=Ruleset(),
            stream=stream,
            starting_spell_ids=["sleep"],
        ).character
        rejections = choose_starting_spells(character, magic_user, load_spells(), ["magic_missile"])
        print([rejection.code for rejection in rejections])
        # ['magic.book.already_chosen']
        print(character.spell_book)
        # ('sleep',)
        ```
    """
    _check_definition(character, definition)
    if character.spell_book:
        return [Rejection(code="magic.book.already_chosen", params={"character": character.name})]
    rejections = validate_starting_spells(definition, catalog, spell_ids)
    if rejections:
        return rejections
    character.spell_book = tuple(spell_ids)
    return []


def roll_starting_gold(stream: RngStream) -> RollResult:
    """Roll a new character's starting money: 3d6 × 10 gold pieces.

    This is the last roll of creation. Put the total in the character's purse,
    `character.inventory.purse.gp`. Then buy equipment with it: check each purchase with
    [`validate_purchase`][osrlib.core.items.validate_purchase] and make it with
    [`purchase`][osrlib.core.items.purchase].
    [`create_character`][osrlib.core.character.create_character] does all of this for you when you
    pass `purchases`.

    Args:
        stream: The stream to draw from, usually `streams.get(CHARACTER_CREATION_STREAM)`. It
            advances by three dice.

    Returns:
        The roll. Its `total` is the starting money in gold pieces, from 30 to 180.

    Raises:
        ValueError: If `stream` isn't an `RngStream`. The call draws nothing.

    Examples:
        ```python
        from osrlib.core.character import CHARACTER_CREATION_STREAM, roll_starting_gold
        from osrlib.core.rng import RngStreams

        stream = RngStreams(master_seed=11).get(CHARACTER_CREATION_STREAM)
        rolled = roll_starting_gold(stream)
        print(rolled.rolls, rolled.total)
        # (3, 1, 3) 70
        ```
    """
    _require_collaborators(stream=stream)
    return roll("3d6×10", stream)


def create_character(
    *,
    name: str,
    class_id: str,
    alignment: Alignment,
    ruleset: Ruleset,
    stream: RngStream,
    custom_class: ClassDefinition | None = None,
    adjustment: AbilityAdjustment | None = None,
    starting_spell_ids: Sequence[str] = (),
    spell_catalog: SpellCatalog | None = None,
    extra_languages: Sequence[str] = (),
    purchases: Sequence[tuple[str, int]] = (),
    equip_ids: Sequence[str] = (),
    ability_rolls: AbilityScoreRolls | None = None,
) -> CharacterCreationResult:
    """Create a first-level character in one call, with every choice passed in, or a normal human at level 0.

    Start here to make characters. Pass a name, a class id, an alignment, a ruleset, and a seeded
    stream, and it rolls the whole character: ability scores, hit points, and starting gold. It
    also makes the choices you pass: a trade of ability points, the first spell, extra languages,
    and the gear to buy and equip. Put the characters you create into a
    [`Party`][osrlib.crawl.party.Party], and pass the party to
    [`GameSession.new`][osrlib.crawl.session.GameSession.new] to start a game.

    To get a stream, make an [`RngStreams`][osrlib.core.rng.RngStreams] set from a seed and ask it
    for the creation stream: `RngStreams(master_seed=2).get(CHARACTER_CREATION_STREAM)`. The same
    seed and the same arguments always create the same character. To roll a whole party from one
    seed, pass the same stream to each call, and each call continues where the last one stopped.

    To let a player see their scores before they choose a class, call
    [`roll_ability_scores`][osrlib.core.character.roll_ability_scores] first and pass its result as
    `ability_rolls`. The call then rolls no scores, and the hit points come first.

    With the class id `"normal_human"`, the character is a normal human at level 0, a person with no
    adventuring class, such as a porter. They have no prime requisite, so an `adjustment` can raise
    nothing and is refused. They take an adventuring class with
    [`choose_class`][osrlib.core.character.choose_class] once they have experience.

    You make every choice before the call, which suits a script or a ready-made character. When a
    player chooses as they go, call the step-by-step functions in this module instead. Those return
    [`Rejection`][osrlib.core.validation.Rejection] records you can show the player. This function
    raises `ValueError` on the first illegal choice and reports nothing more.

    Before the first roll, it checks every choice that doesn't depend on a rolled score: the name,
    the class, the spell book, the rules of the ability trade that read no score, the extra
    languages, and the purchases and the items to equip, all but their price. When one of these
    choices is illegal, the call raises and the stream stays where it was.

    Then the steps run in the SRD's order: roll the six scores, check them against the class's
    requirements, apply the ability adjustment, roll hit points, check how many extra languages the
    INT allows, roll starting gold, then buy and equip. The stream advances in that order, so the
    scores are always rolled first and the gold last. The checks take no draws. When you pass
    `ability_rolls`, every check that needs a score also runs before the first roll. Otherwise, the checks in these
    steps need a rolled score or the rolled gold, so they raise after the stream has advanced:
    scores that miss the class's requirements, a trade that would take a score below 9 or above 18,
    more languages than the INT allows, and purchases the gold can't cover. Call again with the
    same stream to roll new scores, or choose another class.

    Args:
        name: The character's name.
        class_id: The class to play, like `"fighter"`, from
            [`load_classes`][osrlib.data.load_classes] and listed in [the class id
            index](https://mmacy.github.io/osrlib-python/reference/content-ids/classes/). For a class
            you wrote, it's the `id` of `custom_class`.
        alignment: Lawful, neutral, or chaotic.
        ruleset: The ruleset in play. Its `ability_score_method` sets how the scores are rolled.
            When its `hp_reroll_at_first_level` flag is on, a hit die showing 1 or 2 is thrown
            again. When its `max_hp_at_first_level` flag is on, the hit die counts as its maximum,
            and the dice thrown, and so the gold roll after them, stay the same.
        stream: The stream for the creation draws, usually
            `streams.get(`[`CHARACTER_CREATION_STREAM`][osrlib.core.character.CHARACTER_CREATION_STREAM]`)`.
        custom_class: The definition of a class you wrote, or `None` to play a class osrlib
            includes. Its `id` must be `class_id`, and it can't be the id of a built-in class. The
            new character's [`custom_class`][osrlib.core.character.Character.custom_class] is set to it.
        adjustment: A trade of ability points, as an
            [`AbilityAdjustment`][osrlib.core.abilities.AbilityAdjustment]. It lowers one or more
            of STR, INT, and WIS to raise a prime requisite, which earns the character a larger
            experience bonus. With `None`, the scores stay as rolled.
        starting_spell_ids: The spells in an arcane caster's starting spell book, by their ids in
            `spell_catalog`. [The spell id index](https://mmacy.github.io/osrlib-python/reference/content-ids/spells/)
            lists the built-in ids. The magic-user and the elf must have exactly one first-level spell here. Leave
            it empty for every other class.
        spell_catalog: The spells a new caster can start with, or `None` for the built-in catalog from
            [`load_spells`][osrlib.data.load_spells]. To start a caster with a spell you wrote, pass a catalog that
            has it, like `SpellCatalog(spells=(*load_spells().spells, *adventure.spells))` for the spells an
            [`Adventure`][osrlib.crawl.adventure.Adventure] bundles. The function looks up only
            `starting_spell_ids` in it.
        extra_languages: The extra languages a high INT allows, from
            [`load_languages`][osrlib.data.load_languages] and listed in
            [the language id index](https://mmacy.github.io/osrlib-python/reference/content-ids/languages/). An INT of
            12 or less allows none.
        purchases: What to buy with the starting gold, as `(item_id, lots)` pairs, bought in the
            order given. `item_id` comes from [`load_equipment`][osrlib.data.load_equipment] and is
            listed in [the equipment id index](https://mmacy.github.io/osrlib-python/reference/content-ids/equipment/).
            A lot is the unit an item is sold in. Weapons and armour sell one at a time, so `lots` is how many. Gear and
            ammunition sell in fixed bundles, so one lot of torches is six torches.
        equip_ids: The ids of bought items to wear or wield, equipped in the order given. Each one
            must be in `purchases`, and the class's armour and weapon rules must allow it.
        ability_rolls: The scores a player has already rolled, from
            [`roll_ability_scores`][osrlib.core.character.roll_ability_scores], or `None` to roll them here. With
            them, the ruleset's `ability_score_method` has no effect on this call, so pass it to
            `roll_ability_scores` as `method`.

    Returns:
        The new character, and the dice rolled to create it.

    Raises:
        ValueError: On the first illegal choice. Illegal choices are a name that isn't a string
            or is empty, an alignment that isn't an `Alignment` or the value of one, a
            `starting_spell_ids`, `extra_languages`, `purchases`, or `equip_ids` that isn't a
            sequence of the entries described under Args, an unknown
            class, spell, language, or item id, a `custom_class` whose id isn't `class_id` or is
            the id of a built-in class, scores that miss the class's requirements, an
            adjustment the rules forbid, and a spell book of the wrong size. So are more
            languages than the INT allows, a purchase of fewer than one lot, a purchase the
            starting gold can't cover, an item in `equip_ids` that wasn't bought, and an item the
            class can't equip. The message includes the choice that failed. A choice that doesn't
            depend on a rolled score raises before the first draw, so the stream doesn't advance.
            To find out every choice that fails and why, call the step-by-step functions instead.
            Also if `ruleset` isn't a `Ruleset`, `stream` isn't an `RngStream`,
            `spell_catalog` is neither `None` nor a `SpellCatalog`, or `ability_rolls` is neither `None` nor an
            `AbilityScoreRolls`.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.party import Party

        streams = RngStreams(master_seed=2)
        stream = streams.get(CHARACTER_CREATION_STREAM)
        result = create_character(
            name="Rurik",
            class_id="fighter",
            alignment=Alignment.LAWFUL,
            ruleset=Ruleset(),
            stream=stream,
            purchases=[("sword", 1), ("leather", 1)],
            equip_ids=["sword", "leather"],
        )
        character = result.character
        print(character.name, character.level, character.max_hp, character.armour_class)
        # Rurik 1 8 6
        print(character.inventory.worn_armour.template.id, character.inventory.purse.gp)
        # leather 30
        print(result.gold_roll.total, result.hit_point_roll.rolls)
        # 60 (7,)

        party = Party(members=[character])
        print(party.movement_rate(Ruleset()))
        # 90
        ```
    """
    _require_collaborators(optional=("spell_catalog",), ruleset=ruleset, stream=stream, spell_catalog=spell_catalog)
    if not isinstance(name, str):
        raise ValueError(f"a character's name must be a string, got {name!r}")
    if not name:
        raise ValueError("a character's name must not be empty")
    alignment = _require_enum("alignment", alignment, Alignment)
    if ability_rolls is not None and not isinstance(ability_rolls, AbilityScoreRolls):
        raise ValueError(f"ability_rolls must be an AbilityScoreRolls or None, got {ability_rolls!r}")
    _require_sequence("starting_spell_ids", starting_spell_ids, str)
    _require_sequence("extra_languages", extra_languages, str)
    _require_purchases(purchases)
    _require_sequence("equip_ids", equip_ids, str)
    definition = _class_definition(class_id, custom_class)
    catalog = load_spells() if spell_catalog is None else spell_catalog
    spell_rejections = validate_starting_spells(definition, catalog, starting_spell_ids)
    if spell_rejections:
        raise ValueError(f"illegal starting spells: {[rejection.code for rejection in spell_rejections]}")
    if adjustment is not None:
        trade_rejections = _adjustment_rejections(
            adjustment, definition.prime_requisites, definition.may_not_lower, None
        )
        if trade_rejections:
            raise ValueError(f"illegal ability adjustment: {[rejection.code for rejection in trade_rejections]}")
    language_rejections = _language_choice_rejections(definition, extra_languages)
    if language_rejections:
        raise ValueError(f"illegal language choices: {[rejection.code for rejection in language_rejections]}")
    equipment = load_equipment()
    bought = [(equipment.get(item_id), lots) for item_id, lots in purchases]
    # Buy and equip once with a purse that covers every purchase, so each fault but the price raises
    # before the first roll. A purchase of fewer than one lot adds nothing to the purse, and
    # `validate_purchase` refuses it.
    covered = sum(template.cost_gp * lots for template, lots in bought if lots > 0)
    _outfit(Inventory(purse=CoinPurse(gp=covered)), definition, bought, equip_ids)
    scores_given = ability_rolls is not None
    if ability_rolls is None:
        ability_rolls = roll_ability_scores(stream, method=ruleset.ability_score_method)
    choice_rejections = validate_class_choice(ability_rolls.scores, definition)
    if choice_rejections:
        raise ValueError(f"illegal class choice: {[rejection.code for rejection in choice_rejections]}")
    scores = dict(ability_rolls.scores)
    if adjustment is not None:
        scores = apply_adjustment(scores, adjustment, definition.prime_requisites, definition.may_not_lower)
    language_rejections = validate_extra_languages(definition, scores[AbilityScore.INT], extra_languages)
    con_modifier = load_ability_tables().hit_point_modifier(scores[AbilityScore.CON])
    # When the scores were rolled here, a refusal for the languages comes after the hit die, so that a stream
    # which had one goes on to the rolls it has always given.
    if scores_given and language_rejections:
        raise ValueError(f"illegal language choices: {[rejection.code for rejection in language_rejections]}")
    hit_point_roll = roll_hit_points(definition, con_modifier, ruleset, stream)
    if language_rejections:
        raise ValueError(f"illegal language choices: {[rejection.code for rejection in language_rejections]}")
    gold_roll = roll_starting_gold(stream)
    inventory = Inventory()
    inventory.purse.gp = gold_roll.total
    _outfit(inventory, definition, bought, equip_ids)
    character = Character(
        name=name,
        class_id=definition.id,
        custom_class=custom_class,
        race=definition.race,
        level=definition.min_level,
        xp=0,
        scores=scores,
        alignment=alignment,
        extra_languages=tuple(extra_languages),
        max_hp=hit_point_roll.hit_points,
        current_hp=hit_point_roll.hit_points,
        inventory=inventory,
        spell_book=tuple(starting_spell_ids),
    )
    return CharacterCreationResult(
        character=character,
        ability_rolls=ability_rolls,
        hit_point_roll=hit_point_roll,
        gold_roll=gold_roll,
    )


def _require_purchases(purchases: Sequence[tuple[str, int]]) -> None:
    """Raise `ValueError` unless `purchases` is a sequence of `(item_id, lots)` pairs, a string and an integer."""
    _require_sequence("purchases", purchases, (tuple, list))
    for entry in purchases:
        item_id, lots = entry if len(entry) == 2 else (None, None)
        if not isinstance(item_id, str) or isinstance(lots, bool) or not isinstance(lots, int):
            raise ValueError(f"purchases has an entry that isn't an (item id, lots) pair: {entry!r}")


def _outfit(
    inventory: Inventory,
    definition: ClassDefinition,
    bought: Sequence[tuple[ItemTemplate, int]],
    equip_ids: Sequence[str],
) -> None:
    """Buy each `(template, lots)` pair with the inventory's purse, then equip `equip_ids` in order.

    Raises:
        ValueError: On the first purchase or equip that fails.
    """
    for template, lots in bought:
        purchase_rejections = validate_purchase(inventory.purse, template, lots)
        if purchase_rejections:
            raise ValueError(f"illegal purchase: {[rejection.code for rejection in purchase_rejections]}")
        purchase(inventory, template, lots)
    for item_id in equip_ids:
        instance = next(
            (
                candidate
                for candidate in inventory.items
                if isinstance(candidate, ItemInstance) and candidate.template.id == item_id
            ),
            None,
        )
        if instance is None:
            raise ValueError(f"cannot equip {item_id!r}: no such item in the inventory")
        equip(inventory, definition, instance)


class ClassChoiceResult(_Model):
    """What a normal human gained by taking an adventuring class.

    [`choose_class`][osrlib.core.character.choose_class] returns one. Show it to tell a player what the new class
    gave the character. Frozen.
    """

    model_config = ConfigDict(frozen=True)

    previous_class_id: str
    """The class the character had before, `"normal_human"` for the built-in normal human."""

    class_id: str
    """The class the character took, like `"fighter"`. `Character.class_id` now has this value."""

    level: int
    """The level the character has in the new class, which is 1."""

    xp_before: int
    """The experience points the character had as a normal human."""

    xp_after: int
    """The experience points the character keeps in the new class.

    It's `xp_before`, or one point short of the new class's second level when `xp_before` reaches that level. The
    experience that made the character choose a class is the award that took them to level 1, and an award never
    raises a character more than one level, as [`apply_xp`][osrlib.core.classes.apply_xp] rules.
    """

    hit_point_roll: HitPointRoll
    """The roll of the new class's first-level hit die, with the CON modifier, as
    [`roll_hit_points`][osrlib.core.character.roll_hit_points] makes it for a new character."""

    hp_gained: int = Field(ge=0)
    """The hit points added to both maximum and current hit points: how far the roll beats the character's maximum
    as a normal human, or 0 when it doesn't. A character never loses hit points by taking a class."""

    unequipped_item_ids: tuple[str, ...] = ()
    """The items the character stopped wearing or wielding because the new class can't use them, in the order of
    [`Inventory.equipped_instances`][osrlib.core.items.Inventory.equipped_instances]. Each is a mundane item's
    catalog id or a magic item's instance id, the id an [`EquipItem`][osrlib.crawl.commands.EquipItem] takes. The
    items stay in the character's pack."""


def _unusable_equipped(character: Character, definition: ClassDefinition) -> list[ItemInstance | MagicItemInstance]:
    """The items the character wears or wields that a character of `definition` can't use, in equipped order.

    The check reads the class's armour and weapon rules alone, as an NPC's rolled item is checked, so a two-handed
    weapon worn beside a shield stays where it is.
    """
    return [
        instance for instance in character.inventory.equipped_instances() if validate_equip(definition, instance, None)
    ]


def _item_id(instance: ItemInstance | MagicItemInstance) -> str:
    """The id an `EquipItem` names an item by: a magic item's instance id, or a mundane item's catalog id."""
    return instance.instance_id if isinstance(instance, MagicItemInstance) else instance.template.id


def validate_chosen_class(character: Character, definition: ClassDefinition) -> list[Rejection]:
    """Check whether a normal human can take an adventuring class now.

    The OSE SRD's Retainers page says "When a normal human (i.e. a retainer of level 0 with no character class)
    gains XP, they must choose an adventuring character class." Call this to build the list of classes to offer a
    normal human, as [`validate_class_choice`][osrlib.core.character.validate_class_choice] builds it at creation,
    and to show why a class is closed to them. [`choose_class`][osrlib.core.character.choose_class] makes the same
    checks and raises on the first. In a session,
    [`PlayerView.class_choice_rejections`][osrlib.crawl.views.PlayerView.class_choice_rejections] has the answer for
    each member and each class.

    The checks, in order, and the first that fails is the answer:

    1. `creation.class.not_level_zero`: the character isn't a normal human. Their class's
       [`min_level`][osrlib.core.classes.ClassDefinition.min_level] isn't 0, so they have an adventuring class
       already.
    2. `creation.class.no_experience`: the character has no experience points yet. The choice comes with the
       first experience a normal human gains.
    3. `creation.class.level_zero_class`: `definition` is the normal human, or another class whose one level is 0,
       which isn't an adventuring class.
    4. `creation.class.race_mismatch`: the class's [`race`][osrlib.core.classes.ClassDefinition.race] isn't the
       character's. A normal human is human, and in B/X the dwarf, the elf, and the halfling are classes of their
       own races, so a normal human can be a cleric, a fighter, a magic-user, or a thief.
    5. `creation.class.requirements_not_met`: a score is below the class's minimum, one rejection for each, as
       [`validate_class_choice`][osrlib.core.character.validate_class_choice] reports. No built-in human class
       has a minimum. A prime requisite sets no minimum either: a low one only lowers the experience the
       character earns later, by the class's [`xp_tiers`][osrlib.core.classes.ClassDefinition.xp_tiers].
    6. `items.curse.stuck`: the character wears or wields an item the class can't use, and it can't come off,
       because its curse is revealed. The rejection has the item's instance id as `item`.

    The check reads the character and the class, and changes nothing.

    Args:
        character: The character who would choose, usually a normal human who has gained experience.
        definition: The class they would take, such as
            [`load_classes`][osrlib.data.load_classes]`().get("fighter")`.

    Returns:
        The [`Rejection`][osrlib.core.validation.Rejection] records of the first check that fails, or an empty list
        when the character can take the class. Each has the `params` the checks above describe: `character` (the
        character's id, or their name when they have none) and `class`, and `race` and `class_race` for a race
        that doesn't match.

    Examples:
        ```python
        from osrlib.core.abilities import AbilityScore
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import Character, validate_chosen_class
        from osrlib.data import load_classes

        porter = Character(
            name="Odo",
            class_id="normal_human",
            race="human",
            level=0,
            xp=0,
            scores=dict.fromkeys(AbilityScore, 10),
            alignment=Alignment.LAWFUL,
            max_hp=3,
            current_hp=3,
        )
        classes = load_classes()
        print([rejection.code for rejection in validate_chosen_class(porter, classes.get("fighter"))])
        # ['creation.class.no_experience']
        porter.xp = 120
        print(validate_chosen_class(porter, classes.get("fighter")))
        # []
        print([rejection.code for rejection in validate_chosen_class(porter, classes.get("dwarf"))])
        # ['creation.class.race_mismatch']
        ```
    """
    who = character.id or character.name
    if character.definition.min_level != 0:
        return [Rejection(code="creation.class.not_level_zero", params={"character": who, "class": character.class_id})]
    if character.xp <= 0:
        return [Rejection(code="creation.class.no_experience", params={"character": who, "class": definition.id})]
    if definition.min_level == 0:
        return [Rejection(code="creation.class.level_zero_class", params={"character": who, "class": definition.id})]
    if definition.race != character.race:
        return [
            Rejection(
                code="creation.class.race_mismatch",
                params={
                    "character": who,
                    "class": definition.id,
                    "race": character.race,
                    "class_race": definition.race,
                },
            )
        ]
    requirements = validate_class_choice(character.scores, definition)
    if requirements:
        return requirements
    for instance in _unusable_equipped(character, definition):
        stuck = validate_unequip(character.inventory, instance)
        if stuck:
            return stuck
    return []


def choose_class(
    character: Character,
    definition: ClassDefinition,
    *,
    ruleset: Ruleset,
    stream: RngStream,
    spell_ids: Sequence[str] = (),
    spell_catalog: SpellCatalog | None = None,
) -> ClassChoiceResult:
    """Give a normal human who has gained experience an adventuring class, at level 1.

    The OSE SRD's Retainers page says "When a normal human (i.e. a retainer of level 0 with no character class)
    gains XP, they must choose an adventuring character class", and its Normal Human page says they "Must select a
    character class after gaining XP on an adventure." Call this when the player picks the class. In a session,
    send a [`ChooseClass`][osrlib.crawl.commands.ChooseClass] command instead, which calls this for you.

    The character keeps their name, id, ability scores, alignment, languages, conditions, and everything they
    carry. The SRD says nothing more about the change, so the rest is osrlib's ruling:

    - **Level and experience.** The character is level 1 in the new class. They keep their experience points, up
      to one point short of the class's second level, because an award never raises a character more than one
      level and the award that brought the choice raised them from level 0 to level 1. The class's experience
      modifier applies to awards from now on, not to the experience already earned.
    - **Hit points.** The function rolls the new class's first-level hit die with the CON modifier, as
      [`roll_hit_points`][osrlib.core.character.roll_hit_points] rolls it for a new character, with the
      ruleset's `hp_reroll_at_first_level` and `max_hp_at_first_level` options. When the roll beats the
      character's maximum hit points, both the maximum and the current hit points rise by the difference, so a
      wounded character stays wounded by the same amount. Otherwise the hit points stay as they are, so the
      character never ends up weaker.
    - **Gear.** An item the character wears or wields that the new class can't use, such as armour on a
      magic-user, goes into their pack, where they still carry it. The check reads the class's armour and weapon
      rules, as [`validate_equip`][osrlib.core.items.validate_equip] does with no inventory.
    - **Spells.** A magic-user starts with a spell book of one first-level spell, which `spell_ids` names, as at
      creation. A cleric receives no spells until second level. The character has nothing memorized.

    Args:
        character: The normal human. Changed in place: the class, level, experience, hit points, equipped items,
            and spell book.
        definition: The adventuring class to take, such as
            [`load_classes`][osrlib.data.load_classes]`().get("fighter")`. A class you wrote is stored on the
            character as [`custom_class`][osrlib.core.character.Character.custom_class].
        ruleset: The ruleset in play, read for its two first-level hit point options.
        stream: The stream for the hit die, usually
            `streams.get(`[`ADVANCEMENT_STREAM`][osrlib.core.character.ADVANCEMENT_STREAM]`)`, the stream a level
            gained draws from. It advances once, or more under `hp_reroll_at_first_level`.
        spell_ids: The spells of an arcane caster's starting spell book, as
            [`validate_starting_spells`][osrlib.core.character.validate_starting_spells] checks them. Leave it
            empty for every other class.
        spell_catalog: The spells `spell_ids` comes from, or `None` for the built-in catalog from
            [`load_spells`][osrlib.data.load_spells].

    Returns:
        The class taken, the experience kept, the hit point roll and gain, and the items put away.

    Raises:
        ValueError: If [`validate_chosen_class`][osrlib.core.character.validate_chosen_class] refuses the class,
            [`validate_starting_spells`][osrlib.core.character.validate_starting_spells] refuses the spell book,
            `definition` has the id of a built-in class and isn't that class, or `spell_ids` isn't a list or
            tuple of strings. The message includes the rejection codes. Nothing changes and the stream doesn't
            advance.
            Also if `ruleset` isn't a `Ruleset`, `stream` isn't an `RngStream`, or `spell_catalog` is neither
            `None` nor a `SpellCatalog`.

    Examples:
        ```python
        from osrlib.core.abilities import AbilityScore
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import ADVANCEMENT_STREAM, Character, choose_class
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.data import load_classes

        porter = Character(
            name="Odo",
            class_id="normal_human",
            race="human",
            level=0,
            xp=1500,
            scores=dict.fromkeys(AbilityScore, 13),
            alignment=Alignment.LAWFUL,
            max_hp=3,
            current_hp=2,
        )
        stream = RngStreams(master_seed=3).get(ADVANCEMENT_STREAM)
        result = choose_class(porter, load_classes().get("fighter"), ruleset=Ruleset(), stream=stream)
        print(result.class_id, result.level, result.hit_point_roll.hit_points, result.hp_gained)
        # fighter 1 5 2
        print(porter.class_id, porter.level, porter.xp, porter.max_hp, porter.current_hp, porter.thac0)
        # fighter 1 1500 5 4 19
        ```
    """
    _require_collaborators(optional=("spell_catalog",), ruleset=ruleset, stream=stream, spell_catalog=spell_catalog)
    _require_sequence("spell_ids", spell_ids, str)
    rejections = validate_chosen_class(character, definition)
    if rejections:
        raise ValueError(f"illegal class choice: {[rejection.code for rejection in rejections]}")
    catalog = load_spells() if spell_catalog is None else spell_catalog
    spell_rejections = validate_starting_spells(definition, catalog, spell_ids)
    if spell_rejections:
        raise ValueError(f"illegal starting spells: {[rejection.code for rejection in spell_rejections]}")
    built_in = next((known for known in load_classes().classes if known.id == definition.id), None)
    if built_in is not None and built_in != definition:
        raise ValueError(f"class {definition.id!r} has the id of a built-in class and isn't that class")
    # Every check is behind us, so the hit die is the first draw and nothing below raises.
    hit_point_roll = roll_hit_points(definition, character.hit_point_modifier, ruleset, stream)
    previous_class_id = character.class_id
    xp_before = character.xp
    xp_after = xp_before if definition.max_level < 2 else min(xp_before, definition.row(2).xp - 1)
    unequipped = _unusable_equipped(character, definition)
    for instance in unequipped:
        unequip(character.inventory, instance)
    _change_class(character, definition, None if built_in is not None else definition)
    character.xp = xp_after
    gained = max(0, hit_point_roll.hit_points - character.max_hp)
    character.max_hp += gained
    character.current_hp += gained
    character.spell_book = tuple(spell_ids)
    character.memorized_spells = ()
    return ClassChoiceResult(
        previous_class_id=previous_class_id,
        class_id=definition.id,
        level=character.level,
        xp_before=xp_before,
        xp_after=xp_after,
        hit_point_roll=hit_point_roll,
        hp_gained=gained,
        unequipped_item_ids=tuple(_item_id(instance) for instance in unequipped),
    )


def _change_class(character: Character, definition: ClassDefinition, custom_class: ClassDefinition | None) -> None:
    """Give the character the class `definition` at its lowest level, writing the three fields that agree only together.

    The class id, the custom class, and the level are each valid only beside the other two, so assigning them one
    at a time would fail validation part way. The new values are checked once, on a copy, and then written together.
    """
    updates = {"class_id": definition.id, "custom_class": custom_class, "level": definition.min_level}
    Character.model_validate({**character.model_dump(), **updates})
    object.__setattr__(character, "__dict__", {**character.__dict__, **updates})
    character.__pydantic_fields_set__.update(updates)

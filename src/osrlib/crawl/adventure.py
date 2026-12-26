"""Build and validate adventures, settings, and placements on a hex map.

Build an [`Adventure`][osrlib.crawl.adventure.Adventure] from a [`TownSpec`][osrlib.crawl.adventure.TownSpec] and
dungeons from [`osrlib.crawl.dungeon`][osrlib.crawl.dungeon]. To place it on a hex map, choose a town in a
[`Setting`][osrlib.crawl.adventure.Setting] and mark its dungeon entrances. You can also bundle a setting and
placement with an adventure that has no dungeons.

The members, in the order you use them:

- [`TownSpec`][osrlib.crawl.adventure.TownSpec]: a town and the services, people, and places the party can find there.
- [`TownServiceSpec`][osrlib.crawl.adventure.TownServiceSpec]: one place in the town that serves the party, such as a
  temple or a shop, with its name.
- [`PartySpec`][osrlib.crawl.adventure.PartySpec]: the levels and number of characters the
  adventure is written for. During play, its `max_size` limits how many player characters the players can enrol.
- [`RefereeSection`][osrlib.crawl.adventure.RefereeSection]: one headed section of text for the
  referee, such as the background or the notes on running the adventure. osrlib doesn't read it.
- [`RosterEntry`][osrlib.crawl.adventure.RosterEntry]: one NPC or faction the referee reads about.
  osrlib doesn't read it.
- [`CharacterSpec`][osrlib.crawl.adventure.CharacterSpec]: one person who can join the party as a
  companion, such as a guide or a rescued prisoner.
- [`Setting`][osrlib.crawl.adventure.Setting] combines a hex map with towns
  ([`SettingTown`][osrlib.crawl.adventure.SettingTown]) and optional monster templates.
- [`AdventurePlacement`][osrlib.crawl.adventure.AdventurePlacement] selects a home town and maps dungeon IDs to
  entrances ([`SitePlacement`][osrlib.crawl.adventure.SitePlacement]).
- [`Adventure`][osrlib.crawl.adventure.Adventure]: the town, the dungeons, and the monsters, items,
  spells, triggers, quests, and characters the adventure adds.
- [`validate_adventure`][osrlib.crawl.adventure.validate_adventure]: takes an adventure and the
  built-in catalogs, and raises [`ContentValidationError`][osrlib.errors.ContentValidationError]
  with a list of every problem it finds.
- [`home_town`][osrlib.crawl.adventure.home_town] combines a town in the setting with the adventure's town features
  and named candidates for hire.
- [`validate_setting`][osrlib.crawl.adventure.validate_setting] checks the map, towns, and monsters independently.
- [`validate_placement`][osrlib.crawl.adventure.validate_placement] checks an adventure against a particular setting.
- [`measure_adventure`][osrlib.crawl.adventure.measure_adventure]: takes an adventure and returns its
  [`AdventureLength`][osrlib.crawl.adventure.AdventureLength]: a coarse size to show a player choosing
  what to play, and the counts behind it, which are for the author and the referee.
- [`find_unknown_fields`][osrlib.crawl.adventure.find_unknown_fields]: takes an adventure document
  parsed from JSON, and returns an [`UnknownField`][osrlib.crawl.adventure.UnknownField] for each
  field that the models don't define, such as a misspelled one, which loading the document drops.

Adventures and settings are frozen. A [`GameSession`][osrlib.crawl.session.GameSession] records changes during
play separately, so you can reuse the same documents for another party.

Each text field is written for one reader. A `description` is text the players read as written. A
`referee_notes` field, the adventure's `referee_sections`, and its `roster` are text only the
referee reads. A level's `guidance` is instructions for a narrator that uses a language model.
osrlib reads none of this text. The player view shows the player text of each place the party has
reached, and the referee view's [`RefereeView.adventure`][osrlib.crawl.views.RefereeView.adventure]
contains the whole document, so a front end never has to guess who may read a field.

A client that lists adventures shows some of the document before anyone plays. These texts are for the
players, before play and during it: the adventure's `name`, `description`, and `hooks`, and the town's
`name` and `description`. The `description` is the text to show for the adventure in a list. The
publication details (`author`, `based_on`, `license_notice`, `document_version`, and `cover`) are for
anyone. The `referee_sections`, the `roster`, and every `referee_notes` are for the referee alone, before
play as during it. So an author never puts a secret, such as how the adventure ends, in a hook or in the
town's text.

Besides its dungeons, an adventure can add content and behavior. `monsters`, `items`, and `spells`
bundle templates that join the built-in catalogs in the sessions that play this adventure. `triggers`
([`TriggerSpec`][osrlib.crawl.triggers.TriggerSpec]) define what happens when something happens
in play, and `quests` ([`QuestSpec`][osrlib.crawl.quests.QuestSpec]) define what the party is trying
to do. `characters` ([`CharacterSpec`][osrlib.crawl.adventure.CharacterSpec]) are the people a trigger can
put in the party as companions. Gates ([`GateSpec`][osrlib.crawl.gates.GateSpec]) go on the doors and
transitions of the levels.

`validate_adventure` checks that the document is consistent before anyone plays it. It follows the
ids in the tree to what they refer to, and raises one error that lists every problem it finds.
`GameSession.new` calls it for you, so a session doesn't start on content that fails it. Call it
yourself while you write the adventure and you find the problems sooner.

The guide
[Building an adventure](https://mmacy.github.io/osrlib-python/getting-started/building-an-adventure/)
walks through a complete program you can run. To give the adventure a map, see
[Settings and hex maps](https://mmacy.github.io/osrlib-python/guides/settings-and-hex-maps/).
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence, Set
from functools import cached_property
from itertools import pairwise
from typing import Annotated, Literal, NamedTuple

from pydantic import (
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    StrictBool,
    StrictInt,
    computed_field,
    field_validator,
    model_serializer,
    model_validator,
)

from osrlib._parsing import _costly_keys_problem
from osrlib.core.abilities import AbilityScore
from osrlib.core.alignment import Alignment
from osrlib.core.clock import _ADVANCE_TURNS_LIMIT
from osrlib.core.dice import _highest_total, parse
from osrlib.core.frozen import FrozenMap, _Model
from osrlib.core.items import (
    AmmunitionTemplate,
    ArmourTemplate,
    EquipmentCatalog,
    GearTemplate,
    ItemTemplate,
    MagicItemCatalog,
    MagicItemTemplate,
    WeaponTemplate,
)
from osrlib.core.monsters import MonsterCatalog, MonsterTemplate
from osrlib.core.npc import _KITS
from osrlib.core.spells import SpellCatalog, SpellTemplate
from osrlib.core.wilderness import TERRAIN_RULES
from osrlib.crawl._authored_scrolls import _authored_scroll_state, _Lookup, _scroll_problem_line
from osrlib.crawl._limits import _refuse_over_limits, _reserved_id
from osrlib.crawl._names import _Key
from osrlib.crawl._unknown_fields import _location, _unknown_fields
from osrlib.crawl.commands import (
    ApplyHazard,
    AwardXP,
    CheckLoyalty,
    ConsequenceCommand,
    DamageMember,
    EndEncounter,
    GrantCoins,
    GrantItem,
    GrantValuable,
    HealingService,
    HealMember,
    JoinParty,
    LeaveParty,
    LiftModifier,
    PlaceParty,
    RemoveCoins,
    RemoveItem,
    ResolveArea,
    SessionMode,
    SetDoorState,
    SetHiddenState,
    SetTrapState,
    SpawnMonsters,
    SpawnNpcParty,
    TownServiceKind,
)
from osrlib.crawl.dungeon import (
    AreaSpec,
    DescriptionVariant,
    Direction,
    DungeonSpec,
    EdgeKind,
    FeatureSpec,
    LevelSpec,
    Position,
    TransitionSpec,
    TrapSpec,
    ValuableSpec,
    WanderingTable,
    edge_key,
    step,
)
from osrlib.crawl.gates import (
    ConditionSpec,
    GateSpec,
    HasItemCondition,
    KeyedGroupCondition,
    MemberCondition,
    TrapStateCondition,
    _leaf_conditions,
    _toll_item_ids,
)
from osrlib.crawl.quests import QuestSpec
from osrlib.crawl.region import HexAddress, HexDirection, RegionSpec, hex_distance
from osrlib.crawl.triggers import (
    ACTOR_SELECTOR,
    CARRIER_SELECTOR,
    FIRST_LIVING_SELECTOR,
    PARTY_SELECTOR,
    RETAINERS_SELECTOR,
    AreaEnteredPattern,
    DawnDuskPattern,
    DungeonEnteredPattern,
    EncounterEndedPattern,
    EncounterStartedPattern,
    FeatureUsedPattern,
    HexEnteredPattern,
    ItemAcquiredPattern,
    LevelEnteredPattern,
    MemberDiedPattern,
    MemberJoinedPattern,
    MemberLeftPattern,
    MonsterDefeatedPattern,
    ParleyAnsweredPattern,
    StanceChangedPattern,
    TownEnteredPattern,
    TreasureSoldPattern,
    TriggerPattern,
    TriggerSpec,
)
from osrlib.data import (
    load_classes,
    load_equipment,
    load_magic_items,
    load_monsters,
    load_spells,
    load_treasure_tables,
)
from osrlib.errors import ContentValidationError

__all__ = [
    "MAX_ID_LENGTH",
    "MAX_NAME_LENGTH",
    "MAX_TEMPLATE_LENGTH",
    "MAX_TEXT_LENGTH",
    "Adventure",
    "AdventureLength",
    "AdventurePlacement",
    "CharacterSpec",
    "PartySpec",
    "RefereeSection",
    "RetainerCandidate",
    "RosterEntry",
    "Setting",
    "SettingTown",
    "SitePlacement",
    "TownRetainers",
    "TownServiceSpec",
    "TownSpec",
    "UnknownField",
    "find_unknown_fields",
    "home_town",
    "measure_adventure",
    "validate_adventure",
    "validate_placement",
    "validate_setting",
]


MAX_ID_LENGTH = 200
"""The most characters an id in an adventure may have: 200.

[`validate_adventure`][osrlib.crawl.adventure.validate_adventure] refuses an adventure with a longer one. So do a new
session and, for the adventure in a saved game, [`load_game`][osrlib.persistence.load_game]. The limit covers the id of
everything you author, each reference to one, and each flag key. A member of a session's party, and an applicant for
hire in a saved game, can't have a longer id either. If your editor makes an id from a name, cut it to this length.
[`MAX_NAME_LENGTH`][osrlib.crawl.adventure.MAX_NAME_LENGTH],
[`MAX_TEXT_LENGTH`][osrlib.crawl.adventure.MAX_TEXT_LENGTH], and
[`MAX_TEMPLATE_LENGTH`][osrlib.crawl.adventure.MAX_TEMPLATE_LENGTH] limit the rest of what a game repeats."""

MAX_NAME_LENGTH = 200
"""The most characters a name in an adventure may have: 200.

It covers the name of everything you author, from the adventure and its places to a monster's attack, with the display
names of monsters and items, the `label` of a lasting modifier or a wandering table, the `phrase` of a valuable, and the
`speaker` of a [`NarrativeBlock`][osrlib.crawl.narrative.NarrativeBlock]. The events and the views repeat them.
The plural that osrlib makes from a display name of 200 characters is a little longer, and counts as within the limit. A
dice expression, which takes any amount of whitespace, has the same limit. An adventure with a longer name or dice
expression is refused as one with a long id is ([`MAX_ID_LENGTH`][osrlib.crawl.adventure.MAX_ID_LENGTH])."""

MAX_TEXT_LENGTH = 20_000
"""The most characters a text that play repeats may have: 20,000.

An event writes such a text each time something happens, so a long one makes a save grow with every firing. The limit
covers:

- Each text of a [`NarrativeBlock`][osrlib.crawl.narrative.NarrativeBlock].
- A trap's `found_text` and `sprung_text`, the `manual` of a [`TrapEffect`][osrlib.crawl.dungeon.TrapEffect], and the
  `text` of an [`ApplyHazard`][osrlib.crawl.commands.ApplyHazard].
- The `description` of a [`KeyedEncounter`][osrlib.crawl.dungeon.KeyedEncounter], and the text of each
  [`DescriptionVariant`][osrlib.crawl.dungeon.DescriptionVariant].
- A string `value` in a [`SetFlag`][osrlib.crawl.commands.SetFlag].

Nothing repeats the description of a place or a feature, the referee's notes, or a
[`RefereeSection`][osrlib.crawl.adventure.RefereeSection], so they can have any length. An adventure with a longer text
is refused as one with a long id is ([`MAX_ID_LENGTH`][osrlib.crawl.adventure.MAX_ID_LENGTH])."""

MAX_TEMPLATE_LENGTH = 20_000
"""The most characters that a bundled monster, item, or spell, or a lasting modifier, may have as JSON: 20,000.

A save writes the whole template of each monster in play and of each stack of items, so a long one is written as many
times as there are monsters. The length is that of the model's `model_dump_json()`, with every text in it and with the
fields that you left at their defaults. The longest built-in monster has about 5,000. An adventure with a longer one is
refused as one with a long id is ([`MAX_ID_LENGTH`][osrlib.crawl.adventure.MAX_ID_LENGTH]). A saved game can carry a
template of its own for each monster and each stack of items, and [`load_game`][osrlib.persistence.load_game] refuses a
longer one there too. So does a new session for the items its party brings."""

_TOWN_REF = "town"
"""What the reference of a feature of the town starts with, as in `"town:patron"`."""

_APPLICANTS_LIMIT = 20
"""The most applicants a town's `applicants_dice` can roll for one search."""

_SMALL_AREAS_LIMIT = 23
_MEDIUM_AREAS_LIMIT = 54
"""The most areas that a small and a medium adventure have in `measure_adventure`. They're
halfway between the numbers of rooms that the sizes in `ADVENTURE_SIZES` give."""


def _has_control_character(text: str) -> bool:
    """Whether the text has a control character: one in the Unicode category `Cc`, such as NUL, tab, or ESC."""
    return any(unicodedata.category(character) == "Cc" for character in text)


class RetainerCandidate(_Model):
    """A named person for hire in the town, whom the adventure describes.

    Put candidates in [`TownRetainers.candidates`][osrlib.crawl.adventure.TownRetainers.candidates] for the people
    the adventure wants the party to be able to hire: a guide who knows the marsh, or the smith's restless daughter.
    Every candidate the party hasn't hired answers the party's first
    [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers] and stays among the applicants through later searches,
    while the applicants the session rolled come and go. The party hires one with
    [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer], as it hires anyone.

    You state the candidate's class and level. The session builds the rest when the candidate first answers a
    search, with [`generate_npc_adventurer`][osrlib.core.npc.generate_npc_adventurer] on the `hiring` stream: it
    rolls their alignment, ability scores, hit points, and a caster's spells.

    A candidate can be a normal human, a person with no adventuring class such as a porter or a torchbearer: give
    them the class `"normal_human"` and level 0. A normal human asks 50 cp a day by default, and any character can
    hire one, since nobody's level is below 0.

    Attributes:
        id: The candidate's id, unique among the town's candidates.
        name: The candidate's name, which the players read.
        class_id: The candidate's built-in class id, such as `"fighter"`, or `"normal_human"` for a normal human.
        level: The candidate's level, from 1 to the class's `max_level`, or 0 for a normal human.
        item_ids: The candidate's gear, or `None` for their class's standard kit.
        wage_cp_per_day: The daily fee the candidate asks, or `None` for the standard rate.
        treasure_share_pct: The share of treasure the candidate asks, or `None` for a half share.

    Raises:
        ValueError: If `id` is empty, `name` is blank, `level` is below 0, `item_ids` lists more than 100 ids,
            `wage_cp_per_day` is negative or more than 100,000,000, or `treasure_share_pct` is outside 0 to 100.

    Examples:
        ```python
        from osrlib.crawl.adventure import RetainerCandidate

        guide = RetainerCandidate(
            id="marsh-guide",
            name="Brenna",
            class_id="thief",
            level=2,
            item_ids=("dagger", "leather", "rope", "lantern", "oil_flask"),
            wage_cp_per_day=300,
        )
        print(guide.name, guide.class_id, guide.level, guide.treasure_share_pct)
        # Brenna thief 2 None
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    """The candidate's id, like `"marsh-guide"`. It can't be empty, and it has to be unique among the town's
    candidates. The session records it to know which candidates are no longer for hire, and the players never see
    it: they know an applicant by the `applicant-NNNN` id the session gives each one."""
    name: str
    """The candidate's name, like `"Brenna"`, which the players read among the applicants and which becomes the
    retainer's name. It can't be blank."""
    class_id: str
    """The candidate's class, as the id of a built-in class, like `"fighter"`, or `"normal_human"` for a person
    with no adventuring class. [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports any other
    id, a class the adventure's own content adds included, because the session builds a candidate with
    [`generate_npc_adventurer`][osrlib.core.npc.generate_npc_adventurer], which builds the built-in classes."""
    level: int = Field(default=1, ge=0)
    """The candidate's level, from 1 to the highest level of their class, or 0 for a normal human, whose one level is
    0. `validate_adventure` reports a level outside the class's levels, so a normal human needs `level=0` written
    out. A character can hire only an applicant of their own level or lower, so a candidate above every player
    character's level waits among the applicants until one of them catches up."""
    item_ids: tuple[str, ...] | None = Field(default=None, max_length=100)
    """The gear the candidate comes with, as at most 100 ids of mundane equipment: the built-in equipment and the
    items the adventure bundles. `None`, the default, gives them their class's standard kit, which is the weapons,
    armour, rations, waterskin, and torches that `generate_npc_adventurer` gives an NPC adventurer. An empty tuple
    gives them nothing.

    Each id adds one lot of the item, so `"arrows"` adds a quiver of 20 and `"torch"` adds 6 torches, and an id you
    list twice adds two lots. A lot of `"sling_stones"` or of `"silver_tipped_arrow"` is a single one, so list the
    id once for each stone or arrow the candidate has.

    The candidate then equips the armour, the shield, and the weapons that their class and their hands allow, in
    the order you list the ids, and carries the rest. You can't list a magic item here: `validate_adventure`
    reports one, as it reports an id that names no item."""
    wage_cp_per_day: int | None = Field(default=None, ge=0, le=100_000_000)
    """The daily fee the candidate asks, in copper pieces, from 0 to 100,000,000. `None`, the default, asks the
    standard rate of 1 gp a day for each level, which is `100 * level`, or 50 for a normal human at level 0, whom
    the SRD's "those employed for unskilled tasks will have lower demands" puts below a 1st-level retainer's 1 gp.
    An offer below what the candidate asks is less likely to be accepted, and an offer of at least twice as much is
    more likely. Twice nothing is nothing, so for a candidate who asks 0, the offer that is more likely to be
    accepted is 100 or more, the SRD's example of a standard rate."""
    treasure_share_pct: int | None = Field(default=None, ge=0, le=100)
    """The share of treasure the candidate asks, as a percentage of a player character's share, from 0 to 100.
    `None`, the default, asks 50, the half share of the SRD's standard rate. An offer below what the candidate asks
    is less likely to be accepted, and an offer of a full share to a candidate who asked less is more likely."""

    @field_validator("name")
    @classmethod
    def _name_is_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("a candidate's name can't be blank")
        return value


class TownRetainers(_Model):
    """Who the party can hire in the town: how many applicants a search finds, what it costs, and who is named.

    Set it as [`TownSpec.retainers`][osrlib.crawl.adventure.TownSpec.retainers] to change what
    [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers] does in this town. A town without it has the defaults
    here: a day's search finds 1d4-1 applicants, costs nothing, and meets nobody the adventure named.

    The OSE SRD's Retainers page says "Potential retainers may be located by frequenting drinking establishments or
    by paying to post notices of help wanted", and states no numbers, so the number of applicants and the fee are
    yours to set.

    Attributes:
        applicants_dice: The dice a search rolls for the number of applicants.
        search_fee_gp: What a search costs the party, in gold pieces.
        candidates: The named people for hire.

    Raises:
        ValueError: If `applicants_dice` doesn't parse or can roll more than 20, `search_fee_gp` is negative or
            more than 1,000,000, `candidates` lists more than 100, or two candidates have the same id.

    Examples:
        ```python
        from osrlib.crawl.adventure import RetainerCandidate, TownRetainers, TownSpec

        hiring = TownRetainers(
            applicants_dice="1d6",
            search_fee_gp=5,
            candidates=(RetainerCandidate(id="marsh-guide", name="Brenna", class_id="thief", level=2),),
        )
        town = TownSpec(name="Startingdale", retainers=hiring)
        print(town.retainers.applicants_dice, town.retainers.search_fee_gp, len(town.retainers.candidates))
        # 1d6 5 1
        ```
    """

    model_config = ConfigDict(frozen=True)

    applicants_dice: str = "1d4-1"
    """The dice each [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers] rolls for how many applicants answer,
    besides the named candidates. The default, `"1d4-1"`, finds from none to three, and is osrlib's number. A roll
    below 0 counts as 0. The expression can roll at most 20, and the model raises `ValueError` for one that can
    roll more or doesn't parse. For a town where only the named candidates answer, write dice that can't roll above
    0, such as `"1d4-4"`."""
    search_fee_gp: int = Field(default=0, ge=0, le=1_000_000)
    """What a search costs, in gold pieces, from 0 to 1,000,000: the notices and the rounds of drinks. The default
    is 0. The session takes it from the party's purses in marching order, as it takes a temple fee, and refuses the
    search when the purses can't pay it."""
    candidates: tuple[RetainerCandidate, ...] = Field(default=(), max_length=100)
    """Up to 100 named candidates with distinct IDs, in the order the party sees them.

    They answer the first search and stay until hired or until they leave with ill will. On a map, the
    setting and the current adventure supply the named candidates. A candidate unique to another adventure
    is off the list until the party returns to it.
    """

    @field_validator("applicants_dice")
    @classmethod
    def _dice_roll_few_enough(cls, value: str) -> str:
        try:
            highest = _highest_total(parse(value))
        except ContentValidationError as error:
            raise ValueError(str(error)) from error
        if highest > _APPLICANTS_LIMIT:
            raise ValueError(f"{value!r} can roll {highest}, and a search finds at most {_APPLICANTS_LIMIT} applicants")
        return value

    @model_validator(mode="after")
    def _candidate_ids_are_unique(self) -> TownRetainers:
        ids = [candidate.id for candidate in self.candidates]
        repeated = sorted(candidate_id for candidate_id, count in Counter(ids).items() if count > 1)
        if repeated:
            raise ValueError(f"candidate ids must be unique, and these repeat: {repeated}")
        return self


_CANDIDATES_LIMIT: int = next(
    rule.max_length for rule in TownRetainers.model_fields["candidates"].metadata if hasattr(rule, "max_length")
)
"""The most named candidates an adventure can give its town, read from `TownRetainers.candidates`.

The field states it as a literal, because the reference pages render a field's value and must not show a private
name."""

_MAX_APPLICANTS = _CANDIDATES_LIMIT + _APPLICANTS_LIMIT
"""The most applicants a town can have at once, and so the most a save can contain: 120.

A search replaces the applicants the last one rolled and keeps the named candidates, so a town never has more than every
candidate an adventure can name and the most applicants one search can roll. It's computed from those two limits, so
`load_game` still accepts every save that play can write if either of them changes."""


class TownServiceSpec(_Model):
    """One place in the town that serves the party: a shop, a temple, a buyer of treasure.

    List them in [`TownSpec.offered_services`][osrlib.crawl.adventure.TownSpec.offered_services]. The kind says what the
    party can do there, and the name and the description are what the players read. A town can list two places of one
    kind, such as two temples. They do the same thing at the same prices.

    Attributes:
        kind: What the place does.
        name: What the place is called.
        description: What the players read about it.

    Examples:
        ```python
        from osrlib.crawl.adventure import TownServiceSpec

        chandler = TownServiceSpec(kind="outfitter", name="Odd's Chandlery", description="Rope, oil, and gossip.")
        print(chandler.kind.value, chandler.name)
        # outfitter Odd's Chandlery
        ```
    """

    model_config = ConfigDict(frozen=True)

    kind: TownServiceKind
    """What the place does for the party, as a [`TownServiceKind`][osrlib.crawl.commands.TownServiceKind], such as
    `"outfitter"` or `"temple"`."""
    name: str = Field(min_length=1, max_length=200)
    """What the place is called, such as `"The Shrine of the Lamp"`, from 1 to 200 characters. The players read it."""
    description: str = ""
    """What the players read about the place, or an empty string, the default, for none."""


class TownSpec(_Model):
    """A town's descriptions, services, prices, features, and hiring rules.

    Use one for [`Adventure.town`][osrlib.crawl.adventure.Adventure.town] and one for each
    [`SettingTown`][osrlib.crawl.adventure.SettingTown] on a hex map. When you place an adventure on a map,
    [`home_town`][osrlib.crawl.adventure.home_town] combines the chosen town with the adventure's features and
    named candidates for hire.

    Attributes:
        name: The town's name.
        description: Text describing the town.
        description_when: Texts the players read in place of `description` while a condition holds.
        referee_notes: What the referee reads about the town, and the players never do.
        services: The services the town offers, as text to list for the player.
        offered_services: The places that serve the party, which decide the commands the town accepts.
        features: The people and places the players can choose to do something with.
        travel_turns: The travel time from town to each dungeon.
        healing_prices: The town's temple prices, for the services it doesn't charge the standard price for.
        retainers: Who the party can hire in the town, or `None` for the defaults.

    Raises:
        ValueError: If a travel time in `travel_turns` is negative or more than 4,032 turns (28
            days), or `healing_prices` has a negative price or a name that isn't a temple service. Also if one of
            `features` isn't a `custom` feature, has a `cell`, a `trap`, or treasure, has the id `"pile"`, or shares
            its id with another.

    Examples:
        ```python
        from osrlib.crawl.adventure import TownSpec

        startingdale = TownSpec(
            name="Startingdale",
            services=("temple", "smith"),
            travel_turns={"crypt": 1},
            healing_prices={"raise_dead": 1000},
        )
        print(startingdale.travel_turns["crypt"], startingdale.healing_prices["raise_dead"])
        # 1 1000
        ```
    """

    model_config = ConfigDict(frozen=True)

    name: str
    """The town's name, like `"Startingdale"`. The players may read it before play and during it."""
    description: str = ""
    """Text to show the player while the party is in town. The players may read it before play as well, so
    leave out what they're meant to find out, and write that in `referee_notes`."""
    description_when: tuple[DescriptionVariant, ...] = ()
    """Texts the players read in place of `description` while a condition holds, such as a town that
    celebrates once the party has killed the villain. The text shown is the `text` of the first variant, in
    the order you write them, whose condition holds when the player view is built. When none does, it is
    `description`. See [`DescriptionVariant`][osrlib.crawl.dungeon.DescriptionVariant].
    [`PlayerView.town_description`][osrlib.crawl.views.PlayerView.town_description] has the text that
    applies when the view is built, and the referee view's copy of the adventure has these variants as you
    wrote them."""
    referee_notes: str = ""
    """What the referee reads about the town, and the players never do: who runs it, what its people
    know, and what a printed module tells the referee about it. Empty means you wrote none.

    osrlib never reads it, no event includes it, and no rule depends on it. It's in the adventure
    document, so a save and the referee view's
    [`RefereeView.adventure`][osrlib.crawl.views.RefereeView.adventure] have it, and the player
    view never does."""
    services: tuple[str, ...] = ()
    """The services the town offers, as free-form strings like `("temple", "smith")`. osrlib doesn't
    read them, and they turn no command on or off, as `offered_services` does. The session passes them to the player
    view as [`PlayerView.town_services`][osrlib.crawl.views.PlayerView.town_services], so you can list them on a town
    screen."""
    offered_services: tuple[TownServiceSpec, ...] = Field(default=(), max_length=50)
    """The places in the town that serve the party, at most 50, in the order to show them, or an empty tuple, the
    default.

    A town that lists at least one offers only the kinds it lists. The session refuses the commands of every other
    [`TownServiceKind`][osrlib.crawl.commands.TownServiceKind] with `town.service.not_offered`, so a village with a shop
    and no temple is a village where nobody can buy a cure. A town that lists none offers every kind, as every town did
    before osrlib had this field. The players see the places in
    [`PlayerView.town_offered_services`][osrlib.crawl.views.PlayerView.town_offered_services], and the kinds on offer
    in [`PlayerView.town_service_kinds`][osrlib.crawl.views.PlayerView.town_service_kinds].

    Resting, paying retainers, replacing a character who died, and leaving for a dungeon need no place, so the party
    can do them in any town.
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports `healing_prices` in a town that lists its
    services without a `"temple"`, `retainers` in one without a `"hiring_hall"`, and a
    [`TreasureSoldPattern`][osrlib.crawl.triggers.TreasureSoldPattern] in the triggers or quests of an adventure whose
    town has no `"treasure_buyer"`, because nobody could use them."""
    features: tuple[FeatureSpec, ...] = ()
    """The people and places in the town that the players can read about and do something with, such as the patron who
    gives the job, in the order to show them. Each one is a `custom`
    [`FeatureSpec`][osrlib.crawl.dungeon.FeatureSpec] with the acts it offers in
    [`use`][osrlib.crawl.dungeon.FeatureSpec.use] or [`uses`][osrlib.crawl.dungeon.FeatureSpec.uses], and it works as
    one in a dungeon does: a `shown_when`, a gate, a price, and a text mean the same here.

    The party reaches every one from anywhere in town, with [`UseFeature`][osrlib.crawl.commands.UseFeature]. The
    players see them in [`PlayerView.town_features`][osrlib.crawl.views.PlayerView.town_features]. A trigger on a
    [`FeatureUsedPattern`][osrlib.crawl.triggers.FeatureUsedPattern] with no `dungeon_id` and no `level_number` makes an
    act do what you write. The turns an act takes pass as any time in town does: the clock and the effects advance, and
    no wandering monster comes.

    The town isn't a map and has nothing to open or spring, so the model raises `ValueError` for a feature of another
    kind and for one with a `cell`, a `trap`, or treasure. Give things to the party with a trigger's consequences
    instead. Ids are unique within the town, and a feature in a dungeon can have the same one."""
    travel_turns: Annotated[Mapping[str, Annotated[int, Field(ge=0, le=_ADVANCE_TURNS_LIMIT)]], FrozenMap] = FrozenMap()
    """Travel time without a map, in exploration turns per dungeon ID. On a map the party
    [marches hex by hex][osrlib.crawl.commands.Travel] and these times don't apply.

    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] and
    [`TravelToTown`][osrlib.crawl.commands.TravelToTown] each advance the clock by this many turns,
    so on the way to a distant dungeon and back, light sources burn down and the session uses up the
    party's rations at each day boundary. A trip to a dungeon with no entry here, or with 0, takes no
    time. Each value is from 0 to 4,032, which is 28 days, and the model raises `ValueError` when you
    construct it with a value outside that range. For adventures without a map,
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] checks each key against the dungeon IDs.
    [`home_town`][osrlib.crawl.adventure.home_town] returns an empty mapping for this field.

    You pass a dict, and the town stores a read-only [`FrozenMap`][osrlib.core.frozen.FrozenMap] of
    it, as it does for `healing_prices`, because every session started from the adventure reads the
    same town."""
    healing_prices: Annotated[Mapping[HealingService, Annotated[int, Field(ge=0)]], FrozenMap] = FrozenMap()
    """What this town's temple charges for a service, in gold pieces, keyed by the service's name, like
    `{"raise_dead": 1000}`. [`PurchaseHealing`][osrlib.crawl.commands.PurchaseHealing] charges this
    price, and a service you don't list costs the standard price from
    [`HEALING_SERVICES`][osrlib.crawl.exploration.HEALING_SERVICES]. Each price is 0 or more, and a
    price of 0 makes the service free. The model raises `ValueError` when you construct it with a
    negative price or with a key that isn't a [`HealingService`][osrlib.crawl.commands.HealingService].

    The prices are part of the adventure, so a save contains them and a replayed purchase charges
    what it charged the first time. The session passes what the town charges for every service to
    the player view as
    [`PlayerView.town_healing_prices`][osrlib.crawl.views.PlayerView.town_healing_prices]."""
    retainers: TownRetainers | None = None
    """Who the party can hire in the town, as a [`TownRetainers`][osrlib.crawl.adventure.TownRetainers]: the dice
    for how many applicants a [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers] finds, the fee for the search,
    and the named candidates. `None`, the default, is a town with the defaults of `TownRetainers`: 1d4-1
    applicants, no fee, and nobody named. The party can look for retainers in any town with a hiring hall, as a town
    whose `offered_services` is empty has.

    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] checks each candidate's class, level, and
    gear. An adventure document written before osrlib had the field loads with `None`."""

    @model_serializer(mode="wrap")
    def _omit_unset_fields(self, handler: SerializerFunctionWrapHandler):
        # A town that says nothing about hiring, services, or features serializes as it did before the fields existed,
        # so a save of a game in such a town is byte for byte what an earlier version wrote. The method has no return
        # annotation on purpose: pydantic would build the serialization JSON schema from it, and with none it keeps the
        # schema the fields give.
        dumped = handler(self)
        if self.retainers is None:
            dumped.pop("retainers", None)
        for name in ("offered_services", "features"):
            if not getattr(self, name):
                dumped.pop(name, None)
        return dumped

    @property
    def service_kinds(self) -> tuple[TownServiceKind, ...]:
        """Return the kinds of service the town offers, in the order `TownServiceKind` lists them.

        They are the kinds in `offered_services`, or every kind for a town that lists none. The session refuses a
        command whose [`town_service`][osrlib.crawl.commands.Command.town_service] isn't among them.
        """
        listed = {service.kind for service in self.offered_services}
        return tuple(kind for kind in TownServiceKind if not listed or kind in listed)

    @model_validator(mode="after")
    def _features_fit_a_town(self) -> TownSpec:
        """Reject features that require a dungeon grid."""
        for feature in self.features:
            subject = f"town feature {feature.id!r}"
            if feature.kind != "custom":
                raise ValueError(f"{subject} has kind {feature.kind!r}, and a town takes only custom features")
            if feature.cell is not None:
                raise ValueError(f"{subject} has a cell, and a town has no map")
            if feature.trap is not None:
                raise ValueError(f"{subject} has a trap, and nothing in a town springs one")
            goods = (feature.item_ids, feature.magic_item_ids, feature.magic_items, feature.valuables)
            if any(goods) or feature.coins.total_coins:
                raise ValueError(f"{subject} contains treasure, and nothing in a town can be emptied")
            if feature.id == "pile":
                raise ValueError("feature id 'pile' is reserved for drop piles")
        ids = [feature.id for feature in self.features]
        if len(set(ids)) != len(ids):
            raise ValueError("town feature ids must be unique")
        return self


class PartySpec(_Model):
    """The party an adventure is written for: the character levels, and how many characters.

    A published adventure states this on its cover or in its introduction, like "for 6 to 8
    characters of levels 1 to 3". Pass it to
    [`generate_party`][osrlib.crawl.party_generation.generate_party] as `party_spec` to roll a party of
    the size and level it calls for, or read it to pick a party that suits the adventure, in a front end,
    a converter, or a playtest.

    In town, once the party has `max_size` living player characters, the game refuses
    [`RollRecruit`][osrlib.crawl.commands.RollRecruit], [`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit],
    and [`Rejoin`][osrlib.crawl.commands.Rejoin] for another living player character. Petrified player
    characters count toward this limit. [`CarryOn`][osrlib.crawl.commands.CarryOn] ignores it.
    The separate limit of [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] applies to all parties.

    Attributes:
        min_level: The lowest character level the adventure is written for.
        max_level: The highest.
        min_size: The fewest characters, or `None` when the adventure gives no number.
        max_size: The most characters, or `None` when the adventure gives no number.

    Raises:
        ValueError: If `max_level` is below `min_level`, or `max_size` is below `min_size` when
            both are given.

    Examples:
        ```python
        from osrlib.crawl.adventure import PartySpec

        party = PartySpec(min_level=1, max_level=3, min_size=6, max_size=8)
        print(party.max_level)
        # 3
        ```
    """

    model_config = ConfigDict(frozen=True)

    min_level: int = Field(ge=1)
    """The lowest character level the adventure is written for, 1 or more."""
    max_level: int = Field(ge=1)
    """The highest character level the adventure is written for, `min_level` or more. Equal to
    `min_level` for an adventure written for one level."""
    min_size: int | None = Field(default=None, ge=1)
    """The fewest characters the adventure is written for, or `None` when it gives no number."""
    max_size: int | None = Field(default=None, ge=1)
    """The most characters the adventure is written for, or `None` when it gives no number. When
    `min_size` is also given, it's `min_size` or more. This limits recruitment and the return of living player
    characters with [`Rejoin`][osrlib.crawl.commands.Rejoin]. With `None`, only the overall party limit applies."""

    @model_validator(mode="after")
    def _ranges_in_order(self) -> PartySpec:
        if self.max_level < self.min_level:
            raise ValueError("max_level must not be below min_level")
        if self.min_size is not None and self.max_size is not None and self.max_size < self.min_size:
            raise ValueError("max_size must not be below min_size")
        return self


class RefereeSection(_Model):
    """One headed section of an adventure's text for the referee, such as its background.

    A printed module opens and closes with sections for the referee: the background, a synopsis,
    notes on running the adventure, the approach to the site, and what happens afterwards. Modules
    put them in no settled order, so
    [`Adventure.referee_sections`][osrlib.crawl.adventure.Adventure.referee_sections] is a list of
    them in the author's order. Two sections can have the same `kind`, and a section that fits none
    of the kinds is `"other"`, so a converter never has to drop one or force it into the wrong
    field.

    The whole section is for the referee. osrlib never reads it, no event includes it, and no rule
    depends on it. It's in the adventure document, so a save and the referee view's
    [`RefereeView.adventure`][osrlib.crawl.views.RefereeView.adventure] have it, and the player view
    never does. The adventure's reasons to go, its hooks, stay in
    [`Adventure.hooks`][osrlib.crawl.adventure.Adventure.hooks].

    Attributes:
        kind: Which part of a module the section is.
        title: The section's heading, as the module prints it.
        text: The section's text.

    Raises:
        ValueError: If `kind` isn't one of the kinds listed for `kind`, or `text` is empty.

    Examples:
        ```python
        from osrlib.crawl.adventure import RefereeSection

        background = RefereeSection(
            kind="background",
            title="The sunken abbey",
            text="A century ago the abbey's bell tower sank into the marsh, and the monks with it.",
        )
        print(background.kind, background.title)
        # background The sunken abbey
        ```
    """

    model_config = ConfigDict(frozen=True)

    kind: Literal["background", "synopsis", "running", "approach", "aftermath", "other"] = "other"
    """Which part of a module the section is: `"background"` for the history behind the adventure,
    `"synopsis"` for a summary of the adventure or the site, `"running"` for notes on running it,
    including advice on scaling it to a stronger or weaker party, `"approach"` for the journey to the
    site, `"aftermath"` for what happens afterwards, or `"other"`, the default, for any headed
    section that fits none of these. A client can group or order the sections by kind."""
    title: str = ""
    """The section's heading, as the module prints it, like `"Running the abbey"`. Empty means the
    section has none, and a client can show its kind instead."""
    text: str = Field(min_length=1)
    """The section's text, for the referee to read. It can't be empty."""


class RosterEntry(_Model):
    """One NPC or faction in an adventure's roster, for the referee.

    A printed module often lists its NPCs, its factions, or its opposing groups in one place, with
    who each one is, what it wants, and what it knows.
    [`Adventure.roster`][osrlib.crawl.adventure.Adventure.roster] is that list. Each entry has an
    id that is unique in the roster, so a tool can find it.

    The whole roster is for the referee. osrlib never reads it, no event includes it, and no rule
    depends on it. Nothing else in the adventure refers to an entry. It's in the adventure document,
    so a save and the referee view's
    [`RefereeView.adventure`][osrlib.crawl.views.RefereeView.adventure] have it, and the player view
    never does.

    Attributes:
        id: The entry's id, unique in the roster.
        name: The NPC's or faction's name.
        kind: Whether the entry is an NPC or a faction.
        referee_notes: Who the entry is, what it wants, and what it knows.

    Raises:
        ValueError: If `id` or `name` is empty, or `kind` isn't `"npc"` or `"faction"`.

    Examples:
        ```python
        from osrlib.crawl.adventure import RosterEntry

        goblins = RosterEntry(
            id="gnaw-tooths",
            name="The Gnaw-Tooth goblins",
            kind="faction",
            referee_notes="They hold the bell tower and want the kobolds out of the drains.",
        )
        print(goblins.kind, goblins.name)
        # faction The Gnaw-Tooth goblins
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    """The entry's id, like `"gnaw-tooths"`. It can't be empty, and it has to be unique in the roster.
    Constructing an [`Adventure`][osrlib.crawl.adventure.Adventure] with two entries that share an id
    raises an error."""
    name: str = Field(min_length=1)
    """The NPC's or faction's name, for the referee to read, like `"Brother Anselm"`. It can't be
    empty."""
    kind: Literal["npc", "faction"] = "npc"
    """Whether the entry is one person, `"npc"`, the default, or a group, `"faction"`, such as a
    tribe, a band of rivals, or a cult."""
    referee_notes: str = ""
    """Who the entry is, what it wants, and what it knows, for the referee to read. Empty means you
    wrote none. Like every `referee_notes` field, it never reaches a player."""


class CharacterSpec(_Model):
    """A person the adventure can put in the party as a companion: a guide, a rescued prisoner, someone to escort.

    List each one in [`Adventure.characters`][osrlib.crawl.adventure.Adventure.characters]. Nothing happens to a
    character until a [`JoinParty`][osrlib.crawl.commands.JoinParty] names their `id`, as one of a trigger's
    consequences, as a quest's reward, or from the referee. The session then builds them, adds them at the back of
    the marching order as a companion, and reports the join. A
    [`LeaveParty`][osrlib.crawl.commands.LeaveParty] with the same id takes them out again, and the member
    patterns in [`osrlib.crawl.triggers`][osrlib.crawl.triggers] match their joining, leaving, and death.

    You state the class and the level, and as much more as the adventure says. The session builds the rest when the
    character joins, with [`generate_npc_adventurer`][osrlib.core.npc.generate_npc_adventurer] on the `npc_party`
    stream: it rolls the alignment and the ability scores you leave out, the hit dice, and a caster's memorized
    spells. A character you never join costs no draw.

    The players don't see this model. The player view never lists an adventure's characters, and it shows a
    companion only once they have joined. While the referee controls the companion, the players see what the
    party can observe, with `appears_as` in place of the class when you set it.

    Attributes:
        id: The character's id, unique among the adventure's characters.
        name: The character's name, which the players read.
        class_id: The character's class.
        level: The character's level.
        scores: The six ability scores, or `None` to roll them.
        hit_points: The hit points, or `None` for the ones the hit dice roll.
        alignment: The alignment, or `None` to roll it.
        item_ids: The gear, mundane and magic, or `None` for the class's standard kit.
        xp_share_pct: The percentage of each experience award the companion keeps.
        appears_as: The class the players see while the referee controls the companion, or `None` for the true one.

    Raises:
        ValueError: If `id` is empty, `name` is blank, `level` is below 0, `hit_points` is below 1, `scores` isn't
            the six abilities with a score from 3 to 18 each, or `xp_share_pct` is outside 0 to 100.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.crawl.adventure import CharacterSpec

        guide = CharacterSpec(
            id="marsh-guide",
            name="Brenna",
            class_id="thief",
            level=2,
            alignment=Alignment.CHAOTIC,
            item_ids=("leather", "dagger", "rope", "lantern", "oil_flask"),
            xp_share_pct=0,
            appears_as="fighter",
        )
        print(guide.name, guide.class_id, guide.level, guide.appears_as)
        # Brenna thief 2 fighter
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    """The character's id, like `"marsh-guide"`. It can't be empty, and it has to be unique among the adventure's
    characters. [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] refuses one that starts with `@`,
    which marks a party selector. [`JoinParty`][osrlib.crawl.commands.JoinParty],
    [`LeaveParty`][osrlib.crawl.commands.LeaveParty], and the member patterns name the character by it. The players
    never see it: they know the companion by the `character-NNNN` id the session gives them when they join."""
    name: str
    """The character's name, like `"Brenna"`, which the players read once the character has joined. It can't be
    blank."""
    class_id: str
    """The character's class, as the id of a built-in class, like `"fighter"`, or `"normal_human"` for a person with
    no adventuring class, such as a guide or someone the party escorts.
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports any other id, because the session
    builds the character with [`generate_npc_adventurer`][osrlib.core.npc.generate_npc_adventurer], which builds
    the built-in classes."""
    level: StrictInt = Field(default=1, ge=0)
    """The character's level, from 1 to the highest level of their class, or 0 for a normal human, who has to be
    written with level 0. `validate_adventure` reports a level outside that range. The character joins with the
    experience points of the level's threshold, which is 0 at level 0. A normal human companion who gains experience
    takes an adventuring class with [`ChooseClass`][osrlib.crawl.commands.ChooseClass], which whoever controls them
    sends."""
    scores: Annotated[Mapping[AbilityScore, StrictInt], FrozenMap] | None = None
    """The character's six ability scores, keyed by [`AbilityScore`][osrlib.core.abilities.AbilityScore], each a
    whole number from 3 to 18, or `None`, the default, to roll them 3d6 in order when the character joins. State
    all six or none. The session doesn't check them against the class's minimum scores, as it doesn't for any NPC
    adventurer."""
    hit_points: StrictInt | None = Field(default=None, ge=1)
    """The character's hit points when they join, both current and maximum, or `None`, the default, for the ones
    their hit dice roll. The session rolls the hit dice either way, so stating hit points changes no other draw."""
    alignment: Alignment | None = None
    """The character's alignment, or `None`, the default, to roll it on the SRD's NPC Adventurer Alignment table
    when the character joins."""
    item_ids: tuple[str, ...] | None = None
    """The gear the character joins with, as ids of mundane equipment (the built-in equipment and the items the
    adventure bundles) and of magic items from [`load_magic_items`][osrlib.data.load_magic_items]. `None`, the
    default, gives them their class's standard kit, which is the weapons, armour, rations, waterskin, and torches
    that `generate_npc_adventurer` gives an NPC adventurer. An empty tuple gives them nothing.

    Each id adds one lot of a mundane item, so `"arrows"` adds a quiver of 20 and `"torch"` adds 6 torches, and an
    id you list twice adds two lots. A magic item's id adds one item. The session makes it when the character
    joins, rolling what the item leaves to chance, such as a wand's charges, on
    [`TREASURE_STREAM`][osrlib.core.treasure.TREASURE_STREAM], as for a
    [`GrantItem`][osrlib.crawl.commands.GrantItem]. It arrives identified, so a cursed one has its curse revealed. A
    character with no magic items draws nothing on that stream.

    Then, in the order you list them, the character wears the first suit of armour and the first shield their class
    allows, and takes in hand each weapon their class allows while their two hands have room: a two-handed weapon
    takes both hands, any other weapon one, and a shield one. Magic armour, shields, weapons, and staves follow the
    same rules as the mundane item underneath them. They carry the rest, so a shield listed after a two-handed
    weapon goes in the pack, and so do a second suit of armour, a magic ring, and a wand.

    Because a magic item arrives identified, the players see the true name of one that a companion the referee
    controls wears or holds, such as `"Sword -1, Cursed"`. That companion's pack stays hidden.

    A companion who leaves keeps their mundane gear only. Their magic items, the ones you listed here included, pass to
    the party, so a [`LeaveParty`][osrlib.crawl.commands.LeaveParty] gives the party the sword you gave them."""
    xp_share_pct: StrictInt = Field(default=50, ge=0, le=100)
    """The percentage of each experience award the companion keeps, from 0 to 100, which becomes the
    [`xp_share_pct`][osrlib.crawl.party.CompanionRecord.xp_share_pct] of their record. The default is 50, a
    retainer's share by the SRD. Write 0 for a person the party escorts, who then takes no experience. The
    session still divides each award evenly over the living members, the companion included, so what the
    companion doesn't keep is lost."""
    appears_as: str | None = None
    """The class the players see while the referee controls the companion, as a class id from
    [`load_classes`][osrlib.data.load_classes]`()`, like `"fighter"` for a thief who poses as one. `None`, the
    default, shows the character's own class. The players see the true class once a player controls the
    companion, because that player sees the whole sheet. It has no effect at a table whose
    [`Ruleset.referee`][osrlib.core.ruleset.Ruleset.referee] is `"absent"`, where the players see every sheet. A
    [`MemberCondition`][osrlib.crawl.gates.MemberCondition] on a class reads the true class, so a gate or an act that
    opens for the companion can give the disguise away. `validate_adventure` reports an id that names no class."""

    @field_validator("name")
    @classmethod
    def _name_is_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("a character's name can't be blank")
        return value

    @field_validator("scores")
    @classmethod
    def _all_six_scores_in_range(cls, value: Mapping[AbilityScore, int] | None) -> Mapping[AbilityScore, int] | None:
        if value is None:
            return None
        missing = [ability.value for ability in AbilityScore if ability not in value]
        if missing:
            raise ValueError(f"scores must state all six abilities; missing {', '.join(missing)}")
        for ability in AbilityScore:
            score = value[ability]
            if isinstance(score, bool) or not 3 <= score <= 18:
                raise ValueError(f"the {ability.value} score must be from 3 to 18, got {score!r}")
        return value


class SettingTown(_Model):
    """Place a town on a [`Setting`][osrlib.crawl.adventure.Setting] by pairing its ID with a hex.

    Use the ID in [`AdventurePlacement.town`][osrlib.crawl.adventure.AdventurePlacement.town] to make this town
    an adventure's home base.

    Examples:
        ```python
        from osrlib.crawl.adventure import SettingTown, TownSpec

        port = SettingTown(id="ford", at="0201", town=TownSpec(name="Ash Ford"))
        print(port.town.name, port.at)
        # Ash Ford 0201
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1, pattern=r"^[^:]+$")
    """Stable ID unique among towns in this setting. Use 1 to 200 characters. Colons separate IDs in town
    keys such as `"ashvale:alder"`, so the ID can't contain one. The form `@<key>/<id>` is reserved.
    Pass this ID to [`Setting.town`][osrlib.crawl.adventure.Setting.town] to look up the town."""
    at: HexAddress
    """A [`HexAddress`][osrlib.crawl.region.HexAddress] such as `"0201"`, on dry land with a dry neighbour on the map.
    Each town needs a separate hex. A town can share its hex with a landmark or dungeon entrances."""
    town: TownSpec
    """A [`TownSpec`][osrlib.crawl.adventure.TownSpec] with the town's name, descriptions, services, prices, features,
    and hiring rules. Use setting flags and built-in items in conditions. References to an adventure's dungeons,
    characters, and custom items fail validation. Omit `travel_turns` because a placement uses hex addresses."""


class Setting(_Model):
    """A reusable hex map with towns, encounter zones, and optional monster templates.

    Start with a [`RegionSpec`][osrlib.crawl.region.RegionSpec] and at least one town. Call
    [`validate_setting`][osrlib.crawl.adventure.validate_setting] to check the map and its references.
    Store the setting separately with [`save_setting`][osrlib.persistence.save_setting] and read it with
    [`load_setting`][osrlib.persistence.load_setting]. To distribute an adventure with its map, supply both
    [`Adventure.setting`][osrlib.crawl.adventure.Adventure.setting] and
    [`Adventure.placement`][osrlib.crawl.adventure.Adventure.placement].

    Raises:
        ValueError: If a field has an invalid format, there are no towns, or dawn isn't earlier than dusk.
            As with [`Adventure`][osrlib.crawl.adventure.Adventure], parsing can also fail if many nested values
            would repeat a mapping key longer than 200 characters in error messages.

    Examples:
        ```python
        from osrlib.crawl.adventure import Setting, SettingTown, TownSpec, validate_setting
        from osrlib.crawl.region import HexSpec, RegionSpec, RouteSpec

        ashvale = Setting(
            id="ashvale",
            name="The Ashvale",
            region=RegionSpec(
                rows=("FFPHH", "FPPPH", "PPPPP"),
                legend={"F": "forest", "P": "clear", "H": "hills"},
                routes=(RouteSpec(kind="road", name="The King's Road", path=("0103", "0203", "0303", "0403", "0503")),),
                places=(HexSpec(at="0401", name="Crow Tor", landmark_range=2),),
            ),
            towns=(
                SettingTown(id="alder", at="0103", town=TownSpec(name="Alder")),
                SettingTown(id="bell", at="0503", town=TownSpec(name="Bell")),
            ),
        )
        validate_setting(ashvale)
        print(ashvale.town("bell").town.name, ashvale.region.terrain("0503").value)
        # Bell clear
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: _Key
    """Stable key for this setting, such as `"ashvale"`. Use 1 to 40 lowercase ASCII letters, digits, hyphens,
    or underscores. Start with a letter or digit. Give each setting you store a distinct key."""
    name: str
    """Title for players, up to 200 characters. Use `id` for lookups so you can rename the setting."""
    region: RegionSpec
    """The [`RegionSpec`][osrlib.crawl.region.RegionSpec] that defines the terrain, routes, named places, encounter
    zones, and starting chart. Use its hex addresses for towns and dungeon entrances."""
    towns: tuple[SettingTown, ...] = Field(min_length=1)
    """One or more [`SettingTown`][osrlib.crawl.adventure.SettingTown] entries. Give each a unique town ID and a
    distinct dry hex with a dry neighbour. Different adventures can use the same town as their home base."""
    monsters: tuple[MonsterTemplate, ...] = ()
    """Optional [`MonsterTemplate`][osrlib.core.monsters.MonsterTemplate] entries for zone tables and adventures
    placed here. Use a unique monster ID of up to 200 characters and limit each template to 20,000 characters as JSON.
    IDs must also differ from built-in monsters and monsters defined by any adventure placed here.
    Avoid the reserved `npc:` prefix and `@<key>/<id>` form. Use built-in treasure types. A disguise must
    refer to an undisguised built-in or setting monster."""
    dawn_hour: StrictInt = Field(default=6, ge=0, le=23)
    """First hour of daylight, an integer from 0 to 23 (default 6), earlier than `dusk_hour`. Placement validation
    and play use this hour in place of [`Adventure.dawn_hour`][osrlib.crawl.adventure.Adventure.dawn_hour]."""
    dusk_hour: StrictInt = Field(default=18, ge=1, le=24)
    """End of daylight, an integer from 1 to 24 (default 18), later than `dawn_hour`. Placement validation and
    play use it in place of [`Adventure.dusk_hour`][osrlib.crawl.adventure.Adventure.dusk_hour]. With dawn at 0 and
    dusk at 24, daylight never ends and triggers or quests that wait for either change fail validation."""

    @model_validator(mode="before")
    @classmethod
    def _long_keys_have_few_values(cls, data: object) -> object:
        if problem := _costly_keys_problem(data):
            raise ValueError(problem)
        return data

    @model_validator(mode="after")
    def _day_before_night(self) -> Setting:
        _check_day(self.dawn_hour, self.dusk_hour)
        return self

    def town(self, town_id: str) -> SettingTown:
        """Look up a town and its hex by ID.

        Args:
            town_id: A [`SettingTown.id`][osrlib.crawl.adventure.SettingTown.id] from this setting.

        Returns:
            The first matching [`SettingTown`][osrlib.crawl.adventure.SettingTown]. Read `at` for its address
            or `town` for its services and features.

        Raises:
            ValueError: If the setting has no town with this ID.

        Examples:
            ```python
            from osrlib.crawl.adventure import Setting, SettingTown, TownSpec
            from osrlib.crawl.region import RegionSpec

            ford = SettingTown(id="ford", at="0201", town=TownSpec(name="Ash Ford"))
            region = RegionSpec(rows=("PP",), legend={"P": "clear"})
            coast = Setting(id="coast", name="The Coast", region=region, towns=(ford,))
            print(coast.town("ford").at)
            # 0201
            ```
        """
        for town in self.towns:
            if town.id == town_id:
                return town
        raise ValueError(f"unknown town id {town_id!r}")

    @cached_property
    def _towns_by_hex(self) -> dict[str, SettingTown]:
        return {town.at: town for town in self.towns}


def _check_day(dawn_hour: int, dusk_hour: int) -> None:
    if dawn_hour >= dusk_hour:
        raise ValueError(f"dawn_hour {dawn_hour} must be earlier than dusk_hour {dusk_hour}")


class SitePlacement(_Model):
    """Mark one dungeon entrance on the map and choose when to reveal it.

    Key each site by dungeon ID in [`AdventurePlacement.dungeons`][osrlib.crawl.adventure.AdventurePlacement.dungeons].

    Raises:
        ValueError: If the address or condition is malformed, `charted` isn't a boolean, or `shown_when`
            consumes an item.

    Examples:
        ```python
        from osrlib.crawl.adventure import AdventurePlacement, SitePlacement

        cave = SitePlacement(at="0302", charted=False)
        placement = AdventurePlacement(town="ford", dungeons={"cave": cave})
        print(placement.dungeons["cave"].at)
        # 0302
        ```
    """

    model_config = ConfigDict(frozen=True)

    at: HexAddress
    """A dry [`HexAddress`][osrlib.crawl.region.HexAddress] such as `"0401"` on the map. Several dungeon entrances and
    a town can share this hex. Specify the entry cell inside the dungeon with
    [`LevelSpec.entrance`][osrlib.crawl.dungeon.LevelSpec.entrance]."""
    charted: StrictBool = True
    """Set to `True` (the default) to mark the entrance on the starting chart or `False` for discovery on arrival.
    In either case, `shown_when` can hide the entrance even on a charted hex."""
    shown_when: ConditionSpec | None = None
    """Optional [`ConditionSpec`][osrlib.crawl.gates.ConditionSpec] that must hold to reveal the entrance. Use the
    adventure's flags, items, and characters. For example, require a flag set by an informant. The condition can't
    consume an item. With `None`, only `charted` controls discovery. If the condition later fails, the entrance
    stays on the chart but the party can't enter. Its absence doesn't reveal a wrong turn."""

    @field_validator("shown_when")
    @classmethod
    def _shown_when_consumes_nothing(cls, value: ConditionSpec | None) -> ConditionSpec | None:
        if value is not None and _toll_item_ids((value,)):
            raise ValueError("a site's shown_when can't set consumes, because nothing is attempted")
        return value


class AdventurePlacement(_Model):
    """Choose an adventure's home town and dungeon entrances on a [`Setting`][osrlib.crawl.adventure.Setting] map.

    Store the placement separately to use a published adventure unchanged. Call
    [`validate_placement`][osrlib.crawl.adventure.validate_placement] with the adventure, setting, and placement.
    To include the map in the adventure document, supply both
    [`Adventure.setting`][osrlib.crawl.adventure.Adventure.setting] and
    [`Adventure.placement`][osrlib.crawl.adventure.Adventure.placement].

    Raises:
        ValueError: If the town ID or either name in a flag pair is empty, a site or condition is invalid,
            or a guide condition consumes an item.

    Examples:
        ```python
        from osrlib.crawl.adventure import AdventurePlacement, SitePlacement
        from osrlib.crawl.gates import FlagEqualsCondition

        placement = AdventurePlacement(
            town="alder",
            dungeons={
                "mine": SitePlacement(at="0401"),
                "vault": SitePlacement(at="0205", shown_when=FlagEqualsCondition(key="map_found", value=True)),
            },
            flags={"idol_returned": "alder_grateful"},
        )
        print(placement.dungeons["mine"].at)
        # 0401
        ```
    """

    model_config = ConfigDict(frozen=True)

    town: str = Field(min_length=1)
    """ID of the [`SettingTown`][osrlib.crawl.adventure.SettingTown] to use as home base, such as `"alder"`.
    [`home_town`][osrlib.crawl.adventure.home_town] adds the adventure's town features and named candidates for hire.
    The adventure's entries take precedence when IDs match. If it adds candidates, the town must offer a hiring
    hall and have at most 100 distinct candidates after merging."""
    dungeons: Annotated[Mapping[str, SitePlacement], FrozenMap] = FrozenMap()
    """Map each [`DungeonSpec.id`][osrlib.crawl.dungeon.DungeonSpec.id] to one
    [`SitePlacement`][osrlib.crawl.adventure.SitePlacement]. Omit a dungeon to give it no overland entrance, for
    example if a tunnel from another dungeon leads there. The default empty mapping places no entrances."""
    flags: Annotated[Mapping[Annotated[str, Field(min_length=1)], Annotated[str, Field(min_length=1)]], FrozenMap] = (
        FrozenMap()
    )
    """Map adventure flag keys to setting flag keys, for example `{"idol_returned": "alder_grateful"}`.
    Use a distinct setting key for each adventure key. Both keys must be 1 to 200 characters and can't have the
    reserved form `@<key>/<id>`. Use the setting key in town and zone conditions defined in the setting. Omit the
    mapping to share no flags."""
    guided_when: tuple[ConditionSpec, ...] = ()
    """A sequence of [`ConditionSpec`][osrlib.crawl.gates.ConditionSpec] checks for a reliable guide. All must
    hold for the party to count as guided and avoid losing direction. Use the adventure's flags, items, or characters.
    Gaining a guide outdoors also restores a lost party's bearings. Conditions can't consume items.
    The default empty tuple gives the party no guide."""

    @field_validator("guided_when")
    @classmethod
    def _guided_when_consumes_nothing(cls, value: tuple[ConditionSpec, ...]) -> tuple[ConditionSpec, ...]:
        if _toll_item_ids(value):
            raise ValueError("guided_when can't set consumes, because nothing is attempted")
        return value


class Adventure(_Model):
    """The frozen document that defines a town, dungeons, and optional content for a game.

    Supply a [`TownSpec`][osrlib.crawl.adventure.TownSpec] and at least one
    [`DungeonSpec`][osrlib.crawl.dungeon.DungeonSpec] unless you bundle a
    [`Setting`][osrlib.crawl.adventure.Setting] and
    [`AdventurePlacement`][osrlib.crawl.adventure.AdventurePlacement].
    A bundled adventure still needs a town, but it can omit dungeons entirely.
    [`GameSession.new`][osrlib.crawl.session.GameSession.new] validates the adventure, assigns party member IDs,
    combines the monster catalogs, and sets up quest state.

    Every model in the tree is a pydantic model with keyword arguments, so you can write an
    adventure as Python calls, generate it from your own file format, or round-trip it through
    JSON with pydantic's `model_dump_json` and `model_validate_json`. osrlib has no function that
    reads an adventure from a file.

    Attributes:
        name: The adventure's title.
        description: Text describing the adventure.
        hooks: Reasons a party might take the adventure on.
        author: One line of credit for whoever wrote or produced the adventure.
        based_on: One line that says what the adventure is based on.
        license_notice: The license text or notice that travels with the document.
        document_version: The author's version of the document.
        cover: The relative file name of the cover picture.
        party: The party the adventure is written for, if it gives one.
        referee_sections: The headed sections of text for the referee, in the author's order.
        roster: The NPCs and factions the referee reads about.
        town: The base town.
        dungeons: The dungeons, at least one unless the adventure bundles a setting.
        monsters: Monster templates the adventure adds.
        items: Item templates the adventure adds.
        spells: Spell templates the adventure adds.
        triggers: What happens when something happens in play.
        quests: What the party is trying to do.
        characters: The people who can join the party as companions.
        start_hour: The hour at which a new party starts its clock.
        dawn_hour: The hour day begins.
        dusk_hour: The hour night begins.
        setting: Optional map, towns, and monsters bundled with the adventure.
        placement: Home town and dungeon sites, required exactly when you supply a setting.

    Raises:
        ValueError: If two dungeons have the same `id`, two roster entries have the same `id`, or
            `dawn_hour` isn't earlier than `dusk_hour`. Also if there's no dungeon and no `setting`, or only one of
            `setting` and `placement` is set. Also if `author`, `based_on`, or
            `document_version` has a line break or is longer than 500 characters, or `cover` isn't a plain
            relative path. Also if the adventure has a mapping, such as a level's `edges`, with a key of more
            than 200 characters and many values under it, because every error about one of those values would
            repeat the key.

    Examples:
        ```python
        from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
        from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec
        from osrlib.data import load_equipment, load_monsters

        # Two cells joined west to east, entered at the west end.
        corridor = LevelSpec(number=1, width=2, height=1, entrance=(0, 0), edges={"1,0:west": Edge(kind=EdgeKind.OPEN)})
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(corridor,))
        adventure = Adventure(
            name="A First Delve",
            town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}),
            dungeons=(crypt,),
        )
        validate_adventure(adventure, load_monsters(), load_equipment())

        print(adventure.dungeon("crypt").level(1).entrance)
        # (0, 0)
        ```
    """

    model_config = ConfigDict(frozen=True)

    name: str
    """The adventure's title. The players may read it before play and during it."""
    description: str = ""
    """Text describing the adventure. The players may read it before play and during it, and it's the text
    to show for the adventure in a list of adventures to choose from. The player view has it as
    [`PlayerView.adventure_description`][osrlib.crawl.views.PlayerView.adventure_description]."""
    hooks: tuple[str, ...] = ()
    """The reasons a party might take the adventure on, as free-form strings, like a rumour in the
    tavern or a patron's offer. The players may read them before play and during it, so a hook says why
    to go and never how the adventure ends. Write what only the referee may know, such as which rumour is
    false, in `referee_sections`. osrlib never reads the hooks, and the player view doesn't include them:
    a client finds them in the adventure document."""
    author: str = Field(default="", max_length=500)
    """One line of credit for whoever wrote or produced the adventure, like `"Written by Orla Finch"`.
    Anyone may read it. It can't contain a line break or a control character, or be longer than 500
    characters. Empty means the document gives none. osrlib never reads it."""
    based_on: str = Field(default="", max_length=500)
    """One line that says what the adventure is based on, like `"Adapted from the author's 2019 zine"`. Anyone may
    read it. It can't contain a line break or a control character, or be longer than 500 characters. Empty means
    the document gives none. osrlib never reads it.

    If the source is published under a license, check what the license lets you say about it. The Open
    Game License, for one, restricts the use of a publisher's trademarks and other product identity."""
    license_notice: str = ""
    """The license text or notice that has to travel with the document, as free text with line breaks and no
    limit on its length, such as the complete Section 15 copyright notice of the Open Game License. Anyone
    may read it, so show it wherever you show the credit. A line break is a newline, with or without a carriage
    return before it. The model raises `ValueError` for any other control character but a tab, and for a carriage
    return on its own, and keeps the text as you wrote it. Empty means the document gives none. osrlib never
    reads it, and it doesn't check that a document has the notice its contents need."""
    document_version: str = Field(default="", max_length=500)
    """The author's version of this document, like `"1.2"` or `"2026-12-01"`, so a person can tell two
    editions of one adventure apart. Anyone may read it. It's one line in any form the author likes, up to
    500 characters with no control character, and osrlib never reads or compares it. Empty means the document gives
    none.

    It isn't the `schema_version` or the `engine_version` that
    [`stamp_document`][osrlib.versioning.stamp_document] writes around a document, which say how to read
    the document and which osrlib wrote it."""
    cover: str = Field(default="", max_length=255)
    """The file name of the adventure's cover picture, relative to the document's folder, like `"cover.png"`
    or `"art/cover.png"`. Anyone may see the picture. Empty means the adventure has none.

    The document contains only the name, never the picture, and osrlib never opens the file. Your client
    finds the file beside the document, and a host that stores documents alone has no picture to show.

    The name has to be a plain relative path of up to 255 printable characters, with a forward slash between
    folders. The model raises `ValueError` for an absolute path, a `.` or `..` segment or another made only of
    dots and spaces, an empty segment, a backslash, or a colon, which rules out a drive letter and a URL. The
    name isn't URL-encoded, so encode it before you put it in a link."""
    party: PartySpec | None = None
    """The levels and number of characters the adventure is written for, or `None` when it
    doesn't give one. Pass it to
    [`generate_party`][osrlib.crawl.party_generation.generate_party] to roll a party that suits the
    adventure. During play, its `max_size` limits how many player characters the players can enrol. See
    [`PartySpec`][osrlib.crawl.adventure.PartySpec]."""
    referee_sections: tuple[RefereeSection, ...] = ()
    """The adventure's headed sections of text for the referee, in the author's order: the
    background, a synopsis, notes on running it, the approach to the site, what happens afterwards,
    and any other section a module prints. See
    [`RefereeSection`][osrlib.crawl.adventure.RefereeSection].

    They're for the referee alone, before play and during it.
    osrlib never reads them, and the player view never includes them. A client finds them in the
    adventure document, or in the referee view's
    [`RefereeView.adventure`][osrlib.crawl.views.RefereeView.adventure]. Put text the players read in
    `description` instead."""
    roster: tuple[RosterEntry, ...] = ()
    """The adventure's NPCs and factions, for the referee, each with an id that is unique in the
    roster. See [`RosterEntry`][osrlib.crawl.adventure.RosterEntry].

    osrlib never reads it, and the player view never includes it. A client finds it in the
    adventure document, or in the referee view's
    [`RefereeView.adventure`][osrlib.crawl.views.RefereeView.adventure]."""
    town: TownSpec
    """Required [`TownSpec`][osrlib.crawl.adventure.TownSpec] for the base town. When placing the adventure on a
    map, [`home_town`][osrlib.crawl.adventure.home_town] uses this town's features and named candidates for hire
    and the setting town's name, descriptions, services, prices, and hiring rules."""
    dungeons: tuple[DungeonSpec, ...] = ()
    """Give each [`DungeonSpec`][osrlib.crawl.dungeon.DungeonSpec] a distinct ID and at least one level with an
    entrance. You can omit dungeons only if you bundle a setting and placement. Versions before 3.2 require at least
    one dungeon."""
    monsters: tuple[MonsterTemplate, ...] = ()
    """[`MonsterTemplate`][osrlib.core.monsters.MonsterTemplate]s the adventure adds to the built-in
    catalog. In the sessions that play this adventure, they work everywhere a monster template id
    does: keyed encounters, [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters], wandering tables
    on a level, and listening at doors.

    Use IDs distinct from built-in monsters and all other bundled monsters, including those in
    [`Setting.monsters`][osrlib.crawl.adventure.Setting.monsters].
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports a repeated id instead
    of letting one template replace the other, because the template id in a
    session's events has to refer to one monster. Each treasure type letter in a bundled template's
    `treasure` has to be a B/X treasure type, `A` to `V`, and `validate_adventure` reports one that
    isn't. The players are never shown a bundled template's
    [`intro`][osrlib.core.monsters.MonsterTemplate.intro], which is for the referee. They're shown its
    [`player_intro`][osrlib.core.monsters.MonsterTemplate.player_intro]. The guide
    [Authoring custom classes, spells, monsters, and items](https://mmacy.github.io/osrlib-python/guides/authoring-custom-content/)
    covers writing a monster template."""
    items: tuple[ItemTemplate, ...] = ()
    """[`ItemTemplate`][osrlib.core.items.ItemTemplate]s the adventure adds to the built-in equipment
    catalog: weapons, armour, gear, and ammunition. In the sessions that play this adventure, they
    work everywhere an authored item id does: treasure caches, `has_item` gates,
    [`GrantItem`][osrlib.crawl.commands.GrantItem], and picking up a drop pile. An item instance
    includes its template, so a bundled item can be given, equipped, and dropped like any other.

    A bundled id can't be the same as an id in the equipment catalog, the magic-item catalog, or
    another bundled item, because one item id has to mean one thing in a session. The town shop
    doesn't sell bundled items. It sells only the built-in equipment."""
    spells: tuple[SpellTemplate, ...] = ()
    """[`SpellTemplate`][osrlib.core.spells.SpellTemplate]s the adventure adds to the built-in spell
    catalog. In the sessions that play this adventure, they work everywhere a spell id does:
    [`PrepareSpells`][osrlib.crawl.commands.PrepareSpells],
    [`LearnSpell`][osrlib.crawl.commands.LearnSpell], [`CastSpell`][osrlib.crawl.commands.CastSpell],
    and a `cast` declaration in a battle. A caster can prepare and cast a bundled spell when the
    spell's `spell_list` is the list of the caster's class, as for a built-in spell.
    [`GameSession.effective_spells`][osrlib.crawl.session.GameSession.effective_spells] is the catalog
    the session looks them up in.

    A bundled id can't be the same as a built-in spell id or another bundled id, because a spell id
    on a character and in a session's events has to refer to one spell.
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports a repeated id instead of
    letting one template replace the other.

    To give a new caster a bundled spell in their first spell book, pass a catalog with the same
    spells to [`create_character`][osrlib.core.character.create_character] as `spell_catalog`. The
    spells on a scroll that treasure rolls, and the spells of an NPC adventurer, come from the
    built-in catalog only. The guide
    [Authoring custom classes, spells, monsters, and items](https://mmacy.github.io/osrlib-python/guides/authoring-custom-content/)
    covers writing a spell and bundling it."""
    triggers: tuple[TriggerSpec, ...] = ()
    """The adventure's [`TriggerSpec`][osrlib.crawl.triggers.TriggerSpec]s: what happens when
    something happens in play. Triggers that match the same event fire in the order of this tuple.

    Triggers do nothing by themselves. To play them, register an
    [`Interpreter`][osrlib.crawl.interpreter.Interpreter] on the session. An adventure with no
    triggers plays the same whether or not one is registered. See the guide
    [Gates, triggers, and quests](https://mmacy.github.io/osrlib-python/guides/gates-triggers-quests/)."""
    quests: tuple[QuestSpec, ...] = ()
    """The adventure's [`QuestSpec`][osrlib.crawl.quests.QuestSpec]s: what the party is trying to do.
    When [`GameSession.new`][osrlib.crawl.session.GameSession.new] creates the session, it sets up
    the state of each quest in this order, and it goes
    through the quests in this order whenever it checks them.

    The session keeps quest state apart from trigger state, so quest ids and trigger ids don't
    clash, and a quest can have the same id as a trigger."""
    characters: tuple[CharacterSpec, ...] = ()
    """The people who can join the party as companions, each with an id that is unique in this tuple. See
    [`CharacterSpec`][osrlib.crawl.adventure.CharacterSpec].

    A character does nothing until a [`JoinParty`][osrlib.crawl.commands.JoinParty] names them: one of a
    trigger's consequences, a quest's reward, or a referee's command. To put a prisoner in a room, key a monster
    there, and have the trigger that frees them send an
    [`EndEncounter`][osrlib.crawl.commands.EndEncounter] and then the `JoinParty`.

    The players never see this list. The player view includes a character only once they have joined, and the
    referee finds the list in the adventure document, or in the referee view's
    [`RefereeView.adventure`][osrlib.crawl.views.RefereeView.adventure]. A serialized adventure leaves the key out
    when the tuple is empty, so an adventure with no characters serializes as it did before the field existed."""
    start_hour: StrictInt = Field(default=8, ge=0, le=23)
    """The hour at round zero for a new party, from 0 (midnight) to 23. Defaults to 8 a.m.

    When you start with a [`PartyState`][osrlib.crawl.states.PartyState], the party's
    [`start_hour`][osrlib.crawl.states.PartyState.start_hour] takes precedence. A day ends every 24 hours
    from that starting hour. That's when the party eats rations and monsters regain daily abilities.
    Read the current hour from [`GameSession.hour`][osrlib.crawl.session.GameSession.hour] or
    [`PlayerView.hour`][osrlib.crawl.views.PlayerView.hour]."""
    dawn_hour: StrictInt = Field(default=6, ge=0, le=23)
    """First hour of daylight, an integer from 0 to 23 (default 6), earlier than `dusk_hour`. Daylight lasts from
    this hour up to `dusk_hour`. See [`PlayerView.daytime`][osrlib.crawl.views.PlayerView.daytime] for the current
    light. On a map, validation and play use [`Setting.dawn_hour`][osrlib.crawl.adventure.Setting.dawn_hour] instead."""
    dusk_hour: StrictInt = Field(default=18, ge=1, le=24)
    """First hour of night, an integer from 1 to 24 (default 18), later than `dawn_hour`. Use 24 for daylight
    until midnight. With dawn at 0 and dusk at 24, a [`DawnDuskPattern`][osrlib.crawl.triggers.DawnDuskPattern]
    can never match and fails validation. On a map, validation and play use
    [`Setting.dusk_hour`][osrlib.crawl.adventure.Setting.dusk_hour] instead."""
    setting: Setting | None = None
    """Optional [`Setting`][osrlib.crawl.adventure.Setting] to distribute with this adventure. Supply
    [`placement`][osrlib.crawl.adventure.Adventure.placement] with it. Both fields default to `None` and disappear
    from serialized adventures when unset.

    [`GameSession.new`][osrlib.crawl.session.GameSession.new] plays the adventure on this map unless it's given another
    one. Versions before 3.2 ignore the map and require at least one dungeon."""
    placement: AdventurePlacement | None = None
    """The [`AdventurePlacement`][osrlib.crawl.adventure.AdventurePlacement] for the bundled
    [`setting`][osrlib.crawl.adventure.Adventure.setting]. Supply both fields or omit both. To place an unchanged
    adventure separately, pass the pair to [`validate_placement`][osrlib.crawl.adventure.validate_placement]."""

    @model_serializer(mode="wrap")
    def _omit_empty_fields(self, handler: SerializerFunctionWrapHandler):
        # An adventure that leaves one of these fields empty serializes as it did before the field existed, so a
        # save of a game that doesn't use it doesn't change. The method has no return annotation on purpose: pydantic
        # builds the serialization JSON schema of a model with a wrap serializer from that annotation, so
        # `-> dict[str, Any]` would replace the schema's properties with a bare object, and with none it keeps the
        # schema the fields give.
        dumped = handler(self)
        for name in (
            "characters",
            "author",
            "based_on",
            "license_notice",
            "document_version",
            "cover",
            "setting",
            "placement",
        ):
            if not getattr(self, name):
                dumped.pop(name, None)
        return dumped

    @model_validator(mode="before")
    @classmethod
    def _long_keys_have_few_values(cls, data: object) -> object:
        # A caller parses an adventure with pydantic's own methods, so the refusal has to be part of the model.
        if problem := _costly_keys_problem(data):
            raise ValueError(problem)
        return data

    @field_validator("author", "based_on", "document_version")
    @classmethod
    def _one_line(cls, value: str) -> str:
        if value.splitlines() not in ([], [value]):
            raise ValueError("must be one line, with no line break")
        if _has_control_character(value):
            raise ValueError("must not contain a control character, such as a tab or an escape")
        return value

    @field_validator("license_notice")
    @classmethod
    def _no_control_characters(cls, value: str) -> str:
        if _has_control_character(value.replace("\r\n", "").replace("\n", "").replace("\t", "")):
            raise ValueError(
                "must not contain a control character other than a newline, a carriage return directly before a "
                "newline, or a tab"
            )
        return value

    @field_validator("cover")
    @classmethod
    def _cover_is_a_relative_path(cls, value: str) -> str:
        if not value:
            return value
        # A segment of dots and spaces alone is refused with "..", because Windows drops trailing dots and spaces.
        plain = value.isprintable() and not any(mark in value for mark in "\\:")
        if not plain or any(not segment.strip(" .") for segment in value.split("/")):
            raise ValueError(
                "cover must be the relative name of a file beside the document, such as 'cover.png', with no "
                f"leading slash, '..' segment, backslash, or colon, got {value!r}"
            )
        return value

    @model_validator(mode="after")
    def _dungeon_ids_unique(self) -> Adventure:
        ids = [dungeon.id for dungeon in self.dungeons]
        if len(set(ids)) != len(ids):
            raise ValueError("dungeon ids must be unique")
        return self

    @model_validator(mode="after")
    def _roster_ids_unique(self) -> Adventure:
        ids = [entry.id for entry in self.roster]
        if len(set(ids)) != len(ids):
            raise ValueError("roster ids must be unique")
        return self

    @model_validator(mode="after")
    def _day_before_night(self) -> Adventure:
        _check_day(self.dawn_hour, self.dusk_hour)
        return self

    @model_validator(mode="after")
    def _somewhere_to_go(self) -> Adventure:
        if (self.setting is None) != (self.placement is None):
            raise ValueError("an adventure bundles a setting and its placement together, and this one has only one")
        if not self.dungeons and self.setting is None:
            raise ValueError("an adventure needs at least one dungeon, unless it bundles a setting")
        return self

    @model_validator(mode="after")
    def _dawn_and_dusk_come(self) -> Adventure:
        # The hours of a bundled setting override these, and `validate_adventure` checks the clauses against those.
        if self.setting is None:
            for problem in self._waits_for_no_dawn(self.dawn_hour, self.dusk_hour):
                raise ValueError(problem)
        return self

    def _waits_for_no_dawn(self, dawn_hour: int, dusk_hour: int) -> Iterator[str]:
        """Report clauses that require a change between day and night in perpetual daylight.

        A day from hour 0 to 24 has neither, so the clause could never match.
        """
        if dawn_hour % 24 != dusk_hour % 24:
            return
        for (owner, *ids), pattern in self._patterns():
            if isinstance(pattern, DawnDuskPattern):
                yield (
                    f"{owner.format(*ids)} waits for {pattern.moment}, and a day from dawn_hour {dawn_hour} to "
                    f"dusk_hour {dusk_hour} has neither dawn nor dusk"
                )

    def _patterns(self) -> list[tuple[tuple[str, ...], TriggerPattern]]:
        """Every authored pattern with the clause that holds it, in document order.

        The triggers' patterns come first, then each quest's activation and failure, and each objective's completion and
        reveal. A clause is a format string and the ids that go into it. An error puts it together, because this runs
        before anything has checked the length of an id, and each objective's clause has the quest's id in it.
        """
        clauses: list[tuple[tuple[str, ...], TriggerPattern]] = [
            (("trigger {!r}", trigger.id), trigger.when) for trigger in self.triggers
        ]
        for quest in self.quests:
            if quest.activation is not None:
                clauses.append((("quest {!r} activation", quest.id), quest.activation.pattern))
            if quest.failure is not None:
                clauses.append((("quest {!r} failure", quest.id), quest.failure.pattern))
            for objective in quest.objectives:
                clauses.append((("quest {!r} objective {!r}", quest.id, objective.id), objective.when.pattern))
                if objective.reveal_when is not None:
                    clauses.append(
                        (("quest {!r} objective {!r} reveal", quest.id, objective.id), objective.reveal_when.pattern)
                    )
        return clauses

    def dungeon(self, dungeon_id: str) -> DungeonSpec:
        """Return the dungeon with `dungeon_id`.

        Use it to look up the dungeon that an id from a command, an event, or a
        [`PartyLocation`][osrlib.crawl.dungeon.PartyLocation] refers to. Then call
        [`DungeonSpec.level`][osrlib.crawl.dungeon.DungeonSpec.level] to get a level.

        Args:
            dungeon_id: The dungeon's `id`.

        Returns:
            The dungeon.

        Raises:
            ValueError: If no dungeon has that id. The message includes the id.
        """
        for dungeon in self.dungeons:
            if dungeon.id == dungeon_id:
                return dungeon
        raise ValueError(f"unknown dungeon id {dungeon_id!r}")

    def character(self, character_ref: str) -> CharacterSpec:
        """Return the character with the id `character_ref`.

        Use it to look up the person a [`JoinParty`][osrlib.crawl.commands.JoinParty], a
        [`LeaveParty`][osrlib.crawl.commands.LeaveParty], or a member pattern names. The two commands look
        characters up with this method, so the session refuses one whose id this method can't find.

        Args:
            character_ref: The character's [`id`][osrlib.crawl.adventure.CharacterSpec.id] in
                [`characters`][osrlib.crawl.adventure.Adventure.characters].

        Returns:
            The character. When two share the id, which
            [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports, it's the first.

        Raises:
            ValueError: If no character has that id. The message includes the id.
        """
        for character in self.characters:
            if character.id == character_ref:
                return character
        raise ValueError(f"unknown character id {character_ref!r}")

    def quest(self, quest_id: str) -> QuestSpec:
        """Return the quest with `quest_id`.

        Call it to show a quest's objectives and rewards next to the state the session keeps for it.
        The quest commands look up quest ids with this method, so the session refuses a quest command
        with an id that this method can't find.

        Args:
            quest_id: The quest's `id`.

        Returns:
            The quest.

        Raises:
            ValueError: If no quest has that id. The message includes the id.
        """
        for quest in self.quests:
            if quest.id == quest_id:
                return quest
        raise ValueError(f"unknown quest id {quest_id!r}")


class _BundleConflicts(NamedTuple):
    """The bundled ids that composing a catalog skipped, sorted by why."""

    built_in: tuple[str, ...] = ()
    """Each bundled id that is already a built-in id, once."""
    repeated: tuple[str, ...] = ()
    """Each bundled id that an earlier entry of the same bundle already has, once."""

    def lines(self, kind: str) -> list[str]:
        """Return one error line per skipped id, where `kind` is `"monster"`, `"item"`, or `"spell"`."""
        return [f"bundled {kind} id {bundled_id!r} collides with the catalog" for bundled_id in self.built_in] + [
            f"bundled {kind} id {bundled_id!r} appears more than once in the bundle" for bundled_id in self.repeated
        ]


def _sort_bundle[Template: MonsterTemplate | ItemTemplate | SpellTemplate](
    bundle: tuple[Template, ...], built_in: set[str]
) -> tuple[list[Template], _BundleConflicts]:
    """Split a bundle into the templates a session uses and the ids it skips.

    A template whose id is built in is skipped, and so is each later template with the id of an
    earlier one. The first template with an id is the one a session uses.
    """
    accepted: list[Template] = []
    bundled: set[str] = set()
    # Dictionaries rather than lists, so a bundle with many skipped ids still takes one look at each template.
    clashes: dict[str, None] = {}
    repeats: dict[str, None] = {}
    for template in bundle:
        if template.id in built_in:
            clashes[template.id] = None
        elif template.id in bundled:
            repeats[template.id] = None
        else:
            bundled.add(template.id)
            accepted.append(template)
    return accepted, _BundleConflicts(built_in=tuple(clashes), repeated=tuple(repeats))


def _effective_monsters(
    bundle: tuple[MonsterTemplate, ...], base: MonsterCatalog
) -> tuple[MonsterCatalog, _BundleConflicts]:
    """Add bundled monsters to the base catalog, retaining the first template for each ID.

    Return skipped IDs separately so validators can report conflicts alongside other problems. An empty bundle
    reuses the base catalog.
    """
    if not bundle:
        return base, _BundleConflicts()
    accepted, conflicts = _sort_bundle(bundle, {template.id for template in base.monsters})
    return MonsterCatalog(monsters=(*base.monsters, *accepted)), conflicts


def _bundled_monsters(adventure: Adventure) -> tuple[MonsterTemplate, ...]:
    """Return the monsters an adventure adds to the built-in ones, with those of the setting it bundles first."""
    return adventure.monsters if adventure.setting is None else (*adventure.setting.monsters, *adventure.monsters)


def _effective_equipment(adventure: Adventure, base: EquipmentCatalog) -> tuple[EquipmentCatalog, _BundleConflicts]:
    """Compose the base equipment catalog with the adventure's bundled templates, first occurrence winning.

    Works like `_effective_monsters`, with one wider rule: an item id refers to one thing per session, so a
    bundled id collides with the built-in magic-item ids as well as with the four equipment lists. The
    function skips conflicting ids before it builds the catalog rather than after, because
    `EquipmentCatalog`'s uniqueness validator raises a bare `ValueError` and a content problem needs a
    typed one. `treasure_weights` is an encumbrance table rather than item identity, so it passes
    through untouched and its ids fall outside the rule. An empty bundle returns the base catalog
    object itself, so an adventure that bundles nothing copies nothing.
    """
    return _with_equipment(adventure.items, base)


def _equipment_ids(catalog: EquipmentCatalog) -> set[str]:
    """Return the id of every item in an equipment catalog."""
    return {item.id for item in (*catalog.weapons, *catalog.armour, *catalog.gear, *catalog.ammunition)}


def _with_equipment(
    items: tuple[ItemTemplate, ...], base: EquipmentCatalog
) -> tuple[EquipmentCatalog, _BundleConflicts]:
    """Extend an equipment catalog with the non-conflicting definitions in `items`."""
    if not items:
        return base, _BundleConflicts()
    built_in = _equipment_ids(base) | {template.id for template in load_magic_items().items}
    accepted, conflicts = _sort_bundle(items, built_in)
    weapons: list[WeaponTemplate] = []
    armour: list[ArmourTemplate] = []
    gear: list[GearTemplate] = []
    ammunition: list[AmmunitionTemplate] = []
    for template in accepted:
        if isinstance(template, WeaponTemplate):
            weapons.append(template)
        elif isinstance(template, ArmourTemplate):
            armour.append(template)
        elif isinstance(template, GearTemplate):
            gear.append(template)
        else:
            ammunition.append(template)
    effective = EquipmentCatalog(
        weapons=(*base.weapons, *weapons),
        armour=(*base.armour, *armour),
        gear=(*base.gear, *gear),
        ammunition=(*base.ammunition, *ammunition),
        treasure_weights=base.treasure_weights,
    )
    return effective, conflicts


def _effective_spells(adventure: Adventure, base: SpellCatalog) -> tuple[SpellCatalog, _BundleConflicts]:
    """Compose the base spell catalog with the adventure's bundled templates, first occurrence winning.

    Works like `_effective_monsters`: the bundled spells follow the base catalog's, in bundle order, and
    an empty bundle returns the base catalog object itself.
    """
    if not adventure.spells:
        return base, _BundleConflicts()
    accepted, conflicts = _sort_bundle(adventure.spells, {template.id for template in base.spells})
    return SpellCatalog(spells=(*base.spells, *accepted)), conflicts


class _ById[Entry]:
    """What a catalog's `get` answers, from one look at the catalog.

    A catalog's own `get` goes through its entries each time. That suits a command, and not a document that names as
    many templates as it bundles.
    """

    def __init__(self, entries: Iterable[tuple[str, Entry]]) -> None:
        self._entries = _first_by_id(entries)

    def __contains__(self, entry_id: str) -> bool:
        return entry_id in self._entries

    def get(self, entry_id: str, /) -> Entry:
        """Return the entry with the id. Raises `ValueError` when no entry has it, as a catalog does."""
        entry = self._entries.get(entry_id)
        if entry is None:
            raise ValueError(f"unknown id {entry_id!r}")
        return entry


def _first_by_id[Key, Entry](entries: Iterable[tuple[Key, Entry]]) -> dict[Key, Entry]:
    """Return a dictionary in which the first entry with a key wins, as it does in a search from the start."""
    found: dict[Key, Entry] = {}
    for key, entry in entries:
        found.setdefault(key, entry)
    return found


class _Label:
    """The name of an area or a feature in an error line, like `crypt level 1: area 'pit'`.

    A validation checks every area and feature of a document and reports few of them, so the text is put together only
    when an error line has it.
    """

    __slots__ = ("_item_id", "_kind", "_owner")

    def __init__(self, owner: str, kind: str, item_id: str) -> None:
        self._owner = owner
        self._kind = kind
        self._item_id = item_id

    def __str__(self) -> str:
        return f"{self._owner}: {self._kind} {self._item_id!r}"


class _LevelReferences:
    """What the rest of a document can name on one level, each collected the first time something asks for it."""

    def __init__(self, level: LevelSpec) -> None:
        self.level = level

    @cached_property
    def areas(self) -> dict[str, AreaSpec]:
        return _first_by_id((area.id, area) for area in self.level.areas)

    @cached_property
    def features(self) -> dict[str, FeatureSpec]:
        """The level's own features and then its areas', which is the order that settles a repeated id."""
        return _first_by_id((feature.id, feature) for feature in _features_on(self.level))

    @cached_property
    def _areas_by_cell(self) -> dict[Position, AreaSpec]:
        return _first_by_id((cell, area) for area in self.level.areas for cell in area.cells)

    def area_at(self, cell: Position) -> AreaSpec | None:
        """Answer as [`LevelSpec.area_at`][osrlib.crawl.dungeon.LevelSpec.area_at] does."""
        return self._areas_by_cell.get(cell)

    @cached_property
    def transitions_hidden(self) -> dict[tuple[tuple[int | None, int | None], bool, Direction | None], bool]:
        """Whether any transition at a place is hidden, by its cell, whether it's a passage, and its side.

        A cell is typed as [`SetHiddenState`][osrlib.crawl.commands.SetHiddenState] states one.
        """
        hidden: dict[tuple[tuple[int | None, int | None], bool, Direction | None], bool] = {}
        for transition in self.level.transitions:
            place = (transition.position, transition.kind == "passage", transition.side)
            hidden[place] = hidden.get(place, False) or transition.hidden
        return hidden


class _Placed(NamedTuple):
    """A map that an adventure is on, with its home town there as it is in play."""

    setting: Setting
    home_id: str
    home: TownSpec

    @property
    def towns(self) -> dict[str, TownSpec]:
        """The towns of the map as they are in play, by id."""
        return {**{town.id: town.town for town in self.setting.towns}, self.home_id: self.home}


class _References:
    """Everything that a reference in an adventure can name, for the checks of one validation.

    Build one for each validation and pass it to every check. Each set is collected the first time a check asks for it,
    and once however many references the document has, so that the time of a validation grows with the size of the
    document. A check that goes through the adventure for each reference makes it grow with the square instead, so give
    this class a member for whatever a new check needs.
    """

    def __init__(
        self,
        adventure: Adventure,
        monsters: MonsterCatalog,
        equipment: EquipmentCatalog,
        magic: MagicItemCatalog,
        spells: SpellCatalog,
        placed: _Placed | None = None,
    ) -> None:
        """Take the adventure, the effective catalogs, the built-in entries plus the bundled ones, and any map."""
        self.adventure = adventure
        self.placed = placed
        self.home = adventure.town if placed is None else placed.home
        self.monsters = _ById((template.id, template) for template in monsters.monsters)
        self.equipment = _ById(
            (template.id, template)
            for template in (*equipment.weapons, *equipment.armour, *equipment.gear, *equipment.ammunition)
        )
        self.magic = _ById((template.id, template) for template in magic.items)
        self.spells = _ById((template.id, template) for template in spells.spells)

    @cached_property
    def valuable_sites(self) -> list[tuple[str, str]]:
        return _authored_valuables(self.adventure)

    @cached_property
    def valuables(self) -> frozenset[str]:
        """The authored valuable ids, as `_valuable_ids` returns them."""
        return frozenset(valuable_id for _, valuable_id in self.valuable_sites)

    @cached_property
    def laid_modifiers(self) -> set[str]:
        return _laid_modifier_ids(self.adventure)

    @cached_property
    def characters(self) -> frozenset[str]:
        return frozenset(character.id for character in self.adventure.characters)

    @cached_property
    def towns(self) -> dict[str | None, dict[str, FeatureSpec]]:
        """The features of each town by id, by the town's id. The home town is also under `None`."""
        towns: dict[str | None, TownSpec] = {None: self.home}
        if self.placed is not None:
            towns.update(self.placed.towns)
        return {town_id: _first_by_id((one.id, one) for one in town.features) for town_id, town in towns.items()}

    def is_unknown_home(self, town_id: str | None) -> bool:
        """Whether a reference is to the home town, and the placement names one that isn't on the map.

        The placement's own error says so, and which features the town has is anyone's guess.
        """
        if self.placed is None or town_id not in (None, self.placed.home_id):
            return False
        return all(town.id != self.placed.home_id for town in self.placed.setting.towns)

    @cached_property
    def home_buys_treasure(self) -> bool:
        return TownServiceKind.TREASURE_BUYER in self.home.service_kinds

    @cached_property
    def dungeons(self) -> dict[str, dict[int, _LevelReferences]]:
        """The levels of each dungeon by number, by the dungeon's id."""
        dungeons = _first_by_id((dungeon.id, dungeon) for dungeon in self.adventure.dungeons)
        return {
            dungeon_id: _first_by_id((level.number, _LevelReferences(level)) for level in dungeon.levels)
            for dungeon_id, dungeon in dungeons.items()
        }

    def has_catalog_item(self, item_id: str) -> bool:
        """Whether the equipment catalog or the magic-item catalog has an item with the id."""
        return item_id in self.equipment or item_id in self.magic

    def has_item(self, item_id: str) -> bool:
        """Whether an item the party could carry has the id: an item of the catalogs or an authored valuable."""
        return item_id in self.valuables or self.has_catalog_item(item_id)

    def level(self, dungeon_id: str, level_number: int) -> _LevelReferences | None:
        """Return the level that a dungeon id and level number refer to, or `None` when either doesn't resolve."""
        return self.dungeons.get(dungeon_id, {}).get(level_number)


def _features_on(level: LevelSpec) -> list[FeatureSpec]:
    """Return every feature of a level: the level's own, then each area's."""
    return [*level.features, *(feature for area in level.areas for feature in area.features)]


def _unknown_treasure_types(letters: tuple[str, ...]) -> list[str]:
    """Return each of `letters` that isn't the letter of a treasure type, in order.

    Every place an author writes treasure type letters is checked with this function, in an
    adventure and in a content pack. The letters are the `letter` of each table in
    [`load_treasure_tables`][osrlib.data.load_treasure_tables]`().treasure_types`.
    """
    known = {table.letter for table in load_treasure_tables().treasure_types}
    return [letter for letter in letters if letter not in known]


def _area_has_boundary_door(area: AreaSpec, level: LevelSpec) -> bool:
    """Return whether any edge of any of `area`'s cells is a door.

    This is what an `open`-trigger room trap needs before it can ever fire: the springing action is
    a door of the area swinging, so the engine never rolls for it in an area with no door edge. Every edge of every
    cell counts, interior or exterior, read through
    [`LevelSpec.edge`][osrlib.crawl.dungeon.LevelSpec.edge] so the wall-or-door answer matches the one
    the engine gets at play time. A door that `starts_open` counts too, because a referee command or
    a trigger can shut it later and the trap needs only one opening to spring.
    """
    return any(level.edge(cell, direction).kind is EdgeKind.DOOR for cell in area.cells for direction in Direction)


def _edge_key_on_grid(key: str, level: LevelSpec) -> bool:
    """Return whether `key` is the [`edge_key`][osrlib.crawl.dungeon.edge_key] of a side of a cell on the grid.

    [`LevelSpec.edge`][osrlib.crawl.dungeon.LevelSpec.edge] looks up only keys in that form, so the
    session never reads an entry under any other key.
    """
    cell, _, side = key.partition(":")
    x, _, y = cell.partition(",")
    try:
        position = (int(x), int(y))
        direction = Direction(side)
    except ValueError:
        return False
    if edge_key(position, direction) != key:
        return False
    return level.in_bounds(position) or level.in_bounds(step(position, direction))


def _validate_transition(
    transition: TransitionSpec, level: LevelSpec, site: str, refs: _References, errors: list[str]
) -> None:
    """Check that a transition stands on `level`'s grid and leads to a cell on the grid of a level that exists.

    A level's transitions and the transitions in its traps all go through this function. `site` is
    the subject of the error lines, like `crypt level 1: transition at (0, 0)`.
    """
    if not level.in_bounds(transition.position):
        errors.append(f"{site} is out of bounds")
    _validate_transition_target(transition, site, refs, errors)


def _validate_transition_target(transition: TransitionSpec, site: str, refs: _References, errors: list[str]) -> None:
    """Check that a transition leads to a cell on the grid of a level that exists.

    Taking the transition looks the level up, which raises for one that doesn't exist, and puts the party on the
    target cell, so [`load_game`][osrlib.persistence.load_game] runs this check too.
    """
    target = refs.level(transition.to_dungeon_id, transition.to_level_number)
    if target is None:
        errors.append(f"{site} targets unknown {transition.to_dungeon_id!r} level {transition.to_level_number}")
    elif not target.level.in_bounds(transition.to_position):
        errors.append(f"{site} has its target cell {transition.to_position} out of bounds")


def _validate_trap(
    trap: TrapSpec | None, level: LevelSpec, subject: _Label, refs: _References, errors: list[str]
) -> None:
    """Check the transition in a trap's effect, for a trap on an area or on a feature.

    A trap's transition is a forced relocation, and a passage is something the party walks through
    by choice, so the transition can't be a passage. It gets the same checks as a level's
    transitions. `subject` names the area or feature, like `crypt level 1: area 'pit'`.
    """
    if trap is None or trap.effect.transition is None:
        return
    transition = trap.effect.transition
    if transition.kind == "passage":
        errors.append(f"{subject} has a trap whose transition is a passage")
    _validate_transition(transition, level, _trap_transition_site(subject, transition), refs, errors)


def _trap_transition_site(subject: _Label, transition: TransitionSpec) -> str:
    return f"{subject} trap transition at {transition.position}"


def _validate_trap_target(trap: TrapSpec | None, subject: _Label, refs: _References, errors: list[str]) -> None:
    """Check that the transition in a trap's effect, when it has one, leads to a cell on the grid of a level."""
    if trap is None or trap.effect.transition is None:
        return
    transition = trap.effect.transition
    _validate_transition_target(transition, _trap_transition_site(subject, transition), refs, errors)


def _passage_far_cells(adventure: Adventure) -> set[tuple[str, int, Position]]:
    """Return the far cell of every passage in the adventure, as `(dungeon id, level number, cell)`.

    A passage's far cell is the cell one step across its side. Only passages that stand on the grid
    and whose far cell is on the grid count, because other checks already reject the rest.
    """
    far_cells: set[tuple[str, int, Position]] = set()
    for dungeon in adventure.dungeons:
        for level in dungeon.levels:
            for transition in level.transitions:
                if transition.kind != "passage" or transition.side is None:
                    continue
                far = step(transition.position, transition.side)
                if level.in_bounds(transition.position) and level.in_bounds(far):
                    far_cells.add((dungeon.id, level.number, far))
    return far_cells


def _validate_passage(
    passage: TransitionSpec,
    side: Direction,
    dungeon_id: str,
    on_level: _LevelReferences,
    owner: str,
    far_cells: set[tuple[str, int, Position]],
    errors: list[str],
) -> None:
    """Check the rules a passage's crossing depends on.

    The passage's side has to be a wall. Its far cell has to be on the grid, outside every area, and
    walled on every other side, so the party can never reach it and sight never passes through it.
    The geometry checks run only for a passage that stands on the grid, since one that doesn't has
    already been refused for that. The destination can't be the cell the passage stands on, and it can't be
    any passage's far cell, which is walled in on every side.
    """
    level = on_level.level
    site = f"{owner}: passage at {passage.position} {side.value}"
    if level.in_bounds(passage.position):
        if level.edge(passage.position, side).kind is not EdgeKind.WALL:
            errors.append(f"{site} stands on an edge that is not a wall")
        far = step(passage.position, side)
        if not level.in_bounds(far):
            errors.append(f"{site} has its far cell {far} off the grid")
        else:
            area = on_level.area_at(far)
            if area is not None:
                errors.append(f"{site} has its far cell {far} in area {area.id!r}")
            for direction in Direction:
                if direction is not side.opposite and level.edge(far, direction).kind is not EdgeKind.WALL:
                    errors.append(f"{site} has a {direction.value} edge on its far cell {far} that is not a wall")
    destination = (passage.to_dungeon_id, passage.to_level_number, passage.to_position)
    if destination == (dungeon_id, level.number, passage.position):
        errors.append(f"{site} lands on its own cell")
    elif destination in far_cells:
        errors.append(
            f"{site} lands on {passage.to_dungeon_id} level {passage.to_level_number} {passage.to_position}, "
            "the far cell of a passage"
        )


def _validate_feature(
    feature: FeatureSpec,
    area: AreaSpec | None,
    area_cells: Set[Position],
    on_level: _LevelReferences,
    owner: str,
    refs: _References,
    errors: list[str],
) -> None:
    """Check one feature, listed on `area`, whose cells are `area_cells`, or on the level when `area` is `None`."""
    level = on_level.level
    subject = _Label(owner, "feature", feature.id)
    if feature.cell is None:
        if area is None:
            errors.append(f"{owner}: level-scope feature {feature.id!r} needs a cell")
    elif not level.in_bounds(feature.cell):
        errors.append(f"{subject} cell {feature.cell} is out of bounds")
    elif area is not None and feature.cell not in area_cells:
        errors.append(f"{subject} cell {feature.cell} is not a cell of area {area.id!r}")
    elif area is not None and (holder := on_level.area_at(feature.cell)) is not None and holder is not area:
        errors.append(
            f"{subject} cell {feature.cell} belongs to area {holder.id!r}, "
            f"which is listed before area {area.id!r}, so the party can't reach the feature"
        )
    _validate_trap(feature.trap, level, subject, refs, errors)
    if feature.trap is not None and feature.kind == "construction_trick":
        errors.append(f"{subject} has a trap, and nothing springs a trap on a construction trick")
    if feature.trap is not None and feature.kind == "custom":
        if not feature.all_uses:
            errors.append(f"{subject} has a trap and no use to spring it")
        if feature.trap.found_text:
            errors.append(f"{subject} trap has a found_text, and nobody can find a trap on a custom feature")
    _validate_feature_items(feature, owner, refs, errors)
    _validate_feature_acts(feature, owner, refs, errors)


def _validate_feature_acts(feature: FeatureSpec, owner: str, refs: _References, errors: list[str]) -> None:
    """Resolve what a feature's conditions, gates, and prices name, for a feature of a dungeon or of the town."""
    subject = _Label(owner, "feature", feature.id)
    _validate_description_variants(feature.description_when, subject, refs, errors)
    for problem in _condition_problems(feature.shown_when, refs):
        errors.append(f"{subject} shown_when references {problem}")
    for use in feature.all_uses:
        site = f"feature {feature.id!r} use" + (f" {use.id!r}" if use.id else "")
        _validate_gate(use.requires, owner, site, refs, errors)
        for problem in _condition_problems(use.shown_when, refs):
            errors.append(f"{owner}: {site} shown_when references {problem}")
    _validate_feature_prices(feature, owner, refs, errors)


def _validate_feature_prices(feature: FeatureSpec, owner: str, refs: _References, errors: list[str]) -> None:
    """Check that each item of the feature's prices resolves, and that a valuable, one object, is asked for once.

    The player view looks each item up to name it, so an item in no catalog would make the view raise.
    """
    items = [(use, item) for use in feature.all_uses if use.price is not None for item in use.price.items]
    for use, item in items:
        subject = f"{owner}: feature {feature.id!r} use" + (f" {use.id!r}" if use.id else "")
        if not refs.has_item(item.item_id):
            errors.append(f"{subject} price references unknown item {item.item_id!r}")
        elif item.item_id in refs.valuables and item.quantity != 1:
            errors.append(f"{subject} price asks for {item.quantity} of valuable {item.item_id!r}, which is one object")


def _validate_feature_items(feature: FeatureSpec, owner: str, refs: _References, errors: list[str]) -> None:
    """Check that a feature's item and magic item ids resolve, and that a placed scroll's stated spells fit it.

    Taking the treasure looks the ids up and puts the stated spells on the scroll. The spells are looked up in the
    effective catalog, the built-in spells plus the adventure's bundled ones.
    """
    for item_id in feature.item_ids:
        try:
            refs.equipment.get(item_id)
        except ValueError:
            errors.append(f"{owner}: feature {feature.id!r} references unknown item {item_id!r}")
    for item_id in feature.magic_item_ids:
        try:
            refs.magic.get(item_id)
        except ValueError:
            errors.append(f"{owner}: feature {feature.id!r} references unknown magic item {item_id!r}")
    for spec in feature.magic_items:
        try:
            template = refs.magic.get(spec.template_id)
        except ValueError:
            errors.append(f"{owner}: feature {feature.id!r} references unknown magic item {spec.template_id!r}")
            continue
        _, reason = _authored_scroll_state(template, spec.spell_ids, refs.spells)
        if reason is not None:
            errors.append(f"{owner}: feature {feature.id!r} {_scroll_problem_line(template, spec.spell_ids, reason)}")


def _dangling_condition_item(
    condition: ConditionSpec,
    equipment: _Lookup[ItemTemplate],
    magic: _Lookup[MagicItemTemplate],
    valuables: Set[str],
) -> str | None:
    """Return the condition's item id when no item the party could carry has that id, else `None`.

    The domain is the composed equipment catalog, the magic-item catalog, and `valuables`, the adventure's
    authored valuable ids, which is exactly what `has_item` evaluates against, so a condition on an id in none
    of them can never be satisfied and is a dangling reference. A caller whose id can't name a valuable, a door's key or
    a granted item, passes an empty set. It returns `None` for every other condition kind: flag keys and
    effect kinds are open domains and get no check, because a flag that is never written is
    something an authoring tool warns about rather than a broken document. Validation resolves gates
    and bare trigger conditions through this one helper, so the domain is the same for both.
    """
    if not isinstance(condition, HasItemCondition):
        return None
    if condition.item_id in valuables:
        return None
    try:
        equipment.get(condition.item_id)
    except ValueError:
        try:
            magic.get(condition.item_id)
        except ValueError:
            return condition.item_id
    return None


def _trap_reference_problem(
    refs: _References, reference: SetTrapState | TrapStateCondition
) -> tuple[Literal["references", "names"], str] | None:
    """Return what is wrong with a reference to a trap, as a verb and what it names, or `None` when it resolves.

    The verb is `references` for a level, an area, or a feature that doesn't exist, and `names` for one with no trap.
    """
    level = refs.level(reference.dungeon_id, reference.level_number)
    if level is None:
        return "references", f"unknown {reference.dungeon_id!r} level {reference.level_number}"
    if reference.area_id is not None:
        kind, place_id = "area", reference.area_id
        place = level.areas.get(reference.area_id)
    else:
        kind, place_id = "feature", reference.feature_id
        place = level.features.get(reference.feature_id) if reference.feature_id is not None else None
    if place is None:
        return "references", f"unknown {kind} {place_id!r}"
    if place.trap is None:
        return "names", f"{kind} {place_id!r}, which has no trap"
    if isinstance(reference, TrapStateCondition) and reference.state == "found":
        if isinstance(place, FeatureSpec) and place.kind == "custom":
            return "names", f"feature {place_id!r}, a custom feature, whose trap nobody can find"
    return None


def _laid_modifier_ids(adventure: Adventure) -> set[str]:
    """Return the id of every lasting modifier the adventure lays, from its traps and its `ApplyHazard`s."""
    effects = [consequence.effect for consequence in _authored_hazards(adventure)]
    for dungeon in adventure.dungeons:
        for level in dungeon.levels:
            effects.extend(
                place.trap.effect for place in (*level.areas, *_features_on(level)) if place.trap is not None
            )
    return {effect.modifier.id for effect in effects if effect.modifier is not None}


def _authored_hazards(adventure: Adventure) -> list[ApplyHazard]:
    return [
        command
        for commands in (
            *(trigger.consequences for trigger in adventure.triggers),
            *(quest.rewards for quest in adventure.quests),
        )
        for command in commands
        if isinstance(command, ApplyHazard)
    ]


def _validate_hazard_target(hazard: ApplyHazard, site: str, refs: _References, errors: list[str]) -> None:
    """Check that the transition in a hazard's effect, when it has one, leads to a cell on the grid of a level."""
    if hazard.effect.transition is not None:
        _validate_transition_target(hazard.effect.transition, f"{site} transition", refs, errors)


def _condition_problems(conditions: Iterable[ConditionSpec], refs: _References) -> list[str]:
    """Return what each condition names that doesn't exist, like `unknown item 'grue'`, for the caller to report.

    Every condition a document can hold goes through here, the alternatives of an `any_of` included. An item resolves
    as `_dangling_condition_item` has it, an area as `_dangling_condition_area` has it, a class against the built-in
    classes, and a character against the adventure's `characters`. A level above the most a named class reaches is
    reported too, because no member can match it.
    """
    problems: list[str] = []
    for condition, _ in _leaf_conditions(conditions):
        item_id = _dangling_condition_item(condition, refs.equipment, refs.magic, refs.valuables)
        if item_id is not None:
            problems.append(f"unknown item {item_id!r}")
        misplaced = _dangling_condition_area(condition, refs)
        if misplaced is not None:
            problems.append(misplaced)
        if isinstance(condition, TrapStateCondition):
            problem = _trap_reference_problem(refs, condition)
            if problem is not None:
                problems.append(problem[1])
        if not isinstance(condition, MemberCondition):
            continue
        if condition.class_id is not None:
            try:
                definition = load_classes().get(condition.class_id)
            except ValueError:
                problems.append(f"unknown class {condition.class_id!r}")
            else:
                if condition.min_level is not None and condition.min_level > definition.max_level:
                    problems.append(
                        f"level {condition.min_level} of {condition.class_id}, "
                        f"whose highest level is {definition.max_level}"
                    )
        if condition.character_ref is not None and condition.character_ref not in refs.characters:
            problems.append(f"unknown character {condition.character_ref!r}")
    return problems


def _dangling_condition_area(condition: ConditionSpec, refs: _References) -> str | None:
    """Return what's wrong with the area a `keyed_group` condition names, for `_condition_problems`, else `None`.

    The area has to exist and have a keyed encounter, because the condition reads that encounter's monsters. It
    returns `None` for every other condition kind.
    """
    if not isinstance(condition, KeyedGroupCondition):
        return None
    level = refs.level(condition.dungeon_id, condition.level_number)
    if level is None:
        return f"unknown {condition.dungeon_id!r} level {condition.level_number}"
    where = f"area {condition.area_id!r} on {condition.dungeon_id!r} level {condition.level_number}"
    area = level.areas.get(condition.area_id)
    if area is None:
        return f"unknown {where}"
    if area.encounter is None:
        return f"{where}, which has no keyed encounter"
    return None


def _validate_description_variants(
    variants: tuple[DescriptionVariant, ...], subject: str | _Label, refs: _References, errors: list[str]
) -> None:
    """Resolve what each variant's condition names."""
    for index, variant in enumerate(variants):
        for problem in _condition_problems((variant.condition,), refs):
            errors.append(f"{subject} description_when[{index}] condition references {problem}")


_INSTANCE_ID_SHAPE = re.compile(r"(?:valuable|magic-item)-\d{4,}")
"""The form of the instance id the session gives a valuable or a magic item, which an item event lists in `item_ids`.

An authored valuable id of this form could be read as another piece's instance id, so validation refuses one."""


def _placed_valuables(adventure: Adventure) -> list[tuple[str, str, ValuableSpec]]:
    """Return each valuable the adventure places in a cache, with its level's label and its feature's id, in order."""
    placed: list[tuple[str, str, ValuableSpec]] = []
    for dungeon in adventure.dungeons:
        for level in dungeon.levels:
            owner = f"{dungeon.id} level {level.number}"
            features = [*(feature for area in level.areas for feature in area.features), *level.features]
            for feature in features:
                placed.extend((owner, feature.id, valuable) for valuable in feature.valuables)
    return placed


def _authored_valuables(adventure: Adventure) -> list[tuple[str, str]]:
    """Return each authored valuable id with the place that states it, as an error line names it, in order.

    The places are the valuables in caches, then each `GrantValuable` in a trigger's consequences, then each in a
    quest's rewards. A valuable or a grant with no id is left out.
    """
    stated = [
        (f"{owner}: feature {feature_id!r} valuable {valuable.id!r}", valuable.id)
        for owner, feature_id, valuable in _placed_valuables(adventure)
        if valuable.id
    ]
    sequences = [(f"trigger {trigger.id!r}: consequence", trigger.consequences) for trigger in adventure.triggers]
    sequences.extend((f"quest {quest.id!r}: reward", quest.rewards) for quest in adventure.quests)
    stated.extend(
        (f"{owner} {position} valuable {command.id!r}", command.id)
        for owner, commands in sequences
        for position, command in enumerate(commands)
        if isinstance(command, GrantValuable) and command.id
    )
    return stated


def _authored_pieces(adventure: Adventure) -> dict[str, ValuableSpec | GrantValuable]:
    """Return what states each authored valuable, by the valuable's id: the one in a cache, or the grant that gives it.

    The first in `_authored_valuables`'s order wins, though validation refuses a new adventure that states an id twice.
    """
    grants = (
        command
        for commands in (
            *(trigger.consequences for trigger in adventure.triggers),
            *(quest.rewards for quest in adventure.quests),
        )
        for command in commands
        if isinstance(command, GrantValuable)
    )
    pieces: dict[str, ValuableSpec | GrantValuable] = {}
    for piece in (*(spec for _, _, spec in _placed_valuables(adventure)), *grants):
        if piece.id:
            pieces.setdefault(piece.id, piece)
    return pieces


def _valuable_ids(adventure: Adventure) -> frozenset[str]:
    """Return the adventure's authored valuable ids, the ids a pattern, a condition, or a removal names.

    They're the ids of the valuables it places and of the valuables it grants.
    """
    return frozenset(_authored_pieces(adventure))


def _validate_valuable_ids(refs: _References, errors: list[str]) -> None:
    """Check that each authored valuable id names one thing.

    The id is unique among the adventure's valuables, isn't an id in the effective equipment catalog or the magic-item
    catalog, and isn't shaped like the instance id of a valuable or a magic item, so a `has_item` condition, an
    `item_acquired` pattern, and a `remove_item` can each read it one way.
    """
    seen: set[str] = set()
    for site, valuable_id in refs.valuable_sites:
        if valuable_id in seen:
            errors.append(f"{site}: id is not unique among the adventure's valuables")
        seen.add(valuable_id)
        for catalog, name in ((refs.equipment, "the equipment catalog"), (refs.magic, "the magic-item catalog")):
            try:
                catalog.get(valuable_id)
            except ValueError:
                continue
            errors.append(f"{site}: id is also an item id in {name}")
        if _INSTANCE_ID_SHAPE.fullmatch(valuable_id):
            errors.append(f"{site}: id has the form of an instance id the session gives out")


def _validate_gate(gate: GateSpec | None, owner: str, site: str, refs: _References, errors: list[str]) -> None:
    """Resolve what a gate's conditions name."""
    if gate is None:
        return
    for problem in _condition_problems(gate.all_conditions, refs):
        errors.append(f"{owner}: {site} gate references {problem}")


def _creature_id_resolves(template_id: str, monsters: _Lookup[MonsterTemplate]) -> bool:
    """Whether an encounter or defeat pattern's `template_id` names a creature a session can hold.

    That's a template of the effective monster catalog, or `npc:<class_id>` for an NPC adventurer of a class in
    [`load_classes`][osrlib.data.load_classes], the classes an NPC party is rolled from.
    """
    if template_id.startswith("npc:"):
        try:
            load_classes().get(template_id.removeprefix("npc:"))
        except ValueError:
            return False
        return True
    try:
        monsters.get(template_id)
    except ValueError:
        return False
    return True


def _use_pattern_problems(pattern: FeatureUsedPattern, feature: FeatureSpec, owner: str, where: str) -> list[str]:
    """Return the line for a pattern on a feature with no use, or with a `use_id` no use of it has, or no lines."""
    if not feature.all_uses:
        return [f"{owner}: pattern references feature {pattern.feature_id!r} {where}, which has no use"]
    if pattern.use_id is not None and all(use.id != pattern.use_id for use in feature.all_uses):
        return [f"{owner}: pattern references unknown use {pattern.use_id!r} of feature {pattern.feature_id!r} {where}"]
    return []


def _validate_clause(
    pattern: TriggerPattern, conditions: tuple[ConditionSpec, ...], owner: str, refs: _References, errors: list[str]
) -> None:
    """Resolve one matching clause's pattern and condition references.

    Every clause in a document goes through this function: a trigger's `when` and `conditions`, a
    quest's activation and failure, an objective's completion, and a hidden objective's reveal. Because triggers
    and quests share it, the same references resolve for both. `owner` is the subject of the error
    lines, like `trigger 'lever-east'` or `quest 'the-idol' objective 'return-home'`.

    Flag keys stay unchecked at every site. The flag namespace is open by design, so a key that is
    never written is something an authoring tool warns about rather than a broken document.
    """
    if isinstance(pattern, AreaEnteredPattern | LevelEnteredPattern):
        level = refs.level(pattern.dungeon_id, pattern.level_number)
        if level is None:
            errors.append(f"{owner}: pattern references unknown {pattern.dungeon_id!r} level {pattern.level_number}")
        elif isinstance(pattern, AreaEnteredPattern) and pattern.area_id not in level.areas:
            errors.append(
                f"{owner}: pattern references unknown area {pattern.area_id!r} "
                f"on {pattern.dungeon_id!r} level {pattern.level_number}"
            )
    elif isinstance(pattern, HexEnteredPattern):
        if refs.placed is None:
            errors.append(f"{owner}: pattern waits on hex {pattern.at}, and the adventure has no map")
        else:
            _validate_hexes((pattern.at,), refs.placed.setting.region, owner, errors, dry=True)
    elif isinstance(pattern, TownEnteredPattern | FeatureUsedPattern) and pattern.town_id not in refs.towns:
        errors.append(f"{owner}: pattern references unknown town {pattern.town_id!r}")
    elif isinstance(pattern, FeatureUsedPattern) and pattern.dungeon_id is None:
        where = "in the town" if pattern.town_id is None else f"in town {pattern.town_id!r}"
        feature = refs.towns[pattern.town_id].get(pattern.feature_id)
        if refs.is_unknown_home(pattern.town_id):
            pass
        elif feature is None:
            errors.append(f"{owner}: pattern references unknown feature {pattern.feature_id!r} {where}")
        else:
            errors.extend(_use_pattern_problems(pattern, feature, owner, where))
    elif (
        isinstance(pattern, FeatureUsedPattern) and pattern.dungeon_id is not None and pattern.level_number is not None
    ):
        level = refs.level(pattern.dungeon_id, pattern.level_number)
        feature = None if level is None else level.features.get(pattern.feature_id)
        if level is None:
            errors.append(f"{owner}: pattern references unknown {pattern.dungeon_id!r} level {pattern.level_number}")
        elif feature is None:
            errors.append(
                f"{owner}: pattern references unknown feature {pattern.feature_id!r} "
                f"on {pattern.dungeon_id!r} level {pattern.level_number}"
            )
        else:
            where = f"on {pattern.dungeon_id!r} level {pattern.level_number}"
            errors.extend(_use_pattern_problems(pattern, feature, owner, where))
    elif isinstance(pattern, TreasureSoldPattern):
        if pattern.item_id not in refs.valuables:
            errors.append(
                f"{owner}: pattern references {pattern.item_id!r}, which is no placed or granted valuable's id, "
                "and a town buys only valuables"
            )
        if not refs.home_buys_treasure:
            errors.append(
                f"{owner}: pattern waits for the sale of {pattern.item_id!r}, "
                "and the town's offered_services list no treasure_buyer"
            )
    elif isinstance(pattern, DungeonEnteredPattern):
        if pattern.dungeon_id not in refs.dungeons:
            errors.append(f"{owner}: pattern references unknown dungeon {pattern.dungeon_id!r}")
    elif isinstance(pattern, ItemAcquiredPattern):
        if not refs.has_item(pattern.item_id):
            errors.append(f"{owner}: pattern references unknown item {pattern.item_id!r}")
    elif isinstance(pattern, MonsterDefeatedPattern):
        if not _creature_id_resolves(pattern.template_id, refs.monsters):
            errors.append(f"{owner}: pattern references unknown monster {pattern.template_id!r}")
    elif isinstance(
        pattern, EncounterStartedPattern | ParleyAnsweredPattern | StanceChangedPattern | EncounterEndedPattern
    ):
        if pattern.template_id is not None and not _creature_id_resolves(pattern.template_id, refs.monsters):
            errors.append(f"{owner}: pattern references unknown monster {pattern.template_id!r}")
    elif isinstance(pattern, MemberJoinedPattern | MemberLeftPattern | MemberDiedPattern):
        if pattern.character_ref is not None and pattern.character_ref not in refs.characters:
            errors.append(f"{owner}: pattern references unknown character {pattern.character_ref!r}")
    for problem in _condition_problems(conditions, refs):
        errors.append(f"{owner}: condition references {problem}")


def _validate_consequence(
    consequence: ConsequenceCommand, site: str, refs: _References, errors: list[str], no_actor: str | None
) -> None:
    """Resolve one authored consequence's references and its character addressing.

    Every consequence in a document goes through this function, a trigger's consequences and a
    quest's rewards alike. `site` is the subject at the start of each error line, like
    `trigger 'reward': consequence 0` or `quest 'the-idol': reward 0`. `no_actor` says why nobody acted, for a
    consequence that can't address the actor, and is `None` for one that can.
    """
    if (
        isinstance(
            consequence,
            GrantItem | GrantCoins | AwardXP | RemoveItem | RemoveCoins | DamageMember | HealMember | GrantValuable,
        )
        and consequence.character_id is not None
    ):
        # Character ids are allocated per session, so a document can never contain one:
        # authored consequences address the party through the selectors. Only a `RemoveItem`
        # takes the carrier selector, because only a removal of an item has a carrier to look for.
        selectors = (PARTY_SELECTOR, FIRST_LIVING_SELECTOR)
        if isinstance(consequence, RemoveItem):
            selectors = (*selectors, CARRIER_SELECTOR)
        if consequence.character_id == ACTOR_SELECTOR:
            if no_actor is not None:
                errors.append(f"{site} addresses {ACTOR_SELECTOR!r}, but {no_actor}")
        elif consequence.character_id not in selectors and consequence.character_id not in refs.characters:
            errors.append(
                f"{site} names character {consequence.character_id!r}; an authored "
                f"{consequence.command_type} addresses {' or '.join(repr(selector) for selector in selectors)}, "
                "or one of the adventure's characters by id"
            )
    if isinstance(consequence, ApplyHazard | LiftModifier):
        for character_id in consequence.character_ids:
            if character_id == ACTOR_SELECTOR:
                if no_actor is not None:
                    errors.append(f"{site} addresses {ACTOR_SELECTOR!r}, but {no_actor}")
            elif character_id not in (PARTY_SELECTOR, FIRST_LIVING_SELECTOR) and character_id not in refs.characters:
                errors.append(
                    f"{site} names character {character_id!r}; an authored {consequence.command_type} addresses "
                    f"{PARTY_SELECTOR!r}, {FIRST_LIVING_SELECTOR!r}, {ACTOR_SELECTOR!r}, or one of the adventure's "
                    "characters by id"
                )
    if isinstance(consequence, CheckLoyalty) and consequence.member_id != RETAINERS_SELECTOR:
        # A document can't know who a party will have hired, so an authored check is for every retainer.
        errors.append(
            f"{site} names member {consequence.member_id!r}; an authored "
            f"{consequence.command_type} addresses {RETAINERS_SELECTOR!r}"
        )
    if isinstance(consequence, GrantItem | RemoveItem):
        # A removal can name a placed or granted valuable by its authored id. A grant can't, because a grant makes an
        # item from the catalogs.
        valuables = refs.valuables if isinstance(consequence, RemoveItem) else frozenset()
        if consequence.item_id not in valuables and not refs.has_catalog_item(consequence.item_id):
            errors.append(f"{site} references unknown item {consequence.item_id!r}")
        elif consequence.item_id in valuables and consequence.quantity != 1:
            errors.append(
                f"{site} removes {consequence.quantity} of valuable {consequence.item_id!r}; "
                "a valuable is one object, so its removal has quantity 1"
            )
        elif isinstance(consequence, GrantItem) and consequence.spell_ids:
            errors.extend(f"{site} {line}" for line in _grant_scroll_problems(consequence, refs))
    elif isinstance(consequence, SpawnMonsters):
        try:
            refs.monsters.get(consequence.template_id)
        except ValueError:
            errors.append(f"{site} references unknown monster {consequence.template_id!r}")
    elif isinstance(consequence, SetDoorState):
        level = refs.level(consequence.dungeon_id, consequence.level_number)
        if level is None:
            errors.append(f"{site} references unknown {consequence.dungeon_id!r} level {consequence.level_number}")
        elif level.level.edge((consequence.x, consequence.y), consequence.direction).kind is not EdgeKind.DOOR:
            errors.append(f"{site} names no door at ({consequence.x}, {consequence.y}) {consequence.direction.value}")
    elif isinstance(consequence, SetTrapState):
        problem = _trap_reference_problem(refs, consequence)
        if problem is not None:
            errors.append(f"{site} {problem[0]} {problem[1]}")
    elif isinstance(consequence, ApplyHazard):
        transition = consequence.effect.transition
        if transition is not None and transition.kind == "passage":
            errors.append(f"{site} has a transition that is a passage")
        _validate_hazard_target(consequence, site, refs, errors)
    elif isinstance(consequence, LiftModifier):
        if consequence.modifier_id not in refs.laid_modifiers:
            errors.append(f"{site} lifts modifier {consequence.modifier_id!r}, which nothing in the adventure lays")
    elif isinstance(consequence, SetHiddenState):
        level = refs.level(consequence.dungeon_id, consequence.level_number)
        if level is None:
            errors.append(f"{site} references unknown {consequence.dungeon_id!r} level {consequence.level_number}")
        elif consequence.feature_id is not None:
            feature = level.features.get(consequence.feature_id)
            if feature is None:
                errors.append(f"{site} references unknown feature {consequence.feature_id!r}")
            elif not feature.hidden:
                errors.append(f"{site} names feature {consequence.feature_id!r}, which isn't hidden")
        else:
            place = ((consequence.x, consequence.y), consequence.side is not None, consequence.side)
            hidden = level.transitions_hidden.get(place)
            where = f"({consequence.x}, {consequence.y})" + (
                f" {consequence.side.value}" if consequence.side is not None else ""
            )
            if hidden is None:
                errors.append(f"{site} names no transition at {where}")
            elif not hidden:
                errors.append(f"{site} names the transition at {where}, which isn't hidden")
    elif isinstance(consequence, ResolveArea):
        level = refs.level(consequence.dungeon_id, consequence.level_number)
        if level is None:
            errors.append(f"{site} references unknown {consequence.dungeon_id!r} level {consequence.level_number}")
        else:
            area = level.areas.get(consequence.area_id)
            if area is None:
                errors.append(f"{site} references unknown area {consequence.area_id!r}")
            elif area.encounter is None:
                errors.append(f"{site} names area {consequence.area_id!r}, which has no keyed encounter")
    elif isinstance(consequence, PlaceParty):
        # A town or a hex has no dungeon coordinates. Dungeon destinations specify a dungeon ID and level.
        location = consequence.location
        if location.town_id not in refs.towns:
            errors.append(f"{site} places the party in unknown town {location.town_id!r}")
        if consequence.hex is not None:
            if refs.placed is None:
                errors.append(f"{site} places the party on hex {consequence.hex}, and the adventure has no map")
            else:
                _validate_hexes((consequence.hex,), refs.placed.setting.region, site, errors, dry=True)
        if location.dungeon_id is None or location.level_number is None:
            return
        level = refs.level(location.dungeon_id, location.level_number)
        if level is None:
            errors.append(f"{site} references unknown {location.dungeon_id!r} level {location.level_number}")
        elif location.position is not None and not level.level.in_bounds(location.position):
            errors.append(f"{site} places the party out of bounds at {location.position}")
    elif isinstance(consequence, JoinParty | LeaveParty):
        if consequence.character_ref not in refs.characters:
            errors.append(f"{site} references unknown character {consequence.character_ref!r}")


def _grant_scroll_problems(grant: GrantItem, refs: _References) -> list[str]:
    """Return the line for a grant whose stated spells can't go on the item it grants, or no lines.

    The grant's item resolves, because the caller checked it first. A mundane item is never a spell scroll.
    """
    try:
        refs.equipment.get(grant.item_id)
    except ValueError:
        template = refs.magic.get(grant.item_id)
        _, reason = _authored_scroll_state(template, grant.spell_ids, refs.spells)
        return [] if reason is None else [_scroll_problem_line(template, grant.spell_ids, reason)]
    return [f"states spells for {grant.item_id!r}, which is not a spell scroll"]


def _validate_trigger(trigger: TriggerSpec, refs: _References, errors: list[str]) -> None:
    """Resolve one trigger's pattern, condition, and consequence references."""
    owner = f"trigger {trigger.id!r}"
    _validate_clause(trigger.when, trigger.conditions, owner, refs, errors)
    no_actor = None
    if not isinstance(
        trigger.when, FeatureUsedPattern | ItemAcquiredPattern | ParleyAnsweredPattern | MemberJoinedPattern
    ):
        no_actor = f"its {trigger.when.pattern_type} pattern names no member who acted"
    for position, consequence in enumerate(trigger.consequences):
        site = f"{owner}: consequence {position}"
        _validate_consequence(consequence, site, refs, errors, no_actor)
    _validate_hazard_modes(trigger.consequences, _starting_mode(trigger.when), f"{owner}: consequence", errors)


def _starting_mode(when: TriggerPattern) -> SessionMode | None:
    """The mode a trigger on this pattern always fires in, or `None` for a pattern that can match in several.

    An `encounter_ended` trigger is one of those, because it fires once the encounter has closed. So is a
    `feature_used` trigger on a feature of a dungeon, which the party can work in front of calm monsters.
    """
    if isinstance(when, TownEnteredPattern | TreasureSoldPattern):
        return SessionMode.TOWN
    if isinstance(when, FeatureUsedPattern) and when.dungeon_id is None:
        return SessionMode.TOWN
    if isinstance(when, HexEnteredPattern):
        return SessionMode.TRAVELING
    if isinstance(when, EncounterStartedPattern | StanceChangedPattern | ParleyAnsweredPattern):
        return SessionMode.ENCOUNTER
    return None


_PLACED_MODES = {
    "town": SessionMode.TOWN,
    "dungeon": SessionMode.EXPLORING,
    "wilderness": SessionMode.TRAVELING,
}
"""The mode that a party is in at each kind of place."""


def _validate_hazard_modes(
    consequences: Sequence[ConsequenceCommand], mode: SessionMode | None, site: str, errors: list[str]
) -> None:
    """Refuse a hazard that moves the party at a place in a list of consequences where the session can't rely on it.

    The session drops such a hazard in town and on the road, and in an encounter unless the monsters are calm, which an
    author can't count on. So this walks a trigger's consequences or a quest's rewards in order and tracks the mode the
    party is in, from `mode`, the one the list starts in. `None` is a mode nothing settles, which accepts the hazard.
    The walk follows what the session does with each consequence: a `PlaceParty` is refused in an encounter, or held
    until the encounter ends when it ends the expedition, a spawn is refused in town and on the road, and an
    `EndEncounter` does nothing with no encounter open. `site` is what an error calls a consequence, before its
    position.
    """
    reasons = {
        SessionMode.TOWN: "in town, where no hazard moves it; put a place_party into a dungeon before it",
        SessionMode.TRAVELING: "on the road, where no hazard moves it; put a place_party into a dungeon before it",
        SessionMode.ENCOUNTER: "while an encounter is open, where it runs only when the monsters happen to be calm; "
        "put an end_encounter before it",
    }
    after_encounter = SessionMode.EXPLORING
    for position, consequence in enumerate(consequences):
        if isinstance(consequence, PlaceParty) and mode is SessionMode.ENCOUNTER:
            if consequence.ends_expedition:
                after_encounter = SessionMode.TOWN
        elif isinstance(consequence, PlaceParty):
            mode = _PLACED_MODES[consequence.location.kind]
        elif isinstance(consequence, SpawnMonsters | SpawnNpcParty) and mode not in (
            SessionMode.TOWN,
            SessionMode.TRAVELING,
        ):
            mode = SessionMode.ENCOUNTER
        elif isinstance(consequence, EndEncounter) and mode is SessionMode.ENCOUNTER:
            mode, after_encounter = after_encounter, SessionMode.EXPLORING
        elif isinstance(consequence, ApplyHazard) and consequence.effect.transition is not None:
            if mode is not None and mode in reasons:
                errors.append(f"{site} {position} moves the party with a hazard {reasons[mode]}")


def _validate_quest(quest: QuestSpec, refs: _References, errors: list[str]) -> None:
    """Resolve one quest's clause and reward references, clause by clause.

    Every clause in a quest goes through the shared clause check: the activation, the failure, each objective's
    completion, and each hidden objective's reveal. The failure is labelled apart from the activation, and the
    reveal apart from the completion, so an error line shows which of the two is unresolved. Rewards
    go through the shared consequence check, so a quest's reward and a trigger's consequence are held to the same
    references and the same party-selector rule, and through the same walk for a hazard that moves the party.
    """
    owner = f"quest {quest.id!r}"
    if quest.wins_on == "completion" and not quest.concludes_adventure:
        errors.append(f"{owner} has wins_on 'completion' and doesn't conclude the adventure, so it can't win it")
    if quest.activation is not None:
        _validate_clause(quest.activation.pattern, quest.activation.conditions, owner, refs, errors)
    if quest.failure is not None:
        _validate_clause(quest.failure.pattern, quest.failure.conditions, f"{owner} failure", refs, errors)
    for objective in quest.objectives:
        site = f"{owner} objective {objective.id!r}"
        _validate_clause(objective.when.pattern, objective.when.conditions, site, refs, errors)
        reveal = objective.reveal_when
        if reveal is not None:
            _validate_clause(reveal.pattern, reveal.conditions, f"{site} reveal", refs, errors)
    for position, reward in enumerate(quest.rewards):
        site = f"{owner}: reward {position}"
        no_actor = "a quest's rewards have no member who acted"
        _validate_consequence(reward, site, refs, errors, no_actor)
    # A quest can complete in any mode except `returning`.
    _validate_hazard_modes(quest.rewards, None, f"{owner}: reward", errors)


def _validate_bundled_treasure(bundle: tuple[MonsterTemplate, ...], errors: list[str]) -> None:
    """Check that each treasure type letter in a bundled monster's `treasure` names a treasure type."""
    for template in bundle:
        for letter in _unknown_treasure_types((*template.treasure.letters, *template.treasure.parenthetical)):
            errors.append(f"bundled monster {template.id!r} has unknown treasure type {letter!r}")


def _validate_bundled_ids(bundle: tuple[MonsterTemplate, ...], errors: list[str]) -> None:
    """Refuse a bundled monster whose id starts with `npc:`, the prefix the session records an NPC adventurer under."""
    for template in bundle:
        if template.id.startswith("npc:"):
            errors.append(f"bundled monster {template.id!r}: an id that starts with 'npc:' names an NPC adventurer")


def _validate_disguises(monsters: MonsterCatalog, errors: list[str], checked: Collection[str] = ()) -> None:
    """Check that each template's `appears_as` names another template of the catalog that isn't disguised itself.

    The player view looks the template up for every disguised creature it shows, so a disguise has to name one.
    `checked` has the ids of the templates that another check covers.
    """
    ids = {template.id: template for template in monsters.monsters}
    for template in monsters.monsters:
        if template.id in checked:
            continue
        problem = _disguise_problem(template, ids)
        if problem is not None:
            errors.append(problem)


def _disguise_problem(template: MonsterTemplate, ids: Mapping[str, MonsterTemplate]) -> str | None:
    """Return why a template's `appears_as` can't be shown, or `None` when it can or the template isn't disguised.

    `ids` maps each template id of the catalog the disguise is looked up in to its template. A disguise has to name
    another template there that isn't disguised itself. `validate_adventure` checks an adventure's templates with this,
    and `load_game` checks the template stored in each saved monster.
    """
    if template.appears_as is None:
        return None
    shown = ids.get(template.appears_as)
    if template.appears_as == template.id:
        return f"monster {template.id!r} appears as itself"
    if shown is None:
        return f"monster {template.id!r} appears as unknown monster {template.appears_as!r}"
    if shown.appears_as is not None:
        return f"monster {template.id!r} appears as {shown.id!r}, which is disguised as {shown.appears_as!r} itself"
    return None


def _validate_entrance(level: LevelSpec, owner: str, errors: list[str]) -> None:
    """Check that a level's entrance, when it has one, is on the grid. Entering the dungeon puts the party there."""
    if level.entrance is not None and not level.in_bounds(level.entrance):
        errors.append(f"{owner}: entrance {level.entrance} is out of bounds")


def _validate_area_contents(area: AreaSpec, owner: str, refs: _References, errors: list[str]) -> None:
    """Check what entering an area rolls: its treasure type letters and its keyed encounter's monsters and alignment."""
    if area.treasure is not None:
        for letter in _unknown_treasure_types(area.treasure.letters):
            errors.append(f"{owner}: area {area.id!r} has unknown treasure type {letter!r}")
    if area.encounter is None:
        return
    for keyed in area.encounter.monsters:
        try:
            template = refs.monsters.get(keyed.template_id)
        except ValueError:
            errors.append(f"{owner}: area {area.id!r} references unknown monster {keyed.template_id!r}")
            continue
        alignment = area.encounter.alignment
        if alignment is not None and alignment not in template.alignment.options:
            errors.append(
                f"{owner}: area {area.id!r} sets alignment {alignment.value!r} outside {keyed.template_id!r}'s options"
            )


def _validate_wandering(table: WanderingTable | None, owner: str, refs: _References, errors: list[str]) -> None:
    """Check that the monster ids in the wandering table of a level or a zone, when it has one, resolve."""
    if table is None:
        return
    for row in table.rows:
        if row.entry.kind != "monster":
            continue
        for monster_id in row.entry.monster_ids:
            try:
                refs.monsters.get(monster_id)
            except ValueError:
                errors.append(f"{owner}: wandering row {row.name!r} references unknown monster {monster_id!r}")


def _validate_wandering_conditions(
    table: WanderingTable | None, owner: str, refs: _References, errors: list[str]
) -> None:
    """Check references in each wandering row's eligibility condition."""
    for row in () if table is None else table.rows:
        if row.requires is not None:
            for problem in _condition_problems((row.requires,), refs):
                errors.append(f"{owner}: wandering row {row.name!r} requires {problem}")


def _validate_town(town: TownSpec, owner: str, refs: _References, errors: list[str]) -> None:
    """Check a town of an adventure or a setting. `owner` is what its error lines call it."""
    _validate_description_variants(town.description_when, owner, refs, errors)
    _validate_town_retainers(town, owner, refs, errors)
    _validate_town_services(town, owner, errors)
    for feature in town.features:
        _validate_feature_acts(feature, owner, refs, errors)


def _validate_town_retainers(town: TownSpec, owner: str, refs: _References, errors: list[str]) -> None:
    """Report each named candidate of a town whom the session couldn't build: a class, a level, or gear it lacks.

    A candidate's class has to be one that [`generate_npc_adventurer`][osrlib.core.npc.generate_npc_adventurer]
    builds, their level one the class reaches, and each item of their gear a mundane item of the session's
    effective catalog. A [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers] builds each candidate, so
    one that fails here would make the command raise.
    """
    if town.retainers is None:
        return
    classes = load_classes()
    for candidate in town.retainers.candidates:
        subject = f"{owner} retainer candidate {candidate.id!r}"
        if candidate.class_id not in _KITS:
            errors.append(f"{subject} has unknown class {candidate.class_id!r}")
        else:
            definition = classes.get(candidate.class_id)
            if not definition.min_level <= candidate.level <= definition.max_level:
                errors.append(
                    f"{subject} has level {candidate.level}, and {candidate.class_id} levels are "
                    f"{definition.min_level}-{definition.max_level}"
                )
        for item_id in dict.fromkeys(candidate.item_ids or ()):
            try:
                refs.equipment.get(item_id)
            except ValueError:
                errors.append(f"{subject} carries unknown item {item_id!r}")


def _validate_town_services(town: TownSpec, owner: str, errors: list[str]) -> None:
    """Report prices and people for hire that the town's own list of services puts out of the party's reach."""
    kinds = town.service_kinds
    if town.healing_prices and TownServiceKind.TEMPLE not in kinds:
        errors.append(f"{owner} sets healing_prices, and its offered_services list no temple")
    if town.retainers is not None and TownServiceKind.HIRING_HALL not in kinds:
        errors.append(f"{owner} sets retainers, and its offered_services list no hiring_hall")


def _character_defined(adventure: Adventure, character_ref: str) -> bool:
    """Whether the adventure's `characters` has one with this id."""
    return any(character.id == character_ref for character in adventure.characters)


def _validate_character_ids(adventure: Adventure, errors: list[str]) -> None:
    """Report each character id that starts with `@`, which a consequence would read as a party selector.

    Only [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] checks this, so a saved game still loads.
    """
    for character in adventure.characters:
        if character.id.startswith("@"):
            errors.append(f"character {character.id!r} has an id that starts with '@', which marks a party selector")


def _validate_characters(refs: _References, errors: list[str]) -> None:
    """Report each of the adventure's characters whom the session couldn't build: a class, a level, or gear it lacks.

    A character's class has to be one that [`generate_npc_adventurer`][osrlib.core.npc.generate_npc_adventurer]
    builds, their level one the class reaches, each item of their gear an item of the session's
    effective equipment catalog or of the magic-item catalog, and the class the players see a class the session has. A
    [`JoinParty`][osrlib.crawl.commands.JoinParty] builds the character, and the player view names the class the
    players see, so a character who fails here would make the command or the view raise.
    """
    classes = load_classes()
    for character in refs.adventure.characters:
        subject = f"character {character.id!r}"
        if character.class_id not in _KITS:
            errors.append(f"{subject} has unknown class {character.class_id!r}")
        else:
            definition = classes.get(character.class_id)
            if not definition.min_level <= character.level <= definition.max_level:
                errors.append(
                    f"{subject} has level {character.level}, and {character.class_id} levels are "
                    f"{definition.min_level}-{definition.max_level}"
                )
        if character.appears_as is not None:
            try:
                classes.get(character.appears_as)
            except ValueError:
                errors.append(f"{subject} appears as unknown class {character.appears_as!r}")
        for item_id in dict.fromkeys(character.item_ids or ()):
            if not refs.has_catalog_item(item_id):
                errors.append(f"{subject} carries unknown item {item_id!r}")


def _play_reference_problems(
    adventure: Adventure,
    monsters: MonsterCatalog,
    equipment: EquipmentCatalog,
    magic: MagicItemCatalog,
    spells: SpellCatalog,
    placed: _Placed | None = None,
) -> list[str]:
    """Return a line for each reference in the adventure that play or a view looks up with a lookup that raises.

    These are the checks of [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] whose failure makes a
    command raise, through the same functions and with the same lines: the treasure type letters of the bundled
    monsters and the areas, each level's entrance, each keyed encounter's monsters and alignment, each wandering
    table's monsters, each feature's item and magic item ids, the items its uses' prices ask for, and the spells it
    states for a scroll, where each
    transition, each trap's transition, and each authored hazard's transition lead, each hidden stairs, trapdoor, or
    chute that shares its cell with another, which play can't tell apart, the items that the acts of the town's features
    ask for, the class, level, and gear of each named candidate for hire in the town, and the class, level, gear, and
    shown class of each of the adventure's characters. A [`GameSession`][osrlib.crawl.session.GameSession] runs them
    when it's built, so
    [`load_game`][osrlib.persistence.load_game] refuses a save whose adventure fails one. The other checks of
    `validate_adventure` are authoring rules that play tolerates, such as an area with no cell of its own. `monsters`,
    `equipment`, and `spells` are the session's effective catalogs, and `placed` is what `_bundled_place` returned.
    """
    errors: list[str] = []
    _validate_bundled_treasure(_bundled_monsters(adventure), errors)
    _validate_disguises(monsters, errors)
    refs = _References(adventure, monsters, equipment, magic, spells, placed)
    towns = {_TOWN_REF: adventure.town}
    if placed is not None:
        towns = {f"town {town_id!r}": town for town_id, town in placed.towns.items()}
    for owner, town in towns.items():
        _validate_town_retainers(town, owner, refs, errors)
    _validate_characters(refs, errors)
    for owner, town in towns.items():
        for feature in town.features:
            _validate_feature_prices(feature, owner, refs, errors)
    for dungeon in adventure.dungeons:
        for level in dungeon.levels:
            owner = f"{dungeon.id} level {level.number}"
            _validate_entrance(level, owner, errors)
            for area in level.areas:
                _validate_trap_target(area.trap, _Label(owner, "area", area.id), refs, errors)
                _validate_area_contents(area, owner, refs, errors)
                for feature in area.features:
                    _validate_trap_target(feature.trap, _Label(owner, "feature", feature.id), refs, errors)
                    _validate_feature_items(feature, owner, refs, errors)
                    _validate_feature_prices(feature, owner, refs, errors)
            for feature in level.features:
                _validate_trap_target(feature.trap, _Label(owner, "feature", feature.id), refs, errors)
                _validate_feature_items(feature, owner, refs, errors)
                _validate_feature_prices(feature, owner, refs, errors)
            _validate_wandering(level.wandering.table, owner, refs, errors)
            for transition in level.transitions:
                _validate_transition_target(transition, f"{owner}: transition at {transition.position}", refs, errors)
            _validate_hidden_transitions(level, owner, errors)
    for hazard in _authored_hazards(adventure):
        _validate_hazard_target(hazard, "apply_hazard", refs, errors)
    return errors


def _validate_hidden_transitions(level: LevelSpec, owner: str, errors: list[str]) -> None:
    """Report each hidden stairs, trapdoor, or chute that shares its cell with another one.

    A `secret_doors` search finds the hidden transitions on its cell, and `SetHiddenState` names one by its cell, so a
    hidden one has to be the only stairs, trapdoor, or chute there. A passage is named by its side as well, and two
    passages on one side are reported already.
    """
    # By identity, so two transitions that state the same thing still count as two.
    on_cell: dict[Position, set[int]] = {}
    for transition in level.transitions:
        if transition.kind != "passage":
            on_cell.setdefault(transition.position, set()).add(id(transition))
    for transition in level.transitions:
        if transition.hidden and transition.kind != "passage" and len(on_cell[transition.position]) > 1:
            errors.append(
                f"{owner}: hidden transition at {transition.position} shares its cell with another stairs, "
                "trapdoor, or chute"
            )


def _town_feature_ref(town_id: str | None, feature_id: str) -> str:
    """Return the reference of a town's feature: `town:{id}`, or `town:{town id}:{id}` for a town on a map."""
    return f"{_TOWN_REF}:{feature_id}" if town_id is None else f"{_TOWN_REF}:{town_id}:{feature_id}"


def _validate_canonical_references(
    adventure: Adventure, errors: list[str] | None = None, placed: _Placed | None = None
) -> None:
    """Reject ambiguous canonical area and feature references.

    Dungeon, level, and object ids may contain colons. The overlay still stores area and feature
    references in the established `"{dungeon}:{level}:{id}"` form, so every authored occurrence
    must have a unique reference, even when two occurrences have the same component tuple.

    Args:
        adventure: The authored adventure to inspect.
        errors: A list to append validation problems to. When omitted, the helper raises a
            [`ContentValidationError`][osrlib.errors.ContentValidationError] itself.
        placed: The map that the adventure is on, if any.

    Raises:
        ContentValidationError: If a canonical reference names more than one authored occurrence
            and `errors` is omitted.
    """
    problems = []
    # An id with colons in it could make the reference of a town's feature the reference of a dungeon's too.
    towns: dict[str | None, TownSpec] = {None: adventure.town} if placed is None else {**placed.towns}
    seen: dict[str, tuple[str, str, int, str, str]] = {
        _town_feature_ref(town_id, feature.id): (
            "feature",
            _TOWN_REF,
            0,
            feature.id,
            f"town feature occurrence {index}",
        )
        for town_id, town in towns.items()
        for index, feature in enumerate(town.features, 1)
    }
    for dungeon in adventure.dungeons:
        for level in dungeon.levels:
            entries = [
                *(("area", area.id, f"level area occurrence {index}") for index, area in enumerate(level.areas, 1)),
                *(
                    ("feature", feature.id, f"level feature occurrence {index}")
                    for index, feature in enumerate(level.features, 1)
                ),
                *(
                    (
                        "feature",
                        feature.id,
                        f"area {area.id!r} feature occurrence {feature_index}",
                    )
                    for area in level.areas
                    for feature_index, feature in enumerate(area.features, 1)
                ),
            ]
            for kind, item_id, occurrence in entries:
                ref = f"{dungeon.id}:{level.number}:{item_id}"
                identity = (kind, dungeon.id, level.number, item_id, occurrence)
                previous = seen.get(ref)
                if previous is None:
                    seen[ref] = identity
                    continue
                previous_kind, previous_dungeon, previous_level, previous_id, previous_occurrence = previous
                problems.append(
                    f"canonical reference {ref!r} is repeated: {previous_kind} "
                    f"(dungeon {previous_dungeon!r}, level {previous_level}, id {previous_id!r}, "
                    f"{previous_occurrence}) "
                    f"conflicts with {kind} "
                    f"(dungeon {dungeon.id!r}, level {level.number}, id {item_id!r}, {occurrence})"
                )
    if errors is not None:
        errors.extend(problems)
    elif problems:
        raise ContentValidationError("adventure validation failed:\n" + "\n".join(problems))


def validate_adventure(adventure: Adventure, monsters: MonsterCatalog, equipment: EquipmentCatalog) -> None:
    """Check the adventure's references, catalogs, and any bundled map and placement.

    Call this as you write. It returns `None` on success and leaves the adventure unchanged.
    [`GameSession.new`][osrlib.crawl.session.GameSession.new] runs the same checks before starting a game.

    For a bundled [`setting`][osrlib.crawl.adventure.Adventure.setting], this includes the checks of
    [`validate_setting`][osrlib.crawl.adventure.validate_setting] and
    [`validate_placement`][osrlib.crawl.adventure.validate_placement]. The setting supplies daylight hours,
    additional monsters, and the home town. Only features and named candidates for hire come from the adventure's
    original town. Map and town reference errors in the setting start with `setting:`.

    For the whole adventure, it checks that:

    - Bundled monster ids are unique and aren't in `monsters`.
    - Bundled item ids are unique and aren't in `equipment` or the built-in magic-item catalog.
    - Bundled spell ids are unique and aren't in the built-in spell catalog.
      For a bundled monster, item, or spell, the message says whether its id repeats within the
      bundle or is already a built-in id.
    - No bundled monster's id starts with `npc:`, which is how patterns and defeat records name an NPC adventurer.
    - Each treasure type letter in a bundled monster's `treasure` is the letter of a treasure type
      in [`load_treasure_tables`][osrlib.data.load_treasure_tables]`()`.
    - Without a map, each key in the town's `travel_turns` must match a dungeon ID in the adventure.
    - Each named candidate in the town's [`retainers`][osrlib.crawl.adventure.TownSpec.retainers] has a built-in
      class, the normal human included, a level that class has, and gear whose every id is a mundane item in
      `equipment` or among the bundled items.
    - A town that lists its [`offered_services`][osrlib.crawl.adventure.TownSpec.offered_services] has a `"temple"` when
      it sets `healing_prices`, a `"hiring_hall"` when it sets `retainers`, and a `"treasure_buyer"` when a trigger or
      a quest clause has a [`TreasureSoldPattern`][osrlib.crawl.triggers.TreasureSoldPattern].
    - What the conditions, gates, and prices of the town's [`features`][osrlib.crawl.adventure.TownSpec.features] name
      resolves, as for a feature in a dungeon.
    - Each dungeon has at least one level whose `entrance` is set.
    - Each of the adventure's [`characters`][osrlib.crawl.adventure.Adventure.characters] has a unique id, a
      `class_id` that is one of the seven built-in classes, a `level` the class reaches, gear whose every id is an
      item of the equipment catalog or the magic-item catalog, an id that doesn't start with `@`, which marks a party
      selector, and, when it has an `appears_as`, a class in
      [`load_classes`][osrlib.data.load_classes]`()`.

    For each level, it checks the parts you lay out on the level's grid:

    - The entrance is on the grid.
    - Each key in `edges` is the [`edge_key`][osrlib.crawl.dungeon.edge_key] of a side of a cell on
      the grid. The session reads an edge only under that key.
    - Area ids are unique, and every area cell is on the grid. An area is a keyed room or cave, an
      [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec].
    - Each area has at least one cell of its own. A cell that two areas list belongs to the one
      listed first, so an area whose cells all belong to earlier areas can never be entered.
    - Each treasure type letter in an area's `treasure` is the letter of a treasure type.
    - Feature ids are unique across the level, and none is `"pile"`, which is reserved for drop
      piles. A feature is something in the dungeon that the party can find and act on, like a
      treasure cache, a [`FeatureSpec`][osrlib.crawl.dungeon.FeatureSpec].
    - Every area and feature occurrence has a unique canonical reference across the adventure.
      A dungeon, area, or feature id can contain a colon, but neither a repeated id on one level
      nor two different component tuples can produce the same `"{dungeon}:{level}:{id}"`
      reference.
    - No area has the same id as a feature. The session records found, sprung, and removed traps
      by area id and feature id in the same way, so it would confuse the two.
    - Every feature cell is on the grid, and every feature listed on the level itself, not on an
      area, has a cell.
    - The cell of a feature listed on an area, when it has one, is one of the area's cells, and
      belongs to that area rather than to an area listed before it.

    It checks the ways in and out, where a transition is stairs, a trapdoor, a chute, or a passage
    (a [`TransitionSpec`][osrlib.crawl.dungeon.TransitionSpec]), and a gate is a condition on a door
    or a transition (a [`GateSpec`][osrlib.crawl.gates.GateSpec]):

    - Each transition stands on the grid and leads to a cell on the grid of a level that exists.
    - Each passage stands on a wall. Its far cell is the cell one step across that wall. The far
      cell is on the grid, outside every area, and walled on its other three sides.
    - No passage leads to the cell it stands on, or to any passage's far cell.
    - No two passages share a cell and side.
    - What each condition of a gate on a door, a transition, or a feature's use names resolves: the item id of a
      `has_item` condition to an item or an authored valuable id, the class of a `member` condition to a built-in
      class that reaches its `min_level`, its `character_ref` to one of the adventure's `characters`, the area of
      a `keyed_group` condition to an area with a keyed encounter, and the area or the feature of a `trap_state`
      condition to one that has a trap. The
      alternatives of an `any_of` condition get the same checks.
    - Each door's `key_item_id` resolves to an item.
    - Each item in the [`price`][osrlib.crawl.dungeon.FeatureUseSpec.price] of a use resolves to an item or an
      authored valuable id, and a price asks for a valuable once.

    Every other condition in the document gets the checks a gate's conditions get: those of the description variants
    of the town, each area, each keyed encounter, and each feature, the `shown_when` of each feature and use, the
    `requires` of each keyed encounter and wandering row, and the conditions of each trigger and quest clause.

    It checks traps:

    - An area whose room trap has `trigger="open"` has a door on at least one edge of its cells. A
      door that starts open counts. A trap with `trigger="enter"` needs no door.
    - No area trap and no feature trap moves the party through a passage.
    - The transition in an area trap or a feature trap gets the same checks as a level's
      transitions: it stands on the grid and leads to a cell on the grid of a level that exists.
    - A `custom` feature with a trap has a [`use`][osrlib.crawl.dungeon.FeatureSpec.use] or
      [`uses`][osrlib.crawl.dungeon.FeatureSpec.uses], because the trap springs when the party works the feature.
      Its trap has no [`found_text`][osrlib.crawl.dungeon.TrapSpec.found_text], and no `trap_state` condition asks
      whether it's `found`, because nobody can find it. A `construction_trick` has no trap, because nothing springs
      one. A save made before these checks existed still loads and plays, and such a trap never springs.

    It checks what the party meets and finds:

    - Each bundled monster's [`appears_as`][osrlib.core.monsters.MonsterTemplate.appears_as], when it's set, names
      another template of the catalog, and that template isn't disguised itself.
    - Each monster id in a keyed encounter resolves, and an encounter's fixed `alignment` is one the
      monster's template allows.
    - The monster ids in the level's `wandering.table`, when it has one, resolve.
    - The ids in each feature's `item_ids` and `magic_item_ids` resolve, and so does the `template_id` of each of
      its `magic_items`.
    - Each authored valuable id, the [`id`][osrlib.crawl.dungeon.ValuableSpec.id] of a placed valuable or the
      [`id`][osrlib.crawl.commands.GrantValuable.id] of a `GrantValuable` in a trigger or a quest, when it's set,
      is unique among the adventure's valuables, isn't an id in the equipment catalog or the magic-item catalog,
      and doesn't have the form of an instance id the session gives out, like `"valuable-0002"`.
    - Each placed item that states `spell_ids` is a spell scroll, the number of spells is the number the scroll
      holds, every spell is in the spell catalog (the built-in spells and the adventure's bundled ones), and the
      spells are all on the magic-user list or all on the cleric list.

    For each trigger, it checks that the id is unique, and that the area, level, dungeon, feature, item,
    monster, or character its pattern refers to exists. The feature a
    [`FeatureUsedPattern`][osrlib.crawl.triggers.FeatureUsedPattern] names also has to have a
    [`use`][osrlib.crawl.dungeon.FeatureSpec.use] or [`uses`][osrlib.crawl.dungeon.FeatureSpec.uses], because the
    party can't use any other, and a pattern's `use_id` has to be the id of one of them. The valuable a
    [`TreasureSoldPattern`][osrlib.crawl.triggers.TreasureSoldPattern] names has to be one the adventure places in a
    cache or grants with a [`GrantValuable`][osrlib.crawl.commands.GrantValuable] that has an `id`. The `template_id`
    of a [`MonsterDefeatedPattern`][osrlib.crawl.triggers.MonsterDefeatedPattern] or of an encounter pattern, such
    as a [`ParleyAnsweredPattern`][osrlib.crawl.triggers.ParleyAnsweredPattern], can also be
    `npc:<class_id>` for an NPC adventurer, and then the class has to be in
    [`load_classes`][osrlib.data.load_classes]`()`. An item a pattern or a condition names can be an authored
    valuable id. For each of the trigger's consequences, it checks that:

    - A granted item is in the equipment catalog or the magic item catalog.
    - A removed item is in one of those catalogs or is an authored valuable id, and a removal of a valuable has a
      `quantity` of 1.
    - A grant that states `spell_ids` grants a spell scroll, and the spells fit it as a placed scroll's do.
    - A spawned monster resolves.
    - A door-state change refers to an edge where a door stands.
    - A party placement is on the grid.
    - A hazard's transition leads to a cell on the grid of a level that exists and isn't a passage. A hazard that
      moves the party doesn't come where a trigger's pattern or its earlier consequences put the party in town or in an
      encounter. The patterns that match only in town are `town_entered`, `treasure_sold`, and a `feature_used` for a
      feature of the town. In town, put a `PlaceParty` into a dungeon before it, and in an encounter an
      `EndEncounter`. In an encounter the session runs such a hazard only when the monsters happen to be calm.
    - A lifted modifier is the `id` of a [`LastingModifier`][osrlib.crawl.dungeon.LastingModifier] that a trap or an
      [`ApplyHazard`][osrlib.crawl.commands.ApplyHazard] in the adventure lays.
    - The character a [`JoinParty`][osrlib.crawl.commands.JoinParty] or a
      [`LeaveParty`][osrlib.crawl.commands.LeaveParty] names is one of the adventure's `characters`.

    For each quest, it checks that the id is unique. It runs the same checks over each of the
    quest's clauses (its activation, its failure, each objective's completion, and each hidden objective's
    reveal) and over each reward. It rejects [`wins_on`][osrlib.crawl.quests.QuestSpec.wins_on] set to
    `"completion"` unless the quest sets `concludes_adventure=True`.

    A consequence or reward that gives a character something, or takes something away, has to
    address the party with a selector, or name one of the adventure's `characters` by
    [`CharacterSpec.id`][osrlib.crawl.adventure.CharacterSpec.id], not a character id. A selector is a placeholder
    that the interpreter replaces with real character ids during play.
    [`GameSession.new`][osrlib.crawl.session.GameSession.new] gives out character ids, so a
    character id written in an adventure can't refer to a character. Every such command accepts
    [`"@party"`][osrlib.crawl.triggers.PARTY_SELECTOR] and
    [`"@first"`][osrlib.crawl.triggers.FIRST_LIVING_SELECTOR]. A
    [`RemoveItem`][osrlib.crawl.commands.RemoveItem] also accepts
    [`"@carrier"`][osrlib.crawl.triggers.CARRIER_SELECTOR]. Each of them accepts
    [`"@actor"`][osrlib.crawl.triggers.ACTOR_SELECTOR] in a trigger whose pattern is a `feature_used`, an
    `item_acquired`, a `parley_answered`, or a `member_joined`, and nowhere else. A
    [`CheckLoyalty`][osrlib.crawl.commands.CheckLoyalty] accepts only
    [`"@retainers"`][osrlib.crawl.triggers.RETAINERS_SELECTOR], in its `member_id`.

    A flag key can be set during play, so a reference to an unset flag is valid.

    Choose local IDs such as `silver-key` or `@key`. The function rejects IDs and references of the form
    `@<key>/<id>`, such as `@mines/silver-key`. The same restriction applies to a spell's
    `params["effect_kind"]` and the `params["kind"]` of a bundled monster's `disease` ability.
    The [adventure key][osrlib.crawl.states.AdventureState.key] matches `[a-z0-9][a-z0-9_-]{0,39}` and the
    ID after the slash must be nonempty. This restriction doesn't apply to display names or descriptions.
    [`load_game`][osrlib.persistence.load_game] still accepts older saves whose adventures use these IDs.

    You don't pass a magic-item catalog. You can't bundle magic items in an adventure, so the function
    loads the built-in one with [`load_magic_items`][osrlib.data.load_magic_items]. You don't pass a
    spell catalog either. The function combines the built-in catalog from
    [`load_spells`][osrlib.data.load_spells] with the bundled spells, checks that no bundled id repeats, and
    resolves the spell ids that a placed scroll or a grant states against the result.

    It checks quest ids and trigger ids separately, so a quest can have the same id as a trigger.

    The time grows with the number of entries in the document. On a laptop, a document of 8 MB with 20,000 triggers and
    600 dungeons takes about a quarter of a second, so a server that limits the size of an upload can validate it inside
    a request.

    An id has at most [`MAX_ID_LENGTH`][osrlib.crawl.adventure.MAX_ID_LENGTH] characters, a name at most
    [`MAX_NAME_LENGTH`][osrlib.crawl.adventure.MAX_NAME_LENGTH], and a text that play repeats at most
    [`MAX_TEXT_LENGTH`][osrlib.crawl.adventure.MAX_TEXT_LENGTH]. A bundled monster, item, or spell, or a lasting
    modifier, has at most [`MAX_TEMPLATE_LENGTH`][osrlib.crawl.adventure.MAX_TEMPLATE_LENGTH] as JSON. The function
    checks that first, and an adventure with anything longer gets no other check until you shorten it. The error lists
    the first 20 with the path, the length, the limit, and the start of each, and counts the rest. A saved game with
    anything longer in its adventure doesn't load either.

    Args:
        adventure: The adventure to check.
        monsters: The base monster catalog, usually [`load_monsters`][osrlib.data.load_monsters]`()`.
            The function combines it with the adventure's bundled monsters, and resolves every
            monster id against the result. Pass the base catalog, not one you have already combined
            with the bundle, or every bundled monster is reported as a repeated id.
        equipment: The base equipment catalog, usually
            [`load_equipment`][osrlib.data.load_equipment]`()`. The function combines it with the
            adventure's bundled items in the same way.

    Raises:
        ContentValidationError: If any check fails. The message starts with
            `adventure validation failed:` and lists problems on separate lines. After the length
            checks pass, it reports the first reserved ID it finds. Rename that ID and update
            its references before validating again.

    Examples:
        ```python
        from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
        from osrlib.crawl.dungeon import AreaSpec, DungeonSpec, KeyedEncounter, KeyedMonster, LevelSpec
        from osrlib.data import load_equipment, load_monsters
        from osrlib.errors import ContentValidationError

        hall = AreaSpec(
            id="hall",
            cells=((0, 0),),
            encounter=KeyedEncounter(monsters=(KeyedMonster(template_id="grue", count_fixed=1),)),
        )
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), areas=(hall,))
        broken = Adventure(
            name="A First Delve",
            town=TownSpec(name="Startingdale"),
            dungeons=(DungeonSpec(id="crypt", levels=(level,)),),
        )
        try:
            validate_adventure(broken, load_monsters(), load_equipment())
        except ContentValidationError as error:
            print(error)
        # adventure validation failed:
        # crypt level 1: area 'hall' references unknown monster 'grue'
        ```
    """
    _refuse_over_limits(adventure)
    setting, placement = adventure.setting, adventure.placement
    if setting is None or placement is None:
        errors = _adventure_problems(adventure, monsters, equipment)
    else:
        errors = [
            *(f"setting: {problem}" for problem in _setting_problems(setting, monsters, equipment)),
            *_placed_problems(adventure, setting, placement, monsters, equipment),
        ]
    _refuse_problems("adventure", errors)


def _refuse_problems(document: str, errors: list[str]) -> None:
    if errors:
        raise ContentValidationError(f"{document} validation failed:\n" + "\n".join(errors))


def _adventure_problems(
    adventure: Adventure,
    monsters: MonsterCatalog,
    equipment: EquipmentCatalog,
    placed: _Placed | None = None,
) -> list[str]:
    """Check the adventure against its base town or the merged home town for a placement."""
    errors: list[str] = []
    if reserved := _reserved_id(adventure):
        errors.append(f"id {reserved!r} is reserved for content from another adventure")
    magic = load_magic_items()
    own = {template.id for template in adventure.monsters}
    setting_monsters = () if placed is None else placed.setting.monsters
    around, _ = _effective_monsters(tuple(one for one in setting_monsters if one.id not in own), monsters)
    effective, conflicts = _effective_monsters(adventure.monsters, around)
    errors.extend(conflicts.lines("monster"))
    effective_items, item_conflicts = _effective_equipment(adventure, equipment)
    errors.extend(item_conflicts.lines("item"))
    effective_spells, spell_conflicts = _effective_spells(adventure, load_spells())
    errors.extend(spell_conflicts.lines("spell"))
    refs = _References(adventure, effective, effective_items, magic, effective_spells, placed)
    _validate_canonical_references(adventure, errors, placed)
    _validate_bundled_treasure(adventure.monsters, errors)
    _validate_character_ids(adventure, errors)
    _validate_bundled_ids(adventure.monsters, errors)
    _validate_disguises(effective, errors, checked={template.id for template in setting_monsters} - own)
    _validate_valuable_ids(refs, errors)
    seen_characters: set[str] = set()
    for character in adventure.characters:
        if character.id in seen_characters:
            errors.append(f"character {character.id!r}: id is not unique")
        seen_characters.add(character.id)
    _validate_characters(refs, errors)
    if placed is None:
        for dungeon_id in adventure.town.travel_turns:
            if dungeon_id not in refs.dungeons:
                errors.append(f"town travel names unknown dungeon {dungeon_id!r}")
        _validate_town(adventure.town, _TOWN_REF, refs, errors)
    else:
        # On a map only the features and the candidates of the adventure's own town are in play.
        _validate_town_retainers(adventure.town, _TOWN_REF, refs, errors)
        for feature in adventure.town.features:
            _validate_feature_acts(feature, _TOWN_REF, refs, errors)
    far_cells = _passage_far_cells(adventure)
    for dungeon in adventure.dungeons:
        if not any(level.entrance is not None for level in dungeon.levels):
            errors.append(f"dungeon {dungeon.id!r} has no entrance on any level")
        for level in dungeon.levels:
            owner = f"{dungeon.id} level {level.number}"
            on_level = _LevelReferences(level)
            feature_ids = [feature.id for feature in level.features]
            for area in level.areas:
                feature_ids.extend(feature.id for feature in area.features)
            if len(set(feature_ids)) != len(feature_ids):
                errors.append(f"{owner}: feature ids are not unique")
            if "pile" in feature_ids:
                # `TakeTreasure(feature_id="pile")` targets the cell's drop pile. The name is
                # reserved so that no authored feature id can collide with it.
                errors.append(f"{owner}: feature id 'pile' is reserved for drop piles")
            _validate_entrance(level, owner, errors)
            area_ids = [area.id for area in level.areas]
            if len(set(area_ids)) != len(area_ids):
                errors.append(f"{owner}: area ids are not unique")
            feature_id_set = set(feature_ids)
            for area_id in area_ids:
                if area_id in feature_id_set:
                    errors.append(f"{owner}: id {area_id!r} names both an area and a feature")
            claimed: dict[Position, AreaSpec] = {}
            for area in level.areas:
                subject = _Label(owner, "area", area.id)
                for cell in area.cells:
                    if not level.in_bounds(cell):
                        errors.append(f"{owner}: area {area.id!r} cell {cell} is out of bounds")
                earlier = [claimed[cell] for cell in area.cells if cell in claimed and claimed[cell] is not area]
                if len(earlier) == len(area.cells):
                    names = ", ".join(dict.fromkeys(repr(other.id) for other in earlier))
                    errors.append(
                        f"{owner}: area {area.id!r} has no cell of its own, "
                        f"because each of its cells belongs to an area listed before it: {names}"
                    )
                for cell in area.cells:
                    claimed.setdefault(cell, area)
                if area.trap is not None and area.trap.trigger == "open" and not _area_has_boundary_door(area, level):
                    errors.append(f"{owner}: area {area.id!r} has an open-trigger trap and no door on its boundary")
                _validate_trap(area.trap, level, subject, refs, errors)
                _validate_area_contents(area, owner, refs, errors)
                _validate_description_variants(area.description_when, subject, refs, errors)
                if area.encounter is not None and area.encounter.description_when:
                    _validate_description_variants(
                        area.encounter.description_when, f"{subject} encounter", refs, errors
                    )
                if area.encounter is not None and area.encounter.requires is not None:
                    for problem in _condition_problems((area.encounter.requires,), refs):
                        errors.append(f"{owner}: area {area.id!r} encounter requires {problem}")
                area_cells = frozenset(area.cells)
                for feature in area.features:
                    _validate_feature(feature, area, area_cells, on_level, owner, refs, errors)
                    if not feature.guarded and area.encounter is None:
                        errors.append(f"{owner}: feature {feature.id!r} sets guarded=False in an area with no monsters")
            for feature in level.features:
                _validate_feature(feature, None, frozenset(), on_level, owner, refs, errors)
                covering = None if feature.cell is None else on_level.area_at(feature.cell)
                if not feature.guarded and (covering is None or covering.encounter is None):
                    errors.append(f"{owner}: feature {feature.id!r} sets guarded=False on a cell with no monsters")
            _validate_wandering(level.wandering.table, owner, refs, errors)
            _validate_wandering_conditions(level.wandering.table, owner, refs, errors)
            for key, edge in level.edges.items():
                if not _edge_key_on_grid(key, level):
                    errors.append(f"{owner}: edge key {key!r} is not the edge_key of a side of a cell on the grid")
                if edge.door is not None:
                    _validate_gate(edge.door.requires, owner, f"door {key}", refs, errors)
                    if edge.door.key_item_id is not None and not refs.has_catalog_item(edge.door.key_item_id):
                        errors.append(f"{owner}: door {key} key references unknown item {edge.door.key_item_id!r}")
            passage_sides: set[tuple[Position, Direction]] = set()
            doubled_sides: set[tuple[Position, Direction]] = set()
            for transition in level.transitions:
                site = f"transition at {transition.position}"
                _validate_gate(transition.requires, owner, site, refs, errors)
                _validate_transition(transition, level, f"{owner}: {site}", refs, errors)
                if transition.kind != "passage" or transition.side is None:
                    continue
                _validate_passage(transition, transition.side, dungeon.id, on_level, owner, far_cells, errors)
                cell_side = (transition.position, transition.side)
                if cell_side in passage_sides and cell_side not in doubled_sides:
                    doubled_sides.add(cell_side)
                    errors.append(f"{owner}: two passages stand at {transition.position} {transition.side.value}")
                passage_sides.add(cell_side)
            _validate_hidden_transitions(level, owner, errors)
    seen_triggers: set[str] = set()
    for trigger in adventure.triggers:
        if trigger.id in seen_triggers:
            errors.append(f"trigger {trigger.id!r}: id is not unique")
        seen_triggers.add(trigger.id)
        _validate_trigger(trigger, refs, errors)
    seen_quests: set[str] = set()
    for quest in adventure.quests:
        if quest.id in seen_quests:
            errors.append(f"quest {quest.id!r}: id is not unique")
        seen_quests.add(quest.id)
        _validate_quest(quest, refs, errors)
    return errors


def home_town(adventure: Adventure, setting: Setting, placement: AdventurePlacement) -> TownSpec:
    """Build the home town for a placed adventure without changing either document.

    The setting supplies the name, descriptions, services, prices, and hiring rules. The adventure contributes
    town features and named candidates for hire. For each list, matching IDs replace the setting's entries in
    place. New entries follow in adventure order. If the town lacks explicit hiring rules and the adventure adds
    candidates, the defaults from [`TownRetainers`][osrlib.crawl.adventure.TownRetainers] apply.

    Args:
        adventure: Source of the additional features and candidates.
        setting: Map and towns to choose from.
        placement: The placement whose `town` ID selects the base town.

    Returns:
        A new [`TownSpec`][osrlib.crawl.adventure.TownSpec] with an empty `travel_turns` mapping.

    Raises:
        ValueError: If the town ID is unknown or the merged list exceeds 100 distinct candidates.

    Examples:
        ```python
        from osrlib.crawl.adventure import (
            Adventure,
            AdventurePlacement,
            Setting,
            SettingTown,
            TownSpec,
            home_town,
        )
        from osrlib.crawl.dungeon import FeatureSpec
        from osrlib.crawl.region import RegionSpec

        vale = Setting(
            id="ashvale",
            name="The Ashvale",
            region=RegionSpec(rows=("PP",), legend={"P": "clear"}),
            towns=(SettingTown(id="alder", at="0101", town=TownSpec(name="Alder")),),
        )
        patron = FeatureSpec(id="patron", kind="custom", name="The Patron")
        placement = AdventurePlacement(town="alder")
        errand = Adventure(
            name="An Errand", town=TownSpec(name="Anytown", features=(patron,)), setting=vale, placement=placement
        )
        town = home_town(errand, vale, placement)
        print(town.name, [feature.id for feature in town.features])
        # Alder ['patron']
        ```
    """
    town = setting.town(placement.town).town
    return _joined_town(town, adventure.town.features, _named_candidates(adventure.town))


def _joined_town(
    town: TownSpec, features: tuple[FeatureSpec, ...], added: tuple[RetainerCandidate, ...] = ()
) -> TownSpec:
    """Return a setting's town with the features and the candidates that an adventure adds."""
    changes: dict[str, object] = {"features": _with_added(town.features, features), "travel_turns": FrozenMap()}
    if added:
        rules = town.retainers or TownRetainers()
        changes["retainers"] = rules.model_copy(update={"candidates": _with_added(rules.candidates, added)})
    return town.model_copy(update=changes)


def _named_candidates(town: TownSpec) -> tuple[RetainerCandidate, ...]:
    return town.retainers.candidates if town.retainers is not None else ()


def _with_added[Entry: FeatureSpec | RetainerCandidate](
    entries: tuple[Entry, ...], added: tuple[Entry, ...]
) -> tuple[Entry, ...]:
    """Return a setting's entries and an adventure's, which take the places of those with the same ids."""
    return tuple({entry.id: entry for entry in (*entries, *added)}.values())


def validate_setting(setting: Setting) -> None:
    """Check a setting independently of any adventure.

    Use this after editing a map or loading a draft. On success the function returns `None` without changing
    the setting. It checks the following constraints.

    - Every address lies on the map. Each route joins adjacent dry hexes, including rivers.
    - Each town occupies dry land with at least one dry neighbour. Towns needn't all be connected.
    - A hex can have one town, one named place, and one zone. Town IDs must be unique, as must zone IDs.
    - Monster IDs, disguises, and treasure types must resolve against the built-in and setting catalogs.
    - Town services, features, hiring, and zone tables must work independently of any adventure. Use built-in
      items and classes in references. Town `travel_turns` keys need no matching dungeon.
    - IDs can't use the reserved form `@<key>/<id>`. Length limits match those for
      [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] and apply before other checks.

    Args:
        setting: The [`Setting`][osrlib.crawl.adventure.Setting] to check before placing adventures on it.

    Raises:
        ContentValidationError: If any check fails. The message starts with `setting validation failed:` and lists
            problems on separate lines.

    Examples:
        ```python
        from osrlib.crawl.adventure import Setting, SettingTown, TownSpec, validate_setting
        from osrlib.crawl.region import RegionSpec, RouteSpec
        from osrlib.errors import ContentValidationError

        broken = Setting(
            id="ashvale",
            name="The Ashvale",
            region=RegionSpec(
                rows=("FPW", "FPW"),
                legend={"F": "forest", "P": "clear", "W": "water"},
                routes=(RouteSpec(kind="road", name="The Low Road", path=("0101", "0202", "0302")),),
            ),
            towns=(SettingTown(id="alder", at="0104", town=TownSpec(name="Alder")),),
        )
        try:
            validate_setting(broken)
        except ContentValidationError as error:
            print(error)
        # setting validation failed:
        # routes[0] 'The Low Road': on water: 0302
        # routes[0] 'The Low Road': not neighbours: 0101 and 0202
        # town 'alder': off the map: 0104
        ```
    """
    _refuse_over_limits(setting, "setting")
    errors = _setting_problems(setting, load_monsters(), load_equipment())
    if reserved := _reserved_id(setting):
        errors.insert(0, f"id {reserved!r} is reserved for content from another adventure")
    _refuse_problems("setting", errors)


def _setting_problems(setting: Setting, monsters: MonsterCatalog, equipment: EquipmentCatalog) -> list[str]:
    errors = _map_problems(setting)
    effective, conflicts = _effective_monsters(setting.monsters, monsters)
    errors.extend(conflicts.lines("monster"))
    _validate_bundled_treasure(setting.monsters, errors)
    _validate_bundled_ids(setting.monsters, errors)
    _validate_disguises(effective, errors)
    # An adventure with nothing in it but the setting has exactly what a setting's conditions can name.
    first = setting.towns[0]
    empty = Adventure(name="", town=first.town, setting=setting, placement=AdventurePlacement(town=first.id))
    refs = _References(empty, effective, equipment, load_magic_items(), load_spells())
    for zone in setting.region.zones:
        owner = f"zone {zone.id!r}"
        _validate_wandering(zone.table, owner, refs, errors)
        _validate_wandering_conditions(zone.table, owner, refs, errors)
    for town in setting.towns:
        _validate_town(town.town, f"town {town.id!r}", refs, errors)
    return errors


def _map_problems(setting: Setting) -> list[str]:
    """Return what's wrong with where things are on a setting's map. Each line has all the hexes with one problem."""
    region = setting.region
    errors: list[str] = []
    for index, route in enumerate(region.routes):
        owner = f"routes[{index}]" + (f" {route.name!r}" if route.name else "")
        _validate_hexes(route.path, region, owner, errors, dry=True)
        steps = dict.fromkeys(pairwise(route.path))
        if gaps := [f"{one} and {other}" for one, other in steps if hex_distance(one, other) != 1]:
            errors.append(f"{owner}: not neighbours: {', '.join(gaps)}")
    places: set[str] = set()
    for place in region.places:
        owner = f"place {place.name!r}"
        _validate_hexes((place.at,), region, owner, errors)
        if place.at in places:
            errors.append(f"{owner}: already the hex of another place: {place.at}")
        places.add(place.at)
    zones: set[str] = set()
    zoned: set[str] = set()
    for zone in region.zones:
        owner = f"zone {zone.id!r}"
        if zone.id in zones:
            errors.append(f"{owner}: id is not unique")
        zones.add(zone.id)
        _validate_hexes(zone.hexes, region, owner, errors)
        if shared := [address for address in dict.fromkeys(zone.hexes) if address in zoned]:
            errors.append(f"{owner}: already in another zone: {', '.join(shared)}")
        zoned.update(zone.hexes)
    if region.charted != "all":
        _validate_hexes(region.charted, region, "charted", errors)
    towns: set[str] = set()
    settled: set[str] = set()
    for town in setting.towns:
        owner = f"town {town.id!r}"
        if town.id in towns:
            errors.append(f"{owner}: id is not unique")
        towns.add(town.id)
        _validate_hexes((town.at,), region, owner, errors, dry=True)
        if _on_dry_land(town.at, region) and region.open_way(town.at, HexDirection.NORTH) is None:
            errors.append(f"{owner}: no way out on foot: {town.at}")
        if town.at in settled:
            errors.append(f"{owner}: already the hex of another town: {town.at}")
        settled.add(town.at)
    return errors


def _on_dry_land(address: str, region: RegionSpec) -> bool:
    return region.in_bounds(address) and TERRAIN_RULES[region.terrain(address)].walkable


def _validate_hexes(
    addresses: Iterable[str], region: RegionSpec, owner: str, errors: list[str], *, dry: bool = False
) -> None:
    """Report the addresses that are off the map, and, for something that has to be on `dry` land, those on water."""
    off: list[str] = []
    wet: list[str] = []
    for address in dict.fromkeys(addresses):
        if not region.in_bounds(address):
            off.append(address)
        elif dry and not _on_dry_land(address, region):
            wet.append(address)
    if off:
        errors.append(f"{owner}: off the map: {', '.join(off)}")
    if wet:
        errors.append(f"{owner}: on water: {', '.join(wet)}")


def validate_placement(adventure: Adventure, setting: Setting, placement: AdventurePlacement) -> None:
    """Check an adventure against a particular setting and placement.

    Call [`validate_setting`][osrlib.crawl.adventure.validate_setting] first to catch problems in the setting
    itself. For a bundled pair, [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] runs both checks.
    Success returns `None` and leaves the inputs unchanged.

    Validation checks the adventure against the setting's daylight hours, monster catalog, and the town returned by
    [`home_town`][osrlib.crawl.adventure.home_town]. For example, a trigger that waits for a treasure sale needs a
    treasure buyer there. Only features and named candidates come from the original town.

    - The home town must exist. If the adventure adds candidates, it needs a hiring hall and at most 100 distinct
      candidates after merging.
    - Every listed dungeon ID must exist and each site must lie on dry land within the map.
    - Each shared flag needs a distinct setting key. Site and guide conditions must resolve in the adventure.
    - The two documents can't define monsters with the same ID.
    - Triggers and quests that wait for dawn or dusk require a change between night and day.

    A missing site or a site cut off by water is valid because another dungeon might lead there.
    [`review_adventure`][osrlib.crawl.review.review_adventure] reports both for a bundled map.

    Args:
        adventure: The adventure to check, including its dungeons, triggers, and quests.
        setting: The setting to use for this check, even if the adventure bundles a different one.
        placement: The home town, sites, flag pairs, and guide conditions to check.

    Raises:
        ContentValidationError: If any check fails. The message starts with `placement validation failed:` and lists
            problems on separate lines.

    Examples:
        ```python
        from osrlib.crawl.adventure import (
            Adventure,
            AdventurePlacement,
            Setting,
            SettingTown,
            SitePlacement,
            TownSpec,
            validate_placement,
        )
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.region import RegionSpec
        from osrlib.errors import ContentValidationError

        vale = Setting(
            id="ashvale",
            name="The Ashvale",
            region=RegionSpec(rows=("PP", "PP"), legend={"P": "clear"}),
            towns=(SettingTown(id="alder", at="0101", town=TownSpec(name="Alder")),),
        )
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        delve = Adventure(
            name="A First Delve",
            town=TownSpec(name="Startingdale"),
            dungeons=(DungeonSpec(id="crypt", levels=(level,)),),
        )
        placement = AdventurePlacement(town="elder", dungeons={"crypt": SitePlacement(at="0301")})
        try:
            validate_placement(delve, vale, placement)
        except ContentValidationError as error:
            print(error)
        # placement validation failed:
        # placement names unknown town 'elder'
        # site of dungeon 'crypt': off the map: 0301
        ```
    """
    _refuse_over_limits(adventure, "placement")
    _refuse_over_limits(setting, "placement")
    _refuse_over_limits(placement, "placement")
    errors = _placed_problems(adventure, setting, placement, load_monsters(), load_equipment())
    if reserved := _reserved_id(placement):
        errors.insert(0, f"id {reserved!r} is reserved for content from another adventure")
    _refuse_problems("placement", errors)


def _placed_problems(
    adventure: Adventure,
    setting: Setting,
    placement: AdventurePlacement,
    monsters: MonsterCatalog,
    equipment: EquipmentCatalog,
) -> list[str]:
    """Return what's wrong with an adventure where it's placed, and nothing that's wrong with the setting alone."""
    items, _ = _effective_equipment(adventure, equipment)
    refs = _References(adventure, monsters, items, load_magic_items(), load_spells())
    placed, errors = _place(adventure, setting, placement)
    for dungeon_id, site in placement.dungeons.items():
        if site.shown_when is not None:
            for problem in _condition_problems((site.shown_when,), refs):
                errors.append(f"site of dungeon {dungeon_id!r}: shown_when references {problem}")
    for problem in _condition_problems(placement.guided_when, refs):
        errors.append(f"placement guided_when references {problem}")
    of_setting = {template.id for template in setting.monsters}
    for template_id in dict.fromkeys(template.id for template in adventure.monsters if template.id in of_setting):
        errors.append(f"monster id {template_id!r} is bundled by both the adventure and the setting")
    errors.extend(adventure._waits_for_no_dawn(setting.dawn_hour, setting.dusk_hour))
    errors.extend(_adventure_problems(adventure, monsters, equipment, placed))
    return errors


def _place(adventure: Adventure, setting: Setting, placement: AdventurePlacement) -> tuple[_Placed, list[str]]:
    """Check the home town, sites and flag pairs, including for games and campaigns loaded from saves."""
    errors: list[str] = []
    placed = _Placed(setting, placement.town, _placed_home(adventure, setting, placement, errors))
    dungeons = {dungeon.id for dungeon in adventure.dungeons}
    for dungeon_id, site in placement.dungeons.items():
        if dungeon_id not in dungeons:
            errors.append(f"placement names unknown dungeon {dungeon_id!r}")
        _validate_hexes((site.at,), setting.region, f"site of dungeon {dungeon_id!r}", errors, dry=True)
    shared: dict[str, str] = {}
    for own, flag in placement.flags.items():
        if flag in shared:
            errors.append(f"placement pairs setting flag {flag!r} with both {shared[flag]!r} and {own!r}")
        shared.setdefault(flag, own)
    return placed, errors


def _bundled_place(adventure: Adventure) -> _Placed | None:
    """Return the map that an adventure bundles, with its home town there as it is in play, or `None` without a map.

    Raises:
        ContentValidationError: If a town, a route, or a site is off the map or in the water, or the home town isn't on
            the map. Play looks each of them up with a lookup that raises.
    """
    if adventure.setting is None or adventure.placement is None:
        return None
    placed, errors = _place(adventure, adventure.setting, adventure.placement)
    if problems := [*_map_problems(adventure.setting), *errors]:
        raise ContentValidationError("the adventure can't be played on its map:\n" + "\n".join(problems))
    return placed


def _placed_home(adventure: Adventure, setting: Setting, placement: AdventurePlacement, errors: list[str]) -> TownSpec:
    """Return the home town of a placed adventure, for the checks of what the adventure needs there.

    If the town ID is unknown, consider features from every town to avoid reporting spurious missing references.
    If the merged candidate list is too long, omit the extra candidates so other checks can still run.
    """
    own = adventure.town.features
    town = next((town.town for town in setting.towns if town.id == placement.town), None)
    if town is None:
        errors.append(f"placement names unknown town {placement.town!r}")
        return TownSpec(name="", features=own)
    added = _named_candidates(adventure.town)
    if added and TownServiceKind.HIRING_HALL not in town.service_kinds:
        errors.append(
            f"the adventure's town names retainer candidates, and home town {placement.town!r} has no hiring_hall"
        )
    count = len({candidate.id for candidate in (*_named_candidates(town), *added)})
    if count > 100:
        errors.append(
            f"home town {placement.town!r} has {count} retainer candidates with the adventure's, and a town has at "
            "most 100"
        )
        return _joined_town(town, own)
    return home_town(adventure, setting, placement)


class AdventureLength(_Model):
    """How long an adventure is: a coarse size for a player, and the counts behind it for the referee.

    [`measure_adventure`][osrlib.crawl.adventure.measure_adventure] returns one. Show a player who is
    choosing an adventure `size` alone. The three counts are for the author and the referee, not for the
    players. How deep a dungeon goes, how many rooms it has, and how many of them are guarded are things a
    party finds out by playing, and the player view never shows them. So send a player's client `size`,
    never this whole model.

    The model is frozen.

    Attributes:
        size: The size, for a player to read.
        level_count: The number of dungeon levels, for the author and the referee.
        area_count: The number of areas, for the author and the referee.
        keyed_encounter_count: The number of keyed encounters, for the author and the referee.

    Examples:
        ```python
        from osrlib.crawl.adventure import AdventureLength

        length = AdventureLength(size="medium", level_count=2, area_count=34, keyed_encounter_count=12)
        print(length.model_dump(include={"size"}))  # what a player may see
        # {'size': 'medium'}
        ```
    """

    model_config = ConfigDict(frozen=True)

    size: Literal["small", "medium", "large"]
    """The adventure's coarse size, which a player may see before play: `"small"` for up to 23 areas,
    `"medium"` for 24 to 54, and `"large"` for 55 or more. The names are those of
    [`ADVENTURE_SIZES`][osrlib.crawl.generation.ADVENTURE_SIZES], and an adventure from
    [`generate_adventure`][osrlib.crawl.generation.generate_adventure] measures as the size it was asked
    for."""
    level_count: int = Field(ge=0)
    """How many levels the adventure's dungeons have in all. For the author and the referee, not for the players."""
    area_count: int = Field(ge=0)
    """How many keyed areas, such as rooms and caves, those levels have in all. For the author and the referee, not
    for the players."""
    keyed_encounter_count: int = Field(ge=0)
    """How many of those areas have a keyed [`encounter`][osrlib.crawl.dungeon.AreaSpec.encounter]. It leaves out
    wandering monsters and the monsters that a trigger brings in. For the author and the referee, not for the
    players."""


def measure_adventure(adventure: Adventure) -> AdventureLength:
    """Measure how long an adventure is, as a coarse size and the counts of its levels, areas, and encounters.

    Call it to label an adventure in a list, so a person can choose one that fits the time they have, or to report
    on a document as you write it. Only the result's
    [`size`][osrlib.crawl.adventure.AdventureLength.size] is safe to show a player. The counts tell them what's
    in the dungeon, so show those to the author and the referee alone.

    The size comes from the number of areas in the whole adventure: up to 23 is `"small"`, 24 to 54 is `"medium"`,
    and 55 or more is `"large"`. The limits are osrlib's, halfway between the numbers of rooms that the sizes of
    [`generate_adventure`][osrlib.crawl.generation.generate_adventure] have. Cells outside every area, such as
    corridors, don't count, so a dungeon drawn with no areas is small.

    Args:
        adventure: The adventure to measure. It doesn't have to pass
            [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] first.

    Returns:
        The size and the counts.

    Raises:
        ValueError: If `adventure` isn't an [`Adventure`][osrlib.crawl.adventure.Adventure].

    Examples:
        ```python
        from osrlib.crawl.adventure import TownSpec, measure_adventure
        from osrlib.crawl.generation import generate_adventure

        generated = generate_adventure(name="The Barrow", town=TownSpec(name="Hollin"), seed=7, size="medium")
        length = measure_adventure(generated.adventure)

        print(length.size)  # for anyone
        # medium
        print(length.level_count, length.area_count, length.keyed_encounter_count)  # for the referee
        # 2 34 11
        ```
    """
    if not isinstance(adventure, Adventure):
        raise ValueError(f"adventure must be an Adventure, got {adventure!r}")
    levels = [level for dungeon in adventure.dungeons for level in dungeon.levels]
    areas = [area for level in levels for area in level.areas]
    size: Literal["small", "medium", "large"] = "large"
    if len(areas) <= _SMALL_AREAS_LIMIT:
        size = "small"
    elif len(areas) <= _MEDIUM_AREAS_LIMIT:
        size = "medium"
    return AdventureLength(
        size=size,
        level_count=len(levels),
        area_count=len(areas),
        keyed_encounter_count=sum(area.encounter is not None for area in areas),
    )


class UnknownField(_Model):
    """A field in an adventure document that the adventure's models don't define.

    [`find_unknown_fields`][osrlib.crawl.adventure.find_unknown_fields] returns one for each such field.

    Loading the document drops the field without an error, so it has no effect on play. It's
    usually a misspelling, a field that belongs on another model, or a field from a newer osrlib.
    Show it to the author before you save the document, because a save from the loaded
    [`Adventure`][osrlib.crawl.adventure.Adventure] doesn't contain it.

    The model is frozen. Its `model_dump(mode="json")` returns `path`, `model`, and `location`,
    which you can send to a client.

    Examples:
        ```python
        from osrlib.crawl.adventure import UnknownField

        warning = UnknownField(path=("dungeons", 0, "levels", 0, "areas", 2, "trap", "target"), model="TrapSpec")
        print(warning.location)
        # dungeons[0].levels[0].areas[2].trap.target
        ```
    """

    model_config = ConfigDict(frozen=True)

    path: tuple[str | int, ...] = Field(min_length=1)
    """The steps from the root of the document to the field, where a string is a key of an object and an integer is an
    index into an array. Follow the steps through the document to reach the field: the last step is the field's own
    key, and the steps before it reach the object that contains it. A step is always a key or an index of the document
    itself, so the path of a field inside a member of a discriminated union, such as a command among a trigger's
    `consequences`, has no step for the union's tag. `model` names the member instead. This is where the path differs
    from the `loc` of a pydantic validation error, which adds the tag as a step."""
    model: str
    """The class name of the model that the object containing the field validates as, such as `"TrapSpec"` or, for a
    command in a trigger's `consequences`, `"GrantCoins"`."""

    @computed_field
    @property
    def location(self) -> str:
        """The path as one string to show the author, such as `dungeons[0].levels[0].areas[2].trap.target`.

        An index is in brackets. A key made of ASCII letters, digits, and underscores, not starting with a digit,
        follows a dot, or starts the string. Any other key is in brackets, encoded as a JSON string with non-ASCII
        letters kept, such as `edges["1,0:west"]`. So an index and a key never read the same, and the string holds no
        raw newline or control character.
        """
        return _location(self.path)


def find_unknown_fields(
    document: object, *, kind: Literal["adventure", "setting", "placement"] = "adventure"
) -> tuple[UnknownField, ...]:
    """Find unknown fields in an adventure, a setting, or a placement.

    Call it on the raw document, the `dict` you parsed from JSON, before you validate it, and show
    each warning to the author. It's for authoring tools and scripts. Validating the document with
    `Adventure.model_validate` ignores a field that the models don't define, so a misspelled field, such as
    `target` for a trap's `affects`, loads without an error and does nothing in play. This
    function finds those fields. It doesn't change what loading accepts: a document with unknown
    fields still validates and plays as before, and
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] still checks the loaded
    adventure.

    It checks the whole document, with everything the adventure bundles: the town, the dungeons
    and their levels, areas, features, traps, keyed encounters, and treasure, the bundled
    monsters, items, and spells, and the triggers and quests. A command that a trigger or a quest
    runs as a consequence or a reward is checked as any other model is, although a command you
    pass to [`GameSession.execute`][osrlib.crawl.session.GameSession.execute] ignores unknown
    fields by design. It reads the models' field definitions, so it covers a field that a
    later osrlib adds without a change of its own. It accepts a field by its name or by its
    alias, finds the member of a discriminated union by the member's tag, and reads the keys of
    a mapping field, such as a level's `edges`, as data rather than field names.

    The function doesn't validate the document. It skips a part of the document whose structure
    doesn't fit the model there, and checks the rest. Examples are a string where a model is
    expected, and a union member whose tag is missing or matches no member. The function returns
    no warning for that part, and validating the document reports the part as an error. A
    document that isn't a JSON object returns no warnings. The function never raises for a value
    parsed from JSON.

    Args:
        document: The raw JSON object. For a setting you can also pass the entire document from
            [`save_setting`][osrlib.persistence.save_setting]. Paths then start with `payload`.
        kind: Which model to check. Defaults to `"adventure"`. A setting envelope identifies itself.

    Returns:
        One [`UnknownField`][osrlib.crawl.adventure.UnknownField] for each unknown field, in the
        order they appear in the document. The tuple is empty when every field is known.

    Examples:
        ```python
        from osrlib.crawl.adventure import Adventure, find_unknown_fields

        document = {
            "name": "A First Delve",
            "town": {"name": "Startingdale"},
            "dungeons": [
                {
                    "id": "crypt",
                    "levels": [
                        {
                            "number": 1,
                            "width": 1,
                            "height": 1,
                            "entrance": [0, 0],
                            "areas": [
                                {
                                    "id": "hall",
                                    "cells": [[0, 0]],
                                    "trap": {
                                        "kind": "room",
                                        "trigger": "enter",
                                        "effect": {"damage_dice": "1d6"},
                                        "target": "party",
                                    },
                                }
                            ],
                        }
                    ],
                }
            ],
        }
        for warning in find_unknown_fields(document):
            print(warning.location, warning.model)
        # dungeons[0].levels[0].areas[0].trap.target TrapSpec

        adventure = Adventure.model_validate(document)  # still loads, without the field
        print(adventure.dungeon("crypt").level(1).areas[0].trap.affects)
        # triggerer
        ```
    """
    prefix: tuple[str, ...] = ()
    if isinstance(document, Mapping) and document.get("kind") == "setting" and "payload" in document:
        kind, document, prefix = "setting", document["payload"], ("payload",)
    roots = {"adventure": Adventure, "setting": Setting, "placement": AdventurePlacement}
    if kind not in roots:
        raise ValueError(f"unknown document kind {kind!r}")
    return tuple(
        UnknownField(path=(*prefix, *path), model=model) for path, model in _unknown_fields(roots[kind], document)
    )

"""Snapshots for players and referees during and between games.

Between games, call [`Campaign.view`][osrlib.crawl.campaign.Campaign.view] for a
[`CampaignView`][osrlib.crawl.views.CampaignView] with the run history, adventures, and party.
For the [`PartyView`][osrlib.crawl.views.PartyView] alone, call
[`PartyState.view`][osrlib.crawl.states.PartyState.view].

During play, call [`GameSession.view`][osrlib.crawl.session.GameSession.view] with a
[`Visibility`][osrlib.core.events.Visibility] after each command. `Visibility.PLAYER`
returns a [`PlayerView`][osrlib.crawl.views.PlayerView], what a player may see, and
`Visibility.REFEREE` returns a [`RefereeView`][osrlib.crawl.views.RefereeView] with hidden game
information. [`build_player_view`][osrlib.crawl.views.build_player_view] and
[`build_referee_view`][osrlib.crawl.views.build_referee_view] are the builders that
method calls.

The game builds both views from its current state. Only the referee view includes
the event log. Commands in
[`osrlib.crawl.commands`][osrlib.crawl.commands] take the ids from
[`MemberView.id`][osrlib.crawl.views.MemberView.id],
[`EncounterGroupView.id`][osrlib.crawl.views.EncounterGroupView.id], and
[`EncounterMemberView.id`][osrlib.crawl.views.EncounterMemberView.id].

The player view has a fixed list of fields, each one safe to show a player. It includes:

- each party member's character sheet, with every number on a B/X character sheet, and the
  party's location and facing
- for a companion the referee controls, only what the party can observe: the name, the class, the weapon
  in hand, the armour and shield worn, the conditions, and whether they are dead
- the players' chart, the party's estimated position, and the next moves on a setting's map
- the mapped cells and their edges: the cells the party walked, the cells its light has
  shown it, and what its light shows right now, with an undiscovered secret door shown
  as wall
- piles on dungeon cells the party has walked and the pile on the current hex
- entered dungeons and areas, with only the area cells the party has walked
- known custom features, caches, transitions, and the entrance, plus the safe feature handles
  treasure commands accept
- the active effects on party members, with their remaining durations
- the elapsed clock and the session mode
- the journal, and the active and failed quests with their revealed objectives
- the public state of the current encounter or battle
- fatigue, exhaustion, and deprivation status
- how long the party's light and food will last
- the adventure's and the town's public prose

It never includes:

- geometry the party hasn't explored, or undiscovered traps and secret doors
- monster hit points or stat internals
- the sheet of a companion the referee controls: the ability scores, alignment, level, experience, spells,
  pack, and hit points
- the outcomes of referee-visibility rolls
- session flags, trigger fired-marks, or referee notes
- the logic of a quest (its activation and failure clauses, patterns, conditions, and rewards), its
  hidden objectives, or any quest the party hasn't taken on yet or has completed
- the RNG state, the master seed, or the player-handle key, which only the save contains

Use the referee view for an LLM referee, a debugging panel, or a test. Its fields are flat,
so you can read `view.monsters[0].current_hp` and `view.flags["key"]`. To store a game, use
[`save_game`][osrlib.persistence.save_game]. The save has a separate, nested format.

Keep the referee view on the server. Send players the player view and events filtered through
[`player_copy`][osrlib.crawl.events.player_copy]. The guide [Views and visibility](https://mmacy.github.io/osrlib-python/guides/views-and-visibility/)
shows how to use both views.

Typical usage:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.events import Visibility
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EnterDungeon, SpawnMonsters
from osrlib.crawl.dungeon import DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession

rules = Ruleset()
stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
hero = create_character(
    name="Hild",
    class_id="fighter",
    alignment=Alignment.LAWFUL,
    ruleset=rules,
    stream=stream,
).character
# A corridor four cells long, so the party sees 30 feet down it.
corridor = {f"{x},0:west": Edge(kind=EdgeKind.OPEN) for x in range(1, 4)}
level = LevelSpec(number=1, width=4, height=1, entrance=(0, 0), edges=corridor)
crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
session = GameSession.new(Party(members=[hero]), adventure, seed=7)
session.execute(EnterDungeon(dungeon_id="crypt"))
session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30))

# The player sees the party's sheets and the goblins down the corridor, not their hit points.
player = session.view(Visibility.PLAYER)
for member in player.party:
    print(member.name, member.current_hp, member.max_hp)
# Hild 3 3
group = player.encounter.groups[0]
print(group.label, group.count, group.distance_feet)
# goblin 2 30
print([(member.id, member.status, member.helpless) for member in group.members])
# [('monster-0001', 'alive', False), ('monster-0002', 'alive', False)]

# The referee sees each monster's hit points.
referee = session.view(Visibility.REFEREE)
print([monster.current_hp for monster in referee.monsters])
# [1, 3]
```
"""

import itertools
from collections.abc import Callable, Iterable, Mapping
from copy import deepcopy
from typing import Annotated, Any, Literal, NamedTuple, get_args

from pydantic import (
    ConfigDict,
    Field,
    SerializeAsAny,
    SerializerFunctionWrapHandler,
    ValidationInfo,
    field_validator,
    model_serializer,
    model_validator,
)

from osrlib.core._params import _optional_whole_number_param
from osrlib.core.abilities import MAX_SCORE, MIN_SCORE, AbilityScore, AdjustmentLimits, adjustment_limits
from osrlib.core.character import AbilityScoreRolls, Character, _armour_as_tested, validate_class_choice
from osrlib.core.classes import ClassDefinition, level_title
from osrlib.core.clock import ROUNDS_PER_DAY, ROUNDS_PER_TURN
from osrlib.core.combat import _HELPLESS, TargetingMode, _next_rest_day_heals, _scaled_feet
from osrlib.core.effects import Condition, EffectsLedger, ModifierSpec, _light_radius_feet, has_condition
from osrlib.core.events import Event
from osrlib.core.frozen import _Model
from osrlib.core.items import (
    _MASKED_CATEGORY_NAMES,
    Coins,
    GearTemplate,
    ItemInstance,
    MagicItemCategory,
    MagicItemInstance,
    MissileRanges,
    RangeBand,
    ValuableInstance,
    WeaponTemplate,
    _ammunition_base,
    _ammunition_template,
    _masked_names,
    _movement_bands,
    _player_item_names,
    _room_left_coins,
    _scroll_spells,
    _valuable_own_names,
    _with_article,
    magic_item_template,
    tracked_weight_coins,
)
from osrlib.core.monsters import (
    AttackRoutine,
    IdAllocator,
    MonsterAttack,
    MonsterInstance,
    MonsterTemplate,
    _regular_plural,
)
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset, XpAwardTiming
from osrlib.core.spells import (
    ManualTarget,
    RangeSpec,
    SpellMode,
    SpellTemplate,
    _missile_count,
    _needs_creatures,
    _reverses_at,
    _scaled_range,
    caster_profile,
    minimum_caster_level,
)
from osrlib.core.tables import ReactionResult
from osrlib.core.validation import Rejection
from osrlib.core.wilderness import HEX_PARTS, Terrain, rounds_to_leave
from osrlib.crawl import _away, _control, _expeditions, _lifecycle, _pay
from osrlib.crawl._adventure_index import _adventure_index
from osrlib.crawl._arrival import _calm_group_here, _cannot_move_rejection
from osrlib.crawl._chart import _Chart, _look
from osrlib.crawl._class_choice import _adventuring_classes, _class_choice_rejections
from osrlib.crawl._descriptions import _current_description
from osrlib.crawl._doors import _door_reading, _held, _known_doors_here, _listen_rejections, _pick_lock_rejections
from osrlib.crawl._feature_handles import (
    _area_handle,
    _authored_feature_id,
    _CacheFinder,
    _current_cache_handles,
    _current_feature_candidates,
    _feature_shown,
    _FeatureCandidates,
    _generated_feature_id,
    _parse_cell_location,
    _session_feature_handles,
    _shown_uses,
    _town_feature_candidates,
    _use_handle,
)
from osrlib.crawl._feature_use import _use_feature_rejections, _use_rejections_by_member
from osrlib.crawl._group_fields import _group_fields
from osrlib.crawl._hidden import _cache_unfound, _transition_unfound
from osrlib.crawl._hiring import _offer_rejections, _search_fee_gp, _seek_rejections
from osrlib.crawl._items import _take_source_rejection
from osrlib.crawl._journey import _believed_at, _entrances, _Sight, _sight
from osrlib.crawl._lasting_modifiers import _is_lasting_modifier, _modifier_view_fields
from osrlib.crawl._light import _burn_rounds, _lantern_free, _light_carry_rejection, _light_reveal, _party_open_flame
from osrlib.crawl._member_facts import _MemberFacts
from osrlib.crawl._movement import _enter_dungeon_refusal, _most_columns, _party_columns_rejections
from osrlib.crawl._party_location import _can_travel_to_town, _level, _pile_site, _range_scale
from osrlib.crawl._party_members import (
    _load_limit_coins,
    _member_able,
    _member_movement_rate,
    _member_unable,
    _slowed_rate,
)
from osrlib.crawl._readings import _Readings
from osrlib.crawl._readying import _ready_item_rejections, _ready_rejections, _readyable_ids
from osrlib.crawl._search import _inspect_rejections, _remove_trap_rejections, _search_rejections
from osrlib.crawl._spells import _cast_context
from osrlib.crawl._start import _stand_in
from osrlib.crawl._stated_hit_points import (
    _creatures_with_stated_hit_points,
    _reduced_companions,
    _referee_companion_ids,
)
from osrlib.crawl._town import (
    _sell_rejections,
    _service_refusal,
    _temple_funds_gp,
    _temple_modes,
    _temple_offer,
    _temple_spell,
)
from osrlib.crawl._travel import (
    _FORCED_MARCH_ROUNDS,
    _MARCH_ROUNDS,
    _MARCHES_PER_REST,
    _camp_rounds,
    _can_force,
    _enter_town_refusal,
    _keeps_course,
    _leave_dungeon_refusal,
    _marching_day,
    _owes_rest,
    _travel_refusal,
)
from osrlib.crawl._waking import _sleeper_rejection
from osrlib.crawl.adventure import Adventure, Setting
from osrlib.crawl.battle import BattleState, _rank_width
from osrlib.crawl.commands import (
    ALL_COMMAND_CLASSES,
    REFEREE_CONDITIONS,
    BattleDeclaration,
    Command,
    CommandKind,
    EngageBattle,
    EnterDungeon,
    EnterTown,
    Evade,
    JoinParty,
    LeaveDungeon,
    LeaveParty,
    OfferRetainer,
    PlaceParty,
    PurchaseHealing,
    ReadyItem,
    Rest,
    Search,
    SeekRetainers,
    SellTreasure,
    SessionMode,
    SetOut,
    TacticalDeclaration,
    TakeControl,
    TakeItems,
    TownServiceKind,
    Travel,
    TurnUndead,
    WakeMember,
)
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DropPile,
    DungeonState,
    EdgeKind,
    FeatureSpec,
    GeneratedCache,
    PartyLocation,
    Position,
    PriceSpec,
    _edge_ref_parts,
    _known_trap_state,
    _level_key_parts,
    _pile_goods,
    cell_ref,
    edge_key,
    edge_ref,
    step,
)
from osrlib.crawl.encounter import (
    _EVADE_DROPS,
    EncounterState,
    _chase_pursuers,
    _engage_rejections,
    _evade_rejections,
    _group_able_to_pursue,
    _group_intro,
    _group_kind,
    _group_labels,
    _monsters_still_surprised,
    _turn_undead_rejections,
    _way_back,
)
from osrlib.crawl.exploration import (
    _EXHAUSTION_REST_TURNS,
    _REST_TURNS,
    EXHAUSTED_KIND,
    FATIGUE_KIND,
    HEALING_SERVICES,
    _carries_water,
    _food_eaters,
    _provisioned_members,
    exploration_rate,
)
from osrlib.crawl.hiring import Applicant, HiringState
from osrlib.crawl.narrative import _speaker
from osrlib.crawl.party import CompanionRecord, MemberKind, Party, RetainerRecord, _own_controller
from osrlib.crawl.region import HexAddress, HexDirection
from osrlib.crawl.session import LIGHT_EFFECT_KINDS, GameSession, _clear_member_condition_check, _wrong_mode
from osrlib.crawl.states import (
    AdventureState,
    DeathRecord,
    DefeatedMonsterRecord,
    DeprivationState,
    JournalEntry,
    Journey,
    MemberRecord,
    PartyState,
    QuestState,
    RegionState,
    SettingState,
    TownState,
)
from osrlib.data import load_ability_tables, load_classes, load_languages, load_magic_items

__all__ = [
    "TacticalBodyView",
    "TacticalCombatantView",
    "TacticalDoorView",
    "TacticalEffectView",
    "TacticalNpcCastView",
    "TacticalView",
    "ApplicantView",
    "AwayView",
    "CampaignAdventureView",
    "CampaignRunView",
    "CampaignView",
    "ChartView",
    "CompanionView",
    "DoorTargetView",
    "DungeonNameView",
    "EdgeView",
    "EncumbranceBandView",
    "EncumbranceView",
    "AreaGroupView",
    "EnteredAreaView",
    "EncounterGroupView",
    "EncounterMemberView",
    "EncounterView",
    "EntranceView",
    "ExplorationCounters",
    "ExploredLevelView",
    "HexView",
    "LandmarkView",
    "MarchDayView",
    "MoveView",
    "FeatureUseView",
    "MapFeatureView",
    "MemberEffectView",
    "MemberView",
    "ObjectiveView",
    "PartyView",
    "PileItemView",
    "PileView",
    "PlayerView",
    "PriceItemView",
    "PriceView",
    "QuestView",
    "ReadyItemOption",
    "RecruitClassView",
    "RecruitView",
    "RefereeView",
    "RestView",
    "RetainerView",
    "RouteView",
    "SiteView",
    "SpellModeView",
    "SuppliesView",
    "TownServiceView",
    "TransitionView",
    "TravelView",
    "build_player_view",
    "build_referee_view",
]


class EncumbranceBandView(_Model):
    """One band of detailed encumbrance: the heaviest load at which a member moves at one rate.

    [`EncumbranceView.movement_bands`][osrlib.crawl.views.EncumbranceView.movement_bands] lists them, lightest
    first.
    """

    model_config = ConfigDict(frozen=True)

    up_to_coins: int
    """The heaviest load in the band, in coins. The band includes this value, so a member carrying exactly 400
    coins is still in the band that ends at 400."""
    movement_rate_feet: int
    """The movement rate in feet per turn of a member whose load is in the band and above the band before it, halved
    while the member is weakened by *raise dead* and from two days of deprivation under `deprivation_penalties`, as
    [`MemberView.movement_rate_feet`][osrlib.crawl.views.MemberView.movement_rate_feet] is. On a hex, both
    already include the outdoor multiplier, except in a tactical battle, which uses none."""


class EncumbranceView(_Model):
    """What a member carries, in the terms of the ruleset's encumbrance option, and where the movement rate changes.

    Read it from [`MemberView.encumbrance`][osrlib.crawl.views.MemberView.encumbrance] to show a load such as
    "1,590 of 1,600 coins", or to work out before a sale or an exchange what the member's movement rate will be. The
    numbers come from the same functions that set
    [`MemberView.movement_rate_feet`][osrlib.crawl.views.MemberView.movement_rate_feet], so the two always agree.

    The OSE SRD's two encumbrance options state different limits, and the view states only the limits of the option
    in play:

    - `basic`: the SRD tracks the weight of treasure "to make sure that the character's maximum load is not
      exceeded", and "The actual weight of the treasure carried does not affect movement rate." The rate comes from
      the armour worn and from the referee's judgment in `carrying_treasure`. So `carried_coins` is the weight of
      the member's treasure, `max_load_coins` is the maximum load, and `movement_bands` is empty, because the
      option has no weight bands. Past the maximum load the member can't move.
    - `detailed`: the rate comes from "the total weight of all significant items carried, including treasure,
      weapons, and armour". So `carried_coins` counts the treasure and the equipment, and `movement_bands` lists
      the four bands. Past the last band the member can't move.
    - `none`: nothing is weighed. `carried_coins` is 0, `max_load_coins` is `None`, and `movement_bands` is
      empty.

    The weight counts what the member carries whether or not the party has identified it. An unidentified magic
    item weighs what its kind weighs: a potion 10 coins, a wand 10, a staff 40, a rod 20, and a scroll 1. Rings and
    miscellaneous magic items weigh nothing themselves. Under detailed encumbrance, enchanted armour weighs half its
    mundane base, cursed or not, so the weight never shows a curse. Worn gauntlets of ogre power raise every band
    and the maximum load by 1,000 coins under detailed encumbrance. Wearing the gauntlets identifies them, and
    `effective_strength` shows their effect too. An identified bag of holding takes the member's treasure when that
    makes the load lighter, so each bag weighs the smaller of what it holds and 600 coins. An unidentified bag holds
    nothing, so until the session identifies it, every number here is what it would be with any other unidentified
    miscellaneous item. The session identifies a bag at the end of the first command after which the treasure outside
    the member's identified bags weighs more than 600 coins, or as the session is created for a party that comes in
    with that much treasure.
    """

    model_config = ConfigDict(frozen=True)

    mode: Literal["none", "basic", "detailed"]
    """The session's encumbrance option, the value of
    [`Ruleset.encumbrance`][osrlib.core.ruleset.Ruleset.encumbrance]."""
    carried_coins: int = 0
    """The weight the option counts, in coins, as
    [`tracked_weight_coins`][osrlib.core.items.tracked_weight_coins] gives it: the treasure under `basic`, the
    treasure and the equipment under `detailed`, and 0 under `none`. Every coin weighs 1, whatever its metal."""
    max_load_coins: int | None = None
    """The most weight the member can carry and still move, in coins. A member whose `carried_coins` is more than
    this has a movement rate of 0. It's 1,600 coins, raised under detailed encumbrance by worn gauntlets of ogre
    power, and `None` under `none`, where no load limit applies. Under detailed encumbrance a member who is weakened,
    as *raise dead* leaves its subject, "cannot carry heavy items", and their limit is the top of the band before the
    heaviest, 800 coins without gauntlets."""
    movement_bands: tuple[EncumbranceBandView, ...] = ()
    """The detailed encumbrance bands, lightest first. The member moves at the rate of the first band whose
    `up_to_coins` is at least `carried_coins`. The last band ends at `max_load_coins`, so a weakened member's list
    leaves out the heaviest band. It's empty under `basic` and `none`, which have no weight bands."""
    carrying_treasure: bool = False
    """The referee's judgment of whether the member is carrying a significant amount of treasure, from
    [`Character.carrying_treasure`][osrlib.core.character.Character.carrying_treasure]. Under `basic`, it moves the
    member from the "Without Treasure" rate to the "Carrying Treasure" rate for their armour. Under the other
    options it has no effect. A referee sets it with
    [`SetCarryingTreasure`][osrlib.crawl.commands.SetCarryingTreasure]."""
    treasure_room_coins: int | None = None
    """How many more coins of treasure the member can take and still move, or `None` under `none`, where no load
    limit applies. A gem, a piece of jewellery, or a potion counts by its weight in coins, like a coin. It's 0 when
    one more coin of treasure would overload the member.

    It isn't `max_load_coins` minus `carried_coins` when the member has an identified bag of holding, because the
    coins in a bag past its first 600 add nothing to the load. So a member with an identified bag can carry exactly
    `max_load_coins` and still have room, which the bag's free space gives. Use it to warn before a sale or an
    exchange. For a member who can move now and has no unidentified bag of holding, the command leaves the member
    able to move exactly when the treasure weight it adds, less the treasure weight it takes away, is at most this.
    An unidentified bag isn't counted, so until the session identifies the bag, the room is what the member would
    have without it. A warning built on it can then report an overload that doesn't happen, because the same
    command makes the bag take the treasure and identifies it, but it never misses one. A view from 2.16.0 or
    before has `None` here."""


class ApplicantView(_Model):
    """One person for hire in town, as the players see them.

    You get these from [`PlayerView.town_applicants`][osrlib.crawl.views.PlayerView.town_applicants], which a
    [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers] fills. Use one to list an applicant with what they ask,
    and send its `id` in an [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer]. The players learn an applicant's
    name, class, level, and asking terms. The rest of the sheet, such as the ability scores, the hit points, and the
    gear, is the referee's until the applicant joins the party and has a
    [`MemberView`][osrlib.crawl.views.MemberView]. The referee reads the whole
    [`Applicant`][osrlib.crawl.hiring.Applicant] in [`RefereeView.hiring`][osrlib.crawl.views.RefereeView.hiring].
    """

    model_config = ConfigDict(frozen=True)

    id: str
    """The applicant's id, like `"applicant-0001"`, which
    [`OfferRetainer.applicant_id`][osrlib.crawl.commands.OfferRetainer.applicant_id] names. The session never
    gives an id to a second applicant."""
    name: str
    """The applicant's name."""
    class_id: str
    """The applicant's class, as a class id like `"fighter"`."""
    class_name: str
    """The class's display name, like `"Fighter"`."""
    level: int
    """The applicant's level. A character can hire an applicant of their own level or lower."""
    wage_cp_per_day: int
    """The daily fee the applicant asks, in copper pieces. `100` is 1 gp a day. An offer below it is less likely to
    be accepted, and an offer of at least twice as much is more likely. When it's 0, an offer of 100 or more is
    more likely."""
    treasure_share_pct: int
    """The share of treasure the applicant asks, as a percentage of a player character's share, from 0 to 100. `50`
    is a half share. An offer below it is less likely to be accepted, and an offer of a full share to an applicant
    who asks less is more likely."""


class RecruitClassView(_Model):
    """One class a recruit in town could take: whether the scores allow it, and what it asks the player to choose.

    You get one for each class from [`RecruitView.classes`][osrlib.crawl.views.RecruitView.classes]. Offer the classes
    with no `rejections`, then build the player's choices for the class they pick: an optional trade of ability points
    from `adjustment`, a starting spell book from `starting_spell_ids`, and extra languages from
    `extra_language_ids`. Send the choices in an [`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit].
    """

    model_config = ConfigDict(frozen=True)

    class_id: str
    """The class id to send as [`EnrolRecruit.class_id`][osrlib.crawl.commands.EnrolRecruit.class_id], like
    `"fighter"`."""
    class_name: str
    """The class's display name, like `"Fighter"`."""
    rejections: tuple[Rejection, ...] = ()
    """The `creation.class.requirements_not_met` rejection for each rolled score below the class's minimum. Empty when
    the recruit can take the class. The requirements apply to the scores as rolled, so a trade of points can't meet
    one."""
    adjustment: AdjustmentLimits
    """How far a trade of ability points can move each score for this class, as
    [`adjustment_limits`][osrlib.core.abilities.adjustment_limits] states it. Use it as the bounds of the controls for
    [`EnrolRecruit.adjustment`][osrlib.crawl.commands.EnrolRecruit.adjustment]. When its `can_trade` is false, skip
    that step."""
    starting_spell_count: int = 0
    """How many spells the recruit's starting spell book must contain in this class: 1 for the magic-user and the elf,
    and 0 for a class with no spell book."""
    starting_spell_ids: tuple[str, ...] = ()
    """The spells to choose the starting spell book from, by id: every first-level spell on the class's list,
    including any the adventure adds. [`PlayerView.spell_names`][osrlib.crawl.views.PlayerView.spell_names] has each
    one's name. Empty for a class with no spell book."""
    extra_language_ids: tuple[str, ...] = ()
    """The languages to choose extra ones from, by id: every language a character can choose that the class doesn't
    already grant. [`RecruitView.language_names`][osrlib.crawl.views.RecruitView.language_names] has each one's name.
    How many the recruit can have depends on their INT, in
    [`RecruitView.extra_languages_by_int`][osrlib.crawl.views.RecruitView.extra_languages_by_int]."""


class RecruitView(_Model):
    """The newcomer waiting in town for a player to choose their class, with everything the choice needs.

    You get it from [`PlayerView.town_recruit`][osrlib.crawl.views.PlayerView.town_recruit] after a
    [`RollRecruit`][osrlib.crawl.commands.RollRecruit]. Use it to build the screen that makes the new player character,
    and send the result as an [`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit]. The hit points and the starting
    gold aren't here, because the session rolls them when the recruit is enrolled.
    """

    model_config = ConfigDict(frozen=True)

    ability_rolls: AbilityScoreRolls
    """The recruit's ability scores and the dice behind them, as
    [`AbilityScoreRolls`][osrlib.core.character.AbilityScoreRolls]. Its `scores` are the numbers to show."""
    classes: tuple[RecruitClassView, ...] = ()
    """Each built-in class with a first level, in the order of [`load_classes`][osrlib.data.load_classes], as a
    [`RecruitClassView`][osrlib.crawl.views.RecruitClassView]. The classes whose requirements the scores miss are here
    too, with the reason."""
    extra_languages_by_int: dict[int, int] = {}
    """How many extra languages the recruit can choose at each INT score that allows any, keyed by the score. Look up
    the INT that the trade of points leaves, because a trade can lower INT or raise it. A score with no key allows
    none."""
    language_names: dict[str, str] = {}
    """The display name of each language a character can choose, keyed by language id."""


class RetainerView(_Model):
    """The terms a retainer works on, as the players see them.

    You get one from [`MemberView.retainer`][osrlib.crawl.views.MemberView.retainer] for each party member who is a
    retainer. Use it to show who employs the retainer, what they're paid, and what they're owed. It's the
    [`RetainerRecord`][osrlib.crawl.party.RetainerRecord] the party keeps, without two of its fields. The loyalty
    score isn't here. The OSE SRD has the referee roll each loyalty check, and osrlib hides the score from the
    players as well as the roll, so no player view and no event the players see contains it. The controller is in
    [`MemberView.controller_id`][osrlib.crawl.views.MemberView.controller_id], where every member has one. The
    referee reads the whole record in [`RefereeView.party`][osrlib.crawl.views.RefereeView.party].
    """

    model_config = ConfigDict(frozen=True)

    employer_id: str
    """The player character the retainer works for, by [`MemberView.id`][osrlib.crawl.views.MemberView.id]."""
    wage_cp_per_day: int
    """The retainer's daily fee, in copper pieces. `100` is 1 gp a day."""
    treasure_share_pct: int
    """The share of treasure the retainer was promised, as a percentage of a full share, from 0 to 100. `50` is the
    half share of the SRD's example of a standard rate."""
    xp_share_pct: int
    """The percentage of each experience award the retainer keeps, from 0 to 100. It's the `xp_share_pct` of the
    retainer's [`XpAwardedEvent`][osrlib.crawl.events.XpAwardedEvent]."""
    owed_cp: int
    """What the employer owes the retainer in unpaid fees and shares, in copper pieces. `0` when the retainer is
    paid up. Each day's wage that the party's purses can't pay adds to it, and so does the retainer's share of the
    treasure when a trip they took ends. [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] and
    [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer] pay it."""
    deserting: bool
    """Whether the retainer is deserting: they failed a loyalty check in great danger, or a referee ruled that
    they mean to leave. Show it, because a deserter doesn't do what the players say. In a battle, the only
    declaration the session accepts from them is a retreat, and it refuses any other with
    `battle.declaration.member_deserting`. In an encounter outside a battle, it refuses every command they
    would carry out with `session.command.member_deserting`. When the encounter ends they leave the party, with
    what they carry, and a [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent] with the reason
    `deserted` reports it.

    While every player character is dead or turned to stone, a deserter stays, and the session accepts any order from
    them, so the players can go on. Check whether any player character stands before you disable a deserter's
    controls. So outside an encounter the flag is set only on a retainer who is dead, asleep, paralysed, or turned to
    stone, or whose party has no player character standing. A referee clears it
    with [`SetRetainer`][osrlib.crawl.commands.SetRetainer]."""
    unsettled: bool = False
    """Whether the party still needs to settle with this retainer after a trip.

    If any retainer in service is unsettled, the game refuses
    [`SetOut`][osrlib.crawl.commands.SetOut], [`Travel`][osrlib.crawl.commands.Travel],
    [`EnterTown`][osrlib.crawl.commands.EnterTown], and [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon].
    Send [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] to pay the debt and check loyalty.
    Dead, petrified, and deserting retainers are out of service. Views from osrlib 2.33.0 or earlier
    default to `False`.
    """
    adventure_share_cp: int = 0
    """The retainer's treasure share in copper pieces at the end of the last trip they took.

    On a map, this includes earlier shares still unsettled when that trip ended. To offer a bonus that
    raises loyalty, read `loyalty_bonus_cp`, which accounts for this share and the daily wage.
    Views from osrlib 2.33.0 or earlier default to 0.
    """
    loyalty_bonus_cp: int | None = None
    """The smallest bonus that makes the retainer more loyal if the party settles now, in copper pieces, or `None`
    when no bonus does. Pass it as the `bonus_cp` of a
    [`RetainerBonus`][osrlib.crawl.commands.RetainerBonus] in a
    [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers].

    It's the larger of `adventure_share_cp` and `wage_cp_per_day`, and `1` when both are 0. A larger bonus does no
    more than this one. A bonus works only when the settlement also pays the retainer everything in `owed_cp`. A
    retainer who is still owed something loses loyalty, whatever the bonus is. The session refuses a bonus that the
    party can't pay on top of what it owes, so compare the bonuses and what every retainer is owed with
    [`PlayerView.town_settle_funds_cp`][osrlib.crawl.views.PlayerView.town_settle_funds_cp]. The score stops at 12,
    and the players don't see it, so this field doesn't show that a retainer is already there.

    `None` while `unsettled` is false, because only a settlement after an adventure changes a retainer's loyalty,
    and for a retainer who is dead, turned to stone, or deserting, who takes no bonus. It's also `None` in the rare
    case that the amount is more than the 100,000,000 a `RetainerBonus` can be. A view that osrlib 2.35.0 or before
    built validates with `None`, so there `None` doesn't mean that no bonus works."""


class CompanionView(_Model):
    """What the party can observe of a companion the referee controls.

    You get these from [`PlayerView.companions`][osrlib.crawl.views.PlayerView.companions], in marching order.
    A companion is a person the story put in the party, and while the referee gives their orders the players don't
    see their sheet, so nothing on it reveals a companion who means to turn on the party. This view has what
    anyone walking beside them can see: who they are, what they appear to be, what they hold and wear, and the
    state they are in. It has no ability scores, alignment, level, experience, spells, pack contents, or hit
    points, and the session shows the players no event that states one of those for the companion.

    Draw the companion with the party, in the place
    [`PlayerView.marching_order`][osrlib.crawl.views.PlayerView.marching_order] gives their `id`, and offer no
    orders for them, because the referee gives those. A companion a player controls isn't here: their whole sheet
    is a [`MemberView`][osrlib.crawl.views.MemberView] in
    [`PlayerView.party`][osrlib.crawl.views.PlayerView.party]. A companion moves from one list to the other as soon
    as a command changes who controls them.

    Examples:
        ```python
        from osrlib.crawl.views import CompanionView

        guide = CompanionView(id="character-0003", name="Brenna", class_id="fighter", class_name="Fighter")
        print(guide.name, guide.class_name, guide.dead)
        # Brenna Fighter False
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: str
    """The companion's member id, like `"character-0003"`: the id the events about them have, and the one in
    [`PlayerView.marching_order`][osrlib.crawl.views.PlayerView.marching_order] and in an encounter's ranks."""
    ordered_by: None = None
    """Always `None`, because no player may give the orders of a companion the referee controls. It has the name of
    [`MemberView.ordered_by`][osrlib.crawl.views.MemberView.ordered_by], so a client can read one field for every
    member in the marching order."""
    name: str
    """The companion's name."""
    class_id: str
    """The class the companion appears to be, as a class id like `"fighter"`. It's the class the adventure's
    author wrote for the players to see, in
    [`CharacterSpec.appears_as`][osrlib.crawl.adventure.CharacterSpec.appears_as], or the companion's own class
    when the author wrote none. The view doesn't say which, so a thief who poses as a fighter reads as a
    fighter."""
    class_name: str = ""
    """The name of that class, like `"Fighter"`, to show the players."""
    wielded: tuple[dict, ...] = ()
    """What the companion has in hand, each as [`MemberView.inventory`][osrlib.crawl.views.MemberView.inventory]
    shows a wielded item: a mundane weapon as it serializes, without its `description`, which is for its carrier to
    read, and a magic one masked until the party has identified it. Each item has a `quantity` of 1, whatever stack it
    comes from, because a count would state what the pack holds. Empty when their hands are empty."""
    worn_armour: dict | None = None
    """The suit of armour the companion wears, in the same form, with a `quantity` of 1, or `None` for none."""
    shield: dict | None = None
    """The shield the companion carries ready, in the same form, with a `quantity` of 1, or `None` for none."""
    conditions: tuple[str, ...] = ()
    """The conditions on the companion right now, as [`Condition`][osrlib.core.effects.Condition] serialized
    values like `"asleep"` or `"paralysed"`, each once, in the order the companion first gained them, as
    [`MemberView.conditions`][osrlib.crawl.views.MemberView.conditions] lists a member's."""
    dead: bool = False
    """Whether the companion is dead. A dead companion stays in the party as a body, as any dead member does,
    until a command takes them out."""


class AwayView(_Model):
    """A character who stayed behind in a town, as the players know them.

    [`PlayerView.away`][osrlib.crawl.views.PlayerView.away] lists characters in departure order.
    Pass `id` to [`Rejoin`][osrlib.crawl.commands.Rejoin] in town or include it in
    [`CarryOn`][osrlib.crawl.commands.CarryOn] after the party falls. Conditions reflect departure.
    The game resolves rest and effects on return, so someone who left alive can come back dead.

    Examples:
        ```python
        from osrlib.crawl.views import AwayView

        wren = AwayView(id="character-0002", name="Wren", class_id="thief", class_name="Thief")
        print(wren.name, wren.kind.value, wren.dead)
        # Wren player_character False
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: str
    """The character's ID, like `"character-0002"`: the one they had in the party, and the one they come back with."""
    name: str
    """The character's name."""
    class_id: str
    """The character's class ID, like `"thief"`. For a companion the referee controlled, it's the class they appear to
    be, as in [`CompanionView.class_id`][osrlib.crawl.views.CompanionView.class_id]."""
    class_name: str = ""
    """The name of that class, like `"Thief"`, to show the players."""
    kind: MemberKind = MemberKind.PLAYER_CHARACTER
    """What the character was in the party, as a [`MemberKind`][osrlib.crawl.party.MemberKind]."""
    conditions: tuple[str, ...] = ()
    """The conditions on the character when they left, as
    [`MemberView.conditions`][osrlib.crawl.views.MemberView.conditions] lists a member's."""
    dead: bool = False
    """Whether the character was dead when they left."""
    level: int | None = None
    """Their level at departure, or `None` for a companion whose sheet the referee keeps hidden or an older view."""
    town_id: str | None = None
    """The town ID on the current game or campaign map, or `None` without a matching map."""
    town_name: str = ""
    """The name of the town they stayed in. Empty if this game or campaign doesn't know the town,
    or in a standalone [`PartyState.view`][osrlib.crawl.states.PartyState.view]."""


class MemberView(_Model):
    """One party member's character sheet, as the players see it.

    Read [`PlayerView.party`][osrlib.crawl.views.PlayerView.party] during play or
    [`PartyView.members`][osrlib.crawl.views.PartyView.members] between games. Both list members
    in marching order, living or dead. A companion the referee controls appears separately as a
    [`CompanionView`][osrlib.crawl.views.CompanionView]. Between games, use the sheet for display
    only. The command IDs and choices described here apply during play.

    The sheet hides an unidentified magic item's name, bonus, and curse. The numbers come from
    the [`Character`][osrlib.core.character.Character] and count what the member wears, such as
    armour, a shield, or a ring of protection, whether or not the party has identified it, because a
    B/X magic item works when it's worn. So an unidentified item can change a number while
    `inventory` still masks its name. They don't count a timed effect from a spell or a potion, like
    the *shield* spell. [`PlayerView.effects`][osrlib.crawl.views.PlayerView.effects] lists the timed
    effects on each member.

    Cursed armour and shields are the one exception, because the OSE SRD says "All types of tests
    indicate that a cursed shield or suit of armour is enchanted with a +1 bonus. It is only when the
    armour is used in deadly combat that the curse is revealed." Until the session reveals the curse,
    `armour_class` and `armour_class_ascending` count a worn cursed shield or suit of armour as the +1
    item it tests as, while the monsters roll against the real armour class. `armour_class` says
    when the real number appears.

    A STR that an item sets counts too. A member who wears gauntlets of ogre power has the numbers
    for STR 18. Six rounds after a member puts on a ring of weakness, the ring's curse takes hold,
    and the member has the numbers for STR 3. Either way, `effective_strength`, `melee_modifier`,
    and `open_doors_chance` change, and `scores` still shows the rolled STR.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    """The member's character ID, such as `"character-0001"`. Use the ID from the live game as
    `character_id` in a command such as [`GrantItem`][osrlib.crawl.commands.GrantItem] or a battle
    declaration. Before the first game, a member without an ID gets a temporary `party:member:` handle."""
    name: str
    """The character's name, as the player wrote it."""
    class_id: str
    """The character class id, like `"fighter"`, as in
    [`Character.class_id`][osrlib.core.character.Character.class_id]. For a class your game wrote, it's
    the id of the character's [`custom_class`][osrlib.core.character.Character.custom_class]. To show
    the class, use `class_name`."""
    class_name: str = ""
    """The character class's name, like `"Fighter"`, read from
    [`Character.definition`][osrlib.core.character.Character.definition], so it's right for a custom
    class too."""
    level: int
    """The character's experience level."""
    current_hp: int
    """Current hit points. Zero or less means the member is down, and `conditions` shows
    what took them out. Because the view states this number and `max_hp` for every member, the session gives
    player visibility to each [`HitPointsReportedEvent`][osrlib.core.events.HitPointsReportedEvent] about a
    member, so the players' events state the same two numbers after each change."""
    max_hp: int
    """Maximum hit points at the current level."""
    conditions: tuple[str, ...]
    """The conditions on the member right now, as
    [`Condition`][osrlib.core.effects.Condition] serialized values like `"dead"` or
    `"asleep"`, in the order the member first gained them. Each appears once, however many effects give it: a member
    whom a carcass crawler's tentacles paralyse three times over shows `"paralysed"` once, and stays paralysed
    until the last of the three paralyses ends."""
    inventory: dict
    """The member's pack, as a JSON-ready dict with the keys `items`, `purse`, `valuables`,
    `worn_armour`, `shield`, `wielded`, and `rings`. Mundane items appear as the inventory
    serializes them. A torch burning on the member is in neither `items` nor `wielded`, because
    lighting it used the item up. Its light is in
    [`PlayerView.effects`][osrlib.crawl.views.PlayerView.effects], and while it burns a battle
    `attack` can name `"torch"` to swing it.

    An item that the adventure defines can have a text for its carrier to read, such as the words of a letter. It's the
    `description` in the entry's `template`, the
    [`GearTemplate.description`][osrlib.core.items.GearTemplate.description] the author wrote. The key is absent for an
    item with no text, as every built-in item is.

    A magic item is masked until it's identified. An unidentified one has a `display` name in place of its true
    name, like `"a potion"`, or `"a dagger with a faint aura"` for a magic weapon. An enchanted weapon, suit of
    armour, or shield is named after one unit of the mundane item underneath it, its
    [`display_name`][osrlib.core.items.WeaponTemplate.display_name] with an article, so enchanted arrows display as
    `"an arrow with a faint aura"` and enchanted chainmail as `"a suit of chainmail with a faint aura"`. A suit of
    enchanted armour with no mundane item recorded displays as `"a suit of armour with a faint aura"`. When the
    display name refers to a weapon, the entry also has the `qualities` of that plain weapon, as an identified one
    does, so you can tell a melee attack from a missile attack without revealing the weapon's bonus or curse. It has
    a `missile_ranges` key only when the rules give the weapon ranges, so on a sword the key is absent rather than
    empty. It also has `base_item_id`, the plain weapon's id, like `"long_bow"`. Every magic staff displays as
    `"a staff"` and has the staff's `qualities`. Any other item whose display name comes from its category, like
    `"a wand"`, has none of these keys, because its display name doesn't refer to a weapon. Enchanted arrows and
    bolts have `base_item_id`, `"arrows"` or `"crossbow_bolts"`, `fired_by`, the ids of the plain weapons that
    fire them, and `quantity`, the units left, whether or not they're identified. Plain ammunition's template has
    the same `fired_by`, and its `material`. Offer a stack on the attack menu of a member who wields one of those
    weapons, and send an enchanted stack's `instance_id`, or a plain stack's catalog id, as a battle declaration's
    `ammunition_id`. A shot that names no stack fires plain ammunition. Charges never appear.

    An identified item shows its `name` and its `template_id`, and two keys about a curse:

    - `cursed` is `True` for a cursed item, such as a cursed shield -2, and stays `True` after *remove curse* frees
      the bearer.
    - `stuck` is `True` while the curse holds the bearer, so the member can't unequip, drop, sell, or give away the
      item, and the session refuses those commands with `items.curse.stuck`. *Remove curse* sets it to `False`, and
      so does handing the item on when its bearer leaves the party. The curse can bind the bearer again later, as
      when a member who wears a freed cursed shield is attacked in a battle, and then `stuck` is `True` again.

    An unidentified item has neither key, because the party doesn't know whether it's cursed.

    An identified spell scroll also has a `spells` key, the ids of the spells left on it, in the order that
    [`UseItem`][osrlib.crawl.commands.UseItem] reads them, so the first is the one that a `UseItem` with `spell_id`
    unset reads. A spell appears once for each time it's on the scroll. Send one of them as `UseItem.spell_id` to
    read it, and look its name and usages up in [`PlayerView.spell_names`][osrlib.crawl.views.PlayerView.spell_names]
    and [`PlayerView.spell_modes`][osrlib.crawl.views.PlayerView.spell_modes]. Reading the scroll identifies it, and
    so does a referee's [`IdentifyItem`][osrlib.crawl.commands.IdentifyItem]. An unidentified scroll has no `spells`
    key, and neither has a scroll with no spells on it, such as a cursed scroll, a scroll of protection, or a
    treasure map.

    A gem or piece of jewellery in `valuables` appears as a
    [`ValuableInstance`][osrlib.core.items.ValuableInstance] serializes, with its name, value, and weight. Its
    `authored_id` is the id the adventure gave the piece, as a bundled item's catalog id is, and it's empty for a
    piece the adventure doesn't name.

    To name an item in a sentence, look up the id it has here in
    [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names]: a mundane item's
    `template.id`, and a magic item's or a valuable's `instance_id`. Between games, look up the
    `party:item:` handle in [`PartyView.item_names`][osrlib.crawl.views.PartyView.item_names]."""
    memorized_spells: tuple[dict, ...]
    """The prepared spells, one dumped
    [`MemorizedSpell`][osrlib.core.spells.MemorizedSpell] per copy, in memorization
    order. Empty for a class that casts nothing. To show a copy's name, look its `spell_id` up in
    [`PlayerView.spell_names`][osrlib.crawl.views.PlayerView.spell_names], or in
    [`PlayerView.reversed_spell_names`][osrlib.crawl.views.PlayerView.reversed_spell_names] for a copy
    whose `reversed` is true."""
    encounter_rate_feet: int = 0
    """How far the member can move in one round of a battle or an encounter, in feet.

    It's a third of the member's movement rate after encumbrance, doubled while *haste* is on them. On a hex this
    already includes the outdoor multiplier, so a 40-foot move becomes 120 feet. In a tactical battle on a hex, there's
    no multiplier, and it's 40 feet again.

    In abstract combat, compare this rate with the distance in
    [`EncounterGroupView.member_distance_feet`][osrlib.crawl.views.EncounterGroupView.member_distance_feet].
    A member who declares `move="close"` can make a normal melee attack in the same round only if the target
    is within this rate plus 5 feet and the member reaches the front rank. Another group can block the way.

    Before a battle on a hex moves to the grid, check the target and each intervening group. The member stops
    120 feet from a group with a living monster willing to fight, well outside melee reach. A member can still
    close to 5 feet to attack a fleeing group or a fallen monster in a group with no survivors.

    A member who can't move still has a rate here. Check
    [`EncounterView.immobile`][osrlib.crawl.views.EncounterView.immobile] before offering a move."""
    race: str = ""
    """The character's race id, like `"human"` or `"dwarf"`, as in
    [`Character.race`][osrlib.core.character.Character.race]."""
    alignment: str = ""
    """The character's alignment, as an [`Alignment`][osrlib.core.alignment.Alignment] serialized
    value: `"lawful"`, `"neutral"`, or `"chaotic"`."""
    title: str | None = None
    """The level title, like `"Veteran"` for a 1st-level fighter, as
    [`level_title`][osrlib.core.classes.level_title] returns it. `None` past the last title the
    class has, so show the class name instead."""
    xp: int = 0
    """The experience points the character has."""
    xp_next_level: int | None = None
    """The experience points the next level needs, or `None` when the character has reached the
    highest level of the class."""
    scores: dict[str, int] = {}
    """The six ability scores, keyed by [`AbilityScore`][osrlib.core.abilities.AbilityScore]
    serialized value: `"str"`, `"int"`, `"wis"`, `"dex"`, `"con"`, and `"cha"`.

    They're the scores the character rolled, as in
    [`Character.scores`][osrlib.core.character.Character.scores]. A STR that an item sets, like
    the 18 of gauntlets of ogre power, changes `effective_strength` but not `"str"`."""
    effective_strength: int = 0
    """The STR score the rules use during play, as
    [`Character.effective_strength`][osrlib.core.character.Character.effective_strength] gives it.
    `melee_modifier` and `open_doors_chance` come from it.

    It's `scores["str"]` unless an item, a spell, or a lasting modifier sets the member's STR. When several entries of
    `PlayerView.effects` for the member have a `strength_set`, the one whose `value` is this number is in force. So a
    fighter who rolled STR 11 and wears gauntlets of ogre power has 18 here and 11 in `scores`. To show a player what
    the item did, show both numbers. Like the armour class, it counts the gauntlets before the party identifies them,
    while `inventory` still shows them as `"a curious device"`."""
    melee_modifier: int = 0
    """The Strength modifier to melee attack rolls and melee damage, as
    [`Character.melee_modifier`][osrlib.core.character.Character.melee_modifier]. It's the
    modifier combat adds.

    It comes from `effective_strength`, not from `scores["str"]`. So a fighter with STR 11 who
    wears gauntlets of ogre power has +3 here."""
    missile_modifier: int = 0
    """The Dexterity modifier to missile attack rolls, as
    [`Character.missile_modifier`][osrlib.core.character.Character.missile_modifier]."""
    initiative_modifier: int = 0
    """The Dexterity modifier to the member's initiative roll, as
    [`Character.initiative_modifier`][osrlib.core.character.Character.initiative_modifier]. The
    session uses it only under individual initiative."""
    hit_point_modifier: int = 0
    """The Constitution modifier to each Hit Die rolled, as
    [`Character.hit_point_modifier`][osrlib.core.character.Character.hit_point_modifier]."""
    magic_save_modifier: int = 0
    """The Wisdom modifier to saving throws against magic, as
    [`Character.magic_save_modifier`][osrlib.core.character.Character.magic_save_modifier]."""
    npc_reaction_modifier: int = 0
    """The Charisma modifier to reaction rolls, as
    [`Character.npc_reaction_modifier`][osrlib.core.character.Character.npc_reaction_modifier]."""
    open_doors_chance: int = 0
    """The chance in 6 of forcing a stuck door open, as
    [`Character.open_doors_chance`][osrlib.core.character.Character.open_doors_chance]. It's the
    chance the session rolls against for a [`ForceDoor`][osrlib.crawl.commands.ForceDoor], and it
    comes from `effective_strength`."""
    thac0: int = 0
    """The d20 roll the member needs to hit armour class 0, as
    [`Character.thac0`][osrlib.core.character.Character.thac0]. Show it when your game uses
    descending armour class."""
    attack_bonus: int = 0
    """The bonus the member adds to an attack roll against ascending armour class, as
    [`Character.attack_bonus`][osrlib.core.character.Character.attack_bonus]."""
    armour_class: int = 0
    """The member's descending armour class, where lower is better, as the players know it.

    It counts everything the member wears, unidentified magic items included, because a magic item
    works when it's worn. So it can show that a shield is better than a plain one while `inventory`
    still calls it `"a shield with a faint aura"`. It's the number in
    [`Character.armour_class`][osrlib.core.character.Character.armour_class], the one the monsters
    roll against, with one exception.

    The exception is a worn cursed shield or suit of armour that the party hasn't identified. The
    OSE SRD says every test shows such an item as enchanted with a +1 bonus, so until the curse is
    revealed, this number counts it as its base item with a +1 enchantment, and as setting no armour
    class of its own. An unarmoured fighter with AC 9 reads 7 with an unidentified cursed shield -2,
    as with a shield +1, while the monsters roll against the real 10. In cursed chainmail -2 the same
    fighter reads 4, as in chainmail +1, while the real armour class is 7. Everything else the member
    wears, and the DEX modifier, count as usual.

    The session reveals the curse and identifies the item at the same moment: the first time the
    member is attacked in a battle, or when a referee sends
    [`IdentifyItem`][osrlib.crawl.commands.IdentifyItem]. From then on this is the real number. It
    stays the real number after *remove curse* frees the member, because the item stays
    identified."""
    armour_class_ascending: int = 0
    """The member's ascending armour class, where higher is better, as the players know it. It
    describes the same defense as `armour_class` and counts the same items the same way, so it's
    [`Character.armour_class_ascending`][osrlib.core.character.Character.armour_class_ascending]
    except while the member wears a cursed shield or suit of armour that the party hasn't
    identified. Then it counts that item as its base item with a +1 enchantment, so the fighter
    with AC 9 [10] and an unidentified cursed shield -2 reads 12 here while the monsters roll
    against the real 9."""
    saves: dict[str, int] = {}
    """The five saving throws, keyed by the field names of
    [`SavingThrows`][osrlib.core.classes.SavingThrows]: `"death"`, `"wands"`, `"paralysis"`, `"breath"`,
    and `"spells"`. Each value is the d20 roll the member needs, as
    [`Character.saves`][osrlib.core.character.Character.saves] gives it."""
    movement_rate_feet: int = 0
    """How far the member moves in one turn, in feet. On a hex, this and the encumbrance bands show
    three times the usual rate, except in a tactical battle. The march still uses the unscaled rate.

    The game starts with [`Character.movement_rate`][osrlib.core.character.Character.movement_rate]
    and halves it for weakness after *raise dead* and again after two days without food or water
    under `deprivation_penalties`. *Haste* doesn't double it.
    The party moves at the rate of its slowest living member. It's 0 for a member who can't move: one past
    the maximum load, or a weakened member carrying a heavy load, which is a load past
    `EncumbranceView.max_load_coins` under detailed encumbrance and treasure judged significant
    (`EncumbranceView.carrying_treasure`) under basic encumbrance."""
    encumbrance: EncumbranceView | None = None
    """What the member carries and where their movement rate changes, under the session's encumbrance option. See
    [`EncumbranceView`][osrlib.crawl.views.EncumbranceView]. The session always fills it. It's `None` only on a
    `MemberView` that osrlib 2.14.1 or earlier built."""
    languages: tuple[str, ...] = ()
    """The ids of the languages the member speaks, as
    [`Character.languages`][osrlib.core.character.Character.languages] lists them."""
    spell_book: tuple[str, ...] = ()
    """The ids of the spells in the member's spell book, as in
    [`Character.spell_book`][osrlib.core.character.Character.spell_book], in the order they were
    written in. Empty for a class that has no spell book. An arcane caster prepares only from the
    book, and `preparable_spells` lists the spells in it that the member has a slot for. To show a
    spell's name, look its id up in
    [`PlayerView.spell_names`][osrlib.crawl.views.PlayerView.spell_names]."""
    spell_slots: tuple[int, ...] = ()
    """How many spells the member can memorize at each spell level, lowest level first, as in the
    [`spell_slots`][osrlib.core.classes.ProgressionRow.spell_slots] of the class's progression row
    for the member's level. Entry `i` is the slot count at spell level `i + 1`. It comes from
    [`Character.definition`][osrlib.core.character.Character.definition], so it's right for a custom
    class too.

    A [`PrepareSpells`][osrlib.crawl.commands.PrepareSpells] fits these counts: at each spell level,
    select no more copies than the count there, and group `preparable_spells` by
    [`PlayerView.spell_levels`][osrlib.crawl.views.PlayerView.spell_levels] to fill them. An arcane
    caster's book has room at a spell level for this count less the spells the book already has
    there. A 1st-level cleric has a count of 0 at every level, and a class that casts nothing has no
    counts."""
    preparable_spells: tuple[str, ...] = ()
    """The ids of the spells the member may select in a
    [`PrepareSpells`][osrlib.crawl.commands.PrepareSpells]. Build a prepare dialog from these IDs.
    Between games this list is empty.
    Spells from [`GameSession.effective_spells`][osrlib.crawl.session.GameSession.effective_spells]
    appear in catalog order, followed by spells from other adventures in spell book order.

    For an arcane caster, they're the spells in `spell_book` at the spell levels where the member has
    a slot, so a spell that a lost level left in the book without a slot isn't here. For a divine
    caster, they're the spells on the class's spell list at every spell level where the member has a
    slot, and the spells the adventure bundles for that list are among them. A cleric has no slot
    until 2nd level, so the list is empty for a 1st-level cleric. It's empty for a class that casts
    nothing.

    A spell id is here exactly when a `PrepareSpells` that selects one copy of it in its normal form
    is refused with none of these codes, which belong to the spell and the member:
    `magic.memorize.not_a_caster`, `magic.memorize.unknown_spell`, `magic.memorize.wrong_list`,
    `magic.memorize.not_in_book`, and `magic.memorize.slots_exceeded`. The list doesn't depend on
    the moment, so it's the same before the party has slept (`magic.memorize.needs_sleep`), during an
    encounter or a battle (`session.command.wrong_mode`), while the member can't act
    (`session.command.member_incapacitated`), and while the member is confused (`session.command.member_confused`).
    The selections as a whole still have to fit
    `spell_slots` at each spell level.

    The form of a copy is up to the caster's kind. An arcane caster may select the reversed form of a
    spell that has an entry in
    [`PlayerView.reversed_spell_names`][osrlib.crawl.views.PlayerView.reversed_spell_names], and the
    session refuses the reversed form of any other spell with `magic.memorize.not_reversible`. A
    divine caster selects the normal form and chooses the form when casting, and the session refuses a
    reversed selection with `magic.memorize.divine_reverses_at_cast`. To show a spell's name, look its
    id up in [`PlayerView.spell_names`][osrlib.crawl.views.PlayerView.spell_names]."""
    learnable_spells: tuple[str, ...] = ()
    """The ids of the spells the member may write into their spell book with
    [`LearnSpell`][osrlib.crawl.commands.LearnSpell], in the order of the session's catalog,
    [`GameSession.effective_spells`][osrlib.crawl.session.GameSession.effective_spells]. Build a learn
    dialog from it. Between games this list is empty.

    They're the spells on the class's spell list that aren't in `spell_book`, at each spell level
    where the book has room. The room at a spell level is the member's count there in `spell_slots`,
    less the spells the book already has at that level. The spells the adventure bundles for that list
    are among them. The list is empty for a divine caster and for a class that casts nothing,
    because neither uses a spell book. A spell from another adventure already in the book
    counts toward capacity but never appears among the choices. If the game lacks a definition
    for any spell in the book, the list is empty because the game can't determine its level.

    A spell id is here exactly when a `LearnSpell` for it is refused with none of these codes, which
    belong to the spell and the member: `magic.book.not_arcane`, `magic.book.unknown_spell`,
    `magic.book.wrong_list`, `magic.book.duplicate`, and `magic.book.capacity_exceeded`. The list
    doesn't depend on the moment, so it's the same during an encounter or a battle
    (`session.command.wrong_mode`) and while the member can't act
    (`session.command.member_incapacitated`). Learning one spell can fill the book at that spell's
    level, so read the view again after each `LearnSpell`. To show a spell's name, look its id up in
    [`PlayerView.spell_names`][osrlib.crawl.views.PlayerView.spell_names]."""
    missile_counts: dict[str, int] = {}
    """How many missiles the member's cast of a spell shoots, keyed by spell id, for each spell in `spell_book`,
    `memorized_spells`, `preparable_spells`, or `learnable_spells` whose normal form has a usage that takes one
    target per missile, such as `{"magic_missile": 3}` for a 6th-level magic-user. A cast of that usage takes
    exactly this many targets, and the session refuses any other number with `magic.cast.target_count`. Name a
    creature more than once to send it more missiles.

    The number grows with the member's level, as the OSE SRD's *magic missile* gives "2 more missiles for every 5
    experience levels", so read the view again after the member levels up or is drained. A usage takes one target per
    missile when its [`SpellModeView.one_target_per_missile`][osrlib.crawl.views.SpellModeView.one_target_per_missile]
    is true. A reading from a scroll takes the scroll's number instead, in
    [`SpellModeView.scroll_missile_count`][osrlib.crawl.views.SpellModeView.scroll_missile_count].

    The count is the first such usage's count. A spell that an adventure bundles can have a second usage that takes one
    target per missile on different terms, so read the count of the usage the player picked in
    `mode_missile_counts`. A `MemberView` that osrlib 2.11.0 or earlier built validates with this map empty."""
    reversed_missile_counts: dict[str, int] = {}
    """How many missiles the member's cast of a spell's reverse shoots, keyed by spell id, for the spells in the same
    lists as `missile_counts` whose reverse has a usage that takes one target per missile. No built-in spell's
    reverse has one, but a spell that an adventure bundles can. The count is the first such usage's count, as in
    `missile_counts`, so read the count of the usage the player picked in `reversed_mode_missile_counts`. A
    `MemberView` that osrlib 2.11.0 or earlier built validates with this map empty."""
    mode_missile_counts: dict[str, dict[str, int]] = {}
    """How many missiles the member's cast of each usage of a spell shoots, keyed by spell id and then by usage key,
    for the spells in `missile_counts`, such as `{"magic_missile": {"missiles": 3}}` for a 6th-level magic-user. A
    cast of a usage takes exactly this many targets, and the session refuses any other number with
    `magic.cast.target_count`.

    A spell's entry lists every usage of its normal form whose
    [`SpellModeView.one_target_per_missile`][osrlib.crawl.views.SpellModeView.one_target_per_missile] is true, and
    no other usage, because a usage that shoots no missiles takes the number of targets that its `min_targets` and
    `max_targets` allow. The first usage's count equals the spell's count in `missile_counts`. Every built-in spell
    has at most one such usage, but a spell that an adventure bundles can have more, each with its own count. Read
    the view again after the member levels up or is drained. A `MemberView` that osrlib 2.14.1 or earlier built
    validates with this map empty."""
    reversed_mode_missile_counts: dict[str, dict[str, int]] = {}
    """How many missiles the member's cast of each usage of a spell's reverse shoots, keyed by spell id and then by
    usage key, for the spells in `reversed_missile_counts`. Each entry lists the reverse's usages whose
    `one_target_per_missile` is true, as `mode_missile_counts` lists the normal form's. A `MemberView` that osrlib
    2.14.1 or earlier built validates with this map empty."""
    reverses_at: Literal["memorize", "cast"] | None = None
    """When the member chooses the form of a spell that reverses: `"memorize"`, `"cast"`, or `None` for a
    class that casts nothing.

    It comes from the kind of caster the class is, as
    [`caster_profile`][osrlib.core.spells.caster_profile] reads it from
    [`Character.definition`][osrlib.core.character.Character.definition], so it's right for a custom class
    too, whatever its spell list and whether or not the member has a spell book. The OSE SRD says of arcane
    casters that "The normal or reversed form of a spell must be selected when the spell is memorized", and
    of divine casters that they "can cast the reversed version of a spell by speaking the words and
    performing the gestures backwards when it is cast."

    - `"memorize"`, for an arcane caster: a [`PrepareSpells`][osrlib.crawl.commands.PrepareSpells] may
      select the reversed form of a spell that has an entry in
      [`PlayerView.reversed_spell_names`][osrlib.crawl.views.PlayerView.reversed_spell_names], and each
      memorized copy is cast in the form its `reversed` in `memorized_spells` gives.
    - `"cast"`, for a divine caster: the session refuses a reversed selection with
      `magic.memorize.divine_reverses_at_cast`, and every memorized copy of a spell that reverses can be cast
      in either form, with the `reversed` of [`CastSpell`][osrlib.crawl.commands.CastSpell] or of a `cast`
      [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration].

    So offer a reversed copy in a prepare dialog only when it's `"memorize"`, and offer both forms of a
    memorized copy in a cast dialog only when it's `"cast"`."""
    can_prepare_now: bool = False
    """Whether the session accepts a [`PrepareSpells`][osrlib.crawl.commands.PrepareSpells] from the member
    now, with selections that fit `preparable_spells` and `spell_slots`. Read it to offer or withhold a
    prepare dialog. Between games it's always false.

    During play, any of these refusals makes it false:

    - `session.command.wrong_mode`: the party must be in town, on the road, or exploring.
    - `session.command.member_incapacitated`: the member is a caster who can't act.
    - `session.command.member_confused`: the member is a caster who is confused.
    - `magic.memorize.needs_sleep`: the party hasn't slept since the member last prepared, which
      `needs_sleep_to_prepare` gives by itself.

    It's also false for a class that casts nothing, which the session refuses with
    `magic.memorize.not_a_caster`. It doesn't depend on the slots, so it's true for a 1st-level cleric who
    has slept, whose `preparable_spells` is empty and who can prepare only an empty selection.

    The session reads the moment from its own state, never from the event log, so the field is right in a
    session restored from a save. A [`Rest`][osrlib.crawl.commands.Rest], a `PrepareSpells`, an encounter,
    or a condition can change it, so read the view again after each command."""
    needs_sleep_to_prepare: bool = False
    """Whether the member has to sleep before they can prepare spells again. Read it to tell the table which
    casters need a night's rest.

    It's true exactly when the party hasn't slept since the member last prepared, the rule by which the
    session refuses a [`PrepareSpells`][osrlib.crawl.commands.PrepareSpells] with
    `magic.memorize.needs_sleep`. So it's true for every caster in a new session, before the party's first
    sleep, and for a caster who has prepared, until the party sleeps again. A `night` or `day`
    [`Rest`][osrlib.crawl.commands.Rest] that a wandering encounter doesn't interrupt is sleep. The OSE SRD
    says "A spell caster can memorize new spells once a day, after an uninterrupted night’s sleep."

    It reads the party's sleeps and the member's last preparation alone. During an encounter or a battle,
    and while the member can't act, the session refuses the command with `session.command.wrong_mode` or
    `session.command.member_incapacitated` before it checks the sleep, and this field still says whether the
    member will need to sleep. It's false for a class that casts nothing, which the session refuses with
    `magic.memorize.not_a_caster` whether or not the party has slept and whether or not the member can act."""
    thief_skills: dict[str, int] = {}
    """The member's chance at each thief skill at their level, keyed by the skill field names of
    [`ThiefSkillRow`][osrlib.core.classes.ThiefSkillRow], like `"open_locks"` and `"move_silently"`.
    `"hear_noise"` is a chance in 6, and every other skill is a percentage. Empty for a class that has no
    thief skills."""
    kind: MemberKind = MemberKind.PLAYER_CHARACTER
    """Which of the three kinds of member this is: a player character, a retainer a player character employs, or a
    companion who travels with the party. It's [`Party.kind_of`][osrlib.crawl.party.Party.kind_of] for the member.
    A `MemberView` that osrlib 2.33.0 or before built has no `kind`, and it validates as a player character, the
    only kind those versions had."""
    controller_id: str | None = None
    """Who gives the member's orders: a player character's [`id`][osrlib.crawl.views.MemberView.id], or `None` for
    the referee. A player character's controller is that character's id. A retainer's is their employer, and a
    companion's is the player character the referee gave them to, until the referee takes the orders back. It's
    [`Party.controller_of`][osrlib.crawl.party.Party.controller_of] for the member.

    The session doesn't enforce it, because it can't tell who sent a command. A server calls
    [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission], which returns the
    controller of each member a command orders. A `MemberView` that osrlib 2.33.0 or before
    built has no `controller_id`, and it validates with the member's id, because every member then was a player
    character. So does any view of a player character that leaves the field out. A view of a retainer or a companion
    that leaves it out validates as `None`, because neither gives their own orders."""
    ordered_by: str | None = None
    """The player character whose player may give the member's orders, by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id], or `None` when no player may. Read it to decide whose screen
    offers the member's actions. It applies the rule of
    [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission], so a client doesn't
    need its own copy.

    Between games it's always `None`. During play it's the member's own ID for a player character,
    the employer's for a retainer, and the controller's for a companion. It's `None` when the referee
    takes over a retainer who fails a loyalty check and deserts. In battle, offer every player
    the orders `command_permission` lists for that deserter so the round can end.

    During play with [`Ruleset.referee`][osrlib.core.ruleset.Ruleset.referee] set to `"absent"`, a deserter keeps the
    employer's id until they leave, and `None` means only that the party has no player character left.

    A `MemberView` that osrlib 2.36.0 or before built has no `ordered_by`, and it validates with `None`, so read
    `controller_id` there."""
    retainer: RetainerView | None = None
    """The terms the member works on when `kind` is `retainer`, and `None` for a player character and a companion.
    It has no loyalty score, which the players never see."""
    retainer_limit: int = 0
    """How many living retainers the member can employ at once, from 1 to 7. The OSE SRD's Retainers page says "A
    character’s Charisma score defines the maximum number of retainers that will work for them at any one time",
    and the number is [`Party.retainer_limit`][osrlib.crawl.party.Party.retainer_limit] for the member: 1 at a
    Charisma of 3, 4 at 9 to 12, and 7 at 18.

    Compare it with the number of members in [`PlayerView.party`][osrlib.crawl.views.PlayerView.party] whose
    [`retainer`][osrlib.crawl.views.MemberView.retainer] names this member as `employer_id` and who aren't dead:
    the session refuses an [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer] from a member who already has
    that many. Every member has the number, though only a player character hires. A `MemberView` that osrlib
    2.33.0 or before built has no `retainer_limit`, and it validates with 0, which means the view doesn't state
    the limit."""
    reputation: int = 0
    """The member's reputation as an employer: 0 for none, or -1 or -2 for a bad one. It's the modifier to the
    hiring roll of each [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer] the member makes. It drops by 1, to
    -2 at worst, each time a retainer of the member leaves with pay still owed: one who deserts, quits after
    [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers], or is let go with a
    [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer]. A referee sets it with
    [`SetReputation`][osrlib.crawl.commands.SetReputation]. A `MemberView` that osrlib 2.33.0 or before built
    validates with 0."""

    @model_validator(mode="before")
    @classmethod
    def _controller_defaults_to_the_member(cls, data: Any) -> Any:
        # A view from before the field existed is of a party of player characters, who give their own orders. A
        # retainer or a companion never gives their own, so theirs stays `None`, the referee.
        return _own_controller(data, "id")


class MemberEffectView(_Model):
    """One active effect on a party member, like a burning torch or a running spell.

    You get these from [`PlayerView.effects`][osrlib.crawl.views.PlayerView.effects]. Only
    effects on a party member appear. An effect attached to a dungeon cell, like a pool of
    burning oil, is for the referee and doesn't appear.
    """

    model_config = ConfigDict(frozen=True)

    character_id: str
    """The id of the member the effect is attached to, matching a
    [`MemberView.id`][osrlib.crawl.views.MemberView]."""
    kind: str
    """The effect kind, like `"light"` or `"fatigue"`. It's the same string an
    [`EffectActiveCondition`][osrlib.crawl.gates.EffectActiveCondition] checks for. A spell's effect
    has the spell's id as its kind unless the spell's data gives it a kind of its own, and
    [`PlayerView.spell_names`][osrlib.crawl.views.PlayerView.spell_names] contains the name for a kind
    that is a spell id. For a bonus or a penalty that a trap or another hazard left on the member, it's
    `"lasting_modifier"`, whichever one it is, and `label` says what the players know it as."""
    remaining_rounds: int | None
    """Rounds left before the effect expires, never below zero. `None` when the effect has no
    expiry, and for any effect a potion gave, because by the rules the referee tracks a potion's
    duration and never tells the players."""
    light_source: str | None = None
    """What gives a `light` effect its light: `"torch"`, `"lantern"`, or `"sword"` (the sword +1,
    light or the sword +1, flaming), the same string as the `source` of the
    [`LightEvent`][osrlib.crawl.events.LightEvent] that lit it. `None` for any other effect, and for
    a light a spell or a potion gave."""
    light_radius_feet: int | None = None
    """How far this light reaches in feet, or `None` for other effects and older views.

    The radius belongs to the effect even while darkness suppresses it or its bearer is dead. Read
    [`PlayerView.party_light`][osrlib.crawl.views.PlayerView.party_light] to see what lights the party now."""
    in_hand: bool = False
    """Whether a torch's light is a torch burning in the member's hand that a battle `attack` with no
    `weapon_id` swings. A torch lit from a stack the member wielded is in hand, and so is one handed
    over from a member whose torch was. A battle `attack` that names no weapon swings such a torch
    after any true weapon the member wields (see
    [`BattleDeclaration.weapon_id`][osrlib.crawl.commands.BattleDeclaration.weapon_id]). A torch lit
    from the pack is `False`, and an `attack` swings it only when it names `"torch"`. Always `False`
    for an effect that isn't a torch's light."""
    modifier_handle: str = ""
    """The opaque `modifier:` handle of a lasting modifier, the same as the `modifier_handle` of the
    [`LastingModifierEvent`][osrlib.crawl.events.LastingModifierEvent] that laid it, or an empty string for any other
    effect. A [`PartyView`][osrlib.crawl.views.PartyView] uses a separate `party:modifier:` handle between games.
    The id the adventure's author gave it never appears."""
    label: str = ""
    """The name of a lasting modifier, such as `"The idol's curse"`, or `"March fatigue"` for the penalty
    for owing a day's rest. Empty for any other effect."""
    modifiers: tuple[ModifierSpec, ...] = ()
    """What a lasting modifier or march fatigue does to the member, such as a `value` of -2 on `attack_bonus`.
    Empty for any other effect. Show it beside the member's numbers. The attack, saves and armour class
    in [`MemberView`][osrlib.crawl.views.MemberView] don't count it, as they don't count a spell's bonus. Its
    [`effective_strength`][osrlib.crawl.views.MemberView.effective_strength] does count a `strength_set`."""


class PartyView(_Model):
    """The party as players see it between games.

    Read [`CampaignView.party`][osrlib.crawl.views.CampaignView.party] or call
    [`PartyState.view`][osrlib.crawl.states.PartyState.view] without a campaign.

    Look up magic items and valuables by their `instance_id` in `item_names`. These IDs are
    display handles such as `party:item:1`. Only visible items get numbered. Lasting modifiers
    get `party:modifier:` handles and members without IDs get `party:member:` handles.
    The handles repeat for the same snapshot but can change when the party changes.
    Commands need IDs from the live [`GameSession.view`][osrlib.crawl.session.GameSession.view].
    """

    model_config = ConfigDict(frozen=True)

    members: tuple[MemberView, ...]
    """Player-visible sheets in marching order, with unidentified items masked and no orders or spell choices."""
    companions: tuple[CompanionView, ...]
    """Companions whose sheets the referee keeps hidden, in marching order."""
    marching_order: tuple[str, ...]
    """IDs of all members, including companions and the dead. Use this order to combine `members` and
    `companions` as in [`PlayerView.marching_order`][osrlib.crawl.views.PlayerView.marching_order]."""
    away: tuple[AwayView, ...]
    """Characters who stayed in town, in the order they left."""
    effects: tuple[MemberEffectView, ...]
    """Visible effects on members, with durations remaining at `clock_rounds`."""
    deprivation: dict[str, dict[str, int]]
    """Consecutive `food_days` and `water_days` without supplies, keyed by member ID.
    Omits members with both counts at zero and companions the referee controls."""
    clock_rounds: int
    """Elapsed rounds on the party's clock, including earlier adventures."""
    hour: int
    """Hour of the day from 0 (midnight) to 23, as in [`PlayerView.hour`][osrlib.crawl.views.PlayerView.hour]."""
    start_hour: int
    """Hour at round zero, from 0 to 23. Use `divmod(start_hour + rounds // 360, 24)` to get the
    day offset and hour for `clock_rounds` or a run's opening or closing round. For a plain party,
    the hour is provisional until the first adventure sets it."""
    fallen: bool
    """Whether the party is still fallen. Rescuing a fallen member or using
    [`CarryOn`][osrlib.crawl.commands.CarryOn] in the game clears this flag."""
    spell_names: dict[str, str]
    """Names of spells shown on the sheets and effects, keyed by spell ID."""
    reversed_spell_names: dict[str, str]
    """Names of the reverse forms of those spells, keyed by the same IDs."""
    item_names: dict[str, str]
    """Singular names of visible items by template ID or display handle."""
    item_names_plural: dict[str, str]
    """Plural names keyed like `item_names`."""
    valuable_names: dict[str, str]
    """Individual names of named valuables by display handle."""
    valuable_phrases: dict[str, str]
    """How to name each of those valuables in a sentence, including its article."""


class CampaignAdventureView(_Model):
    """One adventure in [`CampaignView.adventures`][osrlib.crawl.views.CampaignView.adventures]."""

    model_config = ConfigDict(frozen=True)

    key: str
    """Pass this key to [`Campaign.check_open`][osrlib.crawl.campaign.Campaign.check_open] before
    offering the adventure and to [`Campaign.open`][osrlib.crawl.campaign.Campaign.open] to play it."""
    name: str
    """The adventure's display name."""
    status: Literal["new", "unfinished", "won"]
    """The [`status`][osrlib.crawl.campaign.CampaignAdventure.status] at the last hand-off.
    It's `"new"` before the first hand-off here, `"unfinished"` if the party left without winning,
    and `"won"` after victory, even on later visits."""


class CampaignRunView(_Model):
    """One game in [`CampaignView.runs`][osrlib.crawl.views.CampaignView.runs]."""

    model_config = ConfigDict(frozen=True)

    number: int
    """Run number starting at 1, including abandoned runs."""
    key: str
    """The adventure's campaign key."""
    adventure_name: str
    """The adventure's display name."""
    opened_round: int
    """Round on the party clock when the run opened."""
    closed_round: int | None
    """Round at hand-off, the opening round if abandoned, or `None` while open."""
    outcome: Literal["won", "left", "fallen", "abandoned"] | None
    """How the game ended, or `None` while the run is open. A `"fallen"` run can leave survivors in town.
    Check [`CampaignView.over`][osrlib.crawl.views.CampaignView.over] to see whether the campaign ended."""
    opening_digest: str | None = Field(default=None, exclude_if=lambda digest: digest is None)
    """The referee's [`opening digest`][osrlib.crawl.campaign.CampaignRun.opening_digest].
    Always `None` for players and omitted from their serialized view."""


class CampaignView(_Model):
    """A snapshot from [`Campaign.view`][osrlib.crawl.campaign.Campaign.view], including any open run."""

    model_config = ConfigDict(frozen=True)

    id: str
    """The campaign's permanent ID."""
    name: str
    """The campaign's display name."""
    party: PartyView
    """The same player-safe summary for both audiences, at the last hand-off or the campaign's start.
    Referees can read [`Campaign.party_state`][osrlib.crawl.campaign.Campaign.party_state] for hidden details."""
    runs: tuple[CampaignRunView, ...]
    """Every run, oldest first."""
    run_open: bool
    """Whether the last run is still open. Use [`GameSession.view`][osrlib.crawl.session.GameSession.view]
    for current members, equipment, and time while it's open."""
    over: bool
    """Whether the campaign ended with a fallen party."""
    adventures: tuple[CampaignAdventureView, ...]
    """Adventures in the order you added them. Players see only those opened at least once,
    even if you later abandoned the run."""
    chart: ChartView | None = Field(default=None, exclude_if=lambda value: value is None)
    """The players' [`ChartView`][osrlib.crawl.views.ChartView] at the last hand-off, including known sites
    from earlier adventures. Before the first hand-off both audiences see the starting chart.
    `None` without a map. During play use [`PlayerView.travel`][osrlib.crawl.views.PlayerView.travel]."""
    at: HexAddress | None = Field(default=None, exclude_if=lambda value: value is None)
    """The party's believed address at hand-off, even for the referee. After a win underground, draw the
    marker at the entrance until the next game reveals the exit. `None` before the first hand-off or without a map."""
    town_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    """The [`SettingTown.id`][osrlib.crawl.adventure.SettingTown.id] if the party stopped inside a town
    on the map. Otherwise `None`, even on a town's hex before entry."""


class EdgeView(_Model):
    """One visible edge: what occupies it, and a door's state.

    You get these from [`ExploredLevelView.edges`][osrlib.crawl.views.ExploredLevelView.edges].
    An undiscovered secret door appears as a wall, so if you draw what the view contains, you
    never reveal one.
    """

    model_config = ConfigDict(frozen=True)

    kind: str
    """What occupies the edge: `"open"`, `"wall"`, or `"door"`, the serialized values of
    [`EdgeKind`][osrlib.crawl.dungeon.EdgeKind]. For an undiscovered secret door, it's `"wall"`.
    On a cell side that has a passage, it's `"open"`. A passage is a level transition that leads
    through a wall: the level's edges have a wall there, but a
    [`MoveParty`][osrlib.crawl.commands.MoveParty] across that side takes the party to the
    passage's destination."""
    door_open: bool | None = None
    """Whether the door stands open. `None` on an edge that is not a door."""
    door_stuck: bool | None = None
    """True if the party found this door stuck, including a hold it doesn't recognize. False means no such
    discovery, so the door may still stick. Opening it clears the mark. `None` on other edges and older views."""
    door_locked: bool | None = None
    """True if the party found a lock barring this door. A failed pick counts, even at a hidden wizard lock.
    False leaves the lock uncertain. Unlocking or opening the door clears the mark. `None` on other edges
    and older views. The party can discover both a stuck door and a lock on it."""
    door_wedged: bool | None = None
    """Whether the door has been wedged with an iron spike. `None` on an edge that is not
    a door."""
    door_held: bool | None = None
    """Whether a *hold portal* that the party knows of holds the door shut now. `None` on an edge that is not a door.

    It's true while the hold lasts on a door that a party member cast *hold portal* at. A hold that a referee set with
    [`SetDoorState`][osrlib.crawl.commands.SetDoorState] stays `False`, because the party doesn't know of it, and
    the door plays as a stuck door. A known hold refuses [`OpenDoor`][osrlib.crawl.commands.OpenDoor] and
    [`ForceDoor`][osrlib.crawl.commands.ForceDoor] with `exploration.door.held`, except a `ForceDoor` by a member at
    least 3 levels above the hold's caster, which breaks the hold. A *knock* ends the hold and opens the door. When
    the hold runs out, a player [`DoorEvent`][osrlib.crawl.events.DoorEvent] at `exploration.door.hold_ended` reports
    it and this turns false. A `PlayerView` that osrlib 2.17.0 or earlier built
    validates with it `None`."""
    door_wizard_locked: bool | None = None
    """Whether a *wizard lock* that the party knows of locks the door. `None` on an edge that is not a door.

    The party knows of the lock when a party member cast it, or when a member passed it while opening the door. A
    wizard lock that the adventure wrote, or that a referee set, stays `False` until then, so the view of such a door
    is the view of a locked door. A *knock* opens the door and leaves the lock, so it's still true once the door is
    shut. A `PlayerView` that osrlib 2.17.0 or earlier built validates with it `None`."""
    trap_state: Literal["found", "sprung", "removed"] | None = None
    """The state of a room trap the party knows of beyond this edge, with the values and meaning of
    [`MapFeatureView.trap_state`][osrlib.crawl.views.MapFeatureView.trap_state]: `"found"` once a
    [`Search`][osrlib.crawl.commands.Search] has found it, `"sprung"` once it has gone off, and `"removed"` once a
    referee's [`SetTrapState`][osrlib.crawl.commands.SetTrapState] has disarmed it.

    Two kinds of room trap show on an edge: a door's own trap, and a trap on the floor of the threshold the
    edge leads into.

    A room trap that springs when someone opens a door of its area
    ([`TrapSpec.trigger`][osrlib.crawl.dungeon.TrapSpec.trigger] `"open"`) shows on a door of the trapped area
    where the party has learned of the trap:

    - the door a `Search` found the trap through, which is the door in the
      [`TrapEvent.direction`][osrlib.crawl.events.TrapEvent.direction] of the find. The edge is the
      same from both sides of the door.
    - the door whose opening sprang the trap.
    - any door on a cell of the trapped area that the party has walked, which
      [`EnteredAreaView.cells`][osrlib.crawl.views.EnteredAreaView.cells] lists. Once the party enters
      the area, the doors on its walked cells show the area's `trap_state`, however the party got in
      and wherever it found the trap. The exception is a door whose other side is a second trapped
      area whose trap the party also knows of, where the rule below for two known traps decides.

    A trapped area's other doors stay `None` until the party walks the area's cell beside them,
    because the party can't yet know that they lead into the same area.

    A room trap that springs when the party walks into its area (`trigger` `"enter"`) shows on an edge the
    party can see across, which is an open side or a door that stands open, when both of these hold:

    - The cell on one side is a cell of the trapped area that the party knows holds the trap: a cell where a
      `Search` found the trap from the cell beside it, as the
      [`TrapEvent.direction`][osrlib.crawl.events.TrapEvent.direction] of the find states, or a cell of the area
      that the party has walked.
    - The cell on the other side is a cell the party has walked, outside the trapped area, such as the cell the
      search was made from or a corridor the party walked.

    So the edge shows the trap from each walked cell beside the trapped cell, and after a save is loaded. A shut
    door shows nothing of a trap on the floor beyond it, and shows it again once it stands open. A side whose other
    cell the party has only seen shows nothing, so whether a side is marked never tells the players whether that
    cell belongs to the room. A side between two cells of the trapped area shows nothing either, because it's
    inside the room.

    When an edge has more than one known trap, it shows the one that can still hurt: `"sprung"` wins over
    `"found"`, and `"found"` wins over `"removed"`. A trap that resets shows `"sprung"` and can roll again, and a
    found or removed trap can't. osrlib 2.16.0 and earlier ranked `"removed"` over `"sprung"` over `"found"`.

    The field never names or describes the area. It's `None` on an edge with no trap the party knows of, on a
    wall, and on an undiscovered secret door, which the view shows as a wall. A `PlayerView` that osrlib 2.16.0
    or earlier built validates unchanged."""
    listen_rejections: dict[str, tuple[Rejection, ...]] = {}
    """Why the session would refuse a [`ListenAtDoor`][osrlib.crawl.commands.ListenAtDoor] at this door now, for each
    party member, keyed by [`MemberView.id`][osrlib.crawl.views.MemberView.id].

    Read it to leave a member out of your listen menu, or to show the reason. Each value is a tuple of
    [`Rejection`][osrlib.core.validation.Rejection] models with the `code` and `params` that a `ListenAtDoor` by
    that member toward this door gets, from the same check the command makes. An empty tuple means that the session
    accepts it. The codes you'll meet are these:

    - `exploration.listen.already_tried`, for a member who has listened at this door before. Each member listens at
      a door once, and the refusal never lifts. The attempt is recorded for the door, so the refusal holds from the
      cell on either side of it, and a different door is a new door.
    - `session.command.member_incapacitated`, for a member who is dead, paralysed, petrified, or asleep.
    - `session.command.member_confused`, for a member who is confused.
    - `exploration.action.requires_light`, for a member who can't see: the party has no light, and the member has no
      infravision or a darkness effect stops it.

    The map has an entry for every party member, the dead included, on each door of the party's cell while the
    session is in the `exploring` mode. Find the door's direction from the party's cell and send it as
    `ListenAtDoor.direction`. On every other edge, and in every other mode, the map is empty, because the command
    acts only on the party's cell and only while exploring. A member's entry shows only whether that member has
    listened here, which the player saw when they sent the command, and never what the member heard. A `PlayerView`
    that osrlib 2.13.0 or earlier built validates with this map empty."""
    pick_lock_rejections: dict[str, tuple[Rejection, ...]] = {}
    """Why the session would refuse a [`PickLock`][osrlib.crawl.commands.PickLock] at this door now, for each party
    member, keyed by [`MemberView.id`][osrlib.crawl.views.MemberView.id].

    Read it to leave a member out of your pick-lock menu, or to show the reason. Each value is a tuple of
    [`Rejection`][osrlib.core.validation.Rejection] models with the `code` and `params` that a `PickLock` by that
    member toward this door gets, from the same check the command makes. An empty tuple means that the session lets
    the member try. The codes you'll meet are these:

    - `exploration.lock.locked_out`, for a thief who failed to pick this lock and hasn't gained an experience level
      since. The refusal lifts when the thief's level rises above the level they failed at.
    - `exploration.lock.not_locked`, for every thief, once the door has been unlocked, and once the party has learned
      that a door with no lock isn't locked.
    - `exploration.lock.not_a_thief`, for a living member with no thief skills, including one who is paralysed,
      petrified, or asleep, and `exploration.lock.no_tools`, for a thief who carries no thieves' tools.
    - `session.command.member_incapacitated`, for a dead member, and for a thief who is paralysed, petrified, or
      asleep.
    - `session.command.member_confused`, for a thief who is confused.
    - `exploration.action.requires_light`, for a thief when the party has no light. Infravision isn't enough to pick
      a lock.

    The players can't see whether a door has a lock until play shows them, so the map and the command answer for a
    door as for a locked one until the party has learned otherwise. The party learns it when a thief unlocks the
    door, and, for a door with no lock, when a thief's `PickLock` finds no lock, when an
    [`OpenDoor`][osrlib.crawl.commands.OpenDoor] opens the door, or when a
    [`ForceDoor`][osrlib.crawl.commands.ForceDoor] tries the door while it's stuck, whether or not it gives, because
    neither opens a locked door without its key. The session records
    the last three in [`DoorState.known_not_locked`][osrlib.crawl.dungeon.DoorState.known_not_locked], so the answer
    survives a save and a replay and stays after the door is shut. A `PickLock` at a door with no lock that the party
    hasn't learned about is accepted: it rolls nothing, spends no time, and reports
    `exploration.door.not_locked`, and from then on every thief here gets `exploration.lock.not_locked`. A door that
    started open, or that the referee opened, teaches the party nothing. A referee's
    [`SetDoorState`][osrlib.crawl.commands.SetDoorState] that sets `unlocked` to false locks a door with a lock again,
    and the map then offers the pick again. It can't lock a door with no lock, so the party's record stays. An
    `OpenDoor` that finds the door locked reports `exploration.door.locked` to the party. The steps run
    in the command's order, so a thief at a door known to have no lock gets `exploration.lock.not_locked` even in the
    dark, and a thief at a door the party hasn't learned about gets `exploration.action.requires_light` in the dark,
    whether the door has a lock or not.

    The map has an entry for every party member, the dead included, on each door of the party's cell while the
    session is in the `exploring` mode, and it's empty on every other edge and in every other mode, as
    [`listen_rejections`][osrlib.crawl.views.EdgeView.listen_rejections] is. A failed pick shows here only as
    `locked_out` for the thief who tried, which the player can tell from the command's events, because a pick that
    works reports `exploration.door.unlocked`. A `PlayerView` that osrlib 2.13.0 or earlier built validates with this
    map empty."""


class PileItemView(_Model):
    """One thing in a dropped pile, by the id the events name it by, with its count.

    You get these from [`PileView.contents`][osrlib.crawl.views.PileView.contents]. Look `item_id` up
    in [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] and
    [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural] to name it. A gem or
    piece of jewellery that has a name of its own has it in
    [`PlayerView.valuable_names`][osrlib.crawl.views.PlayerView.valuable_names] too, which you show as
    written in a list, and a phrase in
    [`PlayerView.valuable_phrases`][osrlib.crawl.views.PlayerView.valuable_phrases], which you use as
    written in a sentence.
    """

    model_config = ConfigDict(frozen=True)

    item_id: str
    """The catalog id of a mundane stack, like `"holy_water"`, or the instance id of a magic item,
    like `"magic-item-0003"`, or of a gem or piece of jewellery, like `"valuable-0007"`. It's the form
    of id that [`ItemsDroppedEvent.item_ids`][osrlib.crawl.events.ItemsDroppedEvent.item_ids] and the
    other item events use, and an unidentified magic item's template id never appears here."""
    quantity: int = 1
    """How many units: the size of a mundane stack, the
    [`quantity`][osrlib.core.items.MagicItemInstance.quantity] of a magic item, which is more than 1
    only for enchanted ammunition, and always 1 for a gem or piece of jewellery."""


class PileView(_Model):
    """Goods the players can see in one pile.

    Look up the cell reference in [`PlayerView.piles`][osrlib.crawl.views.PlayerView.piles] for a
    dungeon pile or use the key `"pile"` for the current hex. To take either pile where the party
    stands, send [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure] with `feature_id="pile"`.
    """

    model_config = ConfigDict(frozen=True)

    items: tuple[str, ...]
    """One display string per thing in the pile, in the order mundane items, magic items,
    then valuables. A mundane entry has the form `"{item_id}×{quantity}"`. A magic item shows its
    name once identified and its masked display name before that. A valuable shows its
    name, without any spaces around it, or its kind when its name is empty or only whitespace."""
    coins_gp_value: int
    """The pile's coins, as their value in whole gold pieces, rounded down."""
    coins: Coins = Coins()
    """The pile's coins by denomination, so a pile of copper alone isn't mistaken for an empty one."""
    contents: tuple[PileItemView, ...] = ()
    """One entry per thing in the pile, in the order of `items`, each with the id the events name
    it by and its count.

    A mundane stack has its catalog id, so a client reads `"holy_water"` and 2 here where `items` has
    the string `"holy_water×2"`. A magic item and a valuable have their instance ids. Name each entry
    from [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names], which has a key for
    every id here."""


class DungeonNameView(_Model):
    """The public identity of a dungeon the party has entered, and its text for the players.

    The dungeon's [`DungeonSpec.referee_notes`][osrlib.crawl.dungeon.DungeonSpec.referee_notes] never
    appear in the player view.
    """

    model_config = ConfigDict(frozen=True)

    id: str = ""
    """The dungeon id from the adventure."""
    name: str = ""
    """The dungeon's display name."""
    description: str = ""
    """The dungeon's [`DungeonSpec.description`][osrlib.crawl.dungeon.DungeonSpec.description]: text
    the players read as written when the party arrives at the dungeon, or an empty string when the
    author wrote none. A client decides when to show it, such as the first time the dungeon appears
    in [`PlayerView.dungeons`][osrlib.crawl.views.PlayerView.dungeons]. A view that osrlib 2.21.0 or
    earlier built validates with this field empty."""


class AreaGroupView(_Model):
    """A calm monster group standing in the party's area, as the players see it with no encounter open.

    You get these from [`EnteredAreaView.groups`][osrlib.crawl.views.EnteredAreaView.groups]. The party has met the
    group before and left it `indifferent` or `friendly`, so it doesn't stop the party. Show it in the room, and
    offer an [`Approach`][osrlib.crawl.commands.Approach], which opens the encounter with every group of the area.
    The fields that an [`EncounterGroupView`][osrlib.crawl.views.EncounterGroupView] has too mean the same here. There
    is no group id, because the session gives the group a new one when an encounter opens.
    """

    model_config = ConfigDict(frozen=True)

    label: str
    """What to call one member of the group, like `"goblin"`."""
    label_plural: str
    """What to call two or more, like `"goblins"`."""
    family_id: str | None = None
    """What kind of creature the group shows, as
    [`EncounterGroupView.family_id`][osrlib.crawl.views.EncounterGroupView.family_id] gives it."""
    categories: tuple[str, ...] = ()
    """The categories every member of the group shows, like `("person",)`."""
    intro: str = ""
    """The group's description, as [`EncounterGroupView.intro`][osrlib.crawl.views.EncounterGroupView.intro] gives
    it."""
    count: int
    """How many of the group are there."""
    stance: Literal["indifferent", "friendly"]
    """How the group regards the party, as it was left. An `Approach` opens the encounter at this stance."""


class EnteredAreaView(_Model):
    """An authored area after the party has entered at least one of its cells."""

    model_config = ConfigDict(frozen=True)

    id: str = ""
    """The area's authored id."""
    name: str = ""
    """The area's display name."""
    description: str = ""
    """What the players read about the area right now. It's the area's authored
    [`AreaSpec.description`][osrlib.crawl.dungeon.AreaSpec.description], unless the adventure's state calls for
    another text: the `text` of the first of
    [`AreaSpec.description_when`][osrlib.crawl.dungeon.AreaSpec.description_when] whose condition holds when the
    view is built. A view is a snapshot, so a later view can show other text for the same area, and no event
    carries the text."""
    cells: tuple[Position, ...] = ()
    """Only the area cells the party has walked, in authored order."""
    handle: str = ""
    """The area's opaque `area:` handle, the value of
    [`TrapEvent.area_handle`][osrlib.crawl.events.TrapEvent.area_handle] and of
    [`SearchFind.area_handle`][osrlib.crawl.events.SearchFind.area_handle] for a trap in this area. Match
    an event's handle against it to find the area the event is about. An event can contain the handle of
    an area the party hasn't entered, and the view lists that area, with its handle, from the first view
    built after the party walks in. A `PlayerView` that osrlib 2.14.1 or earlier built validates with
    this field empty."""
    trap_state: Literal["found", "sprung", "removed"] | None = None
    """The room trap's state as the party knows it, with the values and meaning of
    [`MapFeatureView.trap_state`][osrlib.crawl.views.MapFeatureView.trap_state]: `"found"` once a
    [`Search`][osrlib.crawl.commands.Search] has found it, `"sprung"` once it has gone off, and `"removed"` once a
    referee's [`SetTrapState`][osrlib.crawl.commands.SetTrapState] has disarmed it.

    It's `None` while the party hasn't met the room's trap, and for a room with no trap, so a room
    the players know nothing about looks the same whether or not it's trapped. The view lists an area
    only once the party has entered it, so a trap found or sprung through a door of a room the party
    hasn't entered shows here once the party walks in. Before then, the door shows it in
    [`EdgeView.trap_state`][osrlib.crawl.views.EdgeView.trap_state]. A trap that springs on entry and
    that a [`Search`][osrlib.crawl.commands.Search] found on the threshold, from the cell beside the
    area, shows here once the party walks in. Before then, the edge the party found it across shows it in
    `EdgeView.trap_state`.

    A trap with [`TrapSpec.resets`][osrlib.crawl.dungeon.TrapSpec.resets] set shows `"sprung"` once it has gone
    off, though it armed itself again and still rolls, because the party saw it spring and hasn't found it. A trap
    that springs when the party leaves (`trigger` `"leave"`) shows here and on no edge.

    It's the state the party last learned, so a `SetTrapState` with `witnessed=False` doesn't change it until the
    party meets the trap again. The same holds for `EdgeView.trap_state`."""
    groups: tuple[AreaGroupView, ...] = ()
    """The calm monster groups the party can [`Approach`][osrlib.crawl.commands.Approach] here, in the order of the
    area's keyed encounter. It's filled only for the area the party stands in, when its monsters were left `indifferent`
    or `friendly` and are there now, and it's empty in every other area. While an encounter with the area's own monsters
    is open, [`EncounterView.groups`][osrlib.crawl.views.EncounterView.groups] lists them instead. An empty tuple
    doesn't tell the players that a room is empty: monsters the party hasn't met yet aren't listed. A `PlayerView` built
    before the field existed validates with it empty."""
    groups_description: str = ""
    """What those groups are doing, from the encounter's
    [`KeyedEncounter.description`][osrlib.crawl.dungeon.KeyedEncounter.description], or from the first of its
    [`description_when`][osrlib.crawl.dungeon.KeyedEncounter.description_when] whose condition holds when the view is
    built. It's empty when `groups` is empty and when the author wrote none."""


class PriceItemView(_Model):
    """One kind of item in a [`PriceView`][osrlib.crawl.views.PriceView], named as the players read it."""

    model_config = ConfigDict(frozen=True)

    item_id: str = ""
    """The catalog id of a mundane item, such as `"torch"`, the id an inventory lists it by. It's empty for a magic
    item and for a gem or piece of jewellery, which an inventory lists by an instance id."""
    name: str = ""
    """What to call one of the item, such as `"torch"` or `"The abbot's seal ring"`. A magic item has its true name,
    because the author chose to ask for it by name."""
    name_plural: str = ""
    """What to call two or more, such as `"torches"`. For a gem or piece of jewellery, which is one object, it's the
    same as `name`."""
    quantity: int = 1
    """How many the party gives."""


class PriceView(_Model):
    """What an act costs, for a client to show before the players choose it.

    The party pays all of it, in coin and in items, or the session refuses the act. It comes from the authored
    [`PriceSpec`][osrlib.crawl.dungeon.PriceSpec].
    """

    model_config = ConfigDict(frozen=True)

    value_cp: int = 0
    """The coin to pay, as a value in copper pieces, such as `15000` for 150 gp. 0 for a price in items alone. The
    party can pay it with any coins."""
    items: tuple[PriceItemView, ...] = ()
    """The items to give, empty for a price in coin alone."""


class FeatureUseView(_Model):
    """One act the players can choose to do with a feature: pull a lever, ask a question, buy a potion.

    You get these from [`MapFeatureView.uses`][osrlib.crawl.views.MapFeatureView.uses]. Offer each one as a button
    with its `label` and its `price`, and send [`UseFeature`][osrlib.crawl.commands.UseFeature] with the feature's
    `id` as `feature_id` and this `id` as `use_id` when the players choose it. The gate and the conditions that decide
    whether the act is on offer never appear in the player view.
    """

    model_config = ConfigDict(frozen=True)

    id: str = ""
    """An opaque `use:` handle for the `use_id` of `UseFeature`. It's the same in every view and event of the session,
    and a [`FeatureUsedEvent`][osrlib.crawl.events.FeatureUsedEvent] has it in `use_handle`. The author's id for the
    act never appears."""
    label: str = ""
    """What to put on the button, the authored
    [`FeatureUseSpec.label`][osrlib.crawl.dungeon.FeatureUseSpec.label], such as `"Pull the lever"`."""
    price: PriceView | None = None
    """What the act costs, or `None` for an act that's free."""
    rejections: tuple[Rejection, ...] = ()
    """Why the session would refuse a `UseFeature` of this act now, from the check the command makes, with the `code`
    and `params` the command's rejection would have. While the session is exploring or in an encounter, for a feature on
    the map, or in town, for a feature of the town, an empty tuple means that the session accepts it. In every other
    mode the tuple is empty and says nothing, and the session refuses the command. It's the answer to a command that
    names no `character_id`. `member_rejections` has the answer for each member who could be named instead.

    Read it to grey out the button, or to show the reason. The codes you'll meet are these:

    - `exploration.feature.unknown`, for a feature the party can't reach where it stands: one on another cell, or
      in an area the party has left. Show the button only where the tuple doesn't hold this code, or show it greyed
      out as out of reach.
    - `exploration.feature.not_calm`, for every act the party can reach while an encounter is open whose monsters
      aren't `indifferent` or `friendly`, or are chasing the party.
    - `exploration.feature.nobody_able_to_act`, for every act the party can reach when no living member can act,
      because each one is paralysed, petrified, asleep, or confused.
    - `exploration.feature.gate_refused`, for an act whose gate the party doesn't meet. Its `refusal` param has the
      gate's authored refusal text, such as "The lever is rusted fast", when the author wrote one.
    - `exploration.feature.cannot_pay`, for an act whose price the party can't pay in full. Its `refusal` param has
      the author's text for that, when the author wrote one."""
    member_rejections: dict[str, tuple[Rejection, ...]] = {}
    """Why the session would refuse a `UseFeature` of this act now with each party member as its `character_id`, keyed
    by [`MemberView.id`][osrlib.crawl.views.MemberView.id].

    Read it to ask the players who does the act, and to leave out the members who can't. An empty tuple means that the
    session lets that member do it. In an encounter whose monsters aren't calm, every member gets
    `exploration.feature.not_calm`, because the session checks that first. Otherwise a dead, paralysed, petrified, or
    sleeping member gets `session.command.member_incapacitated`, a confused one gets
    `session.command.member_confused`, and every other member gets what `rejections` holds. The map has an entry for
    every party member, the dead included, on an act the party can reach while exploring, in an encounter, or in town,
    and it's empty on every other act. A `PlayerView` that osrlib 2.36.0 or earlier built validates with it empty."""


class MapFeatureView(_Model):
    """One known feature that the players can read about or act on, on the player map or in the town."""

    model_config = ConfigDict(frozen=True)

    id: str = ""
    """An opaque `feature:` handle. Pass this value in a feature command's `feature_id`
    instead of an internal authored or generated cache id."""
    kind: Literal["treasure_cache", "construction_trick", "custom", "generated_cache"] = "custom"
    """The feature's public kind. Generated caches use `"generated_cache"`."""
    description: str = ""
    """What the players read about the feature right now, or an empty string for a generated cache. It's written
    for the players to read. The view shows it from the moment the feature comes into view.

    It's the feature's authored [`FeatureSpec.description`][osrlib.crawl.dungeon.FeatureSpec.description], unless
    the adventure's state calls for another text. It's the `text` of the first of
    [`FeatureSpec.description_when`][osrlib.crawl.dungeon.FeatureSpec.description_when] whose condition holds when
    the view is built, and for a cache the party has emptied it's
    [`FeatureSpec.description_emptied`][osrlib.crawl.dungeon.FeatureSpec.description_emptied] when the feature has
    one. A cache with neither shows the same description before anyone opens it and after the party empties it.
    A view is a snapshot, so a later view can show other text for the same feature, and no event carries the text.
    The feature's [`FeatureSpec.referee_notes`][osrlib.crawl.dungeon.FeatureSpec.referee_notes] never appear in
    the player view."""
    cell: Position | None = None
    """The feature's cell, or `None` when an area feature applies to the whole entered area, and for a feature of the
    town."""
    area_id: str | None = None
    """The id of the area the feature is in, once the party has entered that area, otherwise `None`. A feature of the
    town has none.
    For an authored feature, it's the area that lists the feature. For a generated cache, it's the
    area that owns the cache's cell, the area that
    [`LevelSpec.area_at`][osrlib.crawl.dungeon.LevelSpec.area_at] returns. It never names an area
    the party hasn't entered."""
    trap_state: Literal["found", "sprung", "removed"] | None = None
    """The party's known trap state, or `None` when the party knows no trap state.

    A `custom` feature's trap shows its state here too, once it has gone off or a referee has ruled on it in the party's
    sight.

    It's `"found"` once a thief's [`InspectTreasure`][osrlib.crawl.commands.InspectTreasure] has found the cache's
    trap, `"sprung"` once the trap has gone off, and `"removed"` once a thief's
    [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap] or a referee's
    [`SetTrapState`][osrlib.crawl.commands.SetTrapState] has disarmed it. A trap that `SetTrapState` disarms or
    springs before the party knows of it stays `None`, and so does a trap that `SetTrapState` arms again. It's the
    state the party last learned, so a `SetTrapState` with `witnessed=False` doesn't change it until the party meets
    the trap again."""
    emptied: bool = False
    """True for an authored treasure cache the party has emptied with
    [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure].

    The cache stays in the list under the same `id`, so you can draw it opened. Its `description` is the
    feature's [`description_emptied`][osrlib.crawl.dungeon.FeatureSpec.description_emptied] when the author wrote
    one, and the text it showed before otherwise.
    Don't offer it to `TakeTreasure`, which refuses it with `exploration.feature.emptied`. It's
    false for every other feature, and for a cache the party hasn't emptied, however little it
    holds. A generated cache is never marked emptied, because the session removes it when the
    party takes it, so it leaves the list."""
    guarded: bool = False
    """True for a cache on the party's cell that the monsters the party has met in the area are guarding.

    [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure],
    [`InspectTreasure`][osrlib.crawl.commands.InspectTreasure], and
    [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap] refuse it with
    `exploration.feature.guarded`, and its rejection maps give that code to every thief who could otherwise try.
    Show it as out of reach while the monsters stand there, such as "the kobolds are in the way". It's set only
    on a cache whose `id` is in [`PlayerView.features_here`][osrlib.crawl.views.PlayerView.features_here], while
    the session is exploring. It's false in a room whose monsters the party hasn't met, so it never tells the
    players that an unmet room holds monsters. A cache becomes free when the area's last monster is slain or
    routed or a referee resolves the area, and an author can free a cache with
    [`FeatureSpec.guarded`][osrlib.crawl.dungeon.FeatureSpec.guarded]. A `PlayerView` that osrlib 2.17.0 or earlier
    built validates with it false."""
    inspect_rejections: dict[str, tuple[Rejection, ...]] = {}
    """Why the session would refuse an [`InspectTreasure`][osrlib.crawl.commands.InspectTreasure] of this cache now,
    for each party member, keyed by [`MemberView.id`][osrlib.crawl.views.MemberView.id].

    Read it to leave a member out of your find-traps menu, or to show the reason. Each value is a tuple of
    [`Rejection`][osrlib.core.validation.Rejection] models with the `code` and `params` that an `InspectTreasure` by
    that member with this `id` as its `feature_id` gets, from the same check the command makes. An empty tuple means
    that the session lets the member try. The codes you'll meet are these:

    - `exploration.search.already_tried`, for a thief who has inspected this cache before. Each thief inspects a
      cache once, and the refusal lifts only when a referee's
      [`SetTrapState`][osrlib.crawl.commands.SetTrapState] arms a trap on the cache that the party knew of.
    - `exploration.trap.not_a_thief`, for a living member with no thief skills, including one who is paralysed,
      petrified, or asleep.
    - `session.command.member_incapacitated`, for a dead member, and for a thief who is paralysed, petrified, or
      asleep.
    - `session.command.member_confused`, for a thief who is confused.
    - `exploration.action.requires_light`, for a thief when the party has no light.

    The check doesn't read whether the cache is trapped, so the map is the same for a trapped cache and for one with
    no trap. A thief's entry shows only that the thief has tried, never what the roll was. The map has an entry for
    every party member, the dead included, on each cache whose `id` is in
    [`PlayerView.features_here`][osrlib.crawl.views.PlayerView.features_here], and it's empty on every other feature,
    because the command acts only on those caches and only while exploring. A `PlayerView` that osrlib 2.13.0 or
    earlier built validates with this map empty."""
    remove_trap_rejections: dict[str, tuple[Rejection, ...]] = {}
    """Why the session would refuse a [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap] of this
    cache's trap now, for each party member, keyed by [`MemberView.id`][osrlib.crawl.views.MemberView.id].

    Read it to leave a member out of your remove-trap menu, or to show the reason. Each value is a tuple of
    [`Rejection`][osrlib.core.validation.Rejection] models with the `code` and `params` that a `RemoveTreasureTrap`
    by that member with this `id` as its `feature_id` gets, from the same check the command makes. An empty tuple
    means that the session lets the member try. The codes you'll meet are these:

    - `exploration.feature.unknown`, for every thief, while the party hasn't found a trap on the cache. A cache with
      no trap gets the same rejection, so the map doesn't show the players whether a cache is trapped.
    - `exploration.search.already_tried`, for a thief who has tried to remove this trap before. Each thief tries
      once, and the refusal lifts only when a referee's `SetTrapState` arms the trap again. The party
      knows of this trap, because it found the trap before the removal. It appears only when
      [`Ruleset.failed_trap_removal_springs`][osrlib.core.ruleset.Ruleset.failed_trap_removal_springs] is off, because
      with it on, a failed removal springs the trap.
    - `exploration.trap.already_resolved`, for every thief, once the trap has been removed or has sprung.
    - `exploration.trap.not_a_thief`, for a living member with no thief skills, including one who is paralysed,
      petrified, or asleep.
    - `session.command.member_incapacitated`, for a dead member, and for a thief who is paralysed, petrified, or
      asleep.
    - `session.command.member_confused`, for a thief who is confused.
    - `exploration.action.requires_light`, for a thief when the party has no light.

    The map has an entry for every party member, the dead included, on each cache whose `id` is in
    [`PlayerView.features_here`][osrlib.crawl.views.PlayerView.features_here], and it's empty on every other feature,
    as [`inspect_rejections`][osrlib.crawl.views.MapFeatureView.inspect_rejections] is. A `PlayerView` that osrlib
    2.13.0 or earlier built validates with this map empty."""
    use_label: str = ""
    """The label of the feature's one act, such as `"Pull the lever"`, or an empty string for a feature that offers
    no act or more than one.

    Read `uses` instead, which lists every act the feature offers. This field and `use_rejections` repeat the entry
    of a feature that offers exactly one, for a client written before a feature could offer several. Such a client can
    send its [`UseFeature`][osrlib.crawl.commands.UseFeature] with no `use_id`, because the session takes a feature's
    one act on offer as the act meant. A `PlayerView` that osrlib 2.28.0 or earlier built validates with it empty."""
    use_rejections: tuple[Rejection, ...] = ()
    """Why the session would refuse the act in `use_label` now: the
    [`FeatureUseView.rejections`][osrlib.crawl.views.FeatureUseView.rejections] of the feature's one use, or an empty
    tuple when `use_label` is empty. A `PlayerView` that osrlib 2.28.0 or earlier built validates with it empty."""
    uses: tuple[FeatureUseView, ...] = ()
    """The acts the players can choose to do with the feature now, in the order the author wrote them, or an empty
    tuple for a feature they can only read about.

    Only a `custom` feature has any. An act whose
    [`shown_when`][osrlib.crawl.dungeon.FeatureUseSpec.shown_when] doesn't hold isn't here, and `UseFeature` answers
    as if it didn't exist, so the list and the command always agree. A view is a snapshot, so build a new one after
    each command to see which acts have come and gone. A `PlayerView` that osrlib 2.36.0 or earlier built validates
    with it empty."""


class TownServiceView(_Model):
    """One place in the town that serves the party, such as a shop or a temple, for a town screen.

    You get these from [`PlayerView.town_offered_services`][osrlib.crawl.views.PlayerView.town_offered_services]. Give
    each one a page or a button under its `name`, and let its `kind` decide what the page does.
    """

    model_config = ConfigDict(frozen=True)

    kind: TownServiceKind
    """What the place does, as a [`TownServiceKind`][osrlib.crawl.commands.TownServiceKind] value such as `"temple"`,
    which says the commands to send from its page."""
    name: str
    """What the place is called, such as `"The Shrine of the Lamp"`."""
    description: str = ""
    """What the players read about the place, or an empty string when the author wrote nothing."""


class TransitionView(_Model):
    """A known level transition without its destination or gate."""

    model_config = ConfigDict(frozen=True)

    position: Position = (0, 0)
    """The cell where the transition stands."""
    kind: Literal["stairs_up", "stairs_down", "trapdoor", "chute", "passage"] = "stairs_up"
    """The visible transition kind."""
    side: Direction | None = None
    """The passage side, or `None` for every transition the party uses at the cell."""


class ExploredLevelView(_Model):
    """One level's explored map: the cells the party knows, and the edges around them.

    You get these from [`PlayerView.explored`][osrlib.crawl.views.PlayerView.explored], one
    for each level the party knows anything about. This is the map to draw. The party knows
    nothing outside it. The level's
    [`LevelSpec.referee_notes`][osrlib.crawl.dungeon.LevelSpec.referee_notes] and
    [`LevelSpec.guidance`][osrlib.crawl.dungeon.LevelSpec.guidance] never appear in the player view.
    """

    model_config = ConfigDict(frozen=True)

    dungeon_id: str
    """The id of the dungeon this level belongs to."""
    level_number: int
    """The 1-based level number."""
    name: str = ""
    """The level's [`LevelSpec.name`][osrlib.crawl.dungeon.LevelSpec.name], like `"The Catacombs"`, or
    an empty string when the author gave none. A view that osrlib 2.21.0 or earlier built validates
    with this field empty."""
    description: str = ""
    """The level's [`LevelSpec.description`][osrlib.crawl.dungeon.LevelSpec.description]: text the
    players read as written when the party first arrives on the level, or an empty string when the
    author wrote none. The view shows it for every level on the party's map, so a client decides
    when to show it, such as the first time the level appears in
    [`PlayerView.explored`][osrlib.crawl.views.PlayerView.explored]. A view that osrlib 2.21.0 or
    earlier built validates with this field empty."""
    cells: tuple[Position, ...]
    """The known cells as `(x, y)` pairs: the cells the party has walked, then the cells
    it remembers having seen, then the cells its light shows from where it stands right
    now. When a member lights a torch, the next view includes the lit room, even if the party
    hasn't moved."""
    edges: dict[str, EdgeView]
    """The edges around those cells, keyed by the canonical edge key that
    [`edge_key`][osrlib.crawl.dungeon.edge_key] returns, in the form `"{x},{y}:north"` or
    `"{x},{y}:west"`. Each physical edge appears once, so a wall between two known cells
    is one entry, not two."""
    areas: tuple[EnteredAreaView, ...] = ()
    """The authored areas the party has entered, with only their walked cells."""
    features: tuple[MapFeatureView, ...] = ()
    """The features the party can currently see or has discovered. A construction trick, and a cache that the author
    hid with [`FeatureSpec.hidden`][osrlib.crawl.dungeon.FeatureSpec.hidden], are listed only once the party has found
    them."""
    transitions: tuple[TransitionView, ...] = ()
    """The transitions on known cells, without destinations or gates. A transition that the author hid with
    [`TransitionSpec.hidden`][osrlib.crawl.dungeon.TransitionSpec.hidden] is listed only once the party has found it,
    and until then a hidden passage's side is a wall in `edges`."""
    entrance: Position | None = None
    """The level's entrance when the party knows that cell, otherwise `None`."""
    light: Literal["dark", "daylight", "open_sky"] = "dark"
    """How the level is lit, from [`LevelSpec.light`][osrlib.crawl.dungeon.LevelSpec.light]: `"dark"` for a
    dungeon where the party sees by the light it carries, `"daylight"` for a place lit by daylight at every hour, or
    `"open_sky"` for a place open to the sky, lit by day and dark by night, as
    [`PlayerView.daytime`][osrlib.crawl.views.PlayerView.daytime] reports. The players can see the sky, so the view
    shows it for every level on the map, and your game draws it however it likes. A darkness effect can still leave
    the party unlit on a daylight level, so check
    [`PlayerView.party_light`][osrlib.crawl.views.PlayerView.party_light] for the light that reaches the party."""


class EncounterMemberView(_Model):
    """One monster or NPC adventurer's public identity and coarse status.

    Read these from [`EncounterGroupView.members`][osrlib.crawl.views.EncounterGroupView.members].
    Use `id` in [`BattleDeclaration.targets`][osrlib.crawl.commands.BattleDeclaration.targets] to
    select an individual creature for a spell or scroll before any combat event names it. Hit
    points and other private statistics never appear.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    """The creature's existing session id, such as `"monster-0001"` or `"npc-0001"`.

    It matches the id in events and stays the same after save/load or a group split. Read the
    current group to find where the creature is now."""
    status: Literal["alive", "defeated", "fled"]
    """The creature's coarse status: `"defeated"` when dead, `"fled"` when alive in a group
    that has left the encounter, and `"alive"` otherwise. A creature that's running but hasn't
    left is still `"alive"`. This doesn't report whether the creature can act or is immune to a spell."""
    helpless: bool = False
    """True when the players can see that the creature is helpless: asleep, paralysed, or turned to stone.

    These are the states in which a party member's melee blow hits without an attack roll, so a battle screen can
    offer a sleeping goblin as a sure hit and an awake one as the threat. Name the creature in
    [`BattleDeclaration.targets`][osrlib.crawl.commands.BattleDeclaration.targets] to strike it. The field is True
    only in a battle, only for a living creature that isn't invisible, and only while a living member can see the
    group, as [`EncounterGroupView.seen_by`][osrlib.crawl.views.EncounterGroupView.seen_by] says. It's False for
    every other creature, so it never tells the players about a creature they can't see. A creature held in a web is
    entangled, not helpless, because a blow at it still rolls to hit. A view that 2.16.0 built validates with the
    field False."""
    conditions: tuple[str, ...] = ()
    """The creature's visible conditions, sorted and listed once each.

    Read these like [`EncounterGroupView.visible_conditions`][osrlib.crawl.views.EncounterGroupView.visible_conditions].
    An invisible, defeated or fled creature shows none. On the grid only creatures the party sees on the field
    show conditions. An older view without this field reads as an empty tuple."""


class EncounterGroupView(_Model):
    """A monster or NPC group as the players see it: identity, roster, count, distance, and appearance.

    You get these from [`EncounterView.groups`][osrlib.crawl.views.EncounterView.groups]. Hit
    points and other statistics never appear, because the players know only what they can see
    across the room.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    """The group's id, like `"group-0001"`. You put it in the `target_group_id` of a battle
    declaration, so a remote client needs it to fight at all. It's a session id that counts up,
    not a secret, the same as a [`MemberView.id`][osrlib.crawl.views.MemberView.id]."""
    label: str
    """What to call one member of the group in a sentence, like `"goblin"`. It's the same as
    [`EncounterGroup.label`][osrlib.crawl.encounter.EncounterGroup.label], which lists where each kind
    of group gets its label. It's display text, so don't match on its words. To tell what kind of
    creature the group is, read `family_id` and `categories`."""
    label_plural: str = Field(default="", validate_default=True)
    """What to call two or more members of the group, like `"goblins"` or `"wolves"`. It's the same as
    [`EncounterGroup.label_plural`][osrlib.crawl.encounter.EncounterGroup.label_plural]."""
    family_id: str | None = None
    """What kind of monster the group is, as the
    [`family_id`][osrlib.core.monsters.MonsterTemplate.family_id] its members' templates share, like
    `"fire_beetle"` or `"hellhound"`. `None` for a party of NPC adventurers, and for a group whose
    members come from more than one family.

    The value is the same however the group came to be: from a keyed area, a wandering monster check, or
    a [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters]. So match on it, not on the words in
    `label`.

    The players see this value. A family is the creature the players see, and it's shared by
    every form the players can't tell apart, so a group of hellhounds is `"hellhound"` whatever their
    Hit Dice. For a template the adventure bundles in
    [`Adventure.monsters`][osrlib.crawl.adventure.Adventure.monsters], the value is the template's `id`
    unless its author set `family_id`. An author who disguises a creature as another, like a
    doppelganger the players see as a goblin, sets the template's
    [`appears_as`][osrlib.core.monsters.MonsterTemplate.appears_as] to the template the players should see,
    `"goblin"`. Until the creature dies, its group then shows that template's family, label, and categories. A
    disguised creature that has died shows its own family, so a group with a dead doppelganger and a living one
    shows `None`. A group your code opens with
    [`start_encounter`][osrlib.crawl.encounter.start_encounter] under a label of its own still reports
    its templates' family here.

    To read what the players' rulebook says about the creature, pass the value to
    [`MonsterCatalog.family`][osrlib.core.monsters.MonsterCatalog.family] on
    [`load_monsters`][osrlib.data.load_monsters]. A family that only the adventure bundles has no entry
    in the rulebook, so it isn't in `load_monsters()`, and `family` raises `ValueError` for it. A session
    finds it in [`GameSession.effective_monsters`][osrlib.crawl.session.GameSession.effective_monsters]."""
    categories: tuple[str, ...] = ()
    """The categories every member of the group has, like `("undead",)`, as in
    [`MonsterTemplate.categories`][osrlib.core.monsters.MonsterTemplate.categories]. A party of NPC
    adventurers is `("person",)`, because *hold person* and *charm person* affect any character.

    Use it to offer what works only against one kind of creature. Turning and holy water affect a group
    with `"undead"`, and *hold person* affects a group with `"person"`. The players see these categories,
    as they see `family_id`. A creature disguised with
    [`appears_as`][osrlib.core.monsters.MonsterTemplate.appears_as] counts with the categories of the template it
    appears as until it dies, so a wight disguised as a bandit shows `("person",)`. The rules read its own
    categories, so a turning or a *hold person* tried on it still acts on what it is. Which members can turn is the
    other half of offering a turning, and
    [`EncounterView.turn_undead_rejections`][osrlib.crawl.views.EncounterView.turn_undead_rejections] gives it."""
    intro: str = ""
    """The group's description, to show the players what they meet, or the empty string when there's none to show.
    It comes from the template the players are shown for the group's first creature: the template's
    [`player_intro`][osrlib.core.monsters.MonsterTemplate.player_intro], or, for a built-in template without one, its
    [`intro`][osrlib.core.monsters.MonsterTemplate.intro], the OSE SRD's description. The `intro` of a template that
    an adventure bundles is the referee's and is never shown here.

    The string is empty for:

    - A party of NPC adventurers.
    - A bundled template with no `player_intro`.
    - A group of creatures from more than one family, such as a wandering table row that lists several kinds of creature
      can make, because the text would describe only some of them.
    - A group whose `label` isn't one of the names of the creature the text describes, because the text would undo the
      label. That's a group your code opens with [`start_encounter`][osrlib.crawl.encounter.start_encounter] under a
      label of its own, such as bandits labelled `"pilgrim"`, or a group of a bundled copy of a built-in template that
      has another name and the built-in text.

    A creature disguised with [`appears_as`][osrlib.core.monsters.MonsterTemplate.appears_as] gives the text of the
    template it appears as, so the text never tells the players what it is. Once a disguised first creature has died
    and reverted, the text is its own template's, as `family_id` is. It's the text that
    [`EncounterStartedEvent.group_intros`][osrlib.crawl.events.EncounterStartedEvent.group_intros] gives the group
    when the encounter opens, and that
    [`EncounterGroupJoinedEvent.intro`][osrlib.crawl.events.EncounterGroupJoinedEvent.intro] gives a group that joins
    it. osrlib doesn't print it. A client decides when to show it, such as on the first meeting
    with a kind of creature. A view built by osrlib 2.28.0 or earlier validates with it empty."""
    count: int
    """How many of the group are still alive."""
    distance_feet: int | None
    """How far away the group is, in feet, or `None` in a tactical battle while the party sees none of its monsters.

    In an encounter before a battle, in an abstract battle, and during a chase, it's the group's distance from the party
    line, as in [`EncounterGroup.distance_feet`][osrlib.crawl.encounter.EncounterGroup.distance_feet], and it's always
    a number. In a tactical battle, while [`EncounterView.tactical`][osrlib.crawl.views.EncounterView.tactical] is
    set, it's measured on the grid and changes as the combatants move: the straight-line distance, as
    [`distance_feet`][osrlib.core.tactical.distance_feet] measures it, from the nearest member on the field to the
    nearest monster of the group that the party sees, which is every monster of the group on the field that isn't
    invisible, in the light or not. Those monsters are the ones
    [`TacticalView.combatants`][osrlib.crawl.views.TacticalView.combatants] lists, so the number shows nothing that the
    battlefield doesn't. It's `None` while the party sees no monster of the group on the field, which covers a group
    whose monsters are all invisible, dead, gone, or waiting to enter, and a battle with no member on the field.

    While `approaching` is true, the number is instead the distance
    [`GroupApproachedEvent`][osrlib.crawl.events.GroupApproachedEvent] reports, measured from where the party formed up
    and never less than 120 feet, or `None` once every monster in the group is dead. The bodies of a group that was
    more than 120 feet away when the battle moved to the grid aren't on the field, so the group has no distance unless
    one of its monsters rises."""
    approaching: bool = False
    """Whether the group is still on its way to the field, in a tactical battle on a wilderness hex.

    While it's true, the group's monsters have no squares. They can't attack, and the party can't target them, so list
    the group beside the battlefield and leave it out of your target lists. `distance_feet` is then measured from where
    the party formed up on the field, not from the nearest member.

    At 120 feet, the group has arrived. This stays true if the field is full at the next declaration. It turns
    false when the first monster enters, the group escapes, or the session places the bodies after all have died.
    On the open field, monsters try the east edge first, 150 feet from where the party formed up, so
    `distance_feet` can increase on entry. Even invisible groups appear while approaching. The referee reads
    [`TacticalBattle.approaching`][osrlib.crawl.tactical.TacticalBattle.approaching]. A view built by osrlib 3.2.0 or
    earlier validates with it false."""
    waiting_or_unseen: bool = False
    """True on a grid when this group has a living monster still in the fight, isn't approaching and has
    no visible figure.
    Its monsters may be waiting to enter, invisible on the field, or a mix of both. This never confirms
    the presence of an invisible monster."""
    visible_conditions: tuple[str, ...]
    """The conditions visible on the living members of the group, as
    [`Condition`][osrlib.core.effects.Condition] serialized values, sorted and deduplicated so
    the same condition on six goblins appears once. `condition_counts` says how many members have
    each one.

    In an abstract battle it's empty while no living member can see the group, as
    [`seen_by`][osrlib.crawl.views.EncounterGroupView.seen_by] reports, for example a group in the dark beyond
    every member's infravision, because the players can't see what such a group is doing. In a tactical battle it's
    empty while the party sees none of the group's monsters on the field, which only invisibility, death, and leaving
    the field bring about. The condition events about such a group's creatures have referee visibility for the same
    reason, decided by the sight of the party once the command has resolved, so the players' copy of a command's
    events agrees with this field after the command. Outside a battle the view has no sight model, and the field lists
    the conditions of every living member."""
    condition_counts: dict[str, int] = {}
    """How many living members of the group have each visible condition, keyed by the condition's
    serialized value. Its keys are the values in `visible_conditions`, in the same order.

    When *sleep* takes 4 of 11 orcs, `count` is 11 and this is `{"asleep": 4}`, so you can show "4 of 11
    orcs asleep" and tell whether a second *sleep* is worth casting. Like `visible_conditions`, it's empty in a
    battle while the players can't see the group."""
    fled: bool = False
    """True once the group has run away and left the battle, or left an encounter outside a battle, as in
    [`EncounterGroup.fled`][osrlib.crawl.encounter.EncounterGroup.fled].

    A fled group stays in [`EncounterView.groups`][osrlib.crawl.views.EncounterView.groups], but the
    session refuses group-targeted declarations with `battle.declaration.unknown_group`. A spell or
    scroll that names one of its members in `targets` gets `magic.cast.unknown_target`. Don't offer
    the group or its members as targets. A group that's running but hasn't got away yet isn't fled.
    You can still close on it, shoot at it, or cast at it.

    The session emits a [`MonsterEscapedEvent`][osrlib.crawl.events.MonsterEscapedEvent] for the
    group in the command result in which `fled` becomes true, and in no other result. You can show
    the group getting away from the event stream, and then drop it from your target lists.

    During a chase, a group with `fled` false isn't always chasing the party. Read `pursuing` to tell
    whether it is."""
    fleeing: bool = False
    """True once the group has failed a morale check and turned to run, as in
    [`EncounterGroup.fleeing`][osrlib.crawl.encounter.EncounterGroup.fleeing].

    It stays true after the group gets away, when `fled` becomes true as well. A group that's
    `fleeing` and not `fled` is running and still in the battle, so you can show it running and
    still offer it as a target. During a chase, read `pursuing` to tell which groups are chasing the
    party."""
    pursuing: bool = False
    """Whether this group is chasing the party. It's false in battle and after the party stops or is caught.

    On a hex, check this flag after each day of flight. Groups that stayed behind no longer appear in the
    encounter. In a dungeon, groups that drop out can still appear.

    Use it to name the pursuers, such as "The goblins give chase", rather than reading `fled`. A group
    that hasn't fled can still be out of the chase. Its living members are held by a condition that
    stops it pursuing, such as sleep, paralysis, fear, turning, or a web, or all of its members are
    dead, or it's running after a failed morale check, with `fleeing` true. In a dungeon a group also stays out
    when it dropped out and fell more than 120' behind before it could follow again, and while the
    party runs faster than it, as it does from zombies that run at 60'.

    In a dungeon, the view uses the next round's check to pick its pursuers, so after a command
    that ran a chase round, the flag is true for the groups that moved as pursuers in that round. A
    [`UseItem`][osrlib.crawl.commands.UseItem] that paralyses or frightens a pursuer takes effect
    before the round it takes, so in the view after that command the group's flag is already false.
    The round begins by advancing the clock, so a condition that ends then can change the answer: when
    the condition that stopped a group pursuing ends as the next round begins, the group rejoins in
    that round if it's within 120', and its flag turns true in the view after that round.
    [`PursuitState.pursuer_ids`][osrlib.crawl.encounter.PursuitState.pursuer_ids] records the groups
    that pursued in the latest round, in the session state that the referee view contains.

    A group that dropped out of a dungeon chase stays in `groups` until the encounter ends, with `pursuing`
    and `fled` false and `fleeing` unchanged. Its `distance_feet` grows by the party's running rate
    each round, because it stands still while the party runs on. Show it as left behind, not as
    chasing or routed.

    The flag reveals nothing that the view doesn't already show the players, because every group's
    `distance_feet` and conditions appear here during a chase whether or not the party can see the
    group, and each round a pursuer's distance changes by a different amount than the distance of a
    group that has dropped out. A view built by osrlib 2.12.0 or earlier validates with the flag false."""
    member_distance_feet: dict[str, int] = {}
    """Each living party member's distance to this group, in feet, keyed by member id. Empty outside a
    battle, and in a tactical battle, while [`EncounterView.tactical`][osrlib.crawl.views.EncounterView.tactical]
    is set.

    A battle measures each group's `distance_feet` from the party line, where the party stood when
    the encounter opened or where the line has moved back to since, and each member stands at their
    own advance from that line, in
    [`EncounterView.advance_feet`][osrlib.crawl.views.EncounterView.advance_feet]. This is the group's
    distance minus the member's advance. At 5' or less, the member and the group can reach each other
    in melee. Beyond that, a member attacks the group with a missile weapon, or declares
    `move="close"` to move toward it first. A missile's range band and a spell's range are measured
    from this distance."""
    front_rank: tuple[str, ...] = ()
    """The members who can make a melee attack on this group this round without moving, and whom this
    group's melee reaches, in marching order. Empty outside a battle, empty while nobody stands
    within 5' of the group, and empty in a tactical battle, while
    [`EncounterView.tactical`][osrlib.crawl.views.EncounterView.tactical] is set.

    These are the members in the party's front rank toward this group who stand within 5' of it. The
    ranks toward a group are the living members sorted by their distance to it, nearest first, and cut
    into rows of [`PlayerView.rank_width`][osrlib.crawl.views.PlayerView.rank_width].
    A row never mixes distances. Arrival order, then
    marching order, decides who is in the front row, so the member who got there in an earlier round
    stands in front of one who arrives later. This
    tuple then lists that row's members in marching order. It's always the same value as
    [`group_front_rank`][osrlib.crawl.battle.group_front_rank] for this group. During a round, each
    movement event, such as [`MemberMovedEvent`][osrlib.crawl.events.MemberMovedEvent], includes this
    value for every group in its `group_front_ranks`, as the move leaves it.

    The session refuses a melee attack on this group by any other member with
    `battle.declaration.not_in_front_rank`, or with `combat.attack.out_of_reach` when the member is
    farther than 5' away, unless the same declaration's `move="close"` brings them into it. When this
    tuple has fewer members than `rank_width`, a member who can reach the group this round can
    still take a place in it. [`preview_battle_round`][osrlib.crawl.battle.preview_battle_round]
    answers that for a plan you're building.

    Each of this group's monsters picks its melee target from these members, leaving out invisible
    members and members whose *protection from evil* bars it. A monster with a missile attack closes
    and uses it at 5' too, so the members behind this rank are out of a monster group's reach. NPC
    adventurers with missile weapons shoot from farther away, at the members in the first row of the
    party's ranks toward their group.

    On a hex, enemies able to attack share places to strike these members in encounter order.
    A row of one faces five enemies at most, and a row of three faces seven. The party can strike
    every enemy with a place and each group's first living monsters, up to
    [`EncounterView.formation_width`][osrlib.crawl.views.EncounterView.formation_width].
    In a dungeon each group's front rank gets the full width, so six
    skeletons in a 10' corridor strike with two at most, the smaller of `count` and the width. A
    monster in front that's asleep, paralysed, or turned to stone keeps its place and doesn't attack,
    so fewer can strike. Check
    [`EncounterMemberView.conditions`][osrlib.crawl.views.EncounterMemberView.conditions] on each visible monster
    in front. `condition_counts` counts conditions across the whole group. With the ruleset's
    `formation_width_limit` flag off, every living monster can attack."""
    lit: bool | None = None
    """Whether this group is lit, or `None` outside a battle.

    On a wilderness hex, daylight lights every group. A campfire reaches 30 feet from the party line or, in a tactical
    battle, from the square where the party formed up.

    The group is lit when a living member with a burning light, like a torch or a lantern, stands
    within that light's radius of it, 30' for a torch or a lantern. A darkness effect that puts out
    the party's light, as [`GameSession.party_light`][osrlib.crawl.session.GameSession.party_light]
    reports, leaves every group unlit. On a level lit by daylight
    ([`LevelSpec.light`][osrlib.crawl.dungeon.LevelSpec.light]), every group is lit unless such a darkness puts
    the light out. The session refuses no declaration because a group is unlit, so
    use this field and `seen_by` to decide what your game offers or how it describes the fight."""
    seen_by: tuple[str, ...] = ()
    """The living members who can see this group, in marching order. Empty outside a battle.

    In an abstract battle, a member sees the group when it's `lit`, or when the member has working infravision and
    the group is within its range. A dwarf's and an elf's infravision reaches 60', and so does infravision an
    effect grants. A darkness effect that stops infravision, as
    [`GameSession.party_light`][osrlib.crawl.session.GameSession.party_light] reports, leaves it
    working for nobody. In a tactical battle, the party sees every monster on the field that isn't invisible, in the
    light or not, and a member is listed here while they have a line of sight to one of the group's monsters that
    isn't invisible. A blind member sees nothing.

    A companion the referee controls is never listed, because what they see, such as a group in the dark within
    infravision, would tell the players something about a sheet they don't see. What the group's conditions and
    `helpless` show follows this list, so a group only such a companion sees is a group the players don't see."""
    members: tuple[EncounterMemberView, ...] = ()
    """Every member of this group in the group's existing order, including dead and fled members.

    Each entry gives its id, status, visible conditions and helplessness. Use an `"alive"` entry's id in
    [`BattleDeclaration.targets`][osrlib.crawl.commands.BattleDeclaration.targets] for a spell or
    scroll aimed at individual creatures. The spell's range, target count, and touch checks still
    apply. Use an `"alive"` entry's id there for an attack or a thrown flask to choose which creature it lands on,
    and a `"defeated"` entry's id for an attack, a thrown flask, or a damage spell that strikes a fallen creature's
    body. Every fallen creature can be struck, so its entry says nothing
    about whether it will get back up. The tuple defaults to empty when you parse a view written before rosters
    were available."""

    @field_validator("label_plural")
    @classmethod
    def _plural_defaults_to_regular_ending(cls, value: str, info: ValidationInfo) -> str:
        return value or _regular_plural(info.data.get("label", ""))


class ReadyItemOption(_Model):
    """One weapon or shield a member could ready from their pack, with the session's answer and what it puts away.

    You get these from [`EncounterView.ready_items`][osrlib.crawl.views.EncounterView.ready_items], one for each
    weapon, piece of gear with a combat use, and shield in a member's pack. Read `rejections` to offer the readying or
    to show why it's refused, and `puts_away` to warn the player before they choose, such as "Readying the short bow
    puts the shield away." To ready the item, send `item_id` the way
    [`EncounterView.readying_takes_action`][osrlib.crawl.views.EncounterView.readying_takes_action] says. When it's
    `True`, send it as [`ReadyItem.item_id`][osrlib.crawl.commands.ReadyItem.item_id] in an encounter or as the
    `item_id` of a `ready_item` [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] in a battle. When it's
    `False`, readying is free, and you send `item_id` as `ReadyItem.item_id` in an encounter, an abstract battle, or a
    tactical battle.

    The model is frozen.

    Examples:
        ```python
        from osrlib.crawl.views import ReadyItemOption

        option = ReadyItemOption(item_id="two_handed_sword", puts_away=("shield",))
        print(not option.rejections, option.puts_away)
        # True ('shield',)
        ```
    """

    item_id: str
    """The item to ready, named as a command names it: a magic item by its instance id, and a mundane item by its
    catalog id. [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] has its name."""
    rejections: tuple[Rejection, ...] = ()
    """Why the session would refuse the readying now, as [`Rejection`][osrlib.core.validation.Rejection] models with
    the `code` and `params` that it gets. An empty tuple means that the session accepts it."""
    puts_away: tuple[str, ...] = ()
    """The equipped items the readying puts back in the pack first, named as `item_id` is, in the order they go: the
    shield for a two-handed weapon, or for a shield the shield already worn and then every wielded two-handed weapon.
    They're the items the
    [`ItemReadiedEvent`][osrlib.crawl.events.ItemReadiedEvent] reports in `put_away_ids` when the readying happens.

    The tuple is filled whenever the conflict exists, including when `rejections` refuses the readying for another
    reason. When the readying is refused because one of these items can't come off, the tuple still names it, and
    `rejections` says why, with `items.curse.stuck`. It's empty when nothing conflicts. It follows from the item and
    from what the member has equipped, which the player view shows, so it reveals nothing the view masks."""


class EncounterView(_Model):
    """The current encounter or battle's public state.

    You get one from [`PlayerView.encounter`][osrlib.crawl.views.PlayerView.encounter], which
    is `None` when the party isn't in an encounter.

    In an abstract battle, each party member stands at their own distance from the monsters.
    `advance_feet` gives how far each member stands forward of the party line, and
    each group in `groups` gives every member's distance to it and the members who can reach it in
    melee. Read those to draw the fight and to offer each member the moves and attacks they can make.

    The id tuples `declarers`, `immobile`, `reloading`, `can_hide`, `hiding`, and `can_back_stab`
    describe the battle round as the players see it at the table: who is able to act, who is held
    fast, who is still reloading a crossbow, who can hide, who is hiding, and who can back-stab.
    A companion the referee controls, whom [`PlayerView.companions`][osrlib.crawl.views.PlayerView.companions]
    lists, is a declarer like any member and stands in the ranks, but is never in `can_hide`, `hiding`, or
    `can_back_stab` and has no entry in `turn_undead_rejections` or `ready_items`: the referee gives their orders,
    and each of those would state the class or the pack on a sheet the players don't see.
    Each group's [`front_rank`][osrlib.crawl.views.EncounterGroupView.front_rank] says who can attack
    that group in melee this round. Each of these matches a rejection that would refuse the whole
    round, so if you read them, you offer only the declarations the session accepts. A shot from a
    weapon that fires ammunition, such as a bow, also needs a unit the weapon fires. Offer a shot
    that names no ammunition only when the member carries a plain stack, with the `standard`
    material, whose `fired_by` contains the weapon's id, or an enchanted weapon's `base_item_id`.
    For silver tipped or enchanted ammunition, offer a shot that names the stack in
    `ammunition_id`. To check a
    choice against the choices already made for the round, call
    [`preview_battle_round`][osrlib.crawl.battle.preview_battle_round].
    """

    model_config = ConfigDict(frozen=True)

    groups: tuple[EncounterGroupView, ...]
    """The monster groups in the encounter, in the order the session's encounter state lists
    them."""
    stance: str | None
    """How the monsters are behaving, as a [`ReactionResult`][osrlib.core.tables.ReactionResult]
    serialized value: `"attacks"`, `"hostile"`, `"uncertain"`, `"indifferent"`, or `"friendly"`.
    `None` before the reaction roll has settled it. While it's `"indifferent"` or `"friendly"`, with no battle and no
    pursuit, the party can end the encounter with [`PartWays`][osrlib.crawl.commands.PartWays]."""
    description: str = ""
    """What the creatures are doing, for the players to read, or the empty string when the encounter's author wrote
    nothing. It's the text of the [`EncounterStartedEvent.description`][osrlib.crawl.events.EncounterStartedEvent]
    that opened the encounter, and it stays the same until the encounter ends. Each group's own description is its
    [`intro`][osrlib.crawl.views.EncounterGroupView.intro]."""
    party_surprised: bool = False
    """Whether the party is still subject to surprise. On a hex, surprise can limit
    [`Evade`][osrlib.crawl.commands.Evade] even after the party loses a round. In a dungeon, both surprise
    flags clear after the opening round. Both are false during battle or pursuit. For the opening rolls' outcomes,
    read [`EncounterStartedEvent`][osrlib.crawl.events.EncounterStartedEvent]."""
    monsters_surprised: bool = False
    """Whether surprise still counts for the monsters. If only this flag is true on a hex,
    [`Evade`][osrlib.crawl.commands.Evade] succeeds automatically. The advantage lasts until the monsters
    miss their round. If both flags are true, neither side has an advantage.
    In battle, read [`party_free_round`][osrlib.crawl.views.EncounterView.party_free_round] instead."""
    in_battle: bool
    """Whether the encounter has become a battle with rounds and declarations."""
    battle_round: int | None = None
    """The current battle round, counting from the first. `None` outside a battle."""
    grid_at_feet: int | None = None
    """While a battle on a hex awaits the grid, the distance in feet at which a group willing to fight
    brings the battle onto the grid. Measure to the nearest living party member. `None` at other times."""
    round_commands: tuple[str, ...] = ()
    """The play command types that cost an encounter round or more under the current rules, in `encounter`
    mode. Check a command's `command_type` here after checking whether the command is legal. Empty in battle.

    On a hex, these orders stop a flight from pursuers. A free readying leaves it going. `engage_battle` stops
    flight by starting a battle directly. `evade` has its own timing and is never listed. A command that ends
    the encounter can cut its round short, and a refusal always costs nothing."""
    pursuit_gap_feet: int | None = None
    """The gap to the nearest pursuer in a dungeon, in feet. `None` outside a dungeon chase.
    Each pursuing group has a `distance_feet` value, so the
    nearest pursuer's distance is this value. Each group's
    [`pursuing`][osrlib.crawl.views.EncounterGroupView.pursuing] says whether it's one of the
    pursuers."""
    flight_days: int | None = None
    """Days the party has fled on the map in this encounter, or `None` before the first day or in a dungeon.

    The count stays set after capture. Check [`pursuing`][osrlib.crawl.views.EncounterGroupView.pursuing] on each
    group to see who still follows. In `encounter` mode, offer [`Evade`][osrlib.crawl.commands.Evade] again when
    [`evade_rejections`][osrlib.crawl.views.EncounterView.evade_rejections] is empty for the chosen drop."""
    declarers: tuple[str, ...] = ()
    """Every member who has to declare this round, in marching order: the ones living and
    able to act. A [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] with any
    other roster, a slept or paralysed member included, is rejected whole with
    `battle.declaration.roster_mismatch`. Empty in a tactical battle, while `tactical` is set."""
    front_rank: tuple[str, ...] = ()
    """The first row of the party's ranks toward the nearest group, in marching order. Empty in a tactical battle,
    while `tactical` is set.

    The nearest group is the group that hasn't fled and has a living member, and that stands closest
    to any living member. When two are equally near, it's the one that comes first in `groups`. The
    ranks toward a group are the living members sorted by their distance to it and cut into rows of
    the party's rank width ([`PlayerView.rank_width`][osrlib.crawl.views.PlayerView.rank_width]), and this
    is the first row, however far away it stands. It's always the first
    entry of `ranks`, or empty when `ranks` is. With `formation_width_limit` off and no chosen columns,
    the row holds every living member at the nearest distance. Outside a battle, every member stands
    on the party line, so it's the party's first rank in marching order.

    In a fight with one group, before any member has moved, it's the members who can attack that
    group in melee once it's within 5'. As soon as members stand at different distances, or the party
    fights more than one group, read each group's
    [`front_rank`][osrlib.crawl.views.EncounterGroupView.front_rank] instead, which says exactly who
    can attack that group in melee this round."""
    immobile: tuple[str, ...] = ()
    """The declarers who can't move this round. In practice they're the entangled members,
    because the other conditions that stop a move stop every declaration as well. A `move`
    declaration of any kind from one of them is rejected with
    `battle.declaration.cannot_move`, and so is an `attack` from one of them that sets
    `move="close"`."""
    reloading: tuple[str, ...] = ()
    """The members who may not fire a `reload` weapon this round, because they fired one
    last round (`combat.attack.reload`). Empty when the ruleset's `weapon_reload` flag is
    off, so you can combine this list with the weapon's qualities and never read the flag."""
    can_hide: tuple[str, ...] = ()
    """The declarers who can declare `hide` this round, in marching order: those whose class has thief skills, as the
    thief's does, who aren't afraid, who aren't deserting while a player character stands, and who don't stand in the
    party's front rank, the first row of the ranks toward any group that hasn't fled and has a living member. Empty
    outside a battle, and in a tactical battle, while `tactical` is set. It comes from the checks the round runs on a
    `hide`.

    It reads the battle as it stands, as each group's `front_rank` does. The session judges a
    `hide` where the members will stand once the round's declared moves are made, so a member in
    this list who would end up in the front rank because of another member's move is refused with
    `battle.declaration.hide_in_front_rank`. A member outside it gets
    `battle.declaration.member_afraid`, `battle.declaration.member_deserting`, `battle.declaration.hide_not_a_thief`,
    `session.command.member_weakened`, or `battle.declaration.hide_in_front_rank`. To learn who
    can hide beside the declarations planned so far, read
    [`BattleRoundPreview.can_hide`][osrlib.crawl.battle.BattleRoundPreview.can_hide]."""
    hiding: tuple[str, ...] = ()
    """The members who are hiding, in marching order: each has declared a `hide` that resolved, and
    the attempt hasn't ended since. Empty outside a battle.

    A member here can declare an `attack` with
    [`BattleDeclaration.back_stab`][osrlib.crawl.commands.BattleDeclaration.back_stab] in any round
    without a place in the front rank, as long as their class has the `back_stab` ability and they
    can act, and `can_back_stab` lists them. The
    back-stab still needs a melee weapon, or bare hands, and a group within 5' of the member, as
    each group's [`member_distance_feet`][osrlib.crawl.views.EncounterGroupView.member_distance_feet]
    shows, or a `close` that brings one within 5'. The list doesn't say
    whether a hide worked: the session rolls the skills in secret, and the attack's
    [`AttackRolledEvent.back_stab`][osrlib.core.events.AttackRolledEvent.back_stab] tells the players
    whether it was a back-stab. A member leaves the list when the attempt ends, which
    `BattleDeclaration.back_stab` describes."""
    can_back_stab: tuple[str, ...] = ()
    """The declarers who can declare an `attack` with
    [`BattleDeclaration.back_stab`][osrlib.crawl.commands.BattleDeclaration.back_stab] this round, in marching order:
    those whose class has the `back_stab` ability, as the thief's does, who aren't afraid, and aren't deserting while a
    player character stands, in the party's free round (see `party_free_round`) or while they're in `hiding`. Empty
    outside a battle, and in a tactical battle, while `tactical` is set.

    The session refuses a back-stab by any other declarer with `battle.declaration.member_afraid`,
    `battle.declaration.member_deserting`, `battle.declaration.back_stab_no_ability`, or
    `battle.declaration.back_stab_target_aware`, and
    never refuses one by a member here with any of those codes. A member who can't act isn't a
    declarer, so they aren't here, even while they're in `hiding`. Like `hiding`, the list holds
    every member who has hidden, whatever the secret hide in shadows roll was, so it never tells the
    players whether a hide worked.

    The list doesn't read the declaration, so the session can still refuse a back-stab by a member
    here for what the declaration says: `battle.declaration.back_stab_not_attack` when the action
    isn't `attack`, `battle.declaration.back_stab_not_melee` for a missile weapon, or a dagger aimed
    at a group more than 5' from the member after their `close`, and the checks every attack takes,
    like `battle.declaration.unknown_group`, `battle.declaration.weapon_not_wielded`,
    `combat.attack.out_of_reach`, and `combat.attack.attacker_blind`. In the free round, a back-stab
    takes the melee checks of any attack, so a member outside the group's front rank gets
    `battle.declaration.not_in_front_rank`. In any other round, a member here is hiding and needs no
    place in the front rank. To
    learn who can back-stab beside the declarations planned so far, read
    [`BattleRoundPreview.can_back_stab`][osrlib.crawl.battle.BattleRoundPreview.can_back_stab]."""
    ranks: tuple[tuple[str, ...], ...] = ()
    """Every row of the party's ranks toward the nearest group, nearest first, each row in marching
    order. The first row is `front_rank`, and the two come from the same code, so they always agree. Empty in a
    tactical battle, while `tactical` is set.

    The nearest group is the one `front_rank` measures toward. The rows are the living members sorted
    by their distance to that group, and cut into rows of at most
    [`PlayerView.rank_width`][osrlib.crawl.views.PlayerView.rank_width] members. A row never mixes
    distances, so a member who closed in alone, or fell back alone, has a row of their own even when it
    isn't full. Among members at the same distance, the member who got there in an earlier round
    stands in the earlier row, and marching order settles a tie. Every member stands on the line
    before anyone moves, so the rows are then the marching-order ranks. With
    `formation_width_limit` off and no chosen columns, each row contains every member at its distance.

    The rows include every living member. A dead member has no row, and the next member takes the place.
    A member turned to stone, asleep, or paralysed isn't dead, so they keep their row, as they keep
    their place in `front_rank`. A member who withdrew or retreated alone stands in a row by their
    distance, farther back. An invisible member and a hiding member have rows like everyone else,
    because the party knows where its own members stand. Outside a battle, every member stands on the
    party line, so the rows are the marching-order ranks, and with no group at all they're the
    marching-order ranks too.

    The rows measure toward the nearest group only. The rows toward another group can differ, because
    each member's distance to it differs. Read that group's
    [`front_rank`][osrlib.crawl.views.EncounterGroupView.front_rank] to learn who is in melee with it,
    and its [`member_distance_feet`][osrlib.crawl.views.EncounterGroupView.member_distance_feet] for
    each member's distance to it.

    During a round, each movement event, such as
    [`MemberMovedEvent`][osrlib.crawl.events.MemberMovedEvent], includes the same field as the move
    leaves it. A view built by osrlib 2.15.0 or earlier validates with it empty."""
    advance_feet: dict[str, int] = {}
    """How far each living member stands forward of the party line, in feet, keyed by member id. Empty outside a battle,
    and in a tactical battle, while `tactical` is set.

    The party line is where the party stood when the encounter opened. Each group's `distance_feet`
    is measured from it. Every member starts a battle on the line, at zero. A member who closes on a
    group moves forward, and a member who falls back alone moves back, below zero once they're behind
    the line. When every member the monsters can see is behind the line, the line moves back to the
    foremost of them. This field and each group's `distance_feet` then show the moved values, and no
    distance between a member and a group changes. A
    [`PartyLineMovedEvent`][osrlib.crawl.events.PartyLineMovedEvent] reports that move during the
    round. Use it to draw where each member stands. Each group's
    [`member_distance_feet`][osrlib.crawl.views.EncounterGroupView.member_distance_feet] gives the
    distance it leaves between the member and that group."""
    formation_width: int | None = None
    """How many enemies can fight side by side, or `None` for no cap when
    [`formation_width_limit`][osrlib.core.ruleset.Ruleset.formation_width_limit] is off.

    On a wilderness hex, this is four more than [`PlayerView.rank_width`][osrlib.crawl.views.PlayerView.rank_width].
    The party can strike each group's first living monsters up to this width and any other enemy
    with a place to strike the party. Enemies able to attack
    share places to strike in encounter order. A shorter row offers fewer places, four more than the
    number of members in [`EncounterGroupView.front_rank`][osrlib.crawl.views.EncounterGroupView.front_rank].

    In a dungeon, the width is the side of the largest square of open cells that includes the party's cell, times
    10', divided by 5' for each combatant
    ([`FIGHTER_FRONTAGE_FEET`][osrlib.crawl.battle.FIGHTER_FRONTAGE_FEET]). The square holds only
    cells of the space the party stands in, so a wall, a door, or the edge of a room where it meets a corridor
    bounds it. An open edge between two areas bounds nothing, so a cell keyed apart inside a room leaves the room as
    wide as before. A one-cell
    corridor gives 2, and so does a crossroads of one-cell corridors. A room gives twice its shorter
    side in cells: a 4 by 4 room gives 8, and a 2 by 8 room gives 4. The width comes from the party's
    cell, so it's set in an encounter before a battle starts, and it stays the same for the whole
    fight. The ranks toward each group are rows no wider than this, so
    a group's [`front_rank`][osrlib.crawl.views.EncounterGroupView.front_rank] never holds more members
    than this. A party that chose its [`Party.columns`][osrlib.crawl.party.Party.columns] stands in
    narrower rows, as [`PlayerView.rank_width`][osrlib.crawl.views.PlayerView.rank_width] states. Compare
    a group's front rank with `rank_width` to show how many places are left in it.

    In a dungeon each group's front rank of monsters is its first living
    monsters, as many as this, and only they make melee attacks on the party. The party's `columns`
    doesn't change it, so a party standing two abreast in a room six wide can be attacked by six
    monsters at once."""
    party_free_round: bool = False
    """True in the round the party gets free after it surprised the monsters, while the monsters can't
    act. False in every other round, and outside a battle.

    It's the round in which any thief's back-stab is legal: an `attack` that sets
    [`BattleDeclaration.back_stab`][osrlib.crawl.commands.BattleDeclaration.back_stab]. In other
    rounds, only the members in `hiding` can back-stab. `can_back_stab` lists the members who can
    back-stab in this round, in either case. It's true while
    [`BattleState.monsters_hold_rounds`][osrlib.crawl.battle.BattleState.monsters_hold_rounds] is above
    zero, and in a tactical battle also while the open round is the one the monsters are held in, as
    [`TacticalRound.monsters_held`][osrlib.crawl.tactical.TacticalRound.monsters_held] says."""
    evade_rejections: dict[str, tuple[Rejection, ...]] = {}
    """Why the session would refuse an [`Evade`][osrlib.crawl.commands.Evade] now, for each value of
    [`Evade.drop`][osrlib.crawl.commands.Evade.drop], keyed by that value: `"none"`, `"treasure"`, and `"food"`.

    Read it to disable a choice on your flee menu that the session would refuse, and to show the reason. Each value is a
    tuple of [`Rejection`][osrlib.core.validation.Rejection] models with the `code` and `params` that an `Evade` with
    that `drop` gets. An empty tuple means that the session accepts it. An accepted `Evade` can still end in a pursuit
    or a battle, because the outcome depends on the monsters, and the view makes no prediction of it.

    The codes you'll meet are these:

    - `encounter.evade.surprised` when only the party was surprised on a hex outside forest or jungle
      and faces hostile or attacking monsters that can follow.
    - `encounter.evade.caught` when the party was caught or stopped during a wilderness chase and
      still faces a threat. Check again after a parley.
    - `encounter.evade.already_evading` for every drop during a dungeon chase.
      Each round of a pursuit comes from a [`Wait`][osrlib.crawl.commands.Wait] or a
      [`DropItems`][osrlib.crawl.commands.DropItems] instead.
    - `encounter.evade.nobody_able_to_act`, for every value, when no living member can act, because each one is
      paralysed, petrified, asleep, or confused. The OSE SRD's Confusion page says its subjects "become unable to
      control their actions", so a confused member can't choose to run, and the members who can act carry the confused
      ones as they carry the sleepers.
    - `encounter.evade.cannot_move`, for every value, with the `reason` param `"entangled"`, when a member who
      stands is caught in a *web*. The `character` param names the first such member in marching order.
    - `encounter.evade.cannot_move`, with the `reason` param `"overloaded"`, when a member who stands would still
      carry more than the maximum load after the drop. The `character` param names the first such member in marching
      order, so you can say whose pack to lighten. The `"treasure"` drop scatters every coin before the party runs,
      so an overloaded party can get the rejection for `"none"` and `"food"` and none for `"treasure"`.
    - `encounter.evade.nothing_to_drop`, with the `drop` param `"treasure"`, when no living member has a coin in
      their purse.
    - `encounter.evade.nothing_to_drop`, with the `drop` param `"food"`, when no living member carries a
      `rations_standard` or a `rations_iron`.

    A companion the referee controls keeps their goods when the party drops its own, so neither drop counts or
    scatters what they carry, and neither lightens their load.

    A petrified member doesn't run, so the party brings the statue along as it brings a dead member's body: a statue
    caught in a *web* or carrying too much doesn't cause either `encounter.evade.cannot_move` rejection. A dead
    member's coins and rations don't count. A member who is alive but can't act, such as one who is asleep or
    paralysed, counts, as long as another member can act.

    If a member carries too much to run, check the `"treasure"` entry before disabling evasion. Scattering
    coins can clear an overload, even on a hex where bait can't distract pursuers.

    The map has an entry for every value while the session is in the `encounter` mode. In a battle, the map is empty,
    because the session refuses every `Evade` there with `session.command.wrong_mode`. An `EncounterView` that osrlib
    2.10.0 built, such as one in a stored feed entry, has no `evade_rejections`, and it validates with the map empty."""
    turn_undead_rejections: dict[str, tuple[Rejection, ...]] = {}
    """Why the session would refuse a turning by each member now, keyed by member id, in marching order.

    Read it to offer a Turn choice only to the members who can turn, and to show the reason to the others. Each value is
    a tuple of [`Rejection`][osrlib.core.validation.Rejection] models with the `code` and `params` that the turning
    gets. An empty tuple means that the session accepts it. The entries are for the way a turning is sent in the
    current mode:

    - In the `encounter` mode, a [`TurnUndead`][osrlib.crawl.commands.TurnUndead] command. Every member has an entry,
      the dead included.
    - In a battle, a `turn_undead` [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration]. Each member in
      `declarers` has an entry, and nobody else, because a round that has a declaration from any other member is
      refused with `battle.declaration.roster_mismatch`. Each value is what the round lists for that declaration, and
      every rejection has the member's id as its `character` param.

    The codes you'll meet are these:

    - `encounter.turning.mid_pursuit`, for every member, during a dungeon chase, as `pursuit_gap_feet` shows.
    - `magic.turning.not_a_turner`, whose `class` param is the member's class id, for a living member whose class
      can't turn undead, whether or not they can act.
    - `session.command.member_incapacitated`, in the `encounter` mode, for a member who is dead and for a member of a
      class that turns undead who is paralysed, petrified, or asleep.
    - `session.command.member_confused`, in the `encounter` mode, for a member of a class that turns undead who is
      confused.
    - `magic.turning.caster_incapacitated`, whose `condition` param is `"weakened"`, for a member of a class that
      turns undead who can act but is weakened, as *raise dead* leaves a character.
    - `battle.declaration.no_target`, in a battle, when no living monster is left in a group that hasn't fled.

    The checks behind the map read the member and the state of the encounter, never the monsters. A turning reaches
    every living monster in a group that hasn't fled, undead or not, and the roll then affects only the undead, so the
    session accepts a turning in front of goblins, and it turns nothing. The map is the same in front of skeletons as
    in front of goblins, so it never reveals which monsters are undead. To decide whether to offer the choice at all,
    read each group's [`categories`][osrlib.crawl.views.EncounterGroupView.categories] for `"undead"`.

    The map is empty in every other mode, such as once play has ended. Outside an encounter, the player view has no
    `EncounterView`, and the session refuses a `TurnUndead` with `session.command.wrong_mode`. An `EncounterView` that
    osrlib 2.15.0 built, such as one in a stored feed entry, has no `turn_undead_rejections`, and it validates with the
    map empty."""
    ready_items: dict[str, tuple[ReadyItemOption, ...]] = {}
    """The weapons and shields each member could ready from their pack now, keyed by member id, in marching order.

    Read it to offer a Ready choice in a fight, where [`EquipItem`][osrlib.crawl.commands.EquipItem] isn't legal. Each
    value is a tuple of [`ReadyItemOption`][osrlib.crawl.views.ReadyItemOption] models, one for each weapon, piece of
    gear with a combat use, and shield in the member's pack, in pack order, each id once. Each option's `rejections`
    is what the session would give the readying now, empty when it accepts it, and its `puts_away` names the items the
    readying would put back in the pack first. Every answer comes from the check the session runs, so the map and the
    session can't disagree. A member with nothing to ready has an empty tuple. The entries are for the way a readying
    is sent now, which `readying_takes_action` chooses:

    - In the `encounter` mode, a [`ReadyItem`][osrlib.crawl.commands.ReadyItem] command, which is legal there
      whether or not a pursuit is running. Every member has an entry, the dead included.
    - In a battle while `readying_takes_action` is `True`, a `ready_item`
      [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration]. Each member in `declarers` has an entry, and
      nobody else, because a round that has a declaration from any other member is refused with
      `battle.declaration.roster_mismatch`. Each value is what the round lists for that declaration, and every
      rejection has the member's id as its `character` param.
    - In a battle while `readying_takes_action` is `False`, a `ReadyItem` command sent between rounds. Each member in
      `declarers` has an entry, and nobody else. Each value is what the declaration would get, except for a confused
      member, whose command is refused with `session.command.member_confused`.
    - In a tactical battle while `readying_takes_action` is `False`, a `ReadyItem` command. Each member in
      [`TacticalView.acting`][osrlib.crawl.views.TacticalView.acting] has an entry, and nobody else, because the
      session refuses the command from any other member with a `tactical.round`, `tactical.actor`, or `tactical.turn`
      code.

    The codes you'll meet are these:

    - `session.command.member_incapacitated`, `session.command.member_confused`, `session.command.member_afraid`,
      and `session.command.member_deserting`, in the `encounter` mode, for a member who can't be told to act.
      A deserter gets the last code only while a player character stands.
    - `session.command.member_confused`, in an abstract battle while `readying_takes_action` is `False`, for a confused
      member.
    - `battle.declaration.member_afraid`, in a battle, for a member who is afraid and fleeing.
    - `battle.declaration.member_deserting`, in a battle, for a retainer who is deserting while a player
      character stands.
    - `items.equip.not_equippable` and `items.ready.not_weapon_or_shield`, never for an item listed here, which is
      always a weapon, gear with a combat use, or a shield.
    - `items.equip.shield_forbidden`, `items.equip.weapon_not_allowed`, and `items.equip.weapon_forbidden`, for an
      item the member's class may not use. An unidentified magic weapon, staff, or shield gets the answer for the
      mundane item underneath, so the answer reveals nothing the view masks.
    - `items.curse.stuck`, for a readying that has to put away an item whose curse has been revealed.

    The map is empty in every other mode, such as once play has ended. In a tactical battle while
    `readying_takes_action` is `True` it's empty too, because a readying there is a
    [`TacticalAction`][osrlib.crawl.commands.TacticalAction], and
    [`TacticalTurnPreview.magic`][osrlib.crawl.tactical.TacticalTurnPreview.magic] lists one `"ready_item"` option
    for each item, with the same `puts_away`. That preview lists the options under either setting, because the action
    stays legal. An `EncounterView` that osrlib 2.30.0 built, such as one in a stored feed entry, has no
    `ready_items`, and it validates with the map empty."""
    readying_takes_action: bool = True
    """Whether readying a weapon or a shield takes the member's action for the round, as the session's
    [`Ruleset.readying_takes_action`][osrlib.core.ruleset.Ruleset.readying_takes_action] sets it. It's a table rule,
    so the players see it.

    Read it to choose how to send a readying. When it's `True`, send a [`ReadyItem`][osrlib.crawl.commands.ReadyItem]
    in an encounter, a `ready_item` [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration] in an abstract
    battle, and a `ready_item` [`TacticalAction`][osrlib.crawl.commands.TacticalAction] in a tactical battle. When
    it's `False`, readying is free: send a `ReadyItem` in an encounter, an abstract battle, or a tactical battle, and
    it takes no time. `ready_items` lists the choices for the form you send. An `EncounterView` that osrlib 2.31.0
    built has no `readying_takes_action`, and it validates with the field `True`, the rule that version played."""
    engage_rejections: tuple[Rejection, ...] = ()
    """Why the session would refuse an [`EngageBattle`][osrlib.crawl.commands.EngageBattle] now, from the check the
    command makes. An empty tuple means that the session accepts it.

    The one code you'll meet is `encounter.engage.nobody_able_to_act`, in the `encounter` mode, when no living member
    can choose what the party does, because each one is paralysed, petrified, asleep, or confused, and at least one
    isn't turned to stone. Such a party can only [`Wait`][osrlib.crawl.commands.Wait], and the monsters act on their
    reaction to it each round. The tuple is
    empty in a battle, where the session refuses an `EngageBattle` with `session.command.wrong_mode`, and an
    `EncounterView` that osrlib 2.18.0 built validates with it empty."""
    evade_returns_to: Position | None = None
    """The cell the party goes back to when it gets away from this encounter without naming a door, or `None` when it
    will stay on the same cell. On a hex it's always `None`. Read the new position from
    [`PlayerView.travel`][osrlib.crawl.views.PlayerView.travel] after each day of flight.

    In a dungeon the party can evade with [`Evade`][osrlib.crawl.commands.Evade], retreat or escape from the
    chase that follows either. When a step from outside a keyed area opened the encounter, the party goes back to the
    cell it stepped in from. It stays where it is after a wandering or a spawned encounter, when it came into the area
    another way, such as by a stair, and when it opened the encounter with an
    [`Approach`][osrlib.crawl.commands.Approach]. Show the cell before the players choose to run.

    The field reads only what the party knows: where it came from, and that it's still in the area and next to that
    cell. It doesn't say whether the way back is still open, whether a trap springs as the party leaves, or whether the
    adventure has already settled the area's encounter, and any of those can keep the party where it is.

    The field is about a flight that names no door. A party that runs through a door, with
    [`Evade.through`][osrlib.crawl.commands.Evade.through], or that leaves a tactical battle by an exit of the map, goes
    to the cell beyond that door or exit instead, whatever this field says. It's `None` once such a flight is under way.
    An `EncounterView` that osrlib 2.36.0 or earlier built validates with `None`."""
    tactical: TacticalView | None = None
    """Player-filtered tactical grid state while the session is in `tactical` mode, or `None` in every other mode
    (including abstract battles).

    While populated, abstract-battle fields (`declarers`, `front_rank`, `ranks`, `can_hide`, `can_back_stab`,
    `advance_feet`, and each group's `member_distance_feet` and `front_rank`) remain empty, and each group's
    [`distance_feet`][osrlib.crawl.views.EncounterGroupView.distance_feet] reports grid distance to its listed
    non-invisible monsters (`None` when none are on the field), or how far off a group on a hex still is.

    On a hex, an abstract battle can move to the grid between two rounds. Every rate, range, and distance in the view
    then changes to its grid value, so read the view again."""


class TacticalCombatantView(_Model):
    """One living combatant's position, facing, and turn status on the battlefield.

    Listed in [`TacticalView.combatants`][osrlib.crawl.views.TacticalView.combatants] for every living party member on
    the grid and every living monster on the grid that is not invisible (whether lit or unlit). Look up character names
    and hit points on [`PlayerView.party`][osrlib.crawl.views.PlayerView.party] (monster hit points are never
    exposed). Frozen.

    Examples:
        ```python
        from osrlib.crawl.views import TacticalCombatantView

        goblin = TacticalCombatantView(
            id="monster-0001", group_id="group-0001", square=(8, 2), facing="west", side="monsters", able=True
        )
        print(goblin.square, goblin.facing, goblin.turn_over)
        # (8, 2) west False
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: str
    """Session ID of the party member or monster."""
    group_id: str | None = None
    """Encounter group ID for a monster, or `None` for a party member."""
    square: tuple[int, int]
    """Current `(x, y)` square on the battlefield."""
    facing: str
    """Current orientation as a lowercase [`Facing`][osrlib.core.tactical.Facing] value (such as `"east"`)."""
    side: Literal["party", "monsters"]
    """`"party"` for a party member or `"monsters"` for a monster or NPC adventurer."""
    able: bool
    """`True` when able to fight, or `False` when asleep, paralyzed, or petrified."""
    turn_over: bool = False
    """`True` once the combatant's turn in the active round has ended (`False` between rounds)."""


class TacticalDoorView(_Model):
    """Visible dungeon door touching one or more squares in [`TacticalView.seen`][osrlib.crawl.views.TacticalView.seen].

    Listed on [`TacticalView.doors`][osrlib.crawl.views.TacticalView.doors]. Because each 10-foot cell edge spans two
    5-foot squares, a door touches up to two squares per seen side. Each `(square, side)` pair supplies the
    [`TacticalAction.door_side`][osrlib.crawl.commands.TacticalAction.door_side] value for a member standing on that
    square. Frozen.

    Examples:
        ```python
        from osrlib.crawl.views import TacticalDoorView

        # A closed door along the north side of the cell whose northwest square is (2, 2).
        door = TacticalDoorView(squares=((2, 2), (3, 2)), sides=("north", "north"), open=False)
        print({square: side.value for square, side in zip(door.squares, door.sides, strict=True)})
        # {(2, 2): 'north', (3, 2): 'north'}
        ```
    """

    model_config = ConfigDict(frozen=True)

    squares: tuple[tuple[int, int], ...]
    """Seen `(x, y)` squares touching the door, sorted by `(y, x)`."""
    sides: tuple[Direction, ...]
    """Cardinal [`Direction`][osrlib.crawl.dungeon.Direction] of the door relative to each corresponding entry in
    `squares`."""
    open: bool
    """`True` when the door is currently open."""


class TacticalEffectView(_Model):
    """Visible cell hazard (*web* or burning-oil pool) on the tactical battlefield.

    Listed in [`TacticalView.effects`][osrlib.crawl.views.TacticalView.effects]. Frozen.

    Examples:
        ```python
        from osrlib.crawl.views import TacticalEffectView

        web = TacticalEffectView(effect_id="effect-0007", kind="web", squares=((4, 2), (5, 2), (4, 3), (5, 3)))
        print(web.kind, len(web.squares))
        # web 4
        ```
    """

    model_config = ConfigDict(frozen=True)

    effect_id: str
    """Session effect ID matching effect events."""
    kind: str
    """Hazard kind: `"web"` or `"burning_oil_pool"`."""
    squares: tuple[tuple[int, int], ...]
    """Seen `(x, y)` squares covered by the hazard, sorted by `(y, x)`."""


class TacticalBodyView(_Model):
    """Fallen monster or NPC corpse in [`TacticalView.bodies`][osrlib.crawl.views.TacticalView.bodies].

    Use `square` to locate the body, even in darkness. A creature that dies on the field lies where it fell.
    On a hex, one that died before entry can lie at its group's starting square or at the monsters' anchor.
    Corpses block neither movement nor sight. Use
    [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction] to burn a fallen troll with a torch,
    a thrown oil flask, or a *fire ball*, or target it with a damaging spell such as *magic missile*. Frozen.

    Examples:
        ```python
        from osrlib.crawl.views import TacticalBodyView

        body = TacticalBodyView(id="monster-0003", group_id="group-0001", square=(4, 2))
        print(body.square)
        # (4, 2)
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: str
    """Session ID of the fallen monster or NPC adventurer."""
    group_id: str
    """Encounter group ID of the fallen creature."""
    square: tuple[int, int]
    """Battlefield `(x, y)` square where the corpse lies."""


class TacticalNpcCastView(_Model):
    """Pending NPC spell declaration in [`TacticalView.npc_casting`][osrlib.crawl.views.TacticalView.npc_casting].

    Included for each visible NPC caster whose [`SpellDeclaredEvent`][osrlib.crawl.events.SpellDeclaredEvent] was
    visible to the party when the round opened, allowing a client restoring mid-round to display active enemy casts.
    Frozen.

    Examples:
        ```python
        from osrlib.crawl.views import TacticalNpcCastView

        cast = TacticalNpcCastView(id="monster-0002", group_id="group-0001", spell_id="sleep")
        print(cast.id, cast.spell_id)
        # monster-0002 sleep
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: str
    """Session ID of the casting NPC adventurer."""
    group_id: str
    """Encounter group ID of the NPC."""
    spell_id: str
    """Declared spell catalog ID matching the round's `SpellDeclaredEvent`."""


class TacticalView(_Model):
    """Player-filtered snapshot of an active tactical battle.

    Exposed on [`EncounterView.tactical`][osrlib.crawl.views.EncounterView.tactical] while the session is in `tactical`
    mode. Render map geometry from `seen` (or `width`, `height`, and `origin` on custom and open battlefields), place
    `combatants` and `bodies` on their squares, and query
    [`preview_tactical_declaration`][osrlib.crawl.tactical.preview_tactical_declaration] between rounds and
    [`preview_tactical_turn`][osrlib.crawl.tactical.preview_tactical_turn] for members in `acting` to populate legal
    commands.

    On a map-derived battlefield, `width`, `height`, and `origin` are `None` so unseen map bounds stay hidden (size your
    viewport from `seen`). `seen` includes explored or lit dungeon cells, the squares of all listed `combatants` and
    `bodies` (every non-invisible monster and every corpse on the field is listed, lit or not), and squares along each
    open [`sight_line`][osrlib.core.tactical.sight_line] from a living, non-blind member to a listed monster or corpse
    (sight-line squares are transient and leave `seen` when the line closes). `walls`, `blocked`, `exits`, `doors`, and
    `effects` include features touching `seen`, and `walls` also includes edges of seen, unblocked squares where floor
    ends against solid rock or the battlefield boundary. Render a wall where an edge is in `walls` (and not `exits`), an
    exit where it is in `exits`, and darkness where the adjacent square lies outside `seen`. Squares use level
    coordinates (`2x2` per 10-foot cell). On a custom battlefield from
    [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield], and on the open field of a wilderness hex, `width`,
    `height`, and `origin` define the full rectangle and `seen` is `None`.

    Groups with [`EncounterGroupView.approaching`][osrlib.crawl.views.EncounterGroupView.approaching] true aren't on the
    field, so nothing here lists them. Frozen.

    Examples:
        ```python
        from osrlib.crawl.views import TacticalCombatantView, TacticalView

        hero = TacticalCombatantView(id="character-0001", square=(0, 0), facing="east", side="party", able=True)
        view = TacticalView(width=4, height=1, combatants=(hero,))
        print(view.round_open, view.combatants[0].square)
        # False (0, 0)
        ```
    """

    model_config = ConfigDict(frozen=True)

    width: int | None = None
    """East-west width in 5-foot squares on a custom [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield] map or on
    the [`open_field`][osrlib.crawl.tactical.open_field] of a wilderness hex, which is 37, or `None` on a map-derived
    battlefield."""
    height: int | None = None
    """North-south height in 5-foot squares on a custom `SetBattlefield` map or on the open field of a hex, which is 25,
    or `None` on a map-derived battlefield."""
    origin: tuple[int, int] | None = None
    """Northwest square [`Battlefield.origin`][osrlib.core.tactical.Battlefield.origin] on a custom `SetBattlefield`
    map or on the open field of a hex, or `None` on a map-derived battlefield."""
    seen: tuple[tuple[int, int], ...] | None = None
    """Visible `(x, y)` squares sorted by `(y, x)` on a map-derived battlefield, or `None` when the entire
    battlefield is visible, as on a custom map and on the open field of a hex.

    Combines explored or lit dungeon cells, the squares of `combatants` and `bodies`, and squares along open sight lines
    ([`has_line_of_sight`][osrlib.core.tactical.has_line_of_sight]) from living, non-blind party members to listed
    monsters or corpses (transient sight-line squares are not persisted to map memory)."""
    blocked: tuple[tuple[int, int], ...] = ()
    """Impassable squares within `seen`."""
    walls: tuple[str, ...] = ()
    """Wall edge keys touching `seen` from [`edge_key`][osrlib.core.tactical.edge_key], sorted by `(y, x)` with
    `"north"` before `"west"`.

    On map-derived battlefields, also includes edges of seen, unblocked squares where open floor ends against unseen
    blocked rock or the battlefield boundary (excluding edges in `exits`).
    [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] rejects steps across edges listed in `walls` (unless also in
    `exits`) with `problem="wall"`. Check `exits` before `walls` when rendering, because interior exits appear in both
    tuples."""
    exits: tuple[str, ...] = ()
    """Exit edge keys touching `seen` from [`edge_key`][osrlib.core.tactical.edge_key], crossable via
    [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant]."""
    combatants: tuple[TacticalCombatantView, ...] = ()
    """Living party members on the grid in marching order, followed by non-invisible living monsters in encounter order
    (unaffected by lighting, infravision, or line of sight)."""
    waiting: tuple[str, ...] = ()
    """Party member IDs queued off-grid in entry order."""
    monster_entry: tuple[int, int] | None = None
    """The first square `(x, y)` a living group approaching a battle on a hex will try, or `None` when
    no such group is coming. Occupied squares can force a different placement. On the open field, it's on
    the east edge. On a supplied field, the anchor stays hidden while any living monster outside the
    approaching groups is unaccounted for, since it could reveal the position of an invisible monster."""
    left: tuple[str, ...] = ()
    """Party member IDs that exited the battlefield, in departure order."""
    round_open: bool = False
    """`True` while a round is active; when `False`, submit
    [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound] to open the next round."""
    acting: tuple[str, ...] = ()
    """Party member IDs eligible to act right now in round order (`()` between rounds or during monster turns).

    A confused member who didn't make the round's saving throw is left out, because the session takes their turn. A
    command that names them gets `session.command.member_confused`. `session_played` lists such members."""
    session_played: tuple[str, ...] = ()
    """The ids of the party members whose turns the session plays this round, in marching order (`()` between rounds).

    They're the confused members on the field who didn't make the round's saving throw: whatever they declared is
    void, and the *confusion* spell's behaviour table decides what they do. A member stays listed after the session has
    taken their turn, until the round ends or they can no longer act. Show it to explain why a member has no turn."""
    movement_left: dict[str, int] = {}
    """Remaining movement points this round keyed by party member ID (or full round budget between rounds; cardinal
    steps cost `2`, diagonal steps cost `3`). A companion the referee controls has no entry, because the players
    don't move them."""
    phase: str | None = None
    """Active party phase (`"movement"`, `"missiles"`, `"spells"`, or `"melee"`) under side initiative with
    [`Ruleset.tactical_side_turns`][osrlib.core.ruleset.Ruleset.tactical_side_turns] `== "phases"`, or `None` between
    rounds and under other turn modes."""
    casting: tuple[str, ...] = ()
    """Unfinished, undisrupted party member IDs that declared a spell or scroll read in
    [`TacticalDeclaration`][osrlib.crawl.commands.TacticalDeclaration] this round (`()` between rounds)."""
    npc_casting: tuple[TacticalNpcCastView, ...] = ()
    """Unfinished, undisrupted visible NPC casters whose declaration was revealed at round start (`()` between
    rounds)."""
    disrupted: tuple[str, ...] = ()
    """Party member and visible NPC IDs whose declared spell was disrupted by a hit or failed save this round, in
    disruption order (`()` between rounds)."""
    declarations: dict[str, TacticalDeclaration] = {}
    """Active round's [`TacticalDeclaration`][osrlib.crawl.commands.TacticalDeclaration] entries keyed by member ID
    (`{}` between rounds)."""
    delayed: tuple[str, ...] = ()
    """Party member IDs that already used `EndTacticalTurn(delay=True)` this round (`()` between rounds)."""
    round: int = 0
    """1-based number of the active or most recently completed round (`0` before round 1; surprise rounds count as
    round `1`)."""
    order: tuple[str, ...] = ()
    """Visible initiative order under `Ruleset.individual_initiative` (omitting invisible monsters; `()` under side
    initiative and between rounds)."""
    side_acting: Literal["party", "monsters"] | None = None
    """Active side under side initiative, or `None` under individual initiative and between rounds."""
    doors: tuple[TacticalDoorView, ...] = ()
    """Known doors touching `seen`, sorted by first square `(y, x)` (undiscovered secret doors appear only as `walls`;
    `()` on custom battlefields)."""
    effects: tuple[TacticalEffectView, ...] = ()
    """Visible *web* and burning-oil hazards touching `seen` in creation order (`()` on custom battlefields)."""
    bodies: tuple[TacticalBodyView, ...] = ()
    """Fallen monsters and NPC adventurers on the field, in position order, even in darkness.

    The list excludes party members and groups that have escaped. On a map derived from a dungeon,
    [`seen`][osrlib.crawl.views.TacticalView.seen] includes each body's square. On an open or supplied field,
    the party sees the whole map and `seen` is `None`.

    When a battle on a hex moves to the grid, read this list for monsters that fell before the switch.
    The session places the dead of groups within 120 feet without a placement event. An approaching group's
    dead appear at the monsters' anchor when the first survivor enters. If the last survivor dies at 120 feet,
    the bodies appear there at the next declaration."""


class ObjectiveView(_Model):
    """One revealed objective as the players know it: what it's called, and whether it's done.

    You get these from [`QuestView.objectives`][osrlib.crawl.views.QuestView.objectives]. An
    objective the players haven't been told about is absent from the list, not listed as
    unknown, so `state` has only the two values a revealed objective can have. The adventure
    defines the objective in an [`ObjectiveSpec`][osrlib.crawl.quests.ObjectiveSpec], and the
    session tracks it in an [`ObjectiveState`][osrlib.crawl.states.ObjectiveState]. A remote
    client has neither.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    """The objective's id, unique within its quest."""
    name: str
    """The objective's display name: its `name` in the adventure, or its id when the adventure
    gives it no name. It's never empty."""
    state: str
    """`"incomplete"` or `"complete"`."""


class QuestView(_Model):
    """One active or failed quest as the players know it: the task, who gave it, and where it stands.

    You get these from [`PlayerView.quests`][osrlib.crawl.views.PlayerView.quests]. The rules
    that start a quest, complete it, fail it, and reward it never appear, because they're hidden from
    the players the same way a trigger's rules are. When you have the session, read the quest's
    definition from [`QuestSpec`][osrlib.crawl.quests.QuestSpec] and its state from
    [`QuestState`][osrlib.crawl.states.QuestState].
    """

    model_config = ConfigDict(frozen=True)

    id: str
    """The quest's id in the adventure."""
    name: str
    """The quest's display name."""
    narrative: str
    """The adventure's text for offering the quest, its narrative's `offer`, or the empty
    string when it has none. The view includes the text because a remote client has no
    adventure document to look it up in."""
    speaker: str
    """Who speaks the offer, like `"Sister Halda"`, or the empty string when the adventure gives
    no speaker."""
    objectives: tuple[ObjectiveView, ...]
    """The revealed objectives, in the order the quest lists them. A failed quest's objectives stay as they were
    when it failed."""
    status: Literal["active", "failed"] = "active"
    """`"active"`, or `"failed"` once the quest can no longer be completed. Show a failed quest as failed, or skip
    it if you list only what the party can still do. A completed quest isn't in the list, so it has no status here. A
    `QuestView` that osrlib 2.35.0 or earlier built has no `status`, and it validates as `"active"`, because that
    engine listed only active quests."""


class SuppliesView(_Model):
    """How long the party's light and food will last, and who has no water, counted from what the living members carry.

    You get this from [`PlayerView.supplies`][osrlib.crawl.views.PlayerView.supplies]. osrlib computes each number
    by the rules the session applies, so you can show "light left", "food left", and who goes without water,
    without knowing the burn time of a torch or how the party eats and drinks. Every time is in rounds, as
    [`MemberEffectView.remaining_rounds`][osrlib.crawl.views.MemberEffectView.remaining_rounds] is, and a turn is
    [`ROUNDS_PER_TURN`][osrlib.core.clock.ROUNDS_PER_TURN] rounds.

    Only the items that living members carry count, because a dead member's torch or ration is of use only after a
    living member takes it with [`TakeItems`][osrlib.crawl.commands.TakeItems], which
    [`PlayerView.take_items_rejections`][osrlib.crawl.views.PlayerView.take_items_rejections] says the session would
    accept. Items in a dropped pile don't count either. The food and water fields also leave out a petrified member,
    whose rations and waterskin are stone, because the session neither feeds nor waters a statue nor shares out its
    pack. The living members who aren't petrified eat and drink from what they carry together. In town the summary
    reports the same numbers as in a dungeon, and you decide from
    [`PlayerView.location`][osrlib.crawl.views.PlayerView.location] whether to show them. When every member is dead,
    every count is 0, every flag is false, and `food_short_first_ids` and `water_short_ids` are empty.

    The counts cover only what the players can see. A companion the referee controls, listed in
    [`PlayerView.companions`][osrlib.crawl.views.PlayerView.companions], carries a pack the players don't see, so
    nothing in it counts toward any field here: no torch, flask, lantern, ration, or waterskin of theirs, and their
    pack makes `light_reserve_usable` true for nobody. The session still feeds the party from one store, the
    companion's rations and water included, and the companion eats and drinks from it. So such a companion counts as
    a member who eats in `food_days` and can be named in `food_short_first_ids` and `water_short_ids`, and the party
    can last longer than these numbers say. A light burning in their hand is in sight, and it counts in
    `light_burning_rounds` and `light_permanent`.
    """

    model_config = ConfigDict(frozen=True)

    light_burning_rounds: int
    """The rounds left on the timed light that will burn longest, among the lights burning now, and 0 when no
    timed light burns.

    Lights burn at the same time, so this is the longest time left, not a sum: two torches burning at once, with 40
    and 300 rounds left, give 300. It counts every light effect on a living member, which is a lit torch or lantern,
    the *light* spell, and any effect whose kind is in
    [`LIGHT_EFFECT_KINDS`][osrlib.crawl.session.LIGHT_EFFECT_KINDS]. Each light's own time left is its entry's
    `remaining_rounds` in [`PlayerView.effects`][osrlib.crawl.views.PlayerView.effects]. A light from a potion has
    no `remaining_rounds` there, because the referee keeps a potion's duration secret, so it doesn't count here or
    in `light_permanent`.

    A *darkness* effect puts the party's light out while it lasts without ending the lights, so it doesn't change
    this number. To learn whether the party has light right now, read
    [`PlayerView.party_light`][osrlib.crawl.views.PlayerView.party_light]."""
    light_permanent: bool
    """Whether a light with no duration is burning on a living member, such as *continual light* or a sword that
    sheds light. Such a light adds nothing to `light_burning_rounds`, and while it burns the party doesn't run out
    of light."""
    light_reserve_rounds: int
    """How many rounds of light the party carries and hasn't lit yet.

    It's the living members' unlit torches times the rounds one torch burns, plus their oil flasks times the
    rounds one flask burns in a lantern. A lit torch is used up when it's lit, so `torches` counts only unlit ones
    and nothing is counted twice. Oil counts only when a living member carries a lantern, and then every living
    member's flasks count, because members can pass items to each other. So the reserve can include oil that stays
    unusable until a flask or the lantern changes hands. Read `light_reserve_usable` to learn whether the
    party holds what it needs to light something."""
    light_reserve_usable: bool
    """Whether the party has what [`LightSource`][osrlib.crawl.commands.LightSource] needs to light a carried torch
    or lantern now.

    It's true when a living member who can act and isn't confused carries a torch, or carries a lantern that isn't
    burning and an oil
    flask, and either carries a tinder box or stands in a party where a living member already has a flame burning.
    `LightSource` uses the same carrying check. So while the session is in a mode that accepts `LightSource`,
    `"town"`, `"traveling"`, or `"exploring"`, some `LightSource` that names a torch or a lantern is accepted when
    this is true, and every one is refused when it's false. The flag doesn't depend on the mode. In an encounter or
    a battle, the session refuses `LightSource` with `session.command.wrong_mode` whatever this flag says, so read
    [`PlayerView.mode`][osrlib.crawl.views.PlayerView.mode] to learn whether the party can light anything this
    moment. When the reserve isn't zero and this is false, the likely cause is that no member who carries a torch
    or a lantern has a tinder box, that the oil and the lantern are in different packs, that every lantern with oil
    beside it is already burning, or that the carriers can't act or are confused.

    An accepted command strikes the tinder box when the party has no flame, and the strike can fail, so an
    accepted command doesn't always light the source. Setting fire to a flask dropped on the
    floor doesn't count, because a pool of burning oil on the floor isn't a light that the party carries."""
    torches: int
    """The unlit torches the living members carry."""
    oil_flasks: int
    """The oil flasks the living members carry."""
    lanterns: int
    """The lanterns the living members carry, lit or not."""
    rations: int
    """The rations the living members carry, standard and iron together."""
    rations_standard: int
    """The standard rations the living members carry."""
    rations_iron: int
    """The iron rations the living members carry."""
    food_days: int
    """How many feedings the party's rations cover for every member, as the packs are now.

    Divide the number of rations by the number of living members who aren't petrified and round down.
    The result is zero when nobody eats. This estimate excludes food from
    [`ForagingEvent`][osrlib.crawl.events.ForagingEvent] and meals the town provides.
    """
    food_days_shared: int
    """The same number as `food_days`, because the party eats from its rations together. It's 0 when every member is
    dead."""
    food_short_first_ids: tuple[str, ...]
    """Member IDs in marching order for the first meal the packed rations alone can't cover.

    This predicts who would go short without foraging or help from a town.

    At that feeding every ration left is eaten, one to a member, and the rest go short. The rations go to the members
    with the most days in a row without food, then to the first in marching order. When `food_days` is 0 the next
    feeding is that one, so the choice reads each member's current days without food in
    [`PlayerView.deprivation`][osrlib.crawl.views.PlayerView.deprivation]. When `food_days` is 1 or more, every member
    will have eaten the day before, so the first members in marching order eat and the members after them are named.
    When the rations divide evenly among the members, no ration is left for that feeding, and the list names every
    member. So it names someone whenever a living member isn't petrified, and it's empty when every member is
    dead."""
    waterskins: int = 0
    """The waterskins the living members carry. A `SuppliesView` that osrlib 2.16.0 or earlier built validates with
    this 0."""
    water_short_ids: tuple[str, ...] = ()
    """The ids of the living members who aren't petrified, in marching order, when none of them carries a waterskin,
    and empty when any of them does. These members go short of water at the next daily check, and at every one after
    it until one of them carries a waterskin.

    The session waters every living member at the start of each new day, as it feeds them, and one waterskin that any
    of them carries waters the whole party. The waterskin is never used up, because osrlib doesn't track water by the
    pint, so water has no quantity and no time left. That's why the water fields stop at this list and the count of
    waterskins: there's no water counterpart of `food_days`, and this list isn't a countdown. It's empty when every
    member is dead.

    In town nobody goes short, because the party is watered anyway, but the list still names the members when the
    party carries no waterskin, as `food_days` still counts the party's rations in town. The daily check counts
    each member's days without water in
    [`PlayerView.deprivation`][osrlib.crawl.views.PlayerView.deprivation] under `water_days`, which shows a member
    only after they have gone short. A `SuppliesView` that osrlib 2.16.0 or earlier built validates with this
    empty."""


class RestView(_Model):
    """What one kind of rest will do if the party starts it now.

    You get one for each kind from [`PlayerView.rests`][osrlib.crawl.views.PlayerView.rests]. Show it before the players
    choose, so they know how long the rest takes, when it ends, and what they get for it. Send the choice as a
    [`Rest`][osrlib.crawl.commands.Rest].

    The view states what's certain, and rolls nothing. What a rest restores depends on the rest running to its end, and
    where `can_be_interrupted` is true, something might interrupt it, which nobody can say in advance. The hit points of
    a full day are rolled when the day ends. An event during the rest, such as a poison that runs its course, can change
    the rest too.
    """

    model_config = ConfigDict(frozen=True)

    kind: Literal["turn", "night", "day"]
    """The kind of rest, to send as [`Rest.kind`][osrlib.crawl.commands.Rest.kind]."""
    rounds: int
    """Rounds until the rest ends. A turn takes 60 rounds, a night 48 turns, and a day 144 turns. In town or a
    dungeon the current turn counts in full even if it has already started. On the road the party rests for the
    full duration. If dawn is more than eight hours away, a night in camp lasts until dawn."""
    ends_clock_rounds: int
    """Where the clock will stand when the rest ends, on the count that
    [`PlayerView.clock_rounds`][osrlib.crawl.views.PlayerView.clock_rounds] shows. With
    [`Rest.days`][osrlib.crawl.commands.Rest.days], each day after the first adds 8,640 rounds."""
    ends_hour: int
    """The hour of the day when the rest ends, from 0 to 23, on the clock that
    [`PlayerView.hour`][osrlib.crawl.views.PlayerView.hour] shows. A day ends at the hour it started, or up to one turn
    before it."""
    counts_as_sleep: bool
    """Whether the rest counts as sleep, which casters need before
    [`PrepareSpells`][osrlib.crawl.commands.PrepareSpells]. A night and a day do."""
    clears_fatigue: bool
    """Whether the rest will lift the penalty that [`PlayerView.fatigued`][osrlib.crawl.views.PlayerView.fatigued]
    shows. It's false when nobody is fatigued. One full turn of rest is enough."""
    clears_rest_owed: bool = False
    """Whether completing this rest pays the day of rest the party currently owes from marching.
    Only a full day's rest does, even when a night would take as long."""
    clears_exhaustion: bool
    """Whether the rest will lift the penalty that [`PlayerView.exhausted`][osrlib.crawl.views.PlayerView.exhausted]
    shows, from everyone who has it. It's false when nobody is exhausted. Exhaustion takes three turns of rest, and
    turns the party has already rested count."""
    heals: tuple[str, ...] = ()
    """The ids of the members who will regain hit points when the rest ends, in marching order. Each regains
    `healing_dice`, up to their maximum. Only a full day heals, and the list leaves out a member who is dead, unhurt, or
    kept from healing, and one with a disease or a curse that slows healing whose next hit points are more than a day
    away. A companion the referee controls is never listed, because the players don't see their hit points."""
    healing_dice: str | None = None
    """The dice each member in `heals` rolls for hit points, `"1d3"`, or `None` when `heals` is empty."""
    feedings: int = 0
    """How many times the party eats and drinks during the rest. The session feeds the party at the start of each new
    day of the clock, so a full day has one feeding, and a shorter rest has one when it runs past that moment. The town
    supplies every meal during a rest there. Elsewhere, compare this count with
    [`SuppliesView.food_days`][osrlib.crawl.views.SuppliesView.food_days]
    to warn a party whose food is running out."""
    can_be_interrupted: bool = False
    """Whether monsters can interrupt the rest. It's true for every rest in a dungeon or on the road and false in town.
    It says nothing about how likely that is here, or whether it will happen."""


class SpellModeView(_Model):
    """One usage of a spell's form, with what a cast dialog needs to label it and to collect its targets.

    You get these from [`PlayerView.spell_modes`][osrlib.crawl.views.PlayerView.spell_modes] and
    [`PlayerView.reversed_spell_modes`][osrlib.crawl.views.PlayerView.reversed_spell_modes], one per
    [`SpellMode`][osrlib.core.spells.SpellMode] of the form, in the order the form lists them. Send `key` as
    [`CastSpell.mode`][osrlib.crawl.commands.CastSpell.mode], as a battle `cast` declaration's
    [`spell_mode`][osrlib.crawl.commands.BattleDeclaration.spell_mode], or as
    [`UseItem.mode`][osrlib.crawl.commands.UseItem.mode] for a scroll.

    The target fields describe the checks that the session makes of a cast's targets for this usage, the same checks
    whichever command casts it: how many targets it takes, whether a cell reference may be one, and whether a battle
    declaration names a group. A cast that passes them can still be refused for something the targets are, such as
    `magic.cast.unknown_target` for an id that names nobody the party can act on, or for the range, such as
    `magic.cast.out_of_range`. The range belongs to the whole form, in
    [`PlayerView.spell_ranges`][osrlib.crawl.views.PlayerView.spell_ranges] and
    [`PlayerView.reversed_spell_ranges`][osrlib.crawl.views.PlayerView.reversed_spell_ranges].

    Every field comes from the session's spell catalog alone, so a usage reads the same in every view of a session.
    """

    model_config = ConfigDict(frozen=True)

    key: str
    """The usage's [`SpellMode.key`][osrlib.core.spells.SpellMode], such as `"blind"`, which is what you send."""
    display_name: str
    """The usage's [`SpellMode.display_name`][osrlib.core.spells.SpellMode], such as `"Blind a creature"`. Show it where
    a player chooses one of a form's usages. For a form with one usage, show the spell's name instead."""
    manual: bool = False
    """True when osrlib doesn't resolve the usage's outcome, as for
    [`SpellMode.manual`][osrlib.core.spells.SpellMode]. Casting spends the copy and leaves the result to the referee,
    so tell the player that before they cast it."""
    manual_target: ManualTarget | None = None
    """What a manual usage is aimed at, the [`ManualTarget`][osrlib.core.spells.ManualTarget] of its
    [`SpellMode.manual_target`][osrlib.core.spells.SpellMode.manual_target], so you know whether to ask for a target.

    - `none` or `caster`: show no target list, and send no targets. *Find traps* is `none`, and *read magic* is
      `caster`.
    - `creature`: offer the creatures the party can act on, the caster included, as for *remove curse* or
      *know alignment*.
    - `object_or_place`: the usage is aimed at a thing or a place, such as a patch of ground for *wall of stone*. A
      target can be a cell reference, as `accepts_cells` says, so offer cells or let the player send no target.
    - `None`: for every usage that osrlib resolves, whose `targeting` says who it affects, and for a manual usage of a
      spell an adventure bundles whose author didn't say. Offer a target list for such a manual usage.

    Every manual usage in the built-in catalog has a value from the spell's page. It's a statement for your dialog
    alone: the session accepts a manual cast with targets or without, whatever the value, and records the targets in
    the cast's event for the referee."""
    targeting: TargetingMode | None = None
    """How the usage picks who it affects, the [`TargetingMode`][osrlib.core.combat.TargetingMode] of its
    [`SpellMode.targeting`][osrlib.core.spells.SpellMode], such as `"single"` or `"area"`. `None` for a usage with no
    targeting, which is a manual usage in the built-in catalog, and the session then checks no number of targets.
    `manual_target` says what such a usage is aimed at."""
    min_targets: int = 0
    """The fewest ids that `targets` may hold: 1 for a `single` or `hd_budget` usage and for an `up_to_n` usage that
    osrlib resolves, and 0 for every other usage, such as a `self` or `area` usage. The session refuses fewer with
    `magic.cast.target_count`.

    A battle declaration of an `area` usage names a group in
    [`target_group_id`][osrlib.crawl.commands.BattleDeclaration.target_group_id] instead, and so can one of an
    `hd_budget` usage, as `target_group` states. A usage whose `one_target_per_missile` is true takes an exact
    number of targets instead, which depends on the caster."""
    max_targets: int | None = None
    """The most ids that `targets` may hold: 0 for a `self` usage, 1 for a `single` usage, and `None` for every other
    usage, which the session doesn't limit. The session refuses more with `magic.cast.target_count`. A battle
    declaration of an `area` usage centred on the party is the exception: it takes at most one id, the member at the
    centre, as `target_group` states.

    For an `up_to_n` or `hd_budget` usage, send every creature that the player wants the spell to reach, in the order
    the player prefers. The spell affects at most the number of creatures that its targeting allows, and the session
    picks them from the ones you send. An `up_to_n` usage affects the first ones in your order, up to the fixed
    [`count`][osrlib.core.spells.TargetingSpec.count] or a roll of
    [`count_dice`][osrlib.core.spells.TargetingSpec.count_dice] made when the spell is cast, such as *hold person*'s
    1d4. An `hd_budget` usage affects the weakest first, until a roll of
    [`hd_budget_dice`][osrlib.core.spells.TargetingSpec.hd_budget_dice], such as *sleep*'s 2d8 Hit Dice, runs out.
    The others are unaffected, and the cast is still accepted. A usage whose `one_target_per_missile` is true takes
    an exact number of targets instead."""
    one_target_per_missile: bool = False
    """True for a usage that shoots missiles and takes one target for each, such as *magic missile*'s. Name a
    creature more than once to send it more missiles. The number of targets has to equal the number of missiles,
    which grows with the caster's level, and the session refuses any other number with `magic.cast.target_count`.
    Read the caster's number for this usage in
    [`MemberView.mode_missile_counts`][osrlib.crawl.views.MemberView.mode_missile_counts], or in
    [`MemberView.reversed_mode_missile_counts`][osrlib.crawl.views.MemberView.reversed_mode_missile_counts] for a
    usage of the reverse, and `scroll_missile_count` for a reading from a scroll."""
    scroll_missile_count: int | None = None
    """How many targets a reading of the spell from a scroll takes, for a usage whose `one_target_per_missile` is
    true. A scroll's spell resolves at the lowest level that could cast it, whatever the reader's level, so every
    reader sends this many. `None` for every other usage, and for a spell on a list that no built-in class casts
    from."""
    accepts_cells: bool = False
    """Whether a target may be a cell reference in the `cell:{dungeon}:{level}:{x},{y}` form that
    [`cell_ref`][osrlib.crawl.dungeon.cell_ref] builds, for a usage that affects a place, such as *light*'s
    `illuminate` or *web*. A usage that works only on creatures, such as one that allows a saving throw or deals
    damage, has `False`, and the session refuses a cell reference for it with `magic.cast.target_must_be_creature`. A
    usage whose `accepts_doors` is true has `False` too."""
    accepts_doors: bool = False
    """Whether the usage's one target is a door reference, in the `door:{dungeon}:{level}:{x},{y}:{side}` form that
    [`door_ref`][osrlib.crawl.dungeon.door_ref] builds. It's true for *knock*, *hold portal*, and *wizard lock*, which
    act on the door's state, and false for every other usage.

    Offer the doors in [`PlayerView.door_targets`][osrlib.crawl.views.PlayerView.door_targets] that stand closed, and
    send the chosen door's `ref` as the only target. A door reference is `door:` followed by a dungeon id, a level
    number, a cell's `x,y`, and the side of that cell the door is on, and either cell beside the door can name it.
    The session refuses a cast with no target with `magic.cast.target_count`, one at a creature or a cell with
    `magic.cast.target_must_be_door`, one at a door that isn't on a side of the party's cell, or that the party
    doesn't know of, with `magic.cast.unknown_target`, and one at an open door with `exploration.door.already_open`. A
    *knock* at a door whose gate the party doesn't meet gets `exploration.door.gate_refused`. A battle declaration
    can't name a door. Cast these usages from memory with [`CastSpell`][osrlib.crawl.commands.CastSpell] while
    exploring, or read them from a scroll with [`UseItem`][osrlib.crawl.commands.UseItem] while exploring or in an
    encounter. Every refusal comes before the copy or the
    scroll is spent. An automated usage whose `accepts_doors` is false refuses a door reference with
    `magic.cast.unknown_target`."""
    target_group: Literal["none", "optional", "required"] = "none"
    """Whether a battle `cast` declaration of the usage names a group in
    [`target_group_id`][osrlib.crawl.commands.BattleDeclaration.target_group_id].

    - `optional`: an `area` usage whose page doesn't name allies only, such as *fire ball*'s or *blight*'s, or an
      `hd_budget` usage, such as *sleep*'s. An `area` declaration with a group takes the group's living members that
      the area covers, and for a usage that deals damage the fallen ones it still counts against, and ignores
      `targets`. One with no group is centred on the party: on the one member in
      `targets`, or on the caster when `targets` is empty, as
      [`BattleDeclaration.target_group_id`][osrlib.crawl.commands.BattleDeclaration.target_group_id] describes. An
      `hd_budget` declaration with a group and no `targets` takes the group's living members, and one with
      `targets` takes those.
    - `none`: every other usage, whose declaration names its targets in `targets`. That includes an `area` usage
      whose page names allies only, such as *bless*'s or *protection from evil 10' radius*'s, which the session
      refuses at a group with `battle.declaration.area_for_allies` and centres on the party, on the member in
      `targets` or on the caster.
    - `required`: no usage has it. In 2.16.0 an `area` usage had it, because a declaration of one with no group was
      refused, and a view that 2.16.0 built still validates with it.

    Outside a battle, [`CastSpell`][osrlib.crawl.commands.CastSpell] names targets alone, because the party can act
    on no monster there."""


class DoorTargetView(_Model):
    """One door that a spell usage whose `accepts_doors` is true can name from where the party stands.

    You get these from [`PlayerView.door_targets`][osrlib.crawl.views.PlayerView.door_targets]. Send `ref` as the one
    entry of [`CastSpell.targets`][osrlib.crawl.commands.CastSpell.targets] or
    [`UseItem.targets`][osrlib.crawl.commands.UseItem.targets], and label the choice with `direction`.
    """

    model_config = ConfigDict(frozen=True)

    ref: str
    """The door reference to send, such as `"door:vault:1:2,1:west"`. A door reference is `door:` followed by a
    dungeon id, a level number, a cell's `x,y`, and the side of that cell the door is on, and either cell beside the
    door can name it. This is the form that [`door_ref`][osrlib.crawl.dungeon.door_ref] builds, which names the door
    from the cell on its east or south side, so it can differ from the party's own cell and `direction`."""
    direction: str
    """Which side of the party's cell the door is on, as a lowercase
    [`Direction`][osrlib.crawl.dungeon.Direction] value, such as `"east"`. Show it to the player."""
    door_open: bool
    """Whether the door stands open now. Each of *knock*, *hold portal*, and *wizard lock* refuses an open door with
    `exploration.door.already_open`, so offer only the closed doors."""


class PlayerView(_Model):
    """What a player may see of a session: a fixed list of fields, every one safe to show.

    Get one from [`GameSession.view`][osrlib.crawl.session.GameSession.view] with
    `Visibility.PLAYER`, or from [`build_player_view`][osrlib.crawl.views.build_player_view].
    In a networked game, send this object to a player's client. Every field is safe to show at
    the table, and it contains only what the party has learned. Get a new one after every
    command, because a view is a frozen snapshot that doesn't change.
    """

    model_config = ConfigDict(frozen=True)

    adventure_name: str
    """The adventure's title."""
    adventure_description: str
    """The adventure's description, for a title screen."""
    town_name: str
    """The current town's name. Outside town, the town fields describe the adventure's home town."""
    town_description: str
    """What the players read about this town right now. It's the town's authored
    [`TownSpec.description`][osrlib.crawl.adventure.TownSpec.description], unless the adventure's state calls for
    another text: the `text` of the first of
    [`TownSpec.description_when`][osrlib.crawl.adventure.TownSpec.description_when] whose condition holds when the
    view is built."""
    town_services: tuple[str, ...]
    """The services the town offers, as text from the adventure for you to list. It says nothing about which commands
    the town accepts. Read `town_service_kinds` for that."""
    town_offered_services: tuple[TownServiceView, ...] = ()
    """The places in the town that serve the party, each with its kind, its name, and its text, in the order the author
    listed them.

    It's empty for a town whose author listed none, and such a town still offers every kind of service, so read
    `town_service_kinds` to learn what the party can do, and this for what to call it. The session fills it in every
    mode. A `PlayerView` that osrlib 2.36.0 or earlier built validates with it empty."""
    town_service_kinds: tuple[TownServiceKind, ...] = tuple(TownServiceKind)
    """The kinds of service the town offers, such as `"outfitter"` and `"temple"`, in the order
    [`TownServiceKind`][osrlib.crawl.commands.TownServiceKind] lists them.

    Show a page only for a kind that's here, because the session refuses the commands of every other kind with
    `town.service.not_offered`. A town whose author listed no places offers every kind. The session fills it in every
    mode. A `PlayerView` that osrlib 2.36.0 or earlier built validates with every kind, because every town offered all
    of them."""
    town_features: tuple[MapFeatureView, ...] = ()
    """The people and places in the town that the players can read about and do something with, such as a patron or a
    notice board, in the order the author listed them.

    Each one is a [`MapFeatureView`][osrlib.crawl.views.MapFeatureView], the form a feature on the map has: an opaque
    `feature:` handle, the description that applies now, and the `uses` on offer, each with its `use:` handle, its
    price, and the reasons the session would refuse it. Its `cell` and `area_id` are `None`. Send both handles in a
    [`UseFeature`][osrlib.crawl.commands.UseFeature] while the party is in town. A feature whose `shown_when` doesn't
    hold isn't here.

    The session fills it in every mode, so a client can show the town while the party is away. Only in the `"town"`
    mode does an empty `rejections` mean that the session accepts the act. A `PlayerView` that osrlib 2.36.0 or earlier
    built validates with it empty."""
    town_sell_rejections: dict[str, tuple[Rejection, ...]] = {}
    """Why the session would refuse to buy each valuable the members carry, keyed by the valuable's `instance_id`, like
    `"valuable-0007"`. An empty tuple means that a [`SellTreasure`][osrlib.crawl.commands.SellTreasure] of it is
    accepted.

    Read it before you offer to sell everything, because one refused piece refuses the whole command. Each entry answers
    for a command that sells that piece alone. The session judges a command that sells several pieces on all of them
    together, so its answer can differ from these when the author made the sale of one piece depend on whether the party
    still has another, or on its coin.

    The codes are `town.sell.still_needed`, for a piece the adventure still depends on, and `town.service.not_offered`,
    for every piece in a town with no buyer of treasure. The map has an entry for each valuable of each member in
    [`party`][osrlib.crawl.views.PlayerView.party] while the session is in the `"town"` mode. In any other mode it's
    empty, because the session refuses every `SellTreasure` there with `session.command.wrong_mode`.

    An entry says what the session answers, and not who may send the sale. A `SellTreasure` orders the member who
    carries the piece, so offer it to the player that
    [`MemberView.ordered_by`][osrlib.crawl.views.MemberView.ordered_by] names, and check it on a server with
    [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission]. What a companion the
    referee controls carries isn't in the map, because the players don't see it. A `PlayerView` that osrlib 2.36.0 or
    earlier built validates with it empty."""
    town_healing_prices: dict[str, int] = {}
    """What the town's temple charges for each of its services, in gold pieces, keyed by the
    [`HealingService`][osrlib.crawl.commands.HealingService] name, like `"raise_dead"`. Every
    service is listed. A price comes from
    [`TownSpec.healing_prices`][osrlib.crawl.adventure.TownSpec.healing_prices] where the adventure
    sets one, and from the standard prices in
    [`HEALING_SERVICES`][osrlib.crawl.exploration.HEALING_SERVICES] otherwise. Read it to show the
    temple's price list, and to check the party's gold against a price before you send a
    [`PurchaseHealing`][osrlib.crawl.commands.PurchaseHealing]. The map is filled for a town with no temple too, so
    check that `town_service_kinds` has `"temple"` before you show it."""
    town_healing_rejections: dict[str, dict[str, tuple[Rejection, ...]]] = {}
    """Why the temple would refuse each of its services for each party member now, keyed by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id] and then by the
    [`HealingService`][osrlib.crawl.commands.HealingService] name, like `"raise_dead"`.

    Read it to disable a temple service that a member can't use, and to show the reason. Each value is a tuple of
    [`Rejection`][osrlib.core.validation.Rejection] models with the `code` and `params` that a
    [`PurchaseHealing`][osrlib.crawl.commands.PurchaseHealing] for that member and service gets with `spell_mode`
    unset, which is the spell's first usage. For a service the temple sells in more than one usage, such as *cure light
    wounds*, which also cures paralysis, read
    [`town_healing_mode_rejections`][osrlib.crawl.views.PlayerView.town_healing_mode_rejections] for each usage.
    An empty tuple means that some temple cleric can perform the service for the member, and
    [`town_healing_caster_levels`][osrlib.crawl.views.PlayerView.town_healing_caster_levels] gives the level to send.
    A tuple that isn't empty means that no temple cleric, of any level, can, and it contains the rejections that a
    purchase with `caster_level` unset gets.

    Turn a rejection into text by its code, as you do for a refused command. The code you'll meet is
    `town.healing.no_effect`, for a service that would do nothing for the member, and its `reason` param says why:

    - `dead`: *cure light wounds* or *cure serious wounds* for a dead member.
    - `weakened` or `diseased`: a cure for a member whose condition stops them from healing by magic.
    - `full_hit_points`: a cure for a member at their maximum hit points.
    - `not_diseased`: *cure disease* for a member who isn't diseased.
    - `not_poisoned`: *neutralize poison* for a member who isn't poisoned and didn't die of poison in the last 10
      rounds.
    - `not_cursed`: *remove curse* for a member with no curse that the spell lifts, from an item or from a hazard.
    - `not_dead`: *raise dead* for a living member.
    - `dead_too_long`: *raise dead* for a member who has been dead longer than the highest-level temple cleric
      reaches.
    - `no_death_record`: *raise dead* for a dead member whose death the session didn't record, so it can't tell how
      long ago the member died.

    A purchase whose `caster_level` is too low to raise a member whom a higher cleric could raise gets one more
    *raise dead* reason, `caster_level_too_low`. This map never shows it, because a higher level works for that
    member, and the map shows an empty tuple and the level instead.

    In a town with no temple, every value is the one rejection `town.service.not_offered`.

    The fee isn't part of the answer, so a service the party can't afford is listed as one the temple can perform.
    Compare the price in `town_healing_prices` with
    [`town_healing_funds_gp`][osrlib.crawl.views.PlayerView.town_healing_funds_gp], because the session refuses a
    purchase the party can't pay for with `items.purchase.insufficient_funds` before it makes these checks.

    The map has an entry for every party member, the dead included, and every service, while the session is in the
    `"town"` mode. The town's free-text `town_services` don't change it. In any other mode the map is empty, because the
    session refuses every `PurchaseHealing` there with `session.command.wrong_mode`. A `PlayerView` that osrlib 2.10.0
    built, such as a stored feed entry, has no `town_healing_rejections`, and it validates with this map empty."""
    town_healing_caster_levels: dict[str, dict[str, int]] = {}
    """The lowest temple cleric level that can perform each service for each party member, keyed like
    [`town_healing_rejections`][osrlib.crawl.views.PlayerView.town_healing_rejections].

    Send the number as [`PurchaseHealing.caster_level`][osrlib.crawl.commands.PurchaseHealing.caster_level], and a
    party that can pay gets the service. A service that no temple cleric can perform for the member has no entry, and
    its rejections are in `town_healing_rejections`. For every service except *raise dead*, the level is the lowest
    that can cast the service, so leaving `caster_level` unset gives the same result. For *raise dead* it's the lowest
    level whose reach covers how long the member has been dead: 7 for a member who died less than a day ago, and 8
    for one dead 3 days.

    The price is the same at every level, and a higher level changes nothing but how far back *raise dead* reaches
    and the caster level recorded on the weakness that *raise dead* leaves, which *dispel magic* rolls against. So
    the level here gives the same result as any higher level, except that a *dispel magic* that a party cleric casts
    on that weakness succeeds at least as often. If your game limits its temple to clerics of some level, compare
    that limit with this number, as you compare a price with the party's funds.

    The map is empty outside the `"town"` mode, and a `PlayerView` that osrlib 2.10.0 built validates with it
    empty."""
    town_healing_mode_rejections: dict[str, dict[str, dict[str, tuple[Rejection, ...]]]] = {}
    """Why the temple would refuse each usage of a service for each party member now, for the services it sells in
    more than one usage. The map is keyed by [`MemberView.id`][osrlib.crawl.views.MemberView.id], then by the
    [`HealingService`][osrlib.crawl.commands.HealingService] name, and then by the usage's
    [`SpellMode.key`][osrlib.core.spells.SpellMode], which is what you send as
    [`PurchaseHealing.spell_mode`][osrlib.crawl.commands.PurchaseHealing.spell_mode].

    Read it to offer a usage beside the service's first one, such as "cure paralysis" beside *cure light wounds*'s
    healing. Each value means what a value of
    [`town_healing_rejections`][osrlib.crawl.views.PlayerView.town_healing_rejections] means, for a purchase that
    names that usage: an empty tuple means that some temple cleric can perform it for the member, and a tuple that
    isn't empty contains the rejections that a purchase with `caster_level` unset gets. The usages come in the order
    the spell lists them, so the first is the one that `town_healing_rejections` answers for, with the same tuple.
    The session makes the same check for the view and the command, so they can't disagree. Look a usage's display
    name up in [`town_healing_mode_names`][osrlib.crawl.views.PlayerView.town_healing_mode_names].

    The temple sells *cure light wounds* in its `heal` and `cure_paralysis` usages, and every other service in its
    first usage alone, so *cure light wounds* is the only service in this map. A refusal of `cure_paralysis` is
    `town.healing.no_effect` with the `reason` param `dead` for a dead member or `not_paralysed` for a member who
    isn't paralysed. The cleric level doesn't change the answer for either usage of cure light wounds, so leave
    `caster_level` unset, which uses the service's lowest level.

    The map has an entry for every party member, the dead included, while the session is in the `"town"` mode, and
    it's empty in any other mode. A `PlayerView` that osrlib 2.11.0 or earlier built validates with it empty."""
    town_healing_mode_names: dict[str, dict[str, str]] = {}
    """The display name of each usage of a service, for the services the temple sells in more than one usage, keyed
    by the [`HealingService`][osrlib.crawl.commands.HealingService] name and then by the usage's
    [`SpellMode.key`][osrlib.core.spells.SpellMode], such as `{"cure_light_wounds": {"heal": "Heal a living subject",
    "cure_paralysis": "Cure paralysis"}}`.

    Each name is the usage's [`SpellMode.display_name`][osrlib.core.spells.SpellMode] in the session's spell catalog,
    so a remote client can label each usage in
    [`town_healing_mode_rejections`][osrlib.crawl.views.PlayerView.town_healing_mode_rejections] without the
    catalog. The services and usages are the same as there, in the same order. The session fills it in every mode,
    like `town_healing_prices`, and a `PlayerView` that osrlib 2.11.0 or earlier built validates with it empty."""
    town_healing_funds_gp: int | None = None
    """The whole gold pieces that the party's purses can pay now toward a temple fee or a purchase of equipment.

    The temple sells a service the party can pay for when the service's price in
    [`town_healing_prices`][osrlib.crawl.views.PlayerView.town_healing_prices] is at most this number, and it refuses
    one that costs more with `items.purchase.insufficient_funds`. The session computes this number with the function
    its funds check uses, so the two can't disagree. A
    [`PurchaseEquipment`][osrlib.crawl.commands.PurchaseEquipment] draws on the same funds: the shop refuses a total
    above this number with the same code. The party pools the value of all its coins, dead members included, and
    rounds down to whole gold pieces once. Two members with 12 gp and 5 sp each give 25. The patient's or buyer's
    purse pays first. The purse of a companion the referee controls isn't counted and never pays, because
    the players don't see it.

    The session fills it in every mode, like `town_healing_prices`. A `PlayerView` that osrlib 2.10.0 built has no
    `town_healing_funds_gp`, and it validates with `None`, which means the view doesn't state the funds, not that
    the party has none."""
    town_applicants: tuple[ApplicantView, ...] = ()
    """The people the party can make an offer to in town, as [`ApplicantView`][osrlib.crawl.views.ApplicantView]
    values: the adventure's named candidates first, then the applicants the last search rolled.

    A [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers] fills the list. An applicant leaves it when a
    character hires them or when they answer an offer with ill will, and the applicants the session rolled leave
    at the next search. Send an applicant's `id` in an [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer].

    The list is empty until the party's first search. The session fills it in every mode, so a client can show who
    is waiting in town while the party is in a dungeon, though the session accepts an offer only in town. A
    `PlayerView` that osrlib 2.33.0 or before built validates with it empty."""
    town_offer_rejections: dict[str, dict[str, tuple[Rejection, ...]]] = {}
    """Why the session would refuse an offer from each party member to each applicant now, keyed by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id] and then by
    [`ApplicantView.id`][osrlib.crawl.views.ApplicantView.id].

    Read it to disable the offer a member can't make, and to show the reason. Each value is a tuple of
    [`Rejection`][osrlib.core.validation.Rejection] models with the `code` and `params` that an
    [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer] from that member to that applicant gets, whatever terms
    it offers. An empty tuple means the session accepts the command and rolls the applicant's answer. It doesn't
    mean the applicant accepts the offer. The codes you'll meet:

    - `session.command.member_incapacitated` and `session.command.member_confused`: the member can't act.
    - `town.hiring.employer_not_player_character`: the member is a retainer or a companion, and employs nobody.
    - `town.hiring.offer_already_refused`: the applicant has refused an offer from this member.
    - `town.hiring.retainer_limit_reached`: the member has as many living retainers as their
      [`retainer_limit`][osrlib.crawl.views.MemberView.retainer_limit].
    - `town.hiring.applicant_level_too_high`: the applicant's level is above the member's.
    - `party.full`: the party has [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members, the dead
      included.
    - `town.service.not_offered`: the town has no hiring hall.

    The map has an entry for every member in [`party`][osrlib.crawl.views.PlayerView.party], the dead included, and
    none for a companion the referee controls, and under each an entry for every applicant in
    [`town_applicants`][osrlib.crawl.views.PlayerView.town_applicants], while the session is in the `"town"` mode.
    In any other mode the map is empty, because the session refuses every `OfferRetainer` there with
    `session.command.wrong_mode`. A `PlayerView` that osrlib 2.33.0 or before built validates with it empty."""
    town_seek_retainers_rejections: tuple[Rejection, ...] = ()
    """Why the session would refuse a [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers] now, as the
    [`Rejection`][osrlib.core.validation.Rejection] models the command gets. An empty tuple in the `"town"` mode
    means the session accepts the search. The code you'll meet is `items.purchase.insufficient_funds`, for a
    party whose purses can't pay
    [`town_retainer_search_fee_gp`][osrlib.crawl.views.PlayerView.town_retainer_search_fee_gp], or
    `town.service.not_offered` in a town with no hiring hall.

    Outside the `"town"` mode the tuple is empty, because the session refuses every `SeekRetainers` there with
    `session.command.wrong_mode`. A `PlayerView` that osrlib 2.33.0 or before built validates with it empty."""
    town_retainer_search_fee_gp: int = 0
    """What a [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers] costs in this town, in gold pieces: the
    town's [`search_fee_gp`][osrlib.crawl.adventure.TownRetainers.search_fee_gp], or 0 in a town that sets none.
    The party pays it from the same purses as a temple fee, so compare it with
    [`town_healing_funds_gp`][osrlib.crawl.views.PlayerView.town_healing_funds_gp] to learn whether the party can
    pay. The session fills it in every mode."""
    class_choice_rejections: dict[str, dict[str, tuple[Rejection, ...]]] = {}
    """Why the session would refuse each normal human in the party each adventuring class now, keyed by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id] and then by class id, like `"fighter"`.

    A normal human is a member of the class `"normal_human"` at level 0, and takes an adventuring class with
    [`ChooseClass`][osrlib.crawl.commands.ChooseClass] once they have gained experience. Read this map to build the
    screen for the choice: each member it lists is a normal human, and each value is a tuple of
    [`Rejection`][osrlib.core.validation.Rejection] models with the `code` and `params` that a `ChooseClass` for that
    member and that class gets, whatever spells it names. An empty tuple means the session accepts the class. For a
    magic-user, the command also has to name a starting spell book of one first-level spell. The codes you'll meet:

    - `session.command.member_incapacitated` and `session.command.member_confused`: the member can't act.
    - `creation.class.no_experience`: the member hasn't gained any experience yet, so every class has it.
    - `creation.class.race_mismatch`: the class is of another race. A normal human is human, so the dwarf, the elf,
      and the halfling always have it.
    - `creation.class.requirements_not_met`: a score is below the class's minimum.
    - `items.curse.stuck`: the member wears or wields an item the class can't use, and can't take it off because
      its curse is revealed.

    The map has an entry for every party member in `party` whose class is the normal human, the dead included, and
    under each an entry for every built-in class whose lowest level is 1, in the order of
    [`load_classes`][osrlib.data.load_classes]. A member with an adventuring class has no entry, so the map is
    empty in a game with no normal human. A companion the referee controls has no entry either, because the players
    don't see their sheet, and the referee chooses their class. It's empty too outside the `"town"`, `"traveling"`, and
    `"exploring"` modes, because the session refuses every `ChooseClass` there with `session.command.wrong_mode`.
    A `PlayerView` that osrlib 2.33.0 or before built validates with it empty."""
    town_hiring_ill_will: bool = False
    """Whether an applicant in this town has answered an offer with ill will. While it's true, every hiring roll
    in the town is at -1. A referee clears it with
    [`SetHiringIllWill`][osrlib.crawl.commands.SetHiringIllWill]. The session fills it in every mode."""
    town_settle_rejections: tuple[Rejection, ...] = ()
    """Why the session would refuse a [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] with no bonuses
    now, as the [`Rejection`][osrlib.core.validation.Rejection] models the command gets. An empty tuple in the
    `"town"` or `"traveling"` mode means the command is legal. Expect `town.retainers.nothing_to_settle` for a
    party with no unsettled retainer and no retainer in service owed anything. A retainer in service is one who is
    neither dead, turned to stone, nor deserting.

    A settlement with bonuses can also be refused for the bonuses: check that each names a retainer in service,
    once, and that [`town_settle_funds_cp`][osrlib.crawl.views.PlayerView.town_settle_funds_cp] covers every bonus
    on top of what the retainers in service are owed. Each retainer's
    [`MemberView.retainer`][osrlib.crawl.views.MemberView.retainer] has what they're owed, whether they're
    unsettled, and the smallest bonus that makes them more loyal.

    In other modes the tuple is empty because `SettleRetainers` always returns
    `session.command.wrong_mode`. A `PlayerView` that osrlib 2.33.0 or before built validates with it empty."""
    town_settle_funds_cp: int = 0
    """The coin in the party's purses, the dead and the retainers included, in copper pieces: what a
    [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] or a
    [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer] can pay with. A settlement's bonuses are refused
    when this is less than the bonuses plus what the retainers in service are owed. Gems and jewellery don't count, so
    sell them first, and neither does the purse of a companion the referee controls, which never pays. The session
    fills it in every mode."""
    town_dismiss_rejections: dict[str, tuple[Rejection, ...]] = {}
    """Why the session would refuse a [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer] of each party
    member now, keyed by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. An empty tuple means the session
    accepts it. A companion the referee controls has no entry. The codes you'll meet:

    - `town.retainers.not_retainer`: the member is a player character or a companion.
    - `town.retainers.retainer_dead`: the retainer is dead.
    - `town.retainers.retainer_deserting`: the retainer is deserting, and leaves by the rules for deserters.
    - `party.remove.last_standing`: nobody else in the party stands.
    - `party.remove.carries_quest_item`: the retainer is turned to stone and carries an item the adventure depends
      on.

    The map has an entry for every party member, the dead included, while the session is in the `"town"` mode. In
    any other mode it's empty, because the session refuses every `DismissRetainer` there with
    `session.command.wrong_mode`. A `PlayerView` that osrlib 2.33.0 or before built validates with it empty."""
    promote_rejections: dict[str, tuple[Rejection, ...]] = {}
    """Why the session would refuse a [`PromoteRetainer`][osrlib.crawl.commands.PromoteRetainer] of each party
    member now, keyed by [`MemberView.id`][osrlib.crawl.views.MemberView.id]. An empty tuple means the session
    accepts it, and a player can take the member over. The codes you'll meet:

    - `party.promote.not_retainer`: the member is a player character or a companion.
    - `party.promote.employer_living`: the retainer's employer isn't dead.
    - `party.promote.deserting`: the retainer is deserting.

    While no player character stands, every retainer and companion who stands has an empty tuple, whoever they work
    for and whether or not they're deserting.

    The map has an entry for every member in
    [`marching_order`][osrlib.crawl.views.PlayerView.marching_order], the dead included, while the session is in the
    `"town"`, the `"traveling"`, or the `"exploring"` mode. A companion the referee controls has one too. The referee
    gives that companion's orders, so a player's `PromoteRetainer` for them is refused by
    [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission], and the referee sends
    it. In any other mode it's empty, because the session refuses every `PromoteRetainer` there with
    `session.command.wrong_mode`. A `PlayerView` that osrlib 2.33.0 or before built validates with it empty."""
    town_leave_behind_rejections: dict[str, tuple[Rejection, ...]] = {}
    """Why the session would refuse a [`LeaveBehind`][osrlib.crawl.commands.LeaveBehind] of each party member now,
    keyed by member id. An empty tuple means the session accepts it: a member who stands retires, and a dead or
    petrified one is left behind. The codes you'll meet:

    - `party.leave_behind.still_standing`: the member is a retainer or a companion who stands. A
      [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer] lets a retainer go.
    - `party.leave_behind.employs_retainers`: the member employs retainers in the party, whom the rejection lists.
    - `party.leave_behind.last_player_character`: no player character would stand without the member.

    The map has an entry for every member in
    [`marching_order`][osrlib.crawl.views.PlayerView.marching_order] while the session is in the `"town"` mode,
    including a companion the referee controls, whom only the referee can take out: ask
    [`GameSession.command_permission`][osrlib.crawl.session.GameSession.command_permission] who can send the command.
    In any other mode it's empty, because the session refuses every `LeaveBehind` there with
    `session.command.wrong_mode`. A `PlayerView` that osrlib 2.36.0 or before built validates with it empty."""
    town_rejoin_rejections: dict[str, tuple[Rejection, ...]] = {}
    """Why [`Rejoin`][osrlib.crawl.commands.Rejoin] would be refused for each character in `away`, keyed by ID.
    An empty tuple means they can return here. Outside town the map is empty. Acceptance doesn't promise that
    the character survived their time away."""
    town_recruit: RecruitView | None = None
    """The new player character waiting in town for a class, as a [`RecruitView`][osrlib.crawl.views.RecruitView], or
    `None` when nobody waits. A [`RollRecruit`][osrlib.crawl.commands.RollRecruit] brings one, and an
    [`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit] adds them to the party. The session fills it in every mode,
    so a player can choose while the party is in a dungeon, though the session accepts the enrolment only in town. A
    `PlayerView` that osrlib 2.36.0 or before built validates with `None`."""
    town_roll_recruit_rejections: tuple[Rejection, ...] = ()
    """Why the session would refuse a [`RollRecruit`][osrlib.crawl.commands.RollRecruit] now. An empty tuple in the
    `"town"` mode means the session accepts it. The codes you'll meet:

    - `town.recruit.party_full`: the party has as many living player characters as the adventure's
      [`PartySpec.max_size`][osrlib.crawl.adventure.PartySpec].
    - `party.full`: the party has [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members, the dead
      included.

    Outside the `"town"` mode the tuple is empty, because the session refuses every `RollRecruit` there with
    `session.command.wrong_mode`. A `PlayerView` that osrlib 2.36.0 or before built validates with it empty."""
    town_enrol_recruit_rejections: dict[str, tuple[Rejection, ...]] = {}
    """Why the session would refuse an [`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit] in each class now, keyed by
    class id, like `"fighter"`. An empty tuple means the session accepts the class, and refuses the command only for
    the choices that go with it, which [`RecruitClassView`][osrlib.crawl.views.RecruitClassView] lists. The codes
    you'll meet:

    - `town.recruit.party_full`: the party has as many living player characters as the adventure's
      [`PartySpec.max_size`][osrlib.crawl.adventure.PartySpec].
    - `party.full`: the party has [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members, the dead
      included.
    - `creation.class.requirements_not_met`: a score is below the class's minimum.

    The map has an entry for each built-in class with a first level while the session is in the `"town"` mode and a
    recruit waits. While [`town_recruit`][osrlib.crawl.views.PlayerView.town_recruit] is `None` it's empty, because the
    session refuses every class with `town.recruit.none_held`. In any other mode it's empty too, because the session
    refuses every `EnrolRecruit` there with `session.command.wrong_mode`. A `PlayerView` that osrlib 2.36.0 or before
    built validates with it empty."""
    town_enter_dungeon_rejections: tuple[Rejection, ...] = ()
    """Why the session would refuse an [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] to any of the
    adventure's dungeons now, as the [`Rejection`][osrlib.core.validation.Rejection] models the command gets. An
    empty tuple in the `"town"` mode means the session accepts one that names a dungeon with an entrance. The codes
    you'll meet:

    - `party.fallen` means a member who fell must be restored first.
    - `exploration.move.cannot_move`: the party can't walk.
    - `travel.map.use_road`: the adventure is on a setting's map. Send a
      [`SetOut`][osrlib.crawl.commands.SetOut] and enter the dungeon from the road.
    - `town.expedition.open`: the party's last trip is still open. Send an
      [`EndExpedition`][osrlib.crawl.commands.EndExpedition] first.
    - `town.retainers.unsettled`: a retainer who is neither dead, turned to stone, nor deserting came back from the
      last adventure and the party hasn't settled with them. The rejection names each one as `retainers`. Send a
      [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] first.

    Outside the `"town"` mode the tuple is empty. A `PlayerView` that osrlib 2.33.0 or before built validates with it
    empty."""
    party: tuple[MemberView, ...]
    """The character sheets of the members whose sheets the players see, in marching order, the dead included:
    every player character, every retainer, and each companion a player controls. Each sheet says which kind of
    member it is in [`kind`][osrlib.crawl.views.MemberView.kind], who gives the member's orders in
    [`controller_id`][osrlib.crawl.views.MemberView.controller_id], and a retainer's terms in
    [`retainer`][osrlib.crawl.views.MemberView.retainer]. A companion the referee controls isn't here. They are in
    `companions`, so read the whole party's order from `marching_order`."""
    companions: tuple[CompanionView, ...] = ()
    """The companions the referee controls, in marching order, the dead included, each as a
    [`CompanionView`][osrlib.crawl.views.CompanionView]: what the party can observe of them, with no ability
    scores, alignment, level, experience, spells, pack contents, or hit points.

    A companion is in exactly one of `party` and `companions`, by who controls them now. A referee's
    [`GrantControl`][osrlib.crawl.commands.GrantControl] moves one to `party`, with their whole sheet, and a
    [`RevokeControl`][osrlib.crawl.commands.RevokeControl] moves one here, in the view built after the command. The
    view's maps of what each member could do, such as `search_rejections` and an encounter's `ready_items`, have no
    entry for a companion listed here, because the players don't give their orders, and the map of what the temple would
    do for each member has none either. `promote_rejections` and `town_leave_behind_rejections` do have one, because
    they answer who can be promoted or left behind, and nothing of the sheet. Empty in a game with no such companion. A
    `PlayerView` that osrlib 2.33.0 or before built has no `companions`, and it validates with an empty tuple."""
    away: tuple[AwayView, ...] = ()
    """Characters who stayed in town with [`LeaveBehind`][osrlib.crawl.commands.LeaveBehind], in departure
    order. Use each [`AwayView`][osrlib.crawl.views.AwayView] to offer
    [`Rejoin`][osrlib.crawl.commands.Rejoin] in town or [`CarryOn`][osrlib.crawl.commands.CarryOn] after a
    fall. These characters are outside the marching order. Views from before 3.1 default to an empty tuple."""
    marching_order: tuple[str, ...] = ()
    """Every party member's id, in marching order, the dead included. It's the order of
    [`Party.members`][osrlib.crawl.party.Party.members], and the ids a
    [`ReorderParty`][osrlib.crawl.commands.ReorderParty] takes. Read the order from here and not from `party`,
    because a companion the referee controls is in `companions` and not in `party`. A `PlayerView` that
    osrlib 2.33.0 or before built has no `marching_order`, and it validates with an
    empty tuple, which means the view doesn't state the order: read it from `party`."""
    party_columns: int | None = None
    """How many members the party chose to stand side by side at most, or `None` for the default.
    The default is three abreast on a hex and as many as fit in a dungeon.
    It's [`Party.columns`][osrlib.crawl.party.Party.columns], which
    [`SetPartyColumns`][osrlib.crawl.commands.SetPartyColumns] sets. The players chose it, so it reveals nothing. A
    `PlayerView` that osrlib 2.16.0 built has no `party_columns`, and it validates with `None`."""
    party_columns_rejections: dict[str, tuple[Rejection, ...]] = {}
    """Why the session would refuse a [`SetPartyColumns`][osrlib.crawl.commands.SetPartyColumns] now, for each value
    it can take, keyed by the value: `"none"` for `columns=None`, then `"1"`, `"2"`, and so on up to the number of
    members in the party, the dead included, or to `party_columns` when that's larger, as after a
    [`RemoveMember`][osrlib.crawl.commands.RemoveMember]. So the setting in force always has a key.

    Read it to offer a choice of formation with the choices the session would refuse disabled. Each value is a tuple
    of [`Rejection`][osrlib.core.validation.Rejection] models with the `code` and `params` that a `SetPartyColumns`
    with that value gets, from the check the command runs. An empty tuple means that the session accepts it. In town,
    on the road, and while exploring, every entry is empty. In any other mode, every entry holds
    `session.command.wrong_mode`, because the session refuses the command once an encounter has begun: a battle's ranks
    come from the setting when the battle starts, and a member changes places in a battle only by the moves a round
    declares. A number that isn't a key gets `exploration.party.bad_columns`. A `PlayerView` that osrlib 2.16.0 built
    has no `party_columns_rejections`, and it validates with the map empty."""
    rank_width: int | None = None
    """How many members stand side by side in each rank of the party, or `None` when nothing the players know
    limits a rank.

    In an encounter or battle on a hex, this is the smaller of the number of living members and
    `party_columns` (three by default).
    In a dungeon encounter or battle, it's the smaller of `party_columns` and the space's width,
    [`EncounterView.formation_width`][osrlib.crawl.views.EncounterView.formation_width], so it's the space's width
    when `party_columns` is unset. With the ruleset's `formation_width_limit` flag off, the space has no limit, so
    it's `party_columns`. The ranks toward each group
    ([`EncounterView.ranks`][osrlib.crawl.views.EncounterView.ranks]) are rows at most this wide.

    Outside an encounter it's `party_columns`, so `None` when that's unset. The
    session measures the space from cells the party may not have seen yet, so the view shows the space's width only
    where `EncounterView.formation_width` already shows it. Call [`Party.ranks`][osrlib.crawl.party.Party.ranks] with
    it to draw the marching order: with `None`, every living member stands in one rank, capped by `party_columns`.
    A `PlayerView` that osrlib 2.16.0 built has no `rank_width`, and it validates with `None`."""
    location: PartyLocation
    """Where the party is: a town, the road, or a dungeon cell with its facing."""
    clock_rounds: int
    """Elapsed rounds on the party's clock, including earlier adventures."""
    hour: int | None = None
    """The hour of the day, from 0 (midnight) to 23, as
    [`GameSession.hour`][osrlib.crawl.session.GameSession.hour] reports it. The players see it everywhere,
    underground too, because the view already shows how much time has passed and the party keeps count of the hours.
    A `PlayerView` that osrlib 2.18.0 built has no `hour`, and it validates with `None`."""
    start_hour: int | None = None
    """The hour at round 0, from 0 to 23, from [`PartyState.start_hour`][osrlib.crawl.states.PartyState.start_hour].
    Convert a round count to the hour with `(start_hour + rounds // 360) % 24`.
    A `PlayerView` from osrlib 2.36.0 or earlier loads with `None` here."""
    rests: tuple[RestView, ...] = ()
    """What each kind of rest will do if the party starts it now, in the order `"turn"`, `"night"`, `"day"`.

    It's empty when the session wouldn't accept a [`Rest`][osrlib.crawl.commands.Rest]: in an encounter or a battle, and
    once the session has ended. A `PlayerView` that osrlib 2.36.0 or earlier built validates with this empty."""
    travel: TravelView | None = None
    """The [`TravelView`][osrlib.crawl.views.TravelView] for a game on a map, or `None` without a map.

    Use it in every mode, including in town and underground. This view and player events report where the party
    *believes* it is. Never show players referee data, even to correct their map."""
    party_light: Literal["daylight", "campfire", "carried", "none"] | None = None
    """What lights the party now, in the order the session checks.

    Darkness that reaches the party gives `"none"` even in daylight. Otherwise daylight comes first, then the
    encounter's campfire, then `"carried"` for a light on a living member, including a spell. With no light the
    value is `"none"`. This is when [`GameSession.party_light`][osrlib.crawl.session.GameSession.party_light]
    reports the party unlit. Daylight counts only in a dungeon or on a wilderness hex. In town this may be
    `"none"` even at noon, so skip low-light warnings there. Older views read as `None`."""
    daytime: bool | None = None
    """Whether it's day by the game's hours of dawn and dusk, as
    [`GameSession.daytime`][osrlib.crawl.session.GameSession.daytime] reports it. On a wilderness hex or a level whose
    [`ExploredLevelView.light`][osrlib.crawl.views.ExploredLevelView.light] is `"open_sky"`, the party is lit by
    daylight while this is True unless darkness blocks it. The view doesn't show the hours of dawn and dusk.
    A `PlayerView` that osrlib 2.18.0 built has no `daytime`, and it validates with `None`."""
    mode: str
    """The session mode as a [`SessionMode`][osrlib.crawl.commands.SessionMode] serialized
    value: `"town"`, `"traveling"`, `"exploring"`, `"encounter"`, `"battle"`, `"tactical"`,
    `"game_over"`, `"victory"`, `"left"`, or `"returning"`. Read it to decide which commands to offer, because each
    mode accepts different commands."""
    explored: tuple[ExploredLevelView, ...]
    """The party's map, one entry per level it knows anything about."""
    dungeons: tuple[DungeonNameView, ...] = ()
    """The dungeons the party has entered, in adventure order."""
    expedition_open: bool = False
    """Whether a trip is still open. In `town`, offer [`EndExpedition`][osrlib.crawl.commands.EndExpedition]
    if this is true and [`party_fallen`][osrlib.crawl.views.PlayerView.party_fallen] is false.
    Settle before shopping to avoid reducing the treasure award. Older views default to `False`."""
    expedition_members: tuple[str, ...] = ()
    """IDs of present and waiting characters who took part in this trip, in the order they joined it.
    A waiting character keeps credit if they rejoin before settlement and survive. Empty between trips."""
    award_survivors: tuple[str, ...] = ()
    """Living participants in the party who would split a positive return award, in marching order.
    Empty between trips or under immediate XP awards. The party must recover from a fall before settling."""
    victory_pending: bool = False
    """Whether a concluding quest is complete and victory still awaits a safe return to a winning town
    with no trip open. A fallen party must also rescue one of the members who fell."""
    fallen_members: tuple[str, ...] = ()
    """IDs of those who fell and are still in the party, in marching order at the fall. Restoring one to
    life and flesh clears the fall. A later recruit can't do that. If `party_fallen` is true and the list
    is empty, nobody remains to rescue."""
    party_fallen: bool = False
    """Whether the party fell and has yet to rescue a member or use [`CarryOn`][osrlib.crawl.commands.CarryOn].
    Bringing the party to town or recruiting someone leaves this true. The party can't win while it's true.
    In town the party can't [set out][osrlib.crawl.commands.SetOut], enter a dungeon, settle a trip, or
    [rejoin][osrlib.crawl.commands.Rejoin] a member. Dungeon and wilderness placements return `party.fallen`.
    [`LeaveAdventure`][osrlib.crawl.commands.LeaveAdventure] gives up on the rescue. Older views default to `False`."""
    can_travel_to_town: bool = False
    """Whether the exploring party can use
    [`TravelToTown`][osrlib.crawl.commands.TravelToTown] from its current position. It's False away from the entrance
    cell, and False on it while the party can't walk, when the session refuses the command with
    `exploration.move.cannot_move`. It's always False on a setting's map, where the party takes the road with
    [`LeaveDungeon`][osrlib.crawl.commands.LeaveDungeon]."""
    door_targets: tuple[DoorTargetView, ...] = ()
    """The doors that a spell can name from where the party stands, one for each door on a side of the party's cell
    that the party knows of, in the order north, east, south, west. Offer them for a usage whose
    [`SpellModeView.accepts_doors`][osrlib.crawl.views.SpellModeView.accepts_doors] is true, such as *knock*'s, and
    send the chosen door's `ref`. An undiscovered secret door isn't listed, because the view shows it as a wall. It's
    filled while the session is exploring, when [`CastSpell`][osrlib.crawl.commands.CastSpell] casts the spell from
    memory and [`UseItem`][osrlib.crawl.commands.UseItem] reads it from a scroll, and in an encounter, when only a
    scroll read is legal. In an encounter, the doors here that stand open are also the ones that
    [`Evade.through`][osrlib.crawl.commands.Evade.through] can name. It's empty in a battle, whose declarations can't
    name a door, and in town. A `PlayerView` that osrlib 2.17.0 or earlier built validates with it empty."""
    features_here: tuple[str, ...] = ()
    """The handles that the feature commands accept in `feature_id` from where the party stands, in
    the order the current level's [`features`][osrlib.crawl.views.ExploredLevelView.features] lists
    them. The commands are [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure],
    [`InspectTreasure`][osrlib.crawl.commands.InspectTreasure], and
    [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap].

    Each entry is the [`MapFeatureView.id`][osrlib.crawl.views.MapFeatureView.id] of a treasure cache
    the party can reach: an authored or generated cache on the party's cell, or an authored cache
    that belongs to the whole of the area the party stands in. The session resolves a command's
    `feature_id` against the same caches, so a cache that isn't listed here is refused with
    `exploration.feature.unknown`. It's empty unless the session is exploring, because the commands
    are legal only then. A custom feature or a construction trick is never listed, because no
    command acts on one. A cache that the monsters the party met in the area are guarding is listed,
    with [`MapFeatureView.guarded`][osrlib.crawl.views.MapFeatureView.guarded] true, and the commands
    refuse it with `exploration.feature.guarded`. A lair hoard isn't listed until the area is resolved.

    A command can still refuse a listed cache for another reason. `TakeTreasure` refuses an emptied
    cache with `exploration.feature.emptied`, which
    [`MapFeatureView.emptied`][osrlib.crawl.views.MapFeatureView.emptied] tells you beforehand.
    `RemoveTreasureTrap` accepts only a cache whose
    [`trap_state`][osrlib.crawl.views.MapFeatureView.trap_state] is `"found"`. To take the goods
    dropped on the party's cell, send `"pile"`, when [`piles`][osrlib.crawl.views.PlayerView.piles]
    has an entry for the cell."""
    search_rejections: dict[str, dict[str, tuple[Rejection, ...]]] = {}
    """Why the session would refuse a [`Search`][osrlib.crawl.commands.Search] of the party's cell now, for each party
    member and each kind of search, keyed by [`MemberView.id`][osrlib.crawl.views.MemberView.id] and then by the
    [`Search.kind`][osrlib.crawl.commands.Search.kind] value: `"secret_doors"`, `"room_traps"`, and `"construction"`.

    Read it to leave a member out of your search menu for a kind, or to show the reason. Each value is a tuple of
    [`Rejection`][osrlib.core.validation.Rejection] models with the `code` and `params` that a `Search` of that kind
    by that member gets, from the same check the command makes. An empty tuple means that the session accepts it.
    The codes you'll meet are these:

    - `exploration.search.already_tried`, for a member who has searched this cell for this kind before. Each member
      searches a cell once for each kind. The refusal lifts on another cell, and a member's `"room_traps"` search of
      a cell comes back when the party discovers a secret door on one of the cell's sides.
    - `session.command.member_incapacitated`, for a member who is dead, paralysed, petrified, or asleep.
    - `session.command.member_confused`, for a member who is confused.
    - `exploration.action.requires_light`, for a member who can't see: the party has no light, and the member has no
      infravision or a darkness effect stops it.

    The check doesn't read what the cell hides, so a member's entry shows only that the member has searched here,
    never whether the search found anything or whether there was anything to find. The map has an entry for every
    party member, the dead included, and every kind while the session is in the `exploring` mode, and it's empty in
    every other mode, because the session refuses every `Search` there with `session.command.wrong_mode`. A
    `PlayerView` that osrlib 2.13.0 or earlier built validates with this map empty."""
    piles: dict[str, PileView]
    """Piles on dungeon cells the party has walked, keyed by [`cell_ref`][osrlib.crawl.dungeon.cell_ref].
    On the road, `piles.get("pile")` also returns the pile on the current hex or `None` if there isn't one.
    For map markers, use the addresses in [`ChartView.piles`][osrlib.crawl.views.ChartView.piles]."""
    effects: tuple[MemberEffectView, ...]
    """The active effects on party members, in ledger order. For a companion the referee controls,
    only [`LIGHT_EFFECT_KINDS`][osrlib.crawl.session.LIGHT_EFFECT_KINDS] appear here, including
    `continual_light`. Their other effects stay with the referee, as a monster's do."""
    spell_names: dict[str, str] = {}
    """The name of each visible spell with a definition, keyed by spell ID, such as
    `{"magic_missile": "Magic Missile"}`. Show these names, not the ids.

    Use the full ID from a member's [`spell_book`][osrlib.crawl.views.MemberView.spell_book],
    [`preparable_spells`][osrlib.crawl.views.MemberView.preparable_spells],
    [`learnable_spells`][osrlib.crawl.views.MemberView.learnable_spells] or
    [`memorized_spells`][osrlib.crawl.views.MemberView.memorized_spells]. IDs also appear on identified
    scrolls in [`inventory`][osrlib.crawl.views.MemberView.inventory], as an effect's
    [`kind`][osrlib.crawl.views.MemberEffectView.kind] when it matches a spell ID, and among a
    recruit's [`starting_spell_ids`][osrlib.crawl.views.RecruitClassView.starting_spell_ids].

    The view includes a name only if it shows the ID and the game has a definition.
    For example, `@mines/glow` has an entry if a member has it memorized, even though
    [`GameSession.effective_spells`][osrlib.crawl.session.GameSession.effective_spells] excludes
    spells from other adventures. If the only copy is on an unidentified scroll or in a
    referee-controlled companion's hidden book, the name stays hidden.

    For a copy prepared in reverse, show the name from `reversed_spell_names`."""
    reversed_spell_names: dict[str, str] = {}
    """The name of each spell's reverse, keyed by spell id, like `{"light_mu": "Darkness"}`, for every
    spell in `spell_names` that has one.

    Each value is the [`name`][osrlib.core.spells.ReversedForm.name] of the spell's
    [`reversed_form`][osrlib.core.spells.SpellTemplate.reversed_form], read from the same catalog as
    `spell_names`, so a spell the adventure bundles has the name its author gave the reverse. A spell
    that doesn't reverse has no entry.

    Show this name for an arcane caster's copy whose `reversed` is true in
    [`memorized_spells`][osrlib.crawl.views.MemberView.memorized_spells]. A divine caster prepares the
    normal form and chooses the form when casting, so every memorized copy of a reversible spell can be
    cast either way. To offer that choice, show both names."""
    spell_levels: dict[str, int] = {}
    """The level of each spell in `spell_names`, keyed by spell id, like
    `{"magic_missile": 1, "web": 2}`. Group a prepare or learn dialog by it, because a member's slots
    are counted per spell level, in
    [`MemberView.spell_slots`][osrlib.crawl.views.MemberView.spell_slots].

    Each value is the spell's [`level`][osrlib.core.spells.SpellTemplate.level], read from the same
    catalog as `spell_names`, so a spell the adventure bundles has the level its author gave it. A
    spell id belongs to exactly one spell list, like `light_mu` to the magic-user's and `light_c` to
    the cleric's, so each id has one level for every class that casts from its list, like the elf,
    who casts from the magic-user's list."""
    spell_ranges: dict[str, RangeSpec] = {}
    """How far each spell in `spell_names` reaches in its normal form, keyed by spell id.

    Each [`RangeSpec`][osrlib.core.spells.RangeSpec] starts with the range from
    [`SpellTemplate.range_spec_for`][osrlib.core.spells.SpellTemplate.range_spec_for]. On a wilderness hex, the view
    already triples the base feet and extra feet per level, except in a tactical battle. For example, `"magic_missile"`
    reaches 150 feet in a dungeon or on a grid, and otherwise 450 feet on a hex. Areas, touch and ranges already in
    yards stay unchanged. Use these values directly to offer only the targets a cast can reach.

    The session checks the range in a battle, where it measures the distance from the caster to the target's group,
    the caster's entry in that group's
    [`member_distance_feet`][osrlib.crawl.views.EncounterGroupView.member_distance_feet], or to a targeted party
    member where that member will stand once the round's moves are made. It refuses a target beyond the range with
    `magic.cast.out_of_range`. Outside a battle it checks no distance. The reach of each kind:

    - `feet` and `yards`: `feet`, with yards already converted.
    - `per_level`: `feet`, or 0 when it's `None`, plus `per_level_feet` times the caster's level, which is
      [`MemberView.level`][osrlib.crawl.views.MemberView.level]. A spell read from a scroll uses the lowest level
      that could cast it instead, whatever the reader's level.
    - `touch`: 5', the reach of a melee attack. In a battle, the session also refuses a touch spell on a monster with
      `battle.declaration.not_in_front_rank` when the caster isn't in the party's front rank toward the monster's
      group, and with `combat.attack.out_of_reach` when the monster is beyond melee reach.
    - `caster` and `special`: no distance that the session checks.

    It's read from the same catalog as `spell_names`, and every spell there has an entry. A `PlayerView` that
    osrlib 2.11.0 or earlier built validates with this map empty."""
    reversed_spell_ranges: dict[str, RangeSpec] = {}
    """How far each spell's reverse reaches, keyed by spell id, for every spell in `reversed_spell_names`, read the
    way `spell_ranges` is. A reverse can reach a different distance from the normal form: `spell_ranges["remove_fear"]`
    is touch, and `reversed_spell_ranges["remove_fear"]`, for *cause fear*, is 120 feet in a dungeon or on a
    grid, and otherwise 360 feet on a hex.
    A `PlayerView` that osrlib 2.11.0 or earlier built validates with this map empty."""
    spell_range_texts: dict[str, str] = {}
    """The range to display for each spell in `spell_names`, keyed by spell id, such as
    `{"remove_fear": "The caster or a creature touched"}`. On a hex outside a tactical battle, a range that triples
    appears in feet, such as `"450’"` for *magic missile*. Otherwise you get the printed
    [`range`][osrlib.core.spells.SpellTemplate.range]. For a `"special"` range such as *create food*'s
    `"Appears in the caster’s presence"`, this text is the only statement of the range.
    Every spell in `spell_names` has an entry.
    A `PlayerView` that osrlib 2.11.0 or earlier built validates with this map empty."""
    reversed_spell_range_texts: dict[str, str] = {}
    """The display range of each spell's reverse, keyed by spell id, for every spell in
    `reversed_spell_names`. It's the reverse's own [`range`][osrlib.core.spells.ReversedForm.range] when the reverse
    has one, and the spell's `range` otherwise. The view adjusts it as it does `spell_range_texts`.
    A `PlayerView` that osrlib 2.11.0 or earlier built validates with this map empty."""
    spell_modes: dict[str, tuple[SpellModeView, ...]] = {}
    """The usages of each spell in `spell_names`, in its normal form, keyed by spell id, as
    [`SpellModeView`][osrlib.crawl.views.SpellModeView] models in the order the form lists them. Build a cast dialog
    from them: each one has the key to send as the cast's mode, a label to show, and what the session checks of the
    cast's targets. For example, `spell_modes["light_mu"]` has the usages `illuminate`, `blind`, and `cancel`, labelled
    `"Conjure light"`, `"Blind a creature"`, and `"Cancel darkness"`.

    Every spell in `spell_names` has an entry, including visible spells from other adventures. A
    `PlayerView` that osrlib 2.11.0 or earlier built validates with this map empty."""
    reversed_spell_modes: dict[str, tuple[SpellModeView, ...]] = {}
    """The usages of each spell's reverse, keyed by spell id, for every spell in `reversed_spell_names`, as
    [`SpellModeView`][osrlib.crawl.views.SpellModeView] models in the order the reverse lists them. The reverse's keys
    can differ from the normal form's: `spell_modes["cure_light_wounds"]` has `heal` and `cure_paralysis`, and
    `reversed_spell_modes["cure_light_wounds"]` has `harm`. Send a key from here with `reversed` set.

    It's read from the same catalog as `spell_modes`. A spell that doesn't reverse has no entry, and a `PlayerView`
    that osrlib 2.11.0 or earlier built validates with this map empty."""
    item_names: dict[str, str] = {}
    """What to call one of each item whose id the view shows, keyed by that id, like
    `{"torch": "torch", "holy_water": "vial of holy water", "magic-item-0003": "potion"}`. Show these
    names, not the ids, and put a number or an article in front of one: "a torch". To word a count,
    like "6 torches", use `item_names_plural`.

    An item id appears in the view in four forms, and each is a key here:

    - The catalog id of a mundane stack, like `"holy_water"`, in a member's
      [`inventory`][osrlib.crawl.views.MemberView.inventory] and in a pile's
      [`contents`][osrlib.crawl.views.PileView.contents]. A carried stack uses the display name
      on its [`ItemInstance.template`][osrlib.core.items.ItemInstance.template]. For a pile, the
      game looks up the ID in [`GameSession.effective_equipment`][osrlib.crawl.session.GameSession.effective_equipment]
      and the equipment definitions from other adventures. A pile ID with no definition has no entry.
    - The instance id of a magic item, like `"magic-item-0003"`, in an inventory and in a pile.
      Until the party identifies the item, its name is the masked name the inventory shows, without
      the article: `"potion"`, `"curious device"`, or `"shield with a faint aura"`. So a cursed item
      and the item it passes for have the same name, and the name tells nothing the inventory
      doesn't. Once the item is identified, its name is the
      [`display_name`][osrlib.core.items.MagicItemTemplate.display_name] of its template in the magic
      item catalog, like `"potion of healing"`.
    - The template id of an identified magic item, like `"potion_of_healing"`, which the inventory
      shows once the item is identified, with the same name. A pile shows a magic item by its
      instance id alone, identified or not, so an identified item's template id is a key only while
      a member carries it. An unidentified item's template id is never a key.
    - The instance id of a gem or a piece of jewellery, like `"valuable-0007"`. Its name is its kind,
      `"gem"` or `"piece of jewellery"`. The players see everything else about it from the moment
      they take it, its own name and its value in gold pieces included, in the inventory's
      `valuables`. A piece that has a name of its own, like `"Prior's chain of office"`, has it in
      `valuable_names` under the same id, and what to call it in a sentence, like
      `"the Prior's chain of office"`, in `valuable_phrases`. Show the name in place of the kind in
      a list, and the phrase in place of the kind in a sentence.

    It names no item whose id the view doesn't show. The player-visible item events, like
    [`ItemAcquiredEvent`][osrlib.crawl.events.ItemAcquiredEvent], list items by the same ids, and
    each has its own `item_names` and `item_names_plural` for the ids it lists, and an event that can list
    a gem or a piece of jewellery has `valuable_names` and `valuable_phrases` as well. An event's names
    come from the same functions as these, so an event names an id as a view built when the event
    happened would. Read the event's names for an item the command used up, sold, or left behind on a trail,
    because the view you build after the command doesn't name it."""
    item_names_plural: dict[str, str] = {}
    """What to call two or more of each item in `item_names`, with the same keys, like
    `{"torch": "torches", "holy_water": "vials of holy water", "magic-item-0003": "potions"}`.

    Each value is the plural of the name in `item_names`: the template's
    [`display_name_plural`][osrlib.core.items.GearTemplate.display_name_plural], the plural of a
    masked name, like `"shields with a faint aura"`, or `"gems"` or `"pieces of jewellery"`. Use it
    with a count from a pile's [`contents`][osrlib.crawl.views.PileView.contents] or an inventory
    entry's `quantity`: "2 vials of holy water"."""
    valuable_names: dict[str, str] = {}
    """The own name of each gem and piece of jewellery that has one, keyed by its instance id, like
    `{"valuable-0007": "Prior's chain of office"}`. Show it as written in a list, such as an inventory
    row. To put the piece in a sentence, use its phrase in
    [`valuable_phrases`][osrlib.crawl.views.PlayerView.valuable_phrases], which has the article and
    the case: "Sam takes the Prior's chain of office." For an id that isn't a key, use the kind in
    `item_names`, with an article: "Sam takes a gem."

    A piece has a name of its own when its `name` is neither empty, nor only whitespace, nor the
    plain name that treasure generation gives its kind, `"Gem"` for a gem or `"Jewellery"` for a piece
    of jewellery. Spaces around the name don't count. So a piece an
    adventure places in a cache with a named [`ValuableSpec`][osrlib.crawl.dungeon.ValuableSpec] is a
    key, and neither a piece the session rolls on the treasure tables nor a placed piece whose `name`
    is empty is a key.

    The keys are the instance ids of those pieces in the members'
    [`inventory`][osrlib.crawl.views.MemberView.inventory] `valuables` and in the
    [`contents`][osrlib.crawl.views.PileView.contents] of the known piles. Each value is the name that
    the inventory's `valuables` give the piece, without any spaces around it, and the string at the
    same place in the pile's [`items`][osrlib.crawl.views.PileView.items]. A piece in a pile the party
    doesn't know, or in a cache the party hasn't emptied, isn't a key, as it isn't one in `item_names`.
    Every key here is also a key in `item_names`.

    The player-visible item events that can list a piece, such as
    [`TreasureSoldEvent`][osrlib.crawl.events.TreasureSoldEvent], have their own `valuable_names` and
    `valuable_phrases` for the pieces they list, from the same function as this map and `valuable_phrases`. Read them
    for a piece the command sold, a referee removed, or a member dropped while fleeing, because the view you build after
    the command doesn't name it."""
    valuable_phrases: dict[str, str] = {}
    """What to call each piece in `valuable_names` in the middle of a sentence, with its article and its case, keyed
    by the same instance id, like `{"valuable-0007": "the abbot's seal ring", "valuable-0008": "a silver altar
    candlestick", "valuable-0009": "Ossor's Eye"}`. Use it as written in a sentence: "Wren takes a silver altar
    candlestick." Use `valuable_names` in a list, such as an inventory row.

    The keys are exactly the keys of `valuable_names`, for a piece in a member's
    [`inventory`][osrlib.crawl.views.MemberView.inventory] and for a piece in a known pile alike. Each value is the
    piece's [`phrase`][osrlib.core.items.ValuableInstance.phrase] when it has one. Otherwise osrlib makes the phrase
    from the name. A name whose first word is "the", "a", or "an", in any case, keeps its words with that first word in
    lowercase, so `"The abbot's seal ring"` becomes `"the abbot's seal ring"`. Any other name has its first character in
    lowercase and the indefinite article in front, "an" before `a`, `e`, `i`, `o`, or `u`, with or without an accent,
    and "a" otherwise, so `"Silver altar candlestick"` becomes `"a silver altar candlestick"` and `"Eye of Ossor"`
    becomes `"an eye of Ossor"`. Only that first character changes case. A phrase that's only whitespace counts as no
    phrase, and no value here has spaces around it.

    A piece from a save that osrlib 2.9.0 wrote has no phrase, so the view makes its phrase from its name, and every
    key of `valuable_names` is a key here. A `PlayerView` that osrlib 2.9.0 built, such as a stored feed entry, has no
    `valuable_phrases`, and it validates with this map empty. For such a view, word each name in `valuable_names`
    yourself."""
    fatigued: bool
    """Whether any member is fatigued."""
    exhausted: bool
    """Whether any member is exhausted."""
    deprivation: dict[str, dict[str, int]]
    """Food and water deprivation, keyed by character id, each value containing
    `food_days` and `water_days`. A member with no deprivation on either track is left
    out, so an empty dict means the party has been eating and drinking. A companion the
    referee controls is left out too, because their days without food state what their pack
    holds, as their own provisions events do."""
    journal: tuple[JournalEntry, ...]
    """The session journal, the players' record of the adventure, in the order the entries were
    written. Each entry has the clock time when it was written. The record of which triggers
    fired, and the referee's notes, stay out."""
    quests: tuple[QuestView, ...]
    """The active and failed quests, in the order the adventure lists them, each with its
    [`status`][osrlib.crawl.views.QuestView.status]. A quest the party hasn't taken on yet is left out. A completed
    quest leaves the list, and the journal still contains every entry it added. A failed quest stays in the list for
    the rest of the game, so the players can see it's lost.

    A client that doesn't read `status` shows a failed quest as if it were active. Check for `"active"` where you
    list what the party can still do."""
    encounter: EncounterView | None = None
    """The current encounter or battle's public state, or `None` when the party is not in
    one."""
    supplies: SuppliesView | None = None
    """How long the party's light and food will last, and who has no water, as a
    [`SuppliesView`][osrlib.crawl.views.SuppliesView]. The session always fills it in.

    A `PlayerView` that osrlib 2.10.0 built, such as a stored feed entry, has no `supplies`, and it validates with
    `supplies` set to `None`, so such a view has no supplies summary to show."""
    take_items_rejections: dict[str, dict[str, tuple[Rejection, ...]]] = {}
    """Why the session would refuse a [`TakeItems`][osrlib.crawl.commands.TakeItems] now, for each pair of party
    members, keyed by the member the goods would come from and then by the member who would take them, each by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id], in marching order.

    Read it on a member's character sheet to offer "take" only to the members who can take from that member, and to
    show the reason to the others. Each value is a tuple of [`Rejection`][osrlib.core.validation.Rejection] models
    with the `code` and `params` that a `TakeItems` from that member by that taker gets, from the same check the
    command makes. An empty tuple means that the session accepts the pair. The check is of the two members, not of
    the goods, so an accepted pair can still be refused for an item with `exploration.item.not_carried`, or with
    `items.curse.stuck` for a cursed item whose curse has been revealed. The codes you'll meet are these:

    - `exploration.take.source_able`, for every taker, under a member who can act. That member hands goods over
      with [`GiveItems`][osrlib.crawl.commands.GiveItems] instead.
    - `exploration.take.source_petrified`, for every taker who can act, under a member who has been turned to stone.
    - `session.command.member_incapacitated`, for a taker who is dead, paralysed, petrified, or asleep. This check
      comes first, so a taker who can't act gets it under every member.
    - `session.command.member_confused`, for a taker who is confused, under every member.

    Each member has an entry, the dead included, and each entry lists every other member. A member never takes from
    themself, so a member isn't a key of their own entry. The map is filled in the `town`, `traveling`, `exploring`, and
    `encounter` modes. It's empty otherwise because the game refuses every `TakeItems` there with
    `session.command.wrong_mode`. A `PlayerView` that osrlib 2.16.0 or earlier built validates with this map
    empty."""
    wake_member_rejections: dict[str, dict[str, tuple[Rejection, ...]]] = {}
    """Why the session would refuse a [`WakeMember`][osrlib.crawl.commands.WakeMember] now, for each pair of party
    members, keyed by the sleeper and then by the member who would wake them, each by
    [`MemberView.id`][osrlib.crawl.views.MemberView.id], in marching order.

    Read it on a member's character sheet to offer "wake" only where the session accepts it. Each value is a tuple of
    [`Rejection`][osrlib.core.validation.Rejection] models with the `code` and `params` that a `WakeMember` of that
    sleeper by that member gets, from the same check the command makes. An empty tuple means that the session
    accepts the pair. The waker's checks come first, so a member who can't act gets the same refusal under every
    sleeper, such as `session.command.member_incapacitated`. Under a member who can act, every waker who can act gets
    `exploration.wake.not_asleep`.

    Each member has an entry, the dead included, and each entry lists every other member. The map is filled in the
    `town`, `traveling`, `exploring`, and `encounter` modes. It's empty otherwise because the game refuses every
    `WakeMember` there with `session.command.wrong_mode`. In a battle, a `wake` declaration's rejections come from
    [`preview_battle_round`][osrlib.crawl.battle.preview_battle_round]. A `PlayerView` that osrlib 2.18.0 or earlier
    built validates with this map empty."""


class ExplorationCounters(_Model):
    """The exploration counters a session keeps between commands: distance, rest, wandering, noise, sleep, food.

    You get one from [`RefereeView.exploration`][osrlib.crawl.views.RefereeView.exploration]. These
    are the counters [`GameSession`][osrlib.crawl.session.GameSession] keeps as attributes, under the
    same names, split across the party and adventure states. They're for the referee, and none
    of them reaches [`PlayerView`][osrlib.crawl.views.PlayerView], which reports the party's fatigue,
    exhaustion, and deprivation as yes-or-no status instead.
    """

    model_config = ConfigDict(frozen=True)

    odometer_thirds: int
    """How far the party has walked during the current turn, in thirds of a foot. When it reaches three
    times the party's exploration rate, the clock advances one turn and this resets to zero."""
    turns_since_rest: int
    """Turns since the party last rested. The fatigue rule counts these, and a
    [`Rest`][osrlib.crawl.commands.Rest] resets them."""
    wandering_counter: int
    """Turns since the last wandering-monster check. Reaching the level's interval fires the check and
    resets this to zero."""
    noise_since_check: bool
    """Whether the party has made noise since the last wandering check. Every attempt to force a door
    makes noise, whether or not the door opens. Noise raises the next check's chance by 1 in 6, and
    the check clears it. On a level that runs no checks, forcing a door doesn't set it."""
    sleep_count: int
    """How many nights or days the party has slept through. Preparing spells needs a sleep the caster
    has not already prepared from."""
    last_prepared_sleep: dict[str, int]
    """The `sleep_count` at which each caster last prepared spells, keyed by character id. The session
    uses it to allow one preparation per sleep."""
    alerted_areas: tuple[str, ...]
    """The keyed areas whose monsters have been alerted, as `"{dungeon}:{level}:{area}"` references.
    Monsters that heard the party coming are not surprised when it walks in."""
    heard_areas: tuple[str, ...]
    """The keyed areas the party has heard something in, as `"{dungeon}:{level}:{area}"` references.
    A party that knows what stands behind the door is not surprised by it."""
    provisions_day: int
    """How many whole game days of food and water the session has charged the party for, counting from
    the start of the session. Each time the clock passes into a new day, the session charges the
    party for the day and adds one to this."""


class _OutdoorAttack(MonsterAttack):
    """A referee's copy of an attack can reach 1,000 yards. The authored limit stays at 1,000 feet."""

    range_feet: int | None = Field(default=None, ge=1, le=3000)
    """The attack's reach outdoors in feet, or None for melee."""


class _OutdoorRoutine(AttackRoutine):
    """An attack routine with the ranges the referee sees outdoors."""

    attacks: tuple[_OutdoorAttack, ...] = Field(min_length=1)
    """The attacks in the routine."""


class _OutdoorTemplate(MonsterTemplate):
    """A monster's stat block at wilderness scale."""

    attacks: tuple[_OutdoorRoutine, ...] = ()
    """The monster's attack routines."""


class _OutdoorMonster(MonsterInstance):
    """A copy for the referee when a missile's outdoor range exceeds the limit for authored attacks."""

    template: _OutdoorTemplate
    """The monster's stat block with its outdoor movement and ranges."""


class RefereeView(_Model):
    """A flat snapshot of what the referee can see.

    Get one from [`GameSession.view`][osrlib.crawl.session.GameSession.view] with
    `Visibility.REFEREE`, or from [`build_referee_view`][osrlib.crawl.views.build_referee_view]. Use
    it where players can't see it: as the context an LLM referee reasons over, in a debugging panel,
    or in a test that checks state a player may not see. Never send it to a player's client, and draw
    nothing a player sees from it. [`PlayerView`][osrlib.crawl.views.PlayerView] is for that.

    Read `view.monsters[0].current_hp` for the first monster's hit points or `view.flags`
    for the current flags. The JSON dump has the same flat layout as the view. To resume play,
    store the nested document from [`save_game`][osrlib.persistence.save_game]. The view
    omits the master seed, stream positions, player-handle key, and the mapping in
    [`GameSession.player_effect_ids`][osrlib.crawl.session.GameSession.player_effect_ids].

    Use [`feature_handles`][osrlib.crawl.views.RefereeView.feature_handles] to look up the
    handles players see without exposing the key. Check
    [`clear_member_condition_rejections`][osrlib.crawl.views.RefereeView.clear_member_condition_rejections]
    to decide which conditions the referee can clear.

    Build a fresh view after each command. The view is frozen, so
    rebinding `view.flags` raises while `view.flags["key"] = 1` changes only the view's copy.
    The view shares frozen records such as commands, events, and journal entries with the game
    and copies raw event dictionaries.
    """

    model_config = ConfigDict(frozen=True)

    ruleset: Ruleset
    """The options this session plays under, as a [`Ruleset`][osrlib.core.ruleset.Ruleset], whose
    flags turn the optional rules on and off."""
    party: Party
    """The party, as a [`Party`][osrlib.crawl.party.Party] of full
    [`Character`][osrlib.core.character.Character] sheets in marching order, the dead included. Every
    number is here, the spell book and the true names of magic items among them, so render a player's
    sheet from [`PlayerView.party`][osrlib.crawl.views.PlayerView.party] instead, which masks what
    the party has not identified. The party's [`retainers`][osrlib.crawl.party.Party.retainers] and
    [`companions`][osrlib.crawl.party.Party.companions] records are here whole, each retainer's loyalty score
    included, which no player view contains."""
    journey: Journey | None = Field(default=None, exclude_if=lambda value: value is None)
    """A private copy of [`PartyState.journey`][osrlib.crawl.states.PartyState.journey] for the referee.

    Read `at` for the true position, `reckoned` for a lost party's estimate and `day.veer` for the day's error
    once rolled. [`check`][osrlib.crawl.states.Journey.check] gives the private schedule of wilderness encounters.
    The full map is in `adventure.setting`. Never use these fields to correct the players' chart.
    Without a map, `journey` is `None` and the serialized view omits it."""
    away: tuple[MemberRecord, ...] = ()
    """Copies of the full [`MemberRecord`][osrlib.crawl.states.MemberRecord] entries in
    [`PartyState.away`][osrlib.crawl.states.PartyState.away], in departure order. The records show the
    characters as they left and include referee secrets. Empty if nobody is away."""
    adventure: Adventure
    """The whole adventure document, as an [`Adventure`][osrlib.crawl.adventure.Adventure]: the town, the
    dungeons with their complete geometry and keyed areas, the triggers, and the quests. It is the map
    with nothing hidden, so draw the party's map from
    [`PlayerView.explored`][osrlib.crawl.views.PlayerView.explored] instead. The document is frozen and
    the view copies it even so, because the tree under it contains dicts you can edit in place, the
    town's travel turns and each level's edges among them."""
    mode: SessionMode
    """The [`SessionMode`][osrlib.crawl.commands.SessionMode] the session is in. The mode sets which
    commands the session accepts right now."""
    clock_rounds: int
    """Elapsed rounds on the party's clock, including earlier adventures."""
    allocator: IdAllocator
    """The party's [`IdAllocator`][osrlib.core.monsters.IdAllocator]. Each `<kind>-NNNN` ID continues
    the count for that kind across adventures."""
    ledger: EffectsLedger
    """The active effects, as an [`EffectsLedger`][osrlib.core.effects.EffectsLedger]: spells running,
    conditions, a torch burning down, each with the round it expires at. It includes the effects
    attached to dungeon cells as well as the ones on members, and the true duration of a potion's
    effect, which the players aren't allowed to know."""
    dungeon_state: DungeonState
    """What the session has recorded on top of the adventure's map during play, as a
    [`DungeonState`][osrlib.crawl.dungeon.DungeonState]: where the party stands, the cells it has walked
    and seen, door state, found and sprung traps, drop piles, and generated caches."""
    monsters: tuple[MonsterInstance | _OutdoorMonster, ...]
    """Every monster spawned this session, as [`MonsterInstance`][osrlib.core.monsters.MonsterInstance] values in the
    order they were spawned, the defeated ones included, so a later event can still refer to them. Their hit points and
    other statistics are here. On a wilderness hex, except in a tactical battle, the templates in this view already show
    outdoor movement rates and ranges in feet. For example, a missile attack authored at 1,000 feet reaches 3,000 feet
    here. The players see monsters only as [`EncounterGroupView`][osrlib.crawl.views.EncounterGroupView] values."""
    npcs: tuple[Character, ...]
    """The NPC adventurers in play, as [`Character`][osrlib.core.character.Character] sheets in the order
    they joined. They are characters rather than monsters, and they fight by the same rules as the party."""
    flags: dict[str, str | int | bool]
    """The session flags: the key-value store that [`SetFlag`][osrlib.crawl.commands.SetFlag] writes and
    an adventure's triggers, quests, and door and exit conditions read. Flags are part of the
    adventure's hidden rules, so no flag ever reaches a player view."""
    flag_rounds: dict[str, int]
    """The round of each flag's most recent write, keyed by flag, as
    [`GameSession.flag_rounds`][osrlib.crawl.session.GameSession.flag_rounds] records it. A
    [`TimeElapsedPattern`][osrlib.crawl.triggers.TimeElapsedPattern] with a `since_flag` counts its turns from it. Like
    the flags, it never reaches a player view."""
    fired_triggers: tuple[str, ...]
    """The ids of the triggers that have fired, in the order they first fired. Use it to check whether a
    trigger has fired before. It's for the referee only. The players learn what a trigger did from the
    journal entry it added, if any."""
    journal: tuple[JournalEntry, ...]
    """The journal, as [`JournalEntry`][osrlib.crawl.states.JournalEntry] values in the order they were
    written. The players see the same list, and you read it for them from
    [`PlayerView.journal`][osrlib.crawl.views.PlayerView.journal]."""
    joined_characters: dict[str, str] = {}
    """The member each of the adventure's [`characters`][osrlib.crawl.adventure.Adventure.characters] became when
    they joined, keyed by the character's id, as
    [`GameSession.joined_characters`][osrlib.crawl.session.GameSession.joined_characters] records it. An entry
    stays after the member leaves or dies. Read it to find the companion an authored id refers to. No player view
    contains it, because the ids are the author's. Empty in a game no character has joined, and then the view's JSON
    dump leaves the key out. A view built by osrlib 2.33.0 or earlier, which lacks the field,
    parses with it empty."""
    held_commands: tuple[Annotated[JoinParty | LeaveParty | PlaceParty, Field(discriminator="command_type")], ...] = ()
    """Pending companion changes and returns to town, in the order received.
    [`HoldUntilEncounterEnds`][osrlib.crawl.commands.HoldUntilEncounterEnds] queues these commands until
    no encounter is open. Only the referee can see the list. Empty while nothing is held, and then the
    view's JSON dump leaves the key out. A view built by osrlib 2.33.0 or earlier parses with it
    empty."""
    winning_quests: tuple[str, ...] = ()
    """Active quest IDs in adventure order whose completion now would call for immediate victory.
    This includes a win on return when the party is already home with no trip open. If completing a quest
    closes a fight, the party must still survive the closing turn. Rewards and triggers can change the outcome.
    Omitted from JSON when empty."""
    quests: dict[str, QuestState]
    """The state of every quest in the adventure, as [`QuestState`][osrlib.crawl.states.QuestState]
    values keyed by quest id, in the order the adventure lists them. It includes the inactive and
    completed quests as well as the active and failed ones, and every objective, revealed or hidden. The players'
    version is [`PlayerView.quests`][osrlib.crawl.views.PlayerView.quests]."""
    listener_state: dict[str, dict]
    """Each registered listener's state, keyed by the listener's `key`, as that listener's `handle`
    returned it. The session stores it and never reads it, so the listener decides what it means."""
    death_records: dict[str, DeathRecord]
    """When and how each dead party member died, as [`DeathRecord`][osrlib.crawl.states.DeathRecord]
    values keyed by character id. When the engine resolves *raise dead*, it reads the day count from
    here, and for *neutralize poison*, the round window."""
    defeated_monsters: tuple[DefeatedMonsterRecord, ...]
    """The creatures defeated since the last experience award, as
    [`DefeatedMonsterRecord`][osrlib.crawl.states.DefeatedMonsterRecord] values in the order the engine recorded them.
    [`GameSession.award_adventure_xp`][osrlib.crawl.session.GameSession.award_adventure_xp] adds up their
    `xp` and clears the list."""
    deprivation: dict[str, DeprivationState]
    """The food and water counts, as [`DeprivationState`][osrlib.crawl.states.DeprivationState] values
    keyed by character id. There's one for each member the session has charged for food and water at
    the start of a new day, including members whose counts are zero.
    [`PlayerView.deprivation`][osrlib.crawl.views.PlayerView.deprivation] reports the same counts, but
    only for members whose counts aren't zero."""
    hiring: HiringState = Field(default_factory=HiringState)
    """An independent copy of [`GameSession.hiring`][osrlib.crawl.session.GameSession.hiring], including full
    applicant sheets, employer reputations, ill will, and departed candidates. The
    [`HiringState`][osrlib.crawl.hiring.HiringState] fields are frozen. Its lists and dictionary are ordinary copies.
    The JSON dump omits `hiring` when empty. Show players only
    [`PlayerView.town_applicants`][osrlib.crawl.views.PlayerView.town_applicants] for the applicants."""
    town_recruit: AbilityScoreRolls | None = None
    """The ability scores of the recruit waiting in town, as
    [`GameSession.town_recruit`][osrlib.crawl.session.GameSession.town_recruit] describes, or `None` when nobody
    waits. The players' version, with the choices each class asks for, is
    [`PlayerView.town_recruit`][osrlib.crawl.views.PlayerView.town_recruit]. The view omits it from its dump
    while it's `None`."""
    treasure_snapshot_cp: int | None
    """The trip's adjusted starting treasure in copper pieces, or `None` between trips.
    Recovering drops from earlier trips increases this value. See
    [`GameSession.treasure_snapshot_cp`][osrlib.crawl.session.GameSession.treasure_snapshot_cp]."""
    adventure_wages_cp: int = 0
    """The retainers' wages the party has paid since it left town, in copper pieces, which the return award and
    the retainers' shares add back to the treasure gain. The view's dump leaves it out while it's 0."""
    treasure_baselines_cp: dict[str, int] = {}
    """What each member brought on the delve under way, in copper pieces, by member id, as
    [`GameSession.treasure_baselines_cp`][osrlib.crawl.session.GameSession.treasure_baselines_cp] describes. A
    member who leaves takes no more than this off `treasure_snapshot_cp`. It's empty when no trip is open, and then
    the view's dump leaves it out."""
    exploration: ExplorationCounters
    """The exploration counters, as [`ExplorationCounters`][osrlib.crawl.views.ExplorationCounters]:
    distance walked, turns since a rest, turns since a wandering check, noise, sleep, and food."""
    encounter: EncounterState | None
    """The encounter under way, as an [`EncounterState`][osrlib.crawl.encounter.EncounterState], or `None` when nothing
    is happening. It contains each group's monster ids, its distance, the stance the reaction roll settled, and any
    chase in progress. In a tactical battle, the distances are the ones from when the grid opened, so read positions and
    approaching groups from `battle.grid`. The players' reading of the same encounter is
    [`PlayerView.encounter`][osrlib.crawl.views.PlayerView.encounter]."""
    battle: BattleState | None
    """The battle under way, as a [`BattleState`][osrlib.crawl.battle.BattleState], or `None` outside
    one. It contains the round number and the state that persists from round to round,
    including who fired a weapon that needs reloading last round."""
    command_log: tuple[SerializeAsAny[Command], ...]
    """Every accepted command, in order, each one the [`Command`][osrlib.crawl.commands.Command]
    subclass it was issued as, so its fields are there to read. Refused commands are absent, because
    they changed nothing, and [`replay_game`][osrlib.persistence.replay_game] re-executes this list from
    the master seed to rebuild the session."""
    event_log: tuple[SerializeAsAny[Event] | dict, ...]
    """Everything that has happened, in order, each entry the [`Event`][osrlib.core.events.Event]
    subclass that was emitted, including the referee-visibility events a player never sees. An entry
    restored from a save whose event type this library has no class for stays the raw mapping it
    arrived as, so check for a `dict` before reading an entry's attributes."""
    feature_handles: dict[str, str] = {}
    """The player handle of every feature in the session, keyed by the reference the save uses for
    the feature. An authored feature's key is `"{dungeon}:{level}:{feature id}"`, the form in
    [`DungeonState.emptied_caches`][osrlib.crawl.dungeon.DungeonState.emptied_caches] and
    [`DungeonState.found_traps`][osrlib.crawl.dungeon.DungeonState.found_traps], and every feature the
    adventure authors has one, on a level or in an area, found or not. The key of a feature of the town is
    `"town:{feature id}"` without a map and `"town:{town id}:{feature id}"` on a map. A generated cache's key is its
    id in [`DungeonState.generated_caches`][osrlib.crawl.dungeon.DungeonState.generated_caches], like
    `"cache-0001"`. Every cache that the session rolled or that [`load_game`][osrlib.persistence.load_game]
    restored has one, including a lair cache the players can't see yet. A cache you write into
    `DungeonState.generated_caches` yourself on a cell that doesn't exist has none.

    Each value is the [`MapFeatureView.id`][osrlib.crawl.views.MapFeatureView.id] that the player view
    shows for the feature once the party knows it. Use it to show a referee the feature the players
    see, and to send the same `feature_id` they do. The save doesn't contain this field:
    the session derives each handle from the player-handle key, and neither view contains the key.
    The session removes a generated cache when the party takes it, and its entry leaves with it."""
    clear_member_condition_rejections: dict[str, dict[str, tuple[Rejection, ...]]] = {}
    """Condition checks for [`ClearMemberCondition`][osrlib.crawl.commands.ClearMemberCondition], for
    each party member and each condition the member has, keyed by [`MemberView.id`][osrlib.crawl.views.MemberView.id]
    and then by the [`Condition`][osrlib.core.effects.Condition] value, like `"paralysed"`.

    Check the mode first. In `returning`, the game refuses the command with `session.command.wrong_mode`
    regardless of the condition checks. In every other mode, offer to clear a condition when its tuple is empty.
    Each value is a tuple of [`Rejection`][osrlib.core.validation.Rejection] models with the `code` and
    `params` that a `ClearMemberCondition` of that condition on that member gets, from the same check the command
    makes. An empty tuple means that the session accepts it and ends the effect the referee set with
    [`SetMemberCondition`][osrlib.crawl.commands.SetMemberCondition]. The code you'll meet is
    `party.condition.not_set` with the `reason` param `other_cause`, for a condition that only another cause gives the
    member, such as a spell, a monster, or a trap. The rules' cures end those.

    A member's entry covers the conditions the member has now that the command accepts, the ones in
    [`REFEREE_CONDITIONS`][osrlib.crawl.commands.REFEREE_CONDITIONS], in the order the member gained them. A condition
    the command doesn't accept, such as `dead`, has no key, because constructing the command with it fails validation.
    A condition the member doesn't have has no key either, and the command refuses it with `party.condition.not_set`
    and the `reason` param `not_held`. When the referee set a condition and another cause gives it too, its value is
    an empty tuple: the command ends the referee's effect, and the member keeps the condition from the other cause, as
    the member's `conditions` show afterwards. Every member has an entry, the dead included, in marching order, and
    the entry of a member who has none of these conditions is empty. The game builds this map in every
    mode. Like `feature_handles`, this field isn't in the save. The game derives it from the
    party and the effects when it builds the view. A `RefereeView` that osrlib 2.18.0 built validates with this map
    empty."""

    @model_serializer(mode="wrap")
    def _omit_empty_groups(self, handler: SerializerFunctionWrapHandler):
        # Omit empty fields independently so existing referee clients see the same keys.
        dumped = handler(self)
        if self.hiring.is_empty:
            dumped.pop("hiring", None)
        if not self.joined_characters:
            dumped.pop("joined_characters", None)
        if not self.held_commands:
            dumped.pop("held_commands", None)
        if not self.winning_quests:
            dumped.pop("winning_quests", None)
        if self.town_recruit is None:
            dumped.pop("town_recruit", None)
        if not self.adventure_wages_cp:
            dumped.pop("adventure_wages_cp", None)
        if not self.treasure_baselines_cp:
            dumped.pop("treasure_baselines_cp", None)
        return dumped


def _view_bands(ranges: MissileRanges, scale: Literal[1, 3]) -> MissileRanges:
    """Scale range limits while preserving the short minimum and any overlap between bands."""
    if scale == 1:
        return ranges

    def band(current: RangeBand, previous: RangeBand | None = None) -> RangeBand:
        start = current.min_feet
        if previous is not None:
            # Authors can also supply overlapping bands.
            start = _scaled_feet(start - 1, scale) + 1 if start == previous.max_feet + 1 else _scaled_feet(start, scale)
        return RangeBand(min_feet=start, max_feet=_scaled_feet(current.max_feet, scale))

    return MissileRanges(
        short=band(ranges.short),
        medium=band(ranges.medium, ranges.short),
        long=band(ranges.long, ranges.medium),
    )


def _view_template(stack: ItemInstance, scale: Literal[1, 3]):
    """Show a weapon or flask with the ranges the battle uses, leaving the catalog intact."""
    template = stack.template
    if scale != 1:
        if isinstance(template, WeaponTemplate) and template.missile_ranges is not None:
            return template.model_copy(update={"missile_ranges": _view_bands(template.missile_ranges, scale)})
        if isinstance(template, GearTemplate) and template.combat and template.combat.missile_ranges:
            facet = template.combat.model_copy(
                update={"missile_ranges": _view_bands(template.combat.missile_ranges, scale)}
            )
            return template.model_copy(update={"combat": facet})
    return template


def _masked_magic_item(instance: MagicItemInstance, scale: Literal[1, 3] = 1) -> dict:
    """One magic item as the player sees it, masked until identified.

    An unidentified item shows its category display name, and an enchanted arm shows one unit of
    its base instead, as in "a sword with a faint aura" or "an arrow with a faint aura", the
    concession made because *detect magic* exists. A display string built from that base weapon
    already includes the weapon's name, so the unidentified item also shows the `qualities` of
    the mundane weapon underneath it, exactly as an identified one does, and its `missile_ranges`
    when the rules give that weapon ranges. A weapon with no printed ranges, a sword among them,
    gets the `qualities` key and no `missile_ranges` key at all. Every magic staff reads "a
    staff", and every one is a mundane staff underneath, so the display is the name of the weapon
    and every staff shows the staff's `qualities`. A wand or other item whose display comes from its category shows
    neither field, because the display isn't the name of a weapon and the fields would single
    the item out among the items that show the same string.

    The same entries show the mundane weapon's id as `base_item_id`, so a client can match an unidentified bow to
    the ammunition it fires. Enchanted ammunition shows its mundane ammunition's id as `base_item_id` and the
    weapons that fire it as `fired_by`.

    These fields are rulebook facts about the weapon the display string already includes,
    not facts about the enchantment, and they let you tell a melee declaration from a missile
    one. Without them an enchanted dagger is unclassifiable where a plain dagger is not. An
    identified item shows its true name, its id, whether it's cursed (`cursed`), and whether the
    curse holds its bearer now (`stuck`), and it shows the weapon facts whenever a weapon underlies
    it, because the item's true name is already shown. The bonus, the curse, the template id, and
    the name stay hidden until identified, and charges, sentience, and per-item state never appear at any identification
    level, because by the rules as written charges are undiscoverable.
    """
    from osrlib.core.combat import attack_facet

    template = magic_item_template(instance)
    facet = attack_facet(instance)
    if instance.identified:
        payload = {
            "instance_type": "magic_item",
            "instance_id": instance.instance_id,
            "template_id": instance.template_id,
            "name": template.name,
            "quantity": instance.quantity,
            "identified": True,
            "cursed": template.cursed,
            "stuck": instance.cursed_revealed,
        }
        if _spell_scroll(template):
            payload["spells"] = list(_scroll_spells(instance))
    else:
        display = _with_article(_masked_names(instance)[0])
        if template.category in _MASKED_CATEGORY_NAMES and template.category is not MagicItemCategory.STAFF:
            # The display came from the category table, not the base weapon, so
            # attaching weapon facts here would single this one item out among the items in its
            # category that show the same string. "A staff" is the name of the weapon under every staff.
            facet = None
        payload = {
            "instance_type": "magic_item",
            "instance_id": instance.instance_id,
            "display": display,
            "quantity": instance.quantity,
            "identified": False,
        }
    if facet is not None:
        payload["base_item_id"] = instance.base_item_id or template.base_item_id
        payload["qualities"] = [quality.value for quality in facet.qualities]
        if facet.missile_ranges is not None:
            payload["missile_ranges"] = _view_bands(facet.missile_ranges, scale).model_dump(mode="json")
    ammunition = _ammunition_base(instance)
    if ammunition is not None:
        payload["base_item_id"] = ammunition.id
        payload["fired_by"] = list(ammunition.fired_by)
    return payload


def _spell_scroll(template) -> bool:
    """Whether a magic item is a scroll of spells, the kind `UseItem` reads a spell from.

    It decides as the battle's scroll check does: a scroll with a `spell_count`, no curse, and no effect of its own,
    such as a ward's.
    """
    return (
        template.category is MagicItemCategory.SCROLL
        and not template.cursed
        and template.effect is None
        and "spell_count" in template.params
    )


def _masked_instance(instance, scale: Literal[1, 3]) -> dict:
    """One item as the player sees it: a magic item masked, a mundane item as it serializes.

    A plain ammunition stack's template shows the `fired_by` that the battle reads (see `_ammunition_template`), so a
    stack from a save written before `fired_by` existed lists the weapons that fire it.
    """
    if isinstance(instance, MagicItemInstance):
        return _masked_magic_item(instance, scale)
    if scale != 1:
        instance = instance.model_copy(update={"template": _view_template(instance, scale)})
    payload = instance.model_dump(mode="json")
    ammunition = _ammunition_template(instance)
    if ammunition is not None:
        payload["template"]["fired_by"] = list(ammunition.fired_by)
    return payload


def _one_in_hand(instance, scale: Literal[1, 3]) -> dict:
    """One item a companion the referee controls has in hand or on, as the players see it: a single unit.

    A stack can sit in a hand whole, such as the torches an `EquipItem` takes, so the stack's `quantity` would state how
    many the pack holds. The players see the item the companion holds, so the view says one of it, whatever the stack.
    """
    payload = {**_masked_instance(instance, scale), "quantity": 1}
    if "template" in payload:
        # What a letter or an inscription says is for whoever carries it, and the players don't see this pack.
        payload["template"].pop("description", None)
    return payload


def _masked_inventory(member, scale: Literal[1, 3]) -> dict:
    """The inventory as the player sees it: valuables exact, magic items masked."""
    inventory = member.inventory
    return {
        "items": [_masked_instance(instance, scale) for instance in inventory.items],
        "purse": inventory.purse.model_dump(mode="json"),
        "valuables": [valuable.model_dump(mode="json") for valuable in inventory.valuables],
        "worn_armour": _masked_instance(inventory.worn_armour, scale) if inventory.worn_armour is not None else None,
        "shield": _masked_instance(inventory.shield, scale) if inventory.shield is not None else None,
        "wielded": [_masked_instance(instance, scale) for instance in inventory.wielded],
        "rings": [_masked_instance(instance, scale) for instance in inventory.rings],
    }


def _light_fields(effect) -> dict:
    """The radius, source and torch in hand for a light on a member.

    Only a `light` effect that a torch, a lantern, or a sword gave has a source. Only a torch's light can be in hand,
    and only when its `in_hand` param is true, which `load_game` checks is a boolean.
    """
    if effect.definition.kind not in LIGHT_EFFECT_KINDS:
        return {}
    params = effect.definition.params
    fields: dict = {"light_radius_feet": _light_radius_feet(params)}
    source = params.get("source")
    if effect.definition.kind == "light" and source in ("torch", "lantern", "sword"):
        fields.update(light_source=source, in_hand=source == "torch" and params.get("in_hand") is True)
    return fields


def _effect_remaining_rounds(session, effect) -> int | None:
    """Remaining rounds for the member-effect view, with potion durations hidden.

    By the rules as written the referee rolls and tracks a potion's duration and never
    tells the player how long it will last, so this function always returns `None` for an effect
    from a potion.
    """
    if effect.definition.params.get("item_source") == "potion":
        return None
    if effect.expires_round is None:
        return None
    return max(0, effect.expires_round - session.clock.rounds)


def _visible_deprivation(session, hidden: frozenset[str]) -> dict[str, dict[str, int]]:
    """Show food and water shortages only for members whose sheets players see."""
    return {
        member_id: {"food_days": state.food_days, "water_days": state.water_days}
        for member_id, state in session.deprivation.items()
        if state.worst > 0 and member_id not in hidden
    }


def _party_view(
    state: PartyState, ruleset: Ruleset, *, towns: Mapping[str, tuple[str | None, str]] | None = None
) -> PartyView:
    """Attach the party as on load, without starting play or requiring a member who can stand."""
    state = state.model_copy(deep=True)
    # A freshly assembled party can still lack IDs. Leave the allocator for the first game.
    taken = {member.id for member in state._characters()}
    ids = (f"party:member:{n}" for n in itertools.count(1))
    for member in state.party.members:
        if member.id is None:
            member.id = next(candidate for candidate in ids if candidate not in taken)
    game = GameSession(
        party=state.party,
        adventure=_stand_in(),
        ruleset=ruleset,
        master_seed=0,
        streams=RngStreams(master_seed=0),
        _saved_states=(state, SettingState(towns={"start": TownState()}), AdventureState(key="start")),
    )
    hidden = _referee_companion_ids(game)
    # Number only visible instances. The copy gives the sheets and all four name maps the same handles.
    instances = (
        item for item in _visible_inventory(game, hidden) if isinstance(item, MagicItemInstance | ValuableInstance)
    )
    for number, instance in enumerate(instances, 1):
        instance.instance_id = f"party:item:{number}"
    shown = _creatures_with_stated_hit_points(game)
    members = tuple(_member_view(game, member, between_games=True) for member in shown)
    companions = tuple(_companion_view(game, member) for member in _reduced_companions(game))
    # Keep equal modifiers together without publishing a handle derived from the stand-in's predictable seed.
    handles: dict[str, str] = {}
    effects = []
    for effect in _member_effects(game, hidden):
        if effect.modifier_handle:
            handle = handles.setdefault(effect.modifier_handle, f"party:modifier:{len(handles) + 1}")
            effect = effect.model_copy(update={"modifier_handle": handle})
        effects.append(effect)
    spells = _spell_names(game, _shown_spell_ids(members, effects, None))
    names, plurals, valuables, phrases = _item_names(game, (), hidden)
    return PartyView(
        members=members,
        companions=companions,
        marching_order=tuple(_control._member_id(member) for member in game.party.members),
        away=tuple(_away_view(game, record, towns=towns or {}) for record in state.away),
        effects=tuple(effects),
        deprivation=_visible_deprivation(game, hidden),
        clock_rounds=game.clock.rounds,
        hour=game.hour,
        start_hour=state.start_hour,
        fallen=bool(state.fallen),
        spell_names=spells.names,
        reversed_spell_names=spells.reversed_names,
        item_names=names,
        item_names_plural=plurals,
        valuable_names=valuables,
        valuable_phrases=phrases,
    )


def build_player_view(session) -> PlayerView:
    """Build the player view of a session from its current state, never from the event log.

    [`GameSession.view`][osrlib.crawl.session.GameSession.view] with `Visibility.PLAYER` calls
    this function and returns the same view, so you usually call that method instead. Build a
    view after each accepted command, and render it. Send the view, never the session, to a
    client you don't control.

    The call reads the session and changes nothing, so building a view twice gives two equal
    snapshots and costs the party no game time.

    Args:
        session (osrlib.crawl.session.GameSession): The running session.

    Returns:
        A frozen [`PlayerView`][osrlib.crawl.views.PlayerView] that contains only what the party
            has learned.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession
        from osrlib.crawl.views import build_player_view

        rules = Ruleset()
        rng = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        hero = create_character(
            name="Hild",
            class_id="fighter",
            alignment=Alignment.LAWFUL,
            ruleset=rules,
            stream=rng,
        )
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hero.character]), adventure, seed=7)

        player = build_player_view(session)
        print(player.mode)
        # town
        print(player.party[0].id)
        # character-0001
        assert "flags" not in player.model_dump()  # a player view never includes the session flags
        ```
    """
    # The checks read each member's facts from here while the view is built, and nothing changes them meanwhile.
    session._member_facts = _MemberFacts(session)
    try:
        return _player_view(session)
    finally:
        session._member_facts = None


def _player_view(session) -> PlayerView:
    """Build the view for `build_player_view`, which has set the session's `_MemberFacts`."""
    town = session._town
    members, effects, recruit = _spell_sources(session)
    hidden = _referee_companion_ids(session)
    # The companions the referee controls, whose sheets the players don't see, in the reduced form.
    companions = tuple(_companion_view(session, member) for member in _reduced_companions(session))
    attempts = _attempt_rejections(session)
    explored = tuple(_explored_levels(session, attempts))
    features_here = _features_here_view(explored, attempts.handles, session.dungeon_state.location)
    visible_refs = _visible_cell_refs(session)
    known_piles = {ref: pile for ref, pile in session.dungeon_state.piles.items() if ref in visible_refs}
    if session.dungeon_state.location.kind == "wilderness":
        site = _pile_site(session)
        if site is not None and (here := site.get()) is not None:
            # A true address would tell a lost party where it is.
            known_piles["pile"] = here
    piles = {ref: _pile_view(pile) for ref, pile in known_piles.items()}
    fatigued = any(session.ledger.active_on(member.id, FATIGUE_KIND) for member in session.party.members)
    exhausted = any(session.ledger.active_on(member.id, EXHAUSTED_KIND) for member in session.party.members)
    spells = _spell_names(session, _shown_spell_ids(members, effects, recruit))
    item_names, item_names_plural, valuable_names, valuable_phrases = _item_names(session, known_piles.values(), hidden)
    healing_rejections, healing_levels, mode_rejections = _town_healing_offers(session)
    present = {member.id for member in session.party.members}
    trip = session.party_state.expedition
    participants = ()
    if trip is not None:
        known = present | {record.character.id for record in session.party_state.away}
        participants = tuple(member_id for member_id in trip.members if member_id in known)
    return PlayerView(
        adventure_name=session.adventure.name,
        adventure_description=session.adventure.description,
        town_name=town.name,
        town_description=_current_description(session, town),
        town_services=town.services,
        town_offered_services=tuple(
            TownServiceView(kind=service.kind, name=service.name, description=service.description)
            for service in town.offered_services
        ),
        town_service_kinds=town.service_kinds,
        town_features=_town_feature_views(session),
        town_sell_rejections=_sell_rejections(session, _sheet_members(session))
        if session.mode in SellTreasure.allowed_modes
        else {},
        town_healing_prices={
            service: town.healing_prices.get(service, standard_gp)
            for service, (_, standard_gp) in HEALING_SERVICES.items()
        },
        town_healing_rejections=healing_rejections,
        town_healing_caster_levels=healing_levels,
        town_healing_mode_rejections=mode_rejections,
        town_healing_mode_names=_town_healing_mode_names(session),
        town_healing_funds_gp=_temple_funds_gp(session),
        town_applicants=tuple(_applicant_view(applicant) for applicant in session._town_state.applicants),
        town_offer_rejections=_town_offer_rejections(session),
        town_seek_retainers_rejections=_town_seek_rejections(session),
        town_retainer_search_fee_gp=_search_fee_gp(session),
        town_hiring_ill_will=session._town_state.ill_will,
        town_settle_rejections=_pay._town_settle_rejections(session),
        town_settle_funds_cp=_pay._party_coin_cp(session),
        town_dismiss_rejections=_pay._town_dismiss_rejections(session),
        promote_rejections=_pay._promote_rejections_by_member(session),
        town_leave_behind_rejections=_lifecycle._town_leave_behind_rejections(session),
        town_rejoin_rejections=_away._town_rejoin_rejections(session),
        town_recruit=recruit,
        town_roll_recruit_rejections=_lifecycle._town_roll_recruit_rejections(session),
        town_enrol_recruit_rejections=_lifecycle._town_enrol_recruit_rejections(session),
        town_enter_dungeon_rejections=_expeditions._town_enter_dungeon_rejections(session),
        class_choice_rejections=_class_choice_rejections(session, _sheet_members(session)),
        party=members,
        companions=companions,
        away=tuple(_away_view(session, record) for record in session.party_state.away),
        marching_order=tuple(member.id for member in session.party.members),
        party_columns=session.party.columns,
        party_columns_rejections=_party_columns_offers(session),
        # Outside an encounter the space's width would describe cells the party may not have seen.
        rank_width=_rank_width(session) if session.encounter is not None else session.party.columns,
        location=session.dungeon_state.location,
        clock_rounds=session.clock.rounds,
        hour=session.hour,
        party_light=session._party_light()[0],
        daytime=session.daytime,
        start_hour=session.party_state.start_hour,
        rests=_rest_views(session),
        travel=_travel_view(session),
        mode=session.mode.value,
        explored=explored,
        dungeons=tuple(_entered_dungeons(session)),
        expedition_open=trip is not None,
        expedition_members=participants,
        award_survivors=(
            tuple(_control._member_id(member) for member in _expeditions._award_survivors(session))
            if session.ruleset.xp_award_timing is XpAwardTiming.ON_RETURN
            else ()
        ),
        victory_pending=(
            session.adventure_state.concluded_by is not None and session.adventure_state.won_round is None
        ),
        fallen_members=tuple(member_id for member_id in session.party_state.fallen if member_id in present),
        party_fallen=bool(session.party_state.fallen),
        can_travel_to_town=session._placed is None
        and _can_travel_to_town(session)
        and _cannot_move_rejection(session) is None,
        features_here=features_here,
        door_targets=_door_targets(session),
        search_rejections=attempts.searches,
        piles=piles,
        effects=effects,
        spell_names=spells.names,
        reversed_spell_names=spells.reversed_names,
        spell_levels=spells.levels,
        spell_ranges=spells.ranges,
        reversed_spell_ranges=spells.reversed_ranges,
        spell_range_texts=spells.range_texts,
        reversed_spell_range_texts=spells.reversed_range_texts,
        spell_modes=spells.modes,
        reversed_spell_modes=spells.reversed_modes,
        item_names=item_names,
        item_names_plural=item_names_plural,
        valuable_names=valuable_names,
        valuable_phrases=valuable_phrases,
        fatigued=fatigued,
        exhausted=exhausted,
        deprivation=_visible_deprivation(session, hidden),
        journal=tuple(session.journal),
        quests=tuple(_quest_views(session)),
        encounter=_encounter_view(session),
        supplies=_supplies_view(session),
        take_items_rejections=_take_items_rejections(session),
        wake_member_rejections=_wake_member_rejections(session),
    )


def _recruit_view(session) -> RecruitView | None:
    """The view's `town_recruit`: the scores held in the session, with each class's requirements and choices."""
    recruit = session.town_recruit
    if recruit is None:
        return None
    choosable = {language.id: language.name for language in load_languages().languages if language.choosable}
    tables = load_ability_tables()
    classes = []
    for definition in _adventuring_classes():
        profile = caster_profile(definition)
        book_size, spell_ids = 0, ()
        if profile is not None and profile.kind == "arcane":
            book_size = sum(definition.row(1).spell_slots)
            spell_ids = tuple(spell.id for spell in session.effective_spells.by_list(profile.spell_list, 1))
        classes.append(
            RecruitClassView(
                class_id=definition.id,
                class_name=definition.name,
                rejections=tuple(validate_class_choice(recruit.scores, definition)),
                adjustment=adjustment_limits(recruit.scores, definition.prime_requisites, definition.may_not_lower),
                starting_spell_count=book_size,
                starting_spell_ids=spell_ids,
                extra_language_ids=tuple(known for known in choosable if known not in definition.languages),
            )
        )
    return RecruitView(
        ability_rolls=recruit,
        classes=tuple(classes),
        extra_languages_by_int={
            score: tables.additional_languages(score)
            for score in range(MIN_SCORE, MAX_SCORE + 1)
            if tables.additional_languages(score)
        },
        language_names=choosable,
    )


def _sheet_members(session) -> list[Any]:
    """The members whose sheets the players see, who are also the members the players give orders to.

    It's `_creatures_with_stated_hit_points`, the one list that decides whose sheet `PlayerView.party` has, so each
    map of what a member could do covers the same members as the sheets beside it.
    """
    return _creatures_with_stated_hit_points(session)


def _take_items_rejections(session) -> dict[str, dict[str, tuple[Rejection, ...]]]:
    """The view's `take_items_rejections`, from the checks `_take_rejections` makes of the members of a `TakeItems`."""
    if session.mode not in TakeItems.allowed_modes:
        return {}
    return _pair_rejections(session, _take_source_rejection)


def _wake_member_rejections(session) -> dict[str, dict[str, tuple[Rejection, ...]]]:
    """The view's `wake_member_rejections`, from the checks `_wake_rejections` makes for a `WakeMember`."""
    if session.mode not in WakeMember.allowed_modes:
        return {}
    return _pair_rejections(session, lambda sleeper: _sleeper_rejection(session, sleeper))


def _pair_rejections(
    session, target_rejection: Callable[[Any], Rejection | None]
) -> dict[str, dict[str, tuple[Rejection, ...]]]:
    """What a command that one member carries out on another would get, by the other's id and then the actor's.

    The actor's refusal, from `_member_able`, comes before the target's. Each is worked out once for each member, and
    a pair only chooses between them, so nothing of a member's is read for each pair. The players give no orders to a
    companion the referee controls, so none of them is an actor here.
    """
    actors = [(member.id, tuple(_member_able(session, member.id)[1])) for member in _sheet_members(session)]
    answers = {}
    for target in session.party.members:
        refused = target_rejection(target)
        of_target = () if refused is None else (refused,)
        answers[target.id] = {actor_id: unable or of_target for actor_id, unable in actors if actor_id != target.id}
    return answers


def _party_columns_offers(session) -> dict[str, tuple[Rejection, ...]]:
    """The view's `party_columns_rejections`, from the check `SetPartyColumns` runs."""
    values: list[int | None] = [None, *range(1, _most_columns(session) + 1)]
    return {
        "none" if value is None else str(value): tuple(_party_columns_rejections(session, value)) for value in values
    }


_SEARCH_KINDS: tuple[str, ...] = get_args(Search.model_fields["kind"].annotation)
"""Every value [`Search.kind`][osrlib.crawl.commands.Search.kind] can take, in the order the command declares them."""


class _AttemptRejections(NamedTuple):
    """The attempt rejections of the party's cell, which `_explored_levels` puts on the map as it builds it."""

    doors: dict[str, dict[str, Any]]
    """For each door on a side of the party's cell, by its canonical edge key, the `EdgeView` fields to set."""
    caches: dict[str, dict[str, Any]]
    """For each cache handle the feature commands accept here, the `MapFeatureView` fields to set."""
    searches: dict[str, dict[str, tuple[Rejection, ...]]]
    """The view's `search_rejections`."""
    handles: frozenset[str]
    """The handles `_current_cache_handles` gives, which `features_here` lists in the map's order."""
    candidates: _FeatureCandidates | None = None
    """The features the feature commands resolve against where the party stands, for the `UseFeature` check that
    `_authored_feature_views` makes of each usable feature, or `None` outside the modes that accept a `UseFeature`,
    where the view gives no answers."""


_NO_ATTEMPTS = _AttemptRejections(doors={}, caches={}, searches={}, handles=frozenset())


def _attempt_rejections(session) -> _AttemptRejections:
    """The rejections of the commands the party can try where it stands, for each member.

    Each answer comes from the check the command's handler makes: `_listen_rejections` and `_pick_lock_rejections`
    for the doors of the party's cell, `_search_rejections` for the cell, and `_inspect_rejections` and
    `_remove_trap_rejections` for the caches that `_current_cache_handles` gives, the ones `features_here` lists.
    The checks share one `_Readings`, so the members, the light, the doors, and the caches here are each read once
    per view. The pick-lock check reads only what the party has learned of each lock, so the view never shows the
    players that a door has no lock before play has. The function checks only the party's cell and its edges, so
    the cost doesn't grow with the map. An undiscovered secret door, which the map shows as a wall, gets no entry,
    and `_explored_levels` sets the door fields only on an edge it shows as a door. Outside the `exploring` mode
    there are no answers, because the commands are legal only then, except for `UseFeature`, which an encounter with
    calm monsters accepts too. The call draws nothing and changes nothing.
    """
    location = session.dungeon_state.location
    position = location.position
    if session.mode is SessionMode.ENCOUNTER and position is not None:
        return _NO_ATTEMPTS._replace(candidates=_current_feature_candidates(session))
    if session.mode is not SessionMode.EXPLORING or position is None:
        return _NO_ATTEMPTS
    # Each answer is for a member the players give orders to, so a companion the referee controls gets none, and
    # no answer states what such a companion can do.
    readings = _Readings(session, [member.id for member in _sheet_members(session)])
    searches = {
        member_id: {kind: rejections for kind, (_, rejections) in by_kind.items()}
        for member_id, by_kind in _search_rejections(readings, _SEARCH_KINDS).items()
    }
    doors: dict[str, dict[str, Any]] = {}
    level = _level(session)
    for direction in Direction:
        # A side whose edge isn't a door has no known door, so skip it before the door check reads the overlay.
        if level.edge(position, direction).kind is not EdgeKind.DOOR:
            continue
        known, _ = _door_reading(readings, direction)
        if known is None:
            continue
        listens = _listen_rejections(readings, direction)
        picks = _pick_lock_rejections(readings, direction)
        doors[edge_key(position, direction)] = {
            "listen_rejections": {member_id: answer[1] for member_id, answer in listens.items()},
            "pick_lock_rejections": {member_id: answer[1] for member_id, answer in picks.items()},
        }
    caches: dict[str, dict[str, Any]] = {}
    candidates = readings.feature_candidates()
    handles = _current_cache_handles(session, candidates)
    guarded = {candidate.public_id for candidate in candidates if candidate.guarded}
    for handle in sorted(handles):
        inspects = _inspect_rejections(readings, handle)
        removals = _remove_trap_rejections(readings, handle)
        caches[handle] = {
            "inspect_rejections": {member_id: answer[2] for member_id, answer in inspects.items()},
            "remove_trap_rejections": {member_id: answer[2] for member_id, answer in removals.items()},
            "guarded": handle in guarded,
        }
    return _AttemptRejections(
        doors=doors, caches=caches, searches=searches, handles=frozenset(handles), candidates=candidates
    )


def _town_healing_offers(
    session,
) -> tuple[
    dict[str, dict[str, tuple[Rejection, ...]]],
    dict[str, dict[str, int]],
    dict[str, dict[str, dict[str, tuple[Rejection, ...]]]],
]:
    """The view's `town_healing_rejections`, `town_healing_caster_levels`, and `town_healing_mode_rejections`.

    Each answer comes from `_temple_offer`, which asks `_healing_rejections`, the check `PurchaseHealing` makes after
    its funds check, so the view and the command can't disagree. The first two maps answer for each service's first
    usage, and the third for every usage of each service that `_temple_modes` gives more than one, reusing the first
    usage's answer. Outside the modes that accept `PurchaseHealing` every map is empty, and the view does no work for
    them.
    """
    if session.mode not in PurchaseHealing.allowed_modes:
        return {}, {}, {}
    spells = {service: _temple_spell(session, service) for service in HEALING_SERVICES}
    modes = {service: _temple_modes(spells[service]) for service in HEALING_SERVICES}
    missing = _service_refusal(session, PurchaseHealing.town_service)
    if missing is not None:
        members = [member.id for member in _sheet_members(session)]
        return (
            {member_id: {service: (missing,) for service in HEALING_SERVICES} for member_id in members},
            {member_id: {} for member_id in members},
            {
                member_id: {
                    service: {mode.key: (missing,) for mode in sold} for service, sold in modes.items() if len(sold) > 1
                }
                for member_id in members
            },
        )
    rejections: dict[str, dict[str, tuple[Rejection, ...]]] = {}
    levels: dict[str, dict[str, int]] = {}
    by_mode: dict[str, dict[str, dict[str, tuple[Rejection, ...]]]] = {}
    # An answer says whether a member is hurt, diseased, or cursed, which the view doesn't state for a companion
    # the referee controls, so the maps cover the members whose sheets the players see.
    for member in _sheet_members(session):
        context = _cast_context(session, [member], in_combat=False)
        rejections[member.id] = {}
        levels[member.id] = {}
        by_mode[member.id] = {}
        for service in HEALING_SERVICES:
            first, *others = modes[service]
            level, refused = _temple_offer(session, member, service, spells[service], first, context)
            rejections[member.id][service] = tuple(refused)
            if level is not None:
                levels[member.id][service] = level
            if others:
                by_mode[member.id][service] = {first.key: tuple(refused)}
                for mode in others:
                    _, refused = _temple_offer(session, member, service, spells[service], mode, context)
                    by_mode[member.id][service][mode.key] = tuple(refused)
    return rejections, levels, by_mode


def _applicant_view(applicant: Applicant) -> ApplicantView:
    """An applicant as the players see them: who they are and what they ask, without the rest of the sheet."""
    character = applicant.character
    return ApplicantView(
        id=applicant.id,
        name=character.name,
        class_id=character.class_id,
        class_name=character.definition.name,
        level=character.level,
        wage_cp_per_day=applicant.wage_cp_per_day,
        treasure_share_pct=applicant.treasure_share_pct,
    )


def _town_offer_rejections(session) -> dict[str, dict[str, tuple[Rejection, ...]]]:
    """The view's `town_offer_rejections`, from the checks `OfferRetainer` makes before it rolls.

    Outside the modes that accept `OfferRetainer` the map is empty, and the view does no work for it. It has an
    entry only for each of `_sheet_members`, as every member-keyed map does.
    """
    if session.mode not in OfferRetainer.allowed_modes:
        return {}
    members = _sheet_members(session)
    missing = _service_refusal(session, OfferRetainer.town_service)
    if missing is not None:
        return {
            member.id: {applicant.id: (missing,) for applicant in session._town_state.applicants} for member in members
        }
    shown = {member.id for member in members}
    return {member_id: answers for member_id, answers in _offer_rejections(session).items() if member_id in shown}


def _town_seek_rejections(session) -> tuple[Rejection, ...]:
    """The view's `town_seek_retainers_rejections`, from `_seek_rejections`, the check `SeekRetainers` makes."""
    if session.mode not in SeekRetainers.allowed_modes:
        return ()
    missing = _service_refusal(session, SeekRetainers.town_service)
    return tuple(_seek_rejections(session)) if missing is None else (missing,)


def _town_healing_mode_names(session) -> dict[str, dict[str, str]]:
    """The view's `town_healing_mode_names`: each usage's display name, for the services sold in more than one."""
    names: dict[str, dict[str, str]] = {}
    for service in HEALING_SERVICES:
        modes = _temple_modes(_temple_spell(session, service))
        if len(modes) > 1:
            names[service] = {mode.key: mode.display_name for mode in modes}
    return names


_PROVISION_SUPPLIES = ("rations_standard", "rations_iron", "waterskin")
"""The supplies the daily provisions step reads, which the summary counts only for the members it feeds."""

_TRACKED_SUPPLIES = frozenset(
    {"torch", "lantern", "oil_flask", "tinder_box", "rations_standard", "rations_iron", "waterskin"}
)


def _rest_views(session) -> tuple[RestView, ...]:
    """The view's `rests`: what `_handle_rest` will do for each kind from the session as it stands, with no draw."""
    if session.mode not in Rest.allowed_modes:
        return ()
    now = session.clock.rounds
    members = session.party.members
    outdoors = session.mode is SessionMode.TRAVELING
    journey = session.party_state.journey
    fatigued = any(session.ledger.active_on(member.id, FATIGUE_KIND) for member in members)
    exhaustion = [
        effect.state.get("rest_turns", 0)
        for member in members
        for effect in session.ledger.active_on(member.id, EXHAUSTED_KIND)
    ]
    healing = tuple(
        member.id
        for member in _creatures_with_stated_hit_points(session)
        if member.id is not None and _next_rest_day_heals(member, session.ledger)
    )
    views = []
    for kind, turns in _REST_TURNS.items():
        if outdoors:
            ends = now + _camp_rounds(session, kind)
            turns = (ends - now) // ROUNDS_PER_TURN
        else:
            # The first turn of a rest is what's left of the turn in progress, as `advance_turns` counts it.
            ends = (now // ROUNDS_PER_TURN + turns) * ROUNDS_PER_TURN
        heals = healing if kind == "day" else ()
        views.append(
            RestView(
                kind=kind,
                rounds=ends - now,
                ends_clock_rounds=ends,
                ends_hour=session._hour_at(ends),
                counts_as_sleep=kind != "turn",
                clears_fatigue=fatigued,
                clears_rest_owed=kind == "day" and journey is not None and _owes_rest(journey),
                clears_exhaustion=bool(exhaustion) and min(exhaustion) + turns >= _EXHAUSTION_REST_TURNS,
                heals=heals,
                healing_dice="1d3" if heals else None,
                feedings=max(0, ends // ROUNDS_PER_DAY - session.party_state.provisions_day),
                can_be_interrupted=session.dungeon_state.location.kind != "town",
            )
        )
    return tuple(views)


class RouteView(_Model):
    """One [`HexView`][osrlib.crawl.views.HexView] route, grouping paths with the same kind and name."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["road", "trail", "river"]
    """The kind of route. A march that follows any of them can't go astray, and one along a road is faster."""
    name: str = ""
    """The route's name, such as `"The King's Road"`, or an empty string for a route with none."""
    directions: tuple[HexDirection, ...]
    """The ways in which the route leaves the hex, clockwise from north. Draw a line from the middle of the hex to each
    of these sides. The route goes on into the next hex, which the chart might not have yet."""


class HexView(_Model):
    """One hex on the players' [`ChartView`][osrlib.crawl.views.ChartView]."""

    model_config = ConfigDict(frozen=True)

    at: HexAddress
    """Draw the hex at this address, where the party believes it belongs. Never substitute a referee address."""
    terrain: Terrain
    """The hex's [`Terrain`][osrlib.core.wilderness.Terrain]."""
    routes: tuple[RouteView, ...] = ()
    """The roads, trails, and rivers that leave the hex, in order of kind and name."""
    shore: tuple[HexDirection, ...] = ()
    """The sides of a hex on dry land where the next hex is water, clockwise from north. The next hex might not be on
    the chart."""
    name: str = ""
    """The name of the place here, such as `"Crow Tor"`, or an empty string."""
    description: str = ""
    """The setting's text for players about the place here, or an empty string."""
    town_id: str | None = None
    """The [`SettingTown.id`][osrlib.crawl.adventure.SettingTown.id] of the town here, or `None`."""
    town_name: str = ""
    """The town's name, or an empty string for a hex with no town."""


class SiteView(_Model):
    """A dungeon entrance on the players' [`ChartView`][osrlib.crawl.views.ChartView]."""

    model_config = ConfigDict(frozen=True)

    adventure: str
    """The key of the adventure that has the dungeon, as in
    [`AdventureState.key`][osrlib.crawl.states.AdventureState.key]. Two adventures can have a dungeon with the same
    id."""
    dungeon_id: str
    """The dungeon's id in that adventure."""
    name: str
    """The dungeon's name when the party found it."""
    at: HexAddress
    """Draw the entrance where the party believes it is, even on a blank hex. Never substitute a referee address."""


class ChartView(_Model):
    """The hexes and dungeon entrances the party knows about.

    Draw a grid of flat-topped hexes from `width` and `height`, starting with `0101` in the northwest.
    Even columns sit half a hex lower than odd columns. Leave unknown terrain blank and overlay `sites` separately.
    Replace the chart after a [`BearingsFoundEvent`][osrlib.crawl.events.BearingsFoundEvent] because earlier
    discoveries can move.
    """

    model_config = ConfigDict(frozen=True)

    setting_id: str
    """The [`Setting.id`][osrlib.crawl.adventure.Setting.id]."""
    name: str
    """The setting's name."""
    width: int
    """The number of columns on the whole map, blank hexes included."""
    height: int
    """The number of rows on the whole map, blank hexes included."""
    hexes: tuple[HexView, ...]
    """The charted hexes ordered by column from west to east, then by row from north to south."""
    sites: tuple[SiteView, ...] = ()
    """The known dungeon entrances, in order of address, then adventure and dungeon id."""
    piles: tuple[HexAddress, ...] = ()
    """Addresses of known piles in sorted order. Draw each pile where the party believes it is.
    Never substitute a referee address. For the contents of the pile here, look up `"pile"` in
    [`PlayerView.piles`][osrlib.crawl.views.PlayerView.piles] while outdoors."""


class LandmarkView(_Model):
    """A landmark in sight.

    Walking toward a visible landmark prevents a wrong turn. Seeing it also restores the party's bearings
    if its name is unique among the region's landmarks.
    """

    model_config = ConfigDict(frozen=True)

    name: str
    """The landmark's name, such as `"Crow Tor"`."""
    directions: tuple[HexDirection, ...] = ()
    """Directions that reduce the distance, clockwise from north. Empty on the landmark's hex.
    Check [`TravelView.moves`][osrlib.crawl.views.TravelView.moves] for which directions are open."""


class MarchDayView(_Model):
    """How much of its day's march the party has left, and the rest that it owes.

    A new marching day begins when the party marches after both a night's or day's rest and a dawn.
    Finishing a crossing in zero rounds with [`Travel`][osrlib.crawl.commands.Travel] leaves the day unchanged.
    """

    model_config = ConfigDict(frozen=True)

    marched_rounds: int
    """The rounds that the party has marched on this day, at 360 an hour."""
    rounds_left: int
    """The rounds left of the day's eight hours."""
    forced_rounds_left: int
    """The rounds left of the twelve hours of a forced march, whether or not the party can force one."""
    can_force: bool
    """True if the rest rules allow a forced march and the party has time left in its twelve hours.
    Check [`MoveView.forced_rejections`][osrlib.crawl.views.MoveView.forced_rejections] for each direction."""
    days_since_rest: int
    """Marching days followed by a night's rest since the last full day off. At six, the party owes another."""
    rest_owed: bool
    """Whether the party owes a full day of rest, and marches with -1 on attack and damage rolls until it takes one."""
    days_until_rest: int | None = None
    """Marching days still to count before a day of rest is due, including today's march if the party hasn't
    slept after it yet. Zero while the party owes rest, even after a forced march. `None` in older views."""


class MoveView(_Model):
    """A preview of [`Travel`][osrlib.crawl.commands.Travel] in one direction.

    Check `rejections` for a normal march and `forced_rejections` for a forced one. The estimates assume the
    current pace. A wrong turn can take the party to a different hex without alerting the players.
    """

    model_config = ConfigDict(frozen=True)

    direction: HexDirection
    """The way to send as [`Travel.direction`][osrlib.crawl.commands.Travel.direction]."""
    to: HexAddress | None
    """The intended neighbour from the party's believed position, even for water. Only an off-map move gives `None`.
    Never replace this address with one calculated from the referee's position."""
    open: bool
    """True for dry land on the map. The party can still be unable to march today."""
    follows: Literal["road", "trail", "river"] | None = None
    """The kind of route that the march follows, or `None` across open country. Where several lead the same way, a road
    comes before a trail, and a trail before a river."""
    rounds: int | None = None
    """Estimated rounds to reach the next hex at the current pace, or zero after an encounter on the last step.
    This is `None` for water, the map edge, or an obstacle such as an immobilized member that prevents all movement.

    A change in load or a missed meal can change the pace. Use
    [`MarchEndedEvent`][osrlib.crawl.events.MarchEndedEvent] for the actual duration and outcome."""
    can_lose_way: bool = False
    """Whether the party risks a wrong turn crossing this side, given its current guide, routes, landmarks
    and terrain. False for water, the map edge or a crossing with neither neighbouring direction open.
    The day can still have a course roll. This never reveals how it went."""
    forced_may_owe_rest: bool = False
    """Whether an accepted forced march at the current pace would take the party past eight hours and leave it
    owing rest. An interruption can stop it sooner. False if the party already owes rest."""
    arrives_today: bool = False
    """True if the game accepts a normal march and the estimated time fits, even with zero rounds left."""
    arrives_today_forced: bool = False
    """True if the game accepts `forced=True` and the estimated time fits within the extended march.
    A crossing that takes zero rounds can qualify even when the party owes rest."""
    rejections: tuple[Rejection, ...] = ()
    """Reasons to disable a normal march. An empty tuple means the party can start even if it can't finish today."""
    forced_rejections: tuple[Rejection, ...] = ()
    """Reasons to disable a march with [`Travel.forced`][osrlib.crawl.commands.Travel.forced].
    An empty tuple means the party can start."""


class EntranceView(_Model):
    """A visible dungeon entrance on the party's current hex.

    Build one menu option per entry in [`TravelView.entrances`][osrlib.crawl.views.TravelView.entrances].
    Label it with `name` and enable it when `rejections` is empty.
    """

    model_config = ConfigDict(frozen=True)

    dungeon_id: str
    """Pass this ID as [`EnterDungeon.dungeon_id`][osrlib.crawl.commands.EnterDungeon.dungeon_id]."""
    name: str
    """The dungeon's name."""
    rejections: tuple[Rejection, ...] = ()
    """Reasons the party can't enter this dungeon now. Empty when it can go in."""


class TravelView(_Model):
    """The players' chart, party marker, and available travel commands.

    Read [`PlayerView.travel`][osrlib.crawl.views.PlayerView.travel] after each command or reconnect.
    To rebuild the menu, check each command's rejection tuple. An empty tuple means the party can start that
    action now. A command outside its allowed modes gets `session.command.wrong_mode`.

    A lost party charts real terrain at the address it believes it reached. After a
    [`BearingsFoundEvent`][osrlib.crawl.events.BearingsFoundEvent], redraw the whole chart from the new view.
    """

    model_config = ConfigDict(frozen=True)

    chart: ChartView
    """The map as far as the party knows it."""
    at: HexAddress
    """Where the party believes it is, as in [`HexEnteredEvent.at`][osrlib.crawl.events.HexEnteredEvent.at].
    Never move the marker to the referee's address. While underground, show the entry hex even after a tunnel
    crossing."""
    crossed_percent: int = 0
    """Percentage of the hex already crossed. At 100, the next [`Travel`][osrlib.crawl.commands.Travel] can
    enter a neighbouring hex without spending any rounds. It's 0 in a town or a dungeon."""
    landmarks: tuple[LandmarkView, ...] = ()
    """The landmarks that a party on the road can see, in order of name."""
    town_id: str | None = None
    """ID of the town on this hex while outdoors. `None` in town, underground, or on a hex without a town.
    Check `enter_town_rejections` before offering entry."""
    entrances: tuple[EntranceView, ...] = ()
    """Visible entrances to this adventure's dungeons on the current hex. Empty in town or underground.
    Check [`EntranceView.rejections`][osrlib.crawl.views.EntranceView.rejections] for each entrance separately."""
    set_out_rejections: tuple[Rejection, ...] = ()
    """Reasons the party can't leave town with [`SetOut`][osrlib.crawl.commands.SetOut]."""
    enter_town_rejections: tuple[Rejection, ...] = ()
    """Reasons the party can't enter the town here with [`EnterTown`][osrlib.crawl.commands.EnterTown]."""
    leave_dungeon_rejections: tuple[Rejection, ...] = ()
    """Reasons the party can't step outside with [`LeaveDungeon`][osrlib.crawl.commands.LeaveDungeon]."""
    rest_rejections: tuple[Rejection, ...] = ()
    """Reasons the party can't [`Rest`][osrlib.crawl.commands.Rest] here. The same check covers a turn,
    a night, or one or more days. For end times, see [`PlayerView.rests`][osrlib.crawl.views.PlayerView.rests]."""
    day: MarchDayView
    """The day's march and the rest that the party owes."""
    moves: tuple[MoveView, ...] = ()
    """Six [`MoveView`][osrlib.crawl.views.MoveView] entries clockwise from north, including blocked directions.
    Empty outside `"traveling"` mode. In town send [`SetOut`][osrlib.crawl.commands.SetOut] first."""


def _travel_view(session) -> TravelView | None:
    """Build the travel menu and chart at the party's estimated position.

    Round-trip the view through JSON so a client in the same process can't identify a hex by checking
    which objects the view shares with earlier views or other hexes.
    """
    placed, journey = session._placed, session.party_state.journey
    if placed is None or journey is None:
        return None
    region = session.setting_state.regions[placed.setting.id]
    chart = _chart_view(placed.setting, region, journey, session._hex_views)
    day = _march_day_view(session, journey)
    fields: dict[str, Any] = {}
    if session.dungeon_state.location.kind == "wilderness":
        sight = _sight(session)
        fields = {
            "crossed_percent": journey.crossed * 100 // HEX_PARTS,
            "landmarks": tuple(LandmarkView(name=one.name, directions=one.ways) for one in sight.landmarks),
            "town_id": sight.look.town,
            "entrances": tuple(
                EntranceView(
                    dungeon_id=dungeon_id,
                    name=name,
                    rejections=_order_rejections(
                        session, EnterDungeon(dungeon_id=dungeon_id), _enter_dungeon_refusal(session, dungeon_id)
                    ),
                )
                for dungeon_id, name in _entrances(session, sight).items()
            ),
            "moves": _move_views(session, journey, sight) if session.mode in Travel.allowed_modes else (),
        }
    view = TravelView(
        chart=chart,
        at=_believed_at(journey),
        set_out_rejections=_order_rejections(session, SetOut(), _expeditions._setting_out_refusal(session)),
        enter_town_rejections=_order_rejections(session, EnterTown(), _enter_town_refusal(session)),
        leave_dungeon_rejections=_order_rejections(session, LeaveDungeon(), _leave_dungeon_refusal(session)),
        rest_rejections=_order_rejections(session, Rest(kind="night"), None),
        day=day,
        **fields,
    )
    return TravelView.model_validate_json(view.model_dump_json())


def _order_rejections(session, command: Command, refusal: Rejection | None) -> tuple[Rejection, ...]:
    """Check the mode before any other reason to refuse the command, as `execute` does."""
    if (wrong := _wrong_mode(session, command)) is not None:
        return wrong.rejections
    return () if refusal is None else (refusal,)


def _chart_view(
    setting: Setting, region: RegionState, journey: Journey | None, drawn: dict[HexAddress, HexView]
) -> ChartView:
    """The players' chart of a map. `drawn` keeps the hexes at their true addresses from one view to the next."""
    chart = _Chart(setting, region, journey)
    hexes = []
    for address in chart.addresses():
        true = chart.drawn_at(address)
        assert true is not None, "every address of the chart has a hex"
        if true not in drawn:
            drawn[true] = _hex_view(setting, true)
        view = drawn[true]
        hexes.append(view if true == address else view.model_copy(update={"at": address}))
    sites = [
        SiteView(adventure=key, dungeon_id=dungeon_id, name=site.name, at=at)
        for (key, dungeon_id), (at, site) in chart.sites().items()
    ]
    return ChartView(
        setting_id=setting.id,
        name=setting.name.strip(),
        width=setting.region.width,
        height=setting.region.height,
        hexes=tuple(hexes),
        sites=tuple(sorted(sites, key=lambda site: (site.at, site.adventure, site.dungeon_id))),
        piles=tuple(sorted(chart.piles().values())),
    )


def _hex_view(setting: Setting, address: HexAddress) -> HexView:
    look = _look(setting, address)
    name, description = look.place or ("", "")
    return HexView(
        at=address,
        terrain=look.terrain,
        routes=tuple(RouteView(kind=route.kind, name=route.name, directions=route.ways) for route in look.routes),
        shore=look.shore,
        name=name,
        description=description,
        town_id=look.town,
        town_name="" if look.town is None else setting._towns_by_hex[address].town.name.strip(),
    )


def _march_day_view(session, journey: Journey) -> MarchDayView:
    day = _marching_day(session, journey)
    return MarchDayView(
        marched_rounds=day.marched,
        rounds_left=max(0, _MARCH_ROUNDS - day.marched),
        forced_rounds_left=max(0, _FORCED_MARCH_ROUNDS - day.marched),
        can_force=_can_force(journey, day) and day.marched < _FORCED_MARCH_ROUNDS,
        days_since_rest=journey.days_marched,
        rest_owed=_owes_rest(journey),
        days_until_rest=0 if _owes_rest(journey) else _MARCHES_PER_REST - journey.days_marched,
    )


def _move_views(session, journey: Journey, sight: _Sight) -> tuple[MoveView, ...]:
    """The view's `moves`, with the refusals and the pace that a `Travel` would have."""
    region = session._placed.setting.region
    look = sight.look
    blocked = look.edge + look.shore
    day = _marching_day(session, journey)
    obstacle = _expeditions._setting_out_refusal(session)
    rate = exploration_rate(session)
    views = []
    for direction in HexDirection:
        refusals = {
            forced: obstacle or _travel_refusal(look, journey, day, Travel(direction=direction, forced=forced))
            for forced in (False, True)
        }
        kinds = {kind for kind, _ in look.follows(direction)}
        is_open = direction not in blocked
        rounds = None
        if is_open and obstacle is None:
            rounds = (
                0
                if journey.crossed == HEX_PARTS
                else rounds_to_leave(look.terrain, rate, road="road" in kinds, crossed=journey.crossed)
            )
        arrives = {
            forced: rounds is not None and refusals[forced] is None and rounds <= max(0, limit - day.marched)
            for forced, limit in ((False, _MARCH_ROUNDS), (True, _FORCED_MARCH_ROUNDS))
        }
        views.append(
            MoveView(
                direction=direction,
                to=region.neighbour(_believed_at(journey), direction),
                open=is_open,
                follows=next((kind for kind in ("road", "trail", "river") if kind in kinds), None),
                rounds=rounds,
                # A wrong turn into water or off the map turns back to the intended crossing.
                can_lose_way=(
                    is_open
                    and (direction.turned(-1) not in blocked or direction.turned(1) not in blocked)
                    and not _keeps_course(session, sight, direction)
                ),
                forced_may_owe_rest=(
                    refusals[True] is None
                    and not _owes_rest(journey)
                    and rounds is not None
                    and rounds > 0
                    and day.marched + rounds > _MARCH_ROUNDS
                ),
                arrives_today=arrives[False],
                arrives_today_forced=arrives[True],
                rejections=tuple(filter(None, (refusals[False],))),
                forced_rejections=tuple(filter(None, (refusals[True],))),
            )
        )
    return tuple(views)


def _supplies_view(session) -> SuppliesView:
    """The view's `supplies`, from one pass over the living members' packs and one over the effects ledger.

    `light_reserve_usable` asks `_member_unable` for the modes that allow a light source, where `LightSource` is legal,
    and `_light_carry_rejection`, the carrying check `LightSource` applies, so the two can't disagree. The flag
    leaves the mode out, and a client reads `PlayerView.mode` for that.

    `food_short_first_ids` asks `_food_eaters`, the choice `consume_provisions` makes, and `water_short_ids` asks
    `_carries_water` of the same members the daily step waters, so neither can disagree with the daily step. Nothing
    here steps through the days: `food_days` is one division and the short list one choice, so a pack of any size
    costs the same.

    A companion the referee controls eats and drinks from the party's store, as the daily step feeds them, so they
    are among the members fed and in the short lists. Their pack is out of the players' sight, so it adds nothing to a
    count, carries no water for the party here, and makes no reserve light usable.
    """
    living = session.party.living_members()
    living_ids = {member.id for member in living}
    hidden = _referee_companion_ids(session)
    now = session.clock.rounds
    burning = 0
    permanent = False
    for effect in session.ledger.effects:
        if effect.target_ref not in living_ids or effect.definition.kind not in LIGHT_EFFECT_KINDS:
            continue
        if effect.definition.params.get("item_source") == "potion":
            continue
        if effect.expires_round is None:
            permanent = True
        else:
            burning = max(burning, effect.expires_round - now)
    open_flame = _party_open_flame(session)
    totals = dict.fromkeys(_TRACKED_SUPPLIES, 0)
    usable = False
    fed = _provisioned_members(session)
    fed_ids = {member.id for member in fed}
    for member in living:
        if member.id in hidden:
            continue
        counts = dict.fromkeys(_TRACKED_SUPPLIES, 0)
        for instance in member.inventory.all_instances():
            if isinstance(instance, MagicItemInstance):
                continue
            item_id = instance.template.id
            if item_id in counts:
                counts[item_id] += instance.quantity
        if member.id not in fed_ids:
            # A statue's rations and waterskin are stone, and the daily step passes it by.
            for item_id in _PROVISION_SUPPLIES:
                counts[item_id] = 0
        for item_id, count in counts.items():
            totals[item_id] += count
        if not usable and _member_unable(member, in_battle=False, in_encounter=False) is None:
            carried = {item_id for item_id, count in counts.items() if count > 0}
            usable = any(
                _light_carry_rejection(
                    member.id, source, carried, open_flame=open_flame, lantern_free=_lantern_free(session, member)
                )
                is None
                for source in ("torch", "lantern")
            )
    reserve = totals["torch"] * _burn_rounds("torch")
    if totals["lantern"] > 0:
        reserve += totals["oil_flask"] * _burn_rounds("lantern")
    rations = totals["rations_standard"] + totals["rations_iron"]
    food_days = rations // len(fed) if fed else 0
    # At the first feeding the rations don't cover, the remainder feeds that many members. Before it, every member
    # has eaten the day before, so only the next feeding reads the current days without food.
    eaters = _food_eaters(fed, rations % len(fed) if fed else 0, session.deprivation if food_days == 0 else {})
    eater_ids = {member.id for member in eaters}
    return SuppliesView(
        light_burning_rounds=burning,
        light_permanent=permanent,
        light_reserve_rounds=reserve,
        light_reserve_usable=usable,
        torches=totals["torch"],
        oil_flasks=totals["oil_flask"],
        lanterns=totals["lantern"],
        rations=rations,
        rations_standard=totals["rations_standard"],
        rations_iron=totals["rations_iron"],
        food_days=food_days,
        food_days_shared=food_days,
        food_short_first_ids=tuple(member.id for member in fed if member.id not in eater_ids),
        waterskins=totals["waterskin"],
        water_short_ids=()
        if any(_carries_water(member) for member in fed if member.id not in hidden)
        else tuple(member.id for member in fed),
    )


def _spell_sources(session) -> tuple[tuple[MemberView, ...], tuple[MemberEffectView, ...], RecruitView | None]:
    """Build the parts of the player view that can show a spell id."""
    # Use the same set of members for visible spell books and hit point events.
    members = tuple(_member_view(session, member) for member in _creatures_with_stated_hit_points(session))
    return members, _member_effects(session, _referee_companion_ids(session)), _recruit_view(session)


def _member_effects(session, hidden: frozenset[str]) -> tuple[MemberEffectView, ...]:
    """Show only the light of a companion whose sheet is hidden."""
    member_ids = {member.id for member in session.party.members}
    return tuple(
        MemberEffectView(
            character_id=effect.target_ref,
            kind=_LASTING_MODIFIER_VIEW_KIND if _is_lasting_modifier(effect) else effect.definition.kind,
            remaining_rounds=_effect_remaining_rounds(session, effect),
            **_light_fields(effect),
            **_effect_modifier_fields(session, effect),
        )
        for effect in session.ledger.effects
        if effect.target_ref in member_ids
        and (effect.target_ref not in hidden or effect.definition.kind in LIGHT_EFFECT_KINDS)
    )


def _effect_modifier_fields(session, effect) -> dict[str, Any]:
    """Only the marching rule and lasting modifiers show their modifiers, even for effects of the same kind."""
    if effect.rule == "march":
        return {"label": "March fatigue", "modifiers": effect.definition.modifiers}
    return _modifier_view_fields(session, effect) if _is_lasting_modifier(effect) else {}


def _shown_spell_ids(members, effects, recruit: RecruitView | None) -> list[str]:
    """Return the spell ids shown to the players, in the order of the view's spell maps."""
    return [
        *(spell_id for member in members for spell_id in member.spell_book),
        *(copy["spell_id"] for member in members for copy in member.memorized_spells),
        *(effect.kind for effect in effects),
        *(spell_id for member in members for spell_id in member.preparable_spells),
        *(spell_id for member in members for spell_id in member.learnable_spells),
        *(spell_id for member in members for item in member.inventory["items"] for spell_id in item.get("spells", ())),
        *(spell_id for option in (recruit.classes if recruit else ()) for spell_id in option.starting_spell_ids),
    ]


def _view_range(spell: SpellTemplate, scale: Literal[1, 3], *, reversed: bool) -> tuple[RangeSpec, str]:
    """Show the printed line unless the range changed, then give the equivalent distance in feet."""
    spec = _scaled_range(spell, scale, reversed=reversed)
    if spec == spell.range_spec_for(reversed=reversed):
        reverse = spell.reversed_form if reversed else None
        return spec, (reverse.range if reverse else None) or spell.range
    base = f"{spec.feet}’" if spec.feet is not None else ""
    if spec.per_level_feet is not None:
        return spec, f"{base}{' +' if base else ''}{spec.per_level_feet}’ per level"
    return spec, base


def _spell_names(session, shown: list[str]) -> _SpellNames:
    """Name only the spell ids that the player view shows."""
    catalog = session._spells_by_id
    if catalog is None:
        catalog = session._spells_by_id = {spell.id: spell for spell in session._all_spells.spells}
    names: dict[str, str] = {}
    reversed_names: dict[str, str] = {}
    levels: dict[str, int] = {}
    modes: dict[str, tuple[SpellModeView, ...]] = {}
    reversed_modes: dict[str, tuple[SpellModeView, ...]] = {}
    ranges: dict[str, RangeSpec] = {}
    reversed_ranges: dict[str, RangeSpec] = {}
    range_texts: dict[str, str] = {}
    reversed_range_texts: dict[str, str] = {}
    scale = _range_scale(session)
    for spell_id in shown:
        spell = catalog.get(spell_id)
        if spell is None or spell_id in names:
            continue
        names[spell_id] = spell.name
        levels[spell_id] = spell.level
        modes[spell_id] = _spell_mode_views(session, spell, reversed=False)
        ranges[spell_id], range_texts[spell_id] = _view_range(spell, scale, reversed=False)
        if spell.reversed_form is not None:
            reversed_names[spell_id] = spell.reversed_form.name
            reversed_modes[spell_id] = _spell_mode_views(session, spell, reversed=True)
            reversed_ranges[spell_id], reversed_range_texts[spell_id] = _view_range(spell, scale, reversed=True)
    return _SpellNames(
        names, reversed_names, levels, modes, reversed_modes, ranges, reversed_ranges, range_texts, reversed_range_texts
    )


class _SpellNames(NamedTuple):
    """The spell maps of the player view, built in one pass by `_spell_names`."""

    names: dict[str, str]
    reversed_names: dict[str, str]
    levels: dict[str, int]
    modes: dict[str, tuple[SpellModeView, ...]]
    reversed_modes: dict[str, tuple[SpellModeView, ...]]
    ranges: dict[str, RangeSpec]
    reversed_ranges: dict[str, RangeSpec]
    range_texts: dict[str, str]
    reversed_range_texts: dict[str, str]


def _door_targets(session) -> tuple[DoorTargetView, ...]:
    """The view's `door_targets`: the doors the party knows of on the sides of its cell.

    The list is filled while exploring or in an encounter, the modes in which a door spell can be cast or read.
    """
    if session.mode not in (SessionMode.EXPLORING, SessionMode.ENCOUNTER):
        return ()
    return tuple(
        DoorTargetView(ref=ref, direction=direction.value, door_open=state.open)
        for direction, ref, state in _known_doors_here(session)
    )


def _missile_mode(mode: SpellMode) -> bool:
    """Whether `validate_cast` asks for exactly one target per missile: an automated `up_to_n` usage with missiles."""
    return (
        mode.targeting is not None
        and mode.targeting.mode is TargetingMode.UP_TO_N
        and mode.effect is not None
        and "missiles_base" in mode.effect.params
    )


def _spell_mode_views(session, spell: SpellTemplate, *, reversed: bool) -> tuple[SpellModeView, ...]:
    """One form's usages as the view's `SpellModeView` models, with the target checks `validate_cast` makes.

    The counts mirror `validate_cast`: a `self` usage takes no target, a `single` usage one, a missile usage exactly
    `_missile_count` at the caster's level, and an `up_to_n` usage with an effect or an `hd_budget` usage at least one.
    `accepts_cells` is the inverse of `_needs_creatures` for a usage without a `door` effect, `accepts_doors` is true
    for a usage with one, and `target_group` follows `battle._cast_targets`, which
    takes an `area` usage's targets from its group, and an `hd_budget` usage's from its group when the declaration
    names no targets.

    The usages depend on the session's catalog alone, which doesn't change, so the session keeps each form's tuple
    and builds it once.
    """
    key = (spell.id, reversed)
    cached = session._spell_mode_views.get(key)
    if cached is not None:
        return cached
    views: list[SpellModeView] = []
    for mode in _form_modes(spell, reversed=reversed):
        targeting = mode.targeting.mode if mode.targeting is not None else None
        per_missile = _missile_mode(mode)
        scroll_missiles: int | None = None
        if per_missile and mode.effect is not None:
            try:
                scroll_missiles = _missile_count(mode.effect, minimum_caster_level(spell))
            except ValueError:
                scroll_missiles = None
        counted = targeting is TargetingMode.HD_BUDGET or (
            targeting is TargetingMode.UP_TO_N and mode.effect is not None
        )
        least = 1 if targeting is TargetingMode.SINGLE or counted else 0
        most = {TargetingMode.SELF: 0, TargetingMode.SINGLE: 1}.get(targeting) if targeting is not None else None
        door = mode.effect is not None and mode.effect.kind == "door"
        target_group: Literal["none", "optional", "required"] = "none"
        allies = mode.effect is not None and mode.effect.params.get("area_scope") == "allies"
        if targeting is TargetingMode.HD_BUDGET or (targeting is TargetingMode.AREA and not allies):
            target_group = "optional"
        views.append(
            SpellModeView(
                key=mode.key,
                display_name=mode.display_name,
                manual=mode.manual,
                manual_target=mode.manual_target if mode.manual else None,
                targeting=targeting,
                min_targets=least,
                max_targets=most,
                one_target_per_missile=per_missile,
                scroll_missile_count=scroll_missiles,
                accepts_cells=not _needs_creatures(mode) and not door,
                accepts_doors=door,
                target_group=target_group,
            )
        )
    result = tuple(views)
    session._spell_mode_views[key] = result
    return result


def _form_modes(spell: SpellTemplate, *, reversed: bool) -> tuple[SpellMode, ...]:
    """The usages of the normal form, or of the reverse when `reversed` is true and the spell has one."""
    return spell.reversed_form.modes if reversed and spell.reversed_form is not None else spell.modes


def _missile_counts(
    session, member, spell_ids
) -> tuple[dict[str, int], dict[str, int], dict[str, dict[str, int]], dict[str, dict[str, int]]]:
    """The member view's four missile count maps, for the spell ids the member's sheet shows.

    They are `missile_counts`, `reversed_missile_counts`, `mode_missile_counts`, and `reversed_mode_missile_counts`.
    The session keeps, for each spell in its catalog that has a missile usage in either form, the key and the effect
    of each such usage of each form, in the form's order, so a view looks up the member's ids in a small map instead of
    in the catalog. Each count is `_missile_count` at the member's level, the number `validate_cast` asks for, and the
    per-spell maps take the first usage's.
    """
    missiles = session._missile_effects
    if missiles is None:
        missiles = {}
        for spell in session._all_spells.spells:
            reverse = spell.reversed_form.modes if spell.reversed_form is not None else ()
            normal_usages = tuple((mode.key, mode.effect) for mode in spell.modes if _missile_mode(mode))
            reverse_usages = tuple((mode.key, mode.effect) for mode in reverse if _missile_mode(mode))
            if normal_usages or reverse_usages:
                missiles[spell.id] = (normal_usages, reverse_usages)
        session._missile_effects = missiles
    counts: dict[str, int] = {}
    reversed_counts: dict[str, int] = {}
    mode_counts: dict[str, dict[str, int]] = {}
    reversed_mode_counts: dict[str, dict[str, int]] = {}
    for spell_id in spell_ids:
        usages = missiles.get(spell_id)
        if usages is None or spell_id in mode_counts or spell_id in reversed_mode_counts:
            continue
        normal, reverse = usages
        if normal:
            mode_counts[spell_id] = {key: _missile_count(effect, member.level) for key, effect in normal}
            counts[spell_id] = next(iter(mode_counts[spell_id].values()))
        if reverse:
            reversed_mode_counts[spell_id] = {key: _missile_count(effect, member.level) for key, effect in reverse}
            reversed_counts[spell_id] = next(iter(reversed_mode_counts[spell_id].values()))
    return counts, reversed_counts, mode_counts, reversed_mode_counts


def _pile_view(pile: DropPile) -> PileView:
    """One known pile as the players see it, with each entry's display string and its id and count."""
    magic_items = [_masked_magic_item(item) for item in pile.magic_items]
    return PileView(
        items=(
            *(f"{entry.item_id}×{entry.quantity}" for entry in pile.items),
            *(str(item.get("name", item.get("display"))) for item in magic_items),
            *(valuable.name.strip() or valuable.kind for valuable in pile.valuables),
        ),
        coins_gp_value=pile.coins.value_gp,
        coins=pile.coins,
        contents=(
            *(PileItemView(item_id=entry.item_id, quantity=entry.quantity) for entry in pile.items),
            *(PileItemView(item_id=item.instance_id, quantity=item.quantity) for item in pile.magic_items),
            *(PileItemView(item_id=valuable.instance_id) for valuable in pile.valuables),
        ),
    )


def _visible_inventory(
    session, hidden: frozenset[str]
) -> Iterable[ItemInstance | MagicItemInstance | ValuableInstance]:
    """Yield exactly the items the sheets and companion summaries show, in display order."""
    for member in session.party.members:
        inventory = member.inventory
        if member.id in hidden:
            for item in (*inventory.wielded, inventory.worn_armour, inventory.shield):
                if item is not None:
                    yield item
        else:
            yield from inventory.all_instances()
            yield from inventory.valuables


def _item_names(
    session, piles: Iterable[DropPile], hidden: frozenset[str]
) -> tuple[dict[str, str], dict[str, str], dict[str, str], dict[str, str]]:
    # The view's `item_names`, `item_names_plural`, `valuable_names`, and `valuable_phrases`, in one walk over what
    # the view shows.
    # Each id the inventories and the known piles show gets one entry, from the first place it appears. A
    # carried stack is named from the template it embeds, which the session gave the catalog's names, and a
    # pile's stack from the session's catalog, which has the items the adventure bundles. An unidentified magic
    # item keeps its mask, and a template id is a key only for an identified item a member carries, because a
    # pile shows a magic item by its instance id alone.
    names: dict[str, str] = {}
    plurals: dict[str, str] = {}
    valuable_names: dict[str, str] = {}
    valuable_phrases: dict[str, str] = {}

    def add(item_id: str, singular: str, plural: str) -> None:
        if item_id not in names:
            names[item_id] = singular
            plurals[item_id] = plural

    def add_valuable(valuable: ValuableInstance) -> None:
        add(valuable.instance_id, *_player_item_names(valuable))
        own = _valuable_own_names(valuable)
        if own is not None:
            valuable_names[valuable.instance_id], valuable_phrases[valuable.instance_id] = own

    def add_magic_item(instance: MagicItemInstance, *, carried: bool) -> None:
        names_of_item = _player_item_names(instance)
        add(instance.instance_id, *names_of_item)
        if instance.identified and carried:
            add(instance.template_id, *names_of_item)

    for instance in _visible_inventory(session, hidden):
        if isinstance(instance, MagicItemInstance):
            add_magic_item(instance, carried=True)
        elif isinstance(instance, ValuableInstance):
            add_valuable(instance)
        else:
            add(instance.template.id, *_player_item_names(instance))
    for pile in piles:
        for item in _pile_goods(session._all_equipment, pile):
            if isinstance(item, MagicItemInstance):
                add_magic_item(item, carried=False)
            elif isinstance(item, ValuableInstance):
                add_valuable(item)
            else:
                add(item.id, *_player_item_names(item))
    return names, plurals, valuable_names, valuable_phrases


def _quest_views(session):
    """The active and failed quests, in document order, each with its status and revealed objectives.

    The walk is over the authored specs rather than the state block, so the order in the view
    is the order in the adventure, and a quest missing from the block is absent
    rather than an error, the same way an unresolvable level is.
    """
    for quest in session.adventure.quests:
        state = session.quests.get(quest.id)
        if state is None or state.status not in ("active", "failed"):
            continue
        objectives = []
        for objective in quest.objectives:
            objective_state = state.objectives.get(objective.id)
            if objective_state is None or not objective_state.revealed:
                continue
            objectives.append(
                ObjectiveView(
                    id=objective.id,
                    name=objective.name or objective.id,
                    state="complete" if objective_state.complete else "incomplete",
                )
            )
        narrative = quest.narrative
        yield QuestView(
            id=quest.id,
            name=quest.name,
            narrative=narrative.offer if narrative is not None else "",
            speaker=_speaker(narrative),
            objectives=tuple(objectives),
            status=state.status,
        )


def _visible_cell_refs(session) -> set[str]:
    refs: set[str] = set()
    for key, cells in session.dungeon_state.explored.items():
        dungeon_id, level_number = _level_key_parts(key)
        for cell in cells:
            refs.add(cell_ref(dungeon_id, level_number, cell))
    return refs


def _entered_dungeons(session):
    entered_ids: set[str] = set()
    for key in session.dungeon_state.explored:
        dungeon_id, _ = _level_key_parts(key)
        entered_ids.add(dungeon_id)
    for dungeon in session.adventure.dungeons:
        if dungeon.id in entered_ids:
            yield DungeonNameView(id=dungeon.id, name=dungeon.name, description=dungeon.description)


def _trap_state(session, ref: str, trapped: bool) -> Literal["found", "sprung", "removed"] | None:
    if not trapped:
        return None
    return _known_trap_state(session.dungeon_state, ref)


_LASTING_MODIFIER_VIEW_KIND = "lasting_modifier"
"""The `MemberEffectView.kind` of every lasting modifier, because the ledger's kind has the author's id in it."""

_TrapState = Literal["found", "sprung", "removed"]
_TRAP_STATE_RANK: dict[str, int] = {"removed": 1, "found": 2, "sprung": 3}
"""Which known state an edge shows when it has more than one known trap, highest first. A sprung trap ranks first,
because it's the only known state in which a trap can still roll, when it resets. Found ranks over removed."""


def _door_trap_states(
    session, dungeon_id: str, level_number: int, level, walked_by_area: dict[str, tuple[Position, ...]]
) -> tuple[dict[str, _TrapState], dict[Position, _TrapState]]:
    """The known states of one level's open-trigger room traps, by recorded door and by walked cell.

    [`EdgeView.trap_state`][osrlib.crawl.views.EdgeView.trap_state] states the rule. The first map
    has, keyed by `edge_key`, each door at which the session recorded the party learning of a trap.
    The second has each walked cell of a trapped area, the cells `walked_by_area` lists for the area,
    so a door on that cell shows the trap. A trap the party knows nothing about is in neither map.
    """
    doors: dict[str, _TrapState] = {}
    cells: dict[Position, _TrapState] = {}
    prefix = f"{dungeon_id}:{level_number}:"
    for area in level.areas:
        if area.trap is None or area.trap.trigger != "open":
            continue
        ref = prefix + area.id
        trap_state = _trap_state(session, ref, True)
        if trap_state is None:
            continue
        for door in session.dungeon_state.trap_doors.get(ref, ()):
            _merge_trap_state(doors, door.removeprefix(prefix), trap_state)
        for cell in walked_by_area.get(area.id, ()):
            _merge_trap_state(cells, cell, trap_state)
    return doors, cells


def _first_area(areas_by_cell: dict[Position, list[AreaSpec]], cell: Position) -> AreaSpec | None:
    """The area that `LevelSpec.area_at` gives for a cell, from what `_AdventureIndex.areas_by_cell` collected."""
    areas = areas_by_cell.get(cell)
    return areas[0] if areas else None


def _threshold_trap_cells(
    session, dungeon_id: str, level_number: int, level, walked_by_area: dict[str, tuple[Position, ...]]
) -> dict[Position, tuple[AreaSpec, _TrapState]]:
    """The cells the party knows hold one level's enter-trigger room traps, each with its area and known state.

    [`EdgeView.trap_state`][osrlib.crawl.views.EdgeView.trap_state] states the rule. A cell is here when it is a
    walked cell of the trapped area, the cells `walked_by_area` lists for the area, or the cell beyond an edge that
    `DungeonState.trap_doors` records for the trap, where a `room_traps` search found it on the threshold. The
    trap covers its whole area, but only these cells are ones the party knows to be in it, so the other cells of
    the area stay out and the map doesn't show the room's extent. A trap the party knows nothing about has no cell.
    """
    cells: dict[Position, tuple[AreaSpec, _TrapState]] = {}
    areas_by_cell = _adventure_index(session).areas_by_cell(level)
    prefix = f"{dungeon_id}:{level_number}:"
    for area in level.areas:
        if area.trap is None or area.trap.trigger != "enter":
            continue
        trap_state = _trap_state(session, prefix + area.id, True)
        if trap_state is None:
            continue
        known = list(walked_by_area.get(area.id, ()))
        for ref in session.dungeon_state.trap_doors.get(prefix + area.id, ()):
            _, _, position, side = _edge_ref_parts(ref)
            sides = (position, step(position, Direction(side)))
            known.extend(cell for cell in sides if _first_area(areas_by_cell, cell) is area)
        for cell in known:
            current = cells.get(cell)
            if current is None or _TRAP_STATE_RANK[trap_state] > _TRAP_STATE_RANK[current[1]]:
                cells[cell] = (area, trap_state)
    return cells


def _threshold_trap_state(
    areas_by_cell: dict[Position, list[AreaSpec]],
    threshold_cells: dict[Position, tuple[AreaSpec, _TrapState]],
    walked: set[Position],
    cell: Position,
    direction: Direction,
) -> _TrapState | None:
    """The known state of an enter-trigger trap on a known cell across `direction`'s side of `cell`.

    The side shows the trap only from a near cell that the party has walked and that lies outside the trap's area,
    like the cell a search found it from or a walked corridor. A neighbour the party has only seen never marks a
    side, because whether a side is marked would otherwise tell the players whether that neighbour is part of the
    room. The caller passes only a side the party can see across, an open side or an open door.
    """
    strongest: dict[str, _TrapState] = {}
    for near, far in ((cell, step(cell, direction)), (step(cell, direction), cell)):
        known = threshold_cells.get(far)
        if known is not None and near in walked and _first_area(areas_by_cell, near) is not known[0]:
            _merge_trap_state(strongest, "edge", known[1])
    return strongest.get("edge")


def _merge_trap_state(states: dict, key, trap_state: _TrapState) -> None:
    """Set `states[key]` to `trap_state` unless it already holds a state that outranks it."""
    current = states.get(key)
    if current is None or _TRAP_STATE_RANK[trap_state] > _TRAP_STATE_RANK[current]:
        states[key] = trap_state


def _door_trap_state(
    door_traps: tuple[dict[str, _TrapState], dict[Position, _TrapState]],
    key_text: str,
    cell: Position,
    direction: Direction,
) -> _TrapState | None:
    """The `EdgeView.trap_state` of the door on `direction`'s side of `cell`, whose `edge_key` is `key_text`."""
    doors, cells = door_traps
    strongest: dict[str, _TrapState] = {}
    for state in (doors.get(key_text), cells.get(cell), cells.get(step(cell, direction))):
        if state is not None:
            _merge_trap_state(strongest, key_text, state)
    return strongest.get(key_text)


def _features_here_view(explored, accepted: frozenset[str], location) -> tuple[str, ...]:
    """The handles of the caches the feature commands accept here, in the current level's feature order.

    `accepted` is what `_current_cache_handles` gives, the resolution the commands run, and the function keeps only
    the features the view lists, so the list never shows a handle the players can't already see.
    """
    if not accepted:
        return ()
    for level in explored:
        if (level.dungeon_id, level.level_number) == (location.dungeon_id, location.level_number):
            return tuple(feature.id for feature in level.features if feature.id in accepted)
    return ()


def _authored_feature_views(
    session, dungeon_id, level_number, level, known, entered_area_ids, caches, use_candidates=None
):
    """The authored features of one level that the party knows, with the attempt answers `caches` gives each cache.

    A usable feature lists its uses on offer, and their `rejections` come from the check `UseFeature` makes, against
    `use_candidates`, the features the commands resolve against where the party stands. It's `None` outside the
    modes that accept a `UseFeature`, where the view gives no answers.
    """
    features = []
    visible_features = [
        *((None, feature) for feature in level.features),
        *((area, feature) for area in level.areas for feature in area.features),
    ]
    areas_by_cell = _adventure_index(session).areas_by_cell(level)
    for area, feature in visible_features:
        if feature.cell is None:
            if area is None or area.id not in entered_area_ids:
                continue
        else:
            if feature.cell not in known:
                continue
            if area is not None and _first_area(areas_by_cell, feature.cell) is not area:
                continue
        ref = f"{dungeon_id}:{level_number}:{feature.id}"
        if feature.kind == "construction_trick" and ref not in session.dungeon_state.found_tricks:
            continue
        if _cache_unfound(session, ref, feature) or not _feature_shown(session, feature):
            continue
        handle = _authored_feature_id(session, dungeon_id, level_number, feature.id)
        uses = _feature_use_views(session, dungeon_id, level_number, feature, handle, use_candidates)
        features.append(
            MapFeatureView(
                id=handle,
                kind=feature.kind,
                description=_current_description(session, feature, ref),
                cell=feature.cell,
                area_id=area.id if area is not None and area.id in entered_area_ids else None,
                trap_state=_trap_state(session, ref, feature.trap is not None),
                emptied=feature.kind == "treasure_cache" and ref in session.dungeon_state.emptied_caches,
                **caches.get(handle, {}),
                use_label=uses[0].label if len(uses) == 1 else "",
                use_rejections=_only_use_rejections(session, handle, use_candidates) if len(uses) == 1 else (),
                uses=uses,
            )
        )
    return features


def _town_feature_views(session) -> tuple[MapFeatureView, ...]:
    """The features of the town the players see now, each as `_authored_feature_views` shows one of a dungeon.

    Their acts' rejections come from the check `UseFeature` makes while the party is in town. In any other mode the
    view gives no answers.
    """
    shown = _town_feature_candidates(session)
    candidates = shown if session.mode is SessionMode.TOWN else None
    views = []
    for resolved in shown:
        feature = resolved.feature
        if feature is None:  # unreachable: every candidate in town is an authored feature
            continue
        uses = _feature_use_views(session, None, None, feature, resolved.public_id, candidates)
        only = _only_use_rejections(session, resolved.public_id, candidates) if len(uses) == 1 else ()
        views.append(
            MapFeatureView(
                id=resolved.public_id,
                kind="custom",
                description=_current_description(session, feature),
                use_label=uses[0].label if len(uses) == 1 else "",
                use_rejections=only,
                uses=uses,
            )
        )
    return tuple(views)


def _only_use_rejections(session, handle: str, use_candidates) -> tuple[Rejection, ...]:
    """The answer a `UseFeature` with no `use_id` gets for a feature with one use on offer, or none in other modes.

    It differs from the use's own `rejections` only in the params, which echo no `use`.
    """
    if use_candidates is None:
        return ()
    return tuple(_use_feature_rejections(session, handle, candidates=use_candidates)[0])


def _feature_use_views(
    session, dungeon_id: str | None, level_number: int | None, feature: FeatureSpec, handle: str, use_candidates
) -> tuple[FeatureUseView, ...]:
    """The uses of a feature on offer now, each under its handle with its price and what the command would answer."""
    views = []
    for use in _shown_uses(session, feature):
        use_handle = _use_handle(session, dungeon_id, level_number, feature.id, use.id)
        rejections: tuple[Rejection, ...] = ()
        member_rejections: dict[str, tuple[Rejection, ...]] = {}
        if use_candidates is not None:
            rejections, member_rejections = _use_rejections_by_member(session, handle, use_handle, use_candidates)
        views.append(
            FeatureUseView(
                id=use_handle,
                label=use.label,
                price=None if use.price is None else _price_view(session, use.price),
                rejections=rejections,
                member_rejections=member_rejections,
            )
        )
    return tuple(views)


def _price_view(session, price: PriceSpec) -> PriceView:
    """A price as the players read it, with each item named as an inventory names it."""
    items = []
    for item in price.items:
        item_id = ""
        if item.item_id in session.valuable_ids:
            spec = session._authored_pieces[item.item_id]
            # A grant can leave its value and weight to a roll, and the names depend on neither.
            piece = ValuableInstance(
                instance_id="", kind=spec.kind, name=spec.name, phrase=spec.phrase, value_gp=0, weight_coins=0
            )
            own = _valuable_own_names(piece)
            names = (own[0], own[0]) if own is not None else (spec.kind, spec.kind)
        else:
            try:
                template = session.effective_equipment.get(item.item_id)
            except ValueError:
                magic = load_magic_items().get(item.item_id)
                names = magic.display_name, magic.display_name_plural
            else:
                item_id = template.id
                names = _player_item_names(template)
        items.append(PriceItemView(item_id=item_id, name=names[0], name_plural=names[1], quantity=item.quantity))
    return PriceView(value_cp=price.value_cp, items=tuple(items))


def _generated_caches_by_level(session) -> dict[tuple[str, int], list[tuple[str, GeneratedCache, Position]]]:
    """The generated caches of each level, by dungeon id and level number, each with its id and its cell."""
    levels: dict[tuple[str, int], list[tuple[str, GeneratedCache, Position]]] = {}
    for cache_id, cache in session.dungeon_state.generated_caches.items():
        location = _parse_cell_location(session, cache.cell_ref)
        if location is not None:
            levels.setdefault(location[:2], []).append((cache_id, cache, location[2]))
    return levels


def _generated_feature_views(session, dungeon_id, level_number, level, generated, known, entered_area_ids, caches):
    """The caches among `generated`, the ones `_generated_caches_by_level` gives for the level, that the party knows."""
    features = []
    areas_by_cell = _adventure_index(session).areas_by_cell(level)
    finder = _CacheFinder(session)
    for cache_id, cache, cell in generated:
        if cell not in known or not finder.available(cache):
            continue
        area = _first_area(areas_by_cell, cell)
        handle = _generated_feature_id(session, dungeon_id, level_number, cache_id)
        features.append(
            MapFeatureView(
                id=handle,
                kind="generated_cache",
                description="",
                cell=cell,
                area_id=area.id if area is not None and area.id in entered_area_ids else None,
                trap_state=None,
                **caches.get(handle, {}),
            )
        )
    return sorted(features, key=lambda feature: feature.id)


_PLAIN_EDGE_VIEWS = {kind.value: EdgeView(kind=kind.value) for kind in EdgeKind}
"""The view of an edge that isn't a door, for each edge kind. `EdgeView` is frozen, so every level's map shares them."""


class _StandingGroup(NamedTuple):
    """The living monsters of a recorded keyed group under its label, for `_group_kind` and `_group_intro` to read."""

    monster_ids: list[str]
    label: str


def _calm_area_groups(session) -> tuple[AreaSpec, dict[str, Any]] | None:
    """The party's area and its `EnteredAreaView` fields for the calm group there, or `None` with no such group.

    `_calm_group_here` decides, as it does for `Approach`, so the view lists a group exactly where the command accepts
    one. The labels, kinds, and texts come from the functions an encounter's groups use. The call draws nothing.
    """
    calm = _calm_group_here(session)
    if calm is None:
        return None
    area, area_ref, stance = calm
    assert area.encounter is not None, "_calm_group_here gives an area with a keyed encounter"
    groups = []
    for record in session.dungeon_state.keyed_groups[area_ref]:
        standing = [
            monster
            for monster_id in record.monster_ids
            if (monster := session.monsters.get(monster_id)) is not None and not has_condition(monster, Condition.DEAD)
        ]
        if not standing:
            continue
        label, label_plural = _group_labels(session, standing)
        group = _StandingGroup(monster_ids=[monster.id for monster in standing], label=label)
        family_id, categories = _group_kind(session, group)
        groups.append(
            AreaGroupView(
                label=label,
                label_plural=label_plural,
                family_id=family_id,
                categories=categories,
                intro=_group_intro(session, group),
                count=len(standing),
                stance="friendly" if stance is ReactionResult.FRIENDLY else "indifferent",
            )
        )
    return area, {"groups": tuple(groups), "groups_description": _current_description(session, area.encounter)}


def _explored_levels(session, attempts: _AttemptRejections = _NO_ATTEMPTS):
    """Yield the map of each level the party knows, with `attempts` on the party's cell and the caches there."""
    reveal_key, reveal_cells = _light_reveal(session)
    location = session.dungeon_state.location
    dungeon_state = session.dungeon_state
    calm = _calm_area_groups(session)
    generated = _generated_caches_by_level(session)
    keys = list(dungeon_state.explored)
    keys.extend(key for key in dungeon_state.seen if key not in dungeon_state.explored)
    for key in keys:
        dungeon_id, level_number = _level_key_parts(key)
        try:
            level = _adventure_index(session).level(dungeon_id, level_number)
        except ValueError:
            continue
        # Visible equals walked cells, plus the persisted seen cells the party's
        # light has shown it (map memory, in `DungeonState.seen`), plus what its
        # light reveals from the current cell right now, so lighting a torch draws
        # the room immediately, without a footstep or even a command between the
        # ledger and the view.
        visible = list(dungeon_state.explored.get(key, []))
        known = set(visible)
        for cell in dungeon_state.seen.get(key, []):
            if cell not in known:
                visible.append(cell)
                known.add(cell)
        if key == reveal_key:
            visible.extend(cell for cell in reveal_cells if cell not in known)
        known = set(visible)
        walked = set(dungeon_state.explored.get(key, []))
        # The area of each walked cell that an area lists, as `level.area_at` gives it: the first area to list it.
        walked_areas: dict[Position, AreaSpec] = {}
        for area in level.areas:
            for cell in area.cells:
                if cell in walked:
                    walked_areas.setdefault(cell, area)
        areas = []
        entered_area_ids = set()
        walked_by_area: dict[str, tuple[Position, ...]] = {}
        for area in level.areas:
            walked_cells = tuple(cell for cell in area.cells if walked_areas.get(cell) is area)
            if not walked_cells:
                continue
            entered_area_ids.add(area.id)
            walked_by_area[area.id] = walked_cells
            areas.append(
                EnteredAreaView(
                    id=area.id,
                    name=area.name,
                    description=_current_description(session, area),
                    cells=walked_cells,
                    handle=_area_handle(session, dungeon_id, level_number, area.id),
                    trap_state=_trap_state(session, f"{dungeon_id}:{level_number}:{area.id}", area.trap is not None),
                    **(calm[1] if calm is not None and calm[0] is area else {}),
                )
            )
        current = (dungeon_id, level_number) == (location.dungeon_id, location.level_number)
        caches = attempts.caches if current else {}
        doors = attempts.doors if current else {}
        features = [
            *_authored_feature_views(
                session, dungeon_id, level_number, level, known, entered_area_ids, caches, attempts.candidates
            ),
            *_generated_feature_views(
                session,
                dungeon_id,
                level_number,
                level,
                generated.get((dungeon_id, level_number), ()),
                known,
                entered_area_ids,
                caches,
            ),
        ]
        # A hidden transition the party hasn't found isn't on the map, and a hidden passage's side stays the wall
        # it is in the level's edges.
        shown = [
            transition
            for transition in level.transitions
            if not _transition_unfound(session, dungeon_id, level_number, transition)
        ]
        transitions = tuple(
            TransitionView(position=transition.position, kind=transition.kind, side=transition.side)
            for transition in shown
            if transition.position in known
        )
        entrance = level.entrance if level.entrance in known else None
        # A passage's side is a wall in the level's edges, but the party walks through it, so
        # the view reports it as open.
        passage_edges = {
            edge_key(transition.position, transition.side)
            for transition in shown
            if transition.kind == "passage" and transition.side is not None
        }
        areas_by_cell = _adventure_index(session).areas_by_cell(level)
        door_traps = _door_trap_states(session, dungeon_id, level_number, level, walked_by_area)
        threshold_cells = _threshold_trap_cells(session, dungeon_id, level_number, level, walked_by_area)
        edges: dict[str, EdgeView] = {}
        for cell in visible:
            for direction in Direction:
                key_text = edge_key(cell, direction)
                if key_text in edges:
                    continue
                if key_text in passage_edges:
                    edges[key_text] = _PLAIN_EDGE_VIEWS["open"]
                    continue
                edge = level._edge_at(cell, direction, key_text)
                if edge.kind is EdgeKind.DOOR and edge.door is not None:
                    ref = edge_ref(dungeon_id, level_number, cell, direction)
                    state = session.dungeon_state.doors.get(ref)
                    if edge.door.kind == "secret" and (state is None or not state.discovered):
                        edges[key_text] = _PLAIN_EDGE_VIEWS["wall"]
                        continue
                    door_open = bool(state.open) if state is not None else edge.door.starts_open
                    trap_state = _door_trap_state(door_traps, key_text, cell, direction)
                    if door_open and threshold_cells:
                        beyond = _threshold_trap_state(areas_by_cell, threshold_cells, walked, cell, direction)
                        if beyond is not None:
                            strongest: dict[str, _TrapState] = {} if trap_state is None else {"edge": trap_state}
                            _merge_trap_state(strongest, "edge", beyond)
                            trap_state = strongest["edge"]
                    edges[key_text] = EdgeView(
                        kind="door",
                        door_open=door_open,
                        door_stuck=not door_open and state is not None and state.known_stuck,
                        door_locked=not door_open and state is not None and state.lock_observation is not None,
                        door_wedged=bool(state.wedged) if state is not None else False,
                        door_held=state is not None and state.known_held and _held(session, state),
                        door_wizard_locked=state is not None
                        and state.known_wizard_locked
                        and state.wizard_lock_level is not None,
                        trap_state=trap_state,
                        **doors.get(key_text, {}),
                    )
                elif edge.kind is EdgeKind.OPEN and threshold_cells:
                    trap_state = _threshold_trap_state(areas_by_cell, threshold_cells, walked, cell, direction)
                    edges[key_text] = (
                        _PLAIN_EDGE_VIEWS["open"]
                        if trap_state is None
                        else EdgeView(kind="open", trap_state=trap_state)
                    )
                else:
                    edges[key_text] = _PLAIN_EDGE_VIEWS[edge.kind.value]
        yield ExploredLevelView(
            dungeon_id=dungeon_id,
            level_number=level_number,
            name=level.name,
            description=level.description,
            cells=tuple(visible),
            edges=edges,
            areas=tuple(areas),
            features=tuple(features),
            transitions=transitions,
            entrance=entrance,
            light=level.light,
        )


def _member_view(session, member, *, between_games: bool = False) -> MemberView:
    """Build one member's sheet, omitting orders and spell choices between games."""
    from osrlib.crawl._spells import _needs_sleep, _prepare_now, _spell_lists

    definition = member.definition
    profile = caster_profile(definition)
    if between_games:
        can_prepare_now = False
        needs_sleep_to_prepare = profile is not None and _needs_sleep(session, member)
        preparable_spells = learnable_spells = ()
    else:
        can_prepare_now, needs_sleep_to_prepare = _prepare_now(session, member, profile)
        preparable_spells, learnable_spells = _spell_lists(session, member)
    missile_counts, reversed_missile_counts, mode_missile_counts, reversed_mode_missile_counts = _missile_counts(
        session,
        member,
        (
            *member.spell_book,
            *(copy.spell_id for copy in member.memorized_spells),
            *preparable_spells,
            *learnable_spells,
        ),
    )
    thief_skills = {}
    if definition.thief_skills:
        thief_skills = definition.thief_skills[member.level - 1].model_dump(exclude={"level"})
    shown = _armour_as_tested(member)
    return MemberView(
        id=member.id,
        name=member.name,
        class_id=member.class_id,
        class_name=definition.name,
        level=member.level,
        current_hp=member.current_hp,
        max_hp=member.max_hp,
        conditions=tuple(dict.fromkeys(active.condition.value for active in member.conditions)),
        inventory=_masked_inventory(member, _range_scale(session)),
        memorized_spells=tuple(copy.model_dump(mode="json") for copy in member.memorized_spells),
        encounter_rate_feet=_encounter_rate_feet(session, member),
        race=member.race,
        alignment=member.alignment.value,
        title=level_title(definition, member.level),
        xp=member.xp,
        xp_next_level=definition.row(member.level + 1).xp if member.level < definition.max_level else None,
        scores={ability.value: member.scores[ability] for ability in AbilityScore},
        effective_strength=member.effective_strength,
        melee_modifier=member.melee_modifier,
        missile_modifier=member.missile_modifier,
        initiative_modifier=member.initiative_modifier,
        hit_point_modifier=member.hit_point_modifier,
        magic_save_modifier=member.magic_save_modifier,
        npc_reaction_modifier=member.npc_reaction_modifier,
        open_doors_chance=member.open_doors_chance,
        thac0=member.thac0,
        attack_bonus=member.attack_bonus,
        armour_class=shown.armour_class,
        armour_class_ascending=shown.armour_class_ascending,
        saves=member.saves.model_dump(),
        movement_rate_feet=_scaled_feet(_member_movement_rate(session, member), _range_scale(session)),
        encumbrance=_encumbrance_view(session, member),
        languages=member.languages,
        spell_book=member.spell_book,
        spell_slots=definition.row(member.level).spell_slots,
        preparable_spells=preparable_spells,
        learnable_spells=learnable_spells,
        missile_counts=missile_counts,
        reversed_missile_counts=reversed_missile_counts,
        mode_missile_counts=mode_missile_counts,
        reversed_mode_missile_counts=reversed_mode_missile_counts,
        reverses_at=None if profile is None else _reverses_at(profile),
        can_prepare_now=can_prepare_now,
        needs_sleep_to_prepare=needs_sleep_to_prepare,
        thief_skills=thief_skills,
        kind=session.party.kind_of(member.id),
        controller_id=session.party.controller_of(member.id),
        ordered_by=None if between_games else _control._ordered_by(session, member.id),
        retainer=_retainer_view(member, session.party.retainer_record(member.id)),
        retainer_limit=session.party.retainer_limit(member.id),
        reputation=session.party_state.reputation.get(member.id, 0),
    )


def _companion_view(session, member) -> CompanionView:
    """What the party can observe of a companion the referee controls, read from the live character.

    The class is the one the adventure's author wrote for the players to see, when the companion joined from the
    adventure's characters and the author wrote one, and the companion's own otherwise.
    """
    shown = _apparent_class(member, session.party.companion_record(member.id))
    inventory = member.inventory
    scale = _range_scale(session)
    return CompanionView(
        id=member.id,
        name=member.name,
        class_id=shown.id,
        class_name=shown.name,
        wielded=tuple(_one_in_hand(instance, scale) for instance in inventory.wielded),
        worn_armour=_one_in_hand(inventory.worn_armour, scale) if inventory.worn_armour is not None else None,
        shield=_one_in_hand(inventory.shield, scale) if inventory.shield is not None else None,
        conditions=tuple(dict.fromkeys(active.condition.value for active in member.conditions)),
        dead=has_condition(member, Condition.DEAD),
    )


def _apparent_class(member: Character, record: CompanionRecord | None) -> ClassDefinition:
    """The class that a companion the referee controls shows the players: the author's disguise, or their own."""
    disguise = None if record is None or record.appears_as is None else load_classes().get(record.appears_as)
    return disguise or member.definition


def _away_view(session, record: MemberRecord, *, towns: Mapping[str, tuple[str | None, str]] | None = None) -> AwayView:
    """A character who is away, with a companion the referee controlled shown as `_companion_view` shows them."""
    character = record.character
    companion = record.companion
    hidden = companion is not None and companion.controller_id is None and not _control._referee_absent(session)
    shown = _apparent_class(character, companion) if hidden else character.definition
    if towns is not None:
        town_id, town_name = towns.get(record.town, (None, ""))
    else:
        town_id = _away._town_on_map(session, record)
        town_name = ""
        if town_id is not None:
            town_name = session._placed.towns[town_id].name
        elif record.town == session._town_key:
            town_name = session._town.name
    return AwayView(
        id=_control._member_id(character),
        name=character.name,
        class_id=shown.id,
        class_name=shown.name,
        kind=_away._kind_when_left(record),
        level=None if hidden else character.level,
        town_id=town_id,
        town_name=town_name,
        conditions=tuple(dict.fromkeys(active.condition.value for active in character.conditions)),
        dead=has_condition(character, Condition.DEAD),
    )


def _retainer_view(member: Character, record: RetainerRecord | None) -> RetainerView | None:
    """A retainer's terms as the players see them: the record without the loyalty score and the controller."""
    if record is None:
        return None
    return RetainerView(
        employer_id=record.employer_id,
        wage_cp_per_day=record.wage_cp_per_day,
        treasure_share_pct=record.treasure_share_pct,
        xp_share_pct=record.xp_share_pct,
        owed_cp=record.owed_cp,
        deserting=record.deserting,
        unsettled=record.unsettled,
        adventure_share_cp=record.adventure_share_cp,
        loyalty_bonus_cp=_pay._loyalty_bonus_cp(member, record),
    )


def _encumbrance_view(session, member) -> EncumbranceView:
    """The member's load and limits, from the functions that set their movement rate.

    A member who can't carry heavy items has the lower limit of `_party_members._load_limit_coins` under detailed
    encumbrance, so `max_load_coins` and `treasure_room_coins` give it, and the bands stop at it.
    """
    mode = session.ruleset.encumbrance
    inventory = member.inventory
    limit = _load_limit_coins(session, member)
    return EncumbranceView(
        mode=mode.value,
        carried_coins=tracked_weight_coins(inventory, mode),
        max_load_coins=limit,
        movement_bands=tuple(
            EncumbranceBandView(
                up_to_coins=up_to,
                movement_rate_feet=_scaled_feet(_slowed_rate(session, member, rate), _range_scale(session)),
            )
            for up_to, rate in _movement_bands(inventory, mode)
            if limit is None or up_to <= limit
        ),
        carrying_treasure=member.carrying_treasure,
        treasure_room_coins=_room_left_coins(inventory, mode, limit=limit),
    )


def _encounter_rate_feet(session, member) -> int:
    """The member's encounter rate in feet per round, doubled by *haste*, as a battle moves them."""
    from osrlib.crawl.battle import _encounter_rate, _haste_multiplier

    return _encounter_rate(member, session) * _haste_multiplier(session, member.id, "movement_multiplier")


def _round_commands(session) -> tuple[str, ...]:
    """List orders that spend an encounter round, including one the party loses to a woodland ambush."""
    if session.mode is not SessionMode.ENCOUNTER:
        return ()
    return tuple(
        command.model_fields["command_type"].default
        for command in ALL_COMMAND_CLASSES
        if command.command_kind is CommandKind.PLAY
        and session.mode in command.allowed_modes_under(session.ruleset)
        and command not in (TakeControl, Evade)
        and (command is not EngageBattle or session.encounter.party_skip_rounds)
        and (command is not ReadyItem or session.ruleset.readying_takes_action)
    )


def _encounter_view(session) -> EncounterView | None:
    from osrlib.core.combat import cannot_move
    from osrlib.crawl._tactical_battle import _group_distance as _tactical_group_distance
    from osrlib.crawl._tactical_battle import _group_sight as _tactical_group_sight
    from osrlib.crawl._tactical_battle import _seen_monsters as _tactical_seen_monsters
    from osrlib.crawl._tactical_hex import _awaits_grid
    from osrlib.crawl._tactical_turns import _acting_members
    from osrlib.crawl.battle import (
        _able_declarers,
        _back_stabbers,
        _check_declaration,
        _formation_width,
        _group_front_ranks,
        _group_sight,
        _judge_declaration,
        _placement,
        _ranks_toward_nearest,
        _signed_distance,
    )
    from osrlib.crawl.tactical import OPEN_FIELD_FEET

    state = session.encounter
    if state is None:
        return None
    battle = session.battle
    placement = _placement(session)
    living_ids = [member.id for member in session.party.living_members()]
    hidden_ids = _referee_companion_ids(session)
    # Use the next round's check in a dungeon. On a hex, don't reveal a hidden morale score.
    pursuer_ids = set()
    if state.pursuit is not None:
        pursuer_ids = {group.id for group in _chase_pursuers(session, state.pursuit)}
    elif state.flight is not None and not state.flight.caught and battle is None:
        # Everyone who didn't give chase stayed on the hex that the party ran from.
        pursuer_ids = {group.id for group in state.groups if _group_able_to_pursue(session, group)}
    # The movement events' rank fields read the same function, so a client that applies them arrives at this view.
    group_front_ranks = _group_front_ranks(session, placement) if battle is not None else {}
    grid_seen = (
        _tactical_seen_monsters(session, battle.grid) if battle is not None and battle.grid is not None else frozenset()
    )
    departed = {left.id for left in battle.grid.left} if battle is not None and battle.grid is not None else set()
    groups = []
    for group in state.groups:
        members = [session.combatant(monster_id) for monster_id in group.monster_ids]
        living = [monster for monster in members if not has_condition(monster, Condition.DEAD)]
        held = {monster.id: {active.condition.value for active in monster.conditions} for monster in living}
        conditions = sorted(set().union(*held.values()))
        family_id, categories = _group_kind(session, group)
        # Positions, reach, and sight exist only in a battle. Each reads the party's own state and the group's
        # distance, which the view already shows, so none of them tells the players anything new about the group.
        distances: dict[str, int] = {}
        distance_feet: int | None = group.distance_feet
        front_rank: tuple[str, ...] = ()
        lit: bool | None = None
        seen_by: tuple[str, ...] = ()
        approaching = waiting_or_unseen = False
        if battle is not None:
            distances = {member_id: _signed_distance(session, member_id, group) for member_id in living_ids}
            front_rank = group_front_ranks[group.id]
            lit, seen_by = (
                _tactical_group_sight(session, battle.grid, group)
                if battle.grid is not None
                else _group_sight(session, group, placement)
            )
            # A companion the referee controls may see by infravision, which would say what race they are, so the
            # players learn only what the members whose sheets they see can see.
            seen_by = tuple(member_id for member_id in seen_by if member_id not in hidden_ids)
            known = bool(seen_by)
            if battle.grid is not None:
                # On the grid the distance is measured to the monsters `TacticalView.combatants` lists, and the
                # players see the conditions of a group with a monster there, whoever has it in view.
                distance_feet = _tactical_group_distance(session, battle.grid, group)
                known = any(monster_id in grid_seen for monster_id in group.monster_ids)
                approaching = group.id in battle.grid.approaching
                waiting_or_unseen = not (known or approaching or group.fled) and any(
                    monster.id not in departed for monster in living
                )
            if not known:
                # In a battle the players see a group's conditions only while they can see the group.
                held, conditions = {}, []
        groups.append(
            EncounterGroupView(
                id=group.id,
                # The player events that name a group read the same function, so they never say more than the view.
                **_group_fields(session, group),
                family_id=family_id,
                categories=categories,
                intro=_group_intro(session, group),
                distance_feet=distance_feet,
                approaching=approaching,
                waiting_or_unseen=waiting_or_unseen,
                visible_conditions=tuple(conditions),
                condition_counts={
                    condition: sum(condition in values for values in held.values()) for condition in conditions
                },
                fled=group.fled,
                fleeing=group.fleeing,
                pursuing=group.id in pursuer_ids,
                member_distance_feet={} if battle is not None and battle.grid is not None else distances,
                front_rank=() if battle is not None and battle.grid is not None else front_rank,
                lit=lit,
                seen_by=seen_by,
                members=tuple(
                    EncounterMemberView(
                        id=member.id,
                        status=(
                            "defeated" if has_condition(member, Condition.DEAD) else "fled" if group.fled else "alive"
                        ),
                        conditions=(
                            tuple(sorted(held[member.id]))
                            if member.id in held
                            and not group.fled
                            and Condition.INVISIBLE.value not in held[member.id]
                            and (battle is None or battle.grid is None or member.id in grid_seen)
                            else ()
                        ),
                        helpless=bool(seen_by)
                        and not has_condition(member, Condition.DEAD)
                        and not has_condition(member, Condition.INVISIBLE)
                        and any(has_condition(member, condition) for condition in _HELPLESS),
                    )
                    for member in members
                ),
            )
        )
    declarers = _able_declarers(session)
    fired = battle.fired_last_round if battle is not None and session.ruleset.weapon_reload else ()
    can_hide: tuple[str, ...] = ()
    hiding: tuple[str, ...] = ()
    can_back_stab: tuple[str, ...] = ()
    # `front_rank` is the first of these rows, so the two never disagree.
    ranks = tuple(tuple(row) for row in _ranks_toward_nearest(session, placement))
    tactical = battle is not None and battle.grid is not None
    immobile = tuple(member.id for member in declarers if cannot_move(member))
    if tactical:
        # A battle on the grid has no ranks, distances, or declarers for a `ResolveBattleRound`.
        declarers = []
        ranks = ()
    if battle is not None and not tactical:
        # The lists come from the checks the round runs, so the view never offers what the session refuses.
        can_hide = tuple(
            member.id
            for member in declarers
            if not _check_declaration(
                session, BattleDeclaration(character_id=member.id, action="hide"), member, placement=placement
            )[0]
        )
        # The player view lists who is hiding. How each roll went stays in `BattleState.hiding`, for the referee.
        hiding = tuple(member.id for member in session.party.members if member.id in battle.hiding)
        can_back_stab = _back_stabbers(session, declarers)
    # Each answer comes from the check the command or the round runs, and neither reads what the monsters are.
    turnings: dict[str, tuple[Rejection, ...]] = {}
    if session.mode in TurnUndead.allowed_modes:
        turnings = {
            member.id: tuple(_turn_undead_rejections(session, member.id)[1]) for member in session.party.members
        }
    elif battle is not None and session.mode is SessionMode.BATTLE:
        turnings = {
            member.id: tuple(
                _judge_declaration(
                    session, BattleDeclaration(character_id=member.id, action="turn_undead"), member, placement
                ).rejections
            )
            for member in declarers
        }
    readyings: dict[str, tuple[ReadyItemOption, ...]] = {}
    if session.mode in ReadyItem.allowed_modes_under(session.ruleset):
        # The map judges the command for each member who can send it now: every member in an encounter, each declarer
        # between an abstract battle's rounds, and each member who may act on a grid.
        if session.mode is SessionMode.BATTLE:
            senders = list(declarers)
        elif session.mode is SessionMode.TACTICAL:
            acting = _acting_members(session, battle.grid) if battle is not None and battle.grid is not None else ()
            senders = [member for member in session.party.members if member.id in acting]
        else:
            senders = list(session.party.members)
        readyings = {
            member.id: tuple(_ready_item_option(session, member, item_id) for item_id in _readyable_ids(member))
            for member in senders
        }
    elif battle is not None and session.mode is SessionMode.BATTLE:
        readyings = {
            member.id: tuple(
                ReadyItemOption(
                    item_id=item_id,
                    rejections=tuple(
                        _judge_declaration(
                            session,
                            BattleDeclaration(character_id=member.id, action="ready_item", item_id=item_id),
                            member,
                            placement,
                        ).rejections
                    ),
                    puts_away=_ready_rejections(member, item_id).put_away_ids,
                )
                for item_id in _readyable_ids(member)
            )
            for member in declarers
        }
    # The players give no orders to a companion the referee controls, so the lists and maps of what a member could
    # declare leave such a companion out. Each would also state part of the hidden sheet: who can hide or back-stab
    # and who turns undead say the class, and the items to ready are the pack.
    hidden = _referee_companion_ids(session)
    if hidden:
        can_hide = tuple(member_id for member_id in can_hide if member_id not in hidden)
        hiding = tuple(member_id for member_id in hiding if member_id not in hidden)
        can_back_stab = tuple(member_id for member_id in can_back_stab if member_id not in hidden)
        turnings = {member_id: answer for member_id, answer in turnings.items() if member_id not in hidden}
        readyings = {member_id: options for member_id, options in readyings.items() if member_id not in hidden}
    surprise_matters = (
        battle is None
        and state.pursuit is None
        and state.flight is None
        and (state.round == 0 or session.dungeon_state.location.kind == "wilderness")
    )
    return EncounterView(
        groups=tuple(groups),
        stance=state.stance,
        description=state.description,
        party_surprised=surprise_matters and state.party_surprised,
        monsters_surprised=surprise_matters and _monsters_still_surprised(state),
        in_battle=battle is not None,
        battle_round=battle.round if battle is not None else None,
        grid_at_feet=OPEN_FIELD_FEET if _awaits_grid(session) else None,
        round_commands=_round_commands(session),
        pursuit_gap_feet=state.pursuit.gap_feet if state.pursuit is not None else None,
        flight_days=state.flight.days if state.flight is not None else None,
        evade_returns_to=_way_back(session, state) if state.fled_through is None else None,
        declarers=tuple(member.id for member in declarers),
        front_rank=ranks[0] if ranks else (),
        ranks=ranks,
        immobile=immobile,
        reloading=tuple(fired),
        can_hide=can_hide,
        hiding=hiding,
        can_back_stab=can_back_stab,
        advance_feet=(
            {member_id: battle.advance_feet.get(member_id, 0) for member_id in living_ids}
            if battle is not None and not tactical
            else {}
        ),
        formation_width=_formation_width(session),
        party_free_round=battle is not None
        and (
            battle.monsters_hold_rounds > 0
            or (battle.grid is not None and battle.grid.round is not None and battle.grid.round.monsters_held)
        ),
        # The answers come from the check the handler runs, so the view never offers a drop the session refuses.
        evade_rejections=(
            {drop: tuple(_evade_rejections(session, drop)) for drop in _EVADE_DROPS}
            if session.mode in Evade.allowed_modes
            else {}
        ),
        turn_undead_rejections=turnings,
        ready_items=readyings,
        readying_takes_action=session.ruleset.readying_takes_action,
        engage_rejections=(tuple(_engage_rejections(session)) if session.mode in EngageBattle.allowed_modes else ()),
        tactical=_tactical_view(session, groups),
    )


def _ready_item_option(session, member, item_id: str) -> ReadyItemOption:
    """The session's answer to a [`ReadyItem`][osrlib.crawl.commands.ReadyItem] of the item now, from its check."""
    readying, rejections = _ready_item_rejections(session, member.id, item_id)
    return ReadyItemOption(
        item_id=item_id,
        rejections=tuple(rejections),
        puts_away=readying.put_away_ids if readying is not None else (),
    )


def _tactical_view(session, groups: list[EncounterGroupView]) -> TacticalView | None:
    from osrlib.crawl import _tactical_monsters
    from osrlib.crawl._tactical_battle import (
        _able,
        _grid,
        _is_member,
        _is_open_field,
        _movement_left,
        _on_hex,
        _present,
        _seen_monsters,
        _seen_squares,
        _shown_blocked,
        _shown_exits,
        _shown_walls,
    )
    from osrlib.crawl._tactical_turns import _acting_members, _block, _individual, _session_played

    grid = _grid(session)
    if grid is None:
        return None
    present = _present(session, grid)
    seen = seen_monsters = _seen_monsters(session, grid)
    group_of = {monster_id: group.id for group in session.encounter.groups for monster_id in group.monster_ids}
    members = [member.id for member in session.party.members if member.id in present]
    monsters = [
        monster_id
        for group in session.encounter.groups
        for monster_id in group.monster_ids
        if monster_id in present and monster_id in seen
    ]
    round_ = grid.round
    finished = set(round_.finished) if round_ is not None else set()
    combatants = []
    for combatant_id in (*members, *monsters):
        where = grid.positions[combatant_id]
        member = _is_member(session, combatant_id)
        group = (
            None
            if member
            else next(group.id for group in session.encounter.groups if combatant_id in group.monster_ids)
        )
        combatants.append(
            TacticalCombatantView(
                id=combatant_id,
                group_id=group,
                square=where.square,
                facing=where.facing.value,
                side="party" if member else "monsters",
                able=_able(session, combatant_id),
                turn_over=combatant_id in finished,
            )
        )
    battlefield = grid.battlefield
    squares = _seen_squares(session, grid)

    monster_entry = None
    if _on_hex(session) and any(group.approaching and group.count for group in groups):
        # A supplied anchor can be the starting square of an invisible monster. Decide whether to show
        # it only from public counts and figures, so a waiting monster hides it just the same.
        public_field = session.encounter.supplied_field is None and _is_open_field(grid)
        at_hand = sum(group.count for group in groups if not (group.approaching or group.fled))
        if public_field or len(monsters) == at_hand:
            monster_entry = grid.monster_anchor

    listed = {*members, *monsters}
    individual = _individual(session)
    block = _block(session, round_) if round_ is not None else []
    return TacticalView(
        width=battlefield.width if squares is None else None,
        height=battlefield.height if squares is None else None,
        origin=battlefield.origin if squares is None else None,
        seen=None if squares is None else tuple(sorted(squares, key=lambda square: (square[1], square[0]))),
        blocked=_shown_blocked(session, grid),
        walls=_shown_walls(session, grid),
        exits=_shown_exits(session, grid),
        combatants=tuple(combatants),
        waiting=tuple(combatant_id for combatant_id in grid.waiting if _is_member(session, combatant_id)),
        monster_entry=monster_entry,
        left=tuple(left.id for left in grid.left if _is_member(session, left.id)),
        round_open=round_ is not None,
        acting=_acting_members(session, grid),
        session_played=_session_played(session, grid),
        phase=round_.phase if round_ is not None else None,
        casting=_casting_members(grid),
        npc_casting=tuple(
            TacticalNpcCastView(id=npc_id, group_id=group_of[npc_id], spell_id=round_.npc_casts[npc_id].spell_id)
            for npc_id in (round_.npc_casts_seen if round_ is not None else ())
            if round_ is not None
            and npc_id in round_.npc_casts
            and npc_id in group_of
            and npc_id in seen_monsters
            and npc_id not in round_.finished
            and npc_id not in round_.disrupted
        ),
        disrupted=tuple(
            caster_id
            for caster_id in (grid.round.disrupted if grid.round is not None else ())
            if _is_member(session, caster_id) or caster_id in seen_monsters
        ),
        declarations=dict(round_.declarations) if round_ is not None else {},
        delayed=tuple(round_.delayed) if round_ is not None else (),
        bodies=tuple(
            TacticalBodyView(id=body_id, group_id=group_of[body_id], square=square)
            for body_id, square in _tactical_monsters._bodies(session, grid).items()
        ),
        # The players move no companion the referee controls, and the number comes from the load on a hidden sheet.
        movement_left={
            member_id: _movement_left(session, grid, member_id)
            for member_id in members
            if member_id not in _referee_companion_ids(session)
        },
        round=session.battle.round,
        order=tuple(combatant_id for combatant_id in round_.order if combatant_id in listed)
        if round_ is not None and individual
        else (),
        side_acting=("party" if _is_member(session, block[0]) else "monsters") if block and not individual else None,
        doors=_tactical_doors(session, grid, squares),
        effects=_tactical_effects(session, grid, squares),
    )


def _casting_members(grid) -> tuple[str, ...]:
    """The members with a declared spell or scroll read still to take this round, in the round's order."""
    round_ = grid.round
    if round_ is None:
        return ()
    return tuple(
        member_id
        for member_id in round_.order
        if member_id in round_.declarations
        and (round_.declarations[member_id].spell_id is not None or round_.declarations[member_id].item_id is not None)
        and member_id not in round_.finished
        and member_id not in round_.disrupted
    )


def _tactical_doors(session, grid, squares) -> tuple[TacticalDoorView, ...]:
    """The doors of a derived field that touch a seen square, except a secret door the party hasn't found."""
    from osrlib.crawl import _doors
    from osrlib.crawl._tactical_doors import _records

    field = grid.field
    if field is None or squares is None:
        return ()
    doors = []
    for ref, cell, direction in _records(field):
        if _doors._known_door(session, cell, direction) is None:
            continue
        touching = [square for square in field.door_squares(ref) if square in squares]
        if not touching:
            continue
        sides = tuple(
            next(side for side in Direction if field.door_on(square, side.value) == ref) for square in touching
        )
        doors.append(TacticalDoorView(squares=tuple(touching), sides=sides, open=field.door_is_open(ref)))
    return tuple(sorted(doors, key=lambda door: (door.squares[0][1], door.squares[0][0])))


_SEEN_PLACE_EFFECTS = frozenset({"web", "burning_oil_pool"})
"""The kinds of effect bound to a place that a party sees where they lie. A stationary *silence* can't be seen."""


def _tactical_effects(session, grid, squares) -> tuple[TacticalEffectView, ...]:
    """The effects bound to a cell of a derived field that lie on a seen square, in the ledger's order."""
    from osrlib.crawl._feature_handles import _parse_cell_location

    field = grid.field
    if field is None or squares is None:
        return ()
    effects = []
    for effect in session.ledger.effects:
        if effect.definition.kind not in _SEEN_PLACE_EFFECTS:
            continue
        anchor = _parse_cell_location(session, effect.target_ref)
        if anchor is None or anchor[:2] != (field.dungeon_id, field.level_number):
            continue
        cell = anchor[2]
        x, y = 2 * cell[0], 2 * cell[1]
        on = tuple(square for square in ((x, y), (x + 1, y), (x, y + 1), (x + 1, y + 1)) if square in squares)
        if on:
            effects.append(TacticalEffectView(effect_id=effect.effect_id, kind=effect.definition.kind, squares=on))
    return tuple(effects)


def _view_monster(monster: MonsterInstance, scale: Literal[1, 3]) -> MonsterInstance:
    """Show the referee the monster's current rates and ranges without changing its template."""
    if scale == 1:
        return monster.model_copy(deep=True)
    shown = monster.model_dump()
    template = shown["template"]
    for mode in template["movement"]:
        mode["rate_feet"] = _scaled_feet(mode["rate_feet"], scale)
        mode["encounter_rate_feet"] = _scaled_feet(mode["encounter_rate_feet"], scale)
    extended = False
    for routine in template["attacks"]:
        for attack in routine["attacks"]:
            if attack["range_feet"] is not None:
                attack["range_feet"] = _scaled_feet(attack["range_feet"], scale)
                extended |= attack["range_feet"] > 1000
    for ability in template["abilities"]:
        if ability["tag"] == "breath_weapon":
            reach = _optional_whole_number_param(ability["params"], "range_feet")
            if reach is not None:
                ability["params"]["range_feet"] = _scaled_feet(reach, scale)
    return (_OutdoorMonster if extended else MonsterInstance).model_validate(shown)


def build_referee_view(session) -> RefereeView:
    """Build a flat snapshot of the game for the referee.

    [`GameSession.view`][osrlib.crawl.session.GameSession.view] calls this function for
    `Visibility.REFEREE`. Use the snapshot for a referee tool, a debugging panel, or a test.
    For a player client, use [`build_player_view`][osrlib.crawl.views.build_player_view].
    To store the game, call [`save_game`][osrlib.persistence.save_game].

    Args:
        session (osrlib.crawl.session.GameSession): The game to inspect in any mode.

    Returns:
        A frozen [`RefereeView`][osrlib.crawl.views.RefereeView] with copies of mutable game
            state, the player handles for features, and the rejections
            [`ClearMemberCondition`][osrlib.crawl.commands.ClearMemberCondition] would return.
            Later commands leave the snapshot unchanged.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import SetFlag
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession
        from osrlib.crawl.views import build_referee_view

        rules = Ruleset()
        rng = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        hero = create_character(
            name="Hild",
            class_id="fighter",
            alignment=Alignment.LAWFUL,
            ruleset=rules,
            stream=rng,
        )
        level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
        session = GameSession.new(Party(members=[hero.character]), adventure, seed=7)
        session.execute(SetFlag(key="gate_raised", value=True))

        referee = build_referee_view(session)
        print(referee.mode, referee.clock_rounds)
        # town 0
        print(referee.party.members[0].id, referee.party.members[0].current_hp)
        # character-0001 3
        print(referee.flags)  # flags never reach a player view
        # {'gate_raised': True}
        ```
    """
    party = session.party.model_copy(deep=True)
    npcs = tuple(npc.model_copy(deep=True) for npc in session.npcs.values())
    scale = _range_scale(session)
    if scale != 1:
        for member in (*party.members, *npcs):
            for stack in member.inventory.all_instances():
                if isinstance(stack, ItemInstance):
                    stack.template = _view_template(stack, scale)
    return RefereeView(
        ruleset=session.ruleset,
        party=party,
        journey=None if session.party_state.journey is None else session.party_state.journey.model_copy(deep=True),
        away=tuple(record.model_copy(deep=True) for record in session.party_state.away),
        adventure=session.adventure.model_copy(deep=True),
        mode=session.mode,
        clock_rounds=session.clock.rounds,
        allocator=session.allocator.model_copy(deep=True),
        ledger=session.ledger.model_copy(deep=True),
        dungeon_state=session.dungeon_state.model_copy(deep=True),
        monsters=tuple(_view_monster(instance, scale) for instance in session.monsters.values()),
        npcs=npcs,
        flags=dict(session.flags),
        flag_rounds=dict(session.flag_rounds),
        fired_triggers=tuple(session.fired_triggers),
        journal=tuple(session.journal),
        joined_characters=dict(session.joined_characters),
        held_commands=tuple(session.held_commands),
        winning_quests=_expeditions._winning_quests(session),
        quests={quest_id: state.model_copy(deep=True) for quest_id, state in session.quests.items()},
        listener_state={key: deepcopy(value) for key, value in session.listener_state.items()},
        death_records=dict(session.death_records),
        defeated_monsters=tuple(session.defeated_monsters),
        deprivation={key: state.model_copy(deep=True) for key, state in session.deprivation.items()},
        hiring=session.hiring.model_copy(deep=True),
        town_recruit=session.town_recruit,
        treasure_snapshot_cp=session.treasure_snapshot_cp,
        adventure_wages_cp=session.adventure_wages_cp,
        treasure_baselines_cp=dict(session.treasure_baselines_cp),
        exploration=ExplorationCounters(
            odometer_thirds=session.odometer_thirds,
            turns_since_rest=session.turns_since_rest,
            wandering_counter=session.wandering_counter,
            noise_since_check=session.noise_since_check,
            sleep_count=session.sleep_count,
            last_prepared_sleep=dict(session.last_prepared_sleep),
            alerted_areas=tuple(session.alerted_areas),
            heard_areas=tuple(session.heard_areas),
            provisions_day=session.party_state.provisions_day,
        ),
        encounter=session.encounter.model_copy(deep=True) if session.encounter is not None else None,
        battle=session.battle.model_copy(deep=True) if session.battle is not None else None,
        command_log=tuple(session.command_log),
        event_log=tuple(deepcopy(entry) if isinstance(entry, dict) else entry for entry in session.event_log),
        feature_handles=_session_feature_handles(session),
        clear_member_condition_rejections=_clear_member_condition_rejections(session),
    )


def _clear_member_condition_rejections(session) -> dict[str, dict[str, tuple[Rejection, ...]]]:
    """The view's `clear_member_condition_rejections`, from the check `ClearMemberCondition` makes."""
    return {
        member.id: {
            condition.value: tuple(_clear_member_condition_check(session, member, condition)[1])
            for condition in dict.fromkeys(record.condition for record in member.conditions)
            if condition in REFEREE_CONDITIONS
        }
        for member in session.party.members
    }

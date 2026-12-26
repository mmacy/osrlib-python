"""Tell an author, a client, or a shelf of adventures what's wrong with an adventure that loads.

[`validate_adventure`][osrlib.crawl.adventure.validate_adventure] refuses an adventure that can't be played. An
adventure can pass it and still have a last quest nobody can complete, a line only a referee would ever read, or a
trigger that waits for a flag nothing sets. [`review_adventure`][osrlib.crawl.review.review_adventure] finds those
before play starts, and returns one [`ReviewFinding`][osrlib.crawl.review.ReviewFinding] for each.

Each finding includes a code, parameters, a location in the document and a
[`ReviewSeverity`][osrlib.crawl.review.ReviewSeverity]. Use the severity to distinguish an adventure the party
can't finish from one where a referee might help. Pass the finding to
[`format_finding`][osrlib.messages.format_finding] for a sentence.

Most problems depend on whether a referee runs the table, because a referee can set a flag, open a gate, or read a note
aloud. The review reads that from [`Ruleset.referee`][osrlib.core.ruleset.Ruleset.referee], so pass the ruleset the
table will play with. The review checks dungeon sites on a bundled map in both referee modes.

Typical usage:

```python
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.dungeon import AreaSpec, Direction, DungeonSpec, LevelSpec, TransitionSpec
from osrlib.crawl.gates import FlagEqualsCondition, GateSpec
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec, TriggerClause
from osrlib.crawl.review import review_adventure
from osrlib.crawl.triggers import AreaEnteredPattern
from osrlib.data import load_equipment, load_monsters
from osrlib.messages import format_finding

stairs = TransitionSpec(
    kind="stairs_down",
    position=(0, 0),
    to_dungeon_id="crypt",
    to_level_number=2,
    to_position=(0, 0),
    to_facing=Direction.SOUTH,
    requires=GateSpec(condition=FlagEqualsCondition(key="portcullis", value="raised")),
)
crypt = DungeonSpec(
    id="crypt",
    levels=(
        LevelSpec(number=1, width=1, height=1, entrance=(0, 0), transitions=(stairs,)),
        LevelSpec(number=2, width=1, height=1, areas=(AreaSpec(id="tomb", cells=((0, 0),)),)),
    ),
)
reach_the_tomb = QuestSpec(
    id="the-tomb",
    name="Reach the tomb",
    objectives=(
        ObjectiveSpec(
            id="enter",
            when=TriggerClause(pattern=AreaEnteredPattern(dungeon_id="crypt", level_number=2, area_id="tomb")),
        ),
    ),
    concludes_adventure=True,
)
adventure = Adventure(name="The Tomb", town=TownSpec(name="Ford"), dungeons=(crypt,), quests=(reach_the_tomb,))

for finding in review_adventure(adventure, load_monsters(), load_equipment(), Ruleset(referee="absent")):
    print(finding.severity, finding.location)
    print(format_finding(finding))
# unfinishable dungeons[0].levels[0].transitions[0].requires
# Nothing in the adventure can open this gate, and something the quest the-tomb needs lies behind it.
# never_happens dungeons[0].levels[0].transitions[0].requires.condition
# This reads the flag portcullis, and nothing in the adventure sets it.
```
"""

import math
from bisect import bisect_left, bisect_right
from collections import Counter, deque
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from functools import partial
from typing import Annotated, Any, Literal, NamedTuple, get_args

from pydantic import BaseModel, ConfigDict, Field, computed_field

from osrlib.core._descriptions import _StrEnum
from osrlib.core.dice import _highest_total, _lowest_total, parse
from osrlib.core.frozen import FrozenMap, _Model
from osrlib.core.items import EquipmentCatalog
from osrlib.core.monsters import MonsterCatalog, MonsterTemplate
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import SpellTemplate
from osrlib.core.wilderness import TERRAIN_RULES
from osrlib.crawl._chart import _landmarks
from osrlib.crawl._spells import _REMOVE_CURSE_SPELL_IDS
from osrlib.crawl._unknown_fields import _location
from osrlib.crawl.adventure import (
    Adventure,
    CharacterSpec,
    Setting,
    TownSpec,
    _effective_spells,
    _valuable_ids,
    home_town,
    validate_adventure,
)
from osrlib.crawl.commands import (
    AdvanceTime,
    ApplyHazard,
    AwardXP,
    CheckLoyalty,
    ConsequenceCommand,
    DamageMember,
    EndEncounter,
    GrantCoins,
    GrantItem,
    GrantValuable,
    HealMember,
    IncrementFlag,
    JoinParty,
    LeaveParty,
    LiftModifier,
    PlaceParty,
    RemoveCoins,
    RemoveItem,
    ResolveArea,
    RollFlag,
    SetDoorState,
    SetFlag,
    SetHiddenState,
    SetTrapState,
    SpawnMonsters,
    SpawnNpcParty,
)
from osrlib.crawl.dungeon import (
    AreaSpec,
    Direction,
    DungeonSpec,
    EdgeKind,
    FeatureSpec,
    FeatureUseSpec,
    KeyedEncounter,
    LevelSpec,
    MagicItemSpec,
    Position,
    TransitionSpec,
    TrapSpec,
    WanderingTable,
    edge_key,
    step,
)
from osrlib.crawl.gates import (
    AnyOfCondition,
    ConditionSpec,
    EffectActiveCondition,
    FlagAtLeastCondition,
    FlagEqualsCondition,
    GateSpec,
    HasItemCondition,
    KeyedGroupCondition,
    MemberCondition,
    PartyCoinCondition,
    SingleConditionSpec,
    TimeOfDayCondition,
    TrapStateCondition,
    _leaf_conditions,
)
from osrlib.crawl.party import MemberKind
from osrlib.crawl.quests import QuestSpec, TriggerClause
from osrlib.crawl.region import HexDirection, HexSpec, RegionSpec, ZoneSpec
from osrlib.crawl.triggers import (
    AreaEnteredPattern,
    DawnDuskPattern,
    DungeonEnteredPattern,
    EncounterEndedPattern,
    EncounterStartedPattern,
    FeatureUsedPattern,
    FlagSetPattern,
    HexEnteredPattern,
    ItemAcquiredPattern,
    LevelEnteredPattern,
    MemberDiedPattern,
    MemberJoinedPattern,
    MemberLeftPattern,
    MonsterDefeatedPattern,
    ParleyAnsweredPattern,
    StanceChangedPattern,
    TimeElapsedPattern,
    TownEnteredPattern,
    TreasureSoldPattern,
    TriggerPattern,
    TriggerSpec,
)
from osrlib.data import load_spells

__all__ = [
    "ROUTE_SEARCH_LIMIT",
    "FindingCode",
    "ReviewFinding",
    "ReviewSeverity",
    "review_adventure",
]

ROUTE_SEARCH_LIMIT = 100_000
"""The most steps [`review_adventure`][osrlib.crawl.review.review_adventure] spends on whether an adventure can be
finished.

The outward and homeward searches share this limit. Each cell visited, test of whether something
can happen, condition or pattern checked, and fact or range of numbers looked up costs a step.

The review stops the search at the limit. What it returns then depends on what the search still had to learn:

- **Can the party win?** Until the search answers this, the review reports `review.search.incomplete`
  in place of `review.gate.never_opens`, `review.quest.never_starts`, `review.quest.objective_never_completes`,
  and `review.quest.no_way_home`.
- **Which gate blocks the party?** If only this question remains, the review reports the quest findings
  and omits `review.gate.never_opens`.

Every other finding is still there.
"""

FindingCode = Literal[
    "review.search.incomplete",
    "review.gate.never_opens",
    "review.quest.never_starts",
    "review.quest.objective_never_completes",
    "review.quest.no_way_home",
    "review.dungeon.not_placed",
    "review.dungeon.cut_off",
    "review.dungeon.hard_to_find",
    "review.flag.never_set",
    "review.flag.value_never_set",
    "review.flag.never_reached",
    "review.condition.never_holds",
    "review.pattern.never_matches",
    "review.character.disguise_ignored",
    "review.text.referee_only",
    "review.trap.needs_ruling",
    "review.spell.not_applied",
    "review.monster.no_player_text",
]
"""What a [`ReviewFinding`][osrlib.crawl.review.ReviewFinding] is about.

[`ReviewFinding.code`][osrlib.crawl.review.ReviewFinding.code] says what each code means and which `params` it has.
"""


class ReviewSeverity(_StrEnum):
    """What a finding means for the people who play the adventure.

    Read it from [`ReviewFinding.severity`][osrlib.crawl.review.ReviewFinding.severity]. The members are in order from
    the worst to the mildest, which is the order [`review_adventure`][osrlib.crawl.review.review_adventure] returns
    its findings in.
    """

    UNFINISHABLE = "unfinishable"
    """The party has no way to win. Warn the players before they start."""

    NOT_CHECKED = "not_checked"
    """The adventure is too large for the review to work out whether it can be finished, so the adventure might or might
    not be. Tell the players that it wasn't checked, not that it's sound."""

    NEVER_HAPPENS = "never_happens"
    """An event, condition, or route is impossible. For a missing or isolated dungeon site, check for another
    way in before changing the map. The party might still be able to finish the adventure."""

    NEEDS_REFEREE = "needs_referee"
    """The party might need a referee's guidance, description, or ruling. A dungeon that's hard to find
    gets this severity even when a referee runs the game."""


class ReviewFinding(_Model):
    """One problem that [`review_adventure`][osrlib.crawl.review.review_adventure] found in an adventure.

    Show the author its `location` and the sentence from [`format_finding`][osrlib.messages.format_finding].
    To write your own wording, choose it by `code` and fill it from `params`. Summarize findings by `severity`
    for players to avoid revealing hidden sites or quest details.

    The model is frozen. Its `model_dump(mode="json")` returns every field and `location`, which you can send to a
    client.

    Examples:
        ```python
        from osrlib.crawl.review import ReviewFinding, ReviewSeverity

        finding = ReviewFinding(
            code="review.flag.never_set",
            severity=ReviewSeverity.NEVER_HAPPENS,
            path=("triggers", 0, "conditions", 0),
            params={"key": "bell_rung"},
        )
        print(finding.location)
        # triggers[0].conditions[0]
        ```
    """

    model_config = ConfigDict(frozen=True)

    code: FindingCode
    """What the problem is:

    - `review.search.incomplete`: the review reached its `limit` of steps,
      [`ROUTE_SEARCH_LIMIT`][osrlib.crawl.review.ROUTE_SEARCH_LIMIT], before it could tell whether the adventure can be
      finished. The path is the first quest that concludes the adventure.
    - `review.gate.never_opens`: nothing in the adventure can open the gate of a door or a transition, and something
      that the quest `quest_id` needs lies behind it.
    - `review.quest.never_starts`: nothing in the adventure can start the quest `quest_id`, which concludes the
      adventure.
    - `review.quest.objective_never_completes`: nothing in the adventure can complete the objective `objective_id` of
      the quest `quest_id`, which concludes the adventure.
    - `review.quest.no_way_home` means the quest `quest_id` requires a return to town, but meeting its
      objectives takes the party somewhere it can't get back from. Add a route home, give a
      [`PlaceParty`][osrlib.crawl.commands.PlaceParty] reward with `ends_expedition=True`, or set
      [`wins_on`][osrlib.crawl.quests.QuestSpec.wins_on] to `"completion"` if the party reaches safety there.
    - `review.dungeon.not_placed` means `dungeon_id` has no entrance on the bundled map. Add a site to
      [`AdventurePlacement.dungeons`][osrlib.crawl.adventure.AdventurePlacement.dungeons] or check that the party
      can enter from another dungeon.
    - `review.dungeon.cut_off` means water blocks every overland path from home to `dungeon_id`.
      Check for another way in, such as a tunnel or a [`PlaceParty`][osrlib.crawl.commands.PlaceParty] reward.
    - `review.dungeon.hard_to_find` means an unguided party can lose its way and miss the reachable site
      of `dungeon_id`. Neither the site nor any neighbour has a town, a route, or a visible landmark.
      Consider adding one or providing a [guide][osrlib.crawl.adventure.AdventurePlacement.guided_when].
    - `review.flag.never_set`: a condition or a pattern reads the flag `key`, and nothing in the adventure sets it.
    - `review.flag.value_never_set`: something sets the flag `key`, but never to `value`, which a condition or a
      pattern reads.
    - `review.flag.never_reached`: something sets the flag `key`, but never to a number as high as `value`, which a
      condition asks for.
    - `review.condition.never_holds`: a condition asks for night in an adventure whose day lasts all 24 hours.
    - `review.pattern.never_matches`: no event of the game can match the pattern, whose type is `pattern_type`.
    - `review.character.disguise_ignored`: the character `character_id` appears as another class, and at a table with
      no referee the players see every member's whole sheet.
    - `review.text.referee_only`: the text in `field` is for a referee, and the same part of the adventure gives the
      players nothing to read.
    - `review.trap.needs_ruling`: a referee has to decide what a trap or an
      [`ApplyHazard`][osrlib.crawl.commands.ApplyHazard] does, because its effect is described in
      [`TrapEffect.manual`][osrlib.crawl.dungeon.TrapEffect.manual], and it has no text for the players.
    - `review.spell.not_applied`: the scroll `item_id` has the spell `spell_id`, and osrlib applies no part of that
      spell's effect.
    - `review.monster.no_player_text`: a monster from the adventure or its setting lacks text for players
      who encounter it (`monster_id`). The description of an area can still mention it.
    """
    severity: ReviewSeverity
    """How much the problem matters."""
    path: tuple[str | int, ...] = Field(min_length=1)
    """The steps from the root of the document to the part with the problem, where a string is a key of an object and an
    integer is an index into an array, as in [`UnknownField.path`][osrlib.crawl.adventure.UnknownField.path]."""
    params: Annotated[Mapping[str, str | int | bool], FrozenMap] = FrozenMap()
    """The ids and values the code is about, by the names that `code` lists for it."""

    @computed_field
    @property
    def location(self) -> str:
        """The path as one string to show the author, such as `dungeons[0].levels[0].areas[2].trap.effect`.

        It's written as [`UnknownField.location`][osrlib.crawl.adventure.UnknownField.location] is.
        """
        return _location(self.path)


type _Path = tuple[str | int, ...]

_UNFINISHABLE, _NOT_CHECKED, _NEVER, _REFEREE = ReviewSeverity
_SEVERITY_ORDER = {severity: rank for rank, severity in enumerate(ReviewSeverity)}


def review_adventure(
    adventure: Adventure, monsters: MonsterCatalog, equipment: EquipmentCatalog, ruleset: Ruleset
) -> tuple[ReviewFinding, ...]:
    """Report obstacles to finishing an adventure, unreachable content, and places a referee might help.

    Call it before play, on an adventure [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] accepts.
    An authoring tool shows the findings to the author, and a client or a shelf of adventures tells the players whether
    the adventure plays with no referee. Pass each finding to
    [`format_finding`][osrlib.messages.format_finding] for a sentence. An empty tuple means that the review found
    nothing, which isn't a promise that the adventure is sound.

    It takes no draw and changes nothing, and the same adventure and ruleset always give the same tuple. The findings
    are in the order of [`ReviewSeverity`][osrlib.crawl.review.ReviewSeverity], then in the order of the document's
    fields, then in the order of [`FindingCode`][osrlib.crawl.review.FindingCode].

    **With or without a referee**, the review reports patterns that match no event and conditions that require
    night where daylight never ends. For a bundled [`setting`][osrlib.crawl.adventure.Adventure.setting], it also
    checks each dungeon. All three findings identify the dungeon in `params["dungeon_id"]`.

    - `review.dungeon.not_placed` and `review.dungeon.cut_off` have severity `never_happens`. The dungeon
      lacks a site or the party can't reach it on foot from home.
    - `review.dungeon.hard_to_find` has severity `needs_referee`. The review checks only sites reachable on
      foot from home, and only when [`guided_when`][osrlib.crawl.adventure.AdventurePlacement.guided_when]
      is empty and some terrain reachable on foot from home carries a risk of losing direction. It flags
      a site if neither its hex nor any neighbour has a town, road, trail, river, or visible landmark.
      Charted terrain doesn't affect the check.

    The review uses the setting's hours and town descriptions. It checks features in the combined
    [`home_town`][osrlib.crawl.adventure.home_town], skipping setting features that the adventure replaces.

    **With no referee** (`"absent"`), it reports these too:

    - A flag that a condition or a pattern waits for, and that nothing in the adventure sets, sets to that value, or
      raises that high. There's one finding for each flag and value, at the first place that waits for it. A negated
      condition isn't a problem, because it holds as long as the flag doesn't have the value. The review counts every
      consequence and reward that writes the flag, even one whose trigger never fires. It doesn't know about a flag that
      your own code sets. A condition can read a setting flag or a shared adventure flag that another adventure
      sets. A [`FlagSetPattern`][osrlib.crawl.triggers.FlagSetPattern] still requires an event in this adventure.
    - A quest with [`concludes_adventure`][osrlib.crawl.quests.QuestSpec.concludes_adventure] that nothing can start, or
      with an objective that nothing can complete.
    - A concluding quest that requires a return to town but strands the party, for example at the bottom
      of a one-way chute (`review.quest.no_way_home`).
    - A gate on a door or a transition that nothing can open, when something such a quest needs lies behind it. It
      reports the first such gate on the way and not one behind it, so review the adventure again after you fix it.
    - An adventure too large to work the last three out for, in one finding with the severity `not_checked`.
    - A character's [`appears_as`][osrlib.crawl.adventure.CharacterSpec.appears_as], which has no effect.
    - A text for the referee where the players have nothing to read: the `referee_notes` of the town, a dungeon, a
      level, an area, a feature, or a place on a setting's map, the adventure's `referee_sections`, or a trigger's
      `fired` line. It doesn't report the notes on a [`RosterEntry`][osrlib.crawl.adventure.RosterEntry], which has no
      text for the players at all.
    - A trap or an [`ApplyHazard`][osrlib.crawl.commands.ApplyHazard] whose effect is a referee's ruling, with no
      `sprung_text` or `text` for the players. A trap that osrlib resolves needs no text, because its events tell the
      players what it did.
    - A placed or granted scroll with a spell that osrlib doesn't apply. It doesn't report a monster's manual abilities,
      its spells included.
    - A monster bundled with the adventure or setting that has no
      [`player_intro`][osrlib.core.monsters.MonsterTemplate.player_intro], in a place that has no other text about it: a
      description on its keyed encounter, a journal line on the trigger that brings it or that waits for the meeting,
      or a completion line on the quest that brings it. The description of an area can still mention the monster.

    To decide whether a quest can be completed, the review works out everything that might happen: every cell the party
    might reach, every trigger that might fire, and every item, monster, and flag value that might come up. It assumes
    the best wherever it can't tell. So what it reports as impossible is impossible, and it can miss a problem. For
    example, it assumes that:

    - The party survives, beats every monster, opens every lock, finds every secret, wins every roll, and has any
      level, class, alignment, coin, and built-in item.
    - Somebody new can join, as a retainer the party hires or as a player character the players enrol with
      [`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit]. The review doesn't read
      [`PartySpec.max_size`][osrlib.crawl.adventure.PartySpec.max_size], which can refuse the second.
    - The party doesn't bring one of the adventure's own items or valuables with it.
    - The search for a way to complete a quest assumes the party can reach every dungeon entrance, even one
      reported as missing or cut off. It also assumes the party can meet any built-in or setting monster outdoors.
    - Another adventure can give any value to a flag of the setting, and so to a flag that the adventure shares with it.
    - A placement or hazard that offers a way home can help from anywhere unless it requires the party
      to be in town already. The review can miss a dead end if the party can't trigger the escape there.
    - Conditions don't get in each other's way. It misses a quest that needs a flag to have two values at once, an item
      that something else uses up first, or a deadline that comes too soon.
    - In a `tactical` ruleset, monsters can open a gated door on any level where the party might fight, because the
      session lets them. In an `abstract` one, only the gate or a consequence opens it.
    - Triggers can set each other off in a chain of any length. The interpreter stops a chain that's too long, which
      [`Interpreter`][osrlib.crawl.interpreter.Interpreter] describes.
    - The session carries out every consequence. It can refuse one where the trigger fires, such as a
      [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] when the party enters the town.
    - What completes an objective doesn't also match the quest's own
      [`failure`][osrlib.crawl.quests.QuestSpec.failure].

    It says nothing about an adventure with no concluding quest, or about a quest that doesn't conclude the adventure.

    **Cost.** The review takes the time of `validate_adventure`, which it runs first, plus a time that grows with the
    size of the document, plus the search. [`ROUTE_SEARCH_LIMIT`][osrlib.crawl.review.ROUTE_SEARCH_LIMIT] caps the
    search whatever the document has in it, and on a laptop a search that reaches the cap takes up to about two seconds.
    A large generated adventure of 75 areas takes about 30 milliseconds in all, so a server can call the review inside
    a request. A server that accepts uploads should limit their size, which bounds the rest: a document of 8 MB with
    20,000 triggers takes under a second. When the search reaches the cap before it can tell whether the
    adventure can be finished, the review returns a `review.search.incomplete` finding.

    Args:
        adventure: The adventure to review.
        monsters: The base monster catalog, usually [`load_monsters`][osrlib.data.load_monsters]`()`, as for
            `validate_adventure`.
        equipment: The base equipment catalog, usually [`load_equipment`][osrlib.data.load_equipment]`()`.
        ruleset: The ruleset the table plays with. The review reads `referee` and `combat_mode`.

    Returns:
        The findings, or an empty tuple.

    Raises:
        ContentValidationError: If `validate_adventure` refuses the adventure, with its message. A finding never
            raises.

    Examples:
        ```python
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.review import review_adventure
        from osrlib.data import load_equipment, load_monsters

        crypt = DungeonSpec(
            id="crypt",
            referee_notes="The dead here were betrayed.",
            levels=(LevelSpec(number=1, width=1, height=1, entrance=(0, 0)),),
        )
        adventure = Adventure(name="The Crypt", town=TownSpec(name="Ford"), dungeons=(crypt,))

        alone = review_adventure(adventure, load_monsters(), load_equipment(), Ruleset(referee="absent"))
        print([(finding.code, finding.location) for finding in alone])
        # [('review.text.referee_only', 'dungeons[0].referee_notes')]
        print(review_adventure(adventure, load_monsters(), load_equipment(), Ruleset()))
        # ()
        ```
    """
    validate_adventure(adventure, monsters, equipment)
    review = _Review(adventure, ruleset)
    review.check_map_and_conditions()
    if ruleset.referee == "absent":
        review.check_flags()
        review.check_quests()
        review.check_referee_content()
    return review.sorted_findings()


def _walk(root: BaseModel) -> list[tuple[_Path, BaseModel]]:
    """Return every model in a document with its path, each before the models inside it, in field order.

    It reads the fields from the models, so it reaches a condition, a pattern, or a command wherever a document can have
    one, a field added later included. It keeps a list of what's left instead of recursing.
    """
    found: list[tuple[_Path, BaseModel]] = []
    stack: list[tuple[_Path, Any]] = [((), root)]
    while stack:
        path, value = stack.pop()
        if isinstance(value, BaseModel):
            found.append((path, value))
            children = [((*path, name), getattr(value, name)) for name in type(value).model_fields]
        elif isinstance(value, Mapping):
            children = [((*path, str(key)), item) for key, item in value.items()]
        else:
            children = [((*path, index), item) for index, item in enumerate(value)]
        stack.extend(
            child for child in reversed(children) if child[1] and isinstance(child[1], BaseModel | Mapping | tuple)
        )
    return found


class _Review:
    """One review: the adventure, its models with their paths, and the findings so far."""

    def __init__(self, adventure: Adventure, ruleset: Ruleset) -> None:
        self.adventure = adventure
        self.ruleset = ruleset
        everything = _walk(adventure)
        self.order = {path: index for index, (path, _) in enumerate(everything)}
        self.models = _in_play(adventure, everything)
        # Whether each member of an `any_of` counts as negated, which depends on the `any_of` too.
        self.members: dict[_Path, bool] = {
            (*path, "conditions", index): negated
            for path, model in self.models
            if isinstance(model, AnyOfCondition)
            for index, (_, negated) in enumerate(_leaf_conditions((model,)))
        }
        self.findings: list[ReviewFinding] = []

    def report(self, code: FindingCode, severity: ReviewSeverity, path: _Path, **params: str | int | bool) -> None:
        self.findings.append(ReviewFinding(code=code, severity=severity, path=path, params=FrozenMap(params)))

    def negated(self, path: _Path, condition: SingleConditionSpec) -> bool:
        """Whether the condition at a path wants what it tests to be false."""
        return self.members.get(path, condition.negate)

    def sorted_findings(self) -> tuple[ReviewFinding, ...]:
        codes = {code: rank for rank, code in enumerate(get_args(FindingCode))}

        def key(finding: ReviewFinding) -> tuple[int, int, int]:
            # A path can end at a field that isn't a model, which comes where its nearest model does.
            owner = finding.path
            while owner not in self.order:
                owner = owner[:-1]
            return _SEVERITY_ORDER[finding.severity], self.order[owner], codes[finding.code]

        return tuple(sorted(self.findings, key=key))

    def check_map_and_conditions(self) -> None:
        """Report missing or isolated dungeon sites, impossible conditions, and unmatched patterns."""
        always_day = _always_day(self.adventure)
        setting, placement = self.adventure.setting, self.adventure.placement
        if setting is not None and placement is not None:
            ashore = _walkable_from(setting.town(placement.town).at, setting.region) if placement.dungeons else set()
            can_get_lost = not placement.guided_when and any(
                TERRAIN_RULES[setting.region.terrain(at)].lost_in_six > 0 for at in ashore
            )
            for index, dungeon in enumerate(self.adventure.dungeons):
                site = placement.dungeons.get(dungeon.id)
                if site is None:
                    self.report("review.dungeon.not_placed", _NEVER, ("dungeons", index), dungeon_id=dungeon.id)
                    continue
                path = ("placement", "dungeons", dungeon.id)
                if site.at not in ashore:
                    self.report("review.dungeon.cut_off", _NEVER, path, dungeon_id=dungeon.id)
                elif can_get_lost and _hard_to_find(setting, site.at):
                    self.report("review.dungeon.hard_to_find", _REFEREE, path, dungeon_id=dungeon.id)
        for path, model in self.models:
            if isinstance(model, StanceChangedPattern | MemberJoinedPattern):
                if _never_matches(model):
                    self.report("review.pattern.never_matches", _NEVER, path, pattern_type=model.pattern_type)
            elif (
                isinstance(model, TimeOfDayCondition) and always_day and _wants_night(model, self.negated(path, model))
            ):
                self.report("review.condition.never_holds", _NEVER, path)

    def check_flags(self) -> None:
        """Report each flag, and each value of one, that something reads and no consequence or reward writes."""
        writes = _FlagWrites(lambda spans: None)
        for _, model in self.models:
            if isinstance(model, SetFlag | IncrementFlag | RollFlag):
                writes.add(model, _FREE)
        reported: set[tuple[str, bool, str | int | None]] = set()

        def report(code: FindingCode, path: _Path, key: str, value: str | int | None = None) -> None:
            seen = (key, isinstance(value, bool), value if code != "review.flag.never_reached" else f">={value}")
            if seen not in reported:
                reported.add(seen)
                params: dict[str, str | int | bool] = {"key": key} if value is None else {"key": key, "value": value}
                self.report(code, _NEVER, path, **params)

        shared = _shared_flags(self.adventure)
        for path, model in self.models:
            if path[:1] == ("setting",):
                # Its flags are the setting's, which any adventure placed there can set.
                continue
            if isinstance(model, TimeElapsedPattern) and model.since_flag is not None:
                if writes.any(model.since_flag) is None:
                    report("review.flag.never_set", path, model.since_flag)
            elif isinstance(model, FlagEqualsCondition | FlagAtLeastCondition | FlagSetPattern):
                if not isinstance(model, FlagSetPattern) and self.negated(path, model):
                    # It holds as long as the flag doesn't have the value, so nothing has to set it.
                    continue
                if not isinstance(model, FlagSetPattern) and model.key in shared:
                    continue
                if writes.any(model.key) is None:
                    report("review.flag.never_set", path, model.key)
                elif isinstance(model, FlagAtLeastCondition):
                    if writes.at_least(model.key, model.value) is None:
                        report("review.flag.never_reached", path, model.key, model.value)
                elif model.value is not None and writes.equal(model.key, model.value) is None:
                    report("review.flag.value_never_set", path, model.key, model.value)

    def check_quests(self) -> None:
        """Report what prevents each concluding quest from winning, including a missing route home."""
        quests = [(index, quest) for index, quest in enumerate(self.adventure.quests) if quest.concludes_adventure]
        if not quests:
            return
        play = _Play(self.adventure, self.ruleset)
        play.run()
        completable = [(index, quest) for index, quest in quests if ("completed", index) in play.facts]
        stranded = play.stranded([index for index, quest in completable if quest.wins_on == "return"])
        finishable = len(stranded) < len(completable)
        dead = [
            (index, quest, needed)
            for index, quest in quests
            for needed in _quest_clauses(index, quest)
            if play.clause(needed.clause) is None
        ]
        if play.gave_up:
            self.report("review.search.incomplete", _NOT_CHECKED, ("quests", quests[0][0]), limit=ROUTE_SEARCH_LIMIT)
            return
        for index, quest in completable:
            if index in stranded:
                severity = _NEVER if finishable else _UNFINISHABLE
                self.report("review.quest.no_way_home", severity, ("quests", index), quest_id=quest.id)
        gates: list[_Label | None] = []
        if dead:
            # Let the party through the gates it can't open, to learn which of the dead clauses are behind one.
            play.run_past_gates()
            gates = [play.clause(needed.clause) for _, _, needed in dead]
        if play.gave_up:
            # The clauses are dead all the same. Only the gate to blame is unknown.
            gates = [None] * len(dead)
        objective = "review.quest.objective_never_completes"
        lost = Counter(index for index, _, needed in dead if needed.code == objective)
        blamed: dict[_Label, tuple[ReviewSeverity, str]] = {}
        for (index, quest, needed), gate in zip(dead, gates, strict=True):
            # When any one objective is enough, a dead one stops the quest only if they're all dead.
            spared = needed.code == objective and quest.completion == "any" and lost[index] < len(quest.objectives)
            severity = _NEVER if finishable or spared else _UNFINISHABLE
            if gate is None:
                self.report(needed.code, severity, needed.path, **needed.params)
            elif gate not in blamed or _SEVERITY_ORDER[severity] < _SEVERITY_ORDER[blamed[gate][0]]:
                blamed[gate] = (severity, quest.id)
        for gate, (severity, quest_id) in blamed.items():
            self.report("review.gate.never_opens", severity, play.gates[gate], quest_id=quest_id)

    def check_referee_content(self) -> None:
        """Report what the adventure leaves to a referee, for a table that has none."""
        adventure = self.adventure
        spells, _ = _effective_spells(adventure, load_spells())
        applied = {spell.id: _applied(spell) for spell in spells.spells}
        told_uses = self._uses_with_text()
        if adventure.referee_sections and not adventure.description.strip() and not any(adventure.hooks):
            self._referee_text(("referee_sections",))
        for path, model in self.models:
            if isinstance(model, TownSpec | DungeonSpec | LevelSpec | AreaSpec | FeatureSpec | HexSpec):
                if model.referee_notes.strip() and not _readable(model):
                    self._referee_text((*path, "referee_notes"))
            elif isinstance(model, TriggerSpec):
                narrative = model.narrative
                if (
                    narrative is not None
                    and narrative.fired.strip()
                    and not narrative.journal.strip()
                    and not (
                        isinstance(model.when, FeatureUsedPattern) and _use_key(self.adventure, model.when) in told_uses
                    )
                    and not any(isinstance(item, ApplyHazard) and item.text.strip() for item in model.consequences)
                ):
                    self._referee_text((*path, "narrative", "fired"))
            elif isinstance(model, CharacterSpec):
                if model.appears_as is not None:
                    self.report(
                        "review.character.disguise_ignored", _NEVER, (*path, "appears_as"), character_id=model.id
                    )
            elif isinstance(model, TrapSpec | ApplyHazard):
                text = model.sprung_text if isinstance(model, TrapSpec) else model.text
                if model.effect.manual and model.effect.manual.strip() and not text.strip():
                    self.report("review.trap.needs_ruling", _REFEREE, (*path, "effect", "manual"))
            elif isinstance(model, MagicItemSpec | GrantItem):
                item_id = model.template_id if isinstance(model, MagicItemSpec) else model.item_id
                for position, spell_id in enumerate(model.spell_ids):
                    if not applied[spell_id]:
                        self.report(
                            "review.spell.not_applied",
                            _REFEREE,
                            (*path, "spell_ids", position),
                            item_id=item_id,
                            spell_id=spell_id,
                        )
        self._check_monster_text(told_uses)

    def _referee_text(self, path: _Path) -> None:
        self.report("review.text.referee_only", _REFEREE, path, field=str(path[-1]))

    def _uses_with_text(self) -> set[tuple[object, ...]]:
        """Return the feature uses whose own success text the players read, as `_use_key` writes them.

        A trigger on such a use has no need of a journal line. A use counts under its id, and the feature counts as a
        whole when every one of its uses has a text.
        """
        told: set[tuple[object, ...]] = set()
        places: list[tuple[str | None, str | None, int | None, Iterable[FeatureSpec]]] = [
            (town_id, None, None, town.features) for town_id, town in _towns(self.adventure).items()
        ]
        for dungeon in self.adventure.dungeons:
            for level in dungeon.levels:
                places.append((None, dungeon.id, level.number, _level_features(level)))
        for *place, features in places:
            for feature in features:
                texts = [(use.id, _use_text(use)) for use in feature.all_uses]
                told.update((*place, feature.id, use_id) for use_id, text in texts if use_id and text)
                if texts and all(text for _, text in texts):
                    told.add((*place, feature.id, None))
        return told

    def _check_monster_text(self, told_uses: set[tuple[object, ...]]) -> None:
        """Report each bundled monster that the adventure places with no text of its own for the players."""
        templates: list[tuple[_Path, MonsterTemplate]] = [
            (("monsters", index), template) for index, template in enumerate(self.adventure.monsters)
        ]
        if self.adventure.setting is not None:
            of_setting = self.adventure.setting.monsters
            templates.extend((("setting", "monsters", index), template) for index, template in enumerate(of_setting))
        bundled = {template.id: template for _, template in templates}
        met: list[str] = []
        introduced: set[str | None] = set()
        for trigger in self.adventure.triggers:
            journal = trigger.narrative is not None and trigger.narrative.journal.strip()
            if journal and isinstance(trigger.when, EncounterStartedPattern):
                introduced.add(trigger.when.template_id)
            elif not journal and not (
                isinstance(trigger.when, FeatureUsedPattern) and _use_key(self.adventure, trigger.when) in told_uses
            ):
                met.extend(
                    command.template_id for command in trigger.consequences if isinstance(command, SpawnMonsters)
                )
        for quest in self.adventure.quests:
            # The reward of a quest that wins on completion comes with the victory, when nobody meets a monster.
            if quest.wins_on != "completion" and (quest.narrative is None or not quest.narrative.completion.strip()):
                met.extend(command.template_id for command in quest.rewards if isinstance(command, SpawnMonsters))
        for _, model in self.models:
            if isinstance(model, KeyedEncounter):
                if not model.description.strip() and not model.description_when:
                    met.extend(keyed.template_id for keyed in model.monsters)
            elif isinstance(model, LevelSpec) and model.wandering.enabled and model.wandering.table is not None:
                met.extend(_table_monsters(model.wandering.table))
            elif isinstance(model, ZoneSpec) and model.chance_in_six != 0 and model.table is not None:
                met.extend(_table_monsters(model.table))
        if None in introduced:
            return
        # A disguised monster shows the text of the template it appears as.
        shown = {
            bundled[monster_id].appears_as or monster_id
            for monster_id in met
            if monster_id in bundled and monster_id not in introduced
        }
        for path, template in templates:
            if template.id in shown and not template.player_intro.strip():
                self.report("review.monster.no_player_text", _REFEREE, path, monster_id=template.id)


def _table_monsters(table: WanderingTable) -> list[str]:
    return [monster_id for row in table.rows if row.entry.kind == "monster" for monster_id in row.entry.monster_ids]


def _in_play(adventure: Adventure, models: list[tuple[_Path, BaseModel]]) -> list[tuple[_Path, BaseModel]]:
    """Skip the original town except for its features, and skip the home town features they replace."""
    setting, placement = adventure.setting, adventure.placement
    if setting is None or placement is None:
        return models
    own = {feature.id for feature in adventure.town.features}
    home = next(index for index, town in enumerate(setting.towns) if town.id == placement.town)
    features = ("setting", "towns", home, "town", "features")
    replaced = {
        (*features, index) for index, feature in enumerate(setting.towns[home].town.features) if feature.id in own
    }
    return [
        (path, model)
        for path, model in models
        if (path[:1] != ("town",) or path[:2] == ("town", "features")) and path[: len(features) + 1] not in replaced
    ]


def _hard_to_find(setting: Setting, at: str) -> bool:
    """Check the site and its neighbours for a town, a route, or a visible landmark."""
    region = setting.region
    nearby = (at, *(region.neighbour(at, way) for way in HexDirection))
    return not any(
        here in setting._towns_by_hex or region.routes_from(here) or _landmarks(region, here)
        for here in nearby
        if here is not None
    )


def _walkable_from(start: str, region: RegionSpec) -> set[str]:
    """Return all hexes reachable on foot, including the starting hex."""
    found = {start}
    ahead = [start]
    while ahead:
        here = ahead.pop()
        for way in HexDirection:
            onward = region.neighbour(here, way)
            if onward is not None and onward not in found and TERRAIN_RULES[region.terrain(onward)].walkable:
                found.add(onward)
                ahead.append(onward)
    return found


def _home(adventure: Adventure) -> TownSpec:
    """Return the town the party plays in: the adventure's own, or its home town in the setting it bundles."""
    if adventure.setting is None or adventure.placement is None:
        return adventure.town
    return home_town(adventure, adventure.setting, adventure.placement)


def _towns(adventure: Adventure) -> dict[str | None, TownSpec]:
    """Return the towns the party can go to by id, with the home town under `None`."""
    towns: dict[str | None, TownSpec] = {None: _home(adventure)}
    if adventure.setting is not None and adventure.placement is not None:
        towns.update((town.id, town.town) for town in adventure.setting.towns if town.id != adventure.placement.town)
    return towns


def _shared_flags(adventure: Adventure) -> Collection[str]:
    """Return the adventure's flags that take their values from a setting, where another adventure can set them."""
    return adventure.placement.flags if adventure.placement is not None else ()


def _always_day(adventure: Adventure) -> bool:
    hours = adventure.setting or adventure
    return hours.dawn_hour == 0 and hours.dusk_hour == 24


def _wants_night(condition: TimeOfDayCondition, negated: bool) -> bool:
    return (condition.period == "night") != negated


def _never_matches(pattern: TriggerPattern) -> bool:
    """Whether no event of the game can match a pattern, whatever the adventure has in it.

    A parley raises the stance or lowers it as far as uncertain, so it never changes one to `attacks`. A failed turning
    always leaves the monsters attacking, an attack leaves them hostile, and a new roll that gives `uncertain` again
    changes nothing. An adventure's character joins as a companion and as no other kind.
    """
    if isinstance(pattern, StanceChangedPattern) and pattern.stance is not None:
        if pattern.cause == "parley":
            return pattern.stance == "attacks"
        if pattern.cause == "turn_failed":
            return pattern.stance != "attacks"
        if pattern.cause == "attacked":
            return pattern.stance != "hostile"
        if pattern.cause == "reroll":
            return pattern.stance == "uncertain"
    if isinstance(pattern, MemberJoinedPattern) and pattern.character_ref is not None:
        return pattern.kind not in (None, MemberKind.COMPANION)
    return False


def _applied(spell: SpellTemplate) -> bool:
    """Whether osrlib applies any part of a spell, in either form, *remove curse* by the session included."""
    modes = [*spell.modes, *(spell.reversed_form.modes if spell.reversed_form is not None else ())]
    return spell.id in _REMOVE_CURSE_SPELL_IDS or any(not mode.manual for mode in modes)


def _use_text(use: FeatureUseSpec) -> bool:
    """Whether the players read a text each time the party works a use, the use's own or its gate's."""
    gate = use.requires.narrative if use.requires is not None else None
    return any(block is not None and block.success.strip() for block in (use.narrative, gate))


def _use_key(adventure: Adventure, pattern: FeatureUsedPattern) -> tuple[object, ...]:
    """Return the town, as `_towns` keys it, the dungeon, the level, the feature, and the use that a pattern names."""
    home = None if adventure.placement is None else adventure.placement.town
    town_id = None if pattern.town_id == home else pattern.town_id
    return town_id, pattern.dungeon_id, pattern.level_number, pattern.feature_id, pattern.use_id


def _readable(place: TownSpec | DungeonSpec | LevelSpec | AreaSpec | FeatureSpec | HexSpec) -> bool:
    """Whether the players can read anything about a place in the place itself, or in what's inside it."""
    if place.description.strip():
        return True
    if isinstance(place, DungeonSpec | LevelSpec | HexSpec):
        return False
    if place.description_when:
        return True
    if isinstance(place, TownSpec):
        # The players always see the names of both kinds of service.
        named = bool(place.offered_services) or any(service.strip() for service in place.services)
        return named or any(_readable(feature) for feature in place.features)
    if place.trap is not None and (place.trap.sprung_text.strip() or place.trap.found_text.strip()):
        return True
    if isinstance(place, FeatureSpec):
        return bool(place.description_emptied.strip() or place.all_uses)
    encounter = place.encounter
    return (encounter is not None and bool(encounter.description.strip() or encounter.description_when)) or any(
        _readable(feature) for feature in place.features
    )


def _level_features(level: LevelSpec) -> list[FeatureSpec]:
    return [*level.features, *(feature for area in level.areas for feature in area.features)]


class _QuestClause(NamedTuple):
    """One clause a concluding quest needs, with what to report when nothing can match it."""

    path: _Path
    clause: TriggerClause
    code: FindingCode
    params: dict[str, str | int | bool]


def _quest_clauses(index: int, quest: QuestSpec) -> list[_QuestClause]:
    clauses = []
    if quest.activation is not None:
        path = ("quests", index, "activation")
        clauses.append(_QuestClause(path, quest.activation, "review.quest.never_starts", {"quest_id": quest.id}))
    for position, objective in enumerate(quest.objectives):
        clauses.append(
            _QuestClause(
                ("quests", index, "objectives", position),
                objective.when,
                "review.quest.objective_never_completes",
                {"quest_id": quest.id, "objective_id": objective.id},
            )
        )
    return clauses


type _Label = int
"""How something can happen: `_FREE`, or the index of the first gate the party would have to pass, one nothing opens."""

_FREE: _Label = -1


def _all(labels: Iterable[_Label | None]) -> _Label | None:
    """The label of what needs every one of these: the first gate among them, or `None` when one can't happen."""
    answer = _FREE
    for label in labels:
        if label is None:
            return None
        if answer == _FREE:
            answer = label
    return answer


def _any(labels: Iterable[_Label | None]) -> _Label | None:
    """The label of what needs any one of these: free when one is, or the first gate, or `None` for none of them."""
    answer: _Label | None = None
    for label in labels:
        if label == _FREE:
            return _FREE
        if answer is None:
            answer = label
    return answer


type _Fact = tuple[object, ...]
type _Need = Callable[[], _Label | None]
"""A test of one thing that has to happen: the label it might happen under, or `None` while nothing allows it."""


class _Span(NamedTuple):
    """Every whole number from `low` to `high`, both included, and the label of the first way to write one."""

    low: float
    high: float
    label: _Label


class _FlagWrites:
    """The values that consequences might write to each flag, each with the label of the first way to write it.

    The numbers of a flag are a sorted list of spans that don't overlap, so a lookup reads few of them however many
    rolls write the flag. `count` hears how many spans each call read.
    """

    def __init__(self, count: Callable[[int], object]) -> None:
        self._count = count
        self._first: dict[str, _Label] = {}
        self._others: dict[str, dict[str | bool, _Label]] = {}
        self._numbers: dict[str, list[_Span]] = {}

    def add(self, command: SetFlag | IncrementFlag | RollFlag, label: _Label) -> bool:
        """Add what a command writes, and return whether any of it is new."""
        key = command.key
        new = key not in self._first
        self._first.setdefault(key, label)
        if isinstance(command, SetFlag):
            if isinstance(command.value, bool | str):
                others = self._others.setdefault(key, {})
                new = new or command.value not in others
                others.setdefault(command.value, label)
                return new
            span = _Span(command.value, command.value, label)
        elif isinstance(command, RollFlag):
            expression = parse(command.expression)
            span = _Span(_lowest_total(expression), _highest_total(expression), label)
        else:
            # An increment can start from any number the flag has and run again and again, so any number might come up.
            span = _Span(-math.inf, math.inf, label)
        return self._add_numbers(self._numbers.setdefault(key, []), span) or new

    def _add_numbers(self, spans: list[_Span], added: _Span) -> bool:
        """Fill the gaps that a span covers, join neighbors with the same label, and return whether it filled any."""
        start = bisect_left(spans, added.low - 1, key=lambda span: span.high)
        end = bisect_right(spans, added.high + 1, key=lambda span: span.low)
        touched = spans[start:end]
        self._count(len(touched))
        pieces: list[_Span] = []
        low = added.low
        for span in touched:
            if low < span.low:
                pieces.append(_Span(low, span.low - 1, added.label))
            pieces.append(span)
            low = max(low, span.high + 1)
        if not touched or touched[-1].high < added.high:
            pieces.append(_Span(low, added.high, added.label))
        if len(pieces) == len(touched):
            return False
        joined: list[_Span] = []
        for piece in pieces:
            if joined and joined[-1].label == piece.label and joined[-1].high + 1 == piece.low:
                piece = _Span(joined.pop().low, piece.high, piece.label)
            joined.append(piece)
        spans[start:end] = joined
        return True

    def any(self, key: str) -> _Label | None:
        return self._first.get(key)

    def equal(self, key: str, value: str | int | bool) -> _Label | None:
        """The label of a write of this value, compared as `flag_values_equal` does: `True` isn't 1."""
        if isinstance(value, bool | str):
            return self._others.get(key, {}).get(value)
        spans = self._numbers.get(key, [])
        index = bisect_left(spans, value, key=lambda span: span.high)
        return spans[index].label if index < len(spans) and spans[index].low <= value else None

    def at_least(self, key: str, value: int) -> _Label | None:
        answer = None
        for span in reversed(self._numbers.get(key, [])):
            self._count(1)
            if span.high < value or answer == _FREE:
                break
            answer = span.label
        return answer


class _Waiting:
    """Something that happens once each of its needs is met.

    It keeps its place among the needs, because one that's met stays met.
    """

    def __init__(self, needs: Iterable[_Need], then: Callable[[_Label], None]) -> None:
        self.needs: Iterator[_Need] = iter(needs)
        self.need = next(self.needs, None)
        self.then = then
        self.label = _FREE
        self.queued = False
        self.done = False


class _Gate(NamedTuple):
    """A gated way out of a cell the party can reach."""

    path: _Path
    label: _Label
    waiting: _Waiting


class _Play:
    """Everything that might happen in an adventure with no referee, worked out as one growing set of facts.

    The search only ever adds facts, and adds one whenever it can't rule it out. So a fact it never adds can't come
    about in play. Each fact has a label: `_FREE`, or, after `run_past_gates`, the first gate the party had to be let
    through for it. A fact keeps its first label, and the free ones all come first.

    A fact is a tuple of a kind and what it's about:

    - `("cell", dungeon, level, cell)`, `("area", dungeon, level, area)`, and `("level", dungeon, level)`: the party
      gets there.
    - `("use", town, dungeon, level, feature, use id)`, and the same with `None` for any use: the party works the
      feature. The home town and a feature of a dungeon have `None` for the town.
    - `("item", id)`: the party gets one of the adventure's own items or valuables.
    - `("monster", id)`, `("built_in_monsters",)`, `("npcs",)`, and `("encounter",)`: the party meets that template,
      any built-in template, NPC adventurers, or anything at all.
    - `("fight", dungeon, level)` and `("spawn",)`: something can open a door on that level, or on any level.
    - `("door", dungeon, level, edge)`: a consequence opens the door.
    - `("resolved", dungeon, level, area)`, `("joined", character)`, and `("parley",)`: a consequence resolves the area,
      brings the character into the party, or ends an encounter as a parley.
    - `("started", quest)`, `("objective", quest, objective)`, and `("completed", quest)`, by index.

    What waits for something is tested again only when something it was missing comes up. A test looks a fact up with
    `_fact`, and a flag with `_flag`, which note what's missing.

    Record routes between cells and areas so `stranded` can trace paths back to town.
    Pass `within` to limit the second search to cells with a route home.
    """

    def __init__(self, adventure: Adventure, ruleset: Ruleset, *, within: Collection[_Fact] | None = None) -> None:
        self.adventure = adventure
        self.ruleset = ruleset
        self.within = within
        self.tactical = ruleset.combat_mode == "tactical"
        self.steps = 0
        self.gave_up = False
        self.facts: dict[_Fact, _Label] = {}
        self.flags = _FlagWrites(self._step)
        self.gates: list[_Path] = []
        self.shared_flags = _shared_flags(adventure)
        self.own_monsters = {template.id for template in adventure.monsters}
        self.own_items = {template.id for template in adventure.items} | _valuable_ids(adventure)
        self._cells: deque[tuple[str, int, Position, _Label]] = deque()
        self._queue: deque[_Waiting] = deque()
        self._watchers: dict[_Fact, list[_Waiting]] = {}
        self._missing: dict[_Fact, None] = {}
        self._shut: list[_Gate] = []
        # Reverse edges for the route home, then possible destinations of authored moves.
        # A move available only in town can't rescue a stranded party.
        self._ways: dict[_Fact, list[_Fact]] = {}
        self._landings: list[_Fact] = []
        self._placed_in_town = False
        self._from_town = False
        self._own_things = {character.id: character.item_ids or () for character in adventure.characters}
        self._levels: dict[tuple[str, int], _Level] = {}
        for dungeon_index, dungeon in enumerate(adventure.dungeons):
            for level_index, level in enumerate(dungeon.levels):
                path = ("dungeons", dungeon_index, "levels", level_index)
                self._levels[dungeon.id, level.number] = _Level(level, path)
        self._begin()

    def _begin(self) -> None:
        """Put the party in town, at the entrance of each dungeon, and set every trigger and quest waiting."""
        adventure = self.adventure
        for dungeon in adventure.dungeons:
            entry = next(level for level in dungeon.levels if level.entrance is not None)
            assert entry.entrance is not None, "the search above picks a level with an entrance"
            self._arrive(dungeon.id, entry.number, entry.entrance, _FREE, None)
        if adventure.setting is not None:
            # Allow outdoor encounters with NPCs, built-in monsters, and setting monsters.
            for fact in (("built_in_monsters",), ("npcs",), ("encounter",)):
                self._add(fact, _FREE)
        own = {feature.id for feature in adventure.town.features}
        for town_id, town in _towns(adventure).items():
            for feature in town.features:
                of_setting = town_id is not None or feature.id not in own
                self._place_feature(feature, None, None, _FREE, None, town_id=town_id, of_setting=of_setting)
            for candidate in () if town.retainers is None else town.retainers.candidates:
                self._get_items(candidate.item_ids or (), _FREE)
        for trigger in adventure.triggers:
            self._wait(
                (partial(self.match, trigger.when), *self._conditions(trigger.conditions)),
                lambda label, trigger=trigger: self._run_consequences(
                    trigger.consequences, label, from_town=_only_in_town(trigger.when)
                ),
            )
        for index, quest in enumerate(adventure.quests):
            self._place_quest(index, quest)

    def _place_quest(self, index: int, quest: QuestSpec) -> None:
        started = ("started", index)
        activation = quest.activation
        if activation is None:
            self._add(started, _FREE)
        else:
            self._wait(self._clause(activation), lambda label: self._add(started, label))
        objectives: list[_Fact] = [("objective", index, position) for position in range(len(quest.objectives))]
        for fact, objective in zip(objectives, quest.objectives, strict=True):
            self._wait(
                (partial(self._fact, started), *self._clause(objective.when)),
                lambda label, fact=fact: self._add(fact, label),
            )

        def complete(label: _Label) -> None:
            self._add(("completed", index), label)
            from_town = all(_only_in_town(objective.when.pattern) for objective in quest.objectives)
            self._run_consequences(quest.rewards, label, from_town=from_town)

        if quest.completion == "all":
            self._wait([partial(self._fact, fact) for fact in objectives], complete)
        else:
            self._wait([lambda: _any(self._fact(fact) for fact in objectives)], complete)

    def _add(self, fact: _Fact, label: _Label) -> None:
        if fact not in self.facts:
            self.facts[fact] = label
            self._wake(fact)

    def _wake(self, fact: _Fact) -> None:
        """Queue what was missing a fact for another test."""
        for waiting in self._watchers.pop(fact, ()):
            if not waiting.done and not waiting.queued:
                self._enqueue(waiting)

    def _enqueue(self, waiting: _Waiting) -> None:
        waiting.queued = True
        self._queue.append(waiting)

    def _wait(self, needs: Iterable[_Need], then: Callable[[_Label], None]) -> _Waiting:
        waiting = _Waiting(needs, then)
        self._enqueue(waiting)
        return waiting

    def _test(self, waiting: _Waiting) -> None:
        """Take something on from the need it stopped at, and run what follows once it has met them all."""
        waiting.queued = False
        while waiting.need is not None:
            self._missing = {}
            label = waiting.need()
            if label is None:
                for fact in self._missing:
                    self._watchers.setdefault(fact, []).append(waiting)
                return
            waiting.label = _first_gate(waiting.label, label)
            waiting.need = next(waiting.needs, None)
        waiting.done = True
        waiting.then(waiting.label)

    def _fact(self, fact: _Fact) -> _Label | None:
        """The label of a fact, which counts as one step."""
        self._step()
        return self._noted(fact, self.facts.get(fact))

    def _flag(self, key: str, label: _Label | None) -> _Label | None:
        """The label that a lookup of a flag gave."""
        return self._noted(("flag", key), label)

    def _noted(self, fact: _Fact, label: _Label | None) -> _Label | None:
        if label is None:
            self._missing[fact] = None
        return label

    def _step(self, count: int = 1) -> bool:
        """Count steps, and return whether the search may go on."""
        if not self.gave_up:
            self.steps += count
            self.gave_up = self.steps > ROUTE_SEARCH_LIMIT
        return not self.gave_up

    def run(self) -> None:
        """Add facts until nothing more follows, or until the limit."""
        self._settle()

    def run_past_gates(self) -> None:
        """Let the party through every gate it can't open, and through the ones behind them, and see what follows.

        What that adds has the label of the outermost gate. Each cell is still visited once, here or in `run`.
        """
        while self._shut and not self.gave_up:
            shut, self._shut = self._shut, []
            for gate in shut:
                if gate.waiting.done:
                    continue
                label = gate.label
                if label == _FREE:
                    label = len(self.gates)
                    self.gates.append(gate.path)
                gate.waiting.done = True
                gate.waiting.then(label)
            self._settle()

    def _settle(self) -> None:
        while (self._cells or self._queue) and self._step():
            if self._cells:
                self._visit(*self._cells.popleft())
            else:
                self._test(self._queue.popleft())

    def stranded(self, quests: Collection[int]) -> set[int]:
        """Return indices of quests that require visiting a place with no way home.

        Repeat the search using only cells with a route home. Charge both searches to the same
        step limit, before `run_past_gates` relaxes gate checks.
        """
        home = self._homeward()
        if not quests or self.gave_up or home is None:
            return set()
        if all(fact in home for fact in self.facts if fact[0] == "cell"):
            return set()
        careful = _Play(self.adventure, self.ruleset, within=home)
        careful.steps = self.steps
        careful.run()
        self.steps, self.gave_up = careful.steps, careful.gave_up
        return {index for index in quests if ("completed", index) not in careful.facts}

    def _homeward(self) -> set[_Fact] | None:
        """Return the places the party can get home from, or `None` when it can from any place it reaches.

        Assume a possible placement or hazard can help from anywhere unless it requires being
        in town already. This can miss a dead end if the party can't trigger it where needed.
        """
        if self._placed_in_town:
            return None
        found: set[_Fact] = set()
        ahead: deque[_Fact] = deque(
            ("cell", dungeon_id, number, place.level.entrance)
            for (dungeon_id, number), place in self._levels.items()
            if place.level.entrance is not None
        )
        while ahead and self._step():
            place = ahead.popleft()
            if place not in found:
                found.add(place)
                ahead.extend(self._ways.get(place, ()))
        return None if any(landing in found for landing in self._landings) else found

    # Where the party goes.

    def _arrive(self, dungeon_id: str, number: int, cell: Position, label: _Label, origin: _Fact | None) -> None:
        """Send the party to a cell from `origin`, the place it leaves, or from town with `None`."""
        fact = ("cell", dungeon_id, number, cell)
        if self.within is not None and fact not in self.within:
            return
        if origin is not None:
            self._ways.setdefault(fact, []).append(origin)
        if fact not in self.facts:
            self.facts[fact] = label
            self._cells.append((dungeon_id, number, cell, label))

    def _walk(self, dungeon_id: str, number: int, cell: Position, onward: Position, label: _Label) -> None:
        """Send the party from a cell to the one next to it, which it can come back from the same way."""
        here = ("cell", dungeon_id, number, cell)
        self._ways.setdefault(here, []).append(("cell", dungeon_id, number, onward))
        self._arrive(dungeon_id, number, onward, label, here)

    def _follow(self, transition: TransitionSpec, label: _Label, origin: _Fact | None) -> None:
        self._arrive(transition.to_dungeon_id, transition.to_level_number, transition.to_position, label, origin)

    def _land(self, dungeon_id: str, number: int, cell: Position, label: _Label) -> None:
        """Send the party to a cell from wherever it is when a consequence comes up."""
        if not self._from_town:
            self._landings.append(("cell", dungeon_id, number, cell))
        self._arrive(dungeon_id, number, cell, label, None)

    def _visit(self, dungeon_id: str, number: int, cell: Position, label: _Label) -> None:
        """Add what follows from standing on a cell, and send the party on to every cell next to it."""
        place = self._levels[dungeon_id, number]
        level = place.level
        here = ("cell", dungeon_id, number, cell)
        if ("level", dungeon_id, number) not in self.facts:
            self._add(("level", dungeon_id, number), label)
            self._place_wanderers(dungeon_id, level, label)
        area = place.areas.get(cell)
        if area is not None:
            fact = ("area", dungeon_id, number, area.id)
            self._ways.setdefault(fact, []).append(here)
            if fact not in self.facts:
                self._enter_area(dungeon_id, number, area, label)
        for feature in place.features.get(cell, ()):
            self._place_feature(feature, dungeon_id, number, label, here)
        for index, transition in place.transitions.get(cell, ()):
            path = (*place.path, "transitions", index, "requires")
            self._cross(
                transition.requires,
                path,
                label,
                None,
                lambda way, transition=transition: self._follow(transition, way, here),
            )
        for direction in Direction:
            edge = level.edge(cell, direction)
            if edge.kind is EdgeKind.WALL:
                continue
            onward = step(cell, direction)
            if ("cell", dungeon_id, number, onward) in self._ways.get(here, ()):
                # The party has come through here from that side.
                continue
            door = edge.door
            if door is None or door.starts_open or door.requires is None:
                self._walk(dungeon_id, number, cell, onward, label)
                continue
            key = edge_key(cell, direction)
            self._cross(
                door.requires,
                (*place.path, "edges", key, "door", "requires"),
                label,
                (dungeon_id, number, key),
                lambda way, onward=onward: self._walk(dungeon_id, number, cell, onward, way),
            )

    def _cross(
        self,
        gate: GateSpec | None,
        path: _Path,
        label: _Label,
        door: tuple[str, int, str] | None,
        cross: Callable[[_Label], None],
    ) -> None:
        """Take a way out of a cell, now when it has no gate, or once something opens its gate."""
        if gate is None:
            cross(label)
            return

        def test() -> _Label | None:
            # One at a time, because a retest often stops at the first of many.
            ways = [_all(self._holds(condition) for condition in gate.all_conditions)]
            if door is not None:
                ways.append(self._fact(("door", *door)))
                if self.tactical:
                    # A monster in a tactical battle opens a door whatever its gate asks, and the door stays open.
                    ways.append(self._fact(("fight", door[0], door[1])))
                    ways.append(self._fact(("spawn",)))
            return _any(ways)

        waiting = self._wait([test], lambda way: cross(_first_gate(label, way)))
        self._shut.append(_Gate(path, label, waiting))

    def _place_wanderers(self, dungeon_id: str, level: LevelSpec, label: _Label) -> None:
        # A chance of 0 isn't a promise, because noise can raise it.
        if not level.wandering.enabled:
            return
        self._add(("fight", dungeon_id, level.number), label)
        if level.wandering.table is None:
            for fact in (("built_in_monsters",), ("npcs",), ("encounter",)):
                self._add(fact, label)
            return
        for row in level.wandering.table.rows:
            entry = row.entry

            def meet(way: _Label, entry=entry) -> None:
                if entry.kind == "monster":
                    for monster_id in entry.monster_ids:
                        self._meet(monster_id, _first_gate(label, way))
                else:
                    self._meet_npcs(_first_gate(label, way))

            self._wait(self._conditions(() if row.requires is None else (row.requires,)), meet)

    def _meet(self, monster_id: str, label: _Label) -> None:
        self._add(("monster", monster_id), label)
        self._add(("encounter",), label)

    def _meet_npcs(self, label: _Label) -> None:
        self._add(("npcs",), label)
        self._add(("encounter",), label)

    def _enter_area(self, dungeon_id: str, number: int, area: AreaSpec, label: _Label) -> None:
        here = ("area", dungeon_id, number, area.id)
        self._add(here, label)
        if area.trap is not None and area.trap.effect.transition is not None:
            self._follow(area.trap.effect.transition, label, here)
        for feature in area.features:
            if feature.cell is None:
                self._place_feature(feature, dungeon_id, number, label, here)
        encounter = area.encounter
        if encounter is not None:

            def meet(way: _Label) -> None:
                way = _first_gate(label, way)
                self._add(("fight", dungeon_id, number), way)
                for keyed in encounter.monsters:
                    self._meet(keyed.template_id, way)

            self._wait(self._conditions(() if encounter.requires is None else (encounter.requires,)), meet)

    def _place_feature(
        self,
        feature: FeatureSpec,
        dungeon_id: str | None,
        number: int | None,
        label: _Label,
        here: _Fact | None,
        *,
        town_id: str | None = None,
        of_setting: bool = False,
    ) -> None:
        """Set a feature where the party can reach it waiting to be shown, and then each of its uses.

        The conditions of a feature `of_setting` read the setting's flags, which have keys of their own.
        """

        def show(way: _Label) -> None:
            shown = _first_gate(label, way)
            self._get_items(feature.item_ids, shown)
            self._get_items((valuable.id for valuable in feature.valuables), shown)
            if feature.trap is not None and feature.trap.effect.transition is not None:
                self._follow(feature.trap.effect.transition, shown, here)
            for use in feature.all_uses:

                def work(way: _Label, use=use) -> None:
                    for use_id in (use.id, None):
                        fact = ("use", town_id, dungeon_id, number, feature.id, use_id)
                        self._add(fact, _first_gate(shown, way))

                self._wait(self._use(use, of_setting), work)

        self._wait(self._conditions(feature.shown_when, of_setting), show)

    def _use(self, use: FeatureUseSpec, of_setting: bool) -> list[_Need]:
        """What working a use needs."""
        price = use.price.items if use.price is not None else ()
        gate = use.requires.all_conditions if use.requires is not None else ()
        return [
            *self._conditions(use.shown_when, of_setting),
            *self._conditions(gate, of_setting),
            *(partial(self._item, item.item_id) for item in price),
        ]

    def _get_items(self, item_ids: Iterable[str], label: _Label) -> None:
        for item_id in item_ids:
            if item_id in self.own_items:
                self._add(("item", item_id), label)

    # What the adventure can test.

    def clause(self, clause: TriggerClause) -> _Label | None:
        """The label under which an event might match a clause of a quest."""
        return _all(need() for need in self._clause(clause))

    def _clause(self, clause: TriggerClause) -> list[_Need]:
        return [partial(self.match, clause.pattern), *self._conditions(clause.conditions)]

    def _conditions(self, conditions: Iterable[ConditionSpec], of_setting: bool = False) -> list[_Need]:
        """A need for each of these conditions, which are each taken by themselves."""
        return [partial(self._holds, condition, of_setting) for condition in conditions]

    def _holds(self, condition: ConditionSpec, of_setting: bool = False) -> _Label | None:
        leaves = (self._leaf(leaf, negated, of_setting) for leaf, negated in _leaf_conditions((condition,)))
        negated_list = isinstance(condition, AnyOfCondition) and condition.negate
        return _all(leaves) if negated_list else _any(leaves)

    def _leaf(self, condition: SingleConditionSpec, negated: bool, of_setting: bool) -> _Label | None:
        """The label under which a condition might hold. A type the table lacks might always hold."""
        if not self._step():
            return None
        if of_setting and isinstance(condition, FlagEqualsCondition | FlagAtLeastCondition):
            # Any adventure placed here could set this flag.
            return _FREE
        test = _CONDITIONS.get(type(condition))
        return _FREE if test is None else test(self, condition, negated)

    def match(self, pattern: TriggerPattern) -> _Label | None:
        """The label under which an event might match a pattern. A type the table lacks might always match."""
        if not self._step() or _never_matches(pattern):
            return None
        test = _PATTERNS.get(type(pattern))
        return _FREE if test is None else test(self, pattern)

    def _item(self, item_id: str) -> _Label | None:
        """A built-in item might come from a shop, a hoard, or the party's own packs."""
        return self._fact(("item", item_id)) if item_id in self.own_items else _FREE

    def _creature(self, template_id: str | None) -> _Label | None:
        if template_id is None:
            return self._fact(("encounter",))
        if template_id.startswith("npc:"):
            return self._fact(("npcs",))
        ways = [self._fact(("monster", template_id))]
        if template_id not in self.own_monsters:
            ways.append(self._fact(("built_in_monsters",)))
        return _any(ways)

    def _character(self, character_ref: str | None) -> _Label | None:
        """The players can enrol a new player character or hire a retainer, so somebody might always join or leave."""
        return _FREE if character_ref is None else self._fact(("joined", character_ref))

    # What a consequence does.

    def _run_consequences(self, commands: Iterable[ConsequenceCommand], label: _Label, *, from_town: bool) -> None:
        self._from_town = from_town
        for command in commands:
            if type(command) not in _NO_CONSEQUENCE:
                _CONSEQUENCES[type(command)](self, command, label)

    def _join(self, command: JoinParty, label: _Label) -> None:
        """Add a character and what they bring, once: a second join adds nothing."""
        joined = ("joined", command.character_ref)
        if joined not in self.facts:
            self._add(joined, label)
            item_ids = self._own_things[command.character_ref]
            self._step(len(item_ids))
            self._get_items(item_ids, label)

    def _place_party(self, command: PlaceParty, label: _Label) -> None:
        location = command.location
        if location.dungeon_id is not None and location.level_number is not None and location.position is not None:
            self._land(location.dungeon_id, location.level_number, location.position, label)
        elif not self._from_town:
            self._placed_in_town = True

    def _strike(self, command: ApplyHazard, label: _Label) -> None:
        way = command.effect.transition
        if way is not None:
            self._land(way.to_dungeon_id, way.to_level_number, way.to_position, label)

    def _open_door(self, command: SetDoorState, label: _Label) -> None:
        if command.open:
            key = edge_key((command.x, command.y), command.direction)
            self._add(("door", command.dungeon_id, command.level_number, key), label)

    def _spawn(self, command: SpawnMonsters, label: _Label) -> None:
        self._add(("spawn",), label)
        self._meet(command.template_id, label)

    def _spawn_npcs(self, command: SpawnNpcParty, label: _Label) -> None:
        self._add(("spawn",), label)
        self._meet_npcs(label)

    def _end_encounter(self, command: EndEncounter, label: _Label) -> None:
        if command.outcome == "parley":
            self._add(("parley",), label)


def _only_in_town(pattern: TriggerPattern) -> bool:
    """Whether the party is in town whenever an event matches the pattern."""
    if isinstance(pattern, FeatureUsedPattern):
        return pattern.dungeon_id is None
    return isinstance(pattern, TownEnteredPattern | TreasureSoldPattern)


def _first_gate(earlier: _Label, later: _Label) -> _Label:
    return later if earlier == _FREE else earlier


class _Level:
    """A level with its areas, features, and transitions by the cell they're on."""

    def __init__(self, level: LevelSpec, path: _Path) -> None:
        self.level = level
        self.path = path
        self.areas: dict[Position, AreaSpec] = {}
        self.features: dict[Position, list[FeatureSpec]] = {}
        self.transitions: dict[Position, list[tuple[int, TransitionSpec]]] = {}
        for area in level.areas:
            for cell in area.cells:
                # A cell that two areas list belongs to the first.
                self.areas.setdefault(cell, area)
        for feature in _level_features(level):
            if feature.cell is not None:
                self.features.setdefault(feature.cell, []).append(feature)
        for index, transition in enumerate(level.transitions):
            self.transitions.setdefault(transition.position, []).append((index, transition))


# The tables below have a line for each type of condition, pattern, and consequence. A test fails when a type is
# missing, so whoever adds one decides what it means for the search.


def _hold_flag_equals(play: _Play, condition: FlagEqualsCondition, negated: bool) -> _Label | None:
    if negated or condition.key in play.shared_flags:
        return _FREE
    return play._flag(condition.key, play.flags.equal(condition.key, condition.value))


def _hold_flag_at_least(play: _Play, condition: FlagAtLeastCondition, negated: bool) -> _Label | None:
    if negated or condition.key in play.shared_flags:
        return _FREE
    return play._flag(condition.key, play.flags.at_least(condition.key, condition.value))


def _hold_has_item(play: _Play, condition: HasItemCondition, negated: bool) -> _Label | None:
    return _FREE if negated else play._item(condition.item_id)


def _hold_time_of_day(play: _Play, condition: TimeOfDayCondition, negated: bool) -> _Label | None:
    return None if _always_day(play.adventure) and _wants_night(condition, negated) else _FREE


def _hold_keyed_group(play: _Play, condition: KeyedGroupCondition, negated: bool) -> _Label | None:
    # Monsters are present until they're gone, and become calm or gone when the party meets them or a consequence
    # resolves the area.
    if negated if condition.state != "present" else not negated:
        return _FREE
    area = (condition.dungeon_id, condition.level_number, condition.area_id)
    return _any((play._fact(("area", *area)), play._fact(("resolved", *area))))


def _hold_member(play: _Play, condition: MemberCondition, negated: bool) -> _Label | None:
    return _FREE if negated else play._character(condition.character_ref)


def _hold_trap_state(play: _Play, condition: TrapStateCondition, negated: bool) -> _Label | None:
    # The party can find or spring a trap from outside its area, at the door, so it only has to be on the level.
    return _FREE if negated else play._fact(("level", condition.dungeon_id, condition.level_number))


def _hold_unknown(play: _Play, condition: SingleConditionSpec, negated: bool) -> _Label | None:
    """The review can't tell what effects are on the party or how much coin it has, so the condition might hold."""
    return _FREE


_CONDITIONS: dict[type, Callable[..., _Label | None]] = {
    HasItemCondition: _hold_has_item,
    FlagEqualsCondition: _hold_flag_equals,
    FlagAtLeastCondition: _hold_flag_at_least,
    TimeOfDayCondition: _hold_time_of_day,
    KeyedGroupCondition: _hold_keyed_group,
    MemberCondition: _hold_member,
    EffectActiveCondition: _hold_unknown,
    PartyCoinCondition: _hold_unknown,
    TrapStateCondition: _hold_trap_state,
}


def _match_flag_set(play: _Play, pattern: FlagSetPattern) -> _Label | None:
    value = pattern.value
    label = play.flags.any(pattern.key) if value is None else play.flags.equal(pattern.key, value)
    return play._flag(pattern.key, label)


def _match_encounter_ended(play: _Play, pattern: EncounterEndedPattern) -> _Label | None:
    # No player command ends an encounter as a parley, so a consequence has to.
    ending = play._fact(("parley",)) if pattern.outcome == "parley" else _FREE
    return _all((play._creature(pattern.template_id), ending))


def _match_member_joined(play: _Play, pattern: MemberJoinedPattern) -> _Label | None:
    if pattern.character_ref is None and pattern.kind is MemberKind.COMPANION:
        return _any(play._fact(("joined", character.id)) for character in play.adventure.characters)
    return play._character(pattern.character_ref)


_PATTERNS: dict[type, Callable[..., _Label | None]] = {
    AreaEnteredPattern: lambda play, pattern: play._fact(
        ("area", pattern.dungeon_id, pattern.level_number, pattern.area_id)
    ),
    LevelEnteredPattern: lambda play, pattern: play._fact(("level", pattern.dungeon_id, pattern.level_number)),
    DungeonEnteredPattern: lambda play, pattern: _FREE,
    TownEnteredPattern: lambda play, pattern: _FREE,
    HexEnteredPattern: lambda play, pattern: _FREE,
    FeatureUsedPattern: lambda play, pattern: play._fact(("use", *_use_key(play.adventure, pattern))),
    ItemAcquiredPattern: lambda play, pattern: play._item(pattern.item_id),
    TreasureSoldPattern: lambda play, pattern: play._item(pattern.item_id),
    MonsterDefeatedPattern: lambda play, pattern: play._creature(pattern.template_id),
    FlagSetPattern: _match_flag_set,
    DawnDuskPattern: lambda play, pattern: _FREE,
    TimeElapsedPattern: lambda play, pattern: (
        _FREE if pattern.since_flag is None else play._flag(pattern.since_flag, play.flags.any(pattern.since_flag))
    ),
    EncounterStartedPattern: lambda play, pattern: play._creature(pattern.template_id),
    ParleyAnsweredPattern: lambda play, pattern: play._creature(pattern.template_id),
    StanceChangedPattern: lambda play, pattern: play._creature(pattern.template_id),
    EncounterEndedPattern: _match_encounter_ended,
    MemberJoinedPattern: _match_member_joined,
    MemberLeftPattern: lambda play, pattern: play._character(pattern.character_ref),
    MemberDiedPattern: lambda play, pattern: play._character(pattern.character_ref),
}


def _write_flag(play: _Play, command: SetFlag | IncrementFlag | RollFlag, label: _Label) -> None:
    if play.flags.add(command, label):
        play._wake(("flag", command.key))


_CONSEQUENCES: dict[type, Callable[..., None]] = {
    SetFlag: _write_flag,
    IncrementFlag: _write_flag,
    RollFlag: _write_flag,
    GrantItem: lambda play, command, label: play._get_items((command.item_id,), label),
    GrantValuable: lambda play, command, label: play._get_items((command.id,), label),
    ApplyHazard: _Play._strike,
    SpawnMonsters: _Play._spawn,
    SpawnNpcParty: _Play._spawn_npcs,
    SetDoorState: _Play._open_door,
    PlaceParty: _Play._place_party,
    EndEncounter: _Play._end_encounter,
    ResolveArea: lambda play, command, label: play._add(
        ("resolved", command.dungeon_id, command.level_number, command.area_id), label
    ),
    JoinParty: _Play._join,
}

_NO_CONSEQUENCE: frozenset[type] = frozenset(
    {
        AdvanceTime,
        AwardXP,
        CheckLoyalty,
        DamageMember,
        GrantCoins,
        HealMember,
        LeaveParty,
        LiftModifier,
        RemoveCoins,
        RemoveItem,
        SetHiddenState,
        SetTrapState,
    }
)
"""The consequences that make nothing new possible: the review already takes what they do as possible, or they only take
something away."""

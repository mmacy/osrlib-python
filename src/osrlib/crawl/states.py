"""Party, setting, and adventure state for a running game.

Read these three blocks on [`GameSession`][osrlib.crawl.session.GameSession] to inspect the game as it changes.

- [`PartyState`][osrlib.crawl.states.PartyState] tracks the party, its clock, and its effects.
  An [`Expedition`][osrlib.crawl.states.Expedition] records treasure, wages, and defeated monsters for one trip.
  [`Journey`][osrlib.crawl.states.Journey] records the party's progress on a map.
  A [`MemberRecord`][osrlib.crawl.states.MemberRecord] holds each character who stayed behind in a town.
- [`SettingState`][osrlib.crawl.states.SettingState] tracks changes to each region and each
  [`TownState`][osrlib.crawl.states.TownState], where you can find applicants and the recruit waiting in town.
- [`AdventureState`][osrlib.crawl.states.AdventureState] tracks changes to the map, creatures, flags, and quests.

[`GameSession.hand_off`][osrlib.crawl.session.GameSession.hand_off] returns a [`Handoff`][osrlib.crawl.states.Handoff]
when play ends. To continue an open trip on the same map, pass both `party_state` and `setting_state` to
[`GameSession.new`][osrlib.crawl.session.GameSession.new] for the next adventure. To return to an earlier
adventure, also pass the `adventure_state` from its latest hand-off.
When you use a [`Campaign`][osrlib.crawl.campaign.Campaign],
[`close`][osrlib.crawl.campaign.Campaign.close] saves all three blocks in the campaign for you.

The seed, random streams, mode, current encounter and battle, logs, and
[`opening`][osrlib.crawl.session.GameSession.opening] belong to the run itself.
You can still read individual fields directly on `GameSession`. For example,
[`GameSession.flags`][osrlib.crawl.session.GameSession.flags] and
[`AdventureState.flags`][osrlib.crawl.states.AdventureState.flags] refer to the same dictionary.
Use [`GameSession.execute`][osrlib.crawl.session.GameSession.execute] to change the game.
Direct edits bypass the command log, so replay won't reproduce them.

You can import [`DeathRecord`][osrlib.crawl.states.DeathRecord],
[`DefeatedMonsterRecord`][osrlib.crawl.states.DefeatedMonsterRecord],
[`DeprivationState`][osrlib.crawl.states.DeprivationState], [`JournalEntry`][osrlib.crawl.states.JournalEntry],
[`QuestState`][osrlib.crawl.states.QuestState], and [`ObjectiveState`][osrlib.crawl.states.ObjectiveState]
by name from either this module or [`osrlib.crawl.session`][osrlib.crawl.session].

Typical usage:

```python
from osrlib.core.abilities import AbilityScore
from osrlib.core.alignment import Alignment
from osrlib.core.character import Character
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EnterDungeon, SetFlag
from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession

hild = Character(
    name="Hild",
    class_id="fighter",
    race="human",
    level=1,
    xp=0,
    scores={ability: 12 for ability in AbilityScore},
    alignment=Alignment.LAWFUL,
    max_hp=8,
    current_hp=8,
)
crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(LevelSpec(number=1, width=1, height=1, entrance=(0, 0)),))
adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
session = GameSession.new(Party(members=[hild]), adventure, seed=7)

print(session.adventure_state.key, list(session.setting_state.towns))
# a-first-delve ['a-first-delve']

# A trip is open from the moment the party leaves town until it's settled.
print(session.party_state.expedition)
# None
session.execute(EnterDungeon(dungeon_id="crypt"))
print(session.party_state.expedition.treasure_snapshot_cp)
# 0

# Both paths show the flag set by the command.
session.execute(SetFlag(key="gate_raised", value=True))
print(session.flags is session.adventure_state.flags, session.flags)
# True {'gate_raised': True}
```
"""

import copy
import re
import unicodedata
from operator import not_
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import ConfigDict, Field, field_validator, model_validator

import osrlib.crawl
from osrlib.core.character import AbilityScoreRolls, Character
from osrlib.core.clock import GameClock
from osrlib.core.effects import ActiveEffect, EffectsLedger
from osrlib.core.frozen import _Model
from osrlib.core.items import ItemTemplate
from osrlib.core.monsters import IdAllocator, MonsterInstance
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import SpellTemplate
from osrlib.core.wilderness import HEX_PARTS
from osrlib.crawl._limits import _template_lines
from osrlib.crawl._names import _Key, _qualified_id, _TownKey
from osrlib.crawl._ref_lists import _RefList
from osrlib.crawl.dungeon import DropPile, DungeonState
from osrlib.crawl.hiring import Applicant, _refuse_shared_applicant_ids
from osrlib.crawl.party import CompanionRecord, Party, RetainerRecord, _drop_record, _member_valuation_cp
from osrlib.crawl.region import HexAddress

if TYPE_CHECKING:
    import osrlib.crawl.views

__all__ = [
    "AdventureState",
    "ChartNote",
    "DayCheck",
    "DeathRecord",
    "DefeatedMonsterRecord",
    "DeprivationState",
    "Expedition",
    "Handoff",
    "JournalEntry",
    "Journey",
    "KnownSite",
    "MemberRecord",
    "ObjectiveState",
    "PartyState",
    "QuestState",
    "RegionState",
    "SettingState",
    "TownState",
    "TravelDay",
]


def _adventure_key(name: str) -> str:
    """Derive a key such as `the-mines-of-ash` from an adventure name such as "The Mines of Ash".

    Discard non-ASCII characters after Unicode decomposition. Use `adventure` if no usable characters remain.
    """
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9_]+", "-", plain).strip("-_")
    return slug[:40].rstrip("-_") or "adventure"


class _Opening(_Model):
    """The initial state and settings for replaying a saved game.

    [`load_game`][osrlib.persistence.load_game] checks the fields here.
    [`replay_session`][osrlib.persistence.replay_session] also validates the contents
    of the state and ruleset dictionaries before executing commands.
    """

    model_config = ConfigDict(frozen=True)

    party_state: dict[str, object]
    """The [`PartyState`][osrlib.crawl.states.PartyState] the run started from."""
    setting_state: dict[str, object]
    """The [`SettingState`][osrlib.crawl.states.SettingState] the run started from."""
    adventure_state: dict[str, object]
    """The [`AdventureState`][osrlib.crawl.states.AdventureState] the run started from."""
    key: str
    """The adventure's key."""
    seed: int
    """The run's master seed."""
    ruleset: dict[str, object]
    """The ruleset the run started under."""
    adventure_digest: str
    """The SHA-256 of the adventure's JSON."""
    engine_version: str
    """The osrlib version that recorded the opening.

    Compare digests only within the same version because a later release can add fields to the adventure.
    """

    campaign_id: str | None = Field(default=None, min_length=1, max_length=200)
    """The permanent [`Campaign.id`][osrlib.crawl.campaign.Campaign.id] of the campaign that opened the game.
    A standalone game omits both this field and `run_number`.
    """
    run_number: int | None = Field(default=None, ge=1, strict=True)
    """The [`CampaignRun.number`][osrlib.crawl.campaign.CampaignRun.number] within `campaign_id`, starting at 1.
    Only games opened by a campaign include this field.
    """

    @model_validator(mode="after")
    def _campaign_and_run_together(self):
        if (self.campaign_id is None) != (self.run_number is None):
            raise ValueError("an opening needs both campaign_id and run_number or neither")
        return self


# ---------------------------------------------------------------------------- the records the blocks contain


class DeathRecord(_Model):
    """When and how one party member died, recorded for the spells that bring the dead back.

    Read the frozen record for a character ID from
    [`GameSession.death_records`][osrlib.crawl.session.GameSession.death_records].
    The engine reads it when a character casts a
    revival spell. *Neutralize poison* works only when poison was the cause, and only within a window
    measured in rounds. *Raise dead* counts the days since the death.

    If the member dies again, the new record replaces the old one.
    """

    model_config = ConfigDict(frozen=True)

    round: int
    """The round of death on the game clock. Both revival windows start here."""
    cause: str
    """The cause of death, either `"poison"`, `"damage"`, or `"unknown"`.

    It's `"poison"` when the character's [`DeathEvent`][osrlib.core.events.DeathEvent] has `poison`
    set. Every death by poison sets it: a monster's poison, at once or when its onset runs out, a
    sea dragon's spittle, a potion of poison, and a trap whose
    [`TrapEffect.poison`][osrlib.crawl.dungeon.TrapEffect.poison] is set. An effect whose `expiry` is
    `"death"` kills by poison only when its [`kind`][osrlib.core.effects.EffectDefinition.kind]
    contains `poison`. A failed save versus death
    alone never makes it `"poison"`, because that save covers death ray as well. For any other
    death, the engine reads the events of the command that killed the character, up to the death.
    It's `"damage"` when the character took damage after their last failed saving throw among them, and
    `"unknown"` otherwise, as for *finger of death*. Only *neutralize poison* treats `"poison"`
    differently from the other causes."""


class JournalEntry(_Model):
    """A line of the party's journal with the round when it was written.

    [`AddJournalEntry`][osrlib.crawl.commands.AddJournalEntry] adds an entry. Quest commands such as
    [`ActivateQuest`][osrlib.crawl.commands.ActivateQuest] also add entries when the adventure supplies text.
    Read [`PlayerView.journal`][osrlib.crawl.views.PlayerView.journal] for a tuple of frozen entries in the order
    the party received them. Each entry includes its timestamp even if you omit the event log from a save.
    """

    model_config = ConfigDict(frozen=True)

    text: str = Field(min_length=1)
    """The nonempty text from your command or the adventure document."""
    rounds: int = Field(ge=0)
    """The round on the game clock when the party received the entry."""
    speaker: str | None = Field(default=None, min_length=1)
    """Who speaks the line, such as `"Sister Halda"`, or `None`. A quest's line has the speaker of the quest's or the
    objective's narrative block, and a trigger's line has the trigger's. The players read it beside the text. It's also
    `None` on an entry loaded from a save written before the field existed."""


class ObjectiveState(_Model):
    """Whether the party can see a quest objective and whether it has completed it.

    Read each objective by ID in
    [`QuestState.objectives`][osrlib.crawl.states.QuestState.objectives]. A player view includes
    the revealed objectives of active and failed quests, and the referee view includes them all.

    Both flags change only from false to true, because no quest command turns either one off.
    Completing an objective reveals it too, so the players see an objective they finished
    before anyone told them about it.
    """

    model_config = ConfigDict(validate_assignment=True)

    revealed: bool
    """Whether the party may be shown this objective. It starts true unless the objective's
    [`ObjectiveSpec.hidden`][osrlib.crawl.quests.ObjectiveSpec.hidden] is true, and
    [`RevealObjective`][osrlib.crawl.commands.RevealObjective] turns it on."""
    complete: bool
    """Whether the objective is done. [`CompleteObjective`][osrlib.crawl.commands.CompleteObjective]
    turns it on, and turns `revealed` on with it."""


class QuestState(_Model):
    """A quest's current status and the party's progress on its objectives.

    Read each quest by ID in
    [`GameSession.quests`][osrlib.crawl.session.GameSession.quests]. The commands that update a quest are
    [`ActivateQuest`][osrlib.crawl.commands.ActivateQuest],
    [`RevealObjective`][osrlib.crawl.commands.RevealObjective],
    [`CompleteObjective`][osrlib.crawl.commands.CompleteObjective],
    [`CompleteQuest`][osrlib.crawl.commands.CompleteQuest], and
    [`FailQuest`][osrlib.crawl.commands.FailQuest].

    A quest with no activation clause, meaning its
    [`QuestSpec.activation`][osrlib.crawl.quests.QuestSpec.activation] is `None`, starts `active`,
    because the party has it from the start. The rest start `inactive` and wait for
    `ActivateQuest`.
    """

    model_config = ConfigDict(validate_assignment=True)

    status: Literal["inactive", "active", "completed", "failed"]
    """Where the quest stands. It moves from `inactive` to `active`, and from there to `completed`
    or `failed`. It never goes back, and `completed` and `failed` are both final."""
    objectives: dict[str, ObjectiveState]
    """The state of each objective, keyed by objective id, in the order the adventure lists them
    in [`QuestSpec.objectives`][osrlib.crawl.quests.QuestSpec.objectives]."""


class DefeatedMonsterRecord(_Model):
    """A slain or routed creature whose experience points count toward the next award.

    When an encounter ends, the engine appends one for each defeated creature to
    [`GameSession.defeated_monsters`][osrlib.crawl.session.GameSession.defeated_monsters].
    [`GameSession.award_adventure_xp`][osrlib.crawl.session.GameSession.award_adventure_xp]
    adds up their `xp` and clears the list when the trip ends. Under a ruleset that
    awards experience immediately, the engine pays the award and clears the list at the end of each encounter.

    The creature ID, template ID, outcome, and XP match the corresponding
    [`MonsterDefeatedEvent`][osrlib.crawl.events.MonsterDefeatedEvent].
    """

    model_config = ConfigDict(frozen=True)

    monster_id: str
    """The ID of the defeated creature in this run."""
    template_id: str
    """The monster catalog ID or `"npc:<class id>"` for an NPC adventurer."""
    outcome: str
    """Either `"slain"` or `"routed"`. Both outcomes count toward the award."""
    xp: int
    """What it's worth in experience points."""


class DeprivationState(_Model):
    """How long one member has gone without food and without water.

    Read the counts by member ID in
    [`GameSession.deprivation`][osrlib.crawl.session.GameSession.deprivation]. At the start of each game day,
    the engine updates the counts for living members who aren't petrified. A day with food resets `food_days`
    to zero. A day without food adds one. Water works the same way for `water_days`. Whether the counts incur a
    penalty depends on the ruleset option `deprivation_penalties`, described in
    [the adaptations register](https://mmacy.github.io/osrlib-python/adaptations/),
    the page that lists where osrlib settles an ambiguous rule or supplies a default.
    """

    model_config = ConfigDict(validate_assignment=True)

    food_days: int = 0
    """Consecutive days this member has gone without food."""
    water_days: int = 0
    """Consecutive days this member has gone without water."""

    @property
    def worst(self) -> int:
        """Return the longer of the two stretches without food or water.

        The engine uses the larger count to determine deprivation penalties. The counts don't add up.

        Examples:
            ```python
            from osrlib.crawl.states import DeprivationState

            print(DeprivationState(food_days=3, water_days=1).worst)
            # 3
            ```
        """
        return max(self.food_days, self.water_days)


class MemberRecord(_Model):
    """A character and their records at the moment they stayed behind in town.

    [`LeaveBehind`][osrlib.crawl.commands.LeaveBehind] adds a record to
    [`PartyState.away`][osrlib.crawl.states.PartyState.away] unless the party has already
    [`fallen`][osrlib.crawl.states.PartyState.fallen]. Other departures are permanent.
    [`Rejoin`][osrlib.crawl.commands.Rejoin] and [`CarryOn`][osrlib.crawl.commands.CarryOn] restore the
    character under the same ID and resolve rest and effects from `left_round` to the current round.
    Show players [`AwayView`][osrlib.crawl.views.AwayView] to avoid revealing referee information.
    """

    model_config = ConfigDict(validate_assignment=True)

    character: Character
    """The character as they left, with everything they carry."""
    effects: list[ActiveEffect] = []
    """The effects on the character, taken out of [`PartyState.ledger`][osrlib.crawl.states.PartyState.ledger]. Their
    rounds are rounds of the party's clock, so an effect can come due while the character is away."""
    player_effect_ids: dict[str, str] = {}
    """The ID the players know each of the character's effects by, keyed by effect ID."""
    death_record: DeathRecord | None = None
    """When and how the character died, or `None` if the party has no record of a death."""
    deprivation: DeprivationState | None = None
    """The character's days without food and water, or `None` if the party hadn't counted any."""
    reputation: int = Field(default=0, ge=-2, le=0)
    """The penalty to the character's hiring rolls, from -2 to 0."""
    last_prepared_sleep: int | None = None
    """The party's `sleep_count` when the character last prepared spells, or `None`."""
    retainer: RetainerRecord | None = None
    """The terms a retainer worked on, with what they're owed, or `None` for anyone else."""
    companion: CompanionRecord | None = None
    """Who controlled a companion and what they appeared to be, or `None` for anyone else."""
    treasure_baseline_cp: int | None = Field(default=None, ge=0)
    """What the character had brought on the trip that was open when they left, in copper pieces, from
    [`Expedition.treasure_baselines_cp`][osrlib.crawl.states.Expedition.treasure_baselines_cp]. If they come back on the
    same trip, only that much of what they carry counts as brought, and the rest as treasure the party found. `None` if
    no trip was open. It becomes `None` when the party sets out on its next trip, and then all they carry counts as
    brought."""
    refused_by: list[str] = []
    """The IDs of the applicants for hire who had turned the character down, in any town."""
    left_round: int = Field(ge=0)
    """The round on the party's clock when the character left."""
    town: _TownKey
    """The key of the town the character is in, as in [`SettingState.towns`][osrlib.crawl.states.SettingState.towns].
    A character who left the party on a map outside a town is in the home town of the adventure in play."""


class TravelDay(_Model):
    """The party's latest day of marching on a map.

    Read [`Journey.day`][osrlib.crawl.states.Journey.day] for the time already spent marching.
    A new day begins on the first march after both a dawn and a completed night's or day's rest since `began`.
    Visiting a town or dungeon doesn't reset the count.
    """

    model_config = ConfigDict(validate_assignment=True)

    began: int = Field(ge=0)
    """The round on the party's clock when the party began to march."""
    marched: int = Field(default=0, ge=0)
    """The rounds the party has marched on this day. Running from monsters counts, up to a total of 12 hours."""
    slept: bool = False
    """Whether the party has completed a night's or a day's rest since the day began."""
    veer: Literal[-1, 0, 1] | None = Field(default=None, exclude_if=lambda value: value is None)
    """The turn in effect after [`roll_losing_direction`][osrlib.core.wilderness.roll_losing_direction].
    Until the first risky crossing it's `None`. On each risky crossing that day, `-1` means turn 60° left,
    `1` means turn 60° right, and `0` means go straight. Regaining bearings changes a wrong turn to `0`
    for the rest of the marching day. Never expose this field to players."""


class DayCheck(_Model):
    """The day's check for a wandering encounter on the road.

    Read [`Journey.check`][osrlib.crawl.states.Journey.check] in the referee view. The first time the clock advances
    outdoors after dawn, [`roll_encounter_hour`][osrlib.core.wilderness.roll_encounter_hour] sets a delay of 1-12 hours.
    The new schedule replaces a check that hasn't been made. Never show the schedule to players.

    [`Travel`][osrlib.crawl.commands.Travel] and [`Rest`][osrlib.crawl.commands.Rest] make the check when it's due. A
    check that comes due during an encounter or another passage of time, such as
    [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime], waits until the next march or rest begins. Once due, it lapses
    at the next dawn, when the party enters a town or a dungeon, or if it came due while the party ran from monsters.
    """

    model_config = ConfigDict(validate_assignment=True)

    next_dawn: int = Field(ge=0)
    """The first dawn after the last scheduling roll, in rounds from the start of the game clock."""
    due: int | None = Field(default=None, ge=0)
    """The round of the check on the game clock, or `None` when none is to come: it has been made, it has lapsed, or its
    hour would be the next dawn or later. A check whose round has passed waits for the party to march or rest."""


class KnownSite(_Model):
    """A dungeon entrance known to the party.

    Read [`RegionState.sites`][osrlib.crawl.states.RegionState.sites] for confirmed sites and
    [`ChartNote.sites`][osrlib.crawl.states.ChartNote.sites] for those discovered while lost.
    """

    model_config = ConfigDict(frozen=True)

    dungeon_id: str = Field(min_length=1)
    """The [`DungeonSpec.id`][osrlib.crawl.dungeon.DungeonSpec.id] in the adventure that has it."""
    name: str
    """The dungeon's name when the party found it."""
    at: HexAddress
    """The true entrance hex. For players, use [`SiteView.at`][osrlib.crawl.views.SiteView.at]."""


class ChartNote(_Model):
    """A hex that a lost party has put on its chart, perhaps at the wrong address.

    Read [`Journey.notes`][osrlib.crawl.states.Journey.notes] on the server. The players' chart shows the hex at
    `reckoned`. When the party gets its bearings, the note becomes part of
    [`RegionState`][osrlib.crawl.states.RegionState] at the true address, `at`.
    """

    reckoned: HexAddress
    """The address where the party believed it was."""
    at: HexAddress
    """The true address of the hex. Never show it to players."""
    sites: dict[_Key, list[KnownSite]] = {}
    """The dungeons that the party found on the hex, by the key of the adventure that has them. Each has its true
    address."""
    pile: bool = False
    """True if there was a pile here at the last check. Dropping or taking goods updates this flag.
    [`RegionState.piles`][osrlib.crawl.states.RegionState.piles] stores the goods at `at`.
    [`ChartView.piles`][osrlib.crawl.views.ChartView.piles] shows the marker at `reckoned`."""


class Journey(_Model):
    """The party's true position, progress, chart notes, and rest owed on a setting's map.

    Read [`PartyState.journey`][osrlib.crawl.states.PartyState.journey] on the server. The true position in `at`
    is private. Send players [`PlayerView.travel`][osrlib.crawl.views.PlayerView.travel] and only the events
    returned by [`player_copy`][osrlib.crawl.events.player_copy].
    """

    model_config = ConfigDict(validate_assignment=True)

    setting: _Key
    """The [`Setting.id`][osrlib.crawl.adventure.Setting.id] of the map."""
    at: HexAddress
    """The party's true hex, including in town or underground. Never use it for the player marker."""
    town: str | None = Field(default=None, min_length=1)
    """The [`SettingTown.id`][osrlib.crawl.adventure.SettingTown.id] of the town the party is in, or `None` when it's on
    the road or in a dungeon."""
    crossed: int = Field(default=0, ge=0, le=HEX_PARTS)
    """Divide by [`HEX_PARTS`][osrlib.core.wilderness.HEX_PARTS] for the fraction of this hex already crossed.
    Progress counts in any direction and resets to zero on the next hex. At `HEX_PARTS`, an encounter stopped
    the party on the last step. Even after camping, the party can cross in zero rounds on the original day's
    course. Only pass smaller values to [`rounds_to_leave`][osrlib.core.wilderness.rounds_to_leave]."""
    reckoned: HexAddress | None = Field(default=None, exclude_if=not_)
    """The party's estimate, or `None` when it has its bearings. It can equal `at` if the party happens to return
    to its intended course."""
    entered: HexAddress | None = Field(default=None, exclude_if=not_)
    """The true entry hex while underground, or `None` outside a dungeon. A tunnel can change `at` without
    changing `entered`. Never use either field for the player marker. Read
    [`TravelView.at`][osrlib.crawl.views.TravelView.at] instead."""
    notes: list[ChartNote] = Field(default=[], exclude_if=not_)
    """The hexes that the party has charted since it last had its bearings, each a
    [`ChartNote`][osrlib.crawl.states.ChartNote], in the order it came to them."""
    day: TravelDay | None = None
    """The latest [`TravelDay`][osrlib.crawl.states.TravelDay], or `None` before the party's first march."""
    days_marched: int = Field(default=0, ge=0)
    """Marching days followed by a night's rest since the last full day off. At six, the party owes a day of rest."""
    overmarched: bool = False
    """Whether the party has made a forced march since its last full day's rest, so that it owes one."""
    forages: int = Field(default=0, ge=0, exclude_if=not_)
    """Pending foraging rolls. Each marching day adds one. Each meal outside town resolves one if available.
    A meal in town cancels them all."""
    check: DayCheck | None = Field(default=None, exclude_if=not_)
    """The [`DayCheck`][osrlib.crawl.states.DayCheck] for wandering encounters, or `None` before the clock first moves
    while the party is on the road."""


# ---------------------------------------------------------------------------- the blocks


class Expedition(_Model):
    """The participants, starting treasure, wages, and defeated monsters for one trip.

    Read [`PartyState.expedition`][osrlib.crawl.states.PartyState.expedition] for the open trip.
    On a map, [`SetOut`][osrlib.crawl.commands.SetOut] opens a trip and
    [`EnterTown`][osrlib.crawl.commands.EnterTown] settles it in any town. Without a map,
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] opens a trip and
    [`TravelToTown`][osrlib.crawl.commands.TravelToTown] settles it.

    [`PlaceParty`][osrlib.crawl.commands.PlaceParty] in a dungeon or on a hex opens a trip if needed.
    A trip also ends when the party uses [`EndExpedition`][osrlib.crawl.commands.EndExpedition] in town, or returns
    with a town placement that sets [`ends_expedition`][osrlib.crawl.commands.PlaceParty.ends_expedition]. Winning
    with [`wins_on`][osrlib.crawl.quests.QuestSpec.wins_on] set to `"completion"` can end the trip
    wherever the party completes the quest.

    Settlement makes retainers' shares due. It also awards XP under the default rules. With immediate
    awards, the engine pays XP during the trip. A fallen party must rescue a member before settlement.
    """

    model_config = ConfigDict(validate_assignment=True)

    members: list[str]
    """Member IDs in the order they joined the trip, starting with the party at departure.
    Members who join in a dungeon or on the road count immediately. Those who join in town count only if they go back
    out with the party. Departing members stay on this list, but only living participants
    still in the party share the return award."""
    treasure_snapshot_cp: int
    """The trip's adjusted starting treasure in copper pieces. See
    [`GameSession.treasure_snapshot_cp`][osrlib.crawl.session.GameSession.treasure_snapshot_cp]."""
    treasure_baselines_cp: dict[str, Annotated[int, Field(ge=0)]] = {}
    """Each member's share of starting treasure after transfers and drops, in copper pieces by member ID. See
    [`GameSession.treasure_baselines_cp`][osrlib.crawl.session.GameSession.treasure_baselines_cp]."""
    wages_cp: int = Field(default=0, ge=0)
    """The retainers' wages the party has paid on the trip, in copper pieces. See
    [`GameSession.adventure_wages_cp`][osrlib.crawl.session.GameSession.adventure_wages_cp]."""
    defeated_monsters: list[DefeatedMonsterRecord] = []
    """Defeats in the order the engine processed the encounter groups and their members. See
    [`GameSession.defeated_monsters`][osrlib.crawl.session.GameSession.defeated_monsters]."""


def _check_definitions[T: (ItemTemplate, SpellTemplate)](value: tuple[T, ...], *, qualified: bool) -> tuple[T, ...]:
    """Raise `ValueError` for definitions that share an id or are over a limit, or whose ids have to be qualified."""
    ids = {entry.id for entry in value}
    if len(ids) != len(value) or (qualified and not all(_qualified_id(name) for name in ids)):
        raise ValueError("carried definitions need distinct qualified ids")
    if lines := _template_lines(definitions=value):
        raise ValueError("\n".join(lines))
    return value


class _WithDefinitions(_Model):
    """Definitions from other adventures that this block needs to stand alone."""

    items: tuple[ItemTemplate, ...] = Field(default=(), exclude_if=not_)
    """Equipment definitions from other adventures, including ammunition for weapons in use.
    Each [`ItemTemplate`][osrlib.core.items.ItemTemplate] needs a distinct qualified ID such as
    `@mines/silver-key`. Defaults to an empty tuple. Saves omit this field when empty."""
    spells: tuple[SpellTemplate, ...] = Field(default=(), exclude_if=not_)
    """Spell definitions from other adventures, including spells that produced active effects.
    Each [`SpellTemplate`][osrlib.core.spells.SpellTemplate] needs a distinct qualified ID such as
    `@mines/glow`. Defaults to an empty tuple. Saves omit this field when empty."""

    @field_validator("items")
    @classmethod
    def _items_are_foreign(cls, value: tuple[ItemTemplate, ...]) -> tuple[ItemTemplate, ...]:
        return _check_definitions(value, qualified=True)

    @field_validator("spells")
    @classmethod
    def _spells_are_foreign(cls, value: tuple[SpellTemplate, ...]) -> tuple[SpellTemplate, ...]:
        return _check_definitions(value, qualified=True)


class PartyState(_WithDefinitions):
    """The party's members, clock, ID counters, effects, and current trip.

    Read [`GameSession.party_state`][osrlib.crawl.session.GameSession.party_state] to inspect the party
    and track time across trips, including days spent in town.

    `items` and `spells` are tuples of equipment and spell definitions from other adventures. For
    example, `items` can include the ammunition for a bow even if the party has no arrows left.
    Each tuple requires distinct IDs of the form `@<key>/<id>`. Saves omit empty tuples.
    """

    model_config = ConfigDict(validate_assignment=True)

    party: Party
    """The party, in marching order. See [`GameSession.party`][osrlib.crawl.session.GameSession.party]."""
    clock: GameClock = Field(default_factory=GameClock)
    """The game clock. See [`GameSession.clock`][osrlib.crawl.session.GameSession.clock]."""
    start_hour: int = Field(default=8, ge=0, le=23)
    """The hour at round zero, from 0 to 23. The party's first adventure sets it with
    [`Adventure.start_hour`][osrlib.crawl.adventure.Adventure.start_hour].
    [`GameSession.hour`][osrlib.crawl.session.GameSession.hour] adds the elapsed hours and wraps at midnight."""
    allocator: IdAllocator = Field(default_factory=IdAllocator)
    """The source of IDs. Its counters go with the party to the next adventure, so no ID is used twice.
    See [`GameSession.allocator`][osrlib.crawl.session.GameSession.allocator]."""
    ledger: EffectsLedger = Field(default_factory=EffectsLedger)
    """The active effects. See [`GameSession.ledger`][osrlib.crawl.session.GameSession.ledger]."""
    player_effect_ids: dict[str, str] = {}
    """The id the players know each effect by, keyed by effect id. See
    [`GameSession.player_effect_ids`][osrlib.crawl.session.GameSession.player_effect_ids]."""
    death_records: dict[str, DeathRecord] = {}
    """When and how each dead member died, keyed by member id. See
    [`GameSession.death_records`][osrlib.crawl.session.GameSession.death_records]."""
    deprivation: dict[str, DeprivationState] = {}
    """Each member's food and water counts, keyed by member id. See
    [`GameSession.deprivation`][osrlib.crawl.session.GameSession.deprivation]."""
    reputation: dict[str, Annotated[int, Field(ge=-2, le=-1)]] = {}
    """The penalty to each employer's hiring rolls, keyed by member ID. An entry is -1 or -2.
    A member without an entry has no penalty. See
    [`HiringState.reputation`][osrlib.crawl.hiring.HiringState.reputation]."""
    turns_since_rest: int = 0
    """Turns since the party last rested. See
    [`GameSession.turns_since_rest`][osrlib.crawl.session.GameSession.turns_since_rest]."""
    sleep_count: int = 0
    """How many nights or days the party has slept through. See
    [`GameSession.sleep_count`][osrlib.crawl.session.GameSession.sleep_count]."""
    last_prepared_sleep: dict[str, int] = {}
    """The `sleep_count` at which each caster last prepared spells, keyed by member id. See
    [`GameSession.last_prepared_sleep`][osrlib.crawl.session.GameSession.last_prepared_sleep]."""
    provisions_day: int = 0
    """The number of days processed for food and water. After each command this equals `clock.days`."""
    expedition: Expedition | None = None
    """The current [`Expedition`][osrlib.crawl.states.Expedition], or `None` between trips. A trip can be open in
    town, after a [`PlaceParty`][osrlib.crawl.commands.PlaceParty]."""
    fallen: list[str] = []
    """Member IDs in marching order when the last member standing fell, or an empty list.
    Restore a listed member to life and flesh to resume the trip, or send
    [`CarryOn`][osrlib.crawl.commands.CarryOn] to continue with characters who stayed in town.
    Either clears the list. Until then, the party can't win. In town the game refuses departure,
    trip settlement, and [`Rejoin`][osrlib.crawl.commands.Rejoin] with `party.fallen`. For player displays use
    [`PlayerView.party_fallen`][osrlib.crawl.views.PlayerView.party_fallen]."""
    needed: dict[_Key, list[str]] = {}
    """Item and valuable IDs required by unfinished adventures, sorted and grouped by adventure key.

    [`GameSession.hand_off`][osrlib.crawl.session.GameSession.hand_off] records these IDs when the party leaves
    without winning. The engine checks them when the party sells treasure or loses a member. For example,
    a member can't sell `@mines/idol` in another town while a quest in the mines still requires it."""
    away: list[MemberRecord] = Field(default=[], exclude_if=not_)
    """A [`MemberRecord`][osrlib.crawl.states.MemberRecord] for each character who stayed behind in a town, in the
    order they left. [`LeaveBehind`][osrlib.crawl.commands.LeaveBehind] adds to it, and
    [`Rejoin`][osrlib.crawl.commands.Rejoin] and [`CarryOn`][osrlib.crawl.commands.CarryOn] take from it. The records
    go with the party to its next adventure. Defaults to an empty list. Saves omit this field when empty."""
    journey: Journey | None = Field(default=None, exclude_if=not_)
    """Where the party is on a setting's map, as a [`Journey`][osrlib.crawl.states.Journey], or `None`, the default, in
    a game without a map. It goes with the party to its next adventure on the same map. Saves omit this field when it's
    `None`."""

    def view(self, *, ruleset: Ruleset | None = None) -> osrlib.crawl.views.PartyView:
        """Return a player-safe summary of the party between games, even after it falls.

        Call this on the [`PartyState`][osrlib.crawl.states.PartyState] from a
        [`GameSession.hand_off`][osrlib.crawl.session.GameSession.hand_off] or
        [`load_party_state`][osrlib.persistence.load_party_state]. For a campaign,
        [`Campaign.view`][osrlib.crawl.campaign.Campaign.view] includes the same summary.
        During play, get command IDs and available actions from
        [`GameSession.view`][osrlib.crawl.session.GameSession.view].

        Args:
            ruleset: Pass the game's [`Ruleset`][osrlib.core.ruleset.Ruleset] to match its
                sheets. The default uses basic encumbrance and assumes a referee. Other rules
                can change the load, movement rate, and which companions' sheets players see.

        Returns:
            A [`PartyView`][osrlib.crawl.views.PartyView] built from a copy of this state.

        Examples:
            ```python
            from osrlib.core.character import CHARACTER_CREATION_STREAM
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.party import Party
            from osrlib.crawl.party_generation import generate_party
            from osrlib.crawl.states import PartyState

            rules = Ruleset(encumbrance="detailed")
            stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
            rolled = generate_party(count=2, ruleset=rules, stream=stream)
            state = PartyState(party=Party(members=list(rolled.characters)))
            view = state.view(ruleset=rules)
            print([member.name for member in view.members])
            # ['Kell', 'Maren']
            ```
        """
        return osrlib.crawl.views._party_view(self, ruleset if ruleset is not None else Ruleset())

    def _characters(self) -> list[Character]:
        """Return the party's members in marching order, and then everyone who is away."""
        return [*self.party.members, *(record.character for record in self.away)]

    def _take_member(self, member_id: str, *, town: str) -> MemberRecord:
        """Take a member out of the party with everything this state has on them, and return it as one record.

        Nobody leaves the party in another way, so a field that this state keeps for each member is taken out here and
        nowhere else. What the member brought on an open trip and still carries comes off the trip's treasure
        snapshot, because it was never treasure the party found. Whatever has to stay with the party is handed over
        before the call.

        `player_effect_ids` keeps its entries, because events of the same command can still name the effects. The
        session drops them when the command ends, as it does for every effect that's gone.

        Args:
            member_id: The member to take out. The party can't be left empty, and no retainer in it can name them as
                their employer or companion as their controller.
            town: The key of the town for the record.

        Raises:
            ValueError: If nobody in the party has the ID.
        """
        party = self.party
        character = party.member(member_id)
        retainer, companion = party.retainer_record(member_id), party.companion_record(member_id)
        if retainer is not None and retainer.treasure_baseline_cp is not None:
            retainer = retainer.model_copy(update={"treasure_baseline_cp": None})
        _drop_record(party, member_id)
        party.members = [member for member in party.members if member is not character]
        brought_cp = None
        if self.expedition is not None:
            # The baseline went into the snapshot when it was recorded, so no more than that comes off.
            brought_cp = self.expedition.treasure_baselines_cp.pop(member_id, 0)
            self.expedition.treasure_snapshot_cp -= min(_member_valuation_cp(character), brought_cp)
        effects = [effect for effect in self.ledger.effects if effect.target_ref == member_id]
        self.ledger.effects = [effect for effect in self.ledger.effects if effect.target_ref != member_id]
        # A condition can outlast its effect, and the players still know the condition by the effect's id.
        theirs = {effect.effect_id for effect in effects} | {condition.effect_id for condition in character.conditions}
        return MemberRecord(
            character=character,
            effects=effects,
            player_effect_ids={key: value for key, value in self.player_effect_ids.items() if key in theirs},
            death_record=self.death_records.pop(member_id, None),
            deprivation=self.deprivation.pop(member_id, None),
            reputation=self.reputation.pop(member_id, 0),
            last_prepared_sleep=self.last_prepared_sleep.pop(member_id, None),
            retainer=retainer,
            companion=companion,
            treasure_baseline_cp=brought_cp,
            left_round=self.clock.rounds,
            town=town,
        )


class TownState(_WithDefinitions):
    """Applicants, departed candidates, hiring ill will, and the recruit waiting in one town.

    Look up the town by its key in [`SettingState.towns`][osrlib.crawl.states.SettingState.towns].
    To see hiring information alongside each employer's reputation, read
    [`GameSession.hiring`][osrlib.crawl.session.GameSession.hiring]. Duplicate applicant IDs fail validation.

    `items` and `spells` are tuples of equipment and spell definitions from other adventures that
    the town needs, such as an applicant's gear. Each tuple requires distinct IDs of the
    form `@<key>/<id>`. Saves omit empty tuples. These definitions add no shop stock or starting spells.
    """

    model_config = ConfigDict(validate_assignment=True)

    applicants: list[Applicant] = []
    """The people the party can make an offer to now. No two share an id. See
    [`HiringState.applicants`][osrlib.crawl.hiring.HiringState.applicants]."""
    ill_will: bool = False
    """Whether ill will imposes a penalty of 1 on hiring rolls in this town. See
    [`HiringState.ill_will`][osrlib.crawl.hiring.HiringState.ill_will]."""
    departed_candidates: list[str] = []
    """The id of each named candidate who is no longer for hire. See
    [`HiringState.departed_candidates`][osrlib.crawl.hiring.HiringState.departed_candidates]."""
    met_candidates: list[Applicant] = Field(default=[], exclude_if=not_)
    """Named applicants the party met in this town who are off the hiring list after a change of adventure.

    They go back to `applicants`, unchanged, when the party returns to an adventure that names them.
    Only towns on a map use this list. Saves omit it when empty.
    """
    recruit: AbilityScoreRolls | None = None
    """The ability scores of the recruit waiting in town, or `None` when nobody is waiting. See
    [`GameSession.town_recruit`][osrlib.crawl.session.GameSession.town_recruit]."""

    @field_validator("applicants", "met_candidates")
    @classmethod
    def _applicant_ids_are_unique(cls, value: list[Applicant]) -> list[Applicant]:
        # A check on the model would run after an assignment had stored the list.
        _refuse_shared_applicant_ids(value)
        return value

    def _people(self) -> list[Applicant]:
        """Return everyone the town remembers whom the party could hire, in this adventure or in another."""
        return [*self.applicants, *self.met_candidates]


class RegionState(_WithDefinitions):
    """Changes to one map in [`SettingState.regions`][osrlib.crawl.states.SettingState.regions].

    Pass the latest setting state to [`GameSession.new`][osrlib.crawl.session.GameSession.new]
    to preserve discoveries, shared flags, piles, and their item and spell definitions across adventures.
    [`Campaign.open`][osrlib.crawl.campaign.Campaign.open] does this for you.

    Every address here is true. What a lost party has charted is in
    [`Journey.notes`][osrlib.crawl.states.Journey.notes] until it gets its bearings.
    """

    model_config = ConfigDict(validate_assignment=True)

    flags: dict[str, str | int | bool] = Field(default={}, exclude_if=not_)
    """Flag values by setting key. Use [`AdventurePlacement.flags`][osrlib.crawl.adventure.AdventurePlacement.flags]
    to pair an adventure's local key with a setting key. Conditions in the setting's towns read these values."""
    flag_rounds: dict[str, int] = Field(default={}, exclude_if=not_)
    """The party clock round of each setting flag's last write, by setting key. Opening an adventure
    copies paired rounds into [`GameSession.flag_rounds`][osrlib.crawl.session.GameSession.flag_rounds]
    so a timer can count from a write in another adventure."""
    piles: dict[HexAddress, DropPile] = Field(default={}, exclude_if=not_)
    """One [`DropPile`][osrlib.crawl.dungeon.DropPile] per dry land hex with goods on it, keyed by address.
    Saves omit this field when empty. Use [`PlayerView.piles`][osrlib.crawl.views.PlayerView.piles]
    to show players what's within reach."""
    charted: list[HexAddress] = []
    """The hexes the party has reached, in the order they went on the chart at their true addresses. The ones the
    players know from the start are in [`RegionSpec.charted`][osrlib.crawl.region.RegionSpec.charted]."""
    sites: dict[_Key, list[KnownSite]] = {}
    """The dungeons that the party knows of, by the key of the adventure that has them, in the order it found them. Each
    adventure played on the map has an entry, even an empty one, so the key stays its own."""


class SettingState(_Model):
    """Town and region records from this game and any you included from previous adventures.

    Pass [`Handoff.setting_state`][osrlib.crawl.states.Handoff.setting_state] to
    [`GameSession.new`][osrlib.crawl.session.GameSession.new] to preserve these records.
    """

    model_config = ConfigDict(validate_assignment=True)

    towns: dict[_TownKey, TownState] = {}
    """Each town, by its key. The town of an adventure without a map has the adventure's
    [`AdventureState.key`][osrlib.crawl.states.AdventureState.key]. A town on a map has the key `<setting>:<town>`, such
    as `ashvale:alder`, from the two ids, whichever adventures the party plays from there."""
    regions: dict[_Key, RegionState] = Field(default={}, exclude_if=not_)
    """What play has changed on each map, by [`Setting.id`][osrlib.crawl.adventure.Setting.id]. Defaults to an empty
    dictionary. Saves omit this field when it's empty."""


class AdventureState(_WithDefinitions):
    """Changes to one adventure's maps, creatures, and story.

    Read [`GameSession.adventure_state`][osrlib.crawl.session.GameSession.adventure_state] for the current
    state and [`GameSession.adventure`][osrlib.crawl.session.GameSession.adventure] for the original content.

    `items` and `spells` are tuples of equipment and spell definitions from other adventures.
    For example, `items` can include the definition of a bow the party dropped here. Each tuple
    requires distinct IDs of the form `@<key>/<id>`, with one exception. When a plain
    [`Party`][osrlib.crawl.party.Party] brings gear that neither osrlib nor this adventure defines,
    `items` can include its definition under the plain ID after the party drops it or returns with it.
    Saves omit empty tuples.
    """

    model_config = ConfigDict(validate_assignment=True, validate_default=True)

    key: _Key
    """The key for this adventure, and for its town in a game without a map. Use 1 to 40 lowercase ASCII letters,
    digits, hyphens, or underscores, starting with a letter or digit. A return uses the same key. A fresh start derives
    the key from [`Adventure.name`][osrlib.crawl.adventure.Adventure.name] unless you pass one. For example,
    `"The Mines of Ash"` becomes `"the-mines-of-ash"`, or `"the-mines-of-ash-2"` if the first key is taken.
    If no usable characters remain, the key is `"adventure"`."""
    opened_round: int = Field(default=0, ge=0)
    """The round when the adventure began. This can be zero even after a hand-off. A
    [`TimeElapsedPattern`][osrlib.crawl.triggers.TimeElapsedPattern] with no `since_flag` counts from it."""
    left_round: int | None = Field(default=None, ge=0)
    """The round when the party left, or `None` while the adventure is being played.
    [`GameSession.hand_off`][osrlib.crawl.session.GameSession.hand_off] sets it on its copy of the state, and
    [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure] clears it when the party is back."""
    concluded_by: str | None = None
    """ID of the first completed quest with
    [`concludes_adventure`][osrlib.crawl.quests.QuestSpec.concludes_adventure], unless another quest wins
    on completion before the party gets home. `None` before completion or if an older save lacks the ID."""
    concluded_round: int | None = Field(default=None, ge=0)
    """Clock round when [`concluded_by`][osrlib.crawl.states.AdventureState.concluded_by] completed,
    or `None` before completion. For an older victory save, this is the saved round."""
    won_round: int | None = Field(default=None, ge=0)
    """Clock round of victory, or `None` while the adventure remains unwon. With
    [`QuestSpec.wins_on`][osrlib.crawl.quests.QuestSpec.wins_on] set to `"return"`, this can be the round
    the party gets home. For an older victory save, this is the saved round."""
    dungeon: DungeonState = Field(default_factory=DungeonState)
    """What play has changed on the adventure's maps, and where the party is. See
    [`GameSession.dungeon_state`][osrlib.crawl.session.GameSession.dungeon_state]."""
    monsters: dict[str, MonsterInstance] = {}
    """Monsters by ID, including defeated ones. See
    [`GameSession.monsters`][osrlib.crawl.session.GameSession.monsters]."""
    npcs: dict[str, Character] = {}
    """NPC adventurers by ID. See [`GameSession.npcs`][osrlib.crawl.session.GameSession.npcs]."""
    flags: dict[str, str | int | bool] = {}
    """The adventure's flags. See [`GameSession.flags`][osrlib.crawl.session.GameSession.flags]."""
    flag_rounds: dict[str, int] = {}
    """The round of each flag's most recent write, keyed by flag. See
    [`GameSession.flag_rounds`][osrlib.crawl.session.GameSession.flag_rounds]."""
    fired_triggers: list[str] = []
    """The ids of the triggers that have fired, in the order they first fired. See
    [`GameSession.fired_triggers`][osrlib.crawl.session.GameSession.fired_triggers]."""
    quests: dict[str, QuestState] = {}
    """The state of every quest, keyed by quest id, in the order the adventure lists them. See
    [`GameSession.quests`][osrlib.crawl.session.GameSession.quests]."""
    journal: list[JournalEntry] = []
    """The journal entries, in the order they were written. See
    [`GameSession.journal`][osrlib.crawl.session.GameSession.journal]."""
    joined_characters: dict[str, str] = {}
    """The member each of the adventure's characters became when they joined, keyed by the character's id. See
    [`GameSession.joined_characters`][osrlib.crawl.session.GameSession.joined_characters]."""
    listener_state: dict[str, dict] = {}
    """Each listener's state, keyed by its `key`. See
    [`GameSession.listener_state`][osrlib.crawl.session.GameSession.listener_state]."""
    alerted_areas: list[str] = []
    """The keyed areas whose monsters have been alerted. See
    [`GameSession.alerted_areas`][osrlib.crawl.session.GameSession.alerted_areas]."""
    heard_areas: list[str] = []
    """The keyed areas the party has heard something in. See
    [`GameSession.heard_areas`][osrlib.crawl.session.GameSession.heard_areas]."""
    odometer_thirds: int = 0
    """How far the party has walked during the current turn, in thirds of a foot. See
    [`GameSession.odometer_thirds`][osrlib.crawl.session.GameSession.odometer_thirds]."""
    wandering_counter: int = 0
    """Turns since the last wandering check. See
    [`GameSession.wandering_counter`][osrlib.crawl.session.GameSession.wandering_counter]."""
    noise_since_check: bool = False
    """Whether the party has made noise since the last wandering check. See
    [`GameSession.noise_since_check`][osrlib.crawl.session.GameSession.noise_since_check]."""
    parked_effects: list[ActiveEffect] = []
    """Effects left on monsters, doors, and cells at hand-off. During play these effects share
    [`PartyState.ledger`][osrlib.crawl.states.PartyState.ledger] with effects on members and this list is empty.
    [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure] runs them through the time the party was away. A state
    with one on a member, or with more than 1,000 on creatures, is refused. Play leaves few or none on creatures,
    because the end of an encounter ends the effects on its creatures."""
    parked_player_effect_ids: dict[str, str] = {}
    """The id the players know each parked effect by, keyed by effect id, taken from
    [`PartyState.player_effect_ids`][osrlib.crawl.states.PartyState.player_effect_ids]."""

    @field_validator("items")
    @classmethod
    def _items_are_foreign(cls, value: tuple[ItemTemplate, ...]) -> tuple[ItemTemplate, ...]:
        # Gear that a plain party brought and dropped has the id it came with.
        return _check_definitions(value, qualified=False)

    @field_validator("fired_triggers", "alerted_areas", "heard_areas")
    @classmethod
    def _refs_are_quick_to_find(cls, value: list[str]) -> list[str]:
        # Index these lists for repeated membership checks during play and view construction.
        return _RefList(value)


def _adventure_state_data(state: AdventureState) -> dict:
    """Return the block as JSON-compatible data, with the listeners' data copied as it is.

    Listener data is opaque. JSON-mode serialization would turn its non-finite floats into nulls.
    """
    data = state.model_dump(mode="json", exclude={"listener_state"})
    data["listener_state"] = copy.deepcopy(state.listener_state)
    return data


# ---------------------------------------------------------------------------- the hand-off


class Handoff(_Model):
    """Copies of the party, towns, and adventure at the end of a game.

    Call [`GameSession.hand_off`][osrlib.crawl.session.GameSession.hand_off] to get these states.
    Editing a copy leaves the original game unchanged. The states omit the seed, random streams, and
    player-handle key but still contain referee information.
    """

    model_config = ConfigDict(frozen=True)

    party_state: PartyState
    """The party, with its clock, counters, and effects. Pass it to
    [`GameSession.new`][osrlib.crawl.session.GameSession.new] as the `party` to start another adventure."""
    setting_state: SettingState
    """Town and region records, including discoveries, piles, and shared flags. Pass this as `setting_state`
    to [`GameSession.new`][osrlib.crawl.session.GameSession.new] to preserve the records. An open trip
    requires this state and the same map."""
    adventure_state: AdventureState
    """The adventure at departure, including [`parked_effects`][osrlib.crawl.states.AdventureState.parked_effects].
    To return, pass this as `adventure_state` to [`GameSession.new`][osrlib.crawl.session.GameSession.new]
    with the original adventure and the current party. Always use the latest hand-off for this key. An older
    copy can pass validation and let the party collect rewards twice. A
    [`Campaign`][osrlib.crawl.campaign.Campaign] tracks the latest state for you."""

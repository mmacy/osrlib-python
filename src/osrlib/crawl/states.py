"""The state of a game: what goes with the party, what its towns remember, and what play has changed in the adventure.

A [`GameSession`][osrlib.crawl.session.GameSession] keeps its state in three blocks, and each piece of state has one
place:

- [`PartyState`][osrlib.crawl.states.PartyState], at `session.party_state`, describes the people and counts time,
  which passes where the people are. While the party is on a trip from town, its
  [`Expedition`][osrlib.crawl.states.Expedition] is there too.
- [`SettingState`][osrlib.crawl.states.SettingState], at `session.setting_state`, has a
  [`TownState`][osrlib.crawl.states.TownState] for each town: who is for hire there, and what the town holds against
  the party.
- [`AdventureState`][osrlib.crawl.states.AdventureState], at `session.adventure_state`, refers to the content and the
  places of one adventure: its dungeons, monsters, flags, triggers, quests, and journal.

What belongs to the playthrough alone, such as the seed, the random streams, the mode, the open encounter and battle,
and the logs, is on the session itself and in none of the blocks.

You rarely need the blocks. The session has an attribute for nearly every field here, such as
[`GameSession.flags`][osrlib.crawl.session.GameSession.flags], which reads and writes the field in its block, and the
attribute's documentation describes the field in full. As with those attributes, read the blocks and don't write to
them. A change you make yourself isn't in the command log, so a replay won't have it.

The other classes are records that the blocks contain: [`DeathRecord`][osrlib.crawl.states.DeathRecord],
[`DefeatedMonsterRecord`][osrlib.crawl.states.DefeatedMonsterRecord],
[`DeprivationState`][osrlib.crawl.states.DeprivationState], [`JournalEntry`][osrlib.crawl.states.JournalEntry],
[`QuestState`][osrlib.crawl.states.QuestState], and [`ObjectiveState`][osrlib.crawl.states.ObjectiveState]. The views
contain them as well.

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

# A trip is open from the moment the party leaves town until its return is paid for.
print(session.party_state.expedition)
# None
session.execute(EnterDungeon(dungeon_id="crypt"))
print(session.party_state.expedition.treasure_snapshot_cp)
# 0

# The session's attributes read the same state.
session.execute(SetFlag(key="gate_raised", value=True))
print(session.flags is session.adventure_state.flags, session.flags)
# True {'gate_raised': True}
```
"""

import re
import unicodedata
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, field_validator, model_validator

from osrlib.core.character import AbilityScoreRolls, Character
from osrlib.core.clock import GameClock
from osrlib.core.effects import EffectsLedger
from osrlib.core.frozen import _Model
from osrlib.core.monsters import IdAllocator, MonsterInstance
from osrlib.crawl._ref_lists import _RefList
from osrlib.crawl.dungeon import DungeonState
from osrlib.crawl.hiring import Applicant, _refuse_shared_applicant_ids
from osrlib.crawl.party import Party

__all__ = [
    "AdventureState",
    "DeathRecord",
    "DefeatedMonsterRecord",
    "DeprivationState",
    "Expedition",
    "JournalEntry",
    "ObjectiveState",
    "PartyState",
    "QuestState",
    "SettingState",
    "TownState",
]


def _adventure_key(name: str) -> str:
    """Return the key an adventure with this name gets: the name as a slug, or `"adventure"` when nothing is left of it.

    `"The Mines of Ash"` becomes `the-mines-of-ash`. An accented letter keeps its base letter, and each other run of
    characters that a key can't have becomes one hyphen. The result always fits `AdventureState.key`.
    """
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9_]+", "-", plain).strip("-_")
    return slug[:40].rstrip("-_") or "adventure"


# ---------------------------------------------------------------------------- the records the blocks contain


class DeathRecord(_Model):
    """When and how one party member died, recorded for the spells that bring the dead back.

    The session writes one into
    [`GameSession.death_records`][osrlib.crawl.session.GameSession.death_records], keyed by
    character id, as soon as a party member dies. The engine reads it when a character casts a
    revival spell. *Neutralize poison* works only when poison was the cause, and only within a window
    measured in rounds. *Raise dead* counts the days since the death.

    The record is frozen. A member who dies again gets a new record, which replaces the old one.
    """

    model_config = ConfigDict(frozen=True)

    round: int
    """Where the clock stood at the death, in rounds since the session began. Both revival windows
    are measured from here."""
    cause: str
    """What killed the character: `"poison"`, `"damage"`, or `"unknown"`.

    It's `"poison"` when the character's [`DeathEvent`][osrlib.core.events.DeathEvent] has `poison`
    set. Every death by poison sets it: a monster's poison, at once or when its onset runs out, a
    sea dragon's spittle, a potion of poison, and a trap whose
    [`TrapEffect.poison`][osrlib.crawl.dungeon.TrapEffect.poison] is set. An effect whose `expiry` is
    `"death"` kills by poison only when its [`kind`][osrlib.core.effects.EffectDefinition.kind]
    contains `poison`. A failed save versus death
    alone never makes it `"poison"`, because that save covers death ray as well. For any other
    death, the session reads the events of the command that killed the character, up to the death.
    It's `"damage"` when the character took damage after their last failed saving throw among them, and
    `"unknown"` otherwise, as for *finger of death*. Only *neutralize poison* treats `"poison"`
    differently from the other causes."""


class JournalEntry(_Model):
    """One entry in the party's journal: a line of the adventure's story, with the time it was written.

    [`AddJournalEntry`][osrlib.crawl.commands.AddJournalEntry] writes entries. So do the quest
    commands, like [`ActivateQuest`][osrlib.crawl.commands.ActivateQuest], which add the
    adventure's text for each step of a quest. Read the journal from
    [`PlayerView.journal`][osrlib.crawl.views.PlayerView.journal], a tuple of these in the order
    they were written.

    Entries are appended and never changed. Each one records the clock at the moment it's written,
    so you can show when it happened from the view alone, and a save made without its
    event log still has the time of every entry.
    """

    model_config = ConfigDict(frozen=True)

    text: str = Field(min_length=1)
    """The entry's text, from your code or from the adventure document. osrlib never writes it,
    and it's never empty."""
    rounds: int = Field(ge=0)
    """Where the clock stood when the entry was appended, in rounds since the session began."""
    speaker: str | None = Field(default=None, min_length=1)
    """Who speaks the line, such as `"Sister Halda"`, or `None`. A quest's line has the speaker of the quest's or the
    objective's narrative block, and a trigger's line has the trigger's. The players read it beside the text. It's also
    `None` on an entry loaded from a save written before the field existed."""


class ObjectiveState(_Model):
    """One objective's state in play: whether the party may see it, and whether it's done.

    The session creates one for each objective in the adventure and stores them in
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
    """One quest's state in play: where it stands, and where each of its objectives stands.

    The session creates one for each quest in the adventure and stores them in
    [`GameSession.quests`][osrlib.crawl.session.GameSession.quests], keyed by quest id. Only the
    quest commands change them: [`ActivateQuest`][osrlib.crawl.commands.ActivateQuest],
    [`RevealObjective`][osrlib.crawl.commands.RevealObjective],
    [`CompleteObjective`][osrlib.crawl.commands.CompleteObjective],
    [`CompleteQuest`][osrlib.crawl.commands.CompleteQuest], and
    [`FailQuest`][osrlib.crawl.commands.FailQuest]. So a replay of the command log
    rebuilds them exactly.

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
    """One defeated creature, kept until the session awards its experience.

    When an encounter ends, the session appends one for each defeated creature to
    [`GameSession.defeated_monsters`][osrlib.crawl.session.GameSession.defeated_monsters].
    [`GameSession.award_adventure_xp`][osrlib.crawl.session.GameSession.award_adventure_xp]
    adds up their `xp` and clears the list when the party returns to town. Under a ruleset that
    awards experience immediately, the session awards it and clears the list at the end of each
    encounter instead.

    Its fields contain the same facts as
    [`MonsterDefeatedEvent`][osrlib.crawl.events.MonsterDefeatedEvent].
    """

    model_config = ConfigDict(frozen=True)

    monster_id: str
    """The session id of the creature that was defeated."""
    template_id: str
    """What it was: a monster catalog id, or `"npc:<class id>"` for an NPC adventurer."""
    outcome: str
    """How it went out: `"slain"` or `"routed"`. Both count as defeated for the award."""
    xp: int
    """What it's worth in experience points."""


class DeprivationState(_Model):
    """How long one member has gone without food and without water.

    The session stores these in
    [`GameSession.deprivation`][osrlib.crawl.session.GameSession.deprivation]. Each time the clock
    passes into a new game day, the session updates one for each living member, and creates it on that
    member's first day. A day the member eats resets `food_days` to zero, and a day without food
    adds one. Water works the same way for `water_days`. Whether the counts bring a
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
        """Return the worse of the two counts, which is the count the penalties depend on.

        The two counts don't stack: going without both food and water is as bad as going without the
        worse of them, not twice as bad.

        Returns:
            The larger of `food_days` and `water_days`.
        """
        return max(self.food_days, self.water_days)


# ---------------------------------------------------------------------------- the blocks


class Expedition(_Model):
    """One trip from town to a dungeon and back: what the party set out with, and what it has won and paid since.

    It's [`PartyState.expedition`][osrlib.crawl.states.PartyState.expedition] while the trip is open.
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] opens it, through
    [`GameSession.snapshot_treasure`][osrlib.crawl.session.GameSession.snapshot_treasure], and
    [`TravelToTown`][osrlib.crawl.commands.TravelToTown] works out the experience award and the retainers' shares from
    it and closes it.

    A party that a referee's [`PlaceParty`][osrlib.crawl.commands.PlaceParty] moves from town into a dungeon has no trip
    open, and the treasure it finds earns nothing. Its first defeated monster opens a trip with no treasure snapshot, so
    that the return to town still pays for the monsters.
    """

    model_config = ConfigDict(validate_assignment=True)

    treasure_snapshot_cp: int | None = None
    """What the party's treasure was worth when it left town, in copper pieces, or `None` for a trip that counts only
    defeated monsters. See [`GameSession.treasure_snapshot_cp`][osrlib.crawl.session.GameSession.treasure_snapshot_cp].
    """
    treasure_baselines_cp: dict[str, Annotated[int, Field(ge=0)]] = {}
    """What each member brought on the trip, in copper pieces, keyed by member id. See
    [`GameSession.treasure_baselines_cp`][osrlib.crawl.session.GameSession.treasure_baselines_cp]."""
    wages_cp: int = Field(default=0, ge=0)
    """The retainers' wages the party has paid on the trip, in copper pieces. See
    [`GameSession.adventure_wages_cp`][osrlib.crawl.session.GameSession.adventure_wages_cp]."""
    defeated_monsters: list[DefeatedMonsterRecord] = []
    """The creatures defeated since the last award, in the order they fell. See
    [`GameSession.defeated_monsters`][osrlib.crawl.session.GameSession.defeated_monsters]."""


class PartyState(_Model):
    """Everything that goes where the party goes: the people, what's on them, and the time that has passed for them.

    Read it from `session.party_state`. The clock and the id counters are here because days, durations, and ids belong
    to the party's whole life and not to one adventure.
    """

    model_config = ConfigDict(validate_assignment=True)

    party: Party
    """The party, in marching order. See [`GameSession.party`][osrlib.crawl.session.GameSession.party]."""
    clock: GameClock = Field(default_factory=GameClock)
    """The game clock. See [`GameSession.clock`][osrlib.crawl.session.GameSession.clock]."""
    start_hour: int = Field(default=8, ge=0, le=23)
    """The hour of the day at round 0, from 0 to 23. The session sets it from
    [`Adventure.start_hour`][osrlib.crawl.adventure.Adventure.start_hour] when the clock starts, and
    [`GameSession.hour`][osrlib.crawl.session.GameSession.hour] is worked out from it and the clock."""
    allocator: IdAllocator = Field(default_factory=IdAllocator)
    """The source of session ids. See [`GameSession.allocator`][osrlib.crawl.session.GameSession.allocator]."""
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
    """Each member's bad reputation as an employer, keyed by member id: -1 or -2. A member with no entry has none. It's
    here and not in the town because a bad reputation follows the employer. See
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
    """How many whole game days of food and water the session has charged the party for. It equals the clock's day
    whenever no command is running."""
    expedition: Expedition | None = None
    """The trip under way, or `None` when none is open."""


class TownState(_Model):
    """What one town remembers: who is for hire there, and whether the party gave offence.

    Read it from [`SettingState.towns`][osrlib.crawl.states.SettingState.towns]. For the applicants, the ill will, and
    the members' reputations together, read [`GameSession.hiring`][osrlib.crawl.session.GameSession.hiring].
    """

    model_config = ConfigDict(validate_assignment=True)

    applicants: list[Applicant] = []
    """The people the party can make an offer to now. No two share an id. See
    [`HiringState.applicants`][osrlib.crawl.hiring.HiringState.applicants]."""
    ill_will: bool = False
    """Whether an applicant in this town has answered an offer with ill will, which gives every later hiring roll in the
    town a penalty of 1. See [`HiringState.ill_will`][osrlib.crawl.hiring.HiringState.ill_will]."""
    departed_candidates: list[str] = []
    """The id of each named candidate who is no longer for hire. See
    [`HiringState.departed_candidates`][osrlib.crawl.hiring.HiringState.departed_candidates]."""
    recruit: AbilityScoreRolls | None = None
    """The ability scores of the recruit waiting in town, or `None` when nobody is waiting. See
    [`GameSession.town_recruit`][osrlib.crawl.session.GameSession.town_recruit]."""

    @model_validator(mode="after")
    def _applicant_ids_are_unique(self) -> TownState:
        _refuse_shared_applicant_ids(self.applicants)
        return self


class SettingState(_Model):
    """What the world outside the dungeons remembers. Read it from `session.setting_state`."""

    model_config = ConfigDict(validate_assignment=True)

    towns: dict[Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")], TownState] = {}
    """What each town remembers, keyed by the [`key`][osrlib.crawl.states.AdventureState.key] of the adventure the town
    belongs to. A session has the one town of its adventure."""


class AdventureState(_Model):
    """What play has changed in one adventure: its dungeons, its creatures, and how far its story has got.

    Read it from `session.adventure_state`. Everything in it refers to the adventure's content or to its places, and the
    adventure itself never changes.
    """

    model_config = ConfigDict(validate_assignment=True, validate_default=True)

    key: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")
    """The short name for the adventure, such as `"mines"`: 1 to 40 lowercase letters, digits, hyphens, and underscores,
    with a letter or a digit first. The session makes it from the adventure's
    [`name`][osrlib.crawl.adventure.Adventure.name]."""
    dungeon: DungeonState = Field(default_factory=DungeonState)
    """What play has changed on the adventure's maps, and where the party is. See
    [`GameSession.dungeon_state`][osrlib.crawl.session.GameSession.dungeon_state]."""
    monsters: dict[str, MonsterInstance] = {}
    """The live monsters, keyed by id. See [`GameSession.monsters`][osrlib.crawl.session.GameSession.monsters]."""
    npcs: dict[str, Character] = {}
    """The live NPC adventurers, keyed by id. See [`GameSession.npcs`][osrlib.crawl.session.GameSession.npcs]."""
    flags: dict[str, str | int | bool] = {}
    """The session flags. See [`GameSession.flags`][osrlib.crawl.session.GameSession.flags]."""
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

    @field_validator("fired_triggers", "alerted_areas", "heard_areas")
    @classmethod
    def _refs_are_quick_to_find(cls, value: list[str]) -> list[str]:
        # Every trigger and area asks whether it's in one of these, so each is quick to search.
        return _RefList(value)

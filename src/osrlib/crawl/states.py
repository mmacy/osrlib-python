"""The records a game's state is made of.

A [`GameSession`][osrlib.crawl.session.GameSession] stores these, and you read them from a view rather than build them:
[`DeathRecord`][osrlib.crawl.states.DeathRecord],
[`DefeatedMonsterRecord`][osrlib.crawl.states.DefeatedMonsterRecord],
[`DeprivationState`][osrlib.crawl.states.DeprivationState], [`JournalEntry`][osrlib.crawl.states.JournalEntry],
[`QuestState`][osrlib.crawl.states.QuestState], and [`ObjectiveState`][osrlib.crawl.states.ObjectiveState].
"""

from typing import Literal

from pydantic import ConfigDict, Field

from osrlib.core.frozen import _Model

__all__ = [
    "DeathRecord",
    "DefeatedMonsterRecord",
    "DeprivationState",
    "JournalEntry",
    "ObjectiveState",
    "QuestState",
]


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

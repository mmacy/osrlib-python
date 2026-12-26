"""The listener that plays an adventure's triggers and quests.

[`Interpreter`][osrlib.crawl.interpreter.Interpreter] turns the triggers and quests written
in an adventure document into things that happen in play. A trigger makes something happen
when the party does something, like setting a flag when it enters a dungeon. A quest is a
task with objectives that the party completes in play.

The interpreter reads the `triggers` and `quests` of the
[`Adventure`][osrlib.crawl.adventure.Adventure] the session is playing. It's an ordinary
listener, which you register with
[`GameSession.register_listener`][osrlib.crawl.session.GameSession.register_listener]. It
checks the events of every accepted command against the adventure's
[`TriggerSpec`][osrlib.crawl.triggers.TriggerSpec]s and
[`QuestSpec`][osrlib.crawl.quests.QuestSpec]s. It acts by
executing ordinary referee commands, each one with its `source` set to the trigger or quest
it acted for. What it does appears in the command's events as
[`TriggerFiredEvent`][osrlib.crawl.events.TriggerFiredEvent],
[`JournalEntryAddedEvent`][osrlib.crawl.events.JournalEntryAddedEvent],
[`QuestActivatedEvent`][osrlib.crawl.events.QuestActivatedEvent],
[`ObjectiveRevealedEvent`][osrlib.crawl.events.ObjectiveRevealedEvent],
[`ObjectiveCompletedEvent`][osrlib.crawl.events.ObjectiveCompletedEvent],
[`QuestCompletedEvent`][osrlib.crawl.events.QuestCompletedEvent],
[`QuestFailedEvent`][osrlib.crawl.events.QuestFailedEvent],
[`AdventureCompletedEvent`][osrlib.crawl.events.AdventureCompletedEvent], and
[`NoteRecordedEvent`][osrlib.crawl.events.NoteRecordedEvent], plus the events that the
consequences and rewards emit.

Acting only through commands keeps the game replayable. The interpreter returns no events and
stores nothing between commands, so a replay, which runs with no listeners at all, rebuilds the
same game by executing the same command log again. Every effect a trigger or a quest has is a
command in that log, and each of those commands has a `source` field that refers to the trigger
or quest that issued it, like `"trigger:the-door-shuts"`.

Write your own listener instead when you want something that triggers and quests can't
express. The guide
[Listeners and flags](https://mmacy.github.io/osrlib-python/guides/listeners-and-flags/)
covers the listener contract, and
[Gates, triggers, and quests](https://mmacy.github.io/osrlib-python/guides/gates-triggers-quests/)
covers what this one plays.
"""

from collections.abc import Sequence
from typing import NamedTuple

from osrlib.core.events import DeathEvent, Event
from osrlib.crawl._creation_budget import _CreationBudget
from osrlib.crawl.commands import (
    ActivateQuest,
    AddJournalEntry,
    Command,
    CommandResult,
    CompleteObjective,
    CompleteQuest,
    FailQuest,
    MarkTriggerFired,
    RecordNote,
    RevealObjective,
    RollDice,
)
from osrlib.crawl.encounter import _creature_template_id
from osrlib.crawl.events import (
    DawnDuskEvent,
    DiceRolledEvent,
    EncounterEndedEvent,
    EncounterStartedEvent,
    FeatureUsedEvent,
    FlagSetEvent,
    HexReachedEvent,
    ItemAcquiredEvent,
    LocationEnteredEvent,
    MemberAddedEvent,
    MemberRemovedEvent,
    MonsterDefeatedEvent,
    ParleyAnsweredEvent,
    StanceChangedEvent,
    TimeElapsedEvent,
    TreasureSoldEvent,
)
from osrlib.crawl.gates import ConditionSpec, flag_values_equal
from osrlib.crawl.narrative import _speaker
from osrlib.crawl.quests import QuestSpec, TriggerClause
from osrlib.crawl.session import GameSession, _issue_authored
from osrlib.crawl.states import QuestState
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

__all__ = [
    "Interpreter",
]

_MAX_ISSUED = 1_000
"""The most commands the interpreter issues while it handles one command it didn't issue itself, notes included.

No fixture adventure or example application makes it issue more than 12 for one command, so the limit is far above
play. It keeps a document whose triggers feed each other from running a command for minutes: two
repeatable triggers with ten consequences each that set each other's flag issued 222,222 commands for one command
without it."""

_MAX_MATCH_DEPTH = 4
"""The deepest events a firing or a quest advancement still acts on. The events of a
player's command are depth 0, and what a firing or a quest advancement issues is one
level deeper than the event that caused it, so an event deeper than this is evaluated
and then recorded as a note instead of being acted on."""


class _Owner(NamedTuple):
    """Whoever the interpreter is acting for: its command stamp and its note label.

    One definition of both forms, shared by triggers and quests, so the stamp on a
    command and the subject of a note can never disagree about who acted.
    """

    kind: str
    """`"trigger"` or `"quest"`."""

    id: str
    """The authored id of that trigger or quest."""

    @property
    def stamp(self) -> str:
        """The `source` on every command this owner causes: `trigger:{id}`, `quest:{id}`."""
        return f"{self.kind}:{self.id}"

    @property
    def label(self) -> str:
        """How a note refers to the owner: `trigger lever-east`, `quest the-idol`."""
        return f"{self.kind} {self.id}"


def _matches_area_entered(pattern: AreaEnteredPattern, event: Event) -> bool:
    """The party entered that area, on that level, of that dungeon."""
    return (
        isinstance(event, LocationEnteredEvent)
        and event.location_kind == "area"
        and event.dungeon_id == pattern.dungeon_id
        and event.level_number == pattern.level_number
        and event.location_id == pattern.area_id
    )


def _matches_level_entered(pattern: LevelEnteredPattern, event: Event) -> bool:
    """The party arrived on that level of that dungeon, by stair or by dungeon entry.

    The engine reports only the coarsest boundary a crossing passed, so a party coming in
    from town gets a dungeon entry and never a level entry beneath it. Both kinds match here:
    arriving on a level is arriving on it however the party got there.
    """
    return (
        isinstance(event, LocationEnteredEvent)
        and event.location_kind in ("level", "dungeon")
        and event.location_id == pattern.dungeon_id
        and event.level_number == pattern.level_number
    )


def _matches_dungeon_entered(pattern: DungeonEnteredPattern, event: Event) -> bool:
    """The party crossed into that dungeon."""
    return (
        isinstance(event, LocationEnteredEvent)
        and event.location_kind == "dungeon"
        and event.location_id == pattern.dungeon_id
    )


def _matches_town_entered(pattern: TownEnteredPattern, event: Event, session: GameSession) -> bool:
    """The party arrived in that town, whether it walked there or a referee put it there.

    Without a map there's one town, and every arrival names it `town`.
    """
    town_id = pattern.town_id or session._home_id or "town"
    return isinstance(event, LocationEnteredEvent) and event.location_kind == "town" and event.location_id == town_id


def _matches_hex_entered(pattern: HexEnteredPattern, event: Event) -> bool:
    """The party truly came to that hex, wherever it believes it is."""
    return isinstance(event, HexReachedEvent) and event.at == pattern.at


def _matches_feature_used(pattern: FeatureUsedPattern, event: Event, session: GameSession) -> bool:
    """The party worked that feature, on that level, of that dungeon, by that use when the pattern names one.

    A pattern and an event for a feature of a town both have `None` for the dungeon and the level.
    """
    town_id = (pattern.town_id or session._home_id) if pattern.dungeon_id is None else None
    return (
        isinstance(event, FeatureUsedEvent)
        and event.dungeon_id == pattern.dungeon_id
        and event.level_number == pattern.level_number
        and event.town_id == town_id
        and event.feature_id == pattern.feature_id
        and (pattern.use_id is None or event.use_id == pattern.use_id)
    )


def _matches_item_acquired(pattern: ItemAcquiredPattern, event: Event, session: GameSession) -> bool:
    """A member acquired an item with that catalog id, or a valuable with that authored id.

    The acquisition event reports mundane items by catalog id and magic items by their
    session-scoped instance id, so a magic id matches by resolving the instance
    against the inventory it was just added to. The event carries each valuable's authored id itself, so a valuable
    matches on the event alone, even when a consequence earlier in the batch has taken the piece away.
    """
    if not isinstance(event, ItemAcquiredEvent):
        return False
    if pattern.item_id in session.valuable_ids:
        # An authored valuable id names the valuable alone, never an item with the same catalog id.
        return pattern.item_id in event.valuable_authored_ids.values()
    if pattern.item_id in event.item_ids:
        return True
    try:
        member = session.member(event.character_id)
    except ValueError:
        return False
    for acquired_id in event.item_ids:
        instance = member.inventory.magic_item(acquired_id)
        if instance is not None and instance.template_id == pattern.item_id:
            return True
    return False


def _matches_treasure_sold(pattern: TreasureSoldPattern, event: Event) -> bool:
    """The party sold the valuable with that authored id, which the event has because the piece has left the party."""
    return isinstance(event, TreasureSoldEvent) and pattern.item_id in event.valuable_authored_ids.values()


def _matches_monster_defeated(pattern: MonsterDefeatedPattern, event: Event) -> bool:
    """A monster of that template was defeated, with the pattern's outcome when it names one."""
    return (
        isinstance(event, MonsterDefeatedEvent)
        and event.template_id == pattern.template_id
        and (pattern.outcome is None or event.outcome == pattern.outcome)
    )


def _matches_flag_set(pattern: FlagSetPattern, event: Event) -> bool:
    """That flag was written, with that value or with any value at all.

    The comparison is against the value the write set, not the value the flag has now. A trigger
    reacts to the write, and a consequence earlier in the same batch may already have written
    the key again.
    """
    if not isinstance(event, FlagSetEvent) or event.key != pattern.key:
        return False
    return pattern.value is None or flag_values_equal(event.value, pattern.value)


def _matches_dawn_dusk(pattern: DawnDuskPattern, event: Event) -> bool:
    """The clock reached that moment of the day, wherever the party was."""
    return isinstance(event, DawnDuskEvent) and event.moment == pattern.moment


def _matches_time_elapsed(pattern: TimeElapsedPattern, event: Event) -> bool:
    """The clock reached a mark of that count: the first, or any when the pattern repeats.

    The event carries the count and the mark it ends, so the match reads neither the clock nor the flag's round, which
    a later command in the batch may already have moved. A mark missed while the party was away says which of the two
    kinds of pattern it's for.
    """
    if not isinstance(event, TimeElapsedEvent):
        return False
    if (event.turns, event.since_flag) != (pattern.turns, pattern.since_flag):
        return False
    if event.missed_for is not None:
        return pattern.repeats == (event.missed_for == "repeating")
    return pattern.repeats or event.occurrence == 1


def _holds_template(template_id: str | None, monster_ids: Sequence[str], session: GameSession) -> bool:
    """Whether the event's creatures include one of that template, or any creature at all when it names none.

    Each id resolves through the session, whose monster table keeps a creature after its encounter closes. A monster
    counts by its own template, a disguise notwithstanding, and an NPC adventurer as `npc:<class_id>`, the id its
    defeat records. An id that no longer resolves matches nothing.
    """
    if template_id is None:
        return True
    creatures = (session.combatant(monster_id) for monster_id in monster_ids)
    return any(creature is not None and _creature_template_id(creature) == template_id for creature in creatures)


def _matches_encounter_started(pattern: EncounterStartedPattern, event: Event, session: GameSession) -> bool:
    """An encounter opened, holding a creature of that template when the pattern names one."""
    return isinstance(event, EncounterStartedEvent) and _holds_template(pattern.template_id, event.monster_ids, session)


def _matches_parley_answered(pattern: ParleyAnsweredPattern, event: Event, session: GameSession) -> bool:
    """The monsters answered a parley, with that stance and of that template when the pattern names them."""
    return (
        isinstance(event, ParleyAnsweredEvent)
        and (pattern.stance is None or event.stance == pattern.stance)
        and _holds_template(pattern.template_id, event.monster_ids, session)
    )


def _matches_stance_changed(pattern: StanceChangedPattern, event: Event, session: GameSession) -> bool:
    """The stance changed, to that stance, for that cause, and of that template when the pattern names them."""
    return (
        isinstance(event, StanceChangedEvent)
        and (pattern.stance is None or event.stance == pattern.stance)
        and (pattern.cause is None or event.cause == pattern.cause)
        and _holds_template(pattern.template_id, event.monster_ids, session)
    )


def _matches_encounter_ended(pattern: EncounterEndedPattern, event: Event, session: GameSession) -> bool:
    """An encounter ended, with that outcome and holding a creature of that template when the pattern names them."""
    return (
        isinstance(event, EncounterEndedEvent)
        and (pattern.outcome is None or event.outcome == pattern.outcome)
        and _holds_template(pattern.template_id, event.monster_ids, session)
    )


def _is_character(character_ref: str | None, member_id: str, session: GameSession) -> bool:
    """Whether the member is the one that adventure character became when they joined, or any member for `None`.

    The session keeps the record of who each character became after the member leaves, so the answer doesn't depend
    on who is in the party when the interpreter reads the event.
    """
    return character_ref is None or session.joined_characters.get(character_ref) == member_id


def _matches_member_joined(pattern: MemberJoinedPattern, event: Event, session: GameSession) -> bool:
    """A member joined the party, of that kind and as that character when the pattern names them.

    Somebody who comes back after a stay in town doesn't count, or the players could collect what a trigger gives a
    newcomer as often as they like.
    """
    return (
        isinstance(event, MemberAddedEvent)
        and not event.returned
        and (pattern.kind is None or event.kind is pattern.kind)
        and _is_character(pattern.character_ref, event.character_id, session)
    )


def _matches_member_left(pattern: MemberLeftPattern, event: Event, session: GameSession) -> bool:
    """A member left the party, for that reason and as that character when the pattern names them."""
    return (
        isinstance(event, MemberRemovedEvent)
        and (pattern.reason is None or event.reason is pattern.reason)
        and _is_character(pattern.character_ref, event.character_id, session)
    )


def _matches_member_died(pattern: MemberDiedPattern, event: Event, session: GameSession) -> bool:
    """A party member died, as that character when the pattern names one.

    A death event names any creature, so the one a pattern for any member matches is the one whose target is
    neither a monster nor an NPC adventurer, both of which the session keeps after their encounter closes. The
    second death event of a creature that fire or acid destroys for good is a monster's alone.
    """
    if not isinstance(event, DeathEvent) or event.code != "combat.death.died":
        return False
    if pattern.character_ref is not None:
        return session.joined_characters.get(pattern.character_ref) == event.target_id
    return event.target_id not in session.monsters and event.target_id not in session.npcs


def _actor(event: Event) -> str | None:
    """The member that `@actor` stands for: the one who did what a trigger matched, or `None` when nobody did."""
    if isinstance(event, FeatureUsedEvent | ItemAcquiredEvent | ParleyAnsweredEvent | MemberAddedEvent):
        return event.character_id
    return None


def _matches(pattern: TriggerPattern, event: Event, session: GameSession) -> bool:
    """Whether one event satisfies one authored pattern.

    Matching reads the event's facts and never the party's current position: a
    consequence can relocate the party mid-batch, while an event still describes the
    moment it was emitted. For the same reason an encounter pattern never reads
    `session.encounter`: by the time the interpreter reads a command's events, the
    encounter an event describes can have closed, and another can have opened.

    Raises:
        TypeError: If the pattern is of no class this function knows, which only a
            member added to `TriggerPattern` without a branch here can be.
    """
    if isinstance(pattern, AreaEnteredPattern):
        return _matches_area_entered(pattern, event)
    if isinstance(pattern, LevelEnteredPattern):
        return _matches_level_entered(pattern, event)
    if isinstance(pattern, DungeonEnteredPattern):
        return _matches_dungeon_entered(pattern, event)
    if isinstance(pattern, TownEnteredPattern):
        return _matches_town_entered(pattern, event, session)
    if isinstance(pattern, HexEnteredPattern):
        return _matches_hex_entered(pattern, event)
    if isinstance(pattern, FeatureUsedPattern):
        return _matches_feature_used(pattern, event, session)
    if isinstance(pattern, ItemAcquiredPattern):
        return _matches_item_acquired(pattern, event, session)
    if isinstance(pattern, TreasureSoldPattern):
        return _matches_treasure_sold(pattern, event)
    if isinstance(pattern, MonsterDefeatedPattern):
        return _matches_monster_defeated(pattern, event)
    if isinstance(pattern, DawnDuskPattern):
        return _matches_dawn_dusk(pattern, event)
    if isinstance(pattern, TimeElapsedPattern):
        return _matches_time_elapsed(pattern, event)
    if isinstance(pattern, FlagSetPattern):
        return _matches_flag_set(pattern, event)
    if isinstance(pattern, EncounterStartedPattern):
        return _matches_encounter_started(pattern, event, session)
    if isinstance(pattern, ParleyAnsweredPattern):
        return _matches_parley_answered(pattern, event, session)
    if isinstance(pattern, StanceChangedPattern):
        return _matches_stance_changed(pattern, event, session)
    if isinstance(pattern, EncounterEndedPattern):
        return _matches_encounter_ended(pattern, event, session)
    if isinstance(pattern, MemberJoinedPattern):
        return _matches_member_joined(pattern, event, session)
    if isinstance(pattern, MemberLeftPattern):
        return _matches_member_left(pattern, event, session)
    if isinstance(pattern, MemberDiedPattern):
        return _matches_member_died(pattern, event, session)
    raise TypeError(f"no matcher for the pattern {type(pattern).__name__}")


class Interpreter:
    """Plays an adventure's triggers and quests by executing referee commands.

    Register one, once, on a session that has already been built:

    ```{.python .no-run}
    session.register_listener(Interpreter(session))
    ```

    Register it again on a session restored from a save, because listeners are code and a save
    contains only data. There's no state to restore: the interpreter's entry in `listener_state` is
    empty and stays empty for the life of the session.

    For each accepted command, the interpreter goes through the command's events in the order
    they happened. For each event, it checks the adventure's triggers in the order the
    adventure lists them, and then its quests in the same way.

    A trigger matches an event when all of these are true:

    - Its pattern fits the event.
    - It hasn't fired yet, or it's `repeatable`.
    - Every one of its conditions holds against the session's state at that moment.
    - When it has a [`chance_in_six`][osrlib.crawl.triggers.TriggerSpec.chance_in_six], a d6 rolls equal to or under
      it. The interpreter rolls only after every other test has passed and the depth limit below lets it act, by
      executing [`RollDice`][osrlib.crawl.commands.RollDice] with `"1d6"` and `source="trigger:{id}"`. A higher roll
      leaves the trigger unfired and records no note.

    A trigger that matches fires at once, before the next trigger is checked. So a later
    trigger's conditions are checked against what an earlier firing has already changed.

    A firing executes these commands, each with `source="trigger:{id}"`:

    1. [`MarkTriggerFired`][osrlib.crawl.commands.MarkTriggerFired], with the narrative's
       `fired` text. It comes first, so a trigger that fires only once can't fire again on the
       events of its consequences.
    2. The consequences, in the order the trigger lists them. The interpreter replaces the
       selectors `@party`, `@first`, `@actor`, `@carrier`, and `@retainers` with the ids of the
       members they select, so the log records real character ids and a replay matches.
    3. [`AddJournalEntry`][osrlib.crawl.commands.AddJournalEntry] with the narrative's
       `journal` text, when it has one. It comes last, so the entry records the clock time
       after the consequences.

    A quest clause ([`TriggerClause`][osrlib.crawl.quests.TriggerClause]) matches an event the
    same way a trigger does, with the same patterns and conditions. For a quest, the interpreter
    executes these commands, each with `source="quest:{id}"`, and checks the quest in this order:

    1. For an inactive quest whose activation clause matches, the interpreter executes
       [`ActivateQuest`][osrlib.crawl.commands.ActivateQuest], and the check goes on to the
       failure clause and the objectives of the quest it just activated. The same event that
       starts a quest can fail it or complete an objective in it.
    2. For an active quest whose failure clause matches, the interpreter executes
       [`FailQuest`][osrlib.crawl.commands.FailQuest] and checks nothing more of the quest. The
       failure clause comes before the objectives, so when one event matches both, the quest
       fails and the objective doesn't complete, even when it was the last one.
    3. The objectives of an active quest are checked in the order the quest lists them. For a
       hidden objective that hasn't been revealed or completed, the interpreter executes
       [`RevealObjective`][osrlib.crawl.commands.RevealObjective] when its `reveal_when`
       matches. For an incomplete objective, it executes
       [`CompleteObjective`][osrlib.crawl.commands.CompleteObjective] when its `when` matches.
       An objective that's completed before it's revealed doesn't need a reveal, because
       completing an objective reveals it.
    4. As soon as an objective completes, the quest's completion rule (`all` or `any`) is
       checked against the objectives' state. When the rule holds, the interpreter executes
       [`CompleteQuest`][osrlib.crawl.commands.CompleteQuest], followed by the rewards in the
       order the quest lists them, with selectors replaced as they are for a trigger's
       consequences. If the party wins on completion, the rewards run in `victory`.
       The interpreter drops any reward illegal there, such as spawning monsters, and records a note.
       With [`QuestSpec.wins_on`][osrlib.crawl.quests.QuestSpec.wins_on] set to `"return"`, a
       [`PlaceParty`][osrlib.crawl.commands.PlaceParty] reward can bring the party home and
       end the trip in one step with `ends_expedition=True`.
       During combat that reward waits until no encounter is open.

    Each check runs against the state the earlier commands left. A flag an earlier firing set can
    satisfy a later clause's condition for the same event, and a quest completed or failed earlier in
    the check stays that way for everything after it. So when a command emits one event that completes
    a quest and a later one that matches its failure clause, the quest is completed.

    The interpreter doesn't check a completed or failed quest again, so an objective that's still
    incomplete when its quest completes or fails stays incomplete.

    The interpreter doesn't follow up on quest commands you execute yourself. It checks
    the completion rule only after a completion it issued, and no pattern matches the quest
    events, so if you complete the last objective yourself, complete the quest yourself too. For
    the same reason, the interpreter issues no rewards for a
    [`CompleteQuest`][osrlib.crawl.commands.CompleteQuest] command you execute. Set the
    command's `grant_rewards` to have the session pay them in the same way. A replay executes
    the reward commands the interpreter issued, and a `CompleteQuest` with `grant_rewards`
    pays its rewards again.

    When a command fails, the interpreter drops it, goes on with the others, and records why
    in a [`RecordNote`][osrlib.crawl.commands.RecordNote]. The note gives the trigger or
    quest, the dropped command's position and type, and the rejection code. These are some
    commands it drops:

    - A [`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty] while an encounter is already
      open.
    - A grant to a character who isn't in the party.
    - A [`RemoveCoins`][osrlib.crawl.commands.RemoveCoins] toll that the first living member
      can't pay.
    - A command whose selector selects nobody, like `@carrier` when no living member carries
      the item. Its note gives that reason instead of a rejection code. A
      [`CheckLoyalty`][osrlib.crawl.commands.CheckLoyalty] is the exception: `@retainers` in a
      party with no retainer who can check runs nothing and records no note, because an
      adventure can't know whether a party has hired anyone.

    If the party dies partway through and the session ends, the remaining commands are
    accepted or dropped by the ordinary rules of the `game_over` mode.

    A chain of reactions has a limit. The events of the command you execute are at depth 0,
    and the events of each command the interpreter executes are one level deeper than the
    event that caused it. For an event at depth five or deeper, the interpreter issues
    nothing. It records a note for each command it would have issued instead, and changes no
    state, so a trigger that fires only once can still fire on a later event.

    A chain of reactions also has a size limit. For one command you execute, the interpreter
    issues at most 1,000 commands, its notes included. Every command issued before the limit
    stands. At the limit it records one note, like `trigger a: set_flag not issued, the
    interpreter issued 1000 commands for one command, the limit`, and issues nothing more for
    that command. A trigger whose firing the limit held back hasn't fired, so a trigger that
    fires only once can still fire on a later command. No adventure osrlib ships makes the
    interpreter issue more than 12 commands for one command, so only a document whose triggers
    feed each other reaches the limit. A rest of several days has this limit for each day.

    What the commands create has a limit as well. For one command you execute, however many days
    it covers, they create at most 1,000 monsters and NPC adventurers and grant at most 10,000
    items. A command counts for the most it can create, such as the highest total of its dice, and
    one that could pass the limit is held back whole: it rolls nothing and changes nothing. So is
    each later one that creates the same thing. The interpreter records one note, like `trigger a:
    spawn_monsters not issued, it could take the monsters that the adventure creates for one
    command past 1000, the limit`, and still issues the commands that create nothing. A command
    that you or the referee execute doesn't count.

    It returns no events, because the commands it executed already logged everything it
    caused, and it stores nothing between commands. Read what a trigger or a quest did from
    the command log, the journal, `session.fired_triggers`, and `session.quests`, all of
    which a replay rebuilds.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import EnterDungeon, SetFlag
        from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
        from osrlib.crawl.interpreter import Interpreter
        from osrlib.crawl.narrative import NarrativeBlock
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession
        from osrlib.crawl.triggers import DungeonEnteredPattern, TriggerSpec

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
        door_shuts = TriggerSpec(
            id="the-door-shuts",
            when=DungeonEnteredPattern(dungeon_id="crypt"),
            consequences=(SetFlag(key="crypt.entered", value=True),),
            narrative=NarrativeBlock(
                fired="The door shuts behind the party.",
                journal="The crypt door shut behind us.",
            ),
        )
        adventure = Adventure(
            name="A First Delve",
            town=TownSpec(name="Startingdale"),
            dungeons=(crypt,),
            triggers=(door_shuts,),
        )
        session = GameSession.new(Party(members=[hero.character]), adventure, seed=7)
        session.register_listener(Interpreter(session))
        session.execute(EnterDungeon(dungeon_id="crypt"))

        print(session.fired_triggers)
        # ['the-door-shuts']
        print(session.flags)
        # {'crypt.entered': True}
        print([entry.text for entry in session.journal])
        # ['The crypt door shut behind us.']
        ```
    """

    key = "osrlib.interpreter"
    """The key of this listener's entry in the session's `listener_state`.
    Registering the interpreter creates the entry, and it's an empty dict for the life of the
    session, because the interpreter stores nothing between commands."""

    def __init__(self, session: GameSession) -> None:
        """Bind the interpreter to the session it watches and issues commands through.

        Construct it after the session exists, pass it straight to
        [`GameSession.register_listener`][osrlib.crawl.session.GameSession.register_listener],
        and do the same again after loading a save. Each interpreter works with one session.

        Args:
            session: The session to play. The constructor reads its adventure's triggers and
                quests once, because an adventure doesn't change.
        """
        self._session = session
        self._triggers = session.adventure.triggers
        self._quests = session.adventure.quests
        self._depth = 0
        self._issued = 0
        self._capped = False
        self._budget = _CreationBudget()
        self._budget_of = session._commands_begun

    def handle(self, events: Sequence[Event], state: dict) -> tuple[list[Event], dict]:
        """Check one command's events against the triggers and quests, and act on the matches.

        The session calls this after every accepted command, and you don't call it
        yourself. Every listener has this method, so its arguments show what the session
        passes a listener of your own.

        Args:
            events: The command's events in the order they happened, followed by the events
                that listeners registered before this one returned.
            state: The interpreter's entry in `listener_state`, always an empty dict.

        Returns:
            No events and the `state` dict it was given, unchanged. Everything the interpreter
                does is a command it executed, and it stores nothing between commands.
        """
        depth = self._depth
        if depth == 0:
            # A command the interpreter didn't issue starts a new count.
            self._issued = 0
            self._capped = False
        if self._budget_of != self._session._commands_begun:
            # A rest of several days calls this once for each day, and its days share one budget.
            self._budget = _CreationBudget()
            self._budget_of = self._session._commands_begun
        for event in events:
            for trigger in self._triggers:
                if not self._would_fire(trigger, event):
                    continue
                if depth > _MAX_MATCH_DEPTH:
                    # Evaluated in full and suppressed: no mark, so a once-only
                    # trigger cut short here stays fireable later.
                    self._truncated(_Owner("trigger", trigger.id), "not fired", depth)
                    continue
                if trigger.chance_in_six is not None and not self._chance_passes(trigger, depth):
                    # A failed roll changes nothing else, so a once-only trigger can fire on a later match.
                    continue
                self._fire(trigger, event, depth)
            for quest in self._quests:
                self._advance(quest, event, depth)
        return [], state

    def _would_fire(self, trigger: TriggerSpec, event: Event) -> bool:
        """Whether this trigger fires on this event: pattern, fired-state, conditions."""
        if not _matches(trigger.when, event, self._session):
            return False
        if trigger.id in self._session.fired_triggers and not trigger.repeatable:
            return False
        return self._conditions_hold(trigger.conditions)

    def _clause_holds(self, clause: TriggerClause, event: Event) -> bool:
        """Whether one quest clause fits this event and holds against state right now.

        These are the same two checks a trigger gets, made through the same matcher and
        the same evaluation, so quests and triggers can never disagree about what an
        event means or when a condition is true.
        """
        return _matches(clause.pattern, event, self._session) and self._conditions_hold(clause.conditions)

    def _conditions_hold(self, conditions: Sequence[ConditionSpec]) -> bool:
        """Whether every condition holds against live session state, right now."""
        return all(self._session._condition_holds(condition) for condition in conditions)

    def _chance_passes(self, trigger: TriggerSpec, depth: int) -> bool:
        """Roll the trigger's chance in six as a logged `RollDice`, one level deeper than the event, as a firing is.

        The roll is a command, so a replay, which runs no listeners, draws it again from the command log. When the
        size limit holds the roll back, there's no dice event and the trigger doesn't fire.
        """
        previous = self._depth
        self._depth = depth + 1
        try:
            result = self._issue(RollDice(expression="1d6"), _Owner("trigger", trigger.id))
        finally:
            self._depth = previous
        chance = trigger.chance_in_six or 0
        return any(isinstance(event, DiceRolledEvent) and event.total <= chance for event in result.events)

    def _fire(self, trigger: TriggerSpec, event: Event, depth: int) -> None:
        """Issue one firing's whole batch, one level deeper than the event that fired it."""
        owner = _Owner("trigger", trigger.id)
        narrative = trigger.narrative
        previous = self._depth
        self._depth = depth + 1
        try:
            speaker = _speaker(narrative) or None
            self._issue(
                MarkTriggerFired(
                    trigger_id=trigger.id,
                    narrative=(narrative.fired or None) if narrative else None,
                    speaker=speaker,
                    name=trigger.name or None,
                ),
                owner,
            )
            self._issue_authored(trigger.consequences, owner, "consequence", _actor(event))
            if narrative is not None and narrative.journal:
                self._issue(AddJournalEntry(text=narrative.journal, speaker=speaker), owner)
        finally:
            self._depth = previous

    # ------------------------------------------------------------------ quests

    def _advance(self, quest: QuestSpec, event: Event, depth: int) -> None:
        """Walk one quest against one event: activation, failure, reveals, completions, the rule.

        Everything the walk issues runs one level deeper than the event that caused it,
        exactly as a firing does. Past the bound, the walk still evaluates every clause of an
        active quest and records what it would have issued instead of issuing it. For a quest
        the event would have activated, it records one note for the activation and checks
        nothing else of the quest. For a quest the event would have failed, it records one note
        for the failure, as the walk would have stopped there. A clause matches an event, not a state, so the event
        the walk skipped doesn't match again later.

        The failure clause is checked before the objectives, so an event that matches both fails the
        quest whatever order its objectives are in, and the walk stops there.

        The walk also stops at the completion it issues. The rewards go out, and the quest's
        remaining objectives aren't checked for this event, even if their clauses match it.
        Under the `any` rule that's the usual case. Under the `all` rule it can't happen,
        because the quest completes only after every objective has.
        """
        owner = _Owner("quest", quest.id)
        state = self._session.quests.get(quest.id)
        if state is None:
            return
        previous = self._depth
        self._depth = depth + 1
        try:
            if state.status == "inactive":
                if quest.activation is None or not self._clause_holds(quest.activation, event):
                    return
                if depth > _MAX_MATCH_DEPTH:
                    self._truncated(owner, "not activated", depth)
                    return
                self._issue(ActivateQuest(quest_id=quest.id), owner)
            if state.status != "active":
                return
            if quest.failure is not None and self._clause_holds(quest.failure, event):
                if depth > _MAX_MATCH_DEPTH:
                    self._truncated(owner, "not failed", depth)
                else:
                    self._issue(FailQuest(quest_id=quest.id), owner)
                return
            for objective in quest.objectives:
                objective_state = state.objectives.get(objective.id)
                if objective_state is None or objective_state.complete:
                    continue
                if (
                    objective.hidden
                    and not objective_state.revealed
                    and objective.reveal_when is not None
                    and self._clause_holds(objective.reveal_when, event)
                ):
                    if depth > _MAX_MATCH_DEPTH:
                        self._truncated(owner, f"objective {objective.id} not revealed", depth)
                    else:
                        self._issue(RevealObjective(quest_id=quest.id, objective_id=objective.id), owner)
                if not self._clause_holds(objective.when, event):
                    continue
                if depth > _MAX_MATCH_DEPTH:
                    self._truncated(owner, f"objective {objective.id} not completed", depth)
                    continue
                self._issue(CompleteObjective(quest_id=quest.id, objective_id=objective.id), owner)
                # The rule is checked as soon as an objective completes, and only after a
                # completion this walk issued, so a game that completes an objective by hand
                # completes the quest by hand.
                if state.status == "active" and self._rule_satisfied(quest, state):
                    self._issue(CompleteQuest(quest_id=quest.id), owner)
                    self._issue_authored(quest.rewards, owner, "reward")
                    return
        finally:
            self._depth = previous

    @staticmethod
    def _rule_satisfied(quest: QuestSpec, state: QuestState) -> bool:
        """Whether the quest's completion rule holds against live objective state."""
        done = []
        for objective in quest.objectives:
            objective_state = state.objectives.get(objective.id)
            done.append(objective_state is not None and objective_state.complete)
        return any(done) if quest.completion == "any" else all(done)

    # ------------------------------------------------------------------ issuing

    def _issue_authored(
        self, authored: Sequence[Command], owner: _Owner, slot: str, actor_id: str | None = None
    ) -> None:
        """Issue an authored sequence, a trigger's consequences or a quest's rewards, each as its own command.

        The expansion, the order, and the notes for a dropped command are the session's, shared with a referee's
        `CompleteQuest` that grants the rewards, so both pay a quest's rewards the same way.
        """
        _issue_authored(
            self._session, authored, owner.label, slot, lambda command: self._issue(command, owner), actor_id
        )

    def _truncated(self, owner: _Owner, what: str, depth: int) -> None:
        """Record what the depth limit suppressed. No state changed, so it can happen again."""
        self._issue(
            RecordNote(
                text=(f"{owner.label}: {what}, the cascade reached depth {depth} past the limit of {_MAX_MATCH_DEPTH}")
            ),
            owner,
        )

    def _issue(self, command: Command, owner: _Owner) -> CommandResult:
        """Execute one command on the trigger's or quest's behalf, stamped with its id.

        Commands are frozen, so the stamp is a copy, and the authored consequence in
        the document is never touched. Past `_MAX_ISSUED` commands for one command, it issues nothing more: the first
        command it holds back gets one note, and every command it held back counts as accepted with no events, so
        none gets a drop note of its own. The budget holds back a command that creates too many monsters or items the
        same way, with a note for each of the two kinds.
        """
        if self._issued >= _MAX_ISSUED:
            if not self._capped:
                self._capped = True
                note = RecordNote(
                    text=(
                        f"{owner.label}: {command.command_type} not issued, the interpreter issued {_MAX_ISSUED} "
                        "commands for one command, the limit"
                    )
                )
                self._execute(note, owner)
            return CommandResult(accepted=True)

        def issue(allowed: Command) -> CommandResult:
            self._issued += 1
            return self._execute(allowed, owner)

        return self._budget.issue(
            self._session, command, owner.label, issue, note=lambda note: self._execute(note, owner)
        )

    def _execute(self, command: Command, owner: _Owner) -> CommandResult:
        return self._session.execute(command.model_copy(update={"source": owner.stamp}))

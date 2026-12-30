"""`GameSession`, the running game, which you drive one command at a time.

Pass a [`Party`][osrlib.crawl.party.Party], an [`Adventure`][osrlib.crawl.adventure.Adventure], and a seed
to [`GameSession.new`][osrlib.crawl.session.GameSession.new] to start a game.
To continue with the same party in another adventure, pass the
[`PartyState`][osrlib.crawl.states.PartyState] from
[`GameSession.hand_off`][osrlib.crawl.session.GameSession.hand_off] to `GameSession.new`.
To track the towns, adventures, and run history together, use
[`Campaign`][osrlib.crawl.campaign.Campaign] to open and close each game.
To resume a saved game, call [`load_game`][osrlib.persistence.load_game].

Pass each command from [`osrlib.crawl.commands`][osrlib.crawl.commands] to
[`GameSession.execute`][osrlib.crawl.session.GameSession.execute]. The
[`CommandResult`][osrlib.crawl.commands.CommandResult] includes the events the command caused or the
reasons the engine refused it. A refusal leaves the game unchanged. Use
[`GameSession.view`][osrlib.crawl.session.GameSession.view] to draw a screen for the players or referee,
and [`format_message`][osrlib.messages.format_message] to turn events into text.
Before showing an event to players, filter it with [`player_copy`][osrlib.crawl.events.player_copy].

[`osrlib.crawl.states`][osrlib.crawl.states] defines the party, setting, and adventure state.
The seed, random streams, mode, encounters, battles, logs, and opening belong to the run. Call
[`save_game`][osrlib.persistence.save_game] to save the game. Pass the save to
[`replay_session`][osrlib.persistence.replay_session] to run the commands again from the
[`opening`][osrlib.crawl.session.GameSession.opening], the state before the first command.
Use [`replay_game`][osrlib.persistence.replay_game] for a log you stored separately.

The `*_STREAM` constants are the names of the random streams the crawl procedures draw from, and
[`LIGHT_EFFECT_KINDS`][osrlib.crawl.session.LIGHT_EFFECT_KINDS] and
[`DARKNESS_EFFECT_KINDS`][osrlib.crawl.session.DARKNESS_EFFECT_KINDS] are the effect
kinds the engine counts as light and darkness.

The current [`SessionMode`][osrlib.crawl.commands.SessionMode] determines which commands you can send.
A first visit starts in `town` or, for a party already on the road, `traveling`. A return visit starts in
`returning`. Register listeners before sending
[`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure] to resume play. The party explores a dungeon in
`exploring`, meets creatures in `encounter`, and fights in `battle` or `tactical`. The game can end in `game_over`,
`victory`, or `left`. A command outside its allowed modes returns `session.command.wrong_mode`.

To add behavior without changing osrlib, register a
[`Listener`][osrlib.crawl.session.Listener]. A listener sees each accepted command's
events and reacts by executing ordinary commands, so the command log records everything it
does, and a replay repeats it like any other command. A listener can keep facts in the session flags by
executing [`SetFlag`][osrlib.crawl.commands.SetFlag].

Typical usage:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.events import Visibility
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EnterDungeon, MoveParty
from osrlib.crawl.dungeon import Direction, DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.events import player_copy
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.messages import format_message
from osrlib.persistence import load_game, save_game

rules = Ruleset()
stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
hero = create_character(
    name="Hild",
    class_id="fighter",
    alignment=Alignment.LAWFUL,
    ruleset=rules,
    stream=stream,
).character
corridor = LevelSpec(number=1, width=2, height=1, entrance=(0, 0), edges={"1,0:west": Edge(kind=EdgeKind.OPEN)})
crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(corridor,))
adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))

# The session makes its own streams from this seed, separate from the creation stream above.
session = GameSession.new(Party(members=[hero]), adventure, seed=7)
session.execute(EnterDungeon(dungeon_id="crypt"))

result = session.execute(MoveParty(direction=Direction.EAST))
print([format_message(copy) for event in result.events if (copy := player_copy(event)) is not None])
# ['The party moves to (1, 0), facing east.']

view = session.view(Visibility.PLAYER)
print(view.mode, view.location.position)
# exploring (1, 0)

restored = load_game(save_game(session))
print(restored.view(Visibility.PLAYER) == view)
# True
```
"""
# The play commands are handled in osrlib.crawl.exploration, osrlib.crawl.encounter,
# and osrlib.crawl.battle. Each handler is one function that takes (session, command),
# returns (rejections, events), and validates before it does anything: it makes no draw,
# changes nothing, and spends no time until the last rejection check has passed. The referee and quest
# command handlers are at the bottom of this module.

import hashlib
import json
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from operator import attrgetter
from typing import Any, Literal, Protocol, overload

from osrlib.core._params import _flag_param
from osrlib.core.alignment import Alignment
from osrlib.core.character import AbilityScoreRolls, Character
from osrlib.core.clock import ROUNDS_PER_DAY, ROUNDS_PER_TURN, GameClock, TimeUnit
from osrlib.core.combat import incapacitated
from osrlib.core.effects import (
    _NONMAGICAL_FEAR_PARAM,
    EFFECTS_STREAM,
    ActiveEffect,
    Condition,
    EffectsLedger,
    _light_radius_feet,
    has_condition,
)
from osrlib.core.events import (
    ConditionGainedEvent,
    DamageDealtEvent,
    DeathEvent,
    EffectExpiredEvent,
    EquipmentDestroyedEvent,
    Event,
    SavingThrowRolledEvent,
    Visibility,
)
from osrlib.core.items import (
    Coins,
    EquipmentCatalog,
    Inventory,
    ItemInstance,
    ItemTemplate,
    MagicItemInstance,
    ValuableInstance,
    _goods_name_fields,
    _item_name_fields,
)
from osrlib.core.monsters import MONSTER_SPAWN_STREAM, IdAllocator, MonsterCatalog, MonsterInstance, spawn_monster
from osrlib.core.rng import RngStreams, StreamName
from osrlib.core.ruleset import Ruleset
from osrlib.core.spells import SpellCatalog, SpellTemplate
from osrlib.core.tables import _SPAWN_LIMIT
from osrlib.core.treasure import TREASURE_STREAM, _generate_valuable, _instantiate_magic_item
from osrlib.core.validation import Rejection
from osrlib.crawl import (
    _companions,
    _control,
    _doors,
    _expeditions,
    _hand_off,
    _hauling,
    _hidden,
    _journey,
    _lasting_modifiers,
    _party_location,
    _party_members,
    _pay,
    _peril,
    _returning,
    _search,
    _start,
    _treasure,
)
from osrlib.crawl._authored_scrolls import _authored_scroll_state
from osrlib.crawl._feature_handles import _parse_cell_location
from osrlib.crawl._light import _CELL_FEET
from osrlib.crawl._limits import _template_lines
from osrlib.crawl._member_facts import _MemberFacts
from osrlib.crawl._names import _carried_spell
from osrlib.crawl._player_effect_ids import _forget_ended_effects, _stamp_player_effect_ids
from osrlib.crawl._read_only import _ReadOnlyDict, _ReadOnlyList
from osrlib.crawl._stated_hit_points import _referee_companion_ids, _show_stated_hit_points
from osrlib.crawl._town import _holds_after_sale, _Sale, _service_refusal
from osrlib.crawl._treasure import _treasure_tier
from osrlib.crawl.adventure import (
    _INSTANCE_ID_SHAPE,
    MAX_ID_LENGTH,
    Adventure,
    AdventurePlacement,
    Setting,
    TownSpec,
    _authored_pieces,
    _bundled_monsters,
    _bundled_place,
    _character_defined,
    _dangling_condition_item,
    _effective_equipment,
    _effective_monsters,
    _effective_spells,
    _equipment_ids,
    _on_dry_land,
    _Placed,
    _play_reference_problems,
    _validate_canonical_references,
    _with_equipment,
)
from osrlib.crawl.battle import BattleState
from osrlib.crawl.commands import (
    ActivateQuest,
    AddJournalEntry,
    AddMember,
    AdvanceTime,
    ApplyHazard,
    AwardXP,
    CheckLoyalty,
    ClearMemberCondition,
    Command,
    CommandPermission,
    CommandResult,
    CompleteObjective,
    CompleteQuest,
    ConcludeRest,
    DamageMember,
    EndEncounter,
    FailQuest,
    GrantCoins,
    GrantItem,
    GrantValuable,
    HealMember,
    HoldUntilEncounterEnds,
    IdentifyItem,
    IncrementFlag,
    JoinParty,
    LeaveParty,
    LiftModifier,
    MarkTriggerFired,
    PaymentPreview,
    PlaceParty,
    PurchaseEquipment,
    PurchaseHealing,
    RecordNote,
    RemoveCoins,
    RemoveItem,
    RemoveMember,
    ResolveArea,
    RevealObjective,
    RollDice,
    RollFlag,
    SeekRetainers,
    SessionMode,
    SetCarryingTreasure,
    SetDoorState,
    SetFlag,
    SetGroupMorale,
    SetHiddenState,
    SetMemberCondition,
    SetTrapState,
    SpawnMonsters,
    SpawnNpcParty,
    TownServiceKind,
    UseFeature,
)
from osrlib.crawl.dungeon import (
    DoorState,
    DroppedItem,
    DropPile,
    DungeonState,
    EdgeKind,
    _known_trap_state,
    _KnownTrapStates,
    _learn_trap,
    _level_key_parts,
    _records_trap_state,
    cell_ref,
    edge_ref,
)
from osrlib.crawl.encounter import EncounterState
from osrlib.crawl.events import (
    ApplicantsFoundEvent,
    AreaResolvedEvent,
    BattleEndedEvent,
    CarryingTreasureSetEvent,
    DawnDuskEvent,
    DiceRolledEvent,
    DoorEvent,
    FeatureUsedEvent,
    FlagSetEvent,
    GroupMoraleSetEvent,
    HazardAppliedEvent,
    HealingPurchasedEvent,
    ItemAcquiredEvent,
    ItemsGivenEvent,
    ItemsRemovedEvent,
    JournalEntryAddedEvent,
    LightEvent,
    MemberAddedEvent,
    MemberRemovedEvent,
    MonsterDefeatedEvent,
    MonsterRevealedEvent,
    MonstersSpawnedEvent,
    NoteRecordedEvent,
    ObjectiveCompletedEvent,
    ObjectiveRevealedEvent,
    PartyRanksChangedEvent,
    QuestActivatedEvent,
    QuestCompletedEvent,
    QuestFailedEvent,
    RestEndedEvent,
    TimeAdvancedEvent,
    TimeElapsedEvent,
    TrapStateSetEvent,
    TriggerFiredEvent,
)
from osrlib.crawl.gates import (
    _FLAG_COUNT_LIMIT,
    ConditionSpec,
    GateSpec,
    HasItemCondition,
    _carried_valuable,
    _leaf_conditions,
    condition_holds,
)
from osrlib.crawl.hiring import HiringState, _forget_refusals
from osrlib.crawl.narrative import _speaker
from osrlib.crawl.party import (
    MAX_PARTY_MEMBERS,
    MemberKind,
    MemberLeaveReason,
    Party,
    _anyone_standing,
    _member_valuation_cp,
    _put_retainer,
    _stands,
)
from osrlib.crawl.quests import ObjectiveSpec, QuestSpec
from osrlib.crawl.states import (
    AdventureState,
    Expedition,
    Handoff,
    PartyState,
    SettingState,
    TownState,
    _adventure_key,
    _adventure_state_data,
    _Opening,
)
from osrlib.crawl.states import DeathRecord as DeathRecord
from osrlib.crawl.states import DefeatedMonsterRecord as DefeatedMonsterRecord
from osrlib.crawl.states import DeprivationState as DeprivationState
from osrlib.crawl.states import JournalEntry as JournalEntry
from osrlib.crawl.states import ObjectiveState as ObjectiveState
from osrlib.crawl.states import QuestState as QuestState
from osrlib.crawl.triggers import (
    ACTOR_SELECTOR,
    CARRIER_SELECTOR,
    FIRST_LIVING_SELECTOR,
    PARTY_SELECTOR,
    RETAINERS_SELECTOR,
    HexEnteredPattern,
    ItemAcquiredPattern,
    TimeElapsedPattern,
    TreasureSoldPattern,
    TriggerPattern,
)
from osrlib.data import load_equipment, load_magic_items, load_monsters, load_spells
from osrlib.errors import ContentValidationError, StartRefused
from osrlib.versioning import SCHEMA_VERSION, engine_version

__all__ = [
    "ADJUDICATION_STREAM",
    "DARKNESS_EFFECT_KINDS",
    "ENCOUNTER_STREAM",
    "EXPLORATION_STREAM",
    "GameSession",
    "LIGHT_EFFECT_KINDS",
    "Listener",
    "MONSTER_ACTION_STREAM",
    "RECRUIT_STREAM",
    "WANDERING_STREAM",
]

WANDERING_STREAM = StreamName.WANDERING
"""The stream for dungeon wandering-monster checks.

On a hex, the game uses [`WILDERNESS_STREAM`][osrlib.core.wilderness.WILDERNESS_STREAM] instead.

The engine draws from it for the check die, the encounter-table roll, the number of monsters, and
the choice between variants of a table entry. Every draw in osrlib comes from a named stream, so
adding a roll to one procedure can't shift the dice another procedure would have drawn.

You rarely need this name. It's the stream's key in a session's `streams` and in a save, so pass it
to [`RngStreams.get`][osrlib.core.rng.RngStreams.get] when you want to look the stream up, for
example to compare its state in a test. Don't draw from it during play. The engine's next wandering
rolls would change, and a replay of the command log would no longer reach the same game.
"""

_ROUNDS_PER_HOUR = ROUNDS_PER_TURN * 6
"""How many rounds make one hour of the day: six turns of ten minutes."""

ENCOUNTER_STREAM = StreamName.ENCOUNTER
"""The name of the stream the encounter procedure draws from.

The game uses this stream for surprise, distance, and reaction rolls everywhere, for distraction checks in a
dungeon, and for evasion and pursuit on a hex. It also determines group sizes for
[`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] and
[`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty]. See
[`WANDERING_STREAM`][osrlib.crawl.session.WANDERING_STREAM] for how stream names are used.
"""

EXPLORATION_STREAM = StreamName.EXPLORATION
"""The name of the stream the exploration procedures draw from.

The engine draws from it for forcing doors, listening, searching, springing traps, lighting a tinder
box, and thief skill checks. See [`WANDERING_STREAM`][osrlib.crawl.session.WANDERING_STREAM] for how
stream names are used.
"""

MONSTER_ACTION_STREAM = StreamName.MONSTER_ACTION
"""The name of the stream a monster action policy draws from.

An [`ActionPolicy`][osrlib.crawl.battle.ActionPolicy] chooses what a monster group does in each
battle round, and at whom. Its stream is separate from the combat stream, so changing how monsters
choose their actions, or registering a policy of your own, never shifts the combat dice.
"""

ADJUDICATION_STREAM = StreamName.ADJUDICATION
"""The name of the stream for the referee's dice rolls.

[`RollDice`][osrlib.crawl.commands.RollDice] and [`RollFlag`][osrlib.crawl.commands.RollFlag] draw from it. It's
separate from the streams the rules use, so a roll for weather or a rumour never shifts a later attack or save.
"""

RECRUIT_STREAM = StreamName.RECRUIT
"""The name of the stream for a new player character the players find in town.

[`RollRecruit`][osrlib.crawl.commands.RollRecruit] draws the ability scores from it, and
[`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit] the hit points and the starting gold. It's separate from
[`CHARACTER_CREATION_STREAM`][osrlib.core.character.CHARACTER_CREATION_STREAM], which usually rolls the starting
characters, so a recruit isn't a copy of one of them when the party and the session have the same seed.
"""

LIGHT_EFFECT_KINDS = frozenset({"light", "continual_light"})
"""The effect kinds that give the party light: a lit torch or lantern, and the light spells.

[`GameSession.party_light`][osrlib.crawl.session.GameSession.party_light] checks each effect's kind
against this set. To make a light source of your own count as light, give its effect one of these
kinds.
"""

DARKNESS_EFFECT_KINDS = frozenset({"darkness", "continual_darkness"})
"""The effect kinds that put out the party's light while they last.

A darkness effect on any living member puts out all the party's light, because the spell's printed
radius covers a whole marching party. A darkness effect on a dungeon cell puts it out while the party
stands within the effect's radius of that cell. An effect whose params set `blocks_infravision`, like
*continual darkness*, stops infravision as well.
"""


def _entry_hexes(adventure: Adventure) -> frozenset[str]:
    """Return the hexes that the adventure's patterns wait for the party to reach."""
    return frozenset(pattern.at for _, pattern in adventure._patterns() if isinstance(pattern, HexEnteredPattern))


def _time_marks(adventure: Adventure) -> tuple[tuple[int, str | None, frozenset[bool]], ...]:
    """The `turns` and `since_flag` pairs the adventure's time-elapsed patterns name, each once, in document order.

    Each pair comes with the values of `repeats` among the patterns that name it. A pattern that repeats gives the
    pair a mark every `turns` turns rather than one.
    """
    pairs: dict[tuple[int, str | None], frozenset[bool]] = {}
    for _, pattern in adventure._patterns():
        if isinstance(pattern, TimeElapsedPattern):
            key = (pattern.turns, pattern.since_flag)
            pairs[key] = pairs.get(key, frozenset()) | {pattern.repeats}
    return tuple((turns, since_flag, kinds) for (turns, since_flag), kinds in pairs.items())


_ITEM_NAME_FIELDS = ("display_name", "display_name_plural")


def _take_catalog_item_names(catalog: EquipmentCatalog, character: Character) -> None:
    """Give each item template the character's stacks embed the display names of the catalog's template with its id.

    A save or a party document from osrlib 2.7.0 embeds templates without display names, so each one validated with
    the defaults from its price-list `name`. The two names come from the catalog, with the entries of
    `overrides_applied` that name them, which record where the names came from. The rest of the template is rules data
    that travels with the character and doesn't change, and a template whose id the catalog lacks keeps its names.
    The call draws nothing, and calling it again changes nothing.
    """
    templates = {
        template.id: template for template in (*catalog.weapons, *catalog.armour, *catalog.gear, *catalog.ammunition)
    }
    for instance in character.inventory.all_instances():
        if not isinstance(instance, ItemInstance):
            continue
        source = templates.get(instance.template.id)
        if source is None:
            continue
        embedded = instance.template
        kept = tuple(entry for entry in embedded.overrides_applied if entry not in _ITEM_NAME_FIELDS)
        overrides = (*kept, *(entry for entry in source.overrides_applied if entry in _ITEM_NAME_FIELDS))
        unchanged = (
            embedded.display_name == source.display_name
            and embedded.display_name_plural == source.display_name_plural
            and set(embedded.overrides_applied) == set(overrides)
        )
        if not unchanged:
            instance.template = embedded.model_copy(
                update={
                    "display_name": source.display_name,
                    "display_name_plural": source.display_name_plural,
                    "overrides_applied": overrides,
                }
            )


def _member_id(member: Character) -> str:
    """Return a member's session id, which every member in a session has."""
    if member.id is None:
        raise ValueError(f"{member.name} has no session-assigned id")
    return member.id


class Listener(Protocol):
    """An object you register on a session to react to what happens in play.

    A listener adds behavior to a game without changing osrlib, like a trap that teleports the
    party, a cursed item that speaks, or a score. Write a class with a `key` attribute and a
    `handle` method, and register an instance with
    [`GameSession.register_listener`][osrlib.crawl.session.GameSession.register_listener].
    After every accepted command, the session calls each listener's `handle` in the order they
    were registered. It passes the command's events and the listener's saved state. To play the
    triggers and quests an adventure defines, register
    [`Interpreter`][osrlib.crawl.interpreter.Interpreter], a listener osrlib provides.

    A listener doesn't change game state directly. It reacts by executing ordinary commands on the session. `handle`
    doesn't receive the session, so pass the session to your listener when you construct it, as
    [`Interpreter`][osrlib.crawl.interpreter.Interpreter] takes it. The command log records those commands, so a replay
    from the seed produces the same game. The session logs the events of those commands too, so `handle` doesn't return
    them. Returning them would put them in the log twice. The list `handle` returns is for events the listener builds
    itself, which the session would not otherwise log.

    A listener sees the events of every accepted command once, including the commands that
    other listeners execute, because the session calls the listeners for each of those too. It
    sees an event another listener returned only when that listener was registered before it.

    The session saves each listener's state under its `key`, and every call to `handle` gets the
    dict saved there, so a listener needs no separate storage. A listener is code and isn't saved,
    so register it again after [`load_game`][osrlib.persistence.load_game].

    A listener that executes a command is called again, for that command's events, before the
    first call returns. Both calls get the same dict. Update it in place and return it, and the session
    saves every update. If the inner call returns a new dict instead, the session saves that one.
    Once the listener has been called again, the outer call has to return the dict the session has
    saved under its key. Any other dict, like a copy the outer call made before it executed the
    command, would overwrite what the inner call saved, so the session raises `RuntimeError` instead.
    A listener that isn't called again inside its own call, because it executed no command that the
    session accepted, may return a new dict, as the example below does.

    Examples:
        ```python
        from collections.abc import Sequence

        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.events import Event
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import EnterDungeon, MoveParty
        from osrlib.crawl.dungeon import Direction, DungeonSpec, Edge, EdgeKind, LevelSpec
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
        corridor = LevelSpec(number=1, width=2, height=1, entrance=(0, 0), edges={"1,0:west": Edge(kind=EdgeKind.OPEN)})
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(corridor,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))

        class StepCounter:
            key = "step_counter"

            def handle(self, events: Sequence[Event], state: dict) -> tuple[list[Event], dict]:
                steps = state.get("steps", 0)
                steps += sum(1 for event in events if event.code == "exploration.party.moved")
                return [], {"steps": steps}

        session = GameSession.new(Party(members=[hero]), adventure, seed=7)
        session.register_listener(StepCounter())
        session.execute(EnterDungeon(dungeon_id="crypt"))
        session.execute(MoveParty(direction=Direction.EAST))
        print(session.listener_state["step_counter"])
        # {'steps': 1}
        ```
    """

    key: str
    """The listener's name, unique within the session. Its state is saved and restored under this
    key, so keep it stable across releases of your game.
    [`register_listener`][osrlib.crawl.session.GameSession.register_listener] refuses a second
    listener with a key that's already registered."""

    def handle(self, events: Sequence[Event], state: dict) -> tuple[list[Event], dict]:
        """React to one command's events.

        Args:
            events: The command's events, in the order they happened, followed by the events that
                listeners registered before this one returned.
            state: The dict the session has saved under this listener's key: the state this
                listener returned last time, or the state a save restored. It's an empty dict on
                the first call. A call made inside a command this listener executed gets the same
                dict as the call that executed it.

        Returns:
            The events this listener built itself, which the session appends to the command's
                result and to the event log, and the state for the session to save. Return an empty list when the
                listener reacted by executing commands, because their events are already logged. A
                listener that executes commands returns the `state` dict it was given, updated in
                place. The state must be a JSON-serializable dict, because saves include it.
        """
        ...


class GameSession:
    """A single party's run through one adventure.

    Start with [`GameSession.new`][osrlib.crawl.session.GameSession.new],
    resume with [`load_game`][osrlib.persistence.load_game], or replay a save with
    [`replay_session`][osrlib.persistence.replay_session]. For a separate command log, use
    [`replay_game`][osrlib.persistence.replay_game].
    Call [`execute`][osrlib.crawl.session.GameSession.execute] for each action and
    [`view`][osrlib.crawl.session.GameSession.view] for each screen. Only the player view hides referee information.
    To react to events, pass a [`Listener`][osrlib.crawl.session.Listener] to
    [`register_listener`][osrlib.crawl.session.GameSession.register_listener].

    Inspect the game through [`party_state`][osrlib.crawl.session.GameSession.party_state],
    [`setting_state`][osrlib.crawl.session.GameSession.setting_state], and
    [`adventure_state`][osrlib.crawl.session.GameSession.adventure_state]. Many attributes forward reads and writes
    to these blocks. For example, `session.flags` is the same dictionary as `session.adventure_state.flags`.
    The block validates assignments and copies lists and dictionaries. After `session.flags = d`, changing `d`
    no longer changes the game. [`hiring`][osrlib.crawl.session.GameSession.hiring] is read-only.

    Use [`save_game`][osrlib.persistence.save_game] to preserve the game. Make changes through commands so you
    can also replay them. Direct edits bypass the command log.

    Direct calls to [`spawn`][osrlib.crawl.session.GameSession.spawn],
    [`advance_turns`][osrlib.crawl.session.GameSession.advance_turns], and the experience award methods
    also bypass the log. A save preserves their effects, but replay can't reproduce those calls.
    """

    # Type checkers and mkdocstrings read these declarations. _FORWARDS installs the properties at runtime.
    party: Party
    """The party, in marching order. The order determines who is in the front rank in a fight.
    Outside a fight, [`ReorderParty`][osrlib.crawl.commands.ReorderParty] sets the order. In a
    battle, a member who withdraws alone trades places with the member named in
    [`BattleDeclaration.replacement_id`][osrlib.crawl.commands.BattleDeclaration.replacement_id].
    New members join at the back, whether through [`AddMember`][osrlib.crawl.commands.AddMember],
    [`JoinParty`][osrlib.crawl.commands.JoinParty], [`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit],
    or an accepted [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer]."""
    clock: GameClock
    """The party's clock. `clock.rounds` includes earlier adventures. Each turn of exploration counts toward
    the next required rest and wandering monster check. The engine checks provisions daily."""
    allocator: IdAllocator
    """The party's ID counters continue across adventures. The engine assigns IDs for characters, monsters, NPC
    adventurers, effects, encounter groups, and treasure as `<kind>-NNNN`,
    counting up separately for each kind."""
    ledger: EffectsLedger
    """The active effects: spells running, conditions, a torch burning down. Advancing the clock
    advances the ledger, which reports each effect that ticks or expires as an event."""
    player_effect_ids: dict[str, str]
    """The id the players know each effect by, keyed by the effect's `effect_id`.

    The engine gives an effect a player ID such as `player-effect-0001` the first time a player-visibility event
    names the effect, and puts it in the event's `player_effect_id`, or in the player id fields of a
    [`MagicDispelledEvent`][osrlib.core.events.MagicDispelledEvent].
    [`player_copy`][osrlib.crawl.events.player_copy] sends the players the player id in place of the effect id.
    The player ids count only the effects the players have been shown, so an effect they never see doesn't change
    the ids they read. The engine drops an entry once its effect has ended and no creature has a condition from
    it. Saves include the map. When a save has none, [`load_game`][osrlib.persistence.load_game] maps each effect
    that is running or that a creature has a condition from to its own id, because the players may already have
    seen that id. The referee view doesn't include the map, because each referee event has both ids."""
    death_records: dict[str, DeathRecord]
    """When and how each dead party member died, keyed by character id. See
    [`DeathRecord`][osrlib.crawl.states.DeathRecord]."""
    deprivation: dict[str, DeprivationState]
    """Each member's food and water counts, keyed by character id. See
    [`DeprivationState`][osrlib.crawl.states.DeprivationState]."""
    turns_since_rest: int
    """Turns since the party last rested. The engine counts these for the fatigue rule, and a
    rest resets them."""
    sleep_count: int
    """How many nights or days the party has slept through. Preparing spells needs a sleep the
    caster hasn't already prepared from."""
    last_prepared_sleep: dict[str, int]
    """The `sleep_count` at which each caster last prepared spells, keyed by character id. Each caster
    can prepare spells once per sleep."""
    treasure_snapshot_cp: int | None
    """The party's starting treasure in copper pieces, adjusted for membership changes, drops, and pickups.
    Dropping coins or valuables reduces the snapshot by the part the member brought.
    Picking them up restores that part, even on a later trip.
    The return award counts the gain since departure plus
    [`adventure_wages_cp`][osrlib.crawl.session.GameSession.adventure_wages_cp].

    This reads as `None` when no trip is open, and then assignment raises `ValueError`.

    A member who joins during the trip raises the snapshot by what they carry, and a member who leaves lowers it by the
    smaller of what they carry then and their entry in
    [`treasure_baselines_cp`][osrlib.crawl.session.GameSession.treasure_baselines_cp]. Normally the entries add
    up to at most the snapshot. When the referee removes treasure from a companion they control, the snapshot
    falls by the full value removed. That can leave it below the sum of the entries."""
    treasure_baselines_cp: dict[str, int]
    """The starting value of each member's treasure in copper pieces, keyed by member ID.
    With no trip open, reads return an empty dictionary, assignment raises `ValueError`, and editing the
    dictionary in place raises `TypeError`.

    [`snapshot_treasure`][osrlib.crawl.session.GameSession.snapshot_treasure] records each member's coins
    plus the listed value of their valuables. A member who joins later gets an entry for what they bring.
    Finding treasure or changing roles in the party leaves the entry unchanged.

    - Dropping coins or valuables into a pile reduces the member's entry by their value, down to zero.
      On any trip, picking them up restores that amount to the new carriers' entries and the party's
      starting treasure, up to the value recovered.
    - Paying wages from a member's purse reduces their entry by the amount paid, down to zero.
    - Giving coins or valuables to another member transfers the same value between entries, up to the giver's
      balance. The excess counts as treasure found on the trip.
    - When a departing member hands over only items the adventure still needs, the value they take away
      counts against their entry first. Only the remaining balance can transfer to the recipient.
    - When the referee gives treasure to a companion they control or takes it away, the companion's entry
      changes by the same amount as the snapshot, down to zero.

    When a member leaves, the engine subtracts the smaller of the remaining entry and the value they take away
    from [`treasure_snapshot_cp`][osrlib.crawl.session.GameSession.treasure_snapshot_cp], then deletes the entry.
    A missing entry counts as zero. Treasure found on the trip that leaves with the member earns no XP.

    The engine updates these entries automatically. A referee tool reads them in
    [`RefereeView.treasure_baselines_cp`][osrlib.crawl.views.RefereeView.treasure_baselines_cp], and a
    retainer's [`RetainerRecord.treasure_baseline_cp`][osrlib.crawl.party.RetainerRecord.treasure_baseline_cp]
    contains a copy of theirs. A save records every entry in `party_state.expedition.treasure_baselines_cp`."""
    adventure_wages_cp: int
    """Retainer wages paid since the treasure snapshot, in copper pieces. The engine adds these wages back
    when calculating treasure XP and retainers' shares. Taking a snapshot or closing a trip resets the total.
    A save records it in `party_state.expedition.wages_cp`. With no trip open, this reads as `0` and
    assignment raises `ValueError`."""
    defeated_monsters: list[DefeatedMonsterRecord]
    """The [`DefeatedMonsterRecord`][osrlib.crawl.states.DefeatedMonsterRecord] entries for the next XP award.
    With no trip open, reads return an empty list, assignment raises `ValueError`, and changing the list
    in place raises `TypeError`."""
    town_recruit: AbilityScoreRolls | None
    """The ability scores of the recruit waiting in town, as the
    [`AbilityScoreRolls`][osrlib.core.character.AbilityScoreRolls] that a
    [`RollRecruit`][osrlib.crawl.commands.RollRecruit] rolled, or `None` when nobody is waiting. The recruit waits
    until an [`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit] makes a player character of them or the next
    roll replaces them. The players see them as
    [`PlayerView.town_recruit`][osrlib.crawl.views.PlayerView.town_recruit]. A save contains the scores while a
    recruit waits."""
    monsters: dict[str, MonsterInstance]
    """Monsters by ID, including defeated creatures that later events can still refer to."""
    npcs: dict[str, Character]
    """NPC adventurers by ID. They fight under the same rules as the party."""
    flags: dict[str, str | int | bool]
    """Adventure flags that triggers, quests, doors, and level exits can test. Pair local keys with setting keys
    in [`AdventurePlacement.flags`][osrlib.crawl.adventure.AdventurePlacement.flags] to share values.
    Use [`SetFlag`][osrlib.crawl.commands.SetFlag] to log changes and update paired values.
    Assigning a dictionary directly validates and copies it but skips the log, the setting, and `flag_rounds`."""
    flag_rounds: dict[str, int]
    """The round of each flag's most recent write, keyed by flag, as `clock.rounds` counted it.

    [`SetFlag`][osrlib.crawl.commands.SetFlag], [`IncrementFlag`][osrlib.crawl.commands.IncrementFlag],
    and [`RollFlag`][osrlib.crawl.commands.RollFlag] record every write. When a game opens, shared flags
    start with the rounds in [`RegionState.flag_rounds`][osrlib.crawl.states.RegionState.flag_rounds]. A
    [`TimeElapsedPattern`][osrlib.crawl.triggers.TimeElapsedPattern] with a `since_flag` counts its turns from it,
    so writing a flag again starts that count over. For a trigger that fires 6 turns after the party first enters a
    dungeon, a trigger that fires once on a [`DungeonEnteredPattern`][osrlib.crawl.triggers.DungeonEnteredPattern]
    sets a flag, and a `TimeElapsedPattern(turns=6, since_flag=...)` on that flag fires at round
    `flag_rounds[flag] + 360`. Writing the flag again moves its round, which restarts every count from it, a
    repeating one included, whether or not the value changes.

    Saves include it. A save that lacks it, as one from osrlib 2.28.0 or earlier does, loads with it empty, so a
    flag the save already holds has no round, and a count from it doesn't start until the flag is written again."""
    fired_triggers: list[str]
    """The ids of the triggers that have fired, in the order they first fired. Read it to find
    out whether a trigger has fired before. Each firing, including a repeat, is in the event
    log as a [`TriggerFiredEvent`][osrlib.crawl.events.TriggerFiredEvent]."""
    quests: dict[str, QuestState]
    """The state of every quest in the adventure, keyed by quest id, in the order the adventure
    lists them. See [`QuestState`][osrlib.crawl.states.QuestState]."""
    journal: list[JournalEntry]
    """Entries in the order the party received them. For players, read the tuple in
    [`PlayerView.journal`][osrlib.crawl.views.PlayerView.journal]."""
    joined_characters: dict[str, str]
    """The member ID assigned to each character from
    [`Adventure.characters`][osrlib.crawl.adventure.Adventure.characters], keyed by the author's
    [`character ID`][osrlib.crawl.adventure.CharacterSpec.id]. [`JoinParty`][osrlib.crawl.commands.JoinParty]
    adds an entry that remains after the member leaves or dies. This lets the engine recognize a past companion
    and prevent a second join. Only the referee sees this mapping."""
    listener_state: dict[str, dict]
    """Each listener's saved state by `key`. Register the listener again after loading to resume it."""
    alerted_areas: list[str]
    """The keyed areas whose monsters have been alerted, as `"{dungeon}:{level}:{area}"`
    references. Monsters that heard the party coming aren't surprised when it walks in."""
    heard_areas: list[str]
    """The keyed areas the party has heard something in, as `"{dungeon}:{level}:{area}"`
    references. A party that knows what is behind the door isn't surprised by it."""
    odometer_thirds: int
    """How far the party has walked during the current turn, in thirds of a foot. When it
    reaches three times the party's exploration rate, the clock advances one turn and this
    resets to zero."""
    wandering_counter: int
    """Turns since the last wandering check. When it reaches the level's interval, the engine
    makes the check and resets this."""
    noise_since_check: bool
    """Whether the party has made noise since the last wandering check. Every attempt to force
    a door makes noise, whether or not the door opens. Noise raises the next check's chance by
    1 in 6, and the check clears it. A failed attempt also alerts the area beyond the door, so
    the party can't surprise the monsters there."""

    def __init__(
        self,
        *,
        party: Party,
        adventure: Adventure,
        ruleset: Ruleset,
        streams: RngStreams,
        master_seed: int,
        player_handle_key: bytes | None = None,
        _saved_states: tuple[PartyState, SettingState, AdventureState] | None = None,
        _campaign_place: _Placed | None = None,
    ) -> None:
        """Build a session from parts you already have.

        You rarely call this yourself. Call [`GameSession.new`][osrlib.crawl.session.GameSession.new]
        to start a game, or [`load_game`][osrlib.persistence.load_game] to restore one, and both
        call this constructor. It checks canonical area and feature references and bundled
        catalog ids, but it doesn't run the rest of
        [`validate_adventure`][osrlib.crawl.adventure.validate_adventure]. It doesn't assign
        character ids.

        Args:
            party: The party, in marching order, with ids already assigned.
            adventure: The adventure content.
            ruleset: The ruleset in play.
            streams: The seeded random streams.
            master_seed: The seed those streams came from, kept so that `load_game` can rebuild them.
            player_handle_key: A server-side key of at least 32 bytes for the opaque feature
                handles in [`PlayerView`][osrlib.crawl.views.PlayerView]. Leave it out to derive a
                deterministic key from `master_seed`. A seed-derived handle is a deterministic
                pseudonym, not confidential from someone who knows or can guess the seed.
            _saved_states: Internal to `load_game`. Attach the validated blocks once, including the saved dungeon.
            _campaign_place: Internal to `load_campaign`. Reuse the placement checked on the shared map.

        Raises:
            ValueError: If `player_handle_key` is shorter than 32 bytes, or if `ruleset` has `referee="absent"` with
                `companion_control="referee"`.
            ContentValidationError: If the party has more than
                [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members, or a member's id is longer than
                [`MAX_ID_LENGTH`][osrlib.crawl.adventure.MAX_ID_LENGTH]. Also if a party member has no id or an empty
                one, or two members have the same id, since the views and the commands address members by id, and
                [`GameSession.new`][osrlib.crawl.session.GameSession.new] assigns them. It's raised if
                [`Party.columns`][osrlib.crawl.party.Party.columns] is above 100, the most members a party can have,
                or if a member carries an item over a limit that an adventure's own items have, such as
                [`MAX_TEMPLATE_LENGTH`][osrlib.crawl.adventure.MAX_TEMPLATE_LENGTH].
                The first of these limits that the party breaks, in this order, is the one reported. It's
                raised too if the adventure bundles monster, item, or spell ids that
                collide with the built-in catalogs or with each other, or if it fails one of the
                checks of [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] whose
                failure would make a command raise: a bundled monster's or an area's treasure type
                letter that isn't a treasure type, an entrance off the grid, a keyed encounter's or a
                wandering table's unknown monster, a keyed encounter's alignment outside its monster's
                options, a feature's unknown item or magic item, or a transition, or a trap's
                transition, that leads to a level that doesn't exist or to a cell off its grid, or a hidden
                stairs, trapdoor, or chute that shares its cell with another. These
                checks still run for `load_game`, which doesn't run the other checks on a saved
                adventure.
        """
        if player_handle_key is not None and (not isinstance(player_handle_key, bytes) or len(player_handle_key) < 32):
            raise ValueError("player_handle_key must contain at least 32 bytes")
        # The ruleset refuses this pair itself, but pydantic's `copy` and `model_construct` skip its validators, and a
        # save with the pair wouldn't load.
        if ruleset.referee == "absent" and ruleset.companion_control == "referee":
            raise ValueError('companion_control "referee" needs a referee, and the ruleset\'s referee is "absent"')
        _check_party(party)
        placed = _campaign_place or _bundled_place(adventure)
        _validate_canonical_references(adventure, placed=placed)
        self.adventure = adventure
        """The adventure being played: its town, dungeons, quests, and any content it bundles. It's
        frozen, and a save contains a copy of it, so a saved game needs no other file to
        load."""
        self.party_state: PartyState
        """The [`PartyState`][osrlib.crawl.states.PartyState] for this run. Read the members, clock, effects,
        employer reputations, and current trip here. [`clock`][osrlib.crawl.session.GameSession.clock] and
        [`ledger`][osrlib.crawl.session.GameSession.ledger] refer to the same objects as the fields on this block."""
        self.setting_state: SettingState
        """The [`SettingState`][osrlib.crawl.states.SettingState] for the current and previous towns.
        Index [`SettingState.towns`][osrlib.crawl.states.SettingState.towns] by `"<setting ID>:<town ID>"` on a map
        or by [`AdventureState.key`][osrlib.crawl.states.AdventureState.key] without one. Index
        [`SettingState.regions`][osrlib.crawl.states.SettingState.regions] by setting ID."""
        # Start quests in document order. A load uses these defaults if the save omits quest progress.
        quests = {
            quest.id: QuestState(
                status="active" if quest.activation is None else "inactive",
                objectives={
                    objective.id: ObjectiveState(revealed=not objective.hidden, complete=False)
                    for objective in quest.objectives
                },
            )
            for quest in adventure.quests
        }
        self.adventure_state: AdventureState
        """The [`AdventureState`][osrlib.crawl.states.AdventureState] for this run. Read changes to the
        dungeon, creatures, flags, quests, and journal here. [`flags`][osrlib.crawl.session.GameSession.flags]
        and [`dungeon_state`][osrlib.crawl.session.GameSession.dungeon_state] refer to fields in this block."""
        catalog, conflicts = _effective_monsters(_bundled_monsters(adventure), load_monsters())
        if lines := conflicts.lines("monster"):
            raise ContentValidationError("adventure bundles colliding monster ids:\n" + "\n".join(lines))
        self._monster_catalog = catalog
        equipment, item_conflicts = _effective_equipment(adventure, load_equipment())
        if lines := item_conflicts.lines("item"):
            raise ContentValidationError("adventure bundles colliding item ids:\n" + "\n".join(lines))
        self._equipment_catalog = self._all_equipment = equipment
        spells, spell_conflicts = _effective_spells(adventure, load_spells())
        if lines := spell_conflicts.lines("spell"):
            raise ContentValidationError("adventure bundles colliding spell ids:\n" + "\n".join(lines))
        self._spell_catalog = self._all_spells = spells
        self._carried_spells: dict[str, SpellTemplate] = {}
        # The adventure never changes in a session, so its authored valuables are read once, here, where a new
        # session and a loaded save are both built.
        self._authored_pieces = _authored_pieces(adventure)
        self._valuable_ids = frozenset(self._authored_pieces)
        self._placed = placed
        # The hours day begins and ends. A map's replace the adventure's.
        sky = adventure if placed is None else placed.setting
        self._day_hours = (sky.dawn_hour, sky.dusk_hour)
        lines = _play_reference_problems(
            adventure,
            catalog,
            equipment,
            load_magic_items(),
            spells,
            placed,
            setting_checked=_campaign_place is not None,
        )
        if lines:
            raise ContentValidationError("adventure refers to what play can't find:\n" + "\n".join(lines))
        # The player view's usages of each spell form, keyed by spell id and whether the form is the reverse, and the
        # keys and effects of each spell's usages that shoot missiles, by form. Both depend on the catalog alone,
        # which never changes in a session, so `views._spell_mode_views` and `views._missile_counts` build each one
        # once.
        self._spell_mode_views: dict[tuple[str, bool], tuple[Any, ...]] = {}
        # The player view's hexes at their true addresses, which never change in a session either.
        self._hex_views: dict[str, Any] = {}
        self._missile_effects: dict[str, tuple[Any, Any]] | None = None
        # The catalog's spells by id, which `views._spell_names` builds once.
        self._spells_by_id: dict[str, Any] | None = None
        # The adventure's levels and areas by id, which `_adventure_index` builds once.
        self._adventure_index: Any = None
        # Whether a command is running, and how many have begun, not counting those that a listener executed. The
        # interpreter reads the number to give each a budget of its own.
        self._executing = False
        self._commands_begun = 0
        # Each party member's class, level, and spell book, and the `preparable_spells` and `learnable_spells` that
        # `_spells._spell_lists` computed from them. It computes them again when one of the three differs. A save
        # doesn't include them.
        self._spell_lists: dict[str, tuple[Any, int, tuple[str, ...], tuple[str, ...], tuple[str, ...]]] = {}
        # The last level and cell `battle._formation_width` measured, and the frontage it found there, in cells.
        self._frontage: tuple[Any, tuple[int, int], int] | None = None
        # The party's ranks and each group's front rank as the players last learned them in the running battle
        # command, which `battle._ranks_check` compares against. A save doesn't include them.
        self._ranks_stated: tuple[Any, Any] | None = None
        # The monster groups' turns in the battle round being resolved, which `battle._MonsterTurns` keeps, or None
        # between rounds. A save doesn't include it.
        self._monster_turns: Any = None
        # The members whose battle declaration this round names a living creature (see `battle._named_fizzle_reason`).
        self._struck_alive: frozenset[str] = frozenset()
        # The members whose use of an unidentified device in this battle round does nothing (see
        # `battle._masked_device_use`). A save doesn't include it.
        self._masked_device_uses: frozenset[str] = frozenset()
        # The members whose unidentified staff, aimed at a group, takes a strike's place in this battle round and hasn't
        # come up yet (see `battle._strike_staff`). A save doesn't include it.
        self._held_staff_uses: set[str] = set()
        # The traps that have rolled their spring die in the command being run, which `_arrival._spring_check` reads so
        # a trap rolls at most once in a command. `execute` empties it. A save doesn't include it.
        self._rolled_traps: set[str] = set()
        # The dead whom the command being run laid on the grid of a battle on a hex, who fell before it (see
        # `_tactical_battle._lay_bodies`). A save doesn't include it.
        self._bodies_laid: set[str] = set()
        # The round of each death on the road during the command under way, which can end long after it.
        self._death_rounds: dict[str, int] = {}
        # The confused combatants who made this battle round's confusion save, so act with free will until the round
        # ends (see `battle._confusion_saves`). Empty between rounds. A save doesn't include it.
        self._free_will: frozenset[str] = frozenset()
        # The combatants whose confusion save this battle round has already been settled, so the round never gives one
        # two saves (see `battle._late_confusion_saves`). Empty between rounds. A save doesn't include it.
        self._confusion_checked: frozenset[str] = frozenset()
        self.ruleset = ruleset
        """The ruleset in play. Its options settle the rules that B/X leaves open, like when
        experience is awarded. See
        [the adaptations register](https://mmacy.github.io/osrlib-python/adaptations/), the page
        that lists where osrlib settles an ambiguous rule or supplies a default."""
        self.streams = streams
        """The session's named random streams. Everything the engine rolls comes from one of them,
        and a save contains their positions, so a restored game continues the same way."""
        self.master_seed = master_seed
        """The seed the streams were built from. A save contains it and no view does, because
        knowing it would let a player predict every roll to come."""
        self._player_handle_key: bytes | None = player_handle_key
        if _saved_states is None:
            key = _adventure_key(adventure.name)
            party_state = PartyState(party=party, start_hour=adventure.start_hour)
            setting_state = SettingState()
            adventure_state = AdventureState(key=key, quests=quests)
            _journey._open_place(party_state, setting_state, adventure_state, placed)
        else:
            party_state, setting_state, adventure_state = _saved_states
            if "quests" not in adventure_state.model_fields_set:
                adventure_state.quests = quests
        self._attach_states(party_state, setting_state, adventure_state)
        self.opening: dict[str, object] | None = None
        """A snapshot of the game before the first command.

        [`GameSession.new`][osrlib.crawl.session.GameSession.new] records the initial party, setting,
        and adventure states, the adventure key and digest, the seed, the ruleset, and the engine version.
        [`Campaign.open`][osrlib.crawl.campaign.Campaign.open] adds `campaign_id` and `run_number` together.
        [`Campaign.check_close`][osrlib.crawl.campaign.Campaign.check_close] checks both and compares a digest
        of the opening, without its listener data. Treat this dictionary as read-only. Play changes only the live state.

        [`save_game`][osrlib.persistence.save_game] includes the snapshot in `payload["run"]["opening"]`.
        [`replay_session`][osrlib.persistence.replay_session] checks the adventure digest only under
        the version that recorded it. Neither view includes the opening because it contains the seed.

        The value is `None` if you called the constructor directly or loaded a save without an opening,
        including any save from before 3.0. Saving that game again doesn't create an opening."""
        mode = _journey._mode_here(self)
        self.mode = mode
        """The current [`SessionMode`][osrlib.crawl.commands.SessionMode] determines which commands you can send.
        A first visit starts in `town`, or in `traveling` if the party stopped on the road of the same map. A return
        visit starts in `returning`."""
        self._entry_hexes: frozenset[str] = _entry_hexes(adventure)
        self._time_marks: tuple[tuple[int, str | None, frozenset[bool]], ...] = _time_marks(adventure)
        # The `turns` and `since_flag` pairs the adventure's time-elapsed patterns name, each once, in the order they
        # first appear, with the values of `repeats` each one has: the counts whose marks `advance_rounds` reports. A
        # save doesn't include them, because the adventure does.
        self.held_commands: list[JoinParty | LeaveParty | PlaceParty] = []
        """Commands queued by [`HoldUntilEncounterEnds`][osrlib.crawl.commands.HoldUntilEncounterEnds].
        Companion changes and returns to town wait in order until no encounter is open. A save preserves the
        list and each command's `source`. Only the referee sees pending commands, in
        [`RefereeView.held_commands`][osrlib.crawl.views.RefereeView.held_commands]."""
        self.listeners: list[Listener] = []
        """The registered listeners, in the order they run. Listeners are code, so they aren't
        saved: register them again after a load."""
        # How many times the session has called each listener's handle, by key. `execute` reads it to
        # tell whether a call ran again inside itself. A save doesn't include it.
        self._listener_calls: dict[str, int] = {}
        self.command_log: list[Command] = []
        """Every accepted command, in order. Refused commands are absent, because they changed
        nothing. A [`Rest`][osrlib.crawl.commands.Rest] of several days and a
        [`Wait`][osrlib.crawl.commands.Wait] with `until_pursuit_ends` are here as the one-day rests and
        the one-round waits that ran, and a long rest closes with a
        [`ConcludeRest`][osrlib.crawl.commands.ConcludeRest].
        [`replay_session`][osrlib.persistence.replay_session] runs these commands from the saved
        [`opening`][osrlib.crawl.session.GameSession.opening]. Pass a separate log to
        [`replay_game`][osrlib.persistence.replay_game] along with the original inputs."""
        self.event_log: list[Event | dict] = []
        """Everything that has happened, in order. Entries are events. A session restored from a
        save may also contain a raw mapping for an event this version of the library has no class
        for. The session keeps such a mapping rather than dropping it."""
        self.encounter: EncounterState | None = None
        """The encounter under way, as an [`EncounterState`][osrlib.crawl.encounter.EncounterState],
        or `None`. It contains the monster groups, their distances, the monsters' reaction to the
        party, and any chase in progress."""
        self.battle: BattleState | None = None
        """The battle under way, as a [`BattleState`][osrlib.crawl.battle.BattleState], or `None`.
        It contains the round number and the rest of the battle's state from one round to the next."""
        self._handlers: dict[type[Command], Any] | None = None
        self._member_facts: _MemberFacts | None = None  # Set only while a player view is being built.
        # Runtime extension points that you register again after a load, like listeners.
        # Policies are code, so they are never serialized.
        self.action_policies: dict[str, object] = {}
        """Action policies for monster groups, keyed by encounter group id. To choose a group's
        actions yourself, write an [`ActionPolicy`][osrlib.crawl.battle.ActionPolicy] and set
        `session.action_policies[group.id]` to it, where `group` is an
        [`EncounterGroup`][osrlib.crawl.encounter.EncounterGroup] from `session.encounter.groups`.
        Without an entry, a group uses the built-in policy for its kind. Policies are code, so they
        aren't saved: register them again after a load."""
        if _saved_states is None:
            _journey._survey(self)

    @classmethod
    def new(
        cls,
        party: Party | PartyState,
        adventure: Adventure,
        *,
        seed: int,
        ruleset: Ruleset | None = None,
        player_handle_key: bytes | None = None,
        key: str | None = None,
        setting_state: SettingState | None = None,
        adventure_state: AdventureState | None = None,
        setting: Setting | None = None,
        placement: AdventurePlacement | None = None,
    ) -> GameSession:
        """Start a game for a first visit or a return to an adventure.

        To continue with the same party, pass the [`PartyState`][osrlib.crawl.states.PartyState] from
        [`hand_off`][osrlib.crawl.session.GameSession.hand_off] or
        [`load_party_state`][osrlib.persistence.load_party_state].
        The new [`GameSession`][osrlib.crawl.session.GameSession] copies the state, including the clock, ID counters,
        and effects on members. A curse with 20 days left still has 20 days left. To resume the same game where
        you saved it, use [`load_game`][osrlib.persistence.load_game].

        To return to an adventure, pass the party and towns from the party's latest hand-off. Pass the original
        adventure and the [`AdventureState`][osrlib.crawl.states.AdventureState] from its last visit. Items from
        that adventure regain their local IDs, such as `silver-key`. The game starts in `returning`. Register
        listeners, then execute [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure] to resolve the time
        away. The game refuses every other command until then.

        To play on a map, pass a `setting` and a `placement`, or an adventure that bundles them. The first game on a
        map starts in the adventure's home town. A party that comes from another adventure on the same map starts where
        it stopped, in a town or on the road, with any open trip still open. On the road without an open trip, the
        game opens one. Pass the `setting_state` from the hand-off along with the party. Each flag paired in
        [`AdventurePlacement.flags`][osrlib.crawl.adventure.AdventurePlacement.flags] starts with the setting's
        current value and last write round, even on a return.

        For a fresh start at round zero, put characters from
        [`create_character`][osrlib.core.character.create_character] in a [`Party`][osrlib.crawl.party.Party].
        The game uses that party directly. If you supply characters from an earlier game, `new` updates them in place.

        - If the same object appears twice in one pack or in two different packs, each copy becomes independent.
        - Each ID counter advances past existing IDs. When magic items or valuables share an instance ID,
          the first in inventory lookup order retains it and each duplicate gets a new ID.
        - The engine removes conditions linked to old effects and clears stat modifiers. Death persists.
          Each petrified member gets a new petrification effect that a cure can end.
        - Equipped magic items grant their effects again. A staff of healing forgets the days it healed each target.

        If an unidentified bag of holding already reduces a member's load because they have more than
        600 coins of treasure outside identified bags, the game identifies it before the first view.
        With [`Ruleset.referee`][osrlib.core.ruleset.Ruleset.referee] set to `"absent"`, a retainer or companion
        with no controller gets one here. The employer controls a retainer and the first living player character
        controls a companion. These changes emit no events.

        To add a member once play has begun, execute
        [`AddMember`][osrlib.crawl.commands.AddMember]. It gives the new member the next
        `character-NNNN` id from the session's [`IdAllocator`][osrlib.core.monsters.IdAllocator].
        Don't append to `party.members` yourself, because the command log wouldn't record the
        change, and a replay wouldn't have the member.

        Use [`check_new`][osrlib.crawl.session.GameSession.check_new] to check the same inputs before offering
        a start. For a networked game, use a fresh seed and a separate random player-handle key for each run.
        Store both in the server-side save. Anyone who knows the seed can reproduce seed-derived feature handles.

        Args:
            party: A `Party` in marching order or a `PartyState` from a hand-off. Each member without an ID
                gets the next `character-NNNN` ID. Existing member IDs stay the same.
            adventure: The [`Adventure`][osrlib.crawl.adventure.Adventure] to play. It starts from the beginning
                unless you pass `adventure_state`.
            seed: The master seed for this run's random streams.
            ruleset: The ruleset options in play. Defaults to a stock
                [`Ruleset`][osrlib.core.ruleset.Ruleset].
            player_handle_key: A server-side key of at least 32 bytes for opaque feature handles.
                Leave it out for deterministic seed-derived pseudonyms when you run the library
                directly.
            key: The [`adventure key`][osrlib.crawl.states.AdventureState.key] distinguishes content from different
                adventures. Without a map it also identifies the town. Omit it to derive a free key from the name.
                Towns and adventures on maps reserve their keys even after victory. A return uses the key of
                `adventure_state`, so omit it there or pass the same one.
            setting_state: The [`SettingState`][osrlib.crawl.states.SettingState] to copy from the hand-off.
                Required to continue an open trip. Otherwise omit it for fresh town and region records.
            adventure_state: The [`AdventureState`][osrlib.crawl.states.AdventureState] to copy for a return, from the
                party's latest hand-off of this adventure. An older copy can pass validation and let the party
                collect the same rewards twice. A [`Campaign`][osrlib.crawl.campaign.Campaign] tracks the
                latest state for you. The return needs a `PartyState` whose clock is at or past
                [`left_round`][osrlib.crawl.states.AdventureState.left_round]. Omit it for a fresh start.
            setting: The [`Setting`][osrlib.crawl.adventure.Setting] whose map to play on. With `placement`, it replaces
                the pair that the adventure bundles. The session's
                [`adventure`][osrlib.crawl.session.GameSession.adventure] is then a copy that bundles this pair, so a
                save has it once.
            placement: Where the adventure is on that map. Pass it with `setting`, or omit both.

        Returns:
            A game with an empty command log, ready for [`execute`][osrlib.crawl.session.GameSession.execute]. It's in
                `town`, in `traveling` if the party stopped on the road, or in `returning` if you passed
                `adventure_state`.

        Raises:
            StartRefused: The adventure, party, setting, or adventure state failed validation, the party fell or has
                a trip open that can't go on here, the requested key is in use, the party or `setting_state` names a
                hex or a town the map lacks, or the adventure state belongs to another adventure or party. Read
                [`StartRefused`][osrlib.errors.StartRefused] for details and `check_new` for the codes. A refusal leaves
                member IDs unchanged.
            ValueError: The player-handle key is shorter than 32 bytes, the supplied adventure key isn't a string,
                has an invalid format, or isn't the key of `adventure_state`, only one of `setting` and `placement` is
                given, or the ruleset combines `referee="absent"` with `companion_control="referee"`.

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

            rules = Ruleset()
            stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
            hero = create_character(
                name="Hild",
                class_id="fighter",
                alignment=Alignment.LAWFUL,
                ruleset=rules,
                stream=stream,
            ).character
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
            adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))

            session = GameSession.new(Party(members=[hero]), adventure, seed=7)
            print(session.mode.value, session.clock.rounds, hero.id)
            # town 0 character-0001
            ```
        """
        session = _start._start(
            cls,
            party,
            adventure,
            seed=seed,
            ruleset=ruleset,
            player_handle_key=player_handle_key,
            key=key,
            setting_state=setting_state,
            adventure_state=adventure_state,
            setting=setting,
            placement=placement,
        )
        session.opening = _take_opening(session)
        return session

    @classmethod
    def check_new(
        cls,
        party: Party | PartyState,
        adventure: Adventure,
        *,
        seed: int,
        ruleset: Ruleset | None = None,
        player_handle_key: bytes | None = None,
        key: str | None = None,
        setting_state: SettingState | None = None,
        adventure_state: AdventureState | None = None,
        setting: Setting | None = None,
        placement: AdventurePlacement | None = None,
    ) -> tuple[Rejection, ...]:
        """Check whether [`new`][osrlib.crawl.session.GameSession.new] can start this game without changing the inputs.

        Use the same arguments you plan to pass to `new`. The engine reports an invalid adventure or party
        on its own. On refusal, `new` raises
        [`StartRefused`][osrlib.errors.StartRefused] with the same rejections and a detailed message.

        - `session.start.adventure_invalid` means [`validate_adventure`][osrlib.crawl.adventure.validate_adventure]
          refused the adventure. Call it for details.
        - `session.start.setting_invalid` means [`validate_setting`][osrlib.crawl.adventure.validate_setting] refused
          the `setting` you passed, and `session.start.placement_invalid` means
          [`validate_placement`][osrlib.crawl.adventure.validate_placement] refused the adventure where you placed it.
          Call them for details.
        - `session.start.wrong_setting` means the party or `setting_state` names a hex or a town that the map doesn't
          have. Pass the setting they come from.
        - `session.start.party_invalid` covers duplicate member IDs, more than
          [`MAX_PARTY_MEMBERS`][osrlib.crawl.party.MAX_PARTY_MEMBERS] members, more than 100 columns,
          a member ID over [`MAX_ID_LENGTH`][osrlib.crawl.adventure.MAX_ID_LENGTH], or an item over a limit
          such as [`MAX_TEMPLATE_LENGTH`][osrlib.crawl.adventure.MAX_TEMPLATE_LENGTH]. It also covers invalid
          party or town data, conflicting item definitions, and effects in the party's ledger on targets outside
          the party. No ID counter may exceed `10**12`,
          including after assigning missing member IDs and replacing duplicate IDs in a plain party.
          In a `PartyState`, two magic items or two valuables can't share an instance ID.
        - `session.start.party_fallen` means nobody stands or the party is still fallen. Rescue a member or use
          [`CarryOn`][osrlib.crawl.commands.CarryOn] in the original game before handing off again.
        - `session.start.expedition_open` means the party is still on a trip. Finish the trip and hand off. A trip on
          the road can go on only on the same map, with the `setting_state` from the hand-off.
        - `session.start.key_in_use` identifies the conflicting `key` in `params`. A town or a map in `setting_state` or
          [`PartyState.away`][osrlib.crawl.states.PartyState.away] uses it, the party or a town refers to
          content from that adventure, or
          [`PartyState.needed`][osrlib.crawl.states.PartyState.needed] includes the key. Omit `key` to let the game
          choose a free one. A return never gets this code.

        When you supply `adventure_state`, also check for these codes.

        - `session.start.adventure_state_invalid` means the state fails save validation or lacks
          [`left_round`][osrlib.crawl.states.AdventureState.left_round]. Use the copy from the last hand-off.
        - `session.start.wrong_adventure` means the quest or objective IDs differ, a character or place is
          missing, or `PartyState.needed` lists an item this adventure doesn't require. Pass the original adventure.
        - `session.start.wrong_party` means you passed a plain party, its clock precedes `left_round`, its ID
          counters or effects conflict with the state, or a parked effect targets a party member. Pass the
          `PartyState` from the party's latest hand-off.

        Args:
            party: A [`Party`][osrlib.crawl.party.Party] for a fresh start or a
                [`PartyState`][osrlib.crawl.states.PartyState] from a hand-off.
            adventure: The adventure to validate.
            seed: The proposed master seed.
            ruleset: Rules for the new game. Defaults to [`Ruleset`][osrlib.core.ruleset.Ruleset]().
            player_handle_key: Optional server key of at least 32 bytes for feature handles.
            key: An explicit [`key`][osrlib.crawl.states.AdventureState.key] or `None` for automatic selection.
                For a return, omit it or pass the key of `adventure_state`.
            setting_state: Towns to include when checking the start and choosing a key.
            adventure_state: The adventure's state for a return, or `None` for a fresh start.
            setting: The setting whose map to play on, or `None` for the one the adventure bundles, if any.
            placement: Where the adventure is on that map. Pass it with `setting`.

        Returns:
            An empty tuple if the game can start. Otherwise, the tuple contains the refusals.

        Raises:
            ValueError: The supplied adventure key isn't a string, has an invalid format, or isn't the key of
                `adventure_state`, only one of `setting` and `placement` is given, the player-handle key is too short,
                or the ruleset is incompatible, as for `new`.

        Examples:
            ```python
            from osrlib.core.character import CHARACTER_CREATION_STREAM
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.adventure import TownSpec
            from osrlib.crawl.generation import generate_adventure
            from osrlib.crawl.party import Party
            from osrlib.crawl.party_generation import generate_party
            from osrlib.crawl.session import GameSession

            stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
            rolled = generate_party(count=2, ruleset=Ruleset(), stream=stream)
            party = Party(members=list(rolled.characters))
            adventure = generate_adventure(name="Mines", town=TownSpec(name="Ash"), seed=11).adventure
            problems = GameSession.check_new(party, adventure, seed=7)
            print(problems, party.members[0].id)
            # () None
            ```
        """
        try:
            _start._start(
                cls,
                party.model_copy(deep=True) if isinstance(party, Party) else party,
                adventure,
                seed=seed,
                ruleset=ruleset,
                player_handle_key=player_handle_key,
                key=key,
                setting_state=setting_state,
                adventure_state=adventure_state,
                setting=setting,
                placement=placement,
            )
        except StartRefused as refused:
            return refused.rejections
        return ()

    def _attach_states(
        self, party_state: PartyState, setting_state: SettingState, adventure_state: AdventureState
    ) -> None:
        """Attach the state blocks when starting, loading, or replaying a game.

        Link doors to the adventure and resolve the definitions the blocks carry.
        """
        self.party_state = party_state
        self.setting_state = setting_state
        self.adventure_state = adventure_state
        self.dungeon_state = adventure_state.dungeon
        self._use_definitions()
        self._check_hex_piles()

    def _check_hex_piles(self) -> None:
        """Check gear definitions and instance IDs. As in a dungeon, scrolls check their spells on use."""
        if not self.setting_state.regions:
            return
        seen: set[tuple[str, str]] = set()
        for pile in self.dungeon_state.piles.values():
            seen.update(("magic-item", item.instance_id) for item in pile.magic_items)
            seen.update(("valuable", piece.instance_id) for piece in pile.valuables)
        for prefix, instance_id in _start._region_instances(self.setting_state):
            if (prefix, instance_id) in seen:
                raise ContentValidationError(f"a hex pile repeats a {prefix} id {instance_id!r}")
            seen.add((prefix, instance_id))
        for region in _journey._regions_in_play(self.setting_state, self._placed).values():
            definitions = _equipment_ids(self._all_equipment)
            for address, pile in region.piles.items():
                for stack in pile.items:
                    if stack.item_id not in definitions:
                        raise ContentValidationError(f"pile on hex {address} has undefined item {stack.item_id!r}")

    def _check_packs_against_piles(self) -> None:
        """Check pack IDs after a plain party has received replacements, or as saved for a continuing party."""
        taken = set(_start._region_instances(self.setting_state))
        if not taken:
            return
        for member in self.party_state._characters():
            for prefix, item in _start._instances(member):
                if (prefix, item.instance_id) in taken:
                    raise ContentValidationError(f"a hex pile repeats a {prefix} id {item.instance_id!r}")

    @property
    def dungeon_state(self) -> DungeonState:
        """Everything play has changed on top of the adventure's map.

        It holds where the party is, which cells it has walked and seen, door state, found and sprung
        traps, drop piles, and generated caches. The dungeons in the adventure never change.

        When you set it, the session links the new state to this session's adventure. Then
        [`DungeonState.door`][osrlib.crawl.dungeon.DungeonState.door] starts a door with no entry from
        the door's [`DoorSpec`][osrlib.crawl.dungeon.DoorSpec].
        """
        return self.adventure_state.dungeon

    @dungeon_state.setter
    def dungeon_state(self, state: DungeonState) -> None:
        state._start_doors_from(lambda ref: _doors._new_door_state(self.adventure, ref))
        self.adventure_state.dungeon = state
        # The doors that a hold may end on, so an advance on levels with no held door reads no door. The set is
        # rebuilt here, from a new or a loaded state, and the hold code adds to it.
        self._held_door_refs = {ref for ref, door in state.doors.items() if door.held_until_round is not None}

    @property
    def hiring(self) -> HiringState:
        """Return a new, read-only [`HiringState`][osrlib.crawl.hiring.HiringState] on each read.

        Read it again after a command. It combines [`PartyState.reputation`][osrlib.crawl.states.PartyState.reputation]
        with the applicants, departed candidates, and ill will from [`TownState`][osrlib.crawl.states.TownState].

        Assigning to `session.hiring` raises `AttributeError`. Assigning to a field of the frozen result raises
        `pydantic.ValidationError`. Editing its lists or dictionary in place raises `TypeError`.

        Use [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers] to find applicants and
        [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer] to make an offer. The referee can use
        [`SetReputation`][osrlib.crawl.commands.SetReputation] and
        [`SetHiringIllWill`][osrlib.crawl.commands.SetHiringIllWill] to change the penalties.
        """
        town = self._town_state
        return HiringState.model_construct(
            applicants=_ReadOnlyList(town.applicants),
            reputation=_ReadOnlyDict(self.party_state.reputation),
            ill_will=town.ill_will,
            departed_candidates=_ReadOnlyList(town.departed_candidates),
        )

    @property
    def _town_state(self) -> TownState:
        """Hiring and recruitment records for the current town, or the home town while away."""
        return self.setting_state.towns[self._town_key]

    @property
    def _town(self) -> TownSpec:
        """The current town, or the home town while the party is away."""
        return self._towns[self._town_id]

    @property
    def _towns(self) -> dict[str | None, TownSpec]:
        """The towns of the map by id, or the adventure's own under `None` in a game without a map."""
        return {None: self.adventure.town} if self._placed is None else {**self._placed.towns}

    @property
    def _town_id(self) -> str | None:
        """The id of `_town` on the map, or `None` in a game without one."""
        journey = self.party_state.journey
        return self._home_id if journey is None or journey.town is None else journey.town

    @property
    def _home_id(self) -> str | None:
        """The id of the adventure's home town on the map, or `None` in a game without one."""
        return None if self._placed is None else self._placed.home_id

    @property
    def _town_key(self) -> str:
        """The key of `_town` in `SettingState.towns`."""
        town_id = self._town_id
        if self._placed is None or town_id is None:
            return self.adventure_state.key
        return _journey._town_key(self._placed.setting.id, town_id)

    @property
    def metadata(self) -> dict[str, object]:
        """Return the versions a client checks to confirm it's talking to a compatible engine.

        Send it in a handshake, or show it on a debug screen. A save includes the same two values.
        When you pass a save's `engine_version` to [`replay_game`][osrlib.persistence.replay_game],
        it refuses to replay the command log under a different engine version.

        Returns:
            A dict with `schema_version`, the version of the format that saves, commands, and
                events share, and `engine_version`, the installed osrlib version.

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
            from osrlib.versioning import SCHEMA_VERSION

            rules = Ruleset()
            stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
            hero = create_character(
                name="Hild",
                class_id="fighter",
                alignment=Alignment.LAWFUL,
                ruleset=rules,
                stream=stream,
            ).character
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
            adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
            session = GameSession.new(Party(members=[hero]), adventure, seed=7)

            handshake = session.metadata
            print(sorted(handshake), handshake["schema_version"] == SCHEMA_VERSION)
            # ['engine_version', 'schema_version'] True
            ```
        """
        return {"schema_version": SCHEMA_VERSION, "engine_version": engine_version()}

    @property
    def effective_monsters(self) -> MonsterCatalog:
        """Return the monster catalog this [`GameSession`][osrlib.crawl.session.GameSession] uses for lookups.

        Use this catalog to resolve template IDs for spawning, keyed encounters, wandering tables, and listen checks.

        Returns:
            The built-in catalog from [`load_monsters`][osrlib.data.load_monsters] plus any monsters bundled
            with the adventure or its setting. With no additions, this returns the built-in catalog itself.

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
            from osrlib.data import load_monsters

            rules = Ruleset()
            stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
            hero = create_character(
                name="Hild",
                class_id="fighter",
                alignment=Alignment.LAWFUL,
                ruleset=rules,
                stream=stream,
            ).character
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))

            # The adventure bundles a monster of its own, built from the goblin's entry.
            cave_goblin = load_monsters().get("goblin").model_copy(update={"id": "cave_goblin", "name": "Cave Goblin"})
            adventure = Adventure(
                name="A First Delve",
                town=TownSpec(name="Startingdale"),
                dungeons=(crypt,),
                monsters=(cave_goblin,),
            )
            session = GameSession.new(Party(members=[hero]), adventure, seed=7)

            print(session.effective_monsters.get("cave_goblin").name, session.effective_monsters.get("goblin").name)
            # Cave Goblin Goblin
            ```
        """
        return self._monster_catalog

    def _use_definitions(self) -> None:
        """Resolve content already in play from the three attached blocks as well as the public catalogs.

        Refresh the item names of the characters in those blocks, those who are away included. The applicants of a town
        that isn't in play are left alone, because their items can share an id with this adventure's and differ.
        """
        towns = _journey._towns_in_play(self.setting_state, self.adventure_state.key, self._placed).values()
        regions = _journey._regions_in_play(self.setting_state, self._placed).values()
        states = (self.party_state, *towns, *regions, self.adventure_state)
        items = {item.id: item for state in states for item in state.items}
        spells = {spell.id: spell for state in states for spell in state.spells}
        for state in states:
            if any(item != items[item.id] for item in state.items) or any(
                spell != spells[spell.id] for spell in state.spells
            ):
                raise ContentValidationError("conflicting carried definitions")
        self._all_equipment, conflicts = _with_equipment(tuple(items.values()), self.effective_equipment)
        if conflicts.built_in or spells.keys() & {spell.id for spell in self.effective_spells.spells}:
            raise ContentValidationError("carried definition collides with the adventure")
        applicants = [applicant.character for town in towns for applicant in town._people()]
        for character in (*self.party_state._characters(), *self.npcs.values(), *applicants):
            _take_catalog_item_names(self._all_equipment, character)
        self._carried_spells = {key: _carried_spell(spell) for key, spell in spells.items()}
        self._all_spells = self.effective_spells
        if spells:
            self._all_spells = SpellCatalog(spells=(*self.effective_spells.spells, *self._carried_spells.values()))
        self._spells_by_id = self._missile_effects = None
        self._spell_lists.clear()
        self._spell_mode_views.clear()

    def _define_dropped(self, template: ItemTemplate) -> None:
        """Keep the definition of dropped gear that no catalog here has, because a pile records only its id.

        A plain party can bring gear from anywhere. Without the definition nobody could pick it up again.
        """
        defined = _equipment_ids(self._all_equipment) | {item.id for item in load_magic_items().items}
        if template.id not in defined:
            self.adventure_state.items = (*self.adventure_state.items, template)
            self._use_definitions()

    def _member_spells(self, member: Character) -> SpellCatalog:
        """Return the public catalog plus the spells already written in this member's visible book."""
        if member.id in _referee_companion_ids(self):
            return self.effective_spells
        own = tuple(self._carried_spells[i] for i in dict.fromkeys(member.spell_book) if i in self._carried_spells)
        return SpellCatalog(spells=(*self.effective_spells.spells, *own)) if own else self.effective_spells

    def _named_spell(self, spell_id: str) -> SpellTemplate:
        """Resolve a player's choice. A hidden spell and an unknown one get the same refusal."""
        from osrlib.crawl.views import _shown_spell_ids, _spell_sources

        if spell_id in self._carried_spells and spell_id in _shown_spell_ids(*_spell_sources(self)):
            return self._carried_spells[spell_id]
        return self.effective_spells.get(spell_id)

    @property
    def effective_equipment(self) -> EquipmentCatalog:
        """Return the built-in equipment catalog plus the adventure's bundled items.

        Use this catalog to look up equipment for treasure caches and
        [`GrantItem`][osrlib.crawl.commands.GrantItem]. The town shop sells only built-in equipment.

        Equipment from other adventures is absent from this catalog. The party can still use it,
        drop it and pick it up again. For names to display, look up the full ID, including any
        `@<key>/` prefix, in [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names].

        Returns:
            The catalog. For an adventure that bundles nothing, it's the built-in catalog.

        Examples:
            ```python
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.adventure import Adventure, TownSpec
            from osrlib.crawl.commands import GrantItem
            from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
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
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
            adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
            session = GameSession.new(Party(members=[hero]), adventure, seed=7)

            result = session.execute(GrantItem(character_id=hero.id, item_id="lantern", quantity=1))
            acquired = result.events[0]
            print([session.effective_equipment.get(item_id).name for item_id in acquired.item_ids])
            # ['Lantern']
            ```
        """
        return self._equipment_catalog

    @property
    def effective_spells(self) -> SpellCatalog:
        """Return the built-in spell catalog plus the adventure's bundled spells.

        Use this catalog to look up spells available to recruits and characters learning a new
        spell. [`load_spells`][osrlib.data.load_spells] includes only the built-in spells.

        This catalog excludes spells from other adventures. With a saved definition, a caster
        can prepare such a spell from a book the players can see. A referee-controlled companion
        can't prepare it because [`PlayerView`][osrlib.crawl.views.PlayerView] hides their book.
        They can cast a memorized copy only if the view shows the spell ID elsewhere. Send the
        full ID, such as `@mines/glow`, when issuing a command.

        Build menus from [`MemberView.preparable_spells`][osrlib.crawl.views.MemberView.preparable_spells]
        and [`MemberView.learnable_spells`][osrlib.crawl.views.MemberView.learnable_spells]. These lists
        account for the caster's class, book and slots. Look up the IDs in
        [`PlayerView.spell_names`][osrlib.crawl.views.PlayerView.spell_names],
        [`PlayerView.reversed_spell_names`][osrlib.crawl.views.PlayerView.reversed_spell_names],
        [`PlayerView.spell_levels`][osrlib.crawl.views.PlayerView.spell_levels] and
        [`PlayerView.spell_modes`][osrlib.crawl.views.PlayerView.spell_modes]. A player who guesses
        the ID of a hidden spell from another adventure gets the same response to
        [`CastSpell`][osrlib.crawl.commands.CastSpell] as for an unknown spell.

        If the game lacks a spell's definition, the ID stays on the character.
        [`PrepareSpells`][osrlib.crawl.commands.PrepareSpells] rejects that spell with
        `magic.memorize.unknown_spell`. `CastSpell` and battle casts reject it with
        `magic.cast.unknown_spell`. [`LearnSpell`][osrlib.crawl.commands.LearnSpell] rejects any
        addition to a book containing it with `magic.book.unknown_spell` because the game needs
        every spell's level to check the space left. Level drain leaves an unknown memorized
        spell in place and counts it against no slot.

        Returns:
            The catalog. For an adventure that bundles no spells, it's the built-in catalog.

        Examples:
            ```python
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.core.spells import SpellTemplate
            from osrlib.crawl.adventure import Adventure, TownSpec
            from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
            from osrlib.crawl.party import Party
            from osrlib.crawl.session import GameSession
            from osrlib.data import load_spells

            rules = Ruleset()
            stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
            hero = create_character(
                name="Hild",
                class_id="fighter",
                alignment=Alignment.LAWFUL,
                ruleset=rules,
                stream=stream,
            ).character
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))

            # The adventure bundles a spell made from the shield spell's entry.
            shield = load_spells().get("shield")
            glimmer = SpellTemplate.model_validate({**shield.model_dump(), "id": "glimmer", "name": "Glimmer"})
            adventure = Adventure(
                name="A First Delve",
                town=TownSpec(name="Startingdale"),
                dungeons=(crypt,),
                spells=(glimmer,),
            )
            session = GameSession.new(Party(members=[hero]), adventure, seed=7)

            print(session.effective_spells.get("glimmer").name, session.effective_spells.get("shield").name)
            # Glimmer Shield
            ```
        """
        return self._spell_catalog

    @property
    def valuable_ids(self) -> frozenset[str]:
        """Return the authored ids of the gems and jewellery the adventure places in its caches or grants.

        Each is the [`id`][osrlib.crawl.dungeon.ValuableSpec.id] of a
        [`ValuableSpec`][osrlib.crawl.dungeon.ValuableSpec], or the
        [`id`][osrlib.crawl.commands.GrantValuable.id] of a `GrantValuable` in a trigger's consequences or a quest's
        rewards, and the set leaves out pieces with none. In this session
        such an id names the valuable and nothing else: a
        [`HasItemCondition`][osrlib.crawl.gates.HasItemCondition], an
        [`ItemAcquiredPattern`][osrlib.crawl.triggers.ItemAcquiredPattern], and a
        [`RemoveItem`][osrlib.crawl.commands.RemoveItem] that name it look only at valuables, even when a member
        carries an item with the same catalog id, such as gear another adventure bundled. Pass it as the
        `valuable_ids` of [`condition_holds`][osrlib.crawl.gates.condition_holds] or
        [`first_holder`][osrlib.crawl.gates.first_holder] to answer as the session does.

        Returns:
            The ids, read from the adventure when the session was built or loaded.
        """
        return self._valuable_ids

    # ------------------------------------------------------------------ dispatch

    def _handler_table(self) -> Mapping[type[Command], Any]:
        """Return this session's command-to-handler table, built once and cached on the instance.

        Built the first time this session dispatches a command, by merging the private handler tables of
        the hiring, exploration, encounter, and battle modules with the referee handlers this module defines. The
        import happens inside the call rather than at the top of this module because those three
        modules import [`GameSession`][osrlib.crawl.session.GameSession] from here at their top
        level: importing them before this module has finished defining the class would fail. Each
        session builds a separate table, so replacing a handler on one session never affects
        another.
        """
        if self._handlers is None:
            from osrlib.crawl import (
                _away,
                _class_choice,
                _hiring,
                _lifecycle,
                _tactical_actions,
                _tactical_turns,
                _travel,
                battle,
                encounter,
                exploration,
            )

            self._handlers = {
                **_REFEREE_HANDLERS,
                **_returning._HANDLERS,
                **_hiring._HANDLERS,
                **_companions._HANDLERS,
                **_expeditions._HANDLERS,
                **_pay._HANDLERS,
                **_class_choice._HANDLERS,
                **_lifecycle._HANDLERS,
                **_away._HANDLERS,
                **exploration._HANDLERS,
                **_travel._HANDLERS,
                **encounter._HANDLERS,
                **battle._HANDLERS,
                **_tactical_turns._HANDLERS,
                **_tactical_actions._HANDLERS,
            }
        return self._handlers

    def execute(self, command: Command) -> CommandResult:
        """Execute one command and return everything it caused.

        This is the loop you run: build a command from
        [`osrlib.crawl.commands`][osrlib.crawl.commands], pass it here, check `accepted`, and
        render either the rejections or the events. The command log records only what this method
        executes, so if you change state only through it, you can always replay the game.

        Validation runs first and changes nothing: a refused command draws no dice, spends no game
        time, changes no state, and stays out of the command log. A rejection is the game refusing
        the action, not an error. Show it to the player in your own words, from its `code` and
        `params`. The
        [rejection codes reference](https://mmacy.github.io/osrlib-python/reference/rejection-codes/)
        lists every code.

        After an accepted command applies, the session identifies each member's bag of holding that
        now takes treasure, because the treasure outside the member's identified bags weighs more than
        600 coins and taking treasure is the bag's first use, and
        an [`ItemIdentifiedEvent`][osrlib.crawl.events.ItemIdentifiedEvent] follows the handler's
        events for each one. Then the session records each party member's death with what
        killed them. If the command's events killed or petrified a member, or a retainer quit, and that
        left no member standing, which means neither dead nor turned to stone, the session ends in `game_over`,
        and the engine emits a [`GameOverEvent`][osrlib.crawl.events.GameOverEvent]. A later reward or trigger
        can bring the party to town for a rescue, so check the final mode after the command returns.

        A [`Rest`][osrlib.crawl.commands.Rest] of several days and a [`Wait`][osrlib.crawl.commands.Wait] with
        `until_pursuit_ends` run as the one-day rests or the one-round waits they stand for, each with every step
        above, and the command log lists those. When the session ends partway through, the command stops there.

        The session then settles who may see each event. A
        [`HitPointsReportedEvent`][osrlib.core.events.HitPointsReportedEvent] about a party member comes back with
        player visibility, because the player's view states each member's hit points, so a player's client can follow
        them through the command. One about any other creature, a monster, an NPC adventurer, or a companion the
        referee controls, whose sheet the players don't see, keeps the referee visibility that the rules gave it.

        If the command's events killed a monster outside a battle and left no monster of the open encounter alive,
        the encounter ends with the outcome `"victory"` before any of those steps, as a won battle ends it, with the
        experience for each slain monster and the keyed area's record. So a death in the closing advance of the clock
        is recorded, and can end the session, as after a battle.

        The result contains the whole chain in log order: the handler's events, then, for each
        registered listener in turn, the events of the commands that listener executed, however
        deeply nested, followed by the events it returned itself. So one result is enough to
        render the full reaction, and you don't have to read `event_log` to catch the rest.

        Args:
            command: The command to execute.

        Returns:
            The result. A refused command contains rejections and no events. An accepted
                one contains events and no rejections.

        Raises:
            ValueError: If `command` isn't a command with a handler: an object that isn't a command, or a
                command whose class was defined outside osrlib rather than built from
                [`osrlib.crawl.commands`][osrlib.crawl.commands].
            RuntimeError: If a listener's `handle` was called again inside its own call, and the outer
                call then returns a state dict other than the one the session has saved under the
                listener's key, which would lose an update. See [`Listener`][osrlib.crawl.session.Listener].
                By then the command has applied and is in the command log.
            Exception: Whatever a registered listener's `handle` raises, unchanged. By then the
                command has applied and is in the command log.

        Examples:
            ```python
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.adventure import Adventure, TownSpec
            from osrlib.crawl.commands import EnterDungeon
            from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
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
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
            adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
            session = GameSession.new(Party(members=[hero]), adventure, seed=7)

            result = session.execute(EnterDungeon(dungeon_id="crypt"))
            print(result.accepted, [event.code for event in result.events])
            # True ['exploration.location.entered']

            again = session.execute(EnterDungeon(dungeon_id="crypt"))  # already inside
            print(again.accepted, again.rejections[0].code)
            # False session.command.wrong_mode
            ```
        """
        from osrlib.crawl import _long_commands

        outermost = not self._executing
        if outermost:
            # A command that a listener executes belongs to the one that set the listener off.
            self._executing = True
            self._commands_begun += 1
        try:
            if _long_commands._is_long(command):
                return _long_commands._run(self, command)
            return self._execute_one(command)
        finally:
            if outermost:
                self._executing = False

    def _carry_out(self, command: Command, handler: Callable) -> tuple[list[Rejection], list[Event]]:
        """Run a command's handler, settle everything it set off, and return its rejections or its events.

        Each reward granted by `CompleteQuest` also passes through here. Handle deaths and release held
        commands before the next reward, as between interpreter commands.
        """
        begun = self.clock.rounds
        self._death_rounds = {}
        # A command other than a round, sent while a battle is open, states the ranks it changes, as a round does.
        between_rounds = (
            self.battle is not None
            and self.battle.grid is None
            and self.encounter is not None
            and command.command_type != "resolve_battle_round"
        )
        ranks_before = None
        if between_rounds:
            from osrlib.crawl import battle

            ranks_before = battle._current_rank_fields(self)
        from osrlib.crawl import battle as battle_module

        # Who the players can't see before the command decides the visibility of the events about a creature that
        # the command takes out of the encounter.
        unseen_before = (
            battle_module._unseen_creatures(self, battle_module._placement(self))
            if self.battle is not None and self.encounter is not None
            else frozenset()
        )
        self._rolled_traps = set()
        self._bodies_laid = set()
        fallen_before = frozenset()
        if self.battle is not None and self.battle.grid is not None:
            from osrlib.crawl import _tactical_monsters

            fallen_before = _tactical_monsters._fallen(self, self.battle.grid)
        if self.encounter is not None and self.encounter.party_skip_rounds:
            from osrlib.crawl import encounter as encounter_module

            rejections, events = encounter_module._carry_out_ambushed(self, command, handler)
        else:
            rejections, events = handler(self, command)
        if rejections:
            return rejections, []
        if self._slew_a_monster(events):
            # The close comes first, as a battle's victory closes inside its handler, so every step below sees what
            # the closing advance of the clock did, such as a poison that runs out and fells a member.
            from osrlib.crawl import encounter as encounter_module

            events.extend(encounter_module._end_if_none_left(self))
        if ranks_before is not None:
            events.extend(self._between_rounds(events, ranks_before))
        if self.battle is not None and self.battle.grid is not None:
            # A referee command can take out the combatant whose turn it is, so the order moves on past whoever
            # can't act, as it does inside the tactical commands. A command that opened or shut a door changes the
            # battlefield first, so the monsters' turns that follow see it.
            from osrlib.crawl import _tactical_doors, _tactical_turns

            _tactical_doors._sync_field(self)
            # A creature that came back to life during the command, however it did, takes a free square first.
            from osrlib.crawl import _tactical_monsters

            fallen_before |= self._bodies_laid
            events.extend(_tactical_monsters._stand_risen(self, self.battle.grid, fallen_before))
            events.extend(_tactical_turns._carry_on(self))
            if self.battle is not None and self.battle.grid is not None:
                # The turns carried on may end the round, and a creature that gets up as it ends is placed too.
                events.extend(_tactical_monsters._stand_risen(self, self.battle.grid, fallen_before))
        # The retainers' loyalty checks in peril and the deserters' departures come before the steps below, so a
        # light that leaves with a deserter and a member who is the last one standing are settled as for any command.
        events.extend(_peril._after_command(self, events))
        if self.battle is not None and self.battle.grid is not None:
            # A member whom the command frightened or set deserting, the checks just above included, gives up a
            # declared cast, so they can run on their turn.
            from osrlib.crawl import _tactical_magic

            events.extend(_tactical_magic._drop_fleeing(self))
        self._pile_saved_items(events)
        events.extend(self._settle_lantern_lights())
        events.extend(self._identify_filled_bags())
        from osrlib.crawl._magic_items import _carry_sword_flames

        events.extend(_carry_sword_flames(self))
        events = self._reveal_disguises(events)
        self._record_deaths(events)
        if self._party_lost_a_member(events):
            events.extend(self._end_on_party_wipe())
        if isinstance(command, CompleteQuest):
            # The win counts the fight's casualties and deserters, and comes before anything held for the fight's end:
            # a held trip home would win by another quest, and a held companion would take a share of the trip.
            events.extend(_expeditions._win_by_completion(self, command, begun))
        # A held `LeaveParty` can take out a companion the referee controls, and everything this command did before it
        # ran still happened while the players couldn't see that companion's sheet, so their events are withheld too.
        hidden_before = _referee_companion_ids(self)
        if self.held_commands and self.mode not in _companions._HOLDING_MODES:
            # Escaping straight into another encounter postpones the list until that encounter ends too.
            events.extend(_companions._run_held_commands(self))
        if self.party_state.fallen:
            events.extend(_expeditions._lift_fall(self))
        # At a table with no referee, a member nobody controls goes to a player as soon as the party has one to take
        # them.
        events.extend(_control._settle_control(self))
        events.extend(_journey._survey(self))
        events = battle_module._withhold_unseen(self, events, unseen_before)
        events = _show_stated_hit_points(self, events)
        events = _companions._withhold_hidden_sheets(self, events, hidden_before)
        return [], _stamp_player_effect_ids(self, events)

    def _execute_one(self, command: Command) -> CommandResult:
        """Carry out one short command, with everything `execute` does for it.

        `execute` calls this once for most commands, and `_long_commands` calls it once for each day of a long rest and
        each round of a wait for a pursuit's end.
        """
        handler = self._handler_table().get(type(command))
        if handler is None:
            raise ValueError(
                f"no handler for command type {getattr(command, 'command_type', type(command).__name__)!r}"
            )
        if (refused := _wrong_mode(self, command)) is not None:
            return refused
        if (refused := _service_refused(self, command)) is not None:
            return refused
        rejections, events = self._carry_out(command, handler)
        if rejections:
            return CommandResult(accepted=False, rejections=tuple(rejections))
        self.command_log.append(command)
        if isinstance(command, CompleteQuest) and command.grant_rewards:
            events.extend(_pay_rewards_inline(self, self.adventure.quest(command.quest_id)))
        self.event_log.extend(events)
        # The two lists do different things. `accumulated` is what the listeners are dispatched
        # over: this command's events plus what earlier listeners authored. A
        # listener's nested commands ran the whole listener loop themselves, so every
        # listener has already seen those events at the nested level. Putting them in
        # here would deliver them to later listeners a second time. `envelope` is what
        # the caller gets back, and it does include them, because the caller reads the
        # result once and needs the whole chain.
        accumulated = list(events)
        envelope = list(events)
        self._persist_sight()
        for listener in self.listeners:
            mark = len(self.event_log)
            # The dict goes under the key before the call, so a call made inside a command
            # this listener executes gets the same dict, and an update in place reaches both.
            given = self.listener_state.setdefault(listener.key, {})
            calls = self._listener_calls.get(listener.key, 0) + 1
            self._listener_calls[listener.key] = calls
            emitted, state = listener.handle(tuple(accumulated), given)
            ran_again = self._listener_calls[listener.key] != calls
            if ran_again and state is not self.listener_state.get(listener.key):
                raise RuntimeError(
                    f"listener {listener.key!r} was called again while it ran, and then returned a state dict other "
                    "than the one the session saved for it, so an update would be lost. Update the state dict that "
                    "handle receives in place and return it."
                )
            self.listener_state[listener.key] = state
            emitted = _stamp_player_effect_ids(self, emitted)
            # Every event logged by the commands this listener executed while it ran,
            # their events and any deeper listener reactions, each already in the log
            # exactly once and in log order, then the events it authored itself.
            # (The log contains serialized entries only for a session restored from a
            # save. Executing a command never appends one.)
            envelope.extend(entry for entry in self.event_log[mark:] if isinstance(entry, Event))
            envelope.extend(emitted)
            accumulated.extend(emitted)
            self.event_log.extend(emitted)
        # After the listeners, so an event a listener authors about an effect this command ended keeps its player id.
        _forget_ended_effects(self)
        return CommandResult(accepted=True, events=tuple(envelope))

    def preview(self, command: Command) -> tuple[Rejection, ...]:
        """Return the rejections `execute` would give a command now, without carrying it out.

        Use it to grey out a choice the session would refuse, for a command no narrower preview covers, such as one
        with fields a front end lets the player set by hand. The session runs the command on a copy of itself, made
        from a save without the event log, so the answer is the command's own, and this session doesn't change. The
        copy runs no listener, so a rejection can come only from the command's own checks. It costs a save and a
        load, so call it once for a command the player is about to send, not on every cursor move. In a tactical
        battle, [`preview_tactical_turn`][osrlib.crawl.tactical.preview_tactical_turn] lists the accepted choices
        without that cost.

        Args:
            command: The command to judge.

        Returns:
            The rejections, in the order `execute` returns them, or an empty tuple when the session accepts the
                command now.

        Raises:
            ValueError: If `command` isn't a command with a handler, as `execute` raises.
            ContentValidationError: If the save of the session doesn't load back, as
                [`load_game`][osrlib.persistence.load_game] raises for a save it can't restore.

        Examples:
            ```python
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.adventure import Adventure, TownSpec
            from osrlib.crawl.commands import EnterDungeon, MoveParty
            from osrlib.crawl.dungeon import Direction, DungeonSpec, LevelSpec
            from osrlib.crawl.party import Party
            from osrlib.crawl.session import GameSession

            rules = Ruleset()
            stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
            hero = create_character(
                name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=stream
            ).character
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
            adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
            session = GameSession.new(Party(members=[hero]), adventure, seed=7)

            # The party is in town, where there are no corridors to walk.
            print([rejection.code for rejection in session.preview(MoveParty(direction=Direction.NORTH))])
            # ['session.command.wrong_mode']
            print(session.preview(EnterDungeon(dungeon_id="crypt")), session.mode.value)
            # () town
            ```
        """
        return tuple(self._copy().execute(command).rejections)

    def preview_payment(
        self, command: PurchaseEquipment | PurchaseHealing | SeekRetainers | UseFeature
    ) -> PaymentPreview:
        """Show who would pay for a purchase, temple service, retainer search or feature use.

        Like [`preview`][osrlib.crawl.session.GameSession.preview], this runs the command once on a copy without
        listeners. The answer covers the price itself, including any goods in a feature's
        [`price`][osrlib.crawl.dungeon.FeatureUseSpec.price]. It excludes separate gate tolls, daily wages and
        anything a trap or trigger might take. The session and its random streams stay unchanged.

        Args:
            command: The order the players are about to give.

        Returns:
            The rejections or the exact shares each member would contribute, in payment order.

        Raises:
            ValueError: If the command isn't one of the four kinds above.
            ContentValidationError: If a save of the session can't be loaded.
        """
        if not isinstance(command, (PurchaseEquipment, PurchaseHealing, SeekRetainers, UseFeature)):
            raise ValueError("expected a purchase, retainer search or feature use")
        trial = self._copy()
        result = trial.execute(command)
        if not result.accepted:
            return PaymentPreview(rejections=result.rejections)

        if isinstance(command, UseFeature):
            # The price precedes the act. No removal after the act is part of its price.
            shares = []
            for event in result.events:
                if isinstance(event, FeatureUsedEvent):
                    break
                if isinstance(event, ItemsRemovedEvent) and event.visibility is Visibility.PLAYER:
                    shares.append(event)
            return PaymentPreview(
                payers=tuple(share.character_id for share in shares),
                payments_cp=tuple(share.coins.value_cp - share.change.value_cp for share in shares),
                item_ids=tuple(share.item_ids for share in shares),
            )

        for event in result.events:
            if isinstance(event, (ItemAcquiredEvent, HealingPurchasedEvent, ApplicantsFoundEvent)):
                payers = event.payers
                shares = event.payments_cp
                if isinstance(event, ItemAcquiredEvent) and not payers:
                    # A sole buyer has no breakdown in the log. A purchase takes no time and the
                    # copy runs no listeners, so only the price can have left that purse.
                    spent = self.spendable_coin_cp - trial.spendable_coin_cp
                    if spent:
                        payers, shares = (event.character_id,), (spent,)
                return PaymentPreview(payers=payers, payments_cp=shares, item_ids=((),) * len(payers))
        return PaymentPreview()

    def _copy(self) -> GameSession:
        """Return a copy of the session with no listeners and no event log, to try a command on."""
        from osrlib.persistence import load_game, save_game

        return load_game(save_game(self, include_event_log=False))

    def ordered_members(self, command: Command) -> tuple[str, ...]:
        """Return the party members a command gives orders to, without carrying the command out.

        Use it to find out whose order a command is. To decide whether a player may send it, call
        [`command_permission`][osrlib.crawl.session.GameSession.command_permission], which reads this answer and adds
        who controls each member and whether a player may order them.

        A command gives a member an order when that member carries it out: the member who forces a door, casts a
        spell, hands over items, or declares an action in a battle round. A command the party carries out together,
        such as [`MoveParty`][osrlib.crawl.commands.MoveParty] or [`Rest`][osrlib.crawl.commands.Rest], orders no one
        member, and neither does a referee command, which is a ruling and not an order. A member a command only
        names orders nobody: the member who receives a gift, the target of a spell, the patient of
        [`PurchaseHealing`][osrlib.crawl.commands.PurchaseHealing], and the helpless member of a
        [`TakeItems`][osrlib.crawl.commands.TakeItems]. A
        [`BattleDeclaration.replacement_id`][osrlib.crawl.commands.BattleDeclaration.replacement_id] does order the
        member it names, because the trade changes that member's place in the marching order for good.
        [`EndTacticalTurn`][osrlib.crawl.commands.EndTacticalTurn] with no `character_id`
        orders each member whose turn it would end: every member who may act now, and, when the ruleset's
        [`tactical_side_turns`][osrlib.core.ruleset.Ruleset.tactical_side_turns] is `"combatants"` and one member's
        turn has started, the rest of the party's run who can act as well. The answer is the list the command ends
        turns from, so it can name more members than
        [`TacticalView.acting`][osrlib.crawl.views.TacticalView.acting] does.
        [`SellTreasure`][osrlib.crawl.commands.SellTreasure] orders each member who carries one of the valuables it
        names, in marching order.

        The method reads the command and the session and changes nothing. It takes no draw and no clock time, and it
        doesn't validate the command: an id the command names that isn't a party member is left out of the answer,
        and `execute` refuses the command for it.

        Args:
            command: The command to read. It can be one the session would refuse.

        Returns:
            The session ids of the members, each once, in the order the command names them. A `ResolveBattleRound`
                gives the declaring members first and then the replacements. An `EndTacticalTurn` with no
                `character_id` gives the order the turns end in, and a `SellTreasure` gives marching order. An empty
                tuple when the command orders no one member.

        Raises:
            ValueError: If `command` isn't a command with a handler, as `execute` raises.

        Examples:
            ```python
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.adventure import Adventure, TownSpec
            from osrlib.crawl.commands import GiveItems, MoveParty, RevokeControl, SetRetainer
            from osrlib.crawl.dungeon import Direction, DungeonSpec, LevelSpec
            from osrlib.crawl.party import Party
            from osrlib.crawl.session import GameSession

            rules = Ruleset()
            stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
            fighter = dict(class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=stream)
            hild, osric = (create_character(name=name, **fighter).character for name in ("Hild", "Osric"))
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
            adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
            session = GameSession.new(Party(members=[hild, osric]), adventure, seed=7)

            # Osric becomes Hild's retainer, and then the referee takes his orders.
            session.execute(SetRetainer(member_id="character-0002", employer_id="character-0001"))
            session.execute(RevokeControl(member_id="character-0002"))

            give = GiveItems(character_id="character-0002", recipient_id="character-0001", coins={"gp": 1})
            ordered = session.ordered_members(give)
            print(ordered, [session.party.controller_of(member_id) for member_id in ordered])
            # ('character-0002',) [None]
            print(session.ordered_members(MoveParty(direction=Direction.NORTH)))
            # ()
            ```
        """
        return _control._ordered_members(self, command)

    def command_permission(self, command: Command) -> CommandPermission:
        """Return whether a player may send a command now, whom it orders, and who controls each of them.

        Use it in a server to authorize a player's command before you pass it to
        [`execute`][osrlib.crawl.session.GameSession.execute]. A player may send a command when it's a play command
        and the referee doesn't give the orders of any member it orders. The answer is about a player in general,
        because the engine has no players, seats, or accounts, and it can't tell who sent a command. So a server
        makes two checks:

        1. Refuse the command when `allowed` is false. No player may send it.
        2. Refuse it when a `controller_id` in `members` isn't `None` and isn't a character the sender plays. Only
           your server knows who plays whom.

        "May" says nothing about whether the command would work. The session can still refuse a command that a player
        may send, for the mode, a member who can't act, or any other reason, and
        [`preview`][osrlib.crawl.session.GameSession.preview] answers that. A party command such as
        [`MoveParty`][osrlib.crawl.commands.MoveParty] is allowed with no members, so whether one player can decide
        it for the others is up to your game.

        A member a command only names isn't in `members`, such as the patient of
        [`PurchaseHealing`][osrlib.crawl.commands.PurchaseHealing]. Two such fields cost another player something, so
        a server that wants that player's consent has to check them itself, with
        [`Party.controller_of`][osrlib.crawl.party.Party.controller_of]:

        - [`TakeItems.from_id`][osrlib.crawl.commands.TakeItems.from_id] is a helpless member whose goods the taker
          gets. The permission lists only the taker, even when `from_id` is a companion the referee controls.
        - [`TakeControl.member_id`][osrlib.crawl.commands.TakeControl.member_id] is a companion who may be under
          another player's control. The permission lists only the character who takes them.

        `rejections` has these codes, the first at most once and the others once for each member:

        - `session.command.referee_only` - the command is a referee command, whose
          [`command_kind`][osrlib.crawl.commands.Command.command_kind] is `referee`. The rejection has its
          `command_type`.
        - `party.control.referee_controls` - the command orders a retainer or a companion the referee controls. The
          rejection has the member's id as `character`.
        - `party.control.deserting` - the command orders a deserting retainer whose orders passed to the referee, as
          they do when a loyalty check fails. The rejection has the member's id as `character`.

          In a battle, any player may send what the round needs from such a deserter to close: the deserter's own entry
          in a [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] or a
          [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound], and an
          [`EndTacticalTurn`][osrlib.crawl.commands.EndTacticalTurn]. Those don't get this code, and the deserter's
          `controller_id` in `members` is `None`. The referee gives every other order, so a
          [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] for the deserter gets it, and so does a round in
          which another member names the deserter in
          [`replacement_id`][osrlib.crawl.commands.BattleDeclaration.replacement_id].

        With [`Ruleset.referee`][osrlib.core.ruleset.Ruleset.referee] set to `"absent"`, the players give the orders
        of every member, so only `session.command.referee_only` is left. Your own game logic, such as the
        interpreter, still sends referee commands to `execute` without asking here.

        The answer is for the server. For a [`SellTreasure`][osrlib.crawl.commands.SellTreasure] it can name a
        companion the referee controls as the carrier of a valuable, which the players don't see. An id that nobody
        carries is allowed here, and `execute` refuses it. A server that hides what such a companion carries must
        answer both refusals the same way, or a player learns from a guessed id that the companion has the valuable.

        The method reads the command and the session and changes nothing. It takes no draw and no clock time. The
        members are the ones [`ordered_members`][osrlib.crawl.session.GameSession.ordered_members] returns, because it
        calls that method. An id that matches no party member is left out, and `execute` refuses the command for it.

        Args:
            command: The command a player wants to send. It can be one the session would refuse.

        Returns:
            Whether a player may send the command, the members it orders with their controllers, and why not when no
                player may.

        Raises:
            ValueError: If `command` isn't a command with a handler, as `execute` raises.

        Examples:
            ```python
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.adventure import Adventure, TownSpec
            from osrlib.crawl.commands import GiveItems, GrantCoins, RevokeControl, SetRetainer
            from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
            from osrlib.crawl.party import Party
            from osrlib.crawl.session import GameSession

            rules = Ruleset()
            stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
            fighter = dict(class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=stream)
            hild, osric = (create_character(name=name, **fighter).character for name in ("Hild", "Osric"))
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
            adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
            session = GameSession.new(Party(members=[hild, osric]), adventure, seed=7)

            # Osric is Hild's retainer, so Hild's player gives his orders.
            session.execute(SetRetainer(member_id="character-0002", employer_id="character-0001"))
            give = GiveItems(character_id="character-0002", recipient_id="character-0001", coins={"gp": 1})
            permission = session.command_permission(give)
            print(permission.allowed, [(member.member_id, member.controller_id) for member in permission.members])
            # True [('character-0002', 'character-0001')]

            # Once the referee takes his orders, no player may send the command.
            session.execute(RevokeControl(member_id="character-0002"))
            permission = session.command_permission(give)
            print(permission.allowed, [rejection.code for rejection in permission.rejections])
            # False ['party.control.referee_controls']

            reward = session.command_permission(GrantCoins(character_id="character-0001", coins={"gp": 100}))
            print(reward.allowed, [rejection.code for rejection in reward.rejections])
            # False ['session.command.referee_only']
            ```
        """
        return _control._command_permission(self, command)

    def _between_rounds(self, events: Sequence[Event], ranks_before: dict) -> list[Event]:
        """Carry out what a battle needs after a command sent between its rounds, and return the events.

        A command other than [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] can change a battle:
        a referee's damage or an [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime] whose poison runs out can kill
        a member, and a [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] can add a nearer group. Damage above
        0 to a hiding member ends their attempt to hide, as it does in a round. When the party's rows or a group's
        front rank differ from `ranks_before`, the fields the battle had before the command, a
        [`PartyRanksChangedEvent`][osrlib.crawl.events.PartyRanksChangedEvent] states the new ones and the session
        records them as stated, so the next round compares against them. A command that ended the battle, or left
        nobody standing, gets no ranks event, because the battle is over. A command that moved the battle to the grid
        gets none either, because a grid has squares instead of ranks. The call takes no draw.

        Args:
            events: The command's events.
            ranks_before: The rank fields before the command, from `battle._current_rank_fields`.
        """
        from osrlib.crawl import battle

        if self.battle is None or self.encounter is None:
            return []
        battle._note_damage(self, events)
        if self.battle.grid is not None or not _anyone_standing(self.party):
            return []
        ranks_after = battle._current_rank_fields(self)
        if ranks_after == ranks_before:
            return []
        self._ranks_stated = (battle._rank_fingerprint(self), ranks_after)
        return [PartyRanksChangedEvent(**ranks_after)]

    def _persist_sight(self) -> None:
        """Mark the cells the party's light shows right now as seen on the party's map.

        Runs after every accepted command, the one place that covers every action which can change
        what the party can see (entering, moving, stairs, doors, lighting, placement, discovery,
        relocation after a fight), and calls
        [`mark_seen`][osrlib.crawl.dungeon.DungeonState.mark_seen] with the cells `_light_reveal`
        shows from where the party stands. A refused command changes nothing, so it never gets
        here.

        It runs before the listeners so that the cells a live session records as seen are the cells a
        replay rebuilds. A listener that moves the party, an authored teleport for instance, executes a
        command, which marks the cells seen at that destination. Marking this command's cells
        afterwards would read the light from the destination and lose the cells seen where the move
        ended, while a replay, running the same commands with no listeners, marks both in order.
        """
        from osrlib.crawl._light import _light_reveal

        key, cells = _light_reveal(self)
        if key is None or not cells:
            return
        dungeon_id, level_number = _level_key_parts(key)
        self.dungeon_state.mark_seen(dungeon_id, level_number, cells)

    def register_listener(self, listener: Listener) -> None:
        """Register a listener, which then runs after every accepted command.

        Listeners run in the order they were registered, after the command's handler. This is
        how you add behavior without changing the engine. See
        [`Listener`][osrlib.crawl.session.Listener] for what one looks like and what it may do.

        A listener is code, so a save doesn't include it, but a save does include its state.
        Register listeners again after [`load_game`][osrlib.persistence.load_game] to give each one
        its saved state. [`replay_session`][osrlib.persistence.replay_session] and
        [`replay_game`][osrlib.persistence.replay_game] run without listeners because the log
        already includes their commands.

        Every call to the listener's `handle` gets the state dict the session has saved under its
        key. A listener that executes commands is called again inside each of them, with the same
        dict, so it updates that dict in place and returns it. If the outer call then returns any
        dict other than the one the session has saved, an update would be lost, and
        [`execute`][osrlib.crawl.session.GameSession.execute] raises `RuntimeError`. A listener
        that executes no commands may return a new dict, as the example below does.

        Args:
            listener: The listener to register. The session saves its state under its `key`, so
                give each listener a different key, and keep it the same across releases of your game.

        Raises:
            ValueError: If a listener with the same `key` is already registered. The session
                registers nothing.

        Examples:
            ```python
            from collections.abc import Sequence

            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
            from osrlib.core.clock import TimeUnit
            from osrlib.core.events import Event
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.adventure import Adventure, TownSpec
            from osrlib.crawl.commands import AdvanceTime
            from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
            from osrlib.crawl.party import Party
            from osrlib.crawl.session import GameSession
            from osrlib.persistence import load_game, save_game

            rules = Ruleset()
            stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
            hero = create_character(
                name="Hild",
                class_id="fighter",
                alignment=Alignment.LAWFUL,
                ruleset=rules,
                stream=stream,
            ).character
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
            adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
            session = GameSession.new(Party(members=[hero]), adventure, seed=7)

            class CommandCounter:
                key = "command_counter"

                def handle(self, events: Sequence[Event], state: dict) -> tuple[list[Event], dict]:
                    return [], {"commands": state.get("commands", 0) + 1}

            session.register_listener(CommandCounter())
            session.execute(AdvanceTime(n=1, unit=TimeUnit.TURN))

            # A save keeps the listener's state but not the listener, so register it again after a load.
            restored = load_game(save_game(session))
            restored.register_listener(CommandCounter())
            restored.execute(AdvanceTime(n=1, unit=TimeUnit.TURN))
            print(restored.listener_state["command_counter"])
            # {'commands': 2}
            ```
        """
        if any(registered.key == listener.key for registered in self.listeners):
            raise ValueError(f"a listener with key {listener.key!r} is already registered")
        self.listeners.append(listener)
        self.listener_state.setdefault(listener.key, {})

    # ------------------------------------------------------------------ registry

    def registry(self) -> dict[str, Any]:
        """Return every live entity in the session, keyed by id.

        Party members come first in marching order, then monsters, then NPC adventurers. The
        engine passes this to the rules functions that look a target up by id. Use it when you
        resolve a rule yourself. For anything you draw on screen, read a view instead.

        Returns:
            A fresh dict from entity id to the live object: [`Character`][osrlib.core.character.Character]
                for members and NPCs, [`MonsterInstance`][osrlib.core.monsters.MonsterInstance] for
                monsters. Editing the dict doesn't change the session. Editing the objects in it
                does.

        Examples:
            ```python
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.adventure import Adventure, TownSpec
            from osrlib.crawl.commands import EnterDungeon
            from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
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
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
            adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
            session = GameSession.new(Party(members=[hero]), adventure, seed=7)
            session.execute(EnterDungeon(dungeon_id="crypt"))
            session.spawn("goblin", 1)

            for entity_id, entity in session.registry().items():
                print(entity_id, entity.current_hp)
            # character-0001 3
            # monster-0001 1
            ```
        """
        entities: dict[str, Any] = {_member_id(member): member for member in self.party.members}
        entities.update(self.monsters)
        entities.update(self.npcs)
        return entities

    def combatant(self, combatant_id: str) -> MonsterInstance | Character | None:
        """Return the monster or NPC adventurer with this id, or `None`.

        An [`EncounterGroup`][osrlib.crawl.encounter.EncounterGroup] contains ids that can be either,
        and this resolves both without you having to know which. For a party member, call
        [`member`][osrlib.crawl.session.GameSession.member]. For everything at once, call
        [`registry`][osrlib.crawl.session.GameSession.registry].

        Args:
            combatant_id: The entity id, as it appears on an encounter group or an event.

        Returns:
            The live [`MonsterInstance`][osrlib.core.monsters.MonsterInstance] or
                [`Character`][osrlib.core.character.Character], or `None` when no monster or NPC
                adventurer has that id.

        Examples:
            ```python
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.adventure import Adventure, TownSpec
            from osrlib.crawl.commands import EnterDungeon, SpawnMonsters
            from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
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
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
            adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
            session = GameSession.new(Party(members=[hero]), adventure, seed=7)
            session.execute(EnterDungeon(dungeon_id="crypt"))
            session.execute(SpawnMonsters(template_id="goblin", count_fixed=2, distance_feet=30))

            for group in session.encounter.groups:
                for monster_id in group.monster_ids:
                    monster = session.combatant(monster_id)
                    print(monster_id, monster.template.name, monster.current_hp)
            # monster-0001 Goblin 1
            # monster-0002 Goblin 3
            ```
        """
        found = self.monsters.get(combatant_id)
        if found is not None:
            return found
        return self.npcs.get(combatant_id)

    def member(self, character_id: str) -> Character:
        """Return the party member with this id.

        The ids are the ones events use, so this is how you get from an event to the character
        it's about. It is [`Party.member`][osrlib.crawl.party.Party.member] with the session's
        party filled in.

        Args:
            character_id: The member's session id, like `"character-0001"`.

        Returns:
            The member, living or dead.

        Raises:
            ValueError: If no member of the party has that id.

        Examples:
            ```python
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
            from osrlib.core.items import Coins
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.adventure import Adventure, TownSpec
            from osrlib.crawl.commands import GrantCoins
            from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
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
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
            adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
            session = GameSession.new(Party(members=[hero]), adventure, seed=7)

            result = session.execute(GrantCoins(character_id=hero.id, coins=Coins(gp=25)))
            recipient = session.member(result.events[0].character_id)
            print(recipient.name, recipient.inventory.purse.gp)
            # Hild 125
            ```
        """
        return self.party.member(character_id)

    def spawn(
        self,
        template_id: str,
        count: int,
        *,
        alignment: Alignment | None = None,
        hit_points: Sequence[int] | None = None,
    ) -> list[MonsterInstance]:
        """Spawn monsters into the session and return them.

        Each instance gets hit points rolled from the seeded spawn stream and an id from the session
        allocator, and is added to `monsters`, where the rest of the engine can find it.
        Spawning alone puts nothing in front of the party, and the session mode doesn't change.
        To field the monsters, pass them to
        [`start_encounter`][osrlib.crawl.encounter.start_encounter]. A monster that regenerates,
        like a troll, starts to regenerate when its encounter opens, not when it spawns.

        To put monsters in front of the party as the referee, execute
        [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] instead. In one command, it spawns
        them and opens an encounter with them, or adds them to the open one. This method isn't a
        command, so its effects are absent from the command log. Neither
        [`replay_session`][osrlib.persistence.replay_session] nor [`replay_game`][osrlib.persistence.replay_game]
        can repeat the call.

        Args:
            template_id: Any id in the session's
                [`effective_monsters`][osrlib.crawl.session.GameSession.effective_monsters]
                catalog: a built-in id (see
                [the monster id index](https://mmacy.github.io/osrlib-python/reference/content-ids/monsters/))
                or one the adventure bundles. The catalog's `monsters` tuple lists every template, each with
                its `id`.
            count: How many to spawn, from 0 to 100, the limit a
                [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] has. `0` spawns none. For more, call the
                method again.
            alignment: An alignment to give them instead of the template's, for keyed content
                whose author wants, say, lawful goblins.
            hit_points: Each monster's hit points, in spawn order, instead of a roll, for keyed content
                that lists them. It has one value for each monster, and nothing is drawn for them. `None`,
                the default, rolls them.

        Returns:
            The new instances, in spawn order.

        Raises:
            ValueError: If the catalog has no such template id, if `count` is negative or more than
                100, or if `hit_points` doesn't have `count` values of at least 1. Either way the method makes
                no draw and spawns nothing.

        Examples:
            ```python
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.adventure import Adventure, TownSpec
            from osrlib.crawl.commands import EnterDungeon
            from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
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
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
            adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
            session = GameSession.new(Party(members=[hero]), adventure, seed=7)
            session.execute(EnterDungeon(dungeon_id="crypt"))

            goblins = session.spawn("goblin", 2)
            print([(goblin.id, goblin.current_hp) for goblin in goblins])
            # [('monster-0001', 1), ('monster-0002', 3)]

            # Spawning opens no encounter: the session is still exploring.
            print(session.combatant("monster-0002").template.name, session.mode.value)
            # Goblin exploring
            ```
        """
        template = self.effective_monsters.get(template_id)
        if count < 0:
            raise ValueError(f"cannot spawn a negative number of monsters, got count={count}")
        if count > _SPAWN_LIMIT:
            raise ValueError(f"one call spawns at most {_SPAWN_LIMIT} monsters, got count={count}")
        if hit_points is not None and (len(hit_points) != count or any(value < 1 for value in hit_points)):
            raise ValueError(f"hit_points needs {count} values of at least 1, got {tuple(hit_points)}")
        spawned = []
        for index in range(count):
            instance = spawn_monster(
                template,
                id=self.allocator.allocate("monster"),
                stream=self.streams.get(MONSTER_SPAWN_STREAM),
                alignment=alignment,
                hit_points=None if hit_points is None else hit_points[index],
            )
            self.monsters[instance.id] = instance
            spawned.append(instance)
        return spawned

    # ------------------------------------------------------------------ time

    @property
    def hour(self) -> int:
        """Return the hour of the day, from 0 (midnight) to 23.

        It's the party's [`start_hour`][osrlib.crawl.states.PartyState.start_hour] plus the whole hours the
        clock has run, wrapped at 24. An hour is six turns, or 360 rounds, so a game that starts at 6 reads 7 at
        round 360. The players see it as [`PlayerView.hour`][osrlib.crawl.views.PlayerView.hour].

        Examples:
            ```python
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
            from osrlib.core.clock import TimeUnit
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.adventure import Adventure, TownSpec
            from osrlib.crawl.commands import AdvanceTime
            from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
            from osrlib.crawl.party import Party
            from osrlib.crawl.session import GameSession

            stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
            hero = create_character(
                name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=stream
            ).character
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
            town = TownSpec(name="Startingdale")
            adventure = Adventure(name="A First Delve", town=town, dungeons=(crypt,), start_hour=6)
            session = GameSession.new(Party(members=[hero]), adventure, seed=7)
            print(session.hour, session.daytime)
            # 6 True
            session.execute(AdvanceTime(n=72, unit=TimeUnit.TURN))
            print(session.hour, session.daytime)
            # 18 False
            ```
        """
        return self._hour_at(self.clock.rounds)

    def _hour_at(self, rounds: int) -> int:
        """Return the hour of the day when the clock reads `rounds`, from 0 to 23."""
        return (self.party_state.start_hour + rounds // _ROUNDS_PER_HOUR) % 24

    def _condition_holds(self, condition: ConditionSpec, *, setting: bool = False) -> bool:
        """Evaluate a condition using the current hour and the flags of the document that defines it.

        Pass `setting=True` for the setting's town descriptions, features, and zone tables. Features the adventure
        adds to its home town still use the adventure's flags.
        """
        flags = self.flags
        if setting and self._placed is not None:
            flags = self.setting_state.regions[self._placed.setting.id].flags
        return condition_holds(
            condition,
            members=self.party.members,
            flags=flags,
            ledger=self.ledger,
            daytime=self.daytime,
            valuable_ids=self._valuable_ids,
            coin_cp=self.spendable_coin_cp,
            joined_characters=self.joined_characters,
            keyed_group_state=self.keyed_group_state,
            known_trap_states=_KnownTrapStates(self.dungeon_state),
        )

    def keyed_group_state(self, area_ref: str) -> Literal["calm", "present", "gone"]:
        """Return how the monsters of a keyed area stand with the party: calm, there in another mood, or gone.

        A [`KeyedGroupCondition`][osrlib.crawl.gates.KeyedGroupCondition] reads it, and you can call it to show a
        referee how each room was left. Pass the method itself as the `keyed_group_state` of
        [`condition_holds`][osrlib.crawl.gates.condition_holds] to judge a condition as the session does. The call
        draws no dice and changes nothing.

        Args:
            area_ref: The area's reference, `"<dungeon>:<level>:<area>"`, like `"crypt:1:guardroom"`, as
                [`DungeonState.keyed_groups`][osrlib.crawl.dungeon.DungeonState.keyed_groups] spells it.

        Returns:
            `"calm"` when some of the monsters stand and are indifferent or friendly: in the open encounter, when it's
            this area's and no battle has opened in it, or as the last encounter left them. `"present"` when the area
            isn't resolved and its monsters aren't calm, which includes monsters the party hasn't met. `"gone"` when
            the area is resolved, or the reference names no area with a keyed encounter. Monsters that the encounter's
            [`requires`][osrlib.crawl.dungeon.KeyedEncounter.requires] keeps away for now still count.

        Examples:
            ```python
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.core.tables import ReactionResult
            from osrlib.crawl.adventure import Adventure, TownSpec
            from osrlib.crawl.commands import EnterDungeon, PartWays
            from osrlib.crawl.dungeon import AreaSpec, DungeonSpec, KeyedEncounter, KeyedMonster, LevelSpec
            from osrlib.crawl.party import Party
            from osrlib.crawl.session import GameSession

            stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
            hero = create_character(
                name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=stream
            ).character
            guards = KeyedEncounter(
                monsters=(KeyedMonster(template_id="goblin", count_fixed=2),), stance=ReactionResult.INDIFFERENT
            )
            guardroom = AreaSpec(id="guardroom", cells=((0, 0),), encounter=guards)
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0), areas=(guardroom,))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
            adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
            session = GameSession.new(Party(members=[hero]), adventure, seed=7)

            print(session.keyed_group_state("crypt:1:guardroom"))
            # present
            session.execute(EnterDungeon(dungeon_id="crypt"))
            session.execute(PartWays())
            print(session.keyed_group_state("crypt:1:guardroom"))
            # calm
            ```
        """
        from osrlib.crawl._arrival import _keyed_group_state

        return _keyed_group_state(self, area_ref)

    @property
    def spendable_coin_cp(self) -> int:
        """Return the value of the coins the party can spend, in copper pieces.

        It's every coin of every member, living or dead, except a companion the referee controls, whose purse the
        players don't see. A use's [`price`][osrlib.crawl.dungeon.FeatureUseSpec.price] draws on these coins, and a
        [`PartyCoinCondition`][osrlib.crawl.gates.PartyCoinCondition] tests their value. Pass it as the `coin_cp` of
        [`condition_holds`][osrlib.crawl.gates.condition_holds] to answer as the session does. Gems and jewellery
        don't count.

        Returns:
            The value in copper pieces. A gold piece is 100 copper pieces.
        """
        from osrlib.crawl._pay import _party_coin_cp

        return _party_coin_cp(self)

    @property
    def known_trap_states(self) -> dict[str, Literal["found", "sprung", "removed"]]:
        """Return what the party knows of each trap it knows, by the trap's reference.

        A reference is `"{dungeon}:{level}:{area or feature id}"`, as in
        [`DungeonState`][osrlib.crawl.dungeon.DungeonState], and the state is the `trap_state` the player view shows:
        what the party last learned, not what a referee has changed since. A trap the party doesn't know of isn't there.
        Pass it as the `known_trap_states` of [`condition_holds`][osrlib.crawl.gates.condition_holds] to answer a
        [`TrapStateCondition`][osrlib.crawl.gates.TrapStateCondition] as the session does. Changing the dictionary
        changes nothing in the session.
        """
        return {ref: known for ref, known in _KnownTrapStates(self.dungeon_state).items()}

    @property
    def daytime(self) -> bool:
        """Return whether it's day: the hour is at or after `dawn_hour` and before `dusk_hour`.

        The OSE SRD gives no hours for day and night, so the defaults, day from 6 to 18, are osrlib's, and the
        adventure can set its own with [`dawn_hour`][osrlib.crawl.adventure.Adventure.dawn_hour] and
        [`dusk_hour`][osrlib.crawl.adventure.Adventure.dusk_hour]. On a map, the hours of its
        [`Setting`][osrlib.crawl.adventure.Setting] replace the adventure's. The road is lit by daylight while this is
        True, and so is a level whose [`light`][osrlib.crawl.dungeon.LevelSpec.light] is `"open_sky"`. The players see
        it as [`PlayerView.daytime`][osrlib.crawl.views.PlayerView.daytime].
        """
        dawn, dusk = self._day_hours
        return dawn <= self.hour < dusk

    def advance_rounds(self, n: int) -> list[Event]:
        """Advance the clock by rounds and return what happened while it moved.

        The commands advance time themselves, so you call this only when you are resolving
        something outside the command set. To move the clock as the referee, execute
        [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime] instead. For rounds, its handler calls
        this method, and the command log records the command.

        As time passes, effects tick and expire, a light burning out leaves the party in the dark,
        and each new day uses up food and water and pays each retainer's wage. The ledger reports an
        expiring effect as an event only the referee sees, so for an expiring light the session adds a
        [`LightEvent`][osrlib.crawl.events.LightEvent], which the players see and whose `source` is
        the light that went out.

        To advance whole turns, with the required rests and the wandering-monster checks, call
        [`advance_turns`][osrlib.crawl.session.GameSession.advance_turns] instead. This method runs
        neither. On the road, an encounter check that comes due during these rounds waits for the party's next
        march or rest.

        Args:
            n: How many rounds to advance.

        Returns:
            The ledger's events, each expired light's event followed by its `LightEvent`, a
                [`DoorEvent`][osrlib.crawl.events.DoorEvent] at `exploration.door.hold_ended` for each
                *hold portal* that ended, a referee [`DawnDuskEvent`][osrlib.crawl.events.DawnDuskEvent] for each
                dawn and dusk the advance passes, wherever the party is, each after a `LightEvent` at
                `exploration.light.dawn` or `exploration.light.dusk` while the party stands on a level open to the
                sky, a referee [`TimeElapsedEvent`][osrlib.crawl.events.TimeElapsedEvent] for each mark of the
                adventure's [`TimeElapsedPattern`][osrlib.crawl.triggers.TimeElapsedPattern]s the advance passes,
                among the dawns and dusks in the order of their rounds, and then the food and water events for each
                new day, each day's followed by a [`WagePaidEvent`][osrlib.crawl.events.WagePaidEvent] for each
                retainer who earns a wage.

        Raises:
            ValueError: If `n` is negative or the game is in `returning`. On a return visit, execute
                [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure] before advancing the clock.
        """
        _refuse_before_resume(self)
        if self.dungeon_state.location.kind == "wilderness" and n > 0:
            from osrlib.crawl._travel import _pass_outdoors

            return _pass_outdoors(self, n).events
        return self._pass_rounds(n)

    def _pass_rounds(self, n: int) -> list[Event]:
        """Advance the clock one step. Outdoors, `_pass_outdoors` chooses the length of each step."""
        member_ids = {member.id for member in self.party.members}
        sky = _party_location._open_sky(self)
        start = self.clock.rounds
        running = list(self.ledger.effects)
        events = self.ledger.advance(
            self.clock,
            n,
            TimeUnit.ROUND,
            self.registry(),
            stream=self.streams.get(EFFECTS_STREAM),
            allocator=self.allocator,
        )
        out = _with_expiry_notices(self, events, running, member_ids)
        out.extend(_doors._expire_holds(self))
        # Opening emits no events. Deliver earlier marks only when the clock first moves, never
        # when the travel planner asks for the next mark ahead.
        placement = self.adventure.placement
        if n > 0 and start == self.adventure_state.opened_round and placement is not None and placement.flags:
            for _, group in self._time_elapsed(0, start, missed=True):
                out.extend(group)
        # Each dawn and dusk gets a referee event wherever the party is, for the adventure's triggers. On a level open
        # to the sky, the daylight changes the party's light, and the players hear of it first, as they hear of a torch
        # that goes out. Time passes only while the party stays where it is. Each mark a time-elapsed pattern names gets
        # a referee event too. The two kinds come in the order of their rounds, a dawn or dusk first on a shared round,
        # and the sort is stable, so the marks of one round keep the order `_time_elapsed` gives them.
        moments = [
            *self._dawn_and_dusk(start, self.clock.rounds, sky=sky),
            *self._time_elapsed(start, self.clock.rounds),
        ]
        for _, group in sorted(moments, key=lambda moment: moment[0]):
            out.extend(group)
        while self.clock.rounds // ROUNDS_PER_DAY > self.party_state.provisions_day:
            from osrlib.crawl import exploration

            self.party_state.provisions_day += 1
            out.extend(exploration.consume_provisions(self))
            out.extend(_pay._pay_wages(self))
        return out

    def _dawn_and_dusk(self, start: int, end: int, *, sky: bool) -> list[tuple[int, list[Event]]]:
        """A `DawnDuskEvent` for each dawn and dusk from just after round `start` up to round `end`, with its round.

        They come in order. With `sky`, a player `LightEvent` comes before each one.
        """
        dawn, dusk = self._day_hours
        dusk %= 24
        moments: list[tuple[int, list[Event]]] = []
        if dawn == dusk:
            # Day from 0 to 24 has neither dawn nor dusk.
            return moments
        boundary = (start // _ROUNDS_PER_HOUR + 1) * _ROUNDS_PER_HOUR
        for at in range(boundary, end + 1, _ROUNDS_PER_HOUR):
            hour = self._hour_at(at)
            moment: Literal["dawn", "dusk"]
            if hour == dawn:
                moment = "dawn"
            elif hour == dusk:
                moment = "dusk"
            else:
                continue
            events: list[Event] = []
            if sky:
                events.append(LightEvent(code=f"exploration.light.{moment}", source="daylight"))
            events.append(DawnDuskEvent(moment=moment, rounds_total=at))
            moments.append((at, events))
        return moments

    def _time_elapsed(self, start: int, end: int, *, missed: bool = False) -> list[tuple[int, list[Event]]]:
        """A `TimeElapsedEvent` for each mark the adventure names from just after round `start` up to round `end`.

        Each comes with its round, in the order of the rounds and, on one round, in the order the pairs first appear. A
        count's anchor is the round the adventure opened, or the most recent write of its flag, and a flag never
        written has no mark. The first mark is `turns` turns after the anchor, and a count that a repeating pattern
        names has one at every multiple of `turns` after it. The multiples an advance passes come from division, so a
        long advance over a short count costs one step for each mark, not one for each round.

        With `missed`, for a span the party spent away, a count gets at most one event for the patterns that don't
        repeat, at its first mark, and one for the patterns that do, at the latest mark of the span. Each says which
        of the two it's for.
        """
        # A party can leave at the opening round and first advance the clock while away.
        # Include any earlier shared marks on that return. A zero-round visit leaves them pending.
        placement = self.adventure.placement
        if missed and start == self.adventure_state.opened_round and end > start and placement and placement.flags:
            start = 0
        marks: list[tuple[int, int, TimeElapsedEvent]] = []
        for order, (turns, since_flag, kinds) in enumerate(self._time_marks):
            origin = self.adventure_state.opened_round if since_flag is None else self.flag_rounds.get(since_flag)
            if origin is None:
                continue
            step = turns * ROUNDS_PER_TURN
            # The first multiple past `start` and the last at or before `end`.
            first = max(1, (start - origin) // step + 1)
            last = (end - origin) // step
            occurrences: list[tuple[int, Literal["once", "repeating"] | None]]
            if missed:
                occurrences = [(1, "once")] if False in kinds and first == 1 <= last else []
                if True in kinds and first <= last:
                    occurrences.append((last, "repeating"))
            else:
                if True not in kinds:
                    last = min(last, 1)
                occurrences = [(occurrence, None) for occurrence in range(first, last + 1)]
            for occurrence, missed_for in occurrences:
                at = origin + occurrence * step
                event = TimeElapsedEvent(
                    turns=turns, since_flag=since_flag, occurrence=occurrence, rounds_total=at, missed_for=missed_for
                )
                marks.append((at, order, event))
        marks.sort(key=lambda mark: (mark[0], mark[1]))
        return [(at, [event]) for at, _, event in marks]

    def advance_turns(
        self, turns: int, *, resting: bool = False, hidden: bool = False, field: bool | None = None
    ) -> tuple[list[Event], bool]:
        """Advance whole turns, one at a time, applying the rules that run each turn.

        This is the time path the exploration commands use, and the one to call when you are
        resolving elapsed time yourself. If the clock is partway through a turn, this method first
        advances it to the next turn boundary, so an action that costs a turn includes the part of
        the turn the party had already spent walking.

        For each turn, the clock and the active effects advance, and a new day uses up food and
        water.

        The `field` argument says whether the dungeon rules for rest and wandering monsters
        apply. By default they apply while the session is in `exploring` mode, that is, while
        the party explores a dungeon. When they apply:

        - Each turn counts toward the party's next required rest, unless the party is resting.
        - Each turn counts toward the next wandering-monster check, which runs when it's due.
        - A check that produces an encounter stops the advance at that turn, because the party
          now has something else to deal with. The second return value is then True.
        - The advance stops as soon as no party member is alive, because these rules apply only
          while someone is.

        In `traveling` mode, nothing interrupts the advance. A [daily check][osrlib.crawl.states.DayCheck] that
        comes due waits for the party's next march or rest.

        In town and on the road, the advance continues even with every member dead. The time limit on
        bringing a dead character back still applies.

        To move the clock during play, execute
        [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime] or [`Rest`][osrlib.crawl.commands.Rest]
        instead, which the command log records.

        Args:
            turns: How many turns to advance. `0` advances nothing.
            resting: True while the party is resting. Resting turns don't count toward the next
                required rest. Resting alone doesn't change the wandering chance.
            hidden: True while the party hides, resting quietly in an out-of-the-way place. It
                lowers the chance of each dungeon check by 1 in 6. A
                [`Rest`][osrlib.crawl.commands.Rest] with `hidden` set passes both `resting`
                and `hidden`.
            field: Whether the dungeon rules for rest and wandering monsters apply. Defaults to
                whether the game is in `exploring` mode. This flag has no effect on the road.

        Returns:
            The events, and True when a wandering encounter interrupted the span.

        Raises:
            ValueError: If `turns` is negative or the game is in `returning`. On a return visit, execute
                [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure] before advancing the clock.

        Examples:
            ```python
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.adventure import Adventure, TownSpec
            from osrlib.crawl.commands import EnterDungeon
            from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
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
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
            adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
            session = GameSession.new(Party(members=[hero]), adventure, seed=7)
            session.execute(EnterDungeon(dungeon_id="crypt"))

            # Three turns in the dungeon: this level's wandering check runs after the second.
            events, interrupted = session.advance_turns(3)
            print([event.code for event in events], interrupted, session.clock.rounds)
            # ['exploration.wandering.checked'] False 180
            ```
        """
        from osrlib.crawl import exploration

        _refuse_before_resume(self)
        if turns < 0:
            raise ValueError(f"cannot advance the clock backwards, got turns={turns}")
        events: list[Event] = []
        for _ in range(turns):
            events.extend(self.advance_rounds(ROUNDS_PER_TURN - self.clock.rounds % ROUNDS_PER_TURN))
            if self.dungeon_state.location.kind == "wilderness":
                # A march and a rest have rules of their own on the road, whatever `field` says.
                continue
            in_field = field if field is not None else self.mode is SessionMode.EXPLORING
            if in_field and not self.party.living_members():
                # The rest and wandering rules apply only to a living party: a span that kills the last
                # member, a rest that starves the party out, stops at the turn it
                # happened. Out of the field there is nothing to stop, and a revival
                # window measured in elapsed time has to keep elapsing.
                break
            if in_field and not resting:
                # The rest cadence is a dungeon rule ("must rest for one turn every
                # hour in the dungeon"). Time in town and on overland travel doesn't count toward it.
                self.turns_since_rest += 1
                events.extend(exploration.check_fatigue(self))
            if in_field:
                self.wandering_counter += 1
                if self.wandering_counter >= exploration.wandering_interval(self):
                    self.wandering_counter = 0
                    if not _party_location._level(self).wandering.enabled:
                        # The level runs no checks, so the session rolls nothing and reports nothing. A forced door
                        # here makes no noise, but a save whose adventure document was edited to turn this level's
                        # checks off can still hold the flag set, so the interval clears it, as a check would.
                        self.noise_since_check = False
                        continue
                    check_events, encountered = exploration.wandering_check(self, resting=hidden)
                    events.extend(check_events)
                    if encountered:
                        return events, True
        return events, False

    # ------------------------------------------------------------------ light queries

    def party_light(self) -> tuple[bool, bool]:
        """Return whether the party has light, and whether infravision works.

        Most of exploration needs light. Call this to decide whether to dim the screen or disable a
        search button. The engine calls it before it lets the party read, search, or see an
        encounter coming.

        The party has light when any living member has an active effect whose kind is in
        [`LIGHT_EFFECT_KINDS`][osrlib.crawl.session.LIGHT_EFFECT_KINDS]. An effect whose kind is in
        [`DARKNESS_EFFECT_KINDS`][osrlib.crawl.session.DARKNESS_EFFECT_KINDS], on any living member,
        puts that light out while it lasts, because the spell's printed radius covers a whole
        marching party. A darkness effect cast at a dungeon cell stays at that cell, and it puts the
        light out while the party stands within its radius: its `radius_feet` in whole ten-foot cells,
        counted along the longer of the two axes, so *darkness*'s 15' covers the cell and the eight
        around it. Walking out of the radius lights the party again. Some darkness stops infravision as well.

        On a level whose [`light`][osrlib.crawl.dungeon.LevelSpec.light] is `"daylight"`, the party is lit
        without a light of its own. The same applies by day on a wilderness hex. During an encounter with
        a [`campfire`][osrlib.crawl.encounter.EncounterState.campfire], the fire lights the party and reaches
        30 feet from the party line. Darkness suppresses daylight and firelight as it would a torch.

        Returns:
            A pair: whether the party is lit, and whether infravision works. Infravision is
                allowed unless a darkness effect blocks it. Whether a member has infravision at all
                is [`member_has_infravision`][osrlib.crawl.session.GameSession.member_has_infravision].

        Examples:
            ```python
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.adventure import Adventure, TownSpec
            from osrlib.crawl.commands import EnterDungeon
            from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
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
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
            adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
            session = GameSession.new(Party(members=[hero]), adventure, seed=7)
            session.execute(EnterDungeon(dungeon_id="crypt"))

            # Nobody has lit a torch yet, so the party stands in the dark.
            lit, infravision_works = session.party_light()
            print(lit, infravision_works, session.member_has_infravision(hero))
            # False True False
            ```
        """
        source, infravision = self._party_light()
        return source != "none", infravision

    def _party_light(self) -> tuple[Literal["daylight", "campfire", "carried", "none"], bool]:
        """Return what lights the party and whether infravision works, for play and the player view."""
        darkness = self._darkness_on_party()
        if darkness:
            blocks = any(_flag_param(effect.definition.params, "blocks_infravision") for effect in darkness)
            return "none", not blocks
        if _party_location._daylight(self):
            return "daylight", True
        if self.encounter is not None and self.encounter.campfire:
            return "campfire", True
        living_ids = {member.id for member in self.party.living_members()}
        lit = any(
            effect.target_ref in living_ids and effect.definition.kind in LIGHT_EFFECT_KINDS
            for effect in self.ledger.effects
        )
        return ("carried" if lit else "none"), True

    def bright_light(self) -> bool:
        """Return whether the party has light as bright as daylight.

        The wandering-monster chance goes up by 1 in 6 for a party that can be seen coming. osrlib treats the
        flame of a torch or lantern as the baseline for the printed chance, so only a
        light whose data gives its brightness as daylight counts here, which in the built-in catalog
        means the cleric's *continual light*. The magic-user's *continual light* is "not as bright as
        daylight", so it doesn't count. See
        [the adaptations register](https://mmacy.github.io/osrlib-python/adaptations/), the page
        that lists where osrlib settles an ambiguous rule or supplies a default.

        A darkness effect that puts out the party's light, as
        [`party_light`][osrlib.crawl.session.GameSession.party_light] decides, puts this light out too.

        Returns:
            True when a living member has a light effect whose brightness is daylight and no darkness
                effect has put the party's light out.
        """
        living_ids = {member.id for member in self.party.living_members()}
        if self._darkness_on_party():
            return False
        return any(
            effect.target_ref in living_ids
            and effect.definition.kind in LIGHT_EFFECT_KINDS
            and effect.definition.params.get("brightness") == "daylight"
            for effect in self.ledger.effects
        )

    def _darkness_on_party(self) -> list[ActiveEffect]:
        """The darkness effects that put out the party's light right now, in ledger order.

        One on a living member counts wherever the party is. One anchored to a dungeon cell counts while the party
        stands on that cell's level within the effect's radius of it. The radius is the effect's `radius_feet` in
        whole ten-foot cells, measured as the light reveal measures a light's reach (the larger of the two axis
        distances), so *darkness*'s 15' radius covers the cell and the eight around it.
        """
        living_ids = {member.id for member in self.party.living_members()}
        location = self.dungeon_state.location
        here = (
            (location.dungeon_id, location.level_number, tuple(location.position))
            if location.kind == "dungeon" and location.position is not None
            else None
        )
        darkness: list[ActiveEffect] = []
        for effect in self.ledger.effects:
            if effect.definition.kind not in DARKNESS_EFFECT_KINDS:
                continue
            if effect.target_ref in living_ids:
                darkness.append(effect)
                continue
            if here is None:
                continue
            anchor = _parse_cell_location(self, effect.target_ref)
            if anchor is None or anchor[:2] != here[:2]:
                continue
            reach = _light_radius_feet(effect.definition.params) // _CELL_FEET
            if max(abs(anchor[2][0] - here[2][0]), abs(anchor[2][1] - here[2][1])) <= reach:
                darkness.append(effect)
        return darkness

    def member_has_infravision(self, member: Character) -> bool:
        """Return whether one member can see in the dark.

        Either the class has it, as the dwarf and the elf do, or an effect has granted it. The
        engine calls this when it decides whether a character can act in the dark, and when it sets
        the party's chance of being surprised.

        Args:
            member: The member to test.

        Returns:
            True when that member has infravision.
        """
        if any(ability.tag == "infravision" for ability in member.definition.abilities):
            return True
        return any(
            effect.target_ref == member.id and effect.definition.kind == "infravision" for effect in self.ledger.effects
        )

    # ------------------------------------------------------------------ the XP award

    def party_valuation_cp(self) -> int:
        """Return what the party's treasure is worth right now, in copper pieces.

        The value is in copper so that no rounding is lost along the way. The award converts it to
        gold once, at the end. The session measures the value when the party leaves town and again
        when it comes back, and the difference is the treasure experience.

        Every member counts, the dead included, because treasure carried out on a body still came
        home. Magic items and mundane gear count for nothing: magical treasure grants no experience,
        and selling off used gear is below the level of detail osrlib simulates.

        Returns:
            The coins, in copper, plus every valuable's listed value, converted to copper.

        Examples:
            ```python
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
            from osrlib.core.items import Coins
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.adventure import Adventure, TownSpec
            from osrlib.crawl.commands import GrantCoins
            from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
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
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
            adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
            session = GameSession.new(Party(members=[hero]), adventure, seed=7)

            before = session.party_valuation_cp()
            session.execute(GrantCoins(character_id=hero.id, coins=Coins(gp=25, sp=5)))
            print(session.party_valuation_cp() - before)
            # 2550
            ```
        """
        return sum(_member_valuation_cp(member) for member in self.party.members)

    def snapshot_treasure(self) -> None:
        """Open a trip for the whole party and record its starting treasure for the return award.

        The engine stores the value in
        [`treasure_snapshot_cp`][osrlib.crawl.session.GameSession.treasure_snapshot_cp].
        The [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] and
        [`PlaceParty`][osrlib.crawl.commands.PlaceParty] handlers call this method when the party goes into a
        dungeon with no trip open, and on a setting's map the
        [`SetOut`][osrlib.crawl.commands.SetOut] handler does, so you don't have to.

        It also records what each member carries at that moment in
        [`treasure_baselines_cp`][osrlib.crawl.session.GameSession.treasure_baselines_cp], replacing any entries
        from an earlier trip. Taking a new snapshot resets the wage total and preserves any unawarded defeats.
        """
        trip = Expedition(
            members=[_member_id(member) for member in self.party.members],
            treasure_snapshot_cp=self.party_valuation_cp(),
            treasure_baselines_cp={
                member.id: _member_valuation_cp(member) for member in self.party.members if member.id is not None
            },
            defeated_monsters=self.defeated_monsters,
        )
        self.party_state.expedition = trip
        for record in self.party_state.away:
            record.treasure_baseline_cp = None
        _peril._sync_treasure_baselines(self)

    def award_adventure_xp(self) -> list[Event]:
        """Award XP for the open trip, close it, and return the events.

        The engine calls this during settlement under the default rules. Use the commands listed on
        [`Expedition`][osrlib.crawl.states.Expedition] to settle a trip, so that retainer shares also come
        due and the party can win the adventure.

        Add the XP for defeated creatures to 1 XP per whole gp of treasure gained since departure. A loss
        counts as zero. Living party members in [`Expedition.members`][osrlib.crawl.states.Expedition.members]
        split the total evenly, rounding down. A recruit who stayed in town has no share. Treasure carried
        by the dead counts, but the dead take no share.

        Retainers and companions count as survivors, so they make each share smaller. A player character keeps the
        whole share. A retainer or a companion keeps the percentage in their record, which
        [`Party.xp_share_pct`][osrlib.crawl.party.Party.xp_share_pct] returns, rounded down, and the rest is lost: it
        doesn't go to the other members. The class's experience adjustment for prime requisites then applies to
        what the member kept. Each [`XpAwardedEvent`][osrlib.crawl.events.XpAwardedEvent] states the whole share in
        `award` and the percentage in `xp_share_pct`.

        The treasure gain adds back
        [`adventure_wages_cp`][osrlib.crawl.session.GameSession.adventure_wages_cp], the retainers' wages paid
        during the adventure, so wages don't make the award smaller.

        The method closes the trip even if nobody earns XP. This clears
        [`defeated_monsters`][osrlib.crawl.session.GameSession.defeated_monsters] and resets
        [`treasure_snapshot_cp`][osrlib.crawl.session.GameSession.treasure_snapshot_cp],
        [`treasure_baselines_cp`][osrlib.crawl.session.GameSession.treasure_baselines_cp], and
        `adventure_wages_cp`. With no trip open, the method returns an empty list.

        Returns:
            The [`AdventureXpAwardEvent`][osrlib.crawl.events.AdventureXpAwardEvent], then each
                survivor's award event and, where one gained a level, the level event. When the share
                rounds to zero, only the `AdventureXpAwardEvent`. An empty list when nobody survived or
                the total is zero.
        """
        from osrlib.crawl.events import AdventureXpAwardEvent

        trip = self.party_state.expedition
        events: list[Event] = []
        if trip is None:
            return events
        survivors = _expeditions._award_survivors(self)
        monster_xp = sum(record.xp for record in trip.defeated_monsters)
        treasure_xp = _pay._treasure_gain_cp(self) // 100
        _end_expedition(self)
        if not survivors:
            return events
        total = monster_xp + treasure_xp
        if total <= 0:
            return events
        share = total // len(survivors)
        events.append(
            AdventureXpAwardEvent(
                monster_xp=monster_xp,
                treasure_xp=treasure_xp,
                share=share,
                survivors=tuple(_member_id(member) for member in survivors),
            )
        )
        if share > 0:
            for member in survivors:
                events.extend(_control._award_member_xp(self, member, share))
        return events

    def award_immediate_xp(self, amount: int) -> list[Event]:
        """Divide one pool of experience among the survivors now, and return its events.

        Under a ruleset that awards experience immediately, the session calls this at the end of
        each encounter and each time the party takes treasure, so you don't call it. It
        divides the pool the way the return award does: evenly among the living, rounded down, with
        the remainder dropped, and a retainer or a companion keeps only the percentage in their record, as
        [`award_adventure_xp`][osrlib.crawl.session.GameSession.award_adventure_xp] describes. To award one
        character an amount, execute
        [`AwardXP`][osrlib.crawl.commands.AwardXP] instead, which the command log records and a replay
        repeats.

        Args:
            amount: The pool to divide. `0` awards nothing.

        Returns:
            Each survivor's award event and, where one gained a level, the level event. An empty
                list when nobody is alive or the share rounds to zero.

        Raises:
            ValueError: If `amount` is negative. The method makes no draw and awards nothing.
        """
        if amount < 0:
            raise ValueError(f"cannot award a negative experience pool, got amount={amount}")
        survivors = self.party.living_members()
        if not survivors:
            return []
        share = amount // len(survivors)
        if share == 0:
            return []
        events: list[Event] = []
        for member in survivors:
            events.extend(_control._award_member_xp(self, member, share))
        return events

    # ------------------------------------------------------------------ death records

    def _pile_saved_items(self, events: Sequence[Event]) -> None:
        """Move a dead member's surviving magic items to the pile on the current cell or hex.

        [`destroy_equipment`][osrlib.core.combat.destroy_equipment] leaves those items in the dead member's
        inventory. The session moves them to the pile in the same command that killed the member, so the party picks
        them up with [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure] and the feature id `"pile"`. The rest of
        the dead member's goods stay in their inventory, and a living member takes them with
        [`TakeItems`][osrlib.crawl.commands.TakeItems]. In town there's no pile.
        A monster's saved items stay where they are, because a slain NPC adventurer's whole
        inventory goes to the pile when the encounter ends.

        Args:
            events: The just-executed command's events, in order.
        """
        site = _party_location._pile_site(self)
        if site is None:
            return
        members = {member.id: member for member in self.party.members}
        for event in events:
            if not isinstance(event, EquipmentDestroyedEvent) or not event.saved_items:
                continue
            member = members.get(event.target_id)
            if member is None:
                continue
            pile = site.ensure()
            for instance_id in event.saved_items:
                instance = member.inventory.magic_item(instance_id)
                if instance is not None:
                    _party_members._remove_instance(member, instance)
                    pile.magic_items.append(instance)

    def _settle_lantern_lights(self) -> list[Event]:
        """Put out each burning lantern's light whose lantern left its holder without being handed over or dropped.

        A referee's [`RemoveItem`][osrlib.crawl.commands.RemoveItem], a toll that a gate or a trigger takes, and an
        attack that destroys equipment can take a burning lantern from a member. The light goes out with the lantern,
        with an `exploration.light.extinguished` [`LightEvent`][osrlib.crawl.events.LightEvent], after every accepted
        command. A hand-over or a drop has already moved the light or put it out, so this finds nothing then.
        """
        from osrlib.crawl._light import _settle_lantern_lights

        return _settle_lantern_lights(self)

    def _identify_packed_bags(self) -> None:
        """Identify each member's bag of holding that already takes its carrier's treasure, with no event.

        A session never holds such a bag unidentified, so the first view shows the true load and movement rate.
        [`GameSession.new`][osrlib.crawl.session.GameSession.new] calls this for a party that comes in with one, and
        [`load_game`][osrlib.persistence.load_game] calls it for a save from an older engine that put treasure in an
        unidentified bag. The rule is the one `_identify_filled_bags` applies after every command. No
        event records it, because no command used the bag, and it makes no draws.
        """
        from osrlib.core.items import _bags_to_identify

        for member in self.party.members:
            for bag in _bags_to_identify(member.inventory):
                bag.identified = True

    def _identify_filled_bags(self) -> list[Event]:
        """Identify each member's bag of holding that the command just made take treasure, and return the events.

        A bag takes treasure when the treasure outside its carrier's identified bags weighs more than the bag's full
        weight of 600 coins, because that's when the bag makes the load lighter. Taking treasure is using the bag,
        so it identifies the bag, with the [`ItemIdentifiedEvent`][osrlib.crawl.events.ItemIdentifiedEvent] that
        any first use gives. The rule is about what the party learns of the item, so it applies under every
        encumbrance option, `none` included. This runs after every accepted command, so any command after which
        the rule holds emits the event, such as a take, a grant, a gift, a sale, or an exchange. A command whose
        trigger or quest reward grants treasure gets it in its result too, from the nested command. The events
        close the handler's events, before the session records deaths. A refused command changes nothing, so it
        never gets here. A party that comes into a new session with an unidentified bag that already holds that
        much treasure has the bag identified as the session is created, with no event, and
        [`load_game`][osrlib.persistence.load_game] identifies such a bag in an older save as it loads, also with no
        event. It makes no draws, and a party with no unidentified bag of holding gets no events from it.
        """
        from osrlib.core.items import _bags_to_identify
        from osrlib.crawl import _magic_items

        events: list[Event] = []
        for member in self.party.members:
            for bag in _bags_to_identify(member.inventory):
                events.extend(_magic_items._identify_item_events(self, member, bag))
        return events

    def _reveal_disguises(self, events: list[Event]) -> list[Event]:
        """End the disguise of each disguised creature that has died, and return `events` with a reveal for each.

        A creature whose template sets [`appears_as`][osrlib.core.monsters.MonsterTemplate.appears_as] shows the players
        what it appears to be until it dies (see `encounter._shown_template`). Every way a creature dies passes
        through `execute`, so this is the one place that ends a disguise. The
        [`MonsterRevealedEvent`][osrlib.crawl.events.MonsterRevealedEvent] goes right after the event that reports the
        creature's death, or at the end when no event reports it, and the creature's `disguise_ended` is set. The
        call takes no draw.
        """
        from osrlib.core.effects import has_condition

        pending = {
            monster_id: monster
            for monster_id, monster in self.monsters.items()
            if monster.template.appears_as is not None
            and not monster.disguise_ended
            and has_condition(monster, Condition.DEAD)
        }
        if not pending:
            return events

        def reveal(monster: MonsterInstance) -> MonsterRevealedEvent:
            template = monster.template
            try:
                apparent = self.effective_monsters.get(template.appears_as or "")
            except ValueError:
                apparent = template
            monster.disguise_ended = True
            group_id = next(
                (
                    group.id
                    for group in (self.encounter.groups if self.encounter is not None else ())
                    if monster.id in group.monster_ids
                ),
                next(
                    (
                        event.group_id
                        for event in events
                        if isinstance(event, MonsterDefeatedEvent) and event.monster_id == monster.id
                    ),
                    None,
                ),
            )
            return MonsterRevealedEvent(
                monster_id=monster.id,
                group_id=group_id,
                family_id=template.family_id,
                display_name=template.display_name,
                display_name_plural=template.display_name_plural,
                apparent_family_id=apparent.family_id,
                categories=template.categories,
            )

        shown: list[Event] = []
        for event in events:
            shown.append(event)
            if (
                isinstance(event, ConditionGainedEvent)
                and event.condition == Condition.DEAD.value
                and event.target_id in pending
            ):
                shown.append(reveal(pending.pop(event.target_id)))
        shown.extend(reveal(monster) for monster in pending.values())
        return shown

    def _record_deaths(self, events: Sequence[Event]) -> None:
        """Record party deaths with the round and the cause just resolved.

        Use the current round unless `_pass_outdoors` recorded the death earlier in this command.

        The cause is `poison` when the death event says poison killed. Otherwise it's `damage` when
        the member took damage after their last failed save before the death, and `unknown` when
        they didn't. Only *neutralize poison* uses the difference between poison and other causes.

        Only a death recorded in these events counts: the member gains the `dead` condition, which
        [`kill`][osrlib.core.effects.kill] reports before its death event. A `combat.death.permanent`
        event for a member who was already dead, such as fire on the corpse of a member who wears a
        ring of regeneration, leaves the record as it was, so the revival windows still count from
        the death.

        A member who died while they were away comes back with the record of it, which has the round they died, so
        this leaves it as it is.

        Args:
            events: The just-executed command's events, in order. Monsters and NPC adventurers have
                ids that aren't members', so their deaths are never recorded.
        """
        arrived = {event.character_id for event in events if isinstance(event, MemberAddedEvent)}
        for member_id, cause in _causes_of_death(events, {member.id for member in self.party.members}).items():
            if member_id not in arrived or member_id not in self.death_records:
                at = self._death_rounds.get(member_id, self.clock.rounds)
                self.death_records[member_id] = DeathRecord(round=at, cause=cause)

    def _party_lost_a_member(self, events: Sequence[Event]) -> bool:
        """Whether these events can have left nobody standing, which is when the session checks for a wipe.

        They felled a party member, ended a battle in defeat, or took a member out of the party by a play command or by
        the member's own choice, such as a retainer who quits. A referee's removal doesn't count, because the referee
        decides what comes next. Monsters and NPC adventurers have ids that aren't members', so their deaths and
        statues never count either.
        """
        member_ids = {member.id for member in self.party.members}
        return any(
            # A battle the party enters with nobody standing ends in defeat at once, and no member falls in it. The
            # defeat clears the battle and the encounter, so the session has to end there too, or it would be left
            # in `battle` mode with neither open.
            (isinstance(event, BattleEndedEvent) and event.code == "battle.ended.defeat")
            or (isinstance(event, DeathEvent) and event.target_id in member_ids)
            or (isinstance(event, MemberRemovedEvent) and event.reason is not MemberLeaveReason.REMOVED)
            or (
                isinstance(event, ConditionGainedEvent)
                and event.condition == Condition.PETRIFIED.value
                and event.target_id in member_ids
            )
            for event in events
        )

    def _slew_a_monster(self, events: Sequence[Event]) -> bool:
        """Whether these events killed a creature that isn't a party member while an encounter is open.

        A monster or an NPC adventurer can die outside a battle, to a wand, a scroll, or an effect that runs out
        while time passes, and the session then checks whether the encounter has anyone left to meet, before it
        records deaths and checks for a lost party.
        """
        if self.encounter is None:
            return False
        member_ids = {member.id for member in self.party.members}
        return any(isinstance(event, DeathEvent) and event.target_id not in member_ids for event in events)

    def _end_on_party_wipe(self) -> list[Event]:
        """End the session when the death, petrification, or departure just resolved left nobody standing.

        A member stands while they are neither dead nor petrified. A party turned wholly to stone has fallen, as a dead
        party has, though a statue still counts among [`Party.living_members`][osrlib.crawl.party.Party.living_members]
        for every other rule. This is the only path into `game_over`, whatever felled the party: a lost battle, a trap,
        a fall, starvation, a poison that finished the last member while the referee moved the clock, a basilisk's gaze,
        a cockatrice's beak, or the last retainer standing who quit. Any open encounter or battle clears, because a
        session that has ended has no live play state. The effects on the encounter's monsters end with it, and a keyed
        area keeps the monsters still standing, so a referee who resumes play finds them there. The session reports the
        ending as one [`GameOverEvent`][osrlib.crawl.events.GameOverEvent], after the events of those effects ending.

        This runs because of an event, not because of the party's state: it runs only for a command whose
        events felled a member or took one out, so carrying an already-fallen party to town, which is the first
        step of a revival, never re-enters game over. That holds for statues as it does for the dead,
        so a stone party placed in town stays in `town`, where *stone to flesh* from a magic-user who
        joins with [`AddMember`][osrlib.crawl.commands.AddMember] can bring it back. A session already
        in a terminal mode stays in it, so a party that dies after winning stays in `victory`. A death there still
        records the fall, because a party with nobody left standing can't go on to another adventure.

        Returns:
            The ending events, or nothing when a member still stands. When a battle was open, as when a referee's
                damage or a poison that runs out between rounds fells the party, a
                [`BattleEndedEvent`][osrlib.crawl.events.BattleEndedEvent] with the code `battle.ended.defeat` comes
                before the `GameOverEvent`, as it does when the party falls in a round.
        """
        if _anyone_standing(self.party):
            return []
        _expeditions._record_fall(self)
        if self.mode.terminal:
            return []
        from osrlib.crawl import encounter as encounter_module

        # A wipe inside a round has already ended the battle. One between rounds, such as a referee's damage or a
        # poison that runs out during AdvanceTime, ends it here, with the event a round would emit, before the
        # monsters' effects end.
        events: list[Event] = [BattleEndedEvent(code="battle.ended.defeat")] if self.battle is not None else []
        events.extend(encounter_module._abandon_encounter(self))
        return [*events, *_expeditions._end_in_defeat(self)]

    # ------------------------------------------------------------------ handing off

    def check_hand_off(self, key: str | None = None) -> tuple[Rejection, ...]:
        """Check whether [`hand_off`][osrlib.crawl.session.GameSession.hand_off] can export this game.

        Check each rejection's `code` before offering a hand-off.

        - `session.hand_off.still_playing` includes the current `mode` in `params`. Wait for the game to end
          or send [`LeaveAdventure`][osrlib.crawl.commands.LeaveAdventure] in town or on the road. In `returning`,
          register listeners and send [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure] first.
        - `session.hand_off.reserved_id` includes the first conflicting `id` in `params`. An older save can
          use the reserved form `@<key>/<id>` for local content. You can still play that save.
        - `session.hand_off.key_in_use` includes the conflicting `key` in `params`. Another town, a qualified
          ID, or an unfinished adventure already uses that key. Omit the override or choose an unused key.
        - `session.hand_off.key_fixed` includes the adventure's `key` in `params`. This game began with a return, so
          items the party left in other adventures can already be named with that key. Omit the override.

        Args:
            key: An optional replacement for [`AdventureState.key`][osrlib.crawl.states.AdventureState.key].

        Returns:
            All reasons for refusal, or an empty tuple if you can hand off. Check whether the party can
                start its next adventure separately with [`check_new`][osrlib.crawl.session.GameSession.check_new].

        Raises:
            ValueError: The supplied key isn't a string or has an invalid format. Use 1 to 40 lowercase ASCII
                letters, digits, hyphens, or underscores, starting with a letter or digit.

        Examples:
            ```python
            from osrlib.core.character import CHARACTER_CREATION_STREAM
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.adventure import TownSpec
            from osrlib.crawl.commands import LeaveAdventure
            from osrlib.crawl.generation import generate_adventure
            from osrlib.crawl.party import Party
            from osrlib.crawl.party_generation import generate_party
            from osrlib.crawl.session import GameSession

            stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
            rolled = generate_party(count=2, ruleset=Ruleset(), stream=stream)
            party = Party(members=list(rolled.characters))
            mines = generate_adventure(name="Mines", town=TownSpec(name="Ash"), seed=11).adventure
            game = GameSession.new(party, mines, seed=7)
            print([reason.code for reason in game.check_hand_off()])
            # ['session.hand_off.still_playing']
            result = game.execute(LeaveAdventure())
            assert result.accepted
            print(game.check_hand_off())
            # ()
            ```
        """
        return tuple(_hand_off._hand_off_rejections(self, self.adventure_state.key if key is None else key))

    def hand_off(self, key: str | None = None) -> Handoff:
        """Copy the party, towns, and adventure after the game ends.

        Call this after victory, [`LeaveAdventure`][osrlib.crawl.commands.LeaveAdventure], or defeat.
        You can hand off a fallen party, but it can't start another game. To continue, rescue someone who fell
        or use [`CarryOn`][osrlib.crawl.commands.CarryOn] before handing off.
        The original game stays unchanged. No time passes and the engine rolls no dice.

        - The copied adventure shows the party in town, or on the road if it left the adventure there or won it in a
          dungeon on a setting's map. Unwedged doors the party opened on the level it left swing shut. A trip still open
          goes on if the party left on the road. Any other, such as one in an older victory save, closes without an
          award.
        - Records of characters who stayed in town travel in [`PartyState.away`][osrlib.crawl.states.PartyState.away].
          Changing the adventure key also changes references to its town in games without a map.
        - Effects on members stay with the party. Effects on creatures and places in the adventure go into
          [`AdventureState.parked_effects`][osrlib.crawl.states.AdventureState.parked_effects].
        - The party and town use qualified IDs such as `@mines/silver-key` for local items, spells, valuables,
          and lasting modifiers. Display names stay the same. Each state includes the equipment and spell
          definitions it needs from other adventures.
        - [`PartyState.needed`][osrlib.crawl.states.PartyState.needed] records the items and valuables an
          unfinished adventure still requires.

        Args:
            key: Override [`AdventureState.key`][osrlib.crawl.states.AdventureState.key] for the copied adventure,
                its town if it has no map, and the IDs qualified here. Omit it to use the current key.
                After a return, you can't change the key.

        Returns:
            A [`Handoff`][osrlib.crawl.states.Handoff]. Pass `party_state` and optionally `setting_state` to
                [`GameSession.new`][osrlib.crawl.session.GameSession.new] or store the party with
                [`save_party_state`][osrlib.persistence.save_party_state]. Save the latest `adventure_state` for
                each key if the party might return.

        Raises:
            ValueError: The supplied key isn't a string or has an invalid format, or
                [`check_hand_off`][osrlib.crawl.session.GameSession.check_hand_off] returned rejections.
                For a refusal the message lists the codes.

        Examples:
            ```python
            from osrlib.core.character import CHARACTER_CREATION_STREAM
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.adventure import TownSpec
            from osrlib.crawl.commands import LeaveAdventure
            from osrlib.crawl.generation import generate_adventure
            from osrlib.crawl.party import Party
            from osrlib.crawl.party_generation import generate_party
            from osrlib.crawl.session import GameSession

            stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
            rolled = generate_party(count=2, ruleset=Ruleset(), stream=stream)
            party = Party(members=list(rolled.characters))
            mines = generate_adventure(name="Mines", town=TownSpec(name="Ash"), seed=11).adventure
            game = GameSession.new(party, mines, seed=7)
            result = game.execute(LeaveAdventure())
            assert result.accepted
            handoff = game.hand_off()
            barrow = generate_adventure(name="Barrow", town=TownSpec(name="Hollin"), seed=12).adventure
            next_game = GameSession.new(handoff.party_state, barrow, seed=8, setting_state=handoff.setting_state)
            print(next_game.mode.value, sorted(next_game.setting_state.towns))
            # town ['barrow', 'mines']
            ```
        """
        key = self.adventure_state.key if key is None else key
        if rejections := _hand_off._hand_off_rejections(self, key):
            raise ValueError("can't hand off the session: " + ", ".join(rejection.code for rejection in rejections))
        return _hand_off._hand_off(self, key)

    # ------------------------------------------------------------------ views

    @overload
    def view(self, visibility: Literal[Visibility.PLAYER]) -> osrlib.crawl.views.PlayerView: ...

    @overload
    def view(self, visibility: Literal[Visibility.REFEREE]) -> osrlib.crawl.views.RefereeView: ...

    def view(self, visibility: Visibility) -> osrlib.crawl.views.PlayerView | osrlib.crawl.views.RefereeView:
        """Return a fresh snapshot for the players or the referee.

        Build a new view after each command. The player view hides unexplored areas, monster
        hit points, and referee rolls. The referee view has flat fields such as `view.monsters`
        and `view.flags`. Use `view.feature_handles` to send the same `feature_id` a player would.

        Keep the `GameSession` and referee view on the server. Send the player view and the
        events [`player_copy`][osrlib.crawl.events.player_copy] returns to the player's client.
        Neither view includes the master seed, RNG stream positions, or player-handle key.
        To store the game, use [`save_game`][osrlib.persistence.save_game].

        Args:
            visibility: `Visibility.PLAYER` for a player screen or `Visibility.REFEREE` for a
                referee tool, debugging panel, or test. The strings `"player"` and `"referee"`
                select the same views.

        Returns:
            A [`PlayerView`][osrlib.crawl.views.PlayerView] for `Visibility.PLAYER` and a
                [`RefereeView`][osrlib.crawl.views.RefereeView] for `Visibility.REFEREE`. A type checker
                infers which one when it knows the argument is one of the two members, such as
                `Visibility.PLAYER` written in the call, so you can read a field that only one of the
                two views has without narrowing the result. For an argument declared as `Visibility`, it
                infers either view.

        Raises:
            ValueError: If `visibility` is neither a `Visibility` member nor one of its two values.

        Examples:
            ```python
            from osrlib.core.alignment import Alignment
            from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
            from osrlib.core.events import Visibility
            from osrlib.core.rng import RngStreams
            from osrlib.core.ruleset import Ruleset
            from osrlib.crawl.adventure import Adventure, TownSpec
            from osrlib.crawl.commands import EnterDungeon
            from osrlib.crawl.dungeon import DungeonSpec, LevelSpec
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
            level = LevelSpec(number=1, width=1, height=1, entrance=(0, 0))
            crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
            adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))
            session = GameSession.new(Party(members=[hero]), adventure, seed=7)
            session.execute(EnterDungeon(dungeon_id="crypt"))

            player = session.view(Visibility.PLAYER)
            referee = session.view(Visibility.REFEREE)
            print(player.mode, player.party[0].name)
            # exploring Hild

            # The referee sees the session flags; the player whitelist has no such field.
            print(referee.flags, "flags" in player.model_dump())
            # {} False

            # Neither view carries the master seed.
            print("master_seed" in referee.model_dump())
            # False
            ```
        """
        # `Visibility` is a string enum, so its serialized value `"player"` equals the member without being it.
        # Converting first gives that string the players' view and refuses any other value.
        if Visibility(visibility) is Visibility.PLAYER:
            return osrlib.crawl.views.build_player_view(self)
        return osrlib.crawl.views.build_referee_view(self)


# ---------------------------------------------------------------------- the opening


def _canonical(value: object) -> object:
    """Convert integers over 10,000 bits to hex strings before encoding the adventure as JSON."""
    if isinstance(value, dict):
        return {key: _canonical(entry) for key, entry in value.items()}
    if isinstance(value, list):
        return [_canonical(entry) for entry in value]
    if isinstance(value, int) and value.bit_length() > 10_000:
        return hex(value)
    return value


def _adventure_digest(adventure: Adventure) -> str:
    """Hash the adventure with sorted JSON keys so that reordering keys preserves the digest."""
    text = json.dumps(_canonical(adventure.model_dump(mode="json")), sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


def _take_opening(session: GameSession) -> dict[str, object]:
    """Copy the starting state into JSON-compatible values independent of the live game."""
    return _Opening(
        party_state=session.party_state.model_dump(mode="json"),
        setting_state=session.setting_state.model_dump(mode="json"),
        adventure_state=_adventure_state_data(session.adventure_state),
        key=session.adventure_state.key,
        seed=session.master_seed,
        ruleset=session.ruleset.model_dump(mode="json"),
        adventure_digest=_adventure_digest(session.adventure),
        engine_version=engine_version(),
    ).model_dump(exclude_unset=True)


# ---------------------------------------------------------------------- the forwards to the state blocks


class _Forward(property):
    """Forward reads and assignments to a field on a state model."""

    def __init__(self, block: str, field: str) -> None:
        def write(session: GameSession, value: Any) -> None:
            setattr(getattr(session, block), field, value)

        super().__init__(attrgetter(f"{block}.{field}"), write)
        self.block = block
        self.field = field


class _TripForward(property):
    """Forward reads and assignments to the current expedition.

    When no trip is open, return a new value from `empty` on read and raise `ValueError` on assignment. Each read gets
    its own value, so no two sessions ever share one.
    """

    def __init__(self, field: str, empty: Callable[[], Any]) -> None:
        def read(session: GameSession) -> Any:
            trip = session.party_state.expedition
            return empty() if trip is None else getattr(trip, field)

        def write(session: GameSession, value: Any) -> None:
            trip = session.party_state.expedition
            if trip is None:
                raise ValueError("no trip is open, so nothing would hold the value: `snapshot_treasure` opens a trip")
            setattr(trip, field, value)

        super().__init__(read, write)
        self.block = "party_state.expedition"
        self.field = field


_FORWARDS: dict[str, _Forward | _TripForward] = {
    "party": _Forward("party_state", "party"),
    "clock": _Forward("party_state", "clock"),
    "allocator": _Forward("party_state", "allocator"),
    "ledger": _Forward("party_state", "ledger"),
    "player_effect_ids": _Forward("party_state", "player_effect_ids"),
    "death_records": _Forward("party_state", "death_records"),
    "deprivation": _Forward("party_state", "deprivation"),
    "turns_since_rest": _Forward("party_state", "turns_since_rest"),
    "sleep_count": _Forward("party_state", "sleep_count"),
    "last_prepared_sleep": _Forward("party_state", "last_prepared_sleep"),
    "treasure_snapshot_cp": _TripForward("treasure_snapshot_cp", lambda: None),
    "treasure_baselines_cp": _TripForward("treasure_baselines_cp", _ReadOnlyDict),
    "adventure_wages_cp": _TripForward("wages_cp", int),
    "defeated_monsters": _TripForward("defeated_monsters", _ReadOnlyList),
    "town_recruit": _Forward("_town_state", "recruit"),
    "monsters": _Forward("adventure_state", "monsters"),
    "npcs": _Forward("adventure_state", "npcs"),
    "flags": _Forward("adventure_state", "flags"),
    "flag_rounds": _Forward("adventure_state", "flag_rounds"),
    "fired_triggers": _Forward("adventure_state", "fired_triggers"),
    "quests": _Forward("adventure_state", "quests"),
    "journal": _Forward("adventure_state", "journal"),
    "joined_characters": _Forward("adventure_state", "joined_characters"),
    "listener_state": _Forward("adventure_state", "listener_state"),
    "alerted_areas": _Forward("adventure_state", "alerted_areas"),
    "heard_areas": _Forward("adventure_state", "heard_areas"),
    "odometer_thirds": _Forward("adventure_state", "odometer_thirds"),
    "wandering_counter": _Forward("adventure_state", "wandering_counter"),
    "noise_since_check": _Forward("adventure_state", "noise_since_check"),
}
"""Map each forwarded `GameSession` attribute to its state model and field.

To add one, define the field in its block, add the forward here, and declare the attribute in the class with its type
and its docstring. `GameSession.dungeon_state` and `GameSession.hiring` are properties of their own, because they do
more than forward.
"""

for _name, _forward in _FORWARDS.items():
    setattr(GameSession, _name, _forward)


# ---------------------------------------------------------------------- referee handlers


def _grant_recipient(session: GameSession, character_id: str | None) -> tuple[Character | None, Rejection | None]:
    """Validate the destination before rolling a grant. No member means the ground."""
    if character_id is None:
        if _party_location._pile_site(session) is None:
            return None, Rejection(code="session.grant.no_floor")
        return None, None
    try:
        return session.member(character_id), None
    except ValueError:
        return None, Rejection(code="session.command.unknown_member", params={"character": character_id})


def _handle_grant_item(session: GameSession, command: GrantItem) -> tuple[list[Rejection], list[Event]]:
    member, refusal = _grant_recipient(session, command.character_id)
    if refusal is not None:
        return [refusal], []
    try:
        template = session.effective_equipment.get(command.item_id)
    except ValueError:
        template = None
    if template is not None and command.spell_ids:
        return [
            Rejection(code="session.command.scroll_spells", params={"item": command.item_id, "reason": "not_a_scroll"})
        ], []
    if template is not None:
        if member is None:
            gear = DroppedItem(item_id=command.item_id, quantity=command.quantity)
            return [], [_hauling._place_loot(session, DropPile(items=[gear]))]
        granted_stack = ItemInstance(template=template, quantity=command.quantity)
        member.inventory.items.append(granted_stack)
        item_ids = (command.item_id,) * command.quantity
        granted_goods: list = [granted_stack]
    else:
        try:
            magic_template = load_magic_items().get(command.item_id)
        except ValueError:
            return [Rejection(code="session.command.unknown_item", params={"item": command.item_id})], []
        scroll_state, reason = _authored_scroll_state(magic_template, command.spell_ids, session.effective_spells)
        if reason is not None:
            return [
                Rejection(code="session.command.scroll_spells", params={"item": command.item_id, "reason": reason})
            ], []
        # A granted magic item is made exactly as a placed one is when its cache is
        # emptied: its rolls come off the treasure stream at the tier in force now.
        tier = _treasure_tier(session)
        granted = [
            _instantiate_magic_item(
                command.item_id,
                tier=tier,
                stream=session.streams.get(TREASURE_STREAM),
                allocator=session.allocator,
                scroll_state=scroll_state,
            )
            for _ in range(command.quantity)
        ]
        if member is None:
            return [], [_hauling._place_loot(session, DropPile(magic_items=granted))]
        member.inventory.items.extend(granted)
        item_ids = tuple(instance.instance_id for instance in granted)
        granted_goods = list(granted)
    return [], [
        ItemAcquiredEvent(
            character_id=_member_id(member),
            item_ids=item_ids,
            item_quantities=Counter(item_ids),
            origin="grant",
            **_item_name_fields(granted_goods),
        )
    ]


def _handle_grant_valuable(session: GameSession, command: GrantValuable) -> tuple[list[Rejection], list[Event]]:
    member, refusal = _grant_recipient(session, command.character_id)
    if refusal is not None:
        return [refusal], []
    if command.id:
        # An id a catalog item or an instance also has would make a removal by it take the wrong thing.
        named = HasItemCondition(item_id=command.id)
        reason = None
        if _INSTANCE_ID_SHAPE.fullmatch(command.id):
            reason = "instance_id"
        elif _dangling_condition_item(named, session.effective_equipment, load_magic_items(), frozenset()) is None:
            reason = "item_id"
        if reason is not None:
            return [Rejection(code="session.command.valuable_id", params={"id": command.id, "reason": reason})], []
    if command.value_gp is None:
        # A rolled piece is made as the treasure tables make one, on the treasure stream, and then takes the
        # command's name, phrase, and weight.
        piece = _generate_valuable(
            command.kind, stream=session.streams.get(TREASURE_STREAM), allocator=session.allocator
        )
        name = command.name or piece.name
        weight = piece.weight_coins if command.weight_coins is None else command.weight_coins
        update = {"name": name, "phrase": command.phrase, "weight_coins": weight, "authored_id": command.id}
        piece = piece.model_copy(update=update)
    else:
        weight = command.weight_coins
        if weight is None:
            weight = next(row.weight_coins for row in load_equipment().treasure_weights if row.id == command.kind)
        piece = ValuableInstance(
            instance_id=session.allocator.allocate("valuable"),
            kind=command.kind,
            name=command.name,
            phrase=command.phrase,
            authored_id=command.id,
            value_gp=command.value_gp,
            weight_coins=weight,
        )
    if member is None:
        return [], [_hauling._place_loot(session, DropPile(valuables=[piece]))]
    member.inventory.valuables.append(piece)
    _keep_unseen_change_out_of_award(session, member, piece.value_gp * 100)
    return [], [
        ItemAcquiredEvent(
            character_id=_member_id(member),
            item_ids=(piece.instance_id,),
            item_quantities={piece.instance_id: 1},
            origin="grant",
            valuable_authored_ids={piece.instance_id: piece.authored_id} if piece.authored_id else {},
            **_goods_name_fields([piece]),
        )
    ]


def _authored_roll(session: GameSession, expression: str) -> tuple[int, Event]:
    """Roll a command's dice on the adjudication stream: the amount, at least 1, and the referee's event for the roll.

    A handler calls it only after every check has passed, so a refused command draws nothing.
    """
    from osrlib.core.dice import roll

    result = roll(expression, session.streams.get(ADJUDICATION_STREAM))
    return max(1, result.total), DiceRolledEvent(expression=expression, total=result.total, rolls=result.rolls)


def _handle_grant_coins(session: GameSession, command: GrantCoins) -> tuple[list[Rejection], list[Event]]:
    member, refusal = _grant_recipient(session, command.character_id)
    if refusal is not None:
        return [refusal], []
    if command.coins is not None and command.coins.total_coins == 0:
        if command.character_id is None:
            return [Rejection(code="items.coins.nothing_named")], []
        return [Rejection(code="items.coins.nothing_named", params={"character": command.character_id})], []
    events: list[Event] = []
    coins = command.coins
    if command.coins_dice is not None:
        count, rolled = _authored_roll(session, command.coins_dice)
        events.append(rolled)
        coins = Coins(**{command.denomination: count})
    assert coins is not None  # the model requires one of the two
    if member is None:
        events.append(_hauling._place_loot(session, DropPile(coins=coins)))
        return [], events
    purse = member.inventory.purse
    for denomination in ("pp", "gp", "ep", "sp", "cp"):
        setattr(purse, denomination, getattr(purse, denomination) + getattr(coins, denomination))
    _keep_unseen_change_out_of_award(session, member, coins.value_cp)
    events.append(
        ItemAcquiredEvent(
            character_id=_member_id(member),
            coins_gp_value=coins.value_gp,
            coins=coins,
            origin="grant",
        )
    )
    return [], events


def _removal_rejection(
    member: Character, item_id: str, quantity: int, valuable_ids: frozenset[str]
) -> Rejection | None:
    """Return why a removal of `quantity` of `item_id` from the member would be refused, or `None`.

    The session's removal handler and the interpreter's carrier selector both call this, so the
    session never refuses a removal the selector expanded. An instance id belongs to one magic item
    or valuable, and so does a valuable's authored id, so its removal passes only with a quantity of 1. An id in
    `valuable_ids`, the adventure's authored valuable ids, names the valuable alone, so a member with an item of that
    catalog id and no such valuable is refused. Any other id is a catalog id. The function counts the member's mundane
    units with that id, carried and equipped. It counts no magic items, so a removal by a magic item's catalog id is
    refused.
    """
    inventory = member.inventory
    if item_id in valuable_ids:
        carried = quantity == 1 and _carried_valuable(member, item_id) is not None
    elif _removed_valuable(member, item_id) is not None or inventory.magic_item(item_id) is not None:
        carried = quantity == 1
    else:
        units = sum(
            instance.quantity
            for instance in inventory.all_instances()
            if isinstance(instance, ItemInstance) and instance.template.id == item_id
        )
        carried = units >= quantity
    if carried:
        return None
    return Rejection(code="items.remove.not_carried", params={"character": _member_id(member), "item": item_id})


def _removed_valuable(member: Character, item_id: str) -> ValuableInstance | None:
    """Return the gem or piece of jewellery a removal of `item_id` takes from the member, or `None`.

    An instance id names its piece. Any other id names the first piece whose authored id it is, which validation keeps
    apart from every catalog id.
    """
    by_instance = next((piece for piece in member.inventory.valuables if piece.instance_id == item_id), None)
    return by_instance if by_instance is not None else _carried_valuable(member, item_id)


def _handle_remove_item(session: GameSession, command: RemoveItem) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl import _magic_items

    try:
        member = session.member(command.character_id)
    except ValueError:
        return [Rejection(code="session.command.unknown_member", params={"character": command.character_id})], []
    rejection = _removal_rejection(member, command.item_id, command.quantity, session.valuable_ids)
    if rejection is not None:
        return [rejection], []
    inventory = member.inventory
    events: list[Event] = []
    valuable = _removed_valuable(member, command.item_id)
    removed = valuable if valuable is not None else _party_members._held_item(member, command.item_id)
    magic = inventory.magic_item(command.item_id)
    if magic is not None:
        # Removal releases the item's effects, as taking it off would. It skips the curse
        # check, because the referee takes the item and the bearer doesn't let go of it.
        events.extend(_magic_items._release_instance_effects(session, magic))
        _party_members._remove_instance(member, magic)
        item_ids: tuple[str, ...] = (command.item_id,)
    elif valuable is not None:
        inventory.valuables.remove(valuable)
        _keep_unseen_change_out_of_award(session, member, -valuable.value_gp * 100)
        # The event lists the piece by its instance id, as every item event does, whether the command named it by that
        # id or by its authored id.
        item_ids = (valuable.instance_id,)
    else:
        # Units come out of the pack before anything the member has in use, so a removal
        # takes the spare sword before the one in hand.
        remaining = command.quantity
        for instance in [*inventory.items, *inventory.equipped_instances()]:
            if remaining == 0:
                break
            if not isinstance(instance, ItemInstance) or instance.template.id != command.item_id:
                continue
            taken = min(remaining, instance.quantity)
            if taken == instance.quantity:
                _party_members._remove_instance(member, instance)
            else:
                instance.quantity -= taken
            remaining -= taken
        item_ids = (command.item_id,) * command.quantity
    events.append(
        ItemsRemovedEvent(
            character_id=_member_id(member),
            item_ids=item_ids,
            **_goods_name_fields([removed] if removed is not None else []),
        )
    )
    return [], events


def _handle_remove_coins(session: GameSession, command: RemoveCoins) -> tuple[list[Rejection], list[Event]]:
    try:
        member = session.member(command.character_id)
    except ValueError:
        return [Rejection(code="session.command.unknown_member", params={"character": command.character_id})], []
    purse = member.inventory.purse
    if command.value_cp is not None:
        if purse.value_cp < command.value_cp:
            return [
                Rejection(
                    code="items.coins.insufficient_value",
                    params={"character": command.character_id, "value_cp": command.value_cp},
                )
            ], []
        paid, change = purse._pay_cp(command.value_cp)
        _keep_unseen_change_out_of_award(session, member, -command.value_cp)
        return [], [
            ItemsRemovedEvent(character_id=_member_id(member), coins_gp_value=paid.value_gp, coins=paid, change=change)
        ]
    # The command's validator sets exactly one of the two fields.
    coins = command.coins or Coins()
    if coins.total_coins == 0:
        return [Rejection(code="items.coins.nothing_named", params={"character": command.character_id})], []
    denominations = ("pp", "gp", "ep", "sp", "cp")
    for denomination in denominations:
        if getattr(coins, denomination) > getattr(purse, denomination):
            # The purse pays in the coins named or not at all: no change is made from
            # another denomination.
            return [
                Rejection(
                    code="items.coins.insufficient",
                    params={"character": command.character_id, "coin": denomination},
                )
            ], []
    for denomination in denominations:
        setattr(purse, denomination, getattr(purse, denomination) - getattr(coins, denomination))
    _keep_unseen_change_out_of_award(session, member, -coins.value_cp)
    return [], [ItemsRemovedEvent(character_id=_member_id(member), coins_gp_value=coins.value_gp, coins=coins)]


def _keep_unseen_change_out_of_award(session: GameSession, member: Character, change_cp: int) -> None:
    """Move the treasure baseline by a referee's grant to or removal from a pack the players don't see.

    A grant or a removal of coins or a valuable that the session hides from the players, because it's in the pack
    of a companion the referee controls, is neither treasure the party found nor treasure it lost. The return award
    measures the party's total against `treasure_snapshot_cp`, so moving the baseline by `change_cp` keeps the
    change out of the award, and the `AdventureXpAwardEvent` and the share the players see add up from what they
    saw. The baseline moves only during a delve, and only for such a companion: a grant to any other member is
    treasure, as before. Goods the party hands the companion, or a haul it names them for, change no total and
    don't come here.

    The companion's own entry in `treasure_baselines_cp` moves by the same amount, to 0 at the least, so a grant
    counts as coin they brought when they leave with it, and a removal is no longer theirs to take off the
    snapshot.
    """
    if session.treasure_snapshot_cp is not None and member.id in _referee_companion_ids(session):
        session.treasure_snapshot_cp += change_cp
        _set_treasure_baseline(session, member.id, _treasure_baseline_cp(session, member.id) + change_cp)


def _handle_set_carrying_treasure(
    session: GameSession, command: SetCarryingTreasure
) -> tuple[list[Rejection], list[Event]]:
    try:
        member = session.member(command.character_id)
    except ValueError:
        return [Rejection(code="session.command.unknown_member", params={"character": command.character_id})], []
    if member.carrying_treasure is command.carrying:
        return [], []
    member.carrying_treasure = command.carrying
    return [], [CarryingTreasureSetEvent(character_id=_member_id(member), carrying=command.carrying)]


def _refuse_before_resume(session: GameSession) -> None:
    """Raise `ValueError` in `returning` mode, in which the clock stands still.

    `ResumeAdventure` reports the marks up to the clock, so an advance before it would report some of them twice.
    """
    if session.mode is SessionMode.RETURNING:
        raise ValueError("the party hasn't resumed the adventure: execute ResumeAdventure before time passes")


def _with_expiry_notices(
    session: GameSession, events: Iterable[Event], running: Iterable[ActiveEffect], member_ids: Collection[str | None]
) -> list[Event]:
    """Add a notice after each expired light or lasting modifier, using the effects from before the advance.

    The ledger's events are private. On a return, the caller also makes the notices private.
    """
    by_id = {effect.effect_id: effect for effect in running}
    told: list[Event] = []
    for event in events:
        told.append(event)
        effect = by_id.get(event.effect_id) if isinstance(event, EffectExpiredEvent) else None
        if effect is None:
            continue
        if effect.definition.kind in LIGHT_EFFECT_KINDS:
            told.append(
                LightEvent(
                    code="exploration.light.expired",
                    character_id=effect.target_ref if effect.target_ref in member_ids else None,
                    source=str(effect.definition.params.get("source", effect.definition.kind)),
                )
            )
        elif _lasting_modifiers._is_lasting_modifier(effect):
            told.append(_lasting_modifiers._modifier_event(session, effect, "expired"))
    return told


def _causes_of_death(events: Iterable[Event], member_ids: Collection[str | None]) -> dict[str, str]:
    """Return the cause of each member's death in these events, keyed by member id. See `GameSession._record_deaths`."""
    causes: dict[str, str] = {}
    newly_dead: set[str] = set()
    deaths: dict[str, str] = {}
    for event in events:
        if isinstance(event, SavingThrowRolledEvent) and event.code == "combat.save.failed":
            # A failed save can kill without damage, so damage taken before it isn't the cause.
            causes[event.target_id] = "unknown"
        elif isinstance(event, DamageDealtEvent):
            causes[event.target_id] = "damage"
        elif isinstance(event, ConditionGainedEvent) and event.condition == Condition.DEAD.value:
            newly_dead.add(event.target_id)
        elif isinstance(event, DeathEvent) and event.target_id in member_ids and event.target_id in newly_dead:
            newly_dead.discard(event.target_id)
            deaths[event.target_id] = "poison" if event.poison else causes.get(event.target_id, "unknown")
    return deaths


def _check_party(party: Party) -> None:
    """Check a party before building a game or restoring one from a document."""
    # First among the checks of the party, because the others and everything after them look members up by id.
    _refuse_oversized_party(party)
    problems = [
        f"party member {index} ({member.name!r}) has no id"
        for index, member in enumerate(party.members)
        if not member.id
    ]
    ids = [member.id for member in party.members if member.id]
    problems.extend(
        f"party member id {member_id!r} is given to more than one member"
        for member_id in sorted(member_id for member_id, count in Counter(ids).items() if count > 1)
    )

    if problems:
        raise ContentValidationError("party members need session ids:\n" + "\n".join(problems))
    # The view answers for each number of columns up to the one in force, and play never sets more than the members.
    if party.columns is not None and party.columns > MAX_PARTY_MEMBERS:
        raise ContentValidationError(f"party columns is {party.columns}, and it can be at most {MAX_PARTY_MEMBERS}")
    if lines := _template_lines(party=party):
        raise ContentValidationError("the party carries an item over a limit:\n" + "\n".join(lines))


def _refuse_oversized_party(party: Party) -> None:
    """Raise `ContentValidationError` for a party over `MAX_PARTY_MEMBERS`, or with a member id that's too long.

    The constructor calls it, so it covers a new session and a loaded save. It goes through the members once.
    """
    if len(party.members) > MAX_PARTY_MEMBERS:
        raise ContentValidationError(
            f"the party has {len(party.members)} members, and a party has at most {MAX_PARTY_MEMBERS}"
        )
    problems = [
        f"party member {index}'s id is {len(member.id)} characters long, and an id has at most"
        f" {MAX_ID_LENGTH}: it starts with {member.id[:40]!r}"
        for index, member in enumerate(party.members)
        if member.id is not None and len(member.id) > MAX_ID_LENGTH
    ]
    if problems:
        raise ContentValidationError("the party has member ids that are too long:\n" + "\n".join(problems))


def _join_party(session: GameSession, member: Character) -> Character:
    """Put a character with no id at the back of the marching order, give them the next member id, and return them.

    The caller has checked that the character can join: room in the party (`_party_full`), no id, no effects, and no
    instance ids the session didn't assign. The character joins as a player character, and a caller that adds a
    retainer or a companion writes the record afterwards. The party takes the object it's given, so pass a copy of a
    character that something else still refers to.
    """
    _take_catalog_item_names(session._all_equipment, member)
    taken = {existing.id for existing in session.party_state._characters()}
    member.id = session.allocator.allocate("character")
    while member.id in taken:
        member.id = session.allocator.allocate("character")
    session.party.members.append(member)
    if session.dungeon_state.location.kind != "town":
        _expeditions._join_expedition(session)
    _count_as_brought(session, member)
    return member


def _count_as_brought(session: GameSession, member: Character, baseline_cp: int | None = None) -> None:
    """Count the treasure of a member who joins an open trip as brought, because the party didn't find it.

    It goes into the snapshot, and into the member's baseline, which is the most of it they can take off when they
    leave. `baseline_cp` is for a member who left on this trip and comes back: the baseline they had. The snapshot gets
    back what their leaving took off it, and what they found on the trip still counts as found.
    """
    if session.treasure_snapshot_cp is None:
        return
    carried_cp = _member_valuation_cp(member)
    if baseline_cp is None:
        baseline_cp = carried_cp
    session.treasure_snapshot_cp += min(carried_cp, baseline_cp)
    _set_treasure_baseline(session, _member_id(member), baseline_cp)


def _handle_add_member(session: GameSession, command: AddMember) -> tuple[list[Rejection], list[Event]]:
    character = command.character
    if character.id is not None:
        return [Rejection(code="party.add.id_assigned", params={"character": character.id})], []
    if character.conditions or character.stat_modifiers:
        return [Rejection(code="party.add.under_effects", params={"name": character.name})], []
    inventory = character.inventory
    carried = [
        *(instance.instance_id for instance in inventory.all_instances() if isinstance(instance, MagicItemInstance)),
        *(valuable.instance_id for valuable in inventory.valuables),
    ]
    if carried:
        return [Rejection(code="party.add.carries_instances", params={"name": character.name, "item": carried[0]})], []
    for instance in inventory.all_instances():
        if isinstance(instance, ItemInstance) and _template_lines(item=instance.template):
            # A save with such a template doesn't load.
            return [
                Rejection(
                    code="party.add.item_over_limit",
                    params={"name": character.name, "item": instance.template.id[:200]},
                )
            ], []
    full = _party_members._party_full(session)
    if full is not None:
        return [full], []
    # The command keeps the character as it arrived, so the log replays the same addition.
    member = _join_party(session, character.model_copy(deep=True))
    member_id = _member_id(member)
    return [], [
        MemberAddedEvent(
            character_id=member_id,
            name=member.name,
            class_id=member.class_id,
            level=member.level,
            kind=MemberKind.PLAYER_CHARACTER,
            controller_id=member_id,
        )
    ]


def _handle_remove_member(session: GameSession, command: RemoveMember) -> tuple[list[Rejection], list[Event]]:
    try:
        member = session.member(command.character_id)
    except ValueError:
        return [Rejection(code="session.command.unknown_member", params={"character": command.character_id})], []
    member_id = _member_id(member)
    # A retainer works for one employer, so the retainers of a member who leaves go too, in marching order.
    retainers = session.party.retainers_of(member_id)
    leaving = [member, *retainers]
    recipient: Character | None = None
    if command.give_to is not None:
        try:
            recipient = session.member(command.give_to)
        except ValueError:
            return [Rejection(code="session.command.unknown_member", params={"character": command.give_to})], []
        if recipient is member:
            return [Rejection(code="party.remove.same_member", params={"character": command.give_to})], []
        if any(recipient is retainer for retainer in retainers):
            return [
                Rejection(
                    code="party.remove.recipient_leaves",
                    params={"character": command.give_to, "employer": command.character_id},
                )
            ], []
        if incapacitated(recipient):
            return [Rejection(code="session.command.member_incapacitated", params={"character": command.give_to})], []
    staying = [other for other in session.party.members if not any(other is gone for gone in leaving)]
    if not any(_stands(other) for other in staying):
        return [Rejection(code="party.remove.last_standing", params={"character": command.character_id})], []
    if recipient is None:
        needed = _still_needed_ids(session)
        for carrier in leaving:
            item_id = _quest_item_carried(session, carrier, needed)
            if item_id is not None:
                return [
                    Rejection(
                        code="party.remove.carries_quest_item",
                        params={"character": _member_id(carrier), "item": item_id},
                    )
                ], []
    # A companion's controller is a player character in the party, so the leaving member's companions pass on to
    # another, or to the referee, and the records of everyone who leaves go before the members do, so the party stays
    # valid.
    passed_on = _control._pass_on_companions(session, member_id)
    for gone in leaving:
        _control._drop_record(session.party, _member_id(gone))
    events: list[Event] = []
    for gone in leaving:
        events.extend(_remove_one_member(session, gone, recipient, removed_with=None if gone is member else member_id))
    events.extend(passed_on)
    return [], events


def _quest_item_carried(session: GameSession, member: Character, needed: set[str]) -> str | None:
    """Return the id of the first thing `member` carries that an adventure depends on, or `None` for nothing.

    `needed` is what `_still_needed_ids` returns. Items come before valuables,
    each in inventory order.
    """
    for instance in member.inventory.all_instances():
        if instance.quantity < 1:
            continue
        item_id = instance.template_id if isinstance(instance, MagicItemInstance) else instance.template.id
        # An authored valuable id names the valuable alone, so an item with that id protects nothing.
        if item_id in needed and item_id not in session.valuable_ids:
            return item_id
    for valuable in member.inventory.valuables:
        if valuable.authored_id and valuable.authored_id in needed:
            return valuable.authored_id
    return None


def _treasure_baseline_cp(session: GameSession, member_id: str) -> int:
    """What a member brought on the delve under way, in copper pieces: their `treasure_baselines_cp` entry, or 0."""
    return session.treasure_baselines_cp.get(member_id, 0)


def _set_treasure_baseline(session: GameSession, member_id: str, value_cp: int) -> None:
    """Set a member's entry in `treasure_baselines_cp`, to 0 at the least, while a delve is under way.

    The entry is the one source of what a member brought. A retainer's
    [`RetainerRecord.treasure_baseline_cp`][osrlib.crawl.party.RetainerRecord.treasure_baseline_cp] contains a copy
    of it for the referee. This function rewrites a retainer's record when the entry changes, and
    `_peril._sync_treasure_baselines` brings every record into line at the end of each command. With no delve under
    way, nothing changes.
    """
    if session.treasure_snapshot_cp is None:
        return
    value_cp = max(0, value_cp)
    session.treasure_baselines_cp[member_id] = value_cp
    record = session.party.retainer_record(member_id) if session.party.retainers else None
    if record is not None and record.treasure_baseline_cp != value_cp:
        _put_retainer(session.party, record.model_copy(update={"treasure_baseline_cp": value_cp}))


def _move_treasure_baseline(
    session: GameSession, giver_id: str, recipient_id: str, value_cp: int, *, kept_cp: int | None = None
) -> None:
    """Move what a member brought along with the coins and valuables they hand to another member.

    A member's brought value goes first, as it does when they leave or pay a wage: of the `value_cp` handed over,
    the part up to the giver's entry in `treasure_baselines_cp` moves to the recipient's entry, and the rest is
    treasure the giver found. `_items._apply_give` calls this for every `GiveItems`, `TakeItems`, battle
    `give_item`, and good-order hand-over, and `_hand_over_everything` for a `RemoveMember` with `give_to`. The
    entries keep their total, so the snapshot still holds them all. With no delve under way nothing changes.

    `kept_cp` is for a member who leaves with the rest of their goods after handing over only what the adventure
    depends on, `_hand_over_needed`'s hand-over: what they still carry, valued as the award values treasure. Their
    entry then counts against what they keep first, and only the part of it that what they keep can't cover moves,
    so the coin they brought still comes off the snapshot when they leave with it.
    """
    if session.treasure_snapshot_cp is None or value_cp <= 0:
        return
    movable_cp = _treasure_baseline_cp(session, giver_id)
    if kept_cp is not None:
        movable_cp = max(0, movable_cp - kept_cp)
    moved_cp = min(value_cp, movable_cp)
    if moved_cp <= 0:
        return
    _set_treasure_baseline(session, giver_id, _treasure_baseline_cp(session, giver_id) - moved_cp)
    _set_treasure_baseline(session, recipient_id, _treasure_baseline_cp(session, recipient_id) + moved_cp)


def _end_expedition(session: GameSession) -> None:
    """Close the trip and clear the treasure baselines on retainer records."""
    session.party_state.expedition = None
    _peril._sync_treasure_baselines(session)


def _record_defeat(session: GameSession, record: DefeatedMonsterRecord) -> None:
    """Add a defeated creature to the trip under way.

    If a caller closed the trip early with `GameSession.award_adventure_xp`, start another at the current value.
    """
    if session.party_state.expedition is None:
        session.snapshot_treasure()
    session.defeated_monsters.append(record)


def _take_defeats(session: GameSession) -> list[DefeatedMonsterRecord]:
    """Remove and return all pending defeats for an immediate XP award."""
    trip = session.party_state.expedition
    if trip is None:
        return []
    defeated, trip.defeated_monsters = trip.defeated_monsters, []
    return defeated


_KEEPS_OWN_GEAR = frozenset({MemberLeaveReason.QUIT, MemberLeaveReason.DISMISSED, MemberLeaveReason.LEFT})
"""The reasons for leaving after which a member keeps their mundane gear and hands over the rest."""

_STAYS_IN_TOWN = frozenset({MemberLeaveReason.LEFT_BEHIND, MemberLeaveReason.RETIRED})
"""The reasons for leaving after which a member can come back, unless the party has fallen."""


def _remove_one_member(
    session: GameSession,
    member: Character,
    recipient: Character | None,
    *,
    removed_with: str | None,
    reason: MemberLeaveReason = MemberLeaveReason.REMOVED,
) -> list[Event]:
    """Take one member out of the party, hand over or drop what they carry, and return the events.

    Every departure goes through this function, whatever caused it, and `reason` says which cause it was. The
    caller has validated the removal, and when an employer leaves with their retainers, it has deleted the records of
    them all. `removed_with` is the employer whose removal takes this retainer out, or `None` for the member the
    command names.

    A member who leaves for one of the reasons in `_STAYS_IN_TOWN` is kept in `PartyState.away`. While the party is
    fallen, nobody is, because someone who left a fallen party could otherwise carry on without a rescue. Everyone
    else is gone for good.

    With a `recipient`, what the member hands over depends on `reason`. A member who leaves in good order, one of
    `_KEEPS_OWN_GEAR`, keeps their mundane gear, and their coins, valuables, magic items, and any item the adventure
    depends on pass to `recipient`, through `_hand_over_treasure`: a retainer who quits or is dismissed, the reasons
    `quit` and `dismissed`, and a companion who leaves, the reason `left`. For any other reason, the recipient takes
    everything. With no recipient, what the member carries leaves the game with them, and two rules depend on
    `reason`:

    - A `RemoveMember`, the reason `removed`, was refused if the member carried something the adventure depends
      on. For any other reason nothing refused the departure, so `_hand_over_needed` gives those things to a
      member who still stands before the member goes. That's how a deserter, the reason `deserted`, leaves, and
      how `LeaveBehind`, the reasons `left_behind` and `retired`, takes a member out.

    Whatever the reason, and with a recipient or without, the treasure snapshot then drops by the smaller of what
    the member still carries and their entry in `treasure_baselines_cp`, which is deleted. The coin a member
    brought changes no award, and treasure found during the delve that leaves with them earns nothing. A hand-over
    to another member moves no value out of the party: it moves the member's brought value to the recipient first,
    through `_move_treasure_baseline`, and what was handed over no longer counts as carried.
    """
    events: list[Event] = []
    if recipient is not None and reason in _KEEPS_OWN_GEAR:
        events.extend(_hand_over_treasure(session, member, recipient))
    elif recipient is not None:
        events.extend(_hand_over_everything(session, member, recipient))
        from osrlib.crawl._magic_items import _carry_sword_flames

        # A burning sword's light goes to the recipient with the sword, before the member's effects leave.
        events.extend(_carry_sword_flames(session))
    elif reason is not MemberLeaveReason.REMOVED:
        events.extend(_hand_over_needed(session, member))
    given_to = None if recipient is None else _member_id(recipient)
    return [*events, *_depart(session, member, reason=reason, given_to=given_to, removed_with=removed_with)]


def _depart(
    session: GameSession,
    member: Character,
    *,
    reason: MemberLeaveReason,
    given_to: str | None = None,
    removed_with: str | None = None,
) -> list[Event]:
    """Take out a member who has handed over whatever they had to, and return the events of the departure itself.

    `_remove_one_member` ends with it. `CarryOn` calls it for each member of the fallen party, because it has its own
    rule for what they leave behind. `given_to` and `removed_with` are the event's.
    """
    member_id = _member_id(member)
    events: list[Event] = []
    # Whatever the member still carries leaves with them, and so does every effect on them. An
    # effect the member cast on another member targets that other member, so it stays. Each light still burning on
    # the member when the effects go is one the party loses, so each gets an event after the removal's.
    departing_lights = [
        str(effect.definition.params.get("source", effect.definition.kind))
        for effect in session.ledger.effects
        if effect.target_ref == member_id and effect.definition.kind in LIGHT_EFFECT_KINDS
    ]
    state = session.party_state
    record = state._take_member(member_id, town=session._town_key)
    record.refused_by = _forget_refusals(session, member_id)
    waits_in_town = reason in _STAYS_IN_TOWN and not state.fallen
    if waits_in_town:
        state.away = [*state.away, record]
    _retire_member_id(session, member_id)
    events.append(
        MemberRemovedEvent(
            character_id=member_id,
            name=member.name,
            given_to=given_to,
            removed_with=removed_with,
            reason=reason,
            waits_in_town=waits_in_town,
        )
    )
    events.extend(
        LightEvent(code="exploration.light.left_party", character_id=member_id, source=source)
        for source in departing_lights
    )
    return events


def _hand_over_needed(session: GameSession, member: Character) -> list[Event]:
    """Give a member who still stands each thing `member` carries that an adventure depends on.

    `_remove_one_member` calls this for every departure that a command didn't validate: a deserter's, and any
    other with a reason other than `removed`. The things are the ones `RemoveMember` refuses to let leave the game:
    `_still_needed_ids` lists them, and they're matched as `_quest_item_carried` matches them. The first other
    member in marching order who can act takes them, or the first who is neither dead nor turned to stone when
    nobody can act. A companion the referee controls takes them only when nobody else stands, because the players
    don't see that pack, and the item would vanish from their sight. With nobody standing, nothing is handed over.

    The hand-over is a `GiveItems` of them all, so a worn magic item's effects end with events and a burning
    lantern arrives burning. A cursed item moves too, with its curse hidden again, because the curse held only its
    wearer, who is leaving.
    """
    staying = [other for other in session.party.members if other is not member and _stands(other)]
    if not staying:
        return []
    hidden = _referee_companion_ids(session)
    staying = [other for other in staying if other.id not in hidden] or staying
    recipient = next((other for other in staying if not incapacitated(other)), staying[0])
    return _pass_on_needed(session, member, recipient, _still_needed_ids(session))


def _take_out_needed(session: GameSession, member: Character, needed: set[str]) -> tuple[str, ...]:
    """Return the ids of what `member` carries of the `needed` things, ready for a hand-over or a drop.

    An id is there once for each item of a stack. The curse of a cursed item is hidden again, because it held only the
    member who leaves.
    """
    item_ids: list[str] = []
    for instance in member.inventory.all_instances():
        if instance.quantity < 1:
            continue
        if isinstance(instance, MagicItemInstance):
            if instance.template_id in needed and instance.template_id not in session.valuable_ids:
                instance.cursed_revealed = False
                item_ids.append(instance.instance_id)
        elif instance.template.id in needed and instance.template.id not in session.valuable_ids:
            item_ids.extend([instance.template.id] * instance.quantity)
    item_ids.extend(
        valuable.instance_id
        for valuable in member.inventory.valuables
        if valuable.authored_id and valuable.authored_id in needed
    )
    return tuple(item_ids)


def _pass_on_needed(session: GameSession, member: Character, recipient: Character, needed: set[str]) -> list[Event]:
    """Hand what `member` carries of the `needed` things to `recipient`, as a member who leaves does."""
    from osrlib.crawl import _items
    from osrlib.crawl._magic_items import _carry_sword_flames

    item_ids = _take_out_needed(session, member, needed)
    if not item_ids:
        return []
    # The member leaves with everything else, so what they keep counts as what they brought before the hand-over.
    reported = _items._apply_give(session, member, recipient, item_ids, Coins(), keeps_rest=True)
    # A burning sword's light goes to the recipient with the sword, before the leaving member's effects go.
    reported.extend(_carry_sword_flames(session))
    return reported


def _is_built_in_gear(item_id: str) -> bool:
    """Whether an id is an item in the built-in equipment catalog, which the party can buy in town."""
    try:
        load_equipment().get(item_id)
    except ValueError:
        return False
    return True


def _quest_item_ids(session: GameSession) -> set[str]:
    """Return the catalog id of every item, and the authored id of every valuable, the adventure still depends on.

    Count door keys and items required by gates, features, and their uses in town or in a dungeon.
    On a map, check each site's `shown_when` and the placement's `guided_when` too. Only positive
    `HasItemCondition` checks require the party to keep an item.

    For triggers and quests, also count items named by `ItemAcquiredPattern` and `TreasureSoldPattern`.
    Skip triggers that can't fire again, completed or failed quests, and activation clauses of active quests.
    Skip completed objectives and the reveal clauses of visible objectives. An item needed only to fail a quest
    can safely leave the party.

    If the home town has an outfitter, the party can replace ordinary gear such as torches. Ignore built-in
    equipment in a feature's price in that case. Otherwise those items count too.
    """
    adventure = session.adventure
    has_shop = TownServiceKind.OUTFITTER in session._towns[session._home_id].service_kinds
    clauses: list[tuple[TriggerPattern, tuple[ConditionSpec, ...]]] = []
    conditions: list[ConditionSpec] = []
    keys: list[str] = []
    features = list(adventure.town.features)
    gates: list[GateSpec | None] = []
    for dungeon in adventure.dungeons:
        for level in dungeon.levels:
            gates.extend(edge.door.requires for edge in level.edges.values() if edge.door is not None)
            gates.extend(transition.requires for transition in level.transitions)
            features.extend((*level.features, *(feature for area in level.areas for feature in area.features)))
            keys.extend(
                edge.door.key_item_id
                for edge in level.edges.values()
                if edge.door is not None and edge.door.key_item_id is not None
            )
    for feature in features:
        conditions.extend(feature.shown_when)
        for use in feature.all_uses:
            gates.append(use.requires)
            conditions.extend(use.shown_when)
            if use.price is not None:
                keys.extend(
                    item.item_id for item in use.price.items if not (has_shop and _is_built_in_gear(item.item_id))
                )
    conditions.extend(condition for gate in gates if gate is not None for condition in gate.all_conditions)
    if adventure.placement is not None:
        conditions.extend(adventure.placement.guided_when)
        sites = adventure.placement.dungeons.values()
        conditions.extend(site.shown_when for site in sites if site.shown_when is not None)
    for trigger in adventure.triggers:
        if trigger.repeatable or trigger.id not in session.fired_triggers:
            clauses.append((trigger.when, trigger.conditions))
    for quest in adventure.quests:
        state = session.quests.get(quest.id)
        # A save can lack a quest's state. The interpreter skips such a quest, so nothing can complete it.
        if state is None or state.status in ("completed", "failed"):
            continue
        # What starts a quest can't matter once it's active, and neither can the clauses of an objective that's done
        # or what reveals one that's already revealed.
        if state.status == "inactive" and quest.activation is not None:
            clauses.append((quest.activation.pattern, quest.activation.conditions))
        for objective in quest.objectives:
            progress = state.objectives.get(objective.id)
            if progress is not None and progress.complete:
                continue
            clauses.append((objective.when.pattern, objective.when.conditions))
            if objective.reveal_when is not None and not (progress is not None and progress.revealed):
                clauses.append((objective.reveal_when.pattern, objective.reveal_when.conditions))
    item_ids: set[str] = set(keys)
    for pattern, clause_conditions in clauses:
        if isinstance(pattern, ItemAcquiredPattern | TreasureSoldPattern):
            item_ids.add(pattern.item_id)
        conditions.extend(clause_conditions)
    # A negated condition wants the party not to carry the item, so the adventure doesn't depend on keeping it.
    item_ids.update(
        condition.item_id
        for condition, negated in _leaf_conditions(conditions)
        if isinstance(condition, HasItemCondition) and not negated
    )
    return item_ids


def _still_needed_ids(session: GameSession) -> set[str]:
    """Return what the party can't lose with a member: what this adventure depends on, and each unfinished one's."""
    return _quest_item_ids(session).union(*session.party_state.needed.values())


def _heard_sale_ids(session: GameSession, sales: Sequence[_Sale]) -> set[str]:
    """Return the authored id of each valuable whose sale, among `sales`, a trigger or a quest clause would hear.

    A trigger can act while it's repeatable or hasn't fired. An inactive quest reads only its activation clause. An
    active one reads its failure clause, each objective that isn't complete, and the reveal of each hidden one. The
    conditions beside the pattern have to hold once all of `sales` is done, as `_holds_after_sale` reads them. A
    trigger's `chance_in_six` isn't read, because the roll comes after the sale.
    """
    adventure = session.adventure
    clauses: list[tuple[TriggerPattern, tuple[ConditionSpec, ...]]] = [
        (trigger.when, trigger.conditions)
        for trigger in adventure.triggers
        if trigger.repeatable or trigger.id not in session.fired_triggers
    ]
    for quest in adventure.quests:
        state = session.quests.get(quest.id)
        if state is None:
            continue
        if state.status == "inactive" and quest.activation is not None:
            clauses.append((quest.activation.pattern, quest.activation.conditions))
        if state.status != "active":
            continue
        if quest.failure is not None:
            clauses.append((quest.failure.pattern, quest.failure.conditions))
        for objective in quest.objectives:
            progress = state.objectives.get(objective.id)
            if progress is None or progress.complete:
                continue
            clauses.append((objective.when.pattern, objective.when.conditions))
            if objective.hidden and not progress.revealed and objective.reveal_when is not None:
                clauses.append((objective.reveal_when.pattern, objective.reveal_when.conditions))
    sold = {valuable.authored_id for _, valuable in sales if valuable.authored_id}
    return {
        pattern.item_id
        for pattern, conditions in clauses
        if isinstance(pattern, TreasureSoldPattern)
        and pattern.item_id in sold
        and all(_holds_after_sale(session, condition, sales) for condition in conditions)
    }


def _hand_over_everything(session: GameSession, giver: Character, recipient: Character) -> list[Event]:
    """Move everything a leaving member carries to `recipient`, as a `GiveItems` of all of it would.

    An equipped magic item releases its effects first, with events, and every item arrives
    unequipped in the recipient's pack. Mundane gear joins the recipient's stacks. A burning
    lantern's light, and each torch burning in the member's hand, go to the recipient with the time
    they have left, and the event lists them in `lit_item_ids`. A revealed
    curse held only its wearer, so a cursed item arrives no longer stuck, as *remove curse* would
    leave it. Returns the releases and one `ItemsGivenEvent`, or no events when the member
    carried nothing.
    """
    from osrlib.crawl import _magic_items

    inventory = giver.inventory
    # Everything of value changes hands, so everything the member brought goes with it.
    _move_treasure_baseline(session, _member_id(giver), _member_id(recipient), _member_valuation_cp(giver))
    events: list[Event] = []
    item_ids: list[str] = []
    for instance in inventory.all_instances():
        if isinstance(instance, MagicItemInstance):
            events.extend(_magic_items._release_instance_effects(session, instance))
            instance.cursed_revealed = False
            recipient.inventory.items.append(instance)
            item_ids.append(instance.instance_id)
        else:
            _party_members._grant_mundane(recipient, instance.template, instance.quantity)
            item_ids.extend([instance.template.id] * instance.quantity)
    for valuable in inventory.valuables:
        recipient.inventory.valuables.append(valuable)
        item_ids.append(valuable.instance_id)
    purse = inventory.purse
    moved = Coins(pp=purse.pp, gp=purse.gp, ep=purse.ep, sp=purse.sp, cp=purse.cp)
    recipient_purse = recipient.inventory.purse
    for denomination in ("pp", "gp", "ep", "sp", "cp"):
        setattr(recipient_purse, denomination, getattr(recipient_purse, denomination) + getattr(purse, denomination))
    from osrlib.crawl._light import _burning_torches, _carry_lantern_lights, _lanterns_carried

    lanterns = _lanterns_carried(giver)
    giver.inventory = Inventory()
    lit = ["lantern"] * _carry_lantern_lights(session, giver, recipient, lanterns, burning_first=True)
    # A burning torch is in the hand, so it goes with the rest, keeping its time and whether it was lit in hand.
    torches = _burning_torches(session, _member_id(giver))
    for effect in torches:
        effect.target_ref = _member_id(recipient)
    item_ids.extend(["torch"] * len(torches))
    lit.extend(["torch"] * len(torches))
    named_torch = [load_equipment().get("torch")] if torches else []
    if item_ids or moved.total_coins:
        events.append(
            ItemsGivenEvent(
                character_id=_member_id(giver),
                recipient_id=_member_id(recipient),
                lit_item_ids=tuple(lit),
                item_ids=tuple(item_ids),
                coins_gp_value=moved.value_gp,
                coins=moved,
                **_goods_name_fields([*inventory.all_instances(), *inventory.valuables, *named_torch]),
            )
        )
    return events


def _hand_over_treasure(session: GameSession, giver: Character, recipient: Character) -> list[Event]:
    """Move a leaving member's coins, valuables, and magic items to `recipient`, and keep the rest with them.

    `_remove_one_member` calls it for a member who leaves in good order, one of `_KEEPS_OWN_GEAR`: a retainer who
    quits or is dismissed, and a companion who leaves. An item the adventure depends on passes too, mundane or not,
    so the party can't lose it with the member. The goods change hands as a `GiveItems` of them would move them: an
    equipped magic item releases its effects first, and everything arrives unequipped in the recipient's pack. A
    revealed curse held only its wearer, so a cursed item arrives no longer stuck, as with `_hand_over_everything`.
    The giver keeps every other mundane item, burning torches and lanterns included. Returns the releases and one
    `ItemsGivenEvent`, or no events when there was nothing to hand over.
    """
    from osrlib.crawl import _items
    from osrlib.crawl._magic_items import _carry_sword_flames

    inventory = giver.inventory
    needed = _still_needed_ids(session)
    item_ids: list[str] = []
    for instance in inventory.all_instances():
        if instance.quantity < 1:
            continue
        if isinstance(instance, MagicItemInstance):
            instance.cursed_revealed = False
            item_ids.append(instance.instance_id)
        elif instance.template.id in needed and instance.template.id not in session.valuable_ids:
            item_ids.extend([instance.template.id] * instance.quantity)
    item_ids.extend(valuable.instance_id for valuable in inventory.valuables)
    purse = inventory.purse
    coins = Coins(pp=purse.pp, gp=purse.gp, ep=purse.ep, sp=purse.sp, cp=purse.cp)
    if not item_ids and not coins.total_coins:
        return []
    reported = _items._apply_give(session, giver, recipient, tuple(item_ids), coins)
    # A burning sword's light goes to the recipient with the sword, before the leaving member's effects go.
    reported.extend(_carry_sword_flames(session))
    return reported


def _retire_member_id(session: GameSession, member_id: str) -> None:
    """Make sure the allocator never hands out a removed member's id.

    The allocator counts up and never goes back, so moving its `character` count up to the
    removed id's number retires that id and every one below it. That holds for an id the
    allocator never issued, like one a member brought from an earlier session. The count lives
    in the allocator, which a save contains, and a replay executes the removal again. An id
    that isn't in the allocator's `character-NNNN` form is one the allocator can't produce, so
    it needs nothing.
    """
    session.allocator._count_past("character", member_id)


def _handle_award_xp(session: GameSession, command: AwardXP) -> tuple[list[Rejection], list[Event]]:
    try:
        member = session.member(command.character_id)
    except ValueError:
        return [Rejection(code="session.command.unknown_member", params={"character": command.character_id})], []
    return [], _control._award_member_xp(session, member, command.amount)


def _write_flag(session: GameSession, key: str, value: str | int | bool) -> FlagSetEvent:
    """Update paired flags at the same round and emit one event under the adventure's local key."""
    session.flags[key] = value
    session.flag_rounds[key] = session.clock.rounds
    placement = session.adventure.placement
    if placement is not None and key in placement.flags:
        region = session.setting_state.regions[_journey._journey(session).setting]
        shared = placement.flags[key]
        region.flags[shared] = value
        region.flag_rounds[shared] = session.clock.rounds
    return FlagSetEvent(key=key, value=value)


def _handle_set_flag(session: GameSession, command: SetFlag) -> tuple[list[Rejection], list[Event]]:
    return [], [_write_flag(session, command.key, command.value)]


def _handle_increment_flag(session: GameSession, command: IncrementFlag) -> tuple[list[Rejection], list[Event]]:
    stored = session.flags.get(command.key, 0)
    if isinstance(stored, bool) or not isinstance(stored, int):
        return [Rejection(code="session.command.flag_not_a_count", params={"key": command.key})], []
    if stored + command.by > _FLAG_COUNT_LIMIT:
        return [
            Rejection(code="session.command.flag_count_limit", params={"key": command.key, "limit": _FLAG_COUNT_LIMIT})
        ], []
    return [], [_write_flag(session, command.key, stored + command.by)]


def _handle_roll_flag(session: GameSession, command: RollFlag) -> tuple[list[Rejection], list[Event]]:
    from osrlib.core.dice import roll

    # The command's validator already parsed the expression, so nothing can refuse the roll. The total goes in as
    # rolled, with no floor of 1, because an author tests the exact number the dice show.
    result = roll(command.expression, session.streams.get(ADJUDICATION_STREAM))
    return [], [
        DiceRolledEvent(expression=command.expression, total=result.total, rolls=result.rolls),
        _write_flag(session, command.key, result.total),
    ]


def _handle_conclude_rest(session: GameSession, command: ConcludeRest) -> tuple[list[Rejection], list[Event]]:
    return [], [
        RestEndedEvent(
            reason=command.reason,
            days=command.days,
            days_asked=command.days_asked,
            rounds_total=command.rounds_total,
        )
    ]


def _handle_mark_trigger_fired(session: GameSession, command: MarkTriggerFired) -> tuple[list[Rejection], list[Event]]:
    # The fired marks record whether a trigger has fired, so a repeat mark adds
    # nothing. The event is emitted every time, because a repeatable trigger's every
    # firing is marked and the log is the record of each one.
    if command.trigger_id not in session.fired_triggers:
        session.fired_triggers.append(command.trigger_id)
    return [], [
        TriggerFiredEvent(
            trigger_id=command.trigger_id, narrative=command.narrative, speaker=command.speaker, name=command.name
        )
    ]


def _handle_add_journal_entry(session: GameSession, command: AddJournalEntry) -> tuple[list[Rejection], list[Event]]:
    entry = JournalEntry(text=command.text, rounds=session.clock.rounds, speaker=command.speaker)
    session.journal.append(entry)
    return [], [JournalEntryAddedEvent(text=entry.text, rounds=entry.rounds, speaker=entry.speaker)]


def _handle_record_note(session: GameSession, command: RecordNote) -> tuple[list[Rejection], list[Event]]:
    return [], [NoteRecordedEvent(text=command.text)]


# ---------------------------------------------------------------------- quest handlers
#
# Pure bookkeeping, all five: no draw, no clock, no interaction with the wipe check.
# Ids resolve against the adventure's quest specs and the state block seeded from
# them, and every guard is a rejection, so the accepted log contains only commands
# that were valid for the state they found, and a replay never gets a refusal.


def _quest_pair(session: GameSession, quest_id: str) -> tuple[QuestSpec, QuestState] | None:
    """Return the quest's authored spec and its live state, or `None` when no quest has that id."""
    try:
        spec = session.adventure.quest(quest_id)
    except ValueError:
        return None
    state = session.quests.get(quest_id)
    return None if state is None else (spec, state)


def _objective_pair(
    spec: QuestSpec, state: QuestState, objective_id: str
) -> tuple[ObjectiveSpec, ObjectiveState] | None:
    """Return the objective's authored spec and its live state, or `None` when the quest has none."""
    objective = next((entry for entry in spec.objectives if entry.id == objective_id), None)
    objective_state = state.objectives.get(objective_id)
    return None if objective is None or objective_state is None else (objective, objective_state)


def _unknown_quest(quest_id: str) -> tuple[list[Rejection], list[Event]]:
    """Return the rejection for a quest id the adventure doesn't have."""
    return [Rejection(code="session.command.unknown_quest", params={"quest": quest_id})], []


def _unknown_objective(quest_id: str, objective_id: str) -> tuple[list[Rejection], list[Event]]:
    """Return the rejection for an objective id the quest doesn't have, when the quest exists."""
    return [
        Rejection(code="session.command.unknown_objective", params={"quest": quest_id, "objective": objective_id})
    ], []


def _quest_state_refused(params: dict[str, int | str | tuple[int | str, ...]]) -> tuple[list[Rejection], list[Event]]:
    """Return the rejection for a lifecycle command that contradicts the quest's state, given in `params`."""
    return [Rejection(code="session.command.quest_state", params=params)], []


def _append_quest_beat(session: GameSession, text: str, speaker: str | None) -> None:
    """Append a quest's journal line to the journal, stamped with the current clock round.

    It builds the same [`JournalEntry`][osrlib.crawl.states.JournalEntry] that
    [`AddJournalEntry`][osrlib.crawl.commands.AddJournalEntry] builds, without a
    [`JournalEntryAddedEvent`][osrlib.crawl.events.JournalEntryAddedEvent]. The quest's
    lifecycle event is the event for this line, and emitting both would show the players
    the same line twice. When the author didn't write the line, this appends nothing.
    """
    if text:
        session.journal.append(JournalEntry(text=text, rounds=session.clock.rounds, speaker=speaker))


def _handle_activate_quest(session: GameSession, command: ActivateQuest) -> tuple[list[Rejection], list[Event]]:
    pair = _quest_pair(session, command.quest_id)
    if pair is None:
        return _unknown_quest(command.quest_id)
    spec, state = pair
    if state.status != "inactive":
        return _quest_state_refused({"quest": command.quest_id, "state": state.status})
    state.status = "active"
    beat = spec.narrative.offer if spec.narrative is not None else ""
    speaker = _speaker(spec.narrative) or None
    _append_quest_beat(session, beat, speaker)
    return [], [QuestActivatedEvent(quest_id=spec.id, name=spec.name, narrative=beat or None, speaker=speaker)]


def _handle_reveal_objective(session: GameSession, command: RevealObjective) -> tuple[list[Rejection], list[Event]]:
    pair = _quest_pair(session, command.quest_id)
    if pair is None:
        return _unknown_quest(command.quest_id)
    spec, state = pair
    found = _objective_pair(spec, state, command.objective_id)
    if found is None:
        return _unknown_objective(command.quest_id, command.objective_id)
    objective, objective_state = found
    if state.status != "active":
        return _quest_state_refused({"quest": command.quest_id, "state": state.status})
    # A completed objective is a revealed one, so the refusal reports the more specific state first.
    if objective_state.complete or objective_state.revealed:
        return _quest_state_refused(
            {
                "quest": command.quest_id,
                "objective": command.objective_id,
                "state": "complete" if objective_state.complete else "revealed",
            }
        )
    objective_state.revealed = True
    beat = objective.narrative.offer if objective.narrative is not None else ""
    speaker = _speaker(objective.narrative) or None
    _append_quest_beat(session, beat, speaker)
    return [], [
        ObjectiveRevealedEvent(
            quest_id=spec.id,
            quest_name=spec.name,
            objective_id=objective.id,
            name=objective.name or objective.id,
            narrative=beat or None,
            speaker=speaker,
        )
    ]


def _handle_complete_objective(session: GameSession, command: CompleteObjective) -> tuple[list[Rejection], list[Event]]:
    pair = _quest_pair(session, command.quest_id)
    if pair is None:
        return _unknown_quest(command.quest_id)
    spec, state = pair
    found = _objective_pair(spec, state, command.objective_id)
    if found is None:
        return _unknown_objective(command.quest_id, command.objective_id)
    objective, objective_state = found
    if state.status != "active":
        return _quest_state_refused({"quest": command.quest_id, "state": state.status})
    if objective_state.complete:
        return _quest_state_refused({"quest": command.quest_id, "objective": command.objective_id, "state": "complete"})
    objective_state.complete = True
    # Completing an objective reveals it if it was hidden, with no separate reveal, so the player
    # view never shows a quest that finished an objective the players never saw.
    objective_state.revealed = True
    beat = objective.narrative.progress if objective.narrative is not None else ""
    speaker = _speaker(objective.narrative) or None
    _append_quest_beat(session, beat, speaker)
    return [], [
        ObjectiveCompletedEvent(
            quest_id=spec.id,
            quest_name=spec.name,
            objective_id=objective.id,
            name=objective.name or objective.id,
            narrative=beat or None,
            speaker=speaker,
        )
    ]


def _issue_authored(
    session: GameSession,
    authored: Sequence[Command],
    label: str,
    slot: str,
    issue: Callable[[Command], CommandResult],
    actor_id: str | None = None,
) -> None:
    """Issue an authored sequence, a trigger's consequences or a quest's rewards, through `issue`.

    The commands go in authored order, with their party selectors expanded to the members they select, and each is
    accepted or dropped on its own, so one rejection never stops the rest. A dropped command, and a selector that
    selects nobody, gets a [`RecordNote`][osrlib.crawl.commands.RecordNote] that names `label` (like
    `quest the-idol`), the command's position in `slot`, its type, and the rejection code or the reason. The
    interpreter passes an `issue` that executes each command as its own logged command, and a referee's
    `CompleteQuest` with `grant_rewards` passes one that applies it inside the completion. `actor_id` is the member the
    actor selector stands for: the one named by the event that fired the trigger, or `None` for a quest's rewards.

    A `JoinParty`, a `LeaveParty`, or a `PlaceParty` with `ends_expedition` during an encounter or a battle is issued
    inside a `HoldUntilEncounterEnds`, with the stamp of `label` as its source, so the session runs it when the
    encounter closes instead of refusing it.
    """
    for position, command in enumerate(authored):
        site = f"{slot} {position}"
        for expanded in _expand_selectors(session, command, label, site, issue, actor_id):
            if session.mode in _companions._HOLDING_MODES and (
                isinstance(expanded, JoinParty | LeaveParty)
                or (isinstance(expanded, PlaceParty) and expanded.ends_expedition)
            ):
                # Preserve the trigger or quest as the source when the command eventually runs.
                stamped = expanded.model_copy(update={"source": label.replace(" ", ":", 1)})
                expanded = HoldUntilEncounterEnds(command=stamped)
            result = issue(expanded)
            if not result.accepted:
                _note_drop(label, site, expanded, result.rejections[0].code, issue)


_PACK_COMMANDS = (GrantItem, GrantCoins, GrantValuable, RemoveItem, RemoveCoins)
"""The authored commands that put goods in a member's pack or take them out, for `_expand_selectors`."""


def _expand_selectors(
    session: GameSession,
    command: Command,
    label: str,
    site: str,
    issue: Callable[[Command], CommandResult],
    actor_id: str | None,
) -> list[Command]:
    """Resolve an authored command's party selector into the commands it stands for.

    The id of one of the adventure's characters stands for that companion, whether the players or the referee
    control them, and the command is dropped with a note when they aren't in the party.

    A literal character id isn't a selector, so it passes through unchanged. The session rejects it like any other
    bad id, and the caller drops the command with a note. The carrier selector on any command but a `RemoveItem` goes
    the same way. A `CheckLoyalty` takes the retainers selector, which stands for the retainers who can check, so a
    party with none of them gets no command and no note.

    The party selector and the first-living selector on a command that puts goods in a pack or takes them out pass a
    companion the referee controls by, as an unnamed `TakeTreasure` does (`_unnamed_carriers`): the players don't
    see that pack, so a grant that went there would vanish from their sight. An award, damage, or healing lands on
    the person, so those selectors still count the companion. The carrier selector looks for the item in every
    living member's pack, the companion's included, because the party handed it to them.

    The actor selector stands for `actor_id`. The member can have died since they acted, because a trap sprang on them,
    so damage to them is refused and noted like damage to any dead member. A grant to a dead actor, or to one whose pack
    the players don't see, goes to the first living member whose pack they do see. A removal takes from the actor.

    An `ApplyHazard` and a `LiftModifier` name several members at once, so their selectors expand inside the one
    command (see `_expand_members`).
    """
    if isinstance(command, ApplyHazard | LiftModifier):
        return _expand_members(session, command, label, site, issue, actor_id)
    if isinstance(command, CheckLoyalty):
        if command.member_id != RETAINERS_SELECTOR:
            return [command]
        return [command.model_copy(update={"member_id": member_id}) for member_id in _peril._selected(session)]
    if not isinstance(
        command, GrantItem | GrantCoins | AwardXP | RemoveItem | RemoveCoins | DamageMember | HealMember | GrantValuable
    ):
        return [command]
    if command.character_id is None:
        return [command]
    selectors = (PARTY_SELECTOR, FIRST_LIVING_SELECTOR, CARRIER_SELECTOR, ACTOR_SELECTOR)
    if command.character_id not in selectors and _character_defined(session.adventure, command.character_id):
        # One of the adventure's characters, named by the id the document knows them by.
        member_id = session.joined_characters.get(command.character_id)
        member = next((member for member in session.party.members if member.id == member_id), None)
        if member is None:
            _note_drop(label, site, command, f"{command.character_id} is not in the party", issue)
            return []
        update = {"character_id": member.id}
        if isinstance(command, RemoveItem) and command.quantity == 1:
            # A magic item named by its catalog id resolves as `@carrier` resolves it, among this companion's items.
            if (found := _carried_magic_item([member], command.item_id)) is not None:
                update["item_id"] = found[1].instance_id
        return [command.model_copy(update=update)]
    living = session.party.living_members()
    if isinstance(command, _PACK_COMMANDS) and command.character_id in (PARTY_SELECTOR, FIRST_LIVING_SELECTOR):
        hidden = _referee_companion_ids(session)
        living = [member for member in living if member.id not in hidden]
    if command.character_id == ACTOR_SELECTOR:
        if actor_id is None:
            _note_drop(label, site, command, f"nobody acted for {ACTOR_SELECTOR}", issue)
            return []
        if isinstance(command, GrantItem | GrantCoins | GrantValuable):
            hidden = _referee_companion_ids(session)
            seen = [member.id for member in living if member.id not in hidden]
            if not seen:
                _note_drop(label, site, command, f"no living member for {ACTOR_SELECTOR}", issue)
                return []
            actor_id = actor_id if actor_id in seen else seen[0]
        return [command.model_copy(update={"character_id": actor_id})]
    if command.character_id == PARTY_SELECTOR:
        return [command.model_copy(update={"character_id": member.id}) for member in living]
    if command.character_id == FIRST_LIVING_SELECTOR:
        if not living:
            _note_drop(label, site, command, f"no living member for {FIRST_LIVING_SELECTOR}", issue)
            return []
        return [command.model_copy(update={"character_id": living[0].id})]
    if command.character_id == CARRIER_SELECTOR and isinstance(command, RemoveItem):
        # A magic item is removed by its instance id, which a document can't know, so a catalog id resolves here
        # to the carrier and the instance together. The log records the instance id.
        if command.quantity == 1 and (found := _carried_magic_item(living, command.item_id)) is not None:
            holder, instance = found
            return [command.model_copy(update={"character_id": holder.id, "item_id": instance.instance_id})]
        # The carrier is the first living member the removal would succeed against. The check
        # is the one the session runs, so the session never refuses the expanded command.
        carrier = next(
            (
                member
                for member in living
                if _removal_rejection(member, command.item_id, command.quantity, session.valuable_ids) is None
            ),
            None,
        )
        if carrier is None:
            _note_drop(label, site, command, f"no living member carries it for {CARRIER_SELECTOR}", issue)
            return []
        return [command.model_copy(update={"character_id": carrier.id})]
    return [command]


def _carried_magic_item(members: Sequence[Character], item_id: str) -> tuple[Character, MagicItemInstance] | None:
    """Return the magic item with the catalog id `item_id` that a `@carrier` removal takes, and who carries it.

    The members are searched in marching order. A member's pack is searched before what they have equipped, in
    the order [`Inventory.items`][osrlib.core.items.Inventory.items] and
    [`equipped_instances`][osrlib.core.items.Inventory.equipped_instances] list them, so a spare goes before the
    one in use, as a mundane removal takes it. A spent stack doesn't count. Returns `None` when nobody carries one.
    """
    for member in members:
        for instance in (*member.inventory.items, *member.inventory.equipped_instances()):
            if isinstance(instance, MagicItemInstance) and instance.template_id == item_id and instance.quantity > 0:
                return member, instance
    return None


def _expand_members(
    session: GameSession,
    command: ApplyHazard | LiftModifier,
    label: str,
    site: str,
    issue: Callable[[Command], CommandResult],
    actor_id: str | None,
) -> list[Command]:
    """Resolve the selectors of a command that names several members, into one command that names each member once.

    One command for all of them means one line of text for the players, and one move of the party for a hazard that
    moves it. A hazard passes over a member who doesn't stand, dead or turned to stone, as a sprung trap does.

    A lift reaches the members who carry the modifier, the dead included: a modifier stays on a member who dies, and an
    `EffectActiveCondition` still counts it, so a cure that passed over the dead would be offered, paid for, and do
    nothing. The first living selector still means the first living member, who may not carry it.

    The id of one of the adventure's characters stands for that companion, whoever controls them, and is left out under
    the same rules, or when the companion isn't in the party.

    When nobody is left, the command is dropped with a note. Any other entry stays as it is, for the session to refuse.
    """
    members = session.party.members
    first = [_member_id(member) for member in session.party.living_members()[:1]]
    if isinstance(command, ApplyHazard):
        reachable = [_member_id(member) for member in members if _stands(member)]
        first = reachable[:1]
    else:
        reachable = [
            member_id
            for member_id in map(_member_id, members)
            if _lasting_modifiers._carried(session, member_id, command.modifier_id)
        ]
    named: list[str] = []
    away: list[str] = []
    for entry in command.character_ids:
        if entry == PARTY_SELECTOR:
            named.extend(reachable)
        elif entry == FIRST_LIVING_SELECTOR:
            named.extend(member_id for member_id in first if member_id in reachable)
        elif entry == ACTOR_SELECTOR:
            named.extend(member_id for member_id in reachable if member_id == actor_id)
        elif _character_defined(session.adventure, entry):
            joined = session.joined_characters.get(entry)
            named.extend(member_id for member_id in reachable if member_id == joined)
            if all(member.id != joined for member in members):
                away.append(entry)
        else:
            named.append(entry)
    if not named:
        if len(away) == len(command.character_ids):
            reason = f"{', '.join(away)} {'is' if len(away) == 1 else 'are'} not in the party"
        else:
            reason = "nobody it names carries the modifier" if isinstance(command, LiftModifier) else "nobody to strike"
        _note_drop(label, site, command, reason, issue)
        return []
    return [command.model_copy(update={"character_ids": tuple(dict.fromkeys(named))})]


def _note_drop(label: str, site: str, command: Command, reason: str, issue: Callable[[Command], CommandResult]) -> None:
    """Record an authored command that was dropped, from the facts alone."""
    issue(RecordNote(text=f"{label}: {site} ({command.command_type}) dropped ({reason})"))


def _wrong_mode(session: GameSession, command: Command) -> CommandResult | None:
    """The refusal of a command the session's mode doesn't allow under its ruleset, or `None` when the mode allows it.

    [`GameSession.execute`][osrlib.crawl.session.GameSession.execute] and a reward paid inside a referee's
    `CompleteQuest` both refuse through this function, so the two refusals can't differ.
    """
    if session.mode in type(command).allowed_modes_under(session.ruleset):
        return None
    return CommandResult(
        accepted=False,
        rejections=(
            Rejection(
                code="session.command.wrong_mode",
                params={"command": command.command_type, "mode": session.mode.value},
            ),
        ),
    )


def _service_refused(session: GameSession, command: Command) -> CommandResult | None:
    """The refusal of a command that needs a place in town the town doesn't have, or `None` when nothing is missing."""
    refusal = _service_refusal(session, type(command).town_service)
    return None if refusal is None else CommandResult(accepted=False, rejections=(refusal,))


def _pay_rewards_inline(session: GameSession, spec: QuestSpec) -> list[Event]:
    """Apply a quest's rewards inside the command that completed it, and return their events.

    Check each reward's mode and run it through `GameSession._carry_out` before trying the next.
    This lets a reward that ends combat release a held return before a later reward grants coins.
    Record a note for a refusal. Only the completion goes in the log, so replay pays each reward once.

    The listeners run once, on the events of the whole completion, after the last reward, and not after each reward
    as they do for the commands the interpreter issues. Running them inside the handler would put their commands in
    the log before this `CompleteQuest`, and a replay would then run them twice.
    """
    events: list[Event] = []

    def apply(command: Command) -> CommandResult:
        if (refused := _wrong_mode(session, command)) is not None:
            return refused
        rejections, applied = session._carry_out(command, session._handler_table()[type(command)])
        if rejections:
            return CommandResult(accepted=False, rejections=tuple(rejections))
        session._persist_sight()
        events.extend(applied)
        return CommandResult(accepted=True, events=tuple(applied))

    from osrlib.crawl._creation_budget import _CreationBudget

    # The budget is the completion's own, whatever ran before it, so a replay of the completion holds back the same.
    budget = _CreationBudget()
    label = f"quest {spec.id}"
    _issue_authored(
        session, spec.rewards, label, "reward", lambda command: budget.issue(session, command, label, apply, apply)
    )
    return events


def _handle_complete_quest(session: GameSession, command: CompleteQuest) -> tuple[list[Rejection], list[Event]]:
    pair = _quest_pair(session, command.quest_id)
    if pair is None:
        return _unknown_quest(command.quest_id)
    spec, state = pair
    # The handler checks only that the quest is active. Whoever issues the command
    # decides whether the quest's completion rule is met, because ruling a quest done
    # is the referee's call.
    if state.status != "active":
        return _quest_state_refused({"quest": command.quest_id, "state": state.status})
    state.status = "completed"
    beat = spec.narrative.completion if spec.narrative is not None else ""
    speaker = _speaker(spec.narrative) or None
    _append_quest_beat(session, beat, speaker)
    events: list[Event] = [
        QuestCompletedEvent(quest_id=spec.id, name=spec.name, narrative=beat or None, speaker=speaker)
    ]
    if spec.concludes_adventure:
        events.extend(_expeditions._conclude_adventure(session, spec))
    return [], events


def _handle_fail_quest(session: GameSession, command: FailQuest) -> tuple[list[Rejection], list[Event]]:
    pair = _quest_pair(session, command.quest_id)
    if pair is None:
        return _unknown_quest(command.quest_id)
    spec, state = pair
    if state.status != "active":
        return _quest_state_refused({"quest": command.quest_id, "state": state.status})
    # A failure ends the quest and nothing else: the objectives stay as they were, and the mode doesn't change
    # even when completing the quest would have ended the adventure.
    state.status = "failed"
    beat = spec.narrative.failure if spec.narrative is not None else ""
    speaker = _speaker(spec.narrative) or None
    _append_quest_beat(session, beat, speaker)
    return [], [QuestFailedEvent(quest_id=spec.id, name=spec.name, narrative=beat or None, speaker=speaker)]


def _handle_spawn_monsters(session: GameSession, command: SpawnMonsters) -> tuple[list[Rejection], list[Event]]:
    from osrlib.core.dice import roll
    from osrlib.crawl import encounter as encounter_module

    try:
        template = session.effective_monsters.get(command.template_id)
    except ValueError:
        return [Rejection(code="session.command.unknown_monster", params={"template": command.template_id})], []
    chase = session.encounter
    if chase is not None and (chase.pursuit is not None or (chase.flight is not None and not chase.flight.caught)):
        # The SRD's pursuit rules give no way for a new group to join a chase, so a chase keeps the groups the
        # encounter had when it started (osrlib's rule).
        return [Rejection(code="encounter.spawn.mid_pursuit")], []
    if command.count_fixed is not None:
        count = command.count_fixed
    elif command.count_dice is not None:
        count = roll(command.count_dice, session.streams.get(ENCOUNTER_STREAM)).total
    else:  # unreachable: the command model requires exactly one of the two
        raise ValueError("SpawnMonsters carries neither count_dice nor count_fixed")
    count = max(1, count)
    instances = session.spawn(command.template_id, count, hit_points=command.hit_points)
    events: list[Event] = [
        MonstersSpawnedEvent(
            template_id=command.template_id,
            monster_ids=tuple(instance.id for instance in instances),
            display_name=template.display_name,
            display_name_plural=template.display_name_plural,
        )
    ]
    if session.encounter is not None:
        # Monsters that arrive mid-fight, like a lycanthrope's summoned animals, join the
        # encounter or battle already open instead of opening a new one.
        events.extend(
            encounter_module._join_encounter(session, instances=instances, distance_feet=command.distance_feet)
        )
        return [], events
    events.extend(
        encounter_module._open_encounter(
            session,
            groups=[(*encounter_module._group_labels(session, instances), instances)],
            kind="spawned",
            distance_feet=command.distance_feet,
            monsters_aware=command.aware,
            party_aware=command.party_aware,
            pinned_stance=command.stance,
            stance_fixed=command.stance_fixed,
        )
    )
    return [], events


def _handle_spawn_npc_party(session: GameSession, command: SpawnNpcParty) -> tuple[list[Rejection], list[Event]]:
    from osrlib.core.dice import roll
    from osrlib.crawl import encounter as encounter_module
    from osrlib.data import load_encounter_tables

    if command.count_fixed is not None:
        count = command.count_fixed
    else:
        count_dice = command.count_dice or next(
            composition.count_dice
            for composition in load_encounter_tables().npc_compositions
            if composition.kind == command.party_kind
        )
        count = max(1, roll(count_dice, session.streams.get(ENCOUNTER_STREAM)).total)
    party, bundle, npc_events = _treasure._field_npc_party(session, command.party_kind, count)
    events: list[Event] = list(npc_events)
    events.extend(
        encounter_module._open_encounter(
            session,
            groups=[(*encounter_module._group_labels(session, party.members), party.members)],
            kind="spawned",
            distance_feet=command.distance_feet,
        )
    )
    _treasure._assign_carried(session, [({}, bundle)])
    return [], events


def _handle_identify_item(session: GameSession, command: IdentifyItem) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl import _magic_items

    try:
        member = session.member(command.character_id)
    except ValueError:
        return [Rejection(code="session.command.unknown_member", params={"character": command.character_id})], []
    instance = member.inventory.magic_item(command.item_id)
    if instance is None:
        return [Rejection(code="session.command.unknown_item", params={"item": command.item_id})], []
    return [], _magic_items._identify_item_events(session, member, instance)


def _handle_set_door_state(session: GameSession, command: SetDoorState) -> tuple[list[Rejection], list[Event]]:
    try:
        dungeon = session.adventure.dungeon(command.dungeon_id)
        level = dungeon.level(command.level_number)
    except ValueError:
        return [Rejection(code="session.command.unknown_location", params={"dungeon": command.dungeon_id})], []
    edge = level.edge((command.x, command.y), command.direction)
    if edge.kind is not EdgeKind.DOOR:
        return [Rejection(code="session.command.no_door", params={"x": command.x, "y": command.y})], []
    if (
        command.open is command.wedged is command.discovered is command.unlocked is command.unstuck is None
        and command.held_turns is command.wizard_lock_level is None
    ):
        # A write with nothing to write is legal and does nothing at all: it must
        # not leave an overlay entry behind for an untouched door.
        return [], []
    ref = edge_ref(command.dungeon_id, command.level_number, (command.x, command.y), command.direction)
    # The referee writes through the same seeded materializer the play handlers
    # use, so a first write to an authored-open door does not store it shut.
    state = _doors._store_door_state(session, edge, ref)
    events: list[Event] = []
    if command.open is not None and command.open != state.open:
        state.open = command.open
        if command.open:
            # The party didn't open it, so it doesn't swing shut behind the party, whoever opened it before.
            state.opened_by_party = False
            state.known_stuck = False
            state.lock_observation = None
        code = "exploration.door.opened" if command.open else "exploration.door.closed"
        events.append(
            DoorEvent(
                code=code, x=command.x, y=command.y, direction=command.direction.value, visibility=Visibility.REFEREE
            )
        )
    if command.wedged is not None:
        state.wedged = command.wedged
    if command.discovered is not None:
        # A door the referee reveals is discovered the same way a search reveals it, so both
        # cells the edge joins get their room-trap searches back.
        secret = edge.door is not None and edge.door.kind == "secret"
        discovering = secret and command.discovered and not state.discovered
        hiding = secret and not command.discovered and state.discovered
        state.discovered = command.discovered
        if discovering:
            _search._refund_trap_search(
                session, command.dungeon_id, command.level_number, (command.x, command.y), command.direction
            )
        if hiding:
            # The players saw the door go, so everyone on either side may search for it again.
            _search._refund_door_search(
                session, command.dungeon_id, command.level_number, (command.x, command.y), command.direction
            )
    if command.unlocked is not None:
        state.unlocked = command.unlocked
        if command.unlocked:
            state.lock_observation = None
    if command.unstuck is not None:
        state.unstuck = command.unstuck
        if command.unstuck:
            state.known_stuck = False
    events.extend(_set_door_magic(session, command, state))
    return [], events


def _set_door_magic(session: GameSession, command: SetDoorState, state: DoorState) -> list[Event]:
    """Apply a `SetDoorState`'s hold and wizard lock, and return the referee events for each one placed or removed.

    A hold or a lock the referee places on a door with none isn't known to the party. One that replaces a hold or a
    lock the party knows of stays known, so the player view doesn't change without an event. Removing one clears what
    the party knew of it.
    """

    def event(code: str) -> DoorEvent:
        return DoorEvent(
            code=code, x=command.x, y=command.y, direction=command.direction.value, visibility=Visibility.REFEREE
        )

    events: list[Event] = []
    if command.held_turns:
        # A hold the party knows of stays known, or its `door_held` would turn false with no event. The referee's
        # hold replaces the one on the door, stronger or weaker, because it's the referee's ruling.
        state.known_held = state.known_held and _doors._held(session, state)
        state.held_until_round = session.clock.rounds + command.held_turns * ROUNDS_PER_TURN
        state.hold_caster_level = command.hold_caster_level or 1
        session._held_door_refs.add(
            edge_ref(command.dungeon_id, command.level_number, (command.x, command.y), command.direction)
        )
        events.append(event("exploration.door.held"))
    elif command.held_turns == 0 and _doors._held(session, state):
        _doors._end_hold(state)
        events.append(event("exploration.door.hold_ended"))
    if command.wizard_lock_level:
        # A lock the party knows of stays known, for the reason above.
        state.known_wizard_locked = state.known_wizard_locked and state.wizard_lock_level is not None
        state.wizard_lock_level = command.wizard_lock_level
        state.wizard_lock_caster_id = None
        events.append(event("exploration.door.wizard_locked"))
    elif command.wizard_lock_level == 0 and state.wizard_lock_level is not None:
        ref = edge_ref(command.dungeon_id, command.level_number, (command.x, command.y), command.direction)
        _doors._lift_wizard_lock(session, ref, state)
        events.append(event("exploration.door.wizard_lock_lifted"))
    return events


def _current_trap_state(dungeon_state: DungeonState, ref: str) -> Literal["armed", "disarmed", "sprung"]:
    """The `SetTrapState` state a trap is in. A removed trap reads as disarmed, as the views read it."""
    if ref in dungeon_state.removed_traps:
        return "disarmed"
    if ref in dungeon_state.sprung_traps:
        return "sprung"
    return "armed"


def _handle_set_trap_state(session: GameSession, command: SetTrapState) -> tuple[list[Rejection], list[Event]]:
    try:
        dungeon = session.adventure.dungeon(command.dungeon_id)
        level = dungeon.level(command.level_number)
    except ValueError:
        return [Rejection(code="session.command.unknown_location", params={"dungeon": command.dungeon_id})], []
    area = None
    if command.area_id is not None:
        area = next((candidate for candidate in level.areas if candidate.id == command.area_id), None)
        if area is None:
            return [Rejection(code="session.command.unknown_area", params={"area": command.area_id})], []
        trap, trap_id = area.trap, area.id
    else:
        # The command's validator sets exactly one of the two ids.
        feature_id = command.feature_id or ""
        features = (*level.features, *(feature for candidate in level.areas for feature in candidate.features))
        feature = next((candidate for candidate in features if candidate.id == feature_id), None)
        if feature is None:
            return [Rejection(code="session.command.unknown_feature", params={"feature": feature_id})], []
        trap, trap_id = feature.trap, feature.id
    if trap is None:
        return [Rejection(code="session.command.no_trap", params={"trap": trap_id})], []
    state = session.dungeon_state
    ref = f"{command.dungeon_id}:{command.level_number}:{trap_id}"
    previous = _current_trap_state(state, ref)
    seen_reset = ref in state.reset_traps
    # The party knows of a trap once the player view shows it a state for the trap, which is what the party last
    # learned. A trap that resets and has gone off in play reads as armed, and the party knows of it.
    shown = _known_trap_state(state, ref)
    if shown is not None and not command.witnessed:
        return [], _set_trap_state_unseen(state, ref, trap.kind, command.state, previous, shown)
    believed = ref in state.trap_beliefs
    if (
        previous == command.state
        and not believed
        and not (command.state == "armed" and (ref in state.found_traps or seen_reset))
    ):
        return [], []
    # A ruling the party witnesses shows it the trap as it is now, so what it believed goes.
    _learn_trap(state, ref)
    known = shown is not None
    for records in (state.removed_traps, state.sprung_traps):
        if ref in records:
            records.remove(ref)
    if command.state == "armed":
        if ref in state.unnoticed_traps:
            state.unnoticed_traps.remove(ref)
        if known:
            # The players saw this trap, so they see it reset: the party forgets it, and the attempts spent on it
            # come back. For a trap they never knew of, nothing they can see changes, because an attempt that came
            # back would tell them that the cell or the cache is trapped.
            if area is not None:
                # The refund reads `trap_doors`, so it runs before the party forgets where it met the trap.
                for cell in _search._room_trap_refund_cells(
                    session, command.dungeon_id, command.level_number, level, area
                ):
                    state.search_attempts.pop(
                        f"{cell_ref(command.dungeon_id, command.level_number, cell)}:room_traps", None
                    )
            if ref in state.found_traps:
                state.found_traps.remove(ref)
            if seen_reset:
                state.reset_traps.remove(ref)
            state.trap_doors.pop(ref, None)
            if area is None:
                state.inspect_attempts.pop(ref, None)
                state.removal_attempts.pop(ref, None)
    else:
        (state.removed_traps if command.state == "disarmed" else state.sprung_traps).append(ref)
        if not known and ref not in state.unnoticed_traps:
            state.unnoticed_traps.append(ref)
    return [], [TrapStateSetEvent(trap_ref=ref, kind=trap.kind, state=command.state, previous_state=previous)]


def _set_trap_state_unseen(
    state: DungeonState,
    ref: str,
    kind: Literal["room", "treasure"],
    new_state: Literal["armed", "disarmed", "sprung"],
    previous: Literal["armed", "disarmed", "sprung"],
    shown: Literal["found", "sprung", "removed"],
) -> list[Event]:
    """Change the true state of a trap the party knows of, without the party seeing it.

    The trap's records change, so play resolves from the new state, but nothing the players are told changes: the
    party keeps what it has learned (where it found the trap, the doors it met it at, that it saw it go off), no attempt
    comes back, and `DungeonState.trap_beliefs` keeps the state the player view showed before, unless it already holds
    an earlier one. The entry goes when the records come to show what the party believes. Arming a trap that is armed
    already, a found one or a resetting one that went off, changes nothing, because the party still knows where it is.
    """
    if previous == new_state:
        return []
    state.trap_beliefs.setdefault(ref, shown)
    for records in (state.removed_traps, state.sprung_traps):
        if ref in records:
            records.remove(ref)
    if new_state != "armed":
        (state.removed_traps if new_state == "disarmed" else state.sprung_traps).append(ref)
    if _records_trap_state(state, ref) == state.trap_beliefs[ref]:
        del state.trap_beliefs[ref]
    return [TrapStateSetEvent(trap_ref=ref, kind=kind, state=new_state, previous_state=previous)]


def _handle_resolve_area(session: GameSession, command: ResolveArea) -> tuple[list[Rejection], list[Event]]:
    try:
        level = session.adventure.dungeon(command.dungeon_id).level(command.level_number)
    except ValueError:
        return [Rejection(code="session.command.unknown_location", params={"dungeon": command.dungeon_id})], []
    area = next((candidate for candidate in level.areas if candidate.id == command.area_id), None)
    if area is None:
        return [Rejection(code="session.command.unknown_area", params={"area": command.area_id})], []
    if area.encounter is None:
        return [Rejection(code="session.area.no_encounter", params={"area": command.area_id})], []
    ref = f"{command.dungeon_id}:{command.level_number}:{area.id}"
    if session.encounter is not None and session.encounter.area_ref == ref:
        return [Rejection(code="session.area.encounter_open", params={"area": command.area_id})], []
    state = session.dungeon_state
    if ref in state.resolved_encounters:
        return [], []
    forgotten = tuple(monster_id for group in state.keyed_groups.pop(ref, []) for monster_id in group.monster_ids)
    state.resolved_encounters.append(ref)
    return [], [AreaResolvedEvent(area_ref=ref, forgotten_monster_ids=forgotten)]


def _handle_place_party(session: GameSession, command: PlaceParty) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl import _arrival

    location = command.location
    if command.hex is not None:
        placed = session._placed
        if (fallen := _expeditions._fallen_refusal(session)) is not None:
            return [fallen], []
        if placed is None:
            return [Rejection(code="session.command.unknown_location", params={"hex": command.hex})], []
        if not _on_dry_land(command.hex, placed.setting.region):
            return [Rejection(code="session.command.out_of_bounds")], []
        _join_trip(session)
        return [], _journey._take_road(session, command.hex)
    if location.kind == "dungeon":
        dungeon_id, level_number, position = location.dungeon_id, location.level_number, location.position
        if dungeon_id is None or level_number is None or position is None or location.facing is None:
            # Unreachable: the location model validates that the dungeon fields are set together.
            raise ValueError("a dungeon location carries dungeon_id, level_number, position, and facing")
        if (fallen := _expeditions._fallen_refusal(session)) is not None:
            return [fallen], []
        try:
            level = session.adventure.dungeon(dungeon_id).level(level_number)
        except ValueError:
            return [Rejection(code="session.command.unknown_location", params={"dungeon": dungeon_id})], []
        if not level.in_bounds(position):
            return [Rejection(code="session.command.out_of_bounds")], []
        _join_trip(session)
        session.mode = SessionMode.EXPLORING
        # The placement reports what changed, as a walk would: a dungeon entry for another dungeon, a level entry
        # for another level of this one, and a step for another cell of this level.
        events = _arrival._relocate(
            session, dungeon_id, level_number, position, location.facing, via="placed", placed=True
        )
        return [], events
    town_id = location.town_id or session._home_id
    if town_id not in session._towns:
        return [Rejection(code="session.command.unknown_location", params={"town": town_id or ""})], []
    events = _journey._enter_town(session, town_id)
    events.extend(_expeditions._come_home(session, settle=command.ends_expedition))
    return [], events


def _join_trip(session: GameSession) -> None:
    """Open a trip for a party that a referee puts outside a town, or have everyone join the one that's open."""
    if session.party_state.expedition is None:
        session.snapshot_treasure()
    else:
        _expeditions._join_expedition(session)


def _handle_advance_time(session: GameSession, command: AdvanceTime) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl import battle as battle_module

    per_unit = {TimeUnit.ROUND: 1, TimeUnit.TURN: ROUNDS_PER_TURN, TimeUnit.DAY: ROUNDS_PER_DAY}[command.unit]
    rolled: list[Event] = []
    if command.n_dice is not None:
        # The command draws only when it asks for dice, so a span with `n` draws as it always has.
        n, dice_event = _authored_roll(session, command.n_dice)
        rolled.append(dice_event)
    else:
        n = command.n or 0
    end = session.clock.rounds + n * per_unit
    # A vampire standing in daylight in the open encounter saves each round, as it does in every other round that
    # passes, so those rounds pass one at a time until none is left in the sunlight. With no such monster, no round
    # passes here and nothing draws. When the last one falls, the encounter ends and its closing advance counts toward
    # the span, so the clock still stops where the span ends, unless the encounter's own minimum time runs past it.
    events, passed = battle_module._sunlit_rounds(session, n * per_unit)
    events[:0] = rolled
    rounds = max(0, end - session.clock.rounds)
    if command.unit is TimeUnit.ROUND:
        if rounds or not passed:
            events.extend(session.advance_rounds(rounds))
    else:
        # Referee time passes with full bookkeeping but no wandering-monster checks, because the referee decides what
        # walks in. The span is exactly `n` of the unit from wherever the clock stands. It goes in steps that end on
        # turn boundaries, as the turn-by-turn path does, so a clock on a boundary advances exactly as that path would,
        # and a clock partway through a turn finishes that turn, advances the whole turns, and ends the same distance
        # into a turn as it started.
        while rounds:
            step = min(rounds, ROUNDS_PER_TURN - session.clock.rounds % ROUNDS_PER_TURN)
            events.extend(session.advance_rounds(step))
            rounds -= step
    events.append(TimeAdvancedEvent(n=n, unit=command.unit.value, rounds_total=session.clock.rounds))
    return [], events


def _handle_roll_dice(session: GameSession, command: RollDice) -> tuple[list[Rejection], list[Event]]:
    from osrlib.core.dice import roll

    # The command's field validator already guaranteed the expression parses, so the
    # draw happens unconditionally here: validation is the pure pre-phase, the roll is
    # the only side effect, and it draws from a separate stream so the rules' draws are unchanged.
    result = roll(command.expression, session.streams.get(ADJUDICATION_STREAM))
    return [], [DiceRolledEvent(expression=command.expression, total=result.total, rolls=result.rolls)]


def _handle_end_encounter(session: GameSession, command: EndEncounter) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl import encounter as encounter_module

    state = session.encounter
    if state is None:
        # Play never reaches this, because the session opens an encounter whenever it enters encounter or battle
        # mode, and load_game refuses a save that says otherwise. A client that sets `mode` itself can reach it.
        return [Rejection(code="encounter.none_active")], []
    area_ref = state.area_ref
    events = encounter_module.end_encounter(session, command.outcome)
    if command.resolve_area and area_ref is not None:
        session.dungeon_state.keyed_groups.pop(area_ref, None)
        if area_ref not in session.dungeon_state.resolved_encounters:
            session.dungeon_state.resolved_encounters.append(area_ref)
    return [], events


def _handle_set_group_morale(session: GameSession, command: SetGroupMorale) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl import battle as battle_module

    state = session.encounter
    if state is None:
        # Play never reaches this, as for `EndEncounter`.
        return [Rejection(code="encounter.none_active")], []
    group = next((candidate for candidate in state.groups if candidate.id == command.group_id), None)
    if group is None or group.fled:
        return [Rejection(code="encounter.group.unknown", params={"group": command.group_id})], []
    group.morale_ruling = command.score
    events: list[Event] = [GroupMoraleSetEvent(group_id=group.id, score=command.score)]
    if session.battle is not None:
        # A group that won't fight runs at once, as one that enters the battle with morale 2 does.
        fled = battle_module._flee_if_unwilling(session, group)
        if fled:
            events.extend(fled)
            end = battle_module._check_ends(session, party_retreating=False)
            if end is not None:
                events.extend(end)
    return [], events


_REFEREE_CONDITION_PARAM = "referee"
"""The param that marks a `SetMemberCondition` effect, so `ClearMemberCondition` releases only the referee's effects.

The effect's kind is the condition's name, as the players see it in the view, so the param distinguishes it
from an effect that a rule attached."""


def _referee_condition_kind(condition: Condition) -> str:
    """The kind of the effect `SetMemberCondition` attaches for `condition`: the condition's name.

    `invisible` takes the kind of the *invisibility* spell and the ring, `invisibility`, so the rules that end that
    kind, an attack or a cast by the invisible member, end the referee's invisibility too.
    """
    return "invisibility" if condition is Condition.INVISIBLE else condition.value


def _referee_condition_params(condition: Condition) -> dict[str, bool]:
    """The params of the effect `SetMemberCondition` attaches: the referee's marker, and for fear, that it's mundane.

    A referee's `afraid` isn't magical fear, so *remove fear* calms it with no saving throw.
    """
    params = {_REFEREE_CONDITION_PARAM: True}
    if condition is Condition.AFRAID:
        params[_NONMAGICAL_FEAR_PARAM] = True
    return params


def _dead_member(member: Character) -> list[Rejection]:
    return [Rejection(code="party.member.dead", params={"character": _member_id(member)})]


def _handle_damage_member(session: GameSession, command: DamageMember) -> tuple[list[Rejection], list[Event]]:
    from osrlib.core.combat import DamageSource, deal_damage

    try:
        member = session.member(command.character_id)
    except ValueError:
        return [Rejection(code="session.command.unknown_member", params={"character": command.character_id})], []
    if Condition.DEAD in {record.condition for record in member.conditions}:
        return _dead_member(member), []
    source = DamageSource(
        element=None if command.element is None else command.element.value,
        kind="referee",
        destructive=command.destructive,
    )
    rolled: list[Event] = []
    amount = command.amount
    if command.amount_dice is not None:
        amount, dice_event = _authored_roll(session, command.amount_dice)
        rolled.append(dice_event)
    assert amount is not None  # the model requires one of the two
    events = rolled + deal_damage(
        member,
        amount,
        source=source,
        clock=session.clock,
        ruleset=session.ruleset,
        # A destructive source gets the referee's stream, so the magic item saves of a member it kills draw from it
        # and the rules' streams draw as they would without the command. Asking for the stream adds it to the
        # session's saved streams even when nothing draws, so a non-destructive source doesn't ask.
        stream=session.streams.get(ADJUDICATION_STREAM) if command.destructive else None,
    )
    return [], events


def _handle_heal_member(session: GameSession, command: HealMember) -> tuple[list[Rejection], list[Event]]:
    from osrlib.core.combat import apply_healing

    try:
        member = session.member(command.character_id)
    except ValueError:
        return [Rejection(code="session.command.unknown_member", params={"character": command.character_id})], []
    held = {record.condition for record in member.conditions}
    if Condition.DEAD in held:
        return _dead_member(member), []
    # The blocks are apply_healing's own, checked first so that a blocked healing is a rejection and changes nothing.
    reason = None
    if Condition.WEAKENED in held:
        reason = Condition.WEAKENED.value
    elif command.healing_source == "magical" and Condition.DISEASED in held:
        reason = Condition.DISEASED.value
    if reason is not None:
        return [Rejection(code="party.heal.blocked", params={"character": _member_id(member), "reason": reason})], []
    if command.amount_dice is None:
        assert command.amount is not None  # the model requires one of the two
        return [], apply_healing(member, command.amount, source=command.healing_source)
    amount, rolled = _authored_roll(session, command.amount_dice)
    return [], [rolled, *apply_healing(member, amount, source=command.healing_source)]


def _handle_apply_hazard(session: GameSession, command: ApplyHazard) -> tuple[list[Rejection], list[Event]]:
    from osrlib.crawl import _arrival
    from osrlib.crawl.encounter import _calm

    transition = command.effect.transition
    calm = (
        session.mode is SessionMode.ENCOUNTER
        and session.dungeon_state.location.kind == "dungeon"
        and session.encounter is not None
        and _calm(session.encounter)
    )
    if transition is not None and session.mode is not SessionMode.EXPLORING and not calm:
        # A transition needs a dungeon cell. Only calm monsters let the party leave during an encounter.
        # `_apply_effect` ends that encounter before moving the party.
        return [
            Rejection(
                code="session.command.wrong_mode",
                params={"command": command.command_type, "mode": session.mode.value},
            )
        ], []
    victims = []
    for character_id in command.character_ids:
        try:
            member = session.member(character_id)
        except ValueError:
            return [Rejection(code="session.command.unknown_member", params={"character": character_id})], []
        if has_condition(member, Condition.DEAD):
            return _dead_member(member), []
        if has_condition(member, Condition.PETRIFIED):
            return [Rejection(code="party.member.petrified", params={"character": character_id})], []
        victims.append(member)
    if transition is not None:
        try:
            level = session.adventure.dungeon(transition.to_dungeon_id).level(transition.to_level_number)
        except ValueError:
            return [
                Rejection(code="session.command.unknown_location", params={"dungeon": transition.to_dungeon_id})
            ], []
        if not level.in_bounds(transition.to_position):
            return [Rejection(code="session.command.out_of_bounds")], []
    events: list[Event] = [HazardAppliedEvent(character_ids=command.character_ids, narrative=command.text or None)]
    struck, _ = _arrival._apply_effect(session, command.effect, victims)
    return [], [*events, *struck]


def _handle_lift_modifier(session: GameSession, command: LiftModifier) -> tuple[list[Rejection], list[Event]]:
    for character_id in command.character_ids:
        try:
            session.member(character_id)
        except ValueError:
            return [Rejection(code="session.command.unknown_member", params={"character": character_id})], []
        if not _lasting_modifiers._carried(session, character_id, command.modifier_id):
            return [
                Rejection(
                    code="party.modifier.not_carried",
                    params={"character": character_id, "modifier": command.modifier_id},
                )
            ], []
    return [], [
        event
        for character_id in command.character_ids
        for event in _lasting_modifiers._lift_modifier(session, character_id, command.modifier_id)
    ]


def _referee_condition_effects(session: GameSession, member: Character, condition: Condition) -> list[ActiveEffect]:
    return [
        effect
        for effect in session.ledger.active_on(_member_id(member), _referee_condition_kind(condition))
        if effect.definition.condition is condition and _flag_param(effect.definition.params, _REFEREE_CONDITION_PARAM)
    ]


def _handle_set_member_condition(
    session: GameSession, command: SetMemberCondition
) -> tuple[list[Rejection], list[Event]]:
    from osrlib.core.effects import EffectDefinition

    try:
        member = session.member(command.character_id)
    except ValueError:
        return [Rejection(code="session.command.unknown_member", params={"character": command.character_id})], []
    if Condition.DEAD in {record.condition for record in member.conditions}:
        return _dead_member(member), []
    if _referee_condition_effects(session, member, command.condition):
        return [
            Rejection(
                code="party.condition.already_set",
                params={"character": _member_id(member), "condition": command.condition.value},
            )
        ], []
    definition = EffectDefinition(
        kind=_referee_condition_kind(command.condition),
        condition=command.condition,
        duration_unit=None if command.rounds is None else TimeUnit.ROUND,
        duration_amount=command.rounds,
        params=_referee_condition_params(command.condition),
    )
    _, events = session.ledger.attach(
        definition, _member_id(member), clock=session.clock, allocator=session.allocator, registry=session.registry()
    )
    return [], events


def _clear_member_condition_check(
    session: GameSession, member: Character, condition: Condition
) -> tuple[list[ActiveEffect], list[Rejection]]:
    """The referee's effects that `ClearMemberCondition` releases, or its rejection when there are none.

    The handler and the referee view's `clear_member_condition_rejections` both ask this, so the view's answer is the
    command's.
    """
    effects = _referee_condition_effects(session, member, condition)
    if effects:
        return effects, []
    # A referee panel shows the two cases differently: nothing to clear, or a condition only a rule can end.
    held = condition in {record.condition for record in member.conditions}
    return [], [
        Rejection(
            code="party.condition.not_set",
            params={
                "character": _member_id(member),
                "condition": condition.value,
                "reason": "other_cause" if held else "not_held",
            },
        )
    ]


def _handle_clear_member_condition(
    session: GameSession, command: ClearMemberCondition
) -> tuple[list[Rejection], list[Event]]:
    try:
        member = session.member(command.character_id)
    except ValueError:
        return [Rejection(code="session.command.unknown_member", params={"character": command.character_id})], []
    effects, rejections = _clear_member_condition_check(session, member, command.condition)
    if rejections:
        return rejections, []
    events: list[Event] = []
    registry = session.registry()
    for effect in effects:
        events.extend(session.ledger.release(effect.effect_id, registry))
    return [], events


_REFEREE_HANDLERS = {
    GrantItem: _handle_grant_item,
    GrantCoins: _handle_grant_coins,
    AwardXP: _handle_award_xp,
    SetFlag: _handle_set_flag,
    MarkTriggerFired: _handle_mark_trigger_fired,
    ConcludeRest: _handle_conclude_rest,
    AddJournalEntry: _handle_add_journal_entry,
    RecordNote: _handle_record_note,
    SpawnMonsters: _handle_spawn_monsters,
    SpawnNpcParty: _handle_spawn_npc_party,
    SetDoorState: _handle_set_door_state,
    SetTrapState: _handle_set_trap_state,
    SetHiddenState: _hidden._handle_set_hidden_state,
    IncrementFlag: _handle_increment_flag,
    ResolveArea: _handle_resolve_area,
    IdentifyItem: _handle_identify_item,
    PlaceParty: _handle_place_party,
    AdvanceTime: _handle_advance_time,
    RollDice: _handle_roll_dice,
    RollFlag: _handle_roll_flag,
    ActivateQuest: _handle_activate_quest,
    RevealObjective: _handle_reveal_objective,
    CompleteObjective: _handle_complete_objective,
    CompleteQuest: _handle_complete_quest,
    FailQuest: _handle_fail_quest,
    EndEncounter: _handle_end_encounter,
    RemoveItem: _handle_remove_item,
    RemoveCoins: _handle_remove_coins,
    SetCarryingTreasure: _handle_set_carrying_treasure,
    AddMember: _handle_add_member,
    RemoveMember: _handle_remove_member,
    DamageMember: _handle_damage_member,
    HealMember: _handle_heal_member,
    ApplyHazard: _handle_apply_hazard,
    LiftModifier: _handle_lift_modifier,
    SetMemberCondition: _handle_set_member_condition,
    ClearMemberCondition: _handle_clear_member_condition,
    GrantValuable: _handle_grant_valuable,
    SetGroupMorale: _handle_set_group_morale,
    **_control._HANDLERS,
    **_peril._HANDLERS,
}


# `osrlib.crawl.views` imports this module, so this module imports it last, once every name here exists.
# `GameSession.view` builds a view through it when it runs. Its annotations read the view types through it when
# something asks for the signature.
import osrlib.crawl.views  # noqa: E402

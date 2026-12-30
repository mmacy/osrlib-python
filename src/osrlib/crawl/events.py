"""The crawl event catalog: typed records of everything a session does.

Every command you run through
[`GameSession.execute`][osrlib.crawl.session.GameSession.execute] comes back with a
[`CommandResult`][osrlib.crawl.commands.CommandResult] whose `events` tuple contains
instances of the classes here and of the kernel classes in
[`osrlib.core.events`][osrlib.core.events]. Read them in order. Each event's `visibility`
specifies whether the players may see it or only the referee may. Before you show an event to a
player, pass it to [`player_copy`][osrlib.crawl.events.player_copy], which leaves out the
referee-only ones and blanks the authored ids that a player event can contain. Turn each one into a line with
[`format_message`][osrlib.messages.format_message] or with a renderer of your own that
switches on the event's `code`. The session also appends the same objects to
`GameSession.event_log`, and [`save_game`][osrlib.persistence.save_game] writes that log
into a save.

Every event has a `code`, an `event_type`, and a `visibility`:

- The code identifies what happened, like `exploration.door.opened`: two or more snake_case
  parts separated by dots, where the first is the part of the rules the event comes from. A
  renderer picks its message by the code.
- The event type identifies the class in serialized form, so a stored event rebuilds into the
  right class.
- The visibility is who may see the event. `player` is for what the players learn.
  `referee` is for the rolls and bookkeeping the referee keeps hidden from them, like a
  detection die or a wandering-monster check.

A class that can report more than one outcome lists all its codes in `allowed_codes`,
and each instance has one of them.

An event never contains English prose written by the engine. It contains facts and a
code, so you can translate the line, and a narrator can write a different line from the
same facts. The exception is a `narrative` field, which contains text the adventure's
author wrote.

[`CRAWL_EVENT_CLASSES`][osrlib.crawl.events.CRAWL_EVENT_CLASSES] lists the classes in
this module, and [`ALL_EVENT_CLASSES`][osrlib.crawl.events.ALL_EVENT_CLASSES] puts the
kernel classes in front of them. [`AnyEvent`][osrlib.crawl.events.AnyEvent] is the union
of every event class, for type hints and JSON Schema.
[`parse_any_event`][osrlib.crawl.events.parse_any_event] turns a serialized record back
into an event, and [`player_copy`][osrlib.crawl.events.player_copy] returns the copy of an
event that you send to the players.

Typical usage:

```python
from osrlib.core.alignment import Alignment
from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
from osrlib.core.rng import RngStreams
from osrlib.core.ruleset import Ruleset
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import EnterDungeon, MoveParty
from osrlib.crawl.dungeon import Direction, DungeonSpec, Edge, EdgeKind, LevelSpec
from osrlib.crawl.events import player_copy
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.messages import format_message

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
session = GameSession.new(Party(members=[hero]), adventure, seed=7)
session.execute(EnterDungeon(dungeon_id="crypt"))

result = session.execute(MoveParty(direction=Direction.EAST))
print([event.code for event in result.events])
# ['exploration.party.moved']
table = [format_message(copy) for event in result.events if (copy := player_copy(event)) is not None]
print(table)
# ['The party moves to (1, 0), facing east.']
```
"""

from collections import Counter
from collections.abc import Mapping
from functools import cache
from operator import not_
from typing import Annotated, Any, ClassVar, Literal, Union, overload

from pydantic import (
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    ValidationInfo,
    field_validator,
    model_serializer,
    model_validator,
)

from osrlib.core.character import AbilityScoreRolls
from osrlib.core.effects import ModifierSpec
from osrlib.core.events import (
    KERNEL_EVENT_CLASSES,
    AttackRolledEvent,
    ConditionGainedEvent,
    ConditionRemovedEvent,
    Event,
    InitiativeRolledEvent,
    LevelDrainedEvent,
    MagicDispelledEvent,
    SavingThrowRolledEvent,
    SpellCastEvent,
    UndeadTurnedEvent,
    Visibility,
    _classes_by_type,
    _parse_record,
)
from osrlib.core.frozen import FrozenMap, _Model
from osrlib.core.items import Coins
from osrlib.core.monsters import _regular_plural
from osrlib.core.tactical import Square
from osrlib.crawl.party import LoyaltyCheckCause, MemberKind, MemberLeaveReason, _own_controller

__all__ = [
    "ALL_EVENT_CLASSES",
    "AdventureCompletedEvent",
    "AdventureLeftEvent",
    "AdventureResumedEvent",
    "AdventureXpAwardEvent",
    "AnyEvent",
    "ApplicantFound",
    "ApplicantsFoundEvent",
    "BattleEndedEvent",
    "BattleRoundEvent",
    "BattleStartedEvent",
    "BattlefieldSetEvent",
    "BearingsFoundEvent",
    "CRAWL_EVENT_CLASSES",
    "CarryingTreasureSetEvent",
    "CharacterLeveledUpEvent",
    "ClassChosenEvent",
    "CoinsExchangedEvent",
    "CombatantLeftEvent",
    "CombatantMovedEvent",
    "CombatantBlockedEvent",
    "CombatantFacedEvent",
    "CombatantPlacedEvent",
    "CommandHeldEvent",
    "ControlChangedEvent",
    "CourseRolledEvent",
    "EncounterCheckEvent",
    "CurseRevealedEvent",
    "DawnDuskEvent",
    "DeclarationDroppedEvent",
    "DetectionRolledEvent",
    "DiceRolledEvent",
    "DoorEvent",
    "EncounterEndedEvent",
    "EncounterGroupJoinedEvent",
    "EncounterRoundPassedEvent",
    "EncounterStartedEvent",
    "EvasionEvent",
    "EvasionRolledEvent",
    "ExhaustionEvent",
    "FallenStruckEvent",
    "FatigueEvent",
    "FeatureUsedEvent",
    "FlagSetEvent",
    "FlightEvent",
    "FlightRolledEvent",
    "ForagingEvent",
    "GameOverEvent",
    "GroupMoraleSetEvent",
    "GroupApproachedEvent",
    "GroupMovedEvent",
    "HazardAppliedEvent",
    "HealingPurchasedEvent",
    "HexEnteredEvent",
    "HexReachedEvent",
    "HiddenStateSetEvent",
    "HideAttemptedEvent",
    "HitEffectDueEvent",
    "HoardGeneratedEvent",
    "IllWillChangedEvent",
    "ItemAcquiredEvent",
    "ItemConsumedEvent",
    "ItemIdentifiedEvent",
    "ItemReadiedEvent",
    "ItemUsedEvent",
    "ItemsDroppedEvent",
    "ItemsGivenEvent",
    "ItemsLeftBehindEvent",
    "ItemsRemovedEvent",
    "ItemsTakenEvent",
    "JointSpellEvent",
    "LastingModifierEvent",
    "JournalEntryAddedEvent",
    "LightEvent",
    "ListenedEvent",
    "LocationEnteredEvent",
    "LootDroppedEvent",
    "LoyaltyChangedEvent",
    "MarchEndedEvent",
    "MemberAddedEvent",
    "MemberMovedEvent",
    "MemberKindChangedEvent",
    "MemberRemovedEvent",
    "MemberWithdrewEvent",
    "MonsterDefeatedEvent",
    "MonsterEscapedEvent",
    "MonsterDisintegratedEvent",
    "MonsterRevealedEvent",
    "MonsterFledEvent",
    "MonstersLeftBehindEvent",
    "MonstersSpawnedEvent",
    "NoteRecordedEvent",
    "NpcPartySpawnedEvent",
    "ObjectiveCompletedEvent",
    "ObjectiveRevealedEvent",
    "OfferAnsweredEvent",
    "PartyColumnsSetEvent",
    "PartyLineMovedEvent",
    "PartyMovedEvent",
    "PartyRanksChangedEvent",
    "PartyReorderedEvent",
    "ProvisionsEvent",
    "PursuitEvent",
    "QuestActivatedEvent",
    "QuestCompletedEvent",
    "QuestFailedEvent",
    "RecruitRolledEvent",
    "ReputationChangedEvent",
    "RestEndedEvent",
    "RestOwedEvent",
    "RestedEvent",
    "RetainerHiredEvent",
    "RetainerPaidEvent",
    "RetainerSetEvent",
    "RetainersSettledEvent",
    "SearchCompletedEvent",
    "SearchFind",
    "SleeperWokenEvent",
    "SpellDeclaredEvent",
    "StanceChangedEvent",
    "SurpriseRolledEvent",
    "TacticalRoundEvent",
    "TacticalInitiativeRolledEvent",
    "TacticalTurnEvent",
    "TreasureShareDueEvent",
    "TimeAdvancedEvent",
    "TimeElapsedEvent",
    "TrapEvent",
    "TrapStateSetEvent",
    "ParleyAnsweredEvent",
    "ParleyUnansweredEvent",
    "AreaResolvedEvent",
    "TreasureSoldEvent",
    "TriggerFiredEvent",
    "WagePaidEvent",
    "WanderingCheckEvent",
    "XpAwardedEvent",
    "parse_any_event",
    "player_copy",
]


class PartyMovedEvent(Event):
    """The party moved a cell or turned in place, with its new cell and facing.

    Emitted by [`MoveParty`][osrlib.crawl.commands.MoveParty] with the cell it
    stepped into, and by [`TurnParty`][osrlib.crawl.commands.TurnParty] with the
    unchanged cell and the new facing. Redraw a first-person view from this event.

    Two moves that leave the party's cell work differently:

    - A `MoveParty` through a passage, a [`TransitionSpec`][osrlib.crawl.dungeon.TransitionSpec]
      that the party walks through, emits it with the cell the party arrives on. When the
      passage leads to another level, this event comes after that level's
      [`LocationEnteredEvent`][osrlib.crawl.events.LocationEnteredEvent].
    - A [`UseStairs`][osrlib.crawl.commands.UseStairs] to another cell of the same level
      emits it only when the gate on the stairs has success text. The event is for the
      landing cell, and its `narrative` contains the text.
    - A [`PlaceParty`][osrlib.crawl.commands.PlaceParty] to a cell of the level the party is on
      emits it with the code `exploration.party.placed`, that cell, and the placement's facing. The
      cell needn't be next to the one the party left, so don't animate it as a step. An authored
      teleport is a `PlaceParty` in a trigger's consequences, so this event can follow a step's
      `exploration.party.moved` in one `MoveParty` result.

    A step that a wall, a closed door, or the edge of the map blocks emits no event. The
    session refuses the command with the rejection code `exploration.move.blocked`, and
    nothing in the game changes.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {"exploration.party.moved", "exploration.party.turned", "exploration.party.placed"}
    )
    """`exploration.party.moved` for a step into a new cell, `exploration.party.turned` for a
    turn on the spot, and `exploration.party.placed` for a referee's placement on the same level, which can put the
    party on any cell of the level, not only one next to where it stood."""

    event_type: Literal["party_moved"] = "party_moved"
    """The event type, `party_moved`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party knows where it stands."""
    x: int
    """The column the party is in after the step or turn, counting from zero at the level's west edge."""
    y: int
    """The row the party is in after the step or turn, counting from zero at the level's north edge."""
    facing: str
    """The direction the party now faces, as the lowercase value of a
    [`Direction`][osrlib.crawl.dungeon.Direction] (`"north"`, `"east"`, `"south"`, `"west"`). After
    a step, the party faces the way it went, so this changes on a step as well as on a turn. After
    a step through a passage, the party faces the way the adventure's author set for the passage's
    far side."""
    narrative: str | None = None
    """The success text the adventure's author wrote on the gate of a transition that took the party to
    another cell of the same level, or `None`.

    For a transition to another level, the text is on the
    [`LocationEnteredEvent`][osrlib.crawl.events.LocationEnteredEvent] instead.
    [`format_message`][osrlib.messages.format_message] adds it after the line it builds from the
    code."""


class PartyReorderedEvent(Event):
    """The party has a new marching order.

    Emitted by [`ReorderParty`][osrlib.crawl.commands.ReorderParty]. Marching order is the order
    the members walk in, front first, so redraw the party on screen in this order when the event
    arrives. A member who withdraws or retreats in a battle also changes the order, and that change
    arrives as a [`MemberWithdrewEvent`][osrlib.crawl.events.MemberWithdrewEvent] instead.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"exploration.party.reordered"})
    """The only message code this event uses."""

    event_type: Literal["party_reordered"] = "party_reordered"
    """The event type, `party_reordered`, which identifies this class in serialized form."""
    code: str = "exploration.party.reordered"
    """The message code, always `exploration.party.reordered`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the players chose the order."""
    order: tuple[str, ...]
    """Every member's id in the new marching order, front first, the same list the command
    gave."""


class PartyColumnsSetEvent(Event):
    """The party chose how many members it stands side by side, at most.

    Emitted by [`SetPartyColumns`][osrlib.crawl.commands.SetPartyColumns]. The setting is
    [`Party.columns`][osrlib.crawl.party.Party.columns]. Nobody moves when it changes, because the command is sent
    outside an encounter, where the ranks are only the marching order cut into rows.
    [`PlayerView.party_columns`][osrlib.crawl.views.PlayerView.party_columns] shows the setting after it, and
    [`PlayerView.rank_width`][osrlib.crawl.views.PlayerView.rank_width] shows the width of each rank once an
    encounter opens.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"exploration.party.columns_set"})
    """The only message code this event uses."""

    event_type: Literal["party_columns_set"] = "party_columns_set"
    """The event type, `party_columns_set`, which identifies this class in serialized form."""
    code: str = "exploration.party.columns_set"
    """The message code, always `exploration.party.columns_set`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the players chose the formation."""
    columns: int | None
    """The new setting: how many members stand side by side at most, or `None` for as many as the space allows. It's
    the number the command gave."""


class LocationEnteredEvent(Event):
    """The party crossed into a new area, level, dungeon, or town, or came out on the road.

    An area is a room or other region of a level that the adventure's author keyed with
    content. The session emits the event whenever the party's location changes at one of
    those scales, or it leaves a town or a dungeon for the road on a setting's map:

    - [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] reports a dungeon entry.
    - [`UseStairs`][osrlib.crawl.commands.UseStairs], a passage crossed with
      [`MoveParty`][osrlib.crawl.commands.MoveParty], and a trap that moves the party
      report a level entry when they change the level, or a dungeon entry when they change
      the dungeon.
    - Each of those also reports an area entry when the cell the party arrives on is in
      an area, and so does a `MoveParty` step into a different area.
    - [`TravelToTown`][osrlib.crawl.commands.TravelToTown] reports a town entry.
    - [`PlaceParty`][osrlib.crawl.commands.PlaceParty] reports entry into a different town, dungeon, level,
      or area. It reports a wilderness entry when moving the party from town or a dungeon to a hex.
    - On a setting's map, [`EnterTown`][osrlib.crawl.commands.EnterTown] reports a town entry, and
      [`SetOut`][osrlib.crawl.commands.SetOut] and [`LeaveDungeon`][osrlib.crawl.commands.LeaveDungeon] report that the
      party is in the wilderness.

    Which fields are filled depends on the scale, because an area id is unique only
    within its level. An area entry has the area, its level number, and its dungeon. A
    level or dungeon entry has the dungeon in `location_id` and the level number beside
    it. Town and wilderness entries have no dungeon coordinates. A level or dungeon entry also records how the party got
    there, in `via` and, for a transition it took, `transition_ref`, so you can tell from
    the event alone whether the party climbed or descended. Use the event to
    change the screen's header, and read the text the party can see from
    [`GameSession.view`][osrlib.crawl.session.GameSession.view].
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"exploration.location.entered"})
    """The only message code this event uses."""

    event_type: Literal["location_entered"] = "location_entered"
    """The event type, `location_entered`, which identifies this class in serialized form."""
    code: str = "exploration.location.entered"
    """The message code, always `exploration.location.entered`. The scale is in `location_kind`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: arriving somewhere is the first thing the players are told."""
    location_kind: str
    """The kind of place the party entered. One of `"area"`, `"level"`, `"dungeon"`, `"town"`, or `"wilderness"`."""
    location_id: str
    """The area ID for an area or the dungeon ID for a level or dungeon.

    On a map, expect [`SettingTown.id`][osrlib.crawl.adventure.SettingTown.id] for a town and
    [`Setting.id`][osrlib.crawl.adventure.Setting.id] for the wilderness. Without a map the town ID is `"town"`.
    """
    display_name: str = ""
    """The place name to show players, with spaces trimmed from both ends.

    A wilderness entry gives the setting name. A town entry gives
    [`TownSpec.name`][osrlib.crawl.adventure.TownSpec.name], such as `"Startingdale"`. A level or dungeon entry
    gives [`DungeonSpec.name`][osrlib.crawl.dungeon.DungeonSpec.name], such as `"The Old Crypt"`.
    The player view shows the town and dungeon names in
    [`PlayerView.town_name`][osrlib.crawl.views.PlayerView.town_name] and
    [`PlayerView.dungeons`][osrlib.crawl.views.PlayerView.dungeons]. It's empty on an area entry, for
    a dungeon whose author gave it no name, and on an event loaded from a save written before the field
    existed."""
    area_name: str = ""
    """On an area entry, the area's [`AreaSpec.name`][osrlib.crawl.dungeon.AreaSpec.name], such as `"Guard room"`,
    without the spaces at either end. The player view shows the same name in
    [`EnteredAreaView.name`][osrlib.crawl.views.EnteredAreaView.name] from the moment the party walks a cell of the
    area, which is the moment of this event. It's empty on the other entries, for an area whose author gave it no
    name, and on an event written by osrlib 2.18.0 or earlier. `display_name` stays empty on an area entry."""
    level_number: int | None = None
    """The level the party is on, for area, level, and dungeon entries, and `None` for town."""
    dungeon_id: str | None = None
    """The dungeon the area belongs to, filled on area entries only. On level and dungeon entries,
    `location_id` is already the dungeon id."""
    narrative: str | None = None
    """The success text the adventure's author wrote on the gate the party passed, or `None` when
    there was no gate or no text. A gate is a condition the author puts on a door or a transition,
    like a key the party must have. The author wrote this text, not the engine, and
    [`format_message`][osrlib.messages.format_message] adds it after the line it builds from the
    code. A transition to another cell of the same level enters no new level, so its gate's text is
    on the [`PartyMovedEvent`][osrlib.crawl.events.PartyMovedEvent] for the landing cell instead."""
    via: str | None = None
    """How the party got there, on level and dungeon entries: the kind of the transition it took
    (`"stairs_down"`, `"stairs_up"`, `"trapdoor"`, or `"chute"`), `"passage"` for a passage it
    walked through with [`MoveParty`][osrlib.crawl.commands.MoveParty], `"trap"` for a trap that
    moved the party, like a chute, `"entrance"` for
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon], and `"placed"` for
    [`PlaceParty`][osrlib.crawl.commands.PlaceParty]. It is `None` on area and town entries, and on
    an event loaded from a save written before the field existed."""
    transition_ref: str | None = None
    """The cell of the authored transition the party took, as
    [`cell_ref`][osrlib.crawl.dungeon.cell_ref] gives it, so you can find the
    [`TransitionSpec`][osrlib.crawl.dungeon.TransitionSpec] and the gate on it. Filled on a level or
    dungeon entry made through [`UseStairs`][osrlib.crawl.commands.UseStairs] or through a passage,
    `None` otherwise. For a passage crossing, it refers to the passage's cell. That cell can also have
    stairs, and passages on its other sides, so find the passage with
    [`LevelSpec.passage_at`][osrlib.crawl.dungeon.LevelSpec.passage_at] and the `direction` of the
    [`MoveParty`][osrlib.crawl.commands.MoveParty] that crossed it."""


class DoorEvent(Event):
    """A door changed state or the party learned something about it. The event gives its cell and side.

    Emitted by the door commands,
    [`OpenDoor`][osrlib.crawl.commands.OpenDoor],
    [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction] with a door action in a tactical battle, a
    monster opening a door in a tactical battle,
    [`CloseDoor`][osrlib.crawl.commands.CloseDoor],
    [`ForceDoor`][osrlib.crawl.commands.ForceDoor],
    [`PickLock`][osrlib.crawl.commands.PickLock], and
    [`WedgeDoor`][osrlib.crawl.commands.WedgeDoor], and by a [`CastSpell`][osrlib.crawl.commands.CastSpell] or a
    scroll read of *knock*, *hold portal*, or *wizard lock* at a door. A door the party opened swings shut
    once the party walks away from it, unless it's wedged, so a command that moves the
    party, like [`MoveParty`][osrlib.crawl.commands.MoveParty],
    [`UseStairs`][osrlib.crawl.commands.UseStairs], or
    [`TravelToTown`][osrlib.crawl.commands.TravelToTown], can emit it too. A referee's
    [`SetDoorState`][osrlib.crawl.commands.SetDoorState] emits it at referee visibility
    when it opens or closes a door, or places or removes a hold or a wizard lock, because the party didn't see that
    happen.

    A door belongs to the edge between two cells, so you can refer to the same door from
    either side. Redraw the door from `x`, `y`, and `direction` rather than keeping your
    own record of which door is which.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {
            "exploration.door.opened",
            "exploration.door.closed",
            "exploration.door.forced",
            "exploration.door.stuck",
            "exploration.door.locked",
            "exploration.door.wedged",
            "exploration.door.swung_shut",
            "exploration.door.unlocked",
            "exploration.door.not_locked",
            "exploration.door.pick_failed",
            "exploration.door.knocked",
            "exploration.door.held",
            "exploration.door.hold_broken",
            "exploration.door.hold_ended",
            "exploration.door.wizard_locked",
            "exploration.door.wizard_lock_passed",
            "exploration.door.wizard_lock_lifted",
            "exploration.door.wizard_lock_dispelled",
        }
    )
    """`exploration.door.opened` and `.closed` for the plain cases, `.forced` for a door shouldered open and `.stuck`
    for a door that stuck or resisted forcing. A first attempt blocked by a lock reports `.locked`.
    A lock picked or opened by a key gives `.unlocked`, a pick that left the lock shut gives `.pick_failed`,
    `.not_locked` for a thief's pick that found the door has no lock, `.wedged` for a door spiked in place, and
    `.swung_shut` for a door the party opened closing behind it.

    The door spells have their own codes: `.knocked` for a door a *knock* opened, `.held` for a *hold portal* cast on
    it, `.wizard_locked` for a *wizard lock* cast on it, `.wizard_lock_passed` for a member who passed a wizard lock
    while opening the door, and `.hold_broken` for a member who forced a held door open, or, at referee visibility, a
    pursuer who broke the hold on the door the party fled through with
    [`Evade.through`][osrlib.crawl.commands.Evade.through]. A referee's `SetDoorState`
    emits `.held` and `.wizard_locked` when it places a hold or a wizard lock, and `.hold_ended` and
    `.wizard_lock_lifted` when it removes one. A hold that runs out, or that a *dispel magic* ends, reports
    `.hold_ended`, and a wizard lock that a *dispel magic* ends reports `.wizard_lock_dispelled`. Each is a player
    event when the party knew of the hold or the lock, and a referee event otherwise. A hold that ran out while the
    party was in another adventure, which [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure] reports, is
    always a referee event."""

    event_type: Literal["door"] = "door"
    """The event type, `door`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility, except on an event from the referee's `SetDoorState`, on a pursuer's `.hold_broken`, on a hold
    that the party didn't know of or that ran out while the party was in another adventure, and on a door a monster
    opens in a tactical battle where the party sees neither the monster nor a square beside the door, which are
    referee."""
    x: int
    """The column of the cell the door is named from. For a door command it's the party's cell,
    for `SetDoorState` it's the cell given in the command, and for a door swinging shut it's the cell
    on the door's south or east side. For a tactical battle's door action it's the cell under the member's square,
    and for a door a monster opens in a tactical battle it's the cell the field's door record names."""
    y: int
    """The row of the cell the door is named from, chosen the same way as `x`."""
    direction: str
    """Which side of that cell the door is on, as a lowercase
    [`Direction`][osrlib.crawl.dungeon.Direction] value."""
    character_id: str | None = None
    """The member who forced the door, found a lock when forcing it, failed to force it, tried to pick a lock,
    who unlocked it with its key, who cast the spell at it, who passed its wizard lock, or who broke its hold. On a
    referee `.hold_broken` from a chase, it's the id of the monster or NPC adventurer who broke the hold. On an
    `.opened` or `.closed` from a tactical battle's door action, it's the member who opened or closed the door.
    `None` for the other codes, where the party acts as one or nobody acts, and for a door a monster opens."""
    dungeon_id: str | None = None
    """The id of the dungeon the door is in, on an event that can happen where the party isn't: a `.hold_ended` for a
    hold that ran out. `None` on every other event, whose door is on the party's level, and on an event from a save
    written before the field existed."""
    level_number: int | None = None
    """The number of the level the door is on, set and `None` as `dungeon_id` is."""
    narrative: str | None = None
    """The success text the author wrote on the door's gate, when opening the door passed one, on an `.opened`,
    `.forced`, `.knocked`, or `.hold_broken` event, or
    `None`. The author wrote this text, not the engine, and
    [`format_message`][osrlib.messages.format_message] adds it after the line it builds from the
    code."""


class ListenedEvent(Event):
    """Someone listened at a door, and either heard something or heard nothing.

    Emitted by [`ListenAtDoor`][osrlib.crawl.commands.ListenAtDoor], after the
    referee-visibility [`DetectionRolledEvent`][osrlib.crawl.events.DetectionRolledEvent]
    that reports the die.

    `exploration.listen.heard` means the listener heard monsters in the area past the
    door. When the party later meets those monsters, it can't be surprised.

    `exploration.listen.silent` gives the party no information about what is there. Undead
    make no noise, and the session rolls the die whether or not anything is on the other
    side. Show it as "nothing heard", not as a sign that the way is clear.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"exploration.listen.heard", "exploration.listen.silent"})
    """`exploration.listen.heard` when noise came through, `exploration.listen.silent` when
    none did."""

    event_type: Literal["listened"] = "listened"
    """The event type, `listened`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: what a character heard is theirs to know, while the die behind it is
    not."""
    character_id: str
    """The member who listened."""
    direction: str
    """The side of the party's cell that was listened at, as a lowercase
    [`Direction`][osrlib.crawl.dungeon.Direction] value."""


class DetectionRolledEvent(Event):
    """A hidden die roll for a search, a listen, a thief skill, or a trap's chance to spring.

    Emitted by [`Search`][osrlib.crawl.commands.Search],
    [`ListenAtDoor`][osrlib.crawl.commands.ListenAtDoor],
    [`PickLock`][osrlib.crawl.commands.PickLock],
    [`InspectTreasure`][osrlib.crawl.commands.InspectTreasure], and
    [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap], ahead of any
    player-visible result, and whenever a trap gets its chance to spring.
    [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] emits it for a thief's
    hide in shadows roll when a `hide` resolves, and for the move silently roll when a
    back-stab from hiding comes up.

    The session rolls the die for a search or a listen whether or not there's anything to
    find, so a failed roll and an empty cell look the same to the players. That is why this
    event has referee visibility: showing it to players would tell them whether the roll
    failed. A referee front end, or an LLM running the game, reads it to know what happened.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"exploration.detection.rolled"})
    """The only message code this event uses."""

    event_type: Literal["detection_rolled"] = "detection_rolled"
    """The event type, `detection_rolled`, which identifies this class in serialized form."""
    code: str = "exploration.detection.rolled"
    """The message code, always `exploration.detection.rolled`."""
    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: the roll is the part the referee keeps hidden from the players."""
    character_id: str | None = None
    """The member who rolled, or `None` for a check that isn't a member's, like a trap's chance to
    go off."""
    kind: str
    """What was being checked: `"listening"`, one of the search kinds
    (`"secret_doors"`, `"room_traps"`, `"construction"`), `"open_locks"`, `"treasure_traps"`,
    `"hide_in_shadows"`, `"move_silently"`, or `"trap_spring"` for a trap's chance to fire."""
    chance: int
    """The number the roll had to come in at or under. The listening, search, and trap-spring
    kinds are X-in-6 chances rolled on a d6. The thief skills `open_locks`, `treasure_traps`,
    `hide_in_shadows`, and `move_silently` are percentages rolled on d100. The default message
    from [`format_message`][osrlib.messages.format_message] gives a percentage as one, like
    `38 vs 45%`, and an X-in-6 chance as one, like `1 vs 2-in-6`."""
    roll: int | None = None
    """What came up, or `None` when the chance was zero and no die was rolled, as for a character
    with no chance at all of noticing construction tricks."""
    passed: bool
    """Whether the check succeeded. From the player's side, a failed check and a cell with nothing
    in it look the same."""


class SearchFind(_Model):
    """One thing a search found, as the players may learn it.

    You get these from [`SearchCompletedEvent.finds`][osrlib.crawl.events.SearchCompletedEvent.finds]. Each find
    matches the entry of [`SearchCompletedEvent.found`][osrlib.crawl.events.SearchCompletedEvent.found] at
    the same position, with the authored id that the entry ends in replaced by an opaque handle.
    """

    model_config = ConfigDict(frozen=True)

    kind: str
    """What was found: `"secret_door"`, `"room_trap"`, `"construction"`, `"treasure_cache"` for a hidden cache, or
    `"transition"` for a hidden transition."""
    direction: str | None = None
    """The side of the searched cell the find is on, as a [`Direction`][osrlib.crawl.dungeon.Direction] value: the
    secret door's side for a secret door, the door's side for a room trap found through a door or the side the party
    looked across for one found on the threshold, and the passage's side for a hidden passage. `None` for a room trap
    in the searched area, a construction trick, a cache, and a hidden stairs, trapdoor, or chute."""
    area_handle: str | None = None
    """The `area:` handle of a room trap's area, the value of
    [`TrapEvent.area_handle`][osrlib.crawl.events.TrapEvent.area_handle] on the matching `exploration.trap.found`
    event, and of [`EnteredAreaView.handle`][osrlib.crawl.views.EnteredAreaView.handle] once the party has entered
    the area. `None` for every other kind."""
    feature_id: str | None = None
    """The `feature:` handle of a construction trick, the
    [`MapFeatureView.id`][osrlib.crawl.views.MapFeatureView.id] under which the player view lists the trick, and the
    same value as the matching entry of
    [`SearchCompletedEvent.feature_ids`][osrlib.crawl.events.SearchCompletedEvent.feature_ids], or of a hidden cache,
    the [`MapFeatureView.id`][osrlib.crawl.views.MapFeatureView.id] under which the player view lists the cache from
    then on. `None` for every other kind."""
    transition_kind: str | None = None
    """The kind of a hidden transition the search found, as its
    [`TransitionView.kind`][osrlib.crawl.views.TransitionView.kind] in the player view: `"stairs_up"`,
    `"stairs_down"`, `"trapdoor"`, `"chute"`, or `"passage"`. `None` for every other kind of find. An event recorded
    by osrlib 2.17.0 or earlier has it `None`."""


class SearchCompletedEvent(Event):
    """A search of the party's cell finished, with whatever it turned up.

    Emitted by [`Search`][osrlib.crawl.commands.Search], after the referee-visibility
    [`DetectionRolledEvent`][osrlib.crawl.events.DetectionRolledEvent] that reports the
    die. [`InspectTreasure`][osrlib.crawl.commands.InspectTreasure] emits it with
    `exploration.search.nothing` when the thief finds no trap. When the thief finds a trap,
    the session emits a [`TrapEvent`][osrlib.crawl.events.TrapEvent] instead.

    An empty result means the searcher found nothing, which doesn't mean nothing is
    there. Each character gets one attempt per cell per kind of search, so another
    character may still find it.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"exploration.search.found", "exploration.search.nothing"})
    """`exploration.search.found` when `found` is non-empty, `exploration.search.nothing`
    otherwise."""

    event_type: Literal["search_completed"] = "search_completed"
    """The event type, `search_completed`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: what the search turned up is the party's to act on."""
    character_id: str
    """The member who searched."""
    kind: str
    """What was searched for: `"secret_doors"`, `"room_traps"`, `"construction"`, or
    `"treasure_traps"` for a treasure feature inspected by a thief."""
    found: tuple[str, ...] = ()
    """What turned up, as references like `"secret_door:north"`, `"room_trap:<area id>"`,
    `"construction:<feature id>"`, `"treasure_cache:<feature id>"` for a hidden cache, or `"transition:<kind>"` for a
    hidden transition, with the side added for a passage, such as `"transition:passage:east"`, and empty when nothing
    did. A room trap found through a door or on the threshold from the searched cell has that side's direction in a
    third segment,
    `"room_trap:<area id>:<direction>"`, and one found inside the searched area has none. A found
    secret door becomes an ordinary door the party can see and use, and a found room trap no longer
    springs on the party."""
    feature_ids: tuple[str, ...] = ()
    """The `feature:` handles of the construction tricks the search found, in the order of their
    `"construction:<feature id>"` entries in `found`, and empty when it found none. Each is the
    [`MapFeatureView.id`][osrlib.crawl.views.MapFeatureView.id] under which the player view lists the
    trick from the view built after this command, so you can tell which listed feature the search
    revealed without reading the authored id in `found`."""
    finds: tuple[SearchFind, ...] = ()
    """What turned up, as `found` lists it, one [`SearchFind`][osrlib.crawl.events.SearchFind] for each entry in
    the same order, with each authored id replaced by an opaque handle. Read this field rather than `found` in a
    client that shows the search to players: a find's `kind` says what was found, `direction` says which door, and
    `area_handle` or `feature_id` says which area or feature. An event recorded by osrlib 2.14.1 or earlier has
    this field empty."""


class TrapEvent(Event):
    """A trap sprang, was found, was removed, resisted removal, or was known and didn't spring.

    Emitted by the commands that can set a trap off or look for one:
    [`MoveParty`][osrlib.crawl.commands.MoveParty],
    [`UseStairs`][osrlib.crawl.commands.UseStairs] and
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon], which run the arrival cell's
    entry checks the same way a step does,
    [`OpenDoor`][osrlib.crawl.commands.OpenDoor] and
    [`ForceDoor`][osrlib.crawl.commands.ForceDoor],
    [`Search`][osrlib.crawl.commands.Search],
    [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure],
    [`UseFeature`][osrlib.crawl.commands.UseFeature],
    [`InspectTreasure`][osrlib.crawl.commands.InspectTreasure], and
    [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap]. A trap that
    fires resolves at once, so its saves and damage follow in the same result as
    kernel events.

    A trap the party doesn't know about that fails to fire emits no `TrapEvent`. Its die
    goes only into the referee-visibility
    [`DetectionRolledEvent`][osrlib.crawl.events.DetectionRolledEvent], so to the players
    an uneventful step looks like a step on safe ground.

    What finding a trap does depends on the kind of trap. A found room trap never springs,
    whether the party enters its area or opens one of its doors: the party walks around
    the known pit and stands clear of the known blade, so the engine rolls no die for it
    and emits nothing more. A found treasure trap still gets its spring roll when the
    party takes the treasure with [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure],
    unless a thief has removed it with
    [`RemoveTreasureTrap`][osrlib.crawl.commands.RemoveTreasureTrap], because finding a
    treasure trap doesn't disarm it. That is why `exploration.trap.safe`, a known trap
    getting its chance and not springing, appears only for a trap on a feature.

    A thief who fails to remove a treasure trap springs it, unless
    [`Ruleset.failed_trap_removal_springs`][osrlib.core.ruleset.Ruleset.failed_trap_removal_springs]
    is off. With the flag off, the failure emits `exploration.trap.removal_failed` and the trap
    stays armed and found.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {
            "exploration.trap.sprung",
            "exploration.trap.safe",
            "exploration.trap.found",
            "exploration.trap.removed",
            "exploration.trap.removal_failed",
        }
    )
    """`exploration.trap.sprung` when a trap goes off, `.found` when a search or inspection
    reveals one, `.removed` when a thief disarms one, `.removal_failed` when a thief fails to
    disarm one and it doesn't spring, and `.safe` when a trap the party already knows about got
    its chance and didn't fire, which only a treasure trap does. A failed removal gives
    `.removal_failed` only when
    [`Ruleset.failed_trap_removal_springs`][osrlib.core.ruleset.Ruleset.failed_trap_removal_springs]
    is off. Otherwise the trap springs."""

    event_type: Literal["trap"] = "trap"
    """The event type, `trap`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party feels the trap go off, or sees the one it found."""
    trap_ref: str
    """Which trap this is, as `"<dungeon id>:<level number>:<area or feature id>"`. The session
    stores the same reference in its lists of found, sprung, and removed traps, so a trap that has
    sprung or been removed stays that way until a referee arms it again with
    [`SetTrapState`][osrlib.crawl.commands.SetTrapState].

    The last part is an authored id, which can identify an area the party hasn't entered or a cache that
    the player view lists only under its handle. The player's copy of the event that
    [`player_copy`][osrlib.crawl.events.player_copy] returns has this field empty. Read `area_handle`
    for a room trap and `feature_id` for a treasure trap instead."""
    character_id: str | None = None
    """The member the event is about. For `exploration.trap.sprung` and `exploration.trap.safe`,
    it's the member who set the trap off: the one who forced the door, reached into the cache, worked
    the feature, or tried to remove the trap. For a trap that springs when the party enters its area or opens its
    door with [`OpenDoor`][osrlib.crawl.commands.OpenDoor], it's the first living member in
    marching order. It's set even when the trap hits the whole party. For
    `exploration.trap.removed` and `exploration.trap.removal_failed`, and for a treasure trap
    found with [`InspectTreasure`][osrlib.crawl.commands.InspectTreasure], it's the thief who
    tried. For a room trap found with [`Search`][osrlib.crawl.commands.Search], it's the member
    who searched."""
    direction: str | None = None
    """The side of the party's cell that ties a room trap to this event, a door or an open side, as a
    [`Direction`][osrlib.crawl.dungeon.Direction] value.

    It's set on `exploration.trap.found` for a room trap found through a door, and for one that springs
    on entry found on the cell across an open side or an open door, before the party steps onto it. It's
    also set on `exploration.trap.sprung` for a room trap that sprang when a member opened or forced a door with
    [`OpenDoor`][osrlib.crawl.commands.OpenDoor] or [`ForceDoor`][osrlib.crawl.commands.ForceDoor]. It is
    `None` on a room trap found inside the searched area, on one that sprang when the party entered its
    area, and on every treasure trap. osrlib 2.14.1 and earlier left it `None` on a trap sprung at a
    door."""
    feature_id: str | None = None
    """The `feature:` handle of the treasure cache or the `custom` feature whose trap this is, the
    [`MapFeatureView.id`][osrlib.crawl.views.MapFeatureView.id] under which the player view lists the
    feature, so you can tell which listed feature the event is about without reading the authored id in
    `trap_ref`. It's set on every code for a treasure trap, and `None` for a room trap. The feature
    commands act only on a feature where the party stands, which the player view lists, so the handle
    here is always one the view already shows."""
    area_handle: str | None = None
    """The `area:` handle of the area whose room trap this is, and `None` for a treasure trap.

    It's the [`EnteredAreaView.handle`][osrlib.crawl.views.EnteredAreaView.handle] under which the
    player view lists the area once the party has entered it. A trap found or sprung through a door,
    or found on the threshold, identifies an area the party may not have entered yet, so the view may not
    list the handle until the party walks in. Until then, `direction` states which side of the searched
    cell the trap is beyond. An event recorded by osrlib 2.14.1 or earlier has this field `None`."""
    narrative: str | None = None
    """What the trap's author wrote for the players: the trap's
    [`sprung_text`][osrlib.crawl.dungeon.TrapSpec.sprung_text] on `exploration.trap.sprung`, its
    [`found_text`][osrlib.crawl.dungeon.TrapSpec.found_text] on `exploration.trap.found`, and `None` on every other
    code and where the author wrote none. [`format_message`][osrlib.messages.format_message] adds it after the line it
    builds from the code. An event that osrlib 2.36.0 or earlier wrote has it `None`."""


class FeatureUsedEvent(Event):
    """The party worked a feature: pulled the lever, rang the bell, turned the wheel.

    Emitted by [`UseFeature`][osrlib.crawl.commands.UseFeature] for a `custom` feature with a
    [`FeatureUseSpec`][osrlib.crawl.dungeon.FeatureUseSpec]. When the use's gate takes an item as its toll, an
    [`ItemConsumedEvent`][osrlib.crawl.events.ItemConsumedEvent] comes before this event. When the use has a price, an
    [`ItemsRemovedEvent`][osrlib.crawl.events.ItemsRemovedEvent] for each member who paid part of it does too. When the
    feature has a trap, a [`TrapEvent`][osrlib.crawl.events.TrapEvent] and what the trap did come after the payment and
    before this event, and a member the trap killed still did the act. The turns
    the use takes pass after it, with the turns' usual events.

    The event is the fact that the act happened. What the act does is the adventure's: a trigger on a
    [`FeatureUsedPattern`][osrlib.crawl.triggers.FeatureUsedPattern] matches this event by `dungeon_id`,
    `level_number`, `feature_id`, and, when the pattern names one, `use_id`. An act in town has `None` for the dungeon
    and the level. The players see the event, and
    [`player_copy`][osrlib.crawl.events.player_copy] blanks `feature_id` and `use_id`, the authored ids the player view
    never shows. A client ties the event to the feature and the use it lists by `feature_handle` and `use_handle`.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"exploration.feature.used"})
    """The only message code this event uses."""

    event_type: Literal["feature_used"] = "feature_used"
    """The event type, `feature_used`, which identifies this class in serialized form."""
    code: str = "exploration.feature.used"
    """The message code, always `exploration.feature.used`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the players chose the act and watched it happen."""
    feature_id: str
    """The feature's authored [`FeatureSpec.id`][osrlib.crawl.dungeon.FeatureSpec.id], which a
    [`FeatureUsedPattern`][osrlib.crawl.triggers.FeatureUsedPattern] matches. The player view lists the feature only
    under its handle, so the players' copy that [`player_copy`][osrlib.crawl.events.player_copy] returns has this
    field empty. Read `feature_handle` in a client that shows the event to players."""
    use_id: str = ""
    """The authored [`FeatureUseSpec.id`][osrlib.crawl.dungeon.FeatureUseSpec.id] of the use, which a
    [`FeatureUsedPattern.use_id`][osrlib.crawl.triggers.FeatureUsedPattern.use_id] matches, or an empty string for a
    use with no id. The players' copy has it empty, as it has `feature_id`. An event that osrlib 2.36.0 or earlier
    wrote has it empty too."""
    use_handle: str = ""
    """The use's `use:` handle, the [`FeatureUseView.id`][osrlib.crawl.views.FeatureUseView.id] under which the player
    view lists it. It's empty on an event that osrlib 2.36.0 or earlier wrote."""
    feature_handle: str = ""
    """The feature's `feature:` handle, the [`MapFeatureView.id`][osrlib.crawl.views.MapFeatureView.id] under which
    the player view lists it. The party uses a feature only where it stands, so the view lists the feature under this
    handle before and after the event."""
    dungeon_id: str | None = None
    """The id of the dungeon the feature is in, or `None` for a feature of the town."""
    town_id: str | None = Field(default=None, exclude_if=not_)
    """The [`SettingTown.id`][osrlib.crawl.adventure.SettingTown.id] of the town the feature is in on a setting's map,
    or `None` for a feature of a dungeon and in a game without a map. A serialized event omits it when it's `None`."""
    level_number: int | None = None
    """The number of the level the feature is on, or `None` for a feature of the town."""
    area_id: str | None = None
    """The id of the area that lists the feature, an area the party stands in, or `None` for a feature listed on
    the level itself or in the town. It's the feature's
    [`MapFeatureView.area_id`][osrlib.crawl.views.MapFeatureView.area_id]."""
    character_id: str | None = None
    """The member who acted: the one [`UseFeature.character_id`][osrlib.crawl.commands.UseFeature.character_id] named,
    or the first living member in marching order who could act when it named nobody. A trap on the feature hits them,
    and [`ACTOR_SELECTOR`][osrlib.crawl.triggers.ACTOR_SELECTOR] stands for them in a trigger's consequences. It's
    `None` on an event that osrlib 2.36.0 or earlier wrote."""
    label: str
    """The use's authored [`FeatureUseSpec.label`][osrlib.crawl.dungeon.FeatureUseSpec.label], such as
    `"Pull the lever"`, the text the player view offered for the act."""
    narrative: str | None = None
    """The author's text for the act: the `success` text of the use's gate, a space, and the `success` text of the
    use's own [`narrative`][osrlib.crawl.dungeon.FeatureUseSpec.narrative]. When only one is written, it's that one,
    and when neither is, it's `None`. The author wrote this text, not the engine, and
    [`format_message`][osrlib.messages.format_message] adds it after the line it builds from the code."""


class HazardAppliedEvent(Event):
    """An adventure's hazard struck one or more members of the party: a curse, a gout of flame, a poisoned thorn.

    Emitted by [`ApplyHazard`][osrlib.crawl.commands.ApplyHazard], which an adventure's trigger or a referee sends. The
    hazard resolves at once, so the saves, the damage, the conditions, and the lasting modifiers of every member it
    strikes follow in the same result, as they follow a sprung trap's
    [`TrapEvent`][osrlib.crawl.events.TrapEvent].
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"party.hazard.applied"})
    """The only message code this event uses."""

    event_type: Literal["hazard_applied"] = "hazard_applied"
    """The event type, `hazard_applied`, which identifies this class in serialized form."""
    code: str = "party.hazard.applied"
    """The message code, always `party.hazard.applied`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party feels the hazard, as it feels a trap go off."""
    character_ids: tuple[str, ...]
    """The members the hazard struck, in the order it struck them. A member who saves is among them."""
    narrative: str | None = None
    """What the author wrote for the players in [`ApplyHazard.text`][osrlib.crawl.commands.ApplyHazard.text], such as
    "The idol's eyes flare, and a cold weight settles on your arm.", or `None` when they wrote nothing.
    [`format_message`][osrlib.messages.format_message] adds it after the line it builds from the code."""


class LastingModifierEvent(Event):
    """A lasting bonus or penalty was laid on a member, was lifted, or ran out.

    A trap or an [`ApplyHazard`][osrlib.crawl.commands.ApplyHazard] whose effect has a
    [`LastingModifier`][osrlib.crawl.dungeon.LastingModifier] lays one, and a
    [`LiftModifier`][osrlib.crawl.commands.LiftModifier] lifts it. One with a duration also ends by itself as time
    passes. While a member carries it, [`PlayerView.effects`][osrlib.crawl.views.PlayerView.effects] lists it under the
    same `modifier_handle`.

    Laying a modifier the member already carries replaces it, with one `party.modifier.laid` event and no
    `party.modifier.lifted`. The event for a companion the referee controls has referee visibility, because the players
    don't see what is on that companion's sheet.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {"party.modifier.laid", "party.modifier.lifted", "party.modifier.expired"}
    )
    """`party.modifier.laid` when a hazard lays the modifier, `.lifted` when a `LiftModifier` takes it off, and
    `.expired` when its duration runs out."""

    event_type: Literal["lasting_modifier"] = "lasting_modifier"
    """The event type, `lasting_modifier`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the players know what their characters carry."""
    character_id: str
    """The member who carries the modifier, or carried it."""
    modifier_id: str
    """The authored [`LastingModifier.id`][osrlib.crawl.dungeon.LastingModifier.id]. The players' copy that
    [`player_copy`][osrlib.crawl.events.player_copy] returns has it empty. Read `modifier_handle` in a client that
    shows the event to players."""
    modifier_handle: str
    """The opaque `modifier:` handle of the modifier, the
    [`MemberEffectView.modifier_handle`][osrlib.crawl.views.MemberEffectView.modifier_handle] of its entry in the
    player view. It's the same for every member who carries the modifier and in every view and event of the session."""
    label: str
    """What the author calls it for the players, such as `"The idol's curse"`."""
    modifiers: tuple[ModifierSpec, ...]
    """What it does, or did, such as -2 on `attack_bonus`."""


class ItemAcquiredEvent(Event):
    """Items or coins arrived in a character's inventory.

    Emitted by [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure] once per carrier
    who took a share, by
    [`PurchaseEquipment`][osrlib.crawl.commands.PurchaseEquipment] in town, and by
    the referee's [`GrantItem`][osrlib.crawl.commands.GrantItem],
    [`GrantCoins`][osrlib.crawl.commands.GrantCoins], and [`GrantValuable`][osrlib.crawl.commands.GrantValuable].

    It reports what changed hands, not what the character now carries. Read the
    inventory itself from [`GameSession.view`][osrlib.crawl.session.GameSession.view]
    when you need the full sheet.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"exploration.item.acquired"})
    """The only message code this event uses."""

    event_type: Literal["item_acquired"] = "item_acquired"
    """The event type, `item_acquired`, which identifies this class in serialized form."""
    code: str = "exploration.item.acquired"
    """The message code, always `exploration.item.acquired`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party knows what it picked up."""
    character_id: str
    """The member whose pack the goods went into."""
    item_ids: tuple[str, ...] = ()
    """The catalog ID for each piece of mundane gear and the instance ID for each
    valuable or magic item. The instance ID hides an unidentified item's true nature.

    Each unit has one entry. Buying one lot of six torches and receiving a grant of six torches both
    list `"torch"` six times. Purchases follow the order of the lots in
    [`PurchaseEquipment.item_ids`][osrlib.crawl.commands.PurchaseEquipment.item_ids]. Read `item_quantities`
    for totals by ID."""
    item_quantities: Annotated[Mapping[str, int], FrozenMap] = FrozenMap()
    """How many units of each id in `item_ids` arrived, keyed by the same id, such as
    `{"torch": 6, "magic-item-0003": 1}`. A purchase of one lot of torches gives `{"torch": 6}`, and so does a grant
    of six torches. Every magic item and valuable is one unit of its own id. Word a line from it with `item_names` and
    `item_names_plural`, as in "Wren acquires 6 torches". It's empty when only coins changed hands.

    Purchases before 2.19.0 omit `item_quantities`, so readers infer the shop's lot sizes. Re-saving the game
    with 2.19.0 through 3.2.0 wrote `{}` instead. [`load_game`][osrlib.persistence.load_game] expands each such
    purchase by matching the buyer and ordered IDs to a logged command. On a separate event log,
    [`parse_any_event`][osrlib.crawl.events.parse_any_event] has no command log to compare and leaves
    a re-saved purchase with `{}` listed by lot."""
    coins_gp_value: int = 0
    """The coins acquired, converted to their value in gold pieces, and zero when only items
    changed hands."""
    coins: Coins = Coins()
    """The same coins by denomination, so a client can show the exact amount, and every
    coin of a small amount that `coins_gp_value` rounds down to zero."""
    origin: str | None = None
    """Where the goods came from: `"treasure"` for a share of a haul taken with
    [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure], `"purchase"` for gear bought with
    [`PurchaseEquipment`][osrlib.crawl.commands.PurchaseEquipment], and `"grant"` for a referee's
    [`GrantItem`][osrlib.crawl.commands.GrantItem], [`GrantCoins`][osrlib.crawl.commands.GrantCoins], or
    [`GrantValuable`][osrlib.crawl.commands.GrantValuable].
    Every command that emits this event fills it, so it is `None` only on an event loaded from a save
    written before the field existed."""
    item_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call one of each item in `item_ids`, keyed by the same id, such as
    `{"torch": "torch", "magic-item-0003": "potion", "valuable-0007": "gem"}`. Each name is the name that
    [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] has for that id, so an unidentified magic
    item has its masked name, such as `"potion"` or `"shield with a faint aura"`, and never its true name. The names
    are the ones the party knew when the event happened. A client that replays an event log, or that didn't keep a
    view, can name the items from the event. It's empty on an event from a log written before the field existed."""
    item_names_plural: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call two or more of each item in `item_names`, with the same keys, such as
    `{"torch": "torches", "magic-item-0003": "potions"}`, from
    [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural]. Use it with a count of your
    own."""
    valuable_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """The own name of each gem and piece of jewellery in `item_ids` that has one, keyed by the same id, such as
    `{"valuable-0007": "Prior's chain of office"}`. Each name is the name that
    [`PlayerView.valuable_names`][osrlib.crawl.views.PlayerView.valuable_names] has for that id, so a piece that the
    treasure tables rolled isn't a key, and `item_names` names it by its kind. The member carries the pieces once the
    event has happened, so the view built after the command names them too. Show the name in place of the kind in a
    list. It's empty on an event that lists no such piece, and on an event from a log that osrlib 2.16.0 or earlier
    wrote."""
    valuable_phrases: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call each piece in `valuable_names` in the middle of a sentence, with its article and its case, keyed by
    the same id, such as `{"valuable-0007": "the Prior's chain of office"}`, from
    [`PlayerView.valuable_phrases`][osrlib.crawl.views.PlayerView.valuable_phrases]. Put it in place of the kind in a
    sentence, as in "Wren takes the Prior's chain of office", and use `item_names` for the pieces that aren't keys."""
    valuable_authored_ids: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """The authored id of each gem and piece of jewellery in `item_ids` that has one, keyed by the same instance id,
    such as `{"valuable-0007": "jade_idol"}`. It's the
    [`ValuableInstance.authored_id`][osrlib.core.items.ValuableInstance.authored_id] that the adventure gave the piece
    with [`ValuableSpec.id`][osrlib.crawl.dungeon.ValuableSpec.id] or
    [`GrantValuable.id`][osrlib.crawl.commands.GrantValuable.id], which the player view's inventory also shows. An
    [`ItemAcquiredPattern`][osrlib.crawl.triggers.ItemAcquiredPattern] that names a valuable matches on it, so the
    match depends on the event alone and not on where the piece is by the time the trigger is tested. It's empty on an
    event that lists no such piece, and on an event from a log written before the field existed."""
    payers: tuple[str, ...] = ()
    """The ids of the members whose purses paid for a purchase, when anyone besides the buyer paid. They're in the
    order they were charged: the buyer first, then the rest of the party in marching order, dead members included. A
    companion the referee controls never pays, and a member whose purse paid nothing isn't listed. It's empty when the
    buyer paid alone, when the goods were free or weren't bought, and on an event from a log written before the field
    existed."""
    payments_gp: tuple[int, ...] = ()
    """The shares in `payers` order when every share is a whole number of gold pieces. Empty when any share
    includes a fraction of a gold piece or `payers` is empty."""
    payments_cp: tuple[int, ...] = Field(default=(), exclude_if=not_)
    """The exact amounts in copper pieces in `payers` order. Like `payers`, empty if the buyer paid alone,
    the items were free or the origin wasn't a purchase. Also empty on events from older logs."""

    @model_serializer(mode="wrap")
    def _omit_no_payers(self, handler: SerializerFunctionWrapHandler):
        # Event logs and golden files with no purchase don't change. No return annotation, as `XpAwardedEvent`'s
        # serializer explains.
        dumped = handler(self)
        if not self.payers:
            dumped.pop("payers", None)
            dumped.pop("payments_gp", None)
        return dumped


class ItemConsumedEvent(Event):
    """An item a member carried was used up, like a key a gate takes or an iron spike.

    Emitted when the party passes a gate that requires an item, or a named gem or piece of jewellery, and takes it,
    which can happen on [`OpenDoor`][osrlib.crawl.commands.OpenDoor],
    [`ForceDoor`][osrlib.crawl.commands.ForceDoor],
    [`UseStairs`][osrlib.crawl.commands.UseStairs], and a
    [`MoveParty`][osrlib.crawl.commands.MoveParty] through a passage. A gate is a condition
    the adventure's author puts on a door or a transition. Also emitted by
    [`WedgeDoor`][osrlib.crawl.commands.WedgeDoor] for the iron spike it drives.

    It reports that the item is gone. A potion drunk or a scroll read is an
    [`ItemUsedEvent`][osrlib.crawl.events.ItemUsedEvent] instead.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"exploration.item.consumed"})
    """The only message code this event uses."""

    event_type: Literal["item_consumed"] = "item_consumed"
    """The event type, `item_consumed`, which identifies this class in serialized form."""
    code: str = "exploration.item.consumed"
    """The message code, always `exploration.item.consumed`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party sees what it spent."""
    character_id: str
    """The member whose pack the item came out of."""
    item_id: str
    """What was consumed: the catalog id for mundane gear, and the instance id for
    a magic item, never its template id, so an unidentified item's identity never reaches a
    player-visible event. A gem or piece of jewellery a gate takes is reported by its instance id, as every item
    event lists a valuable."""
    item_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call the item in `item_id`, keyed by that id, such as `{"iron_spikes": "iron spike"}`. Each name is
    the name that [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] has for that id, so an
    unidentified magic item has its masked name, such as `"potion"` or `"shield with a faint aura"`, and never its
    true name. The names are the ones the party knew when the event happened. The item may be the last unit the
    member had, so the view built after the command may not name it. A client that replays an event log, or that
    didn't keep a view, can name the items from the event. It's empty on an event from a log written before the
    field existed."""
    item_names_plural: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call two or more of each item in `item_names`, with the same keys, such as
    `{"iron_spikes": "iron spikes"}`, from
    [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural]. Use it with a count of your
    own."""
    valuable_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """The own name of the gem or piece of jewellery in `item_id`, when a gate took a named one as its toll, keyed by
    its instance id, such as `{"valuable-0007": "The abbot's seal ring"}`. A gate takes a valuable when its
    [`HasItemCondition`][osrlib.crawl.gates.HasItemCondition] names the piece's authored id. The name is the one that
    [`PlayerView.valuable_names`][osrlib.crawl.views.PlayerView.valuable_names] had for that id before the command, and
    no view built after it has the piece. Show the name in place of the kind in a list. It's empty when the event
    reports an item, and on an event from a log written before the field existed."""
    valuable_phrases: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call the piece in `valuable_names` in the middle of a sentence, with its article and its case, keyed by
    the same id, such as `{"valuable-0007": "the abbot's seal ring"}`, from
    [`PlayerView.valuable_phrases`][osrlib.crawl.views.PlayerView.valuable_phrases]. Put it in place of the kind in a
    sentence, as in "Wren gives up the abbot's seal ring"."""


class ItemsDroppedEvent(Event):
    """A party member left items or coins on the ground or scattered them as bait.

    [`DropItems`][osrlib.crawl.commands.DropItems] adds goods to the pile on the current cell or hex.
    [`CarryOn`][osrlib.crawl.commands.CarryOn] does the same for items an unfinished adventure needs
    when the party falls outside town. Use [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure] with
    `feature_id="pile"` to recover them.

    Goods scattered with [`Evade`][osrlib.crawl.commands.Evade] or dropped during a dungeon chase are lost.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"exploration.item.dropped"})
    """The only message code this event uses."""

    event_type: Literal["items_dropped"] = "items_dropped"
    """The event type, `items_dropped`, which identifies this class in serialized form."""
    code: str = "exploration.item.dropped"
    """The message code, always `exploration.item.dropped`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party knows what it let go of."""
    character_id: str
    """The member who dropped them."""
    item_ids: tuple[str, ...] = ()
    """What was dropped, in the same id form the acquisition used: catalog ids for mundane gear,
    instance ids for valuables and magic items."""
    coins_gp_value: int = 0
    """The coins dropped, as their value in gold pieces."""
    coins: Coins = Coins()
    """The same coins by denomination, so a client can show the exact amount, and every
    coin of a small amount that `coins_gp_value` rounds down to zero."""
    item_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call one of each item in `item_ids`, keyed by the same id, such as
    `{"torch": "torch", "magic-item-0003": "potion"}`. Each name is the name that
    [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] has for that id, so an unidentified magic
    item has its masked name, such as `"potion"` or `"shield with a faint aura"`, and never its true name. The names
    are the ones the party knew when the event happened. A drop made while fleeing leaves the goods on the trail, so
    no view built after the command names them. A client that replays an event log, or that didn't keep a view, can
    name the items from the event. It's empty on an event from a log written before the field existed."""
    item_names_plural: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call two or more of each item in `item_names`, with the same keys, such as `{"torch": "torches"}`,
    from [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural]. Use it with a count of
    your own."""
    valuable_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """The own name of each gem and piece of jewellery in `item_ids` that has one, keyed by the same id, such as
    `{"valuable-0007": "Prior's chain of office"}`. Each name is the name that
    [`PlayerView.valuable_names`][osrlib.crawl.views.PlayerView.valuable_names] has for that id, so a piece that the
    treasure tables rolled isn't a key, and `item_names` names it by its kind. The member carried the pieces, so the
    view built before the command named them. Show the name in place of the kind in a list. It's empty on an event that
    lists no such piece, and on an event from a log that osrlib 2.16.0 or earlier wrote."""
    valuable_phrases: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call each piece in `valuable_names` in the middle of a sentence, with its article and its case, keyed by
    the same id, such as `{"valuable-0007": "the Prior's chain of office"}`, from
    [`PlayerView.valuable_phrases`][osrlib.crawl.views.PlayerView.valuable_phrases]. Put it in place of the kind in a
    sentence, as in "Wren drops the Prior's chain of office", and use `item_names` for the pieces that aren't keys."""


class ItemsLeftBehindEvent(Event):
    """Treasure the party could not carry, left lying where it was found.

    Emitted by [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure] when the haul is
    heavier than the carriers' remaining capacity.

    The remainder stays in the pile on the current cell or hex. Once the party has room,
    send `TakeTreasure(feature_id="pile")` to pick it up.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"exploration.item.left_behind"})
    """The only message code this event uses."""

    event_type: Literal["items_left_behind"] = "items_left_behind"
    """The event type, `items_left_behind`, which identifies this class in serialized form."""
    code: str = "exploration.item.left_behind"
    """The message code, always `exploration.item.left_behind`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party can see the pile it's walking away from."""
    item_ids: tuple[str, ...] = ()
    """What stayed behind, as catalog ids for mundane gear and instance ids for valuables and
    magic items."""
    coins_gp_value: int = 0
    """The coins left behind, as their value in gold pieces."""
    coins: Coins = Coins()
    """The same coins by denomination, so a client can show the exact amount, and every
    coin of a small amount that `coins_gp_value` rounds down to zero."""
    item_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call one of each item in `item_ids`, keyed by the same id, such as
    `{"torch": "torch", "valuable-0007": "gem"}`. Each name is the name that
    [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] has for that id, so an unidentified magic
    item has its masked name, such as `"potion"` or `"shield with a faint aura"`, and never its true name. The names
    are the ones the party knew when the event happened. A client that replays an event log, or that didn't keep a
    view, can name the items from the event. It's empty on an event from a log written before the field existed."""
    item_names_plural: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call two or more of each item in `item_names`, with the same keys, such as `{"torch": "torches"}`,
    from [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural]. Use it with a count of
    your own."""
    valuable_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """Names of gems and jewellery by instance ID, such as `{"valuable-0007": "Prior's chain of office"}`.
    Use the name as in [`PlayerView.valuable_names`][osrlib.crawl.views.PlayerView.valuable_names].
    For an unnamed piece, use its kind from `item_names`. This mapping is empty when the event lists
    no named pieces and in logs from osrlib 2.16.0 or earlier."""
    valuable_phrases: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call each piece in `valuable_names` in the middle of a sentence, with its article and its case, keyed by
    the same id, such as `{"valuable-0007": "the Prior's chain of office"}`, from
    [`PlayerView.valuable_phrases`][osrlib.crawl.views.PlayerView.valuable_phrases]. Put it in place of the kind in a
    sentence, as in "The party leaves the Prior's chain of office behind", and use `item_names` for the pieces that
    aren't keys."""


class ItemsGivenEvent(Event):
    """Items or coins passed from one party member to another.

    Emitted by [`GiveItems`][osrlib.crawl.commands.GiveItems], and by
    [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] for a `give_item`
    declaration, which hands over one item in the party's magic phase. Update both members'
    inventories on screen when it arrives. Nothing enters or leaves the party, so
    the party's total is unchanged.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"exploration.item.given"})
    """The only message code this event uses."""

    event_type: Literal["items_given"] = "items_given"
    """The event type, `items_given`, which identifies this class in serialized form."""
    code: str = "exploration.item.given"
    """The message code, always `exploration.item.given`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party arranged the handover."""
    character_id: str
    """The member who handed the goods over."""
    recipient_id: str
    """The member who took them."""
    item_ids: tuple[str, ...] = ()
    """What was handed over, as catalog ids for mundane gear and instance ids for valuables and
    magic items."""
    lit_item_ids: tuple[str, ...] = ()
    """The torches and lanterns in `item_ids` that arrived burning, one entry for each, such as `("lantern",)` for a
    burning lantern a leaving member handed over. Their lights moved to the recipient with the time they had left, as
    for [`ItemsTakenEvent.lit_item_ids`][osrlib.crawl.events.ItemsTakenEvent.lit_item_ids]. It's empty when nothing
    handed over was burning, and on an event that osrlib 2.18.0 or earlier wrote. The entries list the torches before
    the lanterns, so their order isn't the order of `item_ids`, and the two don't pair up entry by entry."""
    coins_gp_value: int = 0
    """The coins handed over, as their value in gold pieces."""
    coins: Coins = Coins()
    """The same coins by denomination, so a client can show the exact amount, and every
    coin of a small amount that `coins_gp_value` rounds down to zero."""
    item_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call one of each item in `item_ids`, keyed by the same id, such as
    `{"torch": "torch", "magic-item-0003": "potion"}`. Each name is the name that
    [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] has for that id, so an unidentified magic
    item has its masked name, such as `"potion"` or `"shield with a faint aura"`, and never its true name. The names
    are the ones the party knew when the event happened. A client that replays an event log, or that didn't keep a
    view, can name the items from the event. It's empty on an event from a log written before the field existed."""
    item_names_plural: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call two or more of each item in `item_names`, with the same keys, such as `{"torch": "torches"}`,
    from [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural]. Use it with a count of
    your own."""
    valuable_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """The own name of each gem and piece of jewellery in `item_ids` that has one, keyed by the same id, such as
    `{"valuable-0007": "Prior's chain of office"}`. Each name is the name that
    [`PlayerView.valuable_names`][osrlib.crawl.views.PlayerView.valuable_names] has for that id, so a piece that the
    treasure tables rolled isn't a key, and `item_names` names it by its kind. Both members are in the party, so the
    views built before and after the command name the pieces too. Show the name in place of the kind in a list. It's
    empty on an event that lists no such piece, and on an event from a log that osrlib 2.16.0 or earlier wrote."""
    valuable_phrases: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call each piece in `valuable_names` in the middle of a sentence, with its article and its case, keyed by
    the same id, such as `{"valuable-0007": "the Prior's chain of office"}`, from
    [`PlayerView.valuable_phrases`][osrlib.crawl.views.PlayerView.valuable_phrases]. Put it in place of the kind in a
    sentence, as in "Wren gives the Prior's chain of office to Sam", and use `item_names` for the pieces that aren't
    keys."""


class ItemsTakenEvent(Event):
    """Items or coins that a party member took from a member who is dead, paralysed, or asleep.

    Emitted by [`TakeItems`][osrlib.crawl.commands.TakeItems]. `character_id` is the member who took the goods and
    acted, and `from_id` is the helpless member they came from. Update both members' inventories on screen when it
    arrives. Nothing enters or leaves the party, so the party's total is unchanged. The goods fields are those of
    [`ItemsGivenEvent`][osrlib.crawl.events.ItemsGivenEvent], built the same way.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"exploration.item.taken"})
    """The only message code this event uses."""

    event_type: Literal["items_taken"] = "items_taken"
    """The event type, `items_taken`, which identifies this class in serialized form."""
    code: str = "exploration.item.taken"
    """The message code, always `exploration.item.taken`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: a member of the party took the goods."""
    character_id: str
    """The member who took the goods, the one who acted."""
    from_id: str
    """The member the goods came from, who is dead, paralysed, or asleep and didn't act."""
    item_ids: tuple[str, ...] = ()
    """What was taken, as catalog ids for mundane gear and instance ids for valuables and magic items."""
    lit_item_ids: tuple[str, ...] = ()
    """The torches and lanterns in `item_ids` that arrived burning, one entry for each, such as `("torch",)` for a
    burning torch taken from a fallen member's hand. Their lights moved to the taker with the time they had left.
    It's empty when nothing taken was burning, and on an event that osrlib 2.18.0 or earlier wrote. The entries list
    the torches before the lanterns, so their order isn't the order of `item_ids`, and the two don't pair up entry by
    entry."""
    coins_gp_value: int = 0
    """The coins taken, as their value in gold pieces."""
    coins: Coins = Coins()
    """The same coins by denomination, so a client can show the exact amount, and every coin of a small amount that
    `coins_gp_value` rounds down to zero."""
    item_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call one of each item in `item_ids`, keyed by the same id, such as
    `{"tinder_box": "tinder box", "magic-item-0003": "potion"}`. Each name is the name that
    [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] has for that id, so an unidentified magic
    item has its masked name and never its true name. The names are the ones the party knew when the event
    happened."""
    item_names_plural: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call two or more of each item in `item_names`, with the same keys, such as `{"torch": "torches"}`,
    from [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural]. Use it with a count of
    your own."""
    valuable_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """The own name of each gem and piece of jewellery in `item_ids` that has one, keyed by the same id, such as
    `{"valuable-0007": "Prior's chain of office"}`. Each name is the name that
    [`PlayerView.valuable_names`][osrlib.crawl.views.PlayerView.valuable_names] has for that id, so a piece that the
    treasure tables rolled isn't a key, and `item_names` names it by its kind. Both members are in the party, so the
    views built before and after the command name the pieces too. It's empty on an event that lists no such
    piece."""
    valuable_phrases: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call each piece in `valuable_names` in the middle of a sentence, with its article and its case, keyed by
    the same id, such as `{"valuable-0007": "the Prior's chain of office"}`, from
    [`PlayerView.valuable_phrases`][osrlib.crawl.views.PlayerView.valuable_phrases]. Put it in place of the kind in a
    sentence, as in "Sam takes the Prior's chain of office from Wren", and use `item_names` for the pieces that
    aren't keys."""


class SleeperWokenEvent(Event):
    """A creature that a *sleep* spell put to sleep was shaken awake.

    Emitted by [`WakeMember`][osrlib.crawl.commands.WakeMember], by a battle declaration with `action="wake"`, and
    by a policy's [`MonsterAction`][osrlib.crawl.battle.MonsterAction] of the kind `"wake"`. The OSE SRD's Sleep page
    says "Enchanted creatures can be forcefully awakened (e.g. by slapping)." The events that end each sleep follow
    it. The sleeper can act from then on.

    A party member's waking has player visibility. A monster's or an NPC adventurer's waking of a member of its group
    has referee visibility, because the player view doesn't show a creature's conditions. The players see the
    creature stop being helpless in
    [`EncounterMemberView.helpless`][osrlib.crawl.views.EncounterMemberView.helpless] while they can see its group.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"magic.sleep.woken"})
    """The only message code this event uses."""

    event_type: Literal["sleeper_woken"] = "sleeper_woken"
    """The event type, `sleeper_woken`, which identifies this class in serialized form."""
    code: str = "magic.sleep.woken"
    """The message code, always `magic.sleep.woken`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility for a party member's waking, and referee visibility for a monster's or an NPC's."""
    waker_id: str
    """The member, monster, or NPC who woke the sleeper."""
    sleeper_id: str
    """The creature who woke up, a member of the waker's side."""


class ItemReadiedEvent(Event):
    """A party member readied a weapon or a shield from their pack in a fight.

    Emitted by [`ReadyItem`][osrlib.crawl.commands.ReadyItem] in an encounter, by
    [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] for a `ready_item` declaration in the party's
    magic phase, and by [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction] for a `ready_item` action.
    The readied item is in the member's wielded items, or in their shield slot, and the items in `put_away_ids` are
    back in their pack. Update the member's equipment on screen when it arrives.

    The effect events of the items put away and of the readied item come before it, in that order.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"items.item.readied"})
    """The only message code this event uses."""

    event_type: Literal["item_readied"] = "item_readied"
    """The event type, `item_readied`, which identifies this class in serialized form."""
    code: str = "items.item.readied"
    """The message code, always `items.item.readied`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party watched the member draw the weapon or take up the shield."""
    character_id: str
    """The member who readied the item."""
    item_id: str
    """The item readied, as the command named it: a magic item's instance id, or a mundane item's catalog id."""
    put_away_ids: tuple[str, ...] = ()
    """The items the readying put back in the member's pack first, named as `item_id` is, in the order they went:
    the shield, when the readied item is a two-handed weapon, or, when it's a shield, the shield already worn and then
    every wielded two-handed weapon. It's empty when nothing had to be put away."""
    item_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call one of `item_id` and of each item in `put_away_ids`, keyed by the same ids, such as
    `{"short_bow": "short bow", "shield": "shield"}`. Each name is the name that
    [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] has for that id, so an unidentified magic
    item has its masked name, such as `"sword with a faint aura"`, and never its true name."""
    item_names_plural: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call two or more of each item in `item_names`, with the same keys, from
    [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural]."""


class LightEvent(Event):
    """A light source was lit, went out, failed to catch, or burned away.

    Emitted by [`LightSource`][osrlib.crawl.commands.LightSource],
    [`ExtinguishSource`][osrlib.crawl.commands.ExtinguishSource], and
    [`UseItem`][osrlib.crawl.commands.UseItem] for an item that glows. The session also emits it for each light that
    leaves the party with a member, whatever the reason they leave: a
    [`RemoveMember`][osrlib.crawl.commands.RemoveMember], a [`LeaveBehind`][osrlib.crawl.commands.LeaveBehind], or a
    retainer who deserts, for example. It emits the expiry form whenever a light runs out as time passes, which can
    happen inside any command that passes time.

    Without light, the session refuses several commands with
    `exploration.action.requires_light`. Searching and listening at a door also work for
    a character with infravision. Picking a lock, handling a treasure trap, and reading a
    scroll need light. Read whether the party has light from
    [`GameSession.party_light`][osrlib.crawl.session.GameSession.party_light] rather
    than working it out from these events.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {
            "exploration.light.lit",
            "exploration.light.extinguished",
            "exploration.light.failed",
            "exploration.light.expired",
            "exploration.light.left_party",
            "exploration.light.dawn",
            "exploration.light.dusk",
        }
    )
    """`exploration.light.lit` when a source catches, `.extinguished` when it's put out on purpose, `.failed` when a
    tinder box doesn't catch, `.expired` when a burning source runs out on the clock, and `.left_party` when a member
    leaves the party with a light still burning on them, such as with a
    [`RemoveMember`][osrlib.crawl.commands.RemoveMember] or a [`LeaveBehind`][osrlib.crawl.commands.LeaveBehind], or by
    deserting. The `.left_party` event comes after the [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent],
    one for each light, and its `character_id` is the member who left. A light that passed to another member with its
    item, as a burning lantern's or torch's does, still burns in the party and gets no such event. `.dawn` and `.dusk`
    come when time passing makes it day or night while the party stands on a level whose
    [`light`][osrlib.crawl.dungeon.LevelSpec.light] is `"open_sky"`, so daylight lights the party or stops lighting it.
    Their `source` is `"daylight"` and their `character_id` is `None`. A span of time that passes several dawns and
    dusks has one event for each, in order."""

    event_type: Literal["light"] = "light"
    """The event type, `light`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Players see this event when a light changes during play. If the light expired while the party was away,
    only the referee sees the event from [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure]. The preceding
    [`EffectExpiredEvent`][osrlib.core.events.EffectExpiredEvent] always has referee visibility."""
    character_id: str | None = None
    """The member carrying the source, or `None` when the light belongs to no one in the party."""
    source: str
    """What is burning: `"torch"`, `"lantern"`, `"oil"` for a lit pool, `"sword"` for a blade that
    glows, the effect kind for a light cast as a spell, or `"daylight"` at dawn and dusk."""
    tries: int | None = None
    """The strikes of the tinder box that a [`LightSource`][osrlib.crawl.commands.LightSource] with `until_lit`
    made, on the `exploration.light.lit` or `exploration.light.failed` event that closes the run, counting the strike
    that lit. It's 0 when the source lit from a flame already burning in the party. It's `None` on every other event,
    including the event of a `LightSource` without `until_lit`, which makes at most one strike, and on an event from a
    log that osrlib 2.16.0 or earlier wrote."""
    rounds: int | None = None
    """The rounds the run of a `LightSource` with `until_lit` took, on the same event as `tries`, and `None` where
    `tries` is. A strike takes a round, and lighting from a burning flame takes one too, so it's `tries`, or 1 when
    `tries` is 0. Write "Wren lights a torch after 4 rounds" from it."""
    stopped_by: Literal["limit", "interrupted"] | None = None
    """Why a `LightSource` with `until_lit` stopped with no flame, on its closing `exploration.light.failed` event:

    - `"limit"`: the strikes reached one turn of rounds, [`ROUNDS_PER_TURN`][osrlib.core.clock.ROUNDS_PER_TURN].
    - `"interrupted"`: the last strike's round passed with an event that the players see, which follows this event in
      the result, or it changed the party's light or what the command needs, which the player view shows.

    It's `None` on every other event."""


class RestedEvent(Event):
    """A rest finished, or was interrupted before it could.

    Emitted by [`Rest`][osrlib.crawl.commands.Rest]. The `code` says how the rest went:
    `exploration.rest.rested` for a rest that ran to its end, and
    `exploration.rest.interrupted` when wandering monsters or a death on the road cut it short.

    A completed rest clears dungeon fatigue and counts toward recovering
    from exhaustion after a chase. A full day clears the marching penalty and allows natural healing. An interrupted
    rest heals nobody. If the party rested at least one full turn (10 minutes of game
    time, or 60 rounds) before the interruption, the rest still clears dungeon fatigue, and
    each full turn counts toward recovery.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"exploration.rest.rested", "exploration.rest.interrupted"})
    """`exploration.rest.rested` when the rest ran to its end, `exploration.rest.interrupted` when
    monsters or a death on the road cut it short."""

    event_type: Literal["rested"] = "rested"
    """The event type, `rested`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party knows whether it got its rest."""
    kind: str
    """How long the party tried to rest: `"turn"` for the one-turn breather the dungeon rule
    calls for, `"night"`, or `"day"`."""


class RestEndedEvent(Event):
    """A rest of several days came to its end, on the last day asked for or earlier.

    A [`Rest`][osrlib.crawl.commands.Rest] with `days` above 1 emits it once, after every event of the days it rested
    and of what listeners did about them. The session emits it by running a
    [`ConcludeRest`][osrlib.crawl.commands.ConcludeRest]. Each day has its own
    [`RestedEvent`][osrlib.crawl.events.RestedEvent] too, as a one-day rest does. A rest during which the session
    ended, in a loss or a victory, emits no `RestEndedEvent`. Read this one to tell the players how long they rested and
    what stopped them.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"exploration.rest.ended"})
    """The only message code this event uses."""

    event_type: Literal["rest_ended"] = "rest_ended"
    """The event type, `rest_ended`, which identifies this class in serialized form."""
    code: str = "exploration.rest.ended"
    """The message code, always `exploration.rest.ended`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party knows how long it rested and why it got up."""
    reason: Literal["completed", "interrupted", "death", "changed", "food", "water"]
    """Why the rest ended:

    - `"interrupted"`: a wandering encounter cut the last day short. That day healed nobody.
    - `"completed"`: every day asked for passed. That's the reason whatever else happened on the last day, even when a
      member died, a trigger opened an encounter, or the food ran out.
    - `"death"`: a member died that day. The rest stops so the party can act while a *raise dead* still reaches them.
    - `"changed"`: something else changed the party's situation: a trigger opened an encounter or moved the party, or
      a member left. The events before this one say what it was.
    - `"food"`: the party's rations won't feed every member at the next feeding. In town nobody goes short, so this
      ends a rest only away from town.
    - `"water"`: nobody who can share it carries a waterskin, so everyone goes without water until somebody does. It
      ends a rest only away from town.

    When several apply, the reason is the first of them in this order."""
    days: int
    """How many full days the party rested. An interrupted day doesn't count."""
    days_asked: int
    """How many days the command asked for."""
    rounds_total: int
    """The round when the rest ended, as shown in
    [`PlayerView.clock_rounds`][osrlib.crawl.views.PlayerView.clock_rounds]."""


class FatigueEvent(Event):
    """The party gained or cleared dungeon fatigue.

    `exploration.fatigue.gained` marks a −1 penalty to attack and damage rolls after six turns of exploration
    without rest. A turn lasts 10 minutes (60 rounds). With `deprivation_penalties` enabled, three turns suffice
    if a living member has gone a full day without food or water. See
    [`check_fatigue`][osrlib.crawl.exploration.check_fatigue].

    `exploration.fatigue.recovered` marks the end of the penalty. Going outdoors on a map clears it, as does
    one full turn of [`Rest`][osrlib.crawl.commands.Rest], even if a wandering monster interrupts a later turn.
    For the separate marching penalty, see [`RestOwedEvent`][osrlib.crawl.events.RestOwedEvent].
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"exploration.fatigue.gained", "exploration.fatigue.recovered"})
    """`exploration.fatigue.gained` when the party misses its rest,
    `exploration.fatigue.recovered` when a rest or going outdoors clears the penalty."""

    event_type: Literal["fatigue"] = "fatigue"
    """The event type, `fatigue`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Players see when dungeon fatigue starts and ends."""


class ProvisionsEvent(Event):
    """A day passed, and a character either ate and drank or went without.

    Emitted once per living member who isn't petrified, per kind, whenever a day boundary
    passes, which can happen inside any command that passes time, and most often inside a
    [`Rest`][osrlib.crawl.commands.Rest].

    A [`ForagingEvent`][osrlib.crawl.events.ForagingEvent] can precede the meal. Members who eat
    foraged food use no ration. The party shares supplies, so a member with no ration of
    their own can eat a companion's, and one waterskin waters every member (see
    [`consume_provisions`][osrlib.crawl.exploration.consume_provisions]). Going short adds a
    day to a count the session keeps for that member. Whether the count brings a penalty
    depends on
    [`Ruleset.deprivation_penalties`][osrlib.core.ruleset.Ruleset.deprivation_penalties],
    which is off by default. [The adaptations
    register](https://mmacy.github.io/osrlib-python/adaptations/), the page that lists
    where osrlib settles an ambiguous rule or supplies a default, describes the
    penalties and the order in which the party shares its rations. In town the party eats and drinks without
    using any of its packed rations.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {"exploration.provisions.consumed", "exploration.provisions.short"}
    )
    """`exploration.provisions.consumed` when the day's food or water was there,
    `exploration.provisions.short` when it was not."""

    event_type: Literal["provisions"] = "provisions"
    """The event type, `provisions`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party knows whether it ate and drank. A companion the referee controls is the exception:
    the session gives their own events referee visibility, because whether they ate from their pack or went short
    states what it holds."""
    character_id: str
    """The member who ate, drank, or went short."""
    kind: str
    """Which supply the event is about: `"food"` or `"water"`. Each member gets one of each per
    day."""
    from_id: str | None = None
    """The companion whose pack the member's ration came from, on an `exploration.provisions.consumed` food event
    when the member carried no ration of their own and ate one of theirs. It's `None` when the member ate from their
    own pack, ate what the party foraged, was fed in town, or went short, on every water event, and on an event that
    osrlib 2.29.0 or earlier wrote. It's `None` in the players' copy of an event with `source_hidden`."""
    source_hidden: bool = False
    """True when `from_id` names a companion the referee controls, whose pack the players don't see.

    The party sees its member fed and doesn't see whose ration it was, so a
    [`GameSession`][osrlib.crawl.session.GameSession] sets this as it reports the feeding, and
    [`player_copy`][osrlib.crawl.events.player_copy] gives the players `None` in `from_id`. The event keeps `from_id`
    for the referee. The serialized event has the key only when it's true, so every other provisions event serializes
    as it did before the field existed."""

    @model_serializer(mode="wrap")
    def _omit_an_open_source(self, handler: SerializerFunctionWrapHandler):
        # An event that names no hidden pack serializes as it did before the flag, so event logs and golden files
        # don't change. No return annotation, as `XpAwardedEvent`'s serializer explains.
        dumped = handler(self)
        if not self.source_hidden:
            dumped.pop("source_hidden", None)
        return dumped


class WanderingCheckEvent(Event):
    """The referee checked for wandering monsters in a dungeon.

    On a hex, read [`EncounterCheckEvent`][osrlib.crawl.events.EncounterCheckEvent] instead.

    Emitted by [`wandering_check`][osrlib.crawl.exploration.wandering_check], which the
    session runs every few turns while it's in `exploring` mode (see
    [`wandering_interval`][osrlib.crawl.exploration.wandering_interval]). Any command that
    passes those turns can emit it, most often
    [`MoveParty`][osrlib.crawl.commands.MoveParty] or
    [`Rest`][osrlib.crawl.commands.Rest]. When the check hits, the encounter opens in
    the same result, and the command passes no more time.

    A check can hit and still find nothing. When the row it rolls on the level's table has a
    [`requires`][osrlib.crawl.dungeon.WanderingRow.requires] condition that doesn't hold, the row is
    absent: `encounter` is false, `roll` is the d6 that hit, and
    [`absent_row`][osrlib.crawl.events.WanderingCheckEvent.absent_row] names the row. A check with
    `encounter` false and `absent_row` unset didn't hit.

    It has referee visibility because the party can't know a check was made. It knows
    only what it meets.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"exploration.wandering.checked"})
    """The only message code this event uses."""

    event_type: Literal["wandering_check"] = "wandering_check"
    """The event type, `wandering_check`, which identifies this class in serialized form."""
    code: str = "exploration.wandering.checked"
    """The message code, always `exploration.wandering.checked`."""
    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: the referee makes the check in secret, and the party sees only what it produces."""
    chance: int
    """The chance in six that the check needed, limited to the range 0 to 6. It's the level's
    chance, adjusted for noise, bright light, and a rest with
    [`hidden`][osrlib.crawl.commands.Rest.hidden] set."""
    roll: int | None = None
    """The d6 that was rolled, or `None` when the chance came out at zero and no die was
    rolled."""
    encounter: bool
    """Whether the check produced an encounter. When it did, the encounter's events follow in
    the same result. It is false when the d6 missed, and also when the d6 hit and the row it rolled was
    absent, which `absent_row` tells apart."""
    absent_row: str | None = None
    """The `name` of the row that came up on the level's own wandering table and was absent, or `None`, the
    default, when no row was absent. A row is absent when its
    [`requires`][osrlib.crawl.dungeon.WanderingRow.requires] condition didn't hold at the check. The check then
    found nothing: it rolled no count dice and opened no encounter, and it didn't roll the table again. The
    players never see this field: they know neither that a check was made nor what the table offered."""


class EncounterStartedEvent(Event):
    """The party met monsters, with what the party can see of them.

    Emitted when an encounter opens, whichever way it opened: the party stepping into an
    area whose author placed monsters there, with
    [`MoveParty`][osrlib.crawl.commands.MoveParty], or arriving in one with
    [`EnterDungeon`][osrlib.crawl.commands.EnterDungeon] or
    [`UseStairs`][osrlib.crawl.commands.UseStairs], a wandering-monster check that hits,
    or a referee's [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] or
    [`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty]. Check the resulting mode before offering orders.
    A battle can start in the same command.

    It contains only what the party can see: a name and a count for each group, and a distance.
    The dice behind the meeting are on the
    [`SurpriseRolledEvent`][osrlib.crawl.events.SurpriseRolledEvent]s and the reaction
    roll's kernel event, both at referee visibility. The two surprise outcomes are here,
    because the party knows when it's caught off guard.

    An encounter can open with more than one group, like goblins and the orcs they march with.
    `monster_name` and `monster_name_plural` name the first group, and `count` counts the
    creatures of every group. `group_labels`, `group_labels_plural`, and `group_counts` give
    each group in the encounter's order, so a line like "2 goblins and 3 orcs" can name them all.
    `group_intros` gives each group's description, for a client that shows the players what they
    meet.

    An [`EncounterStartedPattern`][osrlib.crawl.triggers.EncounterStartedPattern] matches it, so an
    adventure can react to a meeting however the encounter opened. The pattern reads `monster_ids`.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"encounter.started"})
    """The only message code this event uses."""

    event_type: Literal["encounter_started"] = "encounter_started"
    """The event type, `encounter_started`, which identifies this class in serialized form."""
    code: str = "encounter.started"
    """The message code, always `encounter.started`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: this is the moment the players are told what they have met."""
    monster_name: str
    """The [`label`][osrlib.crawl.encounter.EncounterGroup.label] of the first group in the encounter:
    what the party would call one of its members, like `"goblin"`. A party of NPC adventurers appears
    as `"adventurer"`, and its roster stays hidden from the players."""
    monster_name_plural: str = Field(default="", validate_default=True)
    """The first group's [`label_plural`][osrlib.crawl.encounter.EncounterGroup.label_plural], like
    `"goblins"`, for a line like "3 goblins". An event loaded from a save that has no plural gets
    `monster_name` with the regular English ending."""
    count: int
    """How many creatures there are across every group in the encounter."""
    distance_feet: int
    """How far away they are, in feet, when the encounter opens. Battle starts from this distance
    and closes from there."""
    party_surprised: bool = False
    """Whether the party was caught off guard, which can give the monsters a free first round."""
    monsters_surprised: bool = False
    """Whether the monsters were caught off guard, which gives the party a free round if the fight
    starts."""
    group_labels: tuple[str, ...] = ()
    """The [`label`][osrlib.crawl.encounter.EncounterGroup.label] of each group in the encounter, in
    the order of [`EncounterState.groups`][osrlib.crawl.encounter.EncounterState.groups]. The first
    entry is `monster_name`. `group_labels_plural` and `group_counts` line up with this tuple, and
    the counts add up to `count`. The three tuples have the same length, and an event whose tuples
    differ in length is refused when it's built or loaded. An event loaded from a save written before
    the field existed has an empty tuple in all three."""
    group_labels_plural: tuple[str, ...] = ()
    """Each group's [`label_plural`][osrlib.crawl.encounter.EncounterGroup.label_plural], like
    `"goblins"`, in the order of `group_labels`."""
    group_counts: tuple[int, ...] = ()
    """How many creatures each group has when the encounter opens, in the order of `group_labels`."""
    group_intros: tuple[str, ...] = ()
    """Each group's description for the players, in the order of `group_labels`. It's the same text as each group's
    [`EncounterGroupView.intro`][osrlib.crawl.views.EncounterGroupView.intro] in the player view, which explains where
    the text comes from and lists the groups that have none. Such a group's entry is the empty string. A template that
    an adventure bundles gives only its [`player_intro`][osrlib.core.monsters.MonsterTemplate.player_intro], and a
    creature disguised with [`appears_as`][osrlib.core.monsters.MonsterTemplate.appears_as] gives the text of the
    template it appears as, so the text never tells the players what it is.

    osrlib doesn't print it. A client decides when to show it, such as on the first meeting with a kind of creature.
    The tuple is empty, or has one entry for each group, and an event whose tuple has another length is refused when
    it's built or loaded. It's empty on an event that osrlib 2.28.0 or earlier wrote, and an event that osrlib 2.29.0
    to 2.35.0 wrote can include a bundled template's `intro`."""
    monster_ids: tuple[str, ...] = ()
    """The session ids of every creature in the encounter as it opens, group by group in the order of `group_labels`,
    the same ids as each group's [`EncounterGroupView.members`][osrlib.crawl.views.EncounterGroupView.members].
    An [`EncounterStartedPattern`][osrlib.crawl.triggers.EncounterStartedPattern] with a `template_id` reads them.
    It's empty on an event that osrlib 2.28.0 or earlier wrote."""
    area_ref: str | None = None
    """The keyed area the encounter opened in, as
    [`EncounterState.area_ref`][osrlib.crawl.encounter.EncounterState.area_ref] spells it, like `"crypt:1:guardroom"`,
    or `None` for a wandering or spawned encounter. The party stands in the area, so the players know it already. It's
    `None` on an event that osrlib 2.28.0 or earlier wrote."""
    description: str = ""
    """What the creatures are doing as the party meets them, from the keyed encounter's
    [`KeyedEncounter.description`][osrlib.crawl.dungeon.KeyedEncounter.description] or the first of its
    [`description_when`][osrlib.crawl.dungeon.KeyedEncounter.description_when] whose condition held. It's one text for
    the whole encounter, to show before or after each group's entry in `group_intros`. The player view shows the same
    text as [`EncounterView.description`][osrlib.crawl.views.EncounterView.description]. It's the empty string when
    the author wrote none, for a wandering or spawned encounter, and on an event written before the field existed."""

    @field_validator("monster_name_plural")
    @classmethod
    def _plural_defaults_to_regular_ending(cls, value: str, info: ValidationInfo) -> str:
        return value or _regular_plural(info.data.get("monster_name", ""))

    @model_validator(mode="after")
    def _group_fields_line_up(self) -> EncounterStartedEvent:
        if not len(self.group_labels) == len(self.group_labels_plural) == len(self.group_counts):
            raise ValueError("group_labels, group_labels_plural, and group_counts must have one entry for each group")
        if self.group_intros and len(self.group_intros) != len(self.group_labels):
            raise ValueError("group_intros must be empty or have one entry for each group")
        return self


class EncounterGroupJoinedEvent(Event):
    """A new monster group joined the open encounter or battle, with what the party can see of it.

    Emitted by [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] when an encounter or a
    battle is open, after the [`MonstersSpawnedEvent`][osrlib.crawl.events.MonstersSpawnedEvent]
    for the same monsters. The players learn of the new group from this event, as they learn of
    the first groups from [`EncounterStartedEvent`][osrlib.crawl.events.EncounterStartedEvent].
    The session rolls no surprise or reaction for the group. Its monsters can act from the next round
    in abstract combat. On a grid, each must enter the field before it can act.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"encounter.group.joined"})
    """The only message code this event uses."""

    event_type: Literal["encounter_group_joined"] = "encounter_group_joined"
    """The event type, `encounter_group_joined`, which identifies this class in serialized form."""
    code: str = "encounter.group.joined"
    """The message code, always `encounter.group.joined`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party sees the new monsters arrive."""
    group_id: str
    """The new group's id, the same as its
    [`EncounterGroupView.id`][osrlib.crawl.views.EncounterGroupView.id] in the player view. To
    attack the group, put this id in a battle declaration's `target_group_id`."""
    label: str
    """The group's [`label`][osrlib.crawl.encounter.EncounterGroup.label]: what the party would call one
    of its members, like `"goblin"`."""
    label_plural: str = Field(default="", validate_default=True)
    """The group's [`label_plural`][osrlib.crawl.encounter.EncounterGroup.label_plural], like
    `"goblins"`, for a line like "2 goblins". An event loaded from a save that has no plural gets `label`
    with the regular English ending."""
    count: int
    """How many creatures are in the group."""
    distance_feet: int
    """How far away the group is, in feet, when it joins."""
    monster_ids: tuple[str, ...] = ()
    """The ids of the group's members, the same ids as the group's
    [`EncounterGroupView.members`][osrlib.crawl.views.EncounterGroupView.members] in the player view and as
    [`BattleStartedEvent.group_member_ids`][osrlib.crawl.events.BattleStartedEvent.group_member_ids] lists for the
    first groups. A client that builds a battle board from the events adds the group with these members at
    `distance_feet`. It's empty on an event that osrlib 2.16.0 or earlier wrote."""
    intro: str = ""
    """The group's description for the players. It's the same text as the group's
    [`EncounterGroupView.intro`][osrlib.crawl.views.EncounterGroupView.intro] in the player view, which explains where
    the text comes from and lists the groups whose text is the empty string. The first groups' texts are in
    [`EncounterStartedEvent.group_intros`][osrlib.crawl.events.EncounterStartedEvent.group_intros]. A template that an
    adventure bundles gives only its [`player_intro`][osrlib.core.monsters.MonsterTemplate.player_intro], and a
    creature disguised with [`appears_as`][osrlib.core.monsters.MonsterTemplate.appears_as] gives the text of the
    template it appears as, so the text never tells the players what it is.

    osrlib doesn't print it. A client decides when to show it, such as on the first meeting with a kind of creature.
    It's empty on an event that osrlib 2.28.0 or earlier wrote, and an event that osrlib 2.29.0 to 2.35.0 wrote can
    include a bundled template's `intro`."""

    @field_validator("label_plural")
    @classmethod
    def _plural_defaults_to_regular_ending(cls, value: str, info: ValidationInfo) -> str:
        return value or _regular_plural(info.data.get("label", ""))


class SurpriseRolledEvent(Event):
    """One side's surprise die, rolled in secret.

    Emitted twice when an encounter opens, once for each side, before
    [`EncounterStartedEvent`][osrlib.crawl.events.EncounterStartedEvent] reports the
    outcomes to the players.

    A side that can't be surprised doesn't roll, and its event has `roll` set to `None`.
    The party doesn't roll when it already heard the monsters through the door. The
    monsters don't roll when they know the party is coming, when they can see its light,
    or when they're wandering monsters in a dungeon. Wandering NPC parties and wilderness
    monsters can be surprised. A visible campfire in the dark gives the party away.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"encounter.surprise.rolled"})
    """The only message code this event uses."""

    event_type: Literal["surprise_rolled"] = "surprise_rolled"
    """The event type, `surprise_rolled`, which identifies this class in serialized form."""
    code: str = "encounter.surprise.rolled"
    """The message code, always `encounter.surprise.rolled`."""
    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: the die is the referee's, and the result reaches the players through the
    encounter event."""
    side: str
    """Which side rolled: `"party"` or `"monsters"`."""
    threshold: int
    """The number on a d6 at or under which that side is surprised. It's 2, except for a party
    without light that has a living member without infravision, where it's 3."""
    roll: int | None = None
    """The d6 that came up, or `None` when this side never had to roll."""
    surprised: bool
    """Whether this side was surprised."""


class StanceChangedEvent(Event):
    """The monsters' attitude toward the party changed.

    Emitted when an encounter opens, with the first stance. Also emitted when
    [`Parley`][osrlib.crawl.commands.Parley] changes the monsters' mood, when an
    uncertain stance is rolled again on a later encounter round and changes, when
    undead that [`TurnUndead`][osrlib.crawl.commands.TurnUndead] failed to turn attack, and when
    the party attacks the monsters outside a battle.
    `cause` says which. A parley or a later roll that leaves the stance as it was emits no
    `StanceChangedEvent`. A [`ParleyAnsweredEvent`][osrlib.crawl.events.ParleyAnsweredEvent] reports every parley,
    whether the stance changed or not.

    The 2d6 reaction roll behind a stance is a kernel event at referee visibility. An
    encounter whose stance the adventure's author fixed has no roll. What reaches the
    party is how the creatures are acting.

    A [`StanceChangedPattern`][osrlib.crawl.triggers.StanceChangedPattern] matches it. The pattern reads `stance`,
    `cause`, and `monster_ids`, because the encounter can have closed by the time the
    [`Interpreter`][osrlib.crawl.interpreter.Interpreter] reads the event.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"encounter.stance.changed"})
    """The only message code this event uses."""

    event_type: Literal["stance_changed"] = "stance_changed"
    """The event type, `stance_changed`, which identifies this class in serialized form."""
    code: str = "encounter.stance.changed"
    """The message code, always `encounter.stance.changed`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: behavior is visible even when the roll behind it isn't."""
    stance: str
    """How the monsters are acting now, as a
    [`ReactionResult`][osrlib.core.combat.ReactionResult] value: `"attacks"`, `"hostile"`,
    `"uncertain"`, `"indifferent"`, or `"friendly"`. On a hex, even `"attacks"` can leave the party
    time to evade. Check the mode after the command."""
    cause: Literal["opened", "parley", "reroll", "turn_failed", "attacked"] | None = None
    """What set the stance:

    - `"opened"`: the encounter opened with it, from the reaction roll or from the stance the adventure's author
      wrote.
    - `"parley"`: a [`Parley`][osrlib.crawl.commands.Parley] moved it one step.
    - `"reroll"`: an uncertain stance was rolled again at the end of an encounter round.
    - `"turn_failed"`: undead that a [`TurnUndead`][osrlib.crawl.commands.TurnUndead] didn't turn attack.
    - `"attacked"`: the party used an item on the monsters outside a battle that damaged or killed one, put a
      condition on one, or made one roll a saving throw, and they turn hostile.

    It's `None` on an event that osrlib 2.28.0 or earlier wrote."""
    monster_ids: tuple[str, ...] = ()
    """The session ids of every creature in the encounter's groups when the stance changed, group by group in the
    order of [`EncounterState.groups`][osrlib.crawl.encounter.EncounterState.groups], the dead and the fled
    included. They're the ids of each group's
    [`EncounterGroupView.members`][osrlib.crawl.views.EncounterGroupView.members]. It's empty on an event that osrlib
    2.28.0 or earlier wrote."""
    area_ref: str | None = None
    """The keyed area of the encounter, as
    [`EncounterState.area_ref`][osrlib.crawl.encounter.EncounterState.area_ref] spells it, or `None` for a wandering
    or spawned encounter and on an event that osrlib 2.28.0 or earlier wrote."""


class ParleyAnsweredEvent(Event):
    """The party parleyed, and the monsters answered with the stance in `stance`.

    Emitted by [`Parley`][osrlib.crawl.commands.Parley] for every parley, right after the
    reaction roll's kernel event and before the
    [`StanceChangedEvent`][osrlib.crawl.events.StanceChangedEvent] that follows when the stance changed. The events of
    the round's end come after them. A parley moves the stance at most one step, so `stance` isn't always the row the
    dice named. In an encounter whose stance is fixed, a parley rolls nothing, and the event has the fixed stance with
    `changed` false. The event doesn't say the stance is fixed.

    It's the event to react to when the party talks to monsters, because it comes whether or not the stance changed.
    A group that met the party friendly and is parleyed friendly again emits no `StanceChangedEvent`, and emits this.
    A [`ParleyAnsweredPattern`][osrlib.crawl.triggers.ParleyAnsweredPattern] matches it.

    The players see it, because they see how the monsters respond. The roll behind it stays at referee visibility.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"encounter.parley.answered"})
    """The only message code this event uses."""

    event_type: Literal["parley_answered"] = "parley_answered"
    """The event type, `parley_answered`, which identifies this class in serialized form."""
    code: str = "encounter.parley.answered"
    """The message code, always `encounter.parley.answered`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party hears the monsters' answer."""
    character_id: str
    """The member who spoke, as [`Parley.character_id`][osrlib.crawl.commands.Parley.character_id] named them."""
    stance: str
    """The stance after the parley, as a [`ReactionResult`][osrlib.core.tables.ReactionResult] value: `"attacks"`,
    `"hostile"`, `"uncertain"`, `"indifferent"`, or `"friendly"`. A parley never gives `"attacks"` or `"hostile"` to
    monsters that had a better stance. An event in a log from before parleys moved the stance by steps can."""
    changed: bool
    """Whether the parley changed the stance. When it did, a `StanceChangedEvent` with `cause="parley"` follows."""
    monster_ids: tuple[str, ...] = ()
    """The session ids of every creature in the encounter's groups when the monsters answered, as
    [`StanceChangedEvent.monster_ids`][osrlib.crawl.events.StanceChangedEvent.monster_ids] lists them."""
    area_ref: str | None = None
    """The keyed area of the encounter, as
    [`EncounterState.area_ref`][osrlib.crawl.encounter.EncounterState.area_ref] spells it, or `None` for a wandering
    or spawned encounter."""


class EncounterRoundPassedEvent(Event):
    """The party waited, and an encounter round passed with the monsters in the stance that `stance` gives.

    Emitted by [`Wait`][osrlib.crawl.commands.Wait] in an encounter that goes on, so a wait always tells the players
    something. It comes after the round's time has passed and before the monsters act on their stance, so when they do,
    the [`StanceChangedEvent`][osrlib.crawl.events.StanceChangedEvent] or the
    [`BattleStartedEvent`][osrlib.crawl.events.BattleStartedEvent] follows it. A wait that calm wandering monsters use
    to go their way ends the encounter instead, with an
    [`EncounterEndedEvent`][osrlib.crawl.events.EncounterEndedEvent], and a wait during a dungeon pursuit emits a
    [`PursuitEvent`][osrlib.crawl.events.PursuitEvent]. The other commands that take an encounter round, such as
    [`Parley`][osrlib.crawl.commands.Parley], have events of their own and don't emit it.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"encounter.round.passed"})
    """The only message code this event uses."""

    event_type: Literal["encounter_round_passed"] = "encounter_round_passed"
    """The event type, `encounter_round_passed`, which identifies this class in serialized form."""
    code: str = "encounter.round.passed"
    """The message code, always `encounter.round.passed`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party watched the round go by."""
    round: int
    """The encounter round that passed, counting from 1, as
    [`EncounterState.round`][osrlib.crawl.encounter.EncounterState.round] counts them."""
    stance: str
    """How the monsters were acting while the round passed, as a
    [`ReactionResult`][osrlib.core.tables.ReactionResult] value: `"attacks"`, `"hostile"`, `"uncertain"`,
    `"indifferent"`, or `"friendly"`."""
    monster_ids: tuple[str, ...] = ()
    """The session ids of every creature in the encounter's groups, as
    [`StanceChangedEvent.monster_ids`][osrlib.crawl.events.StanceChangedEvent.monster_ids] lists them."""
    area_ref: str | None = None
    """The keyed area of the encounter, as
    [`EncounterState.area_ref`][osrlib.crawl.encounter.EncounterState.area_ref] spells it, or `None` for a wandering
    or spawned encounter."""


class ParleyUnansweredEvent(Event):
    """The party tried to parley, and the monsters didn't respond. The session no longer emits this event.

    A [`Parley`][osrlib.crawl.commands.Parley] in an encounter whose stance is fixed emitted it in earlier versions of
    osrlib. Such a parley now emits a [`ParleyAnsweredEvent`][osrlib.crawl.events.ParleyAnsweredEvent] with the fixed
    stance, as every parley does. The class stays so that a saved event log that contains one still loads. Read it only
    if you show old logs.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"encounter.parley.unanswered"})
    """The only message code this event uses."""

    event_type: Literal["parley_unanswered"] = "parley_unanswered"
    """The event type, `parley_unanswered`, which identifies this class in serialized form."""
    code: str = "encounter.parley.unanswered"
    """The message code, always `encounter.parley.unanswered`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party saw the monsters ignore it."""
    character_id: str
    """The member who spoke, as [`Parley.character_id`][osrlib.crawl.commands.Parley.character_id] named
    them."""


class MonsterRevealedEvent(Event):
    """A disguised creature died and reverted to its true form in front of the party.

    A template that sets [`appears_as`][osrlib.core.monsters.MonsterTemplate.appears_as] shows the players another
    creature until it dies. The OSE SRD's Doppelgänger page says "Reversion: If killed, reverts to its original
    form." The session emits this event in the command in which the creature dies, right after the
    [`ConditionGainedEvent`][osrlib.core.events.ConditionGainedEvent] that reports its death, and from that event on the
    player view and the events show the creature as what it is. Events before it name the creature as what it
    appeared to be, and events after it name its own family, so a stored log read in order stays consistent. The
    group keeps its [`label`][osrlib.crawl.encounter.EncounterGroup.label], which names the group as the party first
    saw it, and its family in the view becomes `None` once its members show more than one family.

    The players see it, because the creature changes in front of them. Its fields state only what the creature now
    shows: its own template's names, family, and categories, never the template's id.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"encounter.monster.revealed"})
    """The only message code this event uses."""

    event_type: Literal["monster_revealed"] = "monster_revealed"
    """The event type, `monster_revealed`, which identifies this class in serialized form."""
    code: str = "encounter.monster.revealed"
    """The message code, always `encounter.monster.revealed`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party sees the creature revert."""
    monster_id: str
    """The creature's session id, like `"monster-0001"`."""
    group_id: str | None = None
    """The id of the encounter group the creature belongs to, or `None` when it's in none."""
    family_id: str
    """The creature's own [`family_id`][osrlib.core.monsters.MonsterTemplate.family_id], which the players now see."""
    display_name: str
    """The creature's own [`display_name`][osrlib.core.monsters.MonsterTemplate.display_name], like
    `"doppelganger"`."""
    display_name_plural: str = ""
    """The creature's own [`display_name_plural`][osrlib.core.monsters.MonsterTemplate.display_name_plural]."""
    apparent_family_id: str
    """The family the creature showed until now, the `family_id` of the template it appeared as."""
    categories: tuple[str, ...] = ()
    """The creature's own [`categories`][osrlib.core.monsters.MonsterTemplate.categories]."""


class EvasionEvent(Event):
    """The party escaped or the monsters gave chase.

    [`Evade`][osrlib.crawl.commands.Evade] and a formation retreat in
    [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] both report an immediate escape with
    `encounter.evasion.succeeded`. The encounter ends in the same result.

    On a hex, either command can report `encounter.evasion.pursuit`. The same command runs a day of flight.
    Read [`FlightEvent`][osrlib.crawl.events.FlightEvent] for the result if the chase lasts all day.

    In a dungeon, `Evade` reports `encounter.evasion.pursuit` and runs the first round of the chase
    ([`PursuitEvent`][osrlib.crawl.events.PursuitEvent]). A retreat that starts a dungeon chase emits no
    `EvasionEvent`. Send [`Wait`][osrlib.crawl.commands.Wait] to run the first round.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"encounter.evasion.succeeded", "encounter.evasion.pursuit"})
    """`encounter.evasion.succeeded` when the party is away clean, `encounter.evasion.pursuit`
    when the monsters pursue after `Evade` or a retreat on a hex."""

    event_type: Literal["evasion"] = "evasion"
    """The event type, `evasion`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party knows whether it's being followed."""


class EvasionRolledEvent(Event):
    """The referee's chance of escape and result for a party fleeing on a hex.

    The roll follows an [`Evade`][osrlib.crawl.commands.Evade] on a hex or a retreat from battle there, when something
    gives chase. An [`EvasionEvent`][osrlib.crawl.events.EvasionEvent] then tells the players how it went.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"encounter.evasion.rolled"})
    """The only message code this event uses."""

    event_type: Literal["evasion_rolled"] = "evasion_rolled"
    """The event type, `evasion_rolled`, which identifies this class in serialized form."""
    code: str = "encounter.evasion.rolled"
    """The message code, always `encounter.evasion.rolled`."""
    visibility: Literal[Visibility.REFEREE] = Visibility.REFEREE
    """Referee visibility. The chance would tell the players how fast their pursuers are."""
    chance: int
    """The percentage from [`evasion_chance`][osrlib.core.wilderness.evasion_chance]."""
    roll: int | None = None
    """The percentile roll, or `None` for an automatic result (0% or 100%)."""
    escaped: bool
    """Whether the party got away."""


class FlightEvent(Event):
    """The party has run from its pursuers for a day in the open.

    Read this after any [`HexEnteredEvent`][osrlib.crawl.events.HexEnteredEvent] to show which way the party ran
    and whether it got away. If nobody is left to run or to chase by the end of the day, there's no flight event.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {"encounter.flight.caught", "encounter.flight.pursued", "encounter.flight.sheltered"}
    )
    """With `encounter.flight.pursued`, the party can try [`Evade`][osrlib.crawl.commands.Evade] again.
    With `encounter.flight.caught`, the pursuers are in melee range. With `encounter.flight.sheltered`, the
    encounter ends on a town hex. Send [`EnterTown`][osrlib.crawl.commands.EnterTown] to go inside."""

    event_type: Literal["flight"] = "flight"
    """The event type, `flight`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party knows which way it ran and who is behind it."""
    day: int
    """Which day of the flight has ended, counting from one."""
    direction: str | None
    """The [`HexDirection`][osrlib.crawl.region.HexDirection] in which the party left the hex, or `None` if it's still
    there."""


class FlightRolledEvent(Event):
    """The referee's rolls for direction and capture at the end of a day of flight.

    The party can turn aside from the rolled direction. Use the following
    [`FlightEvent`][osrlib.crawl.events.FlightEvent] for the direction the players see.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"encounter.flight.rolled"})
    """The only message code this event uses."""

    event_type: Literal["flight_rolled"] = "flight_rolled"
    """The event type, `flight_rolled`, which identifies this class in serialized form."""
    code: str = "encounter.flight.rolled"
    """The message code, always `encounter.flight.rolled`."""
    visibility: Literal[Visibility.REFEREE] = Visibility.REFEREE
    """Referee visibility. The players see only where the party ran and whether it was caught."""
    heading: int
    """The d6 for the direction, clockwise from 1 for north. The party turns aside from water and the map's edge."""
    catch_up: int | None = None
    """The d2 for faster pursuers, who catch the party on a 1. `None` when nobody rolls, because they aren't faster,
    the party reached a town, or it can no longer run."""


class PursuitEvent(Event):
    """One round of a dungeon chase, including any distraction, escape or capture.

    Emitted by [`Evade`][osrlib.crawl.commands.Evade] for the first round of the chase.
    Each further round comes from [`Wait`][osrlib.crawl.commands.Wait], to keep running,
    or [`DropItems`][osrlib.crawl.commands.DropItems], to drop something behind the party
    as it runs.

    A capture opens battle at once. An escape, a distraction, or a door that stops every
    pursuer ends the encounter. A
    chase that lasts [`PURSUIT_ROUND_CAP`][osrlib.crawl.encounter.PURSUIT_ROUND_CAP] rounds
    ends in an escape and tires the party out, which arrives as
    [`ExhaustionEvent`][osrlib.crawl.events.ExhaustionEvent].
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {
            "encounter.pursuit.round",
            "encounter.pursuit.distracted",
            "encounter.pursuit.escaped",
            "encounter.pursuit.caught",
            "encounter.pursuit.blocked",
        }
    )
    """`encounter.pursuit.round` for a round where the chase goes on, `.distracted` when dropped
    treasure or food stops the pursuers, `.escaped` when the party gets clear, `.caught` when
    the pursuers close to arm's length and battle opens, and `.blocked` when the door the party
    fled through with [`Evade.through`][osrlib.crawl.commands.Evade.through] stops every pursuer.
    The `.blocked` event doesn't identify the groups the door stopped or the reason."""

    event_type: Literal["pursuit"] = "pursuit"
    """The event type, `pursuit`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party can see how close the chase is."""
    round: int
    """Which round of the chase this is, counting from one."""
    gap_feet: int
    """How far ahead of its nearest pursuer the party is, in feet, at the end of this round. It never
    goes below zero, and at five feet or less the pursuers have caught up."""


class ExhaustionEvent(Event):
    """The party became exhausted from a long chase, or rested long enough to recover.

    Running flat out for a long chase gives a party −2 to its attack and damage rolls
    and makes it 2 easier to hit, until it rests. `encounter.exhaustion.gained` comes
    from the [`Evade`][osrlib.crawl.commands.Evade], [`Wait`][osrlib.crawl.commands.Wait],
    or [`DropItems`][osrlib.crawl.commands.DropItems] whose round ends a chase that lasted
    [`PURSUIT_ROUND_CAP`][osrlib.crawl.encounter.PURSUIT_ROUND_CAP] rounds.
    `encounter.exhaustion.recovered` comes from the
    [`Rest`][osrlib.crawl.commands.Rest] that completes three turns of rest since the
    chase.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {"encounter.exhaustion.gained", "encounter.exhaustion.recovered"}
    )
    """`encounter.exhaustion.gained` when the chase exhausts the party,
    `encounter.exhaustion.recovered` when enough rest clears it."""

    event_type: Literal["exhaustion"] = "exhaustion"
    """The event type, `exhaustion`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the penalty is on the party's character sheets."""


class LootDroppedEvent(Event):
    """Treasure joined the pile on the party's dungeon cell or hex.

    - `exploration.loot.placed` means [`GrantItem`][osrlib.crawl.commands.GrantItem],
      [`GrantCoins`][osrlib.crawl.commands.GrantCoins], or
      [`GrantValuable`][osrlib.crawl.commands.GrantValuable] placed goods without naming a recipient.
    - `encounter.loot.dropped` reports what slain monsters carried, including a slain NPC adventurer's
      gear. A group leaves its shared treasure if all its members died. Routed monsters take theirs
      with them. When anything drops, [`end_encounter`][osrlib.crawl.encounter.end_encounter] reports
      it after any [`MonsterDefeatedEvent`][osrlib.crawl.events.MonsterDefeatedEvent] and before
      [`EncounterEndedEvent`][osrlib.crawl.events.EncounterEndedEvent].

    The event lists only the additions. Read [`PlayerView.piles`][osrlib.crawl.views.PlayerView.piles]
    for the whole pile. Use [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure] with `feature_id="pile"`
    to pick it up.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"encounter.loot.dropped", "exploration.loot.placed"})
    """The two message codes for additions to a pile from monsters or grants."""

    event_type: Literal["loot_dropped"] = "loot_dropped"
    """The event type, `loot_dropped`, which identifies this class in serialized form."""
    code: str = "encounter.loot.dropped"
    """`encounter.loot.dropped` for slain monsters or `exploration.loot.placed` for a grant to the ground."""
    visibility: Visibility = Visibility.PLAYER
    """Players see what went into the pile."""
    item_ids: tuple[str, ...] = ()
    """What went into the pile, as a catalog id for each unit of mundane gear and an instance id for
    each valuable and each magic item. An unidentified magic item has its instance id, so its true
    nature stays hidden."""
    coins_gp_value: int = 0
    """The coins that went into the pile, as their value in gold pieces."""
    coins: Coins = Coins()
    """The same coins by denomination, so a client can show the exact amount, and every
    coin of a small amount that `coins_gp_value` rounds down to zero."""
    item_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call one of each item in `item_ids`, keyed by the same id, such as
    `{"sword": "sword", "magic-item-0003": "potion", "valuable-0007": "gem"}`. Each name is the name that
    [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] has for that id, so an unidentified magic
    item has its masked name, such as `"potion"` or `"shield with a faint aura"`, and never its true name. The names
    are the ones the party knew when the event happened. A client that replays an event log, or that didn't keep a
    view, can name the items from the event. It's empty on an event from a log written before the field existed."""
    item_names_plural: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call two or more of each item in `item_names`, with the same keys, such as `{"sword": "swords"}`,
    from [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural]. Use it with a count of
    your own."""
    valuable_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """Names of gems and jewellery by instance ID, such as `{"valuable-0007": "Prior's chain of office"}`.
    Use the name as in [`PlayerView.valuable_names`][osrlib.crawl.views.PlayerView.valuable_names].
    For an unnamed piece, use its kind from `item_names`. This mapping is empty when the event lists
    no named pieces and in logs from osrlib 2.16.0 or earlier."""
    valuable_phrases: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call each piece in `valuable_names` in the middle of a sentence, with its article and its case, keyed by
    the same id, such as `{"valuable-0007": "the Prior's chain of office"}`, from
    [`PlayerView.valuable_phrases`][osrlib.crawl.views.PlayerView.valuable_phrases]. Put it in place of the kind in a
    sentence, as in "The fallen leave the Prior's chain of office behind", and use `item_names` for the pieces that
    aren't keys."""


class EncounterEndedEvent(Event):
    """The encounter is over, however it went.

    Emitted when the monsters are beaten or turned, or when the party gets away from them.
    The session goes back to `exploring`. The session then advances the clock to the start
    of the next turn, and to at least one full turn after the encounter opened, so time
    passes after this event even when the fight was short. The
    [`MonsterDefeatedEvent`][osrlib.crawl.events.MonsterDefeatedEvent]s and the
    [`LootDroppedEvent`][osrlib.crawl.events.LootDroppedEvent] come before it.

    An [`EncounterEndedPattern`][osrlib.crawl.triggers.EncounterEndedPattern] matches it. The pattern reads `outcome`
    and `monster_ids`, because the encounter is closed when the event is emitted.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"encounter.ended"})
    """The only message code this event uses."""

    event_type: Literal["encounter_ended"] = "encounter_ended"
    """The event type, `encounter_ended`, which identifies this class in serialized form."""
    code: str = "encounter.ended"
    """The message code, always `encounter.ended`. The ending is in `outcome`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party knows the encounter is behind it."""
    outcome: str
    """How it ended:

    - `"victory"`: every monster was slain or routed, in a battle or outside one.
    - `"evaded"`: the party got away before or during a fight.
    - `"escaped"`: the party got away at the end of a chase.
    - `"turned"`: undead were driven off.
    - `"parley"`: the party talked or paid its way past, through an
      [`EndEncounter`][osrlib.crawl.commands.EndEncounter].
    - `"departed"`: the party walked away from monsters that let it go, through an `EndEncounter`.
    """
    monster_ids: tuple[str, ...] = ()
    """The session ids of every creature the encounter held when it closed, group by group, the slain and the fled
    included. A creature's id still resolves through
    [`GameSession.combatant`][osrlib.crawl.session.GameSession.combatant] after the encounter closes. It's empty on an
    event that osrlib 2.28.0 or earlier wrote."""
    area_ref: str | None = None
    """The keyed area the encounter came from, as
    [`EncounterState.area_ref`][osrlib.crawl.encounter.EncounterState.area_ref] spells it, or `None` for a wandering
    or spawned encounter and on an event that osrlib 2.28.0 or earlier wrote."""


class BattleStartedEvent(Event):
    """The encounter became a battle.

    Emitted when a fight opens: by [`EngageBattle`][osrlib.crawl.commands.EngageBattle]
    when the party attacks, and by whichever command is running when the monsters attack.
    The monsters can attack the moment an encounter opens, when a parley goes wrong, when
    a hostile or uncertain stance turns to attack on a later round, when undead are
    presented with a holy symbol and not turned, or when a chase ends in capture.

    The session mode becomes `battle`, or `tactical` when the battle opens on a grid. In `battle`,
    [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] is the only play
    command the session accepts. There, the session doesn't place monsters on cells. Each
    monster group has a distance from the party, and closing in or pulling back changes it.

    The event states where everyone stands as the battle opens, so a battle screen can build its
    board from the battle's own events, even when the command that opened the encounter also starts
    the battle and runs the monsters' free round. In `battle`, a
    [`PartyRanksChangedEvent`][osrlib.crawl.events.PartyRanksChangedEvent] with the party's ranks
    and each group's front rank follows this event, and the command's later events change
    the board from there. On a grid, a [`BattlefieldSetEvent`][osrlib.crawl.events.BattlefieldSetEvent] and a
    [`CombatantPlacedEvent`][osrlib.crawl.events.CombatantPlacedEvent] for each living combatant on the field follow it
    instead. On a hex with [`Ruleset.combat_mode`][osrlib.core.ruleset.Ruleset.combat_mode] set to `"tactical"`, the
    events of groups that leave at once come before either. If every group leaves, neither follows.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"battle.started"})
    """The only message code this event uses."""

    event_type: Literal["battle_started"] = "battle_started"
    """The event type, `battle_started`, which identifies this class in serialized form."""
    code: str = "battle.started"
    """The message code, always `battle.started`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party is in it."""
    advance_feet: Annotated[Mapping[str, int], FrozenMap] = FrozenMap()
    """Each living member's advance as the battle opens, keyed by member id, which is zero: every
    member starts on the party line. It's what
    [`EncounterView.advance_feet`][osrlib.crawl.views.EncounterView.advance_feet] would show at that
    moment. An event written by osrlib 2.15.0 or earlier parses with it empty."""
    group_distance_feet: Annotated[Mapping[str, int], FrozenMap] = FrozenMap()
    """For every group in [`EncounterView.groups`][osrlib.crawl.views.EncounterView.groups], keyed by
    group id in the order the view lists the groups, its distance from the party line as the battle
    opens, in feet. Each value is what that group's
    [`EncounterGroupView.distance_feet`][osrlib.crawl.views.EncounterGroupView.distance_feet] would
    show at that moment. An event written by osrlib 2.15.0 or earlier parses with it empty."""
    group_member_ids: Annotated[Mapping[str, tuple[str, ...]], FrozenMap] = FrozenMap()
    """For every group, keyed by group id as in `group_distance_feet`, the ids of its members in the
    group's order, the dead included. They're the ids that
    [`EncounterGroupView.members`][osrlib.crawl.views.EncounterGroupView.members] lists. The groups'
    labels are on the [`EncounterStartedEvent`][osrlib.crawl.events.EncounterStartedEvent], in the
    same order, and on each [`EncounterGroupJoinedEvent`][osrlib.crawl.events.EncounterGroupJoinedEvent].
    An event written by osrlib 2.15.0 or earlier parses with it empty."""


class BattleRoundEvent(Event):
    """A battle round began.

    Emitted first by every
    [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound], before the
    declared spells and the initiative roll. In a transcript, group the rest of the
    round's events under it.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"battle.round.started"})
    """The only message code this event uses."""

    event_type: Literal["battle_round"] = "battle_round"
    """The event type, `battle_round`, which identifies this class in serialized form."""
    code: str = "battle.round.started"
    """The message code, always `battle.round.started`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: everyone knows which round it is."""
    round: int
    """Which round of this battle is starting, counting from one."""


class SpellDeclaredEvent(Event):
    """Pre-initiative spell declaration by a party member or NPC adventurer.

    Emitted at the start of a round by [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] (abstract
    combat) and [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound] (tactical combat) for each caster
    declaring a spell from memory (confused members who fail their confusion check have their declaration voided with no
    event). Taking damage or failing a saving throw before acting disrupts the spell and emits
    [`SpellDisruptedEvent`][osrlib.core.events.SpellDisruptedEvent].

    Examples:
        ```python
        from osrlib.crawl.events import SpellDeclaredEvent
        from osrlib.messages import format_message

        event = SpellDeclaredEvent(caster_id="character-0002", spell_id="sleep")
        print(format_message(event))
        # character-0002 begins casting sleep.
        ```
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"battle.spell.declared"})
    """The only message code this event uses."""

    event_type: Literal["spell_declared"] = "spell_declared"
    """The event type, `spell_declared`, which identifies this class in serialized form."""
    code: str = "battle.spell.declared"
    """The message code, always `battle.spell.declared`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility by default; set to `Visibility.REFEREE` in tactical combat when an invisible NPC caster
    declares a spell."""
    caster_id: str
    """Session ID of the casting party member or NPC adventurer."""
    spell_id: str
    """Catalog ID of the declared spell."""
    reversed: bool = False
    """`True` when the reversed form of a reversible spell was declared."""


class GroupMovedEvent(Event):
    """A monster group's distance from the party line changed.

    The party line is where the party stood when the encounter opened. Each group's distance is
    measured from it, and each party member stands at their own place on the same track, which
    [`MemberMovedEvent`][osrlib.crawl.events.MemberMovedEvent] reports. When every member the
    monsters can see has fallen back behind the line, the line moves back to the foremost of them,
    and every group's distance grows by the same amount, because nobody moved toward or away from
    anyone. A [`PartyLineMovedEvent`][osrlib.crawl.events.PartyLineMovedEvent] reports
    that move, and [`BattleState.advance_feet`][osrlib.crawl.battle.BattleState.advance_feet]
    describes it.

    Emitted by [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound]
    whenever a group's distance changes: monsters closing to strike, a broken group running
    away, and the whole party backing away from every group in a formation move. A member who
    closes on a group by themselves doesn't move the group, so that emits a `MemberMovedEvent`
    and no `GroupMovedEvent`.

    The event reports the group's distance right after its move, and the party's ranks and each
    group's front rank as they stand then. When the party line moves back later in the round, a
    `PartyLineMovedEvent` states the distances after that move. So a battle screen that starts
    from the player view before the round and applies each movement event's values in order draws
    every place the round's moves pass through, and ends where those moves leave the party and the
    groups. A member's distance to
    this group is the group's `distance_feet` minus the member's entry in
    [`EncounterView.advance_feet`][osrlib.crawl.views.EncounterView.advance_feet], and
    [`EncounterGroupView.member_distance_feet`][osrlib.crawl.views.EncounterGroupView.member_distance_feet]
    lists it for you in the player view after the round.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"battle.group.moved"})
    """The only message code this event uses."""

    event_type: Literal["group_moved"] = "group_moved"
    """The event type, `group_moved`, which identifies this class in serialized form."""
    code: str = "battle.group.moved"
    """The message code, always `battle.group.moved`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party watches them come on or draw off."""
    group_id: str
    """Which group moved, as its encounter group id."""
    label: str = ""
    """What to call one creature of the group that moved, such as `"goblin"`: the
    [`EncounterGroupView.label`][osrlib.crawl.views.EncounterGroupView.label] the player view shows for it, from
    the same function. Empty on an event written by osrlib 2.18.0 or earlier."""
    label_plural: str = ""
    """What to call two or more creatures of the group that moved, such as `"goblins"`: the
    [`EncounterGroupView.label_plural`][osrlib.crawl.views.EncounterGroupView.label_plural] the player view shows
    for it. Empty on an event written by osrlib 2.18.0 or earlier."""
    count: int | None = None
    """How many creatures of the group that moved are alive once it has moved, as
    [`EncounterGroupView.count`][osrlib.crawl.views.EncounterGroupView.count] would show it then, from the same
    function. Read it with `label` and `label_plural` to word one creature or several. `None` on an event written
    by osrlib 2.18.0 or earlier."""
    distance_feet: int
    """How far that group now is from the party line, in feet, after the move. A group that closes
    in stops within [`MELEE_RANGE_FEET`][osrlib.crawl.battle.MELEE_RANGE_FEET] of the nearest
    member it can see, where the two fight hand to hand."""
    ranks: tuple[tuple[str, ...], ...] = ()
    """The party's ranks toward the nearest group once the group has moved, nearest row first, each row in
    marching order. It's what [`EncounterView.ranks`][osrlib.crawl.views.EncounterView.ranks] would
    show at that moment, from the same code, so set the view's `ranks` to it as you play the round
    back. An event written by osrlib 2.15.0 or earlier parses with it empty."""
    front_rank: tuple[str, ...] = ()
    """The first row of `ranks`, or empty when `ranks` is empty. It's what
    [`EncounterView.front_rank`][osrlib.crawl.views.EncounterView.front_rank] would show at that
    moment. An event written by osrlib 2.15.0 or earlier parses with it empty."""
    group_front_ranks: Annotated[Mapping[str, tuple[str, ...]], FrozenMap] = FrozenMap()
    """For every group in [`EncounterView.groups`][osrlib.crawl.views.EncounterView.groups], keyed by
    group id, the members in its front rank within 5' of it once the group has moved, in marching order. Each
    value is what that group's
    [`EncounterGroupView.front_rank`][osrlib.crawl.views.EncounterGroupView.front_rank] would show at
    that moment, from the same code, so a group whose value is empty has nobody in melee with it.
    The keys are the groups the player view lists, and the values are party member ids, so the field
    contains no monster id. An event written by osrlib 2.15.0 or earlier parses with it empty."""


class MemberMovedEvent(Event):
    """A party member moved by themselves in an abstract battle, closing on a group or falling back.

    In an abstract battle, each group stands at a distance from the
    party line, the place where the party stood when the encounter opened. Each member stands at
    an advance, in feet, forward of that line toward the monsters. Every member starts the battle
    on the line, at an advance of zero.

    Emitted by [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] in the party's
    movement step, once for each member whose advance changes:

    - A member who declares `move="close"`, with a `move` action or with an `attack`, moves at
      their own encounter movement rate toward the group they named. They stop 5' from that group,
      and they never come closer than 5' to another group that's still in the fight. Before a
      battle on a hex moves to the grid, they stop 120' from a group that will fight.
    - A member who makes a `fighting_withdrawal` or a `retreat` that not every declarer makes moves
      back alone, at half their encounter rate or their full rate. Their advance goes down, and it
      can go below zero, behind the line.

    When the moves leave every member the monsters can see behind the line, the line moves back to
    the foremost of them at the end of the movement step, as
    [`BattleState.advance_feet`][osrlib.crawl.battle.BattleState.advance_feet] describes. A
    [`PartyLineMovedEvent`][osrlib.crawl.events.PartyLineMovedEvent] reports that move, and no
    distance between a member and a group changes.

    The events come in two runs, each in marching order: the members who fall back first, then
    the members who close. A member who closes while already within 5' of the group doesn't move,
    and the session emits nothing for them. A formation move, a defensive move that every declarer
    makes, moves the groups instead of the members, so it emits
    [`GroupMovedEvent`][osrlib.crawl.events.GroupMovedEvent]s and none of these.

    The event reports the member's advance right after their move, before the party line moves back,
    and the party's ranks and each group's front rank as the move leaves them. So it says who joins
    or leaves a melee with the move. The advance isn't always where the member stands once the round
    is over, because a `PartyLineMovedEvent` can follow. To draw where each member stands after the
    round, read [`EncounterView.advance_feet`][osrlib.crawl.views.EncounterView.advance_feet] and
    [`EncounterGroupView.member_distance_feet`][osrlib.crawl.views.EncounterGroupView.member_distance_feet]
    from the player view after the round.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"battle.member.moved"})
    """The only message code this event uses."""

    event_type: Literal["member_moved"] = "member_moved"
    """The event type, `member_moved`, which identifies this class in serialized form."""
    code: str = "battle.member.moved"
    """The message code, always `battle.member.moved`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party sees its own members move."""
    character_id: str
    """The member who moved, by party member id."""
    move: str
    """The move the member made: `"close"`, `"fighting_withdrawal"`, or `"retreat"`, as they
    declared it in [`BattleDeclaration.move`][osrlib.crawl.commands.BattleDeclaration.move]."""
    advance_feet: int
    """The member's advance right after the move, in feet forward of the party line. Zero is the line,
    and a negative value is behind it. When the party line moves back at the end of the movement step,
    every member's advance grows by the same amount, and this value isn't updated. Read
    [`EncounterView.advance_feet`][osrlib.crawl.views.EncounterView.advance_feet] after the round for
    where the member stands."""
    group_id: str
    """The group `distance_feet` is measured to. For a `close`, it's the group the member closed
    on. For a `fighting_withdrawal` or a `retreat`, it's the group nearest the member after the
    move, among the groups that haven't fled and still have a living member. When two are equally
    near, it's the one that comes first in
    [`EncounterView.groups`][osrlib.crawl.views.EncounterView.groups]."""
    group_label: str = ""
    """What to call one creature of the group in `group_id`, such as `"goblin"`: the
    [`EncounterGroupView.label`][osrlib.crawl.views.EncounterGroupView.label] the player view shows for it, from
    the same function. Empty on an event written by osrlib 2.18.0 or earlier."""
    group_label_plural: str = ""
    """What to call two or more creatures of the group in `group_id`, such as `"goblins"`: the
    [`EncounterGroupView.label_plural`][osrlib.crawl.views.EncounterGroupView.label_plural] the player view shows
    for it. Empty on an event written by osrlib 2.18.0 or earlier."""
    group_count: int | None = None
    """How many creatures of the group in `group_id` are alive once the member has moved, as
    [`EncounterGroupView.count`][osrlib.crawl.views.EncounterGroupView.count] would show it then, from the same
    function. Read it with `group_label` and `group_label_plural` to word one creature or several. `None` on an
    event written by osrlib 2.18.0 or earlier."""
    distance_feet: int
    """The member's distance to the group in `group_id` after the move, in feet. It's that group's
    distance from the party line minus `advance_feet`. At 5' or less, the member and the group can
    reach each other in melee."""
    ranks: tuple[tuple[str, ...], ...] = ()
    """The party's ranks toward the nearest group once the member has moved, nearest row first, each row in
    marching order. It's what [`EncounterView.ranks`][osrlib.crawl.views.EncounterView.ranks] would
    show at that moment, from the same code, so set the view's `ranks` to it as you play the round
    back. An event written by osrlib 2.15.0 or earlier parses with it empty."""
    front_rank: tuple[str, ...] = ()
    """The first row of `ranks`, or empty when `ranks` is empty. It's what
    [`EncounterView.front_rank`][osrlib.crawl.views.EncounterView.front_rank] would show at that
    moment. An event written by osrlib 2.15.0 or earlier parses with it empty."""
    group_front_ranks: Annotated[Mapping[str, tuple[str, ...]], FrozenMap] = FrozenMap()
    """For every group in [`EncounterView.groups`][osrlib.crawl.views.EncounterView.groups], keyed by
    group id, the members in its front rank within 5' of it once the member has moved, in marching order. Each
    value is what that group's
    [`EncounterGroupView.front_rank`][osrlib.crawl.views.EncounterGroupView.front_rank] would show at
    that moment, from the same code, so a group whose value is empty has nobody in melee with it.
    The keys are the groups the player view lists, and the values are party member ids, so the field
    contains no monster id. An event written by osrlib 2.15.0 or earlier parses with it empty."""


class MemberWithdrewEvent(Event):
    """A member who fell back alone traded places in the marching order with the member they named.

    Emitted by [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] in the party's
    movement step, right after the withdrawing member's
    [`MemberMovedEvent`][osrlib.crawl.events.MemberMovedEvent].

    A member who makes a fighting withdrawal or a retreat alone can name another member in
    [`replacement_id`][osrlib.crawl.commands.BattleDeclaration.replacement_id]. The two then
    trade places in the marching order, and the session emits this event. The trade moves
    nobody forward or back. It decides who stands in front among members at the same
    distance from a group who got there in the same round, and it's the marching order the
    party keeps after the battle.

    The trade happens only when the withdrawing member's move happens, and only while both
    members are alive. A member who can no longer move when the movement step comes doesn't
    fall back, so they don't trade places either, and the session emits neither event.

    Redraw a battle screen's marching order from this event, or read it again from
    [`PlayerView.party`][osrlib.crawl.views.PlayerView.party]. The trade can change who stands in
    front, so the event also states the party's ranks and each group's front rank as the trade leaves
    them.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"battle.member.withdrew", "battle.member.retreated"})
    """`battle.member.withdrew` for a fighting withdrawal and `battle.member.retreated` for a
    retreat."""

    event_type: Literal["member_withdrew"] = "member_withdrew"
    """The event type, `member_withdrew`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party sees its own marching order change."""
    character_id: str
    """The member who fell back, by party member id. They now have the replacement's place in the
    marching order."""
    replacement_id: str
    """The member they named, by party member id. They now have the withdrawing member's place in
    the marching order."""
    ranks: tuple[tuple[str, ...], ...] = ()
    """The party's ranks toward the nearest group once the two have traded places, nearest row first, each row in
    marching order. It's what [`EncounterView.ranks`][osrlib.crawl.views.EncounterView.ranks] would
    show at that moment, from the same code, so set the view's `ranks` to it as you play the round
    back. An event written by osrlib 2.15.0 or earlier parses with it empty."""
    front_rank: tuple[str, ...] = ()
    """The first row of `ranks`, or empty when `ranks` is empty. It's what
    [`EncounterView.front_rank`][osrlib.crawl.views.EncounterView.front_rank] would show at that
    moment. An event written by osrlib 2.15.0 or earlier parses with it empty."""
    group_front_ranks: Annotated[Mapping[str, tuple[str, ...]], FrozenMap] = FrozenMap()
    """For every group in [`EncounterView.groups`][osrlib.crawl.views.EncounterView.groups], keyed by
    group id, the members in its front rank within 5' of it once the two have traded places, in marching order. Each
    value is what that group's
    [`EncounterGroupView.front_rank`][osrlib.crawl.views.EncounterGroupView.front_rank] would show at
    that moment, from the same code, so a group whose value is empty has nobody in melee with it.
    The keys are the groups the player view lists, and the values are party member ids, so the field
    contains no monster id. An event written by osrlib 2.15.0 or earlier parses with it empty."""


class PartyLineMovedEvent(Event):
    """The party line moved back, so every member's advance and every group's distance grew by the same amount.

    The party line is where the party stood when the encounter opened, and each group's distance is
    measured from it. A group's distance never goes below zero, so the line moves back in two cases,
    as [`BattleState.advance_feet`][osrlib.crawl.battle.BattleState.advance_feet] describes:

    - At the end of the party's movement step, when every living member the monsters can see stands
      behind the line, the line moves back to the foremost of them. The event then comes after the
      step's [`MemberMovedEvent`][osrlib.crawl.events.MemberMovedEvent]s.
    - When a closing group would stop behind the line, the line moves back by the shortfall first.
      The event then comes right before that group's
      [`GroupMovedEvent`][osrlib.crawl.events.GroupMovedEvent].

    Emitted by [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound]. Nobody moves toward
    or away from anyone, so no distance between a member and a group changes, and the ranks stay as
    the last movement event gave them. A battle screen that draws positions relative to the line
    sets each member's advance and each group's distance from this event. One that draws only the
    gaps between the members and the groups can skip it. When every living member is invisible, the
    line stays where it is and the session emits nothing.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"battle.line.moved"})
    """The only message code this event uses."""

    event_type: Literal["party_line_moved"] = "party_line_moved"
    """The event type, `party_line_moved`, which identifies this class in serialized form."""
    code: str = "battle.line.moved"
    """The message code, always `battle.line.moved`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party sees itself give ground."""
    feet: int
    """How far the line moved back, in feet. Every advance and every group's distance grew by this
    much."""
    advance_feet: Annotated[Mapping[str, int], FrozenMap] = FrozenMap()
    """Each living member's advance once the line has moved, keyed by member id, in feet forward of
    the new line. It's what
    [`EncounterView.advance_feet`][osrlib.crawl.views.EncounterView.advance_feet] would show at that
    moment."""
    group_distance_feet: Annotated[Mapping[str, int], FrozenMap] = FrozenMap()
    """For every group in [`EncounterView.groups`][osrlib.crawl.views.EncounterView.groups], keyed by
    group id, its distance from the new line, in feet. Each value is what that group's
    [`EncounterGroupView.distance_feet`][osrlib.crawl.views.EncounterGroupView.distance_feet] would
    show at that moment."""


class PartyRanksChangedEvent(Event):
    """The party's ranks, or a group's front rank, changed in a battle without a move.

    The movement events, [`MemberMovedEvent`][osrlib.crawl.events.MemberMovedEvent],
    [`MemberWithdrewEvent`][osrlib.crawl.events.MemberWithdrewEvent], and
    [`GroupMovedEvent`][osrlib.crawl.events.GroupMovedEvent], state the ranks as each move leaves
    them. Other things change the ranks too. A member who dies leaves the rows, and the next member
    takes the place. A group that is wiped out or gets away can make another group the nearest one,
    which the rows measure toward. A group that splits adds a group with a front rank of its own.

    Emitted by [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound], and by any command that starts an
    abstract battle: [`EngageBattle`][osrlib.crawl.commands.EngageBattle], or the command that opens or continues an
    encounter when the monsters attack, such as a [`MoveParty`][osrlib.crawl.commands.MoveParty] into a room or a
    [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters]. When an abstract battle starts, one comes right after the
    [`BattleStartedEvent`][osrlib.crawl.events.BattleStartedEvent] and states the ranks as the battle opens. On a hex
    with [`Ruleset.combat_mode`][osrlib.core.ruleset.Ruleset.combat_mode] set to `"tactical"`, it comes after the events
    of any groups that leave at once. After that, the session compares the ranks with the values it last stated to the
    players, and the event comes right after the events of the step that changed them, whatever the step was. So a
    battle screen that starts from the player view before the round, or from the `BattleStartedEvent`, and applies the
    movement events, the [`PartyLineMovedEvent`][osrlib.crawl.events.PartyLineMovedEvent]s, and these events in order
    ends with the ranks and distances of the player view after the command. No event comes once the battle has ended or
    moved to a grid, because the positions end with it.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"battle.ranks.changed"})
    """The only message code this event uses."""

    event_type: Literal["party_ranks_changed"] = "party_ranks_changed"
    """The event type, `party_ranks_changed`, which identifies this class in serialized form."""
    code: str = "battle.ranks.changed"
    """The message code, always `battle.ranks.changed`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party sees who stands where."""
    ranks: tuple[tuple[str, ...], ...] = ()
    """The party's ranks toward the nearest group after the change, nearest row first, each row in
    marching order. It's what [`EncounterView.ranks`][osrlib.crawl.views.EncounterView.ranks] would
    show at that moment, from the same code."""
    front_rank: tuple[str, ...] = ()
    """The first row of `ranks`, or empty when `ranks` is empty. It's what
    [`EncounterView.front_rank`][osrlib.crawl.views.EncounterView.front_rank] would show at that
    moment."""
    group_front_ranks: Annotated[Mapping[str, tuple[str, ...]], FrozenMap] = FrozenMap()
    """For every group in [`EncounterView.groups`][osrlib.crawl.views.EncounterView.groups], keyed by
    group id, the members in its front rank within 5' of it after the change, in marching order.
    Each value is what that group's
    [`EncounterGroupView.front_rank`][osrlib.crawl.views.EncounterGroupView.front_rank] would show at
    that moment, from the same code. The keys are the groups the player view lists, and the values
    are party member ids, so the field contains no monster id."""


class FallenStruckEvent(Event):
    """A party member struck a fallen creature with a weapon, a bare hand, or a thrown flask.

    Emitted by [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] when a member's `attack`
    or thrown flask names a fallen creature in
    [`BattleDeclaration.targets`][osrlib.crawl.commands.BattleDeclaration.targets]. A blow at a body
    makes no attack roll, so this event comes in place of the
    [`AttackRolledEvent`][osrlib.core.events.AttackRolledEvent] an attack on a living creature gets.
    Each blow has one, so a member under *haste* who strikes twice has two. What the blow did follows
    it: a [`DamageDealtEvent`][osrlib.core.events.DamageDealtEvent], whose `keys` contain `fire` for a
    torch or burning oil, or a [`DamageAbsorbedEvent`][osrlib.core.events.DamageAbsorbedEvent] when the
    creature can't be harmed that way, such as by holy water when it isn't undead. So a client can word
    "Hild burns the fallen troll" from this event, the damage event's keys, and the creature's group in
    the player view.

    The event says nothing about whether the creature can get back up. Every fallen creature of a group
    that hasn't fled can be struck in this way, whether or not it regenerates.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"battle.fallen.struck"})
    """The only message code this event uses."""

    event_type: Literal["fallen_struck"] = "fallen_struck"
    """The event type, `fallen_struck`, which identifies this class in serialized form."""
    code: str = "battle.fallen.struck"
    """The message code, always `battle.fallen.struck`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party sees its own member strike the body."""
    character_id: str
    """The member who struck, by party member id."""
    target_id: str
    """The fallen creature, by its id in
    [`EncounterGroupView.members`][osrlib.crawl.views.EncounterGroupView.members], where its status is
    `"defeated"`."""
    group_id: str
    """The creature's group, by [`EncounterGroupView.id`][osrlib.crawl.views.EncounterGroupView.id]."""
    group_label: str = ""
    """What to call one creature of the group in `group_id`, such as `"goblin"`: the
    [`EncounterGroupView.label`][osrlib.crawl.views.EncounterGroupView.label] the player view shows for it, from
    the same function. Empty on an event written by osrlib 2.18.0 or earlier."""
    group_label_plural: str = ""
    """What to call two or more creatures of the group in `group_id`, such as `"goblins"`: the
    [`EncounterGroupView.label_plural`][osrlib.crawl.views.EncounterGroupView.label_plural] the player view shows
    for it. Empty on an event written by osrlib 2.18.0 or earlier."""
    group_count: int | None = None
    """How many creatures of the group in `group_id` are alive as the blow lands, before its damage, as
    [`EncounterGroupView.count`][osrlib.crawl.views.EncounterGroupView.count] would show it then, from the same
    function. Read it with `group_label` and `group_label_plural` to word one creature or several. The creature
    struck is dead, so it isn't in the count. `None` on an event written by osrlib 2.18.0 or earlier."""
    item_id: str | None = None
    """What the member struck with, as the declaration named it: a mundane weapon's catalog id, a magic
    weapon's instance id, or the flask's catalog id, such as `oil_flask`. It's `None` for a bare hand."""
    item_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call the item in `item_id`, keyed by that id, as
    [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] names it, so an unidentified magic
    weapon has its masked name. It's empty for a bare hand."""
    item_names_plural: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call two or more of the item in `item_names`, with the same key, from
    [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural]."""
    missile: bool = False
    """True when the blow was a shot, a thrown weapon, or a thrown flask, and False for a blow in melee."""


class HideAttemptedEvent(Event):
    """A party member tried to hide in shadows during a battle.

    Emitted by [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] in the party's
    movement step, after the members' moves, once for each member whose `hide` declaration
    resolves, in marching order. The member is then hiding, as
    [`EncounterView.hiding`][osrlib.crawl.views.EncounterView.hiding] shows.

    The event says only that the member tried. The session rolls the member's hide in shadows
    skill in secret, as the OSE SRD's "the thief does not immediately know if the attempt was
    successful" says, and reports the roll to the referee in a
    [`DetectionRolledEvent`][osrlib.crawl.events.DetectionRolledEvent] of kind
    `"hide_in_shadows"`. That event comes right after this one, so each member who hides adds
    the two events in this order, before the next member's. The players learn how it went from the
    [`AttackRolledEvent.back_stab`][osrlib.core.events.AttackRolledEvent.back_stab] of the
    member's back-stab from hiding.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"battle.hide.attempted"})
    """The only message code this event uses."""

    event_type: Literal["hide_attempted"] = "hide_attempted"
    """The event type, `hide_attempted`, which identifies this class in serialized form."""
    code: str = "battle.hide.attempted"
    """The message code, always `battle.hide.attempted`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party sees its own member slip into the shadows, but not whether the
    monsters noticed."""
    character_id: str
    """The member who tried to hide, by party member id."""


class MonsterFledEvent(Event):
    """A monster group broke and ran.

    Emitted by [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] when
    a group fails its morale check and flees. When a battle opens, or when a
    [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] adds a group to a running battle, it's
    also emitted for a group whose morale is so low that it never fights at all. That group leaves
    the battle at once, and a [`MonsterEscapedEvent`][osrlib.crawl.events.MonsterEscapedEvent] for
    it comes right after this event.

    When a cleric turns only some of a group, or a fear effect such as a wand of fear or *cause
    fear* frightens only some of it, the turned and afraid members leave the group and flee as a
    new group, and `group_id` is the new group's id. Then `source_group_id`, `monster_ids`, and
    `distance_feet` say which group they left, who they are, and where the new group stands, so a
    battle screen can draw the new group from the event. A fear effect used outside a battle, during an
    encounter or a pursuit, splits the group the same way, and the event comes in the result of the
    [`UseItem`][osrlib.crawl.commands.UseItem] that frightened them.

    A group that fails its morale check is still in the battle when this event comes, and
    [`EncounterGroupView.fleeing`][osrlib.crawl.views.EncounterGroupView.fleeing] is true from
    then on. It moves away each round. In an abstract battle, it has left once it's more than
    [`FLEE_EXIT_FEET`][osrlib.crawl.battle.FLEE_EXIT_FEET] from the party, or three times that on a hex, when
    [`EncounterGroupView.fled`][osrlib.crawl.views.EncounterGroupView.fled] becomes true. That
    happens in the round its move takes it that far. A group that breaks far enough away gets away
    in the round it breaks, and any other group in a later round. The result of the round in which
    it gets away contains a `MonsterEscapedEvent` for the group right after the group's
    [`GroupMovedEvent`][osrlib.crawl.events.GroupMovedEvent]. Its members still count as defeated
    for the experience award.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"battle.side.fled"})
    """The only message code this event uses."""

    event_type: Literal["monster_fled"] = "monster_fled"
    """The event type, `monster_fled`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party sees them break."""
    group_id: str
    """Which group broke, as its encounter group id."""
    label: str = ""
    """What to call one creature of the group in `group_id`, such as `"goblin"`: the
    [`EncounterGroupView.label`][osrlib.crawl.views.EncounterGroupView.label] the player view shows for it, from
    the same function. Empty on an event written by osrlib 2.18.0 or earlier."""
    label_plural: str = ""
    """What to call two or more creatures of the group in `group_id`, such as `"goblins"`: the
    [`EncounterGroupView.label_plural`][osrlib.crawl.views.EncounterGroupView.label_plural] the player view shows
    for it. Empty on an event written by osrlib 2.18.0 or earlier."""
    count: int | None = None
    """How many creatures of the group in `group_id` are alive as it breaks, as
    [`EncounterGroupView.count`][osrlib.crawl.views.EncounterGroupView.count] would show it then, from the same
    function. Read it with `label` and `label_plural` to word one creature or several. For a split, it's the new
    group's count, and `source_count` is the count of the group it left. `None` on an event written by osrlib
    2.18.0 or earlier."""
    source_group_id: str | None = None
    """For a split, the group the turned or afraid members left, which keeps its id and fights on.
    `None` when a whole group broke. An event written by osrlib 2.15.0 or earlier parses with it
    `None`."""
    monster_ids: tuple[str, ...] = ()
    """For a split, the ids of the members who left `source_group_id` and make up the new group
    `group_id`, in the order the new group lists them. They're the ids that
    [`EncounterGroupView.members`][osrlib.crawl.views.EncounterGroupView.members] lists, so move
    them from the source group's entry to a new entry. Empty when a whole group broke. An event
    written by osrlib 2.15.0 or earlier parses with it empty."""
    distance_feet: int | None = None
    """For a split, the new group's distance from the party line, in feet, which is the source
    group's distance. If the source group was approaching the grid on a hex, it's their distance from the party's
    anchor. The new group has the source group's label too. `None` when a whole group
    broke. An event written by osrlib 2.15.0 or earlier parses with it `None`."""
    source_count: int | None = None
    """For a split, how many creatures of `source_group_id` are alive once the turned or afraid members have left
    it, as [`EncounterGroupView.count`][osrlib.crawl.views.EncounterGroupView.count] would show it then. `None` when
    a whole group broke, and on an event written by osrlib 2.18.0 or earlier."""


class MonsterEscapedEvent(Event):
    """A monster group got away and left the battle, or left the encounter outside a battle.

    In an abstract battle, a group that's running leaves once it stands farther than
    [`FLEE_EXIT_FEET`][osrlib.crawl.battle.FLEE_EXIT_FEET], or three times that on a hex, from every living party
    member. A group
    runs when it fails its morale check, or when its living members are all turned or afraid. The
    session emits this event in the round the group's move takes it that far, right after that
    group's [`GroupMovedEvent`][osrlib.crawl.events.GroupMovedEvent]. That's a round that
    [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] resolves, or the monsters'
    free first round, which the command that opens the battle resolves.

    A group whose morale score is 2 never fights, so it gets away as it enters the battle, either
    when the battle opens or when a [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] adds it
    to a battle that's already running. The command that brings the group into the battle then
    emits this event right after that group's
    [`MonsterFledEvent`][osrlib.crawl.events.MonsterFledEvent].

    A group whose living members are all turned or afraid can also end up farther than
    `FLEE_EXIT_FEET` from every living member without a move of its own: a group turned where it
    stands 130' away, or a group the party leaves behind by falling back before the group's next
    move. Such a group counts as gone, so once no other group is left fighting, the battle ends.
    The session then marks each such group fled and emits this event for it right before the
    [`BattleEndedEvent`][osrlib.crawl.events.BattleEndedEvent].

    In a tactical battle, a group gets away once every living monster of it has left the battlefield. On a
    wilderness hex, a running group more than 120 feet from the party also gets away when the battle moves to the grid,
    or as the next round is declared when it's still off the field. In both cases, one of its monsters has to be able to
    move. A group that's held, or that has a movement rate of 0, stays.

    Outside a battle, a group whose living members are all turned or afraid gets away as the
    encounter round closes, so the command that takes the round, such as a
    [`Wait`][osrlib.crawl.commands.Wait] or the [`UseItem`][osrlib.crawl.commands.UseItem] of a
    wand of fear, emits this event. When no other monster is left to meet, the encounter ends in
    the same result, and the [`EncounterEndedEvent`][osrlib.crawl.events.EncounterEndedEvent]
    comes after this event.

    The session emits one of these events for a group in the same command result in which
    [`EncounterGroupView.fled`][osrlib.crawl.views.EncounterGroupView.fled] becomes true, and
    never in any other result, so you can tell that the group got away from the event stream
    alone. When the escape leaves no group fighting, the battle ends in the same result, and the
    [`BattleEndedEvent`][osrlib.crawl.events.BattleEndedEvent] comes after this event.

    The group stays in [`EncounterView.groups`][osrlib.crawl.views.EncounterView.groups] with
    `fled` true, and the session refuses every declaration aimed at it with
    `battle.declaration.unknown_group`. When the encounter ends, its living members count as
    defeated for the experience award, as `routed` in their
    [`MonsterDefeatedEvent`][osrlib.crawl.events.MonsterDefeatedEvent]s.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"battle.side.escaped"})
    """The only message code this event uses."""

    event_type: Literal["monster_escaped"] = "monster_escaped"
    """The event type, `monster_escaped`, which identifies this class in serialized form."""
    code: str = "battle.side.escaped"
    """The message code, always `battle.side.escaped`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party sees the group get away."""
    group_id: str
    """Which group got away, as its encounter group id."""
    label: str = ""
    """What to call one creature of the group, such as `"goblin"`: the
    [`EncounterGroupView.label`][osrlib.crawl.views.EncounterGroupView.label] the player view shows for it, from
    the same function. Empty on an event written by osrlib 2.18.0 or earlier."""
    label_plural: str = ""
    """What to call two or more creatures of the group, such as `"goblins"`: the
    [`EncounterGroupView.label_plural`][osrlib.crawl.views.EncounterGroupView.label_plural] the player view shows
    for it. Empty on an event written by osrlib 2.18.0 or earlier."""
    count: int | None = None
    """How many creatures of the group are alive as it gets away, as
    [`EncounterGroupView.count`][osrlib.crawl.views.EncounterGroupView.count] would show it then, from the same
    function. Read it with `label` and `label_plural` to word one creature or several. `None` on an event written
    by osrlib 2.18.0 or earlier."""


class MonstersLeftBehindEvent(Event):
    """A group that ran left its helpless members lying where they were.

    Emitted by [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] when
    a broken group has members who can't move, like those asleep, paralysed, or held.

    The runners stay in the original group and go on fleeing. The ones left behind become
    a new group at the distance where the side broke, so the party can finish them,
    take what they carry, or walk past.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"battle.group.left_behind"})
    """The only message code this event uses."""

    event_type: Literal["monsters_left_behind"] = "monsters_left_behind"
    """The event type, `monsters_left_behind`, which identifies this class in serialized form."""
    code: str = "battle.group.left_behind"
    """The message code, always `battle.group.left_behind`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party can see who was abandoned."""
    group_id: str
    """The new group the helpless members were put into."""
    source_group_id: str
    """The group that ran off without them."""
    label: str = ""
    """What to call one creature of the new group, such as `"goblin"`: the
    [`EncounterGroupView.label`][osrlib.crawl.views.EncounterGroupView.label] the player view shows for it, from
    the same function. Empty on an event written by osrlib 2.18.0 or earlier."""
    label_plural: str = ""
    """What to call two or more creatures of the new group, such as `"goblins"`: the
    [`EncounterGroupView.label_plural`][osrlib.crawl.views.EncounterGroupView.label_plural] the player view shows
    for it. Empty on an event written by osrlib 2.18.0 or earlier."""
    count: int
    """How many were left behind."""
    monster_ids: tuple[str, ...] = ()
    """The ids of the members left behind, which make up the new group `group_id`, in the order it
    lists them. They're the ids that
    [`EncounterGroupView.members`][osrlib.crawl.views.EncounterGroupView.members] lists, so move
    them from the source group's entry to a new entry. An event written by osrlib 2.15.0 or earlier
    parses with it empty."""
    distance_feet: int | None = None
    """The new group's distance from the party line, in feet, which is where the source group stood
    when it ran. If the source group was approaching the grid on a hex, it's the distance from the party's anchor. The
    new group has the source group's label. An event written by osrlib 2.15.0 or
    earlier parses with it `None`."""
    source_count: int | None = None
    """How many creatures of `source_group_id` are alive once the helpless members have left it, as
    [`EncounterGroupView.count`][osrlib.crawl.views.EncounterGroupView.count] would show it then. The new group's
    count is `count`, because everyone left behind is alive. `None` on an event written by osrlib 2.18.0 or
    earlier."""


class MonsterDefeatedEvent(Event):
    """One monster was defeated, with the experience it's worth.

    Emitted when the encounter ends, once for each creature that was slain, ran away, or
    was turned, before the [`EncounterEndedEvent`][osrlib.crawl.events.EncounterEndedEvent].
    A creature the party got away from without defeating has no event.

    The session adds up their `xp` for the experience award. Under the default ruleset the
    award arrives as an [`AdventureXpAwardEvent`][osrlib.crawl.events.AdventureXpAwardEvent]
    when the trip ends. When
    [`Ruleset.xp_award_timing`][osrlib.core.ruleset.Ruleset.xp_award_timing] is set to award
    experience immediately, each survivor's
    [`XpAwardedEvent`][osrlib.crawl.events.XpAwardedEvent] arrives at the end of the
    encounter instead, before the `EncounterEndedEvent`.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"battle.monster.defeated"})
    """The only message code this event uses."""

    event_type: Literal["monster_defeated"] = "monster_defeated"
    """The event type, `monster_defeated`, which identifies this class in serialized form."""
    code: str = "battle.monster.defeated"
    """The message code, always `battle.monster.defeated`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party sees them fall or flee."""
    monster_id: str
    """The session id of the creature that was defeated."""
    template_id: str
    """What it was: a monster catalog id, or `"npc:<class id>"` for a defeated NPC adventurer.

    The template can be one the players never saw, such as a doppelganger they saw as a goblin, or a
    veteran whose level they couldn't tell. The player's copy of the event that
    [`player_copy`][osrlib.crawl.events.player_copy] returns has this field empty. Read `family_id`
    instead."""
    outcome: str
    """How it was defeated: `"slain"`, or `"routed"` when it ran away or was turned."""
    xp: int
    """What it's worth: the monster catalog's printed award, or the level-based award for an NPC
    adventurer.

    The player's copy of the event has it `0`, so the players don't learn each creature's award. The
    party's share reaches them later, in an
    [`AdventureXpAwardEvent`][osrlib.crawl.events.AdventureXpAwardEvent] or the
    [`XpAwardedEvent`][osrlib.crawl.events.XpAwardedEvent] of each survivor, as a total for every
    monster defeated."""
    family_id: str | None = None
    """What the players saw it as: the
    [`EncounterGroupView.family_id`][osrlib.crawl.views.EncounterGroupView.family_id] that the player
    view showed for its group. `None` when the view showed none, as for a group of NPC adventurers or a
    group whose members come from more than one family, and on an event recorded by osrlib 2.14.1 or
    earlier."""
    group_id: str | None = None
    """The id of the encounter group it was in when the encounter ended, as
    [`EncounterGroupView.id`][osrlib.crawl.views.EncounterGroupView.id] gave it. Read `group_label` to name the
    creature as the players saw it. `None` on an event recorded by osrlib 2.14.1 or earlier."""
    group_label: str = ""
    """What to call one creature of the group in `group_id`, such as `"goblin"`: the
    [`EncounterGroupView.label`][osrlib.crawl.views.EncounterGroupView.label] the player view shows for it, from
    the same function. Empty on an event written by osrlib 2.18.0 or earlier."""
    group_label_plural: str = ""
    """What to call two or more creatures of the group in `group_id`, such as `"goblins"`: the
    [`EncounterGroupView.label_plural`][osrlib.crawl.views.EncounterGroupView.label_plural] the player view shows
    for it. Empty on an event written by osrlib 2.18.0 or earlier."""
    group_count: int | None = None
    """How many creatures of the group in `group_id` are alive when the encounter ends, as
    [`EncounterGroupView.count`][osrlib.crawl.views.EncounterGroupView.count] would show it then, from the same
    function. Read it with `group_label` and `group_label_plural` to word one creature or several. A creature that
    ran away is alive, so it counts, and a slain one doesn't. `None` on an event written by osrlib 2.18.0 or
    earlier."""


class BattleEndedEvent(Event):
    """The battle is over: won, quit, or lost.

    Emitted by [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound]. A
    battle can also end in the command that opened it, before any
    `ResolveBattleRound`: every group's morale is too low to fight, or the monsters'
    free round leaves no party member standing.

    A victory ends the encounter in the same result. After a retreat, monsters able to
    give chase start a chase, and the session goes back to `encounter` mode. Otherwise
    the encounter ends. A defeat means nobody is left standing, and a
    [`GameOverEvent`][osrlib.crawl.events.GameOverEvent] follows in the same result. A round that ends with no living
    member able to act, while a monster that can act is still in the fight, slays the paralysed and sleeping members
    as it ends, so it ends in defeat too.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {"battle.ended.victory", "battle.ended.fled", "battle.ended.defeat"}
    )
    """`battle.ended.victory` when no opposition is left fighting, `battle.ended.fled` when the
    party pulled out, and `battle.ended.defeat` when the party fell."""

    event_type: Literal["battle_ended"] = "battle_ended"
    """The event type, `battle_ended`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party is in the fight and sees how it ends."""


class HoardGeneratedEvent(Event):
    """The engine rolled treasure and put it in a cache, before the party has found it.

    Emitted when the party first enters an area whose author declared treasure, on the
    cell it enters, and when monsters the author placed in an area appear with their lair
    hoard, on the area's first cell. The goods go into a cache on that cell, which the
    party empties with [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure], passing the
    cache's id as `feature_id` while standing on the cell.

    It has referee visibility, and it lists everything: telling the players would be
    telling them what is in the room. A referee front end, or an LLM running the game,
    reads it to know what is there.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"treasure.hoard.generated"})
    """The only message code this event uses."""

    event_type: Literal["hoard_generated"] = "hoard_generated"
    """The event type, `hoard_generated`, which identifies this class in serialized form."""
    code: str = "treasure.hoard.generated"
    """The message code, always `treasure.hoard.generated`."""
    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: the party learns what the cache contains when it takes the treasure."""
    cache_ref: str
    """The id of the cache the treasure went into, like `"cache-0001"`. Pass it as `feature_id` to
    [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure] from the cache's cell."""
    treasure_types: tuple[str, ...] = ()
    """The treasure-type letters that were rolled, one entry per roll, so a hoard rolled from two
    letters lists both. Treasure rolled on the unguarded-treasure table has `("unguarded",)`."""
    coins_gp_value: int = 0
    """The coins in the hoard, as their value in gold pieces."""
    coins: Coins = Coins()
    """The same coins by denomination, so a client can show the exact amount, and every
    coin of a small amount that `coins_gp_value` rounds down to zero."""
    valuable_ids: tuple[str, ...] = ()
    """The instance ids of the gems and jewellery in the hoard."""
    magic_item_ids: tuple[str, ...] = ()
    """The instance ids of the magic items in the hoard."""


class ItemUsedEvent(Event):
    """A magic item was used: a potion drunk, a scroll read, a device fired.

    Emitted by [`UseItem`][osrlib.crawl.commands.UseItem] outside battle and by
    [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] for an item used
    in a battle. Whatever the item does follows in the same result as kernel events. A member
    can give a potion to another member to drink, and `target_id` is then the drinker's id.

    Using an item for the first time identifies it, so an
    [`ItemIdentifiedEvent`][osrlib.crawl.events.ItemIdentifiedEvent], and a
    [`CurseRevealedEvent`][osrlib.crawl.events.CurseRevealedEvent] for a cursed item,
    come just before this one. Using an identified device that has no charges left emits no
    event: the session refuses the command with `items.device.inert`, and the party loses
    nothing. A use of an unidentified one reports `items.device.unusable`. Charges never
    appear on any event, because only the referee knows how many uses an item has left.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {
            "items.potion.drunk",
            "items.potion.mixed",
            "items.scroll.read",
            "items.scroll.cursed",
            "items.device.activated",
            "items.item.no_effect",
            "items.scroll.misread",
            "items.scroll.unusable",
            "items.device.unusable",
        }
    )
    """`items.potion.drunk` for a potion taken on its own, `items.potion.mixed` when it meets
    another still in effect, which ends both and paralyses the drinker for three turns,
    `items.scroll.read` for a scroll, `items.scroll.cursed` for a cursed scroll, which curses its
    reader, and `items.device.activated` for a rod, staff, or wand.

    Four codes report a command of an item the party hasn't identified that puts nothing to work. The command
    was accepted because the player view doesn't show what the item does, it cost the round or the member's action,
    and nothing was cast, conjured, or spent:

    - `items.item.no_effect`: an item other than a potion, a scroll, or a device that has no power a command sets
      off. The item stays unidentified. In a battle it's also the outcome for such an item that a monster's attack
      identified between the declaration and the magic phase.
    - `items.scroll.unusable`: a spell scroll whose list the reader's class can't use. The scroll stays unidentified.
    - `items.scroll.misread`: a scroll the reader read without putting it to work, a spell scroll whose cast can't
      take the read or a protection scroll read by a silenced member. The read identifies the scroll.
    - `items.device.unusable`: a rod, staff, or wand used in a way the device can't be used: by a class that can't
      use it, with no charges left, outside a battle for a staff whose only power is its strike, or at something it
      can't act on. No charge is spent, and the device stays unidentified."""

    event_type: Literal["item_used"] = "item_used"
    """The event type, `item_used`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party watched it happen."""
    character_id: str
    """The member who used the item. For a potion, that's the member who carried it, whoever drank it."""
    instance_id: str
    """The instance id of the item used, never its catalog id, so an event about an item the
    party hasn't identified doesn't reveal what the item is."""
    manual: tuple[str, ...] = ()
    """The item's printed text, for an item whose effect the engine doesn't resolve, like a treasure
    map, or the curse's text for a cursed scroll whose curse the engine doesn't apply. A use of the
    staff of power or wizardry that strikes no group has the staff's text too, because the use is
    one of the staff's other powers, like the cone of cold. Empty when the engine resolved the
    effect itself, as it does a staff's strike. Show these lines to the players and rule on them
    yourself."""
    target_id: str | None = None
    """The member who drank the potion, on `items.potion.drunk` and `items.potion.mixed`, when the
    member in `character_id` gave it to another member to drink. The potion's effect, and the sickness
    of mixed potions, land on this member.

    It's `None` when the member who used the potion drank it, and on every other code. Name the drinker
    in [`UseItem.target_id`][osrlib.crawl.commands.UseItem.target_id], or in the one id of a `use_item`
    declaration's [`targets`][osrlib.crawl.commands.BattleDeclaration.targets]."""
    item_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call the item in `instance_id`, keyed by that id, such as `{"magic-item-0003": "potion of healing"}`.
    Each name is the name that [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] has for that id,
    so an unidentified magic item has its masked name, such as `"potion"` or `"shield with a faint aura"`, and never
    its true name. The first use of an item identifies it, and that use's
    [`ItemIdentifiedEvent`][osrlib.crawl.events.ItemIdentifiedEvent] comes earlier in the same result, so the name
    is always the item's true display name, the same as that event's `display_name`. A potion drunk or a scroll read
    is used up, so no view built after the command names it. A client that replays an event log, or that didn't keep
    a view, can name the items from the event. It's empty on an event from a log written before the field
    existed."""
    item_names_plural: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call two or more of each item in `item_names`, with the same keys, such as
    `{"magic-item-0003": "potions of healing"}`, from
    [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural]. Use it with a count of your
    own."""


class ItemIdentifiedEvent(Event):
    """A magic item was identified, and the party now knows what it is.

    Emitted the first time an item is used in a way that reveals it, which can happen
    in [`UseItem`][osrlib.crawl.commands.UseItem],
    [`EquipItem`][osrlib.crawl.commands.EquipItem], and
    [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound], and when the
    referee identifies it with [`IdentifyItem`][osrlib.crawl.commands.IdentifyItem].

    A bag of holding is identified the first time it takes treasure: when the treasure that its carrier's identified
    bags don't hold weighs more than 600 coins, under every encumbrance option. The session checks for that after
    every accepted command, so any accepted command after which it holds emits this event, such as
    [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure], [`GrantCoins`][osrlib.crawl.commands.GrantCoins], or
    [`SellTreasure`][osrlib.crawl.commands.SellTreasure]. A command whose trigger or quest reward grants treasure
    has the event in its result too, from the nested command. The event comes after the command's other events,
    ahead of a [`GameOverEvent`][osrlib.crawl.events.GameOverEvent].

    Before this, player-visible events contain the item's `instance_id` and its masked name, such as
    `"potion"`, in their `item_names`. After it, you can show the party the name of the item whose
    catalog id is `template_id`, and the item events that follow name it by `display_name`.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"items.item.identified"})
    """The only message code this event uses."""

    event_type: Literal["item_identified"] = "item_identified"
    """The event type, `item_identified`, which identifies this class in serialized form."""
    code: str = "items.item.identified"
    """The message code, always `items.item.identified`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: this is the moment the party learns what it has."""
    instance_id: str
    """The instance id of the item, the same id the earlier events contained."""
    template_id: str
    """What it turned out to be, as its magic item catalog id."""
    display_name: str = ""
    """What to call the item now that the party knows it, the template's
    [`display_name`][osrlib.core.items.MagicItemTemplate.display_name], like `"potion of healing"`.

    It's here because the command that identifies an item can also use it up, like a potion drunk
    before the party knew what it was. Then no view names it by its true name, because the view built
    after the command no longer shows the item and the view from before showed it masked. When the
    item is still carried, the view's
    [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] has the same name under
    `instance_id` and `template_id`."""
    display_name_plural: str = ""
    """What to call two or more of the item, the template's
    [`display_name_plural`][osrlib.core.items.MagicItemTemplate.display_name_plural], like
    `"potions of healing"`."""


class CurseRevealedEvent(Event):
    """The curse on a cursed item is now known, and the item can't be taken off.

    Emitted when the party learns of a cursed item's curse: when the item is used, or worn
    so that its curse takes hold, or when the referee identifies it with
    [`IdentifyItem`][osrlib.crawl.commands.IdentifyItem]. It comes right after the
    [`ItemIdentifiedEvent`][osrlib.crawl.events.ItemIdentifiedEvent] when the item wasn't
    identified yet. From then on the member can't drop, give away, or unequip the item until
    a *remove curse* lifts the curse.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"items.curse.revealed"})
    """The only message code this event uses."""

    event_type: Literal["curse_revealed"] = "curse_revealed"
    """The event type, `curse_revealed`, which identifies this class in serialized form."""
    code: str = "items.curse.revealed"
    """The message code, always `items.curse.revealed`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the bearer learns about the curse when it takes hold."""
    character_id: str
    """The member who has the cursed item."""
    instance_id: str
    """The instance id of the cursed item."""
    template_id: str
    """What the item is, as its magic item catalog id."""
    item_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call the item in `instance_id`, keyed by that id, such as `{"magic-item-0003": "ring of weakness"}`.
    Each name is the name that [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] has for that id,
    so an unidentified magic item has its masked name, such as `"potion"` or `"shield with a faint aura"`, and never
    its true name. The curse is revealed only on an identified item, so the name is the item's true display name,
    which names the item that `template_id` already identifies. A client that replays an event log, or that didn't
    keep a view, can name the items from the event. It's empty on an event from a log written before the field
    existed."""
    item_names_plural: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call two or more of each item in `item_names`, with the same keys, such as
    `{"magic-item-0003": "rings of weakness"}`, from
    [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural]. Use it with a count of your
    own."""


class NpcPartySpawnedEvent(Event):
    """The engine generated an NPC adventuring party and added it to the session.

    Emitted by the referee's
    [`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty] and by a wandering roll
    that comes up adventurers, before the encounter opens.

    It has referee visibility and contains the whole roster. What the party sees is the
    [`EncounterStartedEvent`][osrlib.crawl.events.EncounterStartedEvent], which labels
    them as adventurers and contains a count. The party learns their classes and levels by
    talking or by fighting.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"encounter.npc_party.spawned"})
    """The only message code this event uses."""

    event_type: Literal["npc_party_spawned"] = "npc_party_spawned"
    """The event type, `npc_party_spawned`, which identifies this class in serialized form."""
    code: str = "encounter.npc_party.spawned"
    """The message code, always `encounter.npc_party.spawned`."""
    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: the players see only the label and the count on the encounter event."""
    party_kind: str
    """The party type, `"basic"` or `"expert"`. High-level wilderness parties use `"expert"`."""
    npc_ids: tuple[str, ...]
    """The session ids of its members, in roster order. The other three tuples line up with this
    one."""
    class_ids: tuple[str, ...]
    """Each member's class, as a class catalog id."""
    levels: tuple[int, ...]
    """Each member's level."""
    alignment: str
    """The party's alignment, as a lowercase [`Alignment`][osrlib.core.alignment.Alignment] value."""


class AdventureXpAwardEvent(Event):
    """The return award for a trip, including the total XP from monsters and treasure and each survivor's share.

    Under the default rules, the command that settles the [`Expedition`][osrlib.crawl.states.Expedition]
    emits this event if the total is positive and a living participant remains in the party. A positive
    share produces an [`XpAwardedEvent`][osrlib.crawl.events.XpAwardedEvent] for each survivor, followed by a
    [`CharacterLeveledUpEvent`][osrlib.crawl.events.CharacterLeveledUpEvent] if that member gains a level.

    The gain in coins, gems, and jewellery includes retainer wages paid during the trip. Treasure left
    behind earns nothing. Spending before the trip ends reduces the gain, even in town.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.xp.adventure_award"})
    """The only message code this event uses."""

    event_type: Literal["adventure_xp_award"] = "adventure_xp_award"
    """The event type, `adventure_xp_award`, which identifies this class in serialized form."""
    code: str = "session.xp.adventure_award"
    """The message code, always `session.xp.adventure_award`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party sees what it earned."""
    monster_xp: int
    """What the defeated creatures were worth, added up across the whole delve."""
    treasure_xp: int
    """What the recovered treasure was worth, one experience point per gold piece of value gained
    since the party left town, and never less than zero."""
    share: int
    """What each survivor receives: the total divided by the number of survivors, rounded down.
    When it rounds down to zero, no `XpAwardedEvent` follows. A retainer and a companion count as
    survivors, as any living member does, so this number is the same for every survivor. A retainer
    or a companion then keeps only the `xp_share_pct` of it that their
    [`XpAwardedEvent`][osrlib.crawl.events.XpAwardedEvent] states."""
    survivors: tuple[str, ...]
    """The living members who took part, in marching order, including retainers and companions.
    Treasure carried by dead members counts, but they take no share."""


class TreasureSoldEvent(Event):
    """Valuables were sold in town, and the coins are in the purse.

    Emitted by [`SellTreasure`][osrlib.crawl.commands.SellTreasure], one event for each
    member whose valuables were sold. Gems and jewellery sell for their full listed
    value, so selling them neither adds to nor takes from the treasure the experience
    award counts.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"town.treasure.sold"})
    """The only message code this event uses."""

    event_type: Literal["treasure_sold"] = "treasure_sold"
    """The event type, `treasure_sold`, which identifies this class in serialized form."""
    code: str = "town.treasure.sold"
    """The message code, always `town.treasure.sold`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party made the sale."""
    character_id: str
    """The member who sold them and now has the coins."""
    instance_ids: tuple[str, ...]
    """The instance ids of the valuables that were sold."""
    gp_value: int
    """What they fetched, in gold pieces."""
    item_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call one of each item in `instance_ids`, keyed by the same id, such as
    `{"valuable-0007": "gem", "valuable-0008": "piece of jewellery"}`. Each name is the name that
    [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] has for that id. The names are the ones the
    party knew when the event happened. The items have left the party, so no view built after the command names
    them. A client that replays an event log, or that didn't keep a view, can name the items from the event. It's
    empty on an event from a log written before the field existed."""
    item_names_plural: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call two or more of each item in `item_names`, with the same keys, such as
    `{"valuable-0007": "gems"}`, from
    [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural]. Use it with a count of your
    own."""
    valuable_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """The own name of each gem and piece of jewellery in `instance_ids` that has one, keyed by the same id, such as
    `{"valuable-0007": "Prior's chain of office"}`. Each name is the name that
    [`PlayerView.valuable_names`][osrlib.crawl.views.PlayerView.valuable_names] has for that id, so a piece that the
    treasure tables rolled isn't a key, and `item_names` names it by its kind. The member carried the pieces, so the
    view built before the command named them, and no view built after it does. Show the name in place of the kind in a
    list. It's empty on an event that lists no such piece, and on an event from a log that osrlib 2.16.0 or earlier
    wrote."""
    valuable_phrases: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call each piece in `valuable_names` in the middle of a sentence, with its article and its case, keyed by
    the same id, such as `{"valuable-0007": "the Prior's chain of office"}`, from
    [`PlayerView.valuable_phrases`][osrlib.crawl.views.PlayerView.valuable_phrases]. Put it in place of the kind in a
    sentence, as in "Wren sells the Prior's chain of office", and use `item_names` for the pieces that aren't keys."""
    valuable_values_gp: Annotated[Mapping[str, int], FrozenMap] = FrozenMap()
    """What each valuable in `instance_ids` fetched, in gold pieces, keyed by the same id, such as
    `{"valuable-0007": 600}`. The values add up to `gp_value`. Use it for a line such as "Wren sells the Prior's chain
    of office for 600 gp". It's empty on an event that osrlib 2.36.0 or earlier wrote."""
    valuable_authored_ids: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """The authored id of each valuable in `instance_ids` that has one, keyed by the same instance id, such as
    `{"valuable-0007": "jade_idol"}`: the [`ValuableSpec.id`][osrlib.crawl.dungeon.ValuableSpec.id] or the
    [`GrantValuable.id`][osrlib.crawl.commands.GrantValuable.id] that a
    [`TreasureSoldPattern`][osrlib.crawl.triggers.TreasureSoldPattern] matches. The players' copy keeps it. They
    already have the id: the player view's inventory shows it for a piece a member carries, and
    [`ItemAcquiredEvent.valuable_authored_ids`][osrlib.crawl.events.ItemAcquiredEvent.valuable_authored_ids] has it
    when any member takes the piece, a companion the referee controls included, whose inventory the view never shows.
    It's empty on an event that lists no
    such piece, and on one that osrlib 2.36.0 or earlier wrote."""


class HealingPurchasedEvent(Event):
    """The party paid for a temple service, and the temple cast it.

    Emitted by [`PurchaseHealing`][osrlib.crawl.commands.PurchaseHealing] in town,
    followed by the kernel events of the spell the temple casts. The fee can come from
    more than one member, so `payers` and `payments_cp` show which purses paid and how
    much each one paid.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"town.healing.purchased"})
    """The only message code this event uses."""

    event_type: Literal["healing_purchased"] = "healing_purchased"
    """The event type, `healing_purchased`, which identifies this class in serialized form."""
    code: str = "town.healing.purchased"
    """The message code, always `town.healing.purchased`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party bought it."""
    character_id: str
    """The member the service was cast on. Their purse is charged first, but the party covers
    whatever is left, so read `payers` for who actually paid."""
    service: str
    """Which service was bought, as its key in
    [`HEALING_SERVICES`][osrlib.crawl.exploration.HEALING_SERVICES], like `"cure_light_wounds"`."""
    cost_gp: int
    """What it cost, in gold pieces."""
    payers: tuple[str, ...] = ()
    """The ids of the members whose purses paid, in the order they were charged: the treated
    member first, then the rest of the party in marching order, dead members included. Each purse
    pays as much of the fee still owed as its coins' value covers, down to the last copper piece, until the
    fee is paid. A member whose purse paid nothing isn't listed. It's empty on an event loaded from
    a save written before the field existed."""
    payments_gp: tuple[int, ...] = ()
    """The shares in `payers` order when every share is a whole number of gold pieces. Empty when any share
    includes a fraction of a gold piece or `payers` is empty."""
    payments_cp: tuple[int, ...] = Field(default=(), exclude_if=not_)
    """The exact amounts in copper pieces in `payers` order. Empty for a free service or an older log."""


class FlagSetEvent(Event):
    """A session flag was written.

    Emitted by the referee's [`SetFlag`][osrlib.crawl.commands.SetFlag]. Flags are
    where the session records state. An adventure's triggers and gates can depend on a flag
    through a [`FlagEqualsCondition`][osrlib.crawl.gates.FlagEqualsCondition], and you can
    store anything else you need there.

    It has referee visibility, because flags record the game's state, not events in the
    story the players see.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.flag.set"})
    """The only message code this event uses."""

    event_type: Literal["flag_set"] = "flag_set"
    """The event type, `flag_set`, which identifies this class in serialized form."""
    code: str = "session.flag.set"
    """The message code, always `session.flag.set`."""
    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: flags are bookkeeping that the players don't see."""
    key: str
    """Which flag was written."""
    value: str | int | bool
    """What it was set to. Writing an existing key replaces its value."""


class MonstersSpawnedEvent(Event):
    """Monsters were put into the session by the referee.

    Emitted by [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters], first in its
    result. When no encounter is open, the events of the encounter's opening follow. When
    one is open, the monsters join it as a new group.

    It has referee visibility. It names the monsters by catalog id and by the template's display
    name, and lists the session ids of the new instances. The party learns which monsters arrived from
    [`EncounterStartedEvent`][osrlib.crawl.events.EncounterStartedEvent] when the
    encounter opens, or from
    [`EncounterGroupJoinedEvent`][osrlib.crawl.events.EncounterGroupJoinedEvent] when the
    monsters join an open one.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.monsters.spawned"})
    """The only message code this event uses."""

    event_type: Literal["monsters_spawned"] = "monsters_spawned"
    """The event type, `monsters_spawned`, which identifies this class in serialized form."""
    code: str = "session.monsters.spawned"
    """The message code, always `session.monsters.spawned`."""
    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: this is bookkeeping, not a moment in the fiction."""
    template_id: str
    """What was spawned, as a monster catalog id."""
    monster_ids: tuple[str, ...]
    """The session ids of the new instances, in spawn order. Every later event about
    those creatures refers to them by these ids."""
    display_name: str = ""
    """The template's [`display_name`][osrlib.core.monsters.MonsterTemplate.display_name], like
    `"giant centipede"` for `centipede_giant`, for a line about one monster. An event loaded from a
    save written before the field existed has an empty string, and
    [`format_message`][osrlib.messages.format_message] names the monsters by `template_id`."""
    display_name_plural: str = ""
    """The template's [`display_name_plural`][osrlib.core.monsters.MonsterTemplate.display_name_plural],
    like `"giant centipedes"`, for a line about more than one. It's empty on an event loaded from a
    save written before the field existed."""


class XpAwardedEvent(Event):
    """One character was awarded experience.

    Emitted wherever an award is made: after the
    [`AdventureXpAwardEvent`][osrlib.crawl.events.AdventureXpAwardEvent] on
    [`TravelToTown`][osrlib.crawl.commands.TravelToTown], and by the referee's
    [`AwardXP`][osrlib.crawl.commands.AwardXP]. When the ruleset is set to award experience
    immediately, it's also emitted at the end of an encounter in which monsters were
    defeated, and by a [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure] that takes
    coins, gems, or jewellery. When the award crosses a threshold, a
    [`CharacterLeveledUpEvent`][osrlib.crawl.events.CharacterLeveledUpEvent] for the same
    member follows it at once.

    A retainer or a companion keeps only part of an award, and `xp_share_pct` says how much. The
    session takes that percentage of `award`, rounded down, and then applies the class's
    adjustment, so `modified_award` is what's left after both.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.xp.awarded"})
    """The only message code this event uses."""

    event_type: Literal["xp_awarded"] = "xp_awarded"
    """The event type, `xp_awarded`, which identifies this class in serialized form."""
    code: str = "session.xp.awarded"
    """The message code, always `session.xp.awarded`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: it goes on the character's sheet."""
    character_id: str
    """The member who received it."""
    award: int
    """The award as the session handed it over, before the member's share and the character's
    adjustment. For an award the party divides, it's the member's even share, the same for a
    retainer as for a player character."""
    modified_award: int
    """The award after the member's `xp_share_pct` and then the class's prime-requisite adjustment,
    each rounded down. The character gains
    this much, except when it would raise them two levels: one award raises a character at most one
    level, so their total stops one point short of the level after next and the rest is lost. Then
    `clamped` is true and `gained` says how much the character got."""
    level_after: int
    """The member's level once the award was applied."""
    gained: int | None = None
    """The experience the character actually gained. It's less than `modified_award` when
    `clamped` is true, and `None` in an event recorded before osrlib 2.7.0."""
    clamped: bool = False
    """Whether the one-level limit cut the award, so the character gained less than
    `modified_award` and the rest was lost."""
    xp_share_pct: int = Field(default=100, ge=0, le=100)
    """How much of `award` the member kept before the class's adjustment, as a percentage: 100 for a
    player character, and the `xp_share_pct` of their record for a retainer or a companion, such as
    the 50 the SRD gives a retainer. The rest of the award is lost, and no other member gets it.

    The serialized event has the key only when the percentage is below 100, so an award to a player
    character serializes as it did before osrlib had retainers, and an event without the key reads
    back as 100."""

    @model_serializer(mode="wrap")
    def _omit_a_full_share(self, handler: SerializerFunctionWrapHandler):
        # An award to a player character serializes as it did before the field existed, so the event logs and the
        # golden files of games with no retainers and no companions don't change.
        # The method has no return annotation on purpose. Pydantic builds the serialization JSON schema of a model
        # with a wrap serializer from that annotation, so `-> dict[str, Any]` would replace the schema's properties
        # with a bare object, and with none it keeps the schema the fields give.
        dumped = handler(self)
        if self.xp_share_pct == 100:
            dumped.pop("xp_share_pct", None)
        return dumped


class CharacterLeveledUpEvent(Event):
    """A character crossed a threshold and gained a level.

    Emitted right after that member's
    [`XpAwardedEvent`][osrlib.crawl.events.XpAwardedEvent], for whichever award crossed
    the threshold. A character gains at most one level per award.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.level.gained"})
    """The only message code this event uses."""

    event_type: Literal["leveled_up"] = "leveled_up"
    """The event type, `leveled_up`, which identifies this class in serialized form."""
    code: str = "session.level.gained"
    """The message code, always `session.level.gained`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the new level goes on the character's sheet."""
    character_id: str
    """The member who gained the level."""
    level_before: int
    """The member's level before the award."""
    level_after: int
    """The member's level after the award, one higher."""
    hp_gained: int
    """How many hit points were added, the die and the constitution adjustment together, or the
    flat bonus past the class's last Hit Die."""
    hp_roll: int | None
    """The hit die that was rolled, or `None` past the class's last Hit Die, where levels bring a
    flat bonus and no die."""
    con_applied: bool
    """Whether the constitution adjustment was applied, which happens only when a die was rolled."""
    title: str | None
    """The class's title for the new level, or `None` past the printed list of titles."""


class TimeAdvancedEvent(Event):
    """The referee moved the clock.

    Emitted by [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime], after the events of the
    time that passed. Effects run out, lights burn out, and the session uses up provisions
    for each day crossed, and those events arrive in the same result. No wandering-monster
    check and no fatigue check runs: a referee moving the clock decides what happens.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.time.advanced"})
    """The only message code this event uses."""

    event_type: Literal["time_advanced"] = "time_advanced"
    """The event type, `time_advanced`, which identifies this class in serialized form."""
    code: str = "session.time.advanced"
    """The message code, always `session.time.advanced`."""
    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: the players see what the time passing does, not the command that passed it."""
    n: int
    """How many units were asked for: the command's `n`, or what its `n_dice` rolled, at least 1."""
    unit: str
    """Which unit, as a lowercase [`TimeUnit`][osrlib.core.clock.TimeUnit] value: `"round"`,
    `"turn"`, or `"day"`."""
    rounds_total: int
    """The round after advancing time. Read the same value from
    [`GameSession.clock`][osrlib.crawl.session.GameSession.clock] as `game.clock.rounds`."""


class GameOverEvent(Event):
    """The party fell or gave up on a rescue, ending play in `game_over`.

    During play, the engine emits this event when the last standing member dies, turns to stone, or quits
    during [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers]. A member stands while they're alive
    and free of petrification. When a fallen party gives up on a rescue,
    [`LeaveAdventure`][osrlib.crawl.commands.LeaveAdventure] emits the event even if a newcomer stands.

    A battle is lost too when a round ends with no living member able to act, because each is paralysed, asleep,
    turned to stone, or dead, while a monster that can act is still in the fight. The paralysed and sleeping members
    die as the round ends, each with a [`DeathEvent`][osrlib.core.events.DeathEvent], so nobody is left standing, and
    this event follows the `battle.ended.defeat` [`BattleEndedEvent`][osrlib.crawl.events.BattleEndedEvent] with the
    same `cause`.

    Check the mode after processing all events. A [`PlaceParty`][osrlib.crawl.commands.PlaceParty]
    can bring the party out of `game_over` to town for a rescue. Buy *raise dead* with
    [`PurchaseHealing`][osrlib.crawl.commands.PurchaseHealing] or use [`AddMember`][osrlib.crawl.commands.AddMember]
    to bring in a magic-user who can cast *stone to flesh*. Until one of the members in
    [`PartyState.fallen`][osrlib.crawl.states.PartyState.fallen] stands again, the party can't win,
    enter a dungeon, or settle its trip. To continue without a rescue, use
    [`CarryOn`][osrlib.crawl.commands.CarryOn] with characters who stayed in town before the fall.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.game_over"})
    """The only message code this event uses."""

    event_type: Literal["game_over"] = "game_over"
    """The event type, `game_over`, which identifies this class in serialized form."""
    code: str = "session.game_over"
    """The message code, always `session.game_over`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: it's the party's ending."""
    cause: Literal["party_fallen"] | None = None
    """The code `"party_fallen"` for both a fall and an abandoned rescue. When reading logs from osrlib 2.18.0
    or earlier, the engine infers the code from the old English reason. An unknown reason leaves `cause` as `None`."""

    @model_validator(mode="before")
    @classmethod
    def _cause_from_the_reason(cls, data: Any) -> Any:
        """Give an event from an older log the `cause` its `reason` stands for."""
        if isinstance(data, Mapping) and data.get("cause") is None and data.get("reason") == "the party has fallen":
            return {**data, "cause": "party_fallen"}
        return data


class DiceRolledEvent(Event):
    """The referee rolled dice for something the rules don't cover.

    Emitted by [`RollDice`][osrlib.crawl.commands.RollDice]. The dice come from
    [`ADJUDICATION_STREAM`][osrlib.crawl.session.ADJUDICATION_STREAM], which the session
    uses for no other roll, so a referee rolling for weather or a rumour never changes the
    dice for a later attack or save.

    It has referee visibility, because a referee's roll may be secret. Show it to the
    players yourself when you roll in the open.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"adjudication.dice_rolled"})
    """The only message code this event uses."""

    event_type: Literal["dice_rolled"] = "dice_rolled"
    """The event type, `dice_rolled`, which identifies this class in serialized form."""
    code: str = "adjudication.dice_rolled"
    """The message code, always `adjudication.dice_rolled`."""
    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: the referee decides what to share."""
    expression: str
    """What was rolled, as the dice expression that was asked for, like `"2d6+1"`."""
    total: int
    """The result, dice and modifier together."""
    rolls: tuple[int, ...]
    """Each die's result, in roll order, so you can show the dice in a transcript rather than
    only the sum."""


class TriggerFiredEvent(Event):
    """A trigger the adventure's author wrote fired.

    A trigger is a rule the adventure's author wrote: when a given event happens, run
    given commands. Emitted by [`MarkTriggerFired`][osrlib.crawl.commands.MarkTriggerFired]
    every time it runs, including for a trigger that has fired before. The session keeps
    only whether a trigger has fired, and these events are the record of each firing.

    It has referee visibility, because which trigger fired is part of how the adventure
    works, not part of the story the players see. Text the author wrote for the players
    goes in the journal and arrives as a
    [`JournalEntryAddedEvent`][osrlib.crawl.events.JournalEntryAddedEvent] or as one of
    the quest events.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.trigger.fired"})
    """The only message code this event uses."""

    event_type: Literal["trigger_fired"] = "trigger_fired"
    """The event type, `trigger_fired`, which identifies this class in serialized form."""
    code: str = "session.trigger.fired"
    """The message code, always `session.trigger.fired`."""
    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: which triggers an adventure has is hidden from the players."""
    trigger_id: str
    """Which trigger fired, as the id the adventure gave it."""
    narrative: str | None = None
    """The text the author wrote for this firing, or `None`. The author wrote it, not the engine,
    and [`format_message`][osrlib.messages.format_message] adds it after the line it builds from the
    code. This event has referee visibility, so the players don't see this text. Text meant for
    them belongs in the journal."""
    speaker: str | None = None
    """Who the firing's text is attributed to, such as `"the bronze sentinel"`. This event has referee visibility, so
    the players don't see it. The engine fills it from the speaker of the trigger's
    [`NarrativeBlock`][osrlib.crawl.narrative.NarrativeBlock], and it's `None` when that block has no speaker. It's also
    `None` on an event loaded from a save written before the field existed."""
    name: str | None = None
    """The referee's label for the trigger, its [`TriggerSpec.name`][osrlib.crawl.triggers.TriggerSpec.name], or
    `None` when the trigger has none. This event has referee visibility, so the players never see it. It's also `None`
    on an event loaded from a save written before the field existed."""


class JournalEntryAddedEvent(Event):
    """A line of text was added to the session journal.

    Emitted by [`AddJournalEntry`][osrlib.crawl.commands.AddJournalEntry]. The
    journal is the party's record of the adventure. Lines are added in order and never
    changed, and the journal is part of what
    [`GameSession.view`][osrlib.crawl.session.GameSession.view] shows a player.

    Quest text also goes into the journal, but its quest event reports it, like
    [`QuestActivatedEvent`][osrlib.crawl.events.QuestActivatedEvent], with no
    `JournalEntryAddedEvent`, so the players aren't shown the same line twice. Read the
    whole journal from the view, and read these events to know when a line arrived.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.journal.entry_added"})
    """The only message code this event uses."""

    event_type: Literal["journal_entry_added"] = "journal_entry_added"
    """The event type, `journal_entry_added`, which identifies this class in serialized form."""
    code: str = "session.journal.entry_added"
    """The message code, always `session.journal.entry_added`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the journal is written for the players."""
    text: str
    """The line as it was written. It came from your code or from the adventure, not from the
    engine."""
    rounds: int
    """The round when the engine added the line. The stored journal entry has the same
    timestamp."""
    speaker: str | None = None
    """Who speaks the line, such as `"Sister Halda"`, or `None`. It's the command's `speaker`, which the
    [`Interpreter`][osrlib.crawl.interpreter.Interpreter] fills from the speaker of the trigger's
    [`NarrativeBlock`][osrlib.crawl.narrative.NarrativeBlock], and the stored journal entry has the same value. The
    players read it beside the line. It's also `None` on an event loaded from a save written before the field
    existed."""


class NoteRecordedEvent(Event):
    """A referee note was recorded, and no game state changed.

    Emitted by [`RecordNote`][osrlib.crawl.commands.RecordNote]. The
    [`Interpreter`][osrlib.crawl.interpreter.Interpreter] uses it to leave a
    machine-written note in the log when a consequence can't be applied, and referees
    use it for their margin notes.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.note.recorded"})
    """The only message code this event uses."""

    event_type: Literal["note_recorded"] = "note_recorded"
    """The event type, `note_recorded`, which identifies this class in serialized form."""
    code: str = "session.note.recorded"
    """The message code, always `session.note.recorded`."""
    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: a note is for the person running the game."""
    text: str
    """The note as it was written."""


class QuestActivatedEvent(Event):
    """A quest became active.

    Emitted by [`ActivateQuest`][osrlib.crawl.commands.ActivateQuest]. A quest whose
    `activation` is `None` is active from the start of the session, with no command
    and no event.

    It has player visibility, because the party knows the job it has taken on. The
    trigger that activated the quest stays hidden, like the trigger and flag events.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.quest.activated"})
    """The only message code this event uses."""

    event_type: Literal["quest_activated"] = "quest_activated"
    """The event type, `quest_activated`, which identifies this class in serialized form."""
    code: str = "session.quest.activated"
    """The message code, always `session.quest.activated`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party is being given the job."""
    quest_id: str
    """Which quest, as the id the adventure gave it."""
    name: str
    """The quest's display name, so you don't need the adventure to show it."""
    narrative: str | None = None
    """The offer text the author wrote, or `None` when there's none. The session adds the same line
    to the journal with no separate journal event, so the players see it once."""
    speaker: str | None = None
    """Who speaks the quest's text, such as `"Sister Halda"`, the same value
    [`QuestView.speaker`][osrlib.crawl.views.QuestView.speaker] shows. The players read it beside the text. The engine
    fills it from the speaker of the quest's [`NarrativeBlock`][osrlib.crawl.narrative.NarrativeBlock], and it's `None`
    when that block has no speaker, where the view shows the empty string. It's also `None` on an event loaded from a
    save written before the field existed."""


class ObjectiveRevealedEvent(Event):
    """A hidden objective was revealed, so the party can now be told what it's asked to do.

    Emitted by [`RevealObjective`][osrlib.crawl.commands.RevealObjective]. An
    objective the author didn't mark hidden is visible from the start and never
    gets this event.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.quest.objective_revealed"})
    """The only message code this event uses."""

    event_type: Literal["objective_revealed"] = "objective_revealed"
    """The event type, `objective_revealed`, which identifies this class in serialized form."""
    code: str = "session.quest.objective_revealed"
    """The message code, always `session.quest.objective_revealed`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party is being told what to do."""
    quest_id: str
    """The quest the objective belongs to."""
    quest_name: str = ""
    """The quest's display name, so you don't need the adventure to look it up. The engine
    always fills it. It's empty only on an event loaded from a save written before the field
    existed."""
    objective_id: str
    """Which objective, as the id the adventure gave it."""
    name: str = ""
    """The objective's display label: the name its author wrote, or its id when the author wrote
    none. Like `quest_name`, it's empty only on an event loaded from a save written before the field
    existed."""
    narrative: str | None = None
    """The offer text the author wrote for this objective, or `None`. The journal has the same
    line."""
    speaker: str | None = None
    """Who speaks the objective's text, such as `"Sister Halda"`. The players read it beside the text. The engine fills
    it from the speaker of the objective's [`NarrativeBlock`][osrlib.crawl.narrative.NarrativeBlock], and it's `None`
    when that block has no speaker. It's also `None` on an event loaded from a save written before the field existed."""


class ObjectiveCompletedEvent(Event):
    """One objective of a quest is done.

    Emitted by [`CompleteObjective`][osrlib.crawl.commands.CompleteObjective].
    Completing a hidden objective also reveals it, with no
    [`ObjectiveRevealedEvent`][osrlib.crawl.events.ObjectiveRevealedEvent], so the
    players may learn of an objective first from this event.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.quest.objective_completed"})
    """The only message code this event uses."""

    event_type: Literal["objective_completed"] = "objective_completed"
    """The event type, `objective_completed`, which identifies this class in serialized form."""
    code: str = "session.quest.objective_completed"
    """The message code, always `session.quest.objective_completed`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party sees its progress."""
    quest_id: str
    """The quest the objective belongs to."""
    quest_name: str = ""
    """The quest's display name. The engine always fills it. It's empty only on an event loaded from
    a save written before the field existed."""
    objective_id: str
    """Which objective was completed."""
    name: str = ""
    """The objective's display label: the name its author wrote, or its id when the author wrote
    none."""
    narrative: str | None = None
    """The progress text the author wrote, or `None`. The journal has the same line."""
    speaker: str | None = None
    """Who speaks the objective's text, such as `"Sister Halda"`. The players read it beside the text. The engine fills
    it from the speaker of the objective's [`NarrativeBlock`][osrlib.crawl.narrative.NarrativeBlock], and it's `None`
    when that block has no speaker. It's also `None` on an event loaded from a save written before the field existed."""


class QuestCompletedEvent(Event):
    """A quest is finished.

    Emitted by [`CompleteQuest`][osrlib.crawl.commands.CompleteQuest]. Whether the
    quest is done is the referee's ruling: the engine checks that the quest is
    active, not that every objective was completed.

    Rewards follow completion. A referee's `CompleteQuest` with `grant_rewards=True` includes them in
    the same result. To show a victory screen, wait for
    [`AdventureCompletedEvent`][osrlib.crawl.events.AdventureCompletedEvent]. It can follow immediately
    before rewards, or later when the party comes home.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.quest.completed"})
    """The only message code this event uses."""

    event_type: Literal["quest_completed"] = "quest_completed"
    """The event type, `quest_completed`, which identifies this class in serialized form."""
    code: str = "session.quest.completed"
    """The message code, always `session.quest.completed`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party learns the quest is done."""
    quest_id: str
    """Which quest was completed."""
    name: str
    """The quest's display name."""
    narrative: str | None = None
    """The completion text the author wrote, or `None`. The journal has the same line."""
    speaker: str | None = None
    """Who speaks the quest's text, such as `"Sister Halda"`, the same value
    [`QuestView.speaker`][osrlib.crawl.views.QuestView.speaker] shows. The players read it beside the text. The engine
    fills it from the speaker of the quest's [`NarrativeBlock`][osrlib.crawl.narrative.NarrativeBlock], and it's `None`
    when that block has no speaker, where the view shows the empty string. It's also `None` on an event loaded from a
    save written before the field existed."""


class QuestFailedEvent(Event):
    """A quest failed, and can no longer be completed.

    Emitted by [`FailQuest`][osrlib.crawl.commands.FailQuest], which the
    [`Interpreter`][osrlib.crawl.interpreter.Interpreter] issues when an event matches the quest's
    [`failure`][osrlib.crawl.quests.QuestSpec.failure] clause, and which a referee can issue too. A
    failed quest pays no rewards, so no reward events follow. It stays in
    [`PlayerView.quests`][osrlib.crawl.views.PlayerView.quests] with the status `failed`.

    The event doesn't say what made the quest fail. The players see that from the event that
    matched, such as a member's death, when it's one they can see, and from the author's text in
    `narrative`.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.quest.failed"})
    """The only message code this event uses."""

    event_type: Literal["quest_failed"] = "quest_failed"
    """The event type, `quest_failed`, which identifies this class in serialized form."""
    code: str = "session.quest.failed"
    """The message code, always `session.quest.failed`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party learns the quest is lost."""
    quest_id: str
    """Which quest failed, as the id the adventure gave it."""
    name: str
    """The quest's display name."""
    narrative: str | None = None
    """The failure text the author wrote, or `None`. The journal has the same line."""
    speaker: str | None = None
    """Who speaks the quest's text, such as `"Sister Halda"`, the same value
    [`QuestView.speaker`][osrlib.crawl.views.QuestView.speaker] shows. The players read it beside the text. The engine
    fills it from the speaker of the quest's [`NarrativeBlock`][osrlib.crawl.narrative.NarrativeBlock], and it's `None`
    when that block has no speaker, where the view shows the empty string."""


class AdventureCompletedEvent(Event):
    """The party won the adventure. Show the closing screen.

    The command that wins emits this event once, after any trip award, and the mode becomes `victory`.
    With [`QuestSpec.wins_on`][osrlib.crawl.quests.QuestSpec.wins_on] set to `"return"`, the party must be in
    a town that counts under [`Ruleset.winning_town`][osrlib.core.ruleset.Ruleset.winning_town] with no trip open.
    A [`QuestCompletedEvent`][osrlib.crawl.events.QuestCompletedEvent] in the dungeon
    can precede this event by many commands. Both events include the same completion text.

    With `"completion"` the party normally wins where it completes the quest. If the party has fallen,
    victory waits for a rescue and a return to town with no trip open.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.adventure.completed"})
    """The only message code this event uses."""

    event_type: Literal["adventure_completed"] = "adventure_completed"
    """The event type, `adventure_completed`, which identifies this class in serialized form."""
    code: str = "session.adventure.completed"
    """The message code, always `session.adventure.completed`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: it's the party's ending."""
    quest_id: str
    """The quest that concluded the adventure."""
    name: str = ""
    """That quest's display name. The engine always fills it. It's empty only on an event loaded
    from a save written before the field existed."""
    narrative: str | None = None
    """The quest's completion text, the same line as on its
    [`QuestCompletedEvent`][osrlib.crawl.events.QuestCompletedEvent], or `None`."""
    speaker: str | None = None
    """Who speaks the quest's text, such as `"Sister Halda"`, the same value
    [`QuestView.speaker`][osrlib.crawl.views.QuestView.speaker] shows. The players read it beside the text. The engine
    fills it from the speaker of the quest's [`NarrativeBlock`][osrlib.crawl.narrative.NarrativeBlock], and it's `None`
    when that block has no speaker, where the view shows the empty string. It's also `None` on an event loaded from a
    save written before the field existed."""


class AdventureLeftEvent(Event):
    """The party chose to end this visit in town or on the road.

    [`LeaveAdventure`][osrlib.crawl.commands.LeaveAdventure] emits this event on entering `left`.
    If the party gives up on a rescue, expect [`GameOverEvent`][osrlib.crawl.events.GameOverEvent] instead.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.adventure.left"})
    """The only message code this event uses."""

    event_type: Literal["adventure_left"] = "adventure_left"
    """The event type, `adventure_left`, which identifies this class in serialized form."""
    code: str = "session.adventure.left"
    """The message code, always `session.adventure.left`."""
    visibility: Visibility = Visibility.PLAYER
    """Players can see the departure."""


class AdventureResumedEvent(Event):
    """The party is back in an adventure it left earlier.

    [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure] emits this player event first. Use `rounds_away`
    to show how long the party was gone. Only the referee sees the events from that interval.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.adventure.resumed"})
    """The only message code this event uses."""

    event_type: Literal["adventure_resumed"] = "adventure_resumed"
    """The event type, `adventure_resumed`, which identifies this class in serialized form."""
    code: str = "session.adventure.resumed"
    """The message code, always `session.adventure.resumed`."""
    visibility: Visibility = Visibility.PLAYER
    """Players can see the return."""
    rounds_away: int = Field(ge=0)
    """How many rounds passed between leaving the adventure and coming back to it. A day is 8,640 rounds."""


class ItemsRemovedEvent(Event):
    """Items or coins left a party member's pack for good: a referee took them, or they paid the price of a use.

    Emitted by [`RemoveItem`][osrlib.crawl.commands.RemoveItem] and
    [`RemoveCoins`][osrlib.crawl.commands.RemoveCoins], and by
    [`UseFeature`][osrlib.crawl.commands.UseFeature] for a use with a
    [`price`][osrlib.crawl.dungeon.FeatureUseSpec.price], once for each member who pays part of it, before the
    [`FeatureUsedEvent`][osrlib.crawl.events.FeatureUsedEvent] of the act they paid for. What was removed has left the
    game, so update the member's inventory on screen. The event doesn't say why. The
    command does: read the `source` of the `RemoveItem` or `RemoveCoins`, either the one you
    executed or its entry in
    [`GameSession.command_log`][osrlib.crawl.session.GameSession.command_log]. When a
    trigger or a quest issued the command, `source` is its id.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.items.removed"})
    """The only message code this event uses."""

    event_type: Literal["items_removed"] = "items_removed"
    """The event type, `items_removed`, which identifies this class in serialized form."""
    code: str = "session.items.removed"
    """The message code, always `session.items.removed`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party knows what it no longer has."""
    character_id: str
    """The member who lost the items or coins."""
    item_ids: tuple[str, ...] = ()
    """The ids of what was removed: a mundane item's catalog id once for each unit, and the instance
    id of a magic item or a valuable. Empty when only coins were removed."""
    coins_gp_value: int = 0
    """The coins removed, as their value in gold pieces. 0 when only items were removed."""
    coins: Coins = Coins()
    """The same coins by denomination, so a client can show the exact amount, and every
    coin of a small amount that `coins_gp_value` rounds down to zero. For a
    [`RemoveCoins`][osrlib.crawl.commands.RemoveCoins] by `value_cp` and for a price, these are the coins that left the
    purse, before the change in `change` came back."""
    change: Coins = Coins()
    """The change that came back into the purse, by denomination, for a
    [`RemoveCoins`][osrlib.crawl.commands.RemoveCoins] by `value_cp` or for a price. The member paid the value of
    `coins` less the value of `change`, so a payment of 5 sp from a purse of gold has 1 gp in `coins` and 1 ep here.
    It's empty for a removal of items, for a removal of named coins, for a payment that needed no change, and on an
    event that osrlib 2.16.0 or earlier wrote."""
    item_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call one of each item in `item_ids`, keyed by the same id, such as
    `{"torch": "torch", "magic-item-0003": "potion"}`. Each name is the name that
    [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] has for that id, so an unidentified magic
    item has its masked name, such as `"potion"` or `"shield with a faint aura"`, and never its true name. The names
    are the ones the party knew when the event happened. The items have left the party, so no view built after the
    command names them. A client that replays an event log, or that didn't keep a view, can name the items from the
    event. It's empty on an event from a log written before the field existed."""
    item_names_plural: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call two or more of each item in `item_names`, with the same keys, such as `{"torch": "torches"}`,
    from [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural]. Use it with a count of
    your own."""
    valuable_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """The own name of each gem and piece of jewellery in `item_ids` that has one, keyed by the same id, such as
    `{"valuable-0007": "Prior's chain of office"}`. Each name is the name that
    [`PlayerView.valuable_names`][osrlib.crawl.views.PlayerView.valuable_names] has for that id, so a piece that the
    treasure tables rolled isn't a key, and `item_names` names it by its kind. The member carried the piece, so the view
    built before the command named it, and no view built after it does. Show the name in place of the kind in a list.
    It's empty on an event that lists no such piece, and on an event from a log that osrlib 2.16.0 or earlier wrote."""
    valuable_phrases: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call each piece in `valuable_names` in the middle of a sentence, with its article and its case, keyed by
    the same id, such as `{"valuable-0007": "the Prior's chain of office"}`, from
    [`PlayerView.valuable_phrases`][osrlib.crawl.views.PlayerView.valuable_phrases]. Put it in place of the kind in a
    sentence, as in "Wren no longer has the Prior's chain of office", and use `item_names` for the pieces that aren't
    keys."""


class MemberAddedEvent(Event):
    """A character joined or rejoined the party.

    [`AddMember`][osrlib.crawl.commands.AddMember], [`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit],
    [`JoinParty`][osrlib.crawl.commands.JoinParty], and an accepted
    [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer] announce a newcomer. For a hire,
    [`RetainerHiredEvent`][osrlib.crawl.events.RetainerHiredEvent] follows with the terms.
    For `AddMember` or `JoinParty`, read the command's `source` in
    [`GameSession.command_log`][osrlib.crawl.session.GameSession.command_log] to see why the character joined.

    [`Rejoin`][osrlib.crawl.commands.Rejoin] and [`CarryOn`][osrlib.crawl.commands.CarryOn] set `returned`
    and reuse the character's ID. A return can include dead or petrified characters. Refresh the view
    for the marching order and each member's condition after the time away.

    `kind` and `controller_id` say what role the member has and who gives their orders, so a client
    that seats players can seat the member with the right one. A member that `AddMember` or `EnrolRecruit` adds is
    a player character whose own player plays them. A member that `OfferRetainer` adds is a
    retainer, and their controller is the character who hired them. A member that `JoinParty` adds
    is a companion, and [`Ruleset.companion_control`][osrlib.core.ruleset.Ruleset.companion_control]
    decides who controls them.

    The players don't see the sheet of a companion the referee controls, so the event of one who joins that way
    has `shown_class_id`, and [`player_copy`][osrlib.crawl.events.player_copy] gives the players that class and
    no level. Their reduced entry is in
    [`PlayerView.companions`][osrlib.crawl.views.PlayerView.companions], under `character_id`.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.member.added"})
    """The only message code this event uses."""

    event_type: Literal["member_added"] = "member_added"
    """The event type, `member_added`, which identifies this class in serialized form."""
    code: str = "session.member.added"
    """The message code, always `session.member.added`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the players see who joins them."""
    character_id: str
    """The member's ID, such as `"character-0005"`. Use the same ID after a return."""
    name: str
    """The member's name, so you can show the event without looking up the party."""
    class_id: str
    """The new member's class id, like `"fighter"`."""
    level: int
    """The new member's experience level when they joined. When `shown_class_id` is set, read it only in the
    referee's event: the players' copy has `0` here, which means nothing, because the level is withheld from them."""
    kind: MemberKind = MemberKind.PLAYER_CHARACTER
    """What the new member is, as a [`MemberKind`][osrlib.crawl.party.MemberKind]: `player_character` for a
    member that [`AddMember`][osrlib.crawl.commands.AddMember] or
    [`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit] adds, and on an event from a log written before
    the field existed."""
    controller_id: str | None = None
    """Who gives the new member's orders: the id of a player character, whose player gives them, or
    `None` for the referee. A player character's is their id, the same as `character_id`, and an
    event with the kind `player_character` and no `controller_id` validates with that id. So does
    an event from a log written before either field existed, because every member was a player
    character then. A retainer's or a companion's event with no `controller_id` validates as
    `None`: neither gives their own orders, and the referee has them until a player character is
    given them. With [`Ruleset.referee`][osrlib.core.ruleset.Ruleset.referee] set to `"absent"`, `None` means that
    the party has no player character to control a companion."""
    shown_class_id: str | None = None
    """The class the players see, set only on the event of a companion who joins under the referee's control: the
    class the adventure's author wrote for the players to see, or the companion's own when the author wrote none.
    `None` on every other event, whose `class_id` and `level` the players see as they are.

    The players' copy keeps it, as the mark that the class in `class_id` is the one shown to the players and that
    `level` is withheld: the copy has this class in `class_id` too, and `0` in `level`, which a client doesn't
    show. Test this field, not the level, because a level of 0 can be a real level."""
    previous_kind: MemberKind | None = Field(default=None, exclude_if=not_)
    """The member's kind when they stayed behind. Compare it with `kind` when a retainer
    returns without their employer. `None` for a new member or an older log."""
    returned: bool = Field(default=False, exclude_if=not_)
    """Whether the member was in the party before, stayed behind in a town, and has now come back with a
    [`Rejoin`][osrlib.crawl.commands.Rejoin] or a [`CarryOn`][osrlib.crawl.commands.CarryOn]. A
    [`MemberJoinedPattern`][osrlib.crawl.triggers.MemberJoinedPattern] doesn't match such an event. The event's JSON has
    the field only when it's true."""

    @model_validator(mode="before")
    @classmethod
    def _controller_defaults_to_the_member(cls, data: Any) -> Any:
        return _own_controller(data, "character_id")


class MemberRemovedEvent(Event):
    """A member left the party during play.

    Remove the member from the marching order on screen. Check `waits_in_town` to see whether they can return.
    [`LeaveBehind`][osrlib.crawl.commands.LeaveBehind] lets a member wait unless the party has fallen.
    [`CarryOn`][osrlib.crawl.commands.CarryOn] reports `left_behind` for every
    member of the fallen party, all of whom leave permanently.

    Other departures include [`RemoveMember`][osrlib.crawl.commands.RemoveMember],
    [`LeaveParty`][osrlib.crawl.commands.LeaveParty], [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer],
    desertion, and quitting after [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers].
    When `given_to` is set and goods changed hands, the preceding
    [`ItemsGivenEvent`][osrlib.crawl.events.ItemsGivenEvent] lists those goods.

    A retainer who quits or is dismissed leaves with their mundane gear. The coins, gems, jewellery, and magic items
    they carried, and an item the adventure depends on, pass to their employer. When the employer is turned to
    stone, they pass to the first member in marching order who isn't. `given_to` identifies who received them.

    A `RemoveMember` that names an employer takes the employer's retainers out too. The event for
    the member the command named comes first, and one follows for each retainer, in marching
    order, with the employer's id in `removed_with`.

    A deserter leaves at the end of the command after which no encounter is open and a player character stands, so this
    event can follow the events of any command, such as the round that won a battle. The deserter takes everything they
    carry. An item the adventure depends on passes first to a member who still stands, with an `ItemsGivenEvent` just
    before this event, and `given_to` stays `None`, because the rest left with the deserter. A member whom a
    `LeaveBehind` takes out goes the same way.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.member.removed"})
    """The only message code this event uses."""

    event_type: Literal["member_removed"] = "member_removed"
    """The event type, `member_removed`, which identifies this class in serialized form."""
    code: str = "session.member.removed"
    """The message code, always `session.member.removed`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the players see who leaves them."""
    character_id: str
    """The id the member had, like `"character-0002"`. The session never gives it to another
    member, so earlier events that name it still mean this character."""
    name: str
    """The member's name, so you can show the event without the member at hand."""
    given_to: str | None = None
    """The recipient's ID for a transfer of the departing member's goods, or `None` for a departure without
    a designated recipient. For `RemoveMember` with `give_to`, that member took everything. A member
    who leaves in good order, with the reason `left`, `quit`, or `dismissed`, keeps their own gear, and this member
    took their coins, gems, jewellery, and magic items, and anything the adventure depends on. The
    [`ItemsGivenEvent`][osrlib.crawl.events.ItemsGivenEvent] just before this event lists them, and there's none
    when the leaving member carried none of those. A dismissed statue keeps its whole pack, so this is `None`. A
    deserter, and a member whom a `LeaveBehind` takes out, takes everything except what the adventure depends on, and
    this stays `None` even when that passed to another member. It also stays `None` for
    [`CarryOn`][osrlib.crawl.commands.CarryOn], which reports any transfers in town after the returns."""
    removed_with: str | None = None
    """The id of the member whose removal took this one out of the party too: the employer of a
    retainer who left because the employer did. `None` for the member the command named, and on
    an event from a log written before the field existed."""
    waits_in_town: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    """Whether the member joined [`PlayerView.away`][osrlib.crawl.views.PlayerView.away]. `False` means they
    left for good. `None` means an older event didn't record the answer."""
    reason: MemberLeaveReason = MemberLeaveReason.REMOVED
    """Why the member left, as a [`MemberLeaveReason`][osrlib.crawl.party.MemberLeaveReason]: `removed` for a
    `RemoveMember`, the retainers it takes out included, `deserted` for a retainer who fled after a failed loyalty
    check, `quit` for a retainer who failed the loyalty check after an adventure, `dismissed` for a retainer their
    employer let go, `left` for a companion a `LeaveParty` took out, `left_behind` for a dead or petrified member a
    `LeaveBehind` took out and for each member of the fallen party that a `CarryOn` goes on without, and `retired` for
    a player character who was standing when a `LeaveBehind` took them out. An event from a log written before the field
    existed has `removed`."""


class ControlChangedEvent(Event):
    """The orders of a retainer or a companion passed to another player, or to or from the referee.

    Emitted by the referee's [`GrantControl`][osrlib.crawl.commands.GrantControl] and
    [`RevokeControl`][osrlib.crawl.commands.RevokeControl]. A command that changes a member's kind emits it too,
    after its [`MemberKindChangedEvent`][osrlib.crawl.events.MemberKindChangedEvent], when the change moves the
    member's orders: [`SetRetainer`][osrlib.crawl.commands.SetRetainer] gives a new retainer's orders to the
    employer, and [`MakePlayerCharacter`][osrlib.crawl.commands.MakePlayerCharacter] gives the member their own.
    A companion passes to another player character, or to the referee, with this event, when the player character
    who controlled them leaves with [`RemoveMember`][osrlib.crawl.commands.RemoveMember] or
    [`LeaveBehind`][osrlib.crawl.commands.LeaveBehind], or becomes a retainer.
    [`Ruleset.companion_control`][osrlib.core.ruleset.Ruleset.companion_control] says which. With
    [`Ruleset.referee`][osrlib.core.ruleset.Ruleset.referee] set to `"absent"`, the session also emits it at the end
    of a command that brings in a player character for a companion who had no controller.

    The session emits it with the code `session.retainer.deserting` when a retainer fails a loyalty check and deserts:
    the retainer's orders pass from the employer to the referee, and `cause` says what called for the check. The players
    never see the roll or the loyalty score, which are in the referee's
    [`LoyaltyCheckedEvent`][osrlib.core.events.LoyaltyCheckedEvent] just before. While a player character stands, the
    session accepts only a retreat for the retainer in a battle, and the retainer leaves when the encounter ends, or at
    once when none is open, with a [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent]. A retainer the
    referee already ran when they failed has no orders to change hands, and neither does any deserter at a table with no
    referee, whose employer keeps the orders. The players learn of such a desertion and its cause from the
    [`RetainerSetEvent`][osrlib.crawl.events.RetainerSetEvent], which every desertion has. While no player character
    stands, the retainer stays and takes any order. A client that shows desertions reads that event.

    osrlib has no model of players, so a controller is a player character, and that character's player gives the
    orders. A client that seats players moves the member to the seat of `controller_id`, or to the referee's when
    it's `None`. The member's [`MemberView.controller_id`][osrlib.crawl.views.MemberView.controller_id] already
    has the new value.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {"session.member.control_changed", "session.retainer.deserting"}
    )
    """The two message codes: `session.member.control_changed` for a change a command made, and
    `session.retainer.deserting` for a retainer who failed a loyalty check and left the player's control."""

    event_type: Literal["control_changed"] = "control_changed"
    """The event type, `control_changed`, which identifies this class in serialized form."""
    code: str = "session.member.control_changed"
    """The message code: `session.member.control_changed`, the default, or `session.retainer.deserting`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the players see who runs each member of their party."""
    character_id: str
    """The member whose orders changed hands."""
    controller_id: str | None
    """Who gives the member's orders now: the id of a player character, whose player gives them, or `None` for
    the referee. It's the member's id when the member became a player character."""
    previous_controller_id: str | None
    """Who gave the member's orders before, in the same form. It always differs from `controller_id`."""
    cause: LoyaltyCheckCause | None = None
    """For `session.retainer.deserting`, why the retainer checked loyalty, as a
    [`LoyaltyCheckCause`][osrlib.crawl.party.LoyaltyCheckCause]: their employer fell, half the party has fallen,
    or a ruling called for the check. `None` for `session.member.control_changed`."""


class MemberKindChangedEvent(Event):
    """A party member became a player character, a retainer, or a companion, having been another of the three.

    Emitted by the referee's [`SetRetainer`][osrlib.crawl.commands.SetRetainer] when it takes a player character
    or a companion into a character's service, and by
    [`MakePlayerCharacter`][osrlib.crawl.commands.MakePlayerCharacter] or a player's
    [`PromoteRetainer`][osrlib.crawl.commands.PromoteRetainer] when it makes a retainer or a companion a
    player character. The member stays in the party, in the same place in the marching order, with the same
    sheet. What changes is who gives their orders, whether they're paid, and how much of an experience award they
    keep. A `SetRetainer` follows this event with a
    [`RetainerSetEvent`][osrlib.crawl.events.RetainerSetEvent] that states the terms, and either command follows
    it with a [`ControlChangedEvent`][osrlib.crawl.events.ControlChangedEvent] when the member's orders changed
    hands. The member's [`MemberView.kind`][osrlib.crawl.views.MemberView.kind] already has the new value.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.member.kind_changed"})
    """The only message code this event uses."""

    event_type: Literal["member_kind_changed"] = "member_kind_changed"
    """The event type, `member_kind_changed`, which identifies this class in serialized form."""
    code: str = "session.member.kind_changed"
    """The message code, always `session.member.kind_changed`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the players see what each member of their party is."""
    character_id: str
    """The member whose kind changed."""
    kind: MemberKind
    """What the member is now, as a [`MemberKind`][osrlib.crawl.party.MemberKind]."""
    previous_kind: MemberKind
    """What the member was before. It always differs from `kind`."""
    employer_id: str | None = None
    """The player character the member now works for, when `kind` is `retainer`. `None` otherwise."""


class RetainerSetEvent(Event):
    """A retainer's record was written: the employer, the terms of the hire, and what the retainer is owed.

    Emitted by the referee's [`SetRetainer`][osrlib.crawl.commands.SetRetainer] when it makes a member a retainer,
    after the [`MemberKindChangedEvent`][osrlib.crawl.events.MemberKindChangedEvent], and when it changes any of
    the fields here on a member who already is one. The session emits it too, with `deserting` set, when a
    retainer fails a loyalty check and deserts. The fields are the record as it stands after the command, the
    ones that didn't change included, and they're the fields of
    [`MemberView.retainer`][osrlib.crawl.views.MemberView.retainer]. The retainer's loyalty score isn't among
    them, because it's the referee's alone: a change to it gets a referee-visible
    [`LoyaltyChangedEvent`][osrlib.crawl.events.LoyaltyChangedEvent].
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.retainer.set"})
    """The only message code this event uses."""

    event_type: Literal["retainer_set"] = "retainer_set"
    """The event type, `retainer_set`, which identifies this class in serialized form."""
    code: str = "session.retainer.set"
    """The message code, always `session.retainer.set`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the players see who works for whom, and on what terms."""
    character_id: str
    """The retainer."""
    employer_id: str
    """The player character the retainer works for."""
    wage_cp_per_day: int
    """The retainer's daily fee, in copper pieces."""
    treasure_share_pct: int
    """The retainer's share of treasure, as a percentage of a player character's share: 50 for a half share."""
    xp_share_pct: int
    """How much of each experience award the retainer keeps, as a percentage."""
    owed_cp: int
    """Pay that has come due and hasn't been paid, in copper pieces."""
    deserting: bool
    """Whether the retainer is abandoning the party."""
    cause: LoyaltyCheckCause | None = None
    """Why the retainer checked loyalty, as a [`LoyaltyCheckCause`][osrlib.crawl.party.LoyaltyCheckCause], when the
    session emits the event because they failed the check and desert: their employer fell, half the party has fallen,
    or a ruling called for the check. `None` for a `SetRetainer`, one that sets `deserting` included, and in an event
    that osrlib 2.36.0 or before wrote. The [`ControlChangedEvent`][osrlib.crawl.events.ControlChangedEvent] of the
    same desertion has the same cause, but the session emits that one only when the retainer's orders change hands."""


class LoyaltyChangedEvent(Event):
    """A retainer's loyalty score was set or changed. Only the referee sees it.

    Emitted by the referee's [`SetRetainer`][osrlib.crawl.commands.SetRetainer] when it makes a member a retainer,
    with the score the retainer starts at, and when it changes a retainer's score. An
    [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer] that an applicant accepts emits it too, with the score
    the new retainer starts at. The OSE SRD has the referee
    roll each loyalty check, and osrlib hides the score from the players as well as the roll. So the event has
    referee visibility: [`player_copy`][osrlib.crawl.events.player_copy]
    returns `None` for it, and no player view contains the score. Read the current score from
    [`RetainerRecord.loyalty`][osrlib.crawl.party.RetainerRecord.loyalty] in the referee view's party.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.retainer.loyalty_changed"})
    """The only message code this event uses."""

    event_type: Literal["loyalty_changed"] = "loyalty_changed"
    """The event type, `loyalty_changed`, which identifies this class in serialized form."""
    code: str = "session.retainer.loyalty_changed"
    """The message code, always `session.retainer.loyalty_changed`."""
    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: the players never learn a loyalty score."""
    character_id: str
    """The retainer."""
    loyalty: int
    """The loyalty score now, from 2 to 12."""
    previous_loyalty: int | None = None
    """The score before, or `None` when this command made the member a retainer, who had no score before."""


class ApplicantFound(_Model):
    """One person for hire, as an [`ApplicantsFoundEvent`][osrlib.crawl.events.ApplicantsFoundEvent] lists them.

    It has what the players learn about an applicant before they hire them: who they are and what they ask. The
    player view lists the same people as [`ApplicantView`][osrlib.crawl.views.ApplicantView] values, which have
    the same facts and the class's display name.
    """

    model_config = ConfigDict(frozen=True)

    applicant_id: str
    """The applicant's id, like `"applicant-0001"`, which
    [`OfferRetainer.applicant_id`][osrlib.crawl.commands.OfferRetainer.applicant_id] names."""
    name: str
    """The applicant's name."""
    class_id: str
    """The applicant's class, as a class id like `"fighter"`."""
    level: int
    """The applicant's level."""
    wage_cp_per_day: int
    """The daily fee the applicant asks, in copper pieces."""
    treasure_share_pct: int
    """The share of treasure the applicant asks, as a percentage of a player character's share: 50 for a half
    share."""


class ApplicantsFoundEvent(Event):
    """The party spent a day looking for retainers in town, and these are the people for hire now.

    Emitted by [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers], after the events of the day that passed.
    `applicants` is everyone the party can make an offer to after the search, which is what
    [`PlayerView.town_applicants`][osrlib.crawl.views.PlayerView.town_applicants] lists. A search that finds nobody
    new still emits the event, with the applicants who stayed, or with none.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"town.hiring.applicants_found"})
    """The only message code this event uses."""

    event_type: Literal["applicants_found"] = "applicants_found"
    """The event type, `applicants_found`, which identifies this class in serialized form."""
    code: str = "town.hiring.applicants_found"
    """The message code, always `town.hiring.applicants_found`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party meets the applicants."""
    applicants: tuple[ApplicantFound, ...] = ()
    """Everyone for hire after the search, in the order the player view lists them: the adventure's named
    candidates first, then the applicants this search rolled."""
    new_applicant_ids: tuple[str, ...] = ()
    """The ids of the applicants in `applicants` whom this search found, in the same order. The rest were for hire
    before it and stayed."""
    fee_gp: int = 0
    """What the search cost, in gold pieces: the town's
    [`search_fee_gp`][osrlib.crawl.adventure.TownRetainers.search_fee_gp], or 0 in a town that charges nothing."""
    payers: tuple[str, ...] = ()
    """The ids of the members whose purses paid the fee, in marching order, the order they were charged in. A
    member whose purse paid nothing isn't listed, and it's empty when the search cost nothing."""
    payments_gp: tuple[int, ...] = ()
    """The shares in `payers` order when every share is a whole number of gold pieces. Empty when any share
    includes a fraction of a gold piece or `payers` is empty."""
    payments_cp: tuple[int, ...] = Field(default=(), exclude_if=not_)
    """The exact amounts in copper pieces in `payers` order. Empty for a free service or an older log."""


class RecruitRolledEvent(Event):
    """The party spent a day in town finding a new player character, and these are the newcomer's ability scores.

    Emitted by [`RollRecruit`][osrlib.crawl.commands.RollRecruit], after the events of the day that passed. Show the
    scores and let the player choose a class. The recruit waits in
    [`PlayerView.town_recruit`][osrlib.crawl.views.PlayerView.town_recruit], which lists the choices each class asks
    for, until an [`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit] adds them to the party. A recruit who was
    already waiting is gone.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"town.recruit.rolled"})
    """The only message code this event uses."""

    event_type: Literal["recruit_rolled"] = "recruit_rolled"
    """The event type, `recruit_rolled`, which identifies this class in serialized form."""
    code: str = "town.recruit.rolled"
    """The message code, always `town.recruit.rolled`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the players choose the recruit's class from the scores."""
    ability_rolls: AbilityScoreRolls
    """The recruit's six ability scores and the dice behind each, as
    [`roll_ability_scores`][osrlib.core.character.roll_ability_scores] rolled them by the ruleset's
    [`ability_score_method`][osrlib.core.ruleset.Ruleset.ability_score_method]."""


class OfferAnsweredEvent(Event):
    """An applicant answered a character's offer to hire them as a retainer.

    Emitted by [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer]. The message code is the answer:

    - `town.hiring.offer_accepted`: the applicant took the offer and joined the party. `member_id` is their id as a
      member, and a [`MemberAddedEvent`][osrlib.crawl.events.MemberAddedEvent] and a
      [`RetainerHiredEvent`][osrlib.crawl.events.RetainerHiredEvent] follow.
    - `town.hiring.offer_refused`: the applicant turned the offer down. They stay for hire, and accept no further
      offer from this character.
    - `town.hiring.offer_ill_will`: the applicant took offence and left. Later hiring rolls in the town are at -1.

    The event has the answer and the terms that were offered, and nothing of the roll behind the answer. The roll
    and its modifiers are in the [`HiringReactionRolledEvent`][osrlib.core.events.HiringReactionRolledEvent] before
    it, which only the referee sees. An acceptance looks the same to the players whether or not the roll was high
    enough to raise the new retainer's loyalty.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {"town.hiring.offer_accepted", "town.hiring.offer_refused", "town.hiring.offer_ill_will"}
    )
    """The message codes this event uses, one for each answer."""

    event_type: Literal["offer_answered"] = "offer_answered"
    """The event type, `offer_answered`, which identifies this class in serialized form."""
    code: str
    """The message code, which is the answer: `town.hiring.offer_accepted`, `town.hiring.offer_refused`, or
    `town.hiring.offer_ill_will`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the applicant answers the character to their face."""
    character_id: str
    """The player character who made the offer."""
    applicant_id: str
    """The applicant who answered, by the id the list of applicants gave them."""
    name: str
    """The applicant's name."""
    wage_cp_per_day: int
    """The daily fee the character offered, in copper pieces."""
    treasure_share_pct: int
    """The share of treasure the character offered, as a percentage of a player character's share."""
    member_id: str | None = None
    """The id the applicant has as a party member after an acceptance, like `"character-0005"`. `None` for the
    other two answers."""


class RetainerHiredEvent(Event):
    """A player character hired a retainer, on these terms.

    Emitted by [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer] when the applicant accepts, after the
    [`MemberAddedEvent`][osrlib.crawl.events.MemberAddedEvent] for the new member. The terms are the ones the
    character offered, and they're the terms in
    [`MemberView.retainer`][osrlib.crawl.views.MemberView.retainer] from then on. A new retainer is owed nothing
    and isn't deserting. The retainer's loyalty score isn't here, because it's the referee's alone: it follows in
    a referee-visible [`LoyaltyChangedEvent`][osrlib.crawl.events.LoyaltyChangedEvent].

    A member the referee makes a retainer with [`SetRetainer`][osrlib.crawl.commands.SetRetainer] gets a
    [`RetainerSetEvent`][osrlib.crawl.events.RetainerSetEvent] instead, as does every later change to a retainer's
    terms.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"town.hiring.hired"})
    """The only message code this event uses."""

    event_type: Literal["retainer_hired"] = "retainer_hired"
    """The event type, `retainer_hired`, which identifies this class in serialized form."""
    code: str = "town.hiring.hired"
    """The message code, always `town.hiring.hired`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the players made the hire, and know its terms."""
    character_id: str
    """The retainer, by their new member id."""
    employer_id: str
    """The player character the retainer works for, who also gives their orders."""
    wage_cp_per_day: int
    """The retainer's daily fee, in copper pieces."""
    treasure_share_pct: int
    """The retainer's share of treasure, as a percentage of a player character's share: 50 for a half share."""
    xp_share_pct: int
    """How much of each experience award the retainer keeps, as a percentage."""


class ReputationChangedEvent(Event):
    """A party member's reputation as an employer changed.

    Emitted by the referee's [`SetReputation`][osrlib.crawl.commands.SetReputation], and by the session when a
    retainer leaves the member with pay still owed, which lowers the reputation by 1, to -2 at worst: a retainer
    who deserts, quits after [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers], or is let go with a
    [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer]. That event follows the retainer's
    [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent]. The reputation is the modifier
    to the hiring roll of each [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer] the member makes, and it's
    [`MemberView.reputation`][osrlib.crawl.views.MemberView.reputation] in the player view.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.member.reputation_changed"})
    """The only message code this event uses."""

    event_type: Literal["reputation_changed"] = "reputation_changed"
    """The event type, `reputation_changed`, which identifies this class in serialized form."""
    code: str = "session.member.reputation_changed"
    """The message code, always `session.member.reputation_changed`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: a character knows what is said about them in town."""
    character_id: str
    """The member whose reputation changed."""
    reputation: int
    """The reputation now: 0 for none, or -1 or -2 for a bad one."""
    previous_reputation: int
    """The reputation before."""


class IllWillChangedEvent(Event):
    """The town's ill will toward the party's hiring began or ended.

    Emitted by [`OfferRetainer`][osrlib.crawl.commands.OfferRetainer] after the town's first answer of ill will,
    and by the referee's [`SetHiringIllWill`][osrlib.crawl.commands.SetHiringIllWill]. While the ill will lasts,
    every hiring roll in the town is at -1, and
    [`PlayerView.town_hiring_ill_will`][osrlib.crawl.views.PlayerView.town_hiring_ill_will] is true. A second
    applicant's ill will changes nothing, so it emits no event.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"town.hiring.ill_will_changed"})
    """The only message code this event uses."""

    event_type: Literal["ill_will_changed"] = "ill_will_changed"
    """The event type, `ill_will_changed`, which identifies this class in serialized form."""
    code: str = "town.hiring.ill_will_changed"
    """The message code, always `town.hiring.ill_will_changed`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party hears how the town talks about it."""
    ill_will: bool
    """Whether hiring rolls in the town have the penalty of 1 now."""


class CommandHeldEvent(Event):
    """A companion change or return to town must wait until no encounter is open.

    [`HoldUntilEncounterEnds`][osrlib.crawl.commands.HoldUntilEncounterEnds] emits this for the referee.
    Read [`RefereeView.held_commands`][osrlib.crawl.views.RefereeView.held_commands] for the pending commands.
    If the party falls before they run, the engine drops them with a referee note for each.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.command.held"})
    """The only message code this event uses."""

    event_type: Literal["command_held"] = "command_held"
    """The event type, `command_held`, which identifies this class in serialized form."""
    code: str = "session.command.held"
    """The message code, always `session.command.held`."""
    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: the players learn what it does when it happens."""
    command_type: str
    """The held command's type: `join_party`, `leave_party`, or `place_party`."""
    character_ref: str | None = None
    """The adventure character ID for `join_party` or `leave_party`. A held `place_party` has `None`."""


class ClassChosenEvent(Event):
    """A normal human took an adventuring class, and is now level 1 in it.

    Emitted by [`ChooseClass`][osrlib.crawl.commands.ChooseClass]. The member's sheet in the views has the new
    class, level, experience, and hit points. The event says what changed, so a client can tell the player: the
    class taken, the experience kept, the hit points gained, and the items the new class can't use, which went into
    the member's pack.

    For a companion the referee controls, the event has referee visibility, because it states their sheet. The
    players see the change in the companion's [`CompanionView`][osrlib.crawl.views.CompanionView] instead.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.member.class_chosen"})
    """The only message code this event uses."""

    event_type: Literal["class_chosen"] = "class_chosen"
    """The event type, `class_chosen`, which identifies this class in serialized form."""
    code: str = "session.member.class_chosen"
    """The message code, always `session.member.class_chosen`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the new class goes on the member's sheet."""
    character_id: str
    """The member who took the class."""
    class_id: str
    """The class they took, like `"fighter"`."""
    previous_class_id: str
    """The class they had before, `"normal_human"`."""
    level: int
    """The level they have in the new class, which is 1."""
    xp_before: int
    """Their experience points before the choice."""
    xp_after: int
    """The experience points they keep: `xp_before`, or one point short of the class's second level when
    `xp_before` reaches it."""
    hp_rolled: int
    """The hit points the class's first-level hit die gave, with the CON modifier, and at least 1."""
    hp_gained: int
    """The hit points added to both their maximum and their current hit points: how far `hp_rolled` beats their
    maximum before the choice, or 0."""
    unequipped_item_ids: tuple[str, ...] = ()
    """The items they stopped wearing or wielding because the class can't use them, which are now in their pack.
    Each is a mundane item's catalog id or a magic item's instance id, the id an
    [`EquipItem`][osrlib.crawl.commands.EquipItem] takes."""


class WagePaidEvent(Event):
    """A day's wage came due for a retainer, and the party's purses paid what they could.

    The session emits one at each day boundary for each retainer in service with a wage, wherever the party is: in town,
    in a dungeon, on the road, or in a fight. A day boundary is where the session uses up a day's food and water, so
    the event comes after that day's [`ProvisionsEvent`][osrlib.crawl.events.ProvisionsEvent]s, and every command
    that passes time can emit it: [`Rest`][osrlib.crawl.commands.Rest], a day of
    [`SeekRetainers`][osrlib.crawl.commands.SeekRetainers], travel, a referee's
    [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime], and any command whose turns run past midnight. A retainer
    who is dead, turned to stone, or deserting, or whose wage is 0, gets no event.

    The wage comes from the employer's purse first, then from the other members' purses in marching order, the dead
    and the retainers included, as copper pieces: each purse pays with its smallest coins first and takes its
    change as the fewest coins, down to its last copper piece. A companion the referee controls pays nothing,
    because the players don't see their purse. The message code says whether the purses paid it all:

    - `session.retainer.wage_paid`: `paid_cp` is the whole wage.
    - `session.retainer.wage_owed`: the purses ran out, and the rest of the wage is added to `owed_cp`.

    A wage paid while the party is away from town doesn't count against the treasure the experience award pays for.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.retainer.wage_paid", "session.retainer.wage_owed"})
    """The two message codes: `session.retainer.wage_paid` when the purses paid the whole wage, and
    `session.retainer.wage_owed` when part of it or all of it went unpaid."""

    event_type: Literal["wage_paid"] = "wage_paid"
    """The event type, `wage_paid`, which identifies this class in serialized form."""
    code: str = "session.retainer.wage_paid"
    """The message code: `session.retainer.wage_paid` or `session.retainer.wage_owed`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party pays its retainers out of its own purses."""
    character_id: str
    """The retainer, by member id."""
    employer_id: str
    """The retainer's employer, whose purse paid first."""
    wage_cp: int
    """The day's wage, in copper pieces: the retainer's `wage_cp_per_day`."""
    paid_cp: int
    """What the purses paid, in copper pieces, from 0 to `wage_cp`."""
    owed_cp: int
    """What the retainer is owed now, in copper pieces, the unpaid part of this wage included. It's
    [`RetainerView.owed_cp`][osrlib.crawl.views.RetainerView.owed_cp] after the event."""
    payers: tuple[str, ...] = ()
    """The ids of the members whose purses paid, in the order they were charged. A purse that paid nothing isn't
    listed."""
    payments_cp: tuple[int, ...] = ()
    """What each purse in `payers` paid, in copper pieces and in the same order. The entries sum to `paid_cp`."""


class TreasureShareDueEvent(Event):
    """A retainer earned a share of the trip's treasure.

    When a trip ends, each retainer in service who took part and earned a positive share gets this event,
    in marching order after any XP award. The engine adds the share to the amount owed. Use
    [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] in town to pay it.

    The OSE SRD's Retainers page says "Fractional shares of treasure are calculated by dividing the treasure by the
    total number of shares". The treasure is `gain_cp`, what the party's coins, gems, and jewellery gained in value
    since it left town, with the wages paid during the adventure added back, which is the gain the experience award
    counts. Of the members who were on the trip, each living player character holds 100 shares, each retainer in
    service holds their `treasure_share_pct`, and a companion, a retainer turned to stone or deserting, and the dead
    hold none. The retainer's share is `gain_cp * treasure_share_pct // total_shares`, rounded down to the copper
    piece. For example, 5 player characters and a retainer on a half share hold 550 shares between them, so of 2,750 gp
    the retainer's share is 250 gp, and a player character's would be 500 gp.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"town.retainers.share_due"})
    """The only message code this event uses."""

    event_type: Literal["treasure_share_due"] = "treasure_share_due"
    """The event type, `treasure_share_due`, which identifies this class in serialized form."""
    code: str = "town.retainers.share_due"
    """The message code, always `town.retainers.share_due`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party divides its own treasure."""
    character_id: str
    """The retainer, by member id."""
    employer_id: str
    """The retainer's employer."""
    gain_cp: int
    """The treasure the adventure brought home, in copper pieces: the gain in value of the party's coins, gems, and
    jewellery since it left town, plus the retainers' wages paid during the adventure."""
    total_shares: int
    """The shares the treasure divides into: 100 for each living player character, plus the
    `treasure_share_pct` of each retainer who is neither dead, turned to stone, nor deserting."""
    treasure_share_pct: int
    """The retainer's shares: their share of treasure as a percentage of a player character's."""
    share_cp: int
    """The retainer's share, in copper pieces. It's
    [`RetainerView.adventure_share_cp`][osrlib.crawl.views.RetainerView.adventure_share_cp] after the event."""
    owed_cp: int
    """What the retainer is owed now, in copper pieces, the share included."""


class RetainerPaidEvent(Event):
    """The party paid a retainer what they're owed, and any bonus, as far as its coin went.

    Emitted by [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers] for each retainer in service, neither dead,
    turned to stone, nor deserting, who was owed anything or got a bonus, and by
    [`DismissRetainer`][osrlib.crawl.commands.DismissRetainer] for a retainer who was owed anything. The coin comes from
    the employer's purse first, then from the other members' purses in marching order, the dead and the retainers
    included, but never a companion the referee controls. When `owed_cp` isn't 0, the party's coin ran out and the
    retainer is still owed that much.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"town.retainers.paid"})
    """The only message code this event uses."""

    event_type: Literal["retainer_paid"] = "retainer_paid"
    """The event type, `retainer_paid`, which identifies this class in serialized form."""
    code: str = "town.retainers.paid"
    """The message code, always `town.retainers.paid`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party pays its retainers out of its own purses."""
    character_id: str
    """The retainer, by member id."""
    employer_id: str
    """The retainer's employer, whose purse paid first."""
    paid_cp: int
    """What the party paid toward what the retainer was owed, in copper pieces."""
    bonus_cp: int = 0
    """The bonus the party paid on top, in copper pieces. 0 for no bonus."""
    owed_cp: int
    """What the retainer is still owed after the payment, in copper pieces. 0 when the retainer is paid up."""
    payers: tuple[str, ...] = ()
    """The ids of the members whose purses paid, in the order they were charged. A purse that paid nothing isn't
    listed."""
    payments_cp: tuple[int, ...] = ()
    """What each purse in `payers` paid, in copper pieces and in the same order. The entries sum to `paid_cp` plus
    `bonus_cp`."""


class RetainersSettledEvent(Event):
    """The party settled with its retainers after an adventure.

    Emitted by [`SettleRetainers`][osrlib.crawl.commands.SettleRetainers], after the payments and the loyalty checks.
    `character_ids` names the retainers who were unsettled and stay in the party's service. A retainer who died, was
    turned to stone, or began to desert since the return is settled without a check and isn't among them, and neither is
    a retainer who failed the check: a [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent] with the reason
    `quit` came before. The players never learn the roll or the loyalty score behind either outcome.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"town.retainers.settled"})
    """The only message code this event uses."""

    event_type: Literal["retainers_settled"] = "retainers_settled"
    """The event type, `retainers_settled`, which identifies this class in serialized form."""
    code: str = "town.retainers.settled"
    """The message code, always `town.retainers.settled`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party knows who stays in its service."""
    character_ids: tuple[str, ...] = ()
    """The retainers in service who were unsettled and stay, in marching order. Empty when nobody in service was
    unsettled or every one of them quit."""


class CoinsExchangedEvent(Event):
    """A member changed coins into other denominations in town.

    Emitted by [`ExchangeCoins`][osrlib.crawl.commands.ExchangeCoins]. The coins in `given` have left the member's
    purse and the coins in `received` are in it. The two piles have the same value, so the exchange neither adds to
    nor takes from the treasure the experience award counts. The member's load is lighter by
    `given.total_coins - received.total_coins` coins, or heavier when the exchange made change.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"town.coins.exchanged"})
    """The only message code this event uses."""

    event_type: Literal["coins_exchanged"] = "coins_exchanged"
    """The event type, `coins_exchanged`, which identifies this class in serialized form."""
    code: str = "town.coins.exchanged"
    """The message code, always `town.coins.exchanged`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party made the exchange."""
    character_id: str
    """The member whose coins changed."""
    given: Coins
    """The coins the member handed over, by denomination."""
    received: Coins
    """The coins the member got back, by denomination, worth the same as `given`."""


class CarryingTreasureSetEvent(Event):
    """A referee judged whether a member is carrying a significant amount of treasure.

    Emitted by [`SetCarryingTreasure`][osrlib.crawl.commands.SetCarryingTreasure] when the judgment changes. Under
    basic encumbrance it changes the member's movement rate, so read
    [`MemberView.movement_rate_feet`][osrlib.crawl.views.MemberView.movement_rate_feet] again. Under the other
    encumbrance options the rate stays as it was.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.encumbrance.carrying_treasure"})
    """The only message code this event uses."""

    event_type: Literal["carrying_treasure_set"] = "carrying_treasure_set"
    """The event type, `carrying_treasure_set`, which identifies this class in serialized form."""
    code: str = "session.encumbrance.carrying_treasure"
    """The message code, always `session.encumbrance.carrying_treasure`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the players see what their characters carry, and the movement rate in the player view
    changes with the judgment."""
    character_id: str
    """The member the judgment is about."""
    carrying: bool
    """The judgment now: true when the member is carrying a significant amount of treasure."""


class AreaResolvedEvent(Event):
    """A referee resolved a keyed area.

    Emitted by the referee's [`ResolveArea`][osrlib.crawl.commands.ResolveArea] when the area wasn't
    resolved. It has referee visibility, because the players didn't see the monsters go. The player view
    shows the change only once the party is in the area: no encounter opens, and the area's caches are no
    longer guarded.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.area.resolved"})
    """The only message code this event uses."""

    event_type: Literal["area_resolved"] = "area_resolved"
    """The event type, `area_resolved`, which identifies this class in serialized form."""
    code: str = "session.area.resolved"
    """The message code, always `session.area.resolved`."""
    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: the event records a referee's ruling."""
    area_ref: str
    """Which area this is, as `"<dungeon id>:<level number>:<area id>"`, the reference that
    [`DungeonState.resolved_encounters`][osrlib.crawl.dungeon.DungeonState.resolved_encounters] lists."""
    forgotten_monster_ids: tuple[str, ...] = ()
    """The ids of the monsters the area had recorded, in
    [`DungeonState.keyed_groups`][osrlib.crawl.dungeon.DungeonState.keyed_groups], which the area no
    longer has. They stay in `session.monsters`. It's empty for an area whose monsters the party never
    met."""


class TrapStateSetEvent(Event):
    """A referee set a trap's state.

    Emitted by the referee's [`SetTrapState`][osrlib.crawl.commands.SetTrapState] when the trap's
    state changes. It has referee visibility, because the players didn't see the ruling happen in
    the game. A trap the party knows of shows its new state in the player view at once, in the
    `trap_state` of [`EnteredAreaView`][osrlib.crawl.views.EnteredAreaView],
    [`EdgeView`][osrlib.crawl.views.EdgeView], or [`MapFeatureView`][osrlib.crawl.views.MapFeatureView].
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.trap.state_set"})
    """The only message code this event uses."""

    event_type: Literal["trap_state_set"] = "trap_state_set"
    """The event type, `trap_state_set`, which identifies this class in serialized form."""
    code: str = "session.trap.state_set"
    """The message code, always `session.trap.state_set`."""
    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: the event records a referee's ruling."""
    trap_ref: str
    """Which trap this is, as `"<dungeon id>:<level number>:<area or feature id>"`, the same
    reference as [`TrapEvent.trap_ref`][osrlib.crawl.events.TrapEvent.trap_ref]."""
    kind: Literal["room", "treasure"]
    """`"room"` for a room trap over an area, or `"treasure"` for a trap on a cache, as the trap's
    [`TrapSpec.kind`][osrlib.crawl.dungeon.TrapSpec.kind] is."""
    state: Literal["armed", "disarmed", "sprung"]
    """The state the trap is in now, as the command's
    [`SetTrapState.state`][osrlib.crawl.commands.SetTrapState.state] set it."""
    previous_state: Literal["armed", "disarmed", "sprung"]
    """The state the trap was in before. `"armed"` covers an armed trap that the party had found,
    which the command makes the party forget when `state` is `"armed"`."""


class HitEffectDueEvent(Event):
    """A monster's hit has an effect that the session doesn't apply, so the referee rules on it.

    Emitted by [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] right after the
    hit's [`AttackRolledEvent`][osrlib.core.events.AttackRolledEvent] and its damage, once for
    each such effect the attack lists, and once for each hit. A sprite's spell lists `curse`,
    a rust monster's touch lists `rusting`, and a giant rat's bite lists `disease`, whose
    ability is `manual`. The session applies the six kinds in the adaptations register and nothing
    else, so this event tells you that a ruling is due and on whom. It draws nothing and changes
    nothing.

    It also follows a curse that several monsters make together, such as five sprites', when the target fails its
    save. It then comes right after the target's
    [`SavingThrowRolledEvent`][osrlib.core.events.SavingThrowRolledEvent], with `attack_name` and `effect` both
    `"curse"`, and it names the first of the casters that the
    [`JointSpellEvent`][osrlib.crawl.events.JointSpellEvent] lists.

    The session emits no event for damage to a ship's hull, such as the giant squid's `1d10_hull_damage`, because a
    creature has no hull. It emits no event for an effect it applies, because the save, the condition, or the
    drain that follows says what happened. It emits none after a hit that killed the target or
    turned it to stone.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"battle.hit_effect.due"})
    """The only message code this event uses."""

    event_type: Literal["hit_effect_due"] = "hit_effect_due"
    """The event type, `hit_effect_due`, which identifies this class in serialized form."""
    code: str = "battle.hit_effect.due"
    """The message code, always `battle.hit_effect.due`."""
    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: the effect's tag, such as `charm`, would tell the players what the hit
    does before the referee rules on it."""
    monster_id: str
    """The entity id of the monster that hit."""
    target_id: str
    """The entity id of the creature the monster hit: a party member, or another monster that a
    confused monster attacked."""
    attack_name: str
    """The name of the monster's attack that hit, as the hit's `AttackRolledEvent.attack_name`
    gives it, such as `"spell"`, or `"curse"` after a curse the target failed to save against."""
    effect: str
    """The effect's tag from the attack's
    [`MonsterAttack.effects`][osrlib.core.monsters.MonsterAttack.effects], such as `"curse"`. The
    monster's ability with the same tag, when it has one, holds the description to rule from."""


class HiddenStateSetEvent(Event):
    """A referee set a hidden cache or a hidden transition found, or hidden again.

    Emitted by the referee's [`SetHiddenState`][osrlib.crawl.commands.SetHiddenState] when the state changes. It has
    referee visibility, because the players didn't see the ruling happen in the game. The player view shows a thing set
    found, and stops showing a thing hidden again, at once.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.hidden.state_set"})
    """The only message code this event uses."""

    event_type: Literal["hidden_state_set"] = "hidden_state_set"
    """The event type, `hidden_state_set`, which identifies this class in serialized form."""
    code: str = "session.hidden.state_set"
    """The message code, always `session.hidden.state_set`."""
    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: the event records a referee's ruling."""
    ref: str
    """Which hidden thing this is, as the entry it has in
    [`DungeonState.found_caches`][osrlib.crawl.dungeon.DungeonState.found_caches] or
    [`DungeonState.found_transitions`][osrlib.crawl.dungeon.DungeonState.found_transitions] once found: a feature
    reference such as `"crypt:1:flagstone"` for a cache, or a cell reference such as `"cell:crypt:1:2,3"` for a
    transition, with the side added for a passage."""
    kind: Literal["treasure_cache", "transition"]
    """`"treasure_cache"` for a hidden cache, or `"transition"` for a hidden transition."""
    found: bool
    """Whether the thing is found now, as the command's
    [`SetHiddenState.found`][osrlib.crawl.commands.SetHiddenState.found] set it."""


class MonsterDisintegratedEvent(Event):
    """Sunlight destroyed a monster, such as a vampire that failed its save versus death in daylight.

    The vampire's entry in the OSE SRD states "Sunlight: Save versus death each round or be disintegrated." Once each
    round that a monster with a non-manual `sunlight` ability spends in an open encounter or battle on a level lit by
    daylight, it saves versus death, at the end of the round, before the clock moves on. On a failed save this event
    comes after the save's [`SavingThrowRolledEvent`][osrlib.core.events.SavingThrowRolledEvent], and the death's
    events follow it, at `combat.death.permanent`. The monster counts as slain: when the encounter ends, it gets a
    [`MonsterDefeatedEvent`][osrlib.crawl.events.MonsterDefeatedEvent] and its experience, as any slain monster
    does, and a keyed area doesn't keep it among its survivors. Its "At 0hp" escape to gaseous form doesn't apply,
    because disintegration isn't the loss of hit points.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"battle.monster.disintegrated"})
    """The only message code this event uses."""

    event_type: Literal["monster_disintegrated"] = "monster_disintegrated"
    """The event type, `monster_disintegrated`, which identifies this class in serialized form."""
    code: str = "battle.monster.disintegrated"
    """The message code, always `battle.monster.disintegrated`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party sees the monster crumble in the sunlight."""
    monster_id: str
    """The monster destroyed, by its session id, as the group's
    [`members`][osrlib.crawl.views.EncounterGroupView.members] list it."""
    group_id: str
    """The encounter group the monster was in."""
    cause: Literal["sunlight"] = "sunlight"
    """What destroyed it: `"sunlight"`."""


class GroupMoraleSetEvent(Event):
    """A referee set the morale score a monster group checks against, or cleared the ruling.

    Emitted by the referee's [`SetGroupMorale`][osrlib.crawl.commands.SetGroupMorale]. It has referee visibility,
    because a morale score is the referee's to know, and the players see only whether the group stands or runs.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"battle.morale.ruled"})
    """The only message code this event uses."""

    event_type: Literal["group_morale_set"] = "group_morale_set"
    """The event type, `group_morale_set`, which identifies this class in serialized form."""
    code: str = "battle.morale.ruled"
    """The message code, always `battle.morale.ruled`."""
    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: the event records a referee's ruling on a hidden score."""
    group_id: str
    """The [`EncounterGroup.id`][osrlib.crawl.encounter.EncounterGroup.id] of the group ruled on."""
    score: int | None
    """The morale score the group checks against from now on, or `None` when the ruling was cleared, so the group
    checks at its own score again."""


class JointSpellEvent(Event):
    """Several monsters of a group work a spell together at a party member, such as the sprites' curse.

    Emitted by [`ResolveBattleRound`][osrlib.crawl.commands.ResolveBattleRound] when a group's monsters carry out a
    `curse` action, such as five sprites': "Five sprites can collectively curse a target (no attack roll; save
    versus spells)". The target's [`SavingThrowRolledEvent`][osrlib.core.events.SavingThrowRolledEvent] follows. On
    a failed save, a referee-visibility [`HitEffectDueEvent`][osrlib.crawl.events.HitEffectDueEvent] follows that,
    because the referee decides what the curse does, and the session applies nothing.

    It has player visibility, because the party sees the monsters curse one of its members together and sees the
    member's save, as players at a table hear the referee say that the sprites curse someone. What the curse does is
    the referee's to describe, so it's in the referee's `HitEffectDueEvent` and not here.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"battle.monster.joint_spell"})
    """The only message code this event uses."""

    event_type: Literal["joint_spell"] = "joint_spell"
    """The event type, `joint_spell`, which identifies this class in serialized form."""
    code: str = "battle.monster.joint_spell"
    """The message code, always `battle.monster.joint_spell`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party sees the monsters curse one of its members."""
    caster_ids: tuple[str, ...] = Field(min_length=1)
    """The entity ids of the monsters that curse together, the one whose action it was first. Each spends its
    action for the round."""
    target_id: str
    """The entity id of the party member the spell is aimed at."""
    ability: Literal["curse"] = "curse"
    """What the monsters work together: the tag of their ability, `"curse"`, the only joint spell the session
    plays."""
    group_id: str | None = None
    """The encounter group the casters belong to, or `None` on an event built without it."""
    label: str = ""
    """What to call one creature of the group, such as `"sprite"`: the
    [`EncounterGroupView.label`][osrlib.crawl.views.EncounterGroupView.label] the player view shows for it, from
    the same function. Empty on an event built without it."""
    label_plural: str = ""
    """What to call two or more creatures of the group, such as `"sprites"`: the
    [`EncounterGroupView.label_plural`][osrlib.crawl.views.EncounterGroupView.label_plural] the player view shows
    for it. Empty on an event built without it."""
    count: int | None = None
    """How many creatures of the group are alive as they cast, as
    [`EncounterGroupView.count`][osrlib.crawl.views.EncounterGroupView.count] would show it then, from the same
    function. It can be more than the casters. `None` on an event built without it."""


class DawnDuskEvent(Event):
    """The clock reached dawn or dusk.

    During play, the game emits one each time the clock reaches the adventure's
    [`dawn_hour`][osrlib.crawl.adventure.Adventure.dawn_hour] or
    [`dusk_hour`][osrlib.crawl.adventure.Adventure.dusk_hour], wherever the party is: in town, underground, or on a
    level open to the sky. Any command that passes time can emit it, and a span that passes several dawns and dusks
    has one event for each, in order, among the other events of the time passing. While the party stands on a level
    whose [`light`][osrlib.crawl.dungeon.LevelSpec.light] is `"open_sky"`, each one comes right after the player
    [`LightEvent`][osrlib.crawl.events.LightEvent] at `exploration.light.dawn` or `exploration.light.dusk`. An
    adventure whose day runs from hour 0 to 24 has neither dawn nor dusk, so it gets none.

    A [`DawnDuskPattern`][osrlib.crawl.triggers.DawnDuskPattern] matches it, so an adventure can make something happen
    at nightfall wherever the party is. [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure] reports only
    the latest dawn and the latest dusk the party missed while playing another adventure.

    It has referee visibility. The players learn of dawn and dusk from the `LightEvent` when they can see the sky, and
    from the hour the player view shows.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.time.dawn", "session.time.dusk"})
    """`session.time.dawn` when day begins and `session.time.dusk` when night begins."""

    event_type: Literal["dawn_dusk"] = "dawn_dusk"
    """The event type, `dawn_dusk`, which identifies this class in serialized form."""
    code: str = "session.time.dawn"
    """The message code: `session.time.dawn` or `session.time.dusk`, as `moment` says. Left out, it follows
    `moment`, and a code that contradicts `moment` fails validation."""
    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: the event marks the clock for the adventure's triggers, and the players see what the
    daylight does."""
    moment: Literal["dawn", "dusk"]
    """Which moment the clock reached: `"dawn"` or `"dusk"`."""
    rounds_total: int = Field(ge=0)
    """The round of dawn or dusk on the party's clock. It can precede the current run on a return visit."""

    @model_validator(mode="before")
    @classmethod
    def _code_from_moment(cls, data: Any) -> Any:
        """Fill the code from `moment` when it's left out, so a dusk never reads as a dawn."""
        if isinstance(data, dict) and "code" not in data and data.get("moment") == "dusk":
            return {**data, "code": "session.time.dusk"}
        return data

    @model_validator(mode="after")
    def _code_matches_moment(self) -> DawnDuskEvent:
        """Refuse a code that contradicts `moment`, such as a dusk with `session.time.dawn`."""
        if self.code != f"session.time.{self.moment}":
            raise ValueError(f"code {self.code!r} doesn't match moment {self.moment!r}")
        return self


class TimeElapsedEvent(Event):
    """The party's clock reached a time mark that a trigger or quest clause uses.

    A [`TimeElapsedPattern`][osrlib.crawl.triggers.TimeElapsedPattern] counts `turns` from the start of the
    adventure or the last write of `since_flag`. During play, patterns with the same `turns` and `since_flag`
    share an event at the first mark. Repeating patterns also match each later multiple of `turns`.

    [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure] reports a missed first mark for one-time patterns
    and the latest missed mark for repeating patterns. When both apply, each gets a separate event even if the
    rounds coincide. The first advance of the clock also reports marks already due at the first opening
    from a shared flag. Check `missed_for` to tell the two kinds of mark apart.

    Events arrive in round order, after any [`DawnDuskEvent`][osrlib.crawl.events.DawnDuskEvent] on the same
    round. Ties follow the order in which the adventure first uses each pair, with triggers before quests.
    Only the referee sees these events. Use a trigger's journal text for news the party learns.

    Examples:
        ```python
        from osrlib.crawl.events import TimeElapsedEvent
        from osrlib.messages import format_message

        breach = TimeElapsedEvent(turns=6, since_flag="mine.workers", rounds_total=420)
        print(format_message(breach))
        # 6 turn(s) have passed since flag mine.workers was written, at round 420.
        rise = TimeElapsedEvent(turns=3, occurrence=4, rounds_total=720)
        print(format_message(rise))
        # 12 turn(s) have passed since the adventure began, mark 4 of a count every 3 turn(s), at round 720.
        ```
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"session.time.elapsed"})
    """The only message code this event uses."""

    event_type: Literal["time_elapsed"] = "time_elapsed"
    """The event type, `time_elapsed`, which identifies this class in serialized form."""
    code: str = "session.time.elapsed"
    """The message code, always `session.time.elapsed`."""
    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: the event marks the clock for the adventure's triggers, and the players see what the
    triggers do."""
    turns: int = Field(ge=1)
    """How many turns the count ran, as the pattern's
    [`TimeElapsedPattern.turns`][osrlib.crawl.triggers.TimeElapsedPattern.turns] gives it."""
    since_flag: str | None = None
    """The flag whose most recent write started the count, or `None` for a count from the start of the adventure, as the
    pattern's [`TimeElapsedPattern.since_flag`][osrlib.crawl.triggers.TimeElapsedPattern.since_flag] gives it."""
    occurrence: int = Field(default=1, ge=1)
    """Which mark of the count this is: 1, the default, for the mark `turns` turns after the anchor, 2 for the mark
    twice `turns` after it, and so on. Only a pair that a repeating pattern names has marks after the first, and
    writing `since_flag` again starts them from 1."""
    rounds_total: int = Field(ge=0)
    """The round of the mark on the party's clock. A missed mark can precede even the first visit."""
    missed_for: Literal["once", "repeating"] | None = None
    """Which patterns can match this missed mark. `"once"` selects patterns with `repeats=False` and
    `"repeating"` selects those with `repeats=True`, even on the first occurrence. During ordinary play this
    field is `None` and matching depends on [`occurrence`][osrlib.crawl.events.TimeElapsedEvent.occurrence]."""


class TacticalRoundEvent(Event):
    """Start or end of a tactical combat round.

    Emitted with `tactical.round.opened` at the start of
    [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound] before rolling initiative, and with
    `tactical.round.ended` inside whichever command finishes the round's final turn (after advancing the game clock).
    Use matching open/end pairs to group events by round in transcripts.

    Examples:
        ```python
        from osrlib.crawl.events import TacticalRoundEvent
        from osrlib.messages import format_message

        opened = TacticalRoundEvent(round=1, moves={"character-0001": "fighting_withdrawal"})
        ended = TacticalRoundEvent(code="tactical.round.ended", round=1)
        print(format_message(opened), "|", format_message(ended))
        # Round 1 begins on the battlefield. | Round 1 ends.
        ```
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"tactical.round.opened", "tactical.round.ended"})
    """The message codes: `tactical.round.opened` and `tactical.round.ended`."""

    event_type: Literal["tactical_round"] = "tactical_round"
    """The event type, `tactical_round`, which identifies this class in serialized form."""
    code: str = "tactical.round.opened"
    """`tactical.round.opened` when the round opens, or `tactical.round.ended` when it closes."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility."""
    round: int
    """1-based tactical battle round number (including round-1 surprise free rounds)."""
    moves: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """Declared disengagement mode (`"fighting_withdrawal"` or `"retreat"`) keyed by member ID on
    `tactical.round.opened` (empty on `tactical.round.ended` or when no disengagement was declared)."""


class TacticalTurnEvent(Event):
    """Start, completion, or delay of one combatant's turn in a tactical battle.

    Emitted as turn order advances across tactical commands:

    - `tactical.turn.started`: under side initiative with
      [`Ruleset.tactical_side_turns`][osrlib.core.ruleset.Ruleset.tactical_side_turns] `== "phases"`, emitted together
      for every member in the party's contiguous block; under `"combatants"`, emitted on a member's first command; under
      individual initiative (and for monsters), emitted when that slot in `order` arrives.
    - `tactical.turn.ended`: emitted when a turn completes via
      [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction],
      [`EndTacticalTurn`][osrlib.crawl.commands.EndTacticalTurn], crossing an exit, or finishing a monster turn.
    - `tactical.turn.delayed`: emitted when `EndTacticalTurn(delay=True)` moves a member to the end of `order` under
      individual initiative.

    Incapacitated combatants forfeit their slot without emitting a `TacticalTurnEvent`.

    Examples:
        ```python
        from osrlib.crawl.events import TacticalTurnEvent
        from osrlib.messages import format_message

        started = TacticalTurnEvent(combatant_id="monster-0001", group_id="group-0001", label="goblin")
        print(format_message(started))
        # The goblin monster-0001 may act.
        ```
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {"tactical.turn.started", "tactical.turn.ended", "tactical.turn.delayed"}
    )
    """The message codes: `tactical.turn.started`, `tactical.turn.ended`, and `tactical.turn.delayed`."""

    event_type: Literal["tactical_turn"] = "tactical_turn"
    """The event type, `tactical_turn`, which identifies this class in serialized form."""
    code: str = "tactical.turn.started"
    """`tactical.turn.started`, `tactical.turn.ended`, or `tactical.turn.delayed`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility for party members and visible monsters; referee visibility for invisible monsters."""
    combatant_id: str
    """Session ID of the party member or monster."""
    group_id: str | None = None
    """Encounter group ID for a monster, or `None` for a party member."""
    label: str = ""
    """Singular monster display label matching
    [`EncounterGroupView.label`][osrlib.crawl.views.EncounterGroupView.label], or `""` for a party member."""


class DeclarationDroppedEvent(Event):
    """A party member who declared a spell or a scroll read for a tactical round fled or was confused before casting it.

    A member who is afraid flees, and so does a retainer who is deserting
    ([`RetainerView.deserting`][osrlib.crawl.views.RetainerView.deserting]) while a player character stands. A member
    who declared a cast in [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound] can't move, so a member
    who began to flee after the round opened would be stuck, unable to cast or run. The session drops the declaration
    instead, at the end of the command that frightened the member or set them deserting, and reports it with this event.
    The member then moves on their turn as a member who declared nothing and never casts the spell, so a spell they
    declared from memory stays memorized. A member whom *confusion* catches after the round opened drops the declaration
    too, as soon as their side is acting, unless they make the round's saving throw. The session takes that member's
    turn, and the spell stays memorized. The session doesn't restore a spell that a disruption already took this round.
    A `gaze_defense` the member declared with the cast still holds for the round. When you receive this event, call
    [`preview_tactical_turn`][osrlib.crawl.tactical.preview_tactical_turn] again for the member, whose moves and exits
    now show if they flee, and drop them from any casting marker you drew from
    [`TacticalView.casting`][osrlib.crawl.views.TacticalView.casting].

    The party saw the member begin the cast, so the players see it dropped. The event includes the spell only when
    the declaration was a spell from memory, which a
    [`SpellDeclaredEvent`][osrlib.crawl.events.SpellDeclaredEvent] already announced to the table. For a scroll read
    it includes neither the scroll nor its spell, so it reveals nothing from a pack the players don't see.

    Examples:
        ```python
        from osrlib.crawl.events import DeclarationDroppedEvent
        from osrlib.messages import format_message

        dropped = DeclarationDroppedEvent(character_id="character-0004", cause="afraid", spell_id="sleep")
        print(format_message(dropped))
        # character-0004 gives up casting sleep and flees in fear.
        ```
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"tactical.declaration.dropped"})
    """The only message code this event uses."""

    event_type: Literal["declaration_dropped"] = "declaration_dropped"
    """The event type, `declaration_dropped`, which identifies this class in serialized form."""
    code: str = "tactical.declaration.dropped"
    """The message code, always `tactical.declaration.dropped`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the party watches its member stop casting and run."""
    character_id: str
    """Session ID of the party member who dropped the declaration."""
    cause: Literal["afraid", "deserting", "confused"]
    """Why the member gave up the cast: `afraid` for a member with the `afraid` condition, `deserting` for a retainer
    who is deserting while a player character stands, or `confused` for a member who acts by the *confusion* spell's
    behaviour table this round. A deserter who is also afraid has `afraid`, as the refusals of their orders do."""
    spell_id: str | None = None
    """Catalog ID of the spell the member declared from memory, or `None` when the declaration was a scroll read."""
    reversed: bool = False
    """`True` when the member declared the reversed form of `spell_id`."""
    scroll: bool = False
    """`True` when the declaration was a scroll read, and `False` when it was a spell from memory."""


class CombatantMovedEvent(Event):
    """Multi-square grid movement by a party member or monster in a tactical battle.

    Emitted by [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] and during monster turns. `path` starts on the
    origin square and ends on the final square occupied so a client can animate each step. Followed by
    [`CombatantLeftEvent`][osrlib.crawl.events.CombatantLeftEvent] when crossing an exit, or by
    [`CombatantBlockedEvent`][osrlib.crawl.events.CombatantBlockedEvent] when an unseen obstacle or invisible creature
    halts the move early.

    Non-invisible monsters are visible across the battlefield (`Visibility.PLAYER`), whereas moves by invisible monsters
    use `Visibility.REFEREE`. Legacy logs recorded before 2.26.0 may populate `player_path` and `player_cost`, which
    [`player_copy`][osrlib.crawl.events.player_copy] substitutes into `path` and `cost` (clearing `facing` to `None` if
    the monster finished outside `player_path`).

    Examples:
        ```python
        from osrlib.crawl.events import CombatantMovedEvent
        from osrlib.messages import format_message

        moved = CombatantMovedEvent(
            combatant_id="character-0001",
            group_id=None,
            path=((0, 0), (1, 0), (2, 1)),
            facing="southeast",
            cost=5,
            movement_left=11,
        )
        print(format_message(moved))
        # character-0001 moves to (2, 1), facing southeast.
        ```
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"tactical.combatant.moved"})
    """The only message code this event uses."""

    event_type: Literal["combatant_moved"] = "combatant_moved"
    """The event type, `combatant_moved`, which identifies this class in serialized form."""
    code: str = "tactical.combatant.moved"
    """The message code, always `tactical.combatant.moved`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility for party members and visible monsters; referee visibility for invisible monsters."""
    combatant_id: str
    """Session ID of the moving party member or monster."""
    group_id: str | None = None
    """Encounter group ID for a monster, or `None` for a party member."""
    label: str = ""
    """Singular monster display label, or `""` for a party member."""
    path: tuple[Square, ...]
    """Ordered `(x, y)` squares traversed, from starting square to ending square."""
    player_path: tuple[Square, ...] | None = None
    """Legacy subset of `path` visible to players, or `None` when the entire move was visible (replaced into `path` and
    cleared to `None` by `player_copy`)."""
    player_cost: int | None = None
    """Movement points corresponding to `player_path`, or `None` when `player_path` is `None` (replaced into `cost` and
    cleared to `None` by `player_copy`)."""
    facing: str | None
    """Final orientation as a lowercase [`Facing`][osrlib.core.tactical.Facing] value (such as `"east"`), or `None` in a
    legacy `player_copy` that ended out of sight."""
    cost: int
    """Movement points spent (`2` per cardinal step, `3` per diagonal step, plus `2` when crossing an exit). `0` in
    the players' copy of a move with `sheet_hidden`."""
    movement_left: int | None = None
    """Remaining movement points this round for a party member, or `None` for a monster, and in the players' copy of
    a move with `sheet_hidden`."""
    move: str | None = None
    """`"fighting_withdrawal"` or `"retreat"` when moving under a declared disengagement, or `None` otherwise."""
    sheet_hidden: bool = False
    """True when the member who moved is a companion the referee controls, whose sheet the players don't see.

    The movement a member has left depends on the load they carry, so a
    [`GameSession`][osrlib.crawl.session.GameSession] sets this as it reports the move, and
    [`player_copy`][osrlib.crawl.events.player_copy] gives the players `None` in `movement_left` and `0` in `cost`,
    as [`TacticalView.movement_left`][osrlib.crawl.views.TacticalView.movement_left] has no entry for such a
    companion. The copy keeps the flag and the path. The serialized event has the key only when it's true, so every
    other move serializes as it did before the field existed."""

    @model_serializer(mode="wrap")
    def _omit_an_open_sheet(self, handler: SerializerFunctionWrapHandler):
        # A move with no companion of the referee's serializes as it did before the flag, so event logs and golden
        # files don't change. No return annotation, as `XpAwardedEvent`'s serializer explains.
        dumped = handler(self)
        if not self.sheet_hidden:
            dumped.pop("sheet_hidden", None)
        return dumped


class CombatantPlacedEvent(Event):
    """Placement or round-start entry of a combatant onto the tactical battlefield.

    The session emits `tactical.combatant.placed` when the grid opens, when
    [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield] replaces the map before the first grid round, and
    when a regenerating creature rises on a nearby square because its corpse's square is occupied.

    [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound] emits `tactical.combatant.entered` when a
    combatant in [`TacticalBattle.waiting`][osrlib.crawl.tactical.TacticalBattle.waiting], or in a group that reached
    120 feet on its way to the field, enters at the start of a round.

    Examples:
        ```python
        from osrlib.crawl.events import CombatantPlacedEvent
        from osrlib.messages import format_message

        placed = CombatantPlacedEvent(combatant_id="character-0001", square=(1, 0), facing="east")
        print(format_message(placed))
        # character-0001 stands at (1, 0), facing east.
        ```
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"tactical.combatant.placed", "tactical.combatant.entered"})
    """The message codes: `tactical.combatant.placed` and `tactical.combatant.entered`."""

    event_type: Literal["combatant_placed"] = "combatant_placed"
    """The event type, `combatant_placed`, which identifies this class in serialized form."""
    code: str = "tactical.combatant.placed"
    """`tactical.combatant.placed` at initial or revived placement, or `tactical.combatant.entered` from `waiting`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility for party members and visible monsters; referee visibility for invisible monsters."""
    combatant_id: str
    """Session ID of the placed party member or monster."""
    group_id: str | None = None
    """Encounter group ID for a monster, or `None` for a party member."""
    label: str = ""
    """Singular monster display label, or `""` for a party member."""
    square: Square
    """Assigned `(x, y)` square on the battlefield."""
    facing: str
    """Initial orientation as a lowercase [`Facing`][osrlib.core.tactical.Facing] value."""


class CombatantLeftEvent(Event):
    """Departure of a combatant across a battlefield exit.

    Emitted after [`CombatantMovedEvent`][osrlib.crawl.events.CombatantMovedEvent] when
    [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] (or a fleeing monster's move) crosses an exit. Once at least
    one party member has exited and every member still on the grid is immobilized, party flight follows with
    [`BattleEndedEvent`][osrlib.crawl.events.BattleEndedEvent] (`battle.ended.fled`).

    Examples:
        ```python
        from osrlib.crawl.events import CombatantLeftEvent
        from osrlib.messages import format_message

        left = CombatantLeftEvent(combatant_id="character-0002", exit="0,1:west")
        print(format_message(left))
        # character-0002 leaves the battle.
        ```
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"tactical.combatant.left"})
    """The only message code this event uses."""

    event_type: Literal["combatant_left"] = "combatant_left"
    """The event type, `combatant_left`, which identifies this class in serialized form."""
    code: str = "tactical.combatant.left"
    """The message code, always `tactical.combatant.left`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility for party members and visible monsters; referee visibility for invisible monsters."""
    combatant_id: str
    """Session ID of the departed party member or monster."""
    group_id: str | None = None
    """Encounter group ID for a monster, or `None` for a party member."""
    label: str = ""
    """Singular monster display label, or `""` for a party member."""
    exit: str
    """Exit edge key from [`edge_key`][osrlib.core.tactical.edge_key] that was crossed."""


class BattlefieldSetEvent(Event):
    """Creation, replacement, or staging of a tactical battlefield.

    Emitted with:

    - `tactical.field.derived`: when a tactical battle opens on a dungeon-derived battlefield (`player_copy` sets
      `width` and `height` to `None` so unseen map bounds stay hidden).
    - `tactical.field.open`: when a battle on a wilderness hex starts on or moves to the empty
      [`open_field`][osrlib.crawl.tactical.open_field]. It's the same size in every battle, so `player_copy` keeps
      `width` and `height`. The session's [`mode`][osrlib.crawl.session.GameSession.mode] is `tactical` from here on.
      The party forms up around its anchor. Each group within 120 feet forms around the square east of that
      anchor at its distance from the nearest living member, rounded up to at least one 5-foot square. See
      [`open_field_square`][osrlib.crawl.tactical.open_field_square].
    - `tactical.field.supplied`: when the grid opens on a custom map or the referee replaces the map with
      [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield] before the first grid round.
    - `tactical.field.stored`: when `SetBattlefield` stages a custom map for tactical combat, in `encounter` mode or
      in `battle` mode on a hex.

    When the grid opens or the referee replaces it, a
    [`CombatantPlacedEvent`][osrlib.crawl.events.CombatantPlacedEvent] follows for each living combatant placed.
    When the grid opens on a hex, a [`GroupApproachedEvent`][osrlib.crawl.events.GroupApproachedEvent] follows
    the placements for each approaching group with a living monster. Storing a map places nobody.

    The dead get no placement event. [`TacticalView.bodies`][osrlib.crawl.views.TacticalView.bodies] lists
    fallen monsters and NPC adventurers on the field and excludes dead party members. Render the battlefield
    from [`EncounterView.tactical`][osrlib.crawl.views.EncounterView.tactical].

    Examples:
        ```python
        from osrlib.crawl.events import BattlefieldSetEvent
        from osrlib.messages import format_message

        supplied = BattlefieldSetEvent(code="tactical.field.supplied", width=8, height=4)
        print(format_message(supplied))
        # The fight takes place on a 8 by 4 map.
        ```
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {"tactical.field.derived", "tactical.field.open", "tactical.field.supplied", "tactical.field.stored"}
    )
    """The message codes: `tactical.field.derived`, `tactical.field.open`, `tactical.field.supplied`, and
    `tactical.field.stored`."""

    event_type: Literal["battlefield_set"] = "battlefield_set"
    """The event type, `battlefield_set`, which identifies this class in serialized form."""
    code: str = "tactical.field.derived"
    """`tactical.field.derived`, `tactical.field.open`, `tactical.field.supplied`, or `tactical.field.stored`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility."""
    width: int | None
    """Battlefield width in 5-foot squares, or `None` in the [`player_copy`][osrlib.crawl.events.player_copy] of a
    `tactical.field.derived` event."""
    height: int | None
    """Battlefield height in 5-foot squares, or `None` in the `player_copy` of a `tactical.field.derived` event."""


class GroupApproachedEvent(Event):
    """How far away a monster group off the battlefield is, in a tactical battle on a wilderness hex.

    Emitted for each living group in
    [`TacticalBattle.approaching`][osrlib.crawl.tactical.TacticalBattle.approaching]:

    - When the battle moves to or starts on the grid, after the placements. The distance is the one the grid phase
      starts with, which can be less than the last one the abstract battle reported, because it's measured from the
      nearest member instead of the party line.
    - By [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound], before initiative, when the group's
      distance changed.

    A group at 120 feet has arrived. Its monsters try to enter at the next declaration. Each that finds room
    gets a [`CombatantPlacedEvent`][osrlib.crawl.events.CombatantPlacedEvent] with `tactical.combatant.entered`.
    On the open field, monsters try the east edge first, 150 feet from where the party formed up. The group's
    distance can therefore increase on entry. On a field from
    [`SetBattlefield`][osrlib.crawl.commands.SetBattlefield], monsters try their anchor first.

    Examples:
        ```python
        from osrlib.crawl.events import GroupApproachedEvent
        from osrlib.messages import format_message

        near = GroupApproachedEvent(group_id="group-0002", label="orc", label_plural="orcs", count=3, distance_feet=240)
        print(format_message(near))
        # The 3 orcs (group-0002) are now 240' away.
        ```
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"tactical.group.approached"})
    """The only message code this event uses."""

    event_type: Literal["group_approached"] = "group_approached"
    """The event type, `group_approached`, which identifies this class in serialized form."""
    code: str = "tactical.group.approached"
    """The message code, always `tactical.group.approached`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility, even for a group of invisible monsters, as for a
    [`GroupMovedEvent`][osrlib.crawl.events.GroupMovedEvent] in an abstract battle."""
    group_id: str
    """Encounter group ID of the approaching group."""
    label: str = ""
    """What to call one creature of the group, as in
    [`EncounterGroupView.label`][osrlib.crawl.views.EncounterGroupView.label]."""
    label_plural: str = ""
    """What to call two or more creatures of the group, as in
    [`EncounterGroupView.label_plural`][osrlib.crawl.views.EncounterGroupView.label_plural]."""
    count: int | None = None
    """How many creatures of the group are alive, as in
    [`EncounterGroupView.count`][osrlib.crawl.views.EncounterGroupView.count]."""
    distance_feet: int
    """How far the group is from the party's anchor, in feet, and never less than 120. The anchor is where the party
    formed up on the field, and it doesn't move with the party."""


class CombatantBlockedEvent(Event):
    """Early stop during tactical movement caused by an unseen obstacle or invisible creature.

    Emitted by [`MoveCombatant`][osrlib.crawl.commands.MoveCombatant] (and monster turns) when a path steps onto an
    invisible enemy's square (`problem="occupied"`, `cost=0`), or when a member's path on a map-derived battlefield
    enters unseen terrain beyond `TacticalView.seen` and hits solid rock, a wall, a cut corner, or the battlefield
    boundary (`cost` equals `2` or `3` for the blocked step). Any steps completed before the obstacle emit a preceding
    [`CombatantMovedEvent`][osrlib.crawl.events.CombatantMovedEvent], and any requested `exit` is skipped. Steps
    rejected by visible `TacticalView.walls` or `blocked` fail pre-validation instead of emitting this event.

    Examples:
        ```python
        from osrlib.crawl.events import CombatantBlockedEvent
        from osrlib.messages import format_message

        bumped = CombatantBlockedEvent(combatant_id="character-0001", square=(12, 2), problem="blocked")
        print(format_message(bumped))
        # character-0001 is stopped by solid ground at (12, 2).
        ```
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"tactical.combatant.blocked"})
    """The only message code this event uses."""

    event_type: Literal["combatant_blocked"] = "combatant_blocked"
    """The event type, `combatant_blocked`, which identifies this class in serialized form."""
    code: str = "tactical.combatant.blocked"
    """The message code, always `tactical.combatant.blocked`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility for party members and visible monsters; referee visibility for invisible monsters."""
    combatant_id: str
    """Session ID of the blocked party member or monster."""
    group_id: str | None = None
    """Encounter group ID for a monster, or `None` for a party member."""
    label: str = ""
    """Singular monster display label, or `""` for a party member."""
    square: Square
    """Unentered `(x, y)` coordinate that blocked the step (out of bounds when `problem == "out_of_bounds"`)."""
    problem: str = "occupied"
    """Blocking reason as a [`MoveProblem`][osrlib.core.tactical.MoveProblem] value: `"occupied"` for an unseen
    creature, or `"out_of_bounds"`, `"blocked"`, `"wall"`, or `"cut_corner"` for unseen terrain."""
    cost: int = 0
    """Movement points charged for the refused step (`2` cardinal or `3` diagonal for unseen terrain, `0` when blocked
    by an unseen creature)."""


class CombatantFacedEvent(Event):
    """In-place orientation change during a tactical action.

    Emitted by [`TakeTacticalAction`][osrlib.crawl.commands.TakeTacticalAction] and monster turns when an attacker turns
    toward its target or a melee target turns toward its first melee attacker since its last turn started (orientation
    changes from walking appear on [`CombatantMovedEvent`][osrlib.crawl.events.CombatantMovedEvent] instead).

    Examples:
        ```python
        from osrlib.crawl.events import CombatantFacedEvent
        from osrlib.messages import format_message

        turned = CombatantFacedEvent(combatant_id="character-0001", facing="north", toward_id="monster-0001")
        print(format_message(turned))
        # character-0001 turns to face north.
        ```
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"tactical.combatant.faced"})
    """The only message code this event uses."""

    event_type: Literal["combatant_faced"] = "combatant_faced"
    """The event type, `combatant_faced`, which identifies this class in serialized form."""
    code: str = "tactical.combatant.faced"
    """The message code, always `tactical.combatant.faced`."""
    visibility: Visibility = Visibility.PLAYER
    """Player visibility for party members and visible monsters; referee visibility for invisible monsters."""
    combatant_id: str
    """Session ID of the combatant whose facing changed."""
    group_id: str | None = None
    """Encounter group ID for a monster, or `None` for a party member."""
    label: str = ""
    """Singular monster display label, or `""` for a party member."""
    facing: str
    """New orientation as a lowercase [`Facing`][osrlib.core.tactical.Facing] value (such as `"north"`)."""
    toward_id: str
    """Session ID of the combatant turned toward."""


class TacticalInitiativeRolledEvent(InitiativeRolledEvent):
    """Initiative roll for a tactical combat round with unseen-monster filtering.

    Extends [`InitiativeRolledEvent`][osrlib.core.events.InitiativeRolledEvent] and is emitted by
    [`DeclareTacticalRound`][osrlib.crawl.commands.DeclareTacticalRound].
    [`player_copy`][osrlib.crawl.events.player_copy] strips any IDs in `unseen` from `entries`, `order`, and `fixed`
    and empties `unseen` so initiative rolls never reveal invisible monsters.

    Examples:
        ```python
        from osrlib.core.events import InitiativeRoll
        from osrlib.crawl.events import TacticalInitiativeRolledEvent, player_copy

        party = InitiativeRoll(key="party", rolls=(5,), total=5)
        monsters = InitiativeRoll(key="monsters", rolls=(2,), total=2)
        roll = TacticalInitiativeRolledEvent(
            mode="side",
            entries=(party, monsters),
            order=("character-0001", "monster-0001"),
            unseen=("monster-0001",),
        )
        print(player_copy(roll).order, player_copy(roll).unseen)
        # ('character-0001',) ()
        ```
    """

    event_type: Literal["tactical_initiative_rolled"] = "tactical_initiative_rolled"  # type: ignore[assignment]
    """The event type, `tactical_initiative_rolled`, which identifies this class in serialized form."""
    unseen: tuple[str, ...] = ()
    """Invisible monster IDs present in `order` at roll time (`()` in `player_copy`)."""


class HexEnteredEvent(Event):
    """The party reached a hex of the setting's map.

    Use this event to update the party marker after [`Travel`][osrlib.crawl.commands.Travel] reaches a new
    hex, [`PlaceParty`][osrlib.crawl.commands.PlaceParty] moves the party onto a different wilderness hex, or
    [`LeaveDungeon`][osrlib.crawl.commands.LeaveDungeon] brings it outside. Setting out from town on the
    same hex produces only a [`LocationEnteredEvent`][osrlib.crawl.events.LocationEnteredEvent].

    Use the terrain and place name to describe what the party sees. The address can be wrong while the party
    is lost. Only the referee gets [`HexReachedEvent`][osrlib.crawl.events.HexReachedEvent].
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"travel.hex.entered"})
    """The only message code this event uses."""

    event_type: Literal["hex_entered"] = "hex_entered"
    """The event type, `hex_entered`, which identifies this class in serialized form."""
    code: str = "travel.hex.entered"
    """The message code, always `travel.hex.entered`."""
    visibility: Visibility = Visibility.PLAYER
    """Players see the surroundings at their estimated position."""
    at: str
    """The address where the party believes it is, such as `"0204"`. Never replace it with the referee's address."""
    terrain: str
    """The hex's [`Terrain`][osrlib.core.wilderness.Terrain], such as `"forest"`."""
    name: str = ""
    """The name of the place on the hex, from its [`HexSpec`][osrlib.crawl.region.HexSpec], or an empty string."""
    town_id: str | None = None
    """The town on this hex, as in [`TravelView.town_id`][osrlib.crawl.views.TravelView.town_id], or `None`."""
    town_name: str = ""
    """The name of the town, or an empty string on a hex without one."""
    entrances: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """Dungeon names by id for the entrances the party sees here in the current adventure, in the order of
    [`TravelView.entrances`][osrlib.crawl.views.TravelView.entrances]. Events saved before these fields were
    added have no town or entrances recorded."""


class MarchEndedEvent(Event):
    """The party finished one march order, possibly short of the next hex.

    Every accepted [`Travel`][osrlib.crawl.commands.Travel] emits one. The `code` says why the party stopped.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {"travel.march.arrived", "travel.march.spent", "travel.march.stopped"}
    )
    """`travel.march.arrived` when the party reached the next hex, `travel.march.spent` when it used up its day's march
    on the way, and `travel.march.stopped` when a member died, an encounter opened, or the
    party could walk no farther."""

    event_type: Literal["march_ended"] = "march_ended"
    """The event type, `march_ended`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Players see the direction, duration, and outcome of their march."""
    direction: str
    """The [`HexDirection`][osrlib.crawl.region.HexDirection] that the players chose, such as `"northeast"`.
    Never substitute the actual direction from the referee's event."""
    rounds: int
    """Time spent marching in ten-second rounds, excluding encounters. When this is zero, check `code`.
    With `travel.march.stopped`, an encounter interrupted the party before it moved. With
    `travel.march.arrived`, the party covered the full distance on an earlier order and crossed the boundary now."""


class HexReachedEvent(Event):
    """The actual arrival hex, for the referee alone.

    [`HexEnteredPattern`][osrlib.crawl.triggers.HexEnteredPattern] matches this event. Players receive a later
    [`HexEnteredEvent`][osrlib.crawl.events.HexEnteredEvent] with the address they believe they reached.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"travel.hex.reached"})
    """The only message code this event uses."""

    event_type: Literal["hex_reached"] = "hex_reached"
    """The event type, `hex_reached`, which identifies this class in serialized form."""
    code: str = "travel.hex.reached"
    """The message code, always `travel.hex.reached`."""
    visibility: Literal[Visibility.REFEREE] = Visibility.REFEREE
    """Only the referee sees the actual course and position."""
    at: str
    """The true address on the map, such as `"0204"`. Never send this field to players."""
    reckoned: str | None = None
    """Where a lost party believed it was as it came to the hex, or `None` for a party with its bearings."""
    direction: str | None = None
    """The actual [`HexDirection`][osrlib.crawl.region.HexDirection] on a march, or `None` for other arrivals.
    Compare with [`MarchEndedEvent.direction`][osrlib.crawl.events.MarchEndedEvent.direction] on the referee screen."""


class CourseRolledEvent(Event):
    """The referee's check on the first risky hex crossing of a marching day.

    The same turn applies to each risky crossing until the party regains its bearings or the marching day ends.
    A crossing interrupted on the last step still belongs to that marching day, even if the party camps first.
    Water or the map edge can force the party back onto its intended course.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"travel.course.kept", "travel.course.lost"})
    """`travel.course.kept` for no turn and `travel.course.lost` for a left or right turn before checking obstacles."""

    event_type: Literal["course_rolled"] = "course_rolled"
    """The event type, `course_rolled`, which identifies this class in serialized form."""
    visibility: Literal[Visibility.REFEREE] = Visibility.REFEREE
    """Referee visibility. The players find out in play that they're lost."""
    roll: int
    """The d6."""
    chance: int
    """A roll this low or lower gives a turn. The terrain of the hex the party leaves sets the threshold."""
    veer: Literal[-1, 0, 1]
    """Turn 60° left for `-1` or right for `1`. Continue straight for `0`."""


class EncounterCheckEvent(Event):
    """The referee's daily check for a wandering encounter on the road.

    Read [`Journey.check`][osrlib.crawl.states.Journey.check] for the schedule. A check that lapses produces no
    event. If a group appears, the encounter opens in the same result and interrupts any march or rest.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"travel.encounter.checked"})
    """The only message code this event uses."""

    event_type: Literal["encounter_check"] = "encounter_check"
    """The event type, `encounter_check`, which identifies this class in serialized form."""
    code: str = "travel.encounter.checked"
    """The message code, always `travel.encounter.checked`."""
    visibility: Literal[Visibility.REFEREE] = Visibility.REFEREE
    """Referee visibility. The players see only what comes of it, and `at` would tell a lost party where it is."""
    at: str
    """The party's true hex."""
    terrain: str
    """The [`Terrain`][osrlib.core.wilderness.Terrain] of that hex."""
    zone: str | None = None
    """The [`ZoneSpec.id`][osrlib.crawl.region.ZoneSpec.id] of the zone the hex is in, or `None` outside every zone."""
    chance: int
    """The chance in six, from the zone if it sets one and otherwise from the terrain."""
    roll: int | None = None
    """The d6 result, even for a chance of 6 in 6. A chance of zero skips the roll and gives `None`."""
    encounter: bool
    """Whether a group appeared. A failed row condition makes this false even if the check succeeded."""
    absent_row: str | None = None
    """Name of the selected zone row if its [`requires`][osrlib.crawl.dungeon.WanderingRow.requires] condition
    failed, otherwise `None`. The game doesn't roll again."""


class BearingsFoundEvent(Event):
    """The players learn where to correct their chart.

    Redraw the whole chart from [`PlayerView.travel`][osrlib.crawl.views.PlayerView.travel] because earlier
    discoveries can move. A correction on arrival precedes [`HexEnteredEvent`][osrlib.crawl.events.HexEnteredEvent].
    If a game opens with a correction, the first view already includes it and there's no event.
    After [`CarryOn`][osrlib.crawl.commands.CarryOn], use the new view for the new party's position.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"travel.bearings.found"})
    """The only message code this event uses."""

    event_type: Literal["bearings_found"] = "bearings_found"
    """The event type, `bearings_found`, which identifies this class in serialized form."""
    code: str = "travel.bearings.found"
    """The message code, always `travel.bearings.found`."""
    visibility: Visibility = Visibility.PLAYER
    """Players see the corrected address and the earlier estimate."""
    at: str
    """The corrected address. For `reason="fall"`, this is the hex where the party fell outdoors or the hex
    where it went underground, even if it later crossed a tunnel."""
    reckoned: str
    """Where the party believed it was. It can equal `at` when only the chart was wrong."""
    reason: Literal["town", "landmark", "guide", "place", "chart", "arrival", "fall"]
    """Why the game corrected the chart.

    - `town` means the party reached a town hex.
    - `landmark` means a landmark with a unique name came into sight.
    - `guide` means the conditions for a reliable guide hold.
    - `place` means the party recognizes a named place, an entrance, or a pile of goods charted elsewhere.
    - `chart` means the surroundings contradict the chart.
    - `arrival` covers a referee placement, emerging on another hex, or reaching a hex named in a
      [`HexEnteredPattern`][osrlib.crawl.triggers.HexEnteredPattern].
    - `fall` means [`CarryOn`][osrlib.crawl.commands.CarryOn] corrected the fallen party's chart."""


class ForagingEvent(Event):
    """The result of one marching day's foraging at a meal outside town.

    Read this before the individual [`ProvisionsEvent`][osrlib.crawl.events.ProvisionsEvent] records.
    A meal in town cancels pending rolls and produces no foraging event.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"travel.foraging.found", "travel.foraging.nothing"})
    """`travel.foraging.found` when the party found food, and `travel.foraging.nothing` when it didn't."""

    event_type: Literal["foraging"] = "foraging"
    """The event type, `foraging`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Players see what they found."""
    roll: int
    """The d6. The party finds food on a 1."""
    people: int = 0
    """Meals found, from 1 to 6 on success or 0 on failure. This can exceed the party size. Discard any surplus."""


class RestOwedEvent(Event):
    """The party now owes a full day's rest or has just completed one.

    Show the −1 penalty to attack and damage rolls when the party marches past eight hours or sleeps after
    six marching days. The penalty applies once until the party completes
    [`Rest(kind="day")`][osrlib.crawl.commands.Rest].
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"travel.rest.owed", "travel.rest.taken"})
    """`travel.rest.owed` when the penalty starts, and `travel.rest.taken` when a full day's rest lifts it."""

    event_type: Literal["rest_owed"] = "rest_owed"
    """The event type, `rest_owed`, which identifies this class in serialized form."""
    visibility: Visibility = Visibility.PLAYER
    """Players see when the marching penalty starts and ends."""


CRAWL_EVENT_CLASSES: tuple[type[Event], ...] = (
    PartyMovedEvent,
    PartyReorderedEvent,
    LocationEnteredEvent,
    DoorEvent,
    ListenedEvent,
    DetectionRolledEvent,
    SearchCompletedEvent,
    TrapEvent,
    FeatureUsedEvent,
    HazardAppliedEvent,
    LastingModifierEvent,
    ItemAcquiredEvent,
    ItemConsumedEvent,
    ItemsDroppedEvent,
    ItemsLeftBehindEvent,
    ItemsGivenEvent,
    LightEvent,
    RestedEvent,
    RestEndedEvent,
    FatigueEvent,
    ProvisionsEvent,
    WanderingCheckEvent,
    EncounterStartedEvent,
    EncounterGroupJoinedEvent,
    SurpriseRolledEvent,
    StanceChangedEvent,
    EvasionEvent,
    EvasionRolledEvent,
    FlightEvent,
    FlightRolledEvent,
    PursuitEvent,
    ExhaustionEvent,
    LootDroppedEvent,
    EncounterEndedEvent,
    BattleStartedEvent,
    BattleRoundEvent,
    SpellDeclaredEvent,
    GroupMovedEvent,
    MemberMovedEvent,
    MemberWithdrewEvent,
    PartyLineMovedEvent,
    PartyRanksChangedEvent,
    FallenStruckEvent,
    HideAttemptedEvent,
    MonsterFledEvent,
    MonsterEscapedEvent,
    MonstersLeftBehindEvent,
    MonsterDefeatedEvent,
    BattleEndedEvent,
    HoardGeneratedEvent,
    ItemUsedEvent,
    ItemIdentifiedEvent,
    CurseRevealedEvent,
    NpcPartySpawnedEvent,
    AdventureXpAwardEvent,
    TreasureSoldEvent,
    HealingPurchasedEvent,
    FlagSetEvent,
    MonstersSpawnedEvent,
    XpAwardedEvent,
    CharacterLeveledUpEvent,
    TimeAdvancedEvent,
    GameOverEvent,
    DiceRolledEvent,
    TriggerFiredEvent,
    JournalEntryAddedEvent,
    NoteRecordedEvent,
    QuestActivatedEvent,
    ObjectiveRevealedEvent,
    ObjectiveCompletedEvent,
    QuestCompletedEvent,
    QuestFailedEvent,
    AdventureCompletedEvent,
    ItemsRemovedEvent,
    MemberAddedEvent,
    MemberRemovedEvent,
    CoinsExchangedEvent,
    CarryingTreasureSetEvent,
    TrapStateSetEvent,
    ItemsTakenEvent,
    PartyColumnsSetEvent,
    HitEffectDueEvent,
    HiddenStateSetEvent,
    AreaResolvedEvent,
    ParleyUnansweredEvent,
    MonsterDisintegratedEvent,
    GroupMoraleSetEvent,
    JointSpellEvent,
    SleeperWokenEvent,
    ItemReadiedEvent,
    MonsterRevealedEvent,
    DawnDuskEvent,
    TimeElapsedEvent,
    TacticalRoundEvent,
    TacticalTurnEvent,
    TacticalInitiativeRolledEvent,
    CombatantBlockedEvent,
    CombatantFacedEvent,
    CombatantMovedEvent,
    CombatantPlacedEvent,
    CombatantLeftEvent,
    BattlefieldSetEvent,
    GroupApproachedEvent,
    ParleyAnsweredEvent,
    ControlChangedEvent,
    MemberKindChangedEvent,
    RetainerSetEvent,
    LoyaltyChangedEvent,
    ApplicantsFoundEvent,
    OfferAnsweredEvent,
    RetainerHiredEvent,
    ReputationChangedEvent,
    IllWillChangedEvent,
    CommandHeldEvent,
    WagePaidEvent,
    TreasureShareDueEvent,
    RetainerPaidEvent,
    RetainersSettledEvent,
    ClassChosenEvent,
    DeclarationDroppedEvent,
    EncounterRoundPassedEvent,
    RecruitRolledEvent,
    AdventureLeftEvent,
    AdventureResumedEvent,
    HexEnteredEvent,
    HexReachedEvent,
    CourseRolledEvent,
    EncounterCheckEvent,
    BearingsFoundEvent,
    ForagingEvent,
    MarchEndedEvent,
    RestOwedEvent,
)
"""The event classes defined in this module, in registration order.

Walk it to build a table of the crawl events, or to generate client types from their JSON
Schemas. For every event class, including the kernel events from
[`osrlib.core.events`][osrlib.core.events], use
[`ALL_EVENT_CLASSES`][osrlib.crawl.events.ALL_EVENT_CLASSES].
"""

ALL_EVENT_CLASSES: tuple[type[Event], ...] = (*KERNEL_EVENT_CLASSES, *CRAWL_EVENT_CLASSES)
"""Every event class the library can emit: the kernel classes first, then the ones in this module.

Walk it when you generate something from every event, like client types, a documentation table,
or a schema bundle. Each class has its event type in `model_fields["event_type"].default` and its
codes in `allowed_codes`.
"""

AnyEvent = Annotated[
    Union[*ALL_EVENT_CLASSES],
    Field(discriminator="event_type"),
]
"""Any event the library can emit, as a union pydantic discriminates on `event_type`.

Use it to type a value that can be an event of any class, and hand it to a
[`TypeAdapter`][pydantic.type_adapter.TypeAdapter] to get a tagged-union JSON Schema for a client
in another language. Each property's `description` in the schema is the docstring of its field.
To parse one record, call [`parse_any_event`][osrlib.crawl.events.parse_any_event] instead. It
returns `None` for an event type or a code this version doesn't define, rather than raising on it.

```python
from pydantic import TypeAdapter

from osrlib.crawl.events import AnyEvent

schema = TypeAdapter(AnyEvent).json_schema()
print(schema["discriminator"]["propertyName"])
# event_type
```
"""


@cache
def _all_classes_by_type() -> dict[str, type[Event]]:
    return _classes_by_type(ALL_EVENT_CLASSES)


def _purchase_units(event: ItemAcquiredEvent) -> ItemAcquiredEvent:
    """Expand old lots in order, leaving purchases that don't fit the shop's rules intact."""
    listed = Counter(event.item_ids)
    if listed == event.item_quantities:
        return event  # Already one entry per unit.
    # Pre-2.19 logs omit the field. A listener can supply an empty or partial map instead.
    has_counts = "item_quantities" in event.model_fields_set
    if has_counts and listed.keys() != event.item_quantities.keys():
        return event

    from osrlib.data import load_equipment

    # The shop's largest lot bounds how far an untrusted log can expand a single entry.
    catalog = load_equipment()
    sizes = {item.id: item.lot_size for item in (*catalog.gear, *catalog.ammunition)}
    if has_counts:
        largest = max(sizes.values())
        for key, lots in listed.items():
            size, remainder = divmod(event.item_quantities[key], lots)
            if remainder or not 1 <= size <= largest:
                return event
            sizes[key] = size
    units = tuple(key for key in event.item_ids for _ in range(sizes.get(key, 1)))
    quantities = event.item_quantities if has_counts else Counter(units)
    return event.model_copy(update={"item_ids": units, "item_quantities": quantities})


def parse_any_event(data: Mapping[str, object]) -> Event | None:
    """Rebuild one serialized event, kernel or crawl, skipping types and codes this version doesn't define.

    Call it on records that came out of an event's `model_dump` or out of a save's event log, like
    a log you are replaying, a stream you received over a network, or a file you are analyzing.
    [`load_game`][osrlib.persistence.load_game] calls it for each entry in a save's event log, and
    keeps the raw record for an entry that returns `None`.

    When reading an older log, the parser infers [`GameOverEvent.cause`][osrlib.crawl.events.GameOverEvent.cause]
    from the old reason. It expands purchase lots to one ID per unit in
    [`ItemAcquiredEvent.item_ids`][osrlib.crawl.events.ItemAcquiredEvent.item_ids]. A re-saved purchase with
    empty [`item_quantities`][osrlib.crawl.events.ItemAcquiredEvent.item_quantities] stays listed by lot.
    Use `load_game` on the save to match it to its command.

    A newer osrlib can add event types, and message codes on an existing type, within the same
    schema version. For an `event_type` this version has no class for, or a well-formed `code` that
    the type's class doesn't list in `allowed_codes`, it returns `None` rather than raising, so a log
    from a newer osrlib still loads. Fields the class doesn't define are ignored. What you get
    back is an instance of the matching class, which you can pass to
    [`format_message`][osrlib.messages.format_message] like any other event.

    Args:
        data: One event as a mapping, from `model_dump` (in either Python or JSON mode) or from
            parsed JSON.

    Returns:
        The event, or `None` when its `event_type` belongs to no class in
        [`ALL_EVENT_CLASSES`][osrlib.crawl.events.ALL_EVENT_CLASSES], or when its class doesn't
        define its `code`.

    Raises:
        osrlib.errors.ContentValidationError: If the event type and code are known but the payload doesn't
            fit the class, like a record missing a required field or a code in the wrong format. The message
            lists the first 20 problems. It's also raised when `data` isn't a mapping, such as a JSON array or
            number, and when it has a key of more than 200 characters with many values under it.

    Examples:
        ```python
        from osrlib.crawl.events import PartyMovedEvent, parse_any_event

        event = PartyMovedEvent(code="exploration.party.moved", x=1, y=0, facing="east")
        record = event.model_dump()
        print(parse_any_event(record) == event)
        # True

        print(parse_any_event({"event_type": "teleported", "code": "exploration.party.teleported"}))
        # None

        print(parse_any_event({**record, "code": "exploration.party.teleported"}))
        # None
        ```
    """
    event = _parse_record(data, _all_classes_by_type(), "event")
    if isinstance(event, ItemAcquiredEvent) and event.origin == "purchase":
        return _purchase_units(event)
    return event


_WITHHELD_FROM_PLAYERS: dict[type[Event], dict[str, object]] = {
    TrapEvent: {"trap_ref": ""},
    FeatureUsedEvent: {"feature_id": "", "use_id": ""},
    LastingModifierEvent: {"modifier_id": ""},
    SearchCompletedEvent: {"found": ()},
    MonsterDefeatedEvent: {"template_id": "", "xp": 0},
    UndeadTurnedEvent: {"types.template_id": "", "types.column": None, "types.threshold": None},
    LevelDrainedEvent: {"spawn_consequence": None},
}
"""The fields that `player_copy` blanks in a player event, and the value each one gets, by event class.

A dotted name reaches into each model of a tuple field: `"types.column"` is the `column` of every entry of `types`.
Each field here contains an authored id, or a value that identifies one, that the player view hides. The test that
checks the event catalog for leaks reads this table, so a new field of a player event is either listed here or on that
test's allowlist."""

_PLAYER_EFFECT_IDS: dict[type[Event], dict[str, str]] = {
    ConditionGainedEvent: {"effect_id": "player_effect_id"},
    ConditionRemovedEvent: {"effect_id": "player_effect_id"},
    MagicDispelledEvent: {
        "released_effect_ids": "released_player_effect_ids",
        "surviving_effect_ids": "surviving_player_effect_ids",
    },
}
"""The effect id fields that `player_copy` fills from the event's player id fields, by event class (#612).

Each entry maps a field the players read to the field that holds the players' ids for it. The copy moves the player
ids into the field the players read and empties the player id field. An event that no session gave player ids keeps
its effect ids."""


def _trim_initiative(data: dict) -> None:
    unseen = set(data["unseen"])
    data["entries"] = tuple(entry for entry in data["entries"] if entry["key"] not in unseen)
    data["order"] = tuple(key for key in data["order"] if key not in unseen)
    data["fixed"] = tuple(entry for entry in data["fixed"] if entry["key"] not in unseen)
    data["unseen"] = ()


def _trim_path(data: dict) -> None:
    if data["player_path"] is not None:
        if not data["player_path"] or data["player_path"][-1] != data["path"][-1]:
            data["facing"] = None
        data["path"] = data["player_path"]
        data["cost"] = data["player_cost"] if data["player_cost"] is not None else 0
        data["player_path"] = None
        data["player_cost"] = None


def _hide_field_size(data: dict) -> None:
    if data["code"] == "tactical.field.derived":
        data["width"] = None
        data["height"] = None


def _show_the_class_the_players_see(data: dict) -> None:
    # `shown_class_id` stays, as the mark that the level is withheld.
    if data.get("shown_class_id") is not None:
        data["class_id"] = data["shown_class_id"]
        data["level"] = 0


def _trim_move(data: dict) -> None:
    _trim_path(data)
    if data.get("sheet_hidden"):
        data["cost"] = 0
        data["movement_left"] = None


def _hide_the_giver(data: dict) -> None:
    if data.get("source_hidden"):
        data["from_id"] = None


def _hide_attack_numbers(data: dict) -> None:
    if data.get("attacker_sheet_hidden"):
        data["modifier"] = None
        data["total"] = None
        data["required"] = None
    if data.get("defender_sheet_hidden"):
        data["defender_ac"] = None
        data["required"] = None


def _hide_cast_outcome(data: dict) -> None:
    if data.get("target_sheet_hidden"):
        data["manual"] = False


def _hide_save_numbers(data: dict) -> None:
    if data.get("target_sheet_hidden"):
        data["modifier"] = None
        data["required"] = None


_PLAYER_REWRITES: dict[type[Event], Any] = {
    TacticalInitiativeRolledEvent: _trim_initiative,
    CombatantMovedEvent: _trim_move,
    BattlefieldSetEvent: _hide_field_size,
    MemberAddedEvent: _show_the_class_the_players_see,
    AttackRolledEvent: _hide_attack_numbers,
    SavingThrowRolledEvent: _hide_save_numbers,
    SpellCastEvent: _hide_cast_outcome,
    ProvisionsEvent: _hide_the_giver,
}
"""The functions that `player_copy` runs on the fields of a player event, by event class.

Each one leaves out what the party couldn't see when the event happened: an unseen monster's place in the initiative
roll, the squares of a monster's path the party didn't see, the size of a battlefield built from the map, and, for a
companion under the referee's control, the true class and the level they joined at, the movement they have left, and
the numbers of their attacks and saves that state their sheet. The event itself records what to leave
out, so the copy reads no session."""

_RECORD_FIELDS = ("event_type", "code", "visibility")
"""The fields that `player_copy` keeps in a player-visibility record that osrlib has no class for."""


def _withheld_fields(cls: type) -> dict[str, object] | None:
    for base in cls.__mro__:
        if base in _WITHHELD_FROM_PLAYERS:
            return _WITHHELD_FROM_PLAYERS[base]
    return None


def _player_effect_ids(event: Event) -> dict[str, object]:
    """The fields of the players' copy that take the event's player effect ids, or an empty dict when it has none."""
    for base in type(event).__mro__:
        if base in _PLAYER_EFFECT_IDS:
            fields = _PLAYER_EFFECT_IDS[base]
            sources = {target: getattr(event, source) for target, source in fields.items()}
            if all(value is None or value == () for value in sources.values()):
                return {}
            empty = {source: () if isinstance(sources[target], tuple) else None for target, source in fields.items()}
            return {**sources, **empty}
    return {}


def _blank(data: dict, path: str, value: object) -> None:
    name, _, rest = path.partition(".")
    if not rest:
        data[name] = value
        return
    entries = data[name]
    if not isinstance(entries, (list, tuple)):
        raise TypeError(f"withheld field path {path!r} reaches into {type(entries).__name__}, not a tuple of models")
    for entry in entries:
        _blank(entry, rest, value)


@overload
def player_copy[E: Event](event: E) -> E | None: ...


@overload
def player_copy(event: Mapping[str, object]) -> dict | None: ...


def player_copy(event: Event | Mapping[str, object]) -> Event | dict | None:
    """Return the copy of an event that you can send to the players, or `None` for a referee event.

    Call it on every event before it leaves your program for a player's screen or browser: each event of a
    [`CommandResult`][osrlib.crawl.commands.CommandResult], or each entry of
    [`GameSession.event_log`][osrlib.crawl.session.GameSession.event_log]. Send the copy it returns, and send nothing
    when it returns `None`. Keep the event itself for your referee's screen, your logs, and your saves.

    A player event can contain an id that an adventure's author wrote, for something the player view doesn't show the
    players: the area beyond a door they haven't opened, a cache the view lists only under its handle, or the true
    template of a monster they saw as something else. The copy blanks each such field and leaves every other field
    unchanged:

    - [`TrapEvent.trap_ref`][osrlib.crawl.events.TrapEvent.trap_ref] is empty. Read `area_handle` for a room trap
      and `feature_id` for a treasure trap.
    - [`SearchCompletedEvent.found`][osrlib.crawl.events.SearchCompletedEvent.found] is empty. Read `finds`.
    - [`FeatureUsedEvent.feature_id`][osrlib.crawl.events.FeatureUsedEvent.feature_id] and its `use_id` are empty.
      Read `feature_handle` and `use_handle`.
    - [`LastingModifierEvent.modifier_id`][osrlib.crawl.events.LastingModifierEvent.modifier_id] is empty. Read
      `modifier_handle`.
    - [`MonsterDefeatedEvent.template_id`][osrlib.crawl.events.MonsterDefeatedEvent.template_id] is empty and its
      `xp` is `0`. Read `family_id` and `group_id`.
    - In each entry of [`UndeadTurnedEvent.types`][osrlib.core.events.UndeadTurnedEvent.types], `template_id` is
      empty and `column` and `threshold` are `None`. Read `family_id`, `group_ids`, and `outcome`.
    - [`LevelDrainedEvent.spawn_consequence`][osrlib.core.events.LevelDrainedEvent.spawn_consequence] is `None`,
      because the undead creature's rules text can name what it is.

    An effect's `effect_id` counts every effect of the session, the ones the players never saw included, so the copy
    gives the players the id the session gave the effect for them instead:

    - In a [`ConditionGainedEvent`][osrlib.core.events.ConditionGainedEvent] or a
      [`ConditionRemovedEvent`][osrlib.core.events.ConditionRemovedEvent] that has a `player_effect_id`, `effect_id`
      is that id, such as `player-effect-0001`, and `player_effect_id` is `None`.
    - In a [`MagicDispelledEvent`][osrlib.core.events.MagicDispelledEvent] that has player ids,
      `released_effect_ids` and `surviving_effect_ids` are the `released_player_effect_ids` and
      `surviving_player_effect_ids`, and those two are empty.

    An event without player ids, such as one from a log that an earlier osrlib wrote, keeps its effect ids. Read
    `effect_id` in the copy to tie together the events about one effect.

    In a tactical battle, the copy leaves out what the party couldn't see when the event happened:

    - [`TacticalInitiativeRolledEvent`][osrlib.crawl.events.TacticalInitiativeRolledEvent] leaves the combatants in
      its `unseen` out of `entries`, `order`, and `fixed`, and empties `unseen`.
    - [`CombatantMovedEvent`][osrlib.crawl.events.CombatantMovedEvent] has its `player_path` in `path` and its
      `player_cost` in `cost`, when it has them, and both are `None`. Its `facing` is `None` when the `player_path`
      doesn't end where the monster stopped.
    - [`BattlefieldSetEvent`][osrlib.crawl.events.BattlefieldSetEvent] with `tactical.field.derived` has `width` and
      `height` of `None`.

    The players don't see the sheet of a companion the referee controls, so the copy of the event that reports one
    joining leaves the sheet out too:

    - [`MemberAddedEvent`][osrlib.crawl.events.MemberAddedEvent] with a `shown_class_id` has that class in
      `class_id` and `0` in `level`, and keeps `shown_class_id` as the mark that the level is withheld.
    - [`CombatantMovedEvent`][osrlib.crawl.events.CombatantMovedEvent] with `sheet_hidden` has `0` in `cost` and
      `None` in `movement_left`, which depend on the load the companion carries.
    - [`AttackRolledEvent`][osrlib.core.events.AttackRolledEvent] with `attacker_sheet_hidden` has `None` in
      `modifier`, `total`, and `required`, and with `defender_sheet_hidden` has `None` in `defender_ac` and
      `required`. The roll, the outcome, and the damage after it stay.
    - [`SavingThrowRolledEvent`][osrlib.core.events.SavingThrowRolledEvent] with `target_sheet_hidden` has `None` in
      `modifier` and `required`.
    - [`SpellCastEvent`][osrlib.core.events.SpellCastEvent] with `target_sheet_hidden`, a *remove curse* cast at the
      companion, has False in `manual`, whether or not the spell lifted a curse.
    - [`ProvisionsEvent`][osrlib.crawl.events.ProvisionsEvent] with `source_hidden` has `None` in `from_id`, so the
      players see which member ate and not whose ration it was.

    The copy is the same class as the event, with the same `code` and `visibility`, and it validates against that
    class and against [`AnyEvent`][osrlib.crawl.events.AnyEvent]. Pass it to
    [`format_message`][osrlib.messages.format_message] for a line that leaves the blanked fields out. An event that
    has neither withheld fields nor player effect ids comes back as it is, the same object, since events never change.
    An event of a class with withheld fields comes back as a new object, even when its fields are blank already. A
    player event of a class your own program defined comes back as it is too, because its fields are your program's,
    unless the class subclasses one of the classes above, whose fields the copy changes as it does theirs.

    For an event, the function returns `None` exactly when its `visibility` is
    [`Visibility.REFEREE`][osrlib.core.events.Visibility], so the players get one copy for each player event, in the
    order of the log. It draws nothing, reads no session, and doesn't change the event.

    The visibility is the one the event has, which for an event from
    [`GameSession.execute`][osrlib.crawl.session.GameSession.execute] is the one the session settled. So the function
    returns a [`HitPointsReportedEvent`][osrlib.core.events.HitPointsReportedEvent] about a party member as it is,
    because the session gave it player visibility, and `None` for one about a monster or an NPC adventurer, or for one
    that came straight from a rules function.

    A session restored with [`load_game`][osrlib.persistence.load_game] leaves an entry whose event type this
    version of osrlib has no class for as the plain `dict` it was in the save. For a dict whose `visibility` is
    `"player"`, the function returns a new dict with only its `event_type`, `code`, and `visibility`, because osrlib
    can't tell which of its other fields are safe to show. It returns `None` for any other dict, including one with
    no `visibility`.

    Args:
        event: An event, or an entry of `GameSession.event_log` that is a `dict`.

    Returns:
        The players' copy of the event, or `None` when the players may not see it.

    Raises:
        TypeError: If `event` is neither an [`Event`][osrlib.core.events.Event] nor a mapping.

    Examples:
        ```python
        from osrlib.core.events import HitPointsReportedEvent
        from osrlib.crawl.events import MonsterDefeatedEvent, player_copy
        from osrlib.messages import format_message

        slain = MonsterDefeatedEvent(
            monster_id="monster-0001", template_id="doppelganger", outcome="slain", xp=125, family_id="goblin"
        )
        copy = player_copy(slain)
        print(copy.template_id == "", copy.family_id)
        # True goblin
        print(format_message(copy))
        # monster-0001 (goblin) is slain.

        print(player_copy(HitPointsReportedEvent(target_id="monster-0001", current_hp=2, max_hp=7)))
        # None
        print(player_copy({"event_type": "newer", "code": "future.thing.happened", "visibility": "player", "x": 1}))
        # {'event_type': 'newer', 'code': 'future.thing.happened', 'visibility': 'player'}
        ```
    """
    if isinstance(event, Event):
        if event.visibility is not Visibility.PLAYER:
            return None
        withheld = _withheld_fields(type(event))
        player_ids = _player_effect_ids(event)
        rewrite = next((_PLAYER_REWRITES[base] for base in type(event).__mro__ if base in _PLAYER_REWRITES), None)
        if withheld is None and not player_ids and rewrite is None:
            return event
        data = event.model_dump()
        for path, value in (withheld or {}).items():
            _blank(data, path, value)
        data.update(player_ids)
        if rewrite is not None:
            rewrite(data)
        return type(event).model_validate(data)
    if isinstance(event, Mapping):
        if event.get("visibility") != Visibility.PLAYER.value:
            return None
        return {name: event[name] for name in _RECORD_FIELDS if name in event}
    raise TypeError(f"player_copy takes an event or a mapping, not {type(event).__name__}")

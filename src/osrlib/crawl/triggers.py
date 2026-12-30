"""Authored triggers, which run referee commands when something happens in play.

A trigger pairs an event pattern with referee commands. When an event matches the pattern, and
the trigger's optional conditions hold, the commands run. Referee commands are the commands that
change the game directly, like [`GrantItem`][osrlib.crawl.commands.GrantItem] or
[`SetFlag`][osrlib.crawl.commands.SetFlag].

You write [`TriggerSpec`][osrlib.crawl.triggers.TriggerSpec]s into the `triggers` tuple of an
[`Adventure`][osrlib.crawl.adventure.Adventure]. When one event matches several triggers, they
fire in the order of that tuple. Triggers do nothing until you register an
[`Interpreter`][osrlib.crawl.interpreter.Interpreter] on the session with
[`GameSession.register_listener`][osrlib.crawl.session.GameSession.register_listener]. The
interpreter matches the events of every accepted command against the adventure's triggers, and
executes the commands of each trigger that fires. When a trigger fires, you get these events:

- A [`TriggerFiredEvent`][osrlib.crawl.events.TriggerFiredEvent] with the trigger's `fired` text.
- The events its commands produce.
- A [`NoteRecordedEvent`][osrlib.crawl.events.NoteRecordedEvent] for each command the session
  rejected.
- A [`JournalEntryAddedEvent`][osrlib.crawl.events.JournalEntryAddedEvent] when the trigger has
  `journal` text.

`session.fired_triggers` records which triggers have fired.

A gate ([`GateSpec`][osrlib.crawl.gates.GateSpec]) tests the state of the game when the party
attempts something. A trigger matches the events a command produced, so it fires when
something happens, not while something is true. The lever that opens the portcullis is a
trigger, and the locked door you open with the brass key is a gate.

A trigger has these parts:

- A pattern ([`TriggerPattern`][osrlib.crawl.triggers.TriggerPattern]) is the event to
  react to: the party entering an area, a level, a dungeon, the town, or a hex of the map
  ([`AreaEnteredPattern`][osrlib.crawl.triggers.AreaEnteredPattern],
  [`LevelEnteredPattern`][osrlib.crawl.triggers.LevelEnteredPattern],
  [`DungeonEnteredPattern`][osrlib.crawl.triggers.DungeonEnteredPattern],
  [`TownEnteredPattern`][osrlib.crawl.triggers.TownEnteredPattern],
  [`HexEnteredPattern`][osrlib.crawl.triggers.HexEnteredPattern]), the party working a feature
  ([`FeatureUsedPattern`][osrlib.crawl.triggers.FeatureUsedPattern]), a member acquiring an item
  ([`ItemAcquiredPattern`][osrlib.crawl.triggers.ItemAcquiredPattern]), the party selling a valuable in town
  ([`TreasureSoldPattern`][osrlib.crawl.triggers.TreasureSoldPattern]), a monster defeated
  ([`MonsterDefeatedPattern`][osrlib.crawl.triggers.MonsterDefeatedPattern]), a meeting with
  monsters opening, answering a parley, changing its stance, or ending
  ([`EncounterStartedPattern`][osrlib.crawl.triggers.EncounterStartedPattern],
  [`ParleyAnsweredPattern`][osrlib.crawl.triggers.ParleyAnsweredPattern],
  [`StanceChangedPattern`][osrlib.crawl.triggers.StanceChangedPattern],
  [`EncounterEndedPattern`][osrlib.crawl.triggers.EncounterEndedPattern]), a member joining the party, leaving
  it, or dying ([`MemberJoinedPattern`][osrlib.crawl.triggers.MemberJoinedPattern],
  [`MemberLeftPattern`][osrlib.crawl.triggers.MemberLeftPattern],
  [`MemberDiedPattern`][osrlib.crawl.triggers.MemberDiedPattern]), a flag written
  ([`FlagSetPattern`][osrlib.crawl.triggers.FlagSetPattern]), dawn or dusk
  ([`DawnDuskPattern`][osrlib.crawl.triggers.DawnDuskPattern]), or a number of turns passing
  ([`TimeElapsedPattern`][osrlib.crawl.triggers.TimeElapsedPattern]). The interpreter matches a pattern
  against the event, never against the current state. A command that the interpreter runs for
  a trigger can move the party, but each event still describes the moment it happened.
- Conditions ([`ConditionSpec`][osrlib.crawl.gates.ConditionSpec]) narrow the match. Each one has
  to hold, against the session's state at the moment of the match. A condition with
  `consumes=True` fails validation, because a trigger matches an event that has already
  happened, and there's no attempt to charge a toll for.
- A chance ([`TriggerSpec.chance_in_six`][osrlib.crawl.triggers.TriggerSpec.chance_in_six]), for a trigger that
  fires on only some of its matches, such as "1 in 6 each time the party enters".
- Consequences ([`ConsequenceCommand`][osrlib.crawl.commands.ConsequenceCommand]) are the referee
  commands the interpreter runs when the trigger fires, in the order you write them. In a grant,
  a removal, or an award, write [`PARTY_SELECTOR`][osrlib.crawl.triggers.PARTY_SELECTOR] or
  [`FIRST_LIVING_SELECTOR`][osrlib.crawl.triggers.FIRST_LIVING_SELECTOR] in place of a character
  id. A [`RemoveItem`][osrlib.crawl.commands.RemoveItem] can also take
  [`CARRIER_SELECTOR`][osrlib.crawl.triggers.CARRIER_SELECTOR], which stands for the member
  who carries the item. When the pattern matches something one member did,
  [`ACTOR_SELECTOR`][osrlib.crawl.triggers.ACTOR_SELECTOR] stands for that member. A pattern, a condition, or a removal
  names a gem or piece of jewellery by the id its author gave it, on the placed piece or the grant, where it would name
  an item by its catalog id. A [`JoinParty`][osrlib.crawl.commands.JoinParty] or a
  [`LeaveParty`][osrlib.crawl.commands.LeaveParty] names one of the adventure's
  [`characters`][osrlib.crawl.adventure.Adventure.characters] by its id, and so does a member pattern.
- A narrative block ([`NarrativeBlock`][osrlib.crawl.narrative.NarrativeBlock]) contains the
  trigger's text. `fired` is a line for the referee, and `journal` is a line for the players.
  Write `journal` for the text the players should see.

Use a quest ([`QuestSpec`][osrlib.crawl.quests.QuestSpec]) instead when you need to track
progress toward a goal. A quest's clauses use these same patterns and conditions. For an
adventure document that uses all three, see
[Gates, triggers, and quests](https://mmacy.github.io/osrlib-python/guides/gates-triggers-quests/).
"""

from operator import not_
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StrictInt, model_validator

from osrlib.core.clock import _ADVANCE_TURNS_LIMIT
from osrlib.core.frozen import _Model
from osrlib.crawl.commands import ConsequenceCommand
from osrlib.crawl.gates import ConditionSpec
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.crawl.party import MemberKind, MemberLeaveReason
from osrlib.crawl.region import HexAddress

__all__ = [
    "ACTOR_SELECTOR",
    "CARRIER_SELECTOR",
    "FIRST_LIVING_SELECTOR",
    "PARTY_SELECTOR",
    "RETAINERS_SELECTOR",
    "AreaEnteredPattern",
    "DawnDuskPattern",
    "DungeonEnteredPattern",
    "EncounterEndedPattern",
    "EncounterStartedPattern",
    "FeatureUsedPattern",
    "FlagSetPattern",
    "HexEnteredPattern",
    "ItemAcquiredPattern",
    "LevelEnteredPattern",
    "MemberDiedPattern",
    "MemberJoinedPattern",
    "MemberLeftPattern",
    "MonsterDefeatedPattern",
    "ParleyAnsweredPattern",
    "StanceChangedPattern",
    "TimeElapsedPattern",
    "TownEnteredPattern",
    "TreasureSoldPattern",
    "TriggerPattern",
    "TriggerSpec",
]

PARTY_SELECTOR = "@party"
"""The `character_id` to write in an authored grant, removal, or award that applies to every living member.

Write it as the `character_id` of a
[`GrantItem`][osrlib.crawl.commands.GrantItem],
[`GrantCoins`][osrlib.crawl.commands.GrantCoins],
[`RemoveItem`][osrlib.crawl.commands.RemoveItem],
[`RemoveCoins`][osrlib.crawl.commands.RemoveCoins], or
[`AwardXP`][osrlib.crawl.commands.AwardXP] in a trigger's consequences or a quest's
rewards. An adventure document can't contain real character ids, because a session assigns
them when it starts. [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] rejects
any other `character_id` in those commands. So each of them in a document uses this selector,
[`FIRST_LIVING_SELECTOR`][osrlib.crawl.triggers.FIRST_LIVING_SELECTOR],
[`ACTOR_SELECTOR`][osrlib.crawl.triggers.ACTOR_SELECTOR], or, in a `RemoveItem`,
[`CARRIER_SELECTOR`][osrlib.crawl.triggers.CARRIER_SELECTOR].

Before the [`Interpreter`][osrlib.crawl.interpreter.Interpreter] runs the command, it replaces
the command with one copy for each living member, in marching order, each with that member's
id. The command log records those copies, so a replay doesn't depend on the selector. When no
member is alive, the command expands to nothing, and the interpreter records no note. When the
session refuses a copy, like a removal from a member who doesn't have the item, the interpreter
drops that copy with a note and still runs the others. Use `FIRST_LIVING_SELECTOR` when one
member should receive the whole reward.

A grant or a removal of goods with this selector passes by each companion the referee controls, because the players
don't see that companion's pack and a grant that went there would vanish from their sight. An `AwardXP` counts them,
as it counts every living member.

To reach one companion, write their [`CharacterSpec.id`][osrlib.crawl.adventure.CharacterSpec.id] in place of a
selector, in a `GrantItem`, `GrantCoins`, `GrantValuable`, `RemoveItem`, `RemoveCoins`, `AwardXP`, `DamageMember`, or
`HealMember`. It reaches that companion whoever controls them. When they aren't in the party, because they haven't
joined or have left, the interpreter drops the command and records why in a
[`NoteRecordedEvent`][osrlib.crawl.events.NoteRecordedEvent]. A join that an encounter holds back hasn't happened
yet, so a command that follows it in the same consequences is dropped."""

FIRST_LIVING_SELECTOR = "@first"
"""The `character_id` to write in an authored grant, removal, or award that applies to one member.

Before the [`Interpreter`][osrlib.crawl.interpreter.Interpreter] runs the command, it replaces
the selector with the id of the first living member in marching order. That member receives
the whole grant or award, and the party can share it out with
[`GiveItems`][osrlib.crawl.commands.GiveItems]. A removal takes from that member alone, so the
first living member in marching order pays a toll written with this selector. When no member is
alive, the interpreter drops the command and records why in a
[`NoteRecordedEvent`][osrlib.crawl.events.NoteRecordedEvent]. Use
[`PARTY_SELECTOR`][osrlib.crawl.triggers.PARTY_SELECTOR] when every living member should
receive the reward.

A grant or a removal of goods with this selector passes by each companion the referee controls, as
`PARTY_SELECTOR` does, so it goes to the first living member whose pack the players see. An `AwardXP` goes to the
first living member, whoever they are."""

CARRIER_SELECTOR = "@carrier"
"""The `character_id` to write in an authored [`RemoveItem`][osrlib.crawl.commands.RemoveItem] that takes the item
from whoever carries it.

Use it for a quest item that's used up when the quest completes, or an offering the party
leaves on an altar, when you can't know which member will carry it. The item can be a gem or piece of jewellery
named by its authored id, a [`ValuableSpec.id`][osrlib.crawl.dungeon.ValuableSpec.id] or a
[`GrantValuable.id`][osrlib.crawl.commands.GrantValuable.id], such as an idol the party delivers. Before the
[`Interpreter`][osrlib.crawl.interpreter.Interpreter] runs the command, it replaces the
selector with the id of the first living member in marching order who carries the
command's `quantity` of the item, or who carries the valuable. When no living member does, the interpreter drops the
command and records why in a [`NoteRecordedEvent`][osrlib.crawl.events.NoteRecordedEvent].

The item can also be a magic item's catalog id, such as `"ring_of_protection"`, with a `quantity` of 1. The
interpreter takes one such item from the first living member in marching order who carries one, and writes its
instance id into the command. When that member carries two, the one in their pack goes before the one they have
equipped, and among those in the pack, or among those equipped, the first in the inventory's order goes. A curse
doesn't keep the item, as it keeps none from a `RemoveItem`. A stack of magic ammunition is one item, so the removal
takes the whole stack. A companion named by their [`CharacterSpec.id`][osrlib.crawl.adventure.CharacterSpec.id] loses
the item by the same rules, from their own inventory. With `@party`, `@first`, or a member id, a magic item's catalog
id is refused.

[`validate_adventure`][osrlib.crawl.adventure.validate_adventure] accepts this selector
only on a `RemoveItem`. A grant or an award doesn't depend on what a member carries, and a
[`RemoveCoins`][osrlib.crawl.commands.RemoveCoins] uses
[`FIRST_LIVING_SELECTOR`][osrlib.crawl.triggers.FIRST_LIVING_SELECTOR] or
[`PARTY_SELECTOR`][osrlib.crawl.triggers.PARTY_SELECTOR]."""

ACTOR_SELECTOR = "@actor"
"""The selector to write in a trigger's consequence that applies to the member who did what the trigger matched.

Use it for "whoever touches the idol": a trigger on a
[`FeatureUsedPattern`][osrlib.crawl.triggers.FeatureUsedPattern] whose
[`ApplyHazard`][osrlib.crawl.commands.ApplyHazard] strikes `"@actor"`. Write it as the `character_id` of any command
that takes [`PARTY_SELECTOR`][osrlib.crawl.triggers.PARTY_SELECTOR], or as an entry of the `character_ids` of an
`ApplyHazard` or a [`LiftModifier`][osrlib.crawl.commands.LiftModifier].

The member is the one the matched event names:

- For a `FeatureUsedPattern`, the member who worked the feature, which
  [`UseFeature.character_id`][osrlib.crawl.commands.UseFeature.character_id] can name.
- For an [`ItemAcquiredPattern`][osrlib.crawl.triggers.ItemAcquiredPattern], the member who got the item.
- For a [`ParleyAnsweredPattern`][osrlib.crawl.triggers.ParleyAnsweredPattern], the member who spoke.
- For a [`MemberJoinedPattern`][osrlib.crawl.triggers.MemberJoinedPattern], the member who joined.

[`validate_adventure`][osrlib.crawl.adventure.validate_adventure] refuses it in a trigger with any other pattern,
because no member there did anything, and in a quest's rewards, because a referee can complete a quest with no event at
all. A [`MemberDiedPattern`][osrlib.crawl.triggers.MemberDiedPattern] and a
[`MemberLeftPattern`][osrlib.crawl.triggers.MemberLeftPattern] are among the others, because their member is dead or
gone.

The member can be dead by the time the consequence runs, because the trap on the feature killed them. The interpreter
then drops a hazard, damage, or healing for them with a note. A grant goes to the first living member whose pack the
players see instead, as it does when the member is a companion the referee controls. An
[`AwardXP`][osrlib.crawl.commands.AwardXP] still pays the dead member, and a `LiftModifier` still frees them."""

RETAINERS_SELECTOR = "@retainers"
"""The `member_id` to write in an authored [`CheckLoyalty`][osrlib.crawl.commands.CheckLoyalty], which has every
retainer in the party check loyalty.

Use it for a danger the adventure knows about and the session doesn't: the party enters the dragon's lair, the
bridge starts to give way, or the idol speaks. An adventure document can't contain real member ids, and it can't
know which members a party will have hired, so [`validate_adventure`][osrlib.crawl.adventure.validate_adventure]
rejects any other `member_id` in an authored `CheckLoyalty`.

Before the [`Interpreter`][osrlib.crawl.interpreter.Interpreter] runs the command, it replaces the command with one
copy for each retainer who is alive and isn't deserting already, in marching order, each with that retainer's id.
The command log records those copies, so a replay doesn't depend on the selector. A party with no such retainer
checks nothing: the command expands to nothing, the interpreter records no note, and no die is rolled. Each copy
rolls its own check, with the command's `modifier`, and a retainer who fails deserts."""


class AreaEnteredPattern(_Model):
    """A pattern that matches the party entering a keyed area.

    It matches a [`LocationEnteredEvent`][osrlib.crawl.events.LocationEnteredEvent] for
    an area. An area id is unique only within its level, so the pattern includes the dungeon,
    the level, and the area. Use
    [`LevelEnteredPattern`][osrlib.crawl.triggers.LevelEnteredPattern] to react to the party
    arriving anywhere on a level.

    Examples:
        ```python
        from osrlib.crawl.triggers import AreaEnteredPattern

        shrine = AreaEnteredPattern(dungeon_id="barrow", level_number=2, area_id="shrine")
        print(shrine.model_dump(mode="json"))  # the form the pattern takes in an adventure document
        # {'pattern_type': 'area_entered', 'dungeon_id': 'barrow', 'level_number': 2, 'area_id': 'shrine'}
        ```
    """

    model_config = ConfigDict(frozen=True)

    pattern_type: Literal["area_entered"] = "area_entered"
    """The discriminator value, `area_entered`. It appears in the document, and you
    never set it yourself."""
    dungeon_id: str = Field(min_length=1)
    """The id of the dungeon the area belongs to."""
    level_number: int = Field(ge=1)
    """The 1-based number of the level the area belongs to."""
    area_id: str = Field(min_length=1)
    """The id of the area, from its [`AreaSpec`][osrlib.crawl.dungeon.AreaSpec] on that
    level."""


class LevelEnteredPattern(_Model):
    """A pattern that matches the party arriving on a dungeon level.

    It matches however the party got there, by a stair from another level, by entering
    the dungeon from town, or by a referee's placement from another level or from outside the
    dungeon. A placement on the level the party is already on doesn't match. When one move
    enters both a dungeon and a level, the engine
    reports only the dungeon entry, and this pattern matches that report too.

    Examples:
        ```python
        from osrlib.crawl.triggers import LevelEnteredPattern

        deeper = LevelEnteredPattern(dungeon_id="barrow", level_number=2)
        print(deeper.model_dump(mode="json"))
        # {'pattern_type': 'level_entered', 'dungeon_id': 'barrow', 'level_number': 2}
        ```
    """

    model_config = ConfigDict(frozen=True)

    pattern_type: Literal["level_entered"] = "level_entered"
    """The discriminator value, `level_entered`. It appears in the document, and you
    never set it yourself."""
    dungeon_id: str = Field(min_length=1)
    """The id of the dungeon the level belongs to."""
    level_number: int = Field(ge=1)
    """The 1-based level number."""


class DungeonEnteredPattern(_Model):
    """A pattern that matches the party crossing into a dungeon, from town or another dungeon.

    It matches a [`LocationEnteredEvent`][osrlib.crawl.events.LocationEnteredEvent] for a
    dungeon. Use it to react to the party entering the dungeon, and
    [`LevelEnteredPattern`][osrlib.crawl.triggers.LevelEnteredPattern] to react to the party
    reaching a particular level.

    Examples:
        ```python
        from osrlib.crawl.triggers import DungeonEnteredPattern

        arrival = DungeonEnteredPattern(dungeon_id="barrow")
        print(arrival.model_dump(mode="json"))
        # {'pattern_type': 'dungeon_entered', 'dungeon_id': 'barrow'}
        ```
    """

    model_config = ConfigDict(frozen=True)

    pattern_type: Literal["dungeon_entered"] = "dungeon_entered"
    """The discriminator value, `dungeon_entered`. It appears in the document, and you
    never set it yourself."""
    dungeon_id: str = Field(min_length=1)
    """The id of the dungeon the party crossed into."""


class TownEnteredPattern(_Model):
    """Match arrival in the home town or a specific town on the map.

    Match entry on foot or by referee placement, including a move from another town. Omit `town_id` for the
    home town or use `TownEnteredPattern(town_id="bell")` for Bell. Placing the party in its current town
    doesn't match. Pair it with a
    [`HasItemCondition`][osrlib.crawl.gates.HasItemCondition] for an errand that is done only
    when the party comes home carrying an item.

    Examples:
        ```python
        from osrlib.crawl.triggers import TownEnteredPattern

        home = TownEnteredPattern()
        print(home.model_dump(mode="json"))
        # {'pattern_type': 'town_entered'}
        ```
    """

    model_config = ConfigDict(frozen=True)

    pattern_type: Literal["town_entered"] = "town_entered"
    """The discriminator value, `town_entered`. It appears in the document, and you
    never set it yourself."""
    town_id: str | None = Field(default=None, min_length=1, exclude_if=not_)
    """The [`SettingTown.id`][osrlib.crawl.adventure.SettingTown.id] of a town on the setting's map, or `None`, the
    default, for the adventure's home town. A document omits it when it's `None`."""


class HexEnteredPattern(_Model):
    """Match the party's arrival on a particular hex for a trigger or quest.

    A march to the hex, a referee moving the party to a different wilderness hex, or emerging from a dungeon
    there produces a [`HexReachedEvent`][osrlib.crawl.events.HexReachedEvent]. Leaving town on the same hex
    doesn't count.

    The pattern matches the true address. A lost party gets its bearings on arrival even if the trigger
    already fired or a condition fails. Validation requires a map and a hex on dry land.

    Examples:
        ```python
        from osrlib.crawl.triggers import HexEnteredPattern

        arrival = HexEnteredPattern(at="0204")
        print(arrival.model_dump(mode="json"))
        # {'pattern_type': 'hex_entered', 'at': '0204'}
        ```
    """

    model_config = ConfigDict(frozen=True)

    pattern_type: Literal["hex_entered"] = "hex_entered"
    """The discriminator value, `hex_entered`. It appears in the document, and you
    never set it yourself."""
    at: HexAddress
    """The [`HexAddress`][osrlib.crawl.region.HexAddress] on the setting's map, on dry land. An adventure without a map
    can't use the pattern."""


class FeatureUsedPattern(_Model):
    """A pattern that matches the party working a feature: pulling the lever, ringing the bell, turning the wheel.

    It matches a [`FeatureUsedEvent`][osrlib.crawl.events.FeatureUsedEvent], which
    [`UseFeature`][osrlib.crawl.commands.UseFeature] emits when the session accepts the act. A feature id is unique
    only within its level, so the pattern includes the dungeon, the level, and the feature. For a feature of the town,
    one of [`TownSpec.features`][osrlib.crawl.adventure.TownSpec.features], leave out the dungeon and the level.
    Set `town_id` for a town other than home. The feature must be a `custom` feature
    with a [`use`][osrlib.crawl.dungeon.FeatureSpec.use] or
    [`uses`][osrlib.crawl.dungeon.FeatureSpec.uses], and
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports a pattern that names a feature without
    one. When the feature has several uses, set `use_id` to match only one of them.

    This is how an adventure gives an act its effect. The use itself only reports that the party did it, so the
    trigger's consequences are what the lever does, such as a
    [`SetDoorState`][osrlib.crawl.commands.SetDoorState] that raises a portcullis. A refused `UseFeature` emits no
    event, so a gate the party doesn't meet, or a price it can't pay, never fires the trigger. The party can use a
    feature any number of times, and a trigger that isn't `repeatable` fires on the first.

    The interpreter reads a command's events after the command is done, so the trigger fires after the turns the
    use takes have passed. When a wandering check in those turns opens an encounter, the trigger fires with the
    encounter open, and a consequence that the session refuses in the `encounter` mode is dropped with a note.

    Raises:
        ValueError: If only one of `dungeon_id` and `level_number` is set, or if `town_id` is set with them.

    Examples:
        ```python
        from osrlib.crawl.triggers import FeatureUsedPattern

        pulled = FeatureUsedPattern(dungeon_id="barrow", level_number=2, feature_id="rusted_lever")
        print(pulled.model_dump(mode="json", exclude_none=True))
        # {'pattern_type': 'feature_used', 'dungeon_id': 'barrow', 'level_number': 2, 'feature_id': 'rusted_lever'}

        asked = FeatureUsedPattern(feature_id="patron", use_id="ask_reward")  # a person in town
        print(asked.dungeon_id)
        # None
        ```
    """

    model_config = ConfigDict(frozen=True)

    pattern_type: Literal["feature_used"] = "feature_used"
    """The discriminator value, `feature_used`. It appears in the document, and you
    never set it yourself."""
    dungeon_id: str | None = Field(default=None, min_length=1)
    """The id of the dungeon the feature is in, or `None`, the default, for a feature of the town."""
    level_number: int | None = Field(default=None, ge=1)
    """The 1-based number of the level the feature is on, or `None`, the default, for a feature of the town. Set it
    with `dungeon_id`, or leave out both."""
    feature_id: str = Field(min_length=1)
    """The id of the feature, from its [`FeatureSpec`][osrlib.crawl.dungeon.FeatureSpec] on that level, on one of
    its areas, or in the town."""
    use_id: str | None = Field(default=None, min_length=1)
    """The [`id`][osrlib.crawl.dungeon.FeatureUseSpec.id] of the use to match, or `None`, the default, to match every
    use of the feature. `validate_adventure` reports an id that no use of the feature has."""
    town_id: str | None = Field(default=None, min_length=1, exclude_if=not_)
    """For a feature of a town on a setting's map, the town's [`SettingTown.id`][osrlib.crawl.adventure.SettingTown.id].
    `None`, the default, is the adventure's home town. A document omits it when it's `None`."""

    @model_validator(mode="after")
    def _names_a_whole_place(self) -> FeatureUsedPattern:
        if (self.dungeon_id is None) != (self.level_number is None):
            raise ValueError("a feature_used pattern sets both dungeon_id and level_number, or neither for the town")
        if self.town_id is not None and self.dungeon_id is not None:
            raise ValueError("a feature_used pattern sets town_id only for a feature of a town")
        return self


class ItemAcquiredPattern(_Model):
    """A pattern that matches a party member acquiring an item with `item_id`.

    It matches an [`ItemAcquiredEvent`][osrlib.crawl.events.ItemAcquiredEvent], so it
    matches an item the party takes as treasure, buys in town, or gets from a referee's
    [`GrantItem`][osrlib.crawl.commands.GrantItem]. An item one member hands to another
    doesn't match, because [`GiveItems`][osrlib.crawl.commands.GiveItems] reports an
    [`ItemsGivenEvent`][osrlib.crawl.events.ItemsGivenEvent] instead. It accepts the same ids as a
    [`HasItemCondition`][osrlib.crawl.gates.HasItemCondition]: ids from the equipment
    catalog, which is the built-in items plus the adventure's bundled items, from the
    magic-item catalog, and the authored id of a gem or piece of jewellery: a cache valuable's
    [`ValuableSpec.id`][osrlib.crawl.dungeon.ValuableSpec.id] or a
    [`GrantValuable.id`][osrlib.crawl.commands.GrantValuable.id].

    The event contains a mundane item's catalog id, or a magic item's or a valuable's instance id, which the
    session assigns. To match a magic item, the interpreter looks up that instance
    in the acquiring member's inventory and compares its catalog id. To match a valuable, it reads the event's
    [`valuable_authored_ids`][osrlib.crawl.events.ItemAcquiredEvent.valuable_authored_ids], so the pattern matches
    when the party takes the piece from its cache or is granted it, and again when a member picks it up from a pile,
    even when an earlier trigger on the same event has already taken the piece away. An authored valuable id matches
    only the valuable, never an item with the same catalog id.

    Examples:
        ```python
        from osrlib.crawl.triggers import ItemAcquiredPattern

        taken = ItemAcquiredPattern(item_id="brass_key")
        print(taken.model_dump(mode="json"))
        # {'pattern_type': 'item_acquired', 'item_id': 'brass_key'}
        ```
    """

    model_config = ConfigDict(frozen=True)

    pattern_type: Literal["item_acquired"] = "item_acquired"
    """The discriminator value, `item_acquired`. It appears in the document, and you
    never set it yourself."""
    item_id: str = Field(min_length=1)
    """The catalog id of the item to watch for, from the equipment catalog or the
    magic-item catalog, or the authored id of a valuable, from its
    [`ValuableSpec.id`][osrlib.crawl.dungeon.ValuableSpec.id] or
    [`GrantValuable.id`][osrlib.crawl.commands.GrantValuable.id]. For a magic item, write its catalog id, not an
    instance id."""


class TreasureSoldPattern(_Model):
    """A pattern that matches the party selling the valuable with the id `item_id` in town.

    It matches a [`TreasureSoldEvent`][osrlib.crawl.events.TreasureSoldEvent], which
    [`SellTreasure`][osrlib.crawl.commands.SellTreasure] emits. Use it for a buyer who wants the piece, for the quest
    that ends or fails when the party takes the money instead, or for the news that gets around afterward.

    The session refuses to sell a valuable the adventure still depends on. This pattern lifts that refusal for the
    valuable it names, for as long as something can hear the sale: a trigger that is `repeatable` or hasn't fired, the
    activation of an inactive quest, or, in an active quest, the failure clause, an objective that isn't complete, or
    the reveal of a hidden one.

    The conditions beside the pattern also have to hold once the sale is done, and the session works that out before it
    sells anything. So a trigger that waits for a flag keeps the piece from being sold until the flag is set, as when a
    buyer has to ask for it first.

    A [`HasItemCondition`][osrlib.crawl.gates.HasItemCondition] for the piece itself doesn't hold after the sale, so
    negate it or leave it out. One for something else, such as a letter of introduction, needs the party to carry it. A
    [`PartyCoinCondition`][osrlib.crawl.gates.PartyCoinCondition] counts the price, unless a companion the referee
    controls sells the piece. When one `SellTreasure` names several pieces, the conditions have to hold once all of them
    are sold.

    The roll of a trigger's [`chance_in_six`][osrlib.crawl.triggers.TriggerSpec.chance_in_six] comes after the sale, so
    a trigger that rolls can miss a sale that went through.

    `validate_adventure` reports this pattern in an adventure whose town lists its
    [`offered_services`][osrlib.crawl.adventure.TownSpec.offered_services] without a `"treasure_buyer"`.

    Examples:
        ```python
        from osrlib.crawl.quests import TriggerClause
        from osrlib.crawl.triggers import TreasureSoldPattern

        # A quest's failure clause: the party sold the idol it was hired to return.
        betrayed = TriggerClause(pattern=TreasureSoldPattern(item_id="jade_idol"))
        print(betrayed.pattern.model_dump(mode="json"))
        # {'pattern_type': 'treasure_sold', 'item_id': 'jade_idol'}
        ```
    """

    model_config = ConfigDict(frozen=True)

    pattern_type: Literal["treasure_sold"] = "treasure_sold"
    """The discriminator value, `treasure_sold`. It appears in the document, and you
    never set it yourself."""
    item_id: str = Field(min_length=1)
    """The authored id of a gem or piece of jewellery: the [`id`][osrlib.crawl.dungeon.ValuableSpec.id] of one the
    adventure places in a cache, or the [`id`][osrlib.crawl.commands.GrantValuable.id] of one a `GrantValuable` gives.
    A town buys nothing else, so [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports any other
    id, that of an item in a catalog included."""


class MonsterDefeatedPattern(_Model):
    """A pattern that matches a monster of `template_id` being slain or routed.

    Slain and routed both count as defeated, and with `outcome=None`, the default, the pattern
    matches either one. A monster that fled the battle, and an undead monster a cleric turned,
    counts as routed. Set `outcome="slain"` for a reward that the party earns only by killing the
    monster. The engine
    reports each defeat with a
    [`MonsterDefeatedEvent`][osrlib.crawl.events.MonsterDefeatedEvent] when the encounter
    closes, not when the monster falls. A trigger on a boss therefore fires after the
    fighting stops, never in the middle of a round. No pattern matches the moment of a
    kill.

    Examples:
        ```python
        from osrlib.crawl.triggers import MonsterDefeatedPattern

        beaten = MonsterDefeatedPattern(template_id="ogre")
        print(beaten.model_dump(mode="json"))
        # {'pattern_type': 'monster_defeated', 'template_id': 'ogre', 'outcome': None}
        ```
    """

    model_config = ConfigDict(frozen=True)

    pattern_type: Literal["monster_defeated"] = "monster_defeated"
    """The discriminator value, `monster_defeated`. It appears in the document, and you
    never set it yourself."""
    template_id: str = Field(min_length=1)
    """The id of the monster to watch for, from the monster catalog, which is the built-in
    monsters plus the adventure's bundled monsters. It's the catalog id, not an instance id,
    so every monster of that kind matches.

    It can also be `npc:<class_id>`, such as `"npc:fighter"`, for an NPC adventurer of a class in
    [`load_classes`][osrlib.data.load_classes]`()`, which is the `template_id` the session records when the party
    defeats one."""
    outcome: Literal["slain", "routed"] | None = None
    """The defeat to match, as the `outcome` of the
    [`MonsterDefeatedEvent`][osrlib.crawl.events.MonsterDefeatedEvent]: `"slain"`, `"routed"`, or
    `None` for either."""


class EncounterStartedPattern(_Model):
    """A pattern that matches an encounter opening, optionally one that holds a creature of `template_id`.

    It matches an [`EncounterStartedEvent`][osrlib.crawl.events.EncounterStartedEvent], however the encounter
    opened: the party walking into a keyed area, a wandering-monster check, or a
    [`SpawnMonsters`][osrlib.crawl.commands.SpawnMonsters] or
    [`SpawnNpcParty`][osrlib.crawl.commands.SpawnNpcParty]. A group that joins an open encounter doesn't open
    one, so it doesn't match. Use it for the line the players read when they first meet a creature: a trigger
    that fires once gives that line on the first meeting only. An
    [`AreaEnteredPattern`][osrlib.crawl.triggers.AreaEnteredPattern] can't do this for a wandering or spawned
    group, because such a group belongs to no area.

    The interpreter reads a command's events after the command is done. By then the opening's whole result has
    happened, such as an attacking stance's battle and its first round, so the trigger's consequences run after
    them, and its conditions are checked against the state the command left.

    Examples:
        ```python
        from osrlib.crawl.triggers import EncounterStartedPattern

        meeting = EncounterStartedPattern(template_id="ogre")
        print(meeting.model_dump(mode="json"))
        # {'pattern_type': 'encounter_started', 'template_id': 'ogre'}
        ```
    """

    model_config = ConfigDict(frozen=True)

    pattern_type: Literal["encounter_started"] = "encounter_started"
    """The discriminator value, `encounter_started`. It appears in the document, and you
    never set it yourself."""
    template_id: str | None = Field(default=None, min_length=1)
    """The creature to watch for, or `None`, the default, for any encounter. The pattern matches when the
    encounter holds at least one creature of this template. Write a monster's id from the monster catalog, which is
    the built-in monsters plus the adventure's bundled monsters, or `npc:<class_id>`, like `"npc:fighter"`, for an
    NPC adventurer of that class, as
    [`MonsterDefeatedEvent.template_id`][osrlib.crawl.events.MonsterDefeatedEvent.template_id] records one. A
    creature disguised with [`appears_as`][osrlib.core.monsters.MonsterTemplate.appears_as] matches by its own
    template, not the one the players see.
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports an id that resolves to neither."""


class ParleyAnsweredPattern(_Model):
    """A pattern that matches the monsters answering a parley, optionally with `stance`.

    It matches a [`ParleyAnsweredEvent`][osrlib.crawl.events.ParleyAnsweredEvent], which
    [`Parley`][osrlib.crawl.commands.Parley] emits for every parley. It's the pattern for
    "the party talked to the creatures and they're friendly": set `stance="friendly"`. A
    [`StanceChangedPattern`][osrlib.crawl.triggers.StanceChangedPattern] can't say that, because a parley that leaves
    the stance as it was emits no
    [`StanceChangedEvent`][osrlib.crawl.events.StanceChangedEvent], so a group that met the party friendly and
    stays friendly would never match it. A parley in an encounter whose stance is fixed matches too, with the stance
    the monsters keep.

    A parley moves the stance at most one step, so an uncertain group answers `"indifferent"` before it can answer
    `"friendly"`. A trigger with `stance="friendly"` can therefore need more than one parley. A parley never turns
    monsters hostile, so `stance="hostile"` matches only a group that was hostile already and that the party didn't
    talk round. `stance="attacks"` matches nothing, because monsters that attack open a battle before the party can
    parley.

    The interpreter reads a command's events after the command is done, so the trigger fires after the parley's
    encounter round has ended, and after any battle that the round opened. A parley opens a battle only with a group
    that was hostile already, that it didn't talk round, and whose deadline the round reaches. When a battle has
    opened, a consequence that ends the encounter, an [`EndEncounter`][osrlib.crawl.commands.EndEncounter], ends that
    battle with the outcome the trigger gives. So to end a talk peacefully, match `stance="friendly"` or
    `stance="indifferent"`, and know that a trigger that ends the encounter on a `"hostile"` answer calls off a fight
    that may have begun.

    An `EndEncounter` runs only when the encounter is still open when the trigger fires. When the round has already
    closed it, or the session refuses the command for any other reason, the interpreter drops it and records a note,
    and runs the trigger's other consequences.

    Examples:
        ```python
        from osrlib.crawl.commands import EndEncounter, GrantItem, SetFlag
        from osrlib.crawl.narrative import NarrativeBlock
        from osrlib.crawl.triggers import ParleyAnsweredPattern, TriggerSpec

        befriended = TriggerSpec(
            id="hermit-befriended",
            when=ParleyAnsweredPattern(template_id="hermit", stance="friendly"),
            consequences=(
                GrantItem(character_id="@first", item_id="brass_key"),
                SetFlag(key="hermit.befriended", value=True),
                EndEncounter(outcome="parley", resolve_area=True),
            ),
            narrative=NarrativeBlock(journal="The hermit presses a brass key into your hand."),
        )
        print(befriended.when.model_dump(mode="json"))
        # {'pattern_type': 'parley_answered', 'template_id': 'hermit', 'stance': 'friendly'}
        ```
    """

    model_config = ConfigDict(frozen=True)

    pattern_type: Literal["parley_answered"] = "parley_answered"
    """The discriminator value, `parley_answered`. It appears in the document, and you
    never set it yourself."""
    template_id: str | None = Field(default=None, min_length=1)
    """The creature to watch for, or `None`, the default, for any encounter. It matches as
    [`EncounterStartedPattern.template_id`][osrlib.crawl.triggers.EncounterStartedPattern.template_id] does: the
    encounter holds a creature of this template, written as a monster catalog id or as `npc:<class_id>`."""
    stance: Literal["attacks", "hostile", "uncertain", "indifferent", "friendly"] | None = None
    """The answer to match, as a [`ReactionResult`][osrlib.core.tables.ReactionResult] value, or `None`, the
    default, for any answer. It matches the stance after the parley, whether or not the parley changed it."""


class StanceChangedPattern(_Model):
    """A pattern that matches the monsters' stance changing, optionally to `stance` and for a `cause`.

    It matches a [`StanceChangedEvent`][osrlib.crawl.events.StanceChangedEvent]. The session emits one when an
    encounter opens, with the first stance, so with `cause=None` the pattern also matches the stance an encounter
    opens with. Set `cause` to narrow it: `"opened"` for the opening stance, `"parley"` for a
    [`Parley`][osrlib.crawl.commands.Parley] that changed it, `"reroll"` for an uncertain stance rolled again at the
    end of an encounter round, `"turn_failed"` for undead that a
    [`TurnUndead`][osrlib.crawl.commands.TurnUndead] didn't turn, which attack, and `"attacked"` for monsters that the
    party attacked outside a battle with an item, such as a wand, which turn hostile.

    A parley never takes a stance below `"uncertain"`, so `cause="parley"` with `stance="hostile"` or
    `stance="attacks"` matches nothing.

    The event comes only when the stance changes. To react to the party talking the creatures round, whether or
    not their stance moved, use a [`ParleyAnsweredPattern`][osrlib.crawl.triggers.ParleyAnsweredPattern].

    The interpreter reads a command's events after the command is done, so the trigger fires after that command's
    encounter round has ended, and after any battle the command opened. An `"attacks"` stance opens a battle at
    once. A `"hostile"` stance that an attack set opens one at the end of the same round, because that round reaches
    the hostile monsters' deadline. Unless their stance is fixed, `"uncertain"` monsters roll again at the end of a
    round in which they answered no parley. A roll of `"attacks"` opens a battle. Neither happens while the monsters are
    still surprised. When a battle has opened, a
    consequence that ends the encounter, an [`EndEncounter`][osrlib.crawl.commands.EndEncounter], ends that battle
    with the outcome the trigger gives, so a trigger that ends the encounter on `stance="hostile"` or
    `stance="uncertain"` calls off a fight that may have begun. To end a talk peacefully, match `"friendly"` or
    `"indifferent"`, the stances that open no battle.

    An `EndEncounter` runs only when the encounter is still open when the trigger fires. When the round has already
    closed it, or the session refuses the command for any other reason, the interpreter drops it and records a note,
    and runs the trigger's other consequences.

    Examples:
        ```python
        from osrlib.crawl.triggers import StanceChangedPattern

        turned_hostile = StanceChangedPattern(template_id="bandit", stance="hostile", cause="attacked")
        print(turned_hostile.model_dump(mode="json"))
        # {'pattern_type': 'stance_changed', 'template_id': 'bandit', 'stance': 'hostile', 'cause': 'attacked'}
        ```
    """

    model_config = ConfigDict(frozen=True)

    pattern_type: Literal["stance_changed"] = "stance_changed"
    """The discriminator value, `stance_changed`. It appears in the document, and you
    never set it yourself."""
    template_id: str | None = Field(default=None, min_length=1)
    """The creature to watch for, or `None`, the default, for any encounter. It matches as
    [`EncounterStartedPattern.template_id`][osrlib.crawl.triggers.EncounterStartedPattern.template_id] does: the
    encounter holds a creature of this template, written as a monster catalog id or as `npc:<class_id>`."""
    stance: Literal["attacks", "hostile", "uncertain", "indifferent", "friendly"] | None = None
    """The new stance to match, as a [`ReactionResult`][osrlib.core.tables.ReactionResult] value, or `None`, the
    default, for any stance."""
    cause: Literal["opened", "parley", "reroll", "turn_failed", "attacked"] | None = None
    """What set the stance, as [`StanceChangedEvent.cause`][osrlib.crawl.events.StanceChangedEvent.cause] gives it,
    or `None`, the default, for any cause, the opening stance included."""


class EncounterEndedPattern(_Model):
    """A pattern that matches an encounter ending, optionally with `outcome`.

    It matches an [`EncounterEndedEvent`][osrlib.crawl.events.EncounterEndedEvent], however the encounter ended.
    Use it for a meeting that ended without a fight, such as a journal line when the party backs away from a group
    it didn't defeat, with `outcome="evaded"`. To react to each monster slain or routed, use a
    [`MonsterDefeatedPattern`][osrlib.crawl.triggers.MonsterDefeatedPattern].

    The interpreter reads a command's events after the command is done, so the trigger fires after everything the
    command did after the encounter closed: the clock advancing to the next turn and, for a party that got away
    through a door or out of a keyed area, its move, which can open the next area's encounter. The event names
    the creatures of the encounter that ended, so a `template_id` matches against them, never against an encounter
    open when the trigger fires.

    Examples:
        ```python
        from osrlib.crawl.triggers import EncounterEndedPattern

        backed_away = EncounterEndedPattern(template_id="troll", outcome="evaded")
        print(backed_away.model_dump(mode="json"))
        # {'pattern_type': 'encounter_ended', 'template_id': 'troll', 'outcome': 'evaded'}
        ```
    """

    model_config = ConfigDict(frozen=True)

    pattern_type: Literal["encounter_ended"] = "encounter_ended"
    """The discriminator value, `encounter_ended`. It appears in the document, and you
    never set it yourself."""
    template_id: str | None = Field(default=None, min_length=1)
    """The creature to watch for, or `None`, the default, for any encounter. It matches as
    [`EncounterStartedPattern.template_id`][osrlib.crawl.triggers.EncounterStartedPattern.template_id] does: the
    encounter held a creature of this template when it closed, slain and fled ones included, written as a monster
    catalog id or as `npc:<class_id>`."""
    outcome: Literal["victory", "evaded", "escaped", "turned", "parley", "departed"] | None = None
    """How the encounter ended, as the [`EncounterEndedEvent.outcome`][osrlib.crawl.events.EncounterEndedEvent.outcome]
    values, or `None`, the default, for any ending."""


class MemberJoinedPattern(_Model):
    """A pattern that matches a member joining the party, optionally one character or one kind of member.

    It matches a [`MemberAddedEvent`][osrlib.crawl.events.MemberAddedEvent]: a companion a
    [`JoinParty`][osrlib.crawl.commands.JoinParty] added, a member a referee's
    [`AddMember`][osrlib.crawl.commands.AddMember] added, a retainer the players hired, or a new player character the
    players enrolled with [`EnrolRecruit`][osrlib.crawl.commands.EnrolRecruit]. Set `kind` or `character_ref` when only
    one sort of newcomer should match. Use it to start what depends on someone being with the party, such as a quest
    objective that completes when the prisoner is freed, or a journal line when the guide agrees to come.

    Returns with [`Rejoin`][osrlib.crawl.commands.Rejoin] or [`CarryOn`][osrlib.crawl.commands.CarryOn]
    never match, so a character can't earn a joining reward twice.

    With `character_ref`, it matches only the joining of that one of the adventure's
    [`characters`][osrlib.crawl.adventure.Adventure.characters]. The session records which member each character
    became when they joined, and the pattern compares the event's member with that record, so it never matches a
    member who came another way.

    Examples:
        ```python
        from osrlib.crawl.triggers import MemberJoinedPattern

        freed = MemberJoinedPattern(character_ref="the-prisoner")
        print(freed.model_dump(mode="json"))
        # {'pattern_type': 'member_joined', 'character_ref': 'the-prisoner', 'kind': None}
        ```
    """

    model_config = ConfigDict(frozen=True)

    pattern_type: Literal["member_joined"] = "member_joined"
    """The discriminator value, `member_joined`. It appears in the document, and you
    never set it yourself."""
    character_ref: str | None = Field(default=None, min_length=1)
    """The [`id`][osrlib.crawl.adventure.CharacterSpec.id] of one of the adventure's characters, to match that
    character alone, or `None`, the default, for any member.
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports an id that names no character."""
    kind: MemberKind | None = None
    """The kind of member to match, as the [`MemberAddedEvent.kind`][osrlib.crawl.events.MemberAddedEvent.kind]
    values, or `None`, the default, for any kind. A character who joins with `JoinParty` is a `companion`."""


class MemberLeftPattern(_Model):
    """A pattern that matches a member leaving the party, optionally one character or one way of leaving.

    It matches a [`MemberRemovedEvent`][osrlib.crawl.events.MemberRemovedEvent], whatever took the member out: a
    [`LeaveParty`][osrlib.crawl.commands.LeaveParty], a referee's
    [`RemoveMember`][osrlib.crawl.commands.RemoveMember], the players'
    [`LeaveBehind`][osrlib.crawl.commands.LeaveBehind], or a rule of the session's. Use it for what follows a
    parting, such as the reward a guide's employer pays once the guide is home. A member who dies stays in the
    party as a body until the players leave them behind, and the death itself doesn't match. For a death, use a
    [`MemberDiedPattern`][osrlib.crawl.triggers.MemberDiedPattern].

    Every departure that meets the filters matches. If a character returns with
    [`Rejoin`][osrlib.crawl.commands.Rejoin] and leaves again, a repeatable trigger can fire again for
    that character. [`CarryOn`][osrlib.crawl.commands.CarryOn] reports `left_behind` for each member
    of the fallen party.

    With `character_ref`, it matches only the leaving of the member that one of the adventure's
    [`characters`][osrlib.crawl.adventure.Adventure.characters] became when they joined. The session keeps that
    record after the member has gone, so the pattern matches however they left.

    Examples:
        ```python
        from osrlib.crawl.triggers import MemberLeftPattern

        parted = MemberLeftPattern(character_ref="marsh-guide", reason="left")
        print(parted.model_dump(mode="json"))
        # {'pattern_type': 'member_left', 'character_ref': 'marsh-guide', 'reason': 'left'}
        ```
    """

    model_config = ConfigDict(frozen=True)

    pattern_type: Literal["member_left"] = "member_left"
    """The discriminator value, `member_left`. It appears in the document, and you
    never set it yourself."""
    character_ref: str | None = Field(default=None, min_length=1)
    """The [`id`][osrlib.crawl.adventure.CharacterSpec.id] of one of the adventure's characters, to match that
    character alone, or `None`, the default, for any member.
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports an id that names no character."""
    reason: MemberLeaveReason | None = None
    """How the member left, as the [`MemberRemovedEvent.reason`][osrlib.crawl.events.MemberRemovedEvent.reason]
    values, or `None`, the default, for any way. A companion a `LeaveParty` takes out has `left`, a member a
    referee's `RemoveMember` takes out has `removed`, and a member a `LeaveBehind` takes out has `left_behind`, or
    `retired` for a player character who was standing."""


class MemberDiedPattern(_Model):
    """A pattern that matches a party member dying, optionally one character.

    It matches the [`DeathEvent`][osrlib.core.events.DeathEvent] of a party member, whatever killed them: a blow,
    a trap, poison, or a referee's [`DamageMember`][osrlib.crawl.commands.DamageMember]. A monster's death and an
    NPC adventurer's never match. Use it as an escort quest's
    [`failure`][osrlib.crawl.quests.QuestSpec.failure] clause, so the quest fails when the person escorted dies, or
    to bring the news of a guide's death to the town.

    With `character_ref`, it matches only the death of the member that one of the adventure's
    [`characters`][osrlib.crawl.adventure.Adventure.characters] became when they joined. A character who never
    joined is no member, so the pattern can't match them: a prisoner keyed as a monster dies as a monster, which
    a [`MonsterDefeatedPattern`][osrlib.crawl.triggers.MonsterDefeatedPattern] matches. A member turned to stone
    isn't dead and doesn't match. A member who is raised and dies again matches again, so the trigger needs
    `repeatable` to fire a second time.

    Examples:
        ```python
        from osrlib.crawl.triggers import MemberDiedPattern

        lost = MemberDiedPattern(character_ref="the-envoy")
        print(lost.model_dump(mode="json"))
        # {'pattern_type': 'member_died', 'character_ref': 'the-envoy'}
        ```
    """

    model_config = ConfigDict(frozen=True)

    pattern_type: Literal["member_died"] = "member_died"
    """The discriminator value, `member_died`. It appears in the document, and you
    never set it yourself."""
    character_ref: str | None = Field(default=None, min_length=1)
    """The [`id`][osrlib.crawl.adventure.CharacterSpec.id] of one of the adventure's characters, to match that
    character alone, or `None`, the default, for any member of the party.
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports an id that names no character."""


class FlagSetPattern(_Model):
    """A pattern that matches a write to a session flag.

    It matches the write, not the flag's state. When you execute
    [`SetFlag`][osrlib.crawl.commands.SetFlag], or the interpreter executes it for a trigger,
    the session emits a [`FlagSetEvent`][osrlib.crawl.events.FlagSetEvent], and a trigger with a
    pattern for that flag fires. The pattern compares the value that was written, so writing a flag again with the
    value it already has still matches. To test the value a flag has now, use a
    [`FlagEqualsCondition`][osrlib.crawl.gates.FlagEqualsCondition] instead.

    Examples:
        ```python
        from osrlib.crawl.triggers import FlagSetPattern

        lifted = FlagSetPattern(key="crypt.curse", value="lifted")
        print(lifted.model_dump(mode="json"))
        # {'pattern_type': 'flag_set', 'key': 'crypt.curse', 'value': 'lifted'}
        ```
    """

    model_config = ConfigDict(frozen=True)

    pattern_type: Literal["flag_set"] = "flag_set"
    """The discriminator value, `flag_set`. It appears in the document, and you
    never set it yourself."""
    key: str = Field(min_length=1)
    """The name of the flag to watch."""
    value: str | int | bool | None = None
    """The written value to match, or `None` to match any write of the flag. A flag value is
    a `str`, an `int`, or a `bool`, never `None`, so `None` can't be mistaken for a value.
    The pattern compares values with
    [`flag_values_equal`][osrlib.crawl.gates.flag_values_equal], the same strict comparison
    a [`FlagEqualsCondition`][osrlib.crawl.gates.FlagEqualsCondition] uses, so a written
    `True` doesn't match an authored `1`."""


class DawnDuskPattern(_Model):
    """A pattern that matches dawn or dusk, wherever the party is.

    It matches a [`DawnDuskEvent`][osrlib.crawl.events.DawnDuskEvent], which the session emits each time the clock
    reaches the adventure's [`dawn_hour`][osrlib.crawl.adventure.Adventure.dawn_hour] or
    [`dusk_hour`][osrlib.crawl.adventure.Adventure.dusk_hour]. The party can be in town, underground, or on a level
    open to the sky. Use it for a gate that shuts at nightfall, a creature that goes out to hunt, or a flag that a
    later condition reads.

    The interpreter reads a command's events only after the command is done. A command that passes several dawns and
    dusks, such as a long rest or an [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime], has one event for each, in
    the order they came. A repeatable trigger fires once for each matching event, and a trigger that fires once fires
    on the first. Its conditions are checked against the state at the end of the command, so a
    [`TimeOfDayCondition`][osrlib.crawl.gates.TimeOfDayCondition] reads the hour the command ended at, not the hour of
    the dawn or dusk.

    [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure] reports only the latest dawn and the latest
    dusk the party missed, so a repeatable trigger for either moment can fire only once for the time away.

    Examples:
        ```python
        from osrlib.crawl.triggers import DawnDuskPattern

        nightfall = DawnDuskPattern(moment="dusk")
        print(nightfall.model_dump(mode="json"))
        # {'pattern_type': 'dawn_dusk', 'moment': 'dusk'}
        ```
    """

    model_config = ConfigDict(frozen=True)

    pattern_type: Literal["dawn_dusk"] = "dawn_dusk"
    """The discriminator value, `dawn_dusk`. It appears in the document, and you
    never set it yourself."""
    moment: Literal["dawn", "dusk"]
    """Which moment to match: `"dawn"`, when the day begins, or `"dusk"`, when night begins."""


class TimeElapsedPattern(_Model):
    """A pattern that matches a number of turns passing, counted from the adventure's start or a flag's last write.

    It matches a [`TimeElapsedEvent`][osrlib.crawl.events.TimeElapsedEvent], which the session emits when the clock
    reaches one of the pattern's marks, wherever the party is: in town, on the road, underground, in an encounter or a
    battle, and after the game has ended, while a referee's [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime] still
    moves the clock. Use it for what a referee tracks on the turn count: a rival party breaking through a wall, water
    rising, a ritual completing, or a guard changing.

    The count runs from an anchor:

    - With no `since_flag`, the anchor is the round the party started this adventure, from
      [`AdventureState.opened_round`][osrlib.crawl.states.AdventureState.opened_round]. That's round 0 unless the
      party came from another adventure with its clock running.
    - With a `since_flag`, the anchor is the most recent write of that flag by
      [`SetFlag`][osrlib.crawl.commands.SetFlag], [`IncrementFlag`][osrlib.crawl.commands.IncrementFlag],
      or [`RollFlag`][osrlib.crawl.commands.RollFlag], whatever
      value was written. A flag that has never been written has no anchor and no mark. Writing the flag again moves
      the anchor to the new write, so a count that hasn't ended starts over, a count that has ended runs again, and a
      repeating count starts its series again from the write.
      [`GameSession.flag_rounds`][osrlib.crawl.session.GameSession.flag_rounds] records each write's round.

    With `repeats=False`, the default, the pattern has one mark, `turns` turns after the anchor. With `repeats=True`,
    it has a mark every `turns` turns after the anchor: after `turns`, after twice `turns`, and so on, and it matches
    each of them. A trigger fires on every mark only when it's also `repeatable`. A trigger that fires once fires on the
    first mark it matches, whatever `repeats` says.

    During play, each command that advances time produces one event per mark for each `turns` and `since_flag`
    pair used by a trigger or quest clause. Patterns with the same pair share the event.

    [`ResumeAdventure`][osrlib.crawl.commands.ResumeAdventure] reports a missed first mark for one-time patterns
    and only the latest missed mark for repeating patterns. Even if both marks fall on the same round, each
    pattern matches only its event, according to
    [`TimeElapsedEvent.missed_for`][osrlib.crawl.events.TimeElapsedEvent.missed_for].

    A [shared flag][osrlib.crawl.adventure.AdventurePlacement.flags] can start a count in another adventure.
    If a mark is already due when this adventure first opens, the first advance of the clock reports it
    under the same rules as a return. The event gives the original round of the mark. Later visits never
    report that mark again.

    The interpreter reads a command's events only after the command is done, so the trigger fires after everything the
    command did, and its conditions are checked against the state at the end of the command, not at the mark. A
    trigger's consequences run as commands of their own after the command whose event fired it, so a flag that a
    trigger writes starts its count at the round that command ended on.

    Two idioms cover most timed events:

    - **N turns after the party first enters a dungeon.** A trigger that fires once on a
      [`DungeonEnteredPattern`][osrlib.crawl.triggers.DungeonEnteredPattern] sets a flag, and a trigger with this
      pattern counts from that flag. A [`LevelEnteredPattern`][osrlib.crawl.triggers.LevelEnteredPattern] or an
      [`AreaEnteredPattern`][osrlib.crawl.triggers.AreaEnteredPattern] starts a count in the same way.
    - **Every N turns.** A `repeatable` trigger with `repeats=True` fires at each mark of the series, however many
      marks one command passes, so a night's rest passes every mark it spans. With a `since_flag`, the series starts
      when something writes the flag, and writing it again restarts the series from the write.

    Examples:
        ```python
        from osrlib.crawl.commands import IncrementFlag, SetFlag
        from osrlib.crawl.triggers import DungeonEnteredPattern, TimeElapsedPattern, TriggerSpec

        # The workers break through the wall 6 turns after the party first enters the mine.
        workers_start = TriggerSpec(
            id="workers-start",
            when=DungeonEnteredPattern(dungeon_id="mine"),
            consequences=(SetFlag(key="mine.workers", value="digging"),),
        )
        wall_breached = TriggerSpec(
            id="wall-breached",
            when=TimeElapsedPattern(turns=6, since_flag="mine.workers"),
            consequences=(SetFlag(key="mine.wall", value="breached"),),
        )

        # The water rises every 3 turns once the sluice opens.
        water_rises = TriggerSpec(
            id="water-rises",
            when=TimeElapsedPattern(turns=3, since_flag="mine.sluice", repeats=True),
            repeatable=True,
            consequences=(IncrementFlag(key="mine.water"),),
        )
        print(water_rises.when.model_dump(mode="json"))
        # {'pattern_type': 'time_elapsed', 'turns': 3, 'since_flag': 'mine.sluice', 'repeats': True}
        ```
    """

    model_config = ConfigDict(frozen=True)

    pattern_type: Literal["time_elapsed"] = "time_elapsed"
    """The discriminator value, `time_elapsed`. It appears in the document, and you
    never set it yourself."""
    turns: Annotated[StrictInt, Field(ge=1, le=_ADVANCE_TURNS_LIMIT)]
    """How many turns the count runs, a whole number from 1 to 4,032 (28 days, the most one
    [`AdvanceTime`][osrlib.crawl.commands.AdvanceTime] passes). A turn is 10 minutes, or 60 rounds, so the first mark
    falls on a round that is `60 * turns` after the anchor."""
    since_flag: str | None = Field(default=None, min_length=1)
    """The flag whose most recent write is the anchor, or `None`, the default, to count from the start of the adventure.
    Nothing checks that the adventure writes the flag, as nothing checks the key of a
    [`FlagSetPattern`][osrlib.crawl.triggers.FlagSetPattern]. A flag that is never written never starts the count."""
    repeats: bool = False
    """Whether the pattern matches every `turns` turns after the anchor, `True`, or only once, `turns` turns after it,
    `False`, the default. A trigger with `repeats=True` fires at every mark only when it's `repeatable`."""


TriggerPattern = Annotated[
    AreaEnteredPattern
    | LevelEnteredPattern
    | DungeonEnteredPattern
    | TownEnteredPattern
    | HexEnteredPattern
    | FeatureUsedPattern
    | ItemAcquiredPattern
    | TreasureSoldPattern
    | MonsterDefeatedPattern
    | FlagSetPattern
    | DawnDuskPattern
    | TimeElapsedPattern
    | EncounterStartedPattern
    | ParleyAnsweredPattern
    | StanceChangedPattern
    | EncounterEndedPattern
    | MemberJoinedPattern
    | MemberLeftPattern
    | MemberDiedPattern,
    Field(discriminator="pattern_type"),
]
"""The pattern union, discriminated on `pattern_type`.

Annotate a field with this alias when you write your own model that contains an authored
pattern. Pydantic then picks the member from the `pattern_type` value in the document.
It's the type of [`TriggerSpec.when`][osrlib.crawl.triggers.TriggerSpec.when] and of
[`TriggerClause.pattern`][osrlib.crawl.quests.TriggerClause.pattern], so a quest clause can
match the same events a trigger can. The `pattern_type` values are part of the document format, so a
later release can add a member but doesn't rename one within a schema version."""


class TriggerSpec(_Model):
    """One authored trigger: what it reacts to, what has to hold, and what happens.

    Put your triggers in the `triggers` tuple of an
    [`Adventure`][osrlib.crawl.adventure.Adventure], and register an
    [`Interpreter`][osrlib.crawl.interpreter.Interpreter] on the session to run them. The
    interpreter is the only part of osrlib that reads a trigger, so without it the
    trigger does nothing.

    Set `chance_in_six` for a trigger that fires on only some of its matches.

    By default a trigger fires once per session. When it fires, the interpreter executes
    [`MarkTriggerFired`][osrlib.crawl.commands.MarkTriggerFired], which adds the trigger's
    id to `session.fired_triggers`. That record is part of the session, so a trigger that
    has fired stays fired after a save, a load, or a replay. Set `repeatable=True` for a
    trigger that fires every time its pattern matches.

    For a trigger in a session from start to finish, see the
    [`Interpreter`][osrlib.crawl.interpreter.Interpreter] example.

    Examples:
        ```python
        from osrlib.crawl.commands import SetDoorState
        from osrlib.crawl.dungeon import Direction
        from osrlib.crawl.narrative import NarrativeBlock
        from osrlib.crawl.triggers import FeatureUsedPattern, TriggerSpec

        portcullis = SetDoorState(dungeon_id="crypt", level_number=1, x=2, y=0, direction=Direction.SOUTH, open=True)
        trigger = TriggerSpec(
            id="portcullis-rises",
            when=FeatureUsedPattern(dungeon_id="crypt", level_number=1, feature_id="east_lever"),
            consequences=(portcullis,),
            narrative=NarrativeBlock(
                fired="The counterweight drops somewhere in the wall.",
                journal="The east lever gives; below, a portcullis grinds upward.",
            ),
        )
        print(trigger.repeatable, trigger.consequences[0].command_type)
        # False set_door_state
        ```
    """

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    """The trigger's id, unique across the adventure. `session.fired_triggers` records it, and
    every command the interpreter runs for the trigger has `source` set to `trigger:{id}`."""
    name: str = Field(default="", max_length=200)
    """The referee's label for the trigger, like `"The portcullis rises when the east lever is
    pulled"`, at most 200 characters, or the empty string for none. A referee tool can title the
    trigger with it instead of its `id`. The engine never reads it. It appears in the referee view's
    copy of the adventure and on the referee-only
    [`TriggerFiredEvent`][osrlib.crawl.events.TriggerFiredEvent], and never in the player view or a
    player event. It differs from the narrative's
    [`speaker`][osrlib.crawl.narrative.NarrativeBlock.speaker], which the players see with the
    trigger's journal line."""
    when: TriggerPattern
    """The pattern of the event that fires the trigger, as one member of
    [`TriggerPattern`][osrlib.crawl.triggers.TriggerPattern]."""
    conditions: tuple[ConditionSpec, ...] = ()
    """Extra tests, every one of which has to hold when an event matches `when`. For "either of
    these", list one [`AnyOfCondition`][osrlib.crawl.gates.AnyOfCondition]. The interpreter evaluates each condition
    against the session at that moment with [`condition_holds`][osrlib.crawl.gates.condition_holds]. A condition with
    `consumes=True` fails validation with a pydantic `ValidationError`."""
    repeatable: bool = False
    """Whether the trigger fires every time its pattern matches. With `False`, the default,
    it fires once per session."""
    chance_in_six: StrictInt | None = Field(default=None, ge=1, le=5)
    """The chance, from 1 to 5 in six, that the trigger fires when it otherwise would, or `None`, the default, for
    every time. Use it for a module's "1 in 6 chance each time the party enters". A document with a value outside 1 to
    5 fails validation when it loads. Leave it unset for a trigger that always fires, because a chance of 6 in six
    would roll a die that can't fail.

    The interpreter rolls a d6 only when the pattern matches, the trigger hasn't fired or is `repeatable`, every
    condition holds, and the depth limit lets it act, so a match that fails any of those draws nothing. It rolls by
    executing [`RollDice`][osrlib.crawl.commands.RollDice] with `"1d6"` and `source` `trigger:{id}`, which draws from
    [`ADJUDICATION_STREAM`][osrlib.crawl.session.ADJUDICATION_STREAM] and emits a referee-visible
    [`DiceRolledEvent`][osrlib.crawl.events.DiceRolledEvent]. The command log records the roll, so a replay draws the
    same. On a roll equal to or under the chance, the trigger fires at once. On a higher roll, nothing else happens:
    the trigger isn't marked fired, so a trigger that fires once can fire on a later match, and no note is recorded.
    A trigger without a chance draws nothing. The players never see the chance or the roll, only what the
    consequences show."""
    consequences: tuple[ConsequenceCommand, ...] = ()
    """The referee commands the interpreter runs when the trigger fires, in the order you write
    them. The interpreter replaces [`PARTY_SELECTOR`][osrlib.crawl.triggers.PARTY_SELECTOR],
    [`FIRST_LIVING_SELECTOR`][osrlib.crawl.triggers.FIRST_LIVING_SELECTOR], and
    [`CARRIER_SELECTOR`][osrlib.crawl.triggers.CARRIER_SELECTOR] with the members they select.
    When the session rejects one command, the interpreter drops it, records a note, and runs the
    rest. The tuple can be empty, for a trigger that only adds a journal entry. A command with
    `source` set fails validation with a pydantic `ValidationError`, because the interpreter sets
    `source` itself."""
    narrative: NarrativeBlock | None = None
    """The trigger's authored text. osrlib reads two fields of the block. `fired` goes on the
    [`TriggerFiredEvent`][osrlib.crawl.events.TriggerFiredEvent], which only the referee
    sees. `journal` becomes a journal entry that the players see. `speaker` goes on both, so the
    players see it beside the `journal` line."""

    @model_validator(mode="after")
    def _conditions_never_consume(self) -> TriggerSpec:
        """A trigger's conditions are tests, never tolls.

        Consumption is an effect of a *successful command*, reported through that
        command's events. A trigger matches an event that has already happened, so a
        toll here would have nothing to charge against.
        """
        for condition in self.conditions:
            if getattr(condition, "consumes", False):
                raise ValueError("a trigger condition cannot consume: a trigger fires, it does not take")
        return self

    @model_validator(mode="after")
    def _consequences_carry_no_source(self) -> TriggerSpec:
        """Whoever issues a command sets its `source`, not the document.

        The interpreter issues consequences with the trigger's id as their `source`, so a
        source written in the document would either be overwritten or be accepted, and the
        log would then show a source that never issued the command.
        """
        for position, consequence in enumerate(self.consequences):
            if consequence.source is not None:
                raise ValueError(f"consequence {position} carries a source; the issuing trigger stamps it")
        return self

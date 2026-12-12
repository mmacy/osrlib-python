"""Authored gates, the conditions they test, and the function that evaluates them.

A gate is a condition you write into an adventure. The engine checks it when the party tries to
open a door, take a stair, walk through a passage, or work a feature, and refuses the attempt when the
condition fails.

You write a [`GateSpec`][osrlib.crawl.gates.GateSpec] into the `requires` field of a
[`DoorSpec`][osrlib.crawl.dungeon.DoorSpec], a
[`TransitionSpec`][osrlib.crawl.dungeon.TransitionSpec], or a feature's
[`FeatureUseSpec`][osrlib.crawl.dungeon.FeatureUseSpec], inside the dungeon of an
[`Adventure`][osrlib.crawl.adventure.Adventure]. Gates go nowhere else.
[`GameSession.execute`][osrlib.crawl.session.GameSession.execute] checks the gate on
[`OpenDoor`][osrlib.crawl.commands.OpenDoor], [`ForceDoor`][osrlib.crawl.commands.ForceDoor],
[`UseStairs`][osrlib.crawl.commands.UseStairs], a
[`MoveParty`][osrlib.crawl.commands.MoveParty] that crosses a passage, and
[`UseFeature`][osrlib.crawl.commands.UseFeature]. The gate is the last check before the command runs,
except at a door, where the lock is checked after it, so a refusal for the gate never shows the players
whether the door has a lock.

When the condition fails, the session rejects the command with `exploration.door.gate_refused`,
`exploration.transition.gate_refused`, or `exploration.feature.gate_refused`, and the command emits no
events. The rejection's `refusal` parameter contains the gate's authored refusal text. When the condition
holds, the command's event contains the gate's authored success text in its `narrative`: a
[`DoorEvent`][osrlib.crawl.events.DoorEvent] for a door, a
[`LocationEnteredEvent`][osrlib.crawl.events.LocationEnteredEvent] for a transition into another
level or dungeon, or a [`FeatureUsedEvent`][osrlib.crawl.events.FeatureUsedEvent] for a feature. When the
session takes an item as the gate's toll, an
[`ItemConsumedEvent`][osrlib.crawl.events.ItemConsumedEvent] comes before that event.

A gate has no state. [`condition_holds`][osrlib.crawl.gates.condition_holds] reads the session at
the moment of the attempt and stores nothing, so once the party drops or sells a key, the session
refuses the party at that key's door again.

The engine evaluates every condition with
[`condition_holds`][osrlib.crawl.gates.condition_holds], and compares flag values with
[`flag_values_equal`][osrlib.crawl.gates.flag_values_equal].
[`first_holder`][osrlib.crawl.gates.first_holder] finds the member the session takes a toll item from.
Call these functions when your own code has to give the same answers as the engine.

Gates, triggers, quest clauses, keyed encounters, wandering rows, and description variants all use the same
conditions.
[`ConditionSpec`][osrlib.crawl.gates.ConditionSpec] is the union of them:

- [`HasItemCondition`][osrlib.crawl.gates.HasItemCondition]: a party member carries an item with
  that catalog id, equipped or in the pack, or a gem or piece of jewellery with that authored id.
  [`Inventory.carried_item`][osrlib.core.items.Inventory.carried_item] does the matching for an item. With
  `consumes=True`, the session takes one of the item, or the piece, after a successful command, from the first
  member in marching order who carries it.
- [`FlagEqualsCondition`][osrlib.crawl.gates.FlagEqualsCondition]: a session flag has a given
  value. You write flags with [`SetFlag`][osrlib.crawl.commands.SetFlag].
- [`EffectActiveCondition`][osrlib.crawl.gates.EffectActiveCondition]: a party member has an
  active effect of a given kind. Use it when the party has to invoke an item, not only carry it.
- [`FlagAtLeastCondition`][osrlib.crawl.gates.FlagAtLeastCondition]: a session flag holds a whole
  number at least as large as a given value. You count with
  [`IncrementFlag`][osrlib.crawl.commands.IncrementFlag] and test the count with this condition.
- [`TimeOfDayCondition`][osrlib.crawl.gates.TimeOfDayCondition]: it's day, or it's night, by the hours of the
  adventure.

Every condition has a `negate` field. With `negate=True`, the condition holds exactly when it would
fail without it, so a gate can refuse a party that carries something, and a trigger can wait for a
flag that hasn't been written.

Gates and locks are separate. A lock is a rules mechanic, with dice and a record of which
characters have tried it. A gate is an authored condition with no state. To open a door that has
both, the party has to get past both. Checking a gate draws no dice, costs no game time, and
changes nothing, so a refusal is an ordinary command rejection.

Use a gate when the party has to meet a condition to get through. When you want something to
happen because the party did something, write a trigger
([`TriggerSpec`][osrlib.crawl.triggers.TriggerSpec]) instead. The guide
[Gates, triggers, and quests](https://mmacy.github.io/osrlib-python/guides/gates-triggers-quests/)
shows how to build all three in an adventure you can run.
"""

from collections.abc import Mapping, Sequence, Set
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StrictBool, StrictInt, model_validator

from osrlib.core.character import Character
from osrlib.core.effects import EffectsLedger
from osrlib.core.frozen import _Model
from osrlib.core.items import ValuableInstance
from osrlib.crawl.narrative import NarrativeBlock

_FLAG_COUNT_LIMIT = 1_000_000
"""The largest count a [`FlagAtLeastCondition`][osrlib.crawl.gates.FlagAtLeastCondition] can test, and the largest
value [`IncrementFlag`][osrlib.crawl.commands.IncrementFlag] stores."""

__all__ = [
    "ConditionSpec",
    "EffectActiveCondition",
    "FlagAtLeastCondition",
    "FlagEqualsCondition",
    "GateSpec",
    "HasItemCondition",
    "TimeOfDayCondition",
    "condition_holds",
    "first_holder",
    "flag_values_equal",
]


class HasItemCondition(_Model):
    """A condition that holds when the party carries an item with `item_id`, mundane or magic, or a named valuable.

    Put it in the `condition` of a [`GateSpec`][osrlib.crawl.gates.GateSpec] for a door
    that opens only with a key. Put it in the `conditions` of a
    [`TriggerSpec`][osrlib.crawl.triggers.TriggerSpec] or a quest's
    [`TriggerClause`][osrlib.crawl.quests.TriggerClause] to make the trigger or clause
    match only while someone carries the item. Any member's inventory satisfies it,
    equipped items included. The party carries its dead and their packs, so a key in a
    dead member's pack still counts.

    `item_id` has to be in the equipment catalog, which is the built-in items plus the
    adventure's bundled items, or in the magic-item catalog, or be the
    [`id`][osrlib.crawl.dungeon.ValuableSpec.id] of a gem or piece of jewellery that the adventure places in a cache.
    [`GameSession.new`][osrlib.crawl.session.GameSession.new] runs
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure], which raises
    [`ContentValidationError`][osrlib.errors.ContentValidationError] for an id that is none of these.

    A valuable's id holds the condition while a member carries the piece the party took from the cache, and stops
    holding it once the piece is sold, removed, or taken as a gate's toll, or lies in a pile on the floor. A condition
    on a valuable reads the same members an item's does, the dead included. In a session, such an id names the
    valuable alone, so an item with the same catalog id, such as gear another adventure bundled, never satisfies the
    condition (see [`GameSession.valuable_ids`][osrlib.crawl.session.GameSession.valuable_ids]).

    Examples:
        ```python
        from osrlib.crawl.gates import HasItemCondition

        show_symbol = HasItemCondition(item_id="holy_symbol")  # carrying it is enough
        pay_toll = HasItemCondition(item_id="iron_spikes", consumes=True)  # one spike per crossing
        print(show_symbol.consumes, pay_toll.consumes)
        # False True
        ```
    """

    model_config = ConfigDict(frozen=True)

    condition_type: Literal["has_item"] = "has_item"
    """The discriminator value, `has_item`. It appears in every document that
    includes this condition, and you never set it yourself."""
    item_id: str = Field(min_length=1)
    """The catalog id to look for, from the equipment catalog (built-in items plus the
    adventure's bundled ones) or the magic-item catalog, or the
    [`id`][osrlib.crawl.dungeon.ValuableSpec.id] of a gem or piece of jewellery the adventure places, like
    `"abbot_seal_ring"`."""
    consumes: bool = False
    """Whether the session takes the item on a successful attempt. `True` makes the item a toll:
    every time the gated command succeeds, the session takes one of the item from the first
    member in marching order who carries it. A door that swings shut then needs another key to
    open. A valuable is one object, so a gate that takes it as its toll lets the party through once, and an
    [`ItemConsumedEvent`][osrlib.crawl.events.ItemConsumedEvent] reports the piece by its instance id.
    Only a gate can charge a toll. In a trigger's or a quest's conditions, `True` fails
    validation with a pydantic `ValidationError`, because a trigger or a quest reacts to
    something that has already happened, and there's no attempt to charge."""
    negate: bool = False
    """Whether the condition holds when no member carries the item, instead of when one does.
    `True` together with `consumes=True` fails validation with a pydantic `ValidationError`,
    because the party can't pay a toll with an item it doesn't carry."""

    @model_validator(mode="after")
    def _a_negated_condition_takes_no_toll(self) -> HasItemCondition:
        """A toll is taken from the member who carries the item, and a negated condition holds when nobody does."""
        if self.negate and self.consumes:
            raise ValueError(f"a negated has_item condition on {self.item_id!r} cannot consume the item")
        return self


class FlagEqualsCondition(_Model):
    """A condition that holds when a session flag equals `value`.

    You write flags with [`SetFlag`][osrlib.crawl.commands.SetFlag], and a trigger's
    consequences can write them too. That's how a lever in one room opens a portcullis in
    another: a trigger sets the flag, and a gate tests it. The comparison goes through
    [`flag_values_equal`][osrlib.crawl.gates.flag_values_equal], which is strict. A flag
    that was never written equals nothing, not even `False`, and a stored `True` doesn't
    match an authored `1`.

    With `negate=True`, the condition holds when the flag doesn't equal `value`, and that includes
    a flag that was never written. So a negated condition on `crypt.portcullis` with the value
    `"raised"` holds from the start of the session until a [`SetFlag`][osrlib.crawl.commands.SetFlag]
    writes `"raised"`.

    Examples:
        ```python
        from osrlib.crawl.gates import FlagEqualsCondition

        raised = FlagEqualsCondition(key="crypt.portcullis", value="raised")
        print(raised.model_dump())
        # {'condition_type': 'flag_equals', 'key': 'crypt.portcullis', 'value': 'raised', 'negate': False}
        ```
    """

    model_config = ConfigDict(frozen=True)

    condition_type: Literal["flag_equals"] = "flag_equals"
    """The discriminator value, `flag_equals`. It appears in every document that
    includes this condition, and you never set it yourself."""
    key: str = Field(min_length=1)
    """The name of the flag to read, as it appears in `session.flags`."""
    value: str | int | bool
    """The value the flag has to have. Values of different types are never equal, so write
    the same type that the [`SetFlag`][osrlib.crawl.commands.SetFlag] for this flag writes."""
    negate: bool = False
    """Whether the condition holds when the flag doesn't equal `value`, an unwritten flag included,
    instead of when it does."""


class EffectActiveCondition(_Model):
    """A condition that holds when an active effect of `kind` is attached to a party member.

    Use it when the party has to invoke an item, not only carry it: the item grants an
    effect, and the gate requires that effect. To evaluate it, `condition_holds` reads the
    session's effects ledger ([`EffectsLedger`][osrlib.core.effects.EffectsLedger]), which
    records every active effect. An effect attached to a location doesn't count, because
    `condition_holds` checks only party members for this condition.

    Examples:
        ```python
        from osrlib.crawl.gates import EffectActiveCondition

        warded = EffectActiveCondition(kind="ward_of_the_deep")
        print(warded.model_dump())
        # {'condition_type': 'effect_active', 'kind': 'ward_of_the_deep', 'negate': False}
        ```
    """

    model_config = ConfigDict(frozen=True)

    condition_type: Literal["effect_active"] = "effect_active"
    """The discriminator value, `effect_active`. It appears in every document that
    includes this condition, and you never set it yourself."""
    kind: str = Field(min_length=1)
    """The effect kind to look for, like `"fatigue"`, or the `kind` of an
    [`EffectDefinition`][osrlib.core.effects.EffectDefinition] you wrote. Effect kinds
    come from data, not from a fixed list, so osrlib doesn't check this value against a
    catalog. A misspelled kind never matches."""
    negate: bool = False
    """Whether the condition holds when no member has an active effect of `kind`, instead of when
    one does."""


class FlagAtLeastCondition(_Model):
    """A condition that holds when a session flag holds a whole number of at least `value`.

    Use it with [`IncrementFlag`][osrlib.crawl.commands.IncrementFlag] to count things, like the
    skeletons the party has destroyed: a trigger on each defeat adds one to a flag, and another
    trigger, a gate, or a quest objective tests the count with this condition. Only a stored `int`
    counts. A flag that was never written, a string, and a `bool` never satisfy it, because the
    engine never treats `True` as `1`, as [`flag_values_equal`][osrlib.crawl.gates.flag_values_equal]
    describes. `value` is at least 1, so an unwritten flag fails the condition whether you read it as
    no count or as a count of 0.

    With `negate=True`, the condition holds when the flag holds fewer than `value`, or holds no whole
    number at all.

    Examples:
        ```python
        from osrlib.core.effects import EffectsLedger
        from osrlib.crawl.gates import FlagAtLeastCondition, condition_holds

        all_eight = FlagAtLeastCondition(key="crypt.skeletons_destroyed", value=8)
        print(condition_holds(all_eight, members=[], flags={"crypt.skeletons_destroyed": 8}, ledger=EffectsLedger()))
        # True
        print(condition_holds(all_eight, members=[], flags={"crypt.skeletons_destroyed": 7}, ledger=EffectsLedger()))
        # False
        ```
    """

    model_config = ConfigDict(frozen=True)

    condition_type: Literal["flag_at_least"] = "flag_at_least"
    """The discriminator value, `flag_at_least`. It appears in every document that
    includes this condition, and you never set it yourself."""
    key: str = Field(min_length=1)
    """The name of the flag to read, as it appears in `session.flags`."""
    value: StrictInt = Field(ge=1, le=1_000_000)
    """The smallest count that satisfies the condition, from 1 to 1,000,000. It has to be an
    `int`: a `bool` or a string fails validation."""
    negate: bool = False
    """Whether the condition holds when the flag holds fewer than `value`, or no whole number at
    all, instead of when it holds at least `value`."""


class TimeOfDayCondition(_Model):
    """A condition that holds by day or by night, as the adventure's hours of dawn and dusk divide them.

    Use it for a creature that is out by day and home by night, a gate that shuts at dusk, or a trigger that fires
    only after dark. It's day from the adventure's [`dawn_hour`][osrlib.crawl.adventure.Adventure.dawn_hour] up to
    its [`dusk_hour`][osrlib.crawl.adventure.Adventure.dusk_hour], and night for the rest of the day, as
    [`GameSession.daytime`][osrlib.crawl.session.GameSession.daytime] reports it. The OSE SRD gives no hours for day
    and night, so those defaults, 6 and 18, are osrlib's.

    With `negate=True`, a condition on `"night"` holds by day, the same as a condition on `"day"`.

    Examples:
        ```python
        from osrlib.core.effects import EffectsLedger
        from osrlib.crawl.gates import TimeOfDayCondition, condition_holds

        after_dark = TimeOfDayCondition(period="night")
        print(condition_holds(after_dark, members=[], flags={}, ledger=EffectsLedger(), daytime=False))
        # True
        ```
    """

    model_config = ConfigDict(frozen=True)

    condition_type: Literal["time_of_day"] = "time_of_day"
    """The discriminator value, `time_of_day`. It appears in every document that
    includes this condition, and you never set it yourself."""
    period: Literal["day", "night"]
    """When the condition holds: `"day"` or `"night"`."""
    negate: StrictBool = False
    """Whether the condition holds outside `period` instead of during it."""


ConditionSpec = Annotated[
    HasItemCondition | FlagEqualsCondition | EffectActiveCondition | FlagAtLeastCondition | TimeOfDayCondition,
    Field(discriminator="condition_type"),
]
"""The condition union, discriminated on `condition_type`.

Its members are [`HasItemCondition`][osrlib.crawl.gates.HasItemCondition]
(`has_item`), [`FlagEqualsCondition`][osrlib.crawl.gates.FlagEqualsCondition]
(`flag_equals`),
[`EffectActiveCondition`][osrlib.crawl.gates.EffectActiveCondition] (`effect_active`),
[`FlagAtLeastCondition`][osrlib.crawl.gates.FlagAtLeastCondition] (`flag_at_least`), and
[`TimeOfDayCondition`][osrlib.crawl.gates.TimeOfDayCondition] (`time_of_day`).
Annotate a field with this alias when you write your own model that contains authored
conditions. Pydantic then picks the member from the `condition_type` value in the
document. The `condition_type` values are part of the document format, so a later release can
add a member but doesn't rename one within a schema version.

Conditions appear in the `condition` of a [`GateSpec`][osrlib.crawl.gates.GateSpec], the
`conditions` of a [`TriggerSpec`][osrlib.crawl.triggers.TriggerSpec], the `conditions`
of a quest's [`TriggerClause`][osrlib.crawl.quests.TriggerClause], the `requires` of a
[`KeyedEncounter`][osrlib.crawl.dungeon.KeyedEncounter], the `requires` of a
[`WanderingRow`][osrlib.crawl.dungeon.WanderingRow], and the `condition` of a
[`DescriptionVariant`][osrlib.crawl.dungeon.DescriptionVariant]. The engine evaluates all
of them with [`condition_holds`][osrlib.crawl.gates.condition_holds]."""


class GateSpec(_Model):
    """A condition the party has to meet to get through, with the authored text for both outcomes.

    Put one in the `requires` field of a
    [`DoorSpec`][osrlib.crawl.dungeon.DoorSpec], a
    [`TransitionSpec`][osrlib.crawl.dungeon.TransitionSpec], or a feature's
    [`FeatureUseSpec`][osrlib.crawl.dungeon.FeatureUseSpec] when you build the dungeon.
    The engine checks it every time the party tries that door, stair, passage, or feature. When the
    condition fails, the session rejects the attempt and puts the `refusal` text in the
    rejection's `refusal` parameter. A refused attempt costs the party nothing: no dice, no
    game time, no item, and no change to the door. On a successful attempt, the command's
    event contains the `success` text in its `narrative`.

    The engine checks a door's gate only when the party opens or forces the door. If you
    open a gated door with [`SetDoorState`][osrlib.crawl.commands.SetDoorState], the party
    walks through it freely until the door closes again.

    Examples:
        A door the party can open only while someone carries a holy symbol:

        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.adventure import Adventure, TownSpec
        from osrlib.crawl.commands import EnterDungeon, GrantItem, OpenDoor
        from osrlib.crawl.dungeon import Direction, DoorSpec, DungeonSpec, Edge, EdgeKind, LevelSpec
        from osrlib.crawl.gates import GateSpec, HasItemCondition
        from osrlib.crawl.narrative import NarrativeBlock
        from osrlib.crawl.party import Party
        from osrlib.crawl.session import GameSession

        sentinel = GateSpec(
            condition=HasItemCondition(item_id="holy_symbol"),
            narrative=NarrativeBlock(
                refusal="The bronze sentinel folds its arms. Show the sign of the faith, it says.",
                success="The sentinel bows to the holy symbol and the door swings wide.",
            ),
        )
        door = Edge(kind=EdgeKind.DOOR, door=DoorSpec(requires=sentinel))
        level = LevelSpec(number=1, width=2, height=1, entrance=(0, 0), edges={"1,0:west": door})
        crypt = DungeonSpec(id="crypt", name="The Old Crypt", levels=(level,))
        adventure = Adventure(name="A First Delve", town=TownSpec(name="Startingdale"), dungeons=(crypt,))

        rules = Ruleset()
        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        hero = create_character(
            name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=stream
        ).character
        session = GameSession.new(Party(members=[hero]), adventure, seed=7)
        session.execute(EnterDungeon(dungeon_id="crypt"))

        refused = session.execute(OpenDoor(direction=Direction.EAST))
        print(refused.rejections[0].code)
        # exploration.door.gate_refused
        print(refused.rejections[0].params["refusal"])
        # The bronze sentinel folds its arms. Show the sign of the faith, it says.

        session.execute(GrantItem(character_id=hero.id, item_id="holy_symbol"))
        opened = session.execute(OpenDoor(direction=Direction.EAST))
        print(opened.events[0].code, opened.events[0].narrative)
        # exploration.door.opened The sentinel bows to the holy symbol and the door swings wide.
        ```
    """

    model_config = ConfigDict(frozen=True)

    condition: ConditionSpec
    """The condition the party has to meet. A gate has exactly one, and the engine evaluates
    it against the session at the moment of each attempt. To require two things, put the
    second condition on a trigger that sets a flag, and test that flag here with a
    [`FlagEqualsCondition`][osrlib.crawl.gates.FlagEqualsCondition]."""
    narrative: NarrativeBlock | None = None
    """The authored text for both outcomes. osrlib reads two fields of a gate's block,
    `refusal` and `success`, and ignores the rest. With `None`, the gate has no text, and
    the rejection has no `refusal` parameter."""


def condition_holds(
    condition: ConditionSpec,
    *,
    members: Sequence[Character],
    flags: Mapping[str, str | int | bool],
    ledger: EffectsLedger,
    daytime: bool | None = None,
    valuable_ids: Set[str] = frozenset(),
) -> bool:
    """Evaluate one condition against live session state.

    The engine uses this function for every authored condition: a gate on a door, a stair,
    a passage, or a feature's use, the conditions of a [`TriggerSpec`][osrlib.crawl.triggers.TriggerSpec],
    and the conditions of a quest's [`TriggerClause`][osrlib.crawl.quests.TriggerClause].
    You rarely call it yourself. The session calls it when the party attempts a gated
    door, transition, or feature, and the [`Interpreter`][osrlib.crawl.interpreter.Interpreter] calls
    it when an event matches a trigger or a clause. Call it directly when your own listener
    has to check a condition the way the engine does, or when a test checks an authored
    document against a session.

    The call draws no dice, advances no clock, and changes nothing. It searches the party
    in marching order and each inventory in order, so the same state always gives the same
    answer. It checks every party member, living or dead, because the party carries its
    dead and their packs. When the condition has `negate=True`, the function returns the
    opposite of what it would return for the same condition without it.

    Args:
        condition: The condition to evaluate, one member of
            [`ConditionSpec`][osrlib.crawl.gates.ConditionSpec].
        members: The party, in marching order, from `session.party.members`.
        flags: The session flag store, from `session.flags`.
        ledger: The session's effects ledger, from `session.ledger`.
        daytime: Whether it's day, from `session.daytime`. Only a
            [`TimeOfDayCondition`][osrlib.crawl.gates.TimeOfDayCondition] reads it, and the other conditions
            accept `None`, the default.
        valuable_ids: The authored ids of the adventure's placed valuables, from
            [`GameSession.valuable_ids`][osrlib.crawl.session.GameSession.valuable_ids]. A
            [`HasItemCondition`][osrlib.crawl.gates.HasItemCondition] whose `item_id` is one of them looks only at the
            members' valuables, so an item with the same catalog id, such as gear another adventure bundled, never
            satisfies it. Pass the session's set to answer as the engine does. The default, an empty set, matches a
            valuable's authored id and an item's catalog id alike.

    Returns:
        True when the condition holds right now.

    Raises:
        ValueError: If `condition` is a `TimeOfDayCondition` and `daytime` is `None`.

    Examples:
        ```python
        from osrlib.core.effects import EffectsLedger
        from osrlib.crawl.gates import FlagEqualsCondition, condition_holds

        condition = FlagEqualsCondition(key="portcullis", value="raised")
        print(condition_holds(condition, members=[], flags={"portcullis": "raised"}, ledger=EffectsLedger()))
        # True
        print(condition_holds(condition, members=[], flags={}, ledger=EffectsLedger()))
        # False
        ```
    """
    if isinstance(condition, TimeOfDayCondition):
        if daytime is None:
            raise ValueError("a time_of_day condition needs daytime, from session.daytime")
        return ((condition.period == "day") == daytime) != condition.negate
    holds = _holds_unnegated(condition, members=members, flags=flags, ledger=ledger, valuable_ids=valuable_ids)
    return holds != condition.negate


def _holds_unnegated(
    condition: HasItemCondition | FlagEqualsCondition | EffectActiveCondition | FlagAtLeastCondition,
    *,
    members: Sequence[Character],
    flags: Mapping[str, str | int | bool],
    ledger: EffectsLedger,
    valuable_ids: Set[str],
) -> bool:
    """Evaluate a condition as if its `negate` were false."""
    if isinstance(condition, HasItemCondition):
        return any(_carries(member, condition.item_id, valuable_ids) for member in members)
    if isinstance(condition, FlagEqualsCondition):
        if condition.key not in flags:
            return False
        return flag_values_equal(flags[condition.key], condition.value)
    if isinstance(condition, FlagAtLeastCondition):
        stored = flags.get(condition.key)
        return isinstance(stored, int) and not isinstance(stored, bool) and stored >= condition.value
    return any(member.id is not None and ledger.active_on(member.id, condition.kind) for member in members)


def flag_values_equal(stored: str | int | bool, expected: str | int | bool) -> bool:
    """Return whether two flag values are equal, using the strict comparison the engine uses.

    Two values are equal when Python's `==` returns True and either both or neither are `bool`.
    Python treats `True == 1` as true, but in an authored document they are different
    values. A flag set to `True` doesn't satisfy an authored `1`, and an authored `True`
    doesn't match a stored `1`. Call this function when your code has to compare flag
    values the way the engine does.

    The engine compares every flag value with this function, so a
    [`FlagEqualsCondition`][osrlib.crawl.gates.FlagEqualsCondition] and a
    [`FlagSetPattern`][osrlib.crawl.triggers.FlagSetPattern] always agree on whether two
    values are equal.

    Args:
        stored: The value in `session.flags`, or the value in a
            [`FlagSetEvent`][osrlib.crawl.events.FlagSetEvent].
        expected: The value written in the adventure document.

    Returns:
        True when the two are the same value.

    Examples:
        ```python
        from osrlib.crawl.gates import flag_values_equal

        assert flag_values_equal("open", "open")
        assert not flag_values_equal(True, 1)
        assert not flag_values_equal(1, True)
        ```
    """
    return stored == expected and isinstance(stored, bool) == isinstance(expected, bool)


def first_holder(
    members: Sequence[Character], item_id: str, *, valuable_ids: Set[str] = frozenset()
) -> Character | None:
    """Return the first member in marching order carrying an item with `item_id`.

    When a gate's [`HasItemCondition`][osrlib.crawl.gates.HasItemCondition] has
    `consumes=True`, the engine takes the item from the member this function returns.
    Call it when your code has to know which member will pay that toll. It uses the same
    matching as [`condition_holds`][osrlib.crawl.gates.condition_holds]: it searches every
    member, living or dead, and each inventory in order, equipped items included, and it finds a gem or piece of
    jewellery by its [`authored_id`][osrlib.core.items.ValuableInstance.authored_id].

    Args:
        members: The party, in marching order, from `session.party.members`.
        item_id: The catalog id to look for, or a valuable's authored id.
        valuable_ids: The authored ids of the adventure's placed valuables, from
            [`GameSession.valuable_ids`][osrlib.crawl.session.GameSession.valuable_ids]. When `item_id` is one of
            them, only a valuable with that authored id counts, as in
            [`condition_holds`][osrlib.crawl.gates.condition_holds].

    Returns:
        The first member in marching order who carries the item, or `None` when nobody does.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.gates import first_holder

        rules = Ruleset()
        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        hild = create_character(
            name="Hild", class_id="fighter", alignment=Alignment.LAWFUL, ruleset=rules, stream=stream
        ).character
        osric = create_character(
            name="Osric",
            class_id="cleric",
            alignment=Alignment.LAWFUL,
            ruleset=rules,
            stream=stream,
            purchases=[("holy_symbol", 1)],
        ).character

        print(first_holder([hild, osric], "holy_symbol").name)
        # Osric
        print(first_holder([hild, osric], "lantern"))
        # None
        ```
    """
    for member in members:
        if _carries(member, item_id, valuable_ids):
            return member
    return None


def _carried_valuable(member: Character, item_id: str) -> ValuableInstance | None:
    """Return the first gem or piece of jewellery the member carries whose authored id is `item_id`, or `None`.

    A piece with no authored id never matches, so an empty `item_id` finds nothing.
    """
    if not item_id:
        return None
    return next((piece for piece in member.inventory.valuables if piece.authored_id == item_id), None)


def _carries(member: Character, item_id: str, valuable_ids: Set[str]) -> bool:
    """Return whether the member carries what a `has_item` condition names: an item by catalog id or a valuable.

    An id in `valuable_ids`, the adventure's authored valuable ids, names the valuable and nothing else, so an item
    with the same catalog id doesn't count. [`condition_holds`][osrlib.crawl.gates.condition_holds] and
    [`first_holder`][osrlib.crawl.gates.first_holder] both match through this function, so a toll is always taken from
    a member whose inventory satisfied the gate.
    """
    if item_id in valuable_ids:
        return _carried_valuable(member, item_id) is not None
    return member.inventory.carried_item(item_id) is not None or _carried_valuable(member, item_id) is not None

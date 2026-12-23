"""Authored gates, the conditions they test, and the function that evaluates them.

A gate is one or more conditions you write into an adventure. The engine checks them when the party tries to
open a door, take a stair, walk through a passage, or work a feature, and refuses the attempt when any of them
fails.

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
  active effect of a given kind, or carries a hazard's
  [`LastingModifier`][osrlib.crawl.dungeon.LastingModifier]. Use it when the party has to invoke an item, not only
  carry it, or to test for a curse the adventure laid.
- [`FlagAtLeastCondition`][osrlib.crawl.gates.FlagAtLeastCondition]: a session flag holds a whole
  number at least as large as a given value. You count with
  [`IncrementFlag`][osrlib.crawl.commands.IncrementFlag] and test the count with this condition.
- [`TimeOfDayCondition`][osrlib.crawl.gates.TimeOfDayCondition]: it's day, or it's night, by the hours of the
  adventure.
- [`KeyedGroupCondition`][osrlib.crawl.gates.KeyedGroupCondition]: the monsters of a keyed area are calm toward the
  party, are there in any mood, or are gone for good.
- [`PartyCoinCondition`][osrlib.crawl.gates.PartyCoinCondition]: the coins the party can spend are worth at least
  a given value.
- [`MemberCondition`][osrlib.crawl.gates.MemberCondition]: a living member has a given class, level, or alignment,
  or is a character the adventure wrote.
- [`TrapStateCondition`][osrlib.crawl.gates.TrapStateCondition]: the party knows that a trap has been found, has
  sprung, or has been removed.
- [`AnyOfCondition`][osrlib.crawl.gates.AnyOfCondition]: at least one of a list of the other conditions holds.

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

A gate, a trigger, a quest clause, and a `shown_when` each take a list of conditions, and every one has to hold. To
write "or", put the alternatives in one `AnyOfCondition` in that list.
"""

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence, Set
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StrictBool, StrictInt, model_validator

from osrlib.core.alignment import Alignment
from osrlib.core.character import Character
from osrlib.core.effects import Condition, EffectsLedger, has_condition
from osrlib.core.frozen import _Model
from osrlib.core.items import ValuableInstance
from osrlib.crawl.narrative import NarrativeBlock

_FLAG_COUNT_LIMIT = 1_000_000
"""The largest count a [`FlagAtLeastCondition`][osrlib.crawl.gates.FlagAtLeastCondition] can test, and the largest
value [`IncrementFlag`][osrlib.crawl.commands.IncrementFlag] stores."""

__all__ = [
    "AnyOfCondition",
    "ConditionSpec",
    "EffectActiveCondition",
    "FlagAtLeastCondition",
    "FlagEqualsCondition",
    "GateSpec",
    "HasItemCondition",
    "KeyedGroupCondition",
    "MemberCondition",
    "PartyCoinCondition",
    "SingleConditionSpec",
    "TimeOfDayCondition",
    "TrapStateCondition",
    "condition_holds",
    "first_holder",
    "flag_values_equal",
]


_LASTING_MODIFIER_PREFIX = "lasting_modifier:"
"""What the effect kind of every lasting modifier starts with, before the modifier's authored id."""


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
    authored id of a gem or piece of jewellery: a cache valuable's
    [`ValuableSpec.id`][osrlib.crawl.dungeon.ValuableSpec.id] or a
    [`GrantValuable.id`][osrlib.crawl.commands.GrantValuable.id].
    [`GameSession.new`][osrlib.crawl.session.GameSession.new] runs
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure], which raises
    [`ContentValidationError`][osrlib.errors.ContentValidationError] for an id that is none of these.

    A valuable's id holds the condition while a member carries the piece, and stops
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
    authored id of a gem or piece of jewellery the adventure places or grants, like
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

    Use it as well for a [`LastingModifier`][osrlib.crawl.dungeon.LastingModifier] that a trap or an
    [`ApplyHazard`][osrlib.crawl.commands.ApplyHazard] laid, with the modifier's `id` as the `kind`, so a priest offers
    to lift a curse only while someone carries it.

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
    """The effect kind to look for, like `"fatigue"`, the `kind` of an
    [`EffectDefinition`][osrlib.core.effects.EffectDefinition] you wrote, or the `id` of a
    [`LastingModifier`][osrlib.crawl.dungeon.LastingModifier] in the adventure. Every member counts, a dead one and
    a companion the referee controls included. Effect kinds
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


class KeyedGroupCondition(_Model):
    """A condition that holds while a keyed area's monsters are calm toward the party, are there, or are gone.

    Use it where the adventure depends on how the party stands with the creatures of a room: a feature the creatures
    let the party work only while they're friendly, a description that changes once they've gone, or a door whose
    keeper bars it while the guards still stand. You don't have to set a flag for each way a meeting can end, because
    the session already remembers it.

    The three states, from [`GameSession.keyed_group_state`][osrlib.crawl.session.GameSession.keyed_group_state]:

    - `"calm"`: some of the monsters stand, and their stance is `indifferent` or `friendly`. While the area's encounter
      is open, it's the stance now, and it isn't calm once a battle has opened. After the encounter, it's the stance
      they were left in, as [`KeyedGroupState.stance`][osrlib.crawl.dungeon.KeyedGroupState.stance] records it.
    - `"present"`: the area isn't resolved, so its monsters are there to meet, whatever their stance. A calm group is
      present too, and so are monsters the party hasn't met.
    - `"gone"`: the area is resolved. Every monster was slain or routed, or a
      [`ResolveArea`][osrlib.crawl.commands.ResolveArea] or an
      [`EndEncounter`][osrlib.crawl.commands.EndEncounter] with `resolve_area=True` cleared it.

    An area is always either `"present"` or `"gone"`. The condition doesn't read the encounter's
    [`requires`][osrlib.crawl.dungeon.KeyedEncounter.requires], so monsters that are only away for now are still
    `"present"`.

    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] checks that the three ids name an area that has a
    keyed encounter. In a session, an area that doesn't exist or has no encounter reads as `"gone"`.

    Examples:
        ```python
        from osrlib.core.effects import EffectsLedger
        from osrlib.crawl.gates import KeyedGroupCondition, condition_holds

        friends = KeyedGroupCondition(dungeon_id="crypt", level_number=1, area_id="shrine", state="calm")
        left = {"crypt:1:shrine": "calm"}
        ledger = EffectsLedger()
        print(condition_holds(friends, members=[], flags={}, ledger=ledger, keyed_group_state=left.__getitem__))
        # True
        ```
    """

    model_config = ConfigDict(frozen=True)

    condition_type: Literal["keyed_group"] = "keyed_group"
    """The discriminator value, `keyed_group`. It appears in every document that
    includes this condition, and you never set it yourself."""
    dungeon_id: str = Field(min_length=1)
    """The id of the dungeon the area is in."""
    level_number: int = Field(ge=1)
    """The area's level in that dungeon, counting from 1."""
    area_id: str = Field(min_length=1)
    """The id of the area whose keyed encounter the condition reads, as in
    [`AreaSpec.id`][osrlib.crawl.dungeon.AreaSpec.id]. The party doesn't have to be there."""
    state: Literal["calm", "present", "gone"]
    """The state the condition holds in: `"calm"`, `"present"`, or `"gone"`."""
    negate: StrictBool = False
    """Whether the condition holds outside `state` instead of in it. A negated `"calm"` holds for monsters that are
    there in another stance and for monsters that are gone."""


class PartyCoinCondition(_Model):
    """A condition that holds when the coins the party can spend are worth at least `value_cp`.

    Use it for a door that opens only to a party with money, a beggar who approaches one that has some, or a
    description that depends on whether the party could pay. It tests and takes nothing. To charge the party, give a
    feature's use a [`price`][osrlib.crawl.dungeon.FeatureUseSpec.price].

    The condition counts the coins that a price can take: every coin of every member, living or dead, except a
    companion the referee controls, whose purse the players don't see. Gems, jewellery, and coins left in the
    dungeon don't count. A session reads the value from
    [`GameSession.spendable_coin_cp`][osrlib.crawl.session.GameSession.spendable_coin_cp].

    Examples:
        ```python
        from osrlib.core.effects import EffectsLedger
        from osrlib.crawl.gates import PartyCoinCondition, condition_holds

        fifty_gold = PartyCoinCondition(value_cp=5_000)
        print(condition_holds(fifty_gold, members=[], flags={}, ledger=EffectsLedger(), coin_cp=4_999))
        # False
        ```
    """

    model_config = ConfigDict(frozen=True)

    condition_type: Literal["party_coin"] = "party_coin"
    """The discriminator value, `party_coin`. It appears in every document that
    includes this condition, and you never set it yourself."""
    value_cp: StrictInt = Field(ge=1, le=100_000_000)
    """The smallest value that satisfies the condition, in copper pieces, from 1 to 100,000,000. A gold piece is 100
    copper pieces, so 50 gp is `5_000`."""
    negate: StrictBool = False
    """Whether the condition holds when the coins are worth less than `value_cp`, instead of when they are worth at
    least that."""


class MemberCondition(_Model):
    """A condition that holds when a living party member matches every field you set.

    Use it for a door that only a cleric opens, a hermit who speaks only to the lawful, or a line that a companion
    the adventure wrote can say. Set at least one of `class_id`, `min_level`, `alignment`, and `character_ref`. One
    member has to match all the fields you set, so `class_id="cleric"` with `min_level=5` needs a cleric of the 5th
    level, not a cleric and a 5th-level fighter. For two different members, write two conditions.

    Every kind of member counts: player characters, retainers, and companions. A dead member doesn't. A member who is
    petrified, paralysed, or asleep is alive and counts. The condition reads a companion's true class and level, even
    when the players see another class through
    [`CharacterSpec.appears_as`][osrlib.crawl.adventure.CharacterSpec.appears_as].

    With `negate=True`, the condition holds when no living member matches.

    Raises:
        ValueError: If no field is set.

    Examples:
        ```python
        from osrlib.core.alignment import Alignment
        from osrlib.core.character import CHARACTER_CREATION_STREAM, create_character
        from osrlib.core.effects import EffectsLedger
        from osrlib.core.rng import RngStreams
        from osrlib.core.ruleset import Ruleset
        from osrlib.crawl.gates import MemberCondition, condition_holds

        stream = RngStreams(master_seed=7).get(CHARACTER_CREATION_STREAM)
        osric = create_character(
            name="Osric", class_id="cleric", alignment=Alignment.LAWFUL, ruleset=Ruleset(), stream=stream
        ).character
        cleric = MemberCondition(class_id="cleric")
        print(condition_holds(cleric, members=[osric], flags={}, ledger=EffectsLedger()))
        # True
        high_priest = MemberCondition(class_id="cleric", min_level=7)
        print(condition_holds(high_priest, members=[osric], flags={}, ledger=EffectsLedger()))
        # False
        ```
    """

    model_config = ConfigDict(frozen=True)

    condition_type: Literal["member"] = "member"
    """The discriminator value, `member`. It appears in every document that
    includes this condition, and you never set it yourself."""
    class_id: str | None = Field(default=None, min_length=1)
    """The class the member has, such as `"cleric"`, or `None` for any class.
    [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports an id that isn't in
    [`load_classes`][osrlib.data.load_classes]`()`, so an adventure can't name a class your program defined."""
    min_level: StrictInt | None = Field(default=None, ge=1, le=36)
    """The lowest experience level that matches, from 1 to 36, or `None` for any level. A normal human is level 0, so
    `min_level=1` leaves them out."""
    alignment: Alignment | None = None
    """The alignment the member has, or `None` for any alignment."""
    character_ref: str | None = Field(default=None, min_length=1)
    """The id of one of the adventure's [`characters`][osrlib.crawl.adventure.Adventure.characters], to match the
    member that character became when they joined, or `None` for any member. It doesn't match before they join, after
    they leave, or once they die. `validate_adventure` reports an id the adventure doesn't define."""
    negate: StrictBool = False
    """Whether the condition holds when no living member matches, instead of when one does."""

    @model_validator(mode="after")
    def _names_something(self) -> MemberCondition:
        """A condition with no field set would hold for any living party, which is never what an author means."""
        if self.class_id is None and self.min_level is None and self.alignment is None and self.character_ref is None:
            raise ValueError("a member condition sets class_id, min_level, alignment, or character_ref")
        return self


class TrapStateCondition(_Model):
    """A condition that holds while the party knows a trap to be in a given state: found, sprung, or removed.

    Use it to change what a place reads as once its trap has gone off, with no trigger and no flag: give the area a
    [`DescriptionVariant`][osrlib.crawl.dungeon.DescriptionVariant] with this condition, and the pit reads as open from
    the moment the lid gives way.

    It reads what the party last learned about the trap, the `trap_state` the player view shows, not the trap's true
    state, so a text that depends on it never tells the players something they haven't found out. A trap that a
    referee's [`SetTrapState`][osrlib.crawl.commands.SetTrapState] disarmed or sprang before the party knew of it is in
    none of the states.

    A trap has one state at a time: a found trap that then springs is `"sprung"` and no longer `"found"`. For either
    of two states, list two of these conditions in an [`AnyOfCondition`][osrlib.crawl.gates.AnyOfCondition].

    Raises:
        ValueError: If both `area_id` and `feature_id` are set, or neither.

    Examples:
        ```python
        from osrlib.core.effects import EffectsLedger
        from osrlib.crawl.dungeon import DescriptionVariant
        from osrlib.crawl.gates import TrapStateCondition, condition_holds

        sprung = TrapStateCondition(dungeon_id="crypt", level_number=1, area_id="landing", state="sprung")
        open_pit = DescriptionVariant(condition=sprung, text="A ten-foot pit gapes where the landing was.")

        known = {"crypt:1:landing": "sprung"}
        print(condition_holds(sprung, members=[], flags={}, ledger=EffectsLedger(), known_trap_states=known))
        # True
        ```
    """

    model_config = ConfigDict(frozen=True)

    condition_type: Literal["trap_state"] = "trap_state"
    """The discriminator value, `trap_state`. It appears in every document that
    includes this condition, and you never set it yourself."""
    dungeon_id: str = Field(min_length=1)
    """The id of the dungeon the trap is in."""
    level_number: StrictInt
    """The number of the level the trap is on."""
    area_id: str | None = Field(default=None, min_length=1)
    """The id of the area whose room trap this is, or `None` for a trap on a feature. Set exactly one of `area_id` and
    `feature_id`. [`validate_adventure`][osrlib.crawl.adventure.validate_adventure] reports an area or a feature that
    doesn't exist or has no trap, and a `state` of `"found"` for a `custom` feature, whose trap nobody can find."""
    feature_id: str | None = Field(default=None, min_length=1)
    """The id of the cache or the `custom` feature whose trap this is, or `None` for an area's trap."""
    state: Literal["found", "sprung", "removed"]
    """The state that satisfies the condition: `"found"` for a trap the party has found and believes armed, `"sprung"`
    for one it has seen go off, one that [`resets`][osrlib.crawl.dungeon.TrapSpec.resets] included, and `"removed"`
    for one a thief or a referee has disarmed."""
    negate: StrictBool = False
    """Whether the condition holds while the party doesn't know the trap to be in `state`, instead of while it does. A
    trap the party knows nothing of satisfies it."""

    @property
    def trap_ref(self) -> str:
        """Return the reference of the trap, the key of its entry in `GameSession.known_trap_states`."""
        return f"{self.dungeon_id}:{self.level_number}:{self.area_id or self.feature_id}"

    @model_validator(mode="after")
    def _names_one_trap(self) -> TrapStateCondition:
        if (self.area_id is None) == (self.feature_id is None):
            raise ValueError("a trap_state condition names exactly one of area_id or feature_id")
        return self


SingleConditionSpec = Annotated[
    HasItemCondition
    | FlagEqualsCondition
    | EffectActiveCondition
    | FlagAtLeastCondition
    | TimeOfDayCondition
    | KeyedGroupCondition
    | PartyCoinCondition
    | MemberCondition
    | TrapStateCondition,
    Field(discriminator="condition_type"),
]
"""Every condition except [`AnyOfCondition`][osrlib.crawl.gates.AnyOfCondition], discriminated on `condition_type`.

These are the conditions an `AnyOfCondition` can list, because one list of alternatives can't contain another."""


class AnyOfCondition(_Model):
    """A condition that holds when at least one of its `conditions` holds.

    A gate, a trigger, a quest clause, and a `shown_when` need every condition in their list to hold. Put an
    `AnyOfCondition` in that list to write "or": "it's night, and the party has either the badge or the password".

    With `negate=True`, the condition holds when none of its conditions holds. Each of the conditions can have a
    `negate` of its own. A `has_item` condition here can't set `consumes=True`, because the session couldn't tell
    which alternative the party meant to pay.

    Raises:
        ValueError: If `conditions` is empty, contains another `AnyOfCondition`, or contains a `has_item` condition
            with `consumes=True`.

    Examples:
        ```python
        from osrlib.core.effects import EffectsLedger
        from osrlib.crawl.gates import AnyOfCondition, FlagEqualsCondition, HasItemCondition, condition_holds

        trusted = AnyOfCondition(
            conditions=(HasItemCondition(item_id="holy_symbol"), FlagEqualsCondition(key="password", value=True))
        )
        print(condition_holds(trusted, members=[], flags={"password": True}, ledger=EffectsLedger()))
        # True
        print(condition_holds(trusted, members=[], flags={}, ledger=EffectsLedger()))
        # False
        ```
    """

    model_config = ConfigDict(frozen=True)

    condition_type: Literal["any_of"] = "any_of"
    """The discriminator value, `any_of`. It appears in every document that
    includes this condition, and you never set it yourself."""
    conditions: tuple[SingleConditionSpec, ...] = Field(min_length=1)
    """The alternatives, at least one. Each is any condition except another `AnyOfCondition`."""
    negate: StrictBool = False
    """Whether the condition holds when none of `conditions` holds, instead of when at least one does."""

    @model_validator(mode="after")
    def _alternatives_take_no_toll(self) -> AnyOfCondition:
        if any(_consumes(condition) for condition in self.conditions):
            raise ValueError("a condition in an any_of list cannot consume its item")
        return self


ConditionSpec = Annotated[
    HasItemCondition
    | FlagEqualsCondition
    | EffectActiveCondition
    | FlagAtLeastCondition
    | TimeOfDayCondition
    | KeyedGroupCondition
    | PartyCoinCondition
    | MemberCondition
    | TrapStateCondition
    | AnyOfCondition,
    Field(discriminator="condition_type"),
]
"""The condition union, discriminated on `condition_type`.

Its members are [`HasItemCondition`][osrlib.crawl.gates.HasItemCondition]
(`has_item`), [`FlagEqualsCondition`][osrlib.crawl.gates.FlagEqualsCondition]
(`flag_equals`),
[`EffectActiveCondition`][osrlib.crawl.gates.EffectActiveCondition] (`effect_active`),
[`FlagAtLeastCondition`][osrlib.crawl.gates.FlagAtLeastCondition] (`flag_at_least`),
[`TimeOfDayCondition`][osrlib.crawl.gates.TimeOfDayCondition] (`time_of_day`),
[`KeyedGroupCondition`][osrlib.crawl.gates.KeyedGroupCondition] (`keyed_group`),
[`PartyCoinCondition`][osrlib.crawl.gates.PartyCoinCondition] (`party_coin`),
[`MemberCondition`][osrlib.crawl.gates.MemberCondition] (`member`),
[`TrapStateCondition`][osrlib.crawl.gates.TrapStateCondition] (`trap_state`), and
[`AnyOfCondition`][osrlib.crawl.gates.AnyOfCondition] (`any_of`).
Annotate a field with this alias when you write your own model that contains authored
conditions. Pydantic then picks the member from the `condition_type` value in the
document. The `condition_type` values are part of the document format, so a later release can
add a member but doesn't rename one within a schema version.

Conditions appear in the `condition` or `conditions` of a [`GateSpec`][osrlib.crawl.gates.GateSpec], the
`shown_when` of a [`FeatureSpec`][osrlib.crawl.dungeon.FeatureSpec] or a
[`FeatureUseSpec`][osrlib.crawl.dungeon.FeatureUseSpec], the
`conditions` of a [`TriggerSpec`][osrlib.crawl.triggers.TriggerSpec], the `conditions`
of a quest's [`TriggerClause`][osrlib.crawl.quests.TriggerClause], the `requires` of a
[`KeyedEncounter`][osrlib.crawl.dungeon.KeyedEncounter], the `requires` of a
[`WanderingRow`][osrlib.crawl.dungeon.WanderingRow], and the `condition` of a
[`DescriptionVariant`][osrlib.crawl.dungeon.DescriptionVariant]. The engine evaluates all
of them with [`condition_holds`][osrlib.crawl.gates.condition_holds]."""


class GateSpec(_Model):
    """The conditions the party has to meet to get through, with the authored text for both outcomes.

    Write one condition in `condition`, or several in `conditions`, where every one has to hold. Set exactly one of
    the two.

    Put one in the `requires` field of a
    [`DoorSpec`][osrlib.crawl.dungeon.DoorSpec], a
    [`TransitionSpec`][osrlib.crawl.dungeon.TransitionSpec], or a feature's
    [`FeatureUseSpec`][osrlib.crawl.dungeon.FeatureUseSpec] when you build the dungeon.
    The engine checks it every time the party tries that door, stair, passage, or feature. When a
    condition fails, the session rejects the attempt and puts the `refusal` text in the
    rejection's `refusal` parameter. A refused attempt costs the party nothing: no dice, no
    game time, no item, and no change to the door. On a successful attempt, the command's
    event contains the `success` text in its `narrative`.

    The engine checks a door's gate only when the party opens or forces the door. If you
    open a gated door with [`SetDoorState`][osrlib.crawl.commands.SetDoorState], the party
    walks through it freely until the door closes again.

    Raises:
        ValueError: If both `condition` and `conditions` are set, or neither, or if two conditions with
            `consumes=True` name the same item.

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

    condition: ConditionSpec | None = None
    """The condition the party has to meet, for a gate with only one, or `None` when `conditions` lists them. The
    engine evaluates it against the session at the moment of each attempt."""
    narrative: NarrativeBlock | None = None
    """The authored text for both outcomes. osrlib reads two fields of a gate's block,
    `refusal` and `success`, and ignores the rest. With `None`, the gate has no text, and
    the rejection has no `refusal` parameter."""
    conditions: tuple[ConditionSpec, ...] = ()
    """The conditions the party has to meet, every one of them, for a gate with several, or an empty tuple when
    `condition` has the only one. For "either of these", list one
    [`AnyOfCondition`][osrlib.crawl.gates.AnyOfCondition]. Each `has_item` condition with `consumes=True` is a toll,
    and on a successful attempt the session takes them all, in this order. A refused attempt takes none."""

    @property
    def all_conditions(self) -> tuple[ConditionSpec, ...]:
        """Return every condition the gate requires, whichever of `condition` and `conditions` has them.

        Read this instead of the two fields when your code lists or evaluates a gate's conditions.
        """
        return self.conditions if self.condition is None else (self.condition,)

    @model_validator(mode="after")
    def _one_spelling(self) -> GateSpec:
        if (self.condition is None) == (not self.conditions):
            raise ValueError("a gate sets exactly one of condition or conditions")
        tolls = _toll_item_ids(self.conditions)
        if len(set(tolls)) != len(tolls):
            raise ValueError("a gate's conditions consume the same item twice")
        return self


def _consumes(condition: ConditionSpec) -> bool:
    """Whether a condition takes the item it tests."""
    return isinstance(condition, HasItemCondition) and condition.consumes


def _lasting_modifier_kind(modifier_id: str) -> str:
    """The effect kind the ledger holds a `LastingModifier` under."""
    return _LASTING_MODIFIER_PREFIX + modifier_id


def _toll_item_ids(conditions: Iterable[ConditionSpec]) -> list[str]:
    """The item each condition with `consumes=True` takes, in the order of the conditions."""
    return [
        condition.item_id for condition in conditions if isinstance(condition, HasItemCondition) and condition.consumes
    ]


def _leaf_conditions(conditions: Iterable[ConditionSpec]) -> Iterator[tuple[SingleConditionSpec, bool]]:
    """Yield each single condition in a list, the members of an `any_of` included, and whether it counts as negated.

    A condition counts as negated when its own `negate` and the `negate` of the `any_of` around it differ, so a
    negated condition inside a negated list wants what the condition tests to be true.
    """
    for condition in conditions:
        if isinstance(condition, AnyOfCondition):
            for member in condition.conditions:
                yield member, member.negate != condition.negate
        else:
            yield condition, condition.negate


def condition_holds(
    condition: ConditionSpec,
    *,
    members: Sequence[Character],
    flags: Mapping[str, str | int | bool],
    ledger: EffectsLedger,
    daytime: bool | None = None,
    valuable_ids: Set[str] = frozenset(),
    coin_cp: int | None = None,
    joined_characters: Mapping[str, str] | None = None,
    keyed_group_state: Callable[[str], str] | None = None,
    known_trap_states: Mapping[str, str] | None = None,
) -> bool:
    """Evaluate one condition against live session state.

    The engine uses this function for every authored condition: a gate on a door, a stair,
    a passage, or a feature's use, the conditions of a [`TriggerSpec`][osrlib.crawl.triggers.TriggerSpec],
    the conditions of a quest's [`TriggerClause`][osrlib.crawl.quests.TriggerClause], and a `shown_when`.
    You rarely call it yourself. The session calls it when the party attempts a gated
    door, transition, or feature, and the [`Interpreter`][osrlib.crawl.interpreter.Interpreter] calls
    it when an event matches a trigger or a clause. Call it directly when your own listener
    has to check a condition the way the engine does, or when a test checks an authored
    document against a session.

    The call draws no dice, advances no clock, and changes nothing. It searches the party
    in marching order and each inventory in order, so the same state always gives the same
    answer. It checks every party member, living or dead, because the party carries its
    dead and their packs. Only a [`MemberCondition`][osrlib.crawl.gates.MemberCondition] passes over the dead. When the
    condition has `negate=True`, the function returns the opposite of what it would return for the same condition
    without it.

    Args:
        condition: The condition to evaluate, one member of
            [`ConditionSpec`][osrlib.crawl.gates.ConditionSpec].
        members: The party, in marching order, from `session.party.members`.
        flags: The session flag store, from `session.flags`.
        ledger: The session's effects ledger, from `session.ledger`.
        daytime: Whether it's day, from `session.daytime`. Only a
            [`TimeOfDayCondition`][osrlib.crawl.gates.TimeOfDayCondition] reads it, and the other conditions
            accept `None`, the default.
        valuable_ids: The adventure's authored valuable ids, from
            [`GameSession.valuable_ids`][osrlib.crawl.session.GameSession.valuable_ids]. A
            [`HasItemCondition`][osrlib.crawl.gates.HasItemCondition] whose `item_id` is one of them looks only at the
            members' valuables, so an item with the same catalog id, such as gear another adventure bundled, never
            satisfies it. Pass the session's set to answer as the engine does. The default, an empty set, matches a
            valuable's authored id and an item's catalog id alike.
        coin_cp: The value of the coins the party can spend, in copper pieces, from
            [`GameSession.spendable_coin_cp`][osrlib.crawl.session.GameSession.spendable_coin_cp]. Only a
            [`PartyCoinCondition`][osrlib.crawl.gates.PartyCoinCondition] reads it, and the other conditions accept
            `None`, the default.
        joined_characters: The member id of each of the adventure's characters who has joined, from
            [`GameSession.joined_characters`][osrlib.crawl.session.GameSession.joined_characters]. Only a
            `MemberCondition` with a `character_ref` reads it, and the other conditions accept `None`, the default.
        keyed_group_state: A function that takes an area reference, `"<dungeon>:<level>:<area>"`, and returns
            `"calm"`, `"present"`, or `"gone"`, from
            [`GameSession.keyed_group_state`][osrlib.crawl.session.GameSession.keyed_group_state]. Only a
            [`KeyedGroupCondition`][osrlib.crawl.gates.KeyedGroupCondition] calls it, and the other conditions accept
            `None`, the default.
        known_trap_states: What the party knows of each trap it knows, from
            [`GameSession.known_trap_states`][osrlib.crawl.session.GameSession.known_trap_states]. Only a
            [`TrapStateCondition`][osrlib.crawl.gates.TrapStateCondition] reads it, and the other conditions accept
            `None`, the default.

    Returns:
        True when the condition holds right now.

    Raises:
        ValueError: If `condition`, or a condition an `AnyOfCondition` lists, needs an argument that is `None`:
            `daytime` for a `TimeOfDayCondition`, `coin_cp` for a `PartyCoinCondition`, `keyed_group_state` for a
            `KeyedGroupCondition`, `joined_characters` for a `MemberCondition` with a `character_ref`, or
            `known_trap_states` for a `TrapStateCondition`.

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
    if isinstance(condition, AnyOfCondition):
        # Every alternative is evaluated, so a missing argument raises whichever alternative holds.
        answers = [
            condition_holds(
                alternative,
                members=members,
                flags=flags,
                ledger=ledger,
                daytime=daytime,
                valuable_ids=valuable_ids,
                coin_cp=coin_cp,
                joined_characters=joined_characters,
                keyed_group_state=keyed_group_state,
                known_trap_states=known_trap_states,
            )
            for alternative in condition.conditions
        ]
        return any(answers) != condition.negate
    if isinstance(condition, TimeOfDayCondition):
        if daytime is None:
            raise ValueError("a time_of_day condition needs daytime, from session.daytime")
        return ((condition.period == "day") == daytime) != condition.negate
    if isinstance(condition, KeyedGroupCondition):
        if keyed_group_state is None:
            raise ValueError("a keyed_group condition needs keyed_group_state, from session.keyed_group_state")
        found = keyed_group_state(f"{condition.dungeon_id}:{condition.level_number}:{condition.area_id}")
        # Calm monsters are there, so they satisfy `present` as well.
        return (found == condition.state or (condition.state == "present" and found == "calm")) != condition.negate
    if isinstance(condition, PartyCoinCondition):
        if coin_cp is None:
            raise ValueError("a party_coin condition needs coin_cp, from session.spendable_coin_cp")
        return (coin_cp >= condition.value_cp) != condition.negate
    if isinstance(condition, MemberCondition):
        if condition.character_ref is not None and joined_characters is None:
            raise ValueError("a member condition with a character_ref needs joined_characters, from the session")
        return any(_member_matches(member, condition, joined_characters) for member in members) != condition.negate
    if isinstance(condition, TrapStateCondition):
        if known_trap_states is None:
            raise ValueError("a trap_state condition needs known_trap_states, from session.known_trap_states")
        return (known_trap_states.get(condition.trap_ref) == condition.state) != condition.negate
    holds = _holds_unnegated(condition, members=members, flags=flags, ledger=ledger, valuable_ids=valuable_ids)
    return holds != condition.negate


def _member_matches(member: Character, condition: MemberCondition, joined_characters: Mapping[str, str] | None) -> bool:
    """Whether one member is alive and matches every field the condition sets."""
    return (
        not has_condition(member, Condition.DEAD)
        and (condition.class_id is None or member.class_id == condition.class_id)
        and (condition.min_level is None or member.level >= condition.min_level)
        and (condition.alignment is None or member.alignment is condition.alignment)
        and (
            condition.character_ref is None
            or (joined_characters is not None and joined_characters.get(condition.character_ref) == member.id)
        )
    )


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
    # A lasting modifier's effect has a kind in a namespace of its own, so an id an author picks never collides with a
    # kind the engine reads, such as `light`.
    kinds = (condition.kind, _lasting_modifier_kind(condition.kind))
    return any(member.id is not None and ledger.active_on(member.id, kind) for member in members for kind in kinds)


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
        valuable_ids: The adventure's authored valuable ids, from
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

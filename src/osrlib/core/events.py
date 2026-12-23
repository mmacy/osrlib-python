"""Read what the rules did: the event base class and the events the core rules report.

osrlib's rules functions report what happened as events, and never print anything. An event is a frozen record of one
thing the rules did, like an attack roll or a creature's death. This module defines the base class every event shares,
and the events of the core rules: combat, effects, magic, and retainers. You get events from the rules functions, and
you rarely construct one yourself. [`resolve_attack`][osrlib.core.combat.resolve_attack], for example, returns its
events in the `events` field of its result, and
[`EffectsLedger.advance`][osrlib.core.effects.EffectsLedger.advance] returns a list.
You decide what to do with them. [`osrlib.crawl.events`][osrlib.crawl.events] defines the events of a crawl on the
same base class.

The members, in the order you use them:

- [`Event`][osrlib.core.events.Event] is the base class. Annotate with it, and read `code` and `visibility` on
  any event.
- [`Visibility`][osrlib.core.events.Visibility] has the values for who may see an event: the players, or only the
  referee.
- [`parse_event`][osrlib.core.events.parse_event] turns a stored event back into its class.
  [`parse_any_event`][osrlib.crawl.events.parse_any_event] does the same for a log that also has crawl events.
- [`KernelEvent`][osrlib.core.events.KernelEvent] is the union of the core rules' event classes, for
  annotations and pydantic validation, and
  [`KERNEL_EVENT_CLASSES`][osrlib.core.events.KERNEL_EVENT_CLASSES] is the same classes as a tuple.
- The remaining classes are the events themselves, one for each kind of thing the rules do.

Every event has structured fields and a message code, never a sentence. A code is a lowercase string of two or
more parts separated by dots, like `combat.attack.hit`, and it identifies the outcome. Turn one into English with
[`format_message`][osrlib.messages.format_message], write your own formatter, or pass the fields to a narrator.

Every event has a visibility, because in B/X the referee makes some rolls out of the players' sight. Monster hit
points and morale rolls are for the referee only. Filter on [`Visibility`][osrlib.core.events.Visibility] before you
show a log to a player, or let [`GameSession.view`][osrlib.crawl.session.GameSession.view] do it for you. A player
event can also carry an id that the players haven't been shown, such as the true template in a turning outcome, so
in a session, send the players the copy that [`player_copy`][osrlib.crawl.events.player_copy] returns.

The events can gain fields and types without breaking your program. Within a `schema_version`, the version stamp
of the saved format, events only gain fields and types. osrlib ignores an unknown field rather than rejecting it,
and `parse_event` returns `None` for an `event_type` your version of osrlib doesn't define. Write your program to
skip what it doesn't recognize, and it can read a log from a newer release.

Each class has an `event_type`, a fixed string that identifies the class in a serialized event. Tell the classes
apart by `event_type`, not by `code`: the code identifies the outcome, and one class can have codes for several
outcomes.

Typical usage:

```python
from osrlib.core.events import DamageDealtEvent, MoraleCheckedEvent, Visibility, parse_event
from osrlib.messages import format_message

# Built by hand here; in a program, these come back from a rules call.
log = [
    DamageDealtEvent(target_id="monster-0001", attacker_id="hild", amount=5, rolls=(5,)),
    MoraleCheckedEvent(code="combat.morale.held", subject="goblins", score=8, roll=6),
]

# The players see their own half of it.
player_lines = [format_message(event) for event in log if event.visibility is Visibility.PLAYER]
assert player_lines == ["monster-0001 takes 5 damage from hild."]

# And the whole log round-trips through JSON and back.
restored = [parse_event(event.model_dump(mode="json")) for event in log]
assert restored == log
```
"""

import re
from collections.abc import Iterable, Mapping
from functools import cache
from typing import Annotated, ClassVar, Literal

from pydantic import (
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    ValidationError,
    field_validator,
    model_serializer,
    model_validator,
)

from osrlib._parsing import _costly_keys_problem, _parse_problems
from osrlib.core._descriptions import _StrEnum
from osrlib.core.frozen import FrozenMap, _Model

__all__ = [
    "AttackRolledEvent",
    "ConditionGainedEvent",
    "ConditionRemovedEvent",
    "DamageAbsorbedEvent",
    "DamageDealtEvent",
    "DeathEvent",
    "DeclarationFizzledEvent",
    "EffectAttachedEvent",
    "EffectExpiredEvent",
    "EffectReleasedEvent",
    "EffectTickedEvent",
    "EquipmentDestroyedEvent",
    "Event",
    "FixedInitiative",
    "HealingAppliedEvent",
    "HiringReactionRolledEvent",
    "HitPointsReportedEvent",
    "InitiativeRoll",
    "InitiativeRolledEvent",
    "KERNEL_EVENT_CLASSES",
    "KernelEvent",
    "LevelDrainedEvent",
    "LoyaltyCheckedEvent",
    "MagicDispelledEvent",
    "MirrorImageDestroyedEvent",
    "MonsterRevivedEvent",
    "MoraleCheckedEvent",
    "PreparedSpell",
    "ReactionRolledEvent",
    "SavingThrowRolledEvent",
    "SpellBookUpdatedEvent",
    "SpellCastEvent",
    "SpellDisruptedEvent",
    "SpellForgottenEvent",
    "SpellsMemorizedEvent",
    "TargetsSelectedEvent",
    "TurningTypeOutcome",
    "UndeadTurnedEvent",
    "Visibility",
    "parse_event",
]

_CODE_PATTERN = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+")


class Visibility(_StrEnum):
    """Who may see an event: the players, or only the referee.

    Every event has one of these values, because in B/X the referee makes some rolls behind a screen. Filter
    a log on it before you show anything to a player, or call
    [`GameSession.view`][osrlib.crawl.session.GameSession.view], which builds the players' view and the referee's
    view for you. A narrator that plays the referee reads every event.

    A serialized event contains the lowercase value. The values stay fixed within a `schema_version`, the version
    stamp of the saved format.

    Examples:
        ```python
        from osrlib.core.events import DamageDealtEvent, HitPointsReportedEvent, Visibility

        log = [
            DamageDealtEvent(target_id="monster-0001", amount=5),
            HitPointsReportedEvent(target_id="monster-0001", current_hp=2, max_hp=7),
        ]
        shown = [event.code for event in log if event.visibility is Visibility.PLAYER]
        assert shown == ["combat.damage.dealt"]  # the goblin's remaining hit points stay hidden
        ```
    """

    PLAYER = "player"
    """Anyone may see it. These events are what the players see happen in the game: a hit, a spell, a door
    opening."""

    REFEREE = "referee"
    """Only the referee may see it. These events have the numbers that only the referee sees in B/X, like
    monster hit points and morale, reaction, surprise, and detection rolls, and a retainer's hiring and loyalty
    rolls. An effects ledger's records of its effects are referee events too."""


def _without_false_flags(dumped, flags: tuple[str, ...], event: object):
    """Drop each of `flags` that is false from an event's dump, so the event serializes as it did before the flag.

    A wrap serializer passes its handler's result, which is a `dict` in every mode pydantic dumps an event in.
    """
    for flag in flags:
        if not getattr(event, flag):
            dumped.pop(flag, None)
    return dumped


class Event(_Model):
    """The base class of every osrlib event: a frozen record of one thing the rules did.

    Use it as the type you annotate with, as in `list[Event]`. The two fields declared here are the two you can
    read on any event: `code`, which identifies what happened, and `visibility`, which is who may see it. The
    other fields are on each subclass. Check `event_type` or use `isinstance` to find out which subclass you have.

    Subclass it to add events of your own, for rules osrlib doesn't cover. Give the subclass structured fields
    only, report each outcome as a code rather than a sentence, and give it an `event_type` that differs from every
    osrlib event's. [`parse_event`][osrlib.core.events.parse_event] reads only osrlib's events and returns `None` for
    yours, so read yours back with your class's `model_validate`. Defining a subclass that turns off `frozen`, or
    sets `extra` to anything but `"ignore"`, raises `TypeError`. Either one would break two promises osrlib
    makes about every event: the event never changes, and osrlib ignores its unknown fields.

    Events never change once made, so you can keep a list of them as a log and read it at any time.

    Examples:
        ```python
        from pydantic import ValidationError

        from osrlib.core.events import DamageDealtEvent

        event = DamageDealtEvent(target_id="monster-0001", amount=5)
        assert event.code == "combat.damage.dealt"

        # A code the class doesn't declare is refused.
        try:
            DamageDealtEvent(code="combat.damage.absorbed", target_id="monster-0001", amount=5)
        except ValidationError as error:
            assert "combat.damage.dealt" in str(error)
        ```
    """

    model_config = ConfigDict(frozen=True, extra="ignore")

    allowed_codes: ClassVar[frozenset[str]] = frozenset()
    """The codes a subclass may use. Building an event with any other code raises a pydantic `ValidationError`.

    It's empty on the base class, which accepts any code in the right format. Read it to find out which codes a
    class accepts. Set it on your own subclass to get the same check."""

    code: str
    """What happened, like `combat.attack.hit`: two or more lowercase parts separated by dots. The first part is
    the area of the rules the event comes from, like `combat` or `magic`.

    Branch on it, and pass the event to [`format_message`][osrlib.messages.format_message] to turn it into English.
    Building an event with a code in any other format raises a pydantic `ValidationError`."""

    visibility: Visibility
    """Who may see the event. Filter on it before you show a log to a player."""

    @classmethod
    def __pydantic_init_subclass__(cls, **kwargs: object) -> None:
        """Reject a subclass whose `model_config` isn't frozen or doesn't ignore unknown fields."""
        super().__pydantic_init_subclass__(**kwargs)
        if cls.model_config.get("extra") != "ignore":
            raise TypeError(
                f"{cls.__name__} must keep extra='ignore': consumers ignore unknown fields, "
                "and the event schema grows additively within a schema_version"
            )
        if not cls.model_config.get("frozen"):
            raise TypeError(f"{cls.__name__} must stay frozen: events are immutable records of what happened")

    @field_validator("code")
    @classmethod
    def _code_must_be_dotted_snake_case(cls, value: str) -> str:
        if _CODE_PATTERN.fullmatch(value) is None:
            raise ValueError(
                "event code must be two or more dot-separated snake_case segments "
                f"(like 'combat.attack.hit'), got {value!r}"
            )
        return value

    @model_validator(mode="after")
    def _code_within_declared_set(self) -> Event:
        if self.allowed_codes and self.code not in self.allowed_codes:
            raise ValueError(f"{type(self).__name__} emits {sorted(self.allowed_codes)}, got {self.code!r}")
        return self


class InitiativeRoll(_Model):
    """One initiative roll on an [`InitiativeRolledEvent`][osrlib.core.events.InitiativeRolledEvent].

    Read these from the event's `entries` to show what each side or combatant rolled. Check the event's
    `mode` to know which: a side under side initiative, a combatant under individual initiative.
    """

    model_config = ConfigDict(frozen=True)

    key: str
    """Who rolled: a side's name under side initiative, or a combatant's entity id under individual
    initiative."""

    rolls: tuple[int, ...]
    """Every d6 rolled for this side or combatant, in the order rolled. More than one entry means there was a tie,
    and the later entries are the rolls that broke it.

    Under side initiative, a tied side rolls again, and the last entry is the one its total comes from. Under
    individual initiative, the first entry is the one the total comes from, and the later entries are the
    combatant's rolls in a roll-off among the combatants it tied with, which order only them."""

    modifier: int = 0
    """The modifier added to the roll the total comes from. It's 0 under side initiative. Under individual
    initiative, a character's comes from its DEX and class, through
    [`participant_modifier`][osrlib.core.combat.participant_modifier], and a monster's is the one you chose. A
    roll-off roll has no modifier."""

    total: int
    """The roll plus the modifier: the last roll under side initiative, and the first roll under individual
    initiative. `roll_initiative` sorts the acting order on this total, highest first. Under individual
    initiative, two combatants can have the same total, and the roll-off in `rolls` decided which acts first, as
    the event's `order` shows."""


class FixedInitiative(_Model):
    """A combatant on an [`InitiativeRolledEvent`][osrlib.core.events.InitiativeRolledEvent] whose place needs no roll.

    The SRD gives some monsters a fixed place in the order. The zombie's entry says "Initiative: Always lose (no
    roll).", and the pit viper's says "Always gains initiative (no roll), due to special senses." Read these from the
    event's `fixed` to show who acts first or last without a die.
    """

    model_config = ConfigDict(frozen=True)

    key: str
    """The combatant's key, the same key that appears in the event's `order`. In a session's battle it's a group
    id."""

    place: Literal["first", "last"]
    """`"first"` when the combatant acts before every combatant that rolled, and `"last"` when it acts after them.
    A slow combatant still acts after every combatant that isn't slow."""


class InitiativeRolledEvent(Event):
    """Who acts first this round, and what everyone rolled to get there.

    [`roll_initiative`][osrlib.core.combat.roll_initiative] reports one of these each time it's called, which is
    at the start of each combat round. Read `order` to know who acts next, and `entries` to show the dice.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"combat.initiative.rolled"})
    """The only code this event uses."""

    event_type: Literal["initiative_rolled"] = "initiative_rolled"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "combat.initiative.rolled"
    """Fixed at `combat.initiative.rolled`."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: everyone at the table can see the order of play."""

    mode: Literal["side", "individual"]
    """How initiative was rolled: `"side"` when each side rolled once for all its members, `"individual"` when
    each combatant rolled for itself."""

    entries: tuple[InitiativeRoll, ...]
    """One [`InitiativeRoll`][osrlib.core.events.InitiativeRoll] for each side, or for each combatant under
    individual initiative. They're in the order `roll_initiative` received them, not the order they act. Under
    individual initiative, two entries can have the same total, and `order` says which acted first."""

    order: tuple[str, ...]
    """Every combatant's key, usually its entity id, in the order they act this round, first to last."""

    fixed: tuple[FixedInitiative, ...] = ()
    """One [`FixedInitiative`][osrlib.core.events.FixedInitiative] for each combatant whose place needed no roll, in
    the order `roll_initiative` received them. Such a combatant has no entry in `entries`, and its side's roll, if
    the side rolled, doesn't move it. Empty when everyone rolled, and in an event recorded by osrlib 2.17.0 or
    earlier."""


class AttackRolledEvent(Event):
    """One attack roll and everything that went into it.

    [`attack_roll`][osrlib.core.combat.attack_roll] reports one of these for every attack, and
    [`resolve_attack`][osrlib.core.combat.resolve_attack] reports it before the damage that follows. Read `code`
    for the outcome, and the number fields to show the arithmetic.

    An automatic hit has no roll. A melee attack hits a paralysed, sleeping, or petrified defender automatically, and
    any attack hits a monster with no armour class, like green slime. On an automatic hit, `roll`, `total`,
    `required`, and `defender_ac` are `None`.

    A blow that lands and does nothing, because the target can't be harmed by what hit it, is still a hit here: the
    [`DamageAbsorbedEvent`][osrlib.core.events.DamageAbsorbedEvent] with the code `combat.damage.absorbed` that
    follows reports that it did nothing.

    A [`GameSession`][osrlib.crawl.session.GameSession] marks an attack by or on a companion the referee controls,
    whose sheet the players don't see, with `attacker_sheet_hidden` or `defender_sheet_hidden`. The players' copy
    from [`player_copy`][osrlib.crawl.events.player_copy] then leaves out the numbers that state that sheet, and
    keeps the roll, the outcome, and the damage that follows.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {"combat.attack.hit", "combat.attack.missed", "combat.attack.auto_hit"}
    )
    """The three outcomes: `combat.attack.hit`, `combat.attack.missed`, and `combat.attack.auto_hit` for an
    automatic hit."""

    event_type: Literal["attack_rolled"] = "attack_rolled"
    """The fixed string that identifies this event class in a serialized event."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: attack rolls happen in the open."""

    attacker_id: str
    """The entity id of whoever attacked."""

    defender_id: str
    """The entity id of whoever was attacked."""

    attack_name: str
    """The name of what the attacker used: a weapon, a gear item, a magic item, or a monster's attack. It's
    `"unarmed"` for an unarmed attack, and `"improvised"` for an attack with a gear item's combat stats alone. In a
    session, an NPC adventurer's unidentified magic weapon is named by the mundane weapon underneath, such as
    `"Sword"`, because the players never identify an NPC's items."""

    roll: int | None = None
    """The d20 as it landed, before modifiers. `None` on an automatic hit."""

    modifier: int | None = 0
    """The sum of everything added to the roll, like STR, range, magic, spells, and your situational modifier. It
    can be negative. `None` only in the players' copy of an attack with `attacker_sheet_hidden`, because the
    attacker's Strength and magic are on a sheet the players don't see."""

    total: int | None = None
    """The roll plus the modifier, which is the number compared with `required`. `None` on an automatic hit, and in
    the players' copy of an attack with `attacker_sheet_hidden`, where it would state the modifier."""

    required: int | None = None
    """The total the attacker needed to hit, from its THAC0 and the defender's armour class. `None` on an
    automatic hit, and in the players' copy of an attack with `attacker_sheet_hidden` or `defender_sheet_hidden`,
    where it would state the companion's level or armour class."""

    defender_ac: int | None = None
    """The defender's armour class as the roll used it, after its shield, spells, and the situation. `None` on
    an automatic hit, and in the players' copy of an attack with `defender_sheet_hidden`."""

    attacker_sheet_hidden: bool = False
    """True when the attacker is a companion the referee controls, whose sheet the players don't see.

    A [`GameSession`][osrlib.crawl.session.GameSession] sets it as it reports the attack, and the players' copy keeps
    it, so a client can tell an attack whose numbers it isn't given from an automatic hit. The copy has `None` in
    `modifier`, `total`, and `required`. The serialized event has the key only when it's true, so an event of any
    other attack serializes as it did before the field existed."""

    defender_sheet_hidden: bool = False
    """True when the defender is a companion the referee controls, whose sheet the players don't see.

    A [`GameSession`][osrlib.crawl.session.GameSession] sets it as it reports the attack, and the players' copy keeps
    it. The copy has `None` in `defender_ac` and `required`. The serialized event has the key only when it's true."""

    natural: int | None = None
    """1 or 20 when the d20 alone decided the outcome, and `None` otherwise.

    A natural 20 always hits and a natural 1 always misses. This field is set only when that rule changed the
    outcome: a 20 whose total was below `required`, or a 1 whose total reached it."""

    back_stab: bool = False
    """True when the attack was a thief's back-stab, so your game can say so.

    [`attack_roll`][osrlib.core.combat.attack_roll] sets it when the attack's
    [`AttackContext`][osrlib.core.combat.AttackContext] sets both `behind_target` and `target_unaware`, and the
    attacker's class has the `back_stab` ability. The back-stab's bonus to hit is part of `modifier`, and the damage
    that follows is doubled. It's true on an automatic hit too, because the damage still doubles. A
    [`GameSession`][osrlib.crawl.session.GameSession] makes that attack for a member who declares
    [`BattleDeclaration.back_stab`][osrlib.crawl.commands.BattleDeclaration.back_stab]."""

    missile: bool = False
    """True when the attack was a shot, a thrown weapon, a thrown flask, or a monster's missile attack, and False for
    a blow in melee.

    [`attack_roll`][osrlib.core.combat.attack_roll] sets it from the same decision that gives the attack its range
    modifier and spares a helpless defender the automatic hit, so it never disagrees with how the attack was
    resolved. A party member's or an NPC adventurer's attack with a missile weapon, and a melee-and-missile weapon
    thrown past 5', are missiles. A monster's attack is a missile when it has a
    [`range_feet`][osrlib.core.monsters.MonsterAttack.range_feet], such as a giant's boulder or a manticore's tail
    spike, and is made past 5', or when its
    [`AttackContext.monster_missile`][osrlib.core.combat.AttackContext.monster_missile] is set.
    Read it to word the attack as a throw or a shot rather than a swing."""

    defender_retreating: bool = False
    """True when the defender was retreating, so your game can word the attack as a blow at a combatant who turned to
    run.

    [`attack_roll`][osrlib.core.combat.attack_roll] sets it from the attack's
    [`AttackContext.defender_retreating`][osrlib.core.combat.AttackContext.defender_retreating], the same fact that
    gives the attack its +2. On a rolled attack the +2 is part of `modifier`, and `defender_ac` doesn't count the
    defender's shield. It's true on an automatic hit too, which has no roll for the +2 to change.

    A [`GameSession`][osrlib.crawl.session.GameSession] sets the context's flag, and so this field, on the attacks
    that `AttackContext.defender_retreating` lists: a party member's attack on a monster group that runs, because it
    failed morale or because its living monsters are all turned or afraid, and a monster's or an NPC adventurer's
    attack on a member who declared a retreat that round. A member who stood within 5' of a group when the round was
    accepted still strikes it after it runs. When the group acts first, its
    [`GroupMovedEvent`][osrlib.crawl.events.GroupMovedEvent] comes before this event, because the session reports
    events in the order it resolves them. The group might be 70' away by the time the event arrives, so word the
    attack as a blow struck as the group turned to run, such as "As the goblin turns to run, Flarg strikes it",
    rather than as a sword stroke at the distance the group now stands."""

    @model_serializer(mode="wrap")
    def _omit_open_sheets(self, handler: SerializerFunctionWrapHandler):
        # An attack with no companion of the referee's in it serializes as it did before the two flags existed, so
        # event logs and golden files don't change. No return annotation, as `XpAwardedEvent`'s serializer explains.
        return _without_false_flags(handler(self), ("attacker_sheet_hidden", "defender_sheet_hidden"), self)


class DamageDealtEvent(Event):
    """Damage dealt to a creature.

    [`deal_damage`][osrlib.core.combat.deal_damage] reports one of these each time it deals damage, whether the
    damage came from a weapon, a spell, or an effect like burning oil.

    It reports how much damage was dealt and never how many hit points the target has left, because in B/X only
    the referee sees monster hit points. The hit points left are in the
    [`HitPointsReportedEvent`][osrlib.core.events.HitPointsReportedEvent] that follows it. Only the referee sees
    that event, except that a [`GameSession`][osrlib.crawl.session.GameSession] shows the players the ones about
    party members whose hit points the player's view states, which is every member but a companion the referee
    controls.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"combat.damage.dealt"})
    """The only code this event uses."""

    event_type: Literal["damage_dealt"] = "damage_dealt"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "combat.damage.dealt"
    """Fixed at `combat.damage.dealt`."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: everyone sees how hard a creature was hit."""

    target_id: str
    """The entity id of the creature that took the damage."""

    attacker_id: str | None = None
    """The entity id of the attacker, or `None` when there was no attacker, as for a fall or a trap."""

    amount: int
    """The hit points the target lost, after all its reductions."""

    rolls: tuple[int, ...] = ()
    """Each damage die as rolled, before modifiers. Empty for damage that wasn't rolled, like a dragon's breath."""

    keys: tuple[str, ...] = ()
    """The keys of the damage that the target's defenses check: keys like `silver`, `magic`, or `holy`, then the
    damage's element, like `fire`, when it had one."""

    non_regenerable: bool = False
    """True when the target regenerates and this damage's element stops its regeneration.

    Fire and acid do that to a troll, and to a character who wears a ring of regeneration. The target's regeneration
    can't heal this damage. Once enough of it adds up, a troll stays dead."""


class DamageAbsorbedEvent(Event):
    """A hit that did nothing, because the target can't be harmed by what hit it.

    This comes instead of a [`DamageDealtEvent`][osrlib.core.events.DamageDealtEvent] when the target is immune to
    the damage, like a creature that only silver or magic can harm hit by a steel sword, or a creature immune to
    the breath's element. No damage was rolled. Treat it as a hit that did nothing, not as a miss.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"combat.damage.absorbed"})
    """The only code this event uses."""

    event_type: Literal["damage_absorbed"] = "damage_absorbed"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "combat.damage.absorbed"
    """Fixed at `combat.damage.absorbed`."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the players see the hit land and do nothing."""

    target_id: str
    """The entity id of the creature the attack couldn't harm."""

    attacker_id: str | None = None
    """The entity id of the attacker, or `None` when there was no attacker."""

    keys: tuple[str, ...] = ()
    """What the target's defenses absorbed: the attack's keys, like `silver` or `magic`, then its element, like `fire`.

    A torch and a dragon's fire breath both give `("fire",)`. A steel sword against a werewolf gives `()`, because
    steel has no key.
    """


class SavingThrowRolledEvent(Event):
    """A saving throw and how it went.

    [`saving_throw`][osrlib.core.combat.saving_throw] reports one of these whenever a creature gets a chance to
    avoid something. What passing or failing means depends on what forced the save, so read this event with the
    events after it.

    A monster whose defenses give it an automatic save against a magical effect's element, as a red dragon has
    against magical fire, rolls nothing. Then `roll` and `required` are `None`.

    A [`GameSession`][osrlib.crawl.session.GameSession] marks the save of a companion the referee controls with
    `target_sheet_hidden`, and the players' copy from [`player_copy`][osrlib.crawl.events.player_copy] then leaves
    out `modifier` and `required`, which state the companion's class, level, and Wisdom. It keeps the roll and the
    outcome.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {"combat.save.passed", "combat.save.failed", "combat.save.auto"}
    )
    """The three outcomes: `combat.save.passed`, `combat.save.failed`, and `combat.save.auto` for a save that
    passed without a roll."""

    event_type: Literal["saving_throw_rolled"] = "saving_throw_rolled"
    """The fixed string that identifies this event class in a serialized event."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: saving throws are rolled in the open, monsters included."""

    target_id: str
    """The entity id of the creature that saved."""

    category: str
    """Which saving throw it was, as a [`SaveCategory`][osrlib.core.combat.SaveCategory] value: `death`, `wands`,
    `paralysis`, `breath`, or `spells`."""

    roll: int | None = None
    """The d20 as it landed, before modifiers. `None` on an automatic save."""

    modifier: int | None = 0
    """The sum of everything added to the roll, like a spell, a ring, and your adjustment. `None` only in the
    players' copy of a save with `target_sheet_hidden`."""

    required: int | None = None
    """The number the roll plus the modifier had to reach. `None` on an automatic save, and in the players' copy of
    a save with `target_sheet_hidden`."""

    target_sheet_hidden: bool = False
    """True when the creature that saved is a companion the referee controls, whose sheet the players don't see.

    A [`GameSession`][osrlib.crawl.session.GameSession] sets it as it reports the save, and the players' copy keeps
    it, so a client can tell a save whose numbers it isn't given from an automatic one. The serialized event has the
    key only when it's true, so every other save serializes as it did before the field existed."""

    @model_serializer(mode="wrap")
    def _omit_an_open_sheet(self, handler: SerializerFunctionWrapHandler):
        # See `AttackRolledEvent._omit_open_sheets`.
        return _without_false_flags(handler(self), ("target_sheet_hidden",), self)


class MoraleCheckedEvent(Event):
    """A side's morale check, and whether the side held.

    [`check_morale`][osrlib.core.combat.check_morale] reports one of these each time a side checks morale. A side
    that breaks flees or surrenders, and making it do so is up to you.

    At some morale scores, a side never rolls. A side with a score of 2 or less never fights, and a side with 12 or
    more never checks. `check_morale` reports both with `combat.morale.exempt` and no roll. Read `held` to tell them
    apart, as for any other code: at 2 or less the side has broken, and at 12 or more it holds.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {"combat.morale.held", "combat.morale.broke", "combat.morale.exempt"}
    )
    """The three codes: `combat.morale.held`, `combat.morale.broke`, and `combat.morale.exempt` when the side's
    score means it doesn't roll. The exempt code covers both exempt scores, so read `held` to tell them apart."""

    event_type: Literal["morale_checked"] = "morale_checked"
    """The fixed string that identifies this event class in a serialized event."""

    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: the players learn that a side has broken by watching it run."""

    subject: str
    """The key of the side whose morale was checked, as you passed it."""

    score: int
    """The side's morale score. A side with a score from 3 to 11 rolls. A side with 2 or less doesn't roll and has
    broken, and a side with 12 or more doesn't roll and holds."""

    roll: int | None = None
    """The 2d6 total, before the modifier. `None` when the side didn't roll."""

    modifier: int = 0
    """The bonus to morale applied, or a penalty when it's negative, after it was limited to the range −2 to +2. It's
    added to `score`, not to `roll`: the side holds on a roll at or under the score plus the modifier."""

    held: bool | None = None
    """Whether the side keeps fighting.

    [`check_morale`][osrlib.core.combat.check_morale] sets it on every event, whatever the code. After a roll, it's
    the outcome of the roll. It's `True` for a score of 12 or more, and `False` for a score of 2 or less. Show the
    outcome from this field, not from the code and the score. It's `None` on an event loaded from a save written
    before the field existed, because osrlib doesn't fill it in when it loads such a save."""


class ReactionRolledEvent(Event):
    """How monsters react to meeting the party.

    [`roll_reaction`][osrlib.core.combat.roll_reaction] reports one of these each time it's called, which is when
    the party meets monsters that aren't already fighting. Use the result to decide how the monsters act.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"encounter.reaction.rolled"})
    """The only code this event uses."""

    event_type: Literal["reaction_rolled"] = "reaction_rolled"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "encounter.reaction.rolled"
    """Fixed at `encounter.reaction.rolled`."""

    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: the players learn a monster's mood from what it does, not from the dice."""

    roll: int
    """The 2d6 total, before the modifier."""

    modifier: int = 0
    """The CHA modifier to reactions of the character who spoke to the monsters, or 0 when no one did."""

    total: int
    """The roll plus the modifier, which is the number osrlib looks up on the reaction table. osrlib reads a total
    outside 2 to 12 as the nearest end of the table."""

    result: str
    """How the monsters react, as a [`ReactionResult`][osrlib.core.tables.ReactionResult] value: `attacks`,
    `hostile`, `uncertain`, `indifferent`, or `friendly`."""


class ConditionGainedEvent(Event):
    """A creature has fallen asleep, been turned to stone, or otherwise gained a condition.

    A condition is a named state, from [`Condition`][osrlib.core.effects.Condition], that changes what a creature
    can do. [`grant_condition`][osrlib.core.effects.grant_condition] reports this, whether you called it yourself
    or [`EffectsLedger.attach`][osrlib.core.effects.EffectsLedger.attach] called it while attaching an effect that
    gives a condition. It reports no event for a creature immune to the condition, or for one that already has it
    from the same effect.

    The event is per effect. A creature already under the condition gets another one for each further effect that
    gives it, such as a second paralysing hit on a paralysed member, so the count of these events isn't the count of
    conditions. Read whether a creature has the condition from the player view, which counts each condition once in
    [`MemberView.conditions`][osrlib.crawl.views.MemberView.conditions] and in a group's
    [`condition_counts`][osrlib.crawl.views.EncounterGroupView.condition_counts].
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"effects.condition.gained"})
    """The only code this event uses."""

    event_type: Literal["condition_gained"] = "condition_gained"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "effects.condition.gained"
    """Fixed at `effects.condition.gained`."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: a creature going rigid or falling asleep is plain to see.

    In a battle, a [`GameSession`][osrlib.crawl.session.GameSession] gives the event referee visibility when its
    creature belongs to a group that the party can't see once the command has resolved, as
    [`EncounterGroupView.seen_by`][osrlib.crawl.views.EncounterGroupView.seen_by] reports, because the player view
    shows no conditions for such a group. The event for the `dead` condition always has player visibility, because
    the player view shows each slain creature as defeated."""

    target_id: str
    """The entity id of the creature that gained the condition."""

    condition: str
    """The condition, as a [`Condition`][osrlib.core.effects.Condition] value like `asleep` or `petrified`."""

    effect_id: str | None = None
    """The id of the effect that gave the condition and takes it away when it ends, or `None` for a condition
    that doesn't come from an effect. In the core rules, that's `dead`. In the players' copy from
    [`player_copy`][osrlib.crawl.events.player_copy], it's the event's `player_effect_id` when the event has one."""

    player_effect_id: str | None = None
    """The id the players know the effect by, like `player-effect-0001`, or `None` for an event that names no effect
    or that no session has given a player id.

    A [`GameSession`][osrlib.crawl.session.GameSession] sets it on a player-visibility event, from
    [`GameSession.player_effect_ids`][osrlib.crawl.session.GameSession.player_effect_ids]. The players' copy from
    [`player_copy`][osrlib.crawl.events.player_copy] has this id in `effect_id` and `None` here, so read `effect_id`
    in either copy to tie together the events about one effect."""

    target_dead: bool = False
    """Whether the creature is dead once it has the condition, so a client doesn't word a body as acting. It's
    `True` on the event for the `dead` condition itself. A player has seen the death, because the
    [`DeathEvent`][osrlib.core.events.DeathEvent] and the player view's member status say it. `False` on an event
    written by osrlib 2.18.0 or earlier."""

    target_petrified: bool = False
    """Whether the creature is turned to stone once it has the condition, which the condition's own
    `effects.condition.gained` event for `petrified` told the players. `False` on an event written by osrlib 2.18.0
    or earlier."""


class ConditionRemovedEvent(Event):
    """A creature has lost a condition: it's awake again, no longer stone, no longer entangled.

    [`remove_condition`][osrlib.core.effects.remove_condition] reports this, whether you called it yourself or an
    [`EffectsLedger`][osrlib.core.effects.EffectsLedger] called it when the effect that gave the condition
    expired or was released.

    The event is per effect. It comes when each effect that gave the condition ends, so a creature that another effect
    still gives the condition keeps it after this event. Read whether a creature still has the condition from the
    player view, which counts each condition once in
    [`MemberView.conditions`][osrlib.crawl.views.MemberView.conditions] and in a group's
    [`condition_counts`][osrlib.crawl.views.EncounterGroupView.condition_counts].
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"effects.condition.removed"})
    """The only code this event uses."""

    event_type: Literal["condition_removed"] = "condition_removed"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "effects.condition.removed"
    """Fixed at `effects.condition.removed`."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: everyone can see a creature come out of a condition.

    In a battle, a [`GameSession`][osrlib.crawl.session.GameSession] gives the event referee visibility when its
    creature belongs to a group that the party can't see, by the rule
    [`ConditionGainedEvent.visibility`][osrlib.core.events.ConditionGainedEvent.visibility] describes."""

    target_id: str
    """The entity id of the creature that lost the condition."""

    condition: str
    """The condition, as a [`Condition`][osrlib.core.effects.Condition] value."""

    effect_id: str | None = None
    """The id of the effect that gave the condition, or `None` for a condition that didn't come from an effect. In
    the players' copy, it's the event's `player_effect_id` when the event has one."""

    player_effect_id: str | None = None
    """The id the players know the effect by, or `None`, as
    [`ConditionGainedEvent.player_effect_id`][osrlib.core.events.ConditionGainedEvent.player_effect_id] describes."""

    target_dead: bool = False
    """Whether the creature is dead when it loses the condition, so a client doesn't word a body as acting.

    A condition from an effect lasts until the effect ends, whether or not its creature has died, so the session
    reports a dead member's *web* or *sleep* ending like a living member's. Word the line from this field, such as
    "The web no longer holds Wren's body." rather than "Wren breaks free.". It's `False` on the event that takes
    away the `dead` condition itself, because the creature is alive again. A player has seen the death, because the
    [`DeathEvent`][osrlib.core.events.DeathEvent] and the player view's member status say it. `False` on an event
    written by osrlib 2.18.0 or earlier."""

    target_petrified: bool = False
    """Whether the creature is turned to stone when it loses the condition, which the
    `effects.condition.gained` event for `petrified` told the players. It's `False` on the event that takes away
    `petrified` itself. `False` on an event written by osrlib 2.18.0 or earlier."""


class EffectAttachedEvent(Event):
    """An effect has started on a creature, an item, or a location.

    An effect is a lasting change the rules make, like a spell's *sleep* or a troll's regeneration, which an
    [`EffectsLedger`][osrlib.core.effects.EffectsLedger] tracks until it ends.
    [`EffectsLedger.attach`][osrlib.core.effects.EffectsLedger.attach] reports this first, before any condition the
    effect gives. Keep the `effect_id` if you plan to end the effect early with
    [`EffectsLedger.release`][osrlib.core.effects.EffectsLedger.release].
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"effects.effect.attached"})
    """The only code this event uses."""

    event_type: Literal["effect_attached"] = "effect_attached"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "effects.effect.attached"
    """Fixed at `effects.effect.attached`."""

    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: this is the ledger's record. The players notice the condition the effect gives, which
    a separate event reports."""

    effect_id: str
    """The id the ledger gave the effect, like `effect-0001`."""

    kind: str
    """The effect's kind, from its definition, like `"sleep"`, `"regeneration"`, or `"light"`."""

    target_ref: str
    """What the effect is attached to: an entity id for a creature, or a location string for an effect in a
    place."""

    expires_round: int | None = None
    """The round the effect is due to end, counted from the start of the game clock, like
    [`GameClock.rounds`][osrlib.core.clock.GameClock]. `None` when the effect has no duration or is
    permanent."""


class EffectTickedEvent(Event):
    """An effect did what it does at regular intervals, like a troll's regeneration healing it.

    [`EffectsLedger.advance`][osrlib.core.effects.EffectsLedger.advance] reports this each time a regeneration
    heals or a charmed creature rolls its repeated save, and
    [`pop_mirror_image`][osrlib.core.spells.pop_mirror_image] reports it when an attack destroys one image. What
    the effect did is in the events next to this one: healing, a saving throw, or a release.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"effects.effect.ticked"})
    """The only code this event uses."""

    event_type: Literal["effect_ticked"] = "effect_ticked"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "effects.effect.ticked"
    """Fixed at `effects.effect.ticked`."""

    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: this is the ledger's record."""

    effect_id: str
    """The id of the effect."""

    kind: str
    """The effect's kind, from its definition."""

    target_ref: str
    """The entity id or location string the effect is attached to."""

    round: int
    """The round the effect acted on, counted from the start of the game clock."""


class EffectExpiredEvent(Event):
    """An effect ran out of time and ended.

    [`EffectsLedger.advance`][osrlib.core.effects.EffectsLedger.advance] reports this when the clock reaches the
    round an effect ends on. This event comes first. Then the effect's condition and modifiers come off. Last, an
    effect that does something when it ends does it, like the second hit of thrown oil. When you end an effect early,
    the ledger reports an [`EffectReleasedEvent`][osrlib.core.events.EffectReleasedEvent] instead.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"effects.effect.expired"})
    """The only code this event uses."""

    event_type: Literal["effect_expired"] = "effect_expired"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "effects.effect.expired"
    """Fixed at `effects.effect.expired`."""

    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: this is the ledger's record. When a light source burns out, a session also reports a
    separate event the players see."""

    effect_id: str
    """The id of the effect that ended."""

    kind: str
    """The effect's kind, from its definition."""

    target_ref: str
    """The entity id or location string the effect was attached to."""

    round: int
    """The round the effect ended on, counted from the start of the game clock."""


class EffectReleasedEvent(Event):
    """An effect was ended early, before its time was up.

    [`EffectsLedger.release`][osrlib.core.effects.EffectsLedger.release] reports this, as when a *dispel magic*
    ends a spell, a charmed creature makes its save, or someone puts out a torch. For an effect that ran out of time,
    the ledger reports an [`EffectExpiredEvent`][osrlib.core.events.EffectExpiredEvent] instead.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"effects.effect.released"})
    """The only code this event uses."""

    event_type: Literal["effect_released"] = "effect_released"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "effects.effect.released"
    """Fixed at `effects.effect.released`."""

    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: this is the ledger's record."""

    effect_id: str
    """The id of the effect that was ended."""

    kind: str
    """The effect's kind, from its definition."""

    target_ref: str
    """The entity id or location string the effect was attached to."""


class HealingAppliedEvent(Event):
    """Hit points restored, or healing refused.

    [`apply_healing`][osrlib.core.combat.apply_healing] reports this, and so does
    [`EffectsLedger.advance`][osrlib.core.effects.EffectsLedger.advance] each round a regeneration effect heals. Read
    `amount`, not the amount you asked for: healing stops at the creature's maximum hit points, and a cursed creature
    may have had it halved.

    `apply_healing` can also refuse healing. Then the code is `combat.healing.blocked` and `amount` is 0. A diseased
    creature gets no magical healing, and a weakened one gets no healing at all.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"combat.healing.applied", "combat.healing.blocked"})
    """The two outcomes: `combat.healing.applied`, and `combat.healing.blocked` when a condition prevented
    the healing."""

    event_type: Literal["healing_applied"] = "healing_applied"
    """The fixed string that identifies this event class in a serialized event."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: everyone sees a wound close. The hit points the creature now has are in the
    [`HitPointsReportedEvent`][osrlib.core.events.HitPointsReportedEvent] that follows. Only the referee sees
    that event, except that a [`GameSession`][osrlib.crawl.session.GameSession] shows the players the ones about
    party members other than a companion the referee controls."""

    target_id: str
    """The entity id of the creature that was healed."""

    amount: int
    """The hit points restored, after the maximum and any halving. 0 when the healing was blocked."""

    source: str
    """Where the healing came from: `magical` for a spell or potion, `natural` for rest, or `regeneration` for a
    regenerating creature."""


class DeathEvent(Event):
    """A creature has been killed.

    [`kill`][osrlib.core.effects.kill] reports this, whether the death came from damage, a failed save, or an
    effect running out. It comes after the [`ConditionGainedEvent`][osrlib.core.events.ConditionGainedEvent] for
    `dead`, and before the [`HitPointsReportedEvent`][osrlib.core.events.HitPointsReportedEvent].

    [`deal_damage`][osrlib.core.combat.deal_damage] reports a second one, with the code `combat.death.permanent`,
    when the damage a dead monster can't regenerate adds up to its maximum hit points. That one
    comes after the `HitPointsReportedEvent`, with no condition event, because the monster is already `dead`.

    Read the code to know whether the death can be undone. An ordinary death can be, by magic or by regeneration. A
    permanent one can't, which is what enough fire and acid do to a troll.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"combat.death.died", "combat.death.permanent"})
    """The two outcomes: `combat.death.died` for an ordinary death, and `combat.death.permanent` for one that
    can't be undone."""

    event_type: Literal["death"] = "death"
    """The fixed string that identifies this event class in a serialized event."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: everyone sees a creature fall."""

    target_id: str
    """The entity id of the creature that died."""

    poison: bool = False
    """Whether poison killed the creature, such as a viper's bite, a poison needle, or a potion of poison.

    The save versus death covers death ray and poison alike, so a failed save of that category doesn't say which
    killed. Read this field instead. The session records a member's death as a poison death when it's True, and
    *neutralize poison* revives only a character who died of poison. The event has player visibility, so the players
    learn that poison killed the creature, as a referee at the table would tell them that the needle was poisoned.
    It's False on an event loaded from a save written before the field existed."""


class EquipmentDestroyedEvent(Event):
    """What a victim carried was destroyed with it, except any magic items that saved.

    [`destroy_equipment`][osrlib.core.combat.destroy_equipment] reports this when a death destroys the victim and
    what it carries, as a dragon's breath or *disintegrate* does. It reports no event for a victim that carried
    nothing.

    When the ruleset's `magic_item_death_save` flag is on, `destroy_equipment` rolls a save for each magic item, and
    `saved_items` lists the ones that survive. `destroy_equipment` leaves them in the victim's inventory.

    When the victim is a party member in a dungeon, a [`GameSession`][osrlib.crawl.session.GameSession] moves the
    saved items to a drop pile on the party's cell, in the same command. The party picks them up with
    [`TakeTreasure`][osrlib.crawl.commands.TakeTreasure] and the feature id `"pile"`.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"combat.equipment.destroyed"})
    """The only code this event uses."""

    event_type: Literal["equipment_destroyed"] = "equipment_destroyed"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "combat.equipment.destroyed"
    """Fixed at `combat.equipment.destroyed`."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the players see what was lost."""

    target_id: str
    """The entity id of the victim."""

    item_names: tuple[str, ...]
    """The names of the items that were destroyed, as the players know them: a mundane item's
    `name`, like `"Torches (6)"`, an identified magic item's `name`, and an unidentified magic item's
    masked name, like `"a sword with a faint aura"`, the `display` that
    [`MemberView.inventory`][osrlib.crawl.views.MemberView.inventory] showed for it. The event has
    player visibility, so it never names an unidentified item by its true name. The three forms differ, and the
    field lists no ids, so read `destroyed_item_ids` and `destroyed_item_names` to name the items as the other item
    events do."""

    destroyed_item_ids: tuple[str, ...] = ()
    """The items that were destroyed, by the ids the other item events list them by: a catalog id once for each unit
    of mundane gear, so six torches are `torch` six times, and an instance id for each magic item. They're the ids
    the player view's inventory listed the items by, so a client can strike them from the sheet it drew. It's empty
    on an event written by osrlib 2.18.0 or earlier."""

    destroyed_item_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call one of each item in `destroyed_item_ids`, keyed by the same id, such as
    `{"torch": "torch", "magic-item-0003": "sword with a faint aura"}`, as
    [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] named it before the item was destroyed, so
    an unidentified magic item has its masked name. These are the names the other item events use, in place of the
    mixed forms of `item_names`. It's empty on an event written by osrlib 2.18.0 or earlier."""

    destroyed_item_names_plural: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call two or more of each item in `destroyed_item_names`, with the same keys, such as
    `{"torch": "torches"}`, from [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural].
    It's empty on an event written by osrlib 2.18.0 or earlier."""

    saved_items: tuple[str, ...] = ()
    """The instance ids of the magic items that passed their save and still exist. Empty when none survived,
    which is always so when the ruleset's `magic_item_death_save` flag is off."""
    saved_item_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call one of each item in `saved_items`, keyed by the same id, such as
    `{"magic-item-0003": "sword with a faint aura"}`. Each name is the name that
    [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] has for that id, so an unidentified magic
    item has its masked name, such as `"potion"` or `"shield with a faint aura"`, and never its true name. The save
    identifies nothing. The destroyed items are in `item_names`, in a different form: an unidentified item has an
    article there, and a mundane item has its printed name. A client that replays an event log, or that didn't keep
    a view, can name the items from the event. It's empty on an event from a log written before the field
    existed."""
    saved_item_names_plural: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call two or more of each item in `saved_item_names`, with the same keys, such as
    `{"magic-item-0003": "swords with a faint aura"}`, from
    [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural]. Use it with a count of your
    own."""


class LevelDrainedEvent(Event):
    """An undead creature's touch has taken levels, or killed its victim.

    [`drain_levels`][osrlib.core.classes.drain_levels] reports this for a character, and
    [`drain_monster_hd`][osrlib.core.combat.drain_monster_hd] for a monster, which loses Hit Dice instead of
    levels.

    When the victim has nothing left to lose, at level 1 or 1 Hit Die, the drain kills it instead. Then the code
    is `combat.drain.slain`, and a [`DeathEvent`][osrlib.core.events.DeathEvent] follows. The killing level
    counts as lost, so when a spectre, which drains two levels, kills a level-2 fighter, the event shows two levels
    lost.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"combat.drain.drained", "combat.drain.slain"})
    """The two outcomes: `combat.drain.drained` when levels were lost, and `combat.drain.slain` when the drain
    killed the victim."""

    event_type: Literal["level_drained"] = "level_drained"
    """The fixed string that identifies this event class in a serialized event."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the players know when a level is lost."""

    target_id: str
    """The entity id of the victim."""

    levels_lost: int
    """How many levels, or Hit Dice, the drain took."""

    new_level: int
    """The victim's level, or Hit Dice, after the drain. 0 when the drain killed it."""

    hp_lost: int
    """How far the drain lowered the victim's maximum hit points: the maximum before the drain less the maximum
    after it.

    While the victim has a level or a Hit Die left, maximum hit points don't drop below 1. So this can be less than
    the hit points rolled for the lost levels. For example, a level-2 character with 3 maximum hit points who rolls a
    7 for the lost level is left with 1, so `hp_lost` is 2. A drain that kills doesn't lower the maximum for the
    level that kills, so `hp_lost` counts only the levels lost before that one."""

    xp_after: int | None = None
    """The character's experience points after the drain. Depending on the draining monster, they're either
    halfway between the old and new levels' thresholds, or at the new level's threshold. `None` for a monster, whose Hit
    Dice are worth no experience points, and for a victim the drain killed."""

    spawn_consequence: str | None = None
    """What the rules say becomes of a character this undead creature kills, like rising as a wight in 1d4
    days under the control of its killer. osrlib kills the victim, and playing out what it becomes is up to you.

    It's set only on a `combat.drain.slain` event for a character, because it describes a victim the drain killed.
    It's `None` on every `combat.drain.drained` event, for a monster victim, and when the undead creature's rules
    say nothing about it.

    The text is the undead creature's rules, so it can name a kind the players saw as another, such as a wight
    disguised as a skeleton. The player's copy of the event that [`player_copy`][osrlib.crawl.events.player_copy]
    returns has it `None`. Tell the players what becomes of the victim when your referee rules on it."""


class MonsterRevivedEvent(Event):
    """A monster the party thought dead has got back up.

    [`EffectsLedger.advance`][osrlib.core.effects.EffectsLedger.advance] reports this for a regeneration effect
    when the monster's countdown runs out,
    which for a troll is 2d6 rounds after it was killed. The monster comes back with 1 hit point, and loses the
    `dead` condition at the same time. A monster stops getting back up once the damage it can't regenerate, fire
    and acid for a troll, adds up to its maximum hit points.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"effects.regeneration.revived"})
    """The only code this event uses."""

    event_type: Literal["monster_revived"] = "monster_revived"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "effects.regeneration.revived"
    """Fixed at `effects.regeneration.revived`."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the players see the monster get back up."""

    target_id: str
    """The entity id of the monster that came back."""


class MirrorImageDestroyedEvent(Event):
    """An attack struck one of a creature's mirror images, and the image vanished.

    [`pop_mirror_image`][osrlib.core.spells.pop_mirror_image] reports this for each attack on a creature under
    *mirror image*, in place of the attack's roll, and the referee's
    [`EffectTickedEvent`][osrlib.core.events.EffectTickedEvent] follows it. The OSE SRD's Mirror Image page says
    "Attacks on the caster: Destroy one of the mirror images (even if the attack misses)", so the attack does nothing
    else. The page says the images "look and behave exactly as the caster" and doesn't say that anyone can count them,
    so the event doesn't say how many images remain.

    In a battle, every attack that meets an image reports it: a member's weapon blow, shot, thrown flask, staff's
    strike, or touch spell, a confused combatant's blow, and a monster's or an NPC adventurer's attack on a member.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"effects.mirror_image.destroyed"})
    """The only code this event uses."""

    event_type: Literal["mirror_image_destroyed"] = "mirror_image_destroyed"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "effects.mirror_image.destroyed"
    """Fixed at `effects.mirror_image.destroyed`."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the attackers see the image they struck vanish."""

    target_id: str
    """The entity id of the creature whose image the attack destroyed."""

    attacker_id: str | None = None
    """The entity id of the attacker, or `None` when the caller of `pop_mirror_image` named none."""


class HitPointsReportedEvent(Event):
    """A creature's hit points after something changed them.

    Every rules function that changes hit points reports one of these right after the change: the functions for
    damage, healing, death, energy drain, and regeneration. Follow them and you know every creature's hit points without
    reading the creatures. A level gained is the one change that no such event follows:
    [`level_up`][osrlib.core.classes.level_up] returns the hit points gained in its result, and a session reports
    them in the `hp_gained` of a [`CharacterLeveledUpEvent`][osrlib.crawl.events.CharacterLeveledUpEvent].

    This is the only event with a creature's current and maximum hit points. The others report only the change:
    a [`DamageDealtEvent`][osrlib.core.events.DamageDealtEvent] the damage, and a
    [`LevelDrainedEvent`][osrlib.core.events.LevelDrainedEvent] the maximum hit points lost.

    Every rules function marks this event for the referee, because in B/X the players don't see monster hit
    points, and a rules function can't tell a party member from a monster. When you call the rules functions
    yourself, show the players the events that report the change, and this one only for a creature whose hit points
    they already know.

    A [`GameSession`][osrlib.crawl.session.GameSession] makes that choice for you. In the events of an accepted
    command, this event has player visibility when its `target_id` is a creature whose hit points the player's view
    states, and referee visibility otherwise. The player's view states the hit points of each member in
    [`PlayerView.party`][osrlib.crawl.views.PlayerView.party], which has a `current_hp` and a `max_hp` for every
    player character, every retainer, and each companion a player controls. No state of a member hides them, so a
    member who is dead, turned to stone, asleep, or invisible counts as any other does. The event stays with the
    referee for a companion the referee controls, whom
    [`PlayerView.companions`][osrlib.crawl.views.PlayerView.companions] lists without hit points, for every monster,
    a charmed one included, and for every NPC adventurer. A session holds no other kind of creature, so an animal or
    an ally that a game spawns as a monster is a monster and doesn't count.

    The session decides it by the party as the command left it, so a character that the command took out of the
    party counts as no member. An event that a [`Listener`][osrlib.crawl.session.Listener] returns keeps the
    visibility the listener gave it, and an event in a log that an earlier osrlib saved keeps the visibility it was
    saved with.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"combat.state.hit_points"})
    """The only code this event uses."""

    event_type: Literal["hit_points_reported"] = "hit_points_reported"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "combat.state.hit_points"
    """Fixed at `combat.state.hit_points`."""

    visibility: Visibility = Visibility.REFEREE
    """Referee visibility from every rules function: in B/X, the players don't see monster hit points. In the
    events of a [`GameSession`][osrlib.crawl.session.GameSession] command, it's player visibility when `target_id`
    is a party member other than a companion the referee controls, because the player's view states those members'
    hit points."""

    target_id: str
    """The entity id of the creature reported on."""

    current_hp: int
    """The creature's hit points now, never below 0."""

    max_hp: int
    """The creature's maximum hit points, which energy drain can lower."""


class TargetsSelectedEvent(Event):
    """Which of the candidates a spell reached.

    [`select_targets`][osrlib.core.combat.select_targets] reports this before the spell's other events, so a log
    shows which creatures a spell like *sleep* or *hold person* reached, not only the creatures it was aimed
    at.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"combat.targeting.selected"})
    """The only code this event uses."""

    event_type: Literal["targets_selected"] = "targets_selected"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "combat.targeting.selected"
    """Fixed at `combat.targeting.selected`."""

    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: this is a record for the referee. What happens to the targets comes as separate
    events."""

    mode: str
    """How the targets were chosen, as a [`TargetingMode`][osrlib.core.combat.TargetingMode] value: `self`,
    `single`, `up_to_n`, `hd_budget`, `area`, or `gaze`."""

    target_ids: tuple[str, ...]
    """The entity ids of the selected creatures, in the order they were chosen. A location that a spell
    reached is listed by its reference, such as `cell:crypt:1:0,0`."""


class PreparedSpell(_Model):
    """One spell a caster has in memory, as a memorization event lists it.

    Read these from the `prepared` field of a [`SpellsMemorizedEvent`][osrlib.core.events.SpellsMemorizedEvent].

    A caster who prepares a reversible spell chooses its form when preparing it, not when casting it, so each
    prepared copy records its form.
    """

    model_config = ConfigDict(frozen=True)

    spell_id: str
    """The spell's content id, like `"magic_missile"`."""

    reversed: bool = False
    """True when the copy was prepared in the spell's reversed form, as *cause light wounds* is the reverse of
    *cure light wounds*."""


class SpellsMemorizedEvent(Event):
    """A caster has finished preparing spells for the day.

    [`memorize_spells`][osrlib.core.spells.memorize_spells] reports one of these each time it prepares a caster's
    spells. Preparing replaces everything the caster had in memory, so `prepared` lists all of the caster's
    memory now, not only what was added.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"magic.memorize.prepared"})
    """The only code this event uses."""

    event_type: Literal["spells_memorized"] = "spells_memorized"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "magic.memorize.prepared"
    """Fixed at `magic.memorize.prepared`."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the player may see what their caster has memorized."""

    caster_id: str
    """The entity id of the caster."""

    prepared: tuple[PreparedSpell, ...]
    """Every copy now in the caster's memory, as [`PreparedSpell`][osrlib.core.events.PreparedSpell] entries. A
    spell prepared twice appears twice."""


class SpellCastEvent(Event):
    """A spell was cast, from memory or from a scroll.

    [`cast_spell`][osrlib.core.spells.cast_spell] reports this when a caster casts a memorized spell, which uses
    up the memorized copy, and [`cast_from_scroll`][osrlib.core.spells.cast_from_scroll] reports it when a caster
    reads a spell from a scroll. What the spell did comes in the events after this one: saving throws, damage,
    conditions, effects, healing, and deaths.

    When a cast affects no one, the event has the code `magic.cast.no_effect`, and the spell is still used up. Refusing
    the cast instead would show the player, at no cost, which targets the spell could affect, and the B/X rules don't
    reveal that.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"magic.cast.cast", "magic.cast.no_effect"})
    """The two outcomes: `magic.cast.cast`, and `magic.cast.no_effect` when the spell affected no one."""

    event_type: Literal["spell_cast"] = "spell_cast"
    """The fixed string that identifies this event class in a serialized event."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: everyone hears a spell cast aloud."""

    caster_id: str
    """The entity id of the caster."""

    spell_id: str
    """The spell's content id, like `"magic_missile"`."""

    mode: str
    """The key of the spell mode that was cast. For a spell with more than one mode, like one that can harm or
    heal, it's the mode the caster chose."""

    mode_display_name: str = ""
    """The cast mode's [`SpellMode.display_name`][osrlib.core.spells.SpellMode.display_name], such as
    `"Blind a creature"` for the `blind` mode of *light*, for a line that states which usage the caster chose. It's read
    from the form that was cast, so a reversed cast has the reverse's label. An event loaded from a save written
    before the field existed has an empty string, and [`format_message`][osrlib.messages.format_message] names the
    mode by `mode`."""

    reversed: bool = False
    """True when the spell was cast in its reversed form."""

    target_ids: tuple[str, ...] = ()
    """The entity ids or locations the caster aimed the spell at. Empty for a spell with no target."""

    manual: bool = False
    """True when osrlib didn't resolve the spell's effect, because the rules leave that mode to the referee. The
    copy is used up, and you play out the outcome from the spell's text. A session reports False for a
    *remove curse* that lifts a curse from one of its targets, because the session resolves it. It's always False in
    the players' copy of a cast with `target_sheet_hidden`."""

    target_sheet_hidden: bool = False
    """True for a *remove curse* cast at a companion the referee controls, whose sheet the players don't see.

    A [`GameSession`][osrlib.crawl.session.GameSession] sets it whether or not there's a curse to lift. The players'
    copy from [`player_copy`][osrlib.crawl.events.player_copy] has False in `manual`, so it doesn't say whether the
    companion carried a curse. The serialized event has the key only when it's true."""

    @model_serializer(mode="wrap")
    def _omit_an_open_sheet(self, handler: SerializerFunctionWrapHandler):
        # See `AttackRolledEvent._omit_open_sheets`.
        return _without_false_flags(handler(self), ("target_sheet_hidden",), self)


class SpellDisruptedEvent(Event):
    """A spell the caster declared came to nothing, and the caster lost it anyway.

    It's reported in two cases, and you tell them apart by `code`:

    - `magic.cast.disrupted`: [`disrupt_casting`][osrlib.core.spells.disrupt_casting] reports it when a caster
      who declared a spell is hit, or stopped some other way, before the spell goes off.
    - `magic.cast.fizzled`: a session reports it during a battle round. In the round's magic phase, the session
      checks each declared spell again, just before the spell would go off. If a check the spell passed at the start of
      the round now fails, because something earlier in the round changed, the spell fizzles. Two examples are an ally's
      *silence 15' radius* centered on the party's cell, and the party's last torch going out when its bearer
      dies. Any of the checks can cause a fizzle, and `reason` has the rejection code of the one that failed. An
      NPC adventurer's declared spell is checked the same way when it comes up in the monsters' turn, and fizzles
      the same way.

    Either way, nothing happened and the memorized copy is gone, as if the spell had been cast. Tell the player
    the spell failed and the copy is used up. A spell read from a scroll that fizzles uses up the scroll's spell
    the same way, and the caster loses no memorized copy.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"magic.cast.disrupted", "magic.cast.fizzled"})
    """The two codes: `magic.cast.disrupted` and `magic.cast.fizzled`."""

    event_type: Literal["spell_disrupted"] = "spell_disrupted"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "magic.cast.disrupted"
    """Which of the two failures this is, defaulting to `magic.cast.disrupted`."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the caster's spell visibly fails."""

    caster_id: str
    """The entity id of the caster."""

    spell_id: str
    """The spell's content id."""

    reversed: bool = False
    """True when the lost copy was the spell's reversed form."""

    reason: str | None = None
    """Why a `magic.cast.fizzled` spell failed: the code of the first check that failed when the session checked
    the spell again during the battle round.

    Any check a spell passes at the start of the round can fail, so read the code and don't assume a cause. An
    ally's silence on the party's cell gives `magic.cast.silenced_area`, and a scroll read in the dark gives
    `exploration.action.requires_light`. Match on it as you match on the code of a
    [`Rejection`][osrlib.core.validation.Rejection]. [The rejection code reference][rejection-codes] explains
    each code. `None` on a `magic.cast.disrupted` event, whose cause is the hit, and on an event from a log
    written before the field existed.
    """


class DeclarationFizzledEvent(Event):
    """A declared item use, hand-over, turning, or melee attack failed before it took effect.

    A [`GameSession`][osrlib.crawl.session.GameSession] reports it during a battle round. At the start of each
    round, every party member declares an action in a
    [`BattleDeclaration`][osrlib.crawl.commands.BattleDeclaration]. A turning is a cleric's attempt to turn undead.
    Device uses, potions, hand-overs, and turnings resolve in the round's magic phase, the step in which the
    party's spells, item uses, and turnings take effect. A device is a wand, a staff, or a rod. A staff's strike
    is the exception, described below. Just before each one resolves, the session checks it again. If a check the
    declaration passed at the start of the round now fails, the declaration fizzles. Something earlier in the
    round caused the failure. For example, the group a wand was aimed at left the battle.

    A potion that one member gives another to drink fizzles with the code `magic.potion.fizzled` when the drinker
    died or turned to stone, or the two members no longer stand within 5' of each other. A potion the carrier
    drinks never fizzles. A `give_item` hand-over fizzles with the code `battle.give.fizzled` when the recipient
    can no longer act, or the two members no longer stand within 5' of each other. Either event has the item in
    `item_id` and the member it was for in `target_id`. A `wake` fizzles with the code `battle.wake.fizzled` when the
    waker can no longer act, the sleeper is awake already or has died, or the two members no longer stand within 5'
    of each other, with the sleeper in `target_id` and no `item_id`. A `ready_item` fizzles with the code
    `battle.ready.fizzled` when the readying's checks refuse it now, with the item in `item_id`: an item it has to put
    away has had its curse revealed earlier in the round, as a shield's is when a monster attacks the member who
    carries it.

    A melee attack fizzles when the party's melee step comes and the attack has nothing left to strike, or the
    member stands in the wrong place. The session judges a melee attack before the round starts, as if every move the
    round declares had happened. When the attack comes up, it resolves only if its group still has a living monster
    the member can see to strike, and the member stands in the group's front rank within 5' of it. Something earlier
    in the round can change either. For example, the party's missiles or spells kill every monster in the group, the
    monsters win initiative and the group runs before the member's `close`, or a member the session expected to step
    back can no longer move. Then the attack fizzles with the code `battle.melee.fizzled`. A group that has started to
    flee is an exception to the position check: a member who stood within 5' of it when the round was accepted still
    gets the attack, if the group has a monster left to strike and hasn't run out of the battle.

    A shot, a thrown weapon, and a thrown flask of oil or holy water fizzle with the code `battle.missile.fizzled` when
    the party's missile step comes and the group has nobody left to hit: no living monster the member can see is left
    in its reachable rank, the group ran out of the battle, or it now stands beyond the weapon's long range, with the
    reason `combat.attack.out_of_range`. A shot also fizzles, with the reason `battle.declaration.no_ammunition`, when
    the member has no unit left that the weapon fires as the shot comes up. A slow missile weapon, such as a crossbow,
    gets the same checks when its shot comes up after both sides have acted.

    A staff's strike for a charge, with the staff of power, striking, or wizardry, is a melee attack with a slow
    weapon. So it doesn't resolve in the magic phase. It comes up after both sides have acted, as a slow attack
    does, and it fizzles where a slow melee attack does. The session checks it when the party's melee step comes
    and again when the strike comes up, with a melee attack's checks and reasons. A strike is still a device use,
    so a strike that fizzles has the code `magic.device.fizzled`, with the staff in `item_id`. For example, the
    strike's group ran out of the battle, or a quicker member killed the last monster in it that the member could
    see.

    The event's `actor_id` is the member who declared the action, `item_id` is the device, the potion, or the item
    handed over, `target_id` is the member a potion or a hand-over was for, `group_id` is the group a melee attack
    was aimed at, and `reason` is the rejection code of the check that failed.

    A fizzled declaration spends nothing and draws nothing. The device wasn't used, so it keeps its charge and isn't
    identified. Tell the player the action failed, and that the device still has its charge. A potion that fizzles stays
    with the member who carries it and isn't identified, and an item that wasn't handed over stays with the giver. A
    fizzled melee attack makes no attack roll, so tell the player why the member didn't swing. A fizzled shot or throw
    makes no attack roll either, and the member spends no ammunition and keeps a flask they meant to throw. When a cast
    or a scroll read fizzles, the session reports a [`SpellDisruptedEvent`][osrlib.core.events.SpellDisruptedEvent]
    instead, because the spell is lost.

    A read of a spell scroll the party hasn't identified fizzles with the code `items.scroll.fizzled`, with the scroll
    in `item_id`, when a check of what the players know fails as it comes up: the reader has no light to read by or
    can't cast, a creature it names has gone, or its group ran out of the battle. The reader never read it, so the
    scroll still has its spells and stays unidentified, and the event identifies no spell.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {
            "magic.device.fizzled",
            "magic.potion.fizzled",
            "magic.turning.fizzled",
            "battle.give.fizzled",
            "battle.melee.fizzled",
            "battle.missile.fizzled",
            "battle.wake.fizzled",
            "battle.ready.fizzled",
            "items.scroll.fizzled",
        }
    )
    """The codes: `magic.device.fizzled` for a wand, staff, or rod use, `magic.potion.fizzled` for a potion given to
    another member, `magic.turning.fizzled` for a turning, `battle.give.fizzled` for a hand-over,
    `battle.melee.fizzled` for a melee attack, `battle.missile.fizzled` for a shot, a thrown weapon, or a thrown
    flask, `battle.wake.fizzled` for a `wake`, `battle.ready.fizzled` for a `ready_item`, and `items.scroll.fizzled`
    for a read of a scroll the party hasn't identified or a scroll without spells."""

    event_type: Literal["declaration_fizzled"] = "declaration_fizzled"
    """The fixed string that identifies this event class in a serialized event."""

    code: str
    """Which declaration fizzled: `magic.device.fizzled`, `magic.potion.fizzled`, `magic.turning.fizzled`,
    `battle.give.fizzled`, `battle.melee.fizzled`, `battle.missile.fizzled`, `battle.wake.fizzled`,
    `battle.ready.fizzled`, or `items.scroll.fizzled`."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: everyone sees the action fail."""

    actor_id: str
    """The entity id of the member who declared the device use, the potion, the hand-over, the turning, the melee
    attack, or the shot or throw."""

    item_id: str | None = None
    """The item the declaration's `item_id` gave, on a `magic.device.fizzled`, a `magic.potion.fizzled`, or a
    `battle.give.fizzled` event, on a `battle.ready.fizzled` event, and on a `battle.missile.fizzled` event for a
    thrown flask: a device's or a potion's instance id, the id of the item a hand-over moves or a readying readies, or
    the flask's catalog id, such as `oil_flask`.

    The player already used this id, so it reveals nothing about an item that isn't identified. It's `None` on a
    `magic.turning.fizzled` or a `battle.melee.fizzled` event, and on a `battle.missile.fizzled` event for a shot or
    a thrown weapon."""

    target_id: str | None = None
    """On a `magic.potion.fizzled` or a `battle.give.fizzled` event, the id of the member the potion or the item
    was for, the one id in the declaration's `targets`. On a `battle.wake.fizzled` event, the sleeper's id. On a
    `battle.melee.fizzled` or a `battle.missile.fizzled` event for an attack or a thrown flask that named a creature in
    `targets`, that creature's id. It's `None` on the
    other codes and events, and on an event from a log written before the field existed."""

    group_id: str | None = None
    """On a `battle.melee.fizzled` or a `battle.missile.fizzled` event, the id of the group the attack was aimed at,
    as the declaration's `target_group_id` gave it. It's `None` on the other codes."""

    group_label: str = ""
    """What to call one creature of the group in `group_id`, such as `"goblin"`: the
    [`EncounterGroupView.label`][osrlib.crawl.views.EncounterGroupView.label] the player view shows for it, from
    the same function. Empty when `group_id` is `None`, and on an event written by osrlib 2.18.0 or earlier."""

    group_label_plural: str = ""
    """What to call two or more creatures of the group in `group_id`, such as `"goblins"`: the
    [`EncounterGroupView.label_plural`][osrlib.crawl.views.EncounterGroupView.label_plural] the player view shows
    for it. Empty when `group_id` is `None`, and on an event written by osrlib 2.18.0 or earlier."""

    group_count: int | None = None
    """How many creatures of the group in `group_id` are alive when the declaration fizzles, as
    [`EncounterGroupView.count`][osrlib.crawl.views.EncounterGroupView.count] would show it then, from the same
    function. Read it with `group_label` and `group_label_plural` to word one creature or several. `None` when
    `group_id` is `None`, and on an event written by osrlib 2.18.0 or earlier."""

    reason: str
    """Why the declaration fizzled: the code of the first check that failed when the session checked it again.

    Any check the declaration passed at the start of the round can fail, so read the code and don't assume a
    cause. Some codes you may see:

    - `combat.attack.out_of_reach`: the member who declared a melee attack, or a strike with a staff, is farther
      than 5' from its group when the blow comes up. Either one gets it too when its group ran out of the battle,
      wherever the member stood.
    - `battle.declaration.not_in_front_rank`: the member who declared a melee attack is within 5' of its group
      but not in its front rank when the attack comes up. A melee attack gets this code only when the member is
      within 5', and `combat.attack.out_of_reach` otherwise.
    - `battle.declaration.unknown_group`: the group a wand, a shot, or a throw was aimed at left the battle.
    - `battle.declaration.no_target`: no living monster is left in the battle for a turning, or no living monster the
      member can see is left in the group a melee attack, a shot, or a throw was aimed at, for example because the
      party's missiles or spells killed them earlier in the round. A melee attack gets this code wherever the member
      stands, whether or not the member closed, because the session checks for a target before it checks the member's
      position.
    - `items.use.target_cannot_drink`: the member a potion was for died or turned to stone earlier in the round.
    - `session.command.member_incapacitated`: the member a hand-over was for can no longer act, for example
      because the member died or fell asleep earlier in the round.
    - `battle.declaration.member_out_of_reach`: the two members of a potion, a hand-over, a `wake`, or a staff of
      healing's touch no longer stand within 5' of each other.
    - `exploration.wake.not_asleep` and `party.member.dead`: the member a `wake` was for woke or died earlier in the
      round.
    - `items.curse.stuck`: an item a `ready_item` has to put away had its curse revealed earlier in the round.
    - `items.use.target_cannot_be_healed` and `items.use.target_healed_today`: the creature a staff of healing
      was to touch died or turned to stone, or the staff already healed it today.

    Match on it as you match on the code of a [`Rejection`][osrlib.core.validation.Rejection].
    [The rejection code reference][rejection-codes] explains each code.
    """
    item_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call the item in `item_id`, keyed by that id, such as `{"magic-item-0003": "wand"}`. Each name is the
    name that [`PlayerView.item_names`][osrlib.crawl.views.PlayerView.item_names] has for that id, so an
    unidentified magic item has its masked name, such as `"potion"` or `"shield with a faint aura"`, and never its
    true name. A fizzled declaration identifies nothing, so an unidentified item keeps its masked name. It's empty
    on a `magic.turning.fizzled` or a `battle.melee.fizzled` event, which has no item, on a `battle.missile.fizzled`
    event for a shot or a thrown weapon, and on a
    `battle.give.fizzled` event whose item has left the party. A client that replays an event log, or that didn't
    keep a view, can name the items from the event. It's also empty on an event from a log written before the field
    existed."""
    item_names_plural: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call two or more of each item in `item_names`, with the same keys, such as
    `{"magic-item-0003": "wands"}`, from
    [`PlayerView.item_names_plural`][osrlib.crawl.views.PlayerView.item_names_plural]. Use it with a count of your
    own."""
    valuable_names: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """The own name of each gem and piece of jewellery in `item_id` that has one, keyed by the same id, such as
    `{"valuable-0007": "Prior's chain of office"}`. Each name is the name that
    [`PlayerView.valuable_names`][osrlib.crawl.views.PlayerView.valuable_names] has for that id, so a piece that the
    treasure tables rolled isn't a key, and `item_names` names it by its kind. Only a `battle.give.fizzled` event can
    have a piece, one that a member still carries. Show the name in place of the kind in a list. It's empty on an event
    that lists no such piece, and on an event from a log that osrlib 2.16.0 or earlier wrote."""
    valuable_phrases: Annotated[Mapping[str, str], FrozenMap] = FrozenMap()
    """What to call each piece in `valuable_names` in the middle of a sentence, with its article and its case, keyed by
    the same id, such as `{"valuable-0007": "the Prior's chain of office"}`, from
    [`PlayerView.valuable_phrases`][osrlib.crawl.views.PlayerView.valuable_phrases]. Put it in place of the kind in a
    sentence, as in "Wren can't hand over the Prior's chain of office", and use `item_names` for the pieces that aren't
    keys."""


class SpellForgottenEvent(Event):
    """A caster forgot a memorized spell, because the caster no longer has room for it.

    [`forget_excess_memorized`][osrlib.core.spells.forget_excess_memorized] reports one of these for each copy the
    caster forgets. That happens when energy drain takes a caster's levels, and the caster has fewer spell slots
    than spells in memory. A caster who forgot two copies gets two events.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"magic.memory.forgotten"})
    """The only code this event uses."""

    event_type: Literal["spell_forgotten"] = "spell_forgotten"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "magic.memory.forgotten"
    """Fixed at `magic.memory.forgotten`."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the caster's memory is the player's to track."""

    caster_id: str
    """The entity id of the caster."""

    spell_id: str
    """The spell's content id."""

    reversed: bool = False
    """True when the forgotten copy was the spell's reversed form."""


class SpellBookUpdatedEvent(Event):
    """A new spell has gone into an arcane caster's spell book.

    [`add_spell_to_book`][osrlib.core.spells.add_spell_to_book] reports this. A caster may prepare only the
    spells in its book. Adding a spell to the book doesn't prepare it. Preparing is a separate step, which
    `memorize_spells` reports with a [`SpellsMemorizedEvent`][osrlib.core.events.SpellsMemorizedEvent].
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"magic.book.added"})
    """The only code this event uses."""

    event_type: Literal["spell_book_updated"] = "spell_book_updated"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "magic.book.added"
    """Fixed at `magic.book.added`."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the book belongs to the player."""

    caster_id: str
    """The entity id of the caster whose book gained the spell."""

    spell_id: str
    """The spell's content id."""


class TurningTypeOutcome(_Model):
    """How one kind of monster fared against a cleric's attempt to turn undead.

    `turn_undead` reads the turning table once for each kind of monster present, not once for each monster, and
    each of these is one reading. Read them from the `types` field of an
    [`UndeadTurnedEvent`][osrlib.core.events.UndeadTurnedEvent].
    """

    model_config = ConfigDict(frozen=True)

    template_id: str
    """The monster template's content id, like `"skeleton"`.

    The template can be one the players never saw, such as a creature disguised as another. The player's copy of the
    event that [`player_copy`][osrlib.crawl.events.player_copy] returns has this field empty. Read `family_id` and
    `group_ids` instead."""

    column: str | None = None
    """The turning table column this kind is read in, which depends on its Hit Dice. `None` when the kind is too
    strong to have a column, or isn't undead. The player's copy of the event has it `None`."""

    outcome: str
    """The result for this kind, as one of four strings.

    `turn` means the roll reached the threshold, or the table's entry is an automatic turn. `fail` means the roll
    fell short, the table's entry gives the cleric no chance, or the kind has no column. `destroy` means the
    table's entry at the cleric's level is an automatic destroy. `unaffected` means the monster isn't undead."""

    threshold: int | None = None
    """The 2d6 total the cleric needed for this kind. `None` when the table has an automatic result instead of
    a number. The threshold at the cleric's level identifies the column, so the player's copy of the event has it
    `None` too."""

    family_id: str | None = None
    """What the players see this kind as, for wording a line about it together with `outcome`.

    In a session, it's the [`EncounterGroupView.family_id`][osrlib.crawl.views.EncounterGroupView.family_id] that
    the player view shows for every group in `group_ids`, and `None` when those groups show different families or
    none. Called on its own, [`turn_undead`][osrlib.core.spells.turn_undead] has no groups, and it sets the
    template's [`family_id`][osrlib.core.monsters.MonsterTemplate.family_id]. `None` on an event recorded by osrlib
    2.14.1 or earlier."""

    group_ids: tuple[str, ...] = ()
    """The ids of the encounter groups with a creature of this kind that the turning reached, in the encounter's
    group order, as [`EncounterGroupView.id`][osrlib.crawl.views.EncounterGroupView.id] gives them. Read a group's
    `label` from the player view to name the kind as the players see it. A session fills it where it emits the
    event, and it's empty when you call [`turn_undead`][osrlib.core.spells.turn_undead] yourself, and on an event
    recorded by osrlib 2.14.1 or earlier."""


class UndeadTurnedEvent(Event):
    """A cleric tried to turn undead, and this is what happened.

    [`turn_undead`][osrlib.core.spells.turn_undead] reports one of these for each attempt. Turning takes two
    rolls. `turn_undead` reads the first on the turning table once for each kind of undead present. When any kind is
    turned or destroyed, a second roll sets how many Hit Dice of those kinds are affected. What then happens to each
    monster comes as separate events: a condition gained, or a death.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset(
        {"magic.turning.turned", "magic.turning.destroyed", "magic.turning.failed"}
    )
    """The three outcomes: `magic.turning.failed` when no kind was turned or destroyed, `magic.turning.turned`
    when monsters were turned, and `magic.turning.destroyed` when at least one was destroyed."""

    event_type: Literal["undead_turned"] = "undead_turned"
    """The fixed string that identifies this event class in a serialized event."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the player rolls the turning dice."""

    caster_id: str
    """The entity id of the cleric who tried to turn undead."""

    roll: int
    """The first 2d6, read on the turning table."""

    hd_pool: int | None = None
    """The second 2d6: how many Hit Dice of undead the turning affects. `None` when no kind was turned or
    destroyed, so no second roll was made.

    `turn_undead` takes the weakest undead first. When the next one has more Hit Dice than are left, the rest go
    unused, and it takes no other monster in its place."""

    types: tuple[TurningTypeOutcome, ...] = ()
    """One [`TurningTypeOutcome`][osrlib.core.events.TurningTypeOutcome] for each kind of monster present, in the
    order you listed the monsters."""

    affected_ids: tuple[str, ...] = ()
    """The entity ids of the monsters the second roll reached. When any kind was turned or destroyed, at least one
    monster is affected, even when the second roll was too low for it."""


class MagicDispelledEvent(Event):
    """A *dispel magic* ended the effects on its targets, except those that survived.

    [`cast_spell`][osrlib.core.spells.cast_spell] reports this when *dispel magic* resolves. Only effects marked
    dispellable can end: every effect a spell attaches is, and what a monster inflicts isn't. An effect cast by a
    higher-level caster gets a roll to survive, with a better chance the
    wider the gap in levels, so one dispel can end some effects and leave others. Each effect that ended also has
    an [`EffectReleasedEvent`][osrlib.core.events.EffectReleasedEvent], before this event.

    The ids are those of effects in the [`EffectsLedger`][osrlib.core.effects.EffectsLedger]. A crawl session keeps a
    *hold portal* and a *wizard lock* in a door's state, not in the ledger, so they have no id here, and a dispel that
    ends one reports it in a door event after this one.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"magic.dispel.resolved"})
    """The only code this event uses."""

    event_type: Literal["magic_dispelled"] = "magic_dispelled"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "magic.dispel.resolved"
    """Fixed at `magic.dispel.resolved`."""

    visibility: Visibility = Visibility.PLAYER
    """Player visibility: the players see the spell and what it ended."""

    caster_id: str
    """The entity id of the caster of *dispel magic*."""

    released_effect_ids: tuple[str, ...] = ()
    """The ids of the effects the spell ended. In the players' copy from
    [`player_copy`][osrlib.crawl.events.player_copy], they're the `released_player_effect_ids` when the event has
    them."""

    surviving_effect_ids: tuple[str, ...] = ()
    """The ids of the dispellable effects that survived their roll. In the players' copy, they're the
    `surviving_player_effect_ids` when the event has them."""

    released_player_effect_ids: tuple[str, ...] = ()
    """The ids the players know the ended effects by, in the order of `released_effect_ids`, or empty when no session
    has given them player ids.

    A [`GameSession`][osrlib.crawl.session.GameSession] gives each effect in the event a player id, from
    [`GameSession.player_effect_ids`][osrlib.crawl.session.GameSession.player_effect_ids], because the players see
    the spell end it or fail to. The players' copy from [`player_copy`][osrlib.crawl.events.player_copy] has these
    ids in `released_effect_ids` and this field empty."""

    surviving_player_effect_ids: tuple[str, ...] = ()
    """The ids the players know the surviving effects by, in the order of `surviving_effect_ids`, as
    `released_player_effect_ids` describes."""


class HiringReactionRolledEvent(Event):
    """How an applicant answered a character's offer to hire them as a retainer, with every roll made.

    [`roll_hiring_reaction`][osrlib.core.retainers.roll_hiring_reaction] returns one of these for each offer. The
    SRD's Retainer Hiring Reactions table has a "Roll again" result, and the function rolls again at once with the
    same modifiers, so one event can have several rolls. `rolls` lists them all, and `result` is the answer from the
    last one.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"retainer.hiring.rolled"})
    """The only code this event uses."""

    event_type: Literal["hiring_reaction_rolled"] = "hiring_reaction_rolled"
    """The fixed string that identifies this event class in a serialized event."""

    code: str = "retainer.hiring.rolled"
    """Fixed at `retainer.hiring.rolled`."""

    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: the referee rolls an applicant's reaction, and the players learn only the answer."""

    character_id: str
    """The entity id of the character who made the offer, as you passed it."""

    applicant_id: str
    """The id of the applicant who answered, as you passed it."""

    rolls: tuple[int, ...]
    """Every 2d6 total rolled, before the modifier, in the order rolled. The last one decided the answer. Each
    earlier one, with the modifier added, came up "Roll again"."""

    charisma_modifier: int = 0
    """The hiring character's CHA modifier to NPC reactions, from −2 to +2."""

    offer_modifier: int = 0
    """The modifier for the terms of the offer, from −2 for a poor offer to +2 for a generous one."""

    reputation_modifier: int = 0
    """The penalty for the hiring character's bad reputation: −2, −1, or 0 when they have none."""

    ill_will_modifier: int = 0
    """The penalty for an earlier applicant's ill will in the same settlement: −1, or 0 when there is none."""

    modifier: int = 0
    """The sum of the four modifiers, which was added to every roll."""

    total: int
    """The last roll plus `modifier`, which is the number osrlib looked up on the table. A total below 2 or above
    12 is in the table's lowest or highest band."""

    result: str
    """The applicant's answer, as a [`HiringReaction`][osrlib.core.retainers.HiringReaction] value: `ill_will`,
    `refused`, or `accepted`. It's never `roll_again`, because the function rolls until another result comes up."""

    loyalty_modifier: int = 0
    """What the answer adds to the loyalty the new retainer starts with: 1 on a total of 12 or more, and 0
    otherwise."""


class LoyaltyCheckedEvent(Event):
    """A retainer's loyalty check, and whether it passed.

    [`check_loyalty`][osrlib.core.retainers.check_loyalty] returns one of these each time a retainer checks loyalty.
    A retainer who fails will likely flee when the check was made in peril, and won't work for the character again
    when it was made after an adventure. Making either happen is up to you.
    """

    allowed_codes: ClassVar[frozenset[str]] = frozenset({"retainer.loyalty.passed", "retainer.loyalty.failed"})
    """The two outcomes: `retainer.loyalty.passed` and `retainer.loyalty.failed`."""

    event_type: Literal["loyalty_checked"] = "loyalty_checked"
    """The fixed string that identifies this event class in a serialized event."""

    visibility: Visibility = Visibility.REFEREE
    """Referee visibility: the referee keeps a retainer's loyalty score and rolls the check, and the players learn
    how it went from what the retainer does."""

    retainer_id: str
    """The entity id of the retainer who checked, as you passed it."""

    loyalty: int
    """The retainer's loyalty score, from 2 to 12, before the modifier."""

    roll: int
    """The 2d6 total."""

    modifier: int = 0
    """The adjustment to the loyalty score for this check. A positive one makes the check easier to pass."""

    passed: bool
    """Whether the retainer stays loyal: the roll was at or under `loyalty` plus `modifier`."""

    cause: str | None = None
    """Why the check was made, as the short code the caller passed, or `None` when the caller passed none. A
    session passes the value of a [`LoyaltyCheckCause`][osrlib.crawl.party.LoyaltyCheckCause]: `employer_fell`,
    `half_fallen`, `ruling`, or `after_adventure`. An event from a log written before the field existed has `None`."""


KERNEL_EVENT_CLASSES: tuple[type[Event], ...] = (
    InitiativeRolledEvent,
    AttackRolledEvent,
    DamageDealtEvent,
    DamageAbsorbedEvent,
    SavingThrowRolledEvent,
    MoraleCheckedEvent,
    ReactionRolledEvent,
    ConditionGainedEvent,
    ConditionRemovedEvent,
    EffectAttachedEvent,
    EffectTickedEvent,
    EffectExpiredEvent,
    EffectReleasedEvent,
    HealingAppliedEvent,
    DeathEvent,
    EquipmentDestroyedEvent,
    LevelDrainedEvent,
    MonsterRevivedEvent,
    HitPointsReportedEvent,
    TargetsSelectedEvent,
    SpellsMemorizedEvent,
    SpellCastEvent,
    SpellDisruptedEvent,
    DeclarationFizzledEvent,
    SpellForgottenEvent,
    SpellBookUpdatedEvent,
    UndeadTurnedEvent,
    MagicDispelledEvent,
    MirrorImageDestroyedEvent,
    HiringReactionRolledEvent,
    LoyaltyCheckedEvent,
)
"""Every event class of the core rules, as a tuple, in the order this module defines them.

osrlib calls the core rules the kernel, so these are its kernel events. Iterate the tuple when you need every
class rather than one event: to build a table of handlers, to generate a JSON Schema for each class, or to check
that your program handles every class. The same classes make up
[`KernelEvent`][osrlib.core.events.KernelEvent], which is what you annotate and validate with.

It has only the core rules' events. For those and the crawl's events, use
[`ALL_EVENT_CLASSES`][osrlib.crawl.events.ALL_EVENT_CLASSES].

```python
from osrlib.core.events import KERNEL_EVENT_CLASSES

by_type = {cls.model_fields["event_type"].default: cls for cls in KERNEL_EVENT_CLASSES}
assert by_type["damage_dealt"].__name__ == "DamageDealtEvent"
```
"""

KernelEvent = Annotated[
    InitiativeRolledEvent
    | AttackRolledEvent
    | DamageDealtEvent
    | DamageAbsorbedEvent
    | SavingThrowRolledEvent
    | MoraleCheckedEvent
    | ReactionRolledEvent
    | ConditionGainedEvent
    | ConditionRemovedEvent
    | EffectAttachedEvent
    | EffectTickedEvent
    | EffectExpiredEvent
    | EffectReleasedEvent
    | HealingAppliedEvent
    | DeathEvent
    | EquipmentDestroyedEvent
    | LevelDrainedEvent
    | MonsterRevivedEvent
    | HitPointsReportedEvent
    | TargetsSelectedEvent
    | SpellsMemorizedEvent
    | SpellCastEvent
    | SpellDisruptedEvent
    | DeclarationFizzledEvent
    | SpellForgottenEvent
    | SpellBookUpdatedEvent
    | UndeadTurnedEvent
    | MagicDispelledEvent
    | MirrorImageDestroyedEvent
    | HiringReactionRolledEvent
    | LoyaltyCheckedEvent,
    Field(discriminator="event_type"),
]
"""The union of every event class of the core rules, told apart by `event_type`.

Annotate with it where a value is one event of the core rules and you want its exact class back. Pass it to a
pydantic `TypeAdapter` to validate serialized events. Pydantic reads `event_type` and goes straight to the right
class instead of trying each in turn, and the JSON Schema it generates lists which class each `event_type` means, for
programs that read the schema.

To read back a stored log, call [`parse_event`][osrlib.core.events.parse_event] instead. It validates the same
way, but returns `None` for an event type or a code your version of osrlib doesn't define, rather than raising. Annotate
with [`Event`][osrlib.core.events.Event] instead where any event will do.

```python
from pydantic import TypeAdapter

from osrlib.core.events import DamageDealtEvent, KernelEvent

adapter = TypeAdapter(KernelEvent)
payload = DamageDealtEvent(target_id="monster-0001", amount=5).model_dump(mode="json")
assert isinstance(adapter.validate_python(payload), DamageDealtEvent)
```
"""


def _classes_by_type(classes: Iterable[type[Event]]) -> dict[str, type[Event]]:
    """Index event classes by their `event_type`."""
    return {cls.model_fields["event_type"].default: cls for cls in classes}


@cache
def _kernel_classes_by_type() -> dict[str, type[Event]]:
    return _classes_by_type(KERNEL_EVENT_CLASSES)


def _parse_record(data: Mapping[str, object], classes: Mapping[str, type[Event]], label: str) -> Event | None:
    """Validate one stored event against the class for its type, or return `None` for a type or code it doesn't know.

    A well-formed code that the class doesn't declare comes from a newer osrlib, which can add codes within a
    schema version, so it counts as unknown. A code in the wrong format, or any other field that doesn't fit the
    class, is an error in the record.
    """
    from osrlib.errors import ContentValidationError

    if not isinstance(data, Mapping):
        raise ContentValidationError(f"a stored {label} must be a mapping, not {type(data).__name__}")
    event_type = data.get("event_type")
    cls = classes.get(event_type) if isinstance(event_type, str) else None
    if cls is None:
        return None
    code = data.get("code")
    if (
        isinstance(code, str)
        and cls.allowed_codes
        and code not in cls.allowed_codes
        and _CODE_PATTERN.fullmatch(code) is not None
    ):
        return None
    if problem := _costly_keys_problem(data):
        raise ContentValidationError(f"malformed {label}: {problem}")
    try:
        return cls.model_validate(data)
    except ValidationError as error:
        raise ContentValidationError(f"malformed {label}: {_parse_problems(error)}") from error


def parse_event(data: Mapping[str, object]) -> Event | None:
    """Turn one stored event back into its class, or return `None` if your version of osrlib doesn't define it.

    Use this to read a saved log, or events sent from another program. A newer osrlib can add event types, and
    message codes on an existing type, within the same schema version. This function returns `None` for an event
    whose type your version doesn't define, or whose type it defines without that code. So an older release can
    read a log a newer one wrote, except for the events the older one has no class or code for. Leave out the
    `None` results and go on.

    It reads only the core rules' events. To read a log that also has crawl events, call
    [`parse_any_event`][osrlib.crawl.events.parse_any_event], which reads both. Neither reads an event class you
    defined yourself.

    Args:
        data: One event as a mapping, in the form `model_dump` produces.

    Returns:
        The event as an instance of its class, or `None` when the mapping's `event_type` is missing or isn't one
        your version of osrlib defines, or when its `code` is a well-formed code that the class doesn't list in
        `allowed_codes`.

    Raises:
        osrlib.errors.ContentValidationError: If osrlib defines the event type and the code, but the rest of the
            mapping doesn't fit the class, like a required field that's missing or a code in the wrong format. A
            broken event of a known type is an error in the log, so `parse_event` raises rather than skipping it.
            The message lists the first 20 problems. It's also raised when `data` isn't a mapping, such as a JSON
            array or number, and when it has a key of more than 200 characters with many values under it.

    Examples:
        ```python
        from osrlib.core.events import DamageDealtEvent, parse_event

        event = DamageDealtEvent(target_id="monster-0001", attacker_id="hild", amount=5, rolls=(5,))
        assert parse_event(event.model_dump(mode="json")) == event

        # An event type from a release this one predates is skipped, not an error.
        assert parse_event({"event_type": "something_newer", "code": "x.y", "visibility": "player"}) is None

        # So is a code that a later release added to a type this one defines.
        newer = {**event.model_dump(mode="json"), "code": "combat.damage.doubled"}
        assert parse_event(newer) is None
        ```
    """
    return _parse_record(data, _kernel_classes_by_type(), "kernel event")

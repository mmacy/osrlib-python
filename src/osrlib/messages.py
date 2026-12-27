"""Turn an event into a line of English.

osrlib puts no prose in an event. A [`GameSession`][osrlib.crawl.session.GameSession]
responds to a command with typed events made of structured facts, like who attacked, what they
rolled, and how much damage they dealt, and you decide what a player reads. This
module is the default formatter that comes with osrlib.
[`format_message`][osrlib.messages.format_message] takes an event and returns a plain
English sentence, so you can print a session's output before you write a renderer of your
own.

The event's `code` determines the line you get. A code is a dotted name like
`combat.attack.hit` that identifies the outcome the event records, and this module has one
template per code. Every event class declares the codes it can use in `allowed_codes`, and
[`ALL_EVENT_CLASSES`][osrlib.crawl.events.ALL_EVENT_CLASSES] lists every event class, so
`{code for cls in ALL_EVENT_CLASSES for code in cls.allowed_codes}` is every code osrlib
defines.
[The message code reference](https://mmacy.github.io/osrlib-python/reference/message-codes/)
lists the same codes with the event class of each one, its default visibility, and its
template. Read it when you decide which codes to handle differently.

Use this formatter for a log, a transcript, a debugging view, or the first working version
of a game. When you want your own wording, replace the whole formatter: read the event's
fields and write your own line, or pass the event to a narrator. There's nothing here to
configure, no way to register a template, and no translation. You have the same structured
fields this formatter reads, so you can write any wording you like. Party members and
creatures come out as ids, like `orc-1`, because an event refers to them by id. Where an event
contains the name the players know a thing by, the line uses it: an item's name from the event's
`item_names`, a group's label and count, an area's name, and the display names that the quest
and objective events take from the adventure's author. An event from an older log that has no
such name gets the id instead.

`format_message` only builds a string. It reads no files, makes no calls, and changes nothing,
so you can call it on any event from any source.

[`format_finding`][osrlib.messages.format_finding] does the same for the findings of
[`review_adventure`][osrlib.crawl.review.review_adventure], which says what's wrong with an adventure before anyone
plays it.

Typical usage:

```python
from osrlib.core.events import DamageDealtEvent
from osrlib.messages import format_message

event = DamageDealtEvent(target_id="orc-1", attacker_id="hild", amount=5)
print(format_message(event))
# orc-1 takes 5 damage from hild.
```
"""

from collections.abc import Callable, Mapping
from typing import Any

from osrlib.core.clock import ROUNDS_PER_DAY
from osrlib.core.events import (
    AttackRolledEvent,
    DamageAbsorbedEvent,
    DamageDealtEvent,
    Event,
    HiringReactionRolledEvent,
    InitiativeRolledEvent,
    LoyaltyCheckedEvent,
    MoraleCheckedEvent,
    SavingThrowRolledEvent,
    SpellCastEvent,
    SpellsMemorizedEvent,
    UndeadTurnedEvent,
)
from osrlib.crawl.events import HealingPurchasedEvent
from osrlib.crawl.review import FindingCode, ReviewFinding

__all__ = [
    "format_finding",
    "format_message",
]


def _entered(event: Any) -> str:
    """The arrival line, which describes a stairs crossing as the climb or descent it was.

    The event's `via` is the only source of the direction. No other field gives the direction
    the party went, and the party's current position doesn't help when a line is rendered from the log
    later. The kinds without a direction (a trapdoor, a chute, a passage, a
    trap, the entrance, a referee's placement) get the plain arrival line. A stairs crossing into
    another dungeon still includes the dungeon's name, because the level number alone wouldn't
    show the change of dungeon.

    An area entry names the area by its `area_name` in quotation marks, as in `The party enters the area "Guard
    room" (level 1).`, because an author writes area names in sentence case. An area entry without one, from an
    older save or for an area with no authored name, names the area by its id.

    The line names the town or the dungeon by the event's `display_name`. An event without one, from
    a save written before the field existed or for a dungeon with no authored name, names a dungeon
    by its id and the town by the word alone. A name that is only spaces counts as none, and a line
    that ends with a name ending in its own `.`, `!`, or `?` gets no second stop. The line for coming
    out on the road names no place, because the hex has a line of its own.
    """
    name = event.display_name.strip()
    if event.location_kind == "town":
        return _sentence(f"The party enters {name}") if name else "The party enters town."
    if event.location_kind == "wilderness":
        return "The party takes to the road."
    place = name or event.location_id
    verb = {"stairs_up": "climbs", "stairs_down": "descends"}.get(event.via or "")
    if verb is not None and event.level_number is not None:
        if event.location_kind == "dungeon":
            return f"The party {verb} into {place}, level {event.level_number}."
        return _sentence(f"The party {verb} to level {event.level_number} of {place}")
    if event.location_kind == "level" and event.level_number is not None:
        return _sentence(f"The party enters level {event.level_number} of {place}")
    area_name = getattr(event, "area_name", "").strip()
    if event.location_kind == "area" and area_name:
        return f'The party enters the area "{area_name}"' + (
            f" (level {event.level_number})." if event.level_number is not None else "."
        )
    kind = "" if name else f"{event.location_kind} "
    return (
        f"The party enters {kind}{place}"
        + (f" (level {event.level_number})" if event.level_number is not None else "")
        + "."
    )


def _sentence(text: str) -> str:
    """End `text` with a full stop, unless it already ends with one, an exclamation mark, or a question mark."""
    return text if text.endswith((".", "!", "?")) else f"{text}."


def _detection(event: Any) -> str:
    """Format a hidden roll, with a thief skill's chance as a percentage and any other chance as a chance in 6.

    The thief skills roll d%, and the listening, search, and trap-spring checks roll a d6.
    """
    percentile = event.kind in ("open_locks", "treasure_traps", "hide_in_shadows", "move_silently")
    chance = f"{event.chance}%" if percentile else f"{event.chance}-in-6"
    who = f", {event.character_id}" if event.character_id else ""
    rolled = event.roll if event.roll is not None else "no die"
    outcome = "Success." if event.passed else "Failure."
    return f"Detection roll ({event.kind}{who}): {rolled} vs {chance}. {outcome}"


def _initiative(event: InitiativeRolledEvent) -> str:
    rolled = ", ".join(f"{entry.key} {entry.total}" for entry in event.entries)
    fixed = "".join(f" {entry.key} always {entry.place}, no roll." for entry in event.fixed)
    return f"Initiative ({event.mode}): {rolled}.{fixed} Order: {', '.join(event.order)}."


def _defender(event: AttackRolledEvent) -> str:
    """The defender's id, as "the retreating" defender when the attack was on a defender who turned to run."""
    return f"the retreating {event.defender_id}" if event.defender_retreating else event.defender_id


def _arithmetic(event: AttackRolledEvent | SavingThrowRolledEvent) -> str:
    """The roll and what it was measured against, or the bare roll where the players' copy withholds the numbers.

    The copy of an attack or a save of a companion the referee controls has `None` in the numbers that state the
    companion's sheet (see `player_copy`).
    """
    rolled = f"rolled {event.roll}" if event.modifier is None else f"rolled {event.roll}{event.modifier:+d}"
    if isinstance(event, AttackRolledEvent) and event.total is not None and event.modifier is not None:
        rolled += f" = {event.total}"
    return rolled if event.required is None else f"{rolled}, needing {event.required}"


def _attack_hit(event: AttackRolledEvent) -> str:
    natural = " (natural 20)" if event.natural == 20 else ""
    verb = "back-stabs" if event.back_stab else "hits"
    at_range = " at range" if event.missile else ""
    return (
        f"{event.attacker_id} {verb} {_defender(event)}{at_range} with {event.attack_name}: "
        f"{_arithmetic(event)}{natural}."
    )


def _attack_missed(event: AttackRolledEvent) -> str:
    natural = " (natural 1)" if event.natural == 1 else ""
    attempt = f"a back-stab on {_defender(event)}" if event.back_stab else _defender(event)
    at_range = " at range" if event.missile else ""
    return f"{event.attacker_id} misses {attempt}{at_range} with {event.attack_name}: {_arithmetic(event)}{natural}."


def _attack_auto(event: AttackRolledEvent) -> str:
    if event.back_stab:
        return (
            f"{event.attacker_id} back-stabs the helpless {event.defender_id} with {event.attack_name}. No roll needed."
        )
    return f"{event.attacker_id} strikes the helpless {event.defender_id} with {event.attack_name}. No roll is needed."


def _damage(event: DamageDealtEvent) -> str:
    by = f" from {event.attacker_id}" if event.attacker_id else ""
    return f"{event.target_id} takes {event.amount} damage{by}."


def _absorbed(event: DamageAbsorbedEvent) -> str:
    by = f"{event.attacker_id}'s attack" if event.attacker_id else "The attack"
    return f"{by} has no effect on {event.target_id}."


def _save(event: SavingThrowRolledEvent, outcome: str) -> str:
    return f"{event.target_id} {outcome} a save versus {event.category}: {_arithmetic(event)}."


def _morale(event: MoraleCheckedEvent, outcome: str) -> str:
    """The morale line: the score, the bonus or penalty to it when there is one, the roll, and how the check went."""
    modifier = f"{event.modifier:+d}" if event.modifier else ""
    return f"Morale check for {event.subject} (ML {event.score}{modifier}): rolled {event.roll}, so {outcome}."


def _morale_held(event: MoraleCheckedEvent) -> bool:
    """Whether the side keeps fighting: `held`, or the score for an event from a save made before `held` existed."""
    return event.score >= 12 if event.held is None else event.held


def _hiring(event: HiringReactionRolledEvent) -> str:
    """The hiring line: every roll, the modifier, the total the last roll came to, and the answer."""
    answers = {"ill_will": "ill will", "refused": "offer refused", "accepted": "offer accepted"}
    answer = answers.get(event.result, event.result)
    if event.loyalty_modifier:
        answer += f", {event.loyalty_modifier:+d} loyalty"
    rolls = ", ".join(str(roll) for roll in event.rolls)
    return (
        f"Hiring roll for {event.applicant_id}, offered by {event.character_id}: "
        f"rolled {rolls}, {event.modifier:+d} = {event.total} ({answer})."
    )


def _loyalty(event: LoyaltyCheckedEvent, outcome: str) -> str:
    """The loyalty line: the score, the modifier when there is one, the roll, and how the check went."""
    modifier = f"{event.modifier:+d}" if event.modifier else ""
    return (
        f"Loyalty check for {event.retainer_id} (loyalty {event.loyalty}{modifier}): rolled {event.roll}, so {outcome}."
    )


def _memorized(event: SpellsMemorizedEvent) -> str:
    prepared = [f"{copy.spell_id} (reversed)" if copy.reversed else copy.spell_id for copy in event.prepared]
    return f"{event.caster_id} memorizes: {_listed(prepared) or 'nothing'}."


def _cast_mode(event: SpellCastEvent) -> str:
    """The cast mode's label, or its key for an event recorded before the event contained the label."""
    return event.mode_display_name or event.mode


def _cast(event: SpellCastEvent) -> str:
    spell = f"{event.spell_id} (reversed)" if event.reversed else event.spell_id
    at = f" at {_listed(list(event.target_ids))}" if event.target_ids else ""
    manual = ". The effect is narrated, not automated" if event.manual else ""
    return f"{event.caster_id} casts {spell} [{_cast_mode(event)}]{at}{manual}."


def _cast_no_effect(event: SpellCastEvent) -> str:
    spell = f"{event.spell_id} (reversed)" if event.reversed else event.spell_id
    return f"{event.caster_id} casts {spell} [{_cast_mode(event)}]. It has no effect."


def _healing_purchased(event: HealingPurchasedEvent) -> str:
    """The temple line, which lists the payers unless the treated member paid alone."""
    line = f"{event.character_id} purchases {event.service} at the temple for {event.cost_gp} gp"
    if event.payers == (event.character_id,):
        return line + "."
    return line + _shared_cost(event.payers, event.payments_gp) + "."


def _shared_cost(payers: tuple[str, ...], payments_gp: tuple[int, ...]) -> str:
    """Who paid how much, like `", paid by a 3 gp and b 1 gp"`, or nothing when the event names no payer."""
    if not payers:
        return ""
    paid = zip(payers, payments_gp, strict=True)
    return ", paid by " + _listed([f"{payer} {amount} gp" for payer, amount in paid])


_REST_ENDINGS = {
    "completed": "",
    "interrupted": " when monsters interrupt it",
    "food": ", because the food won't last another day for everyone",
    "water": ", because the party has no water",
    "death": ", because a member has died",
    "changed": ", because the party's situation has changed",
}
"""How the message for `exploration.rest.ended` ends, by the event's `reason`."""


def _march_time(rounds: int) -> str:
    """Show whole hours and minutes, with a minimum of one minute."""
    hours, minutes = divmod(max(rounds // 6, 1), 60)
    parts = [f"{count} {unit}{'' if count == 1 else 's'}" for count, unit in ((hours, "hour"), (minutes, "minute"))]
    return " ".join(part for part, count in zip(parts, (hours, minutes), strict=True) if count)


def _day_of_flight(event) -> str:
    ran = f"runs {event.direction}" if event.direction else "runs without leaving the hex"
    return f"The party {ran} for {'a day' if event.day == 1 else 'another day'}"


def _listed(parts: list[str]) -> str:
    """Parts joined as an English list, like `"a and b"` or `"a, b, and c"`, with "and" before the last part.

    A list of three or more parts has a comma before its "and", the serial comma.
    """
    if len(parts) <= 2:
        return " and ".join(parts)
    return ", ".join(parts[:-1]) + ", and " + parts[-1]


def _encounter_started(event: Any) -> str:
    """The encounter line, which names each group, like `"Encounter: 2 goblins and 3 orcs at 40'."`.

    An event recorded before osrlib 2.7.0 has no group fields, so its line names the first group and counts the
    creatures of every group.
    """
    if event.group_labels:
        groups = zip(event.group_counts, event.group_labels, event.group_labels_plural, strict=True)
        seen = _listed([f"{count} {label if count == 1 else plural}" for count, label, plural in groups])
    else:
        seen = f"{event.count} {event.monster_name if event.count == 1 else event.monster_name_plural}"
    return (
        f"Encounter: {seen} at {event.distance_feet}'"
        + ("; the party is surprised" if event.party_surprised else "")
        + ("; the monsters are surprised" if event.monsters_surprised else "")
        + "."
        + (f" {event.description}" if event.description else "")
    )


def _monsters_spawned(event: Any) -> str:
    """The referee line for a spawn, like `"Spawned 2 goblins: monster-0001 and monster-0002."`.

    An event recorded before osrlib 2.7.0 has no display name, so its line names the template by its id.
    """
    count = len(event.monster_ids)
    if event.display_name:
        what = f"{count} {event.display_name if count == 1 else event.display_name_plural}"
    else:
        what = f"{count} {'monster' if count == 1 else 'monsters'} from the {event.template_id} template"
    return f"Spawned {what}: {_listed(list(event.monster_ids))}."


def _pile_parts(coins: Any) -> list[str]:
    """A pile of coins, one part per denomination, like `["3 gp", "4 sp"]`, or `["no coins"]` for an empty pile."""
    parts = [
        f"{count} {denomination}"
        for denomination in ("pp", "gp", "ep", "sp", "cp")
        if (count := getattr(coins, denomination))
    ]
    return parts or ["no coins"]


def _coin_parts(event: Any) -> list[str]:
    """The coins an event moved, one part per denomination, like `["3 gp", "4 sp"]`, or `[]` for none.

    An event recorded before osrlib 2.7.0 has no `coins`, so its one part comes from its
    `coins_gp_value`.
    """
    parts = [
        f"{count} {denomination}"
        for denomination in ("pp", "gp", "ep", "sp", "cp")
        if (count := getattr(event.coins, denomination))
    ]
    if not parts and event.coins_gp_value:
        parts = [f"{event.coins_gp_value} gp"]
    return parts


def _coins(event: Any) -> str:
    """The coins an event moved, by denomination, like `"3 gp and 4 sp in coin"`, or `""` for none."""
    parts = _coin_parts(event)
    return f"{_listed(parts)} in coin" if parts else ""


def _item_parts(event: Any, ids: Any) -> list[str]:
    """The items an event lists by `ids`, named, like `["6 torches", "the Prior's chain of office", "a potion"]`.

    Each name comes once, with its count: the event's `item_quantities` when it has them, or how many times `ids`
    lists the id, summed over the ids with that name, so two gems read "2 gems". A count of one takes an indefinite
    article unless its name starts with an uppercase letter or a digit. A valuable with a name of its own takes its
    phrase from `valuable_phrases` as it is, and every other item takes its name from `item_names` and
    `item_names_plural`, so an unidentified item keeps its masked name. An event recorded before the events named
    their items has no `item_names`, and its parts are its ids, as they were.

    A purchase lists an id once for each lot it bought, such as `torch` once for six torches, so a purchase recorded
    before the events stated `item_quantities` gives no unit count. Its parts are the names without a number, the
    plural name when the purchase listed the id more than once.
    """
    names = getattr(event, "item_names", None) or {}
    if not names:
        return list(ids)
    plurals = getattr(event, "item_names_plural", None) or {}
    phrases = getattr(event, "valuable_phrases", None) or {}
    quantities = getattr(event, "item_quantities", None) or {}
    numbered = bool(quantities) or getattr(event, "origin", None) != "purchase"
    counts: dict[str, int] = {}
    for item_id in ids:
        counts[item_id] = counts.get(item_id, 0) + 1
    # Items under the same name make one part, so two gems read "2 gems". A named valuable is a part of its own.
    parts: dict[str, list] = {}
    for item_id, listed in counts.items():
        if item_id in phrases:
            parts[f"valuable:{item_id}"] = [phrases[item_id], None, 0]
            continue
        name = names.get(item_id, item_id)
        part = parts.setdefault(f"name:{name}", [name, plurals.get(item_id, name), 0])
        part[2] += quantities.get(item_id, listed)
    return [_counted(name, plural, count, numbered) for name, plural, count in parts.values()]


def _counted(name: str, plural: str | None, count: int, numbered: bool = True) -> str:
    """One part of an item list: `"6 torches"`, `"an iron spike"`, or a phrase as it is when `plural` is `None`.

    A count of one takes "a" or "an" when its name starts with a lowercase letter, as in `"a potion"`, and prints the
    name alone when it starts with an uppercase letter or a digit, as in `"Brass key"` or `"50' coil of rope"`. A
    larger count prints the number and the plural name. When `numbered` is `False`, the part has no number and no
    article: the name for a count of one, and the plural name for more.
    """
    if plural is None:
        return name
    if count == 1:
        if numbered and name[:1].islower():
            return f"{'an' if name[0] in 'aeiou' else 'a'} {name}"
        return name
    return f"{count} {plural}" if numbered else plural


def _destroyed_parts(event: Any) -> list[str]:
    """The items an `EquipmentDestroyedEvent` lists, by `destroyed_item_ids`, or by the older `item_names` form."""
    if not event.destroyed_item_ids:
        return list(event.item_names)
    names = _Names(event.destroyed_item_names, event.destroyed_item_names_plural)
    return _item_parts(names, event.destroyed_item_ids)


class _Names:
    """An item event's names under the field names `_item_parts` reads, for an event that keeps them under others."""

    def __init__(self, item_names: Any, item_names_plural: Any) -> None:
        self.item_names = item_names
        self.item_names_plural = item_names_plural


def _item_name(event: Any, item_id: str) -> str:
    """One item an event names, like `"the potion"`, or its id for an event recorded before the events named items."""
    name = (getattr(event, "item_names", None) or {}).get(item_id)
    return f"the {name}" if name else item_id


def _goods(event: Any) -> str:
    """The items and coins an event moved, like `"6 torches, a potion, 3 pp, and 40 cp in coin"`.

    With coins, the items and the denominations make one list, with "and" before the last part. Items
    alone make the same kind of list, like `"a brass key and a toll token"`.
    """
    items = _item_parts(event, event.item_ids)
    coins = _coin_parts(event)
    if not coins:
        return _listed(items)
    return _listed([*items, *coins]) + " in coin"


_LIGHT_SOURCE_WORDS = {"light": "magical light", "continual_light": "continual light", "oil": "pool of oil"}
"""Words for the `LightEvent.source` values that aren't English: a spell's light, which has no item and is named by
its effect kind, and the oil a `LightSource` sets alight."""


def _light_source(source: str) -> str:
    """A light's source in words, like `"torch"` or `"continual light"` for the effect kind `continual_light`."""
    return _LIGHT_SOURCE_WORDS.get(source, source)


def _tries(count: int) -> str:
    """A count of tinder box strikes, like `"1 try"` or `"4 tries"`."""
    return f"{count} try" if count == 1 else f"{count} tries"


def _change(event: Any) -> str:
    """The change a payment by value gave back, such as `" and gets 1 ep back in change"`, or `""` for none."""
    parts = [
        f"{count} {denomination}"
        for denomination in ("pp", "gp", "ep", "sp", "cp")
        if (count := getattr(event.change, denomination))
    ]
    return f" and gets {_listed(parts)} back in change" if parts else ""


def _xp_awarded(event: Any) -> str:
    """The award line, which says the rest was lost when the one-level limit cut the award."""
    gained = event.modified_award if event.gained is None else event.gained
    share = "" if event.xp_share_pct == 100 else f", {event.xp_share_pct}% share"
    line = f"{event.character_id} gains {gained} XP (base {event.award}{share}), now level {event.level_after}."
    if event.clamped:
        line += " The rest is lost to the one-level limit."
    return line


def _kind_name(kind: Any) -> str:
    """A member kind as prose, such as `"player character"`."""
    return str(getattr(kind, "value", kind)).replace("_", " ")


def _controller(controller_id: str | None) -> str:
    """Who gives a member's orders: the controller's id, or the referee for `None`."""
    return "the referee" if controller_id is None else controller_id


def _member_added(event: Any) -> str:
    """The joining line, without the level for a companion who joins under the referee's control or a normal human.

    `shown_class_id` marks the first: the players' copy has the class they see and no level, and the referee's line
    leaves the level out too, so the two lines differ only in the class. A normal human's level is a real 0, but a
    line that names it says nothing the class doesn't, so it's left out too.
    """
    shows_level = event.shown_class_id is None and event.level > 0
    described = f"a level {event.level} {event.class_id}" if shows_level else f"a {event.class_id}"
    verb = "rejoins" if getattr(event, "returned", False) else "joins"
    line = f"{event.name}, {described}, {verb} the party as {event.character_id}"
    return line + ("." if _kind_name(event.kind) == "player character" else f", a {_kind_name(event.kind)}.")


def _control_changed(event: Any) -> str:
    """The control line, which says a member gives their own orders when they became a player character."""
    if event.controller_id == event.character_id:
        return f"{event.character_id} now gives their own orders."
    return f"{_controller(event.controller_id)} now gives {event.character_id}'s orders."


_DESERTION_CAUSES = {
    "employer_fell": "their employer has fallen",
    "half_fallen": "half the party has fallen",
    "ruling": "the danger is too great",
}
"""What a deserting retainer's line says of each cause of the loyalty check they failed."""


def _desertion_cause(event: Any) -> str | None:
    """What the line says of the event's `cause`, or `None` when the event has none."""
    return _DESERTION_CAUSES.get(str(getattr(event.cause, "value", event.cause)))


def _deserting(event: Any) -> str:
    """The desertion line: who deserts, why when the event says, and who gives their orders from now on."""
    cause = _desertion_cause(event)
    reason = f": {cause}" if cause else ""
    return (
        f"{event.character_id} deserts{reason}. {_controller(event.controller_id).capitalize()} now gives their orders."
    )


def _declaration_dropped(event: Any) -> str:
    """The line for a dropped cast: who gave up which spell, or a scroll, and why."""
    if event.scroll:
        given_up = "reading a scroll"
    else:
        given_up = f"casting {event.spell_id}" + (" (reversed)" if event.reversed else "")
    reasons = {"deserting": "and flees, deserting the party", "confused": "in confusion"}
    return f"{event.character_id} gives up {given_up} {reasons.get(event.cause, 'and flees in fear')}."


_LEAVE_VERBS = {
    "deserted": "deserts the party",
    "quit": "quits the party",
    "dismissed": "is dismissed from the party",
    "left": "parts from the party",
    "left_behind": "is left behind",
    "retired": "retires from the party",
}
"""How the line for a member who left words each reason but `removed`, which reads "leaves the party"."""


def _member_removed(event: Any) -> str:
    """The departure line: who left and why, whose removal took them, and who has their belongings."""
    reason = getattr(event, "reason", "removed")
    reason = str(getattr(reason, "value", reason))
    verb = _LEAVE_VERBS.get(reason, "leaves the party")
    # A member who leaves in good order keeps their own gear and hands over only their coins and treasure.
    took = "their coins and treasure" if reason in ("quit", "dismissed", "left") else "their belongings"
    return (
        f"{event.name} {verb}"
        + (f" with {event.removed_with}" if event.removed_with else "")
        + (f", and {event.given_to} takes {took}." if event.given_to else ".")
    )


def _recruit_rolled(event: Any) -> str:
    """The recruit's six scores, in the order the abilities are rolled."""
    scores = ", ".join(f"{ability.name} {score}" for ability, score in event.ability_rolls.scores.items())
    return f"A new adventurer comes forward in town: {scores}."


def _retainer_set(event: Any) -> str:
    """The retainer's terms, with what they're owed and whether they're deserting, and why, when each applies."""
    line = (
        f"{event.character_id} serves {event.employer_id} for {event.wage_cp_per_day} cp a day, "
        f"{event.treasure_share_pct}% of a share of treasure, and {event.xp_share_pct}% of their XP."
    )
    if event.owed_cp:
        line += f" They are owed {event.owed_cp} cp."
    if event.deserting:
        cause = _desertion_cause(event)
        line += f" They mean to leave: {cause}." if cause else " They mean to leave."
    return line


def _paid_by(event: Any) -> str:
    """The purses that paid a retainer, as `" from character-0001's purse"`, or nothing when none paid."""
    if not event.payers:
        return ""
    purses = [f"{payer}'s" for payer in event.payers]
    return f" from {_listed(purses)} purse" + ("s" if len(purses) > 1 else "")


def _applicants_found(event: Any) -> str:
    """The search line: what the day cost, and each person for hire with what they ask."""
    line = "The party spends a day looking for retainers"
    if event.fee_gp:
        paid = zip(event.payers, event.payments_gp, strict=True)
        line += f", for {event.fee_gp} gp"
        if len(event.payers) > 1:
            line += " paid by " + _listed([f"{payer} {amount} gp" for payer, amount in paid])
    if not event.applicants:
        return line + ". Nobody is for hire."
    found = [
        f"{applicant.name} ({applicant.applicant_id}), a level {applicant.level} {applicant.class_id} who asks "
        f"{applicant.wage_cp_per_day} cp a day and {applicant.treasure_share_pct}% of a share of treasure"
        for applicant in event.applicants
    ]
    return line + ". For hire: " + "; ".join(found) + "."


def _offer(event: Any) -> str:
    """The terms of an offer, for the three lines that answer one."""
    return (
        f"{event.character_id}'s offer of {event.wage_cp_per_day} cp a day and {event.treasure_share_pct}% of a "
        "share of treasure"
    )


def _class_chosen(event: Any) -> str:
    """The class line: the class a normal human took, and what it gave and took away."""
    line = f"{event.character_id} takes up the {event.class_id} class at level {event.level}"
    if event.hp_gained:
        line += f", gaining {event.hp_gained} hit points"
    if event.xp_after < event.xp_before:
        line += f", and keeps {event.xp_after} of their {event.xp_before} XP"
    line += "."
    if event.unequipped_item_ids:
        line += " Put away, as the class can't use them: " + ", ".join(event.unequipped_item_ids) + "."
    return line


def _trap(event: Any) -> str:
    """The trap's reference in parentheses, with a leading space, or nothing when a player's copy blanked it."""
    return f" ({event.trap_ref})" if event.trap_ref else ""


def _finds(event: Any) -> list[str]:
    """What a search found, from `found`, or from the kind and direction of each of `finds` when `found` is blank.

    A player's copy of the event has `found` empty, and the line prints each find's kind and any direction:
    `room_trap:north` for a trap behind the north door, `construction` for a construction trick, and a hidden
    transition's kind, such as `trapdoor` or `passage:east`.
    """
    if event.found:
        return list(event.found)
    return [
        (getattr(find, "transition_kind", None) or find.kind) + (f":{find.direction}" if find.direction else "")
        for find in event.finds
    ]


def _group(event: Any, prefix: str = "", group_id: str | None = None) -> tuple[str, bool]:
    """The group an event names, as a phrase like `"the 3 goblins (group-0001)"`, and whether it's plural.

    The phrase reads the event's label fields, `label` or, with `prefix`, `group_label` and the rest. An event
    recorded by osrlib 2.18.0 or earlier has no label, and the phrase is the group's id, which is singular. A count of
    one gives the singular label, and a count of none, or no count, gives the plural label with no number.
    """
    group_id = str(group_id if group_id is not None else event.group_id)
    label = getattr(event, f"{prefix}label", "")
    if not label:
        return group_id, False
    count = getattr(event, f"{prefix}count", None)
    if count == 1:
        return f"the {label} ({group_id})", False
    plural = getattr(event, f"{prefix}label_plural", "") or label
    number = f"{count} " if count else ""
    return f"the {number}{plural} ({group_id})", True


def _verb(plural: bool, singular_form: str, plural_form: str) -> str:
    """The verb form that agrees with a group phrase from `_group`."""
    return plural_form if plural else singular_form


def _capital(text: str) -> str:
    """A phrase from `_group` that starts a sentence: "The" for "the", and an id as it is."""
    return "T" + text[1:] if text.startswith("the ") else text


def _group_moved(event: Any) -> str:
    """The line for a group's move, like `"The 3 goblins (group-0001) are now 40' away."`."""
    group, plural = _group(event)
    return f"{_capital(group)} {_verb(plural, 'is', 'are')} now {event.distance_feet}' away."


def _group_approached(event: Any) -> str:
    """The line for a group off the field, like `"The 3 wolves (group-0002) approach and are now 240' away."`."""
    group, plural = _group(event)
    verbs = _verb(plural, "approaches and is", "approach and are")
    return f"{_capital(group)} {verbs} now {event.distance_feet}' away."


def _fled(event: Any) -> str:
    """The line for a group that breaks, which names the group a split came from."""
    group, plural = _group(event)
    away = f" away from {event.source_group_id}" if event.source_group_id else ""
    return f"{_capital(group)} {_verb(plural, 'breaks', 'break')}{away} and {_verb(plural, 'runs', 'run')}!"


def _escaped(event: Any) -> str:
    """The line for a group that gets away, like `"The 2 goblins (group-0001) get away."`."""
    group, plural = _group(event)
    return f"{_capital(group)} {_verb(plural, 'gets', 'get')} away."


def _joint_spell(event: Any) -> str:
    """The line for monsters that curse together, like `"The 5 sprites (group-0001) curse character-0001 together."`.

    When fewer than the group's living creatures cast, the line counts the casters, as in `"5 of the 10 sprites"`.
    An event without a label names the casters by their ids. The casters' ids end the line either way.
    """
    casters = ", ".join(event.caster_ids)
    cast = len(event.caster_ids)
    if not getattr(event, "label", "") or event.group_id is None:
        return f"{cast} monsters {event.ability} {event.target_id} together: {casters}."
    group, plural = _group(event)
    if event.count == cast:
        subject = _capital(group)
    else:
        subject, plural = f"{cast} of {group}", cast != 1
    return f"{subject} {_verb(plural, event.ability + 's', event.ability)} {event.target_id} together: {casters}."


def _left_behind(event: Any) -> str:
    """The line for the helpless creatures a running group leaves, which names both groups.

    The line reads like `"The 3 goblins (group-0001) run and leave 2 helpless goblins behind as group-0003."`. An
    event recorded by osrlib 2.18.0 or earlier has no label and names the groups by their ids.
    """
    if not event.label:
        return f"{event.source_group_id} leaves {event.count} helpless behind as {event.group_id}."
    plural_label = event.label_plural or event.label
    runners = _group(_Named(event.label, plural_label, event.source_count), group_id=event.source_group_id)
    left = event.label if event.count == 1 else plural_label
    return (
        f"{_capital(runners[0])} {_verb(runners[1], 'runs', 'run')} and {_verb(runners[1], 'leaves', 'leave')}"
        f" {event.count} helpless {left} behind as {event.group_id}."
    )


class _Named:
    """A group's label fields on their own, for a line that names a second group with the first group's label."""

    def __init__(self, label: str, label_plural: str, count: int | None) -> None:
        self.label = label
        self.label_plural = label_plural
        self.count = count


def _member_moved(event: Any) -> str:
    verb = {"close": "closes", "fighting_withdrawal": "falls back", "retreat": "retreats"}.get(event.move, "moves")
    return f"{event.character_id} {verb} to {event.distance_feet}' from {_group(event, 'group_')[0]}."


def _combatant(event: Any) -> str:
    """A tactical event's combatant, like `"the goblin monster-0003"`, or a member's id alone."""
    return f"the {event.label} {event.combatant_id}" if event.label else event.combatant_id


def _square(square: Any) -> str:
    """A square of the battlefield, like `"(3, 1)"`."""
    return f"({square[0]}, {square[1]})"


_BLOCKED_BY = {
    "out_of_bounds": "the edge of the fight",
    "blocked": "solid ground",
    "wall": "a wall",
    "cut_corner": "a corner",
}
"""What stopped a move, by the `problem` of a `CombatantBlockedEvent` for the terrain."""


def _combatant_moved(event: Any) -> str:
    """The line for a move on the grid, like `"character-0001 moves to (3, 1), facing east."`."""
    verb = {"fighting_withdrawal": "falls back", "retreat": "retreats"}.get(event.move or "", "moves")
    if not event.path:
        return f"{_capital(_combatant(event))} {verb} out of sight."
    if event.facing is None:
        return f"{_capital(_combatant(event))} {verb} past {_square(event.path[-1])} and out of sight."
    return f"{_capital(_combatant(event))} {verb} to {_square(event.path[-1])}, facing {event.facing}."


def _fallen_struck(event: Any) -> str:
    body = f"{event.group_label} {event.target_id}" if event.group_label else event.target_id
    return (
        f"{event.character_id} strikes the fallen {body}"
        + (f" with the {event.item_names.get(event.item_id, 'weapon')}" if event.item_id else "")
        + (" from range." if event.missile else ".")
    )


def _fizzled_group(event: Any) -> str:
    """The group a fizzled attack was aimed at, or `"the group"` when the event names none."""
    return _group(event, "group_")[0] if event.group_id else "the group"


def _condition_line(event: Any, verb: str) -> str:
    """The line for a condition gained or lost, which names a dead creature's body and a creature turned to stone.

    The line reads like `"character-0002's body is no longer entangled."` for a dead creature, so it never words a
    corpse as acting. The event for the `dead` or `petrified` condition itself reads as the plain line.
    """
    subject = event.target_id
    if event.target_dead and event.condition != "dead":
        subject = f"{event.target_id}'s body"
    elif event.target_petrified and event.condition != "petrified":
        subject = f"{event.target_id}, turned to stone,"
    return f"{subject} {verb} {event.condition}."


def _turning(event: UndeadTurnedEvent, outcome: str) -> str:
    pool = f", {event.hd_pool} HD affected" if event.hd_pool is not None else ""
    return f"{event.caster_id} presents the holy symbol (rolled {event.roll}{pool}): {outcome}."


# The registry dispatches on the event's `code`, so each template can assume its concrete
# event class. `Any` is the accurate annotation for dispatch keyed on a string.
_TEMPLATES: dict[str, Callable[[Any], str]] = {
    "combat.initiative.rolled": _initiative,
    "combat.attack.hit": _attack_hit,
    "combat.attack.missed": _attack_missed,
    "combat.attack.auto_hit": _attack_auto,
    "combat.damage.dealt": _damage,
    "combat.damage.absorbed": _absorbed,
    "combat.save.passed": lambda event: _save(event, "passes"),
    "combat.save.failed": lambda event: _save(event, "fails"),
    "combat.save.auto": lambda event: f"{event.target_id} automatically saves versus {event.category}.",
    "combat.morale.held": lambda event: _morale(event, "they fight on"),
    "combat.morale.broke": lambda event: _morale(event, "they flee"),
    "combat.morale.exempt": lambda event: (
        f"Morale check for {event.subject} (ML {event.score}): no roll, because "
        + ("they never check morale." if _morale_held(event) else "they never fight.")
    ),
    "encounter.reaction.rolled": lambda event: (
        f"Reaction roll: {event.roll}{event.modifier:+d} = {event.total} ({event.result})."
    ),
    "retainer.hiring.rolled": _hiring,
    "retainer.loyalty.passed": lambda event: _loyalty(event, "they stay loyal"),
    "retainer.loyalty.failed": lambda event: _loyalty(event, "their loyalty fails"),
    "effects.condition.gained": lambda event: _condition_line(event, "is"),
    "effects.condition.removed": lambda event: _condition_line(event, "is no longer"),
    "effects.effect.attached": lambda event: f"Effect {event.effect_id} ({event.kind}) attached to {event.target_ref}.",
    "effects.effect.ticked": lambda event: f"Effect {event.effect_id} ({event.kind}) ticks on {event.target_ref}.",
    "effects.effect.expired": lambda event: f"Effect {event.effect_id} ({event.kind}) on {event.target_ref} expires.",
    "effects.effect.released": lambda event: (
        f"Effect {event.effect_id} ({event.kind}) on {event.target_ref} is released."
    ),
    "combat.healing.applied": lambda event: f"{event.target_id} regains {event.amount} hit points ({event.source}).",
    "combat.healing.blocked": lambda event: f"{event.target_id} cannot be healed by {event.source} means.",
    "combat.death.died": lambda event: (
        f"{event.target_id} is killed by poison." if event.poison else f"{event.target_id} is killed."
    ),
    "combat.death.permanent": lambda event: f"{event.target_id} is permanently destroyed.",
    "combat.equipment.destroyed": lambda event: (
        f"{event.target_id}'s equipment is destroyed: " + _listed(_destroyed_parts(event)) + "."
    ),
    "combat.drain.drained": lambda event: (
        f"{event.target_id} loses {event.levels_lost} level(s) "
        f"({event.hp_lost} hit points), now level {event.new_level}."
    ),
    "combat.drain.slain": lambda event: f"{event.target_id} is drained of all levels and dies.",
    "effects.regeneration.revived": lambda event: f"{event.target_id} regenerates and rises to fight again!",
    "effects.mirror_image.destroyed": lambda event: (
        f"{event.attacker_id or 'An attack'} strikes an image of {event.target_id}, and the image vanishes."
    ),
    "combat.state.hit_points": lambda event: f"{event.target_id} is at {event.current_hp}/{event.max_hp} hit points.",
    "combat.targeting.selected": lambda event: f"Targets ({event.mode}): {', '.join(event.target_ids) or 'none'}.",
    "magic.memorize.prepared": _memorized,
    "magic.cast.cast": _cast,
    "magic.cast.no_effect": _cast_no_effect,
    "magic.cast.disrupted": lambda event: (
        f"{event.caster_id}'s casting of {event.spell_id} is disrupted, and the spell is lost."
    ),
    "magic.cast.fizzled": lambda event: (
        f"{event.caster_id}'s casting of {event.spell_id} fizzles, and the spell is lost."
    ),
    "magic.device.fizzled": lambda event: (
        f"{event.actor_id}'s use of {_item_name(event, event.item_id)} fizzles. The device keeps its charge."
    ),
    "items.scroll.fizzled": lambda event: (
        f"{event.actor_id} can't read {_item_name(event, event.item_id)}, and it's unchanged."
    ),
    "magic.potion.fizzled": lambda event: (
        f"{event.actor_id} can't give {_item_name(event, event.item_id)} to {event.target_id or 'another member'}"
        " to drink, and keeps the potion."
    ),
    "battle.give.fizzled": lambda event: (
        f"{event.actor_id} can't hand {_item_name(event, event.item_id)} to {event.target_id or 'another member'},"
        " and keeps it."
    ),
    "battle.ready.fizzled": lambda event: (
        f"{event.actor_id} can't ready {_item_name(event, event.item_id)}, and keeps what they hold."
    ),
    "battle.wake.fizzled": lambda event: f"{event.actor_id} can't shake {event.target_id or 'the sleeper'} awake.",
    "magic.turning.fizzled": lambda event: f"{event.actor_id}'s attempt to turn undead fizzles.",
    "battle.melee.fizzled": lambda event: (
        f"{event.actor_id} "
        + {
            "battle.declaration.no_target": "finds nothing left to strike in",
            "battle.declaration.not_in_front_rank": "can't get into the front rank against",
        }.get(event.reason or "", "can't reach")
        + f" {_fizzled_group(event)}, and makes no attack."
    ),
    "battle.missile.fizzled": lambda event: (
        f"{event.actor_id} has no ammunition left to shoot at {_fizzled_group(event)}, and makes no attack."
        if event.reason == "battle.declaration.no_ammunition"
        else f"{event.actor_id} "
        + {
            "battle.declaration.unknown_group": "finds no group left to hit",
            "combat.attack.out_of_range": "can't reach",
        }.get(event.reason or "", "finds nothing left to hit in")
        + (f" {_fizzled_group(event)}" if event.reason != "battle.declaration.unknown_group" else "")
        + (", and keeps the flask." if event.item_id else ", and makes no attack.")
    ),
    "magic.memory.forgotten": lambda event: f"{event.caster_id} forgets {event.spell_id}.",
    "magic.book.added": lambda event: f"{event.caster_id} adds {event.spell_id} to their spell book.",
    "magic.turning.turned": lambda event: _turning(event, "the undead are turned"),
    "magic.turning.destroyed": lambda event: _turning(event, "undead are destroyed"),
    "magic.turning.failed": lambda event: _turning(event, "the turning fails"),
    "magic.dispel.resolved": lambda event: (
        f"{event.caster_id} dispels {len(event.released_effect_ids)} effect(s)"
        + (f"; {len(event.surviving_effect_ids)} survive(s)" if event.surviving_effect_ids else "")
        + "."
    ),
    "exploration.party.moved": lambda event: f"The party moves to ({event.x}, {event.y}), facing {event.facing}.",
    "exploration.party.turned": lambda event: f"The party turns to face {event.facing}.",
    "exploration.party.placed": lambda event: f"The party is now at ({event.x}, {event.y}), facing {event.facing}.",
    "exploration.party.reordered": lambda event: f"The party's marching order is now {', '.join(event.order)}.",
    "exploration.party.columns_set": lambda event: (
        "The party now stands as many abreast as the space allows."
        if event.columns is None
        else f"The party now stands at most {event.columns} abreast."
    ),
    "exploration.location.entered": _entered,
    "exploration.door.opened": lambda event: f"The door {event.direction} of ({event.x}, {event.y}) opens.",
    "exploration.door.closed": lambda event: f"The door {event.direction} of ({event.x}, {event.y}) closes.",
    "exploration.door.forced": lambda event: (
        f"{event.character_id} forces the door {event.direction} of ({event.x}, {event.y}) open."
    ),
    "exploration.door.stuck": lambda event: (
        f"The door {event.direction} of ({event.x}, {event.y}) won't budge"
        + (f". {event.character_id} strains in vain" if event.character_id else "")
        + "."
    ),
    "exploration.door.wedged": lambda event: (
        f"An iron spike wedges the door {event.direction} of ({event.x}, {event.y})."
    ),
    "exploration.door.swung_shut": lambda event: (
        f"The door {event.direction} of ({event.x}, {event.y}) swings shut behind the party."
    ),
    "exploration.door.unlocked": lambda event: (
        f"{event.character_id} unlocks the door {event.direction} of ({event.x}, {event.y})."
    ),
    "exploration.door.not_locked": lambda event: (
        f"{event.character_id} finds that the door {event.direction} of ({event.x}, {event.y}) isn't locked."
    ),
    "exploration.door.pick_failed": lambda event: (
        f"{event.character_id} fails to pick the lock of the door {event.direction} of ({event.x}, {event.y})."
    ),
    "exploration.door.knocked": lambda event: (
        f"{event.character_id} casts knock, and the door {event.direction} of ({event.x}, {event.y}) opens."
    ),
    "exploration.door.held": lambda event: (
        (f"{event.character_id} holds" if event.character_id else "Magic holds")
        + f" the door {event.direction} of ({event.x}, {event.y}) shut."
    ),
    "exploration.door.hold_broken": lambda event: (
        f"{event.character_id} forces the held door {event.direction} of ({event.x}, {event.y}) open."
    ),
    "exploration.door.hold_ended": lambda event: (
        f"The hold on the door {event.direction} of ({event.x}, {event.y})"
        + (
            f" on level {event.level_number} of {event.dungeon_id}"
            if event.dungeon_id is not None and event.level_number is not None
            else ""
        )
        + " ends."
    ),
    "exploration.door.wizard_locked": lambda event: (
        (f"{event.character_id} locks" if event.character_id else "Magic locks")
        + f" the door {event.direction} of ({event.x}, {event.y}) with a wizard lock."
    ),
    "exploration.door.wizard_lock_passed": lambda event: (
        f"{event.character_id} passes the wizard lock on the door {event.direction} of ({event.x}, {event.y})."
    ),
    "exploration.door.wizard_lock_lifted": lambda event: (
        f"The wizard lock on the door {event.direction} of ({event.x}, {event.y}) is lifted."
    ),
    "exploration.door.wizard_lock_dispelled": lambda event: (
        f"The wizard lock on the door {event.direction} of ({event.x}, {event.y}) is dispelled."
    ),
    "exploration.listen.heard": lambda event: (
        f"{event.character_id} hears something beyond the {event.direction} door."
    ),
    "exploration.listen.silent": lambda event: f"{event.character_id} hears nothing beyond the {event.direction} door.",
    "exploration.detection.rolled": _detection,
    "exploration.search.found": lambda event: (
        f"{event.character_id} searches ({event.kind}) and finds"
        + (f": {_listed(finds)}." if (finds := _finds(event)) else " something.")
    ),
    "exploration.search.nothing": lambda event: f"{event.character_id} searches ({event.kind}) and finds nothing.",
    "exploration.trap.sprung": lambda event: (
        f"A trap springs{_trap(event)}" + (f" on {event.character_id}" if event.character_id else "") + "!"
    ),
    "exploration.trap.safe": lambda event: f"The known trap{_trap(event)} does not go off.",
    "exploration.trap.found": lambda event: (
        (event.character_id or "The party")
        + f" finds a trap{_trap(event)}"
        + (f" beyond the {event.direction} side" if event.direction else "")
        + "."
    ),
    "exploration.trap.removed": lambda event: (event.character_id or "The party") + f" removes the trap{_trap(event)}.",
    "exploration.trap.removal_failed": lambda event: (
        (event.character_id or "The party") + f" fails to remove the trap{_trap(event)}."
    ),
    "party.hazard.applied": lambda event: f"A hazard strikes {_listed(list(event.character_ids))}.",
    "party.modifier.laid": lambda event: f"{event.character_id} now carries {event.label}.",
    "party.modifier.lifted": lambda event: f"{event.character_id} is free of {event.label}.",
    "party.modifier.expired": lambda event: f"{event.character_id} no longer carries {event.label}.",
    "exploration.feature.used": lambda event: (
        f"The party acts: {event.label}" + ("" if event.label.endswith((".", "!", "?")) else ".")
    ),
    "exploration.item.acquired": lambda event: (
        f"{event.character_id} acquires " + _goods(event) + _shared_cost(event.payers, event.payments_gp) + "."
    ),
    "exploration.item.consumed": lambda event: f"{event.character_id} uses up {_item_name(event, event.item_id)}.",
    "exploration.item.dropped": lambda event: f"{event.character_id} drops " + _goods(event) + ".",
    "exploration.item.left_behind": lambda event: (
        "The party cannot carry it all and leaves " + _goods(event) + " behind."
    ),
    "exploration.item.given": lambda event: (
        f"{event.character_id} gives " + _goods(event) + f" to {event.recipient_id}."
    ),
    "exploration.item.taken": lambda event: f"{event.character_id} takes " + _goods(event) + f" from {event.from_id}.",
    "magic.sleep.woken": lambda event: f"{event.waker_id} shakes {event.sleeper_id} awake.",
    "exploration.light.lit": lambda event: (
        f"{event.character_id} lights a {_light_source(event.source)}"
        + (f" after {_tries(event.tries)}" if event.tries is not None and event.tries > 1 else "")
        + "."
    ),
    "exploration.light.extinguished": lambda event: (
        f"{event.character_id} extinguishes the {_light_source(event.source)}."
    ),
    "exploration.light.failed": lambda event: (
        f"{event.character_id} fumbles with the tinder box and gets no flame"
        + (f" after {_tries(event.tries)}" if event.tries is not None else "")
        + (", and stops" if event.stopped_by == "interrupted" else "")
        + "."
    ),
    "exploration.light.expired": lambda event: (
        f"The {_light_source(event.source)}"
        + (f" carried by {event.character_id}" if event.character_id else "")
        + " gutters out."
    ),
    "exploration.light.left_party": lambda event: (
        f"The {_light_source(event.source)} carried by {event.character_id} goes dark as they leave the party."
    ),
    "exploration.light.dawn": lambda event: "Dawn breaks, and daylight lights the way.",
    "exploration.light.dusk": lambda event: "Dusk falls, and the daylight fades.",
    "exploration.rest.rested": lambda event: f"The party rests ({event.kind}).",
    "exploration.rest.interrupted": lambda event: f"The party's {event.kind} rest is interrupted!",
    "exploration.rest.ended": lambda event: (
        f"The party's long rest ends after {event.days} of {event.days_asked} days{_REST_ENDINGS[event.reason]}."
    ),
    "travel.hex.entered": lambda event: _sentence(
        f"The party reaches hex {event.at}, " + (f"{event.name} ({event.terrain})" if event.name else event.terrain)
    ),
    "travel.hex.reached": lambda event: (
        f"The party reached hex {event.at}"
        + (f" by marching {event.direction}" if event.direction else "")
        + (f". It thought it was on hex {event.reckoned}." if event.reckoned else ".")
    ),
    "travel.course.kept": lambda event: (
        f"The party stays on course today (rolled {event.roll} against a {event.chance}-in-6 risk)."
    ),
    "travel.course.lost": lambda event: (
        f"Rolled {event.roll} against a {event.chance}-in-6 risk. The party veers 60° "
        f"{'left' if event.veer < 0 else 'right'} on risky crossings today until it regains its bearings."
    ),
    "travel.encounter.checked": lambda event: (
        f"Encounter check on hex {event.at} ({event.terrain}{f', zone {event.zone}' if event.zone else ''}): "
        + (f"rolled {event.roll} against " if event.roll is not None else "no roll against ")
        + f"{event.chance} in 6. "
        + (
            "The party meets a group."
            if event.encounter
            else f"The condition for {event.absent_row} failed."
            if event.absent_row
            else "No encounter."
        )
    ),
    "travel.bearings.found": lambda event: (
        (
            f"The fallen party was last above ground on hex {event.at}"
            if event.reason == "fall"
            else f"The party gets its bearings on hex {event.at}"
        )
        + ("." if event.reckoned == event.at else f". It thought it was on hex {event.reckoned}.")
    ),
    "travel.foraging.found": lambda event: (
        f"The party finds food for {event.people} {'person' if event.people == 1 else 'people'}."
    ),
    "travel.foraging.nothing": lambda event: "The party finds no food along the way.",
    "travel.march.arrived": lambda event: (
        f"The party marches {event.direction} for {_march_time(event.rounds)}."
        if event.rounds
        else f"The party crosses {event.direction} into the next hex."
    ),
    "travel.march.spent": lambda event: (
        f"After marching {event.direction} for {_march_time(event.rounds)}, the party stops short of the next hex."
    ),
    "travel.march.stopped": lambda event: (
        f"The party's march {event.direction} stops "
        + (f"after {_march_time(event.rounds)}." if event.rounds else "before it begins.")
    ),
    "travel.rest.owed": lambda event: "The party takes -1 on attack and damage rolls until it rests for a full day.",
    "travel.rest.taken": lambda event: "The party has rested for a full day. The marching penalty ends.",
    "exploration.fatigue.gained": lambda event: "The party is fatigued: -1 to attack and damage until they rest.",
    "exploration.fatigue.recovered": lambda event: "The party recovers from fatigue.",
    "exploration.provisions.consumed": lambda event: (
        f"{event.character_id} consumes the day's {event.kind}"
        + (f" from {event.from_id}'s pack." if getattr(event, "from_id", None) else ".")
    ),
    "exploration.provisions.short": lambda event: f"{event.character_id} has no {event.kind} for the day.",
    "exploration.wandering.checked": lambda event: (
        f"Wandering check: {event.roll if event.roll is not None else 'skipped'} vs {event.chance}-in-6. "
        + (
            "An encounter!"
            if event.encounter
            else f'The row "{event.absent_row}" came up and is absent, so nothing comes.'
            if event.absent_row is not None
            else "Nothing comes."
        )
    ),
    "encounter.started": _encounter_started,
    "encounter.group.joined": lambda event: (
        f"More monsters join the encounter: {event.count} {event.label if event.count == 1 else event.label_plural}"
        f" at {event.distance_feet}'."
    ),
    "encounter.surprise.rolled": lambda event: (
        f"Surprise ({event.side}): "
        + (f"rolled {event.roll}" if event.roll is not None else "no roll")
        + f", surprised on 1-{event.threshold}. "
        + ("Surprised." if event.surprised else "Not surprised.")
    ),
    "encounter.stance.changed": lambda event: f"The monsters' bearing: {event.stance}.",
    "encounter.round.passed": lambda event: f"A round passes, and the monsters stay {event.stance}.",
    "encounter.evasion.succeeded": lambda event: "The party slips away and evades the encounter.",
    "encounter.evasion.pursuit": lambda event: "The monsters give chase!",
    "encounter.evasion.rolled": lambda event: (
        f"The party has a {event.chance}% chance to escape. "
        + ("No roll needed." if event.roll is None else f"Rolled {event.roll}.")
        + (" The party escapes." if event.escaped else " The chase begins.")
    ),
    "encounter.flight.rolled": lambda event: (
        f"Rolled {event.heading} for the direction of flight"
        + ("." if event.catch_up is None else f" and {event.catch_up} on the d2 to catch up.")
    ),
    "encounter.flight.pursued": lambda event: f"{_day_of_flight(event)}. The monsters are still in pursuit.",
    "encounter.flight.caught": lambda event: f"{_day_of_flight(event)}. The monsters catch up!",
    "encounter.flight.sheltered": lambda event: f"{_day_of_flight(event)} and reaches a town. The chase is over.",
    "encounter.pursuit.round": lambda event: f"Pursuit round {event.round}: the gap is {event.gap_feet}'.",
    "encounter.pursuit.distracted": lambda event: (
        f"Pursuit round {event.round}: the monsters stop for the dropped bait."
    ),
    "encounter.pursuit.escaped": lambda event: f"Pursuit round {event.round}: the party escapes.",
    "encounter.pursuit.caught": lambda event: f"Pursuit round {event.round}: the monsters catch the party!",
    "encounter.pursuit.blocked": lambda event: f"Pursuit round {event.round}: the door holds, and the party gets away.",
    "encounter.exhaustion.gained": lambda event: "The party is exhausted from running: -2 to attacks, damage, and AC.",
    "encounter.exhaustion.recovered": lambda event: "The party catches its breath, and the exhaustion fades.",
    "exploration.loot.placed": lambda event: "On the ground you see " + _goods(event) + ".",
    "encounter.loot.dropped": lambda event: "The fallen leave behind " + _goods(event) + ".",
    "encounter.ended": lambda event: f"The encounter ends ({event.outcome}).",
    "battle.started": lambda event: "Battle is joined!",
    "battle.round.started": lambda event: f"Battle round {event.round} begins.",
    "battle.spell.declared": lambda event: (
        f"{event.caster_id} begins casting {event.spell_id}" + (" (reversed)" if event.reversed else "") + "."
    ),
    "battle.group.moved": _group_moved,
    "battle.member.moved": _member_moved,
    "battle.fallen.struck": _fallen_struck,
    "battle.line.moved": lambda event: f"The party gives ground, and its line moves {event.feet}' back.",
    "battle.ranks.changed": lambda event: (
        "The party's front rank is now " + (", ".join(event.front_rank) or "empty") + "."
    ),
    "battle.member.withdrew": lambda event: (
        f"{event.character_id} falls back and trades places in the marching order with {event.replacement_id}."
    ),
    "battle.member.retreated": lambda event: (
        f"{event.character_id} turns and retreats, and trades places in the marching order with {event.replacement_id}."
    ),
    "battle.hide.attempted": lambda event: f"{event.character_id} tries to hide in the shadows.",
    "battle.side.fled": _fled,
    "battle.monster.disintegrated": lambda event: f"{event.monster_id} crumbles to dust in the sunlight.",
    "battle.side.escaped": _escaped,
    "battle.group.left_behind": _left_behind,
    "battle.monster.defeated": lambda event: (
        event.monster_id
        + (f" ({name})" if (name := event.template_id or event.family_id) else "")
        + f" is {event.outcome}."
    ),
    "tactical.round.opened": lambda event: f"Round {event.round} begins on the battlefield.",
    "tactical.round.ended": lambda event: f"Round {event.round} ends.",
    "tactical.turn.started": lambda event: f"{_capital(_combatant(event))} may act.",
    "tactical.turn.ended": lambda event: f"{_capital(_combatant(event))} is done for the round.",
    "tactical.turn.delayed": lambda event: f"{_capital(_combatant(event))} waits until the end of the round.",
    "tactical.declaration.dropped": _declaration_dropped,
    "tactical.combatant.moved": _combatant_moved,
    "tactical.combatant.placed": lambda event: (
        f"{_capital(_combatant(event))} stands at {_square(event.square)}, facing {event.facing}."
    ),
    "tactical.combatant.entered": lambda event: (
        f"{_capital(_combatant(event))} joins the fight at {_square(event.square)}, facing {event.facing}."
    ),
    "tactical.combatant.left": lambda event: f"{_capital(_combatant(event))} leaves the battle.",
    "tactical.combatant.faced": lambda event: f"{_capital(_combatant(event))} turns to face {event.facing}.",
    "tactical.combatant.blocked": lambda event: (
        f"{_capital(_combatant(event))} is stopped by {_BLOCKED_BY.get(event.problem, 'something unseen')} at "
        f"{_square(event.square)}."
    ),
    "tactical.field.derived": lambda event: (
        f"The fight spreads across {event.width} by {event.height} squares."
        if event.width is not None
        else "The fight spreads across the ground around the party."
    ),
    "tactical.field.open": lambda event: (
        f"The fight closes in on open ground, {event.width} by {event.height} squares."
    ),
    "tactical.field.supplied": lambda event: f"The fight takes place on a {event.width} by {event.height} map.",
    "tactical.field.stored": lambda event: (
        f"The coming fight will take place on a {event.width} by {event.height} map."
    ),
    "tactical.group.approached": _group_approached,
    "battle.ended.victory": lambda event: "The battle is won.",
    "battle.ended.fled": lambda event: "The party flees the battle.",
    "battle.ended.defeat": lambda event: "The party is defeated.",
    "treasure.hoard.generated": lambda event: (
        f"Treasure generated at {event.cache_ref}"
        + (f" ({', '.join(event.treasure_types)})" if event.treasure_types else "")
        + f": {_coins(event) or 'no coin'}, {len(event.valuable_ids)} valuable(s), "
        + f"{len(event.magic_item_ids)} magic item(s)."
    ),
    "items.potion.drunk": lambda event: (
        f"{event.character_id} gives {event.target_id} {_item_name(event, event.instance_id)} to drink."
        if event.target_id
        else f"{event.character_id} drinks {_item_name(event, event.instance_id)}."
    ),
    "items.potion.mixed": lambda event: (
        f"{event.target_id or event.character_id} mixes potions. Both effects cancel and sickness takes hold!"
    ),
    "items.scroll.read": lambda event: (
        f"{event.character_id} reads {_item_name(event, event.instance_id)}, and the words disappear."
    ),
    "items.scroll.misread": lambda event: (
        f"{event.character_id} reads {_item_name(event, event.instance_id)} and learns what it holds, but casts nothing"
        " from it."
    ),
    "items.scroll.unusable": lambda event: (
        f"{event.character_id} looks over {_item_name(event, event.instance_id)}, but its script is of a kind they"
        " can't use."
    ),
    "items.scroll.cursed": lambda event: (
        f"{event.character_id} looks upon {_item_name(event, event.instance_id)}, and a curse takes hold!"
    ),
    "items.item.readied": lambda event: (
        f"{event.character_id} readies {_item_name(event, event.item_id)}"
        + (
            " and puts away " + _listed([_item_name(event, item_id) for item_id in event.put_away_ids])
            if event.put_away_ids
            else ""
        )
        + "."
    ),
    "items.device.activated": lambda event: f"{event.character_id} activates {_item_name(event, event.instance_id)}.",
    "items.device.unusable": lambda event: (
        f"{event.character_id} tries {_item_name(event, event.instance_id)}, and nothing happens."
    ),
    "items.item.no_effect": lambda event: (
        f"{event.character_id} tries {_item_name(event, event.instance_id)}, and nothing happens."
    ),
    # An event recorded before `display_name` existed has it empty, and names the item by its template id.
    "items.item.identified": lambda event: (
        f"{event.instance_id} is identified: {event.display_name or event.template_id}."
    ),
    "items.curse.revealed": lambda event: (
        f"{_capital(_item_name(event, event.instance_id))} reveals its curse"
        + ("" if event.item_names else f" ({event.template_id})")
        + f", and {event.character_id} cannot be rid of it."
    ),
    "encounter.npc_party.spawned": lambda event: (
        f"An NPC party ({event.party_kind}, {event.alignment}) takes the field: "
        + _listed(
            [
                f"{npc} ({cls} {level})"
                for npc, cls, level in zip(event.npc_ids, event.class_ids, event.levels, strict=True)
            ]
        )
        + "."
    ),
    "session.xp.adventure_award": lambda event: (
        f"The adventure ends: {event.monster_xp} XP from monsters and {event.treasure_xp} XP from treasure, "
        f"and each of {len(event.survivors)} survivor(s) gets {event.share} XP."
    ),
    "town.treasure.sold": lambda event: (
        f"{event.character_id} sells "
        + (
            _listed(_item_parts(event, event.instance_ids))
            if event.item_names
            else f"{len(event.instance_ids)} valuable(s)"
        )
        + f" for {event.gp_value} gp."
    ),
    "town.healing.purchased": _healing_purchased,
    "town.coins.exchanged": lambda event: (
        f"{event.character_id} exchanges {_listed(_pile_parts(event.given))}"
        f" for {_listed(_pile_parts(event.received))}."
    ),
    "session.flag.set": lambda event: f"Flag {event.key} = {event.value!r}.",
    "session.trap.state_set": lambda event: (
        f"The referee sets the {event.kind} trap ({event.trap_ref}) from {event.previous_state} to {event.state}."
    ),
    "session.hidden.state_set": lambda event: (
        f"The referee sets the hidden {event.kind} ({event.ref}) {'found' if event.found else 'hidden again'}."
    ),
    "encounter.parley.answered": lambda event: (
        f"{event.character_id} speaks, and the monsters answer: {event.stance}"
        + ("." if event.changed else ", as before.")
    ),
    "encounter.parley.unanswered": lambda event: f"{event.character_id} speaks, and the monsters don't respond.",
    "session.area.resolved": lambda event: f"The referee resolves area {event.area_ref}, and its monsters are gone.",
    "session.monsters.spawned": _monsters_spawned,
    "session.xp.awarded": _xp_awarded,
    "session.level.gained": lambda event: (
        f"{event.character_id} advances to level {event.level_after}"
        + (f" ({event.title})" if event.title is not None else "")
        + f": +{event.hp_gained} hp"
        + (f" (rolled {event.hp_roll})" if event.hp_roll is not None else "")
        + "."
    ),
    "session.time.advanced": lambda event: f"Time advances {event.n} {event.unit}(s), to round {event.rounds_total}.",
    "session.time.dawn": lambda event: f"Dawn comes, at round {event.rounds_total}.",
    "session.time.dusk": lambda event: f"Dusk comes, at round {event.rounds_total}.",
    "session.time.elapsed": lambda event: (
        f"{event.turns * event.occurrence} turn(s) have passed since "
        + ("the adventure began" if event.since_flag is None else f"flag {event.since_flag} was written")
        + ("" if event.occurrence == 1 else f", mark {event.occurrence} of a count every {event.turns} turn(s)")
        + f", at round {event.rounds_total}."
    ),
    "session.game_over": lambda event: (
        "The game is over: the party has fallen."
        if event.cause == "party_fallen"
        else f"The game is over: {event.reason}."
    ),
    "adjudication.dice_rolled": lambda event: (
        f"Referee rolls {event.expression}: [{', '.join(str(die) for die in event.rolls)}]"
        f", for a total of {event.total}."
    ),
    "session.trigger.fired": lambda event: f"Trigger {event.trigger_id} fired.",
    "session.journal.entry_added": lambda event: f"Journal: {event.text}",
    "session.note.recorded": lambda event: f"Referee note: {event.text}",
    "session.quest.activated": lambda event: f"A new quest: {event.name}.",
    # The quest and objective names fall back to the ids, so an event that doesn't include
    # them still formats. The session fills them in when it emits these events.
    "session.quest.objective_revealed": lambda event: (
        f"Quest {event.quest_name or event.quest_id}: a new objective, {event.name or event.objective_id}."
    ),
    "session.quest.objective_completed": lambda event: (
        f"Quest {event.quest_name or event.quest_id}: objective {event.name or event.objective_id} is done."
    ),
    "session.quest.completed": lambda event: f"Quest complete: {event.name}.",
    "session.quest.failed": lambda event: f"Quest failed: {event.name}.",
    "session.adventure.completed": lambda event: f"The adventure is over: {event.name or event.quest_id} is finished.",
    "session.adventure.left": lambda event: "The party leaves the adventure behind.",
    "session.adventure.resumed": lambda event: (
        "The party returns to the adventure after "
        + (f"{days} day(s) away." if (days := event.rounds_away // ROUNDS_PER_DAY) else "less than a day away.")
    ),
    "session.items.removed": lambda event: f"{event.character_id} gives up " + _goods(event) + _change(event) + ".",
    "session.member.added": _member_added,
    "session.member.control_changed": _control_changed,
    "session.retainer.deserting": _deserting,
    "session.command.held": lambda event: (
        f"The {event.command_type} command"
        + (f" for {event.character_ref}" if event.character_ref is not None else "")
        + " waits until no encounter is open."
    ),
    "session.member.kind_changed": lambda event: (
        f"{event.character_id} is now a {_kind_name(event.kind)}"
        + (f" in {event.employer_id}'s service." if event.employer_id else ".")
    ),
    "session.retainer.set": _retainer_set,
    "session.member.reputation_changed": lambda event: (
        f"{event.character_id}'s reputation as an employer is {event.reputation}, "
        f"changed from {event.previous_reputation}."
    ),
    "town.hiring.applicants_found": _applicants_found,
    "town.recruit.rolled": _recruit_rolled,
    "town.hiring.offer_accepted": lambda event: f"{event.name} accepts {_offer(event)}.",
    "town.hiring.offer_refused": lambda event: (
        f"{event.name} refuses {_offer(event)}, and will hear no more from them."
    ),
    "town.hiring.offer_ill_will": lambda event: f"{event.name} takes offence at {_offer(event)}, and leaves.",
    "town.hiring.hired": lambda event: (
        f"{event.character_id} enters {event.employer_id}'s service for {event.wage_cp_per_day} cp a day, "
        f"{event.treasure_share_pct}% of a share of treasure, and {event.xp_share_pct}% of their XP."
    ),
    "session.member.class_chosen": _class_chosen,
    "town.hiring.ill_will_changed": lambda event: (
        "Word of an insulted applicant makes hiring in town harder."
        if event.ill_will
        else "The town no longer holds an applicant's ill will against the party."
    ),
    "session.retainer.loyalty_changed": lambda event: (
        f"Referee: {event.character_id}'s loyalty is {event.loyalty}"
        + ("." if event.previous_loyalty is None else f", changed from {event.previous_loyalty}.")
    ),
    "session.encumbrance.carrying_treasure": lambda event: (
        f"{event.character_id} is {'now' if event.carrying else 'no longer'} carrying a significant amount of treasure."
    ),
    "session.member.removed": _member_removed,
    "session.retainer.wage_paid": lambda event: (
        f"{event.character_id} is paid a day's wage of {event.wage_cp} cp" + _paid_by(event) + "."
    ),
    "session.retainer.wage_owed": lambda event: (
        f"The party's purses pay {event.paid_cp} cp of {event.character_id}'s wage of {event.wage_cp} cp"
        + _paid_by(event)
        + f", and {event.character_id} is owed {event.owed_cp} cp."
    ),
    "town.retainers.share_due": lambda event: (
        f"{event.character_id} is owed {event.share_cp} cp, {event.treasure_share_pct} of "
        f"{event.total_shares} shares of the {event.gain_cp} cp the party brought home, "
        f"for {event.owed_cp} cp owed in all."
    ),
    "town.retainers.paid": lambda event: (
        f"{event.character_id} is paid {event.paid_cp} cp"
        + (f" and a bonus of {event.bonus_cp} cp" if event.bonus_cp else "")
        + _paid_by(event)
        + (f", and is still owed {event.owed_cp} cp." if event.owed_cp else ".")
    ),
    "town.retainers.settled": lambda event: (
        f"The party settles with its retainers, and {_listed(list(event.character_ids))} stay in its service."
        if event.character_ids
        else "The party settles with its retainers."
    ),
    "battle.hit_effect.due": lambda event: (
        f"Referee: {event.target_id} failed to save against {event.monster_id}'s curse, "
        "which the session leaves to you."
        if event.attack_name == "curse"
        else f"Referee: {event.monster_id}'s {event.attack_name} hit {event.target_id} with {event.effect}, "
        "which the session leaves to you."
    ),
    "battle.monster.joint_spell": _joint_spell,
    "battle.morale.ruled": lambda event: (
        f"Referee: group {event.group_id} now checks morale at {event.score}."
        if event.score is not None
        else f"Referee: group {event.group_id} checks morale at its own score again."
    ),
    "encounter.monster.revealed": lambda event: (
        f"{event.monster_id} dies and reverts to its true form: {event.display_name or event.family_id}."
    ),
}


def format_message(event: Event) -> str:
    """Format an event as a line of default English.

    Call it on each event in a [`CommandResult`][osrlib.crawl.commands.CommandResult]'s
    `events`, or on each event in a session's `event_log`, to get a transcript a person can
    read. If you're showing the result to a player, format the copy that
    [`player_copy`][osrlib.crawl.events.player_copy] returns instead, and skip the events it
    returns `None` for. The copy leaves out the referee-only events and blanks the authored ids
    a player event can contain, and the line for a copy leaves the blanked fields out. A
    defeated monster's line, for one, shows the family the players saw rather than its
    template.

    A session's `event_log` can also contain plain dicts. After
    [`load_game`][osrlib.persistence.load_game], an entry whose event type this version of
    osrlib doesn't recognize stays the dict it was in the save. Skip those, or print their
    `code` key. This function takes an event object, not a dict.

    On an event osrlib built, it doesn't raise and it doesn't return an empty string. An
    event whose code has no template, like a base [`Event`][osrlib.core.events.Event] you
    build with a code of your own, comes back as the code itself. An event you build by hand
    can still raise `AttributeError`, because a template reads the fields its event class
    declares: give an event a code from another class and the field that template needs
    isn't there. When you build an event by hand, use the class that declares its code.

    Some events include a `narrative`, the sentence an adventure's author wrote for that
    moment. When there is one, it's added to the end of the templated line, word for word,
    because the wording of authored text belongs to the author.

    Write your own formatter when you want control of the wording. This one prints party members
    and creatures by their ids, writes only English, and has no way to change a template. Every fact it uses
    is a typed field on the event, so your version can read the same fields and use your
    own names for things.

    Args:
        event: Any event, from a command result, a session's event log, or a save you loaded.

    Returns:
        One line, with no trailing newline: the template for the event's code, followed by
            the event's `narrative` when it has one, or the bare code when no template
            matches.

    Examples:
        ```python
        from osrlib.core.events import DamageDealtEvent, Event, Visibility
        from osrlib.messages import format_message

        event = DamageDealtEvent(target_id="orc-1", attacker_id="hild", amount=5)
        print(format_message(event))
        # orc-1 takes 5 damage from hild.

        unknown = Event(code="future.thing.happened", visibility=Visibility.PLAYER)
        print(format_message(unknown))
        # future.thing.happened
        ```
    """
    template = _TEMPLATES.get(event.code)
    line = event.code if template is None else template(event)
    narrative = getattr(event, "narrative", None)
    return f"{line} {narrative}" if narrative else line


_REFEREE_FIELDS = {
    "referee_notes": "This note is for a referee",
    "referee_sections": "The adventure's background is for a referee",
    "fired": "This trigger's line is for a referee",
}
"""What each text for a referee is, by the field the document has it in."""

_FINDINGS: dict[FindingCode, Callable[[Mapping[str, str | int | bool]], str]] = {
    "review.search.incomplete": lambda params: (
        f"The review stopped after {params['limit']} steps, because this adventure is too large to check whether it "
        "can be finished."
    ),
    "review.gate.never_opens": lambda params: (
        "Nothing in the adventure can open this gate, and something the quest "
        f"{params['quest_id']} needs lies behind it."
    ),
    "review.quest.never_starts": lambda params: (
        f"Nothing in the adventure can start the quest {params['quest_id']}, which concludes the adventure."
    ),
    "review.quest.objective_never_completes": lambda params: (
        f"Nothing in the adventure can complete the objective {params['objective_id']} of the quest "
        f"{params['quest_id']}, which concludes the adventure."
    ),
    "review.quest.no_way_home": lambda params: (
        f"Quest {params['quest_id']} requires a return to town, but the party has no way home "
        "after meeting its objectives."
    ),
    "review.dungeon.not_placed": lambda params: (
        f"Dungeon {params['dungeon_id']} has no entrance on the map. Check for a way in from another dungeon."
    ),
    "review.dungeon.cut_off": lambda params: (
        f"Water blocks every path on foot from the home town to dungeon {params['dungeon_id']}."
    ),
    "review.dungeon.hard_to_find": lambda params: (
        f"A lost party may miss dungeon {params['dungeon_id']}. Add a landmark, a route, or a guide."
    ),
    "review.flag.never_set": lambda params: (
        f"This reads the flag {params['key']}, and nothing in the adventure sets it."
    ),
    "review.flag.value_never_set": lambda params: (
        f"This compares the flag {params['key']} with {params['value']!r}, and nothing in the adventure sets it to "
        "that."
    ),
    "review.flag.never_reached": lambda params: (
        f"This waits for the flag {params['key']} to reach {params['value']}, and nothing in the adventure sets it "
        "that high."
    ),
    "review.condition.never_holds": lambda params: "This waits for night, and the adventure's day lasts all 24 hours.",
    "review.pattern.never_matches": lambda params: (
        f"Nothing in the game can match this {params['pattern_type']} pattern."
    ),
    "review.character.disguise_ignored": lambda params: (
        f"{params['character_id']} appears as another class, but with no referee the players see the real one."
    ),
    "review.text.referee_only": lambda params: (
        f"{_REFEREE_FIELDS.get(str(params['field']), 'This text is for a referee')}, and the players have nothing to "
        "read in its place."
    ),
    "review.trap.needs_ruling": lambda params: "A referee has to decide what this trap or hazard does.",
    "review.spell.not_applied": lambda params: (
        f"The {params['item_id']} has the spell {params['spell_id']}, whose effect a referee has to apply."
    ),
    "review.monster.no_player_text": lambda params: (
        f"The monster {params['monster_id']} has no text of its own for the players."
    ),
}


def format_finding(finding: ReviewFinding) -> str:
    """Format a finding of an adventure review as a line of default English.

    Call it on each [`ReviewFinding`][osrlib.crawl.review.ReviewFinding] that
    [`review_adventure`][osrlib.crawl.review.review_adventure] returns, and show the line to an author beside the
    finding's [`location`][osrlib.crawl.review.ReviewFinding.location], or to the players before they start. The line
    says what's wrong and not where, and names quests, flags, and monsters by their ids. A line can give away what the
    adventure has in store, so for players you might show only the count of findings by
    [`severity`][osrlib.crawl.review.ReviewFinding.severity].

    To write your own wording, choose it by the finding's `code` and fill it from its `params`.

    Args:
        finding: A finding from `review_adventure`, or one you loaded from its JSON.

    Returns:
        One sentence, with no trailing newline.

    Raises:
        KeyError: If you built the finding by hand without a param that its code has.

    Examples:
        ```python
        from osrlib.crawl.review import ReviewFinding, ReviewSeverity
        from osrlib.messages import format_finding

        finding = ReviewFinding(
            code="review.flag.never_set",
            severity=ReviewSeverity.NEVER_HAPPENS,
            path=("triggers", 0, "conditions", 0),
            params={"key": "bell_rung"},
        )
        print(f"{finding.location}: {format_finding(finding)}")
        # triggers[0].conditions[0]: This reads the flag bell_rung, and nothing in the adventure sets it.
        ```
    """
    return _FINDINGS[finding.code](finding.params)

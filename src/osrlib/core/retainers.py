"""Hire retainers and check their loyalty: the two rolls of the SRD's Retainers page.

A retainer is an NPC (non-player character) whom a character hires to come on adventures. The
OSE SRD's Retainers page has the referee make two rolls for one: a 2d6 hiring reaction when a
character makes an offer, and a 2d6 loyalty check when the retainer is in great danger or an
adventure ends. This module makes both rolls. It doesn't add anyone to a party, pay anyone, or
make a retainer flee. You act on what the rolls return.

The members, in the order you use them:

- [`roll_hiring_reaction`][osrlib.core.retainers.roll_hiring_reaction] rolls an applicant's
  answer to an offer and returns a
  [`HiringReactionResult`][osrlib.core.retainers.HiringReactionResult].
- [`starting_loyalty`][osrlib.core.retainers.starting_loyalty] gives the loyalty score a new
  retainer starts with, from the hiring character's CHA and the hiring roll.
- [`check_loyalty`][osrlib.core.retainers.check_loyalty] rolls a loyalty check and returns a
  [`LoyaltyResult`][osrlib.core.retainers.LoyaltyResult].
- [`adjust_loyalty`][osrlib.core.retainers.adjust_loyalty] raises or lowers a loyalty score and
  limits it to the range from [`MIN_LOYALTY`][osrlib.core.retainers.MIN_LOYALTY] to
  [`MAX_LOYALTY`][osrlib.core.retainers.MAX_LOYALTY].
- [`HIRING_STREAM`][osrlib.core.retainers.HIRING_STREAM] and
  [`LOYALTY_STREAM`][osrlib.core.retainers.LOYALTY_STREAM] are the keys of the streams the two
  rolls draw from.
- [`RetainerTables`][osrlib.core.retainers.RetainerTables] contains the compiled Retainer Hiring
  Reactions table, a [`HiringReactionTable`][osrlib.core.retainers.HiringReactionTable] of
  [`HiringReactionBand`][osrlib.core.retainers.HiringReactionBand]s, each with a
  [`HiringReaction`][osrlib.core.retainers.HiringReaction].
  [`load_retainer_tables`][osrlib.data.load_retainer_tables] returns it.

Each function returns an event that only the referee may see, because the SRD has the referee
make both rolls: a [`HiringReactionRolledEvent`][osrlib.core.events.HiringReactionRolledEvent] and a
[`LoyaltyCheckedEvent`][osrlib.core.events.LoyaltyCheckedEvent]. The players learn an applicant's
answer, and they learn a retainer's loyalty from what the retainer does.

How many retainers a character can keep is
[`AbilityTables.max_retainers`][osrlib.core.abilities.AbilityTables.max_retainers], from the same
CHA table as the loyalty score. To generate a person to hire, call
[`generate_npc_adventurer`][osrlib.core.npc.generate_npc_adventurer].

osrlib settles these rules, which the SRD leaves open, and
[the adaptations register](https://mmacy.github.io/osrlib-python/adaptations/), the site page that
lists every place osrlib commits to one reading of the rules, records each one:

- A "Roll again" result is rolled again at once, with the same modifiers, until another result
  comes up.
- A loyalty score stays between 2 and 12, the range of the 2d6 it's checked against.
- A loyalty check always rolls. The morale rule that a score of 2 or 12 never checks is a rule
  for monsters.
- A loyalty check's modifier changes the score the roll is compared with, so a bonus makes the
  check easier.

Typical usage:

```python
from osrlib.core.retainers import (
    HIRING_STREAM,
    LOYALTY_STREAM,
    HiringReaction,
    check_loyalty,
    roll_hiring_reaction,
    starting_loyalty,
)
from osrlib.core.rng import RngStreams

streams = RngStreams(master_seed=20)

# Hild, with a CHA of 13, offers a torchbearer the wage they asked for.
offer = roll_hiring_reaction("hild", "applicant-1", charisma_modifier=1, stream=streams.get(HIRING_STREAM))
assert offer.result is HiringReaction.ACCEPTED
assert offer.rolls == (7, 6, 10)  # with the +1, the 7 and the 6 came up "Roll again"

loyalty = starting_loyalty(13, offer.loyalty_modifier)
assert loyalty == 8

# Later, in great danger, the retainer checks loyalty.
check = check_loyalty("retainer-1", loyalty, stream=streams.get(LOYALTY_STREAM))
assert check.roll == 7 and check.passed
```
"""

from pydantic import ConfigDict, model_validator

from osrlib.core._descriptions import _StrEnum
from osrlib.core.abilities import MAX_SCORE, MIN_SCORE
from osrlib.core.events import Event, HiringReactionRolledEvent, LoyaltyCheckedEvent
from osrlib.core.frozen import _Model
from osrlib.core.rng import RngStream, StreamName

__all__ = [
    "HIRING_STREAM",
    "LOYALTY_STREAM",
    "MAX_LOYALTY",
    "MIN_LOYALTY",
    "HiringReaction",
    "HiringReactionBand",
    "HiringReactionResult",
    "HiringReactionTable",
    "LoyaltyResult",
    "RetainerTables",
    "adjust_loyalty",
    "check_loyalty",
    "roll_hiring_reaction",
    "starting_loyalty",
]

HIRING_STREAM = StreamName.HIRING
"""The stream key for hiring retainers, `"hiring"`.

Pass `streams.get(HIRING_STREAM)` as the `stream` argument of
[`roll_hiring_reaction`][osrlib.core.retainers.roll_hiring_reaction]. The stream is separate from
every other, so hiring in town never changes an encounter's or a battle's rolls.

[`RngStreams.get`][osrlib.core.rng.RngStreams.get] creates the stream the first time you ask for
it, whether or not anything then draws from it, and a save lists every stream that exists. So ask
for this stream only once you know the roll will be made. If you call `streams.get(HIRING_STREAM)`
for a command you then refuse, or in a game that never hires anyone, the game's save gains a
`"hiring"` entry it wouldn't otherwise have.
"""

LOYALTY_STREAM = StreamName.LOYALTY
"""The stream key for retainers' loyalty checks, `"loyalty"`.

Pass `streams.get(LOYALTY_STREAM)` as the `stream` argument of
[`check_loyalty`][osrlib.core.retainers.check_loyalty]. The stream is separate from
[`COMBAT_STREAM`][osrlib.core.combat.COMBAT_STREAM], so a loyalty check in the middle of a battle
never changes the battle's attack, damage, or morale rolls.

[`RngStreams.get`][osrlib.core.rng.RngStreams.get] creates the stream the first time you ask for
it, whether or not anything then draws from it, and a save lists every stream that exists. So ask
for this stream only once you know the check will be rolled. If you call
`streams.get(LOYALTY_STREAM)` for a command you then refuse, or in a game with no retainers, the
game's save gains a `"loyalty"` entry it wouldn't otherwise have.
"""

MIN_LOYALTY = 2
"""The lowest loyalty score a retainer can have, the lowest total of the 2d6 it's checked against.

A retainer with this score passes a check only on a roll of 2. The SRD states no range for loyalty,
so the limit is osrlib's.
"""

MAX_LOYALTY = 12
"""The highest loyalty score a retainer can have, the highest total of the 2d6 it's checked against.

A retainer with this score passes every check that has no penalty. The SRD states no range for
loyalty, so the limit is osrlib's.
"""

_DICE_TOTALS = 11  # The totals 2d6 can make, 2 to 12.


class HiringReaction(_StrEnum):
    """How an applicant answers an offer to hire them, from the SRD's Retainer Hiring Reactions table.

    A [`HiringReactionBand`][osrlib.core.retainers.HiringReactionBand] has one of these for its
    range of 2d6 totals, and
    [`roll_hiring_reaction`][osrlib.core.retainers.roll_hiring_reaction] returns the one it rolled.
    An enum member compares equal to its string value.
    """

    ILL_WILL = "ill_will"
    """On a total of 2 or less, the applicant turns the offer down and bears the character ill will. The SRD
    applies a −1 penalty to later hiring rolls in the same settlement or area."""

    REFUSED = "refused"
    """On a total of 3 to 5, the applicant refuses the offer."""

    ROLL_AGAIN = "roll_again"
    """On a total of 6 to 8, the roll is made again. A table band can have this value, but
    [`roll_hiring_reaction`][osrlib.core.retainers.roll_hiring_reaction] never returns it."""

    ACCEPTED = "accepted"
    """On a total of 9 or more, the applicant accepts. On 12 or more, the band also has a
    `loyalty_modifier` of 1."""


class HiringReactionBand(_Model):
    """One band of the Retainer Hiring Reactions table: a range of 2d6 totals and the answer it gives.

    Read the bands to display the table. To look up a total, call
    [`HiringReactionTable.band`][osrlib.core.retainers.HiringReactionTable.band].
    """

    model_config = ConfigDict(frozen=True)

    label: str
    """The range as the SRD prints it, such as `"2 or less"`, `"3–5"`, or `"12 or more"`. The ranges use an en dash."""

    text: str
    """The SRD's English text for the band, such as `"Offer accepted, +1 loyalty"`.

    Show it to a referee. For text that players see, write your own wording for each `result` value.
    """

    min_total: int | None = None
    """The lowest 2d6 total in the band, or `None` on the lowest band, which has no lower limit.

    The modifiers can take a total below 2, and that total falls in the lowest band.
    """

    max_total: int | None = None
    """The highest 2d6 total in the band, or `None` on the highest band, which has no upper limit."""

    result: HiringReaction
    """The answer for a total in this band. Act on this value."""

    loyalty_modifier: int = 0
    """What the answer adds to the loyalty a new retainer starts with: 1 on the `"12 or more"` band, whose text
    ends "+1 loyalty", and 0 on the others. Pass it to
    [`starting_loyalty`][osrlib.core.retainers.starting_loyalty]."""

    @model_validator(mode="after")
    def _band_must_be_bounded_or_open(self) -> HiringReactionBand:
        if self.min_total is None and self.max_total is None:
            raise ValueError("a hiring reaction band needs at least one bound")
        if self.min_total is not None and self.max_total is not None and self.min_total > self.max_total:
            raise ValueError(f"hiring reaction band minimum {self.min_total} exceeds maximum {self.max_total}")
        if self.loyalty_modifier and self.result is not HiringReaction.ACCEPTED:
            raise ValueError("only an accepted offer changes the loyalty a retainer starts with")
        return self


class HiringReactionTable(_Model):
    """The Retainer Hiring Reactions table, which maps a 2d6 total to an applicant's answer.

    Get it from [`RetainerTables.hiring_reactions`][osrlib.core.retainers.RetainerTables.hiring_reactions]
    and look a total up with [`band`][osrlib.core.retainers.HiringReactionTable.band].
    [`roll_hiring_reaction`][osrlib.core.retainers.roll_hiring_reaction] rolls the dice and reads
    the table for you.
    """

    model_config = ConfigDict(frozen=True)

    bands: tuple[HiringReactionBand, ...]
    """The bands, from the worst answer to the best. Together they cover every total, with no gaps."""

    @model_validator(mode="after")
    def _bands_must_be_contiguous(self) -> HiringReactionTable:
        if len(self.bands) != 5:
            raise ValueError(f"expected 5 hiring reaction bands, got {len(self.bands)}")
        if self.bands[0].min_total is not None or self.bands[-1].max_total is not None:
            raise ValueError("the outer hiring reaction bands must be open (2 or less / 12 or more)")
        for previous, band in zip(self.bands, self.bands[1:], strict=False):
            if previous.max_total is None or band.min_total != previous.max_total + 1:
                raise ValueError("hiring reaction bands must be contiguous in 2d6 order")
        return self

    @model_validator(mode="after")
    def _rolling_again_must_end(self) -> HiringReactionTable:
        # A roll-again band with an open end, or bands as wide as every total 2d6 can make, could
        # send a modified roll back to the dice for ever.
        width = 0
        for band in self.bands:
            if band.result is not HiringReaction.ROLL_AGAIN:
                continue
            if band.min_total is None or band.max_total is None:
                raise ValueError("a roll-again band must have both bounds")
            width += band.max_total - band.min_total + 1
        if width >= _DICE_TOTALS:
            raise ValueError("the roll-again bands must cover fewer totals than 2d6 can make")
        return self

    def band(self, total: int) -> HiringReactionBand:
        """Return the band for a 2d6 total, with any modifier already added.

        A total below 2 or above 12 is valid, because the lowest and highest bands have no limit.
        [`roll_hiring_reaction`][osrlib.core.retainers.roll_hiring_reaction] rolls the dice and
        calls this for you, so call it yourself only to read the table for a total you have.

        Args:
            total: The 2d6 total plus the modifiers.

        Returns:
            The band the total falls in. Its `result` can be
            [`HiringReaction.ROLL_AGAIN`][osrlib.core.retainers.HiringReaction.ROLL_AGAIN].

        Examples:
            ```python
            from osrlib.core.retainers import HiringReaction
            from osrlib.data import load_retainer_tables

            table = load_retainer_tables().hiring_reactions

            assert table.band(7).result is HiringReaction.ROLL_AGAIN
            assert table.band(10).result is HiringReaction.ACCEPTED

            # A generous offer from a charismatic character can pass the printed top.
            best = table.band(14)
            assert (best.label, best.loyalty_modifier) == ("12 or more", 1)
            ```
        """
        # The bands are contiguous and in order, so the total's band is the first whose maximum it doesn't exceed.
        for band in self.bands:
            if band.max_total is not None and total <= band.max_total:
                return band
        return self.bands[-1]


class RetainerTables(_Model):
    """The tables the retainer rules read, compiled from the SRD's Retainers page.

    Get it from [`load_retainer_tables`][osrlib.data.load_retainer_tables]. Read
    `hiring_reactions` to display the table. The two CHA columns for retainers, the most a
    character can keep and the loyalty they start with, are in
    [`AbilityTables`][osrlib.core.abilities.AbilityTables] with the rest of the CHA table.

    The model is frozen, and the loader returns the same instance on every call.
    """

    model_config = ConfigDict(frozen=True)

    hiring_reactions: HiringReactionTable
    """The Retainer Hiring Reactions table, which maps a 2d6 total to an applicant's answer."""


class HiringReactionResult(_Model):
    """A hiring roll's outcome: the applicant's answer, and every roll that led to it.

    [`roll_hiring_reaction`][osrlib.core.retainers.roll_hiring_reaction] returns one. What happens
    to the applicant is up to you. The model is frozen.
    """

    model_config = ConfigDict(frozen=True)

    result: HiringReaction
    """The applicant's answer: `accepted`, `refused`, or `ill_will`. It's never `roll_again`."""

    loyalty_modifier: int = 0
    """What the answer adds to the loyalty the new retainer starts with: 1 on a total of 12 or more, and 0
    otherwise. Pass it to [`starting_loyalty`][osrlib.core.retainers.starting_loyalty]."""

    rolls: tuple[int, ...]
    """Every 2d6 total rolled, before the modifier, in the order rolled.

    The last one decided the answer. Each one before it, with the modifier added, came up "Roll again".
    """

    modifier: int = 0
    """The sum of the four modifiers you passed, which was added to every roll."""

    total: int
    """The last roll plus `modifier`. It can fall outside 2 to 12, where it's in the table's lowest or highest band."""

    events: tuple[Event, ...] = ()
    """The roll's [`HiringReactionRolledEvent`][osrlib.core.events.HiringReactionRolledEvent], ready to append to
    your log.

    It's visible to the referee only, because the SRD has the referee roll an applicant's reaction. It has every
    roll and each of the four modifiers.
    """


class LoyaltyResult(_Model):
    """A loyalty check's outcome: whether the retainer stays loyal.

    [`check_loyalty`][osrlib.core.retainers.check_loyalty] returns one. When `passed` is false,
    what the retainer does is up to you. The model is frozen.
    """

    model_config = ConfigDict(frozen=True)

    passed: bool
    """Whether the check succeeded: the roll was at or under the loyalty score plus the modifier."""

    roll: int
    """The 2d6 total."""

    modifier: int = 0
    """The modifier you passed, which was added to the loyalty score for this check."""

    events: tuple[Event, ...] = ()
    """The check's [`LoyaltyCheckedEvent`][osrlib.core.events.LoyaltyCheckedEvent], ready to append to your log.

    It's visible to the referee only, because the referee keeps a retainer's loyalty score and rolls the check.
    """


def _require_int(name: str, value: object, low: int | None = None, high: int | None = None) -> None:
    """Raise `ValueError` unless `value` is an integer, not a bool, within the limits given."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    if (low is not None and value < low) or (high is not None and value > high):
        raise ValueError(f"{name} must be from {low} to {high}, got {value}")


def _require_id(name: str, value: object) -> None:
    """Raise `ValueError` unless `value` is a string that isn't empty."""
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be a string that isn't empty, got {value!r}")


def roll_hiring_reaction(
    character_id: str,
    applicant_id: str,
    *,
    charisma_modifier: int = 0,
    offer_modifier: int = 0,
    reputation_modifier: int = 0,
    ill_will_modifier: int = 0,
    stream: RngStream,
) -> HiringReactionResult:
    """Roll an applicant's answer to a character's offer: 2d6 plus modifiers, read on the hiring table.

    Call this after a character makes an offer to a possible retainer. The roll changes nothing,
    and you act on the answer: add the applicant to the party on `accepted`, and on `ill_will`
    apply the SRD's −1 to later hiring rolls in the same settlement. For an accepted offer, pass
    the result's `loyalty_modifier` to
    [`starting_loyalty`][osrlib.core.retainers.starting_loyalty] for the retainer's loyalty score.

    The SRD's Retainer Hiring Reactions table reads a total of 2 or less as ill will, 3 to 5 as a
    refusal, 6 to 8 as "Roll again", 9 to 11 as an acceptance, and 12 or more as an acceptance
    with +1 loyalty. On "Roll again", this function rolls again at once with the same modifiers,
    and it repeats until another result comes up. The result includes every roll.

    The four modifiers are the SRD's: the hiring character's CHA, the attractiveness of the deal,
    the character's reputation, and ill will from an earlier applicant. You judge the deal and the
    reputation, because the SRD leaves both to the referee.

    Args:
        character_id: The entity id of the character who makes the offer, a string that isn't
            empty. It appears in the event, so a referee can see whose offer was rolled.
        applicant_id: An id for the applicant, which can be any string that isn't empty and that
            you tell applicants apart by. It appears in the event.
        charisma_modifier: The hiring character's CHA modifier to NPC reactions, from −2 to +2:
            [`Character.npc_reaction_modifier`][osrlib.core.character.Character.npc_reaction_modifier].
        offer_modifier: The modifier for the terms of the offer, from −2 to +2. The SRD specifies +1
            or +2 for a generous offer, and −1 or −2 for a poor one.
        reputation_modifier: The penalty for the hiring character's bad reputation: −1 or −2, or 0
            for a character with none.
        ill_will_modifier: −1 when an earlier applicant in the same settlement or area answered
            with ill will, and 0 otherwise.
        stream: The stream the dice come from, usually
            [`HIRING_STREAM`][osrlib.core.retainers.HIRING_STREAM]. Each roll takes two draws, and
            the function makes one roll unless "Roll again" comes up.

    Returns:
        The answer, whether it adds to the retainer's starting loyalty, and every roll. Its
        [`HiringReactionRolledEvent`][osrlib.core.events.HiringReactionRolledEvent] is visible to
        the referee only.

    Raises:
        ValueError: If an id isn't a string or is empty, or a modifier isn't an integer or is
            outside its range. The stream doesn't advance.

    Examples:
        ```python
        from osrlib.core.retainers import HIRING_STREAM, HiringReaction, roll_hiring_reaction
        from osrlib.core.rng import RngStreams

        hiring = RngStreams(master_seed=30).get(HIRING_STREAM)

        # A poor offer from a character with a bad reputation. The 11 comes to 8, which is "Roll again", and
        # the 6 that follows comes to 3.
        poor = roll_hiring_reaction("hild", "applicant-1", offer_modifier=-1, reputation_modifier=-2, stream=hiring)
        assert (poor.rolls, poor.modifier, poor.total) == ((11, 6), -3, 3)
        assert poor.result is HiringReaction.REFUSED

        # A generous offer from a character with a CHA of 18.
        generous = roll_hiring_reaction("hild", "applicant-2", charisma_modifier=2, offer_modifier=2, stream=hiring)
        assert (generous.rolls, generous.total) == ((9,), 13)
        assert generous.result is HiringReaction.ACCEPTED
        assert generous.loyalty_modifier == 1  # 12 or more
        ```
    """
    from osrlib.data import load_retainer_tables

    _require_id("character_id", character_id)
    _require_id("applicant_id", applicant_id)
    _require_int("charisma_modifier", charisma_modifier, -2, 2)
    _require_int("offer_modifier", offer_modifier, -2, 2)
    _require_int("reputation_modifier", reputation_modifier, -2, 0)
    _require_int("ill_will_modifier", ill_will_modifier, -1, 0)
    table = load_retainer_tables().hiring_reactions
    modifier = charisma_modifier + offer_modifier + reputation_modifier + ill_will_modifier
    rolls: list[int] = []
    while True:
        rolled = stream.randbelow(6) + 1 + stream.randbelow(6) + 1
        rolls.append(rolled)
        band = table.band(rolled + modifier)
        if band.result is not HiringReaction.ROLL_AGAIN:
            break
    total = rolls[-1] + modifier
    event = HiringReactionRolledEvent(
        character_id=character_id,
        applicant_id=applicant_id,
        rolls=tuple(rolls),
        charisma_modifier=charisma_modifier,
        offer_modifier=offer_modifier,
        reputation_modifier=reputation_modifier,
        ill_will_modifier=ill_will_modifier,
        modifier=modifier,
        total=total,
        result=band.result.value,
        loyalty_modifier=band.loyalty_modifier,
    )
    return HiringReactionResult(
        result=band.result,
        loyalty_modifier=band.loyalty_modifier,
        rolls=tuple(rolls),
        modifier=modifier,
        total=total,
        events=(event,),
    )


def adjust_loyalty(loyalty: int, change: int) -> int:
    """Return a loyalty score raised or lowered by `change`, and limited to the range from 2 to 12.

    Use it when a retainer's treatment changes their loyalty. The SRD states that saving a retainer
    from danger or a generous reward can raise it, and that ill-treatment or a lack of treasure can
    lower it. You decide how much each is worth. The result never leaves the range from
    [`MIN_LOYALTY`][osrlib.core.retainers.MIN_LOYALTY] to
    [`MAX_LOYALTY`][osrlib.core.retainers.MAX_LOYALTY]. Keep the new score, and pass it to
    [`check_loyalty`][osrlib.core.retainers.check_loyalty] at the retainer's next check. To change
    the score for one check only, pass that function a `modifier` instead.

    Args:
        loyalty: The score now, from 2 to 12.
        change: What to add to it. A negative number lowers it.

    Returns:
        The new score, from 2 to 12.

    Raises:
        ValueError: If `loyalty` isn't an integer from 2 to 12, or `change` isn't an integer.

    Examples:
        ```python
        from osrlib.core.retainers import adjust_loyalty

        assert adjust_loyalty(7, 1) == 8
        assert adjust_loyalty(12, 1) == 12  # already as loyal as a retainer gets
        assert adjust_loyalty(3, -4) == 2
        ```
    """
    _require_int("loyalty", loyalty, MIN_LOYALTY, MAX_LOYALTY)
    _require_int("change", change)
    return max(MIN_LOYALTY, min(MAX_LOYALTY, loyalty + change))


def starting_loyalty(charisma: int, loyalty_modifier: int = 0) -> int:
    """Return the loyalty score a new retainer starts with, from the hiring character's CHA.

    Call it when an applicant accepts an offer, and keep the score to pass to
    [`check_loyalty`][osrlib.core.retainers.check_loyalty] at each of the retainer's loyalty
    checks. The score is the Loyalty column of the SRD's CHA table, which
    [`AbilityTables.retainer_loyalty`][osrlib.core.abilities.AbilityTables.retainer_loyalty] reads,
    plus the modifier, limited to the range from 2 to 12.

    Args:
        charisma: The hiring character's CHA score, a whole number from 3 to 18.
        loyalty_modifier: What to add to the table's score. Pass a
            [`HiringReactionResult.loyalty_modifier`][osrlib.core.retainers.HiringReactionResult.loyalty_modifier],
            which is 1 for an offer accepted on a total of 12 or more.

    Returns:
        The loyalty score, from 2 to 12. With a hiring roll's modifier it's from 4, at a CHA of 3,
        to 11, at a CHA of 18 and a total of 12 or more.

    Raises:
        ValueError: If `charisma` isn't an integer from 3 to 18, or `loyalty_modifier` isn't an
            integer.

    Examples:
        ```python
        from osrlib.core.retainers import starting_loyalty

        assert starting_loyalty(10) == 7
        assert starting_loyalty(10, 1) == 8  # hired on a roll of 12 or more
        assert starting_loyalty(18, 1) == 11
        ```
    """
    from osrlib.data import load_ability_tables

    _require_int("charisma", charisma, MIN_SCORE, MAX_SCORE)
    _require_int("loyalty_modifier", loyalty_modifier)
    return adjust_loyalty(load_ability_tables().retainer_loyalty(charisma), loyalty_modifier)


def check_loyalty(
    retainer_id: str, loyalty: int, *, modifier: int = 0, cause: str | None = None, stream: RngStream
) -> LoyaltyResult:
    """Check a retainer's loyalty: 2d6 against their loyalty score, where a roll at or under it passes.

    Call this when a retainer must check loyalty, and act on the result yourself: this function
    doesn't make anyone flee or quit. The SRD describes two occasions. In unexpectedly great danger, a
    retainer who fails "will likely flee". After an adventure, one who fails "will not work for the
    PC again". A retainer makes this check in place of a morale check, so don't call
    [`check_morale`][osrlib.core.combat.check_morale] for one.

    The check always rolls, whatever the score. A retainer with a loyalty of 12 passes every check
    that has no penalty, and one with a loyalty of 2 passes only on a roll of 2.

    Args:
        retainer_id: The entity id of the retainer, a string that isn't empty. It appears in the
            event, so a referee can see who checked.
        loyalty: The retainer's loyalty score, from 2 to 12. Get a new retainer's from
            [`starting_loyalty`][osrlib.core.retainers.starting_loyalty].
        modifier: An adjustment to the loyalty score for this check alone. A positive number makes
            the check easier to pass, and a negative number makes it harder. The SRD specifies none,
            so you decide the size of one.
        cause: A short code of your own for why the check is made, such as `"employer_fell"`, or
            `None`, the default, for none. The function doesn't read it. It goes into the event's
            [`cause`][osrlib.core.events.LoyaltyCheckedEvent.cause], so a referee can tell one check
            from another in the log.
        stream: The stream the 2d6 comes from, usually
            [`LOYALTY_STREAM`][osrlib.core.retainers.LOYALTY_STREAM]. The check takes two draws.

    Returns:
        The outcome. Its [`LoyaltyCheckedEvent`][osrlib.core.events.LoyaltyCheckedEvent] is visible
        to the referee only, because the referee keeps the score and rolls the check.

    Raises:
        ValueError: If `retainer_id` isn't a string or is empty, `loyalty` isn't an integer from 2
            to 12, `modifier` isn't an integer, or `cause` is neither `None` nor a string that isn't
            empty. The stream doesn't advance.

    Examples:
        ```python
        from osrlib.core.retainers import LOYALTY_STREAM, check_loyalty
        from osrlib.core.rng import RngStreams

        loyalty = RngStreams(master_seed=16).get(LOYALTY_STREAM)

        steady = check_loyalty("retainer-1", 7, stream=loyalty)
        assert steady.roll == 7 and steady.passed  # a roll equal to the score passes

        shaken = check_loyalty("retainer-1", 7, modifier=-2, stream=loyalty)
        assert shaken.roll == 7 and not shaken.passed  # 7 is over 7 - 2
        ```
    """
    _require_id("retainer_id", retainer_id)
    _require_int("loyalty", loyalty, MIN_LOYALTY, MAX_LOYALTY)
    _require_int("modifier", modifier)
    if cause is not None:
        _require_id("cause", cause)
    rolled = stream.randbelow(6) + 1 + stream.randbelow(6) + 1
    passed = rolled <= loyalty + modifier
    event = LoyaltyCheckedEvent(
        code="retainer.loyalty.passed" if passed else "retainer.loyalty.failed",
        retainer_id=retainer_id,
        loyalty=loyalty,
        roll=rolled,
        modifier=modifier,
        passed=passed,
        cause=cause,
    )
    return LoyaltyResult(passed=passed, roll=rolled, modifier=modifier, events=(event,))

"""Rolling dice from the strings the rules are written in.

[`roll`][osrlib.core.dice.roll] is the entry point. Pass it a dice expression like
`"3d6"` and an [`RngStream`][osrlib.core.rng.RngStream] from
[`RngStreams.get`][osrlib.core.rng.RngStreams.get], and it returns a
[`RollResult`][osrlib.core.dice.RollResult] with each die and the total. Call
[`parse`][osrlib.core.dice.parse] first only when you want to check an expression
without rolling it, or to read its parts. Every dice field in the compiled SRD data
is written in this grammar, so you can pass monster damage, treasure quantities, and
spell effects straight to `roll`.

The members, in the order you use them:

- [`roll`][osrlib.core.dice.roll]: takes an expression and a stream, and returns a
  [`RollResult`][osrlib.core.dice.RollResult].
- [`parse`][osrlib.core.dice.parse]: takes an expression string and returns a
  [`DiceExpression`][osrlib.core.dice.DiceExpression], or raises if the string is
  malformed.
- [`ALLOWED_SIDES`][osrlib.core.dice.ALLOWED_SIDES]: the die sizes an expression may
  use.

The grammar is `NdS` with an optional `+M` or `-M` modifier and an optional `×K`
multiplier, with `x` and `*` accepted as ASCII aliases for `×`: `3d6`, `1d6+1`, `1d4-1`,
`2d6×10`. `N` defaults to 1, `d%` means `d100`, and the die sizes are the closed set
{2, 3, 4, 6, 8, 10, 12, 20, 100}. Parsing ignores case and surrounding whitespace,
rejects whitespace inside the expression, and requires the order dice, then modifier,
then multiplier. Numerals are plain ASCII digits with no leading zeros: the dice count
runs 1 to 999, the modifier's magnitude reaches 999999, and the multiplier runs 1 to
999999. Anything else raises
[`ContentValidationError`][osrlib.errors.ContentValidationError].

A total is `(sum of the dice + M) × K`, so the modifier applies before the multiplier.
That isn't ordinary arithmetic precedence: `2d6+1×10` means `(2d6 + 1) × 10`, the
convention B/X treasure rolls are printed in, not `2d6 + 10`.

Totals aren't clamped, so `1d4-1` can come out 0 and `1d4-2` can come out −1. The rule
that an attack deals at least 1 point of damage is a combat rule, and
[`resolve_attack`][osrlib.core.combat.resolve_attack] applies it for you.

There's no default stream and no module-level random number generator. You pass the
stream on every call, and that's what makes a game replayable.
"""

import re

from pydantic import ConfigDict, Field, field_validator

from osrlib.core._arguments import _require_collaborators
from osrlib.core.frozen import _Model
from osrlib.core.rng import RngStream
from osrlib.errors import ContentValidationError

__all__ = [
    "ALLOWED_SIDES",
    "DiceExpression",
    "RollResult",
    "parse",
    "roll",
]

ALLOWED_SIDES = frozenset({2, 3, 4, 6, 8, 10, 12, 20, 100})
"""Every die size an expression may use: 2, 3, 4, 6, 8, 10, 12, 20, and 100.

These are the dice B/X uses and the only sizes the compiled SRD data contains.
Read the set to offer a picker or to check a size before you build an expression.
[`parse`][osrlib.core.dice.parse] checks it for you and raises
[`ContentValidationError`][osrlib.errors.ContentValidationError] on anything else, so a
d7 never reaches a rules function.

The set is a `frozenset`, so you can't add to it. To roll a die of another size, draw
it yourself with [`RngStream.randbelow`][osrlib.core.rng.RngStream.randbelow], which
takes any positive bound.
"""

# Canonical ASCII digits only, no leading zeros, bounded lengths. Whatever parse accepts
# becomes part of the grammar, so this pattern rejects what \d would accept (Unicode digits,
# 5000-digit numerals) before anyone comes to depend on it.
_COUNT_DIGITS = 3
"""The most digits the count of dice in an expression string can have."""

_MAX_COUNT = 10**_COUNT_DIGITS - 1
"""The most dice an expression string can roll: 999."""

_MODIFIER_DIGITS = 6
"""The most digits a modifier in an expression string can have."""

_MAX_MODIFIER = 10**_MODIFIER_DIGITS - 1
"""The largest modifier, up or down, that an expression string can write: 999,999."""

_EXPRESSION_PATTERN = re.compile(
    rf"""
    (?P<count>[1-9][0-9]{{0,{_COUNT_DIGITS - 1}}})?
    d
    (?P<sides>%|[1-9][0-9]{{0,2}})
    (?P<modifier>[+-](?:0|[1-9][0-9]{{0,{_MODIFIER_DIGITS - 1}}}))?
    (?:[x×*](?P<multiplier>[1-9][0-9]{{0,5}}))?
    """,
    re.IGNORECASE | re.VERBOSE,
)


class DiceExpression(_Model):
    """A dice expression taken apart: how many dice, of what size, plus what, times what.

    [`parse`][osrlib.core.dice.parse] returns one. Read its fields to show a roll before
    it happens ("2d6+1, ×10"), to work out a range, or to check which dice a piece of
    content uses. Pass it to [`roll`][osrlib.core.dice.roll] when you want the result.
    Passing `roll` the same expression object each time saves parsing the string again.

    You can also construct one from its parts instead of formatting a string, and the
    constructor validates them. The model is frozen. To change a part, copy it with
    `expression.model_copy(update={"count": 4})`. The copy is validated, so a die size
    outside [`ALLOWED_SIDES`][osrlib.core.dice.ALLOWED_SIDES] raises a pydantic
    `ValidationError`.

    Examples:
        ```python
        from osrlib.core.dice import parse

        expression = parse("2d6+1×10")
        assert (expression.count, expression.sides) == (2, 6)
        assert (expression.modifier, expression.multiplier) == (1, 10)

        # The lowest and highest totals the expression can produce.
        lowest = (expression.count + expression.modifier) * expression.multiplier
        highest = (expression.count * expression.sides + expression.modifier) * expression.multiplier
        assert (lowest, highest) == (30, 130)
        ```
    """

    model_config = ConfigDict(frozen=True)

    count: int = Field(ge=1)
    """How many dice to roll. At least 1, and at most 999 from a parsed string."""

    sides: int
    """How many sides each die has.

    One of [`ALLOWED_SIDES`][osrlib.core.dice.ALLOWED_SIDES]. Any other value raises a
    pydantic `ValidationError`. A `d%` in the source string becomes 100 here.
    """

    modifier: int = 0
    """What to add to the sum of the dice, before the multiplier. Negative subtracts, and 0 means none."""

    multiplier: int = Field(default=1, ge=1)
    """What to multiply the modified sum by, after the modifier. 1 means none.

    B/X treasure rolls are printed this way, as in `2d6×1000` gold pieces.
    """

    @field_validator("sides")
    @classmethod
    def _sides_must_be_allowed(cls, value: int) -> int:
        if value not in ALLOWED_SIDES:
            raise ValueError(f"die size must be one of {sorted(ALLOWED_SIDES)}, got {value}")
        return value


class RollResult(_Model):
    """What a dice roll produced: each die, and the total they add up to.

    [`roll`][osrlib.core.dice.roll] returns one. Use `total` as the result of the
    roll, and show `rolls` to the player if you display dice.
    [`damage_roll`][osrlib.core.combat.damage_roll] returns one too, and a
    [`DamageDealtEvent`][osrlib.core.events.DamageDealtEvent] lists its dice in `rolls`,
    so you can use the same display code for damage.

    Examples:
        ```python
        from osrlib.core.dice import roll
        from osrlib.core.rng import RngStreams

        result = roll("2d6+1×10", RngStreams(master_seed=42).get("treasure"))
        assert result.rolls == (4, 2)
        assert result.total == (sum(result.rolls) + result.modifier) * result.multiplier
        assert result.total == 70
        ```
    """

    model_config = ConfigDict(frozen=True)

    rolls: tuple[int, ...]
    """What each die came up, in the order they were rolled. One entry per die."""

    modifier: int
    """The modifier that was added to the sum of the dice, copied from the expression."""

    multiplier: int
    """The multiplier that was applied after the modifier, copied from the expression."""

    total: int
    """The result of the roll: the sum of the dice, plus the modifier, times the multiplier.

    Not clamped, so a `1d4-1` roll can total 0.
    """


def parse(expression: str) -> DiceExpression:
    """Take a dice expression string apart into its dice, modifier, and multiplier.

    Call this to check an expression that a player or an adventure file supplies before
    you trust it, or to read its parts. To roll instead, call
    [`roll`][osrlib.core.dice.roll], which parses the string itself. Parsing first saves
    nothing unless you roll the same expression many times.

    Args:
        expression: A dice expression like `"3d6"`, `"d%"`, or `"2d6+1×10"`. Case doesn't
            matter and surrounding whitespace is ignored.

    Returns:
        The expression taken apart, frozen.

    Raises:
        ContentValidationError: If the string doesn't match the grammar: a die size
            outside [`ALLOWED_SIDES`][osrlib.core.dice.ALLOWED_SIDES], zero dice, a zero
            multiplier, a numeral with a leading zero or a non-ASCII digit, whitespace
            inside the expression, or the parts out of the fixed dice, modifier,
            multiplier order.
        TypeError: If `expression` isn't a string.

    Examples:
        ```python
        from osrlib.core.dice import parse
        from osrlib.errors import ContentValidationError

        assert parse("3d6").count == 3

        # A bare d means one die, and d% means d100.
        assert parse("d%").count == 1
        assert parse("d%").sides == 100

        # A die the rules never roll is refused.
        try:
            parse("2d7")
        except ContentValidationError as error:
            assert "die size must be one of" in str(error)
        ```
    """
    if not isinstance(expression, str):
        raise TypeError(f"expression must be a str, got {type(expression).__name__}")
    text = expression.strip()
    match = _EXPRESSION_PATTERN.fullmatch(text)
    if match is None:
        raise ContentValidationError(f"invalid dice expression: {expression!r}")
    count = int(match["count"]) if match["count"] is not None else 1
    sides = 100 if match["sides"] == "%" else int(match["sides"])
    if sides not in ALLOWED_SIDES:
        raise ContentValidationError(f"die size must be one of {sorted(ALLOWED_SIDES)}: {expression!r}")
    modifier = int(match["modifier"]) if match["modifier"] is not None else 0
    multiplier = int(match["multiplier"]) if match["multiplier"] is not None else 1
    return DiceExpression(count=count, sides=sides, modifier=modifier, multiplier=multiplier)


def _lowest_total(expression: DiceExpression) -> int:
    """Return the lowest total `expression` can roll, with every die showing 1."""
    return (expression.count + expression.modifier) * expression.multiplier


def _highest_total(expression: DiceExpression) -> int:
    """Return the highest total `expression` can roll, with every die showing its highest face."""
    return (expression.count * expression.sides + expression.modifier) * expression.multiplier


def roll(expression: str | DiceExpression, stream: RngStream) -> RollResult:
    """Roll a dice expression, drawing from the stream you pass.

    osrlib rolls most of its dice with this function. Get a stream from
    [`RngStreams.get`][osrlib.core.rng.RngStreams.get] and reuse it: the same seed and
    the same sequence of calls give the same rolls, which is what lets you replay a saved
    game. Use the number in `total`, and show `rolls` if you display dice.

    The function rolls the dice one at a time, and each die of size S is
    [`randbelow(S)`][osrlib.core.rng.RngStream.randbelow] plus 1. That mapping doesn't
    change between releases, because a change would alter the rolls of every saved game.

    Args:
        expression: What to roll, as a string that `roll` parses for you or as a
            [`DiceExpression`][osrlib.core.dice.DiceExpression] you already parsed.
        stream: The stream to draw from. It advances, so passing the same stream again
            continues the sequence instead of repeating the dice.

    Returns:
        The dice and the total. The total isn't clamped, so it can be zero or negative
        when the expression has a negative modifier.

    Raises:
        ContentValidationError: If a string expression doesn't match the grammar.
        TypeError: If `expression` is neither a string nor a `DiceExpression`.
        ValueError: If `stream` isn't an `RngStream`. The call draws nothing.

    Examples:
        ```python
        from osrlib.core.dice import roll
        from osrlib.core.rng import RngStreams

        stream = RngStreams(master_seed=42).get("treasure")

        # A plain 3d6: three dice, summed.
        scores = roll("3d6", stream)
        assert scores.rolls == (4, 2, 3)
        assert scores.total == 9

        # Modifier then multiplier: (2d6 + 1) × 10, in that order.
        gold = roll("2d6+1×10", stream)
        assert gold.total == (sum(gold.rolls) + 1) * 10

        # A fresh stream on the same seed repeats the sequence exactly.
        again = roll("3d6", RngStreams(master_seed=42).get("treasure"))
        assert again.rolls == scores.rolls
        ```
    """
    _require_collaborators(stream=stream)
    if isinstance(expression, str):
        expression = parse(expression)
    elif not isinstance(expression, DiceExpression):
        raise TypeError(f"expression must be a str or DiceExpression, got {type(expression).__name__}")
    rolls = tuple(stream.randbelow(expression.sides) + 1 for _ in range(expression.count))
    total = (sum(rolls) + expression.modifier) * expression.multiplier
    return RollResult(
        rolls=rolls,
        modifier=expression.modifier,
        multiplier=expression.multiplier,
        total=total,
    )

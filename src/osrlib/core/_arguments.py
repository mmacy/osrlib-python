"""Argument checks that a kernel function runs before its first draw.

The agent guide's pure-validation rule says a kernel function checks its arguments before it draws from a stream, and
refuses a bad one with `ValueError`, so a refused call costs no draw and changes nothing. Python doesn't check a type
annotation when the function runs, so an argument of the wrong type, such as `None` for an id or `2.5` for a count,
would otherwise reach the draws and fail after them, or come out in a plausible-looking result. Each function here
raises `ValueError` with a message that names the argument.

A boolean isn't an integer here, although Python counts `True` as 1, because no caller means `True` as a number.
"""

from collections.abc import Collection, Mapping, Sequence
from enum import Enum
from functools import cache


def _require_int(name: str, value: object, low: int | None = None, high: int | None = None) -> None:
    """Raise `ValueError` unless `value` is an integer, not a boolean, within the limits given.

    Args:
        name: The argument's name, for the message.
        value: The argument.
        low: The smallest value allowed, or `None` for no limit.
        high: The largest value allowed, or `None` for no limit.

    Raises:
        ValueError: If `value` isn't an integer, is a boolean, or is outside the limits.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    if low is not None and high is not None and not low <= value <= high:
        raise ValueError(f"{name} must be from {low} to {high}, got {value}")
    if low is not None and value < low:
        raise ValueError(f"{name} must be at least {low}, got {value}")
    if high is not None and value > high:
        raise ValueError(f"{name} must be at most {high}, got {value}")


def _require_optional_int(name: str, value: object) -> None:
    """Raise `ValueError` unless `value` is `None` or an integer, not a boolean."""
    if value is not None:
        _require_int(name, value)


def _require_id(name: str, value: object) -> None:
    """Raise `ValueError` unless `value` is a string that isn't empty."""
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be a string that isn't empty, got {value!r}")


def _require_str(name: str, value: object) -> None:
    """Raise `ValueError` unless `value` is a string. An empty string passes, for an id that a save can hold."""
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string, got {value!r}")


def _require_optional_str(name: str, value: object) -> None:
    """Raise `ValueError` unless `value` is `None` or a string."""
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{name} must be a string or None, got {value!r}")


def _require_bool(name: str, value: object) -> None:
    """Raise `ValueError` unless `value` is `True` or `False`."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be True or False, got {value!r}")


def _require_enum[E: Enum](name: str, value: object, enum: type[E]) -> E:
    """Return `value` as a member of `enum`, which it can be already or name by its value.

    Raises:
        ValueError: If `value` is neither a member of `enum` nor the value of one.
    """
    if isinstance(value, enum):
        return value
    try:
        return enum(value)
    except ValueError, TypeError:
        choices = ", ".join(repr(member.value) for member in enum)
        raise ValueError(f"{name} must be one of {choices}, got {value!r}") from None


def _require_dice(name: str, value: object) -> None:
    """Raise `ValueError` unless `value` is a `DiceExpression` or a string that parses as one."""
    from osrlib.core.dice import DiceExpression, parse
    from osrlib.errors import ContentValidationError

    if isinstance(value, DiceExpression):
        return
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a dice expression, got {value!r}")
    try:
        parse(value)
    except ContentValidationError:
        raise ValueError(f"{name} must be a dice expression, got {value!r}") from None


def _require_sequence(name: str, value: object, item: type | tuple[type, ...]) -> None:
    """Raise `ValueError` unless `value` is a sequence, not a string, whose every entry is an instance of `item`.

    A string is a sequence of strings to Python, but a caller who passes one meant a single entry, not its letters,
    so a string is refused.
    """
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence, such as a list or a tuple, and not a string, got {value!r}")
    allowed = item if isinstance(item, tuple) else (item,)
    for entry in value:
        if not isinstance(entry, item) or (isinstance(entry, bool) and bool not in allowed):
            raise ValueError(f"{name} has an entry of the wrong type: {entry!r}")


def _require_collaborators(optional: Collection[str] = (), **values: object) -> None:
    """Raise `ValueError` unless each collaborator argument is of the kind its name says, before the caller draws.

    A collaborator is an object a kernel function works through rather than a value it reads: a stream, the id
    allocator, the effects ledger, the clock, the creature registry, the ruleset, or the spell catalog. A name that
    ends in `stream` needs a `randbelow` method, so a test's scripted stream passes, and `allocator` needs an
    `allocate` method. The others need their class, and `registry` needs a mapping. A name in `optional` may be
    `None`.

    Raises:
        ValueError: If a value isn't of its kind. The message names the argument.
    """
    for name, value in values.items():
        if value is None and name in optional:
            continue
        if name == "stream" or name.endswith("_stream"):
            ok, kind = callable(getattr(value, "randbelow", None)), "an RngStream"
        elif name == "allocator":
            ok, kind = callable(getattr(value, "allocate", None)), "an IdAllocator"
        elif name == "registry":
            ok, kind = isinstance(value, Mapping), "a mapping of entity ids to creatures"
        else:
            expected = _collaborator_classes()[name]
            ok, kind = isinstance(value, expected), f"a {expected.__name__}"
        if not ok:
            raise ValueError(f"{name} must be {kind}, got {value!r}")


@cache
def _collaborator_classes() -> dict[str, type]:
    """The classes of the collaborators that `_require_collaborators` checks by class, imported when first needed.

    The modules that define them import this one, so importing them at module scope would create a cycle.
    """
    from osrlib.core.clock import GameClock
    from osrlib.core.effects import EffectsLedger
    from osrlib.core.ruleset import Ruleset
    from osrlib.core.spells import SpellCatalog

    return {"clock": GameClock, "ledger": EffectsLedger, "ruleset": Ruleset, "spell_catalog": SpellCatalog}

"""Readers for the free-form params that monster abilities, spell effects, and effect definitions contain.

A param is a value in a model's `params` mapping, which a document supplies. Play reads a param through one of these
functions, and the model's validator calls the same function when the model is built, so a value play can't read is
refused when the document loads, and play can read every value the validator accepts. Each function raises
`ValueError` with a message that includes the key.
"""

from collections.abc import Mapping
from typing import Any

from osrlib.core.clock import TimeUnit
from osrlib.core.dice import _lowest_total, parse
from osrlib.errors import ContentValidationError


def _whole_number_param(params: Mapping[str, Any], key: str, default: int = 0) -> int:
    """Return a param as `int()` reads it, or `default` when the params don't have the key.

    A boolean isn't a whole number, although Python's `int()` reads `True` as 1, so it's refused.

    Raises:
        ValueError: If the value is a boolean, or `int()` can't read it.
    """
    value = params.get(key, default)
    if isinstance(value, bool):
        raise ValueError(f"the {key} param has to be a whole number, got {value!r}")
    try:
        return int(value)
    except TypeError, ValueError:
        raise ValueError(f"the {key} param has to be a whole number, got {value!r}") from None


def _optional_whole_number_param(params: Mapping[str, Any], key: str) -> int | None:
    """Return a param as `int()` reads it, or None when the params don't have the key."""
    return _whole_number_param(params, key) if key in params else None


def _flag_param(params: Mapping[str, Any], key: str) -> bool:
    """Return a flag param by its meaning, or False when the params don't have the key.

    `True`, `1`, and the string `"true"` in any letter case mean true. `False`, `0`, and `"false"` in any letter case
    mean false.

    Raises:
        ValueError: If the value is any other number or string, such as `2`, `"yes"`, or `""`, or a list.
    """
    value = params.get(key, False)
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return value == 1
    if isinstance(value, str) and value.lower() in ("true", "false"):
        return value.lower() == "true"
    raise ValueError(f"the {key} param has to be true or false, got {value!r}")


def _required_param(params: Mapping[str, Any], key: str) -> Any:
    """Return a param that its reader can't do without.

    Raises:
        ValueError: If the params don't have the key.
    """
    if key not in params:
        raise ValueError(f"the {key} param is required")
    return params[key]


def _dice_param(params: Mapping[str, Any], key: str, default: str | None = None, *, minimum: int | None = None) -> str:
    """Return a param as the dice expression that play rolls, or `default` when the params don't have the key.

    Args:
        params: The params to read.
        key: The key to read.
        default: The expression play rolls when the key is absent. With no default, the key is required.
        minimum: The lowest total the expression may roll, for a reader that passes the total to a function that
            refuses a smaller one, such as `deal_damage`, which refuses a negative amount.

    Raises:
        ValueError: If the key is absent and there's no default, the value isn't a dice expression, or the
            expression can roll a total below `minimum`.
    """
    value = params.get(key, default) if default is not None else _required_param(params, key)
    expression = str(value)
    try:
        parsed = parse(expression)
    except ContentValidationError:
        raise ValueError(f"the {key} param has to be a dice expression, got {value!r}") from None
    if minimum is not None and _lowest_total(parsed) < minimum:
        raise ValueError(f"the {key} param {expression!r} can roll a total below {minimum}")
    return expression


def _time_unit_param(params: Mapping[str, Any], key: str, default: str | None = None) -> TimeUnit:
    """Return a param as a [`TimeUnit`][osrlib.core.clock.TimeUnit], or `default` when the params don't have the key.

    Raises:
        ValueError: If the key is absent and there's no default, or the value isn't a `TimeUnit` value.
    """
    value = params.get(key, default) if default is not None else _required_param(params, key)
    try:
        return TimeUnit(str(value))
    except ValueError:
        raise ValueError(f"the {key} param has to be round, turn, or day, got {value!r}") from None


def _names_param(params: Mapping[str, Any], key: str) -> tuple[str, ...]:
    """Return a param that lists names, such as creature categories, or an empty tuple when it's absent or empty.

    A string is one name, so `"undead"` lists undead.

    Raises:
        ValueError: If the value is a number or `True`.
    """
    value = params.get(key, ())
    if isinstance(value, str):
        return (value,) if value else ()
    if isinstance(value, tuple | list):
        return tuple(str(entry) for entry in value)
    if not value:
        return ()
    raise ValueError(f"the {key} param has to be a list or a string, got {value!r}")


def _save_category_param(params: Mapping[str, Any], key: str, default: str | None = None) -> Any:
    """Return a param as a [`SaveCategory`][osrlib.core.combat.SaveCategory], or `default` when it's absent.

    Raises:
        ValueError: If the key is absent and there's no default, or the value isn't a `SaveCategory` value.
    """
    # Deferred import: combat.py imports the modules that read params, so importing it at module scope would create a
    # cycle.
    from osrlib.core.combat import SaveCategory

    value = params.get(key, default) if default is not None else _required_param(params, key)
    try:
        return SaveCategory(str(value))
    except ValueError:
        raise ValueError(f"the {key} param has to be a saving throw category, got {value!r}") from None

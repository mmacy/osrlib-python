"""The length of the ids in an adventure, and the refusal of one that has an overlong id.

Validation, the views, and play put ids into keys, labels, and references, once for each thing that names them. A
document of a few megabytes with one very long id could therefore use all the memory there is.
"""

from collections.abc import Iterator, Mapping
from functools import cache
from typing import TypeAliasType, get_args

from pydantic import BaseModel

from osrlib.crawl._unknown_fields import _location
from osrlib.crawl.gates import _LASTING_MODIFIER_PREFIX
from osrlib.errors import ContentValidationError

_MAX_LENGTH = 200
"""The same limit as `MAX_ID_LENGTH` in `osrlib.crawl.adventure`, which imports this module."""

_REPORTED = 20
"""The most overlong ids that one validation lists."""

_QUOTED = 40
"""How many characters of an overlong id an error line quotes."""

_ID_SUFFIXES = ("_id", "_ids", "_ref")

# `tests/test_id_lengths.py` goes through every string field of an adventure and fails for one that neither these names
# nor its own list of texts has.
_ID_FIELDS = frozenset({"appears_as", "fired_by", "id", "key", "since_flag"})
"""The fields of an adventure whose strings are ids, besides those that `_ID_SUFFIXES` and `_KIND_FIELDS` cover."""

_KIND_FIELDS = frozenset({"cures_effect_kinds", "kind"})
"""The fields with kinds of effects. A lasting modifier's kind is its id after `_LASTING_MODIFIER_PREFIX`."""

_KEYED_FIELDS = frozenset({"edges", "travel_turns"})
"""The mappings of an adventure whose keys are ids or go into error lines as ids do."""


def _is_id_field(name: str) -> bool:
    return name in _ID_FIELDS or name in _KIND_FIELDS or name.endswith(_ID_SUFFIXES)


def _measured(name: str, value: str) -> str:
    """Return the part of a field's string whose length counts, which leaves out the prefix of an effect's kind."""
    return value.removeprefix(_LASTING_MODIFIER_PREFIX) if name in _KIND_FIELDS else value


type _Overlong = tuple[tuple[str | int, ...], str, bool]
"""The path of an overlong id, its text, and whether it's a key, whose path is that of its mapping."""


@cache
def _plan(model: type[BaseModel]) -> tuple[tuple[str, bool], ...]:
    """Return the fields of an adventure's model that can hold an id, each with whether its strings are ids."""
    fields = model.model_fields.items()
    return tuple(
        (name, _is_id_field(name))
        for name, field in fields
        if _is_id_field(name) or name in _KEYED_FIELDS or _holds_model(field.annotation)
    )


def _holds_model(annotation: object) -> bool:
    if isinstance(annotation, TypeAliasType):
        return _holds_model(annotation.__value__)
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return True
    return any(_holds_model(argument) for argument in get_args(annotation))


def _overlong_ids(value: object, name: str = "", holds_ids: bool = False) -> Iterator[_Overlong]:
    """Yield each overlong id in a model or in the value of its field `name`, in the order of the document."""
    if isinstance(value, BaseModel):
        for field, ids in _plan(type(value)):
            for path, text, is_key in _overlong_ids(getattr(value, field), field, ids):
                yield (field, *path), text, is_key
    elif isinstance(value, str):
        if holds_ids and len(text := _measured(name, value)) > _MAX_LENGTH:
            yield (), text, False
    elif isinstance(value, Mapping):
        for position, (key, entry) in enumerate(value.items()):
            overlong = isinstance(key, str) and len(key) > _MAX_LENGTH
            if overlong and name in _KEYED_FIELDS:
                yield (), key, True
            for path, text, is_key in _overlong_ids(entry, name, holds_ids):
                yield (position if overlong else str(key), *path), text, is_key
    elif isinstance(value, tuple | list):
        for index, entry in enumerate(value):
            for path, text, is_key in _overlong_ids(entry, name, holds_ids):
                yield (index, *path), text, is_key


def _overlong_id_lines(model: BaseModel) -> list[str]:
    """Return an error line for each of the first overlong ids in an adventure, and one that counts the rest."""
    lines: list[str] = []
    rest = 0
    for path, text, is_key in _overlong_ids(model):
        if len(lines) == _REPORTED:
            rest += 1
            continue
        where = f"a key of {_location(path)}" if is_key else _location(path)
        lines.append(
            f"{where} is {len(text)} characters long, and an id has at most {_MAX_LENGTH}: "
            f"it starts with {text[:_QUOTED]!r}"
        )
    if rest:
        more = "1 more id is" if rest == 1 else f"{rest} more ids are"
        lines.append(f"{more} longer than {_MAX_LENGTH} characters")
    return lines


def _refuse_overlong_ids(adventure: BaseModel) -> None:
    """Raise `ContentValidationError` for an adventure with an overlong id.

    It comes before anything that copies ids into keys and labels, so the overlong ids are reported alone.
    """
    if lines := _overlong_id_lines(adventure):
        raise ContentValidationError("adventure validation failed:\n" + "\n".join(lines))

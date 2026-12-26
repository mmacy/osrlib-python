"""The limits on the strings and the models of an adventure, and the refusal of one that breaks them.

Validation, the views, and play put ids into keys, labels, and references, once for each thing that names them. Events
and views repeat names and the texts of traps, hazards, and narrative, once for each firing, and a save writes the whole
template of each monster and each stack of items. A document of a few megabytes with one very long string could
therefore use all the memory there is.
"""

from collections.abc import Iterable, Iterator, Mapping
from functools import cache
from typing import NamedTuple

from pydantic import BaseModel

from osrlib.core.items import _EquipmentTemplate, _item_plural
from osrlib.core.monsters import MonsterAbility, MonsterTemplate, _regular_plural
from osrlib.core.spells import SpellEffect, SpellTemplate
from osrlib.crawl._names import _local_template, _models, _names_in, _qualified_id
from osrlib.crawl._unknown_fields import _location
from osrlib.crawl.commands import ApplyHazard, SetFlag
from osrlib.crawl.dungeon import DescriptionVariant, KeyedEncounter, LastingModifier, TrapEffect, TrapSpec
from osrlib.crawl.gates import _LASTING_MODIFIER_PREFIX
from osrlib.crawl.narrative import NarrativeBlock
from osrlib.errors import ContentValidationError


class _Limit(NamedTuple):
    """The most characters that a kind of string or model can have, and the end of the error line for one with more."""

    most: int
    has: str


# `osrlib.crawl.adventure`, which imports this module, has each number as a public constant.
_ID = _Limit(200, "an id has at most 200")
_NAME = _Limit(200, "a name has at most 200")
_DICE = _Limit(200, "a dice expression has at most 200")
_TEXT = _Limit(20_000, "a text has at most 20000")

_SIZED: Mapping[type[BaseModel], _Limit] = {
    MonsterTemplate: _Limit(20_000, "a monster has at most 20000"),
    _EquipmentTemplate: _Limit(20_000, "an item has at most 20000"),
    SpellTemplate: _Limit(20_000, "a spell has at most 20000"),
    LastingModifier: _Limit(20_000, "a lasting modifier has at most 20000"),
}
"""The models that a save repeats whole or in large part, by the length of their JSON."""

_REPORTED = 20
"""The most problems that one validation lists."""

_QUOTED = 40
"""How many characters of a string an error line quotes."""

_ID_SUFFIXES = ("_id", "_ids", "_ref")

# `tests/test_limits.py` goes through every string field of an adventure and fails for one that is neither under a limit
# here nor in its own list of the texts that nothing repeats.
_ID_FIELDS = frozenset({"appears_as", "fired_by", "flags", "id", "key", "since_flag", "town"})
"""The fields of an adventure whose strings are ids, besides those that `_ID_SUFFIXES` and `_KIND_FIELDS` cover."""

_KIND_FIELDS = frozenset({"cures_effect_kinds", "kind"})
"""The fields with kinds of effects. A lasting modifier's kind is its id after `_LASTING_MODIFIER_PREFIX`."""

_KEYED_FIELDS = frozenset({"dungeons", "edges", "flags", "travel_turns"})
"""The mappings of an adventure whose keys are ids or go into error lines as ids do."""

_NAME_FIELDS = frozenset({"display_name", "display_name_plural", "label", "name", "phrase", "speaker"})
"""The fields of an adventure with what the players call something, which events and views repeat."""

_DICE_FIELDS = frozenset(
    "amount_dice applicants_dice coins_dice condition_duration_dice count_dice damage damage_dice dice duration_dice "
    "expression hd_budget_dice n_dice variant_dice volley_dice".split()
)
"""The fields with a dice expression. Its parser limits the numbers in it, and takes any amount of whitespace."""

_TEXT_FIELDS: Mapping[type[BaseModel], frozenset[str]] = {
    ApplyHazard: frozenset({"text"}),
    DescriptionVariant: frozenset({"text"}),
    KeyedEncounter: frozenset({"description"}),
    NarrativeBlock: frozenset(NarrativeBlock.model_fields) - _NAME_FIELDS,
    SetFlag: frozenset({"value"}),
    TrapEffect: frozenset({"manual"}),
    TrapSpec: frozenset({"found_text", "sprung_text"}),
}
"""The fields with a text that an event repeats each time something happens, or that a command in the log has."""


def _is_id_field(name: str) -> bool:
    return name in _ID_FIELDS or name in _KIND_FIELDS or name.endswith(_ID_SUFFIXES)


def _limit(model: type[BaseModel], name: str) -> _Limit | None:
    """Return the limit on the strings of a model's field, or `None` for a text that nothing repeats."""
    if _is_id_field(name):
        return _ID
    if name in _NAME_FIELDS:
        return _NAME
    if name in _DICE_FIELDS:
        return _DICE
    return _TEXT if name in _TEXT_FIELDS.get(model, ()) else None


def _measured(name: str, value: str) -> str:
    """Return the part of a field's string whose length counts, which leaves out the prefix of an effect's kind."""
    return value.removeprefix(_LASTING_MODIFIER_PREFIX) if name in _KIND_FIELDS else value


class _Excess(NamedTuple):
    """Something over its limit: its path, the text, the limit, and what stands at the path."""

    path: tuple[str | int, ...]
    text: str
    limit: _Limit
    form: str = "string"
    """`"string"`, `"json"` for a model by the length of its JSON, or `"key"`, whose path is that of its mapping."""

    def under(self, part: str | int) -> _Excess:
        return self._replace(path=(part, *self.path))


@cache
def _plan(model: type[BaseModel]) -> tuple[tuple[str, _Limit | None], ...]:
    """Return the fields of a model that can hold something with a limit, each with the limit on its own strings."""
    return tuple(
        (name, limit)
        for name, field in model.model_fields.items()
        if (limit := _limit(model, name)) or name in _KEYED_FIELDS or _models(field.annotation)
    )


def _refuse_overlong_names(block: BaseModel) -> None:
    """Check qualified references even when the block supplies no corresponding template."""
    for role, name in _names_in(block):
        if role == "effect":
            # A spell or disease can supply a free-form kind. Only a lasting modifier embeds an ID here.
            if not name.startswith(_LASTING_MODIFIER_PREFIX):
                continue
            name = name.removeprefix(_LASTING_MODIFIER_PREFIX)
        if len(name) > _ID.most and (parts := _qualified_id(name)) and len(parts[1]) > _ID.most:
            raise ContentValidationError(f"save has an overlong qualified reference, {_ID.has} characters")


def _authored_ids(value: object, name: str = "", limit: _Limit | None = None) -> Iterator[str]:
    """Visit the ids and references checked by the adventure limits, leaving display text alone."""
    if isinstance(value, BaseModel):
        if isinstance(value, SpellEffect | MonsterAbility):
            for role, kind in sorted(_names_in(value)):
                if role == "effect":
                    yield _measured("kind", kind)
        for field, own in _plan(type(value)):
            if own is None or own is _ID:
                yield from _authored_ids(getattr(value, field), field, own)
    elif isinstance(value, str) and limit is _ID:
        yield _measured(name, value)
    elif isinstance(value, Mapping):
        if name in _KEYED_FIELDS:
            yield from value.keys()
        for entry in value.values():
            yield from _authored_ids(entry, name, limit)
    elif isinstance(value, tuple | list):
        for entry in value:
            yield from _authored_ids(entry, name, limit)


def _reserved_id(adventure: BaseModel) -> str | None:
    """Return the first authored id that has the form reserved for a name from another adventure."""
    return next((text for text in _authored_ids(adventure) if _qualified_id(text)), None)


def _derived_plural(model: BaseModel, name: str) -> bool:
    """Whether a field is the plural that osrlib made from the display name, which can be a little longer than it."""
    if name != "display_name_plural":
        return False
    plural = _regular_plural if isinstance(model, MonsterTemplate) else _item_plural
    return getattr(model, name) == plural(getattr(model, "display_name", ""))


def _excesses(
    value: object, name: str = "", limit: _Limit | None = None, *, checked_setting: BaseModel | None = None
) -> Iterator[_Excess]:
    """Yield what is over a limit in a model or in the value of its field `name`, in the order of the document."""
    if isinstance(value, BaseModel):
        for kind, size in _SIZED.items():
            if isinstance(value, kind) and len(text := value.model_dump_json()) > size.most:
                yield _Excess((), text, size, "json")
        for field, own in _plan(type(value)):
            child = getattr(value, field)
            if checked_setting is not None and child is checked_setting:
                continue
            if not _derived_plural(value, field):
                for excess in _excesses(child, field, own):
                    yield excess.under(field)
    elif isinstance(value, str):
        if limit is not None and len(text := _measured(name, value)) > limit.most:
            yield _Excess((), text, limit)
    elif isinstance(value, Mapping):
        for position, (key, entry) in enumerate(value.items()):
            overlong = isinstance(key, str) and len(key) > _ID.most
            if overlong and name in _KEYED_FIELDS:
                yield _Excess((), key, _ID, "key")
            for excess in _excesses(entry, name, limit):
                yield excess.under(position if overlong else str(key))
    elif isinstance(value, tuple | list):
        for index, entry in enumerate(value):
            for excess in _excesses(entry, name, limit):
                yield excess.under(index)


def _lines(excesses: Iterable[_Excess]) -> list[str]:
    """Return an error line for each of the first excesses, and one that counts the rest."""
    lines: list[str] = []
    rest = 0
    for excess in excesses:
        if len(lines) == _REPORTED:
            rest += 1
            continue
        where = _location(excess.path)
        if excess.form == "key":
            where = f"a key of {where}"
        length = f"{len(excess.text)} characters long" + (" as JSON" if excess.form == "json" else "")
        lines.append(f"{where} is {length}, and {excess.limit.has}: it starts with {excess.text[:_QUOTED]!r}")
    if rest:
        lines.append("1 more is over its limit" if rest == 1 else f"{rest} more are over their limits")
    return lines


def _refuse_over_limits(
    content: BaseModel, document: str = "adventure", *, checked_setting: BaseModel | None = None
) -> None:
    """Raise `ContentValidationError` for an adventure, a setting, or a placement with anything over a limit.

    Check lengths before copying IDs into keys and labels. Report these errors separately and identify the type of
    document in the first line. A campaign checks its shared setting before attaching it to the adventures.
    """
    if lines := _lines(_excesses(content, checked_setting=checked_setting)):
        raise ContentValidationError(f"{document} validation failed:\n" + "\n".join(lines))


# ---------------------------------------------------------------------------- the templates that a game carries

_TEMPLATES = (MonsterTemplate, _EquipmentTemplate, SpellTemplate)
"""The templates carried by a monster, a stack of items, or a state block."""


@cache
def _template_fields(model: type[BaseModel]) -> tuple[str, ...]:
    """Return the fields of a model that a template can be under."""
    return tuple(name for name, field in model.model_fields.items() if _reaches_template(field.annotation, frozenset()))


def _reaches_template(annotation: object, seen: frozenset[type]) -> bool:
    return any(
        issubclass(model, _TEMPLATES)
        or (
            model not in seen
            and any(_reaches_template(field.annotation, seen | {model}) for field in model.model_fields.values())
        )
        for model in _models(annotation)
    )


def _template_excesses(value: object, seen: dict[str, BaseModel]) -> Iterator[_Excess]:
    """Yield what is over a limit in the templates under a value. `seen` has the last template with each id.

    Each monster of a loaded save has a template of its own, equal to that of the others of its kind, so an equal one
    is measured once.
    """
    if isinstance(value, _TEMPLATES):
        template_id = getattr(value, "id", "")
        if seen.get(template_id) != value:
            measured = value
            if isinstance(value, _EquipmentTemplate | SpellTemplate) and _qualified_id(template_id):
                measured = _local_template(value)
            found = list(_excesses(measured))
            if not found:
                seen[template_id] = value
            yield from found
    elif isinstance(value, BaseModel):
        for field in _template_fields(type(value)):
            for excess in _template_excesses(getattr(value, field), seen):
                yield excess.under(field)
    elif isinstance(value, tuple | list):
        for index, entry in enumerate(value):
            for excess in _template_excesses(entry, seen):
                yield excess.under(index)


def _template_lines(**values: object) -> list[str]:
    """Return the error lines for the templates that the monsters, characters, or packs of a game carry, by field."""
    seen: dict[str, BaseModel] = {}
    return _lines(excess.under(name) for name, value in values.items() for excess in _template_excesses(value, seen))

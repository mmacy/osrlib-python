"""Find the keys of a raw document that the models it validates as don't define, by walking the models' core schema.

Pydantic builds a core schema for each model from the model's field definitions: the fields and their aliases, the
discriminated unions, the optional and nested containers, and the mappings whose keys are data. The walk reads that
schema alongside the raw document, so a field added to any model later is covered without a change here.
"""

import json
import re
from collections.abc import Callable, Iterator, Mapping
from enum import Enum
from typing import Any, TypeGuard

from pydantic import BaseModel

type Segment = str | int
"""One step of a path into a document: a key of an object, or an index into an array."""

type Found = tuple[tuple[Segment, ...], str]
"""The path of an unknown field, with the name of the model that doesn't define it."""

type _Entry = tuple[Mapping[str, Any] | str, object, tuple[Segment, ...]]
"""A step of the walk: a schema with the raw value it validates and the value's path, or, for an unknown key, the name
of the model that doesn't define it with the key's value and path."""

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

_WRAPPERS = ("function-before", "function-after", "function-wrap", "nullable", "default", "json-or-python")


def _is_array(value: object) -> TypeGuard[list[Any] | tuple[Any, ...]]:
    return isinstance(value, list | tuple)


def _location(path: tuple[Segment, ...]) -> str:
    """Return a path as one string, such as `dungeons[0].levels[1].areas[2].trap.target`.

    An index is in brackets. A key made of ASCII letters, digits, and underscores, not starting with a digit, follows a
    dot. Any other key is in brackets, encoded as a JSON string, such as `edges["1,0:west"]`, so it holds no raw
    newline or control character. So an index and a key never read the same.
    """
    parts: list[str] = []
    for segment in path:
        if isinstance(segment, int):
            parts.append(f"[{segment}]")
        elif _IDENTIFIER.fullmatch(segment):
            parts.append(f".{segment}" if parts else segment)
        else:
            parts.append(f"[{json.dumps(segment, ensure_ascii=False)}]")
    return "".join(parts)


def _known_keys(schema: Mapping[str, Any]) -> set[str]:
    """Return the input keys a model's `model` schema accepts, by field name or by alias."""
    config = schema.get("config", {})
    by_name = config.get("validate_by_name", False) or config.get("populate_by_name", False)
    by_alias = config.get("validate_by_alias", True)
    known: set[str] = set()
    fields_schema = _fields_schema(schema) or {}
    fields = fields_schema.get("fields", {})
    for name, field in fields.items():
        alias = field.get("validation_alias")
        if alias is None or by_name:
            known.add(name)
        if alias is None or not by_alias:
            continue
        if isinstance(alias, str):
            known.add(alias)
            continue
        paths = alias if alias and isinstance(alias[0], list) else [alias]
        known.update(path[0] for path in paths if path and isinstance(path[0], str))
    # A dump contains each computed field. Validation ignores it, and it's no misspelling.
    for computed in fields_schema.get("computed_fields") or ():
        known.add(computed.get("alias") or computed["property_name"])
    return known


def _fields_schema(schema: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Return the `model-fields` schema inside a `model` schema, through any validator functions around it.

    Returns `None` when the walk doesn't recognize what lies between the two, which a later pydantic could add.
    """
    inner = schema.get("schema", {})
    while inner.get("type") in _WRAPPERS and "schema" in inner:
        inner = inner["schema"]
    return inner if inner.get("type") == "model-fields" else None


def _field_for_key(schema: Mapping[str, Any], key: str) -> Mapping[str, Any] | None:
    """Return the schema of the field that an input key of a model fills, by name or by alias."""
    for name, field in (_fields_schema(schema) or {}).get("fields", {}).items():
        alias = field.get("validation_alias")
        if name == key or alias == key:
            return field["schema"]
        if isinstance(alias, list) and alias:
            paths = alias if isinstance(alias[0], list) else [alias]
            if any(path and path[0] == key for path in paths):
                return field["schema"]
    return None


def _tag(value: Mapping[Any, Any], discriminator: Any) -> object:
    """Return the tag of a raw value of a discriminated union, or `None` when it has none."""
    if isinstance(discriminator, str):
        return value.get(discriminator)
    if callable(discriminator):
        try:
            return discriminator(value)
        except Exception:  # noqa: BLE001 - a discriminator function can raise anything for a malformed value.
            return None
    for path in discriminator:
        current: Any = value
        for step in path:
            if isinstance(current, Mapping) and step in current:
                current = current[step]
            elif _is_array(current) and isinstance(step, int) and -len(current) <= step < len(current):
                current = current[step]
            else:
                break
        else:
            return current
    return None


def _tagged_choice(schema: Mapping[str, Any], value: Mapping[Any, Any]) -> Mapping[str, Any] | None:
    tag = _tag(value, schema["discriminator"])
    if tag is None:
        return None
    choices: Mapping[Any, Any] = schema["choices"]
    key: Any
    choice: Any
    for key, choice in choices.items():
        candidates = (key, key.value) if isinstance(key, Enum) else (key,)
        try:
            matched = any(tag == candidate and type(tag) is not bool for candidate in candidates)
        except Exception:  # noqa: BLE001 - comparing a malformed tag can raise anything.
            matched = False
        if matched:
            return choice if isinstance(choice, Mapping) else None
    return None


def _model_class(schema: Mapping[str, Any], resolve: Callable[[Mapping[str, Any]], Mapping[str, Any]]) -> type | None:
    """Return the model class a union choice validates to, or `None` when the choice isn't a model."""
    schema = resolve(schema)
    while schema.get("type") in _WRAPPERS and "schema" in schema:
        schema = resolve(schema["schema"])
    return schema["cls"] if schema.get("type") == "model" else None


def _union_choice(
    schema: Mapping[str, Any], value: object, resolve: Callable[[Mapping[str, Any]], Mapping[str, Any]]
) -> Mapping[str, Any] | None:
    """Return the choice of a plain union that a raw object fits: the one model choice, or the first that validates."""
    choices = [choice[0] if isinstance(choice, tuple) else choice for choice in schema["choices"]]
    models = [(choice, _model_class(choice, resolve)) for choice in choices]
    models = [(choice, cls) for choice, cls in models if cls is not None]
    if len(models) == 1:
        return models[0][0]
    for choice, cls in models:
        try:
            cls.model_validate(value)
        except Exception:  # noqa: BLE001 - a model's own validators can raise anything for a malformed value.
            continue
        return choice
    return None


def _unknown_fields(model: type[BaseModel], document: object) -> list[Found]:
    """Return every key of `document` that `model`, or a model nested in it, doesn't define, in document order.

    The walk follows the parts of the document whose structure fits the schema, and skips a part that doesn't fit,
    such as a string where a model is expected, or a union member whose tag is missing or matches no member. It never
    raises for a JSON value. It walks with a list instead of recursion, so a deeply nested document can't exceed the
    recursion limit.
    """
    root: Any = model.__pydantic_core_schema__
    definitions: dict[str, Mapping[str, Any]] = {}
    if root.get("type") == "definitions":
        definitions = {definition["ref"]: definition for definition in root["definitions"]}
        root = root["schema"]

    def resolve(schema: Mapping[str, Any]) -> Mapping[str, Any]:
        while schema.get("type") in ("definition-ref", "definitions"):
            schema = definitions[schema["schema_ref"]] if schema["type"] == "definition-ref" else schema["schema"]
        return schema

    found: list[Found] = []
    # The stack holds its entries in reverse document order, so the walk reports in document order.
    stack: list[_Entry] = [(root, document, ())]
    while stack:
        entry, value, path = stack.pop()
        if isinstance(entry, str):
            found.append((path, entry))
            continue
        schema = resolve(entry)
        kind = schema.get("type")
        children: Iterator[_Entry] | None = None
        if kind in _WRAPPERS and "schema" in schema:
            children = iter([(schema["schema"], value, path)])
        elif kind == "json-or-python":
            children = iter([(schema["python_schema"], value, path)])
        elif kind == "lax-or-strict":
            children = iter([(schema["lax_schema"], value, path)])
        elif kind == "chain" and schema.get("steps"):
            children = iter([(schema["steps"][0], value, path)])
        elif kind == "model" and schema.get("root_model"):
            children = iter([(schema["schema"], value, path)])
        elif kind == "model" and isinstance(value, Mapping):
            children = iter(_model_children(schema, value, path))
        elif kind == "tagged-union" and isinstance(value, Mapping):
            choice = _tagged_choice(schema, value)
            children = iter([(choice, value, path)] if choice is not None else [])
        elif kind == "union" and isinstance(value, Mapping):
            choice = _union_choice(schema, value, resolve)
            children = iter([(choice, value, path)] if choice is not None else [])
        elif kind in ("list", "set", "frozenset") and _is_array(value) and "items_schema" in schema:
            children = ((schema["items_schema"], item, (*path, index)) for index, item in enumerate(value))
        elif kind == "tuple" and _is_array(value):
            children = iter(_tuple_children(schema, value, path))
        elif kind == "dict" and isinstance(value, Mapping) and "values_schema" in schema:
            children = ((schema["values_schema"], item, (*path, str(key))) for key, item in value.items())
        if children is not None:
            stack.extend(reversed(list(children)))
    return found


def _model_children(schema: Mapping[str, Any], value: Mapping[Any, Any], path: tuple[Segment, ...]) -> list[_Entry]:
    """Return an entry for each key of a raw object that a model validates, in document order.

    A known key's entry is the field's schema, to walk. An unknown key's entry is the model's name, to report. A
    model whose fields the walk can't find gets no entries, because the walk can't tell which of its keys are known.
    """
    fields_schema = _fields_schema(schema)
    if fields_schema is None:
        return []
    cls = schema["cls"]
    extra = schema.get("config", {}).get("extra_fields_behavior") or fields_schema.get("extra_behavior")
    known = _known_keys(schema)
    children: list[_Entry] = []
    for key, item in value.items():
        segment = key if isinstance(key, str) else str(key)
        if isinstance(key, str) and key in known:
            field = _field_for_key(schema, key)
            if field is not None:
                children.append((field, item, (*path, segment)))
        elif extra != "allow":
            children.append((cls.__name__, item, (*path, segment)))
    return children


def _tuple_children(
    schema: Mapping[str, Any], value: list[Any] | tuple[Any, ...], path: tuple[Segment, ...]
) -> list[_Entry]:
    """Return the items of a raw array that a tuple schema validates, each with the schema for its position."""
    items: list[Mapping[str, Any]] = schema.get("items_schema", [])
    variadic = schema.get("variadic_item_index")
    children: list[_Entry] = []
    for index, item in enumerate(value):
        if variadic is not None and index >= variadic:
            # The items after the variadic one match the schemas after it, counted from the end.
            after = len(items) - variadic - 1
            from_end = len(value) - index
            position = len(items) - from_end if from_end <= after else variadic
        else:
            position = index
        if 0 <= position < len(items):
            children.append((items[position], item, (*path, index)))
    return children

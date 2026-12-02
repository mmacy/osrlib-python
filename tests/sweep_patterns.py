"""The pattern of a path in a document, which the crash sweeps use to skip a corruption that repeats another.

A sweep that corrupts each field of a save or an adventure reaches the same field many times: the same field of
another party member, another inventory item, or another list entry. Two paths have the same pattern when they lead
to the same field of the same kind of thing, and a sweep corrupts each field once for each pattern.
"""

from collections.abc import Callable, Collection
from typing import Any

Kind = Callable[[object], object]


def kind_by(*fields: str) -> Kind:
    """A function that returns the kind of a mapping: the first of `fields` that contains a string or a whole number.

    A field may name a field of a nested mapping, such as `"template.id"`. The function returns None for a value that
    isn't a mapping, or for a mapping that contains none of the fields.
    """

    def kind(node: object) -> object:
        for field in fields:
            value = node
            for step in field.split("."):
                value = value.get(step) if isinstance(value, dict) else None
            if isinstance(value, (str, int)) and not isinstance(value, bool):
                return field, value
        return None

    return kind


def pattern(root: object, path: tuple, kind: Kind, *, keyed: Collection[str] = ()) -> tuple:
    """`path` with each list index, and each key of a map named in `keyed`, replaced by the kind of what it leads to.

    Two paths with the same pattern lead to the same field of the same kind of thing. An index into a list of numbers
    stays as it is, because such a list is a tuple whose entries are different fields, such as a cell's x and y.
    """
    node: Any = root
    steps: list[object] = []
    parent: object = None
    for step in path:
        entries = node
        node = node[step]
        if isinstance(step, int) and _all_numbers(entries):
            steps.append(step)
        elif isinstance(step, int) or parent in keyed:
            steps.append(("*", kind(node)))
        else:
            steps.append(step)
        parent = step
    return tuple(steps)


def _all_numbers(entries: list) -> bool:
    return all(isinstance(entry, (int, float)) and not isinstance(entry, bool) for entry in entries)

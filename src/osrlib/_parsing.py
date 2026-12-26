"""The refusal of a raw document that doesn't parse, at a cost in proportion to the document.

Pydantic gives every problem its own copy of the path to it, so a mapping's key is copied once for each problem under
it. A document of 0.2 MB with one key of 200,000 characters and 1,000 bad entries under it costs 200 MB as soon as
pydantic raises, and more when the error is turned into text. `_costly_keys_problem` refuses such a document before it
is parsed, and `_parse_problems` puts any error into a message of limited length.
"""

from collections.abc import Mapping

from pydantic import ValidationError

_FREE_KEY_LENGTH = 200
"""How many characters of a key cost nothing here. The names of fields and almost every other key are shorter."""

_ALWAYS_COPIED = 1_000_000
"""How many characters of its long keys an error may repeat, for a document of any size. For a larger document, it's as
many as the document holds."""

_MOST_IDS = 10**12
"""The highest id counter a save can have, far past what any game reaches. Each new id has the counter's digits in it,
so a counter of any size would let a save make ids too long to use, or a number too long for Python to write as text."""

_REPORTED = 20
"""The most problems that one message lists."""

_REPORTED_KEYS = 3
"""The most long keys that one message lists."""

_PATH_PARTS = 12
"""The most parts of a path that a message quotes."""

_PART_LENGTH = 40
"""How many characters of each part of a path a message quotes."""

_REASON_LENGTH = 300
"""How many characters of a problem's description a message quotes."""


def _costly_keys_problem(document: object) -> str | None:
    """Return what's wrong with a raw document whose long keys a parse error could copy too many times, or `None`.

    It adds up, for each value in the document, the characters over `_FREE_KEY_LENGTH` in each key on the way to it,
    and leaves out one copy of each key, which the document itself has. That is what an error with a problem at every
    value would repeat. A few kinds of value can have several problems, up to five. A long key with one value under
    it, such as a flag's, counts for nothing, so any number of them can load.
    """
    copied = size = 0
    # A document parsed from JSON has no cycle. One built in Python can, and the parse refuses it.
    seen: set[int] = set()
    stack: list[tuple[object, int]] = [(document, 0)]
    while stack:
        value, above = stack.pop()
        copied += above
        size += 1
        if isinstance(value, str):
            size += len(value)
        elif isinstance(value, Mapping):
            if id(value) not in seen:
                seen.add(id(value))
                for key, entry in value.items():
                    length = len(key) if isinstance(key, str) else 0
                    size += length
                    over = max(0, length - _FREE_KEY_LENGTH)
                    copied -= over
                    stack.append((entry, above + over))
        elif isinstance(value, list | tuple) and id(value) not in seen:
            seen.add(id(value))
            stack.extend([(entry, above) for entry in value])
    if copied <= max(_ALWAYS_COPIED, size):
        return None
    return "\n".join(
        [
            f"its keys of more than {_FREE_KEY_LENGTH} characters have too many values under them: "
            f"{copied} characters of keys to repeat, in a document of {size}",
            *_costliest_keys(document),
        ]
    )


def _costliest_keys(document: object) -> list[str]:
    """Return a line for each of the long keys that a parse error could copy the most, the costliest first."""
    parents: list[int] = [-1]
    parts: list[object] = [""]
    seen: set[int] = set()
    stack: list[tuple[object, int]] = [(document, 0)]
    while stack:
        value, node = stack.pop()
        if not isinstance(value, Mapping | list | tuple) or id(value) in seen:
            continue
        seen.add(id(value))
        for part, entry in value.items() if isinstance(value, Mapping) else enumerate(value):
            parents.append(node)
            parts.append(part)
            stack.append((entry, len(parents) - 1))
    # Every node comes after its parent, so one pass from the end counts the values at and under each.
    values = [1] * len(parents)
    for node in range(len(parents) - 1, 0, -1):
        values[parents[node]] += values[node]
    long = [node for node, part in enumerate(parts) if isinstance(part, str) and len(part) > _FREE_KEY_LENGTH]
    long.sort(key=lambda node: (len(str(parts[node])) - _FREE_KEY_LENGTH) * values[node], reverse=True)
    lines = []
    for node in long[:_REPORTED_KEYS]:
        path = []
        step = node
        while step > 0:
            path.append(parts[step])
            step = parents[step]
        lines.append(
            f"{_path(path[::-1])}: a key of {len(str(parts[node]))} characters with {_number(values[node], 'value')}"
        )
    if len(long) > _REPORTED_KEYS:
        lines.append(f"and {_number(len(long) - _REPORTED_KEYS, 'more long key')}")
    return lines


def _number(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _cut(text: str, length: int) -> str:
    return text if len(text) <= length else text[:length] + "…"


def _quoted(name: str) -> str:
    """Return an id as a message quotes it, cut when it's long, for a message about each of the things under it."""
    return repr(_cut(name, _FREE_KEY_LENGTH))


def _path(parts: list[object]) -> str:
    """Return a path as text of limited length, with the last parts of one that has too many."""
    shown = [_cut(str(part), _PART_LENGTH) for part in parts[-_PATH_PARTS:]]
    return ".".join(["…", *shown] if len(parts) > _PATH_PARTS else shown)


def _parse_problems(error: Exception) -> str:
    """Return an error as text of limited length: for pydantic's, the number of problems and the first of them."""
    if not isinstance(error, ValidationError):
        return _cut(str(error), _REPORTED * _REASON_LENGTH)
    count = error.error_count()
    lines = [f"{_number(count, 'validation error')} for {_cut(error.title, _PART_LENGTH)}"]
    for problem in error.errors(include_url=False, include_context=False, include_input=False)[:_REPORTED]:
        path = _path(list(problem["loc"]))
        reason = _cut(problem["msg"], _REASON_LENGTH)
        lines.append(f"{path}: {reason}" if path else reason)
    if count > _REPORTED:
        lines.append(f"and {count - _REPORTED} more")
    return "\n".join(lines)

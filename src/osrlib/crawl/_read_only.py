"""Read-only collections for hiring information and empty trip fields."""

from typing import Any, NoReturn

__all__ = []


def _refuse(self: object, *args: object, **kwargs: object) -> NoReturn:
    raise TypeError("a session only shows this, so it can't be changed here: execute a command that changes the state")


class _ReadOnlyList(list[Any]):
    """Reject list edits with `TypeError`. Copying produces a regular list."""

    def __reduce__(self) -> tuple[type[list], tuple[list[Any]]]:
        return (list, (list(self),))

    __setitem__ = __delitem__ = __iadd__ = __imul__ = _refuse
    append = extend = insert = remove = pop = clear = sort = reverse = _refuse


class _ReadOnlyDict(dict[Any, Any]):
    """Reject dictionary edits with `TypeError`. Copying produces a regular dictionary."""

    def __reduce__(self) -> tuple[type[dict], tuple[dict[Any, Any]]]:
        return (dict, (dict(self),))

    __setitem__ = __delitem__ = __ior__ = _refuse
    pop = popitem = clear = update = setdefault = _refuse

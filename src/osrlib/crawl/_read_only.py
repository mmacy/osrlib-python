"""A list and a dict that can't be changed, for what a session shows and keeps somewhere else."""

from typing import Any, NoReturn

__all__ = []


def _refuse(self: object, *args: object, **kwargs: object) -> NoReturn:
    raise TypeError("a session only shows this, so it can't be changed here: execute a command that changes the state")


class _ReadOnlyList(list[Any]):
    """A list that raises `TypeError` for every change, so none is lost. A copy of it is a plain list."""

    def __reduce__(self) -> tuple[type[list], tuple[list[Any]]]:
        return (list, (list(self),))

    __setitem__ = __delitem__ = __iadd__ = __imul__ = _refuse
    append = extend = insert = remove = pop = clear = sort = reverse = _refuse


class _ReadOnlyDict(dict[Any, Any]):
    """A dict that raises `TypeError` for every change, so none is lost. A copy of it is a plain dict."""

    def __reduce__(self) -> tuple[type[dict], tuple[dict[Any, Any]]]:
        return (dict, (dict(self),))

    __setitem__ = __delitem__ = __ior__ = _refuse
    pop = popitem = clear = update = setdefault = _refuse

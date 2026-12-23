"""The list a session keeps ids and references in when play asks again and again whether it has one."""

from collections.abc import Iterable
from typing import Any, SupportsIndex

__all__ = []


class _RefList(list[str]):
    """A list of strings whose `in` takes the same time however long the list is.

    A save can have an entry for each area, feature, and trigger of its adventure, and a view asks about each of them,
    so a search of a plain list for each one takes time that grows with the square of the save. The list keeps a set
    of its entries, which it collects the first time something asks for one, keeps up with `append`, and collects
    again after any other change. In every other way it's a plain list.
    """

    _entries: set[str] | None = None

    def __contains__(self, ref: object) -> bool:
        entries = self._entries
        if entries is None:
            entries = self._entries = set(self)
        return ref in entries

    def __getstate__(self) -> None:
        # Without this, `copy.copy` would give the copy the same set, and a change to one would show in the other.
        return None

    def append(self, ref: str, /) -> None:
        super().append(ref)
        if self._entries is not None:
            self._entries.add(ref)

    def extend(self, refs: Iterable[str], /) -> None:
        self._entries = None
        super().extend(refs)

    def insert(self, index: SupportsIndex, ref: str, /) -> None:
        self._entries = None
        super().insert(index, ref)

    def remove(self, ref: str, /) -> None:
        self._entries = None
        super().remove(ref)

    def pop(self, index: SupportsIndex = -1, /) -> str:
        self._entries = None
        return super().pop(index)

    def clear(self) -> None:
        self._entries = None
        super().clear()

    def __setitem__(self, index: Any, value: Any, /) -> None:
        self._entries = None
        super().__setitem__(index, value)

    def __delitem__(self, index: SupportsIndex | slice, /) -> None:
        self._entries = None
        super().__delitem__(index)

    def __iadd__(self, refs: Iterable[str], /) -> _RefList:  # pyright: ignore[reportIncompatibleMethodOverride]
        self._entries = None
        super().__iadd__(refs)
        return self

    def __imul__(self, times: SupportsIndex, /) -> _RefList:
        self._entries = None
        super().__imul__(times)
        return self

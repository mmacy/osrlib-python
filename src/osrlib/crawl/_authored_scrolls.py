"""The spells an adventure or a referee states for a spell scroll, checked and turned into the scroll's state.

The SRD lets the referee choose a scroll's spells or roll them. A placed
[`MagicItemSpec`][osrlib.crawl.dungeon.MagicItemSpec] and a [`GrantItem`][osrlib.crawl.commands.GrantItem] can state
them, and both go through `_authored_scroll_state` here, so a document's load check and a command's refusal give the
same answer for the same spells.
"""

from collections.abc import Sequence
from typing import Any, Protocol

from osrlib.core.spells import SpellTemplate

__all__ = []

_SCROLL_SPELL_LISTS = ("magic_user", "cleric")
"""The spell lists a scroll's stated spells can come from. Reading a scroll checks only whether it's a cleric scroll,
and a scroll of a spell on another list can't be read by any class (#450), so a stated spell on another list is
refused."""


class _Lookup[Entry](Protocol):
    """A catalog, or anything else that finds its entries by id and raises `ValueError` for an id it lacks."""

    def get(self, entry_id: str, /) -> Entry: ...


def _authored_scroll_state(
    template: Any, spell_ids: Sequence[str], spells: _Lookup[SpellTemplate]
) -> tuple[dict[str, Any] | None, str | None]:
    """Check the spells stated for a scroll and return the instance state they give it.

    Args:
        template: The magic item's template, from the magic-item catalog.
        spell_ids: The stated spell ids, in the order the scroll lists them. Empty means the scroll rolls its spells.
        spells: A lookup of the session's effective spell catalog, the built-in and bundled spells.

    Returns:
        `(state, None)` with the `spell_list` and `spells` entries the scroll's state takes, `(None, None)` when no
            spells are stated, or `(None, reason)` when the stated spells can't go on this scroll. `reason` is one of
            `not_a_scroll`, `spell_count`, `unknown_spell`, `spell_list`, and `mixed_lists`, checked in that order.
    """
    if not spell_ids:
        return None, None
    if "spell_count" not in template.params:
        return None, "not_a_scroll"
    if len(spell_ids) != int(template.params["spell_count"]):
        return None, "spell_count"
    lists: list[str] = []
    for spell_id in spell_ids:
        try:
            lists.append(spells.get(spell_id).spell_list)
        except ValueError:
            return None, "unknown_spell"
    if any(spell_list not in _SCROLL_SPELL_LISTS for spell_list in lists):
        return None, "spell_list"
    if len(set(lists)) != 1:
        return None, "mixed_lists"
    return {"spell_list": lists[0], "spells": tuple(spell_ids)}, None


_SCROLL_PROBLEMS = {
    "not_a_scroll": "states spells for {item!r}, which is not a spell scroll",
    "spell_count": "states {count} spell(s) for {item!r}, which holds {holds}",
    "unknown_spell": "states spells {spells} for {item!r}, and one of them is not in the spell catalog",
    "spell_list": (
        "states spells {spells} for {item!r}, and one of them is on neither the magic-user nor the cleric list"
    ),
    "mixed_lists": "states spells {spells} for {item!r} from more than one spell list",
}
"""The validation line for each reason, after the site that names the scroll."""


def _scroll_problem_line(template: Any, spell_ids: Sequence[str], reason: str) -> str:
    """The validation line for `reason`, as `validate_adventure` words it."""
    holds = template.params.get("spell_count")
    return _SCROLL_PROBLEMS[reason].format(item=template.id, count=len(spell_ids), holds=holds, spells=tuple(spell_ids))

"""What the players are told about an encounter group: what to call it and how many of it are alive.

The player view's [`EncounterGroupView`][osrlib.crawl.views.EncounterGroupView] and the player events that state a
group's label or living count read these functions, so such an event never says more about a group than the view does
at the same moment.
"""

from typing import Any

from osrlib.core.effects import Condition, has_condition


def _living_count(session, group) -> int:
    """How many of the group's members are alive, as `EncounterGroupView.count` gives it. The call draws nothing."""
    return sum(not has_condition(session.combatant(monster_id), Condition.DEAD) for monster_id in group.monster_ids)


def _group_fields(session, group, prefix: str = "") -> dict[str, Any]:
    """The group's label, plural label, and living count, keyed by `label`, `label_plural`, and `count`.

    `prefix` goes before each key, as in `group_label`, for an event whose subject is something other than the group,
    such as the member who moved toward it. The call draws nothing.
    """
    return {
        f"{prefix}label": group.label,
        f"{prefix}label_plural": group.label_plural,
        f"{prefix}count": _living_count(session, group),
    }

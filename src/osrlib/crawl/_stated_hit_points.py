"""Whose hit points the player's view states, and the hit points events the players see for that reason (#787).

The kernel marks every `HitPointsReportedEvent` for the referee, because it can't tell a party member from a monster.
The player's view states each party member's current and maximum hit points, so the same numbers in an event about a
member are no secret. `GameSession.execute` shows the players each such event, and this module is the one home of the
rule that picks them: `build_player_view` builds its member sheets from `_creatures_with_stated_hit_points`, and the
session asks `_states_hit_points`, which reads the same list, so the events and the view can't disagree.
"""

from collections.abc import Iterable

from osrlib.core.character import Character
from osrlib.core.events import Event, HitPointsReportedEvent, Visibility

__all__ = []


def _creatures_with_stated_hit_points(session) -> list[Character]:
    """The creatures whose hit points the player's view states: the party's members, in marching order.

    Every member counts, whatever its state: a dead member, one turned to stone, and one who is asleep, paralysed, or
    invisible are all in `PlayerView.party` with their `current_hp` and `max_hp`, and the view never hides a member's
    hit points. No other creature counts. The view gives no hit points for a monster, whatever its conditions, a
    charmed one included, or for an NPC adventurer of a party the session fielded.

    A session holds no other kind of creature. osrlib has no rules for retainers, mounts, or allies, so a hireling
    that a game adds with `AddMember` is a member and counts, and an animal or an ally that a game spawns as a monster
    is a monster and doesn't. A character taken out of the party with `RemoveMember` stops counting when the command
    applies.
    """
    return session.party.members


def _states_hit_points(session, creature_id: str) -> bool:
    """Whether the player's view of the session as it is now states the hit points of the creature with this id."""
    return any(member.id == creature_id for member in _creatures_with_stated_hit_points(session))


def _show_stated_hit_points(session, events: Iterable[Event]) -> list[Event]:
    """Give player visibility to each hit points event about a creature whose hit points the player's view states.

    `GameSession.execute` calls it on every accepted command's events before they go to the event log, so every path
    that changes a member's hit points comes through it: a blow, a trap, a spell, a potion, a night's rest, energy
    drain, and a death. The test is the view's after the command. Every other `HitPointsReportedEvent` keeps the
    referee visibility the kernel gave it. The call takes no draw and changes only the visibility of the events it
    shows.
    """
    shown: list[Event] = []
    for event in events:
        if (
            isinstance(event, HitPointsReportedEvent)
            and event.visibility is Visibility.REFEREE
            and _states_hit_points(session, event.target_id)
        ):
            event = event.model_copy(update={"visibility": Visibility.PLAYER})
        shown.append(event)
    return shown

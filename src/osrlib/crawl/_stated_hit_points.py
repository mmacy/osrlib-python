"""Whose sheet the players see, and the events the players see for that reason (#787, #799).

The kernel marks every `HitPointsReportedEvent` for the referee, because it can't tell a party member from a monster.
The player's view states each party member's current and maximum hit points, so the same numbers in an event about a
member are no secret. `GameSession.execute` shows the players each such event, and this module is the one home of the
rule that picks them: `build_player_view` builds its member sheets from `_creatures_with_stated_hit_points`, and the
session asks `_states_hit_points`, which reads the same list, so the events and the view can't disagree.

A companion the referee controls is the one member whose sheet the players don't see. The same list leaves them out,
so the view states no hit points for them and no event shows the players any, and
`osrlib.crawl._companions._withhold_hidden_sheets` gives the referee alone the other events that state what is on such
a companion's sheet.
"""

from collections.abc import Iterable

from osrlib.core.character import Character
from osrlib.core.events import Event, HitPointsReportedEvent, Visibility

__all__ = []


def _referee_companion_ids(session) -> frozenset[str]:
    """The ids of the companions the referee controls: the members whose sheets the players don't see.

    A companion's record has no controller while the referee gives their orders. A retainer the referee runs for a
    while is still the employer's retainer, whose sheet the players have seen all along, so only a companion counts.
    The answer is the party's as it is now, so a change of control moves a companion in or out at once. At a table
    with no referee, nobody's sheet is kept from the players, so there are none.
    """
    if session.ruleset.referee == "absent":
        return frozenset()
    return frozenset(record.member_id for record in session.party.companions if record.controller_id is None)


def _creatures_with_stated_hit_points(session) -> list[Character]:
    """The creatures whose hit points the player's view states: the members whose sheets the players see.

    Those are the party's members, in marching order, except each companion the referee controls. Every other
    member counts, whatever its state: a dead member, one turned to stone, and one who is asleep, paralysed, or
    invisible are all in `PlayerView.party` with their `current_hp` and `max_hp`, and the view never hides their hit
    points. No other creature counts. The view gives no hit points for a monster, whatever its conditions, a
    charmed one included, for an NPC adventurer of a party the session fielded, or for a companion the referee
    controls, whom `PlayerView.companions` lists without them.

    A session holds no other kind of creature. A retainer is a party member whose sheet the players see, whoever
    gives their orders, and so is a companion a player controls. An animal or an ally that a game spawns as a
    monster is a monster and doesn't count. A character taken out of the party stops counting when the command
    applies, and a companion starts or stops counting when the command that changes their controller applies.
    """
    hidden = _referee_companion_ids(session)
    if not hidden:
        return session.party.members
    return [member for member in session.party.members if member.id not in hidden]


def _reduced_companions(session) -> list[Character]:
    """The companions the referee controls, in marching order: the members `PlayerView.companions` lists."""
    hidden = _referee_companion_ids(session)
    if not hidden:
        return []
    return [member for member in session.party.members if member.id in hidden]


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

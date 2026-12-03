"""The ids the players know effects by, so a player event's effect id counts only effects the players were shown (#612).

An effect's `effect_id` comes from the session's one counter, which every effect advances, including the effects the
players never see. The session gives an effect a second id, its player id, the first time a player-visibility event
names it, and records the pair in `GameSession.player_effect_ids`. `player_copy` sends the players the player id.
"""

from collections.abc import Iterable

from osrlib.core.events import ConditionGainedEvent, ConditionRemovedEvent, Event, MagicDispelledEvent, Visibility

__all__ = []

_PREFIX = "player-effect"
"""The allocator prefix of a player id, so the ids read `player-effect-0001`, `player-effect-0002`, and so on."""


def _player_id(session, effect_id: str) -> str:
    """Return the effect's player id, giving it the next one when the players haven't been shown it yet."""
    known = session.player_effect_ids
    player_id = known.get(effect_id)
    if player_id is None:
        player_id = session.allocator.allocate(_PREFIX)
        session.player_effect_ids = {**known, effect_id: player_id}
    return player_id


def _stamp_player_effect_ids(session, events: Iterable[Event]) -> list[Event]:
    """Set the player ids on each player-visibility event that names an effect, in event order, and return the events.

    `GameSession.execute` calls it after it has settled each event's visibility, and again on the events a listener
    returns, so an effect named only in referee events never takes a player id. It draws nothing and changes only
    the player id fields and the ledger's map.
    """
    stamped: list[Event] = []
    for event in events:
        if event.visibility is Visibility.PLAYER:
            if (
                isinstance(event, (ConditionGainedEvent, ConditionRemovedEvent))
                and event.effect_id is not None
                and event.player_effect_id is None
            ):
                event = event.model_copy(update={"player_effect_id": _player_id(session, event.effect_id)})
            elif isinstance(event, MagicDispelledEvent) and not (
                event.released_player_effect_ids or event.surviving_player_effect_ids
            ):
                event = event.model_copy(
                    update={
                        "released_player_effect_ids": tuple(_player_id(session, i) for i in event.released_effect_ids),
                        "surviving_player_effect_ids": tuple(
                            _player_id(session, i) for i in event.surviving_effect_ids
                        ),
                    }
                )
        stamped.append(event)
    return stamped


def _forget_ended_effects(session) -> None:
    """Drop the player ids of effects that are no longer live, as `_live_effect_ids` says."""
    known = session.player_effect_ids
    if not known:
        return
    live = set(_live_effect_ids(session))
    kept = {effect_id: player_id for effect_id, player_id in known.items() if effect_id in live}
    if len(kept) != len(known):
        session.player_effect_ids = kept


def _live_effect_ids(session) -> list[str]:
    """The ids of the effects still running and of the effects a creature has a condition from, without repeats.

    A condition can outlast its effect's entry in the ledger, and the event that takes the condition away names the
    effect, so an effect counts as live while any creature in the session has a condition from it.
    """
    live = [effect.effect_id for effect in session.ledger.effects]
    live.extend(
        record.effect_id
        for creature in session.registry().values()
        for record in creature.conditions
        if record.effect_id is not None
    )
    return list(dict.fromkeys(live))


def _map_live_effects_to_themselves(session) -> None:
    """Give each live effect its own id as its player id, for a save that has no map.

    The players of such a game read the effect ids themselves, so an event about an effect that was already live keeps
    the id they saw. Effects attached after the load get player ids from the counter.
    """
    session.player_effect_ids = {effect_id: effect_id for effect_id in _live_effect_ids(session)}

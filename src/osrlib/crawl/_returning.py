"""Return a party to an adventure it left, and settle what happened there while it was away.

`_start._start` builds the session from the adventure's state, and `ResumeAdventure` does the rest once the game has
registered its listeners. Between the two, the session is in `returning` mode and accepts nothing else.
"""

from collections.abc import Iterable, Iterator
from contextlib import contextmanager

from osrlib._parsing import _parse_problems
from osrlib.core.clock import ROUNDS_PER_DAY
from osrlib.core.effects import EFFECTS_STREAM, EffectsLedger
from osrlib.core.events import Event, Visibility
from osrlib.core.validation import Rejection
from osrlib.crawl import _doors
from osrlib.crawl._names import _local, _local_items, _restore_names
from osrlib.crawl.adventure import Adventure, _equipment_ids
from osrlib.crawl.commands import ResumeAdventure, SessionMode
from osrlib.crawl.events import AdventureResumedEvent
from osrlib.crawl.party import Party
from osrlib.crawl.states import AdventureState, PartyState, SettingState, TownState, _adventure_state_data
from osrlib.data import load_equipment
from osrlib.errors import ContentValidationError, StartRefused

# ---------------------------------------------------------------------------- starting


@contextmanager
def _refusing(rejection: Rejection) -> Iterator[None]:
    """Turn a failed check inside the block into a `StartRefused` with the rejection."""
    # The import is here because `osrlib.persistence` imports the session.
    from osrlib.persistence import _BAD_SAVE

    try:
        yield
    except (ContentValidationError, *_BAD_SAVE) as error:
        raise StartRefused(_parse_problems(error), (rejection,)) from error


def _returning_state(party: Party | PartyState, adventure_state: AdventureState, *, items: int) -> AdventureState:
    """Copy an adventure's state and check it on its own, as a load checks a save's `adventure_state`.

    A plain `Party` is refused. Its clock starts at round 0, so it was never away. `items` is the number of items the
    other blocks have, because the limit on a save's stacks counts them together.
    """
    from osrlib.persistence import _check_adventure_state, _check_numbers, _flag_round_problems

    with _refusing(Rejection(code="session.start.adventure_state_invalid")):
        state = AdventureState.model_validate(_adventure_state_data(adventure_state))
        _check_numbers(items=items, adventure_state=state)
        _check_adventure_state(state)
        if state.left_round is None:
            raise ContentValidationError("adventure_state has no left_round: pass the state that hand_off returned")
        if problems := _flag_round_problems(state.flag_rounds, state.flags, state.left_round):
            raise ContentValidationError("\n".join(problems))
    with _refusing(Rejection(code="session.start.wrong_party")):
        if isinstance(party, Party):
            raise ContentValidationError("only a PartyState can return to an adventure: pass the one hand_off returned")
    return state


def _restore(
    party: PartyState, setting: SettingState, state: AdventureState, adventure: Adventure
) -> tuple[PartyState, SettingState, AdventureState]:
    """Give the party, the adventure's town, and the adventure's state this adventure's own names again.

    What the adventure needs leaves `PartyState.needed`, because its own check covers it while it's played.
    """
    key = state.key
    town = setting.towns.get(key, TownState())
    # Gear that a plain party brought, such as arrows for a bow of its own, has no definition but the one it was given
    # at the hand-off, so the adventure's state keeps that under the plain id.
    known = _equipment_ids(load_equipment()) | {item.id for item in (*adventure.items, *state.items)}
    brought = {item.id: item for item in _local_items(key, party, town) if item.id not in known}
    state, party, town = _restore_names(state, key), _restore_names(party, key), _restore_names(town, key)
    if brought:
        state.items = (*state.items, *(brought[name] for name in sorted(brought)))
    party.needed = {other: names for other, names in party.needed.items() if other != key}
    setting.towns = {**setting.towns, key: town}
    return party, setting, state


def _check_belongs(session, needed: Iterable[str]) -> None:
    """Raise `StartRefused` unless the session's adventure state belongs to its adventure and to its party.

    `needed` is what the party's `PartyState.needed` had under the state's key.
    """
    from osrlib.persistence import (
        _check_adventure_references,
        _check_ending,
        _check_party_references,
        _open_state_problems,
    )

    state = session.adventure_state
    with _refusing(Rejection(code="session.start.wrong_adventure")):
        if problems := _stranger_problems(state, session.adventure) or _needed_problems(session, needed):
            raise ContentValidationError("\n".join(problems))
        _check_adventure_references(session)
    with _refusing(Rejection(code="session.start.adventure_state_invalid")):
        _check_ending(state, session.adventure, state.left_round)
        if problems := _open_state_problems(session):
            raise ContentValidationError("\n".join(problems))
    with _refusing(Rejection(code="session.start.wrong_party")):
        if session.clock.rounds < state.left_round:
            raise ContentValidationError(
                f"the party's clock is at round {session.clock.rounds}, and it left the adventure at round "
                f"{state.left_round}"
            )
        _check_party_references(session)


def _stranger_problems(state: AdventureState, adventure: Adventure) -> list[str]:
    """Return a message for each quest, character, and level of the state that the adventure doesn't have."""
    problems = []
    quests = {quest.id: {objective.id for objective in quest.objectives} for quest in adventure.quests}
    if {quest_id: set(quest.objectives) for quest_id, quest in state.quests.items()} != quests:
        problems.append("the state's quests and objectives aren't the adventure's")
    if strangers := sorted(state.joined_characters.keys() - {character.id for character in adventure.characters}):
        problems.append(f"the state has characters {strangers!r}, whom the adventure doesn't define")
    levels = {f"{dungeon.id}:{level.number}" for dungeon in adventure.dungeons for level in dungeon.levels}
    if strangers := sorted(state.dungeon.explored.keys() - levels):
        problems.append(f"the party explored levels {strangers!r}, which the adventure doesn't have")
    return problems


def _needed_problems(session, needed: Iterable[str]) -> list[str]:
    """Return a message if the party's things under the state's key are wanted by another adventure than this one.

    A hand-off lists there what the adventure still depends on, and nothing for one that was won. An adventure comes to
    depend on less as it's played, so an earlier state of the same adventure depends on everything the list has.
    """
    from osrlib.crawl.session import _quest_item_ids

    state = session.adventure_state
    wanted = _quest_item_ids(session) if state.won_round is None else set()
    if strangers := sorted({_local("item", name, state.key) for name in needed} - wanted):
        return [f"the party keeps {strangers!r} for the adventure {state.key!r}, which this one doesn't ask for"]
    return []


# ---------------------------------------------------------------------------- resuming


def _handle_resume_adventure(session, command: ResumeAdventure) -> tuple[list[Rejection], list[Event]]:
    """Run the parked effects through the time away, end overdue holds, and report the marks that were missed.

    Nobody in the party saw what became of a creature, a door, or a cell, so those events are the referee's.
    """
    from osrlib.crawl.session import _with_expiry_notices

    state = session.adventure_state
    left, now = state.left_round, session.clock.rounds
    session.player_effect_ids = {**session.player_effect_ids, **state.parked_player_effect_ids}
    parked = EffectsLedger(effects=state.parked_effects)
    settled = parked._settle_absence(
        left, now, session.registry(), stream=session.streams.get(EFFECTS_STREAM), allocator=session.allocator
    )
    settled = _with_expiry_notices(session, settled, state.parked_effects, ())
    # The ledger lists effects in the order they were attached, and the ids of one round tell their order.
    session.ledger.effects = sorted(
        [*session.ledger.effects, *parked.effects],
        key=lambda effect: (effect.attached_round, len(effect.effect_id), effect.effect_id),
    )
    settled.extend(_doors._expire_holds(session))
    # A disguise that ended with its creature is revealed here too, or the end of the command would tell the players.
    unseen = [
        event.model_copy(update={"visibility": Visibility.REFEREE}) for event in session._reveal_disguises(settled)
    ]
    events: list[Event] = [AdventureResumedEvent(rounds_away=now - left), *unseen]
    # A trigger can keep a flag for night and day, so the latest dusk and the latest dawn count as missed marks. Any 24
    # hours have one of each.
    moments = [
        *session._dawn_and_dusk(max(left, now - ROUNDS_PER_DAY), now, sky=False),
        *session._time_elapsed(left, now, missed=True),
    ]
    for _, group in sorted(moments, key=lambda moment: moment[0]):
        events.extend(group)
    state.left_round = None
    state.parked_effects = []
    state.parked_player_effect_ids = {}
    session.mode = SessionMode.TOWN
    return [], events


_HANDLERS = {ResumeAdventure: _handle_resume_adventure}

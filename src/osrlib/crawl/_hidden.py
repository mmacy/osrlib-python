"""The caches and transitions an author hides until the party finds them, and the referee's `SetHiddenState`.

A [`FeatureSpec`][osrlib.crawl.dungeon.FeatureSpec] cache or a
[`TransitionSpec`][osrlib.crawl.dungeon.TransitionSpec] with `hidden` set is left out of the player view and refused by
the commands that would use it, until the session records it in `DungeonState.found_caches` or
`DungeonState.found_transitions`. Every reader asks the functions here, so the view, the commands, and the search agree.
"""

from osrlib.core.events import Event
from osrlib.core.validation import Rejection
from osrlib.crawl.commands import SetHiddenState
from osrlib.crawl.dungeon import AreaSpec, Direction, FeatureSpec, LevelSpec, Position, TransitionSpec, cell_ref
from osrlib.crawl.events import HiddenStateSetEvent

__all__ = []


def _transition_ref(dungeon_id: str, level_number: int, transition: TransitionSpec) -> str:
    """The reference `DungeonState.found_transitions` records a transition by: its cell, and a passage's side."""
    ref = cell_ref(dungeon_id, level_number, transition.position)
    return ref if transition.side is None else f"{ref}:{transition.side.value}"


def _transition_unfound(session, dungeon_id: str, level_number: int, transition: TransitionSpec) -> bool:
    """Whether a transition is hidden and the party hasn't found it, so the view and the commands pass it by."""
    return transition.hidden and (
        _transition_ref(dungeon_id, level_number, transition) not in session.dungeon_state.found_transitions
    )


def _cache_unfound(session, ref: str, feature: FeatureSpec) -> bool:
    """Whether an authored feature is a hidden cache the party hasn't found. `ref` is its feature reference."""
    return feature.hidden and ref not in session.dungeon_state.found_caches


def _transition_at(session, dungeon_id: str, level_number: int, level: LevelSpec, position: Position):
    """The stairs, trapdoor, or chute on a cell that the party can see, as `LevelSpec.transition_at` reads it.

    A hidden transition the party hasn't found counts as no transition, so `UseStairs` there gets the rejection that a
    cell with none gets.
    """
    for transition in level.transitions:
        if transition.kind == "passage" or transition.position != position:
            continue
        if not _transition_unfound(session, dungeon_id, level_number, transition):
            return transition
    return None


def _passage_at(session, dungeon_id: str, level_number: int, level: LevelSpec, position: Position, side: Direction):
    """The passage on one side of a cell that the party can see, or `None`, as `LevelSpec.passage_at` reads it.

    A hidden passage the party hasn't found counts as the wall its side is in the level's edges.
    """
    passage = level.passage_at(position, side)
    if passage is None or _transition_unfound(session, dungeon_id, level_number, passage):
        return None
    return passage


def _find_way_back(session, transition: TransitionSpec, dungeon_id: str, level_number: int) -> None:
    """Record as found each hidden transition at `transition`'s destination that leads back to where it stands.

    Call it when the party takes `transition` from `dungeon_id` level `level_number`. A transition on the arrival cell
    whose destination is the cell the party left is the other end of the way the party used, so the party knows
    it. Any other hidden transition on the arrival cell stays hidden. It draws nothing and adds no event: the player
    view shows the transition from then on.
    """
    level = session.adventure.dungeon(transition.to_dungeon_id).level(transition.to_level_number)
    origin = (dungeon_id, level_number, transition.position)
    found = session.dungeon_state.found_transitions
    for candidate in level.transitions:
        if not candidate.hidden or candidate.position != transition.to_position:
            continue
        if (candidate.to_dungeon_id, candidate.to_level_number, candidate.to_position) != origin:
            continue
        ref = _transition_ref(transition.to_dungeon_id, transition.to_level_number, candidate)
        if ref not in found:
            found.append(ref)


def _cache_search_cells(level: LevelSpec, area: AreaSpec | None, feature: FeatureSpec) -> list[Position]:
    """The cells, in `(x, y)` order, where a `secret_doors` search finds a hidden cache, as `_features_here` lists it.

    A cache on a cell is found there. A cache bound to a whole area is found from each cell the area owns, the cells
    whose `LevelSpec.area_at` is the area.
    """
    if feature.cell is not None:
        return [feature.cell]
    if area is None:
        return []
    return sorted(cell for cell in area.cells if level.area_at(cell) is area)


def _authored_feature(level: LevelSpec, feature_id: str) -> tuple[AreaSpec | None, FeatureSpec] | None:
    """The authored feature with this id on a level, with the area that lists it, or `None`."""
    for feature in level.features:
        if feature.id == feature_id:
            return None, feature
    for area in level.areas:
        for feature in area.features:
            if feature.id == feature_id:
                return area, feature
    return None


def _named_transition(level: LevelSpec, position: Position, side: Direction | None) -> TransitionSpec | None:
    """The transition a `SetHiddenState` names: the passage on `side`, or the stairs, trapdoor, or chute on the cell.

    Among stairs on one cell, it prefers a hidden one, since `validate_adventure` lets a hidden one stand alone there.
    """
    if side is not None:
        return level.passage_at(position, side)
    here = [transition for transition in level.transitions if transition.kind != "passage"]
    here = [transition for transition in here if transition.position == position]
    return next((transition for transition in here if transition.hidden), here[0] if here else None)


def _handle_set_hidden_state(session, command: SetHiddenState) -> tuple[list[Rejection], list[Event]]:
    try:
        level = session.adventure.dungeon(command.dungeon_id).level(command.level_number)
    except ValueError:
        return [Rejection(code="session.command.unknown_location", params={"dungeon": command.dungeon_id})], []
    state = session.dungeon_state
    if command.feature_id is not None:
        located = _authored_feature(level, command.feature_id)
        if located is None:
            return [Rejection(code="session.command.unknown_feature", params={"feature": command.feature_id})], []
        area, feature = located
        if not feature.hidden:
            return [Rejection(code="session.command.not_hidden", params={"feature": command.feature_id})], []
        ref = f"{command.dungeon_id}:{command.level_number}:{feature.id}"
        records = state.found_caches
        kind = "treasure_cache"
        cells = _cache_search_cells(level, area, feature)
    else:
        # The command's validator sets x and y together whenever feature_id is unset.
        position = (command.x or 0, command.y or 0)
        transition = _named_transition(level, position, command.side)
        params: dict[str, int | str | tuple[int | str, ...]] = {"x": position[0], "y": position[1]}
        if transition is None:
            return [Rejection(code="session.command.no_transition", params=params)], []
        if not transition.hidden:
            return [Rejection(code="session.command.not_hidden", params=params)], []
        ref = _transition_ref(command.dungeon_id, command.level_number, transition)
        records = state.found_transitions
        kind = "transition"
        cells = [transition.position]
    if (ref in records) == command.found:
        return [], []
    if command.found:
        records.append(ref)
    else:
        # The player view showed the thing once it was found, so the players see it go. Each member gets back the
        # secret_doors search of every cell where a search finds it, so the party can look for it again. A thing the
        # party never found has no entry, so hiding it returns above and gives nothing back.
        records.remove(ref)
        for cell in cells:
            state.search_attempts.pop(f"{cell_ref(command.dungeon_id, command.level_number, cell)}:secret_doors", None)
    return [], [HiddenStateSetEvent(ref=ref, kind=kind, found=command.found)]

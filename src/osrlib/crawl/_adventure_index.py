"""The levels and areas of a session's adventure by the ids that a save names them with.

A save can have a record for each level, cell, and area of its adventure, so looking each one up by going through the
adventure takes time that grows with the square of the save.
"""

from osrlib.crawl.dungeon import AreaSpec, LevelSpec, Position


class _AdventureIndex:
    """What `Adventure.dungeon`, `DungeonSpec.level`, and an area's reference find, collected once."""

    def __init__(self, adventure) -> None:
        self.adventure = adventure
        self._levels: dict[str, dict[int, LevelSpec]] = {}
        self._areas: dict[str, tuple[str, int, AreaSpec] | None] = {}
        self._cells: dict[int, dict[Position, list[AreaSpec]]] = {}
        for dungeon in adventure.dungeons:
            self._levels[dungeon.id] = {level.number: level for level in dungeon.levels}
            for level in dungeon.levels:
                for area in level.areas:
                    ref = f"{dungeon.id}:{level.number}:{area.id}"
                    self._areas[ref] = None if ref in self._areas else (dungeon.id, level.number, area)

    def level(self, dungeon_id: str, level_number: int) -> LevelSpec:
        """Return a level. Raises `ValueError` when the adventure has no such dungeon or the dungeon no such level."""
        level = self._levels.get(dungeon_id, {}).get(level_number)
        if level is None:
            raise ValueError(f"unknown level {level_number} of dungeon {dungeon_id!r}")
        return level

    def area(self, ref: str) -> tuple[str, int, AreaSpec] | None:
        """Return the area a reference names, with its dungeon and level, or `None` when no one area has it."""
        return self._areas.get(ref)

    def areas_by_cell(self, level: LevelSpec) -> dict[Position, list[AreaSpec]]:
        """Return the areas that list each cell of one of the adventure's levels, in the level's order.

        The first of a cell's areas is the one that `LevelSpec.area_at` returns. A corridor cell has no entry.
        """
        # The adventure keeps the level alive, so no other level gets its `id()`.
        cells = self._cells.get(id(level))
        if cells is None:
            cells = self._cells[id(level)] = {}
            for area in level.areas:
                for cell in dict.fromkeys(area.cells):
                    cells.setdefault(cell, []).append(area)
        return cells


def _adventure_index(session) -> _AdventureIndex:
    """Return the index of the session's adventure, which the session keeps until it gets another adventure."""
    index = session._adventure_index
    if index is None or index.adventure is not session.adventure:
        index = session._adventure_index = _AdventureIndex(session.adventure)
    return index

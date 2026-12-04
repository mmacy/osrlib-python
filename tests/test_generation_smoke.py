"""A session walks generated dungeons without an exception.

Each dungeon from `generate_dungeon` goes into a minimal adventure, with the wandering check off so no encounter
interrupts the walk. The party enters, walks to every room that isn't hidden on the top level, opening and forcing
the doors on its way, then walks to each level's stairs, takes them down, back up, and down again, all the way to the
bottom. Every command has to be accepted.
"""

from collections import deque

import pytest

from osrlib.core.rng import RngStream
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.commands import EnterDungeon, ForceDoor, MoveParty, OpenDoor, SessionMode, UseStairs
from osrlib.crawl.dungeon import Direction, DungeonSpec, EdgeKind, LevelSpec, Position, WanderingSpec, edge_ref, step
from osrlib.crawl.generation import LayoutSettings, generate_dungeon
from osrlib.crawl.party import Party
from osrlib.crawl.session import GameSession
from osrlib.data import load_equipment, load_monsters
from positions_fixtures import character


def adventure(settings: LayoutSettings, levels: int, top_level: int, seed: int) -> tuple[Adventure, tuple[str, ...]]:
    """Return the adventure and the ids of the top level's hidden rooms."""
    streams = [RngStream.from_seed_material(seed, f"generation_layout:{top_level + i}") for i in range(levels)]
    generated = generate_dungeon(settings, dungeon_id="depths", streams=streams, top_level=top_level)
    dungeon = generated.dungeon
    quiet = tuple(level.model_copy(update={"wandering": WanderingSpec(enabled=False)}) for level in dungeon.levels)
    dungeon = dungeon.model_copy(update={"levels": quiet})
    built = Adventure(name="Depths", town=TownSpec(name="Town", travel_turns={"depths": 1}), dungeons=(dungeon,))
    validate_adventure(built, load_monsters(), load_equipment())
    return built, generated.hidden_room_ids[0]


def route(level: LevelSpec, start: Position, goal: Position) -> list[Direction] | None:
    """Return the steps of a shortest walk through open edges and doors that are neither locked nor secret."""
    back: dict[Position, tuple[Position, Direction] | None] = {start: None}
    queue = deque([start])
    while queue:
        cell = queue.popleft()
        if cell == goal:
            break
        for direction in Direction:
            nxt = step(cell, direction)
            if nxt in back or not level.in_bounds(nxt):
                continue
            edge = level.edge(cell, direction)
            if edge.kind is EdgeKind.OPEN or (
                edge.kind is EdgeKind.DOOR and edge.door.kind == "normal" and not edge.door.locked
            ):
                back[nxt] = (cell, direction)
                queue.append(nxt)
    if goal not in back:
        return None
    steps = []
    cell = goal
    while back[cell] is not None:
        cell, direction = back[cell]
        steps.append(direction)
    return steps[::-1]


class Walker:
    def __init__(self, built: Adventure, seed: int) -> None:
        party = Party(members=[character("Hild", "fighter", level=5), character("Brom", "dwarf", level=5)])
        self.session = GameSession.new(party, built, seed=seed)
        self.dungeon: DungeonSpec = built.dungeons[0]
        self.hild = str(self.session.party.members[0].id)
        self.forced = 0
        self.opened = 0

    def run(self, command) -> None:
        result = self.session.execute(command)
        assert result.accepted, (command, result.rejections)
        assert self.session.mode is SessionMode.EXPLORING

    @property
    def where(self) -> tuple[LevelSpec, Position]:
        location = self.session.dungeon_state.location
        return self.dungeon.level(location.level_number), location.position

    def go(self, goal: Position) -> None:
        level, here = self.where
        steps = route(level, here, goal)
        assert steps is not None, goal
        for direction in steps:
            edge = level.edge(here, direction)
            if edge.kind is EdgeKind.DOOR:
                ref = edge_ref(self.dungeon.id, level.number, here, direction)
                if not self.session.dungeon_state.door(ref).open:
                    if edge.door.stuck:
                        for _ in range(100):
                            result = self.session.execute(ForceDoor(direction=direction, character_id=self.hild))
                            assert result.accepted, result.rejections
                            if self.session.dungeon_state.door(ref).open:
                                break
                        assert self.session.dungeon_state.door(ref).open
                        self.forced += 1
                    else:
                        self.run(OpenDoor(direction=direction))
                        self.opened += 1
            self.run(MoveParty(direction=direction))
            here = step(here, direction)
            assert self.where[1] == here

    def stairs(self, kind: str) -> None:
        level, here = self.where
        transition = level.transition_at(here)
        assert transition is not None and transition.kind == kind
        self.run(UseStairs())
        assert self.where[0].number == transition.to_level_number
        assert self.where[1] == transition.to_position


@pytest.mark.parametrize(
    ("settings", "levels", "top_level", "seed"),
    [
        pytest.param(LayoutSettings(), 2, 1, 3, id="small, two levels"),
        pytest.param(LayoutSettings(width=40, height=40, room_count=25), 3, 1, 8, id="large, three levels"),
        pytest.param(LayoutSettings(width=32, height=32, room_count=17), 2, 4, 5, id="medium, top level 4"),
        pytest.param(LayoutSettings(stuck_door_chance_pct=60), 1, 2, 11, id="stuck doors, one level"),
    ],
)
def test_a_session_walks_a_generated_dungeon(settings: LayoutSettings, levels: int, top_level: int, seed: int) -> None:
    built, hidden = adventure(settings, levels, top_level, seed)
    walker = Walker(built, seed)
    walker.run(EnterDungeon(dungeon_id="depths"))
    top = built.dungeons[0].levels[0]
    assert walker.where == (top, top.entrance)
    for area in top.areas:
        if area.id not in hidden:
            walker.go(area.cells[0])
    for i, level in enumerate(built.dungeons[0].levels[:-1]):
        down = next(t for t in level.transitions if t.kind == "stairs_down")
        walker.go(down.position)
        walker.stairs("stairs_down")
        walker.stairs("stairs_up")
        walker.stairs("stairs_down")
        assert walker.where[0].number == top_level + i + 1
    assert walker.opened + walker.forced > 0
    if settings.stuck_door_chance_pct == 60:
        assert walker.forced > 0

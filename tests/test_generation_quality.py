"""The layout quality floors: a change that turns the layout back into a chain or a grid fails here.

Each test lays out a level with `generate_level` and the `"edge"` arrival for each of a fixed list of 20 seeds at one
preset size, and checks one measure against its floor. The measures count every room as one node and every corridor
cell as one node, joined by each open edge or door between two different nodes. The floors sit well below what the
layout achieves, so they guard against a regression without making the layout's exact numbers a target.
"""

import statistics
from collections import deque
from functools import cache

import pytest

from osrlib.core.rng import RngStream
from osrlib.crawl.dungeon import Direction, EdgeKind, LevelSpec, Position, step
from osrlib.crawl.generation import GeneratedLevel, LayoutSettings, generate_level

SEEDS = (3, 8, 15, 21, 34, 42, 55, 61, 77, 89, 101, 117, 128, 144, 159, 173, 188, 199, 212, 233)

SIZES = {
    "small": LayoutSettings(),
    "medium": LayoutSettings(width=32, height=32, room_count=17),
    "large": LayoutSettings(width=40, height=40, room_count=25),
}

LOOP_FLOORS = {"small": 2, "medium": 3, "large": 5}
PATH_FLOORS = {"small": 25, "medium": 30, "large": 38}


@cache
def levels(size: str) -> tuple[GeneratedLevel, ...]:
    return tuple(
        generate_level(SIZES[size], stream=RngStream.from_seed_material(seed, "generation_layout:1")) for seed in SEEDS
    )


def joins(level: LevelSpec) -> list[tuple[object, object]]:
    """Return each open edge or door between two different nodes, as a pair of nodes."""
    room_of = {cell: area.id for area in level.areas for cell in area.cells}
    found = []
    for key, edge in level.edges.items():
        if edge.kind is EdgeKind.WALL:
            continue
        cell, side = key.split(":")
        x, y = (int(v) for v in cell.split(","))
        a, b = (x, y), ((x, y - 1) if side == "north" else (x - 1, y))
        node_a, node_b = room_of.get(a, a), room_of.get(b, b)
        if node_a != node_b:
            found.append((node_a, node_b))
    return found


def independent_loops(level: LevelSpec) -> int:
    pairs = joins(level)
    nodes = {area.id for area in level.areas} | {n for pair in pairs for n in pair}
    return len(pairs) - len(nodes) + 1


def path_to_stairs(generated: GeneratedLevel) -> int:
    level = generated.level
    start: Position = level.entrance
    dist = {start: 0}
    queue = deque([start])
    while queue:
        cell = queue.popleft()
        for direction in Direction:
            nxt = step(cell, direction)
            if nxt in dist or not level.in_bounds(nxt):
                continue
            edge = level.edge(cell, direction)
            if edge.kind is EdgeKind.OPEN or (
                edge.kind is EdgeKind.DOOR and edge.door.kind == "normal" and not edge.door.locked
            ):
                dist[nxt] = dist[cell] + 1
                queue.append(nxt)
    return dist[generated.stairs_down]


@pytest.mark.slow
def test_most_rooms_have_two_or_more_exits() -> None:
    for size in SIZES:
        rooms = 0
        branching = 0
        for generated in levels(size):
            counts: dict[object, int] = {}
            for a, b in joins(generated.level):
                counts[a] = counts.get(a, 0) + 1
                counts[b] = counts.get(b, 0) + 1
            for area in generated.level.areas:
                rooms += 1
                branching += counts.get(area.id, 0) >= 2
        assert branching / rooms >= 0.60, size


@pytest.mark.parametrize("size", SIZES)
def test_the_level_has_loops(size: str) -> None:
    assert statistics.median(independent_loops(g.level) for g in levels(size)) >= LOOP_FLOORS[size]


@pytest.mark.parametrize("size", SIZES)
def test_the_stairs_are_a_long_path_from_the_arrival_cell(size: str) -> None:
    assert statistics.median(path_to_stairs(g) for g in levels(size)) >= PATH_FLOORS[size]

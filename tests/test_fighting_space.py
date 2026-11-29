"""The fighting space crosses a boundary between two areas, and stops between an area and a corridor (#567).

The formation width is twice the side of the largest square of the fighting space that holds the party's cell. The
space used to stop at every area boundary, so a cell keyed apart inside a room acted as a wall: a one-cell area at the
centre of a 5 by 5 room gave a width of 2 on it and 4 everywhere else in the room, and `EncounterView.formation_width`
showed the players that the room held a separately keyed cell. A boundary between two areas is now open floor. A
boundary between an area and a cell of no area still stops the flood, so a room's open mouth never counts the
corridor beyond it.

Each case opens an encounter by command on the cell named and reads the width from the player view.
"""

import pytest

from osrlib.core.events import Visibility
from osrlib.crawl.adventure import Adventure, TownSpec
from osrlib.crawl.commands import SessionMode, SpawnMonsters
from osrlib.crawl.dungeon import AreaSpec, DungeonSpec, Edge, EdgeKind, LevelSpec
from positions_fixtures import session


def open_edges(width: int, height: int) -> dict[str, Edge]:
    """Every inner edge of a `width` by `height` grid, open."""
    edges = {}
    for x in range(width):
        for y in range(height):
            if x > 0:
                edges[f"{x},{y}:west"] = Edge(kind=EdgeKind.OPEN)
            if y > 0:
                edges[f"{x},{y}:north"] = Edge(kind=EdgeKind.OPEN)
    return edges


def grid(width: int, height: int) -> list[tuple[int, int]]:
    return [(x, y) for x in range(width) for y in range(height)]


def holed_room() -> tuple[int, int, tuple[AreaSpec, ...]]:
    """A 5 by 5 room keyed as a hall, with its centre cell keyed as an area of its own."""
    cells = grid(5, 5)
    hall = AreaSpec(id="hall", name="Hall", cells=tuple(cell for cell in cells if cell != (2, 2)))
    return 5, 5, (hall, AreaSpec(id="altar", name="Altar", cells=((2, 2),)))


def whole_room() -> tuple[int, int, tuple[AreaSpec, ...]]:
    return 5, 5, (AreaSpec(id="hall", name="Hall", cells=tuple(grid(5, 5))),)


def halved_hall() -> tuple[int, int, tuple[AreaSpec, ...]]:
    """A 4 by 4 hall keyed as a west half and an east half, two cells by four each."""
    cells = grid(4, 4)
    west = AreaSpec(id="west", name="West", cells=tuple(cell for cell in cells if cell[0] < 2))
    east = AreaSpec(id="east", name="East", cells=tuple(cell for cell in cells if cell[0] >= 2))
    return 4, 4, (west, east)


def room_and_corridor(*, keyed_corridor: bool = False) -> tuple[int, int, tuple[AreaSpec, ...]]:
    """A 3 by 3 room open along its south side onto a band of corridor cells three wide and two deep."""
    room = AreaSpec(id="room", name="Room", cells=tuple(grid(3, 3)))
    if not keyed_corridor:
        return 3, 5, (room,)
    band = AreaSpec(id="passage", name="Passage", cells=tuple((x, y) for x in range(3) for y in (3, 4)))
    return 3, 5, (room, band)


def width_on(layout, position: tuple[int, int]) -> int | None:
    width, height, areas = layout
    level = LevelSpec(
        number=1, width=width, height=height, entrance=position, edges=open_edges(width, height), areas=areas
    )
    crypt = DungeonSpec(id="crypt", name="Crypt", levels=(level,))
    adventure = Adventure(name="A", town=TownSpec(name="Startingdale", travel_turns={"crypt": 1}), dungeons=(crypt,))
    game = session(0, adventure=adventure)
    assert game.execute(SpawnMonsters(template_id="goblin", count_fixed=6, distance_feet=20)).accepted
    assert game.mode in (SessionMode.ENCOUNTER, SessionMode.BATTLE), "precondition: the encounter opened"
    encounter = game.view(Visibility.PLAYER).encounter
    assert encounter is not None
    return encounter.formation_width


@pytest.mark.parametrize(
    ("layout", "position", "expected"),
    [
        (holed_room, (2, 2), 10),
        (holed_room, (1, 2), 10),
        (holed_room, (0, 0), 10),
        (whole_room, (2, 2), 10),
        (halved_hall, (1, 1), 8),
        (room_and_corridor, (1, 4), 4),
        (room_and_corridor, (1, 2), 6),
    ],
    ids=[
        "on a one-cell area at the centre of a 5x5 room (2.16.0 gave 2)",
        "beside the one-cell area (2.16.0 gave 4)",
        "in the corner of the room with the one-cell area (2.16.0 gave 4)",
        "the same room keyed as one area (2.16.0 gave 10)",
        "a 4x4 hall keyed as two halves (2.16.0 gave 4)",
        "a corridor band at a room's open mouth (2.16.0 gave 4)",
        "the room's row beside the corridor band (2.16.0 gave 6)",
    ],
)
def test_the_width_of_each_space(layout, position, expected):
    assert width_on(layout(), position) == expected


def test_a_cell_keyed_apart_doesnt_show_in_the_rooms_width():
    assert width_on(holed_room(), (0, 0)) == width_on(whole_room(), (0, 0))


def test_a_corridor_keyed_as_an_area_joins_the_room():
    """The rule's weakness: a corridor keyed as an area is floor of the same kind as the room beside it, so the flood
    crosses the room's open mouth, where it doesn't for corridor cells of no area."""
    assert width_on(room_and_corridor(keyed_corridor=True), (1, 4)) == 6
    assert width_on(room_and_corridor(), (1, 4)) == 4

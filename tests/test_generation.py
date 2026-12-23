"""The geometry guarantees of `osrlib.crawl.generation`, as properties over seeds.

Each case lays out levels from a few seeds and checks every guarantee the spec lists under "Geometry guarantees",
reading only the returned documents. The settings cases take each value of each setting once, at its extremes, plus
the combinations that plausibly interact: dense grids with many hidden rooms, door odds that make every loop door
locked or secret, and wings on small room counts.
"""

from collections import deque

import pytest
from pydantic import ValidationError

from osrlib.core.rng import RngStream
from osrlib.crawl import _accretion
from osrlib.crawl.adventure import Adventure, TownSpec, validate_adventure
from osrlib.crawl.dungeon import Direction, DungeonSpec, EdgeKind, LevelSpec, Position, edge_key, step
from osrlib.crawl.generation import GeneratedLevel, LayoutSettings, generate_dungeon, generate_level
from osrlib.data import load_equipment, load_monsters

DIRECTIONS = (Direction.NORTH, Direction.EAST, Direction.SOUTH, Direction.WEST)
CATALOGS = (load_monsters(), load_equipment())

SMALL = LayoutSettings()
MEDIUM = LayoutSettings(width=32, height=32, room_count=17)
LARGE = LayoutSettings(width=40, height=40, room_count=25)


def stream(seed: int, key: str = "generation_layout:1") -> RngStream:
    return RngStream.from_seed_material(seed, key)


def plain(edge) -> bool:
    """Whether the party can cross an edge without finding or unlocking anything."""
    if edge.kind is EdgeKind.OPEN:
        return True
    return edge.kind is EdgeKind.DOOR and edge.door.kind == "normal" and not edge.door.locked


def path_lengths(level: LevelSpec, start: Position, crosses) -> dict[Position, int]:
    """Return the fewest steps from `start` to each cell reached through edges that `crosses` accepts."""
    dist = {start: 0}
    queue = deque([start])
    while queue:
        cell = queue.popleft()
        for direction in DIRECTIONS:
            nxt = step(cell, direction)
            if nxt in dist or not level.in_bounds(nxt):
                continue
            edge = level.edge(cell, direction)
            if edge.kind is EdgeKind.WALL or not crosses(cell, direction, edge):
                continue
            dist[nxt] = dist[cell] + 1
            queue.append(nxt)
    return dist


def owners(level: LevelSpec) -> dict[Position, str]:
    return {cell: area.id for area in level.areas for cell in area.cells}


def exits(level: LevelSpec, area_id: str) -> list[tuple[Position, Direction]]:
    owner = owners(level)
    area = next(a for a in level.areas if a.id == area_id)
    found = []
    for cell in area.cells:
        for direction in DIRECTIONS:
            nxt = step(cell, direction)
            if not level.in_bounds(nxt) or owner.get(nxt) == area_id:
                continue
            if level.edge(cell, direction).kind is not EdgeKind.WALL:
                found.append((cell, direction))
    return found


def wrap(dungeon: DungeonSpec) -> Adventure:
    return Adventure(name="Generated", town=TownSpec(name="Town"), dungeons=(dungeon,))


def check_level(generated: GeneratedLevel, settings: LayoutSettings, number: int = 1) -> None:
    """Assert every geometry guarantee on one level from `generate_level`."""
    level = generated.level
    n = settings.room_count

    # It validates once wrapped in an adventure.
    validate_adventure(wrap(DungeonSpec(id="d", levels=(level,))), *CATALOGS)

    assert level.number == number
    assert (level.width, level.height) == (settings.width, settings.height)
    assert level.transitions == ()
    assert level.features == ()

    # Exactly room_count rooms, numbered and named in order, at least 4 cells, sorted cells, no shared cell.
    assert len(level.areas) == n
    seen: set[Position] = set()
    for i, area in enumerate(level.areas, start=1):
        assert (area.id, area.name) == (str(i), str(i))
        assert len(area.cells) >= 4
        assert list(area.cells) == sorted(area.cells, key=lambda c: (c[1], c[0]))
        assert all(level.in_bounds(c) for c in area.cells)
        assert seen.isdisjoint(area.cells)
        seen.update(area.cells)
        assert area.encounter is None and area.treasure is None and area.trap is None and area.features == ()
        assert area.description == ""

    # The hidden rooms are the highest-numbered rooms, and each has one exit: a plain secret door.
    hidden = generated.hidden_room_ids
    expected_hidden = settings.hidden_rooms if settings.hidden_rooms is not None else n // 12
    assert len(hidden) <= expected_hidden
    assert hidden == tuple(str(i) for i in range(n - len(hidden) + 1, n + 1))
    hidden_doors = set()
    for area_id in hidden:
        ((cell, direction),) = exits(level, area_id)
        edge = level.edge(cell, direction)
        assert edge.kind is EdgeKind.DOOR
        assert edge.door.kind == "secret" and not edge.door.locked and not edge.door.stuck
        hidden_doors.add(edge_key(cell, direction))

    # No edge on the outer boundary, and the edges in key order.
    keys = list(level.edges)
    parsed = []
    for key in keys:
        cell, side = key.split(":")
        x, y = (int(v) for v in cell.split(","))
        other = (x, y - 1) if side == "north" else (x - 1, y)
        assert level.in_bounds((x, y)) and level.in_bounds(other), key
        parsed.append((y, x, 0 if side == "north" else 1))
    assert parsed == sorted(parsed)
    for edge in level.edges.values():
        assert edge.kind in (EdgeKind.OPEN, EdgeKind.DOOR)
        if edge.kind is EdgeKind.DOOR:
            door = edge.door
            assert door.requires is None and door.key_item_id is None and door.wizard_lock_level is None
            assert not door.starts_open
            assert not (door.kind == "secret" and (door.locked or door.stuck))

    # The arrival cell and the stairs cell are corridor outside every room.
    owner = owners(level)
    arrival = level.entrance
    assert arrival is not None
    stairs = generated.stairs_down
    assert stairs != arrival
    for cell in (arrival, stairs):
        assert level.in_bounds(cell) and cell not in owner
        assert any(level.edge(cell, d).kind is not EdgeKind.WALL for d in DIRECTIONS if level.in_bounds(step(cell, d)))

    # Every floor cell outside the hidden rooms, the stairs included, is reachable through open edges and plain
    # doors, so a locked or a secret door is never the only way to anything but a hidden room.
    plain_dist = path_lengths(level, arrival, lambda _c, _d, edge: plain(edge))
    hidden_cells = {cell for area in level.areas if area.id in hidden for cell in area.cells}
    floor = set(owner)
    for key in level.edges:
        cell, side = key.split(":")
        x, y = (int(v) for v in cell.split(","))
        floor.add((x, y))
        floor.add((x, y - 1) if side == "north" else (x - 1, y))
    for cell in floor - hidden_cells:
        assert cell in plain_dist, f"{cell} unreachable through plain doors"
    assert hidden_cells.isdisjoint(plain_dist)

    # Every hidden room is reachable once its secret door counts.
    def with_hidden(cell, direction, edge) -> bool:
        return plain(edge) or edge_key(cell, direction) in hidden_doors

    hidden_dist = path_lengths(level, arrival, with_hidden)
    assert hidden_cells <= set(hidden_dist)

    # The rooms that aren't hidden are numbered by path length, then the hidden rooms by their own path length.
    def order(dist: dict[Position, int], area) -> tuple[int, int, int]:
        return (min(dist[c] for c in area.cells), area.cells[0][1], area.cells[0][0])

    shown = [a for a in level.areas if a.id not in hidden]
    assert [order(plain_dist, a) for a in shown] == sorted(order(plain_dist, a) for a in shown)
    tail = [a for a in level.areas if a.id in hidden]
    assert [order(hidden_dist, a) for a in tail] == sorted(order(hidden_dist, a) for a in tail)


def check_deterministic(settings: LayoutSettings, seed: int, **kwargs) -> GeneratedLevel:
    first_stream, second_stream = stream(seed), stream(seed)
    first = generate_level(settings, stream=first_stream, **kwargs)
    second = generate_level(settings, stream=second_stream, **kwargs)
    assert first == second
    assert list(first.level.edges) == list(second.level.edges)
    assert first_stream.export_state() == second_stream.export_state()
    return first


PRESETS = [pytest.param(s, id=name) for name, s in (("small", SMALL), ("medium", MEDIUM), ("large", LARGE))]


@pytest.mark.parametrize("settings", PRESETS)
@pytest.mark.parametrize("arrival", ["edge", "anywhere"])
def test_presets_keep_every_guarantee(settings: LayoutSettings, arrival: str) -> None:
    for seed in range(8):
        check_level(check_deterministic(settings, seed, arrival=arrival), settings)


SETTINGS_CASES = {
    # The grid's extremes and the densest grid the check accepts.
    "smallest grid": LayoutSettings(width=12, height=12, room_count=4),
    "one room": LayoutSettings(width=12, height=12, room_count=1),
    "narrow and long": LayoutSettings(width=12, height=100, room_count=30),
    "largest grid": LayoutSettings(width=100, height=100, room_count=60),
    "densest": LayoutSettings(width=30, height=30, room_count=25),
    "densest odd grid": LayoutSettings(width=13, height=15, room_count=5),
    # Hidden rooms, none and most, and most on the densest grid, where the fallback is likeliest.
    "no hidden rooms": LayoutSettings(hidden_rooms=0),
    "most hidden rooms": LayoutSettings(hidden_rooms=3),
    "most hidden rooms, densest": LayoutSettings(width=30, height=30, room_count=25, hidden_rooms=6),
    "most hidden rooms, smallest grid": LayoutSettings(width=12, height=12, room_count=4, hidden_rooms=1),
    # Loops, none and most, and the shortest and a very long qualifying path.
    "no loops": LayoutSettings(loops=0),
    "most loops": LayoutSettings(loops=13),
    "shortest loop path": LayoutSettings(loops=13, loop_min_path=4),
    "long loop path": LayoutSettings(loop_min_path=900),
    # Wings, none and most, and most on a small room count.
    "no wings": LayoutSettings(wings=0),
    "most wings": LayoutSettings(wings=4),
    "most wings, few rooms": LayoutSettings(width=20, height=20, room_count=6, wings=2),
    # The last stage's counts.
    "no dead ends or alcoves": LayoutSettings(dead_end_passages=0, alcoves=0),
    "most dead ends and alcoves": LayoutSettings(dead_end_passages=8, alcoves=13),
    # Door odds at their extremes, with the most loops so the loop-door odds matter.
    "no stuck doors": LayoutSettings(stuck_door_chance_pct=0, stuck_door_between_rooms_chance_pct=0),
    "every door stuck": LayoutSettings(stuck_door_chance_pct=100, stuck_door_between_rooms_chance_pct=100),
    "every loop door locked": LayoutSettings(loops=13, locked_door_chance_pct=100, secret_door_chance_pct=0),
    "every loop door secret": LayoutSettings(loops=13, locked_door_chance_pct=0, secret_door_chance_pct=100),
    "locked and secret share the odds": LayoutSettings(loops=13, locked_door_chance_pct=50, secret_door_chance_pct=50),
}


@pytest.mark.parametrize(
    "settings",
    [
        pytest.param(s, id=name, marks=[pytest.mark.slow] if name == "largest grid" else [])
        for name, s in SETTINGS_CASES.items()
    ],
)
def test_settings_keep_every_guarantee(settings: LayoutSettings) -> None:
    for seed in range(3):
        check_level(check_deterministic(settings, seed), settings)


def test_a_level_number_and_the_anywhere_arrival_keep_every_guarantee() -> None:
    for seed in range(3):
        generated = check_deterministic(SMALL, seed, number=7, arrival="anywhere")
        check_level(generated, SMALL, number=7)
        x, y = generated.level.entrance
        assert 4 <= x < SMALL.width - 4 and 4 <= y < SMALL.height - 4


def test_door_odds_reach_the_doors() -> None:
    def doors(settings: LayoutSettings) -> list:
        found = []
        for seed in range(4):
            level = generate_level(settings, stream=stream(seed)).level
            found += [e.door for e in level.edges.values() if e.kind is EdgeKind.DOOR]
        return found

    stuck = doors(SETTINGS_CASES["every door stuck"])
    assert all(d.stuck for d in stuck if d.kind == "normal")
    assert not any(d.stuck for d in doors(SETTINGS_CASES["no stuck doors"]))
    assert any(d.locked for d in doors(SETTINGS_CASES["every loop door locked"]))
    secret = doors(SETTINGS_CASES["every loop door secret"].model_copy(update={"hidden_rooms": 0}))
    assert any(d.kind == "secret" for d in secret)
    plain_odds = doors(LayoutSettings(hidden_rooms=0, locked_door_chance_pct=0, secret_door_chance_pct=0))
    assert not any(d.locked or d.kind == "secret" for d in plain_odds)


def test_changing_the_door_odds_moves_no_draw_before_the_stairs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every door die is rolled whatever its chance, so the draws up to the stairs are the same under any odds.

    Changing only the stuck odds leaves the whole map as it was. A locked or secret door blocks the path that
    places the stairs and numbers the rooms, so other odds can change those, and the last stage's draws with them.
    """
    after_doors: list = []
    real = _accretion._Builder.roll_doors

    def roll_doors(self) -> None:
        real(self)
        after_doors.append(self.stream.export_state())

    monkeypatch.setattr(_accretion._Builder, "roll_doors", roll_doors)
    changes = (
        {"stuck_door_chance_pct": 0},
        {"stuck_door_chance_pct": 100, "stuck_door_between_rooms_chance_pct": 0},
        {"locked_door_chance_pct": 60, "secret_door_chance_pct": 40},
        {"locked_door_chance_pct": 0, "secret_door_chance_pct": 0},
    )
    for seed in (1, 4):
        after_doors.clear()
        base_stream = stream(seed)
        base = generate_level(SMALL, stream=base_stream).level
        for update in changes:
            other_stream = stream(seed)
            other = generate_level(SMALL.model_copy(update=update), stream=other_stream).level
            assert after_doors[-1] == after_doors[0]
            if "locked_door_chance_pct" not in update:
                assert other.areas == base.areas
                assert list(other.edges) == list(base.edges)
                assert other_stream.export_state() == base_stream.export_state()


def spy_on_fallback(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Record the `hidden` argument of every fallback placement."""
    calls: list[bool] = []
    real = _accretion._Builder.fallback_room

    def fallback_room(self, hidden: bool) -> None:
        calls.append(hidden)
        real(self, hidden)

    monkeypatch.setattr(_accretion._Builder, "fallback_room", fallback_room)
    return calls


def test_the_room_count_is_exact_with_growth_forced_onto_the_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """With every growth attempt failing, the fallback places every room that isn't hidden."""
    monkeypatch.setattr(_accretion._Builder, "attempt", lambda self: _accretion._FAIL)
    calls = spy_on_fallback(monkeypatch)
    for settings in (SMALL, LARGE, SETTINGS_CASES["densest"], SETTINGS_CASES["smallest grid"]):
        for seed in range(2):
            calls.clear()
            generated = generate_level(settings, stream=stream(seed))
            check_level(generated, settings)
            hidden = generated.hidden_room_ids
            assert calls.count(False) == settings.room_count - len(hidden)
            sizes = [len(a.cells) for a in generated.level.areas if a.id not in hidden]
            assert sizes == [4] * len(sizes)


def test_the_growth_fallback_digs_a_corridor_to_a_distant_tile(monkeypatch: pytest.MonkeyPatch) -> None:
    """With every tile near the arrival passage marked touched, each fallback room needs a corridor dug to it."""
    real_arrival = _accretion._Builder.place_arrival

    def place_arrival(self, arrival: str) -> None:
        real_arrival(self, arrival)
        floor = [(x, y) for y in range(self.h) for x in range(self.w) if self.grid[y][x] != _accretion._ROCK]
        for ty in range(self.tiles_h):
            for tx in range(self.tiles_w):
                near = any(abs(2 * tx - x) <= 4 and abs(2 * ty - y) <= 4 for x, y in floor)
                if self.tile_rock[ty][tx] == 4 and near:
                    self.tile_rock[ty][tx] = 3
                    self.untouched -= 1

    digs: list[int] = []
    real_candidates = _accretion._Builder.fallback_candidates

    def fallback_candidates(self, limit: int):
        found = real_candidates(self, limit)
        digs.append(len(found[0][1]))
        return found

    monkeypatch.setattr(_accretion._Builder, "place_arrival", place_arrival)
    monkeypatch.setattr(_accretion._Builder, "attempt", lambda self: _accretion._FAIL)
    monkeypatch.setattr(_accretion._Builder, "fallback_candidates", fallback_candidates)
    for seed in range(3):
        for arrival in ("edge", "anywhere"):
            digs.clear()
            generated = generate_level(SMALL, stream=stream(seed), arrival=arrival)
            check_level(generated, SMALL)
            assert digs[0] > 0


def test_the_room_count_is_exact_with_hidden_rooms_forced_onto_the_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """With every hidden-room try failing, the fallback places each hidden room behind its secret door."""
    real = _accretion._Builder.sampled_pick

    def no_site_for_hidden_rooms(self, want, k, far):
        if len(self.rooms) >= self.growth_target:
            return None
        return real(self, want, k, far)

    monkeypatch.setattr(_accretion._Builder, "sampled_pick", no_site_for_hidden_rooms)
    calls = spy_on_fallback(monkeypatch)
    for settings in (SETTINGS_CASES["most hidden rooms, densest"], SETTINGS_CASES["most hidden rooms"]):
        for seed in range(2):
            calls.clear()
            generated = generate_level(settings, stream=stream(seed))
            check_level(generated, settings)
            assert calls == [True] * settings.hidden_rooms
            assert len(generated.hidden_room_ids) == settings.hidden_rooms


def test_a_hidden_room_with_nowhere_to_go_becomes_an_ordinary_room(monkeypatch: pytest.MonkeyPatch) -> None:
    """When no untouched tile would stay within reach, the fallback places an ordinary room and reports fewer."""
    monkeypatch.setattr(_accretion._Builder, "reachable_tiles", lambda self, blocked, extra=None: -1)
    calls = spy_on_fallback(monkeypatch)
    settings = LayoutSettings(hidden_rooms=3)
    for seed in range(2):
        calls.clear()
        generated = generate_level(settings, stream=stream(seed))
        assert calls == [True, True, True]
        assert generated.hidden_room_ids == ()
        check_level(generated, settings)


def test_generate_dungeon_lays_out_each_level_as_generate_level_does() -> None:
    settings = MEDIUM
    keys = ["generation_layout:3", "generation_layout:4", "generation_layout:5"]
    generated = generate_dungeon(
        settings, dungeon_id="deep", streams=[stream(9, k) for k in keys], top_level=3, name="Deep"
    )
    dungeon = generated.dungeon
    assert (dungeon.id, dungeon.name) == ("deep", "Deep")
    validate_adventure(wrap(dungeon), *CATALOGS)
    alone = [
        generate_level(settings, stream=stream(9, key), number=3 + i, arrival="edge" if i == 0 else "anywhere")
        for i, key in enumerate(keys)
    ]
    assert generated.hidden_room_ids == tuple(level.hidden_room_ids for level in alone)
    assert [level.number for level in dungeon.levels] == [3, 4, 5]
    for i, (level, single) in enumerate(zip(dungeon.levels, alone, strict=True)):
        number = 3 + i
        assert level.edges == single.level.edges
        assert [a.cells for a in level.areas] == [a.cells for a in single.level.areas]
        assert [a.name for a in level.areas] == [f"{number}-{a.name}" for a in single.level.areas]
        assert [a.id for a in level.areas] == [a.id for a in single.level.areas]
        assert level.entrance == (single.level.entrance if i == 0 else None)
        kinds = [t.kind for t in level.transitions]
        assert kinds == (["stairs_up"] if i else []) + (["stairs_down"] if i < 2 else [])
        for transition in level.transitions:
            assert transition.to_dungeon_id == "deep"
            if transition.kind == "stairs_down":
                below = alone[i + 1]
                assert transition.position == single.stairs_down
                assert transition.to_level_number == number + 1
                assert transition.to_position == below.level.entrance
                landing, facing = below.level.entrance, transition.to_facing
            else:
                above = alone[i - 1]
                assert transition.position == single.level.entrance
                assert transition.to_level_number == number - 1
                assert transition.to_position == above.stairs_down
                landing, facing = above.stairs_down, transition.to_facing
            target = alone[transition.to_level_number - 3].level
            first = next(
                d
                for d in DIRECTIONS
                if target.in_bounds(step(landing, d)) and target.edge(landing, d).kind is not EdgeKind.WALL
            )
            assert facing == first


def test_a_one_level_dungeon_keeps_plain_room_names() -> None:
    generated = generate_dungeon(SMALL, dungeon_id="d", streams=[stream(2)])
    (level,) = generated.dungeon.levels
    assert level == generate_level(SMALL, stream=stream(2)).level
    assert level.transitions == ()


def test_the_same_arguments_give_the_same_dungeon() -> None:
    def make():
        return generate_dungeon(LARGE, dungeon_id="d", streams=[stream(5, f"k{n}") for n in range(3)], top_level=2)

    first, second = make(), make()
    assert first == second
    assert first.model_dump_json() == second.model_dump_json()


@pytest.mark.parametrize(
    ("update", "message"),
    [
        ({"width": 11}, "width"),
        ({"height": 101}, "height"),
        ({"room_count": 0}, "room_count"),
        ({"room_count": True}, "room_count"),
        ({"width": 30.0}, "width"),
        ({"room_count": 26}, "36 cells per room"),
        ({"hidden_rooms": 4}, "hidden_rooms"),
        ({"hidden_rooms": -1}, "hidden_rooms"),
        ({"loops": 14}, "loops"),
        ({"loop_min_path": 3}, "loop_min_path"),
        ({"loop_min_path": 901}, "loop_min_path"),
        ({"wings": 5}, "wings"),
        ({"dead_end_passages": 9}, "dead_end_passages"),
        ({"alcoves": 14}, "alcoves"),
        ({"stuck_door_chance_pct": 101}, "stuck_door_chance_pct"),
        ({"stuck_door_between_rooms_chance_pct": -1}, "stuck_door_between_rooms_chance_pct"),
        ({"locked_door_chance_pct": 60, "secret_door_chance_pct": 41}, "add up to more than 100"),
        ({"style": "lattice"}, "style"),
        ({"rooms": 13}, "rooms"),
    ],
)
def test_settings_refuse_what_cannot_be_laid_out(update: dict, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        LayoutSettings(**update)


def test_settings_are_frozen() -> None:
    with pytest.raises(ValidationError):
        SMALL.room_count = 3  # type: ignore[misc]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"number": 0},
        {"number": True},
        {"number": 1.0},
        {"arrival": "middle"},
        {"settings": {"room_count": 3}},
    ],
)
def test_a_refused_level_draws_nothing(kwargs: dict) -> None:
    source = stream(1)
    before = source.export_state()
    arguments = {"settings": SMALL, "stream": source, **kwargs}
    with pytest.raises(ValueError):
        generate_level(**arguments)
    assert source.export_state() == before


@pytest.mark.parametrize(
    "kwargs",
    [
        {"dungeon_id": ""},
        {"top_level": 0},
        {"top_level": False},
        {"streams": []},
        {"streams": "same"},
        {"settings": None},
    ],
)
def test_a_refused_dungeon_draws_nothing(kwargs: dict) -> None:
    first, second = stream(1, "a"), stream(1, "b")
    before = (first.export_state(), second.export_state())
    arguments = {"settings": SMALL, "dungeon_id": "d", "streams": [first, second], **kwargs}
    if arguments["streams"] == "same":
        arguments["streams"] = [first, second, first]
    with pytest.raises(ValueError):
        generate_dungeon(**arguments)
    assert (first.export_state(), second.export_state()) == before

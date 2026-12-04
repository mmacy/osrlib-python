"""The accretion layout behind `osrlib.crawl.generation.generate_level`.

The procedure runs in the stages the adaptations register lists under "Generated levels: the accretion
layout", and the method names here follow the stage names. The public module checks every argument
before it builds a `_Builder`, so nothing here validates its input.

Directions are the integers 0 to 3 for north, east, south, and west. An edge is stored under the key
`(x, y, side)` of the cell whose north (0) or west (3) side it is, which is the key cell of
`osrlib.crawl.dungeon.edge_key`. Sorting keys by `(y, x, side)` gives the order of `LevelSpec.edges`.
"""

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from osrlib.core.rng import RngStream
from osrlib.crawl.dungeon import AreaSpec, Direction, DoorSpec, Edge, EdgeKind, LevelSpec, Position, edge_key

__all__ = []

_DX = (0, 1, 0, -1)
_DY = (-1, 0, 1, 0)
_DIRECTIONS = (Direction.NORTH, Direction.EAST, Direction.SOUTH, Direction.WEST)

_ROCK = 0
_CORRIDOR = -1

# Connection kinds. A growth door can only be stuck, a loop door can also be locked or secret, and a
# hidden room's door is secret and nothing else.
_OPEN = 0
_DOOR = 1
_LOOP_DOOR = 2
_HIDDEN_DOOR = 3

_FAIL = -1
"""What a piece returns when it places nothing. A piece that succeeds returns the id of the last room
it placed, or 0 when it placed a dead-end passage and no room."""

_MIN_ROOM_CELLS = 4

_WING_BLOCK = {3: (5, 7), 4: (6, 8), 5: (7, 9), 6: (8, 10)}

type _Key = tuple[int, int, int]
type _Cell = tuple[int, int]
type _Site = tuple[int, int, int, int]
"""A site: the floor cell's `x` and `y`, the side `d`, and the cell's kind, a room id or `_CORRIDOR`."""


def _key(x: int, y: int, d: int) -> _Key:
    if d == 2:
        return (x, y + 1, 0)
    if d == 1:
        return (x + 1, y, 3)
    return (x, y, d)


def _key_order(key: _Key) -> tuple[int, int, int]:
    return (key[1], key[0], key[2])


@dataclass(frozen=True)
class _Plan:
    """Layout settings with every default worked out, except `dead_end_passages`, which can stay `None`."""

    width: int
    height: int
    room_count: int
    hidden_rooms: int
    loops: int
    loop_min_path: int
    wings: int
    dead_end_passages: int | None
    alcoves: int
    stuck_pct: int
    stuck_between_rooms_pct: int
    locked_pct: int
    secret_pct: int


@dataclass
class _Room:
    cells: list[_Cell]
    hidden: bool
    exits: int = 0
    first_cell: _Cell = field(init=False)

    def __post_init__(self) -> None:
        self.cells.sort(key=lambda c: (c[1], c[0]))
        self.first_cell = self.cells[0]


@dataclass(frozen=True)
class _LaidOut:
    """What `_lay_out` returns: the level, the stairs cell, and the ids of the hidden rooms in number order."""

    level: LevelSpec
    stairs_down: Position
    hidden_room_ids: tuple[str, ...]
    arrival: Position


def _lay_out(plan: _Plan, stream: RngStream, number: int, arrival: str) -> _LaidOut:
    """Lay out one level from checked settings. Every draw comes from `stream`."""
    return _Builder(plan, stream).build(number, arrival)


class _Builder:
    def __init__(self, plan: _Plan, stream: RngStream) -> None:
        self.p = plan
        self.stream = stream
        self.w = plan.width
        self.h = plan.height
        self.n = plan.room_count
        self.growth_target = plan.room_count - plan.hidden_rooms
        self.grid = [[_ROCK] * self.w for _ in range(self.h)]
        self.degree = [[0] * self.w for _ in range(self.h)]
        self.conn: dict[_Key, int] = {}
        self.doors: dict[_Key, DoorSpec] = {}
        self.rooms: list[_Room] = []
        self.tiles_w = self.w // 2
        self.tiles_h = self.h // 2
        self.tile_rock = [[4] * self.tiles_w for _ in range(self.tiles_h)]
        self.untouched = self.tiles_w * self.tiles_h
        self.sites: list[_Site] = []
        self.sat: list[list[int]] = []
        self.dirty = True
        self.arrival: _Cell = (0, 0)
        self.stairs: _Cell = (0, 0)
        self.halls = 0
        self.rows = 0
        self.wings_made = 0
        self.wing_tries = 0
        self.streak = 0
        self.dead_ends = 0
        self.suite_anchor = 0
        self.suite_left = 0
        area = self.w * self.h
        self.grow_pct = max(0, min(60, (area - 40 * self.n) * 3 // (2 * self.n)))
        self.spine_target = max(2, 3 * self.n // 10)
        self.hall_cap = max(1, self.n // 9)
        self.row_cap = max(1, self.n // 10)
        self.dead_end_cap = max(1, self.n // 6)

    # Draws.

    def rb(self, n: int) -> int:
        return self.stream.randbelow(n)

    def pct(self, p: int) -> bool:
        return self.stream.randbelow(100) < p

    def coin(self) -> bool:
        return self.stream.randbelow(2) == 1

    def shuffle[T](self, items: list[T]) -> None:
        for i in range(len(items) - 1):
            j = i + self.rb(len(items) - i)
            items[i], items[j] = items[j], items[i]

    # The grid.

    def on_grid(self, x: int, y: int) -> bool:
        return 0 <= x < self.w and 0 <= y < self.h

    def is_rock(self, x: int, y: int) -> bool:
        return 0 <= x < self.w and 0 <= y < self.h and self.grid[y][x] == _ROCK

    def is_hidden(self, kind: int) -> bool:
        return kind > 0 and self.rooms[kind - 1].hidden

    def claim(self, x: int, y: int, kind: int) -> None:
        self.grid[y][x] = kind
        tx, ty = x >> 1, y >> 1
        if tx < self.tiles_w and ty < self.tiles_h:
            if self.tile_rock[ty][tx] == 4:
                self.untouched -= 1
            self.tile_rock[ty][tx] -= 1
        self.dirty = True

    def connect(self, x: int, y: int, d: int, kind: int) -> None:
        self.conn[_key(x, y, d)] = kind
        nx, ny = x + _DX[d], y + _DY[d]
        self.degree[y][x] += 1
        self.degree[ny][nx] += 1
        a, b = self.grid[y][x], self.grid[ny][nx]
        if a != b:
            if a > 0:
                self.rooms[a - 1].exits += 1
            if b > 0:
                self.rooms[b - 1].exits += 1

    def connected(self, x: int, y: int, d: int) -> bool:
        return _key(x, y, d) in self.conn

    def is_junction(self, x: int, y: int) -> bool:
        return self.grid[y][x] == _CORRIDOR and self.degree[y][x] >= 3

    def exit_limit(self, room_id: int) -> int:
        size = len(self.rooms[room_id - 1].cells)
        if size <= 9:
            return 3
        if size <= 25:
            return 4
        return 6

    def below_limit(self, room_id: int) -> bool:
        return self.rooms[room_id - 1].exits < self.exit_limit(room_id)

    def owed(self) -> int:
        return self.n - len(self.rooms)

    def tiles_touched(self, cells: list[_Cell]) -> int:
        hit: set[_Cell] = set()
        for x, y in cells:
            tx, ty = x >> 1, y >> 1
            if tx < self.tiles_w and ty < self.tiles_h and self.tile_rock[ty][tx] == 4:
                hit.add((tx, ty))
        return len(hit)

    def tile_rule(self, cells: list[_Cell], rooms_placed: int) -> bool:
        return self.untouched - self.tiles_touched(cells) >= self.owed() - rooms_placed

    def refresh(self) -> None:
        if not self.dirty:
            return
        w, h, grid = self.w, self.h, self.grid
        sat = [[0] * (w + 1) for _ in range(h + 1)]
        for y in range(h):
            row = grid[y]
            above = sat[y]
            here = sat[y + 1]
            run = 0
            for x in range(w):
                if row[x] == _ROCK:
                    run += 1
                here[x + 1] = above[x + 1] + run
        self.sat = sat
        sites: list[_Site] = []
        for y in range(h):
            row = grid[y]
            for x in range(w):
                kind = row[x]
                if kind == _ROCK or self.is_hidden(kind):
                    continue
                for d in range(4):
                    nx, ny = x + _DX[d], y + _DY[d]
                    if 0 <= nx < w and 0 <= ny < h and grid[ny][nx] == _ROCK:
                        sites.append((x, y, d, kind))
        self.sites = sites
        self.dirty = False

    def rock_in(self, x0: int, y0: int, x1: int, y1: int) -> int:
        """Count the rock cells in the inclusive rectangle, clipped to the grid."""
        x0, y0 = max(x0, 0), max(y0, 0)
        x1, y1 = min(x1, self.w - 1), min(y1, self.h - 1)
        if x1 < x0 or y1 < y0:
            return 0
        s = self.sat
        return s[y1 + 1][x1 + 1] - s[y0][x1 + 1] - s[y1 + 1][x0] + s[y0][x0]

    def open_ahead(self, x: int, y: int, d: int) -> int:
        if d == 0:
            return self.rock_in(x - 3, y - 7, x + 3, y - 1)
        if d == 2:
            return self.rock_in(x - 3, y + 1, x + 3, y + 7)
        if d == 1:
            return self.rock_in(x + 1, y - 3, x + 7, y + 3)
        return self.rock_in(x - 7, y - 3, x - 1, y + 3)

    def far_rock(self, x: int, y: int, d: int, r: int, half: int) -> int:
        cx, cy = x + _DX[d] * r, y + _DY[d] * r
        return self.rock_in(cx - half, cy - half, cx + half, cy + half)

    # Choosing a site.

    def eligible(self, site: _Site, want: str | int | None) -> bool:
        x, y, _, kind = site
        if want == "room" and kind <= 0:
            return False
        if want == "corridor" and kind != _CORRIDOR:
            return False
        if isinstance(want, int) and kind != want:
            return False
        if kind > 0:
            return self.below_limit(kind)
        return self.degree[y][x] < 3

    def frontier_pick(self, want: str | None, top: int, r: int = 8, half: int = 6) -> _Site | None:
        self.refresh()
        scored: list[tuple[int, int]] = []
        for i, site in enumerate(self.sites):
            if not self.eligible(site, want):
                continue
            x, y, d, _ = site
            near = self.open_ahead(x, y, d)
            if near < 12:
                continue
            scored.append((-(near + self.far_rock(x, y, d, r, half)), i))
        if not scored:
            return None
        scored.sort()
        return self.sites[scored[self.rb(min(top, len(scored)))][1]]

    def sampled_pick(self, want: str | int | None, k: int, far: int) -> _Site | None:
        self.refresh()
        sites = self.sites
        if not sites:
            return None
        best: _Site | None = None
        best_score = -1
        found = 0
        for _ in range(4 * k):
            site = sites[self.rb(len(sites))]
            if not self.eligible(site, want):
                continue
            x, y, d, _ = site
            score = self.open_ahead(x, y, d) + self.rb(14)
            if far:
                score += far * self.far_rock(x, y, d, 8, 6) // 4
            if score > best_score:
                best, best_score = site, score
            found += 1
            if found >= k:
                break
        return best

    # Carving.

    def carve_corridor(self, path: list[_Cell], anchor: tuple[int, int, int], first_kind: int) -> None:
        for x, y in path:
            self.claim(x, y, _CORRIDOR)
        ax, ay, ad = anchor
        self.connect(ax, ay, ad, first_kind)
        for (px, py), (x, y) in zip(path, path[1:], strict=False):
            d = _DX.index(x - px) if x != px else _DY.index(y - py)
            self.connect(px, py, d, _OPEN)

    def carve_room(self, cells: list[_Cell], anchor: tuple[int, int, int], kind: int, hidden: bool = False) -> int:
        room = _Room(list(cells), hidden)
        self.rooms.append(room)
        room_id = len(self.rooms)
        for x, y in room.cells:
            self.claim(x, y, room_id)
        inside = set(room.cells)
        for x, y in room.cells:
            if (x + 1, y) in inside:
                self.connect(x, y, 1, _OPEN)
            if (x, y + 1) in inside:
                self.connect(x, y, 2, _OPEN)
        ax, ay, ad = anchor
        self.connect(ax, ay, ad, kind)
        return room_id

    # Corridor rules.

    def corridor_ok(self, x: int, y: int, prev: _Cell, path: list[_Cell]) -> bool:
        if not self.is_rock(x, y):
            return False
        for d in range(4):
            ax, ay = x + _DX[d], y + _DY[d]
            if (ax, ay) == prev:
                continue
            if (ax, ay) in path:
                return False
            if self.on_grid(ax, ay) and self.grid[ay][ax] == _CORRIDOR:
                return False
        return True

    def crowded(self, x: int, y: int, d: int) -> bool:
        for side in ((d + 1) % 4, (d + 3) % 4):
            ax, ay = x + 2 * _DX[side], y + 2 * _DY[side]
            if self.on_grid(ax, ay) and self.grid[ay][ax] == _CORRIDOR:
                return True
        return False

    def run(self, x: int, y: int, d: int, length: int, path: list[_Cell]) -> int:
        """Extend `path` straight from `(x, y)` toward `d` by up to `length` cells, and return how many it added."""
        added = 0
        prev = (x, y)
        for _ in range(length):
            nx, ny = prev[0] + _DX[d], prev[1] + _DY[d]
            if not self.corridor_ok(nx, ny, prev, path) or self.crowded(nx, ny, d):
                break
            path.append((nx, ny))
            prev = (nx, ny)
            added += 1
        return added

    def hugs(self, path: list[_Cell], start: _Cell) -> int:
        count = 0
        for i, (x, y) in enumerate(path):
            prev = path[i - 1] if i else start
            for d in range(4):
                ax, ay = x + _DX[d], y + _DY[d]
                if (ax, ay) != prev and self.on_grid(ax, ay) and self.grid[ay][ax] > 0:
                    count += 1
                    break
        return count

    def lonely_run(self, x: int, y: int, d: int, length: int) -> list[_Cell]:
        """Cells of a straight run with rock on every side but the cell before each."""
        path: list[_Cell] = []
        self.run(x, y, d, length, path)
        kept: list[_Cell] = []
        prev = (x, y)
        for cx, cy in path:
            for e in range(4):
                ax, ay = cx + _DX[e], cy + _DY[e]
                if (ax, ay) != prev and self.on_grid(ax, ay) and self.grid[ay][ax] != _ROCK:
                    return kept
            kept.append((cx, cy))
            prev = (cx, cy)
        return kept

    # Rooms.

    def room_size(self, suite: bool = False) -> tuple[int, int, bool]:
        """Draw a room's width and height, and whether it is a hall."""
        roll = self.rb(70) if suite else self.rb(100)
        if roll < 10:
            return 2, 2, False
        if roll < 68:
            w, h = 2 + self.rb(4), 2 + self.rb(4)
            if w * h < 6:
                if self.coin():
                    w = 3
                else:
                    h = 3
            w, h = self.grow(w, h)
            return w, h, False
        if roll <= 90 or self.halls >= self.hall_cap:
            w, h = 4 + self.rb(3), 4 + self.rb(4)
            if self.coin():
                w, h = h, w
            w, h = self.grow(w, h)
            return w, h, False
        w, h = 6 + self.rb(3), 7 + self.rb(4)
        if self.coin():
            w, h = h, w
        return w, h, True

    def grow(self, w: int, h: int) -> tuple[int, int]:
        if self.pct(self.grow_pct):
            if self.coin():
                return w + 1, h
            return w, h + 1
        return w, h

    def place_rect(self, site: tuple[int, int, int], w: int, h: int, blocked: set[_Cell] | None) -> _Cell | None:
        """Return the northwest corner of a `w` by `h` rectangle of rock whose near side holds the site's front cell."""
        x, y, d = site
        fx, fy = x + _DX[d], y + _DY[d]
        if not self.is_rock(fx, fy):
            return None
        self.refresh()
        offsets = list(range(w if d in (0, 2) else h))
        self.shuffle(offsets)
        for off in offsets:
            if d == 1:
                x0, y0 = fx, fy - off
            elif d == 3:
                x0, y0 = fx - w + 1, fy - off
            elif d == 2:
                x0, y0 = fx - off, fy
            else:
                x0, y0 = fx - off, fy - h + 1
            if x0 < 0 or y0 < 0 or x0 + w > self.w or y0 + h > self.h:
                continue
            if self.rock_in(x0, y0, x0 + w - 1, y0 + h - 1) != w * h:
                continue
            if blocked and any((cx, cy) in blocked for cy in range(y0, y0 + h) for cx in range(x0, x0 + w)):
                continue
            return x0, y0
        return None

    def fit_room(
        self,
        site: tuple[int, int, int],
        w: int,
        h: int,
        blocked: set[_Cell] | None = None,
        shaped: bool = True,
    ) -> list[_Cell] | None:
        for _ in range(8):
            corner = self.place_rect(site, w, h, blocked)
            if corner is not None:
                x0, y0 = corner
                cells = [(cx, cy) for cy in range(y0, y0 + h) for cx in range(x0, x0 + w)]
                if not shaped:
                    return cells
                front = (site[0] + _DX[site[2]], site[1] + _DY[site[2]])
                return self.shape(cells, x0, y0, w, h, front, blocked)
            if w <= 2 and h <= 2:
                return None
            if w > h or (w == h and self.coin()):
                w -= 1
            else:
                h -= 1
        return None

    def shape(
        self,
        cells: list[_Cell],
        x0: int,
        y0: int,
        w: int,
        h: int,
        front: _Cell,
        blocked: set[_Cell] | None,
    ) -> list[_Cell]:
        if w >= 3 and h >= 3 and self.pct(42):
            corners = [0, 1, 2, 3]
            self.shuffle(corners)
            cuts = 2 if w >= 4 and h >= 4 and self.pct(30) else 1
            gone: set[_Cell] = set()
            for corner in corners[:cuts]:
                cw = 1 + self.rb(max(1, w // 2))
                ch = 1 + self.rb(max(1, h // 2))
                cx0 = x0 if corner in (0, 3) else x0 + w - cw
                cy0 = y0 if corner in (0, 1) else y0 + h - ch
                cut = {(cx, cy) for cy in range(cy0, cy0 + ch) for cx in range(cx0, cx0 + cw)}
                if front not in cut:
                    gone |= cut
            if gone:
                kept = [c for c in cells if c not in gone]
                if _one_piece(kept):
                    return kept
        elif w * h >= 6 and self.pct(16):
            side = self.rb(4)
            length = 1 + self.rb(2)
            if side in (0, 2):
                bx = x0 + self.rb(w - length + 1)
                by = y0 - 1 if side == 0 else y0 + h
                extra = [(bx + i, by) for i in range(length)]
            else:
                by = y0 + self.rb(h - length + 1)
                bx = x0 - 1 if side == 3 else x0 + w
                extra = [(bx, by + i) for i in range(length)]
            if all(self.is_rock(ex, ey) and not (blocked and (ex, ey) in blocked) for ex, ey in extra):
                return cells + extra
        return cells

    # Stage 1: arrival.

    def place_arrival(self, arrival: str) -> None:
        w, h = self.w, self.h
        if arrival == "edge":
            side = self.rb(4)
            depth = self.rb(3)
            if side in (0, 2):
                x = 3 + self.rb(w - 6)
                y = depth if side == 0 else h - 1 - depth
            else:
                y = 3 + self.rb(h - 6)
                x = depth if side == 3 else w - 1 - depth
            inward = (side + 2) % 4
        else:
            x = 4 + self.rb(w - 8)
            y = 4 + self.rb(h - 8)
            inward = self.rb(4)
        self.arrival = (x, y)
        self.claim(x, y, _CORRIDOR)
        path: list[_Cell] = []
        self.run(x, y, inward, 1 + self.rb(3), path)
        self.carve_corridor(path, (x, y, inward), _OPEN)

    # Stage 2: growth.

    def piece_room(self, site: _Site | None, suite: bool = False) -> int:
        if site is None:
            return _FAIL
        w, h, hall = self.room_size(suite)
        cells = self.fit_room(site[:3], w, h)
        if cells is None or not self.tile_rule(cells, 1):
            return _FAIL
        x, y, d, kind = site
        join = _DOOR
        if kind == _CORRIDOR and self.degree[y][x] == 1 and self.connected(x, y, (d + 2) % 4) and self.pct(25):
            join = _OPEN
        room_id = self.carve_room(cells, (x, y, d), join)
        if hall:
            self.halls += 1
        return room_id

    def piece_passage(self, site: _Site | None, spine: bool = False) -> int:
        if site is None:
            return _FAIL
        x, y, d, kind = site
        path: list[_Cell] = []
        first_leg = self.run(x, y, d, (3 + self.rb(5)) if spine else (2 + self.rb(5)), path)
        if first_leg < 2:
            return _FAIL
        end_dir = d
        if self.pct(50):
            turn = (d + 1) % 4 if self.coin() else (d + 3) % 4
            ex, ey = path[-1]
            if self.run(ex, ey, turn, 2 + self.rb(5), path) >= 2:
                end_dir = turn
            else:
                del path[first_leg:]
        if self.hugs(path, (x, y)) > 3:
            return _FAIL
        ex, ey = path[-1]
        blocked = set(path)
        w, h, hall = self.room_size()
        right, left = (end_dir + 1) % 4, (end_dir + 3) % 4
        if self.pct(30):
            first = right if self.coin() else left
            order = [first, end_dir, left if first == right else right]
        else:
            order = [end_dir, right, left]
        first_kind = _DOOR if kind > 0 else _OPEN
        for side in order:
            cells = self.fit_room((ex, ey, side), w, h, blocked)
            if cells is not None and self.tile_rule(cells + path, 1):
                self.carve_corridor(path, (x, y, d), first_kind)
                join = _OPEN if side == end_dir and self.pct(15) else _DOOR
                room_id = self.carve_room(cells, (ex, ey, side), join)
                if hall:
                    self.halls += 1
                return room_id
        if self.dead_ends < self.dead_end_cap and len(path) <= 4 and self.tile_rule(path, 0) and self.pct(40):
            self.carve_corridor(path, (x, y, d), first_kind)
            self.dead_ends += 1
            return 0
        return _FAIL

    def piece_row(self) -> int:
        owed = self.growth_target - len(self.rooms)
        if owed < 2:
            return _FAIL
        site = self.sampled_pick("corridor", 6, 0)
        if site is None:
            return _FAIL
        x, y, d, _ = site
        along = (d + 1) % 4 if self.coin() else (d + 3) % 4
        w = 2 + self.rb(2)
        depth = 2 + self.rb(2)
        door_offset = self.rb(w)
        count = min(owed, 2 + self.rb(3))
        plans: list[tuple[list[_Cell], tuple[int, int, int]]] = []
        for i in range(count):
            cells: list[_Cell] = []
            fits = True
            for j in range(w):
                bx, by = x + _DX[along] * (i * w + j), y + _DY[along] * (i * w + j)
                if not self.on_grid(bx, by) or self.grid[by][bx] != _CORRIDOR:
                    fits = False
                    break
                for t in range(1, depth + 1):
                    cx, cy = bx + _DX[d] * t, by + _DY[d] * t
                    if not self.is_rock(cx, cy):
                        fits = False
                        break
                    cells.append((cx, cy))
                if not fits:
                    break
            if not fits:
                break
            door = (x + _DX[along] * (i * w + door_offset), y + _DY[along] * (i * w + door_offset), d)
            if self.degree[door[1]][door[0]] >= 3:
                break
            plans.append((cells, door))
        if len(plans) < 2:
            return _FAIL
        if not self.tile_rule([c for cells, _ in plans for c in cells], len(plans)):
            return _FAIL
        room_id = 0
        for cells, door in plans:
            room_id = self.carve_room(cells, door, _DOOR)
        self.rows += 1
        return room_id

    def piece_wing(self) -> int:
        owed = self.growth_target - len(self.rooms)
        count = min(owed, 3 + self.rb(4))
        lo, hi = _WING_BLOCK[count]
        w = lo + self.rb(hi - lo + 1)
        h = lo + self.rb(hi - lo + 1)
        site = self.frontier_pick("corridor" if self.pct(50) else None, top=6 + self.wing_tries)
        if site is None:
            return _FAIL
        corner = self.place_rect(site[:3], w, h, None)
        if corner is None:
            return _FAIL
        local = self.wing_three(w, h) if count == 3 else self.wing_pinwheel(w, h, count)
        if local is None:
            return _FAIL
        x0, y0 = corner
        rooms = [sorted(((x0 + x, y0 + y) for x, y in r), key=lambda c: (c[1], c[0])) for r in local]
        owner: dict[_Cell, int] = {}
        for i, cells in enumerate(rooms):
            if len(cells) < _MIN_ROOM_CELLS:
                return _FAIL
            for cell in cells:
                owner[cell] = i
        front = (site[0] + _DX[site[2]], site[1] + _DY[site[2]])
        if front not in owner:
            return _FAIL
        if not self.tile_rule([c for cells in rooms for c in cells], len(rooms)):
            return _FAIL
        # The rooms that share a wall with each room, and the shared edges, in scan order.
        neighbours: list[list[tuple[int, list[tuple[int, int, int]]]]] = [[] for _ in rooms]
        for i, cells in enumerate(rooms):
            index: dict[int, int] = {}
            for x, y in cells:
                for d in range(4):
                    j = owner.get((x + _DX[d], y + _DY[d]))
                    if j is None or j == i:
                        continue
                    if j not in index:
                        index[j] = len(neighbours[i])
                        neighbours[i].append((j, []))
                    neighbours[i][index[j]][1].append((x, y, d))
        entry = owner[front]
        ids = {entry: self.carve_room(rooms[entry], site[:3], _DOOR)}
        last = ids[entry]
        queue = [entry]
        while queue:
            i = queue.pop(self.rb(len(queue)))
            links = list(neighbours[i])
            self.shuffle(links)
            for j, shared in links:
                if j in ids:
                    continue
                x, y, d = shared[self.rb(len(shared))]
                ids[j] = self.carve_room(rooms[j], (x, y, d), _DOOR)
                last = ids[j]
                queue.append(j)
        spare = [
            shared
            for i in range(len(rooms))
            for j, shared in neighbours[i]
            if i < j and not any(self.connected(x, y, d) for x, y, d in shared)
        ]
        if spare and self.pct(60):
            shared = spare[self.rb(len(spare))]
            x, y, d = shared[self.rb(len(shared))]
            self.connect(x, y, d, _LOOP_DOOR)
        self.wings_made += 1
        return last

    def wing_three(self, w: int, h: int) -> list[list[_Cell]] | None:
        across = w >= 6 and (h < 6 or self.coin())
        if across:
            bw = 4 + self.rb(w - 5)
            bh = 2 + self.rb(min(3, h - 3))
        else:
            if h < 6:
                return None
            bh = 4 + self.rb(h - 5)
            bw = 2 + self.rb(min(3, w - 3))
        bx = 0 if self.coin() else w - bw
        by = 0 if self.coin() else h - bh
        if across:
            cut = 2 + self.rb(bw - 3)
            first = [(x, y) for y in range(by, by + bh) for x in range(bx, bx + cut)]
            second = [(x, y) for y in range(by, by + bh) for x in range(bx + cut, bx + bw)]
        else:
            cut = 2 + self.rb(bh - 3)
            first = [(x, y) for y in range(by, by + cut) for x in range(bx, bx + bw)]
            second = [(x, y) for y in range(by + cut, by + bh) for x in range(bx, bx + bw)]
        block = set(first) | set(second)
        wrap = [(x, y) for y in range(h) for x in range(w) if (x, y) not in block]
        return [wrap, first, second]

    def wing_pinwheel(self, w: int, h: int, count: int) -> list[list[_Cell]] | None:
        if w < 6 or h < 6:
            return None
        cw = 2 + self.rb(min(2, w - 5))
        ch = 2 + self.rb(min(2, h - 5))
        a = 2 + self.rb(w - cw - 3)
        c = 2 + self.rb(h - ch - 3)
        b, d = a + cw, c + ch
        arms = [[0, 0, b, c], [b, 0, w, d], [a, d, w, h], [0, c, a, h]]
        if self.pct(55):
            i = self.rb(4)
            cut = 1 + self.rb(2)
            arm = arms[i]
            length = (arm[2] - arm[0]) if i in (0, 2) else (arm[3] - arm[1])
            if length - cut >= 3:
                if i == 0:
                    arm[0] += cut
                elif i == 1:
                    arm[1] += cut
                elif i == 2:
                    arm[2] -= cut
                else:
                    arm[3] -= cut
        split = None
        if count >= 6:
            longest = max(range(4), key=lambda i: (max(arms[i][2] - arms[i][0], arms[i][3] - arms[i][1]), -i))
            ax0, ay0, ax1, ay1 = arms[longest]
            if max(ax1 - ax0, ay1 - ay0) >= 5:
                split = longest
        rooms: list[list[_Cell]] = []
        for i, (x0, y0, x1, y1) in enumerate(arms):
            if i == split:
                if x1 - x0 >= y1 - y0:
                    at = x0 + 2 + self.rb(x1 - x0 - 3)
                    rooms.append([(x, y) for y in range(y0, y1) for x in range(x0, at)])
                    rooms.append([(x, y) for y in range(y0, y1) for x in range(at, x1)])
                else:
                    at = y0 + 2 + self.rb(y1 - y0 - 3)
                    rooms.append([(x, y) for y in range(y0, at) for x in range(x0, x1)])
                    rooms.append([(x, y) for y in range(at, y1) for x in range(x0, x1)])
            else:
                rooms.append([(x, y) for y in range(y0, y1) for x in range(x0, x1)])
        centre = [(x, y) for y in range(c, d) for x in range(a, b)]
        if count == 4:
            rooms[self.rb(len(rooms))].extend(centre)
        else:
            rooms.append(centre)
        if self.coin():
            rooms = [[(w - 1 - x, y) for x, y in r] for r in rooms]
        return rooms

    def attempt(self) -> int:
        """Make one growth attempt, and return what its piece returned."""
        if not self.rooms:
            return self.piece_room(self.sampled_pick("corridor", 6, 0))
        if len(self.rooms) < self.spine_target and self.streak < 12:
            return self.piece_passage(self.frontier_pick(None, top=3 + self.streak, r=10, half=8), spine=True)
        if (
            self.wings_made < self.p.wings
            and self.wing_tries < 30 * self.p.wings
            and self.growth_target - len(self.rooms) >= 3
        ):
            self.wing_tries += 1
            placed = self.piece_wing()
            if placed != _FAIL:
                return placed
        if self.suite_left > 0:
            self.suite_left -= 1
            placed = self.piece_room(self.sampled_pick(self.suite_anchor, 4, 0), suite=True)
            if placed > 0 and self.pct(40):
                self.suite_anchor = placed
            return placed
        if self.rows < self.row_cap and self.pct(10):
            return self.piece_row()
        roll = self.rb(100)
        if roll < 28:
            placed = self.piece_room(self.sampled_pick("room", 6, 1))
        elif roll < 58:
            placed = self.piece_room(self.sampled_pick("corridor", 6, 1))
        elif roll < 88:
            placed = self.piece_passage(self.frontier_pick("room", top=8 + 2 * self.streak))
        else:
            placed = self.piece_passage(self.frontier_pick("corridor", top=8 + 2 * self.streak))
        if placed > 0 and self.pct(40):
            self.suite_anchor = placed
            self.suite_left = 1 + self.rb(2)
        return placed

    def grow_rooms(self) -> None:
        cap = 60 * self.n + 100
        attempts = 0
        while len(self.rooms) < self.growth_target:
            if attempts >= cap or self.streak >= 60:
                self.fallback_room(hidden=False)
                self.streak = 0
                continue
            attempts += 1
            if self.attempt() == _FAIL:
                self.streak += 1
            else:
                self.streak = 0

    # The fallback and stage 4: hidden rooms.

    def reachable_tiles(self, blocked: list[_Cell], extra: list[_Cell] | None = None) -> int:
        """Count the untouched tiles that rock joins to floor outside every hidden room.

        `blocked` cells count as a hidden room about to be placed, and `extra` cells as corridor
        about to be dug.
        """
        w, h, grid = self.w, self.h, self.grid
        blocked_set = set(blocked)
        extra_set = set(extra or ())
        seen: set[_Cell] = set()
        queue: deque[_Cell] = deque()
        for y in range(h):
            for x in range(w):
                if grid[y][x] != _ROCK or (x, y) in blocked_set or (x, y) in extra_set:
                    continue
                for d in range(4):
                    ax, ay = x + _DX[d], y + _DY[d]
                    if not self.on_grid(ax, ay):
                        continue
                    kind = grid[ay][ax]
                    if (ax, ay) in extra_set or (
                        kind != _ROCK and not self.is_hidden(kind) and (ax, ay) not in blocked_set
                    ):
                        seen.add((x, y))
                        queue.append((x, y))
                        break
        while queue:
            x, y = queue.popleft()
            for d in range(4):
                cell = (x + _DX[d], y + _DY[d])
                if cell in seen or cell in blocked_set or cell in extra_set or not self.is_rock(*cell):
                    continue
                seen.add(cell)
                queue.append(cell)
        count = 0
        for ty in range(self.tiles_h):
            for tx in range(self.tiles_w):
                if self.tile_rock[ty][tx] != 4 or (2 * tx, 2 * ty) not in seen:
                    continue
                cells = ((2 * tx, 2 * ty), (2 * tx + 1, 2 * ty), (2 * tx, 2 * ty + 1), (2 * tx + 1, 2 * ty + 1))
                if any(c in blocked_set or c in extra_set for c in cells):
                    continue
                count += 1
        return count

    def fallback_candidates(
        self, limit: int
    ) -> list[tuple[list[_Cell], list[_Cell], tuple[int, int, int], tuple[int, int, int]]]:
        """Return untouched tiles in the order a breadth-first search through rock reaches them.

        Each candidate is the tile's cells, the corridor path to it, the path's anchor on the
        floor, and the side the room joins through. The search draws nothing.
        """
        w, h, grid = self.w, self.h, self.grid
        parent: dict[_Cell, tuple[_Cell | None, tuple[int, int, int] | None]] = {}
        queue: deque[_Cell] = deque()
        for y in range(h):
            for x in range(w):
                if grid[y][x] != _ROCK:
                    continue
                for d in range(4):
                    ax, ay = x + _DX[d], y + _DY[d]
                    if self.on_grid(ax, ay) and grid[ay][ax] != _ROCK and not self.is_hidden(grid[ay][ax]):
                        parent[(x, y)] = (None, (ax, ay, (d + 2) % 4))
                        queue.append((x, y))
                        break
        found: list[tuple[list[_Cell], list[_Cell], tuple[int, int, int], tuple[int, int, int]]] = []
        taken: set[_Cell] = set()
        while queue and len(found) < limit:
            x, y = queue.popleft()
            tx, ty = x >> 1, y >> 1
            if tx < self.tiles_w and ty < self.tiles_h and self.tile_rock[ty][tx] == 4 and (tx, ty) not in taken:
                taken.add((tx, ty))
                cells = [(2 * tx, 2 * ty), (2 * tx + 1, 2 * ty), (2 * tx, 2 * ty + 1), (2 * tx + 1, 2 * ty + 1)]
                path: list[_Cell] = []
                cur = (x, y)
                while True:
                    up, anchor = parent[cur]
                    if up is None:
                        break
                    cur = up
                    path.append(cur)
                path.reverse()
                assert anchor is not None
                if path:
                    lx, ly = path[-1]
                    join = next((lx, ly, d) for d in range(4) if (lx + _DX[d], ly + _DY[d]) == (x, y))
                else:
                    join = anchor
                found.append((cells, path, anchor, join))
            for d in range(4):
                cell = (x + _DX[d], y + _DY[d])
                if cell not in parent and self.is_rock(*cell):
                    parent[cell] = ((x, y), None)
                    queue.append(cell)
        return found

    def fallback_room(self, hidden: bool) -> None:
        candidates = self.fallback_candidates(12 if hidden else 1)
        choice = None
        if hidden:
            for candidate in candidates:
                cells, path, _, _ = candidate
                if self.reachable_tiles(cells, path) >= self.owed() - 1:
                    choice = candidate
                    break
            if choice is None:
                hidden = False
        if choice is None:
            choice = candidates[0]
        cells, path, anchor, join = choice
        if path:
            ax, ay, _ = anchor
            self.carve_corridor(path, anchor, _DOOR if self.grid[ay][ax] > 0 else _OPEN)
        self.carve_room(cells, join, _HIDDEN_DOOR if hidden else _DOOR, hidden=hidden)

    def place_hidden_rooms(self) -> None:
        while len(self.rooms) < self.n:
            placed = False
            for _ in range(40):
                site = self.sampled_pick("room" if self.pct(70) else "corridor", 4, 0)
                if site is None:
                    continue
                cells = self.fit_room(site[:3], 2 + self.rb(2), 2 + self.rb(2), shaped=False)
                if cells is None or self.reachable_tiles(cells) < self.owed() - 1:
                    continue
                self.carve_room(cells, site[:3], _HIDDEN_DOOR, hidden=True)
                placed = True
                break
            if not placed:
                self.fallback_room(hidden=True)

    # Paths.

    def path_lengths(self, start: _Cell, passable: Callable[[_Key, int], bool]) -> dict[_Cell, int]:
        dist = {start: 0}
        queue = deque([start])
        conn = self.conn
        while queue:
            x, y = queue.popleft()
            step = dist[(x, y)] + 1
            for d in range(4):
                key = _key(x, y, d)
                kind = conn.get(key)
                if kind is None or not passable(key, kind):
                    continue
                cell = (x + _DX[d], y + _DY[d])
                if cell not in dist:
                    dist[cell] = step
                    queue.append(cell)
        return dist

    def loop_path(self, a: _Cell, b: _Cell) -> int | None:
        return self.path_lengths(a, lambda _key, kind: kind != _HIDDEN_DOOR).get(b)

    def plain(self, key: _Key, kind: int) -> bool:
        if kind == _OPEN:
            return True
        if kind == _HIDDEN_DOOR:
            return False
        door = self.doors.get(key)
        return door is not None and door.kind == "normal" and not door.locked

    # Stage 5: loops.

    def add_loops(self) -> None:
        want = self.p.loops
        min_path = self.p.loop_min_path
        path_cap = 4 * self.n + 40
        measured_paths = 0
        made = 0
        w, h, grid = self.w, self.h, self.grid
        candidates: list[tuple[int, int, int, list[_Cell], _Cell]] = []
        for y in range(h):
            for x in range(w):
                kind = grid[y][x]
                if kind == _ROCK or self.is_hidden(kind):
                    continue
                for d in (1, 2):
                    path: list[_Cell] = []
                    cx, cy = x, y
                    hit = None
                    for _ in range(8):
                        nx, ny = cx + _DX[d], cy + _DY[d]
                        if not self.on_grid(nx, ny):
                            break
                        if grid[ny][nx] != _ROCK:
                            hit = (nx, ny)
                            break
                        path.append((nx, ny))
                        cx, cy = nx, ny
                    if hit is None or len(path) < 2 or self.is_hidden(grid[hit[1]][hit[0]]):
                        continue
                    candidates.append((x, y, d, path, hit))
        self.shuffle(candidates)
        passage_cap = min(want, max(1, self.n // 5))
        measured = 0
        for x, y, d, path, (hx, hy) in candidates:
            if made >= passage_cap or measured >= 60:
                break
            if not self.passage_clear(path, d):
                continue
            if self.is_junction(x, y) or self.is_junction(hx, hy):
                continue
            if grid[y][x] > 0 and grid[y][x] == grid[hy][hx]:
                continue
            measured += 1
            measured_paths += 1
            length = self.loop_path((x, y), (hx, hy))
            if length is None or length < min_path + 2 + 2 * len(path):
                continue
            start_room = grid[y][x] > 0
            far_room = grid[hy][hx] > 0
            self.carve_corridor(path, (x, y, d), _DOOR if start_room else _OPEN)
            ex, ey = path[-1]
            self.connect(ex, ey, d, _LOOP_DOOR if far_room else _OPEN)
            made += 1
        for x, y, d in self.shared_wall_edges():
            if made >= want or measured_paths >= path_cap:
                break
            nx, ny = x + _DX[d], y + _DY[d]
            if self.is_junction(x, y) or self.is_junction(nx, ny):
                continue
            measured_paths += 1
            length = self.loop_path((x, y), (nx, ny))
            if length is None or length < min_path:
                continue
            self.connect(x, y, d, _LOOP_DOOR)
            made += 1

    def passage_clear(self, path: list[_Cell], d: int) -> bool:
        grid = self.grid
        for cx, cy in path:
            if grid[cy][cx] != _ROCK:
                return False
            for side in ((d + 1) % 4, (d + 3) % 4):
                for far in (1, 2):
                    ax, ay = cx + far * _DX[side], cy + far * _DY[side]
                    if self.on_grid(ax, ay) and grid[ay][ax] == _CORRIDOR:
                        return False
        return True

    def shared_wall_edges(self) -> list[tuple[int, int, int]]:
        """Return one drawn edge of each shared wall with no connection, in the order the pass tries them."""
        w, h, grid = self.w, self.h, self.grid
        walls: dict[tuple[int, int, int], list[tuple[int, int, int]]] = {}
        joined: set[tuple[int, int, int]] = set()
        for y in range(h):
            for x in range(w):
                a = grid[y][x]
                if a == _ROCK or self.is_hidden(a):
                    continue
                for d in (1, 2):
                    nx, ny = x + _DX[d], y + _DY[d]
                    if not self.on_grid(nx, ny):
                        continue
                    b = grid[ny][nx]
                    if b == _ROCK or a == b or self.is_hidden(b):
                        continue
                    if a == _CORRIDOR:
                        pair = (x, y, b)
                    elif b == _CORRIDOR:
                        pair = (nx, ny, a)
                    else:
                        pair = (-1, min(a, b), max(a, b))
                    walls.setdefault(pair, []).append((x, y, d))
                    if self.connected(x, y, d):
                        joined.add(pair)
        edges = [shared[self.rb(len(shared))] for pair, shared in walls.items() if pair not in joined]
        self.shuffle(edges)

        def lonely(edge: tuple[int, int, int]) -> bool:
            x, y, d = edge
            for kind in (grid[y][x], grid[y + _DY[d]][x + _DX[d]]):
                if kind > 0 and self.rooms[kind - 1].exits == 1 and len(self.rooms[kind - 1].cells) >= 6:
                    return True
            return False

        return [e for e in edges if lonely(e)] + [e for e in edges if not lonely(e)]

    # Stage 6: doors.

    def roll_door(self, key: _Key) -> DoorSpec:
        x, y, side = key
        ox, oy = (x, y - 1) if side == 0 else (x - 1, y)
        between_rooms = self.grid[y][x] > 0 and self.grid[oy][ox] > 0
        stuck = self.pct(self.p.stuck_between_rooms_pct if between_rooms else self.p.stuck_pct)
        locked = False
        secret = False
        if self.conn[key] == _LOOP_DOOR:
            roll = self.rb(100)
            if roll < self.p.locked_pct:
                locked = True
            elif roll < self.p.locked_pct + self.p.secret_pct:
                secret = True
                stuck = False
        return DoorSpec(kind="secret" if secret else "normal", stuck=stuck, locked=locked)

    def roll_doors(self) -> None:
        for key in sorted(self.conn, key=_key_order):
            kind = self.conn[key]
            if kind == _HIDDEN_DOOR:
                self.doors[key] = DoorSpec(kind="secret")
            elif kind != _OPEN:
                self.doors[key] = self.roll_door(key)

    def connect_rolled(self, x: int, y: int, d: int, kind: int) -> None:
        """Connect an edge for a stage after the door rolls, and roll it when it is a door."""
        self.connect(x, y, d, kind)
        if kind == _DOOR:
            key = _key(x, y, d)
            self.doors[key] = self.roll_door(key)

    def carve_rolled_corridor(self, path: list[_Cell], anchor: tuple[int, int, int], first_kind: int) -> None:
        for cx, cy in path:
            self.claim(cx, cy, _CORRIDOR)
        ax, ay, ad = anchor
        self.connect_rolled(ax, ay, ad, first_kind)
        for (px, py), (cx, cy) in zip(path, path[1:], strict=False):
            d = _DX.index(cx - px) if cx != px else _DY.index(cy - py)
            self.connect(px, py, d, _OPEN)

    # Stage 7: stairs down.

    def place_stairs(self) -> None:
        grid = self.grid
        dist = self.path_lengths(self.arrival, self.plain)
        best: tuple[int, _Cell, tuple[int, int, int] | None] | None = None
        for y in range(self.h):
            for x in range(self.w):
                kind = grid[y][x]
                if kind == _ROCK or (x, y) == self.arrival or self.is_hidden(kind):
                    continue
                length = dist.get((x, y))
                if length is None:
                    continue
                if kind == _CORRIDOR and self.degree[y][x] == 1 and (best is None or length > best[0]):
                    best = (length, (x, y), None)
                for d in range(4):
                    nx, ny = x + _DX[d], y + _DY[d]
                    if not self.corridor_ok(nx, ny, (x, y), []):
                        continue
                    alone = all(
                        not self.on_grid(nx + _DX[e], ny + _DY[e]) or grid[ny + _DY[e]][nx + _DX[e]] == _ROCK
                        for e in range(4)
                        if e != (d + 2) % 4
                    )
                    score = length + 1 + (2 if alone else 0)
                    if best is None or score > best[0]:
                        best = (score, (nx, ny), (x, y, d))
        if best is None:
            for y in range(self.h):
                for x in range(self.w):
                    length = dist.get((x, y))
                    if grid[y][x] == _CORRIDOR and (x, y) != self.arrival and length is not None:
                        if best is None or length > best[0]:
                            best = (length, (x, y), None)
        assert best is not None
        _, cell, anchor = best
        if anchor is None:
            self.stairs = cell
            return
        x, y, d = anchor
        path = [cell]
        self.run(cell[0], cell[1], d, self.rb(3), path)
        self.carve_rolled_corridor(path, anchor, _DOOR if grid[y][x] > 0 else _OPEN)
        self.stairs = path[-1]

    # Stage 8: dead-end passages and alcoves.

    def add_dead_ends(self) -> None:
        want = self.p.dead_end_passages
        if want is None:
            want = 1 + self.rb(2)
        if want == 0:
            return
        self.refresh()
        corridor_sites: list[_Site] = []
        room_sites: list[_Site] = []
        for site in self.sites:
            x, y, _, kind = site
            if (x, y) == self.arrival or (x, y) == self.stairs:
                continue
            if kind == _CORRIDOR:
                if self.degree[y][x] == 2:
                    corridor_sites.append(site)
            elif self.below_limit(kind):
                room_sites.append(site)
        self.shuffle(corridor_sites)
        self.shuffle(room_sites)
        corridor_sites.reverse()
        room_sites.reverse()
        tries = 0
        while want > 0 and tries < 80 and (corridor_sites or room_sites):
            tries += 1
            if corridor_sites and (not room_sites or self.pct(65)):
                x, y, d, kind = corridor_sites.pop()
            else:
                x, y, d, kind = room_sites.pop()
            if kind == _CORRIDOR and self.degree[y][x] != 2:
                continue
            cells = self.lonely_run(x, y, d, 5)
            if len(cells) < 2:
                continue
            cells = cells[: 2 + self.rb(len(cells) - 1)]
            if len(cells) >= 3 and self.pct(35):
                turn = (d + 1) % 4 if self.coin() else (d + 3) % 4
                tail = self.lonely_run(cells[-1][0], cells[-1][1], turn, 2)
                if tail:
                    cells = cells + tail[: 1 + self.rb(len(tail))]
            self.carve_rolled_corridor(cells, (x, y, d), _DOOR if kind > 0 else _OPEN)
            want -= 1

    def add_alcoves(self) -> None:
        want = self.p.alcoves
        if want == 0:
            return
        self.refresh()
        sites = [site for site in self.sites if site[3] > 0 and self.below_limit(site[3])]
        self.shuffle(sites)
        used: set[int] = set()
        tries = 0
        for x, y, d, kind in sites:
            if want == 0 or tries >= 80:
                break
            if kind in used:
                continue
            tries += 1
            cells = self.lonely_run(x, y, d, 1 + self.rb(2))
            if not cells:
                continue
            self.carve_rolled_corridor(cells, (x, y, d), _OPEN if self.pct(30) else _DOOR)
            used.add(kind)
            want -= 1

    # Output.

    def build(self, number: int, arrival: str) -> _LaidOut:
        self.place_arrival(arrival)
        self.grow_rooms()
        self.place_hidden_rooms()
        self.add_loops()
        self.roll_doors()
        self.place_stairs()
        self.add_dead_ends()
        self.add_alcoves()

        plain_dist = self.path_lengths(self.arrival, self.plain)
        hidden_dist = self.path_lengths(self.arrival, lambda key, kind: kind == _HIDDEN_DOOR or self.plain(key, kind))
        far = self.w * self.h + 1

        def order(dist: dict[_Cell, int], room: _Room) -> tuple[int, int, int]:
            return (min(dist.get(c, far) for c in room.cells), room.first_cell[1], room.first_cell[0])

        shown = sorted((r for r in self.rooms if not r.hidden), key=lambda r: order(plain_dist, r))
        hidden = sorted((r for r in self.rooms if r.hidden), key=lambda r: order(hidden_dist, r))
        areas = tuple(
            AreaSpec(id=str(n), name=str(n), cells=tuple(room.cells))
            for n, room in enumerate([*shown, *hidden], start=1)
        )
        hidden_ids = tuple(str(n) for n in range(len(shown) + 1, len(shown) + len(hidden) + 1))
        edges: dict[str, Edge] = {}
        for key in sorted(self.conn, key=_key_order):
            x, y, side = key
            if self.conn[key] == _OPEN:
                edge = Edge(kind=EdgeKind.OPEN)
            else:
                edge = Edge(kind=EdgeKind.DOOR, door=self.doors[key])
            edges[edge_key((x, y), _DIRECTIONS[side])] = edge
        level = LevelSpec(
            number=number,
            width=self.w,
            height=self.h,
            edges=edges,
            areas=areas,
            entrance=self.arrival,
        )
        return _LaidOut(level=level, stairs_down=self.stairs, hidden_room_ids=hidden_ids, arrival=self.arrival)


def _one_piece(cells: list[_Cell]) -> bool:
    """Return whether the cells number at least a room's minimum and all join edge to edge."""
    if len(cells) < _MIN_ROOM_CELLS:
        return False
    left = set(cells)
    stack = [cells[0]]
    left.discard(cells[0])
    while stack:
        x, y = stack.pop()
        for d in range(4):
            cell = (x + _DX[d], y + _DY[d])
            if cell in left:
                left.discard(cell)
                stack.append(cell)
    return not left

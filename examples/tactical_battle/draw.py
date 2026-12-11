"""Drawing the battlefield as text, from the player view alone.

Everything here reads [`TacticalView`][osrlib.crawl.views.TacticalView] and the
[`EncounterView`][osrlib.crawl.views.EncounterView] it hangs from, so the drawing shows only what the party knows:
the squares it has seen, the monsters it can see, and no monster's hit points.

Each square is two characters wide, with a one-character edge between squares for a wall, a door, or an exit. A row
of horizontal edges is printed only where one of its edges has something on it.
"""

from collections.abc import Iterable

from osrlib.crawl.views import EncounterView, MemberView

Square = tuple[int, int]

# --8<-- [start:handles]
_LETTERS = "abcdefghijklmnopqrstuvwxyz"


def monster_handle(combatant_id: str) -> str:
    """Returns the short handle a monster goes by on the map and in commands: `a` for `monster-0001`, and so on.

    The session numbers monsters in the order it spawns them, so a monster's handle never changes during a battle.
    """
    number = int(combatant_id.rsplit("-", 1)[1])
    return _LETTERS[(number - 1) % len(_LETTERS)]


def member_handles(party: Iterable[MemberView]) -> dict[str, str]:
    """Returns each member's handle, `1` to `4` in marching order, keyed by the member's id."""
    return {member.id: str(index) for index, member in enumerate(party, start=1)}


# --8<-- [end:handles]

# The side of a square an edge lies on, folded onto two sides so each edge has one name.
_FOLD = {"east": ((1, 0), "west"), "south": ((0, 1), "north")}

_FACING = {
    "north": "N",
    "northeast": "NE",
    "east": "E",
    "southeast": "SE",
    "south": "S",
    "southwest": "SW",
    "west": "W",
    "northwest": "NW",
}


def _edge(square: Square, side: str) -> tuple[Square, str]:
    """Gives an edge one name, so the east side of a square is its east neighbour's west side, and so on."""
    if side in _FOLD:
        (dx, dy), folded = _FOLD[side]
        return (square[0] + dx, square[1] + dy), folded
    return square, side


def _parse_edge(key: str) -> tuple[Square, str]:
    """Reads an edge key such as `"3,0:west"`."""
    position, side = key.split(":")
    x, y = position.split(",")
    return _edge((int(x), int(y)), side)


# --8<-- [start:draw]
def draw(encounter: EncounterView, party: tuple[MemberView, ...], area: Iterable[Square] = ()) -> list[str]:
    """Draws a battlefield the session built from the map, and its legend, as lines of text.

    The drawing covers the squares in `TacticalView.seen`, with a border, and leaves every square of that box the
    party hasn't seen blank. The view lists a wall on each side of a seen square where the ground ends, so floor with
    a wall drawn beside it stops there, and floor with nothing drawn beside it runs on into ground not yet seen.

    Args:
        encounter: The player view's encounter, with its tactical view set.
        party: The player view's members, for their names and handles.
        area: Squares to mark as an area under aim, from
            [`preview_tactical_area`][osrlib.crawl.tactical.preview_tactical_area].

    Returns:
        The lines of the drawing, the legend after the map.
    """
    view = encounter.tactical
    assert view is not None and view.seen is not None
    seen = set(view.seen)
    marks = {square: "." for square in seen}
    marks |= {square: "#" for square in view.blocked}
    for effect in view.effects:
        marks |= {square: '"' if effect.kind == "web" else "~" for square in effect.squares}
    marks |= {square: "*" for square in area}
    marks |= {body.square: "%" for body in view.bodies}
    handles = member_handles(party)
    for combatant in view.combatants:
        marks[combatant.square] = handles.get(combatant.id) or monster_handle(combatant.id)

    edges: dict[tuple[Square, str], str] = {}
    for key in view.walls:
        edges[_parse_edge(key)] = "wall"
    for door in view.doors:
        for square, side in zip(door.squares, door.sides, strict=True):
            edges[_edge(square, side.value)] = "open" if door.open else "door"
    for key in view.exits:
        edges[_parse_edge(key)] = "exit"
    glyphs = {"wall": ("|", "--"), "door": ("+", "++"), "open": ("'", "''"), "exit": ("=", "==")}

    xs = [x for x, _ in seen]
    ys = [y for _, y in seen]
    columns = range(min(xs) - 1, max(xs) + 2)
    lines = [("    " + "".join(f"{x:>2} " for x in columns)).rstrip()]
    for y in range(min(ys) - 1, max(ys) + 2):
        above = "".join(
            " " + glyphs[edges[(x, y), "north"]][1] if ((x, y), "north") in edges else "   " for x in columns
        )
        if above.strip():
            lines.append(("    " + above).rstrip())
        row = "".join(
            (glyphs[edges[(x, y), "west"]][0] if ((x, y), "west") in edges else " ") + marks.get((x, y), " ") + " "
            for x in columns
        )
        lines.append(f"{y:>3} {row}".rstrip())
    return lines + _legend(encounter, party, handles)


# --8<-- [end:draw]


def _legend(encounter: EncounterView, party: tuple[MemberView, ...], handles: dict[str, str]) -> list[str]:
    """Names each mark on the map: the members with their hit points, the monsters, and the bodies."""
    view = encounter.tactical
    assert view is not None
    labels = {group.id: group.label for group in encounter.groups}
    names = {member.id: member for member in party}
    lines = []
    for combatant in view.combatants:
        x, y = combatant.square
        state = "" if combatant.able else ", helpless"
        state += ", done" if combatant.turn_over else ""
        if combatant.side == "party":
            member = names[combatant.id]
            who = f"{handles[combatant.id]} {member.name}, {member.class_id}, {member.current_hp}/{member.max_hp} hp"
        else:
            who = f"{monster_handle(combatant.id)} {labels.get(combatant.group_id or '', 'monster')}"
        who += f" ({combatant.id})"
        lines.append(f"  {who} at {x},{y} facing {_FACING[combatant.facing]}{state}")
    for body in view.bodies:
        label = labels.get(body.group_id, "monster")
        lines.append(f"  % body of {monster_handle(body.id)} {label} ({body.id}) at {body.square[0]},{body.square[1]}")
    for member_id in (*view.waiting, *view.left):
        where = "waiting off the field" if member_id in view.waiting else "left the field"
        lines.append(f"  {handles[member_id]} {names[member_id].name}, {where}")
    lines.append("  . floor  # blocked  | - wall  + closed door  ' open door  = exit  \" web  ~ burning oil  * area")
    return lines

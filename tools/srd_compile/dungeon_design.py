"""Parser for the SRD's dungeon design tables → `dungeon_design.json`.

Source: `Designing_a_Dungeon.md`, its d6 *Dungeon Setting* table and its *Example Room Traps* list.

A setting's id is its name's words before any parenthesis, slugified, so `Settlement (e.g. stronghold, city)` is
`settlement`. A room trap's text is split into clauses at commas, semicolons, and parentheses, and every clause has to
match one of the patterns below, which fill the effect fields. A clause no pattern knows fails the build, so a change
to the SRD's wording can't compile into a trap that silently does less. A value the SRD's words leave open comes from
`overrides/dungeon_design.json`, and the compiler fails when, after the overrides, an example has no `affects` or has
a falling clause with no `fall_feet`.
"""

import re
from pathlib import Path

from .overrides import apply_overrides
from .pipetable import section_prose, slugify, tables_after_heading

SOURCE_PAGE = "Designing_a_Dungeon.md"

_TRAP_LINE = re.compile(r"^(\d)\. ([^:]+): (.+)$")
_PARENTHETICAL = re.compile(r"\(([^()]*)\)")

# The save words the SRD uses, mapped onto osrlib's save categories. Petrification shares the
# paralysis save in B/X, and poison shares the death save.
_SAVE_CATEGORIES = {
    "death": "death",
    "poison": "death",
    "wands": "wands",
    "paralysis": "paralysis",
    "petrification": "paralysis",
    "breath": "breath",
    "spells": "spells",
}
_SAVE_WORDS = "|".join(_SAVE_CATEGORIES)

# Each pattern recognizes one clause and returns the fields it sets. A clause that sets nothing
# is description the trap's effect doesn't need, matched so that it isn't an unknown clause.
_CLAUSES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^inflicts (\d*d\d+) damage$"), "damage"),
    (re.compile(r"^attacking for (\d*d\d+) damage$"), "damage"),
    (re.compile(rf"^save versus ({_SAVE_WORDS}) to avoid$"), "save_negates"),
    (re.compile(rf"^save versus ({_SAVE_WORDS}) or die$"), "save_or_die"),
    (re.compile(r"^[a-z ]+ fills the room$"), "whole_room"),
    (re.compile(r"^opens up beneath characters’ feet$"), "whole_room"),
    (re.compile(r"^inflicting falling damage on any who fall in$"), "falls"),
    (re.compile(r"^sending them to a lower level$"), "slide"),
    (re.compile(r"^harmless$"), "nothing"),
    (re.compile(r"^looks like [a-z ]+$"), "nothing"),
    (re.compile(r"^swings from the ceiling$"), "nothing"),
    (re.compile(r"^see [a-z ]+$"), "nothing"),
)


def _parse_settings(page: str) -> list[dict[str, object]]:
    table = tables_after_heading(page, "1. Choose the Setting")[0]
    if table[0] != ["d6", "Setting"]:
        raise ValueError(f"unexpected dungeon setting header {table[0]!r}")
    rows = []
    for roll_cell, name in table[1:]:
        rows.append({"roll": int(roll_cell), "id": slugify(name.split("(", 1)[0]), "name": name})
    if [row["roll"] for row in rows] != list(range(1, 7)):
        raise ValueError(f"expected dungeon setting rolls 1 to 6, got {[row['roll'] for row in rows]}")
    return rows


def _clauses(text: str) -> list[str]:
    """Split a trap's text into lowercase clauses: the parentheticals, then the rest at commas and semicolons."""
    body = text.removesuffix(".").strip()
    inner = _PARENTHETICAL.findall(body)
    outer = _PARENTHETICAL.sub("", body)
    pieces = [piece for part in re.split(r"[;,]", outer) for piece in [part.strip()] if piece]
    return [piece.lower() for piece in [*pieces, *(part.strip() for part in inner)]]


def parse_room_trap(roll: int, name: str, text: str) -> dict[str, object]:
    """Parse one example room trap into the fields of a `RoomTrapExample`.

    Args:
        roll: The example's number in the SRD's list.
        name: The example's printed name, like `"Falling block"`.
        text: The example's printed text, after its name.

    Returns:
        The raw dict. It has a private `_falls` key when a clause describes a fall, for the check after the
        overrides, which `compile_dungeon_design` removes.

    Raises:
        ValueError: If a clause matches no known pattern, or two clauses set the same field.
    """
    trap: dict[str, object] = {"roll": roll, "id": slugify(name), "name": name}

    def put(field: str, value: object) -> None:
        if field in trap:
            raise ValueError(f"room trap {name!r} sets {field!r} twice")
        trap[field] = value

    for clause in _clauses(text):
        for pattern, kind in _CLAUSES:
            match = pattern.fullmatch(clause)
            if match is None:
                continue
            if kind == "damage":
                put("damage_dice", match[1])
            elif kind == "save_negates":
                put("save", {"category": _SAVE_CATEGORIES[match[1]], "on_save": "negates"})
            elif kind == "save_or_die":
                put("save", {"category": _SAVE_CATEGORIES[match[1]], "on_save": "negates"})
                put("kills", True)
                if match[1] == "poison":
                    put("poison", True)
            elif kind == "whole_room":
                put("affects", "party")
            elif kind == "falls":
                put("_falls", True)
            elif kind == "slide":
                put("slide", True)
            break
        else:
            raise ValueError(f"unrecognized clause {clause!r} in room trap {name!r}")
    return trap


def _parse_room_traps(page: str) -> list[dict[str, object]]:
    traps = []
    for line in section_prose(page, "Example Room Traps").splitlines():
        match = _TRAP_LINE.fullmatch(line)
        if match is None:
            raise ValueError(f"unparseable room trap line {line!r}")
        traps.append(parse_room_trap(int(match[1]), match[2], match[3]))
    if [trap["roll"] for trap in traps] != list(range(1, 7)):
        raise ValueError(f"expected room traps numbered 1 to 6, got {[trap['roll'] for trap in traps]}")
    return traps


def compile_dungeon_design(srd_dir: Path, room_trap_overrides: list[dict[str, object]]) -> dict[str, object]:
    """Compile the dungeon design tables into the `dungeon_design.json` structure (sans `_meta`).

    Args:
        srd_dir: The directory holding the scraped SRD markdown.
        room_trap_overrides: The overrides for the room trap examples, keyed by example id.

    Returns:
        The raw dict ready for `DungeonDesignTables` validation, each table in d6 order.

    Raises:
        ValueError: If a table or a trap doesn't parse, or if after the overrides an example has no `affects` or
            has a falling clause with no `fall_feet`.
    """
    page = (srd_dir / SOURCE_PAGE).read_text(encoding="utf-8")
    room_traps = _parse_room_traps(page)
    apply_overrides(room_traps, room_trap_overrides)
    for trap in room_traps:
        if "affects" not in trap:
            raise ValueError(f"room trap {trap['id']!r} has no 'affects': the SRD leaves it open, so add an override")
        if trap.pop("_falls", False) and "fall_feet" not in trap:
            raise ValueError(f"room trap {trap['id']!r} falls with no 'fall_feet': add an override")
    return {"settings": _parse_settings(page), "room_traps": room_traps}
